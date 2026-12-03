"""Transactional persistence. Every worker mutation is fenced by its current lease."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from openthesis.domain import (
    Evidence,
    LeaseLost,
    MemoryInput,
    Paper,
    ResearchError,
    ResearchRequest,
    TaskStatus,
)


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TaskRow(Base):
    __tablename__ = "research_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request: Mapped[dict[str, Any]] = mapped_column(JSON)
    mode: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls_used: Mapped[int] = mapped_column(Integer, default=0)
    model_calls_used: Mapped[int] = mapped_column(Integer, default=0)
    model_tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    budget_deadline: Mapped[float | None] = mapped_column(Float, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    usage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class EventRow(Base):
    __tablename__ = "research_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PaperRow(Base):
    __tablename__ = "research_papers"
    task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), primary_key=True)
    paper_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    dify_document_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    dify_batch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    indexing_status: Mapped[str] = mapped_column(String(40), default="not_started")


class EvidenceRow(Base):
    __tablename__ = "research_evidence"
    task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class MemoryRow(Base):
    __tablename__ = "user_memories"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(40), default="user_confirmed")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def task_dict(row: TaskRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "request": row.request,
        "mode": row.mode,
        "status": row.status,
        "attempts": row.attempts,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "report": row.report,
        "usage": {
            **row.usage,
            "tool_calls": row.tool_calls_used,
            "model_requests": row.model_calls_used,
            "total_tokens": row.model_tokens_used,
        },
        "budget_deadline": row.budget_deadline,
        "error": row.error,
    }


class Repository:
    def __init__(self, url: str) -> None:
        self.url = url
        if url.startswith("sqlite") and "///" in url:
            path = url.split("///", 1)[1]
            if path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_async_engine(url, pool_pre_ping=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def initialize(self) -> None:
        from openthesis import conversation_store, longterm, workspace_storage  # noqa: F401

        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        await self.engine.dispose()

    async def create_task(self, request: ResearchRequest, mode: str) -> dict[str, Any]:
        row = TaskRow(
            id=str(uuid4()), request=request.model_dump(), mode=mode, status=TaskStatus.QUEUED
        )
        async with self.sessions.begin() as session:
            session.add(row)
            await session.flush()
            from openthesis.conversation_store import record_event

            await record_event(session, row.id, "queued", "研究任务已排队")
        return task_dict(row)

    async def get_task(self, task_id: str) -> dict[str, Any] | None:
        from openthesis.conversation_store import task_deleted_in_session

        async with self.sessions() as session:
            if await task_deleted_in_session(session, task_id):
                return None
            row = await session.get(TaskRow, task_id)
            return task_dict(row) if row else None

    async def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        from openthesis.conversation_store import ConversationRow, ConversationTurnRow

        hidden = (
            select(ConversationTurnRow.task_id)
            .join(ConversationRow, ConversationTurnRow.conversation_id == ConversationRow.id)
            .where(ConversationRow.status == "deleted")
        )
        async with self.sessions() as session:
            rows = (
                await session.scalars(
                    select(TaskRow)
                    .where(TaskRow.id.not_in(hidden))
                    .order_by(TaskRow.created_at.desc())
                    .limit(limit)
                )
            ).all()
            return [task_dict(row) for row in rows]

    async def claim(
        self, owner: str, seconds: float, *, now: datetime | None = None, mode: str | None = None
    ) -> dict[str, Any] | None:
        from openthesis.conversation_store import claim_task

        return await claim_task(self, owner, seconds, now=now, mode=mode)

    async def _guard(
        self, session: AsyncSession, task_id: str, owner: str, *, now: datetime | None = None
    ) -> None:
        from openthesis.conversation_store import lock_for_task

        await lock_for_task(session, task_id)
        now = now or utcnow()
        result = await session.execute(
            update(TaskRow)
            .where(
                TaskRow.id == task_id,
                TaskRow.status == TaskStatus.RUNNING,
                TaskRow.lease_owner == owner,
                TaskRow.lease_until > now,
            )
            .values(updated_at=now)
        )
        if result.rowcount != 1:
            raise LeaseLost("任务已取消或执行租约已失效")

    async def heartbeat(self, task_id: str, owner: str, seconds: float) -> bool:
        now = utcnow()
        async with self.sessions.begin() as session:
            result = await session.execute(
                update(TaskRow)
                .where(
                    TaskRow.id == task_id,
                    TaskRow.status == TaskStatus.RUNNING,
                    TaskRow.lease_owner == owner,
                    TaskRow.lease_until > now,
                )
                .values(lease_until=now + timedelta(seconds=seconds), updated_at=now)
            )
            return result.rowcount == 1

    async def finish(
        self,
        task_id: str,
        owner: str,
        status: TaskStatus,
        *,
        report: dict[str, Any] | None = None,
        error: str | None = None,
        usage: dict[str, Any] | None = None,
        workspace: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        from openthesis.conversation_store import finish_in_session, record_event
        from openthesis.longterm import checkpoint_in_session, validate_in_session

        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner, now=now)
            current_task = await session.get(TaskRow, task_id)
            effective_usage = {**(current_task.usage if current_task else {}), **(usage or {})}
            if status in {TaskStatus.COMPLETED, TaskStatus.PARTIAL}:
                await validate_in_session(session, task_id)
            publication = None
            if workspace is not None:
                from openthesis.workspace_storage import publish_in_session

                publication = await publish_in_session(session, task_id, workspace)
            await session.execute(
                update(TaskRow)
                .where(TaskRow.id == task_id)
                .values(
                    status=status,
                    report=report,
                    error=error,
                    usage=effective_usage,
                    lease_owner=None,
                    lease_until=None,
                )
            )
            message = await finish_in_session(
                session, task_id, status, report, usage or {}, workspace_ref=publication
            )
            if message is not None:
                await checkpoint_in_session(session, message)
            await record_event(session, task_id, status, error or "研究任务已结束")

    async def cancel(self, task_id: str) -> bool:
        from openthesis.conversation_store import finish_in_session, lock_for_task, record_event

        async with self.sessions.begin() as session:
            await lock_for_task(session, task_id)
            result = await session.execute(
                update(TaskRow)
                .where(
                    TaskRow.id == task_id,
                    TaskRow.status.in_([TaskStatus.QUEUED, TaskStatus.RUNNING]),
                )
                .values(
                    status=TaskStatus.CANCELLED,
                    lease_owner=None,
                    lease_until=None,
                    updated_at=utcnow(),
                )
            )
            if result.rowcount:
                await finish_in_session(session, task_id, TaskStatus.CANCELLED, None, {})
                await record_event(session, task_id, "cancelled", "用户取消了任务")
            return result.rowcount == 1

    async def retry(self, task_id: str) -> bool:
        from openthesis.conversation_store import lock_for_task, record_event, retry_in_session

        async with self.sessions.begin() as session:
            await lock_for_task(session, task_id)
            result = await session.execute(
                update(TaskRow)
                .where(
                    TaskRow.id == task_id,
                    TaskRow.status.in_(
                        [TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.PARTIAL]
                    ),
                )
                .values(
                    status=TaskStatus.QUEUED,
                    report=None,
                    error=None,
                    updated_at=utcnow(),
                    lease_owner=None,
                    lease_until=None,
                    tool_calls_used=0,
                    model_calls_used=0,
                    model_tokens_used=0,
                    budget_deadline=None,
                    usage={},
                )
            )
            if result.rowcount:
                await retry_in_session(session, task_id)
                await record_event(session, task_id, "queued", "保留已有证据，重试任务")
            return result.rowcount == 1

    async def event(self, task_id: str, owner: str, kind: str, message: str) -> None:
        from openthesis.conversation_store import record_event

        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            await record_event(session, task_id, kind, message)

    async def guidance_call_count(self, task_id: str) -> int:
        latest_queue = (
            select(func.max(EventRow.id))
            .where(EventRow.task_id == task_id, EventRow.kind == "queued")
            .scalar_subquery()
        )
        async with self.sessions() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(EventRow)
                .where(
                    EventRow.task_id == task_id,
                    EventRow.kind == "guidance",
                    EventRow.id > func.coalesce(latest_queue, 0),
                )
            )
            return int(count or 0)

    async def report_repair_count(self, task_id: str) -> int:
        latest_queue = (
            select(func.max(EventRow.id))
            .where(EventRow.task_id == task_id, EventRow.kind == "queued")
            .scalar_subquery()
        )
        async with self.sessions() as session:
            return int(
                await session.scalar(
                    select(func.count())
                    .select_from(EventRow)
                    .where(
                        EventRow.task_id == task_id,
                        EventRow.kind == "report_repair",
                        EventRow.id > func.coalesce(latest_queue, 0),
                    )
                )
                or 0
            )

    async def consume_tool(
        self, task_id: str, owner: str, limit: int, kind: str, message: str
    ) -> int:
        from openthesis.conversation_store import record_event

        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            count = await session.scalar(
                update(TaskRow)
                .where(
                    TaskRow.id == task_id,
                    TaskRow.tool_calls_used < limit,
                )
                .values(tool_calls_used=TaskRow.tool_calls_used + 1)
                .returning(TaskRow.tool_calls_used)
            )
            if count is None:
                raise ResearchError("任务的工具调用预算已用尽，请根据已有证据说明缺口")
            await record_event(session, task_id, kind, message)
            return count

    async def consume_model(self, task_id: str, owner: str, limit: int) -> int:
        from openthesis.conversation_store import record_event

        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            count = await session.scalar(
                update(TaskRow)
                .where(
                    TaskRow.id == task_id,
                    TaskRow.model_calls_used < limit,
                )
                .values(model_calls_used=TaskRow.model_calls_used + 1)
                .returning(TaskRow.model_calls_used)
            )
            if count is None:
                raise ResearchError("任务的模型轮次预算已用尽；可保留证据后人工重试")
            await record_event(session, task_id, "model_request", f"模型轮次 {count}/{limit}")
            return count

    async def record_model_tokens(self, task_id: str, owner: str, tokens: int) -> None:
        from openthesis.conversation_store import record_event

        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            await session.execute(
                update(TaskRow)
                .where(TaskRow.id == task_id)
                .values(model_tokens_used=TaskRow.model_tokens_used + max(0, tokens))
            )
            await record_event(
                session, task_id, "model_usage", f"模型已报告 token 用量：{max(0, tokens)}"
            )

    async def record_research_plan(self, task_id: str, owner: str, plan: dict[str, Any]) -> None:
        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            row = await session.get(TaskRow, task_id)
            assert row is not None
            row.usage = {**(row.usage or {}), "research_plan": plan}

    async def events(self, task_id: str, after: int = 0) -> list[dict[str, Any]]:
        async with self.sessions() as session:
            rows = (
                await session.scalars(
                    select(EventRow)
                    .where(
                        EventRow.task_id == task_id,
                        EventRow.id > after,
                    )
                    .order_by(EventRow.id)
                    .limit(200)
                )
            ).all()
            return [
                {
                    "id": r.id,
                    "kind": r.kind,
                    "message": r.message,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    async def save_paper(self, task_id: str, owner: str, paper: Paper) -> None:
        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            existing = await session.get(PaperRow, (task_id, paper.id))
            if existing is None:
                session.add(
                    PaperRow(task_id=task_id, paper_id=paper.id, payload=paper.model_dump())
                )

    async def papers(self, task_id: str) -> list[dict[str, Any]]:
        async with self.sessions() as session:
            rows = (
                await session.scalars(select(PaperRow).where(PaperRow.task_id == task_id))
            ).all()
            return [
                {
                    **r.payload,
                    "dify_document_id": r.dify_document_id,
                    "dify_batch": r.dify_batch,
                    "indexing_status": r.indexing_status,
                }
                for r in rows
            ]

    async def save_evidence(self, task_id: str, owner: str, evidence: list[Evidence]) -> None:
        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            for item in evidence:
                await session.merge(
                    EvidenceRow(
                        task_id=task_id, evidence_id=item.id, payload=item.with_hash().model_dump()
                    )
                )

    async def evidence(self, task_id: str) -> list[Evidence]:
        async with self.sessions() as session:
            rows = (
                await session.scalars(select(EvidenceRow).where(EvidenceRow.task_id == task_id))
            ).all()
            return [Evidence.model_validate(r.payload) for r in rows]

    async def get_evidence(self, task_id: str, evidence_id: str) -> Evidence | None:
        async with self.sessions() as session:
            row = await session.get(EvidenceRow, (task_id, evidence_id))
            return Evidence.model_validate(row.payload) if row else None

    async def evidence_catalog(
        self, task_id: str, paper_id: str | None = None, offset: int = 0, limit: int = 12
    ) -> list[dict[str, Any]]:
        # Project JSON metadata in SQL; the full text never enters the model directory.
        payload = EvidenceRow.payload
        statement = select(
            EvidenceRow.evidence_id,
            payload["paper_id"].as_string(),
            payload["page"].as_integer(),
            payload["source_kind"].as_string(),
            payload["title"].as_string(),
        ).where(EvidenceRow.task_id == task_id)
        if paper_id is not None:
            statement = statement.where(payload["paper_id"].as_string() == paper_id)
        statement = (
            statement.order_by(
                payload["paper_id"].as_string(),
                payload["page"].as_integer(),
                EvidenceRow.evidence_id,
            )
            .offset(offset)
            .limit(min(limit, 25))
        )
        async with self.sessions() as session:
            rows = (await session.execute(statement)).all()
            return [
                {
                    "evidence_id": row[0],
                    "paper_id": row[1],
                    "page": row[2] if (row[3] or "pdf") == "pdf" else None,
                    "source_kind": row[3] or "pdf",
                    "title": row[4][:80],
                }
                for row in rows
            ]

    async def latest_event_id(self, task_id: str) -> int:
        async with self.sessions() as session:
            result = await session.scalar(
                select(EventRow.id)
                .where(EventRow.task_id == task_id)
                .order_by(EventRow.id.desc())
                .limit(1)
            )
            return result or 0

    async def index_state(
        self,
        task_id: str,
        owner: str,
        paper_id: str,
        status: str,
        document_id: str | None = None,
        batch: str | None = None,
    ) -> None:
        async with self.sessions.begin() as session:
            await self._guard(session, task_id, owner)
            values: dict[str, Any] = {"indexing_status": status}
            if document_id is not None:
                values["dify_document_id"] = document_id
            if batch is not None:
                values["dify_batch"] = batch
            await session.execute(
                update(PaperRow)
                .where(PaperRow.task_id == task_id, PaperRow.paper_id == paper_id)
                .values(**values)
            )

    async def put_memory(self, memory: MemoryInput) -> None:
        from openthesis.longterm import put_legacy_memory

        await put_legacy_memory(self, memory)

    async def list_memories(self) -> list[dict[str, Any]]:
        from openthesis.longterm import list_legacy_memories

        return await list_legacy_memories(self)

    async def delete_memory(self, key: str) -> bool:
        from openthesis.longterm import delete_legacy_memory

        return await delete_legacy_memory(self, key)
