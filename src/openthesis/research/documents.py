"""Explicit paper inputs: content-addressed uploads and allowlisted scholarly HTTPS links."""

import asyncio
import hashlib
import os
import re
import tempfile
from collections.abc import AsyncIterable
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from openthesis.config import Settings
from openthesis.domain import Paper, ResearchError, ResearchRequest
from openthesis.research.sources import ARXIV_ID, pdf_snapshot_path

PDF_HOSTS = {
    "arxiv.org",
    "export.arxiv.org",
    "openreview.net",
    "aclanthology.org",
    "proceedings.mlr.press",
}


def is_pdf(path: Path) -> bool:
    with path.open("rb") as source:
        return source.read(5) == b"%PDF-"


def paper_from_url(value: str) -> Paper:
    try:
        parts = urlsplit(value.strip())
        if (
            parts.scheme != "https"
            or parts.netloc not in PDF_HOSTS
            or parts.fragment
            or any(ord(c) < 33 for c in value)
        ):
            raise ValueError
        if parts.netloc in {"arxiv.org", "export.arxiv.org"}:
            identifier = parts.path.removeprefix("/abs/").removeprefix("/pdf/")
            if identifier.endswith(".pdf"):
                identifier = identifier[:-4]
            if parts.query or not ARXIV_ID.fullmatch(identifier):
                raise ValueError
            return Paper(
                id=identifier,
                title=f"arXiv {identifier}",
                abstract="User-provided paper; read full text.",
                url=f"https://arxiv.org/abs/{identifier}",
                pdf_url=f"https://arxiv.org/pdf/{identifier}",
            )
        if parts.netloc == "openreview.net":
            query = parse_qs(parts.query, strict_parsing=True)
            identifier = query.get("id", [""])[0]
            if (
                parts.path not in {"/forum", "/pdf"}
                or set(query) != {"id"}
                or len(query["id"]) != 1
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier)
            ):
                raise ValueError
            url = "https://openreview.net/pdf?" + urlencode({"id": identifier})
        elif parts.netloc == "aclanthology.org":
            path = parts.path.rstrip("/")
            if path.endswith(".pdf"):
                path = path[:-4]
            if parts.query or not re.fullmatch(r"/[A-Za-z0-9._-]{1,180}", path):
                raise ValueError
            url = f"https://aclanthology.org{path}.pdf"
        else:
            if parts.query or not re.fullmatch(
                r"/v\d+/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)?\.(?:pdf|html)", parts.path
            ):
                raise ValueError
            path = parts.path
            if path.endswith(".html"):
                stem = path.rsplit("/", 1)[-1][:-5]
                path = path[:-5] + "/" + stem + ".pdf"
            url = urlunsplit(("https", parts.netloc, path, "", ""))
        identifier = "pdf-" + hashlib.sha256(url.encode()).hexdigest()[:32]
        return Paper(
            id=identifier,
            title=parts.hostname + " 论文",
            abstract="User-provided paper; read full text.",
            url=value.strip(),
            pdf_url=url,
            source_type="pdf",
        )
    except ValueError:
        raise ResearchError(
            "支持 arXiv、OpenReview、ACL Anthology、PMLR 的论文链接；其他来源请上传 PDF"
        ) from None


def document_path(settings: Settings, document_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{64}", document_id):
        raise ResearchError("无效 PDF 文件标识")
    return settings.artifact_dir / "_uploads" / (document_id + ".pdf")


async def save_upload(chunks: AsyncIterable[bytes], settings: Settings) -> dict[str, str | int]:
    directory = settings.artifact_dir / "_uploads"
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=directory, prefix=".upload-", suffix=".part")
    temporary = Path(name)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(descriptor, "wb") as output:
            async for block in chunks:
                size += len(block)
                if size > settings.max_pdf_bytes:
                    raise ResearchError("PDF 超过允许上传大小")
                digest.update(block)
                await asyncio.to_thread(output.write, block)
        if not await asyncio.to_thread(is_pdf, temporary):
            raise ResearchError("上传内容不是 PDF")
        identifier = digest.hexdigest()
        destination = document_path(settings, identifier)
        try:
            os.link(temporary, destination)
        except FileExistsError:
            if await file_digest(destination) != identifier:
                raise ResearchError("已保存 PDF 的哈希不匹配；原件未覆盖") from None
        return {"document_id": identifier, "bytes": size, "sha256": identifier}
    finally:
        await asyncio.to_thread(temporary.unlink, missing_ok=True)


async def file_digest(path: Path) -> str:
    def digest() -> str:
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()

    return await asyncio.to_thread(digest)


async def validate_inputs(request: ResearchRequest, settings: Settings) -> list[Paper]:
    papers = [paper_from_url(url) for url in request.paper_urls]
    for identifier in request.document_ids:
        path = document_path(settings, identifier)
        if (
            not path.is_file()
            or path.stat().st_size > settings.max_pdf_bytes
            or await file_digest(path) != identifier
        ):
            raise ResearchError("上传 PDF 不存在、过大或原件校验失败，请重新上传")
        papers.append(
            Paper(
                id="upload-" + identifier,
                title="上传 PDF " + identifier[:12],
                abstract="User-uploaded PDF; read full text.",
                url="upload://" + identifier,
                pdf_url="upload://" + identifier,
                source_type="upload",
            )
        )
    unique = {p.id: p for p in papers}
    if len(unique) > request.max_papers:
        raise ResearchError("输入论文数量超过全文阅读上限，请提高上限或减少输入")
    return list(unique.values())


def input_paper_ids(request: ResearchRequest) -> set[str]:
    return {paper_from_url(url).id for url in request.paper_urls} | {
        "upload-" + identifier for identifier in request.document_ids
    }


def task_pdf_path(settings: Settings, task_id: str, paper: Paper) -> Path:
    directory = settings.artifact_dir / task_id
    if paper.source_type == "arxiv":
        return pdf_snapshot_path(directory, paper.pdf_url)
    return directory / (hashlib.sha256(paper.pdf_url.encode()).hexdigest() + ".pdf")


async def download_paper_pdf(
    http: httpx.AsyncClient, url: str, destination: Path, max_bytes: int
) -> None:
    # Only fixed academic origins. Every redirect is revalidated; never fetch arbitrary
    # model-supplied origins, credentialed URLs, private IPs or publisher login pages.
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=destination.parent, prefix=".download-", suffix=".part")
    os.close(descriptor)
    temporary = Path(name)
    try:
        for _ in range(4):
            url = paper_from_url(url).pdf_url
            async with http.stream("GET", url, timeout=30, follow_redirects=False) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                response.raise_for_status()
                size = 0
                with await asyncio.to_thread(temporary.open, "wb") as output:
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise ResearchError("PDF 超过下载大小上限")
                        await asyncio.to_thread(output.write, chunk)
                if not await asyncio.to_thread(is_pdf, temporary):
                    raise ResearchError("链接未返回 PDF；可能需要登录，请下载后上传原件")
                try:
                    os.link(temporary, destination)
                except FileExistsError:
                    if await file_digest(temporary) != await file_digest(destination):
                        raise ResearchError("论文 PDF 快照冲突；已保留原件") from None
                return
        raise ResearchError("论文链接重定向次数过多")
    except httpx.HTTPError:
        raise ResearchError("论文 PDF 请求失败；请核对公开链接或上传原件") from None
    finally:
        await asyncio.to_thread(temporary.unlink, missing_ok=True)
