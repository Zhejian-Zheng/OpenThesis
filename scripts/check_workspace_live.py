"""Explicit, bounded provider smoke using two public papers from a frozen suite.

This is an execution check, never a human quality score. No production tasks are touched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx

from openthesis.benchmark import FrozenSuite
from openthesis.config import Settings
from openthesis.domain import (
    Evidence,
    Paper,
    ResearchRequest,
    TaskStatus,
    finalize_report,
    verify_report,
)
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from openthesis.workspace import build_workspace
from openthesis.workspace_storage import get_workspace


async def check(suite_path: Path, output: Path) -> dict[str, Any]:
    suite_bytes = await asyncio.to_thread(suite_path.read_bytes)
    suite = FrozenSuite.model_validate_json(suite_bytes)
    papers = [paper for paper in suite.papers if paper.id in {"react", "reflexion"}]
    if len(papers) != 2:
        raise ValueError("Smoke requires frozen ReAct and Reflexion papers")
    settings = Settings()
    if settings.mode != "live" or settings.openai_api_key is None:
        raise ValueError("An explicitly configured live provider is required")
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    settings = settings.model_copy(update={"artifact_dir": output / "artifacts"})
    repo = Repository(f"sqlite+aiosqlite:///{output / 'smoke.db'}")
    request = ResearchRequest(
        topic=(
            "只依据已冻结 ReAct 和 Reflexion 原文，核对两者的核心贡献和反馈机制。"
            "最多4条原子主张，不做性能排名；未读取或缺失的条件明确标注，不推断论文未报告。"
        ),
        structured_reading=True,
        semantic_review=True,
        source_scope="frozen",
        subquestions=["ReAct 如何把推理与行动结合？", "Reflexion 如何使用反馈改进后续尝试？"],
        max_papers=2,
        max_turns=6,
        max_tool_calls=8,
        timeout_seconds=180,
    )
    summary: dict[str, Any] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "execution_backend": "configured_provider",
        "suite_file_sha256": sha256(suite_bytes).hexdigest(),
        "model": settings.model,
        "context_max_input_bytes": settings.context_max_input_bytes,
        "context_window_budget_tokens": settings.context_window_budget_tokens,
        "paper_versions": {paper.id: paper.version for paper in papers},
        "parsed_pages": sum(len(paper.pages) for paper in papers),
        "budget": {
            key: getattr(request, key) for key in ("max_turns", "max_tool_calls", "timeout_seconds")
        },
        "human_review": "unreviewed",
        "quality_score": None,
    }
    try:
        await repo.initialize()
        task = await repo.create_task(request, "live")
        task_id = task["id"]
        owner = "isolated-workspace-smoke"
        await repo.claim(owner, 240)
        for paper in papers:
            await repo.save_paper(
                task_id,
                owner,
                Paper(
                    id=paper.id,
                    title=paper.title,
                    abstract="",
                    url=paper.source_url,
                    pdf_url=paper.source_url,
                ),
            )
        pages = [
            Evidence(
                id=page.id,
                paper_id=paper.id,
                title=paper.title,
                source_url=paper.source_url,
                page=page.page,
                text=page.text,
                content_hash=page.content_sha256,
                snapshot_sha256=paper.snapshot_sha256 or "",
                parser_version=paper.parser_version,
            )
            for paper in papers
            for page in paper.pages
        ]
        await repo.save_evidence(task_id, owner, pages)
        async with httpx.AsyncClient() as client:
            engine = SDKResearchEngine(
                settings, ArxivClient(client), KnowledgeService(), frozen=True
            )
            try:
                async with asyncio.timeout(request.timeout_seconds):
                    outcome = await engine.run(task_id, owner, request, repo)
                report, binding = finalize_report(outcome.report, pages)
                workspace = build_workspace(report, pages, outcome.reading, outcome.research_plan)
                workspace["semantic_review"] = outcome.semantic_review
                status = (
                    TaskStatus.COMPLETED if report.coverage == "sufficient" else TaskStatus.PARTIAL
                )
                await repo.finish(
                    task_id,
                    owner,
                    status,
                    report=report.model_dump(),
                    usage={**outcome.usage, **binding},
                    workspace=workspace,
                )
                assert await get_workspace(repo, task_id) is not None
                (output / "workspace.json").write_text(
                    json.dumps(workspace, ensure_ascii=False, indent=2)
                )
                summary.update(
                    {
                        "status": status.value,
                        "decision": report.decision,
                        "claims": len(report.claims),
                        "citation_errors": len(verify_report(report, pages)),
                        "readcards": len(workspace["readcards"]),
                        "experiments": len(workspace["experiments"]),
                        "comparisons": len(workspace["comparisons"]),
                        "provided_windows": len(workspace["plan"].get("read_windows", [])),
                        "subquestion_states": [
                            item["status"] for item in workspace["plan"].get("subquestions", [])
                        ],
                        "semantic_status": (outcome.semantic_review or {}).get(
                            "status", "not_requested"
                        ),
                        "semantic_labels": [
                            item["label"]
                            for item in (outcome.semantic_review or {}).get("assessments", [])
                        ],
                    }
                )
            except Exception as error:
                summary.update({"status": "failed", "error_type": type(error).__name__})
                await repo.finish(
                    task_id,
                    owner,
                    TaskStatus.FAILED,
                    error="Isolated smoke failed; see safe summary",
                )
        saved = await repo.get_task(task_id)
        summary["usage"] = {
            key: saved["usage"].get(key)
            for key in (
                "model_requests",
                "tool_calls",
                "total_tokens",
                "report_repair_attempts",
                "context_peak_input_bytes",
            )
        }
        summary["within_budget"] = (
            saved["usage"]["model_requests"] <= request.max_turns
            and saved["usage"]["tool_calls"] <= request.max_tool_calls
        )
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    finally:
        await repo.close()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = asyncio.run(check(args.suite, args.output))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
