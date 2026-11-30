import time

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from openthesis.api import create_app
from openthesis.config import Settings
from openthesis.domain import Claim, Evidence, Report, ResearchError
from openthesis.research.engine import Outcome


def make_settings(tmp_path, mode="demo"):
    return Settings(
        _env_file=None,
        mode=mode,
        openai_api_key=None,
        database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db",
        artifact_dir=tmp_path / "papers",
        worker_poll_seconds=0.01,
        lease_seconds=3,
    )


def test_workbench_reports_cloud_option_and_persists_explicit_consent(tmp_path):
    settings = make_settings(tmp_path).model_copy(
        update={
            "guidance_backend": "dify",
            "guidance_dataset_id": "guidance",
            "dify_base_url": "https://dify.test/v1",
            "dify_api_key": SecretStr("test-only"),
        }
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert client.get("/health").json()["cloud_knowledge_available"] is True
        assert 'id="allow-cloud-knowledge"' in client.get("/").text
        default = client.post("/api/tasks", json={"topic": "default"}).json()
        explicit = client.post(
            "/api/tasks", json={"topic": "explicit", "allow_cloud_knowledge": True}
        ).json()
        assert default["request"]["allow_cloud_knowledge"] is False
        assert explicit["request"]["allow_cloud_knowledge"] is True


def test_browser_payload_accepts_harness_notation_and_consent_field(tmp_path):
    payload = {
        "topic": "帮我总结一下关于Harness^2的论文",
        "paper_urls": [],
        "document_ids": [],
        "max_papers": 3,
        "allow_cloud_knowledge": False,
    }
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        response = client.post("/api/tasks", json=payload)
        assert response.status_code == 202
        assert response.json()["request"]["topic"] == payload["topic"]
        assert response.json()["request"]["allow_cloud_knowledge"] is False


def test_custom_engine_summary_is_bound_at_publication_boundary(tmp_path):
    class FreeSummaryEngine:
        async def run(self, task_id, owner, request, repo):
            page = Evidence(
                id="e1",
                paper_id="p1",
                title="Synthetic",
                source_url="demo://summary-control",
                page=1,
                text="The method uses persistent checkpoints.",
            ).with_hash()
            await repo.save_evidence(task_id, owner, [page])
            return Outcome(
                Report(
                    summary="An invented unsupported result.",
                    claims=[
                        Claim(
                            statement="The method uses persistent checkpoints.",
                            evidence_ids=[page.id],
                            supporting_quotes=[page.text],
                        )
                    ],
                ),
                {},
            )

    with TestClient(
        create_app(make_settings(tmp_path), engine=FreeSummaryEngine()), base_url="http://127.0.0.1"
    ) as client:
        task_id = client.post("/api/tasks", json={"topic": "summary"}).json()["id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            task = client.get(f"/api/tasks/{task_id}").json()
            if task["status"] not in {"queued", "running"}:
                break
            time.sleep(0.02)
        assert task["report"]["summary"] == task["report"]["claims"][0]["statement"]
        assert task["usage"]["summary_policy"] == "claim_bound_v1"
        assert task["usage"]["semantic_validation"] == "unreviewed"
        exported = client.get(f"/api/tasks/{task_id}/report.md").text
        assert "旧版摘要" not in exported
        assert "覆盖：有限" in exported and "系统综合" in exported


def test_demo_api_creates_report_and_exposes_provenance(tmp_path):
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        assert client.get("/health").json()["mode"] == "demo"
        assert client.post("/api/tasks", json={"topic": " "}).status_code == 422
        created = client.post("/api/tasks", json={"topic": "Agent memory"})
        assert created.status_code == 202
        task_id = created.json()["id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            task = client.get(f"/api/tasks/{task_id}").json()
            if task["status"] not in {"queued", "running"}:
                break
            time.sleep(0.02)
        assert task["status"] == "completed"
        evidence = client.get(f"/api/tasks/{task_id}/evidence").json()
        assert evidence[0]["source_url"].startswith("demo://")
        report = client.get(f"/api/tasks/{task_id}/report.md")
        assert "合成示例" in report.text
        assert "demo-page-1" in report.text
        assert client.get(f"/api/tasks/{task_id}/events").json()


def test_pdf_endpoint_keeps_legacy_export_snapshots_downloadable(tmp_path):
    from hashlib import sha256

    from openthesis.domain import Evidence, Paper, Report
    from openthesis.research.engine import Outcome
    from tests.test_sources import write_pdf

    settings = make_settings(tmp_path)

    class LegacyEngine:
        async def run(self, task_id, owner, request, repo):
            url = "https://export.arxiv.org/pdf/2401.00001v1"
            paper = Paper(
                id="2401.00001v1",
                title="Legacy fixture",
                abstract="test",
                url="https://arxiv.org/abs/2401.00001v1",
                pdf_url=url,
            )
            await repo.save_paper(task_id, owner, paper)
            path = settings.artifact_dir / task_id / (sha256(url.encode()).hexdigest() + ".pdf")
            path.parent.mkdir(parents=True, exist_ok=True)
            write_pdf(path)
            await repo.save_evidence(
                task_id,
                owner,
                [
                    Evidence(
                        id="legacy",
                        paper_id=paper.id,
                        title=paper.title,
                        source_url=paper.url,
                        page=1,
                        text="Synthetic paper evidence.",
                    )
                ],
            )
            return Outcome(
                Report(
                    summary="test",
                    claims=[
                        {
                            "statement": "test",
                            "evidence_ids": ["legacy"],
                            "supporting_quotes": ["Synthetic paper evidence."],
                        }
                    ],
                ),
                {},
            )

    with TestClient(
        create_app(settings, engine=LegacyEngine()), base_url="http://127.0.0.1"
    ) as client:
        task_id = client.post("/api/tasks", json={"topic": "legacy task"}).json()["id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if client.get(f"/api/tasks/{task_id}").json()["status"] == "completed":
                break
            time.sleep(0.02)
        response = client.get(f"/api/tasks/{task_id}/pdf", params={"paper_id": "2401.00001v1"})
        assert response.status_code == 200
        assert response.content.startswith(b"%PDF-")


def test_live_mode_requires_key_and_does_not_fall_back_to_demo(tmp_path):
    with TestClient(
        create_app(make_settings(tmp_path, "live")), base_url="http://127.0.0.1"
    ) as client:
        assert client.post("/api/tasks", json={"topic": "Agent memory"}).status_code == 503
        assert client.get("/api/tasks").json() == []


def test_memory_crud_and_cross_origin_writes(tmp_path):
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        body = {"key": "language", "content": "中文"}
        assert (
            client.put(
                "/api/memories", json=body, headers={"Origin": "https://other.test"}
            ).status_code
            == 403
        )
        assert client.put("/api/memories", json=body).status_code == 200
        assert client.get("/api/memories").json()[0]["source"] == "user_confirmed"
        assert client.delete("/api/memories/language").status_code == 204
        assert client.get("/api/memories").json() == []


def test_untrusted_host_is_rejected_for_reads_and_writes(tmp_path):
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        assert client.get("/api/memories", headers={"Host": "evil.test"}).status_code == 400
        assert (
            client.post(
                "/api/tasks", json={"topic": "test"}, headers={"Host": "evil.test"}
            ).status_code
            == 400
        )


def test_api_documentation_has_an_executable_content_policy(tmp_path):
    with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1") as client:
        response = client.get("/docs")
        assert "nonce-" in response.headers["Content-Security-Policy"]
        assert '<script nonce="' in response.text


def test_live_retry_requires_the_same_readiness_as_creation(tmp_path):
    class FailingEngine:
        async def run(self, *args):
            raise ResearchError("expected test failure")

    settings = make_settings(tmp_path, "live")
    with TestClient(
        create_app(settings, engine=FailingEngine()), base_url="http://127.0.0.1"
    ) as client:
        task = client.post("/api/tasks", json={"topic": "test"}).json()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if client.get(f"/api/tasks/{task['id']}").json()["status"] == "failed":
                break
            time.sleep(0.01)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert client.post(f"/api/tasks/{task['id']}/retry").status_code == 503


def test_live_mode_rejects_blank_model_before_queueing(tmp_path):
    settings = make_settings(tmp_path, "live").model_copy(
        update={"model": "", "openai_api_key": SecretStr("test")}
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert client.get("/health").json()["live_ready"] is False
        assert client.post("/api/tasks", json={"topic": "test"}).status_code == 503
        assert client.get("/api/tasks").json() == []


def test_database_startup_failure_does_not_echo_connection_details(tmp_path, monkeypatch, caplog):
    class FailedDatabase:
        def __init__(self, url):
            pass

        async def initialize(self):
            raise RuntimeError("private-database-password")

        async def close(self):
            pass

    monkeypatch.setattr("openthesis.api.Repository", FailedDatabase)
    with pytest.raises(RuntimeError, match="数据库初始化失败") as error:
        with TestClient(create_app(make_settings(tmp_path)), base_url="http://127.0.0.1"):
            pass
    assert "private-database-password" not in str(error.value) + caplog.text
