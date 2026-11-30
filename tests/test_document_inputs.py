import json
from hashlib import sha256

import httpx
import pytest
from fastapi.testclient import TestClient
from openai.types.responses import ResponseFunctionToolCall

from openthesis.api import create_app
from openthesis.config import Settings
from openthesis.domain import ResearchError, ResearchRequest
from openthesis.knowledge import KnowledgeService
from openthesis.research.documents import (
    download_paper_pdf,
    paper_from_url,
    save_upload,
    validate_inputs,
)
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from tests.test_api import make_settings
from tests.test_sdk_engine import ScriptedModel
from tests.test_sources import write_pdf


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://arxiv.org/abs/2210.03629v3", "https://arxiv.org/pdf/2210.03629v3"),
        ("https://arxiv.org/pdf/2210.03629v3.pdf", "https://arxiv.org/pdf/2210.03629v3"),
        (
            "https://openreview.net/forum?id=WE_vluYUL-X",
            "https://openreview.net/pdf?id=WE_vluYUL-X",
        ),
        (
            "https://aclanthology.org/2023.emnlp-main.1/",
            "https://aclanthology.org/2023.emnlp-main.1.pdf",
        ),
        (
            "https://proceedings.mlr.press/v202/le23a.html",
            "https://proceedings.mlr.press/v202/le23a/le23a.pdf",
        ),
    ],
)
def test_supported_links_resolve_to_pdf_without_pasting_text(url, expected):
    assert paper_from_url(url).pdf_url == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/p.pdf",
        "https://arxiv.org.evil.org/pdf/2210.03629",
        "https://user:password@arxiv.org/pdf/2210.03629",
        "https://arxiv.org:443/pdf/2210.03629",
        "https://openreview.net/pdf?id=abc&id=def",
        "file:///etc/passwd",
    ],
)
def test_unsafe_or_unsupported_urls_are_rejected(url):
    with pytest.raises(ResearchError):
        paper_from_url(url)


async def test_upload_is_bounded_content_addressed_and_reusable(tmp_path):
    settings = Settings(_env_file=None, artifact_dir=tmp_path, max_pdf_bytes=1000)

    async def chunks(data):
        yield data[:3]
        yield data[3:]

    data = b"%PDF-fixture"
    first = await save_upload(chunks(data), settings)
    assert await save_upload(chunks(data), settings) == first
    assert first["document_id"] == sha256(data).hexdigest()
    assert (
        len(
            await validate_inputs(
                ResearchRequest(topic="test", document_ids=[first["document_id"]]), settings
            )
        )
        == 1
    )
    for invalid in [b"not a pdf", b"%PDF-" + b"x" * 1100]:
        with pytest.raises(ResearchError):
            await save_upload(chunks(invalid), settings)
    assert not list((tmp_path / "_uploads").glob("*.part"))


async def test_scholarly_pdf_redirects_are_checked_before_following(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://169.254.169.254/private.pdf"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ResearchError):
            await download_paper_pdf(
                http, "https://openreview.net/pdf?id=abc", tmp_path / "paper.pdf", 1000
            )
    assert len(calls) == 1 and not (tmp_path / "paper.pdf").exists()


async def test_uploaded_pdf_is_read_by_actual_streamed_sdk_and_never_injected_whole(tmp_path):
    source = tmp_path / "source.pdf"
    write_pdf(source)
    settings = Settings(
        _env_file=None, artifact_dir=tmp_path / "papers", research_mcp_enabled=False
    )

    async def chunks():
        yield source.read_bytes()

    uploaded = await save_upload(chunks(), settings)
    paper_id = "upload-" + uploaded["document_id"]
    evidence_id = sha256(f"{paper_id}:1:Synthetic paper evidence.".encode()).hexdigest()[:24]
    model = ScriptedModel(
        evidence_id,
        [
            ResponseFunctionToolCall(
                type="function_call",
                id="f",
                call_id="c",
                name="read_paper",
                arguments=json.dumps({"paper_id": paper_id, "reason": "methods"}),
            )
        ],
    )
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/upload.db")
    await repo.initialize()
    request = ResearchRequest(
        topic="Analyze the uploaded paper", document_ids=[uploaded["document_id"]]
    )
    task = await repo.create_task(request, "live")
    await repo.claim("pdf", 120)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as http:
        result = await SDKResearchEngine(
            settings, ArxivClient(http), KnowledgeService(), model_override=model
        ).run(task["id"], "pdf", request, repo)
    saved = await repo.evidence(task["id"])
    assert saved[0].snapshot_sha256 == uploaded["document_id"]
    assert result.usage["context_peak_input_bytes"] <= 48000
    assert any(e["kind"] == "report_delta" for e in await repo.events(task["id"]))
    await repo.close()


def test_sse_replays_terminal_events_and_resumes_from_last_event_id(tmp_path):
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        task_id = client.post("/api/tasks", json={"topic": "stream demo"}).json()["id"]
        response = client.get(f"/api/tasks/{task_id}/stream")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "report_delta" in response.text and "event: done" in response.text
        events = client.get(f"/api/tasks/{task_id}/events").json()
        last_id = events[-1]["id"]
        resumed = client.get(
            f"/api/tasks/{task_id}/stream", headers={"Last-Event-ID": str(last_id)}
        )
        assert "event: task_event" not in resumed.text and "event: done" in resumed.text
        assert (
            client.get(
                f"/api/tasks/{task_id}/stream", headers={"Last-Event-ID": "invalid"}
            ).status_code
            == 422
        )
        assert client.get(f"/api/tasks/{task_id}/stream?after={last_id + 100}").status_code == 409
        assert (
            client.get(f"/api/tasks/{task_id}/evidence/catalog").json()["evidence"][0]["page"] == 1
        )
        snippet = client.get(f"/api/tasks/{task_id}/evidence/demo-page-1?length=5").json()
        assert len(snippet["text"]) == 5 and snippet["has_more"]


def test_demo_rejects_real_inputs_and_upload_api_does_not_require_model_key(tmp_path):
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        assert (
            client.post(
                "/api/documents", content=b"not-pdf", headers={"Content-Type": "application/pdf"}
            ).status_code
            == 422
        )
        uploaded = client.post(
            "/api/documents", content=b"%PDF-fixture", headers={"Content-Type": "application/pdf"}
        )
        assert uploaded.status_code == 201
        assert (
            client.post(
                "/api/tasks", json={"topic": "https://arxiv.org/abs/2210.03629v3"}
            ).status_code
            == 409
        )
