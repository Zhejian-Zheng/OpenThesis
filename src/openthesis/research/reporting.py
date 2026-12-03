"""Paired model citations and source-owned quote construction, without semantic scoring."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openthesis.domain import (
    Citation,
    CitationIssue,
    Claim,
    Evidence,
    Report,
    ReportValidationError,
    Text,
    finalize_report,
    validate_decision,
)
from openthesis.research.planning import QuestionAnswerDraft
from openthesis.workspace import ReadingDraft


class DraftClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: Text
    citations: list[Citation] = Field(min_length=1, max_length=12)
    kind: Literal["author_result", "synthesis", "hypothesis"] = "synthesis"
    limitations: str = ""


class ReportDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: Text
    coverage: Literal["sufficient", "limited"] = "limited"
    claims: list[DraftClaim] = Field(default_factory=list, max_length=30)
    limitations: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    decision: Literal["answer", "insufficient_evidence"] = "answer"
    abstention_reason: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def decision_contract(self) -> "ReportDraft":
        validate_decision(self.decision, self.abstention_reason, self.claims, self.coverage)
        return self


class StructuredReportDraft(ReportDraft):
    reading: ReadingDraft = Field(default_factory=ReadingDraft)
    question_answers: list[QuestionAnswerDraft] = Field(default_factory=list, max_length=6)


class CitationLedger:
    """Bounded by task tool limits; keep only excerpts actually exposed to the model."""

    def __init__(self) -> None:
        self.windows: dict[tuple[str, int, int], dict[str, Any]] = {}

    def record(self, page: Evidence, start: int, text: str) -> Citation:
        end = start + len(text)
        if page.text[start:end] != text:
            raise ReportValidationError([CitationIssue("range_mismatch", None)])
        citation = Citation(evidence_id=page.id, start=start, end=end)
        self.windows[(page.id, start, end)] = {
            "citation": citation.model_dump(),
            "text": text,
            "content_hash": page.content_hash,
            "source_kind": page.source_kind,
            "page": page.page if page.source_kind == "pdf" else None,
        }
        return citation

    def allows(self, citation: Citation, page: Evidence) -> bool:
        return any(
            key == page.id
            and start <= citation.start < citation.end <= end
            and window["content_hash"] == page.content_hash
            for (key, start, end), window in self.windows.items()
        )

    def views(self, focus: set[str] | None = None) -> list[dict[str, Any]]:
        windows = list(reversed(self.windows.values()))
        if focus:
            windows.sort(key=lambda item: item["citation"]["evidence_id"] not in focus)
        result = []
        for window in windows[:12]:
            text = window["text"].encode()[:900].decode(errors="ignore")
            citation = {**window["citation"], "end": window["citation"]["start"] + len(text)}
            if len(" ".join(text.split())) >= 12:
                result.append(
                    {
                        "type": "citation_candidate",
                        "citation": citation,
                        "text": text,
                        "source_kind": window["source_kind"],
                        "page": window["page"],
                    }
                )
        return result


def materialize_report(
    draft: ReportDraft, evidence: list[Evidence], ledger: CitationLedger
) -> Report:
    known = {page.id: page for page in evidence}
    issues: list[CitationIssue] = []
    claims = []
    for index, claim in enumerate(draft.claims):
        quotes = []
        for position, citation in enumerate(claim.citations):
            page = known.get(citation.evidence_id)
            code = None
            if page is None:
                code = "unknown_evidence"
            elif not 0 <= citation.start < citation.end <= len(page.text):
                code = "range_invalid"
            elif not ledger.allows(citation, page):
                code = "not_read"
            else:
                quote = page.text[citation.start : citation.end]
                if len(" ".join(quote.split())) < 12:
                    code = "quote_missing"
                else:
                    quotes.append(quote)
            if code:
                issues.append(CitationIssue(code, index, position))
        if len(quotes) == len(claim.citations):
            claims.append(
                Claim(
                    statement=claim.statement,
                    evidence_ids=[ref.evidence_id for ref in claim.citations],
                    supporting_quotes=quotes,
                    citations=claim.citations,
                    kind=claim.kind,
                    limitations=claim.limitations,
                )
            )
    if issues:
        raise ReportValidationError(issues)
    report = Report(
        summary=draft.summary,
        coverage=draft.coverage,
        claims=claims,
        limitations=draft.limitations,
        open_questions=draft.open_questions,
        decision=draft.decision,
        abstention_reason=draft.abstention_reason,
    )
    return finalize_report(report, evidence)[0]
