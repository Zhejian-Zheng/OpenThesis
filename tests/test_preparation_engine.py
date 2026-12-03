import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from agents import ModelResponse

from openthesis.config import Settings
from openthesis.domain import Evidence, MemoryInput, Paper, ResearchRequest
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from openthesis.worker import Worker
from tests.test_sdk_engine import ScriptedModel


async def seed(repo: Repository, owner: str, *, turns: int = 2) -> dict[str, Any]:
    await repo.initialize()
    request = ResearchRequest(topic="checkpoints", max_turns=turns)
    task = await repo.create_task(request, "live")
    await repo.claim(owner, 120)
    await repo.save_evidence(
        task["id"],
        owner,
        [
            Evidence(
                id="e1",
                paper_id="2210.03629v3",
                title="Synthetic fixture",
                source_url="https://arxiv.org/pdf/2210.03629v3",
                page=1,
                text="The method uses persistent checkpoints.",
                snapshot_sha256="a" * 64,
                parser_version="synthetic:1",
            ).with_hash()
        ],
    )
    saved = await repo.get_task(task["id"])
    assert saved is not None
    return saved


async def test_frozen_mode_excludes_external_tools_mcp_and_preferences(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Frozen evaluation must not start an MCP process")

    monkeypatch.setattr("openthesis.research.engine.research_client", forbidden)

    class InspectModel(ScriptedModel):
        async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
            assert {tool.name for tool in args[3]} <= {
                "list_evidence",
                "search_evidence",
                "read_evidence",
            }
            assert "PRIVATE-PREFERENCE" not in json.dumps(args[1])
            assert "search_guidance" not in args[0]
            return await super().get_response(*args, **kwargs)

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/frozen.db")
    try:
        task = await seed(repo, "owner")
        await repo.put_memory(MemoryInput(key="private", content="PRIVATE-PREFERENCE"))
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None, research_mcp_enabled=True),
                ArxivClient(http),
                KnowledgeService(),
                model_override=InspectModel(),
                frozen=True,
            )
            result = await engine.run(
                task["id"], "owner", ResearchRequest.model_validate(task["request"]), repo
            )
        assert result.usage["frozen_sources"] is True
        assert result.usage["guidance_enabled"] is False
    finally:
        await repo.close()


async def test_report_model_routes_finalization_without_tools(tmp_path: Path) -> None:
    class FinalModel(ScriptedModel):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 1

        async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
            assert not args[3]
            assert json.loads(args[1][0]["content"])["report_phase"] == "final"
            return await super().get_response(*args, **kwargs)

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/routing.db")
    try:
        task = await seed(repo, "owner")
        research, final = ScriptedModel(), FinalModel()
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=research,
                report_model_override=final,
            )
            result = await engine.run(
                task["id"], "owner", ResearchRequest.model_validate(task["request"]), repo
            )
        assert research.calls == 1
        assert final.calls == 2
        assert result.usage["report_model_routed"] is True
        assert result.usage["model_requests"] == 2
        assert result.report.claims[0].citations[0].evidence_id == "e1"
    finally:
        await repo.close()


async def test_forced_finalization_uses_saved_citation_context_without_old_tool_calls(
    tmp_path: Path,
) -> None:
    class NoHistoryModel(ScriptedModel):
        async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
            if not args[3]:
                assert not any(
                    item.get("type") in {"function_call", "function_call_output"}
                    for item in args[1]
                )
                workspace = json.loads(args[1][0]["content"])
                assert workspace["report_phase"] == "final"
                assert "citation_candidate" in json.dumps(workspace["report_context"])
            return await super().get_response(*args, **kwargs)

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/clean-final.db")
    try:
        task = await seed(repo, "owner")
        async with httpx.AsyncClient() as http:
            outcome = await SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=NoHistoryModel(),
                frozen=True,
            ).run(task["id"], "owner", ResearchRequest.model_validate(task["request"]), repo)
        assert outcome.report.claims
    finally:
        await repo.close()


async def test_multi_paper_directory_and_final_candidates_do_not_hide_later_paper(
    tmp_path: Path,
) -> None:
    from openthesis.research.context import workspace

    class InspectFinal(ScriptedModel):
        async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
            state = json.loads(args[1][0]["content"])
            assert {item["paper_id"] for item in state["evidence_directory"]} == {"a", "b"}
            if not args[3]:
                source_ids = {
                    item["citation"]["evidence_id"]
                    for item in state["report_context"]["items"]
                    if item.get("type") == "citation_candidate"
                }
                assert "b-first" in source_ids
            return await super().get_response(*args, **kwargs)

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/balanced.db")
    try:
        task = await seed(repo, "owner")
        for paper_id in ("a", "b"):
            await repo.save_paper(
                task["id"],
                "owner",
                Paper(
                    id=paper_id,
                    title=paper_id,
                    abstract="",
                    url="synthetic://paper",
                    pdf_url="synthetic://paper",
                ),
            )
        pages = [
            Evidence(
                id=f"a-{i}",
                paper_id="a",
                title="a",
                source_url="synthetic://a",
                page=i,
                text="The method uses persistent checkpoints.",
            )
            for i in range(1, 28)
        ]
        pages.append(
            Evidence(
                id="b-first",
                paper_id="b",
                title="b",
                source_url="synthetic://b",
                page=1,
                text="The method uses explicit feedback.",
            )
        )
        await repo.save_evidence(task["id"], "owner", pages)
        state = json.loads(await workspace(repo, task["id"], ResearchRequest(topic="state"), 12000))
        assert {item["paper_id"] for item in state["evidence_directory"]} >= {"a", "b"}
        # Keep e1 for the scripted model; the directory samples the saved papers a and b.
        async with httpx.AsyncClient() as http:
            await SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=InspectFinal(),
                frozen=True,
            ).run(task["id"], "owner", ResearchRequest.model_validate(task["request"]), repo)
    finally:
        await repo.close()


async def test_report_repair_stays_on_report_model_and_inherits_budget(tmp_path: Path) -> None:
    class RepairReportModel(ScriptedModel):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 1
            self.phases = []

        async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
            assert not args[3]
            self.phases.append(json.loads(args[1][0]["content"])["report_phase"])
            result = await super().get_response(*args, **kwargs)
            if self.calls == 2:
                payload = json.loads(result.output[0].content[0].text)
                payload["claims"][0]["citations"][0]["end"] = 9999
                result.output[0].content[0].text = json.dumps(payload)
            return result

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/report-repair.db")
    try:
        task = await seed(repo, "owner", turns=3)
        research, final = ScriptedModel(), RepairReportModel()
        async with httpx.AsyncClient() as http:
            result = await SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=research,
                report_model_override=final,
            ).run(task["id"], "owner", ResearchRequest.model_validate(task["request"]), repo)
        assert research.calls == 1
        assert final.phases == ["final", "repair"]
        assert result.usage["model_requests"] == 3
        assert result.usage["report_repair_attempts"] == 1
    finally:
        await repo.close()


async def test_report_endpoint_uses_explicit_key_and_no_research_key_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openai import AsyncOpenAI

    clients = []

    def create_client(**kwargs: Any) -> AsyncOpenAI:
        clients.append(kwargs)
        return AsyncOpenAI(**kwargs)

    monkeypatch.setattr("openai.AsyncOpenAI", create_client)
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/separate-key.db")
    try:
        task = await seed(repo, "owner")
        final = ScriptedModel()
        final.calls = 1
        settings = Settings(
            _env_file=None,
            openai_api_key="RESEARCH-KEY",
            model_base_url="https://research.test",
            report_model="report-model",
            report_model_base_url="https://report.test",
            report_model_api_key="REPORT-KEY",
        )
        async with httpx.AsyncClient() as http:
            await SDKResearchEngine(
                settings,
                ArxivClient(http),
                KnowledgeService(),
                model_override=ScriptedModel(),
                report_model_override=final,
            ).run(task["id"], "owner", ResearchRequest.model_validate(task["request"]), repo)
        assert [(c["base_url"], c["api_key"]) for c in clients] == [
            ("https://research.test", "RESEARCH-KEY"),
            ("https://report.test", "REPORT-KEY"),
        ]
    finally:
        await repo.close()


@pytest.mark.parametrize("enabled", [False, True])
async def test_capture_is_opt_in_and_bound_to_saved_live_report(
    tmp_path: Path, enabled: bool
) -> None:
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/capture.db")
    directory = tmp_path / "captures"
    settings = Settings(
        _env_file=None,
        training_capture_enabled=enabled,
        training_capture_dir=directory,
        openai_api_key="PRIVATE-API-KEY",
    )
    try:
        worker = Worker(repo, None, settings)
        await seed(repo, worker.owner)
        async with httpx.AsyncClient() as http:
            worker.engine = SDKResearchEngine(
                settings, ArxivClient(http), KnowledgeService(), model_override=ScriptedModel()
            )
            task = (await repo.list_tasks())[0]
            await worker.execute(task)
        saved = await repo.get_task(task["id"])
        assert saved["status"] == "partial"
        files = list(directory.glob("*.json"))
        assert len(files) == int(enabled)
        if enabled:
            text = files[0].read_text()
            capture = json.loads(text)
            assert capture["report"] == saved["report"]
            assert capture["task_id"] == task["id"]
            assert capture["model_input"]["input"]
            assert capture["model_input"]["output_schema"]
            assert capture["evidence"][0]["snapshot_sha256"] == "a" * 64
            assert capture["parser_versions"]
            assert "PRIVATE-API-KEY" not in text
            assert '"type": "reasoning"' not in text
    finally:
        await repo.close()


def test_report_endpoint_configuration_rejects_credentials_and_ambiguous_overrides() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, report_model="x", report_model_base_url="https://u:p@test")
    with pytest.raises(ValueError):
        Settings(_env_file=None, report_model_base_url="https://report.test")
    with pytest.raises(ValueError):
        Settings(_env_file=None, report_model="x", report_model_base_url="https://report.test")


def test_capture_removes_hidden_reasoning_without_removing_paper_text() -> None:
    from openthesis.capture import visible_model_input

    result = visible_model_input(
        [
            {"type": "reasoning", "encrypted_content": "SECRET"},
            {"role": "user", "content": "The paper studies reasoning."},
        ]
    )
    assert result == [{"role": "user", "content": "The paper studies reasoning."}]


async def test_capture_write_failure_does_not_fail_completed_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openthesis import capture

    def fail(*args: Any, **kwargs: Any) -> None:
        raise OSError("PRIVATE-SOURCE-TEXT")

    monkeypatch.setattr(capture, "write_capture", fail)
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/failure.db")
    settings = Settings(_env_file=None, training_capture_enabled=True)
    try:
        worker = Worker(repo, None, settings)
        task = await seed(repo, worker.owner)
        async with httpx.AsyncClient() as http:
            worker.engine = SDKResearchEngine(
                settings, ArxivClient(http), KnowledgeService(), model_override=ScriptedModel()
            )
            await worker.execute(task)
        assert (await repo.get_task(task["id"]))["status"] == "partial"
    finally:
        await repo.close()


@pytest.mark.parametrize(
    "target", ["openthesis.capture.visible_model_input", "openthesis.research.engine.build_capture"]
)
async def test_capture_serialization_failure_preserves_research_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, target: str
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise ValueError("PRIVATE-CAPTURE-CONTENT")

    monkeypatch.setattr(target, fail)
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/capture-serialization.db")
    settings = Settings(_env_file=None, training_capture_enabled=True)
    try:
        worker = Worker(repo, None, settings)
        task = await seed(repo, worker.owner)
        async with httpx.AsyncClient() as http:
            worker.engine = SDKResearchEngine(
                settings, ArxivClient(http), KnowledgeService(), model_override=ScriptedModel()
            )
            await worker.execute(task)
        assert (await repo.get_task(task["id"]))["status"] == "partial"
        assert "PRIVATE-CAPTURE-CONTENT" not in caplog.text
    finally:
        await repo.close()
