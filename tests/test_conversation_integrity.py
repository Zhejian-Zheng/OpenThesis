import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import update

from openthesis import longterm
from openthesis.domain import MemoryInput, ResearchRequest
from openthesis.research.context import workspace
from openthesis.storage import Repository, TaskRow, utcnow


async def test_revoked_profile_is_not_injected_into_legacy_standalone_tasks(tmp_path: Path) -> None:
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/legacy-revoke.db")
    try:
        await repo.initialize()
        await repo.put_memory(MemoryInput(key="language", content="English only PRIVATE-MARKER"))
        item = (await longterm.list_memories(repo, scope="global"))[0]
        await longterm.revise_memory(repo, item["id"], item["revision"], {"status": "revoked"})
        request = ResearchRequest(topic="Explain persistent state")
        task = await repo.create_task(request, "demo")
        state = json.loads(await workspace(repo, task["id"], request, 12000))
        assert "PRIVATE-MARKER" not in json.dumps(state)
        assert state["confirmed_preferences"] == []
    finally:
        await repo.close()


async def sample_conversation(repo: Repository):
    from openthesis.conversation import MessageInput
    from openthesis.conversation_store import accept_message, create_conversation
    from openthesis.domain import TaskStatus, finalize_report
    from openthesis.workspace import build_workspace
    from tests.test_workspace import sample

    conv = await create_conversation(repo)
    sent = await accept_message(
        repo, conv["id"], MessageInput(content="Paper condition", idempotency_key="first"), "demo"
    )
    task = sent["task"]
    await repo.claim("owner", 60)
    report, pages = sample()
    report, _ = finalize_report(report, pages)
    await repo.save_evidence(task["id"], "owner", pages)
    payload = build_workspace(report, pages)
    await repo.finish(
        task["id"], "owner", TaskStatus.COMPLETED, report=report.model_dump(), workspace=payload
    )
    return conv, task, report, pages, payload


async def test_deleted_immutable_sources_cannot_resurrect_as_memory(tmp_path: Path) -> None:
    from openthesis.conversation_store import create_conversation, lifecycle

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/deleted-source.db")
    try:
        await repo.initialize()
        conv, task, _, pages, _ = await sample_conversation(repo)
        target = await create_conversation(repo)
        source = {
            "kind": "evidence",
            "task_id": task["id"],
            "evidence_id": pages[0].id,
            "content_hash": pages[0].content_hash,
        }
        await lifecycle(repo, conv["id"], "deleted")
        async with repo.sessions() as session:
            assert not await longterm.validate_source(session, source)
        with pytest.raises(ValueError):
            await longterm.create_memory(
                repo,
                {
                    "key": "resurrect",
                    "content": "Paper condition",
                    "kind": "research_asset",
                    "scope": "conversation",
                    "scope_id": target["id"],
                    "sources": [source],
                },
            )
        with pytest.raises(ValueError):
            await longterm.create_memory(
                repo,
                {
                    "key": "orphan",
                    "content": "profile",
                    "scope": "conversation",
                    "scope_id": "missing",
                },
            )
    finally:
        await repo.close()


async def test_correction_supersedes_dependent_memory_before_automatic_recall(
    tmp_path: Path,
) -> None:
    from openthesis.workspace_storage import get_workspace, review_workspace

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/corrected-memory.db")
    try:
        await repo.initialize()
        conv, task, _, _, _ = await sample_conversation(repo)
        version = await get_workspace(repo, task["id"])
        memory = await longterm.create_memory(
            repo,
            {
                "key": "Paper condition",
                "content": "Old Paper condition",
                "kind": "research_asset",
                "scope": "conversation",
                "scope_id": conv["id"],
                "sources": [
                    {
                        "kind": "artifact",
                        "task_id": task["id"],
                        "revision": 1,
                        "payload_hash": version["payload_hash"],
                    }
                ],
            },
        )
        await review_workspace(
            repo,
            task["id"],
            {
                "expected_revision": 1,
                "claim_id": "c0001",
                "reviewer": "fixture",
                "decision": "corrected",
                "statement": "Corrected Paper condition.",
                "reason": "fixture correction",
                "checked_scope": "synthetic claim",
            },
        )
        recalled = await longterm.recall_memories(
            repo, query="Paper condition", conversation_id=conv["id"]
        )
        assert memory["id"] not in {item["id"] for item in recalled}
        current = (await longterm.list_memories(repo, scope="conversation", scope_id=conv["id"]))[0]
        assert current["status"] == "superseded" and current["revision"] == 2
        historical = await longterm.create_memory(
            repo,
            {
                "key": "Historical Paper condition",
                "content": "Historical Paper condition",
                "kind": "research_asset",
                "scope": "conversation",
                "scope_id": conv["id"],
                "sources": memory["sources"],
            },
        )
        recalled = await longterm.recall_memories(
            repo, query="Paper condition", conversation_id=conv["id"]
        )
        assert historical["id"] not in {item["id"] for item in recalled}
    finally:
        await repo.close()


async def test_crashed_started_exchange_becomes_unknown_on_takeover(tmp_path: Path) -> None:
    from openthesis.conversation import MessageInput
    from openthesis.conversation_store import accept_message, create_conversation
    from openthesis.research.context_compiler import compile_context, record_model_usage

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/unknown-takeover.db")
    try:
        await repo.initialize()
        conv = await create_conversation(repo)
        task = (
            await accept_message(
                repo, conv["id"], MessageInput(content="Question", idempotency_key="first"), "demo"
            )
        )["task"]
        await repo.claim("old", 60)
        context = await compile_context(repo, task["id"], ResearchRequest(topic="Question"), 6000)
        await record_model_usage(repo, context["manifest_id"], None, state="started")
        async with repo.sessions.begin() as session:
            await session.execute(
                update(TaskRow)
                .where(TaskRow.id == task["id"])
                .values(lease_until=utcnow() - timedelta(seconds=1))
            )
        claimed = await repo.claim("new", 60)
        assert claimed["attempts"] == 2
        async with repo.sessions() as session:
            manifest = await session.get(longterm.ContextManifestRow, context["manifest_id"])
            assert manifest.payload["exchange"]["state"] == "unknown_usage"
        assert claimed["usage"]["unknown_model_requests"] == 1
    finally:
        await repo.close()


async def test_legacy_preferences_keep_trailing_negations_instead_of_prefix_clipping(
    tmp_path: Path,
) -> None:
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/complete-pref.db")
    try:
        await repo.initialize()
        content = "中文解释研究问题。" * 12 + "不得省略实验条件 TRAILING-NEGATION"
        await repo.put_memory(MemoryInput(key="language", content=content))
        request = ResearchRequest(topic="解释研究方法")
        task = await repo.create_task(request, "demo")
        state = json.loads(await workspace(repo, task["id"], request, 12000))
        assert state["confirmed_preferences"][0]["content"] == content
    finally:
        await repo.close()


async def test_selected_fourth_claim_is_model_visible_with_its_fixed_citations(
    tmp_path: Path,
) -> None:
    from openthesis.conversation import MessageInput
    from openthesis.conversation_store import accept_message, create_conversation
    from openthesis.domain import TaskStatus, finalize_report
    from openthesis.research.context_compiler import compile_context
    from openthesis.workspace import build_workspace
    from tests.test_workspace import sample

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/fourth-claim.db")
    try:
        await repo.initialize()
        conv = await create_conversation(repo)
        task = (
            await accept_message(
                repo, conv["id"], MessageInput(content="Read paper", idempotency_key="one"), "demo"
            )
        )["task"]
        await repo.claim("owner", 60)
        report, pages = sample()
        report.claims = [
            report.claims[0].model_copy(update={"statement": f"Specific assertion {i}"})
            for i in range(4)
        ]
        report, _ = finalize_report(report, pages)
        assert "assertion 3" not in report.summary
        await repo.save_evidence(task["id"], "owner", pages)
        await repo.finish(
            task["id"],
            "owner",
            TaskStatus.COMPLETED,
            report=report.model_dump(),
            workspace=build_workspace(report, pages),
        )
        child = (
            await accept_message(
                repo,
                conv["id"],
                MessageInput(
                    content="Explain this claim",
                    idempotency_key="two",
                    artifact_ref={"task_id": task["id"], "revision": 1, "claim_id": "c0004"},
                ),
                "demo",
            )
        )["task"]
        await repo.claim("next", 60)
        context = await compile_context(
            repo, child["id"], ResearchRequest(topic="Explain this claim"), 6000
        )
        selected = context["selected_artifact"]["claims"][0]
        assert selected["id"] == "c0004" and selected["statement"] == "Specific assertion 3"
        assert selected["citations"][0]["evidence_id"] == pages[0].id
    finally:
        await repo.close()
