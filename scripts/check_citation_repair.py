"""Real-model smoke over a frozen task's public PDF pages, in a temporary database.

--inject-invalid-draft exercises one real-model repair after a synthetic invalid span.
No original task, cloud dataset or environment configuration is modified.
"""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

import httpx
from agents import Model, OpenAIResponsesModel
from openai import AsyncOpenAI
from openai.types.responses import (
    Response,
    ResponseCompletedEvent,
    ResponseOutputMessage,
    ResponseOutputText,
    ResponseUsage,
)

from openthesis.__main__ import emit_report
from openthesis.config import Settings
from openthesis.domain import Paper, ReportValidationError, ResearchRequest, verify_report
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository


class InvalidThenRealModel(Model):
    def __init__(self, delegate: Model, evidence_id: str, invalid_end: int):
        self.delegate, self.evidence_id, self.invalid_end = delegate, evidence_id, invalid_end
        self.injected = False

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        return await self.delegate.get_response(*args, **kwargs)

    async def stream_response(self, *args: Any, **kwargs: Any) -> Any:
        if self.injected:
            async for event in self.delegate.stream_response(*args, **kwargs):
                yield event
            return
        self.injected = True
        data = {
            "summary": "待核查草稿",
            "coverage": "limited",
            "claims": [
                {
                    "statement": "待依据原文核查的方法主张",
                    "kind": "author_result",
                    "limitations": "待核查",
                    "citations": [
                        {"evidence_id": self.evidence_id, "start": 0, "end": self.invalid_end}
                    ],
                }
            ],
            "limitations": [],
            "open_questions": [],
        }
        response = Response(
            id="injected-invalid-span",
            created_at=0,
            model="synthetic-first-draft",
            object="response",
            parallel_tool_calls=False,
            tool_choice="auto",
            tools=[],
            output=[
                ResponseOutputMessage(
                    id="draft",
                    type="message",
                    role="assistant",
                    status="completed",
                    content=[
                        ResponseOutputText(
                            type="output_text", text=json.dumps(data), annotations=[]
                        )
                    ],
                )
            ],
            usage=ResponseUsage(
                input_tokens=0,
                input_tokens_details={"cached_tokens": 0, "cache_write_tokens": 0},
                output_tokens=0,
                output_tokens_details={"reasoning_tokens": 0},
                total_tokens=0,
            ),
        )
        yield ResponseCompletedEvent(
            type="response.completed", response=response, sequence_number=0
        )


async def run(source_task_id: str, inject: bool) -> dict[str, Any]:
    settings = Settings()
    source = Repository(settings.db_url)
    try:
        original = await source.get_task(source_task_id)
        if original is None:
            raise ValueError("Source task does not exist")
        pages = [
            page for page in await source.evidence(source_task_id) if page.source_kind == "pdf"
        ]
        papers = [Paper.model_validate(paper) for paper in await source.papers(source_task_id)]
    finally:
        await source.close()
    if not pages or not settings.openai_api_key:
        raise ValueError("Saved PDF pages and a local model key are required")
    target = next((page for page in pages if page.id == "e85830903bde237fd5bb9ded"), pages[0])
    pages = [page for page in pages if page.paper_id == target.paper_id]
    papers = [paper for paper in papers if paper.id == target.paper_id]
    result: dict[str, Any] = {
        "scope": "frozen_source_citation_smoke_not_semantic_evaluation",
        "injected_invalid_draft": inject,
        "source_pages": len(pages),
        "source_task_modified": False,
        "cloud_called": False,
        "fresh_discovery_enabled": False,
        "status": "failed",
        "human_reviewed": False,
    }
    configured = settings.model_copy(
        update={
            "research_mcp_enabled": False,
            "knowledge_backend": "local",
            "guidance_enabled": False,
        }
    )

    def no_discovery(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Frozen-source probe: discovery disabled", request=request)

    with tempfile.TemporaryDirectory(prefix="openthesis-citation-repair-") as directory:
        repo = Repository(f"sqlite+aiosqlite:///{Path(directory) / 'tasks.db'}")
        task = None
        try:
            await repo.initialize()
            request = ResearchRequest(
                topic=(
                    "仅用已经保存的论文原文，用中文给出不超过三条方法或实验设置要点及局限。"
                    "不要联网重新发现论文。先读取相关证据，直接复制工具给出的 citation 对象，"
                    "不要计算字符位置。"
                ),
                max_papers=1,
                max_tool_calls=8,
                max_turns=6,
                timeout_seconds=120,
            )
            task = await repo.create_task(request, "live")
            await repo.claim("smoke", 180)
            for paper in papers:
                await repo.save_paper(task["id"], "smoke", paper)
            await repo.save_evidence(task["id"], "smoke", pages)
            async with (
                httpx.AsyncClient(transport=httpx.MockTransport(no_discovery)) as http,
                AsyncOpenAI(
                    api_key=settings.openai_api_key.get_secret_value(),
                    base_url=settings.model_base_url,
                    timeout=40,
                    max_retries=0,
                ) as model_client,
            ):
                model: Model = OpenAIResponsesModel(
                    model=settings.model, openai_client=model_client
                )
                if inject:
                    model = InvalidThenRealModel(model, target.id, len(target.text) + 100)
                engine = SDKResearchEngine(
                    configured, ArxivClient(http), KnowledgeService(), model_override=model
                )
                async with asyncio.timeout(120):
                    outcome = await engine.run(task["id"], "smoke", request, repo)
            errors = verify_report(outcome.report, await repo.evidence(task["id"]))
            result.update(
                status="passed" if not errors else "failed",
                citation_errors=len(errors),
                claim_count=len(outcome.report.claims),
                coverage=outcome.report.coverage,
                repair_attempts=outcome.usage["report_repair_attempts"],
                forced_finalization=outcome.usage["report_finalization_forced"],
                citation_strategy=outcome.usage["citation_strategy"],
                context_peak_input_bytes=outcome.usage["context_peak_input_bytes"],
            )
        except Exception as error:
            result["error_type"] = type(error).__name__
            if isinstance(error, ReportValidationError):
                result["issues"] = [issue.safe_metadata() for issue in error.issues[:8]]
        finally:
            if task:
                result["usage"] = (await repo.get_task(task["id"]))["usage"]
                result["real_model_requests"] = result["usage"]["model_requests"] - int(inject)
            await repo.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-task-id", required=True)
    parser.add_argument("--inject-invalid-draft", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/citation-smoke.json"))
    args = parser.parse_args()
    try:
        result = asyncio.run(run(args.source_task_id, args.inject_invalid_draft))
    except Exception as error:
        result = {
            "scope": "frozen_source_citation_smoke_not_semantic_evaluation",
            "status": "failed",
            "error_type": type(error).__name__,
        }
    emit_report(result, args.output)
    raise SystemExit(0 if result["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
