"""Versioned local memory, authoritative source checks and publication dependencies.

Memory is retrieved data, never evidence or tool authorization. No source text is
sent to another service and no model runs during checkpoint maintenance.
"""

import json
import logging
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    and_,
    delete,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from openthesis.domain import MemoryInput, ResearchError
from openthesis.storage import Base, EvidenceRow, MemoryRow, Repository, TaskRow, utcnow

logger = logging.getLogger(__name__)
LOCAL_OWNER = "local"
STATUSES = {"candidate", "active", "conflicted", "superseded", "revoked", "expired"}
KINDS = {"profile", "project_state", "episodic", "research_asset", "procedural_candidate"}
ORIGINS = {"user_declared", "machine_derived", "legacy_user_confirmed", "human_reviewed"}


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(value: Any) -> str:
    return sha256(canonical(value).encode()).hexdigest()


class MemoryConflict(Exception):
    pass


class MemoryMissing(Exception):
    pass


class MemoryItemRow(Base):
    __tablename__ = "memory_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), index=True, default=LOCAL_OWNER)
    key: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(40))
    scope: Mapped[str] = mapped_column(String(20))
    scope_id: Mapped[str] = mapped_column(String(36), default="")
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    origin: Mapped[str] = mapped_column(String(40))
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    supersedes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extractor_version: Mapped[str] = mapped_column(String(40), default="explicit_v1")
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        Index(
            "uq_memory_current_key",
            "owner_id",
            "scope",
            "scope_id",
            "key",
            unique=True,
            sqlite_where=text("current = 1"),
            postgresql_where=text("current = true"),
        ),
    )


class MemoryLinkRow(Base):
    __tablename__ = "memory_links"
    memory_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    memory_revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[dict[str, Any]] = mapped_column(JSON)
    source_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        ForeignKeyConstraint(
            ["memory_id", "memory_revision"],
            ["memory_items.id", "memory_items.revision"],
            name="fk_memory_link_version",
        ),
    )


class ContextCheckpointRow(Base):
    __tablename__ = "context_checkpoints"
    conversation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    context_epoch: Mapped[int] = mapped_column(Integer)
    through_message_id: Mapped[str] = mapped_column(String(36))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ContextManifestRow(Base):
    __tablename__ = "context_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    conversation_id: Mapped[str] = mapped_column(String(36), index=True)
    context_epoch: Mapped[int] = mapped_column(Integer)
    input_hash: Mapped[str] = mapped_column(String(64))
    input_bytes: Mapped[int] = mapped_column(Integer)
    measurement: Mapped[str] = mapped_column(String(60), default="utf8_json_bytes_upper_bound")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


async def _sources(session: AsyncSession, item: MemoryItemRow) -> list[dict[str, Any]]:
    rows = (
        await session.scalars(
            select(MemoryLinkRow)
            .where(
                MemoryLinkRow.memory_id == item.id,
                MemoryLinkRow.memory_revision == item.revision,
            )
            .order_by(MemoryLinkRow.position)
        )
    ).all()
    if any(link.source_hash != content_hash(link.source) for link in rows):
        raise ValueError("记忆来源绑定校验失败")
    return [row.source for row in rows]


async def _item_dict(session: AsyncSession, row: MemoryItemRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "revision": row.revision,
        "key": row.key,
        "kind": row.kind,
        "scope": row.scope,
        "scope_id": row.scope_id or None,
        "content": row.content,
        "content_hash": row.content_hash,
        "status": row.status,
        "origin": row.origin,
        "sources": await _sources(session, row),
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "valid_from": row.valid_from.isoformat(),
        "valid_until": row.valid_until.isoformat() if row.valid_until else None,
        "supersedes": row.supersedes,
        "extractor_version": row.extractor_version,
    }


async def validate_source(session: AsyncSession, source: dict[str, Any]) -> bool:
    """Check exact scoped pointers against original data; IDs alone cannot prove a source."""
    kind = source.get("kind")
    if kind in {"evidence", "artifact", "legacy_report"}:
        from openthesis.conversation_store import task_deleted_in_session

        task_id = source.get("task_id")
        if (
            not task_id
            or await session.get(TaskRow, task_id) is None
            or await task_deleted_in_session(session, task_id)
        ):
            return False
    if kind == "evidence":
        row = await session.get(EvidenceRow, (source.get("task_id"), source.get("evidence_id")))
        return bool(
            row
            and source.get("content_hash")
            and sha256(row.payload.get("text", "").encode()).hexdigest()
            == row.payload.get("content_hash")
            == source["content_hash"]
        )
    if kind == "artifact":
        from openthesis.workspace_storage import WorkspaceVersionRow

        row = await session.get(
            WorkspaceVersionRow, (source.get("task_id"), source.get("revision"))
        )
        return bool(
            row
            and source.get("payload_hash") == row.payload_hash
            and content_hash(row.payload) == row.payload_hash
        )
    if kind == "legacy_report":
        row = await session.get(TaskRow, source.get("task_id"))
        return bool(
            row and row.report is not None and source.get("report_hash") == content_hash(row.report)
        )
    if kind == "message":
        from openthesis.conversation_store import ConversationMessageRow, ConversationRow

        row = await session.get(ConversationMessageRow, source.get("message_id"))
        conversation = await session.get(ConversationRow, row.conversation_id) if row else None
        return bool(
            row
            and conversation
            and conversation.status != "deleted"
            and row.source != "superseded"
            and source.get("content_hash")
            == content_hash({"content": row.content, "artifact_ref": row.artifact_ref})
        )
    if kind == "legacy":
        row = await session.get(MemoryRow, source.get("key"))
        return bool(row and source.get("content_hash") == content_hash(row.content))
    return False


def _validate_fields(fields: dict[str, Any]) -> None:
    if fields["scope"] not in {"global", "topic", "conversation"}:
        raise ValueError("记忆作用域无效")
    if fields["scope"] == "global" and fields.get("scope_id"):
        raise ValueError("全局记忆不接受专题或会话ID")
    if fields["scope"] != "global" and not fields.get("scope_id"):
        raise ValueError("专题或会话记忆需要作用域ID")
    if fields["scope"] == "global" and (
        fields["kind"] != "profile" or fields["origin"] == "machine_derived"
    ):
        raise ValueError("全局记忆仅保存用户明确偏好")
    if fields["kind"] not in KINDS or fields["origin"] not in ORIGINS:
        raise ValueError("记忆类型或来源无效")
    if fields["status"] not in STATUSES:
        raise ValueError("记忆状态无效")
    if fields["kind"] == "procedural_candidate" and fields["status"] == "active":
        raise ValueError("流程经验只能作为候选")
    if fields["kind"] == "research_asset" and not fields.get("sources"):
        raise ValueError("研究资产必须绑定原始来源")
    if fields["origin"] == "machine_derived" and fields["status"] == "active":
        raise ValueError("机器推断不能直接升级为确认记忆")
    if not fields["key"].strip() or not fields["content"].strip():
        raise ValueError("记忆名称与内容不能为空")
    if len(fields["key"]) > 100 or len(fields["content"]) > 12000:
        raise ValueError("记忆内容超过上限")


async def _add_version(session: AsyncSession, fields: dict[str, Any]) -> MemoryItemRow:
    sources = fields.pop("sources", [])
    row = MemoryItemRow(**fields)
    session.add(row)
    await session.flush()
    for position, source in enumerate(sources):
        session.add(
            MemoryLinkRow(
                memory_id=row.id,
                memory_revision=row.revision,
                position=position,
                source=source,
                source_hash=content_hash(source),
            )
        )
    await session.flush()
    return row


async def create_memory(repo: Repository, values: dict[str, Any]) -> dict[str, Any]:
    try:
        return await _create_memory(repo, values)
    except IntegrityError:
        raise MemoryConflict("同作用域名称已存在，请刷新后修订") from None


async def _create_memory(repo: Repository, values: dict[str, Any]) -> dict[str, Any]:
    fields = {
        "key": values["key"],
        "content": values["content"],
        "kind": values.get("kind", "profile"),
        "scope": values.get("scope", "global"),
        "scope_id": values.get("scope_id") or "",
        "origin": values.get("origin", "user_declared"),
        "sources": values.get("sources", []),
        "status": values.get("status", "active"),
    }
    if fields["origin"] == "machine_derived" and "status" not in values:
        fields["status"] = "candidate"
    _validate_fields(fields)
    async with repo.sessions.begin() as session:
        await validate_scope(session, fields)
        if not all([await validate_source(session, source) for source in fields["sources"]]):
            raise ValueError("记忆来源不存在或哈希已变更")
        existing = await session.scalar(
            select(MemoryItemRow).where(
                MemoryItemRow.current.is_(True),
                MemoryItemRow.owner_id == LOCAL_OWNER,
                MemoryItemRow.scope == fields["scope"],
                MemoryItemRow.scope_id == fields["scope_id"],
                MemoryItemRow.key == fields["key"],
            )
        )
        if existing:
            raise MemoryConflict("同作用域名称已存在，请带当前revision修订")
        now = utcnow()
        row = await _add_version(
            session,
            {
                **fields,
                "id": str(uuid4()),
                "revision": 1,
                "owner_id": LOCAL_OWNER,
                "content_hash": content_hash(fields["content"]),
                "current": True,
                "valid_from": now,
                "created_at": now,
                "updated_at": now,
            },
        )
        return await _item_dict(session, row)


async def revise_memory(
    repo: Repository, memory_id: str, expected_revision: int, changes: dict[str, Any]
) -> dict[str, Any]:
    async with repo.sessions.begin() as session:
        row = await session.scalar(
            select(MemoryItemRow)
            .where(
                MemoryItemRow.id == memory_id,
                MemoryItemRow.current.is_(True),
                MemoryItemRow.owner_id == LOCAL_OWNER,
            )
            .with_for_update()
        )
        if row is None:
            raise MemoryMissing("记忆不存在")
        if row.revision != expected_revision:
            raise MemoryConflict("记忆已更新，请刷新后重试")
        sources = changes.get("sources", await _sources(session, row))
        fields = {
            "key": row.key,
            "kind": row.kind,
            "scope": row.scope,
            "scope_id": row.scope_id,
            "content": changes.get("content", row.content),
            "sources": sources,
            "origin": changes.get("origin", row.origin),
            "status": changes.get("status", row.status),
        }
        if changes.get("status") == "active" and row.origin == "machine_derived":
            # This endpoint represents an explicit user action, not model confidence.
            fields["origin"] = "user_declared"
        if fields["content"] != row.content and row.kind == "profile":
            fields["origin"], fields["sources"] = "user_declared", changes.get("sources", [])
            sources = fields["sources"]
        if row.kind == "research_asset" and fields["content"] != row.content:
            fields["status"] = "conflicted"
        _validate_fields(fields)
        await validate_scope(session, fields)
        if fields["status"] == "active" and not all(
            [await validate_source(session, source) for source in sources]
        ):
            raise ValueError("记忆来源不存在或哈希已变更")
        result = await session.execute(
            update(MemoryItemRow)
            .where(
                MemoryItemRow.id == memory_id,
                MemoryItemRow.revision == expected_revision,
                MemoryItemRow.current.is_(True),
            )
            .values(current=False)
        )
        if result.rowcount != 1:
            raise MemoryConflict("记忆已更新，请刷新后重试")
        now = utcnow()
        new = await _add_version(
            session,
            {
                **fields,
                "id": row.id,
                "revision": row.revision + 1,
                "owner_id": row.owner_id,
                "current": True,
                "content_hash": content_hash(fields["content"]),
                "supersedes": row.revision,
                "created_at": row.created_at,
                "updated_at": now,
                "valid_from": now,
                "valid_until": row.valid_until,
                "extractor_version": row.extractor_version,
            },
        )
        return await _item_dict(session, new)


async def _legacy_head(session: AsyncSession, key: str) -> MemoryItemRow | None:
    return await session.scalar(
        select(MemoryItemRow)
        .where(
            MemoryItemRow.owner_id == LOCAL_OWNER,
            MemoryItemRow.scope == "global",
            MemoryItemRow.scope_id == "",
            MemoryItemRow.key == key,
            MemoryItemRow.current.is_(True),
        )
        .with_for_update()
    )


async def _legacy_version(
    session: AsyncSession,
    row: MemoryItemRow | None,
    *,
    key: str,
    content: str,
    status: str,
    origin: str,
    sources: list[dict[str, Any]],
    now: datetime,
) -> None:
    if row is not None:
        changed = await session.execute(
            update(MemoryItemRow)
            .where(
                MemoryItemRow.id == row.id,
                MemoryItemRow.revision == row.revision,
                MemoryItemRow.current.is_(True),
            )
            .values(current=False)
        )
        if changed.rowcount != 1:
            raise MemoryConflict("记忆已更新，请刷新后重试")
    await _add_version(
        session,
        {
            "id": row.id if row else str(uuid5(NAMESPACE_URL, f"openthesis:legacy:{key}")),
            "revision": row.revision + 1 if row else 1,
            "owner_id": LOCAL_OWNER,
            "key": key,
            "kind": "profile",
            "scope": "global",
            "scope_id": "",
            "content": content,
            "content_hash": content_hash(content),
            "status": status,
            "origin": origin,
            "current": True,
            "supersedes": row.revision if row else None,
            "extractor_version": "legacy_adapter_v1",
            "valid_from": now,
            "valid_until": None,
            "created_at": row.created_at if row else now,
            "updated_at": now,
            "sources": sources,
        },
    )


async def put_legacy_memory(repo: Repository, memory: MemoryInput) -> None:
    """An explicit old-API PUT updates raw and canonical memory in one transaction."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    async with repo.sessions.begin() as session:
        now = utcnow()
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
        # Serialize same-key legacy writes before selecting the canonical head.
        await session.execute(
            insert(MemoryRow)
            .values(
                key=memory.key,
                content=memory.content,
                source="user_confirmed",
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["key"],
                set_={
                    "content": memory.content,
                    "source": "user_confirmed",
                    "updated_at": now,
                },
            )
        )
        row = await _legacy_head(session, memory.key)
        await _legacy_version(
            session,
            row,
            key=memory.key,
            content=memory.content,
            status="active",
            origin="legacy_user_confirmed",
            now=now,
            sources=[
                {"kind": "legacy", "key": memory.key, "content_hash": content_hash(memory.content)}
            ],
        )


async def delete_legacy_memory(repo: Repository, key: str) -> bool:
    """Delete the raw old record and revoke the same global canonical key atomically."""
    async with repo.sessions.begin() as session:
        raw = await session.get(MemoryRow, key)
        removed = await session.execute(delete(MemoryRow).where(MemoryRow.key == key))
        row = await _legacy_head(session, key)
        if row is not None and row.status != "revoked":
            await _legacy_version(
                session,
                row,
                key=key,
                content=row.content,
                status="revoked",
                origin=row.origin,
                sources=await _sources(session, row),
                now=utcnow(),
            )
            return True
        if row is None and raw is not None:
            await _legacy_version(
                session,
                None,
                key=key,
                content=raw.content,
                status="revoked",
                origin="legacy_user_confirmed",
                sources=[],
                now=utcnow(),
            )
        return removed.rowcount == 1


async def list_legacy_memories(repo: Repository) -> list[dict[str, Any]]:
    """Expose the old response shape using authoritative active global preferences."""
    await import_legacy(repo)
    async with repo.sessions() as session:
        now = utcnow()
        rows = (
            await session.scalars(
                select(MemoryItemRow)
                .where(
                    MemoryItemRow.owner_id == LOCAL_OWNER,
                    MemoryItemRow.scope == "global",
                    MemoryItemRow.scope_id == "",
                    MemoryItemRow.current.is_(True),
                    MemoryItemRow.kind == "profile",
                    MemoryItemRow.status == "active",
                    MemoryItemRow.valid_from <= now,
                    or_(MemoryItemRow.valid_until.is_(None), MemoryItemRow.valid_until > now),
                )
                .order_by(MemoryItemRow.key)
            )
        ).all()
        result = []
        for row in rows:
            try:
                sources = await _sources(session, row)
            except ValueError:
                continue
            if row.content_hash != content_hash(row.content) or not all(
                [await validate_source(session, source) for source in sources]
            ):
                continue
            result.append(
                {
                    "key": row.key,
                    "content": row.content,
                    "source": "user_confirmed",
                    "updated_at": row.updated_at.isoformat(),
                }
            )
        return result


async def validate_scope(session: AsyncSession, fields: dict[str, Any]) -> None:
    if fields.get("scope") == "conversation":
        from openthesis.conversation_store import ConversationRow

        conversation = await session.get(ConversationRow, fields["scope_id"])
        if conversation is None or conversation.status == "deleted":
            raise ValueError("记忆所属会话不存在或已删除")


async def invalidate_artifact_memories_in_session(session: AsyncSession, task_id: str) -> None:
    """Preserve prior versions while superseding automatic recall of changed dependencies."""
    links = (
        await session.scalars(
            select(MemoryLinkRow).where(
                MemoryLinkRow.source["task_id"].as_string() == task_id,
            )
        )
    ).all()
    for identifier in sorted({link.memory_id for link in links}):
        row = await session.scalar(
            select(MemoryItemRow)
            .where(
                MemoryItemRow.id == identifier,
                MemoryItemRow.current.is_(True),
            )
            .with_for_update()
        )
        if row is None or row.status not in {"active", "candidate"}:
            continue
        sources = await _sources(session, row)
        fields = {
            column.key: getattr(row, column.key) for column in MemoryItemRow.__table__.columns
        }
        changed = await session.execute(
            update(MemoryItemRow)
            .where(
                MemoryItemRow.id == identifier,
                MemoryItemRow.revision == row.revision,
                MemoryItemRow.current.is_(True),
            )
            .values(current=False)
        )
        if changed.rowcount == 1:
            await _add_version(
                session,
                {
                    **fields,
                    "revision": row.revision + 1,
                    "current": True,
                    "status": "superseded",
                    "supersedes": row.revision,
                    "updated_at": utcnow(),
                    "valid_from": utcnow(),
                    "sources": sources,
                },
            )


async def import_legacy(repo: Repository) -> None:
    """Idempotent adapter; a revoked import is never revived by the old table."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    async with repo.sessions.begin() as session:
        rows = (await session.scalars(select(MemoryRow))).all()
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
        for row in rows:
            memory_id = str(uuid5(NAMESPACE_URL, f"openthesis:legacy:{row.key}"))
            current = await session.scalar(
                select(MemoryItemRow)
                .where(
                    MemoryItemRow.id == memory_id,
                    MemoryItemRow.current.is_(True),
                )
                .with_for_update()
            )
            if current is not None:
                if (
                    current.status != "active"
                    or current.origin != "legacy_user_confirmed"
                    or (current.content_hash == content_hash(row.content))
                ):
                    continue
                changed = await session.execute(
                    update(MemoryItemRow)
                    .where(
                        MemoryItemRow.id == memory_id,
                        MemoryItemRow.revision == current.revision,
                        MemoryItemRow.current.is_(True),
                    )
                    .values(current=False)
                )
                if changed.rowcount != 1:
                    continue
                await _add_version(
                    session,
                    {
                        "id": memory_id,
                        "revision": current.revision + 1,
                        "owner_id": LOCAL_OWNER,
                        "key": row.key,
                        "kind": "profile",
                        "scope": "global",
                        "scope_id": "",
                        "content": row.content,
                        "content_hash": content_hash(row.content),
                        "status": "active",
                        "origin": "legacy_user_confirmed",
                        "current": True,
                        "supersedes": current.revision,
                        "extractor_version": "legacy_adapter_v1",
                        "valid_from": row.updated_at,
                        "created_at": current.created_at,
                        "updated_at": row.updated_at,
                        "sources": [
                            {
                                "kind": "legacy",
                                "key": row.key,
                                "content_hash": content_hash(row.content),
                            }
                        ],
                    },
                )
                continue
            await session.execute(
                insert(MemoryItemRow)
                .values(
                    id=memory_id,
                    revision=1,
                    owner_id=LOCAL_OWNER,
                    key=row.key,
                    kind="profile",
                    scope="global",
                    scope_id="",
                    content=row.content,
                    content_hash=content_hash(row.content),
                    status="active",
                    origin="legacy_user_confirmed",
                    current=True,
                    extractor_version="legacy_adapter_v1",
                    valid_from=row.updated_at,
                    created_at=row.updated_at,
                    updated_at=row.updated_at,
                )
                .on_conflict_do_nothing()
            )
            if await session.get(MemoryItemRow, (memory_id, 1)):
                source = {
                    "kind": "legacy",
                    "key": row.key,
                    "content_hash": content_hash(row.content),
                }
                await session.execute(
                    insert(MemoryLinkRow)
                    .values(
                        memory_id=memory_id,
                        memory_revision=1,
                        position=0,
                        source=source,
                        source_hash=content_hash(source),
                    )
                    .on_conflict_do_nothing()
                )


async def list_memories(
    repo: Repository,
    *,
    scope: str | None = None,
    scope_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    await import_legacy(repo)
    async with repo.sessions() as session:
        query = select(MemoryItemRow).where(
            MemoryItemRow.current.is_(True), MemoryItemRow.owner_id == LOCAL_OWNER
        )
        if scope:
            query = query.where(MemoryItemRow.scope == scope)
        if scope_id:
            query = query.where(MemoryItemRow.scope_id == scope_id)
        if status:
            query = query.where(MemoryItemRow.status == status)
        rows = (
            await session.scalars(
                query.order_by(MemoryItemRow.updated_at.desc(), MemoryItemRow.id).limit(500)
            )
        ).all()
        return [await _item_dict(session, row) for row in rows]


def _keywords(value: str) -> set[str]:
    words = set(re.findall(r"[a-z0-9_]+", value.casefold()))
    for run in re.findall(r"[\u3400-\u9fff]+", value):
        words.update(run[i : i + 2] for i in range(max(1, len(run) - 1)))
    return words


async def recall_memories(
    repo: Repository,
    *,
    query: str,
    topic_id: str | None = None,
    conversation_id: str | None = None,
    owner_id: str = LOCAL_OWNER,
    limit: int = 12,
) -> list[dict[str, Any]]:
    if owner_id != LOCAL_OWNER:
        return []
    await import_legacy(repo)
    async with repo.sessions() as session:
        now = utcnow()
        scopes = [MemoryItemRow.scope == "global"]
        if topic_id:
            scopes.append(and_(MemoryItemRow.scope == "topic", MemoryItemRow.scope_id == topic_id))
        if conversation_id:
            scopes.append(
                and_(
                    MemoryItemRow.scope == "conversation", MemoryItemRow.scope_id == conversation_id
                )
            )
        rows = (
            await session.scalars(
                select(MemoryItemRow)
                .where(
                    MemoryItemRow.owner_id == owner_id,
                    MemoryItemRow.current.is_(True),
                    MemoryItemRow.status == "active",
                    MemoryItemRow.valid_from <= now,
                    or_(MemoryItemRow.valid_until.is_(None), MemoryItemRow.valid_until > now),
                    or_(*scopes),
                )
                .order_by(MemoryItemRow.id)
            )
        ).all()
        keywords = _keywords(query)
        ranked: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            if row.content_hash != content_hash(row.content):
                continue
            try:
                sources = await _sources(session, row)
            except ValueError:
                continue
            if not all([await validate_source(session, source) for source in sources]):
                continue
            from openthesis.workspace_storage import WorkspaceHeadRow

            historical = False
            for source in sources:
                if source.get("kind") == "artifact":
                    head = await session.get(WorkspaceHeadRow, source["task_id"])
                    historical |= bool(head and head.revision != source["revision"])
            if historical:
                continue
            score = len(keywords & _keywords(row.key + " " + row.content))
            general_preference = row.kind == "profile" and any(
                word in row.key.casefold()
                for word in ("language", "format", "style", "语言", "格式", "展示", "风格")
            )
            if score == 0 and not general_preference:
                continue
            # Scoped values win key conflicts; current user constraints outrank memories.
            priority = {"global": 0, "topic": 1, "conversation": 2}[row.scope]
            ranked.append((priority * 100 + score, await _item_dict(session, row)))
        ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
        seen: set[str] = set()
        selected = []
        for _, item in ranked:
            if item["key"] not in seen:
                selected.append(item)
                seen.add(item["key"])
            if len(selected) >= limit:
                break
        return selected


async def validate_in_session(session: AsyncSession, task_id: str) -> None:
    """Called after Conversation→Task locks, then lock Artifact→Memory in stable order."""
    task = await session.get(TaskRow, task_id)
    if task is None:
        return
    manifests = (
        await session.scalars(
            select(ContextManifestRow)
            .where(
                ContextManifestRow.task_id == task_id,
                ContextManifestRow.attempt == task.attempts,
            )
            .order_by(ContextManifestRow.id)
        )
    ).all()
    if not manifests:
        return
    from openthesis.conversation_store import ConversationRow
    from openthesis.workspace_storage import WorkspaceHeadRow

    for manifest in manifests:
        conversation = await session.get(ConversationRow, manifest.conversation_id)
        if (
            not conversation
            or conversation.status == "deleted"
            or (conversation.context_epoch != manifest.context_epoch)
        ):
            raise ResearchError("会话约束已更新，本轮上下文失效，请重新执行")
    artifacts = sorted(
        [ref for manifest in manifests for ref in manifest.payload.get("artifact_heads", [])],
        key=lambda ref: (ref["task_id"], ref["revision"], ref["payload_hash"]),
    )
    for ref in artifacts:
        source_task = ref["task_id"]
        head = await session.scalar(
            select(WorkspaceHeadRow)
            .where(WorkspaceHeadRow.task_id == source_task)
            .with_for_update()
        )
        if (
            head is None
            or head.revision != ref["revision"]
            or head.payload_hash != ref["payload_hash"]
        ):
            raise ResearchError("依赖产物已更新，本轮上下文失效，请重新执行")
    memory_refs = [ref for manifest in manifests for ref in manifest.payload.get("memories", [])]
    for ref in sorted(memory_refs, key=lambda item: (item["id"], item["revision"])):
        row = await session.scalar(
            select(MemoryItemRow)
            .where(
                MemoryItemRow.id == ref["id"],
                MemoryItemRow.current.is_(True),
            )
            .with_for_update()
        )
        now = utcnow()
        valid_until = row.valid_until.replace(tzinfo=UTC) if row and row.valid_until else None
        if (
            row is None
            or row.revision != ref["revision"]
            or row.status != "active"
            or (row.content_hash != ref["content_hash"] or (valid_until and valid_until <= now))
        ):
            raise ResearchError("采用的记忆已修订或撤销，本轮上下文失效，请重新执行")
        if not all(
            [await validate_source(session, source) for source in await _sources(session, row)]
        ):
            raise ResearchError("采用的记忆来源已失效，请重新执行")
    for manifest in manifests:
        for source in manifest.payload.get("sources", []):
            if not await validate_source(session, source):
                raise ResearchError("上下文来源已变更，请重新执行")


def message_source(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "message",
        "message_id": message["id"],
        "content_hash": content_hash(
            {
                "content": message["content"],
                "artifact_ref": message.get("artifact_ref"),
            }
        ),
    }


def checkpoint_payload(history: list[dict[str, Any]]) -> dict[str, Any]:
    """Rebuild from primary messages, never summarize a summary or invent constraints."""
    users = [turn["user"] for turn in history]
    assistants = [turn["assistant"] for turn in history]

    def entry(message: dict[str, Any]) -> dict[str, Any]:
        return {
            "text": message["content"],
            "source_message_ids": [message["id"]],
            "source_hash": message_source(message)["content_hash"],
        }

    return {
        "schema_version": 1,
        "origin": "machine_derived",
        "semantic_validation": "unreviewed",
        "goal": entry(users[0]) if users else None,
        "constraints": [entry(message) for message in users],
        "decisions": [],
        "open_questions": [],
        "completed_steps": [
            {"source_message_ids": [message["id"]], "kind": message.get("kind", "answer")}
            for message in assistants
        ],
        "artifact_refs": [
            message["artifact_ref"]
            for message in assistants
            if message.get("artifact_ref") and not message.get("artifact_stale")
        ],
        "evidence_refs": [],
        "sources": [message_source(message) for message in users + assistants],
        "notice": "用户原话是约束；助手消息和机器检查点不是论文证据。最新用户要求优先于旧记忆。",
    }


async def checkpoint_in_session(session: AsyncSession, message: dict[str, Any]) -> None:
    from openthesis.conversation_store import (
        ConversationMessageRow,
        ConversationRow,
        ConversationTurnRow,
    )

    await session.flush()
    conversation = await session.get(ConversationRow, message["conversation_id"])
    if conversation is None or conversation.status == "deleted":
        return
    turns = (
        await session.scalars(
            select(ConversationTurnRow)
            .where(
                ConversationTurnRow.conversation_id == conversation.id,
                ConversationTurnRow.status.in_(["completed", "partial"]),
            )
            .order_by(ConversationTurnRow.ordinal)
        )
    ).all()
    history = []
    for turn in turns:
        rows = (
            await session.scalars(
                select(ConversationMessageRow)
                .where(
                    ConversationMessageRow.turn_id == turn.id,
                    ConversationMessageRow.source != "superseded",
                )
                .order_by(ConversationMessageRow.seq)
            )
        ).all()
        users = [row for row in rows if row.role == "user"]
        assistants = [row for row in rows if row.role == "assistant"]
        if users and assistants:

            def as_message(row: Any) -> dict[str, Any]:
                return {
                    "id": row.id,
                    "content": row.content,
                    "kind": row.kind,
                    "artifact_ref": row.artifact_ref,
                }

            history.append({"user": as_message(users[0]), "assistant": as_message(assistants[-1])})
    previous = await session.scalar(
        select(ContextCheckpointRow)
        .where(
            ContextCheckpointRow.conversation_id == conversation.id,
        )
        .order_by(ContextCheckpointRow.revision.desc())
        .limit(1)
    )
    payload = checkpoint_payload(history)
    session.add(
        ContextCheckpointRow(
            conversation_id=conversation.id,
            revision=previous.revision + 1 if previous else 1,
            context_epoch=conversation.context_epoch,
            through_message_id=message["id"],
            payload=payload,
            payload_hash=content_hash(payload),
        )
    )


async def revoke_conversation_in_session(session: AsyncSession, conversation_id: str) -> None:
    """Deletion overlay scrubs bodies in every derived revision, without reverse locks."""
    from openthesis.conversation_store import ConversationMessageRow, ConversationTurnRow

    message_ids = set(
        (
            await session.scalars(
                select(ConversationMessageRow.id).where(
                    ConversationMessageRow.conversation_id == conversation_id
                )
            )
        ).all()
    )
    task_ids = set(
        (
            await session.scalars(
                select(ConversationTurnRow.task_id).where(
                    ConversationTurnRow.conversation_id == conversation_id
                )
            )
        ).all()
    )
    links = (await session.scalars(select(MemoryLinkRow))).all()
    dependent_ids = {
        link.memory_id
        for link in links
        if link.source.get("message_id") in message_ids or link.source.get("task_id") in task_ids
    }
    rows = (
        await session.scalars(
            select(MemoryItemRow)
            .where(
                or_(
                    and_(
                        MemoryItemRow.scope == "conversation",
                        MemoryItemRow.scope_id == conversation_id,
                    ),
                    MemoryItemRow.id.in_(dependent_ids),
                )
            )
            .order_by(MemoryItemRow.id)
            .with_for_update()
        )
    ).all()
    for row in rows:
        row.content, row.content_hash, row.status = "", content_hash(""), "revoked"
    for link in links:
        if link.memory_id in {row.id for row in rows}:
            await session.delete(link)
    await session.execute(
        delete(ContextCheckpointRow).where(ContextCheckpointRow.conversation_id == conversation_id)
    )
    await session.execute(
        delete(ContextManifestRow).where(ContextManifestRow.conversation_id == conversation_id)
    )
