"""Bounded HTTP/CLI adapters. Never return provider exception bodies or credentials."""

import asyncio
import ipaddress
import json
import logging
import os
import shutil
import tempfile
from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit

import httpx

from openthesis.config import ResearchToolSettings
from openthesis.domain import ResearchError
from openthesis.mcp.contracts import SearchWeb, SearchWorks, WebHit, WebPage, Work
from openthesis.mcp.processes import child_environment, stop_process_group
from openthesis.research.sources import ARXIV_ID

logger = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 2_000_000


def public_url(value: str) -> str:
    """Only public HTTP(S) targets; Firecrawl performs the remote fetch and redirect checks."""
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower().rstrip(".")
        if (
            parts.scheme != "https"
            or not host
            or parts.username
            or parts.password
            or parts.port not in {None, 443}
            or parts.fragment
            or len(value) > 2000
            or host == "localhost"
            or "." not in host
            or host.endswith((".local", ".localhost", ".internal"))
            or any(ord(c) < 33 for c in value)
        ):
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError
        # Block legacy numeric host representations as well.
        if host.replace(".", "").isdigit() or host.startswith("0x"):
            raise ValueError
    except ValueError:
        raise ResearchError(
            "网页地址必须为公开 HTTPS URL；禁止本地地址、凭据与非标准端口"
        ) from None
    return value


async def request_json(
    http: httpx.AsyncClient, method: str, url: str, **kwargs: Any
) -> dict[str, Any]:
    try:
        async with http.stream(method, url, follow_redirects=False, **kwargs) as response:
            if response.status_code in {401, 403}:
                raise ResearchError("服务拒绝访问；请检查对应工具的认证与权限")
            if response.status_code in {402, 429}:
                raise ResearchError("服务额度或速率限制；请稍后重试或检查账户额度")
            response.raise_for_status()
            content = bytearray()
            async for block in response.aiter_bytes():
                content.extend(block)
                if len(content) > MAX_RESPONSE_BYTES:
                    raise ResearchError("工具响应超过 2 MB 上限")
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except ResearchError:
        raise
    except Exception as exc:
        logger.warning("provider_request_failed type=%s", type(exc).__name__)
        raise ResearchError("工具服务请求失败或响应格式无效；请检查连接后重试") from None


def arxiv_location(locations: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    for location in locations:
        for key in ("landing_page_url", "pdf_url"):
            try:
                url = urlsplit(location.get(key) or "")
                if url.hostname not in {"arxiv.org", "export.arxiv.org"}:
                    continue
                identifier = url.path.removeprefix("/abs/").removeprefix("/pdf/")
                if ARXIV_ID.fullmatch(identifier):
                    return identifier, f"https://arxiv.org/pdf/{identifier}"
            except ValueError:
                continue
    return None, None


class OpenAlexClient:
    def __init__(self, http: httpx.AsyncClient, settings: ResearchToolSettings):
        self.http, self.settings = http, settings
        self.lock = asyncio.Lock()

    async def search(self, query: str, limit: int = 5, page: int = 1) -> SearchWorks:
        if not 1 <= len(query.strip()) <= 500 or not 1 <= limit <= 10 or not 1 <= page <= 5:
            raise ResearchError("OpenAlex 查询长度 1–500，limit 1–10，page 1–5")
        headers = {}
        if self.settings.openalex_api_key:
            headers["Authorization"] = "Bearer " + self.settings.openalex_api_key.get_secret_value()
        async with self.lock:
            data = await request_json(
                self.http,
                "GET",
                "https://api.openalex.org/works",
                params={
                    "search": query,
                    "per_page": limit,
                    "page": page,
                    "select": "id,display_name,doi,publication_date,authorships,"
                    "abstract_inverted_index,locations,primary_location",
                },
                headers=headers,
                timeout=30,
            )
            # Keep this local client below the public API's per-second limits.
            await asyncio.sleep(0.2)
        works = []
        for raw in data.get("results", [])[:limit]:
            positions = sorted(
                (pos, word)
                for word, offsets in (raw.get("abstract_inverted_index") or {}).items()
                for pos in offsets
            )
            locations = raw.get("locations") or []
            identifier, pdf_url = arxiv_location(locations)
            primary = raw.get("primary_location") or {}
            works.append(
                Work(
                    id=raw["id"],
                    title=raw.get("display_name") or "Untitled",
                    abstract=" ".join(word for _, word in positions)[:16000],
                    doi=raw.get("doi"),
                    url=primary.get("landing_page_url") or raw["id"],
                    authors=[
                        a.get("author", {}).get("display_name", "")
                        for a in raw.get("authorships", [])[:50]
                    ],
                    published=raw.get("publication_date") or "",
                    arxiv_id=identifier,
                    pdf_url=pdf_url,
                )
            )
        return SearchWorks(
            works=works, page=page, has_more=page * limit < data.get("meta", {}).get("count", 0)
        )


async def run_firecrawl(arguments: list[str], wall_seconds: float = 60) -> dict[str, Any]:
    executable = shutil.which("firecrawl")
    if executable is None:
        raise ResearchError("未安装 Firecrawl CLI；请安装并登录，或配置 API 模式与密钥")
    # No shell, no credentials in arguments, no raw stderr returned to the model.
    # A temporary file avoids PIPE backpressure preventing process.wait() on overflow/cancel.
    with tempfile.TemporaryFile() as output:
        process = await asyncio.create_subprocess_exec(
            executable,
            *arguments,
            stdout=output,
            stderr=asyncio.subprocess.DEVNULL,
            env=child_environment("firecrawl"),
            start_new_session=True,
        )
        try:
            async with asyncio.timeout(wall_seconds):
                while process.returncode is None:
                    if os.fstat(output.fileno()).st_size > MAX_RESPONSE_BYTES:
                        raise ResearchError("Firecrawl 响应超过 2 MB 上限")
                    await asyncio.sleep(0.05)
                code = await process.wait()
            if code:
                raise ResearchError("Firecrawl CLI 调用失败；请检查登录、网络与额度")
            output.seek(0)
            content = output.read(MAX_RESPONSE_BYTES + 1)
            if len(content) > MAX_RESPONSE_BYTES:
                raise ResearchError("Firecrawl 响应超过 2 MB 上限")
            result = json.loads(content)
            if not isinstance(result, dict):
                raise ValueError
            return result
        except (TimeoutError, ValueError):
            raise ResearchError("Firecrawl 超时或返回格式无效") from None
        finally:
            await stop_process_group(process)


class FirecrawlClient:
    def __init__(self, http: httpx.AsyncClient, settings: ResearchToolSettings):
        self.http, self.settings = http, settings

    async def _call(self, endpoint: str, body: dict[str, Any], cli: list[str]) -> dict[str, Any]:
        if self.settings.firecrawl_transport == "cli":
            data = await run_firecrawl(cli)
        else:
            if not self.settings.firecrawl_api_key:
                raise ResearchError("Firecrawl API 模式需要 OPENTHESIS_FIRECRAWL_API_KEY")
            data = await request_json(
                self.http,
                "POST",
                f"https://api.firecrawl.dev/v2/{endpoint}",
                json=body,
                timeout=60,
                headers={
                    "Authorization": "Bearer " + self.settings.firecrawl_api_key.get_secret_value()
                },
            )
        if data.get("success") is False:
            raise ResearchError("Firecrawl 未完成请求；请检查账户或更换公开来源")
        return data.get("data", data)

    async def search(self, query: str, limit: int = 5) -> SearchWeb:
        if not 1 <= len(query.strip()) <= 500 or not 1 <= limit <= 5:
            raise ResearchError("网页查询长度 1–500，limit 1–5")
        data = await self._call(
            "search",
            {"query": query, "limit": limit, "sources": [{"type": "web"}]},
            ["search", "--limit", str(limit), "--sources", "web", "--json", "--", query],
        )
        hits = []
        for item in data.get("web", [])[:limit]:
            try:
                url = public_url(item.get("url", ""))
            except ResearchError:
                continue
            hits.append(
                WebHit(
                    title=item.get("title") or url,
                    url=url,
                    description=(item.get("description") or "")[:2000],
                )
            )
        return SearchWeb(results=hits)

    async def scrape(self, url: str) -> WebPage:
        url = public_url(url)
        data = await self._call(
            "scrape",
            {
                "url": url,
                "formats": ["markdown"],
                "onlyMainContent": True,
                "parsers": [{"type": "pdf", "maxPages": 1}],
            },
            [
                "scrape",
                "--format",
                "markdown",
                "--json",
                "--only-main-content",
                "--max-pages",
                "1",
                "--",
                url,
            ],
        )
        markdown = data.get("markdown")
        metadata = data.get("metadata") or {}
        if (
            not isinstance(markdown, str)
            or not markdown.strip()
            or metadata.get("statusCode", 200) >= 400
        ):
            raise ResearchError("网页没有可读取的正文或源站返回错误")
        # A redirect may change the URL; keep the provider's final source when supplied.
        source = public_url(metadata.get("url") or metadata.get("sourceURL") or url)
        text = markdown[:60000]
        return WebPage(
            source_url=source,
            title=(metadata.get("title") or source)[:1000],
            markdown=text,
            content_sha256=sha256(text.encode()).hexdigest(),
            truncated=len(markdown) > len(text),
        )
