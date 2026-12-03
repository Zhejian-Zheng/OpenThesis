"""Atomic conversation messages, serial task scheduling and durable public outbox."""

import asyncio
import copy
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    delete,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from openthesis.config import Settings
from openthesis.conversation import MessageInput
from openthesis.domain import LeaseLost, ResearchError, ResearchRequest
from openthesis.research.documents import paper_from_url, validate_inputs
from openthesis.storage import (
    Base,
    EventRow,
    EvidenceRow,
    PaperRow,
    Repository,
    TaskRow,
    task_dict,
    utcnow,
)
from openthesis.streaming import sse
from openthesis.workspace_storage import (
    TopicRow,
    WorkspaceHeadRow,
    WorkspaceVersionRow,
    content_hash,
)

logger = logging.getLogger(__name__)
TERMINAL = {"completed", "partial", "failed", "cancelled"}


class ConversationMissing(Exception):
    pass


class ConversationConflict(Exception):
    pass


class ConversationRow(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(100), default="local")
    topic_id: Mapped[str | None] = mapped_column(ForeignKey("research_topics.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(200), default="新研究")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    context_epoch: Mapped[int] = mapped_column(Integer, default=1)
    active_turn_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    next_seq: Mapped[int] = mapped_column(Integer, default=1)
    next_ordinal: Mapped[int] = mapped_column(Integer, default=1)
    event_floor: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConversationMessageRow(Base):
    __tablename__ = "conversation_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(20))
    turn_id: Mapped[str] = mapped_column(String(36), index=True)
    reply_to_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30), default="answer")
    artifact_ref: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(40), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("conversation_id", "seq", name="uq_conversation_seq"),)


class ConversationTurnRow(Base):
    __tablename__ = "conversation_turns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), unique=True)
    user_message_id: Mapped[str] = mapped_column(String(36))
    assistant_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    idempotency_key: Mapped[str] = mapped_column(String(200))
    input_hash: Mapped[str] = mapped_column(String(64))
    context_epoch: Mapped[int | None] = mapped_column(Integer, nullable=True)
    artifact_ref: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    source_policy: Mapped[str] = mapped_column(String(20), default="existing")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    evidence_mapping: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        UniqueConstraint("conversation_id", "ordinal", name="uq_conversation_ordinal"),
        UniqueConstraint("conversation_id", "idempotency_key", name="uq_conversation_idempotency"),
    )


class ConversationEventRow(Base):
    __tablename__ = "conversation_events"
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    turn_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    origin_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_events.id"), nullable=True, unique=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


MessageRow = ConversationMessageRow
TurnRow = ConversationTurnRow


def conversation_dict(row: ConversationRow) -> dict[str, Any]:
    return {
        key: getattr(row, key)
        for key in (
            "id",
            "owner_id",
            "topic_id",
            "title",
            "status",
            "revision",
            "context_epoch",
            "active_turn_id",
            "event_floor",
        )
    } | {"created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat()}


def message_dict(row: ConversationMessageRow) -> dict[str, Any]:
    return {
        key: copy.deepcopy(getattr(row, key))
        for key in (
            "id",
            "conversation_id",
            "seq",
            "role",
            "turn_id",
            "reply_to_message_id",
            "content",
            "kind",
            "artifact_ref",
            "source",
        )
    } | {"created_at": row.created_at.isoformat()}


def turn_dict(row: ConversationTurnRow) -> dict[str, Any]:
    return {
        key: copy.deepcopy(getattr(row, key))
        for key in (
            "id",
            "conversation_id",
            "ordinal",
            "task_id",
            "user_message_id",
            "assistant_message_id",
            "status",
            "context_epoch",
            "artifact_ref",
            "source_policy",
            "attempt",
        )
    } | {"created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat()}


def event_dict(row: ConversationEventRow) -> dict[str, Any]:
    return {
        key: copy.deepcopy(getattr(row, key))
        for key in ("id", "conversation_id", "turn_id", "task_id", "attempt", "kind", "payload")
    } | {"created_at": row.created_at.isoformat()}


async def _lock_conversation(session: AsyncSession, conversation_id: str) -> ConversationRow:
    # First write also serializes SQLite deferred transactions; PostgreSQL locks this row.
    row = await session.scalar(
        update(ConversationRow)
        .where(ConversationRow.id == conversation_id)
        .values(revision=ConversationRow.revision)
        .returning(ConversationRow)
        .execution_options(populate_existing=True)
    )
    if row is None or row.status == "deleted":
        raise ConversationMissing("会话不存在")
    return row


async def lock_for_task(session: AsyncSession, task_id: str) -> None:
    identifier = (
        select(ConversationTurnRow.conversation_id)
        .where(ConversationTurnRow.task_id == task_id)
        .scalar_subquery()
    )
    row = await session.scalar(
        update(ConversationRow)
        .where(ConversationRow.id == identifier)
        .values(revision=ConversationRow.revision)
        .returning(ConversationRow)
        .execution_options(populate_existing=True)
    )
    if row is not None and row.status == "deleted":
        raise LeaseLost("会话已删除，禁止继续提交结果")


async def task_deleted_in_session(session: AsyncSession, task_id: str) -> bool:
    return bool(
        await session.scalar(
            select(ConversationRow.id)
            .join(ConversationTurnRow, ConversationTurnRow.conversation_id == ConversationRow.id)
            .where(ConversationTurnRow.task_id == task_id, ConversationRow.status == "deleted")
        )
    )


async def _turn(session: AsyncSession, task_id: str) -> ConversationTurnRow | None:
    return await session.scalar(
        select(ConversationTurnRow)
        .where(ConversationTurnRow.task_id == task_id)
        .execution_options(populate_existing=True)
    )


def _outbox(
    session: AsyncSession,
    conv: ConversationRow,
    turn: ConversationTurnRow | None,
    kind: str,
    payload: dict[str, Any],
    origin: int | None = None,
) -> None:
    session.add(
        ConversationEventRow(
            conversation_id=conv.id,
            turn_id=turn.id if turn else None,
            task_id=turn.task_id if turn else None,
            attempt=turn.attempt if turn else 0,
            kind=kind,
            payload=payload,
            origin_event_id=origin,
        )
    )


async def record_event(session: AsyncSession, task_id: str, kind: str, message: str) -> None:
    event = EventRow(task_id=task_id, kind=kind, message=message[:2000])
    session.add(event)
    await session.flush()
    turn = await _turn(session, task_id)
    if turn is None:
        return
    conv = await session.get(ConversationRow, turn.conversation_id)
    if conv is None or conv.status == "deleted":
        return
    if kind in {"report_start", "report_delta"}:
        try:
            raw = json.loads(message)
        except (ValueError, TypeError):
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("stream_id"), str):
            return
        payload = {"stream_id": raw["stream_id"][:100], "verified": False}
        if kind == "report_delta":
            if not isinstance(raw.get("text"), str):
                return
            payload["text"] = raw["text"][:2000]
        _outbox(
            session,
            conv,
            turn,
            "answer_delta" if kind == "report_delta" else kind,
            payload,
            event.id,
        )
        return
    from openthesis.progress import public_update

    text = public_update(kind, message)
    if text is None:
        return
    existing = (
        await session.scalars(
            select(ConversationEventRow).where(
                ConversationEventRow.turn_id == turn.id,
                ConversationEventRow.kind == "research_update",
            )
        )
    ).all()
    if (
        len(existing) >= 12
        or sum(len(e.payload.get("text", "")) for e in existing) + len(text) > 2000
    ):
        return
    _outbox(
        session,
        conv,
        turn,
        "research_update",
        {
            "text": text,
            "phase": kind,
            "operation_id": event.id,
            "basis_refs": [{"task_id": task_id, "event_id": event.id}],
            "source": "operation_template",
        },
        event.id,
    )


async def _artifact(
    session: AsyncSession, conv: ConversationRow, reference: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    parent = await _turn(session, reference["task_id"])
    if parent is None or parent.conversation_id != conv.id:
        raise ConversationConflict("只能选择本会话中明确绑定的产物")
    task = await session.get(TaskRow, reference["task_id"])
    if task is None or task.status not in TERMINAL:
        raise ConversationConflict("引用的轮次尚未结束")
    revision = reference.get("revision")
    if revision is not None:
        version = await session.get(WorkspaceVersionRow, (task.id, revision))
        if version is None:
            raise ConversationConflict("指定产物版本不存在")
        if reference.get("payload_hash") not in {None, version.payload_hash}:
            raise ConversationConflict("产物版本哈希不匹配，请重新加载")
        claim_id = reference.get("claim_id")
        if claim_id is not None and not any(
            c.get("id") == claim_id for c in version.payload.get("claims", [])
        ):
            raise ConversationConflict("指定主张不属于该产物版本")
        return {
            "task_id": task.id,
            "revision": revision,
            "payload_hash": version.payload_hash,
            **({"claim_id": claim_id} if claim_id else {}),
        }, copy.deepcopy(version.payload.get("evidence", []))
    if reference.get("claim_id") or reference.get("payload_hash"):
        raise ConversationConflict("主张与版本哈希必须携带明确 revision")
    if task.report is None:
        raise ConversationConflict("指定轮次没有可引用的报告")
    digest = content_hash(task.report)
    if reference.get("report_hash") not in {None, digest}:
        raise ConversationConflict("报告已更新，请明确选择版本")
    if await session.get(WorkspaceHeadRow, task.id) is not None:
        raise ConversationConflict("此产物有版本，请明确指定 revision")
    pages = (await session.scalars(select(EvidenceRow).where(EvidenceRow.task_id == task.id))).all()
    return {"task_id": task.id, "report_hash": digest}, [copy.deepcopy(p.payload) for p in pages]


async def _copy_sources(
    session: AsyncSession,
    turn: ConversationTurnRow,
    reference: dict[str, Any],
    pages: list[dict[str, Any]],
) -> None:
    paper_ids = {page["paper_id"] for page in pages}
    papers = (
        await session.scalars(
            select(PaperRow).where(
                PaperRow.task_id == reference["task_id"], PaperRow.paper_id.in_(paper_ids)
            )
        )
    ).all()
    for paper in papers:
        session.add(
            PaperRow(
                task_id=turn.task_id, paper_id=paper.paper_id, payload=copy.deepcopy(paper.payload)
            )
        )
    for page in pages:
        session.add(
            EvidenceRow(task_id=turn.task_id, evidence_id=page["id"], payload=copy.deepcopy(page))
        )
    turn.evidence_mapping = {p["id"]: p["id"] for p in pages}
    turn.artifact_ref = reference


async def _default_ref(
    session: AsyncSession, conv: ConversationRow, before: int
) -> dict[str, Any] | None:
    reference = await session.scalar(
        select(ConversationMessageRow.artifact_ref)
        .join(ConversationTurnRow, ConversationMessageRow.turn_id == ConversationTurnRow.id)
        .where(
            ConversationTurnRow.conversation_id == conv.id,
            ConversationTurnRow.ordinal < before,
            ConversationMessageRow.role == "assistant",
            ConversationMessageRow.kind == "artifact",
            ConversationMessageRow.source != "superseded",
            ConversationMessageRow.artifact_ref.is_not(None),
        )
        .order_by(ConversationTurnRow.ordinal.desc())
        .limit(1)
    )
    if reference is None:
        return None
    head = await session.get(WorkspaceHeadRow, reference["task_id"])
    if head is not None:
        return {
            "task_id": head.task_id,
            "revision": head.revision,
            "payload_hash": head.payload_hash,
        }
    task = await session.get(TaskRow, reference["task_id"])
    return (
        {"task_id": task.id, "report_hash": content_hash(task.report)}
        if task and task.report
        else None
    )


async def invalidate_artifact_in_session(
    session: AsyncSession, task_id: str, workspace_ref: dict[str, Any]
) -> None:
    turn = await _turn(session, task_id)
    if turn is None:
        return
    conv = await session.get(ConversationRow, turn.conversation_id)
    if conv is not None and conv.status != "deleted":
        conv.context_epoch += 1
        conv.revision += 1
        conv.updated_at = utcnow()
        _outbox(
            session,
            conv,
            turn,
            "memory_changed",
            {
                "text": "依据已更新，请按当前版本继续核查。",
                "artifact_ref": {
                    key: workspace_ref[key] for key in ("task_id", "revision", "payload_hash")
                },
            },
        )


async def create_conversation(
    repo: Repository,
    *,
    title: str | None = None,
    topic_id: str | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    try:
        async with repo.sessions.begin() as session:
            if task_id:
                # Legacy task has no Conversation lock yet; fence its import before inspecting it.
                task = await session.scalar(
                    update(TaskRow)
                    .where(TaskRow.id == task_id)
                    .values(updated_at=TaskRow.updated_at)
                    .returning(TaskRow)
                    .execution_options(populate_existing=True)
                )
                if task is None:
                    raise ConversationMissing("任务不存在")
                existing = await _turn(session, task_id)
                if existing:
                    conv = await session.get(ConversationRow, existing.conversation_id)
                    if conv is None or conv.status == "deleted":
                        raise ConversationMissing("会话已删除")
                    return conversation_dict(conv)
            else:
                task = None
            if topic_id is not None and await session.get(TopicRow, topic_id) is None:
                raise ConversationMissing("专题不存在")
            conv = ConversationRow(
                id=str(uuid4()),
                title=(title or (task.request["topic"] if task else "新研究"))[:200],
                topic_id=topic_id,
            )
            session.add(conv)
            await session.flush()
            if task:
                message = ConversationMessageRow(
                    id=str(uuid4()),
                    conversation_id=conv.id,
                    seq=1,
                    role="user",
                    turn_id=str(uuid4()),
                    content=task.request["topic"],
                    kind="request",
                    source="legacy_task_import",
                    created_at=task.created_at,
                )
                turn = ConversationTurnRow(
                    id=message.turn_id,
                    conversation_id=conv.id,
                    ordinal=1,
                    task_id=task.id,
                    user_message_id=message.id,
                    status=task.status,
                    idempotency_key="legacy:" + task.id,
                    input_hash=content_hash(task.request),
                    context_epoch=conv.context_epoch,
                    attempt=task.attempts,
                    created_at=task.created_at,
                    updated_at=task.updated_at,
                )
                session.add_all([message, turn])
                conv.next_seq, conv.next_ordinal = 2, 2
                if task.status == "running":
                    conv.active_turn_id = turn.id
                await session.flush()
                if task.status in {"completed", "partial"} and task.report is not None:
                    imported = await finish_in_session(
                        session, task.id, task.status, task.report, task.usage
                    )
                    assert imported is not None
                    assistant = await session.get(ConversationMessageRow, imported["id"])
                    assert assistant is not None
                    assistant.source = "legacy_task_import"
                    assistant.created_at = task.updated_at
                    event = await session.scalar(
                        select(ConversationEventRow).where(
                            ConversationEventRow.turn_id == turn.id,
                            ConversationEventRow.kind == "turn_finished",
                        )
                    )
                    assert event is not None
                    event.payload = {
                        **event.payload,
                        "imported": True,
                        "message": message_dict(assistant),
                    }
            logger.info("conversation_created imported=%s", task is not None)
            await session.flush()
            return conversation_dict(conv)
    except IntegrityError:
        if task_id:
            async with repo.sessions() as session:
                turn = await _turn(session, task_id)
                if turn:
                    conv = await session.get(ConversationRow, turn.conversation_id)
                    if conv and conv.status != "deleted":
                        return conversation_dict(conv)
        raise


async def accept_message(
    repo: Repository,
    conversation_id: str,
    body: MessageInput,
    mode: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    digest = content_hash(body.model_dump(mode="json"))
    async with repo.sessions.begin() as session:
        conv = await _lock_conversation(session, conversation_id)
        duplicate = await session.scalar(
            select(ConversationTurnRow).where(
                ConversationTurnRow.conversation_id == conv.id,
                ConversationTurnRow.idempotency_key == body.idempotency_key,
            )
        )
        if duplicate:
            if duplicate.input_hash != digest:
                raise ConversationConflict("相同幂等键已用于不同的消息或执行参数")
            message = await session.get(ConversationMessageRow, duplicate.user_message_id)
            task = await session.get(TaskRow, duplicate.task_id)
            assert message and task
            return {
                "message": message_dict(message),
                "turn": turn_dict(duplicate),
                "task": task_dict(task),
            }
        if conv.status != "open":
            raise ConversationConflict("会话已归档，请先恢复")
        request = body.request or ResearchRequest(topic=body.content)
        followup = conv.next_ordinal > 1
        if followup:
            if body.source_policy == "existing" and (request.paper_urls or request.document_ids):
                raise ConversationConflict("加入新材料前请选择允许新来源")
            request = request.model_copy(
                update={"source_scope": "frozen" if body.source_policy == "existing" else "open"}
            )
        if settings is not None:
            if not request.paper_urls:
                links = []
                for value in re.findall(r"https://[^\s<>]+", body.content):
                    value = value.rstrip(".,;。，；)")
                    try:
                        paper_from_url(value)
                        links.append(value)
                    except ResearchError:
                        if value == body.content:
                            raise ResearchError("该链接来源暂不支持直接下载，请上传 PDF") from None
                if links:
                    if len(links) > 8:
                        raise ResearchError("每个任务最多输入 8 个论文链接")
                    if followup and body.source_policy == "existing":
                        raise ConversationConflict("加入新材料前请选择允许新来源")
                    request = request.model_copy(update={"paper_urls": links})
            if mode == "demo" and (request.paper_urls or request.document_ids):
                raise ConversationConflict("演示模式不读取真实输入；请切换 live 模式")
            await validate_inputs(request, settings)
        task = TaskRow(id=str(uuid4()), request=request.model_dump(), mode=mode, status="queued")
        message = ConversationMessageRow(
            id=str(uuid4()),
            conversation_id=conv.id,
            seq=conv.next_seq,
            role="user",
            turn_id=str(uuid4()),
            content=body.content,
            kind="request",
            source="user_selected_artifact" if body.artifact_ref else "user",
        )
        turn = ConversationTurnRow(
            id=message.turn_id,
            conversation_id=conv.id,
            ordinal=conv.next_ordinal,
            task_id=task.id,
            user_message_id=message.id,
            idempotency_key=body.idempotency_key,
            input_hash=digest,
            source_policy=body.source_policy,
        )
        session.add_all([task, message, turn])
        conv.next_seq += 1
        conv.next_ordinal += 1
        conv.revision += 1
        conv.updated_at = utcnow()
        if conv.title == "新研究":
            conv.title = body.content[:200]
        await session.flush()
        reference = (
            body.artifact_ref.model_dump(mode="json", exclude_none=True)
            if body.artifact_ref
            else None
        )
        # A default is deferred while earlier work is unfinished, then bound when claimed.
        if reference is None and conv.active_turn_id is None:
            pending = await session.scalar(
                select(func.count())
                .select_from(ConversationTurnRow)
                .where(
                    ConversationTurnRow.conversation_id == conv.id,
                    ConversationTurnRow.ordinal < turn.ordinal,
                    ConversationTurnRow.status.in_(["queued", "running"]),
                )
            )
            if not pending:
                reference = await _default_ref(session, conv, turn.ordinal)
        if reference is not None:
            bound, pages = await _artifact(session, conv, reference)
            await _copy_sources(session, turn, bound, pages)
            message.artifact_ref = bound
        await record_event(session, task.id, "queued", "研究任务已排队")
        _outbox(
            session,
            conv,
            turn,
            "message_accepted",
            {"message": message_dict(message), "text": body.content},
        )
        await session.flush()
        return {"message": message_dict(message), "turn": turn_dict(turn), "task": task_dict(task)}


async def claim_task(
    repo: Repository,
    owner: str,
    seconds: float,
    *,
    now: datetime | None = None,
    mode: str | None = None,
) -> dict[str, Any] | None:
    now = now or utcnow()
    eligible = or_(
        TaskRow.status == "queued", and_(TaskRow.status == "running", TaskRow.lease_until <= now)
    )
    if mode is not None:
        eligible = and_(eligible, TaskRow.mode == mode)
    # Short read outside the write transaction avoids SQLite read-to-write upgrade races.
    async with repo.sessions() as reader:
        candidates = (
            await reader.execute(
                select(TaskRow.id, ConversationTurnRow.conversation_id)
                .outerjoin(ConversationTurnRow, ConversationTurnRow.task_id == TaskRow.id)
                .where(eligible)
                .order_by(TaskRow.created_at)
            )
        ).all()
    for task_id, conversation_id in candidates:
        async with repo.sessions.begin() as session:
            conv = None
            if conversation_id:
                try:
                    conv = await _lock_conversation(session, conversation_id)
                except ConversationMissing:
                    continue
                if conv.status != "open":
                    continue
                head = await session.scalar(
                    select(ConversationTurnRow)
                    .where(
                        ConversationTurnRow.conversation_id == conversation_id,
                        ConversationTurnRow.status.in_(["queued", "running"]),
                    )
                    .order_by(ConversationTurnRow.ordinal)
                    .limit(1)
                )
                if head is None or head.task_id != task_id:
                    continue
                if conv.active_turn_id not in {None, head.id}:
                    continue
            row = await session.scalar(
                update(TaskRow)
                .where(TaskRow.id == task_id, eligible)
                .values(
                    status="running",
                    lease_owner=owner,
                    lease_until=now + timedelta(seconds=seconds),
                    updated_at=now,
                    attempts=TaskRow.attempts + 1,
                    error=None,
                )
                .returning(TaskRow)
                .execution_options(populate_existing=True)
            )
            if row is None:
                continue
            from openthesis.research.context_compiler import mark_prior_attempts_in_session

            await mark_prior_attempts_in_session(session, task_id, row.attempts)
            if row.budget_deadline is None:
                row.budget_deadline = now.timestamp() + row.request["timeout_seconds"]
            if conv is not None:
                turn = await _turn(session, task_id)
                assert turn is not None
                message = await session.get(ConversationMessageRow, turn.user_message_id)
                # Defaults follow corrections until first execution; an explicit history
                # selection and an already-started attempt keep their frozen sources.
                refresh_default = (
                    row.attempts == 1
                    and message is not None
                    and message.source != "user_selected_artifact"
                )
                if turn.artifact_ref is None or refresh_default:
                    reference = await _default_ref(session, conv, turn.ordinal)
                    if reference is not None:
                        bound, pages = await _artifact(session, conv, reference)
                        if bound != turn.artifact_ref:
                            await session.execute(
                                delete(EvidenceRow).where(EvidenceRow.task_id == task_id)
                            )
                            await session.execute(
                                delete(PaperRow).where(PaperRow.task_id == task_id)
                            )
                            await _copy_sources(session, turn, bound, pages)
                            if message is not None:
                                message.artifact_ref = bound
                turn.status, turn.attempt = "running", row.attempts
                turn.context_epoch, turn.updated_at = conv.context_epoch, now
                conv.active_turn_id, conv.updated_at = turn.id, now
            await record_event(session, task_id, "running", "开始或恢复研究任务")
            return task_dict(row)
    return None


async def finish_in_session(
    session: AsyncSession,
    task_id: str,
    status: str,
    report: dict[str, Any] | None,
    usage: dict[str, Any],
    workspace_ref: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    turn = await _turn(session, task_id)
    if turn is None:
        return None
    conv = await session.get(ConversationRow, turn.conversation_id, populate_existing=True)
    if conv is None or conv.status == "deleted":
        raise LeaseLost("会话已删除，禁止发布")
    if turn.assistant_message_id:
        message = await session.get(ConversationMessageRow, turn.assistant_message_id)
        return message_dict(message) if message else None
    # Replayed failed/cancelled completion must not publish duplicate terminal events.
    already_finished = turn.status in TERMINAL and await session.scalar(
        select(ConversationEventRow.id)
        .where(
            ConversationEventRow.turn_id == turn.id,
            ConversationEventRow.attempt == turn.attempt,
            ConversationEventRow.kind.in_(["turn_finished", "turn_failed"]),
        )
        .limit(1)
    )
    if already_finished:
        return None
    message = None
    reply = usage.get("conversation_reply", {})
    if status in {"completed", "partial"} and report is None:
        if (
            not isinstance(reply, dict)
            or reply.get("kind") not in {"clarification", "acknowledgement"}
            or not isinstance(reply.get("text"), str)
            or not reply["text"].strip()
            or len(reply["text"]) > 4000
        ):
            raise ConversationConflict("科学回答需要经过报告校验；无报告回复仅允许澄清或确认")
        from openthesis.research.dialogue import trusted_dialogue_reply

        reply = trusted_dialogue_reply(reply)
    if status in {"completed", "partial"} and (report is not None or reply):
        reference = None
        if report is not None:
            if workspace_ref is None:
                head = await session.get(WorkspaceHeadRow, task_id)
                if head:
                    workspace_ref = {
                        "task_id": task_id,
                        "revision": head.revision,
                        "payload_hash": head.payload_hash,
                    }
            reference = (
                {
                    k: workspace_ref[k]
                    for k in ("task_id", "revision", "payload_hash")
                    if k in workspace_ref
                }
                if workspace_ref
                else {"task_id": task_id, "report_hash": content_hash(report)}
            )
        message = ConversationMessageRow(
            id=str(uuid4()),
            conversation_id=conv.id,
            seq=conv.next_seq,
            role="assistant",
            turn_id=turn.id,
            reply_to_message_id=turn.user_message_id,
            content=str(report.get("summary", ""))
            if report is not None
            else str(reply.get("text", "")),
            kind="artifact" if report is not None else reply.get("kind", "acknowledgement"),
            artifact_ref=reference,
            source="validated_report" if report is not None else "conversation_reply",
        )
        session.add(message)
        turn.assistant_message_id = message.id
        conv.next_seq += 1
    turn.status, turn.updated_at = str(status), utcnow()
    if conv.active_turn_id == turn.id:
        conv.active_turn_id = None
    conv.revision += 1
    conv.updated_at = utcnow()
    await session.flush()
    payload = {
        "status": str(status),
        "message": message_dict(message) if message else None,
        "artifact_ref": message.artifact_ref if message else None,
    }
    _outbox(
        session,
        conv,
        turn,
        "turn_failed" if status in {"failed", "cancelled"} else "turn_finished",
        payload,
    )
    await session.flush()
    return message_dict(message) if message else None


async def retry_in_session(session: AsyncSession, task_id: str) -> None:
    turn = await _turn(session, task_id)
    if turn is None:
        return
    conv = await session.get(ConversationRow, turn.conversation_id)
    if conv is None or conv.status != "open":
        raise ConversationConflict("请先恢复会话再重试")
    later = await session.scalar(
        select(ConversationTurnRow.id)
        .where(
            ConversationTurnRow.conversation_id == conv.id,
            ConversationTurnRow.ordinal > turn.ordinal,
        )
        .limit(1)
    )
    if later:
        raise ConversationConflict("已有后续轮次，请用新消息重新研究以保留历史")
    if turn.assistant_message_id:
        message = await session.get(ConversationMessageRow, turn.assistant_message_id)
        if message:
            message.source = "superseded"
    turn.assistant_message_id, turn.status, turn.context_epoch = None, "queued", None
    conv.context_epoch += 1
    conv.revision += 1


async def task_context(repo: Repository, task_id: str) -> dict[str, Any] | None:
    async with repo.sessions() as session:
        turn = await _turn(session, task_id)
        if turn is None:
            return None
        conv = await session.get(ConversationRow, turn.conversation_id)
        if conv is None or conv.status == "deleted":
            raise LeaseLost("会话已删除")
        current = await session.get(ConversationMessageRow, turn.user_message_id)
        assert current is not None
        past = (
            await session.scalars(
                select(ConversationTurnRow)
                .where(
                    ConversationTurnRow.conversation_id == conv.id,
                    ConversationTurnRow.ordinal < turn.ordinal,
                    ConversationTurnRow.status.in_(["completed", "partial"]),
                )
                .order_by(ConversationTurnRow.ordinal)
            )
        ).all()
        history = []
        for item in past:
            user = await session.get(ConversationMessageRow, item.user_message_id)
            assistant = (
                await session.get(ConversationMessageRow, item.assistant_message_id)
                if item.assistant_message_id
                else None
            )
            if user and assistant and assistant.source != "superseded":
                assistant_view = message_dict(assistant)
                ref = assistant.artifact_ref
                if ref and ref.get("revision") is not None:
                    head = await session.get(WorkspaceHeadRow, ref["task_id"])
                    if head and head.revision != ref["revision"]:
                        assistant_view.update(
                            artifact_stale=True,
                            current_artifact_ref={
                                "task_id": head.task_id,
                                "revision": head.revision,
                                "payload_hash": head.payload_hash,
                            },
                        )
                history.append(
                    {
                        "turn_id": item.id,
                        "task_id": item.task_id,
                        "user": message_dict(user),
                        "assistant": assistant_view,
                    }
                )
        selected_artifact = None
        if turn.artifact_ref:
            reference = turn.artifact_ref
            if reference.get("revision") is not None:
                version = await session.get(
                    WorkspaceVersionRow, (reference["task_id"], reference["revision"])
                )
                if version:
                    selected_artifact = {
                        "artifact_ref": copy.deepcopy(reference),
                        "report": copy.deepcopy(version.payload.get("report", {})),
                        "claims": copy.deepcopy(version.payload.get("claims", [])),
                    }
            else:
                source = await session.get(TaskRow, reference["task_id"])
                if source and source.report:
                    selected_artifact = {
                        "artifact_ref": copy.deepcopy(reference),
                        "report": copy.deepcopy(source.report),
                        "claims": copy.deepcopy(source.report.get("claims", [])),
                    }
        return {
            "conversation_id": conv.id,
            "owner_id": conv.owner_id,
            "topic_id": conv.topic_id,
            "context_epoch": turn.context_epoch
            if turn.context_epoch is not None
            else conv.context_epoch,
            "current_message": message_dict(current),
            "history": history,
            "artifact_ref": copy.deepcopy(turn.artifact_ref),
            "source_policy": turn.source_policy,
            "selected_artifact": selected_artifact,
        }


async def snapshot(
    repo: Repository, conversation_id: str, *, after: int = 0, limit: int = 200
) -> dict[str, Any] | None:
    async with repo.sessions.begin() as session:
        try:
            # Serialize the snapshot against message/event writes; cursor belongs to this snapshot.
            conv = await _lock_conversation(session, conversation_id)
        except ConversationMissing:
            return None
        messages = (
            await session.scalars(
                select(ConversationMessageRow)
                .where(
                    ConversationMessageRow.conversation_id == conv.id,
                    ConversationMessageRow.seq > after,
                )
                .order_by(ConversationMessageRow.seq)
                .limit(limit)
            )
        ).all()
        turns = (
            await session.scalars(
                select(ConversationTurnRow)
                .where(ConversationTurnRow.conversation_id == conv.id)
                .order_by(ConversationTurnRow.ordinal)
            )
        ).all()
        tasks = (
            await session.scalars(
                select(TaskRow)
                .join(ConversationTurnRow, ConversationTurnRow.task_id == TaskRow.id)
                .where(ConversationTurnRow.conversation_id == conv.id)
                .order_by(ConversationTurnRow.ordinal)
            )
        ).all()
        cursor = await session.scalar(
            select(func.max(ConversationEventRow.id)).where(
                ConversationEventRow.conversation_id == conv.id
            )
        )
        message_views = [message_dict(m) for m in messages]
        source_ids = {m.artifact_ref["task_id"] for m in messages if m.artifact_ref}
        heads = {
            head.task_id: head
            for head in (
                await session.scalars(
                    select(WorkspaceHeadRow).where(WorkspaceHeadRow.task_id.in_(source_ids))
                )
            ).all()
        }
        for message in message_views:
            reference = message.get("artifact_ref")
            head = heads.get(reference["task_id"]) if reference else None
            if head and head.revision != reference.get("revision"):
                message.update(
                    artifact_stale=True,
                    current_artifact_ref={
                        "task_id": head.task_id,
                        "revision": head.revision,
                        "payload_hash": head.payload_hash,
                    },
                )
        return {
            "conversation": conversation_dict(conv),
            "messages": message_views,
            "turns": [turn_dict(t) for t in turns],
            "tasks": [task_dict(t) for t in tasks],
            "event_cursor": max(cursor or 0, conv.event_floor),
            "next_after": messages[-1].seq if len(messages) == limit else None,
        }


async def list_conversations(repo: Repository) -> list[dict[str, Any]]:
    async with repo.sessions() as session:
        rows = (
            await session.scalars(
                select(ConversationRow)
                .where(ConversationRow.status != "deleted")
                .order_by(ConversationRow.updated_at.desc())
                .limit(200)
            )
        ).all()
        return [conversation_dict(row) for row in rows]


async def lifecycle(repo: Repository, conversation_id: str, status: str) -> dict[str, Any]:
    if status not in {"open", "archived", "deleted"}:
        raise ValueError("invalid conversation lifecycle")
    async with repo.sessions.begin() as session:
        conv = await _lock_conversation(session, conversation_id)
        conv.status, conv.updated_at = status, utcnow()
        conv.revision += 1
        if status == "deleted":
            conv.context_epoch += 1
            conv.active_turn_id = None
            turns = (
                await session.scalars(
                    select(ConversationTurnRow)
                    .where(ConversationTurnRow.conversation_id == conv.id)
                    .order_by(ConversationTurnRow.task_id)
                )
            ).all()
            ids = [t.task_id for t in turns]
            for turn in turns:
                if turn.status not in TERMINAL:
                    turn.status = "cancelled"
            await session.execute(
                update(TaskRow)
                .where(TaskRow.id.in_(ids), TaskRow.status.in_(["running", "queued"]))
                .values(status="cancelled", lease_owner=None, lease_until=None, updated_at=utcnow())
            )
            from openthesis.longterm import revoke_conversation_in_session

            await revoke_conversation_in_session(session, conv.id)
            conv.title = "已删除会话"
            await session.execute(
                update(TaskRow)
                .where(TaskRow.id.in_(ids))
                .values(
                    request=ResearchRequest(topic="已删除会话").model_dump(),
                    report=None,
                    usage={},
                    error=None,
                )
            )
            await session.execute(
                update(EventRow).where(EventRow.task_id.in_(ids)).values(message="已删除会话")
            )
            await session.execute(
                delete(ConversationEventRow).where(ConversationEventRow.conversation_id == conv.id)
            )
            await session.execute(
                delete(ConversationMessageRow).where(
                    ConversationMessageRow.conversation_id == conv.id
                )
            )
            # Root APIs enforce a deletion overlay on immutable evidence/workspace snapshots.
            logger.info("conversation_deleted tasks=%s", len(ids))
        return conversation_dict(conv)


async def conversation_events(
    repo: Repository,
    conversation_id: str,
    after: int,
    disconnected: Callable[..., Any],
    poll_seconds: float = 0.15,
    heartbeat_seconds: float = 10,
) -> AsyncIterator[str]:
    cursor, last_keepalive = after, time.monotonic()
    while not await disconnected():
        async with repo.sessions() as session:
            conv = await session.get(ConversationRow, conversation_id)
            if conv is None or conv.status == "deleted":
                return
            if cursor < conv.event_floor:
                yield sse("resync_required", {"conversation_id": conversation_id})
                return
            rows = (
                await session.scalars(
                    select(ConversationEventRow)
                    .where(
                        ConversationEventRow.conversation_id == conversation_id,
                        ConversationEventRow.id > cursor,
                    )
                    .order_by(ConversationEventRow.id)
                    .limit(200)
                )
            ).all()
            batch = [event_dict(row) for row in rows]
        for event in batch:
            cursor = event["id"]
            yield sse("conversation_event", event, cursor)
        if len(batch) == 200:
            continue
        if time.monotonic() - last_keepalive >= heartbeat_seconds:
            yield ": keepalive\n\n"
            last_keepalive = time.monotonic()
        await asyncio.sleep(poll_seconds)
