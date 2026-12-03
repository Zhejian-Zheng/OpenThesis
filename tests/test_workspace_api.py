"""Immutable workspace revisions and local API concurrency boundaries."""

import asyncio
from importlib import import_module

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update

from openthesis.domain import Paper, ResearchRequest, TaskStatus
from openthesis.storage import EvidenceRow, PaperRow, Repository, TaskRow
from tests.test_workspace import sample


@pytest.fixture
async def workspace_client(tmp_path):
    try:
        storage = import_module("openthesis.workspace_storage")
        api = import_module("openthesis.workspace_api")
        workspace = import_module("openthesis.workspace")
    except ModuleNotFoundError:
        pytest.fail("Workspace version storage and API are not implemented")
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/workspace.db")
    await repo.initialize()
    task = await repo.create_task(ResearchRequest(topic="Synthetic controlled comparison"), "demo")
    report, pages = sample()
    payload = workspace.build_workspace(report, pages)
    async with repo.sessions.begin() as session:
        await session.execute(
            update(TaskRow)
            .where(TaskRow.id == task["id"])
            .values(status=TaskStatus.COMPLETED, report=report.model_dump())
        )
        for page in pages:
            session.add(
                EvidenceRow(task_id=task["id"], evidence_id=page.id, payload=page.model_dump())
            )
            paper = Paper(
                id=page.paper_id,
                title=page.title,
                abstract="",
                url=page.source_url,
                pdf_url=page.source_url,
            )
            session.add(PaperRow(task_id=task["id"], paper_id=paper.id, payload=paper.model_dump()))
        await storage.publish_in_session(session, task["id"], payload)
    app = FastAPI()
    app.state.repo = repo
    api.register_workspace_routes(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        yield client, repo, task["id"], storage
    await repo.close()


def review_body(revision=1, **kwargs):
    return {
        "expected_revision": revision,
        "claim_id": "c0001",
        "reviewer": "Researcher A",
        "decision": "approved",
        "reason": "Original wording checked",
        "checked_scope": "Claim and cited page in frozen version",
        **kwargs,
    }


async def test_revision_history_cas_and_review_scope(workspace_client):
    client, repo, task_id, _ = workspace_client
    path = f"/api/tasks/{task_id}/workspace"
    original = (await client.get(path)).json()
    reviewed = await client.post(path + "/review", json=review_body())
    assert reviewed.status_code == 200, reviewed.text
    result = reviewed.json()
    assert result["revision"] == 2 and result["parent_revision"] == 1
    assert result["payload"]["reviews"][0]["checked_scope"] == review_body()["checked_scope"]
    assert result["payload"]["reviews"][0]["revision"] == 1
    assert result["payload"]["claims"][0]["review_status"] == "approved"
    assert (await client.get(path + "/versions/1")).json() == original
    assert len((await client.get(path + "/versions")).json()["versions"]) == 2
    assert (await client.post(path + "/review", json=review_body())).status_code == 409
    missing_scope = review_body(2)
    missing_scope.pop("checked_scope")
    assert (await client.post(path + "/review", json=missing_scope)).status_code == 422


async def test_concurrent_reviews_have_exactly_one_cas_winner(workspace_client):
    client, _, task_id, _ = workspace_client
    responses = await asyncio.gather(
        *[
            client.post(
                f"/api/tasks/{task_id}/workspace/review", json=review_body(reviewer=f"Reviewer {i}")
            )
            for i in range(2)
        ]
    )
    assert sorted(r.status_code for r in responses) == [200, 409]


async def test_correction_updates_report_and_invalidates_dependents(workspace_client):
    client, repo, task_id, _ = workspace_client
    path = f"/api/tasks/{task_id}/workspace"
    assert (await client.post(path + "/review", json=review_body())).status_code == 200
    corrected = await client.post(
        path + "/review",
        json=review_body(
            2, decision="corrected", statement="The original claim is narrower in scope."
        ),
    )
    assert corrected.status_code == 200, corrected.text
    payload = corrected.json()["payload"]
    assert payload["claims"][0]["id"] == "c0001"
    assert payload["report"]["summary"].startswith("The original claim is narrower")
    assert payload["readcards"][0]["review_required"] is True
    assert payload["reviews"][0]["stale"] is True
    assert (await repo.get_task(task_id))["report"] == payload["report"]
    from openthesis.domain import Evidence, Report, finalize_report

    _, binding = finalize_report(
        Report.model_validate(payload["report"]),
        [Evidence.model_validate(page) for page in payload["evidence"]],
    )
    saved = await repo.get_task(task_id)
    assert all(saved["usage"].get(key) == value for key, value in binding.items())
    bad = review_body(
        3,
        decision="corrected",
        citations=[{"evidence_id": "other-task-page", "start": 0, "end": 100}],
    )
    assert (await client.post(path + "/review", json=bad)).status_code == 422
    assert (await client.get(path)).json()["revision"] == 3


async def test_corrected_condition_withdraws_previous_comparison_ranking(workspace_client):
    from tests.test_workspace import comparison_reading

    client, repo, task_id, storage = workspace_client
    module = import_module("openthesis.workspace")
    report, pages = sample()
    payload = module.build_workspace(report, pages, comparison_reading(module, ranking=[0]))
    async with repo.sessions.begin() as session:
        await storage.publish_in_session(session, task_id, payload)
    path = f"/api/tasks/{task_id}/workspace"
    updated = await client.post(
        path + "/review",
        json=review_body(2, decision="corrected", statement="The dataset split differs."),
    )
    assert updated.status_code == 200, updated.text
    comparison = updated.json()["payload"]["comparisons"][0]
    assert comparison["review_required"] is True
    assert comparison["judgement"] == "insufficient_information"
    assert comparison["ranking_claim_ids"] == []
    old = (await client.get(path + "/versions/2")).json()
    assert old["payload"]["comparisons"][0]["ranking_claim_ids"] == ["c0001"]


@pytest.mark.parametrize("status", ["running", "queued"])
async def test_active_tasks_cannot_be_edited_or_followed_up(workspace_client, status):
    client, repo, task_id, _ = workspace_client
    async with repo.sessions.begin() as session:
        await session.execute(update(TaskRow).where(TaskRow.id == task_id).values(status=status))
    path = f"/api/tasks/{task_id}/workspace"
    assert (await client.post(path + "/review", json=review_body())).status_code == 409
    assert (
        await client.post(
            path + "/followups",
            json={"expected_revision": 1, "claim_id": "c0001", "question": "Check accuracy"},
        )
    ).status_code == 409


async def test_topic_keeps_fixed_version_and_marks_new_head_stale(workspace_client):
    client, _, task_id, _ = workspace_client
    topic = await client.post("/api/topics", json={"title": "Controlled experiments"})
    assert topic.status_code == 201
    topic_id = topic.json()["id"]
    added = await client.post(
        f"/api/topics/{topic_id}/items", json={"task_id": task_id, "revision": 1}
    )
    assert added.status_code == 200, added.text
    assert added.json()["items"][0]["stale"] is False
    await client.post(f"/api/tasks/{task_id}/workspace/review", json=review_body())
    topic = (await client.get(f"/api/topics/{topic_id}")).json()
    assert topic["items"][0]["revision"] == 1
    assert topic["items"][0]["stale"] is True
    assert topic["items"][0]["head_revision"] == 2


async def test_followup_copies_frozen_sources_before_worker_can_claim(workspace_client):
    client, repo, task_id, storage = workspace_client
    result = await client.post(
        f"/api/tasks/{task_id}/workspace/followups",
        json={
            "expected_revision": 1,
            "claim_id": "c0001",
            "question": "Check evaluation conditions",
            "max_turns": 3,
            "max_tool_calls": 4,
            "timeout_seconds": 20,
        },
    )
    assert result.status_code == 202, result.text
    payload = result.json()
    child = payload["task"]
    assert child["id"] != task_id
    assert child["request"]["source_scope"] == "frozen"
    assert payload["budget"] == {"max_turns": 3, "max_tool_calls": 4, "timeout_seconds": 20}
    assert child["request"]["paper_urls"] == []
    assert child["request"]["document_ids"] == []
    assert child["request"]["allow_cloud_knowledge"] is False
    assert len(await repo.evidence(child["id"])) == 2
    assert len(await repo.papers(child["id"])) == 2
    assert payload["evidence_mapping"] == {"e1": "e1", "e2": "e2"}
    async with repo.sessions() as session:
        link = (await session.scalars(select(storage.FollowupRow))).one()
        assert link.parent_revision == 1
    assert (await repo.claim("child-worker", 30))["id"] == child["id"]
    assert (await client.get(f"/api/tasks/{task_id}/workspace")).json()["revision"] == 1


async def test_failed_publication_transaction_leaves_no_head(workspace_client):
    _, repo, _, storage = workspace_client
    task = await repo.create_task(ResearchRequest(topic="rollback"), "demo")
    workspace = import_module("openthesis.workspace")
    report, pages = sample()
    with pytest.raises(RuntimeError):
        async with repo.sessions.begin() as session:
            await storage.publish_in_session(
                session, task["id"], workspace.build_workspace(report, pages)
            )
            raise RuntimeError("late failure")
    assert await storage.get_workspace(repo, task["id"]) is None
