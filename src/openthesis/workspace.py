"""Claim-bound reading products. Mechanical validation never certifies semantic truth."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openthesis.domain import Claim, Evidence, Report, Text, finalize_report

MissingStatus = Literal[
    "present", "not_extracted", "not_reported", "unavailable", "conflicting", "not_applicable"
]
ConditionField = Literal[
    "task",
    "dataset",
    "dataset_version",
    "split",
    "metric",
    "metric_direction",
    "unit",
    "evaluation_protocol",
    "training_data",
    "model_settings",
    "hardware",
    "batch_size",
    "precision",
    "context_length",
    "budget",
    "timing",
    "result",
    "baseline",
    "table_figure",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FactDraft(StrictModel):
    status: MissingStatus = "not_extracted"
    claim_indexes: list[int] = Field(default_factory=list, max_length=30)
    reason: str = Field(default="本次未提取该字段", max_length=2000)

    @model_validator(mode="after")
    def fact_contract(self) -> "FactDraft":
        if self.status == "present" and not self.claim_indexes:
            raise ValueError("Present facts require report claim indexes")
        if self.status != "present" and not self.reason.strip():
            raise ValueError("Missing or conflicting facts require a reason and checked scope")
        return self


class ReadcardDraft(StrictModel):
    paper_id: Text
    contribution: FactDraft = Field(default_factory=FactDraft)
    problem: FactDraft = Field(default_factory=FactDraft)
    method: FactDraft = Field(default_factory=FactDraft)
    results: FactDraft = Field(default_factory=FactDraft)
    limitations: FactDraft = Field(default_factory=FactDraft)


class ExperimentDraft(StrictModel):
    id: Text
    paper_id: Text
    task: FactDraft = Field(default_factory=FactDraft)
    dataset: FactDraft = Field(default_factory=FactDraft)
    dataset_version: FactDraft = Field(default_factory=FactDraft)
    split: FactDraft = Field(default_factory=FactDraft)
    metric: FactDraft = Field(default_factory=FactDraft)
    metric_direction: FactDraft = Field(default_factory=FactDraft)
    unit: FactDraft = Field(default_factory=FactDraft)
    evaluation_protocol: FactDraft = Field(default_factory=FactDraft)
    training_data: FactDraft = Field(default_factory=FactDraft)
    model_settings: FactDraft = Field(default_factory=FactDraft)
    hardware: FactDraft = Field(default_factory=FactDraft)
    batch_size: FactDraft = Field(default_factory=FactDraft)
    precision: FactDraft = Field(default_factory=FactDraft)
    context_length: FactDraft = Field(default_factory=FactDraft)
    budget: FactDraft = Field(default_factory=FactDraft)
    timing: FactDraft = Field(default_factory=FactDraft)
    result: FactDraft = Field(default_factory=FactDraft)
    baseline: FactDraft = Field(default_factory=FactDraft)
    table_figure: FactDraft = Field(default_factory=FactDraft)


class ConditionCheckDraft(StrictModel):
    field: ConditionField
    status: Literal["matched", "different", "unknown", "conflicting"]
    claim_indexes: list[int] = Field(default_factory=list, max_length=30)
    reason: Text


class ComparisonDraft(StrictModel):
    id: Text
    question: Text
    experiment_ids: list[Text] = Field(min_length=2, max_length=12)
    required_conditions: list[ConditionField] = Field(min_length=1, max_length=19)
    condition_checks: list[ConditionCheckDraft] = Field(default_factory=list, max_length=19)
    judgement: Literal[
        "comparable", "conditional", "not_directly_comparable", "insufficient_information"
    ]
    reason: Text
    claim_indexes: list[int] = Field(default_factory=list, max_length=30)
    ranking_claim_indexes: list[int] = Field(default_factory=list, max_length=30)


class ReadingDraft(StrictModel):
    readcards: list[ReadcardDraft] = Field(default_factory=list, max_length=8)
    experiments: list[ExperimentDraft] = Field(default_factory=list, max_length=40)
    comparisons: list[ComparisonDraft] = Field(default_factory=list, max_length=12)


class Fact(StrictModel):
    status: MissingStatus
    claim_ids: list[str]
    reason: str


class PublishedClaim(Claim):
    id: str
    claim_index: int
    review_status: Literal["unreviewed", "approved", "corrected", "rejected", "uncertain"] = (
        "unreviewed"
    )
    review_required: bool = False


class PublishedReadcard(StrictModel):
    id: str
    paper_id: str
    title: str
    contribution: Fact
    problem: Fact
    method: Fact
    results: Fact
    limitations: Fact
    claim_ids: list[str]
    review_status: str = "unreviewed"
    review_required: bool = False


class PublishedExperiment(StrictModel):
    id: str
    paper_id: str
    fields: dict[str, Fact]
    claim_ids: list[str]
    review_status: str = "unreviewed"
    review_required: bool = False


class PublishedCondition(StrictModel):
    field: ConditionField
    status: Literal["matched", "different", "unknown", "conflicting"]
    claim_ids: list[str]
    reason: str


class PublishedComparison(StrictModel):
    id: str
    question: str
    experiment_ids: list[str]
    required_conditions: list[ConditionField]
    condition_checks: list[PublishedCondition]
    judgement: str
    reason: str
    claim_ids: list[str]
    ranking_claim_ids: list[str]
    reviewer_kind: Literal["model"] = "model"
    review_status: str = "unreviewed"
    review_required: bool = False


class WorkspacePayload(StrictModel):
    schema_version: Literal[1] = 1
    report: Report
    evidence: list[Evidence]
    claims: list[PublishedClaim]
    readcards: list[PublishedReadcard]
    experiments: list[PublishedExperiment]
    comparisons: list[PublishedComparison]
    reviews: list[dict[str, Any]] = Field(default_factory=list)
    state: dict[str, Any]
    plan: dict[str, Any] = Field(default_factory=dict)
    semantic_review: dict[str, Any] = Field(default_factory=lambda: {"status": "not_requested"})


CARD_FIELDS = ("contribution", "problem", "method", "results", "limitations")
EXPERIMENT_FIELDS = tuple(k for k in ExperimentDraft.model_fields if k not in {"id", "paper_id"})


def build_workspace(
    report: Report,
    evidence: list[Evidence],
    reading: ReadingDraft | None = None,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Freeze checked provenance and map draft indexes to stable, task-local claim IDs."""
    report, _ = finalize_report(report, evidence)
    known = {page.id: page for page in evidence}
    if len(known) != len(evidence):
        raise ValueError("Duplicate evidence IDs")
    # Round-trip catches caller-mutated draft models as well as normal model output.
    reading = ReadingDraft.model_validate(reading.model_dump()) if reading else ReadingDraft()
    ids = [f"c{index + 1:04d}" for index in range(len(report.claims))]
    papers: dict[str, str] = {page.paper_id: page.title for page in evidence}

    def references(indexes: list[int], paper_id: str | None = None) -> list[str]:
        result = []
        for index in indexes:
            if isinstance(index, bool) or not 0 <= index < len(ids):
                raise ValueError("Unknown report claim index")
            if paper_id and any(
                known[key].paper_id != paper_id for key in report.claims[index].evidence_ids
            ):
                raise ValueError("Reading fact cites a different paper")
            if ids[index] not in result:
                result.append(ids[index])
        return result

    def fact(value: FactDraft, paper_id: str) -> dict[str, Any]:
        return {
            "status": value.status,
            "claim_ids": references(value.claim_indexes, paper_id),
            "reason": value.reason,
        }

    cards = []
    drafts = {card.paper_id: card for card in reading.readcards}
    if len(drafts) != len(reading.readcards) or set(drafts) - papers.keys():
        raise ValueError("Unknown or duplicate reading-card paper")
    for paper_id, title in papers.items():
        draft = drafts.get(paper_id, ReadcardDraft(paper_id=paper_id))
        values = {key: fact(getattr(draft, key), paper_id) for key in CARD_FIELDS}
        # Legacy cards organize only claims already known, without relabeling them as contributions.
        claim_ids = references(
            [
                i
                for i, claim in enumerate(report.claims)
                if any(known[key].paper_id == paper_id for key in claim.evidence_ids)
            ]
        )
        cards.append(
            {
                "id": f"card:{paper_id}",
                "paper_id": paper_id,
                "title": title,
                **values,
                "claim_ids": claim_ids,
            }
        )
    experiments: dict[str, dict[str, Any]] = {}
    for draft in reading.experiments:
        if draft.id in experiments or draft.paper_id not in papers:
            raise ValueError("Unknown experiment paper or duplicate experiment ID")
        fields = {key: fact(getattr(draft, key), draft.paper_id) for key in EXPERIMENT_FIELDS}
        experiments[draft.id] = {
            "id": draft.id,
            "paper_id": draft.paper_id,
            "fields": fields,
            "claim_ids": sorted({cid for field in fields.values() for cid in field["claim_ids"]}),
        }
    comparisons = []
    seen_comparisons: set[str] = set()
    for draft in reading.comparisons:
        if draft.id in seen_comparisons or len(set(draft.experiment_ids)) < 2:
            raise ValueError("Duplicate comparison ID or experiment participants")
        seen_comparisons.add(draft.id)
        if any(key not in experiments for key in draft.experiment_ids):
            raise ValueError("Unknown comparison experiment")
        checks = {check.field: check for check in draft.condition_checks}
        if len(checks) != len(draft.condition_checks):
            raise ValueError("Duplicate condition assessment")
        missing = False
        different = False
        for key in draft.required_conditions:
            fields = [experiments[eid]["fields"][key] for eid in draft.experiment_ids]
            check = checks.get(key)
            if any(field["status"] != "present" for field in fields) or not check:
                missing = True
            if check:
                referenced = set(references(check.claim_indexes))
                if check.status == "matched" and any(
                    not set(field["claim_ids"]).intersection(referenced) for field in fields
                ):
                    raise ValueError("Matched conditions require evidence from each experiment")
                missing |= check.status in {"unknown", "conflicting"}
                different |= check.status == "different"
        if missing and draft.judgement != "insufficient_information":
            raise ValueError("Missing or conflicting conditions require insufficient_information")
        if (
            different
            and not missing
            and draft.judgement not in {"not_directly_comparable", "conditional"}
        ):
            raise ValueError("Different conditions cannot support unconditional comparison")
        if draft.ranking_claim_indexes and draft.judgement != "comparable":
            raise ValueError("Unconditional ranking requires comparable experiments")
        all_ids = set(references(draft.claim_indexes))
        for eid in draft.experiment_ids:
            all_ids.update(experiments[eid]["claim_ids"])
        for check in draft.condition_checks:
            all_ids.update(references(check.claim_indexes))
        comparisons.append(
            {
                "id": draft.id,
                "question": draft.question,
                "experiment_ids": draft.experiment_ids,
                "required_conditions": draft.required_conditions,
                "condition_checks": [
                    {
                        "field": c.field,
                        "status": c.status,
                        "claim_ids": references(c.claim_indexes),
                        "reason": c.reason,
                    }
                    for c in draft.condition_checks
                ],
                "judgement": draft.judgement,
                "reason": draft.reason,
                "claim_ids": sorted(all_ids),
                "ranking_claim_ids": references(draft.ranking_claim_indexes),
            }
        )
    return WorkspacePayload(
        report=report,
        evidence=evidence,
        claims=[
            PublishedClaim(**claim.model_dump(), id=ids[i], claim_index=i)
            for i, claim in enumerate(report.claims)
        ],
        readcards=cards,
        experiments=list(experiments.values()),
        comparisons=comparisons,
        state={
            "publication": "published",
            "source_check": "passed",
            "semantic_validation": "unreviewed",
            "human_review": "unreviewed",
            "coverage": report.coverage,
            "open_questions": report.open_questions,
            "decision": report.decision,
        },
        plan=plan or {},
    ).model_dump(mode="json")
