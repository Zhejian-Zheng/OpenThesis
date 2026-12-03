import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update

from openthesis.conversation import MessageInput
from openthesis.conversation_store import (
    ConversationConflict,
    ConversationEventRow,
    ConversationMessageRow,
    ConversationTurnRow,
    accept_message,
    claim_task,
    create_conversation,
    finish_in_session,
    lifecycle,
    record_event,
    snapshot,
    task_context,
)
from openthesis.domain import Evidence, ResearchRequest
from openthesis.storage import EvidenceRow, Repository, TaskRow
from openthesis.workspace_storage import WorkspaceVersionRow


@pytest.fixture
async def repo(tmp_path: Path) -> AsyncIterator[Repository]:
    store = Repository(f"sqlite+aiosqlite:///{tmp_path}/conversation.db")
    await store.initialize()
    yield store
    await store.close()


async def send(
    repo: Repository,
    conversation_id: str,
    content: str = "question",
    key: str = "one",
    **kwargs: Any,
) -> dict[str, Any]:
    return await accept_message(
        repo, conversation_id, MessageInput(content=content, idempotency_key=key, **kwargs), "demo"
    )


async def finish(
    repo: Repository,
    task_id: str,
    status: str = "completed",
    report: dict[str, Any] | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    async with repo.sessions.begin() as session:
        await session.execute(
            update(TaskRow).where(TaskRow.id == task_id).values(status=status, report=report)
        )
        return await finish_in_session(
            session,
            task_id,
            status,
            report,
            usage or {"conversation_reply": {"kind": "acknowledgement", "text": "Acknowledged"}},
        )


async def test_duplicate_submission_is_atomic_and_payload_bound(repo: Repository) -> None:
    conv = await create_conversation(repo)
    first, second = await asyncio.gather(send(repo, conv["id"]), send(repo, conv["id"]))
    assert first["task"]["id"] == second["task"]["id"]
    with pytest.raises(ConversationConflict):
        await send(repo, conv["id"], "different")
    state = await snapshot(repo, conv["id"])
    assert len(state["messages"]) == len(state["turns"]) == len(state["tasks"]) == 1
    assert state["event_cursor"] > 0


async def test_two_workers_serialize_turns_and_do_not_leak_future_users(repo: Repository) -> None:
    conv = await create_conversation(repo)
    a = await send(repo, conv["id"])
    b = await send(repo, conv["id"], "future instruction", "two")
    outcomes = await asyncio.gather(claim_task(repo, "a", 60), claim_task(repo, "b", 60))
    assert sum(t is not None for t in outcomes) == 1
    assert next(t for t in outcomes if t)["id"] == a["task"]["id"]
    context = await task_context(repo, a["task"]["id"])
    assert context["history"] == []
    assert "future instruction" not in str(context)
    assistant = await finish(repo, a["task"]["id"])
    assert assistant["reply_to_message_id"] == a["message"]["id"]
    assert (await claim_task(repo, "next", 60))["id"] == b["task"]["id"]
    context = await task_context(repo, b["task"]["id"])
    assert context["history"][0]["assistant"]["content"] == assistant["content"]


async def test_lease_takeover_does_not_allow_later_turn_to_overtake(repo: Repository) -> None:
    conv = await create_conversation(repo)
    first = await send(repo, conv["id"])
    await send(repo, conv["id"], "next", "two")
    now = datetime.now(UTC)
    assert (await claim_task(repo, "old", 1, now=now))["id"] == first["task"]["id"]
    reclaimed = await claim_task(repo, "new", 60, now=now + timedelta(seconds=2))
    assert reclaimed["id"] == first["task"]["id"] and reclaimed["attempts"] == 2
    assert await claim_task(repo, "third", 60, now=now + timedelta(seconds=3)) is None


async def test_completed_message_is_idempotent_and_rollback_is_atomic(repo: Repository) -> None:
    conv = await create_conversation(repo)
    first = await send(repo, conv["id"])
    await claim_task(repo, "a", 60)
    task_id = first["task"]["id"]
    with pytest.raises(RuntimeError):
        async with repo.sessions.begin() as session:
            await finish_in_session(
                session,
                task_id,
                "completed",
                None,
                {"conversation_reply": {"kind": "clarification", "text": "Which version?"}},
            )
            raise RuntimeError("crash before commit")
    assert len((await snapshot(repo, conv["id"]))["messages"]) == 1
    assistant = await finish(repo, task_id)
    assert (await finish(repo, task_id))["id"] == assistant["id"]
    state = await snapshot(repo, conv["id"])
    assert len([m for m in state["messages"] if m["role"] == "assistant"]) == 1


async def test_followup_uses_selected_old_version_and_copies_task_local_evidence(
    repo: Repository,
) -> None:
    conv = await create_conversation(repo)
    original = await send(repo, conv["id"])
    parent = original["task"]["id"]
    page = (
        Evidence(
            id="e1",
            paper_id="p1",
            title="Old",
            source_url="demo://old",
            page=1,
            text="Old fixed text",
        )
        .with_hash()
        .model_dump()
    )
    async with repo.sessions.begin() as session:
        session.add(
            WorkspaceVersionRow(
                task_id=parent,
                revision=1,
                parent_revision=None,
                payload_hash="a" * 64,
                payload={"evidence": [page], "claims": [{"id": "c1"}]},
                reason="fixture",
            )
        )
        session.add(
            WorkspaceVersionRow(
                task_id=parent,
                revision=2,
                parent_revision=1,
                payload_hash="b" * 64,
                payload={"evidence": [{**page, "text": "new"}], "claims": [{"id": "c2"}]},
                reason="fixture",
            )
        )
    await finish(repo, parent, report={"summary": "older"})
    child = await send(
        repo,
        conv["id"],
        "Explain c1",
        "two",
        artifact_ref={"task_id": parent, "revision": 1, "claim_id": "c1"},
    )
    assert child["task"]["request"]["source_scope"] == "frozen"
    assert child["task"]["request"]["allow_cloud_knowledge"] is False
    async with repo.sessions() as session:
        copied = await session.get(EvidenceRow, (child["task"]["id"], "e1"))
        assert copied.payload["text"] == page["text"]
    assert (await task_context(repo, child["task"]["id"]))["artifact_ref"][
        "payload_hash"
    ] == "a" * 64
    with pytest.raises(ConversationConflict):
        await send(
            repo,
            conv["id"],
            "wrong claim",
            "three",
            artifact_ref={"task_id": parent, "revision": 1, "claim_id": "c2"},
        )


async def test_followup_does_not_inherit_consent_or_accept_unauthorized_inputs(
    repo: Repository,
) -> None:
    conv = await create_conversation(repo)
    first = await send(
        repo, conv["id"], request=ResearchRequest(topic="question", allow_cloud_knowledge=True)
    )
    await finish(repo, first["task"]["id"])
    followup = await send(repo, conv["id"], "continue", "two")
    assert not followup["task"]["request"]["allow_cloud_knowledge"]
    assert followup["task"]["request"]["source_scope"] == "frozen"
    with pytest.raises(ConversationConflict):
        await send(
            repo,
            conv["id"],
            "new input",
            "three",
            request=ResearchRequest(
                topic="new input", paper_urls=["https://arxiv.org/abs/2401.00001"]
            ),
        )


async def test_import_old_task_is_idempotent_preserving_report(repo: Repository) -> None:
    task = await repo.create_task(ResearchRequest(topic="legacy"), "demo")
    async with repo.sessions.begin() as session:
        await session.execute(
            update(TaskRow)
            .where(TaskRow.id == task["id"])
            .values(status="completed", report={"summary": "Original report"})
        )
    a, b = await asyncio.gather(
        create_conversation(repo, task_id=task["id"]), create_conversation(repo, task_id=task["id"])
    )
    assert a["id"] == b["id"]
    state = await snapshot(repo, a["id"])
    assert state["messages"][0]["source"] == "legacy_task_import"
    assert state["tasks"][0]["report"]["summary"] == "Original report"
    assert state["messages"][1]["artifact_ref"]["task_id"] == task["id"]


async def test_archive_restore_and_delete_fence_task_and_hide_messages(repo: Repository) -> None:
    conv = await create_conversation(repo)
    task = await send(repo, conv["id"])
    await lifecycle(repo, conv["id"], "archived")
    assert await claim_task(repo, "a", 60) is None
    with pytest.raises(ConversationConflict):
        await send(repo, conv["id"], "blocked", "two")
    await lifecycle(repo, conv["id"], "open")
    assert await claim_task(repo, "a", 60)
    await lifecycle(repo, conv["id"], "deleted")
    assert await repo.get_task(task["task"]["id"]) is None
    async with repo.sessions() as session:
        assert (await session.get(TaskRow, task["task"]["id"])).status == "cancelled"
    assert await snapshot(repo, conv["id"]) is None
    async with repo.sessions() as session:
        assert not (
            await session.scalars(
                select(ConversationMessageRow).where(
                    ConversationMessageRow.conversation_id == conv["id"]
                )
            )
        ).all()


async def test_public_outbox_hides_reasoning_caps_updates_and_maps_origin(repo: Repository) -> None:
    conv = await create_conversation(repo)
    task = await send(repo, conv["id"])
    async with repo.sessions.begin() as session:
        await record_event(session, task["task"]["id"], "reasoning", "private reasoning")
        for _ in range(15):
            await record_event(session, task["task"]["id"], "reading", "untrusted content")
    async with repo.sessions() as session:
        events = (
            await session.scalars(
                select(ConversationEventRow).where(
                    ConversationEventRow.conversation_id == conv["id"]
                )
            )
        ).all()
        public = [e for e in events if e.kind == "research_update"]
        assert len(public) == 12
        assert len({e.origin_event_id for e in public}) == 12
        assert "private reasoning" not in str([e.payload for e in events])
        assert "untrusted content" not in str([e.payload for e in events])


async def test_cancel_clears_only_own_active_pointer_and_leaves_conversation_open(
    repo: Repository,
) -> None:
    conv = await create_conversation(repo)
    a = await send(repo, conv["id"])
    b = await send(repo, conv["id"], "queued", "two")
    await claim_task(repo, "a", 60)
    await finish(repo, b["task"]["id"], "cancelled")
    state = await snapshot(repo, conv["id"])
    assert state["conversation"]["active_turn_id"] == a["turn"]["id"]
    assert state["conversation"]["status"] == "open"
    async with repo.sessions() as session:
        assert (await session.get(ConversationTurnRow, b["turn"]["id"])).status == "cancelled"


async def test_retry_old_turn_cannot_reorder_accepted_history(repo: Repository) -> None:
    from openthesis.conversation_store import retry_in_session

    conv = await create_conversation(repo)
    first = await send(repo, conv["id"])
    await finish(repo, first["task"]["id"], "failed")
    await send(repo, conv["id"], "new accepted question", "two")
    with pytest.raises(ConversationConflict):
        async with repo.sessions.begin() as session:
            await retry_in_session(session, first["task"]["id"])
    state = await snapshot(repo, conv["id"])
    assert state["turns"][0]["status"] == "failed"


async def test_reconnect_continues_after_finished_turn_without_duplicate_events(
    repo: Repository,
) -> None:
    import json

    from openthesis.conversation_store import conversation_events

    async def connected() -> bool:
        return False

    conv = await create_conversation(repo)
    first = await send(repo, conv["id"])
    stream = conversation_events(
        repo, conv["id"], 0, connected, poll_seconds=0.001, heartbeat_seconds=0
    )
    accepted = await anext(stream)
    assert "message_accepted" in accepted
    await finish(repo, first["task"]["id"])
    completed = await anext(stream)
    if "keepalive" in completed:
        completed = await anext(stream)
    assert "turn_finished" in completed
    assert "keepalive" in await anext(stream)
    await send(repo, conv["id"], "next after completion", "two")
    next_event = await anext(stream)
    assert "message_accepted" in next_event
    cursor = json.loads(next_event.split("data: ")[1])["id"]
    await stream.aclose()
    resumed = conversation_events(
        repo, conv["id"], cursor, connected, poll_seconds=0.001, heartbeat_seconds=0
    )
    assert "keepalive" in await anext(resumed)
    await resumed.aclose()


async def test_removed_events_require_resync_even_without_last_event_id(repo: Repository) -> None:
    from openthesis.conversation_store import ConversationRow, conversation_events

    async def connected() -> bool:
        return False

    conv = await create_conversation(repo)
    await send(repo, conv["id"])
    async with repo.sessions.begin() as session:
        await session.execute(
            update(ConversationRow).where(ConversationRow.id == conv["id"]).values(event_floor=1)
        )
    stream = conversation_events(repo, conv["id"], 0, connected, heartbeat_seconds=0)
    assert "resync_required" in await anext(stream)
    await stream.aclose()


async def test_nonreport_reply_cannot_publish_scientific_answer_without_guard(
    repo: Repository,
) -> None:
    conv = await create_conversation(repo)
    first = await send(repo, conv["id"])
    with pytest.raises(ConversationConflict):
        await finish(
            repo,
            first["task"]["id"],
            usage={"conversation_reply": {"kind": "answer", "text": "Unsupported scientific fact"}},
        )


async def test_separate_repositories_share_queue_and_fence_expired_owner(repo: Repository) -> None:
    from openthesis.domain import LeaseLost, TaskStatus

    other = Repository(repo.url)
    try:
        conv = await create_conversation(repo)
        first = await send(repo, conv["id"])
        await send(repo, conv["id"], "queued second", "two")
        results = await asyncio.gather(
            claim_task(repo, "owner-a", 60), claim_task(other, "owner-b", 60)
        )
        assert sum(result is not None for result in results) == 1
        assert next(result for result in results if result)["id"] == first["task"]["id"]
        async with repo.sessions.begin() as session:
            await session.execute(
                update(TaskRow)
                .where(TaskRow.id == first["task"]["id"])
                .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
            )
        new = await claim_task(other, "takeover", 60)
        assert new["attempts"] == 2 and new["id"] == first["task"]["id"]
        with pytest.raises(LeaseLost):
            await repo.finish(
                first["task"]["id"],
                "owner-a",
                TaskStatus.COMPLETED,
                usage={"conversation_reply": {"kind": "acknowledgement", "text": "stale"}},
            )
        await repo.finish(
            first["task"]["id"],
            "takeover",
            TaskStatus.COMPLETED,
            usage={"conversation_reply": {"kind": "acknowledgement", "text": "fresh"}},
        )
        state = await snapshot(repo, conv["id"])
        replies = [m for m in state["messages"] if m["role"] == "assistant"]
        assert len(replies) == 1 and replies[0]["kind"] == "acknowledgement"
    finally:
        await other.close()


async def test_legacy_import_followup_compiles_hash_bound_report_and_evidence(
    repo: Repository,
) -> None:
    from openthesis.research.context_compiler import compile_context

    task = await repo.create_task(ResearchRequest(topic="legacy known task"), "demo")
    page = Evidence(
        id="e1",
        paper_id="p1",
        title="Original",
        source_url="demo://legacy",
        page=1,
        text="Original frozen evidence.",
    ).with_hash()
    async with repo.sessions.begin() as session:
        await session.execute(
            update(TaskRow)
            .where(TaskRow.id == task["id"])
            .values(status="completed", report={"summary": "Preserved report", "claims": []})
        )
        session.add(EvidenceRow(task_id=task["id"], evidence_id=page.id, payload=page.model_dump()))
    conv = await create_conversation(repo, task_id=task["id"])
    child = await send(repo, conv["id"], "explain original", "two")
    claimed = await claim_task(repo, "follower", 60)
    assert claimed["id"] == child["task"]["id"]
    compiled = await compile_context(
        repo, claimed["id"], ResearchRequest.model_validate(claimed["request"]), 20000
    )
    assert compiled is not None
    assert "Preserved report" in str(compiled)
    async with repo.sessions() as session:
        assert (
            await session.get(EvidenceRow, (claimed["id"], page.id))
        ).payload == page.model_dump()


async def test_invalid_artifact_reference_rolls_back_entire_accepted_turn(repo: Repository) -> None:
    conv = await create_conversation(repo)
    other_conv = await create_conversation(repo)
    first = await send(repo, conv["id"])
    await finish(repo, first["task"]["id"], report={"summary": "valid prior report"})
    before = await snapshot(repo, conv["id"])
    with pytest.raises(ConversationConflict):
        await send(
            repo,
            conv["id"],
            "wrong hash",
            "two",
            artifact_ref={"task_id": first["task"]["id"], "report_hash": "f" * 64},
        )
    after = await snapshot(repo, conv["id"])
    assert [m["id"] for m in before["messages"]] == [m["id"] for m in after["messages"]]
    assert before["event_cursor"] == after["event_cursor"]
    with pytest.raises(ConversationConflict):
        await send(
            repo,
            other_conv["id"],
            "cross conversation",
            "two",
            artifact_ref={"task_id": first["task"]["id"]},
        )
    assert (await snapshot(repo, other_conv["id"]))["messages"] == []


async def test_acknowledgement_does_not_drop_latest_report_source_binding(repo: Repository) -> None:
    conv = await create_conversation(repo)
    first = await send(repo, conv["id"])
    page = Evidence(
        id="e1",
        paper_id="p1",
        title="Report",
        source_url="demo://report",
        page=1,
        text="Keep this source.",
    ).with_hash()
    async with repo.sessions.begin() as session:
        session.add(
            EvidenceRow(task_id=first["task"]["id"], evidence_id=page.id, payload=page.model_dump())
        )
    await finish(repo, first["task"]["id"], report={"summary": "The report"})
    second = await send(repo, conv["id"], "remember my preference", "two")
    await finish(repo, second["task"]["id"])
    third = await send(repo, conv["id"], "explain report again", "three")
    context = await task_context(repo, third["task"]["id"])
    assert context["artifact_ref"]["task_id"] == first["task"]["id"]
    async with repo.sessions() as session:
        assert await session.get(EvidenceRow, (third["task"]["id"], page.id)) is not None


async def test_public_event_ids_remain_monotonic_after_deletion(repo: Repository) -> None:
    conv = await create_conversation(repo)
    await send(repo, conv["id"])
    old_cursor = (await snapshot(repo, conv["id"]))["event_cursor"]
    await lifecycle(repo, conv["id"], "deleted")
    new_conv = await create_conversation(repo)
    await send(repo, new_conv["id"])
    assert (await snapshot(repo, new_conv["id"]))["event_cursor"] > old_cursor


async def test_default_followup_after_correction_uses_current_head_and_marks_old_summary(
    repo: Repository,
) -> None:
    from openthesis.domain import TaskStatus
    from openthesis.workspace import build_workspace
    from openthesis.workspace_storage import review_workspace
    from tests.test_workspace import sample

    report, pages = sample()
    conv = await create_conversation(repo)
    parent = await send(repo, conv["id"])
    parent_id = parent["task"]["id"]
    await claim_task(repo, "owner", 60)
    await repo.save_evidence(parent_id, "owner", pages)
    await repo.finish(
        parent_id,
        "owner",
        TaskStatus.COMPLETED,
        report=report.model_dump(),
        workspace=build_workspace(report, pages),
    )
    original = (await snapshot(repo, conv["id"]))["messages"][-1]
    corrected_statement = "Corrected scope: only dataset X is established."
    version = await review_workspace(
        repo,
        parent_id,
        {
            "expected_revision": 1,
            "claim_id": "c0001",
            "decision": "corrected",
            "statement": corrected_statement,
            "reviewer": "local",
            "reason": "Scope correction",
            "checked_scope": "claim",
        },
    )
    assert version["revision"] == 2
    default = await send(repo, conv["id"], "explain corrected report", "two")
    assert default["turn"]["artifact_ref"]["revision"] == 2
    context = await task_context(repo, default["task"]["id"])
    assert context["selected_artifact"]["artifact_ref"]["revision"] == 2
    assert corrected_statement in str(context["selected_artifact"]["report"])
    historical = context["history"][0]["assistant"]
    assert historical["content"] == original["content"]
    assert historical["artifact_stale"] is True
    assert historical["current_artifact_ref"]["revision"] == 2
    explicit = await send(
        repo,
        conv["id"],
        "explain exact old version",
        "three",
        artifact_ref=original["artifact_ref"],
    )
    assert explicit["turn"]["artifact_ref"]["revision"] == 1
    old_context = await task_context(repo, explicit["task"]["id"])
    assert corrected_statement not in str(old_context["selected_artifact"]["report"])
    assert old_context["selected_artifact"]["artifact_ref"]["revision"] == 1


@pytest.mark.parametrize("explicit", [False, True])
async def test_queued_default_refreshes_at_claim_but_explicit_history_stays_fixed(
    repo: Repository, explicit: bool
) -> None:
    from openthesis.domain import TaskStatus
    from openthesis.workspace import build_workspace
    from openthesis.workspace_storage import review_workspace
    from tests.test_workspace import sample

    report, pages = sample()
    conv = await create_conversation(repo)
    parent = await send(repo, conv["id"])
    parent_id = parent["task"]["id"]
    await claim_task(repo, "owner", 60)
    await repo.save_evidence(parent_id, "owner", pages)
    await repo.finish(
        parent_id,
        "owner",
        TaskStatus.COMPLETED,
        report=report.model_dump(),
        workspace=build_workspace(report, pages),
    )
    reference = (await snapshot(repo, conv["id"]))["messages"][-1]["artifact_ref"]
    queued = await send(
        repo,
        conv["id"],
        "Explain this report",
        "queued",
        **({"artifact_ref": reference} if explicit else {}),
    )
    assert queued["turn"]["artifact_ref"]["revision"] == 1
    await review_workspace(
        repo,
        parent_id,
        {
            "expected_revision": 1,
            "claim_id": "c0001",
            "decision": "corrected",
            "statement": "Corrected scope while queued.",
            "reviewer": "local",
            "reason": "Scope correction",
            "checked_scope": "claim",
        },
    )
    claimed = await claim_task(repo, "owner", 60)
    assert claimed["id"] == queued["task"]["id"]
    context = await task_context(repo, claimed["id"])
    assert context["artifact_ref"]["revision"] == (1 if explicit else 2)
    assert len(await repo.evidence(claimed["id"])) == len(pages)
