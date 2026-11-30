"""Fixed-command stdio client: only our four read-only tools may be called."""

import logging
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from openthesis.config import Settings
from openthesis.domain import ResearchError
from openthesis.mcp.contracts import ParsedPDF, SearchWeb, SearchWorks, WebPage

logger = logging.getLogger(__name__)
TOOL_NAMES = frozenset({"openalex_search", "docling_parse", "firecrawl_search", "firecrawl_scrape"})


class ResearchMCPClient:
    def __init__(self, session: ClientSession, timeout: float):
        self.session, self.timeout = session, timeout

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in TOOL_NAMES:
            raise ResearchError("MCP 工具未在允许列表中")
        try:
            result = await self.session.call_tool(
                name, arguments, read_timeout_seconds=self.timeout
            )
            if result.is_error or not isinstance(result.structured_content, dict):
                raise ResearchError(f"MCP {name} 调用失败；请检查工具配置、输入与服务状态")
            return result.structured_content
        except ResearchError:
            raise
        except Exception as exc:
            logger.warning("mcp_call_failed tool=%s type=%s", name, type(exc).__name__)
            raise ResearchError(f"MCP {name} 连接失败或超时") from None

    async def search(self, query: str, limit: int = 5, page: int = 1) -> SearchWorks:
        return SearchWorks.model_validate(
            await self.call("openalex_search", {"query": query, "limit": limit, "page": page})
        )

    async def parse(
        self, arxiv_id: str, page_end: int, task_id: str | None = None, page_start: int = 1
    ) -> ParsedPDF:
        if task_id is not None:
            UUID(task_id)
        return ParsedPDF.model_validate(
            await self.call(
                "docling_parse",
                {
                    "arxiv_id": arxiv_id,
                    "page_start": page_start,
                    "page_end": page_end,
                    "task_id": task_id,
                },
            )
        )

    async def search_web(self, query: str, limit: int = 5) -> SearchWeb:
        return SearchWeb.model_validate(
            await self.call("firecrawl_search", {"query": query, "limit": limit})
        )

    async def scrape(self, url: str) -> WebPage:
        return WebPage.model_validate(await self.call("firecrawl_scrape", {"url": url}))


def server_environment(settings: Settings) -> dict[str, str]:
    # Never forward model, database or Dify secrets to the tool process.
    fields = [
        "artifact_dir",
        "contact",
        "max_pdf_bytes",
        "max_pdf_pages",
        "mcp_timeout_seconds",
        "docling_ocr",
        "docling_memory_mb",
        "docling_artifacts_path",
        "firecrawl_transport",
        "openalex_api_key",
        "firecrawl_api_key",
    ]
    environment = {}
    for field in fields:
        value = getattr(settings, field)
        if value is None:
            continue
        if hasattr(value, "get_secret_value"):
            value = value.get_secret_value()
        elif field in {"artifact_dir", "docling_artifacts_path"}:
            value = str(value.resolve())
        environment["OPENTHESIS_" + field.upper()] = str(value)
    # Preserve proxy/CA and model-cache settings without logging their values.
    for key in [
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HF_HOME",
        "HF_HUB_CACHE",
        "HF_HUB_OFFLINE",
        "DOCLING_CACHE_DIR",
    ]:
        if key in os.environ:
            environment[key] = os.environ[key]
    return environment


@asynccontextmanager
async def research_client(
    settings: Settings, *, force: bool = False
) -> AsyncIterator[ResearchMCPClient | None]:
    if not settings.research_mcp_enabled and not force:
        yield None
        return
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "openthesis.mcp.server", "--no-env-file"],
        env=server_environment(settings),
    )
    body_error: BaseException | None = None
    try:
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer, read_timeout_seconds=15) as session,
        ):
            await session.initialize()
            listed = await session.list_tools()
            if {tool.name for tool in listed.tools} != TOOL_NAMES:
                raise ResearchError("MCP 工具契约不匹配；请检查客户端与服务端版本")
            # Keep caller exceptions out of AnyIO's task groups so domain errors retain type.
            try:
                yield ResearchMCPClient(session, settings.mcp_timeout_seconds)
            except BaseException as exc:
                body_error = exc
    except Exception as exc:
        logger.warning("mcp_session_failed type=%s", type(exc).__name__)
        raise ResearchError("研究 MCP 服务启动或关闭失败；请检查依赖与配置") from None
    if body_error is not None:
        raise body_error
