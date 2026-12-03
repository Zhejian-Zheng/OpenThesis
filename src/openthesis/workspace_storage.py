"""Immutable workspace snapshots and pinned topics, sharing the repository transaction."""

import copy
import json
import logging
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    func,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from openthesis.domain import Citation, Claim, Evidence, Report, ResearchRequest, TaskStatus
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
from openthesis.workspace import WorkspacePayload

logger = logging.getLogger(__name__)


class WorkspaceConflict(Exception):
    pass


class WorkspaceMissing(Exception):
    pass


class WorkspaceVersionRow(Base):
    __tablename__ = "workspace_versions"
    task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(
            ["task_id", "parent_revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_workspace_parent",
        ),
    )


class WorkspaceHeadRow(Base):
    __tablename__ = "workspace_heads"
    task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    payload_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        ForeignKeyConstraint(
            ["task_id", "revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_workspace_head_version",
            deferrable=True,
            initially="DEFERRED",
        ),
    )


class TopicRow(Base):
    __tablename__ = "research_topics"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TopicItemRow(Base):
    __tablename__ = "research_topic_items"
    topic_id: Mapped[str] = mapped_column(ForeignKey("research_topics.id"), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(
            ["task_id", "revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_topic_workspace_version",
        ),
    )


class FollowupRow(Base):
    __tablename__ = "research_followups"
    child_task_id: Mapped[str] = mapped_column(ForeignKey("research_tasks.id"), primary_key=True)
    parent_task_id: Mapped[str] = mapped_column(String(36))
    parent_revision: Mapped[int] = mapped_column(Integer)
    parent_hash: Mapped[str] = mapped_column(String(64))
    claim_id: Mapped[str] = mapped_column(String(40))
    question: Mapped[str] = mapped_column(Text)
    allow_new_sources: Mapped[bool] = mapped_column(default=False)
    evidence_mapping: Mapped[dict[str, str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(
            ["parent_task_id", "parent_revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_followup_parent",
        ),
    )


def content_hash(payload: dict[str, Any]) -> str:
    return sha256(
        json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def version_dict(row: WorkspaceVersionRow, *, include_payload: bool = True) -> dict[str, Any]:
    result = {
        "task_id": row.task_id,
        "revision": row.revision,
        "parent_revision": row.parent_revision,
        "payload_hash": row.payload_hash,
        "reason": row.reason,
        "created_at": row.created_at.isoformat(),
    }
    if include_payload:
        result["payload"] = copy.deepcopy(row.payload)
    return result


async def publish_in_session(
    session: AsyncSession,
    task_id: str,
    payload: dict[str, Any],
    reason: str = "research",
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """No commit: caller fences worker lease or task status in this same transaction."""
    payload = WorkspacePayload.model_validate(payload).model_dump(mode="json")
    digest = content_hash(payload)
    dialect = session.get_bind().dialect.name
    insert = sqlite_insert if dialect == "sqlite" else pg_insert
    # This write serializes first publication, including SQLite's concurrent transactions.
    await session.execute(
        insert(WorkspaceHeadRow)
        .values(task_id=task_id, revision=0, payload_hash="")
        .on_conflict_do_nothing(index_elements=["task_id"])
    )
    head = await session.get(WorkspaceHeadRow, task_id, populate_existing=True)
    assert head is not None
    previous = head.revision
    if expected_revision is not None and previous != expected_revision:
        raise WorkspaceConflict("工作台已有新版本，请重新加载后核对")
    revision = previous + 1
    changed = await session.execute(
        update(WorkspaceHeadRow)
        .where(
            WorkspaceHeadRow.task_id == task_id,
            WorkspaceHeadRow.revision == previous,
            WorkspaceHeadRow.payload_hash == head.payload_hash,
        )
        .values(revision=revision, payload_hash=digest)
    )
    if changed.rowcount != 1:
        raise WorkspaceConflict("工作台已有新版本，请重新加载后核对")
    row = WorkspaceVersionRow(
        task_id=task_id,
        revision=revision,
        parent_revision=previous or None,
        payload_hash=digest,
        payload=payload,
        reason=reason,
    )
    session.add(row)
    await session.flush()
    logger.info("workspace_published revision=%s reason=%s", revision, reason)
    return version_dict(row)


async def get_workspace(
    repo: Repository,
    task_id: str,
    revision: int | None = None,
) -> dict[str, Any] | None:
    from openthesis.conversation_store import task_deleted_in_session

    async with repo.sessions() as session:
        if await task_deleted_in_session(session, task_id):
            return None
        if revision is None:
            head = await session.get(WorkspaceHeadRow, task_id)
            if head is None:
                return None
            revision = head.revision
        row = await session.get(WorkspaceVersionRow, (task_id, revision))
        return version_dict(row) if row else None


async def list_versions(repo: Repository, task_id: str) -> list[dict[str, Any]]:
    from openthesis.conversation_store import task_deleted_in_session

    async with repo.sessions() as session:
        if await task_deleted_in_session(session, task_id):
            return []
        rows = (
            await session.scalars(
                select(WorkspaceVersionRow)
                .where(WorkspaceVersionRow.task_id == task_id)
                .order_by(WorkspaceVersionRow.revision.desc())
            )
        ).all()
        return [version_dict(row, include_payload=False) for row in rows]


async def _editable_task(session: AsyncSession, task_id: str) -> TaskRow:
    from openthesis.conversation_store import lock_for_task, task_deleted_in_session

    if await task_deleted_in_session(session, task_id):
        raise WorkspaceMissing("任务不存在")
    await lock_for_task(session, task_id)
    # Acquire the same task write lock as retry/claim before reading HEAD or publishing.
    row = (
        await session.execute(
            update(TaskRow)
            .where(
                TaskRow.id == task_id,
                TaskRow.status.not_in([TaskStatus.RUNNING, TaskStatus.QUEUED]),
            )
            .values(updated_at=utcnow())
            .returning(TaskRow)
        )
    ).scalar_one_or_none()
    if row is None:
        if await session.get(TaskRow, task_id) is None:
            raise WorkspaceMissing("任务不存在")
        raise WorkspaceConflict("任务正在排队或运行，结束后再修改工作台")
    return row


async def _expected_version(
    session: AsyncSession,
    task_id: str,
    revision: int,
) -> WorkspaceVersionRow:
    head = await session.get(WorkspaceHeadRow, task_id)
    if head is None:
        raise WorkspaceMissing("任务尚无已发布工作台")
    if head.revision != revision:
        raise WorkspaceConflict("工作台已有新版本，请重新加载后核对")
    row = await session.get(WorkspaceVersionRow, (task_id, revision))
    assert row is not None
    return row


def _claim(payload: dict[str, Any], claim_id: str) -> dict[str, Any]:
    for claim in payload["claims"]:
        if claim["id"] == claim_id:
            return claim
    raise ValueError("判断不属于该版本")


async def review_workspace(
    repo: Repository,
    task_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    async with repo.sessions.begin() as session:
        task = await _editable_task(session, task_id)
        source = await _expected_version(session, task_id, body["expected_revision"])
        payload = copy.deepcopy(source.payload)
        claim = _claim(payload, body["claim_id"])
        changed = body.get("statement") is not None or body.get("citations") is not None
        if changed and body["decision"] != "corrected":
            raise ValueError("更正文本或引用必须选择 corrected")
        if body["decision"] == "corrected" and not changed:
            raise ValueError("更正必须提供文本或引用")
        if changed:
            data = Claim.model_validate(claim).model_dump()
            if body.get("statement") is not None:
                data["statement"] = body["statement"]
            if body.get("citations") is not None:
                refs = [Citation.model_validate(item) for item in body["citations"]]
                pages = {p["id"]: Evidence.model_validate(p) for p in payload["evidence"]}
                if not refs or any(
                    ref.evidence_id not in pages
                    or not 0 <= ref.start < ref.end <= len(pages[ref.evidence_id].text)
                    for ref in refs
                ):
                    raise ValueError("更正引用必须定位当前版本的冻结原文")
                data.update(
                    citations=[ref.model_dump() for ref in refs],
                    evidence_ids=[ref.evidence_id for ref in refs],
                    supporting_quotes=[
                        pages[ref.evidence_id].text[ref.start : ref.end] for ref in refs
                    ],
                )
            replacement = Claim.model_validate(data)
            report = Report.model_validate(payload["report"])
            report.claims[claim["claim_index"]] = replacement
            from openthesis.domain import finalize_report

            report, binding = finalize_report(
                report, [Evidence.model_validate(p) for p in payload["evidence"]]
            )
            payload["report"] = report.model_dump(mode="json")
            task.usage = {**task.usage, **binding, "semantic_review_status": "stale"}
            task.usage["model_semantic_review"] = {"status": "stale", "assessments": []}
            claim.update(replacement.model_dump(mode="json"))
            for review in payload["reviews"]:
                if review["claim_id"] == claim["id"]:
                    review["stale"] = True
            for group in ("readcards", "experiments", "comparisons"):
                for dependent in payload[group]:
                    if claim["id"] in dependent["claim_ids"]:
                        dependent["review_required"] = True
                        dependent["review_status"] = "unreviewed"
                        if group == "comparisons":
                            dependent["judgement"] = "insufficient_information"
                            dependent["ranking_claim_ids"] = []
                            dependent["reason"] = "依据已更正，实验条件与比较结论需重新核查"
            payload["semantic_review"] = {
                "status": "stale",
                "reason": "依据已更新，需重新评估",
                "previous": payload.get("semantic_review", {}),
            }
            payload["state"]["semantic_validation"] = "unreviewed"
        claim["review_status"] = body["decision"]
        claim["review_required"] = False
        payload["reviews"].append(
            {
                "revision": source.revision,
                "claim_id": claim["id"],
                "reviewer": body["reviewer"],
                "decision": body["decision"],
                "reason": body["reason"],
                "checked_scope": body["checked_scope"],
                "reviewed_at": utcnow().isoformat(),
                "claim_hash": content_hash(Claim.model_validate(claim).model_dump()),
                "source_payload_hash": source.payload_hash,
                "applies_to_revision": source.revision + 1,
                "reviewer_kind": "human",
                "stale": False,
            }
        )
        payload["state"]["human_review"] = (
            "reviewed"
            if all(c["review_status"] != "unreviewed" for c in payload["claims"])
            else "partial"
        )
        result = await publish_in_session(
            session, task_id, payload, reason="human_review", expected_revision=source.revision
        )
        if changed:
            from openthesis.conversation_store import invalidate_artifact_in_session
            from openthesis.longterm import invalidate_artifact_memories_in_session

            await invalidate_artifact_in_session(session, task_id, result)
            await invalidate_artifact_memories_in_session(session, task_id)
        task.report = payload["report"]
        session.add(
            EventRow(task_id=task_id, kind="workspace_review", message="已保存人工核对版本")
        )
        return result


async def create_followup(
    repo: Repository,
    task_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    async with repo.sessions.begin() as session:
        parent = await _editable_task(session, task_id)
        source = await _expected_version(session, task_id, body["expected_revision"])
        _claim(source.payload, body["claim_id"])
        scope = "open" if body["allow_new_sources"] else "frozen"
        budget = {key: body[key] for key in ("max_turns", "max_tool_calls", "timeout_seconds")}
        request = ResearchRequest.model_validate(
            {
                **parent.request,
                **budget,
                "topic": body["question"],
                "paper_urls": [],
                "document_ids": [],
                "subquestions": [],
                "source_scope": scope,
                "structured_reading": True,
                "allow_cloud_knowledge": False,
            }
        )
        child = TaskRow(
            id=str(uuid4()),
            request=request.model_dump(),
            mode=parent.mode,
            status=TaskStatus.QUEUED,
        )
        session.add(child)
        await session.flush()
        paper_ids = {page["paper_id"] for page in source.payload["evidence"]}
        papers = (
            await session.scalars(
                select(PaperRow).where(
                    PaperRow.task_id == task_id, PaperRow.paper_id.in_(paper_ids)
                )
            )
        ).all()
        for paper in papers:
            session.add(
                PaperRow(
                    task_id=child.id, paper_id=paper.paper_id, payload=copy.deepcopy(paper.payload)
                )
            )
        mapping = {}
        for page in source.payload["evidence"]:
            # IDs are task-local; the explicit mapping records identity within the copied snapshot.
            mapping[page["id"]] = page["id"]
            session.add(
                EvidenceRow(task_id=child.id, evidence_id=page["id"], payload=copy.deepcopy(page))
            )
        session.add(
            FollowupRow(
                child_task_id=child.id,
                parent_task_id=task_id,
                parent_revision=source.revision,
                parent_hash=source.payload_hash,
                claim_id=body["claim_id"],
                question=body["question"],
                allow_new_sources=body["allow_new_sources"],
                evidence_mapping=mapping,
            )
        )
        session.add(
            EventRow(task_id=child.id, kind="queued", message="已冻结父版本材料，补证任务已排队")
        )
        await session.flush()
        return {
            "task": task_dict(child),
            "parent_task_id": task_id,
            "parent_revision": source.revision,
            "claim_id": body["claim_id"],
            "source_scope": scope,
            "budget": budget,
            "evidence_mapping": mapping,
        }


def _topic_dict(row: TopicRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "description": row.description,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


async def list_topics(repo: Repository) -> list[dict[str, Any]]:
    async with repo.sessions() as session:
        rows = (
            await session.execute(
                select(TopicRow, func.count(TopicItemRow.task_id))
                .outerjoin(TopicItemRow, TopicItemRow.topic_id == TopicRow.id)
                .group_by(TopicRow.id)
                .order_by(TopicRow.updated_at.desc())
            )
        ).all()
        return [{**_topic_dict(topic), "item_count": count} for topic, count in rows]


async def create_topic(repo: Repository, title: str, description: str) -> dict[str, Any]:
    async with repo.sessions.begin() as session:
        row = TopicRow(id=str(uuid4()), title=title, description=description)
        session.add(row)
        await session.flush()
        return {**_topic_dict(row), "items": []}


async def get_topic(repo: Repository, topic_id: str) -> dict[str, Any] | None:
    async with repo.sessions() as session:
        topic = await session.get(TopicRow, topic_id)
        if topic is None:
            return None
        rows = (
            await session.execute(
                select(TopicItemRow, WorkspaceHeadRow.revision)
                .join(WorkspaceHeadRow, WorkspaceHeadRow.task_id == TopicItemRow.task_id)
                .where(TopicItemRow.topic_id == topic_id)
                .order_by(TopicItemRow.created_at)
            )
        ).all()
        return {
            **_topic_dict(topic),
            "items": [
                {
                    "task_id": item.task_id,
                    "revision": item.revision,
                    "payload_hash": item.payload_hash,
                    "created_at": item.created_at.isoformat(),
                    "head_revision": head,
                    "stale": head != item.revision,
                }
                for item, head in rows
            ],
        }


async def add_topic_item(
    repo: Repository,
    topic_id: str,
    task_id: str,
    revision: int,
) -> dict[str, Any]:
    async with repo.sessions.begin() as session:
        await _editable_task(session, task_id)
        topic = await session.get(TopicRow, topic_id)
        version = await session.get(WorkspaceVersionRow, (task_id, revision))
        if topic is None or version is None:
            raise WorkspaceMissing("专题或工作台版本不存在")
        dialect = session.get_bind().dialect.name
        insert = sqlite_insert if dialect == "sqlite" else pg_insert
        await session.execute(
            insert(TopicItemRow)
            .values(
                topic_id=topic_id,
                task_id=task_id,
                revision=revision,
                payload_hash=version.payload_hash,
                created_at=utcnow(),
            )
            .on_conflict_do_nothing(index_elements=["topic_id", "task_id", "revision"])
        )
        topic.updated_at = utcnow()
    result = await get_topic(repo, topic_id)
    assert result is not None
    return result
