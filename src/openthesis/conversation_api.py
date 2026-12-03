"""Persistent conversation HTTP and reconnectable public event routes."""

from typing import Any
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from openthesis.conversation import ConversationCreate, MessageInput
from openthesis.conversation_store import (
    ConversationConflict,
    ConversationMissing,
    ConversationTurnRow,
    accept_message,
    conversation_events,
    create_conversation,
    lifecycle,
    list_conversations,
    snapshot,
)
from openthesis.domain import ResearchError


def register_conversation_routes(app: FastAPI) -> None:
    @app.exception_handler(ConversationMissing)
    async def missing_handler(request: Request, exc: ConversationMissing) -> Any:
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ConversationConflict)
    async def conflict_handler(request: Request, exc: ConversationConflict) -> Any:
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=409, content={"detail": str(exc)})

    async def require_snapshot(identifier: str, after: int = 0, limit: int = 200) -> dict[str, Any]:
        state = await snapshot(app.state.repo, identifier, after=after, limit=limit)
        if state is None:
            raise ConversationMissing("会话不存在")
        return state

    @app.post("/api/conversations", status_code=201)
    async def create(body: ConversationCreate) -> dict[str, Any]:
        return await create_conversation(
            app.state.repo,
            title=body.title,
            topic_id=str(body.topic_id) if body.topic_id else None,
            task_id=str(body.task_id) if body.task_id else None,
        )

    @app.get("/api/conversations")
    async def listing() -> dict[str, Any]:
        return {"conversations": await list_conversations(app.state.repo)}

    @app.get("/api/conversations/{conversation_id}")
    async def detail(conversation_id: UUID) -> dict[str, Any]:
        return await require_snapshot(str(conversation_id))

    @app.get("/api/conversations/{conversation_id}/messages")
    async def messages(
        conversation_id: UUID, after: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=200)
    ) -> dict[str, Any]:
        return await require_snapshot(str(conversation_id), after, limit)

    @app.post("/api/conversations/{conversation_id}/messages", status_code=202)
    async def post_message(conversation_id: UUID, body: MessageInput) -> dict[str, Any]:
        settings = app.state.settings
        if not getattr(
            app.state,
            "live_ready",
            settings.mode == "demo" or bool(settings.openai_api_key and settings.model),
        ):
            raise HTTPException(503, "请配置模型与 API Key，或显式启动演示模式")
        try:
            return await accept_message(
                app.state.repo, str(conversation_id), body, settings.mode, settings=settings
            )
        except ResearchError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/conversations/{conversation_id}/stream")
    async def stream(
        conversation_id: UUID, request: Request, after: int | None = Query(None, ge=0)
    ) -> StreamingResponse:
        await require_snapshot(str(conversation_id), limit=1)
        raw = request.headers.get("last-event-id", "0") if after is None else str(after)
        if not raw.isascii() or not raw.isdigit() or len(raw) > 19:
            raise HTTPException(422, "事件游标必须是非负整数")
        cursor = int(raw)
        if cursor > 9223372036854775807:
            raise HTTPException(422, "事件游标超出范围")
        return StreamingResponse(
            conversation_events(
                app.state.repo, str(conversation_id), cursor, request.is_disconnected
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/conversations/{conversation_id}/turns/{turn_id}/cancel")
    async def cancel(conversation_id: UUID, turn_id: UUID) -> dict[str, Any]:
        await require_snapshot(str(conversation_id), limit=1)
        async with app.state.repo.sessions() as session:
            turn = await session.get(ConversationTurnRow, str(turn_id))
            if turn is None or turn.conversation_id != str(conversation_id):
                raise ConversationMissing("轮次不存在")
            task_id = turn.task_id
        cancelled = await app.state.repo.cancel(task_id)
        return {"cancelled": cancelled, "task": await app.state.repo.get_task(task_id)}

    @app.post("/api/conversations/{conversation_id}/archive")
    async def archive(conversation_id: UUID) -> dict[str, Any]:
        return await lifecycle(app.state.repo, str(conversation_id), "archived")

    @app.post("/api/conversations/{conversation_id}/restore")
    async def restore(conversation_id: UUID) -> dict[str, Any]:
        return await lifecycle(app.state.repo, str(conversation_id), "open")

    @app.delete("/api/conversations/{conversation_id}")
    async def remove(conversation_id: UUID) -> dict[str, Any]:
        result = await lifecycle(app.state.repo, str(conversation_id), "deleted")
        return {
            **result,
            "deletion_scope": "local conversation and linked derived context",
            "independent_copies": ["exports", "backups", "provider retention"],
        }
