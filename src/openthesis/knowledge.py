"""Knowledge retrieval is an adapter; the application owns provenance and orchestration."""

import asyncio
import time
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from openthesis.domain import Evidence, ResearchError
from openthesis.retrieval import fuse_evidence, rank_local_evidence
from openthesis.storage import Repository


class DifyClient:
    def __init__(self, http: httpx.AsyncClient, base_url: str, dataset: str, api_key: str):
        parts = urlsplit(base_url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.netloc
            or parts.query
            or parts.fragment
        ):
            raise ValueError("Invalid Dify Service API base URL")
        if parts.username or parts.password:
            raise ValueError("Dify credentials must be passed in headers")
        self.http = http
        self.base = f"{base_url.rstrip('/')}/datasets/{quote(dataset, safe='')}"
        self.headers = {"Authorization": f"Bearer {api_key}"}

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self.http.request(
                method,
                self.base + path,
                headers=self.headers,
                timeout=30,
                follow_redirects=False,
                **kwargs,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("expected an object")
            return payload
        except (httpx.HTTPError, ValueError) as exc:
            raise ResearchError("Dify 请求失败；请检查连接、知识库权限与服务端日志") from exc

    async def create_document(self, name: str, text: str) -> tuple[str, str]:
        try:
            payload = await self._request(
                "POST",
                "/document/create-by-text",
                json={
                    "name": name,
                    "text": text,
                    "indexing_technique": "high_quality",
                    "process_rule": {"mode": "automatic"},
                },
            )
            document_id, batch = payload["document"]["id"], payload["batch"]
            if not isinstance(document_id, str) or not isinstance(batch, str):
                raise ValueError("invalid document or batch")
            return document_id, batch
        except (ResearchError, KeyError, TypeError, ValueError) as exc:
            raise ResearchError("Dify 入库结果不确定；不会自动重复创建，请对账后处理") from exc

    async def index_status(self, document_id: str, batch: str) -> str:
        payload = await self._request("GET", f"/documents/{quote(batch, safe='')}/indexing-status")
        items = payload.get("data")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id") == document_id:
                    status = item.get("indexing_status")
                    if isinstance(status, str):
                        return status
        raise ResearchError("Dify 索引状态响应缺少目标文档")

    async def retrieve(
        self, query: str, *, retrieval_model: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        if not 1 <= len(query.strip()) <= 250:
            raise ResearchError("知识库查询应为 1–250 个字符")
        body: dict[str, Any] = {"query": query.strip()}
        if retrieval_model is not None:
            body["retrieval_model"] = retrieval_model
        payload = await self._request("POST", "/retrieve", json=body)
        records = payload.get("records")
        if not isinstance(records, list):
            raise ResearchError("Dify 检索返回格式无效")
        return [item for item in records[:20] if isinstance(item, dict)]


def normalized(text: str) -> str:
    return "".join(text.split())


def map_hits(
    hits: list[dict[str, Any]], documents: dict[str, str], evidence: list[Evidence]
) -> list[Evidence]:
    """Only accept provider text which occurs in the saved paper version, preserving page IDs."""
    found: dict[str, Evidence] = {}
    for hit in hits:
        segment = hit.get("segment")
        if not isinstance(segment, dict):
            continue
        paper_id = documents.get(segment.get("document_id"))
        content = segment.get("content")
        if not paper_id or not isinstance(content, str) or not 15 <= len(content) <= 60_000:
            continue
        pages = sorted((e for e in evidence if e.paper_id == paper_id), key=lambda e: e.page)
        pieces = [normalized(e.text) for e in pages]
        needle = normalized(content)
        offset = "".join(pieces).find(needle)
        if offset < 0 or "".join(pieces).find(needle, offset + 1) >= 0:
            continue
        start = 0
        for page, piece in zip(pages, pieces, strict=True):
            end = start + len(piece)
            if start < offset + len(needle) and end > offset:
                found[page.id] = page
            start = end
    return list(found.values())[:8]


def search_local(query: str, evidence: list[Evidence]) -> list[Evidence]:
    """BM25 lexical baseline with Chinese bigrams; not semantic entailment."""
    return rank_local_evidence(query, evidence)


class KnowledgeService:
    def __init__(self, dify: DifyClient | None = None, index_timeout: float = 90):
        self.dify = dify
        self.index_timeout = index_timeout

    async def ingest(self, repo: Repository, task_id: str, owner: str, paper_id: str) -> None:
        if self.dify is None:
            return
        paper = next(p for p in await repo.papers(task_id) if p["id"] == paper_id)
        status = paper["indexing_status"]
        if status == "completed":
            return
        if status in {"creating", "uncertain"} or (
            status in {"error", "paused"} and not paper["dify_document_id"]
        ):
            raise ResearchError(f"Dify 入库需处理：{status}；原文证据已在本地保存")
        if not paper["dify_document_id"]:
            await repo.index_state(task_id, owner, paper_id, "creating")
            pages = sorted(
                (e for e in await repo.evidence(task_id) if e.paper_id == paper_id),
                key=lambda e: e.page,
            )
            try:
                document, batch = await self.dify.create_document(
                    f"{task_id}-{paper_id}", "\n\n".join(e.text for e in pages)
                )
            except ResearchError:
                await repo.index_state(task_id, owner, paper_id, "uncertain")
                raise
            await repo.index_state(task_id, owner, paper_id, "indexing", document, batch)
        else:
            document, batch = paper["dify_document_id"], paper["dify_batch"]
        deadline = time.monotonic() + self.index_timeout
        while time.monotonic() < deadline:
            status = await self.dify.index_status(document, batch)
            await repo.index_state(task_id, owner, paper_id, status)
            if status == "completed":
                return
            if status in {"error", "paused"}:
                raise ResearchError(f"Dify 索引状态：{status}")
            await asyncio.sleep(1)
        raise ResearchError("Dify 索引超时；原文已保存，下次可继续查询状态")

    async def retrieve(
        self, repo: Repository, task_id: str, query: str, owner: str | None = None
    ) -> list[Evidence]:
        evidence = await repo.evidence(task_id)
        if self.dify is None:
            return search_local(query, evidence)
        documents = {
            p["dify_document_id"]: p["id"]
            for p in await repo.papers(task_id)
            if p["dify_document_id"] and p["indexing_status"] == "completed"
        }
        mapped = map_hits(await self.dify.retrieve(query), documents, evidence)
        local = search_local(query, evidence)
        if local and owner:
            await repo.event(
                task_id, owner, "knowledge_warning", "融合远端命中与本地原文检索，保留可核对来源"
            )
        return fuse_evidence(mapped, local)
