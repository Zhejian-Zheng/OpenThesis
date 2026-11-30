import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from openthesis.domain import Evidence, LeaseLost, MemoryInput, ResearchRequest, TaskStatus
from openthesis.storage import Repository


@pytest.fixture
async def repo(tmp_path):
    store = Repository(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    await store.initialize()
    yield store
    await store.close()


async def test_cancelled_task_rejects_late_result(repo):
    task = await repo.create_task(ResearchRequest(topic="agent memory"), "demo")
    claimed = await repo.claim("worker-a", 60)
    assert claimed["id"] == task["id"]
    assert await repo.cancel(task["id"])
    with pytest.raises(LeaseLost):
        await repo.finish(task["id"], "worker-a", TaskStatus.COMPLETED, report={"summary": "late"})
    assert (await repo.get_task(task["id"]))["status"] == "cancelled"


async def test_expired_lease_can_be_claimed_but_old_worker_cannot_finish(repo):
    task = await repo.create_task(ResearchRequest(topic="agent memory"), "demo")
    now = datetime.now(UTC)
    assert await repo.claim("old", 1, now=now)
    assert await repo.claim("new", 60, now=now + timedelta(seconds=2))
    with pytest.raises(LeaseLost):
        await repo.finish(task["id"], "old", TaskStatus.FAILED, error="old result")
    await repo.finish(
        task["id"],
        "new",
        TaskStatus.COMPLETED,
        report={"summary": "new"},
        now=now + timedelta(seconds=2),
    )
    assert (await repo.get_task(task["id"]))["attempts"] == 2


async def test_memory_update_and_delete_are_explicit(repo):
    await repo.put_memory(MemoryInput(key="language", content="English"))
    await repo.put_memory(MemoryInput(key="language", content="中文"))
    assert [m["content"] for m in await repo.list_memories()] == ["中文"]
    assert await repo.delete_memory("language")
    assert await repo.list_memories() == []


async def test_concurrent_claims_have_one_winner_and_respect_mode(repo):
    await repo.create_task(ResearchRequest(topic="test"), "demo")
    assert await repo.claim("wrong-mode", 60, mode="live") is None
    outcomes = await asyncio.gather(repo.claim("a", 60), repo.claim("b", 60))
    assert sum(result is not None for result in outcomes) == 1


async def test_manual_retry_starts_new_budget_but_keeps_original_evidence(repo):
    task = await repo.create_task(ResearchRequest(topic="test"), "live")
    await repo.claim("old", 60)
    await repo.consume_tool(task["id"], "old", 3, "evidence", "test")
    await repo.consume_model(task["id"], "old", 3)
    await repo.record_model_tokens(task["id"], "old", 50)
    await repo.save_evidence(
        task["id"],
        "old",
        [
            Evidence(
                id="e1",
                paper_id="p1",
                title="Test",
                source_url="demo://test",
                page=1,
                text="Synthetic original evidence.",
            )
        ],
    )
    await repo.finish(task["id"], "old", TaskStatus.FAILED, error="test")
    assert (await repo.get_task(task["id"]))["usage"]["total_tokens"] == 50
    assert await repo.retry(task["id"])
    retried = await repo.get_task(task["id"])
    assert retried["budget_deadline"] is None
    assert retried["usage"]["tool_calls"] == 0
    assert retried["usage"]["model_requests"] == 0
    assert (await repo.evidence(task["id"]))[0].id == "e1"
