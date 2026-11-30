"""Bounded real-model off/on smoke using a frozen, previously verified public ReAct PDF.

This records execution and mechanical provenance, never semantic accuracy or user benefit.
"""

import argparse
import asyncio
import json
import tempfile
import time
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from openthesis.__main__ import emit_report
from openthesis.config import Settings
from openthesis.domain import Evidence, Paper, ResearchRequest, verify_report
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient, parse_pdf
from openthesis.storage import Repository

SOURCE_CHECK = Path(__file__).resolve().parents[1] / "docs/validation/2026-11-29-arxiv-check.json"


def safe_failure(error: Exception) -> dict[str, Any]:
    """Persist only typed diagnostics; upstream messages can echo credentials."""
    result: dict[str, Any] = {"error_type": type(error).__name__}
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and 100 <= status <= 599:
        result["http_status"] = status
        return result
    # Match fixed categories; never persist exception messages, inputs or arbitrary paths.
    text = str(error)
    known_categories = {
        "Invalid JSON": "report_schema_invalid",
        "Supporting quote not found": "quote_not_found",
        "Unknown evidence ID": "unknown_evidence",
        "matching supporting quote": "quote_count_mismatch",
        "模型未完成报告": "model_output_incomplete",
    }
    categories = [code for marker, code in known_categories.items() if marker in text]
    if categories:
        result["failure_categories"] = categories
    cause = error.__cause__
    if isinstance(cause, ValidationError):
        allowed_fields = set(ResearchRequest.model_fields) | {
            "summary",
            "coverage",
            "claims",
            "limitations",
            "open_questions",
            "statement",
            "evidence_ids",
            "supporting_quotes",
            "kind",
        }
        result["validation_issues"] = [
            {
                "type": issue["type"],
                "field": ".".join(str(part) for part in issue["loc"] if part in allowed_fields),
            }
            for issue in cause.errors(include_input=False, include_context=False, include_url=False)
        ][:12]
    return result


async def run(pdf: Path, output: Path, reasoning_effort: str | None = None) -> dict[str, Any]:
    settings = Settings()
    if not settings.openai_api_key:
        raise ValueError("Configure the model key locally")
    if settings.model.startswith("deepseek") and not settings.model_base_url:
        raise ValueError("Configure OPENTHESIS_MODEL_BASE_URL for the intended provider")
    reference = json.loads(await asyncio.to_thread(SOURCE_CHECK.read_text))
    digest = await asyncio.to_thread(lambda: sha256(pdf.read_bytes()).hexdigest())
    if digest != reference["pdf_sha256"]:
        raise ValueError("PDF must match the verified public ReAct source snapshot")
    pages = await parse_pdf(pdf, 150)
    paper_id = reference["paper"]["id"]
    result: dict[str, Any] = {
        "scope": "real_model_guidance_ablation_smoke",
        "model": settings.model,
        "paper_id": paper_id,
        "pdf_sha256": digest,
        "parsed_pages": len(pages),
        "semantic_quality_measured": False,
        "human_reviewed": False,
        "fresh_external_sources_used": False,
        "reasoning_effort": reasoning_effort,
        "protocol_version": 2,
        "variants": [],
    }
    topic = (
        "仅根据已经保存的 ReAct 论文原文，用中文给出不超过三条核心方法与实验条件主张，"
        "明确局限并逐条给出精确原文支持。请只使用本任务已保存的论文，不重新联网检索。"
    )

    def frozen_sources(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "Frozen-source smoke: external discovery disabled", request=request
        )

    with tempfile.TemporaryDirectory(prefix="openthesis-ablation-") as directory:
        root = Path(directory)
        for enabled in [False, True]:
            variant: dict[str, Any] = {"guidance_enabled": enabled, "status": "failed"}
            started = time.monotonic()
            repo = Repository(f"sqlite+aiosqlite:///{root}/{'on' if enabled else 'off'}.db")
            try:
                await repo.initialize()
                request = ResearchRequest(
                    topic=topic, max_papers=1, max_tool_calls=14, max_turns=8, timeout_seconds=150
                )
                task = await repo.create_task(request, "live")
                owner = "ablation"
                await repo.claim(owner, 200)
                await repo.save_paper(
                    task["id"],
                    owner,
                    Paper(
                        id=paper_id,
                        title=reference["paper"]["title"],
                        abstract="Frozen public paper; see saved original pages.",
                        url=reference["paper"]["source_url"],
                        pdf_url=reference["paper"]["pdf_url"],
                    ),
                )
                await repo.save_evidence(
                    task["id"],
                    owner,
                    [
                        Evidence(
                            id=f"react-{page}",
                            paper_id=paper_id,
                            title=reference["paper"]["title"],
                            source_url=reference["paper"]["source_url"],
                            page=page,
                            text=text,
                            snapshot_sha256=digest,
                        ).with_hash()
                        for page, text in pages
                    ],
                )
                configured = settings.model_copy(
                    update={
                        "guidance_enabled": enabled,
                        "research_mcp_enabled": False,
                        "knowledge_backend": "local",
                        "guidance_backend": "local",
                        "model_reasoning_effort": reasoning_effort,
                    }
                )
                async with httpx.AsyncClient(transport=httpx.MockTransport(frozen_sources)) as http:
                    engine = SDKResearchEngine(configured, ArxivClient(http), KnowledgeService())
                    async with asyncio.timeout(request.timeout_seconds):
                        outcome = await engine.run(task["id"], owner, request, repo)
                errors = verify_report(outcome.report, await repo.evidence(task["id"]))
                variant.update(
                    status="passed" if not errors else "failed",
                    provenance_errors=len(errors),
                    claim_count=len(outcome.report.claims),
                    coverage=outcome.report.coverage,
                    tool_calls=outcome.usage["tool_calls"],
                    model_requests=outcome.usage["model_requests"],
                    total_tokens=outcome.usage["total_tokens"],
                    guidance_calls=outcome.usage["guidance_calls"],
                    context_peak_input_bytes=outcome.usage["context_peak_input_bytes"],
                    summary_policy=outcome.usage["summary_policy"],
                )
            except Exception as error:
                variant.update(safe_failure(error))
            finally:
                variant["elapsed_seconds"] = round(time.monotonic() - started, 2)
                if "task" in locals():
                    saved = await repo.get_task(task["id"])
                    if saved:
                        variant["observed_usage"] = saved["usage"]
                        events = await repo.events(task["id"])
                        variant["event_kinds"] = dict(Counter(event["kind"] for event in events))
                await repo.close()
            result["variants"].append(variant)
            emit_report(result, output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("data/agent-ablation.json"))
    parser.add_argument("--reasoning-effort", choices=["none", "low", "medium", "high", "max"])
    args = parser.parse_args()
    if args.pdf.resolve() == args.output.resolve():
        raise SystemExit("Output cannot replace the source PDF")
    result = asyncio.run(run(args.pdf, args.output, args.reasoning_effort))
    raise SystemExit(0 if all(v["status"] == "passed" for v in result["variants"]) else 1)


if __name__ == "__main__":
    main()
