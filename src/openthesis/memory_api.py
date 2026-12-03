"""Explicit local memory lifecycle; mutations use optimistic revision checks."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from openthesis import longterm
from openthesis.domain import Text

Scope = Literal["global", "topic", "conversation"]
Status = Literal["candidate", "active", "conflicted", "superseded", "revoked", "expired"]


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Annotated[Text, Field(max_length=100)]
    content: Annotated[Text, Field(max_length=12000)]
    kind: Literal[
        "profile", "project_state", "episodic", "research_asset", "procedural_candidate"
    ] = "profile"
    scope: Scope = "global"
    scope_id: UUID | None = None
    origin: Literal["user_declared", "machine_derived"] = "user_declared"
    sources: list[dict[str, Any]] = Field(default_factory=list, max_length=32)


class MemoryRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    content: Annotated[Text, Field(max_length=12000)] | None = None
    status: Status | None = None


class MemoryRevoke(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)


def register_memory_routes(app: FastAPI) -> None:
    async def operation(action: Any) -> Any:
        try:
            return await action
        except longterm.MemoryMissing as exc:
            raise HTTPException(404, str(exc)) from None
        except longterm.MemoryConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except (ValueError, KeyError, TypeError):
            raise HTTPException(422, "记忆字段、作用域或来源校验失败") from None

    @app.get("/api/longterm-memories")
    async def memories(
        scope: Scope | None = None,
        scope_id: UUID | None = None,
        status: Annotated[Status | None, Query()] = None,
    ) -> dict[str, Any]:
        if scope in {"topic", "conversation"} and scope_id is None:
            raise HTTPException(422, "专题或会话记忆需要作用域ID")
        return {
            "memories": await longterm.list_memories(
                app.state.repo,
                scope=scope,
                scope_id=str(scope_id) if scope_id else None,
                status=status,
            )
        }

    @app.post("/api/longterm-memories", status_code=201)
    async def create(body: MemoryCreate) -> dict[str, Any]:
        return await operation(longterm.create_memory(app.state.repo, body.model_dump(mode="json")))

    @app.patch("/api/longterm-memories/{memory_id}")
    async def revise(memory_id: UUID, body: MemoryRevision) -> dict[str, Any]:
        changes = body.model_dump(exclude_none=True, exclude={"expected_revision"})
        if not changes:
            raise HTTPException(422, "请提供待修订字段")
        return await operation(
            longterm.revise_memory(
                app.state.repo,
                str(memory_id),
                body.expected_revision,
                changes,
            )
        )

    @app.post("/api/longterm-memories/{memory_id}/revoke")
    async def revoke(memory_id: UUID, body: MemoryRevoke) -> dict[str, Any]:
        return await operation(
            longterm.revise_memory(
                app.state.repo,
                str(memory_id),
                body.expected_revision,
                {"status": "revoked"},
            )
        )
