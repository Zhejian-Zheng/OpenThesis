from hashlib import sha256

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update

from openthesis import longterm
from openthesis.domain import Evidence, MemoryInput, ResearchRequest
from openthesis.memory_api import register_memory_routes
from openthesis.storage import MemoryRow, Repository


@pytest.fixture
async def repo(tmp_path):
    value = Repository(f"sqlite+aiosqlite:///{tmp_path}/memory.db")
    await value.initialize()
    yield value
    await value.close()


async def test_scope_revision_and_revocation_are_authoritative(repo):
    global_item = await longterm.create_memory(
        repo, {"key": "language", "content": "请用中文", "scope": "global", "kind": "profile"}
    )
    scoped = await longterm.create_memory(
        repo,
        {
            "key": "metric",
            "content": "只比较 F1，不使用 accuracy",
            "scope": "topic",
            "scope_id": "topic-a",
            "kind": "project_state",
        },
    )
    items = await longterm.recall_memories(repo, query="F1 metric", topic_id="topic-b")
    assert scoped["id"] not in {item["id"] for item in items}
    items = await longterm.recall_memories(repo, query="F1 metric", topic_id="topic-a")
    assert scoped["id"] in {item["id"] for item in items}
    assert global_item["id"] in {item["id"] for item in items}
    revised = await longterm.revise_memory(repo, scoped["id"], 1, {"content": "只比较 F1=0.8"})
    assert revised["revision"] == 2
    with pytest.raises(longterm.MemoryConflict):
        await longterm.revise_memory(repo, scoped["id"], 1, {"content": "stale"})
    await longterm.revise_memory(repo, scoped["id"], 2, {"status": "revoked"})
    assert scoped["id"] not in {
        item["id"] for item in await longterm.recall_memories(repo, query="F1", topic_id="topic-a")
    }
    async with repo.sessions() as session:
        rows = (
            await session.scalars(
                select(longterm.MemoryItemRow).where(longterm.MemoryItemRow.id == scoped["id"])
            )
        ).all()
    assert [row.revision for row in rows] == [1, 2, 3]
    assert rows[0].content == "只比较 F1，不使用 accuracy"


async def test_candidate_and_tampered_task_scoped_sources_never_become_facts(repo):
    task = await repo.create_task(ResearchRequest(topic="metric"), "demo")
    await repo.claim("memory-test", 60)
    evidence = Evidence(
        id="e1",
        paper_id="p",
        title="metric",
        source_url="https://e.test",
        page=1,
        text="F1 evidence with immutable source",
    ).with_hash()
    await repo.save_evidence(task["id"], "memory-test", [evidence])
    source = {
        "kind": "evidence",
        "task_id": task["id"],
        "evidence_id": "e1",
        "content_hash": evidence.content_hash,
    }
    item = await longterm.create_memory(
        repo,
        {
            "key": "F1",
            "content": "metric F1",
            "kind": "research_asset",
            "scope": "topic",
            "scope_id": "a",
            "origin": "machine_derived",
            "sources": [source],
        },
    )
    assert item["status"] == "candidate"
    assert await longterm.recall_memories(repo, query="F1", topic_id="a") == []
    with pytest.raises(ValueError):
        await longterm.create_memory(
            repo,
            {
                "key": "F1",
                "content": "fake",
                "kind": "research_asset",
                "scope": "topic",
                "scope_id": "a",
                "sources": [{**source, "content_hash": sha256(b"other").hexdigest()}],
            },
        )
    with pytest.raises(ValueError):
        await longterm.create_memory(
            repo, {"key": "F1", "content": "fact", "kind": "research_asset", "scope": "global"}
        )


async def test_legacy_profiles_round_trip_and_can_be_revoked_without_resurrection(repo):
    await repo.put_memory(MemoryInput(key="language", content="中文，不删旧记录"))
    first = await longterm.list_memories(repo)
    second = await longterm.list_memories(repo)
    assert len(first) == len(second) == 1
    assert first[0]["origin"] == "legacy_user_confirmed"
    await longterm.revise_memory(repo, first[0]["id"], 1, {"status": "revoked"})
    assert await longterm.recall_memories(repo, query="language") == []
    assert await repo.list_memories() == []
    async with repo.sessions() as session:
        assert (await session.get(MemoryRow, "language")).content == "中文，不删旧记录"


async def test_memory_api_conflict_and_invalid_input_have_clean_errors(repo):
    app = FastAPI()
    app.state.repo = repo
    register_memory_routes(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        created = await c.post(
            "/api/longterm-memories", json={"key": "language", "content": "中文"}
        )
        assert created.status_code == 201
        item = created.json()
        listed = await c.get("/api/longterm-memories", params={"scope": "global"})
        assert listed.json()["memories"][0]["id"] == item["id"]
        assert (
            await c.post(
                f"/api/longterm-memories/{item['id']}/revoke", json={"expected_revision": 1}
            )
        ).status_code == 200
        assert (
            await c.post(
                f"/api/longterm-memories/{item['id']}/revoke", json={"expected_revision": 1}
            )
        ).status_code == 409
        assert (
            await c.post(
                "/api/longterm-memories", json={"key": "x", "content": "x", "scope": "topic"}
            )
        ).status_code == 422


async def test_legacy_updates_are_versioned_but_passive_import_never_revives_revoke(repo):
    await repo.put_memory(MemoryInput(key="language", content="中文"))
    original = (await longterm.list_memories(repo))[0]
    await repo.put_memory(MemoryInput(key="language", content="English"))
    imported = (await longterm.recall_memories(repo, query="language"))[0]
    assert imported["content"] == "English" and imported["revision"] == 2
    await longterm.revise_memory(repo, original["id"], 2, {"status": "revoked"})
    # A passive raw legacy update is not an explicit PUT through either API.
    async with repo.sessions.begin() as session:
        await session.execute(
            update(MemoryRow).where(MemoryRow.key == "language").values(content="中文 again")
        )
    assert await longterm.recall_memories(repo, query="language") == []


async def test_explicit_confirmation_does_not_forge_human_review(repo):
    from openthesis.conversation_store import create_conversation

    conversation = await create_conversation(repo)
    item = await longterm.create_memory(
        repo,
        {
            "key": "format",
            "content": "请用表格",
            "kind": "profile",
            "scope": "conversation",
            "scope_id": conversation["id"],
            "origin": "machine_derived",
        },
    )
    confirmed = await longterm.revise_memory(repo, item["id"], 1, {"status": "active"})
    assert confirmed["origin"] == "user_declared"
    assert confirmed["status"] == "active"


async def test_unrelated_global_profile_does_not_displace_relevant_memory(repo):
    await longterm.create_memory(repo, {"key": "hometown", "content": "somewhere"})
    await longterm.create_memory(repo, {"key": "language", "content": "中文"})
    items = await longterm.recall_memories(repo, query="Compare the F1 metric")
    assert [item["key"] for item in items] == ["language"]


async def test_explicit_legacy_put_reactivates_same_canonical_id_atomically(repo):
    item = await longterm.create_memory(repo, {"key": "language", "content": "中文"})
    await longterm.revise_memory(repo, item["id"], 1, {"status": "revoked"})
    await longterm.put_legacy_memory(repo, MemoryInput(key="language", content="English"))
    effective = await longterm.list_legacy_memories(repo)
    assert effective[0]["content"] == "English"
    canonical = (await longterm.list_memories(repo, scope="global"))[0]
    assert canonical["id"] == item["id"] and canonical["revision"] == 3
    assert canonical["origin"] == "legacy_user_confirmed"
    async with repo.sessions() as session:
        raw = await session.get(MemoryRow, "language")
        assert raw.content == canonical["content"]


async def test_legacy_delete_revokes_new_api_global_memory_and_effective_old_list(repo):
    item = await longterm.create_memory(repo, {"key": "format", "content": "表格"})
    assert await longterm.delete_legacy_memory(repo, "format")
    assert not await longterm.delete_legacy_memory(repo, "format")
    assert await longterm.list_legacy_memories(repo) == []
    revised = (await longterm.list_memories(repo, scope="global"))[0]
    assert revised["id"] == item["id"] and revised["revision"] == 2
    assert revised["status"] == "revoked"


async def test_new_panel_revoke_preserves_raw_legacy_but_hides_effective_old_view(repo):
    await longterm.put_legacy_memory(repo, MemoryInput(key="language", content="中文"))
    canonical = (await longterm.list_memories(repo))[0]
    await longterm.revise_memory(repo, canonical["id"], 1, {"status": "revoked"})
    assert await longterm.list_legacy_memories(repo) == []
    async with repo.sessions() as session:
        assert (await session.get(MemoryRow, "language")).content == "中文"
    assert await longterm.recall_memories(repo, query="language") == []


@pytest.mark.parametrize("kind", ["evidence", "artifact", "legacy_report"])
async def test_deleted_task_sources_cannot_be_reintroduced_as_active_memory(repo, kind):
    from openthesis.conversation_store import create_conversation, lifecycle
    from openthesis.storage import EvidenceRow, TaskRow
    from openthesis.workspace_storage import WorkspaceHeadRow, WorkspaceVersionRow

    task = await repo.create_task(ResearchRequest(topic="private source"), "demo")
    payload = {"claims": [], "summary": "deleted private source"}
    evidence = Evidence(
        id="e1",
        paper_id="p",
        title="private",
        page=1,
        source_url="https://test.invalid",
        text="deleted evidence",
    ).with_hash()
    async with repo.sessions.begin() as session:
        await session.execute(
            update(TaskRow)
            .where(TaskRow.id == task["id"])
            .values(status="completed", report=payload)
        )
        session.add(
            EvidenceRow(task_id=task["id"], evidence_id="e1", payload=evidence.model_dump())
        )
        session.add(
            WorkspaceVersionRow(
                task_id=task["id"],
                revision=1,
                payload=payload,
                payload_hash=longterm.content_hash(payload),
                reason="test",
            )
        )
        await session.flush()
        session.add(
            WorkspaceHeadRow(
                task_id=task["id"], revision=1, payload_hash=longterm.content_hash(payload)
            )
        )
    deleted = await create_conversation(repo, task_id=task["id"])
    await lifecycle(repo, deleted["id"], "deleted")
    live = await create_conversation(repo)
    source = {
        "evidence": {
            "kind": "evidence",
            "task_id": task["id"],
            "evidence_id": "e1",
            "content_hash": evidence.content_hash,
        },
        "artifact": {
            "kind": "artifact",
            "task_id": task["id"],
            "revision": 1,
            "payload_hash": longterm.content_hash(payload),
        },
        "legacy_report": {
            "kind": "legacy_report",
            "task_id": task["id"],
            "report_hash": longterm.content_hash(payload),
        },
    }[kind]
    async with repo.sessions() as session:
        assert not await longterm.validate_source(session, source)
    with pytest.raises(ValueError, match="来源"):
        await longterm.create_memory(
            repo,
            {
                "key": "resurrection",
                "content": "private source",
                "kind": "research_asset",
                "scope": "conversation",
                "scope_id": live["id"],
                "sources": [source],
            },
        )


async def test_missing_and_deleted_conversation_memory_scopes_are_rejected(repo):
    from openthesis.conversation_store import create_conversation, lifecycle

    conv = await create_conversation(repo)
    await lifecycle(repo, conv["id"], "deleted")
    for conversation_id in ("missing", conv["id"]):
        with pytest.raises(ValueError, match="会话"):
            await longterm.create_memory(
                repo,
                {
                    "key": "language",
                    "content": "中文",
                    "kind": "profile",
                    "scope": "conversation",
                    "scope_id": conversation_id,
                },
            )
