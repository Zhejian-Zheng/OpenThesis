"""Local, single-user HTTP workbench. External deployment requires an authentication boundary."""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import token_urlsafe
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import Response

from openthesis.config import Settings
from openthesis.conversation_api import register_conversation_routes
from openthesis.demo import DemoEngine
from openthesis.domain import MemoryInput, Paper, ResearchError, ResearchRequest
from openthesis.guidance import GuidanceService
from openthesis.knowledge import DifyClient, KnowledgeService
from openthesis.memory_api import register_memory_routes
from openthesis.research.context import evidence_excerpt
from openthesis.research.documents import (
    paper_from_url,
    save_upload,
    task_pdf_path,
    validate_inputs,
)
from openthesis.research.engine import Engine, SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from openthesis.streaming import task_events
from openthesis.worker import Worker
from openthesis.workspace_api import register_workspace_routes

WEB = Path(__file__).parent / "web"
logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        repo = Repository(settings.db_url)
        try:
            try:
                if settings.db_url.startswith("sqlite"):
                    await repo.initialize()
                else:
                    await repo.list_tasks(limit=1)  # Production schema is managed by Alembic.
            except Exception as exc:
                logger.error("database_startup_failed type=%s", type(exc).__name__)
                raise RuntimeError("数据库初始化失败；请检查连接配置与迁移") from None
            async with httpx.AsyncClient(
                headers={"User-Agent": settings.contact},
                limits=httpx.Limits(max_connections=4),
                timeout=30,
            ) as http:
                dify = (
                    DifyClient(
                        http,
                        settings.dify_base_url,
                        settings.dify_dataset_id,
                        settings.dify_api_key.get_secret_value(),
                    )
                    if settings.knowledge_backend == "dify"
                    else None
                )
                selected_engine = engine or (
                    DemoEngine()
                    if settings.mode == "demo"
                    else SDKResearchEngine(
                        settings,
                        ArxivClient(http),
                        KnowledgeService(dify, settings.dify_index_timeout),
                        guidance=GuidanceService(
                            dify=(
                                DifyClient(
                                    http,
                                    settings.dify_base_url,
                                    settings.guidance_dataset_id,
                                    settings.dify_api_key.get_secret_value(),
                                )
                                if settings.guidance_enabled and settings.guidance_backend == "dify"
                                else None
                            )
                        ),
                    )
                )
                worker = Worker(repo, selected_engine, settings)
                app.state.repo, app.state.worker = repo, worker
                worker.start()
                try:
                    yield
                finally:
                    await worker.close()
        finally:
            await repo.close()

    app = FastAPI(
        title="OpenThesis", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.state.settings = settings
    app.state.live_ready = (
        settings.mode == "demo"
        or engine is not None
        or bool(settings.openai_api_key and settings.model)
    )
    register_workspace_routes(app)
    if settings.conversations_enabled:
        register_conversation_routes(app)
        register_memory_routes(app)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.middleware("http")
    async def local_browser_boundary(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if (origin and urlsplit(origin).netloc != request.url.netloc) or (
                request.headers.get("sec-fetch-site") == "cross-site"
            ):
                return PlainTextResponse("Cross-origin writes are disabled", status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault(
            "Content-Security-Policy",
            (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
            ),
        )
        return response

    async def require_task(task_id: UUID) -> dict[str, Any]:
        task = await app.state.repo.get_task(str(task_id))
        if task is None:
            raise HTTPException(404, "任务不存在")
        return task

    async def pdf_available(task_id: str, raw: dict[str, Any] | None) -> bool:
        if raw is None or raw["pdf_url"].startswith("demo://"):
            return False
        path = await asyncio.to_thread(task_pdf_path, settings, task_id, Paper.model_validate(raw))
        return await asyncio.to_thread(path.is_file)

    def require_live_ready() -> None:
        if (
            settings.mode == "live"
            and engine is None
            and not (settings.openai_api_key and settings.model)
        ):
            raise HTTPException(
                503, "请配置 OPENTHESIS_OPENAI_API_KEY 与 OPENTHESIS_MODEL，或显式启动演示模式"
            )

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(WEB / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(WEB / "favicon.svg", media_type="image/svg+xml")

    @app.get("/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        nonce = token_urlsafe(24)
        page = get_swagger_ui_html(openapi_url="/openapi.json", title="OpenThesis API")
        html = page.body.decode().replace("<script>", f'<script nonce="{nonce}">')
        return HTMLResponse(
            html,
            headers={
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net "
                    f"'nonce-{nonce}'; "
                    "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
                    "img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; "
                    "frame-ancestors 'none'; base-uri 'none'"
                )
            },
        )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        await app.state.repo.list_tasks(limit=1)
        return {
            "status": "ok",
            "mode": settings.mode,
            "conversations_available": settings.conversations_enabled,
            "knowledge_backend": settings.knowledge_backend,
            "guidance_backend": settings.guidance_backend,
            "guidance_enabled": settings.guidance_enabled,
            "cloud_knowledge_available": settings.knowledge_backend == "dify"
            or (settings.guidance_enabled and settings.guidance_backend == "dify"),
            "live_ready": bool(settings.openai_api_key and settings.model),
            "single_user": True,
        }

    @app.post("/api/tasks", status_code=202)
    async def create_task(body: ResearchRequest) -> dict[str, Any]:
        require_live_ready()
        if not body.paper_urls:
            links = []
            for value in re.findall(r"https://[^\s<>]+", body.topic):
                value = value.rstrip(".,;。，；)")
                try:
                    paper_from_url(value)
                    links.append(value)
                except ResearchError:
                    if value == body.topic:
                        raise HTTPException(422, "该链接来源暂不支持直接下载，请上传 PDF") from None
            if links:
                if len(links) > 8:
                    raise HTTPException(422, "每个任务最多输入 8 个论文链接")
                body = ResearchRequest.model_validate(
                    {
                        **body.model_dump(),
                        "paper_urls": links,
                        "topic": "请分析输入论文的方法、实验结果与局限。"
                        if body.topic in links
                        else body.topic,
                    }
                )
        if settings.mode == "demo" and (body.paper_urls or body.document_ids):
            raise HTTPException(409, "演示模式不读取真实输入；请配置模型并切换 live 模式")
        try:
            await validate_inputs(body, settings)
        except ResearchError as exc:
            raise HTTPException(422, str(exc)) from None
        return await app.state.repo.create_task(body, settings.mode)

    @app.post("/api/documents", status_code=201)
    async def upload_pdf(request: Request) -> dict[str, Any]:
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/pdf":
            raise HTTPException(415, "请直接上传 application/pdf 文件")
        try:
            async with asyncio.timeout(60):
                return await save_upload(request.stream(), settings)
        except ResearchError as exc:
            raise HTTPException(413 if "大小" in str(exc) else 422, str(exc)) from None
        except TimeoutError:
            raise HTTPException(408, "PDF 上传超时") from None

    @app.get("/api/tasks")
    async def list_tasks() -> list[dict[str, Any]]:
        from sqlalchemy import select

        from openthesis.conversation_store import ConversationTurnRow

        tasks = await app.state.repo.list_tasks()
        async with app.state.repo.sessions() as session:
            links = dict(
                (
                    await session.execute(
                        select(
                            ConversationTurnRow.task_id, ConversationTurnRow.conversation_id
                        ).where(ConversationTurnRow.task_id.in_([task["id"] for task in tasks]))
                    )
                ).all()
            )
        return [{**task, "conversation_id": links.get(task["id"])} for task in tasks]

    @app.get("/api/tasks/{task_id}")
    async def task_detail(task_id: UUID) -> dict[str, Any]:
        return await require_task(task_id)

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel_task(task_id: UUID) -> dict[str, Any]:
        await require_task(task_id)
        if not await app.state.repo.cancel(str(task_id)):
            raise HTTPException(409, "任务已经结束")
        app.state.worker.cancel_active(str(task_id))
        return await require_task(task_id)

    @app.post("/api/tasks/{task_id}/retry", status_code=202)
    async def retry_task(task_id: UUID) -> dict[str, Any]:
        task = await require_task(task_id)
        require_live_ready()
        if task["mode"] != settings.mode:
            raise HTTPException(409, "请切换回任务原本的运行模式再重试")
        from openthesis.conversation_store import ConversationConflict

        try:
            retried = await app.state.repo.retry(str(task_id))
        except ConversationConflict as error:
            raise HTTPException(409, str(error)) from None
        if not retried:
            raise HTTPException(409, "只有失败、取消或证据有限的任务可以重试")
        return await require_task(task_id)

    @app.get("/api/tasks/{task_id}/events")
    async def events(task_id: UUID, after: int = Query(default=0, ge=0)) -> list[dict[str, Any]]:
        await require_task(task_id)
        return await app.state.repo.events(str(task_id), after)

    @app.get("/api/tasks/{task_id}/stream")
    async def stream(
        task_id: UUID, request: Request, after: int = Query(default=0, ge=0)
    ) -> StreamingResponse:
        await require_task(task_id)
        try:
            header_cursor = int(request.headers.get("last-event-id", "0"))
            if header_cursor < 0:
                raise ValueError
            cursor = max(after, header_cursor)
        except ValueError:
            raise HTTPException(422, "无效的事件恢复标识") from None
        if cursor > await app.state.repo.latest_event_id(str(task_id)):
            raise HTTPException(409, "事件恢复标识超过当前任务记录")
        return StreamingResponse(
            task_events(app.state.repo, str(task_id), cursor, request.is_disconnected),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/tasks/{task_id}/papers")
    async def papers(task_id: UUID) -> list[dict[str, Any]]:
        await require_task(task_id)
        return await app.state.repo.papers(str(task_id))

    @app.get("/api/tasks/{task_id}/evidence")
    async def evidence(task_id: UUID) -> list[dict[str, Any]]:
        await require_task(task_id)
        return [e.model_dump() for e in await app.state.repo.evidence(str(task_id))]

    @app.get("/api/tasks/{task_id}/evidence/catalog")
    async def evidence_catalog(
        task_id: UUID,
        offset: int = Query(default=0, ge=0, le=2000),
        limit: int = Query(default=24, ge=1, le=24),
    ) -> dict[str, Any]:
        await require_task(task_id)
        refs = await app.state.repo.evidence_catalog(str(task_id), offset=offset, limit=limit + 1)
        saved = {p["id"]: p for p in await app.state.repo.papers(str(task_id))}
        for ref in refs[:limit]:
            ref["pdf_available"] = await pdf_available(str(task_id), saved.get(ref["paper_id"]))
        return {
            "evidence": refs[:limit],
            "next_offset": offset + limit if len(refs) > limit else None,
        }

    @app.get("/api/tasks/{task_id}/evidence/{evidence_id}")
    async def evidence_detail(
        task_id: UUID,
        evidence_id: str,
        start: int = Query(default=0, ge=0, le=60000),
        length: int = Query(default=4000, ge=1, le=16000),
    ) -> dict[str, Any]:
        await require_task(task_id)
        item = await app.state.repo.get_evidence(str(task_id), evidence_id)
        if item is None:
            raise HTTPException(404, "证据不存在")
        paper = next(
            (p for p in await app.state.repo.papers(str(task_id)) if p["id"] == item.paper_id), None
        )
        return {
            **json.loads(evidence_excerpt(item, start, length, settings.context_tool_output_bytes)),
            "title": item.title,
            "pdf_available": await pdf_available(str(task_id), paper),
        }

    @app.get("/api/tasks/{task_id}/pdf")
    async def pdf(task_id: UUID, paper_id: str = Query(max_length=200)) -> FileResponse:
        await require_task(task_id)
        paper = next(
            (p for p in await app.state.repo.papers(str(task_id)) if p["id"] == paper_id), None
        )
        if paper is None or paper["pdf_url"].startswith("demo://"):
            raise HTTPException(404, "未保存该论文 PDF")
        path = await asyncio.to_thread(
            task_pdf_path, settings, str(task_id), Paper.model_validate(paper)
        )
        if not path.is_file():
            raise HTTPException(404, "PDF 尚未下载")
        return FileResponse(path, media_type="application/pdf", filename="paper.pdf")

    @app.get("/api/tasks/{task_id}/report.md", response_class=PlainTextResponse)
    async def report(
        task_id: UUID, revision: int | None = Query(default=None, ge=1)
    ) -> PlainTextResponse:
        task = await require_task(task_id)
        from openthesis.workspace_export import workspace_markdown
        from openthesis.workspace_storage import get_workspace

        workspace = await get_workspace(app.state.repo, str(task_id), revision)
        if revision is not None and workspace is None:
            raise HTTPException(404, "工作台版本不存在")
        if workspace is not None:
            filename = f"research-{task_id}-v{workspace['revision']}.md"
            return PlainTextResponse(
                workspace_markdown(task["request"]["topic"], workspace),
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        result = task["report"]
        if not result:
            raise HTTPException(409, "报告尚未完成")
        lines = [
            f"# {task['request']['topic']}",
            "",
            f"运行模式：{task['mode']}",
            "原文引用经过机械校验；语义支持仍需核验。",
            "覆盖：模型判断充分。" if result.get("coverage") == "sufficient" else "覆盖：有限。",
            "证据不足，不形成结论。"
            if result.get("decision") == "insufficient_evidence"
            else "摘要绑定已引用主张。"
            if task["usage"].get("summary_policy") == "claim_bound_v1"
            else "旧版摘要未做主张绑定。",
            "",
            result.get("abstention_reason", "")
            if result.get("decision") == "insufficient_evidence"
            else result["summary"],
            "",
            "## 研究发现",
            "",
        ]
        for claim in result["claims"]:
            lines.extend(
                [
                    f"- {claim['statement']} [{', '.join(claim['evidence_ids'])}]",
                    "  类型："
                    + {
                        "author_result": "作者报告",
                        "synthesis": "系统综合",
                        "hypothesis": "待验证假设",
                    }.get(claim.get("kind"), "未分类主张"),
                    f"  限制：{claim['limitations']}" if claim["limitations"] else "",
                ]
            )
            for quote in claim["supporting_quotes"]:
                lines.append("> " + " ".join(quote.split()))
        lines.extend(["", "## 局限与未解决问题", ""])
        lines.extend(f"- {x}" for x in result["limitations"] + result["open_questions"])
        lines.extend(["", "## 原文证据", ""])
        cited = {identifier for claim in result["claims"] for identifier in claim["evidence_ids"]}
        for item in await app.state.repo.evidence(str(task_id)):
            if item.id not in cited:
                continue
            locator = f"PDF 第 {item.page} 页" if item.source_kind == "pdf" else "网页摘录"
            lines.append(f"- {item.id}：[{item.title}]({item.source_url})，{locator}")
            if item.snapshot_sha256:
                lines.append(f"  - PDF SHA-256：{item.snapshot_sha256}")
        lines.extend(["", "引用结构已检查；语义支持与实验可比性仍需人工核对。"])
        return PlainTextResponse(
            "\n".join(lines),
            headers={"Content-Disposition": f'attachment; filename="research-{task_id}.md"'},
        )

    @app.get("/api/memories")
    async def memories() -> list[dict[str, Any]]:
        return await app.state.repo.list_memories()

    @app.put("/api/memories")
    async def put_memory(body: MemoryInput) -> dict[str, Any]:
        if "/" in body.key:
            raise HTTPException(422, "记忆键不能包含斜杠")
        await app.state.repo.put_memory(body)
        return {"key": body.key, "source": "user_confirmed"}

    @app.delete("/api/memories/{key}", status_code=204)
    async def delete_memory(key: str) -> None:
        if not await app.state.repo.delete_memory(key):
            raise HTTPException(404, "记忆不存在")

    return app
