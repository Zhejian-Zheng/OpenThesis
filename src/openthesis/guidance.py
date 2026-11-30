"""Curated method references, isolated from task-scoped paper evidence."""

import asyncio
import json
import logging
import math
import time
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openthesis.domain import ResearchError
from openthesis.knowledge import DifyClient, normalized
from openthesis.retrieval import query_tokens

logger = logging.getLogger(__name__)
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,63}$")]
BUNDLE_PREAMBLE = (
    "# OpenThesis 学术方法知识库\n\n"
    "本文件为合并试用版；正式更新建议按 units 中的文件逐项导入。\n"
    "正文是原创学术方法建议，不能代替目标论文的原文证据。"
    "核验范围为一手题录/摘要/作者资料，尚未经人工学术审核。\n\n"
)


class KnowledgeSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: Identifier
    title: str = Field(min_length=1)
    url: str = Field(pattern=r"^https://")
    kind: Literal["guidance_source", "benchmark", "dataset"]
    version: str
    retrieved_at: str
    content_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    license_url: str = Field(pattern=r"^https://")
    rights_note: str
    verified_by: str
    verification_scope: str


class KnowledgeUnit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: Identifier
    title: str = Field(min_length=1, max_length=150)
    tags: list[str] = Field(min_length=1, max_length=20)
    keywords: list[str] = Field(min_length=1, max_length=100)
    source_ids: list[Identifier] = Field(min_length=1, max_length=10)
    content: str = Field(min_length=150, max_length=6000)
    review_status: Literal["source_checked_ai_not_human"]

    @property
    def content_hash(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class KnowledgeCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    name: str
    version_date: str
    scope: Literal["method_guidance_not_paper_evidence"]
    sources: list[KnowledgeSource] = Field(min_length=1, max_length=500)
    units: list[KnowledgeUnit] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def references(self) -> "KnowledgeCatalog":
        sources = {source.id for source in self.sources}
        if len(sources) != len(self.sources) or len({u.id for u in self.units}) != len(self.units):
            raise ValueError("知识与来源 ID 不得重复")
        if any(not set(unit.source_ids) <= sources for unit in self.units):
            raise ValueError("知识来源引用不存在")
        return self

    @property
    def version(self) -> str:
        data = json.dumps(
            self.model_dump(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return sha256(data.encode()).hexdigest()

    def render(self, unit: KnowledgeUnit) -> str:
        sources = {source.id: source for source in self.sources}
        links = "\n".join(
            f"- [{sources[key].title}]({sources[key].url})" for key in unit.source_ids
        )
        return (
            f"# {unit.title}\n\nknowledge_id: {unit.id}\n"
            f"content_sha256: {unit.content_hash}\n"
            f"review_status: {unit.review_status}\n"
            f"tags: {', '.join(unit.tags)}\n\n"
            "用途：学术方法参考，不能作为目标论文的原文证据。\n\n"
            f"{unit.content}\n\n## 一手参考\n\n{links}\n"
        )


@lru_cache(maxsize=1)
def load_catalog() -> KnowledgeCatalog:
    raw = files("openthesis").joinpath("knowledge_data/catalog.json").read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError("知识资源超过大小上限")
    return KnowledgeCatalog.model_validate_json(raw)


def search_local_guidance(
    catalog: KnowledgeCatalog, query: str, limit: int = 3
) -> list[KnowledgeUnit]:
    if not 1 <= len(query.strip()) <= 250 or not 1 <= limit <= 5:
        raise ResearchError("指导检索词应为 1–250 个字符，返回数量 1–5")
    terms = set(query_tokens(query))
    documents = [
        Counter(query_tokens(unit.content))
        + Counter(query_tokens((unit.title + " ") * 4 + (" ".join(unit.keywords) + " ") * 3))
        for unit in catalog.units
    ]
    average = sum(sum(document.values()) for document in documents) / len(documents)
    scores = []
    for index, document in enumerate(documents):
        matched = terms & document.keys()
        if len(matched) < min(2, len(terms)) or not terms or len(matched) / len(terms) < 0.25:
            continue
        score = 0.0
        for term in matched:
            frequency = sum(term in item for item in documents)
            idf = math.log(1 + (len(documents) - frequency + 0.5) / (frequency + 0.5))
            tf = document[term]
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * sum(document.values()) / average))
        if score > 0:
            scores.append((score, index))
    scores.sort(key=lambda item: (-item[0], item[1]))
    return [catalog.units[index] for _, index in scores[:limit]]


class GuidanceService:
    def __init__(self, catalog: KnowledgeCatalog | None = None, dify: DifyClient | None = None):
        self.catalog = catalog or load_catalog()
        self.dify = dify

    def session(self, *, allow_remote: bool = False, previous_calls: int = 0) -> "GuidanceSession":
        return GuidanceSession(self, allow_remote, previous_calls)

    def map_hits(self, hits: list[dict[str, Any]]) -> tuple[list[KnowledgeUnit], int]:
        found: dict[str, KnowledgeUnit] = {}
        rejected = 0
        for hit in hits:
            segment = hit.get("segment")
            if not isinstance(segment, dict):
                rejected += 1
                continue
            text = segment.get("content")
            if not isinstance(text, str) or not 40 <= len(text) <= 60000:
                rejected += 1
                continue
            document = segment.get("document")
            metadata = document.get("doc_metadata") if isinstance(document, dict) else None
            metadata = metadata if isinstance(metadata, dict) else {}
            candidates = self.catalog.units
            identifier, digest = metadata.get("knowledge_id"), metadata.get("content_sha256")
            if identifier is not None:
                candidates = [unit for unit in candidates if unit.id == identifier]
            if digest is not None:
                candidates = [unit for unit in candidates if unit.content_hash == digest]
            needle = normalized(text)
            if len(needle) < 40:
                rejected += 1
                continue
            matches = []
            for unit in candidates:
                body = normalized(unit.content)
                variants = [self.catalog.render(unit)]
                if unit.id == self.catalog.units[0].id:
                    variants.append(BUNDLE_PREAMBLE + variants[0])
                for variant in variants:
                    rendered = normalized(variant)
                    start, body_start = rendered.find(needle), rendered.find(body)
                    overlap = min(start + len(needle), body_start + len(body)) - max(
                        start, body_start
                    )
                    if start >= 0 and overlap >= 40:
                        matches.append(unit)
                        break
            if len(matches) == 1:
                found[matches[0].id] = matches[0]
            else:
                rejected += 1
        return list(found.values())[:3], rejected

    def views(self, units: list[KnowledgeUnit]) -> list[dict[str, Any]]:
        sources = {source.id: source for source in self.catalog.sources}
        return [
            {
                "knowledge_id": "guidance:" + unit.id,
                "kind": "method_guidance_not_paper_evidence",
                "title": unit.title,
                "content": unit.content,
                "content_sha256": unit.content_hash,
                "review_status": unit.review_status,
                "sources": [{"id": key, "url": sources[key].url} for key in unit.source_ids],
            }
            for unit in units
        ]


class GuidanceSession:
    """Per-task limits and circuit state; never shared between research tasks."""

    def __init__(self, service: GuidanceService, allow_remote: bool, previous_calls: int = 0):
        self.service = service
        # A resumed task may have sent an interrupted request: remaining remote time is unknown.
        self.allow_remote = allow_remote and previous_calls == 0
        self.calls = previous_calls
        self.remote_seconds = 0.0
        self.remote_failed = False
        self.lock = asyncio.Lock()
        self.cache: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}

    async def search(self, query: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        async with self.lock:
            return await self._search(query)

    async def _search(self, query: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        if not 1 <= len(query.strip()) <= 250:
            raise ResearchError("指导检索词应为 1–250 个字符")
        if self.calls >= 3:
            raise ResearchError("本任务指导检索最多 3 次，请优先阅读论文原文")
        self.calls += 1
        key = query.strip().casefold()
        if key in self.cache:
            results, metrics = self.cache[key]
            return results, {**metrics, "cached": True, "call": self.calls}
        started = time.monotonic()
        metrics: dict[str, Any] = {
            "backend": "local",
            "cached": False,
            "mapping_rejected": 0,
            "catalog_version": self.service.catalog.version,
            "call": self.calls,
        }
        units: list[KnowledgeUnit] = []
        if (
            self.allow_remote
            and self.service.dify
            and not self.remote_failed
            and self.remote_seconds < 10
        ):
            remote_started = time.monotonic()
            try:
                async with asyncio.timeout(min(5.0, 10.0 - self.remote_seconds)):
                    hits = await self.service.dify.retrieve(query.strip())
                units, metrics["mapping_rejected"] = self.service.map_hits(hits)
                if units:
                    metrics["backend"] = "dify"
                else:
                    metrics["fallback"] = "no_verified_mapping"
            except (ResearchError, TimeoutError) as exc:
                self.remote_failed = True
                metrics["fallback"] = "remote_failed"
                logger.warning("guidance_remote_failed type=%s", type(exc).__name__)
            finally:
                self.remote_seconds += time.monotonic() - remote_started
        if not units:
            units = search_local_guidance(self.service.catalog, query)
        results = self.service.views(units)
        metrics.update(hits=len(results), elapsed_ms=round((time.monotonic() - started) * 1000))
        self.cache[key] = results, metrics
        return results, metrics
