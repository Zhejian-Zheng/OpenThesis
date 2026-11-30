"""arXiv metadata and bounded PDF access. No arbitrary model-supplied URL fetching."""

import asyncio
import hashlib
import multiprocessing
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit
from uuid import uuid4

import httpx
import psutil

from openthesis.domain import Paper, ResearchError

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})(?:v\d+)?$")


def validate_pdf_url(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or parts.netloc not in {"arxiv.org", "export.arxiv.org"}
        or not parts.path.startswith("/pdf/")
        or parts.query
        or parts.fragment
        or not ARXIV_ID.fullmatch(parts.path.removeprefix("/pdf/"))
    ):
        raise ResearchError("仅允许读取 arXiv 返回的有效 PDF 地址")
    return urlunsplit(("https", parts.netloc, parts.path, "", ""))


def pdf_cache_name(url: str) -> str:
    """arXiv/export aliases share a snapshot key, while version suffixes remain distinct."""
    canonical = validate_pdf_url(url).replace("https://export.arxiv.org/", "https://arxiv.org/", 1)
    return hashlib.sha256(canonical.encode()).hexdigest() + ".pdf"


def pdf_snapshot_path(directory: Path, url: str, *, promote_alias: bool = False) -> Path:
    canonical = directory / pdf_cache_name(url)
    legacy = directory / (hashlib.sha256(url.encode()).hexdigest() + ".pdf")
    if canonical.exists() or canonical == legacy or not legacy.is_file():
        return canonical
    if not promote_alias:
        return legacy
    try:
        os.link(legacy, canonical)
    except FileExistsError:
        pass
    # Preserve old snapshots and reject a concurrent conflicting canonical publication.
    with legacy.open("rb") as old, canonical.open("rb") as new:
        if (
            hashlib.file_digest(old, "sha256").digest()
            != hashlib.file_digest(new, "sha256").digest()
        ):
            raise ResearchError("PDF 别名快照冲突；原件均已保留")
    return canonical


class ArxivClient:
    def __init__(self, http: httpx.AsyncClient, interval: float = 3):
        self.http = http
        self.interval = interval
        self.lock = asyncio.Lock()
        self.last_request = 0.0
        self.cache: dict[tuple[str, int], list[Paper]] = {}

    async def _wait(self) -> None:
        delay = self.interval - (time.monotonic() - self.last_request)
        if delay > 0:
            await asyncio.sleep(delay)
        self.last_request = time.monotonic()

    async def search(self, query: str, limit: int) -> list[Paper]:
        query = query.strip()
        if not query or len(query) > 500:
            raise ResearchError("检索词应为 1–500 个字符")
        limit = max(1, min(limit, 8))
        cache_key = (query, limit)
        if cache_key in self.cache:
            return self.cache[cache_key]
        async with self.lock:
            for attempt in range(2):
                await self._wait()
                try:
                    response = await self.http.get(
                        "https://export.arxiv.org/api/query",
                        params={
                            "search_query": query,
                            "start": 0,
                            "max_results": limit,
                            "sortBy": "relevance",
                            "sortOrder": "descending",
                        },
                        timeout=25,
                        follow_redirects=False,
                    )
                    if response.status_code in {429, 502, 503} and attempt == 0:
                        await asyncio.sleep(3)
                        continue
                    response.raise_for_status()
                    break
                except httpx.TransportError as exc:
                    if attempt:
                        raise ResearchError("arXiv 检索暂时不可用，请稍后重试") from exc
        if response.status_code != 200 or len(response.content) > 2_000_000:
            raise ResearchError("arXiv 返回了无效或过大的响应")
        if b"<!DOCTYPE" in response.content.upper() or b"<!ENTITY" in response.content.upper():
            raise ResearchError("拒绝带实体声明的 XML")
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError as exc:
            raise ResearchError("arXiv 返回了无法解析的元数据") from exc
        papers: list[Paper] = []
        for entry in root.findall(f"{ATOM}entry"):
            raw_id = entry.findtext(f"{ATOM}id", "")
            paper_id = urlsplit(raw_id).path.removeprefix("/abs/")
            if not ARXIV_ID.fullmatch(paper_id):
                raise ResearchError("arXiv 返回错误条目或无效论文标识")
            pdf = next(
                (
                    link.get("href", "")
                    for link in entry.findall(f"{ATOM}link")
                    if link.get("title") == "pdf" and link.get("rel") == "related"
                ),
                "",
            )
            if not pdf:
                continue
            papers.append(
                Paper(
                    id=paper_id,
                    title=" ".join(entry.findtext(f"{ATOM}title", "").split()),
                    abstract=" ".join(entry.findtext(f"{ATOM}summary", "").split()),
                    url=f"https://arxiv.org/abs/{paper_id}",
                    pdf_url=validate_pdf_url(pdf),
                    authors=[a.findtext(f"{ATOM}name", "") for a in entry.findall(f"{ATOM}author")],
                    published=entry.findtext(f"{ATOM}published", ""),
                )
            )
        if len(self.cache) >= 100:
            self.cache.pop(next(iter(self.cache)))
        self.cache[cache_key] = papers
        return papers

    async def download(self, url: str, destination: Path, max_bytes: int) -> Path:
        url = validate_pdf_url(url)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f"{destination.name}.{uuid4().hex}.part")
        try:
            async with self.lock:
                for _ in range(4):
                    await self._wait()
                    async with self.http.stream(
                        "GET", url, timeout=30, follow_redirects=False
                    ) as r:
                        if r.is_redirect:
                            url = validate_pdf_url(urljoin(url, r.headers.get("location", "")))
                            continue
                        r.raise_for_status()
                        size = 0
                        with temporary.open("wb") as output:
                            async for chunk in r.aiter_bytes():
                                size += len(chunk)
                                if size > max_bytes:
                                    raise ResearchError("PDF 超过允许下载大小")
                                output.write(chunk)
                        with temporary.open("rb") as source:
                            if source.read(5) != b"%PDF-":
                                raise ResearchError("下载内容不是有效 PDF")
                        try:
                            os.link(temporary, destination)
                        except FileExistsError:

                            def digest(path: Path) -> bytes:
                                with path.open("rb") as source:
                                    return hashlib.file_digest(source, "sha256").digest()

                            if await asyncio.to_thread(
                                digest, temporary
                            ) != await asyncio.to_thread(digest, destination):
                                raise ResearchError(
                                    "同一论文的 PDF 快照发生冲突；保留已发布原件"
                                ) from None
                        return destination
                raise ResearchError("PDF 重定向次数过多")
        finally:
            temporary.unlink(missing_ok=True)


def _parse_worker(path: str, max_pages: int, sender: Any, max_rss_bytes: int) -> None:
    try:
        import resource

        from pypdf import PdfReader

        resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
        if sys.platform == "linux":
            resource.setrlimit(resource.RLIMIT_AS, (max_rss_bytes * 2, max_rss_bytes * 2))
        reader = PdfReader(path, strict=False)
        if reader.is_encrypted or len(reader.pages) > max_pages:
            raise ValueError("encrypted or page limit exceeded")
        pages: list[tuple[int, str]] = []
        total = 0
        for index, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            total += len(text)
            if len(text) > 60_000 or total > 600_000:
                raise ValueError("text limit exceeded")
            if text:
                pages.append((index, text))
        sender.send((True, pages))
    except Exception:
        sender.send((False, "PDF 无法解析、已加密或超过解析上限"))
    finally:
        sender.close()


async def parse_pdf(
    path: Path, max_pages: int, wall_seconds: float = 30, max_rss_bytes: int = 512 * 1024 * 1024
) -> list[tuple[int, str]]:
    """Parse in a killable child so a malformed PDF cannot outlive its wall-clock budget."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_parse_worker, args=(str(path), max_pages, sender, max_rss_bytes), daemon=True
    )
    process.start()
    sender.close()
    try:
        deadline = time.monotonic() + wall_seconds
        monitor = psutil.Process(process.pid)
        while not receiver.poll():
            if not process.is_alive() or time.monotonic() >= deadline:
                raise ResearchError("PDF 解析失败或超时")
            try:
                if monitor.memory_info().rss > max_rss_bytes:
                    raise ResearchError("PDF 解析超过内存预算")
            except psutil.Error as exc:
                raise ResearchError("无法监测 PDF 子进程内存，已停止解析") from exc
            await asyncio.sleep(0.01)
        ok, value = receiver.recv()
        if not ok:
            raise ResearchError(value)
        if not value:
            raise ResearchError("PDF 没有可提取正文，可能需要 OCR")
        return value
    finally:
        receiver.close()
        if process.is_alive():
            process.terminate()
        await asyncio.to_thread(process.join, 2)
        process.close()
