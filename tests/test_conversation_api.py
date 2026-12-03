"""HTTP validation against an isolated database; no worker, model or network calls."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from openthesis.config import Settings
from openthesis.conversation_api import register_conversation_routes
from openthesis.domain import ResearchError, ResearchRequest
from openthesis.storage import Repository


@pytest.fixture
async def client(tmp_path: Any) -> AsyncIterator[httpx.AsyncClient]:
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/conversation-api.db")
    await repo.initialize()
    app = FastAPI()
    app.state.repo = repo
    app.state.settings = Settings(
        _env_file=None,
        mode="live",
        openai_api_key=None,
        database_url=repo.url,
        artifact_dir=tmp_path / "papers",
    )
    app.state.live_ready = True
    register_conversation_routes(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as http:
        http.conversation_app = app
        yield http
    await repo.close()


async def new(client: httpx.AsyncClient) -> str:
    response = await client.post("/api/conversations", json={})
    assert response.status_code == 201
    return response.json()["id"]


async def post(client: httpx.AsyncClient, identifier: str, **kwargs: Any) -> httpx.Response:
    return await client.post(
        f"/api/conversations/{identifier}/messages",
        json={"content": "question", "idempotency_key": "key", **kwargs},
    )


async def test_validation_and_live_readiness_do_not_enqueue_invalid_inputs(
    client: httpx.AsyncClient,
) -> None:
    identifier = await new(client)
    assert (await post(client, identifier, request={"topic": "different"})).status_code == 422
    assert (await post(client, identifier, unrecognized=True)).status_code == 422
    assert (await post(client, identifier, content=" ")).status_code == 422
    assert (
        await post(client, identifier, artifact_ref={"task_id": "not-a-uuid"})
    ).status_code == 422
    assert (
        await post(client, identifier, request={"topic": "question", "document_ids": ["a" * 64]})
    ).status_code == 422
    assert (
        await post(
            client,
            identifier,
            request={"topic": "question", "paper_urls": ["https://untrusted.invalid/paper.pdf"]},
        )
    ).status_code == 422
    client.conversation_app.state.live_ready = False
    assert (await post(client, identifier)).status_code == 503
    state = (await client.get(f"/api/conversations/{identifier}")).json()
    assert state["messages"] == state["turns"] == state["tasks"] == []


async def test_duplicate_post_returns_accepted_task_even_if_input_was_removed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    async def inputs(request: ResearchRequest, settings: Settings) -> list[Any]:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise ResearchError("input removed")
        return []

    monkeypatch.setattr("openthesis.conversation_store.validate_inputs", inputs)
    identifier = await new(client)
    body = {"request": {"topic": "question", "document_ids": ["a" * 64]}}
    first = await post(client, identifier, **body)
    replay = await post(client, identifier, **body)
    assert first.status_code == replay.status_code == 202
    assert first.json()["task"]["id"] == replay.json()["task"]["id"]
    assert calls == 1
    conflict = await post(client, identifier, content="changed")
    assert conflict.status_code == 409


async def test_source_policy_requires_explicit_permission_for_followup_urls(
    client: httpx.AsyncClient,
) -> None:
    identifier = await new(client)
    url = "https://arxiv.org/abs/2401.00001"
    created = await post(client, identifier, content=url)
    assert created.status_code == 202
    assert created.json()["task"]["request"]["topic"] == url
    assert created.json()["task"]["request"]["paper_urls"] == [url]
    blocked = await post(client, identifier, content=url, idempotency_key="next")
    assert blocked.status_code == 409
    allowed = await post(
        client,
        identifier,
        content=url,
        idempotency_key="next",
        source_policy="allow_new",
        request={"topic": url, "allow_cloud_knowledge": True},
    )
    assert allowed.status_code == 202
    request = allowed.json()["task"]["request"]
    assert request["source_scope"] == "open" and request["allow_cloud_knowledge"]
    default = await post(client, identifier, content="explain", idempotency_key="third")
    assert default.status_code == 202
    request = default.json()["task"]["request"]
    assert request["source_scope"] == "frozen" and not request["allow_cloud_knowledge"]


async def test_archive_restore_cancel_and_pagination_remain_consistent(
    client: httpx.AsyncClient,
) -> None:
    identifier = await new(client)
    accepted = (await post(client, identifier)).json()
    await post(client, identifier, content="second", idempotency_key="second")
    first = (await client.get(f"/api/conversations/{identifier}/messages?limit=1")).json()
    second = (
        await client.get(f"/api/conversations/{identifier}/messages?after={first['next_after']}")
    ).json()
    assert len(first["messages"]) == len(second["messages"]) == 1
    assert first["messages"][0]["id"] != second["messages"][0]["id"]
    assert first["event_cursor"] == second["event_cursor"]
    turn_id = accepted["turn"]["id"]
    assert (
        await client.post(f"/api/conversations/{identifier}/turns/{uuid4()}/cancel")
    ).status_code == 404
    response = await client.post(f"/api/conversations/{identifier}/turns/{turn_id}/cancel")
    assert response.json()["cancelled"] is True
    assert response.json()["task"]["status"] == "cancelled"
    assert (await client.post(f"/api/conversations/{identifier}/archive")).json()[
        "status"
    ] == "archived"
    assert (await post(client, identifier, idempotency_key="third")).status_code == 409
    assert (await client.post(f"/api/conversations/{identifier}/restore")).json()[
        "status"
    ] == "open"
    assert (await post(client, identifier, idempotency_key="third")).status_code == 202
    assert (await client.delete(f"/api/conversations/{identifier}")).status_code == 200
    assert (await client.get(f"/api/conversations/{identifier}")).status_code == 404
    assert (await client.get("/api/conversations")).json() == {"conversations": []}


@pytest.mark.parametrize("raw", ["-1", "not-number", "9" * 20, "9223372036854775808", "１２"])
async def test_invalid_event_cursor_rejected_before_streaming(
    client: httpx.AsyncClient, raw: str
) -> None:
    identifier = await new(client)
    response = await client.get(f"/api/conversations/{identifier}/stream?after={raw}")
    assert response.status_code == 422
