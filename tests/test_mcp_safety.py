import asyncio
import json
import os
import sys
from hashlib import sha256

import httpx
import psutil
import pytest

from openthesis.__main__ import run_cli
from openthesis.config import ResearchToolSettings, Settings
from openthesis.domain import Claim, Evidence, Report, ResearchError, verify_report
from openthesis.mcp.client import research_client
from openthesis.mcp.processes import child_environment, stop_process_group
from openthesis.mcp.providers import FirecrawlClient, run_firecrawl
from openthesis.research.sources import pdf_cache_name


def test_web_only_experiment_results_and_sufficient_coverage_fail_closed():
    evidence = Evidence(
        id="web",
        paper_id="web",
        title="project",
        source_url="https://example.org",
        source_kind="web",
        page=1,
        text="Our accuracy result is 99 percent.",
    ).with_hash()
    report = Report(
        summary="Experimental result",
        coverage="sufficient",
        claims=[
            Claim(
                statement="Accuracy is 99 percent.",
                kind="author_result",
                evidence_ids=["web"],
                supporting_quotes=[evidence.text],
            )
        ],
    )
    errors = verify_report(report, [evidence])
    assert len(errors) == 2
    assert any("PDF" in error for error in errors)


def test_tool_configuration_has_no_application_secret_fields(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        "OPENTHESIS_MODE=bad\nOPENTHESIS_OPENAI_API_KEY=private-model\n"
        "OPENTHESIS_DATABASE_URL=private-db\nOPENTHESIS_DIFY_API_KEY=private-kb\n"
    )
    settings = ResearchToolSettings(_env_file=env)
    serialized = settings.model_dump_json()
    assert all(value not in serialized for value in ["private-model", "private-db", "private-kb"])
    for key in ["OPENTHESIS_OPENAI_API_KEY", "DATABASE_URL", "AWS_SECRET_ACCESS_KEY"]:
        monkeypatch.setenv(key, "private-application-secret")
    for provider in ["docling", "firecrawl"]:
        assert "private-application-secret" not in json.dumps(child_environment(provider))


async def test_spawned_mcp_ignores_current_dotenv(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "OPENTHESIS_MODE=invalid\nOPENTHESIS_MCP_TIMEOUT_SECONDS=invalid-private\n"
    )
    monkeypatch.chdir(tmp_path)
    async with research_client(
        Settings(_env_file=None, artifact_dir=tmp_path), force=True
    ) as client:
        assert len((await client.session.list_tools()).tools) == 4


async def test_final_firecrawl_url_is_validated_instead_of_original():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "data": {
                        "markdown": "Project documentation",
                        "metadata": {
                            "sourceURL": "https://example.org/original",
                            "url": "https://127.0.0.1/private",
                        },
                    }
                },
            )
        )
    ) as http:
        with pytest.raises(ResearchError):
            await FirecrawlClient(
                http,
                Settings(
                    _env_file=None, firecrawl_transport="api", firecrawl_api_key="fixture-only"
                ),
            ).scrape("https://example.org/original")


def test_export_and_primary_arxiv_urls_share_snapshot_key():
    assert pdf_cache_name("https://export.arxiv.org/pdf/2210.03629v3") == pdf_cache_name(
        "https://arxiv.org/pdf/2210.03629v3"
    )
    assert pdf_cache_name("https://arxiv.org/pdf/2210.03629v3") != pdf_cache_name(
        "https://arxiv.org/pdf/2210.03629v2"
    )


async def test_firecrawl_oversized_cli_output_returns_without_pipe_deadlock(monkeypatch):
    from openthesis.mcp import providers

    monkeypatch.setattr(providers.shutil, "which", lambda name: sys.executable)
    async with asyncio.timeout(5):
        with pytest.raises(ResearchError, match="2 MB"):
            await run_firecrawl(
                ["-c", "import os,time; os.write(1,b'x'*3000000); time.sleep(30)"], wall_seconds=2
            )


async def test_subprocess_group_cleanup_reaps_descendant(tmp_path):
    pid_file = tmp_path / "descendant.pid"
    program = (
        "import subprocess,sys,time; from pathlib import Path; "
        "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']); "
        "Path(sys.argv[1]).write_text(str(child.pid)); time.sleep(30)"
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", program, str(pid_file), start_new_session=True
    )
    try:
        async with asyncio.timeout(3):
            while not pid_file.exists():  # noqa: ASYNC110 - observe another process's file.
                await asyncio.sleep(0.02)
        child = psutil.Process(int(pid_file.read_text()))
        await stop_process_group(process)
        async with asyncio.timeout(3):
            while child.is_running() and child.status() != psutil.STATUS_ZOMBIE:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
    finally:
        if process.returncode is None:
            os.killpg(process.pid, 9)
            await process.wait()


def test_failed_check_mcp_replaces_previous_output(tmp_path, monkeypatch, capsys):
    from openthesis import __main__

    async def failing(*args):
        raise ResearchError("session unavailable")

    monkeypatch.setattr(__main__, "check_research_mcp", failing)
    output = tmp_path / "check.json"
    output.write_text('{"status":"passed"}')
    assert run_cli(["check-mcp", "--output", str(output)]) == 2
    assert json.loads(output.read_text())["status"] == "failed"


def test_unwritable_mcp_report_falls_back_to_safe_stdout(tmp_path, monkeypatch, capsys):
    from openthesis import __main__

    async def passed(*args):
        return {"status": "passed"}

    monkeypatch.setattr(__main__, "check_research_mcp", passed)
    assert run_cli(["check-mcp", "--output", str(tmp_path)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "failed"


def test_legacy_export_snapshot_is_readable_and_can_be_promoted_without_deletion(tmp_path):
    from openthesis.research.sources import pdf_snapshot_path

    url = "https://export.arxiv.org/pdf/2210.03629v3"
    legacy = tmp_path / (sha256(url.encode()).hexdigest() + ".pdf")
    legacy.write_bytes(b"%PDF-saved-original")
    assert pdf_snapshot_path(tmp_path, url) == legacy
    canonical = pdf_snapshot_path(tmp_path, url, promote_alias=True)
    assert canonical.name == pdf_cache_name(url)
    assert canonical.read_bytes() == legacy.read_bytes()
    assert legacy.is_file()


async def test_docling_rss_monitor_ignores_short_lived_child_and_stops_over_limit(
    tmp_path, monkeypatch
):
    from openthesis.mcp import docling

    original_spawn = asyncio.create_subprocess_exec
    spawned = []

    async def spawn(*args, **kwargs):
        process = await original_spawn(
            sys.executable,
            "-c",
            "import time;time.sleep(30)",
            stdout=kwargs["stdout"],
            stderr=kwargs["stderr"],
            start_new_session=True,
        )
        spawned.append(process)
        return process

    class Child:
        def __init__(self, gone=False):
            self.gone = gone

        def memory_info(self):
            from types import SimpleNamespace

            if self.gone:
                raise psutil.NoSuchProcess(123)
            return SimpleNamespace(rss=600 * 1024 * 1024)

    class Monitor(Child):
        def __init__(self, pid):
            super().__init__()

        def children(self, recursive=True):
            return [Child(gone=True), Child()]

    monkeypatch.setattr(docling.importlib.util, "find_spec", lambda name: True)
    monkeypatch.setattr(docling.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(docling.psutil, "Process", Monitor)
    with pytest.raises(ResearchError, match="内存"):
        await docling.parse_docling(
            tmp_path / "paper.pdf",
            ResearchToolSettings(_env_file=None, artifact_dir=tmp_path, docling_memory_mb=1024),
            {},
        )
    assert spawned[0].returncode is not None


async def test_docling_cancellation_reaps_conversion_process(tmp_path, monkeypatch):
    from openthesis.mcp import docling

    original_spawn = asyncio.create_subprocess_exec
    started = asyncio.Event()
    spawned = []

    async def spawn(*args, **kwargs):
        process = await original_spawn(
            sys.executable,
            "-c",
            "import time;time.sleep(30)",
            stdout=kwargs["stdout"],
            stderr=kwargs["stderr"],
            start_new_session=True,
        )
        spawned.append(process)
        started.set()
        return process

    monkeypatch.setattr(docling.importlib.util, "find_spec", lambda name: True)
    monkeypatch.setattr(docling.asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(
        docling.parse_docling(
            tmp_path / "paper.pdf", ResearchToolSettings(_env_file=None, artifact_dir=tmp_path), {}
        )
    )
    await asyncio.wait_for(started.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert spawned[0].returncode is not None
