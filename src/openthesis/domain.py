"""Stable application contracts and mechanical evidence checks."""

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Annotated[Text, Field(max_length=2000)]
    max_papers: int = Field(default=3, ge=1, le=8)
    max_tool_calls: int = Field(default=18, ge=3, le=50)
    max_turns: int = Field(default=12, ge=2, le=25)
    timeout_seconds: int = Field(default=300, ge=5, le=1800)
    paper_urls: list[Annotated[Text, Field(max_length=2000)]] = Field(
        default_factory=list, max_length=8
    )
    document_ids: list[Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]] = Field(
        default_factory=list, max_length=8
    )
    allow_cloud_knowledge: bool = False
    structured_reading: bool = False
    subquestions: list[Annotated[Text, Field(max_length=500)]] = Field(
        default_factory=list, max_length=6
    )
    source_scope: Literal["open", "frozen"] = "open"
    semantic_review: bool = False


class Paper(BaseModel):
    id: str
    title: str
    abstract: str
    url: str
    pdf_url: str
    authors: list[str] = Field(default_factory=list)
    published: str = ""
    source_type: Literal["arxiv", "pdf", "upload"] = "arxiv"


class Evidence(BaseModel):
    id: str
    paper_id: str
    title: str
    source_url: str
    source_kind: Literal["pdf", "web"] = "pdf"
    page: int = Field(ge=1)
    text: str
    content_hash: str = ""
    snapshot_sha256: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    parser_version: str = ""

    def with_hash(self) -> "Evidence":
        return self.model_copy(update={"content_hash": sha256(self.text.encode()).hexdigest()})


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: Text
    start: int = Field(ge=0, strict=True)
    end: int = Field(ge=0, strict=True)


class Claim(BaseModel):
    statement: Text
    evidence_ids: list[str] = Field(min_length=1, max_length=12)
    supporting_quotes: list[str] = Field(default_factory=list, max_length=12)
    kind: Literal["author_result", "synthesis", "hypothesis"] = "synthesis"
    limitations: str = ""
    citations: list[Citation] = Field(default_factory=list, max_length=12)


def validate_decision(decision: str, reason: str, claims: list[Any], coverage: str) -> None:
    if decision == "answer":
        if not claims or reason.strip():
            raise ValueError("An answer requires cited claims and no abstention reason")
    elif decision == "insufficient_evidence":
        if claims or not reason.strip() or coverage != "limited":
            raise ValueError("Abstention requires a reason, no factual claims and limited coverage")
    else:
        raise ValueError("Unknown report decision")


class Report(BaseModel):
    summary: Text
    coverage: Literal["sufficient", "limited"] = "limited"
    claims: list[Claim] = Field(default_factory=list, max_length=30)
    limitations: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    decision: Literal["answer", "insufficient_evidence"] = "answer"
    abstention_reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def decision_contract(self) -> "Report":
        validate_decision(self.decision, self.abstention_reason, self.claims, self.coverage)
        return self


@dataclass(frozen=True)
class CitationIssue:
    code: str
    claim_index: int | None
    citation_index: int | None = None
    evidence_id: str = ""

    def safe_metadata(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "claim_index": self.claim_index,
            "citation_index": self.citation_index,
        }

    def user_message(self) -> str:
        labels = {
            "pdf_required": "作者结果需要引用论文 PDF 原文",
            "quote_count": "引用数量与原文摘录数量不一致",
            "unknown_evidence": "引用的证据不属于当前任务",
            "incomplete_evidence": "证据缺少原文或来源",
            "quote_missing": "摘录不足12个字符或未在对应原页找到",
            "hash_mismatch": "原文哈希不一致，需重新读取证据",
            "range_invalid": "原文起止位置无效或超出原页范围",
            "range_mismatch": "引用位置与证据或原文摘录不一致",
            "not_read": "引用位置尚未读取，请选择提供的原文片段",
            "schema_invalid": "报告结构无法解析，请按成对引用格式重新生成",
            "coverage_pdf": "充分覆盖需要论文 PDF 原文支持",
            "decision_invalid": "结论与证据不足状态不一致",
            "structure_invalid": "阅读产物的事实引用或比较条件无效",
        }
        prefix = f"第{self.claim_index + 1}条主张" if self.claim_index is not None else "报告"
        if self.citation_index is not None:
            prefix += f"第{self.citation_index + 1}处引用"
        return prefix + "：" + labels.get(self.code, "引用验证失败")


def report_issues(report: Report, evidence: list[Evidence]) -> list[CitationIssue]:
    """Structured provenance issues; no semantic entailment judgement."""
    known = {item.id: item for item in evidence}
    errors: list[CitationIssue] = []
    try:
        validate_decision(report.decision, report.abstention_reason, report.claims, report.coverage)
    except ValueError:
        errors.append(CitationIssue("decision_invalid", None))
    for claim_index, claim in enumerate(report.claims):
        if claim.kind == "author_result" and not any(
            known.get(key) and known[key].source_kind == "pdf" for key in claim.evidence_ids
        ):
            errors.append(CitationIssue("pdf_required", claim_index))
        if len(claim.supporting_quotes) != len(claim.evidence_ids) or (
            claim.citations and len(claim.citations) != len(claim.evidence_ids)
        ):
            errors.append(CitationIssue("quote_count", claim_index))
        for index, evidence_id in enumerate(claim.evidence_ids):
            item = known.get(evidence_id)
            if item is None:
                errors.append(CitationIssue("unknown_evidence", claim_index, index, evidence_id))
            elif not item.text.strip() or not item.source_url.strip():
                errors.append(CitationIssue("incomplete_evidence", claim_index, index, evidence_id))
            elif index < len(claim.supporting_quotes):
                quote = " ".join(claim.supporting_quotes[index].split())
                if len(quote) < 12 or quote not in " ".join(item.text.split()):
                    errors.append(CitationIssue("quote_missing", claim_index, index, evidence_id))
                if index < len(claim.citations):
                    citation = claim.citations[index]
                    if not 0 <= citation.start < citation.end <= len(item.text):
                        errors.append(CitationIssue("range_invalid", claim_index, index))
                    elif (
                        citation.evidence_id != evidence_id
                        or " ".join(item.text[citation.start : citation.end].split()) != quote
                    ):
                        errors.append(CitationIssue("range_mismatch", claim_index, index))
            if item and item.content_hash != sha256(item.text.encode()).hexdigest():
                errors.append(CitationIssue("hash_mismatch", claim_index, index, evidence_id))
    if report.coverage == "sufficient" and not any(
        known.get(key) and known[key].source_kind == "pdf"
        for claim in report.claims
        for key in claim.evidence_ids
    ):
        errors.append(CitationIssue("coverage_pdf", None))
    return errors


def verify_report(report: Report, evidence: list[Evidence]) -> list[str]:
    """Legacy diagnostic strings retained for existing evaluation callers."""
    labels = {
        "pdf_required": "Author paper results require cited PDF evidence",
        "quote_count": "Each citation requires a matching supporting quote",
        "unknown_evidence": "Unknown evidence ID",
        "incomplete_evidence": "Incomplete evidence",
        "quote_missing": "Supporting quote not found in original evidence",
        "hash_mismatch": "Evidence content hash mismatch",
        "coverage_pdf": "Sufficient research coverage requires cited PDF evidence",
    }
    return [
        labels.get(issue.code, issue.user_message())
        + (f": {issue.evidence_id}" if issue.evidence_id else "")
        for issue in report_issues(report, evidence)
    ]


def _normalized_positions(text: str) -> tuple[str, list[int], list[int]]:
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for index, char in enumerate(text):
        if char.isspace():
            if not chars:
                continue
            if chars[-1] == " ":
                ends[-1] = index + 1
                continue
            char = " "
        chars.append(char)
        starts.append(index)
        ends.append(index + 1)
    if chars and chars[-1] == " ":
        chars.pop()
        starts.pop()
        ends.pop()
    return "".join(chars), starts, ends


def finalize_report(report: Report, evidence: list[Evidence]) -> tuple[Report, dict[str, Any]]:
    """Bind free summary to claims and locate quotes; this does not judge semantic support."""
    errors = report_issues(report, evidence)
    if errors:
        raise ReportValidationError(errors)
    if report.decision == "insufficient_evidence":
        return report.model_copy(update={"summary": "现有证据不足，暂不形成结论。"}), {
            "summary_policy": "abstention_v1",
            "summary_claim_indexes": [],
            "semantic_validation": "not_applicable",
            "citation_check": "provenance_only",
            "citation_spans": [],
        }
    selected: list[int] = []
    seen: set[str] = set()
    for index, claim in enumerate(report.claims):
        if claim.statement not in seen:
            selected.append(index)
            seen.add(claim.statement)
        if len(selected) == 3:
            break
    known = {item.id: item for item in evidence}
    positions: dict[str, tuple[str, list[int], list[int]]] = {}
    spans = []
    for index, claim in enumerate(report.claims):
        for citation_index, (key, quote) in enumerate(
            zip(claim.evidence_ids, claim.supporting_quotes, strict=True)
        ):
            item = known[key]
            if key not in positions:
                positions[key] = _normalized_positions(item.text)
            text, starts, ends = positions[key]
            needle = " ".join(quote.split())
            offset = text.find(needle)
            ambiguous = text.find(needle, offset + 1) >= 0
            start = starts[offset] if not ambiguous else None
            end = ends[offset + len(needle) - 1] if not ambiguous else None
            if claim.citations:
                start, end = (
                    claim.citations[citation_index].start,
                    claim.citations[citation_index].end,
                )
                ambiguous = False
            spans.append(
                {
                    "claim_index": index,
                    "citation_index": citation_index,
                    "evidence_id": key,
                    "source_kind": item.source_kind,
                    "pdf_page_index": item.page if item.source_kind == "pdf" else None,
                    "start": start,
                    "end": end,
                    "ambiguous": ambiguous,
                    "content_hash": item.content_hash,
                    "snapshot_sha256": item.snapshot_sha256,
                    "normalized_quote_sha256": sha256(needle.encode()).hexdigest(),
                    "raw_span_sha256": sha256(item.text[start:end].encode()).hexdigest()
                    if start is not None
                    else None,
                }
            )
    summary = "\n\n".join(report.claims[index].statement for index in selected)
    return report.model_copy(update={"summary": summary}), {
        "summary_policy": "claim_bound_v1",
        "summary_claim_indexes": selected,
        "semantic_validation": "unreviewed",
        "citation_check": "provenance_only",
        "citation_spans": spans,
    }


class MemoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Annotated[Text, Field(max_length=100)]
    content: Annotated[Text, Field(max_length=3000)]


def enforce_input_coverage(report: Report, evidence: list[Evidence], required: set[str]) -> Report:
    cited = {key for claim in report.claims for key in claim.evidence_ids}
    covered = {item.paper_id for item in evidence if item.source_kind == "pdf" and item.id in cited}
    missing = sorted(required - covered)
    if not missing:
        return report
    gap = "用户指定论文尚无引用证据：" + ", ".join(missing)
    questions = list(report.open_questions)
    if gap not in questions:
        questions.append(gap)
    return report.model_copy(update={"coverage": "limited", "open_questions": questions})


class ResearchError(Exception):
    """Safe, user-visible error; never include credentials or upstream response bodies."""


class ReportValidationError(ResearchError):
    def __init__(self, issues: list[CitationIssue]):
        self.issues = issues
        super().__init__(
            "报告引用校验失败：" + "；".join(issue.user_message() for issue in issues[:5])
        )


class LeaseLost(ResearchError):
    pass
