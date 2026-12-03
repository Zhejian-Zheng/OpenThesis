"""Safe configuration diagnostics and an optional public-source integration check."""

from datetime import UTC, datetime
from hashlib import sha256
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from shutil import which
from typing import Any
from uuid import uuid4

import httpx

from openthesis.config import Settings
from openthesis.domain import ResearchError
from openthesis.research.sources import ArxivClient, parse_pdf


def configuration_report(settings: Settings) -> dict[str, Any]:
    missing = []
    if not settings.openai_api_key:
        missing.append("OPENTHESIS_OPENAI_API_KEY")
    if not settings.model.strip():
        missing.append("OPENTHESIS_MODEL")
    return {
        "configuration_valid": True,
        "mode": settings.mode,
        "live_model_ready": bool(settings.openai_api_key and settings.model.strip()),
        "knowledge_backend": settings.knowledge_backend,
        "guidance_backend": settings.guidance_backend,
        "guidance_enabled": settings.guidance_enabled,
        "model_base_override_configured": bool(settings.model_base_url),
        "report_model_enabled": bool(settings.report_model),
        "report_endpoint_override_configured": bool(settings.report_model_base_url),
        "training_capture_enabled": settings.training_capture_enabled,
        "guidance_dify_configured": bool(
            settings.dify_base_url and settings.guidance_dataset_id and settings.dify_api_key
        ),
        "research_mcp": {
            "enabled": settings.research_mcp_enabled,
            "docling_installed": find_spec("docling") is not None,
            "firecrawl_transport": settings.firecrawl_transport,
            "firecrawl_cli_installed": which("firecrawl") is not None,
        },
        "dify_configured": bool(
            settings.dify_base_url and settings.dify_dataset_id and settings.dify_api_key
        ),
        "database_backend": "postgresql" if settings.db_url.startswith("postgresql") else "sqlite",
        "external_connections_verified": False,
        "versions": {
            name: version(name) for name in ["openthesis", "openai-agents", "pypdf", "psutil"]
        },
        "missing_for_live": missing,
    }


async def check_public_source(settings: Settings, query: str, work_dir: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "check": "public_arxiv_pdf",
        "checked_at": datetime.now(UTC).isoformat(),
        "query": query,
        "status": "failed",
        "model_called": False,
    }
    async with httpx.AsyncClient(headers={"User-Agent": settings.contact}, timeout=30) as http:
        source = ArxivClient(http)
        try:
            papers = await source.search(query, 1)
            if not papers:
                raise ResearchError("未找到匹配论文，请调整查询")
            paper = papers[0]
            result["paper"] = {
                "id": paper.id,
                "title": paper.title,
                "source_url": paper.url,
                "pdf_url": paper.pdf_url,
            }
            destination = (
                work_dir / str(uuid4()) / (sha256(paper.pdf_url.encode()).hexdigest() + ".pdf")
            )
            await source.download(paper.pdf_url, destination, settings.max_pdf_bytes)
            pages = await parse_pdf(
                destination,
                settings.max_pdf_pages,
                max_rss_bytes=settings.max_pdf_memory_mb * 1024 * 1024,
            )
            result.update(
                status="passed",
                pdf_bytes=destination.stat().st_size,
                pdf_sha256=sha256(destination.read_bytes()).hexdigest(),
                extracted_pages=len(pages),
                text_characters=sum(len(text) for _, text in pages),
                pdf_page_indices=[page for page, _ in pages],
            )
        except Exception as exc:
            result.update(
                error_type=type(exc).__name__,
                message=str(exc)
                if isinstance(exc, ResearchError)
                else "公开源请求或 PDF 解析失败；未调用模型或知识库",
            )
    return result
