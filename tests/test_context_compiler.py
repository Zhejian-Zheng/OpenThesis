import json

import pytest
from sqlalchemy import select

from openthesis import longterm
from openthesis.domain import ResearchError, ResearchRequest
from openthesis.research import context_compiler
from openthesis.storage import Repository


@pytest.fixture
async def repo(tmp_path):
    value = Repository(f"sqlite+aiosqlite:///{tmp_path}/compiler.db")
    await value.initialize()
    yield value
    await value.close()


def conversation_input():
    return {
        "conversation_id": "conv",
        "owner_id": "local",
        "topic_id": "topic-a",
        "context_epoch": 3,
        "current_message": {"id": "now", "content": "纠正：F1=0.81，不是0.91"},
        "history": [
            {
                "turn_id": "t1",
                "task_id": "old",
                "user": {"id": "u1", "content": "只用冻结来源；比较条件是10 ms，不要换成10 s"},
                "assistant": {"id": "a1", "content": "已有结果", "artifact_ref": None},
            }
        ],
        "artifact_ref": None,
        "source_policy": "existing",
    }


async def test_complete_turns_and_exact_corrections_have_manifest_without_reasoning(
    repo, monkeypatch
):
    request = ResearchRequest(topic="纠正：F1=0.81，不是0.91")
    task = await repo.create_task(request, "demo")

    async def context(*args):
        return conversation_input()

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    await longterm.create_memory(repo, {"key": "language", "content": "中文"})
    result = await context_compiler.compile_context(repo, task["id"], request, 10000)
    assert result["current_message"]["content"] == request.topic
    assert len(result["history"]) == 1
    constraints = result["checkpoint"]["constraints"]
    assert constraints[0]["text"] == conversation_input()["history"][0]["user"]["content"]
    assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) <= 10000
    async with repo.sessions() as session:
        manifest = await session.get(longterm.ContextManifestRow, result["manifest_id"])
    assert manifest.measurement == "utf8_json_bytes_upper_bound"
    assert manifest.input_bytes <= 10000
    assert manifest.payload["memories"][0]["id"] == result["memories"][0]["id"]
    assert "reasoning" not in json.dumps(manifest.payload)


async def test_required_constraints_fail_explicitly_instead_of_silent_truncation(repo, monkeypatch):
    request = ResearchRequest(topic="现在的问题")
    task = await repo.create_task(request, "demo")

    async def context(*args):
        data = conversation_input()
        data["history"][0]["user"]["content"] = "不要删除条件，单位10 ms；" * 600
        return data

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    with pytest.raises(ResearchError, match="上下文|约束"):
        await context_compiler.compile_context(repo, task["id"], request, 2000)
    async with repo.sessions() as session:
        assert (await session.scalars(select(longterm.ContextManifestRow))).all() == []


async def test_legacy_task_has_no_compiled_conversation(repo):
    request = ResearchRequest(topic="legacy")
    task = await repo.create_task(request, "demo")
    assert await context_compiler.compile_context(repo, task["id"], request, 10000) is None
    async with repo.sessions.begin() as session:
        await longterm.validate_in_session(session, task["id"])


async def test_ten_short_constraints_fit_6000_bytes_with_complete_recent_turns(repo, monkeypatch):
    request = ResearchRequest(topic="请记得本会话标记 message-10")
    task = await repo.create_task(request, "demo")

    async def context(*args):
        data = conversation_input()
        data["history"] = [
            {
                "turn_id": f"turn-{i}",
                "task_id": f"task-{i}",
                "user": {
                    "id": f"user-{i}",
                    "conversation_id": "conv",
                    "seq": i * 2,
                    "content": f"请记得本会话标记 message-{i}",
                    "artifact_ref": None,
                    "created_at": "2026-12-02T20:00:00+00:00",
                    "role": "user",
                },
                "assistant": {
                    "id": f"assistant-{i}",
                    "content": "明白，这个对话可以继续。",
                    "artifact_ref": None,
                    "role": "assistant",
                },
            }
            for i in range(10)
        ]
        return data

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    result = await context_compiler.compile_context(repo, task["id"], request, 6000)
    assert "message-0" in json.dumps(result, ensure_ascii=False)
    assert result["history"]
    assert len(longterm.canonical(result).encode()) <= 6000


async def test_model_input_manifest_hashes_actual_envelope_without_saving_prompt(repo, monkeypatch):
    task = await repo.create_task(ResearchRequest(topic="trace"), "demo")

    async def context(*args):
        return conversation_input()

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    result = await context_compiler.compile_context(
        repo, task["id"], ResearchRequest(topic="trace"), 10000
    )
    payload = {
        "instructions": "system",
        "input": [{"role": "user", "content": "PRIVATE_PROMPT"}],
        "tools": [],
        "output_schema": {},
    }
    await context_compiler.record_model_input(repo, result["manifest_id"], payload)
    async with repo.sessions() as session:
        row = await session.get(longterm.ContextManifestRow, result["manifest_id"])
        assert row.input_hash == longterm.content_hash(payload)
        assert row.input_bytes == len(longterm.canonical(payload).encode())
        assert row.payload["envelope"]["input_items"] == 1
        assert "PRIVATE_PROMPT" not in json.dumps(row.payload)


async def start_real_turn(repo, content="当前条件 F1=0.81", key="one", conversation_id=None):
    from openthesis.conversation import MessageInput
    from openthesis.conversation_store import accept_message, claim_task, create_conversation

    conv = {"id": conversation_id} if conversation_id else await create_conversation(repo)
    sent = await accept_message(
        repo, conv["id"], MessageInput(content=content, idempotency_key=key), "demo"
    )
    claimed = await claim_task(repo, "compiler-test", 120)
    assert claimed["id"] == sent["task"]["id"]
    return conv, sent


@pytest.mark.parametrize("change", ["memory_revision", "memory_revoke", "context_epoch", "source"])
async def test_changed_dependencies_block_transactional_publication(repo, change):
    from sqlalchemy import update

    from openthesis.conversation_store import ConversationMessageRow, ConversationRow
    from openthesis.domain import TaskStatus
    from openthesis.storage import TaskRow

    conv, sent = await start_real_turn(repo)
    task_id = sent["task"]["id"]
    memory = await longterm.create_memory(repo, {"key": "language", "content": "中文"})
    await context_compiler.compile_context(
        repo, task_id, ResearchRequest(topic="当前条件 F1=0.81"), 6000
    )
    if change.startswith("memory"):
        changes = {"status": "revoked"} if change == "memory_revoke" else {"content": "English"}
        await longterm.revise_memory(repo, memory["id"], 1, changes)
    elif change == "context_epoch":
        async with repo.sessions.begin() as session:
            await session.execute(
                update(ConversationRow)
                .where(ConversationRow.id == conv["id"])
                .values(context_epoch=ConversationRow.context_epoch + 1)
            )
    else:
        async with repo.sessions.begin() as session:
            await session.execute(
                update(ConversationMessageRow)
                .where(ConversationMessageRow.id == sent["message"]["id"])
                .values(content="更正 F1=0.7")
            )
    with pytest.raises(ResearchError, match="失效|变更"):
        await repo.finish(
            task_id,
            "compiler-test",
            TaskStatus.COMPLETED,
            usage={"conversation_reply": {"kind": "acknowledgement", "text": "stale output"}},
        )
    async with repo.sessions() as session:
        task = await session.get(TaskRow, task_id)
        assert task.status == "running"
        assert (
            await session.scalars(
                select(ConversationMessageRow).where(
                    ConversationMessageRow.conversation_id == conv["id"],
                    ConversationMessageRow.role == "assistant",
                )
            )
        ).all() == []


async def test_fresh_checkpoint_persists_then_deletion_scrubs_dependent_versions(repo):
    from openthesis.conversation_store import lifecycle
    from openthesis.domain import TaskStatus

    conv, sent = await start_real_turn(repo, content="不要把10 ms改成10 s")
    task_id = sent["task"]["id"]
    await context_compiler.compile_context(
        repo, task_id, ResearchRequest(topic="不要把10 ms改成10 s"), 6000
    )
    memory = await longterm.create_memory(
        repo,
        {
            "key": "condition",
            "content": "不要把10 ms改成10 s",
            "kind": "project_state",
            "scope": "conversation",
            "scope_id": conv["id"],
            "sources": [longterm.message_source(sent["message"])],
        },
    )
    await repo.finish(
        task_id,
        "compiler-test",
        TaskStatus.COMPLETED,
        usage={"conversation_reply": {"kind": "acknowledgement", "text": "收到"}},
    )
    async with repo.sessions() as session:
        checkpoints = (await session.scalars(select(longterm.ContextCheckpointRow))).all()
        assert len(checkpoints) == 1
        assert checkpoints[0].payload["constraints"][0]["text"] == "不要把10 ms改成10 s"
    await lifecycle(repo, conv["id"], "deleted")
    async with repo.sessions() as session:
        assert (await session.scalars(select(longterm.ContextCheckpointRow))).all() == []
        assert (await session.scalars(select(longterm.ContextManifestRow))).all() == []
        row = await session.get(longterm.MemoryItemRow, (memory["id"], 1))
        assert row.status == "revoked" and row.content == ""


async def test_legacy_report_binding_can_be_followed_and_changed_report_blocks_publish(repo):
    from sqlalchemy import update

    from openthesis.conversation import MessageInput
    from openthesis.conversation_store import accept_message, claim_task, create_conversation
    from openthesis.storage import TaskRow

    request = ResearchRequest(topic="legacy report")
    old = await repo.create_task(request, "demo")
    report = {"summary": "原报告", "claims": [], "coverage": "limited"}
    async with repo.sessions.begin() as session:
        await session.execute(
            update(TaskRow).where(TaskRow.id == old["id"]).values(status="completed", report=report)
        )
    conv = await create_conversation(repo, task_id=old["id"])
    sent = await accept_message(
        repo, conv["id"], MessageInput(content="解释旧报告", idempotency_key="follow"), "demo"
    )
    await claim_task(repo, "compiler-test", 120)
    task_id = sent["task"]["id"]
    result = await context_compiler.compile_context(
        repo, task_id, ResearchRequest(topic="解释旧报告"), 6000
    )
    assert result["artifact_ref"]["report_hash"] == longterm.content_hash(report)
    async with repo.sessions.begin() as session:
        await longterm.validate_in_session(session, task_id)
    async with repo.sessions.begin() as session:
        await session.execute(
            update(TaskRow)
            .where(TaskRow.id == old["id"])
            .values(report={**report, "summary": "corrected"})
        )
    with pytest.raises(ResearchError, match="来源已变更"):
        async with repo.sessions.begin() as session:
            await longterm.validate_in_session(session, task_id)


async def test_fixed_old_artifact_is_valid_but_change_after_any_manifest_blocks(repo, monkeypatch):
    from openthesis.workspace_storage import WorkspaceHeadRow, WorkspaceVersionRow

    conv, sent = await start_real_turn(repo)
    task_id = sent["task"]["id"]
    source = await repo.create_task(ResearchRequest(topic="source artifact"), "demo")
    source_id = source["id"]
    async with repo.sessions.begin() as session:
        for revision in (1, 2, 3):
            payload = {"revision": revision}
            session.add(
                WorkspaceVersionRow(
                    task_id=source_id,
                    revision=revision,
                    payload=payload,
                    payload_hash=longterm.content_hash(payload),
                    reason="test",
                )
            )
        await session.flush()
        session.add(
            WorkspaceHeadRow(
                task_id=source_id, revision=2, payload_hash=longterm.content_hash({"revision": 2})
            )
        )
    real = await context_compiler.load_task_context(repo, task_id)
    real["artifact_ref"] = {
        "task_id": source_id,
        "revision": 1,
        "payload_hash": longterm.content_hash({"revision": 1}),
    }

    async def context(*args):
        return real

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    await context_compiler.compile_context(
        repo, task_id, ResearchRequest(topic="当前条件 F1=0.81"), 6000
    )
    async with repo.sessions.begin() as session:
        await longterm.validate_in_session(session, task_id)
        head = await session.get(WorkspaceHeadRow, source_id)
        head.revision, head.payload_hash = 3, longterm.content_hash({"revision": 3})
    await context_compiler.compile_context(
        repo, task_id, ResearchRequest(topic="当前条件 F1=0.81"), 6000
    )
    with pytest.raises(ResearchError, match="产物已更新"):
        async with repo.sessions.begin() as session:
            await longterm.validate_in_session(session, task_id)


async def test_manifest_exchange_completion_usage_is_idempotent(repo, monkeypatch):
    import asyncio

    task = await repo.create_task(ResearchRequest(topic="usage"), "demo")
    await repo.claim("compiler-test", 120)

    async def context(*args):
        return conversation_input()

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    compiled = await context_compiler.compile_context(
        repo, task["id"], ResearchRequest(topic="usage"), 6000
    )
    manifest_id = compiled["manifest_id"]
    await context_compiler.record_model_input(repo, manifest_id, {"input": [], "tools": []})
    await context_compiler.record_model_usage(repo, manifest_id, None, state="started")
    outcomes = await asyncio.gather(
        *[
            context_compiler.record_model_usage(
                repo,
                manifest_id,
                {
                    "input_tokens": 12,
                    "output_tokens": 8,
                    "total_tokens": 20,
                    "raw_response": "PRIVATE",
                },
            )
            for _ in range(2)
        ]
    )
    assert sorted(outcomes) == [False, True]
    await context_compiler.mark_unresolved_usage(repo, task["id"])
    async with repo.sessions() as session:
        row = await session.get(longterm.ContextManifestRow, manifest_id)
        assert row.payload["exchange"]["state"] == "completed"
        assert row.payload["exchange"]["usage"]["total_tokens"] == 20
        assert "PRIVATE" not in json.dumps(row.payload)
        from openthesis.storage import TaskRow

        task_row = await session.get(TaskRow, task["id"])
        assert task_row.model_tokens_used == 20


async def test_timeout_marks_started_exchange_usage_unknown(repo, monkeypatch):
    task = await repo.create_task(ResearchRequest(topic="timeout"), "demo")
    await repo.claim("compiler-test", 120)

    async def context(*args):
        return conversation_input()

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    compiled = await context_compiler.compile_context(
        repo, task["id"], ResearchRequest(topic="timeout"), 6000
    )
    await context_compiler.record_model_usage(repo, compiled["manifest_id"], None, state="started")
    await context_compiler.mark_unresolved_usage(repo, task["id"])
    async with repo.sessions() as session:
        row = await session.get(longterm.ContextManifestRow, compiled["manifest_id"])
        assert row.payload["exchange"]["state"] == "unknown_usage"
        assert row.payload["exchange"]["transport_attempts"] == "unknown"


async def test_takeover_marks_prior_started_usage_unknown_once_in_claim_transaction(
    repo, monkeypatch
):
    from openthesis.storage import TaskRow

    task = await repo.create_task(ResearchRequest(topic="crash"), "demo")
    await repo.claim("compiler-test", 120)

    async def context(*args):
        return conversation_input()

    monkeypatch.setattr(context_compiler, "load_task_context", context)
    started = await context_compiler.compile_context(
        repo, task["id"], ResearchRequest(topic="crash"), 6000
    )
    prepared = await context_compiler.compile_context(
        repo, task["id"], ResearchRequest(topic="crash"), 6000
    )
    await context_compiler.record_model_usage(repo, started["manifest_id"], None, state="started")
    async with repo.sessions.begin() as session:
        row = await session.get(TaskRow, task["id"])
        row.attempts = 2
        await session.flush()
        assert await context_compiler.mark_prior_attempts_in_session(session, task["id"], 2) == 1
        assert await context_compiler.mark_prior_attempts_in_session(session, task["id"], 2) == 0
    async with repo.sessions() as session:
        old = await session.get(longterm.ContextManifestRow, started["manifest_id"])
        unused = await session.get(longterm.ContextManifestRow, prepared["manifest_id"])
        row = await session.get(TaskRow, task["id"])
        assert old.payload["exchange"]["state"] == "unknown_usage"
        assert unused.payload["exchange"]["state"] == "prepared"
        assert row.usage["unknown_model_requests"] == 1
