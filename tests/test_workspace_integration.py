import json
import time
from typing import Any

from agents import ModelResponse
from fastapi.testclient import TestClient

from openthesis.api import create_app
from openthesis.domain import Evidence, Paper
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from tests.test_api import make_settings
from tests.test_sdk_engine import ScriptedModel
from tests.test_semantic_review import AssessmentModel


class ReadingModel(ScriptedModel):
    async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
        result = await super().get_response(*args, **kwargs)
        if self.calls > 1:
            data = json.loads(result.output[0].content[0].text)
            data["reading"] = {
                "readcards": [
                    {
                        "paper_id": "p1",
                        "method": {
                            "status": "present",
                            "claim_indexes": [0],
                            "reason": "",
                        },
                    }
                ]
            }
            data["question_answers"] = [{"subquestion_id": "q1", "claim_indexes": [0], "gaps": []}]
            result.output[0].content[0].text = json.dumps(data)
        return result


def test_structured_sdk_task_publishes_workspace_and_semantics_in_same_budget(
    tmp_path: Any,
) -> None:
    import httpx

    settings = make_settings(tmp_path)

    class SeededEngine(SDKResearchEngine):
        async def run(self, task_id: str, owner: str, request: Any, repo: Any) -> Any:
            await repo.save_paper(
                task_id,
                owner,
                Paper(
                    id="p1",
                    title="Synthetic paper",
                    abstract="",
                    url="synthetic://paper",
                    pdf_url="synthetic://paper",
                ),
            )
            await repo.save_evidence(
                task_id,
                owner,
                [
                    Evidence(
                        id="e1",
                        paper_id="p1",
                        title="Synthetic paper",
                        source_url="synthetic://paper",
                        page=1,
                        text="The method uses persistent checkpoints.",
                        snapshot_sha256="a" * 64,
                        parser_version="synthetic:1",
                    ).with_hash()
                ],
            )
            return await super().run(task_id, owner, request, repo)

    with TestClient(
        create_app(
            settings,
            engine=SeededEngine(
                settings,
                ArxivClient(httpx.AsyncClient()),
                KnowledgeService(),
                model_override=ReadingModel(),
                semantic_model_override=AssessmentModel(),
                frozen=True,
            ),
        ),
        base_url="http://127.0.0.1",
    ) as client:
        task_id = client.post(
            "/api/tasks",
            json={
                "topic": "How is state preserved?",
                "structured_reading": True,
                "semantic_review": True,
                "subquestions": ["How is state preserved?"],
                "max_turns": 6,
            },
        ).json()["id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            task = client.get(f"/api/tasks/{task_id}").json()
            if task["status"] not in {"queued", "running"}:
                break
            time.sleep(0.02)
        assert task["status"] == "partial", task.get("error")
        response = client.get(f"/api/tasks/{task_id}/workspace")
        assert response.status_code == 200, response.text
        document = response.json()
        assert document["revision"] == 1
        payload = document["payload"]
        assert payload["readcards"][0]["method"]["claim_ids"] == ["c0001"]
        assert payload["plan"]["subquestions"][0]["status"] == "answer_candidate"
        assert payload["semantic_review"]["status"] == "assessed"
        assert payload["claims"][0]["review_status"] == "unreviewed"
        assert task["usage"]["model_requests"] == 3
        export_path = f"/api/tasks/{task_id}/report.md"
        original_export = client.get(export_path + "?revision=1")
        assert original_export.status_code == 200, original_export.text
        assert "工作台版本：1" in original_export.text
        assert "实验条件" in original_export.text and "原子主张与核查" in original_export.text
        corrected = client.post(
            f"/api/tasks/{task_id}/workspace/review",
            json={
                "expected_revision": 1,
                "claim_id": "c0001",
                "reviewer": "Synthetic reviewer",
                "decision": "corrected",
                "checked_scope": "Fixture page only",
                "reason": "Synthetic integration check",
                "statement": "A narrower corrected fixture statement.",
            },
        )
        assert corrected.status_code == 200, corrected.text
        assert client.get(export_path + "?revision=1").text == original_export.text
        assert "A narrower corrected fixture statement." in client.get(export_path).text
        assert client.get(export_path + "?revision=999").status_code == 404
