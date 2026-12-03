"""Bounded model views over durable evidence; no full-paper conversation history.

The UTF-8 JSON byte count is a deliberately conservative token upper bound for the
byte-pair text models used by this app, not an exact provider token measurement.
Instructions, tool schemas and output schema are included; protocol framing has a
separate reserve. Actual model usage is recorded independently.
"""

import json
import logging
from itertools import zip_longest
from typing import Any

from openthesis.config import Settings
from openthesis.domain import ResearchError, ResearchRequest
from openthesis.research.documents import input_paper_ids
from openthesis.storage import Repository

logger = logging.getLogger(__name__)


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def byte_size(value: Any) -> int:
    return len(json_text(value).encode("utf-8"))


def clip_text(value: str, max_bytes: int) -> str:
    return value.encode("utf-8")[: max(0, max_bytes)].decode("utf-8", errors="ignore")


def bounded_list(items: list[dict[str, Any]], budget: int, *, key: str = "results") -> str:
    result: dict[str, Any] = {key: [], "omitted": 0}
    for item in items:
        candidate = {**result, key: [*result[key], item], "omitted": len(items)}
        if byte_size(candidate) > budget - 128:
            break
        result[key].append(item)
    result["omitted"] = len(items) - len(result[key])
    if result["omitted"]:
        result["notice"] = "Narrow the search or use the saved paper/evidence directory."
    return json_text(result)


def evidence_excerpt(item: Any, start: int, length: int, budget: int) -> str:
    result = {
        "evidence_id": item.id,
        "paper_id": item.paper_id,
        "source_kind": item.source_kind,
        "page": item.page if item.source_kind == "pdf" else None,
        "source_url": item.source_url,
        "start": start,
        "text": "",
        "next_start": start,
        "has_more": True,
        "content_hash": item.content_hash,
        "citation": {"evidence_id": item.id, "start": start, "end": start},
    }
    candidate = item.text[start : start + length]
    low, high = 0, len(candidate)
    while low < high:
        middle = (low + high + 1) // 2
        result.update(
            text=candidate[:middle],
            next_start=start + middle,
            has_more=start + middle < len(item.text),
            citation={"evidence_id": item.id, "start": start, "end": start + middle},
        )
        if byte_size(result) <= budget:
            low = middle
        else:
            high = middle - 1
    text = candidate[:low]
    result.update(
        text=text,
        next_start=start + low,
        has_more=start + low < len(item.text),
        citation={"evidence_id": item.id, "start": start, "end": start + low},
    )
    if byte_size(result) > budget or (not text and start < len(item.text)):
        raise ResearchError("证据元数据超过工具上下文预算")
    return json_text(result)


def directory_view(refs: list[dict[str, Any]], offset: int, budget: int, **metadata: Any) -> str:
    result: dict[str, Any] = {**metadata, "evidence": [], "next_offset": None}
    for ref in refs[:12]:
        candidate = {**result, "evidence": [*result["evidence"], ref], "next_offset": offset + 12}
        if byte_size(candidate) > budget:
            break
        result["evidence"].append(ref)
    count = len(result["evidence"])
    if refs and not count:
        raise ResearchError("证据目录元数据超过工具预算")
    result["next_offset"] = offset + count if len(refs) > count else None
    return json_text(result)


async def workspace(
    repo: Repository,
    task_id: str,
    request: ResearchRequest,
    budget: int,
    *,
    report_phase: str = "research",
    report_context: list[dict[str, Any]] | None = None,
    research_model_limit: int | None = None,
    include_memories: bool = True,
    conversation_context: dict[str, Any] | None = None,
    report_context_budget: int = 6000,
) -> str:
    task = await repo.get_task(task_id)
    usage = task["usage"] if task else {}
    remaining_models = max(0, request.max_turns - usage.get("model_requests", 0))
    remaining_tools = max(0, request.max_tool_calls - usage.get("tool_calls", 0))
    result: dict[str, Any] = {
        "research_question": request.topic,
        "max_papers": request.max_papers,
        "tool_budget": request.max_tool_calls,
        "remaining_model_requests": remaining_models,
        "remaining_tool_calls": remaining_tools,
        "finalize_now": report_phase != "research" or remaining_models <= 1 or remaining_tools == 0,
        "report_phase": report_phase,
        "research_model_requests_remaining": max(
            0, (research_model_limit or request.max_turns) - usage.get("model_requests", 0)
        ),
        "user_input_paper_ids": sorted(input_paper_ids(request)),
        "confirmed_preferences": [],
        "saved_papers": [],
        "evidence_directory": [],
        "notice": (
            "Full text is in storage. list_evidence pages through saved IDs; "
            "read_evidence reads bounded excerpts. Old exchanges may be omitted; "
            "never infer unseen results."
        ),
    }
    if request.structured_reading or request.subquestions:
        plan = usage.get("research_plan", {})
        result["research_plan"] = {
            "semantic_completion_verified": False,
            "subquestions": [
                {
                    "id": item["id"],
                    "question": clip_text(item["question"], 500),
                    "status": item["status"],
                    "gaps": [clip_text(gap, 200) for gap in item["gaps"][:3]],
                    "provided_evidence_ids": item["provided_evidence_ids"][:6],
                }
                for item in plan.get("subquestions", [])[:6]
            ],
            "provided_window_count": len(plan.get("read_windows", [])),
        }
    if conversation_context is not None:
        result.pop("research_question")
        result["conversation_context"] = conversation_context
    if byte_size(result) > budget:
        raise ResearchError("研究问题超过工作上下文预算；请缩短问题")
    if report_context:
        available = min(report_context_budget, budget - byte_size(result) - 512)
        if available < 512:
            raise ResearchError("报告修复上下文预算不足；请缩短研究问题")
        result["report_context"] = json.loads(bounded_list(report_context, available, key="items"))
    from openthesis.longterm import recall_memories

    preferences = await recall_memories(repo, query=request.topic) if include_memories else []
    for raw in preferences[:12]:
        preference = {"key": raw["key"], "content": raw["content"]}
        if byte_size(result) + byte_size(preference) > budget - 3000:
            break
        result["confirmed_preferences"].append(preference)
    saved_papers = (await repo.papers(task_id))[:32]
    for raw in saved_papers:
        paper = {
            "id": raw["id"],
            "title": clip_text(raw["title"], 240),
            "source_type": raw.get("source_type", "arxiv"),
        }
        if byte_size(result) + byte_size(paper) > budget - 1000:
            break
        result["saved_papers"].append(paper)
    if saved_papers:
        samples = [
            await repo.evidence_catalog(task_id, paper_id=paper["id"], limit=3)
            for paper in saved_papers[:8]
        ]
        refs = [item for group in zip_longest(*samples) for item in group if item is not None]
    else:
        refs = await repo.evidence_catalog(task_id, limit=24)
    result["evidence_directory_notice"] = (
        "Sampled page metadata only, not a complete source inventory. "
        "Use list_evidence with paper_id and pagination; omitted pages are not missing material."
    )
    for ref in refs:
        if byte_size(result) + byte_size(ref) + 64 > budget:
            break
        result["evidence_directory"].append(ref)
    return json_text(result)


def select_context(
    items: list[dict[str, Any]],
    root: str,
    instructions: str | None,
    tools: list[dict[str, Any]],
    output_schema: dict[str, Any],
    budget: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    pinned = {"role": "user", "content": root}
    envelope = {"instructions": instructions, "tools": tools, "output_schema": output_schema}

    def size(selected: list[dict[str, Any]]) -> int:
        return byte_size({**envelope, "input": [pinned, *selected]})

    if size([]) > budget:
        raise ResearchError("固定指令、工作状态或工具 schema 超过上下文预算；已阻止模型调用")

    # Treat complete call/output exchanges atomically. Reasoning dependencies attached to
    # a call are kept with it; orphan calls/outputs and item references are never forwarded.
    groups: list[set[int]] = []
    pending: set[int] = set()
    calls: set[str] = set()
    outputs: set[str] = set()
    for index, item in enumerate(items[1:], start=1):
        kind = item.get("type", "message")
        if kind == "reasoning":
            pending.add(index)
        elif kind == "function_call":
            pending.add(index)
            calls.add(item["call_id"])
        elif kind == "function_call_output":
            call_id = item.get("call_id", "")
            if call_id in calls:
                pending.add(index)
                outputs.add(call_id)
                if outputs == calls:
                    groups.append(pending)
                    pending, calls, outputs = set(), set(), set()
        elif kind == "message" and item.get("role") == "assistant":
            # Commentary can sit between reasoning and calls in the same response.
            pending.add(index)
    if pending and not calls:
        groups.append(pending)

    chosen: set[int] = set()
    dropped = 0
    for group in sorted(groups, key=max, reverse=True):
        candidate = chosen | group
        selected = [items[i] for i in sorted(candidate)]
        if size(selected) <= budget:
            chosen = candidate
        else:
            dropped += len(group)
            if not chosen:
                raise ResearchError("最新工具交换超过上下文预算；已阻止超量模型调用")
    selected = [items[i] for i in sorted(chosen)]
    return [pinned, *selected], {
        "input_bytes": size(selected),
        "max_input_bytes": budget,
        "retained_items": len(selected),
        "dropped_items": dropped,
    }


class ContextPolicy:
    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        task_id: str,
        owner: str,
        request: ResearchRequest,
    ):
        self.settings, self.repo, self.task_id, self.owner, self.request = (
            settings,
            repo,
            task_id,
            owner,
            request,
        )
        self.peak_input_bytes = 0
        self.compactions = 0
        self.report_phase = "research"
        self.report_context: list[dict[str, Any]] = []
        self.research_model_limit: int | None = None
        self.output_type: Any = None
        self.include_memories = True
        self.last_model_input: dict[str, Any] | None = None
        self.last_manifest_id: str | None = None

    async def filter(self, data: Any) -> Any:
        from agents.agent_output import AgentOutputSchema
        from agents.run_config import ModelInputData

        from openthesis.domain import Report
        from openthesis.research.context_compiler import compile_context, record_model_input

        conversation_context = await compile_context(
            self.repo,
            self.task_id,
            self.request,
            min(
                self.settings.context_conversation_bytes,
                self.settings.context_workspace_bytes - 2000,
            ),
        )
        self.last_manifest_id = (
            conversation_context["manifest_id"] if conversation_context else None
        )

        root = await workspace(
            self.repo,
            self.task_id,
            self.request,
            self.settings.context_workspace_bytes,
            report_phase=self.report_phase,
            report_context=self.report_context,
            research_model_limit=self.research_model_limit,
            include_memories=self.include_memories and conversation_context is None,
            conversation_context=conversation_context,
            report_context_budget=self.settings.context_report_bytes,
        )
        tools = [
            {
                "name": t.name,
                "description": t.description,
                "parameters": t.params_json_schema,
                "strict": t.strict_json_schema,
            }
            for t in data.agent.tools
        ]
        selected, metrics = select_context(
            data.model_data.input,
            root,
            data.model_data.instructions,
            tools,
            AgentOutputSchema(self.output_type or Report).json_schema(),
            self.settings.context_max_input_bytes,
        )
        if conversation_context is not None:
            await record_model_input(
                self.repo,
                conversation_context["manifest_id"],
                {
                    "instructions": data.model_data.instructions,
                    "input": selected,
                    "tools": tools,
                    "output_schema": AgentOutputSchema(self.output_type or Report).json_schema(),
                },
            )
        self.peak_input_bytes = max(self.peak_input_bytes, metrics["input_bytes"])
        self.compactions += bool(metrics["dropped_items"])
        await self.repo.event(self.task_id, self.owner, "context_budget", json_text(metrics))
        if self.settings.training_capture_enabled:
            from openthesis.capture import visible_model_input

            try:
                self.last_model_input = {
                    "instructions": data.model_data.instructions or "",
                    "input": visible_model_input(selected),
                    "tools": tools,
                    "output_schema": AgentOutputSchema(self.output_type or Report).json_schema(),
                    "phase": self.report_phase,
                    "model": self.settings.report_model
                    if data.agent.name == "OpenThesis report" and self.settings.report_model
                    else self.settings.model,
                }
            except Exception as error:
                self.last_model_input = None
                logger.error("training_input_capture_failed type=%s", type(error).__name__)
        return ModelInputData(input=selected, instructions=data.model_data.instructions)
