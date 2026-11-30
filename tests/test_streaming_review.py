import asyncio
import json
from hashlib import sha256

import httpx
import pytest
from fastapi.testclient import TestClient
from openai.types.responses import ResponseFunctionToolCall

from openthesis.api import create_app
from openthesis.config import Settings
from openthesis.domain import (
    Evidence,
    Report,
    ResearchError,
    ResearchRequest,
    enforce_input_coverage,
)
from openthesis.knowledge import KnowledgeService
from openthesis.research.context import directory_view, select_context, workspace
from openthesis.research.documents import save_upload, task_pdf_path, validate_inputs
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from tests.test_api import make_settings
from tests.test_sdk_engine import ScriptedModel
from tests.test_sources import write_pdf


async def test_cancelling_streamed_engine_closes_inflight_model_stream(tmp_path):
    started, closed = asyncio.Event(), asyncio.Event()

    class SlowModel(ScriptedModel):
        async def stream_response(self, *args, **kwargs):
            try:
                started.set()
                await asyncio.Event().wait()
                yield  # pragma: no cover
            finally:
                closed.set()

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/cancel-stream.db")
    await repo.initialize()
    request = ResearchRequest(topic="stream cancellation")
    task = await repo.create_task(request, "live")
    await repo.claim("cancel", 60)
    async with httpx.AsyncClient() as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None),
            ArxivClient(http),
            KnowledgeService(),
            model_override=SlowModel(),
        )
        running = asyncio.create_task(engine.run(task["id"], "cancel", request, repo))
        await asyncio.wait_for(started.wait(), 3)
        await repo.cancel(task["id"])
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        await asyncio.wait_for(closed.wait(), 3)
    assert (await repo.get_task(task["id"]))["status"] == "cancelled"
    await repo.close()


def test_commentary_and_multiple_reasoning_items_form_one_atomic_exchange():
    items = [
        {"role": "user", "content": "q"},
        {"type": "reasoning", "id": "r1", "encrypted_content": "x" * 1000},
        {"type": "message", "role": "assistant", "phase": "commentary", "content": "working"},
        {"type": "reasoning", "id": "r2", "summary": []},
        {"type": "function_call", "call_id": "c", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "c", "output": "excerpt"},
    ]
    with pytest.raises(ResearchError):
        select_context(items, "workspace", "system", [], {}, 800)
    result, _ = select_context(items, "workspace", "system", [], {}, 4000)
    assert len(result) == len(items)


def test_directory_respects_small_budget_and_returns_actual_next_offset():
    refs = [
        {
            "evidence_id": "x" * 24,
            "paper_id": "upload-" + "a" * 64,
            "page": i,
            "title": "长标题" * 20,
            "source_kind": "pdf",
        }
        for i in range(13)
    ]
    packed = directory_view(refs, 10, 2000)
    result = json.loads(packed)
    assert len(packed.encode()) <= 2000
    assert result["next_offset"] == 10 + len(result["evidence"])
    assert 0 < len(result["evidence"]) < 12


def test_ignoring_user_paper_limits_coverage_and_explains_gap():
    evidence = Evidence(
        id="other",
        paper_id="other-paper",
        title="other",
        source_url="https://arxiv.org/abs/2210.03629",
        page=1,
        text="A method description.",
    )
    report = Report(
        summary="other",
        coverage="sufficient",
        claims=[
            {"statement": "other", "evidence_ids": ["other"], "supporting_quotes": [evidence.text]}
        ],
    )
    guarded = enforce_input_coverage(report, [evidence], {"requested-paper"})
    assert guarded.coverage == "limited" and "requested-paper" in guarded.open_questions[0]


def test_negative_resume_header_is_rejected(tmp_path):
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        task_id = client.post("/api/tasks", json={"topic": "stream demo"}).json()["id"]
        assert (
            client.get(f"/api/tasks/{task_id}/stream", headers={"Last-Event-ID": "-1"}).status_code
            == 422
        )


async def test_wrong_uploaded_task_snapshot_is_rejected_before_evidence_commit(tmp_path):
    source = tmp_path / "source.pdf"
    write_pdf(source)
    settings = Settings(_env_file=None, artifact_dir=tmp_path / "papers")

    async def chunks():
        yield source.read_bytes()

    upload = await save_upload(chunks(), settings)
    request = ResearchRequest(topic="uploaded input", document_ids=[upload["document_id"]])
    paper = (await validate_inputs(request, settings))[0]
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/tamper.db")
    await repo.initialize()
    task = await repo.create_task(request, "live")
    await repo.claim("test", 60)
    path = task_pdf_path(settings, task["id"], paper)
    path.parent.mkdir(parents=True)
    path.write_bytes(source.read_bytes() + b"\n%changed-task-snapshot")
    evidence_id = sha256(f"{paper.id}:1:Synthetic paper evidence.".encode()).hexdigest()[:24]
    model = ScriptedModel(
        evidence_id,
        [
            ResponseFunctionToolCall(
                type="function_call",
                id="f",
                call_id="c",
                name="read_paper",
                arguments=json.dumps({"paper_id": paper.id, "reason": "methods"}),
            )
        ],
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as http:
        with pytest.raises(ResearchError, match="引用校验"):
            await SDKResearchEngine(
                settings, ArxivClient(http), KnowledgeService(), model_override=model
            ).run(task["id"], "test", request, repo)
    assert not await repo.evidence(task["id"])
    root = json.loads(await workspace(repo, task["id"], request, 12000))
    assert paper.id in root["user_input_paper_ids"]
    await repo.close()
