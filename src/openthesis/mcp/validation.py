"""Reproducible real-service smoke checks, without an LLM key or fabricated quality scores."""

import time
from datetime import UTC, datetime
from typing import Any

from openthesis.config import Settings
from openthesis.domain import ResearchError
from openthesis.mcp.client import research_client


async def check_research_mcp(settings: Settings, page_end: int = 5) -> dict[str, Any]:
    report: dict[str, Any] = {
        "check": "research_mcp_live",
        "checked_at": datetime.now(UTC).isoformat(),
        "model_called": False,
        "status": "failed",
        "checks": [],
        "limitations": [
            "Single-paper/tool smoke check, not a model research-quality benchmark.",
            "OCR disabled unless explicitly configured; table numbers need visual verification.",
        ],
    }
    async with research_client(settings, force=True) as client:
        assert client is not None
        checks = report["checks"]

        async def measure(name: str, operation: Any) -> None:
            start = time.monotonic()
            try:
                details = await operation()
                checks.append(
                    {
                        "tool": name,
                        "status": "passed",
                        **details,
                        "seconds": round(time.monotonic() - start, 2),
                    }
                )
            except Exception as exc:
                checks.append(
                    {
                        "tool": name,
                        "status": "failed",
                        "error_type": type(exc).__name__,
                        "message": str(exc)
                        if isinstance(exc, ResearchError)
                        else "工具或返回格式异常",
                        "seconds": round(time.monotonic() - start, 2),
                    }
                )

        async def discovery() -> dict[str, Any]:
            result = await client.search(
                "ReAct Synergizing Reasoning and Acting in Language Models", 5
            )
            if not any(
                work.arxiv_id
                and work.arxiv_id.split("v", 1)[0] == "2210.03629"
                and "react" in work.title.casefold()
                for work in result.works
            ):
                raise ResearchError("OpenAlex 未检索到预期的 ReAct 论文")
            return {
                "works": [
                    {"id": w.id, "title": w.title, "doi": w.doi, "arxiv_id": w.arxiv_id}
                    for w in result.works
                ]
            }

        async def document() -> dict[str, Any]:
            result = await client.parse("2210.03629v3", page_end)
            if not result.pages or "react" not in " ".join(p.text for p in result.pages).casefold():
                raise ResearchError("Docling 未提取到预期论文正文")
            return {
                "source_url": result.source_url,
                "pdf_sha256": result.pdf_sha256,
                "total_pdf_pages": result.total_pdf_pages,
                "extracted_page_indices": [p.page for p in result.pages],
                "text_characters": sum(len(p.text) for p in result.pages),
                "tables": [{"page": t.page, "characters": len(t.markdown)} for t in result.tables],
                "ocr_enabled": result.ocr_enabled,
            }

        async def web_search() -> dict[str, Any]:
            result = await client.search_web("ReAct language models react-lm.github.io", 3)
            if not result.results:
                raise ResearchError("Firecrawl 搜索返回为空")
            return {"results": [hit.model_dump() for hit in result.results]}

        async def webpage() -> dict[str, Any]:
            result = await client.scrape("https://react-lm.github.io/")
            if "react" not in result.markdown.casefold():
                raise ResearchError("Firecrawl 未读取到预期项目正文")
            return {
                "source_url": result.source_url,
                "title": result.title,
                "characters": len(result.markdown),
                "content_sha256": result.content_sha256,
                "truncated": result.truncated,
            }

        await measure("openalex_search", discovery)
        await measure("docling_parse", document)
        await measure("firecrawl_search", web_search)
        await measure("firecrawl_scrape", webpage)
        report["status"] = "passed" if all(c["status"] == "passed" for c in checks) else "failed"
    return report
