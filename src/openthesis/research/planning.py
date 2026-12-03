"""Durable question coverage records; exposure and candidate answers are not truth labels."""

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from openthesis.domain import Report, ResearchRequest, Text


class QuestionAnswerDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subquestion_id: Text
    claim_indexes: list[int] = Field(default_factory=list, max_length=30)
    gaps: list[str] = Field(default_factory=list, max_length=8)


class Subquestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Text
    question: Text
    status: Literal["not_started", "evidence_provided", "answer_candidate", "unresolved"] = (
        "not_started"
    )
    provided_evidence_ids: list[str] = Field(default_factory=list)
    cited_evidence_ids: list[str] = Field(default_factory=list)
    claim_indexes: list[int] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)


class ResearchPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    subquestions: list[Subquestion] = Field(min_length=1, max_length=6)
    read_windows: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)
    semantic_completion_verified: Literal[False] = False


def make_plan(request: ResearchRequest, saved: dict[str, Any] | None = None) -> dict[str, Any]:
    if saved:
        return ResearchPlan.model_validate(saved).model_dump(mode="json")
    questions = request.subquestions or [request.topic]
    return ResearchPlan(
        subquestions=[
            Subquestion(id=f"q{index + 1}", question=question)
            for index, question in enumerate(questions)
        ]
    ).model_dump(mode="json")


def replace_questions(request: ResearchRequest, questions: list[str]) -> dict[str, Any]:
    parsed = ResearchRequest.model_validate({**request.model_dump(), "subquestions": questions})
    if not parsed.subquestions:
        raise ValueError("A research plan requires subquestions")
    return make_plan(parsed)


def update_progress(
    plan: dict[str, Any],
    subquestion_id: str,
    evidence_ids: list[str],
    gaps: list[str],
    windows: list[dict[str, Any]],
) -> None:
    question = next((item for item in plan["subquestions"] if item["id"] == subquestion_id), None)
    if question is None:
        raise ValueError("Unknown research subquestion")
    exposed = {item["evidence_id"] for item in windows}
    if not set(evidence_ids) <= exposed:
        raise ValueError("Research progress references unprovided evidence")
    question["provided_evidence_ids"] = sorted(
        set(question["provided_evidence_ids"]) | set(evidence_ids)
    )
    question["gaps"] = list(dict.fromkeys(gaps))[:8]
    question["status"] = "evidence_provided" if question["provided_evidence_ids"] else "not_started"
    plan["read_windows"] = windows[-1000:]


def complete_plan(
    plan: dict[str, Any],
    report: Report,
    answers: list[QuestionAnswerDraft],
    windows: list[dict[str, Any]],
) -> dict[str, Any]:
    result = json.loads(json.dumps(plan))
    known = {item["id"]: item for item in result["subquestions"]}
    seen: set[str] = set()
    exposed = {item["evidence_id"] for item in windows}
    for answer in answers:
        if answer.subquestion_id not in known or answer.subquestion_id in seen:
            raise ValueError("Unknown or duplicate research answer")
        seen.add(answer.subquestion_id)
        if any(index < 0 or index >= len(report.claims) for index in answer.claim_indexes):
            raise ValueError("Research answer claim index is invalid")
        citations = {
            key for index in answer.claim_indexes for key in report.claims[index].evidence_ids
        }
        if not citations <= exposed:
            raise ValueError("Research answer cites unprovided evidence")
        item = known[answer.subquestion_id]
        item["claim_indexes"] = list(dict.fromkeys(answer.claim_indexes))
        item["cited_evidence_ids"] = sorted(citations)
        item["provided_evidence_ids"] = sorted(set(item["provided_evidence_ids"]) | citations)
        item["gaps"] = answer.gaps
        item["status"] = "answer_candidate" if answer.claim_indexes else "unresolved"
    for item in known.values():
        if item["id"] not in seen:
            item["status"] = "unresolved"
            if not item["gaps"]:
                item["gaps"] = [report.abstention_reason or "尚未形成与该子问题明确绑定的结论"]
    result["read_windows"] = windows[-1000:]
    return ResearchPlan.model_validate(result).model_dump(mode="json")
