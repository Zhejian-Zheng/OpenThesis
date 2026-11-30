import asyncio
import json
import sys
from contextlib import asynccontextmanager
from hashlib import sha256

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai.types.responses import ResponseFunctionToolCall

from openthesis.config import Settings
from openthesis.domain import ResearchError, ResearchRequest
from openthesis.knowledge import KnowledgeService
from openthesis.mcp.client import TOOL_NAMES, ResearchMCPClient, research_client, server_environment
from openthesis.mcp.providers import FirecrawlClient, OpenAlexClient, public_url
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from tests.mcp_fixture import TEXT
from tests.test_sdk_engine import ScriptedModel


@asynccontextmanager
async def fixture_client(settings=None, corrupt_hash=False):
    env = server_environment(settings) if settings else {}
    if corrupt_hash:
        env["OPENTHESIS_FIXTURE_CORRUPT_HASH"] = "1"
    failure = None
    async with (
        stdio_client(
            StdioServerParameters(
                command=sys.executable,
                args=["-m", "tests.mcp_fixture"],
                env=env,
            )
        ) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        try:
            yield ResearchMCPClient(session, 10)
        except BaseException as exc:
            failure = exc
    if failure is not None:
        raise failure


async def test_real_stdio_roundtrip_all_three_providers(tmp_path):
    async with fixture_client(Settings(_env_file=None, artifact_dir=tmp_path)) as client:
        listed = await client.session.list_tools()
        assert {t.name for t in listed.tools} == TOOL_NAMES
        assert all(t.output_schema and t.annotations.read_only_hint for t in listed.tools)
        found = await client.search("checkpoints")
        assert found.works[0].arxiv_id == "2401.00001v1"
        assert found.works[0].abstract == "Synthetic paper"
        pdf = await client.parse(found.works[0].arxiv_id, 5)
        assert pdf.pages[0].text == TEXT
        hit = (await client.search_web("project")).results[0]
        page = await client.scrape(hit.url)
        assert page.content_sha256 == sha256(page.markdown.encode()).hexdigest()
        with pytest.raises(ResearchError, match="允许列表"):
            await client.call("execute_shell", {})
        result = await client.session.call_tool("openalex_search", {"query": "x", "limit": 100})
        assert result.is_error


async def test_production_server_rejects_paths_and_private_targets_without_network(tmp_path):
    async with research_client(
        Settings(_env_file=None, artifact_dir=tmp_path), force=True
    ) as client:
        for name, args in [
            ("docling_parse", {"arxiv_id": "../../.env"}),
            ("firecrawl_scrape", {"url": "https://127.0.0.1/private"}),
        ]:
            result = await client.session.call_tool(name, args)
            assert result.is_error
        with pytest.raises(ResearchError):
            await client.scrape("file:///etc/passwd")


async def test_mcp_context_preserves_domain_error_and_cancellation(tmp_path):
    settings = Settings(_env_file=None, artifact_dir=tmp_path)
    with pytest.raises(ResearchError, match="budget"):
        async with research_client(settings, force=True):
            raise ResearchError("budget")
    with pytest.raises(asyncio.CancelledError):
        async with research_client(settings, force=True):
            raise asyncio.CancelledError


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://localhost",
        "https://[::1]/",
        "https://10.0.0.1/",
        "https://169.254.169.254/latest",
        "https://2130706433/",
        "https://0x7f000001/",
        "https://user:private@example.org/",
        "https://example.org:8888/",
        "https://example.local/",
        "https://example.org/\n",
    ],
)
def test_firecrawl_target_policy(url):
    with pytest.raises(ResearchError):
        public_url(url)


async def test_http_adapter_caps_response_and_redacts_error_body():
    for response in [
        httpx.Response(200, content=b"x" * 2_000_001),
        httpx.Response(403, text="private-provider-key"),
    ]:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request, current=response: current)
        ) as http:
            with pytest.raises(ResearchError) as error:
                await OpenAlexClient(http, Settings(_env_file=None)).search("query")
            assert "private-provider-key" not in str(error.value)


async def test_firecrawl_api_schema_empty_errors_and_truncation():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": "x" * 60001,
                    "metadata": {
                        "url": "https://example.org/final",
                        "sourceURL": "https://example.org/original",
                    },
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = FirecrawlClient(
            http, Settings(_env_file=None, firecrawl_transport="api", firecrawl_api_key="test-only")
        )
        page = await client.scrape("https://example.org/original")
    assert page.truncated and len(page.markdown) == 60000
    assert page.source_url.endswith("/final")
    assert bodies[0]["parsers"][0]["maxPages"] == 1


def test_child_environment_does_not_forward_application_secrets():
    env = server_environment(
        Settings(
            _env_file=None,
            openai_api_key="model-private",
            dify_api_key="dify-private",
            database_url="postgresql://u:db-private@localhost/db",
        )
    )
    text = json.dumps(env)
    assert all(secret not in text for secret in ["model-private", "dify-private", "db-private"])


@pytest.mark.parametrize("corrupt_hash", [False, True])
async def test_sdk_research_uses_mcp_discovery_pdf_and_web_with_persistent_budgets(
    tmp_path, monkeypatch, corrupt_hash
):
    from openthesis.research import engine as engine_module

    @asynccontextmanager
    async def factory(settings):
        async with fixture_client(settings, corrupt_hash) as client:
            yield client

    monkeypatch.setattr(engine_module, "research_client", factory)

    class ToolSequence(ScriptedModel):
        async def get_response(self, *args, **kwargs):
            actions = [
                ("discover_papers", {"query": "checkpoints"}),
                ("search_web", {"query": "project"}),
                ("read_web", {"url": "https://research.example.org/"}),
                ("read_paper", {"paper_id": "2401.00001v1", "reason": "methods"}),
            ]
            if self.calls < len(actions):
                name, arguments = actions[self.calls]
                self.first_tools = [
                    ResponseFunctionToolCall(
                        type="function_call",
                        id=f"f{self.calls}",
                        call_id=f"c{self.calls}",
                        name=name,
                        arguments=json.dumps(arguments),
                    )
                ]
                current = self.calls
                self.calls = 0
                response = await super().get_response(*args, **kwargs)
                self.calls = current + 1
                return response
            return await super().get_response(*args, **kwargs)

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/mcp.db")
    await repo.initialize()
    request = ResearchRequest(topic="test MCP research", max_papers=1)
    task = await repo.create_task(request, "live")
    await repo.claim("mcp-test", 60)
    evidence_id = sha256(f"2401.00001v1:1:{TEXT}".encode()).hexdigest()[:24]
    from openthesis.research.sources import pdf_cache_name
    from tests.test_sources import write_pdf

    snapshot = (
        tmp_path / "papers" / task["id"] / pdf_cache_name("https://arxiv.org/pdf/2401.00001v1")
    )
    snapshot.parent.mkdir(parents=True)
    write_pdf(snapshot)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None, research_mcp_enabled=True, artifact_dir=tmp_path / "papers"),
            ArxivClient(http, interval=0),
            KnowledgeService(),
            model_override=ToolSequence(evidence_id),
        )
        if corrupt_hash:
            with pytest.raises(ResearchError, match="引用校验"):
                await engine.run(task["id"], "mcp-test", request, repo)
            assert {e.source_kind for e in await repo.evidence(task["id"])} == {"web"}
            await repo.close()
            return
        outcome = await engine.run(task["id"], "mcp-test", request, repo)
    evidence = await repo.evidence(task["id"])
    assert {e.source_kind for e in evidence} == {"pdf", "web"}
    assert all(len(e.snapshot_sha256) == 64 for e in evidence if e.source_kind == "pdf")
    assert outcome.usage["tool_calls"] == 4
    # The scripted draft cites a PDF it only listed; one bounded repair supplies a read span.
    assert outcome.usage["model_requests"] == 6
    assert outcome.usage["report_repair_attempts"] == 1
    assert len(await repo.papers(task["id"])) == 1
    await repo.close()
