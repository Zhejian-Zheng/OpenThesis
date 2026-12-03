"""Explicit local researcher reviews, pinned versions and bounded follow-up tasks."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException
from pydantic import Field

from openthesis import workspace_storage as store
from openthesis.domain import Citation, ResearchError, Text
from openthesis.workspace import StrictModel


class ReviewInput(StrictModel):
    expected_revision: int = Field(ge=1)
    claim_id: Annotated[Text, Field(max_length=40)]
    reviewer: Annotated[Text, Field(max_length=200)]
    decision: Literal["approved", "corrected", "rejected", "uncertain"]
    reason: Annotated[Text, Field(max_length=2000)]
    checked_scope: Annotated[Text, Field(max_length=2000)]
    statement: Annotated[Text, Field(max_length=10000)] | None = None
    citations: list[Citation] | None = Field(default=None, max_length=12)


class FollowupInput(StrictModel):
    expected_revision: int = Field(ge=1)
    claim_id: Annotated[Text, Field(max_length=40)]
    question: Annotated[Text, Field(max_length=2000)]
    max_turns: int = Field(default=4, ge=2, le=25)
    max_tool_calls: int = Field(default=6, ge=3, le=50)
    timeout_seconds: int = Field(default=120, ge=5, le=1800)
    allow_new_sources: bool = False


class TopicInput(StrictModel):
    title: Annotated[Text, Field(max_length=200)]
    description: str = Field(default="", max_length=4000)


class TopicItemInput(StrictModel):
    task_id: UUID
    revision: int = Field(ge=1)


def register_workspace_routes(app: FastAPI) -> None:
    async def operation(action: Any) -> Any:
        try:
            return await action
        except store.WorkspaceMissing as exc:
            raise HTTPException(404, str(exc)) from None
        except store.WorkspaceConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except (ValueError, ResearchError):
            raise HTTPException(422, "产物或引用校验失败，请检查当前版本、字段和冻结原文") from None

    @app.get("/api/tasks/{task_id}/workspace")
    async def workspace(task_id: UUID) -> dict[str, Any]:
        result = await store.get_workspace(app.state.repo, str(task_id))
        if result is None:
            raise HTTPException(404, "任务尚无已发布工作台")
        return result

    @app.get("/api/tasks/{task_id}/workspace/versions")
    async def versions(task_id: UUID) -> dict[str, Any]:
        if await app.state.repo.get_task(str(task_id)) is None:
            raise HTTPException(404, "任务不存在")
        return {"versions": await store.list_versions(app.state.repo, str(task_id))}

    @app.get("/api/tasks/{task_id}/workspace/versions/{revision}")
    async def version(task_id: UUID, revision: int) -> dict[str, Any]:
        result = await store.get_workspace(app.state.repo, str(task_id), revision)
        if result is None:
            raise HTTPException(404, "工作台版本不存在")
        return result

    @app.post("/api/tasks/{task_id}/workspace/review")
    async def review(task_id: UUID, body: ReviewInput) -> dict[str, Any]:
        return await operation(
            store.review_workspace(app.state.repo, str(task_id), body.model_dump())
        )

    @app.post("/api/tasks/{task_id}/workspace/followups", status_code=202)
    async def followup(task_id: UUID, body: FollowupInput) -> dict[str, Any]:
        return await operation(
            store.create_followup(app.state.repo, str(task_id), body.model_dump())
        )

    @app.get("/api/topics")
    async def topics() -> dict[str, Any]:
        return {"topics": await store.list_topics(app.state.repo)}

    @app.post("/api/topics", status_code=201)
    async def new_topic(body: TopicInput) -> dict[str, Any]:
        return await store.create_topic(app.state.repo, body.title, body.description)

    @app.get("/api/topics/{topic_id}")
    async def topic(topic_id: UUID) -> dict[str, Any]:
        result = await store.get_topic(app.state.repo, str(topic_id))
        if result is None:
            raise HTTPException(404, "专题不存在")
        return result

    @app.post("/api/topics/{topic_id}/items")
    async def add_item(topic_id: UUID, body: TopicItemInput) -> dict[str, Any]:
        return await operation(
            store.add_topic_item(app.state.repo, str(topic_id), str(body.task_id), body.revision)
        )
