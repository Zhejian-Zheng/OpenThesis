import json
import time
from typing import Any

import httpx
from agents import ModelResponse, Usage
from fastapi.testclient import TestClient
from openai.types.responses import ResponseOutputMessage, ResponseOutputText

from openthesis.api import create_app
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from tests.test_api import make_settings
from tests.test_sdk_engine import ScriptedModel


class ReplyModel(ScriptedModel):
    def __init__(self, reply_text: str = "明白，这个对话可以继续。") -> None:
        super().__init__()
        self.inputs: list[str] = []
        self.reply_text = reply_text

    async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
        self.calls += 1
        self.inputs.append(json.dumps(args[1], ensure_ascii=False))
        assert "persistent research conversation" in args[0]
        text = json.dumps(
            {"reply_kind": "acknowledgement", "reply_text": self.reply_text},
            ensure_ascii=False,
        )
        return ModelResponse(
            output=[
                ResponseOutputMessage(
                    id=f"reply-{self.calls}",
                    type="message",
                    status="completed",
                    role="assistant",
                    content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
                )
            ],
            usage=Usage(requests=1, input_tokens=10, output_tokens=10, total_tokens=20),
            response_id=None,
        )


def wait_task(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] not in {"queued", "running"}:
            return task
        time.sleep(0.01)
    raise AssertionError("Conversation task did not finish")


def test_ten_sdk_turns_keep_one_conversation_and_do_not_fabricate_reports(tmp_path: Any) -> None:
    settings = make_settings(tmp_path)
    model = ReplyModel()
    http = httpx.AsyncClient()
    try:
        engine = SDKResearchEngine(
            settings, ArxivClient(http), KnowledgeService(), model_override=model
        )
        with TestClient(create_app(settings, engine=engine), base_url="http://127.0.0.1") as client:
            created = client.post("/api/conversations", json={"title": "Ongoing research"})
            assert created.status_code == 201, created.text
            conversation_id = created.json()["id"]
            for index in range(10):
                sent = client.post(
                    f"/api/conversations/{conversation_id}/messages",
                    json={
                        "content": f"请记得本会话标记 message-{index}",
                        "idempotency_key": f"turn-{index}",
                        "request": {
                            "topic": f"请记得本会话标记 message-{index}",
                            "max_turns": 3,
                            "structured_reading": True,
                        },
                    },
                )
                assert sent.status_code == 202, sent.text
                task = wait_task(client, sent.json()["task"]["id"])
                assert task["status"] == "completed", task.get("error")
                assert task["report"] is None
                assert task["usage"]["model_requests"] == 1
            state = client.get(f"/api/conversations/{conversation_id}").json()
            assert state["conversation"]["status"] == "open"
            assert len(state["messages"]) == 20
            assert len(state["turns"]) == 10
            assert len({turn["task_id"] for turn in state["turns"]}) == 10
            assert "message-0" in model.inputs[-1]
            assert model.calls == 10
    finally:
        # No network requests are made by the scripted SDK model.
        import asyncio

        asyncio.run(http.aclose())


def test_deleted_conversation_hides_legacy_task_and_frozen_content_routes(tmp_path: Any) -> None:
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        conversation_id = client.post(
            "/api/conversations", json={"title": "Private research"}
        ).json()["id"]
        sent = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "content": "Private research question",
                "idempotency_key": "private-first",
                "request": {"topic": "Private research question", "structured_reading": True},
            },
        )
        assert sent.status_code == 202, sent.text
        task_id = sent.json()["task"]["id"]
        assert wait_task(client, task_id)["status"] == "completed"
        assert client.get(f"/api/tasks/{task_id}/workspace").status_code == 200
        assert client.get(f"/api/tasks/{task_id}/report.md").status_code == 200
        deleted = client.delete(f"/api/conversations/{conversation_id}")
        assert deleted.status_code in {200, 204}, deleted.text
        for route in ("", "/report.md", "/evidence", "/workspace", "/workspace/versions/1"):
            response = client.get(f"/api/tasks/{task_id}{route}")
            assert response.status_code == 404, (route, response.text[:100])
        assert all(task["id"] != task_id for task in client.get("/api/tasks").json())


def test_sdk_unverified_fact_in_acknowledgement_is_never_published(tmp_path: Any) -> None:
    settings = make_settings(tmp_path)
    marker = "UNVERIFIED-RESULT-50-PERCENT"
    model = ReplyModel(f"The method improves accuracy by 50%. {marker}")
    http = httpx.AsyncClient()
    try:
        engine = SDKResearchEngine(
            settings, ArxivClient(http), KnowledgeService(), model_override=model
        )
        with TestClient(create_app(settings, engine=engine), base_url="http://127.0.0.1") as client:
            conversation_id = client.post("/api/conversations", json={}).json()["id"]
            sent = client.post(
                f"/api/conversations/{conversation_id}/messages",
                json={"content": "Confirm receipt", "idempotency_key": "confirmation"},
            )
            assert sent.status_code == 202, sent.text
            task_id = sent.json()["task"]["id"]
            task = wait_task(client, task_id)
            assert task["status"] == "completed", task.get("error")
            state = client.get(f"/api/conversations/{conversation_id}").json()
            events = client.get(f"/api/tasks/{task_id}/events").json()
            assert state["messages"][-1]["kind"] == "acknowledgement"
            assert marker not in json.dumps([task, state, events])
            assert model.calls == 1
    finally:
        import asyncio

        asyncio.run(http.aclose())
