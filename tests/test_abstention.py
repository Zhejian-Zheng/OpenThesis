from typing import Any

import pytest
from pydantic import ValidationError

from openthesis.domain import Report, ReportValidationError, finalize_report
from openthesis.research.reporting import CitationLedger, ReportDraft, materialize_report


def refusal() -> dict[str, Any]:
    return {
        "summary": "A free draft summary must not add factual conclusions.",
        "decision": "insufficient_evidence",
        "abstention_reason": "未取得能够支持该判断的原文片段。",
        "coverage": "limited",
        "claims": [],
        "limitations": ["尚不能判断该方法是否更优。"],
        "open_questions": ["需要同条件下的原始实验。"],
    }


def test_abstention_can_be_materialized_without_inventing_a_claim() -> None:
    draft = ReportDraft.model_validate(refusal())
    report = materialize_report(draft, [], CitationLedger())
    assert report.decision == "insufficient_evidence"
    assert report.claims == []
    assert report.coverage == "limited"
    assert report.summary == "现有证据不足，暂不形成结论。"
    _, binding = finalize_report(report, [])
    assert binding["summary_policy"] == "abstention_v1"
    assert binding["semantic_validation"] == "not_applicable"


@pytest.mark.parametrize(
    "updates",
    [
        {"decision": "answer"},
        {"abstention_reason": ""},
        {"coverage": "sufficient"},
        {"claims": [{"statement": "An invented fact", "evidence_ids": ["x"]}]},
    ],
)
def test_invalid_abstention_is_rejected(updates: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Report.model_validate({**refusal(), **updates})


def test_finalization_rechecks_decision_after_model_copy() -> None:
    report = Report.model_validate(refusal())
    with pytest.raises(ReportValidationError):
        finalize_report(report.model_copy(update={"decision": "answer"}), [])


def test_legacy_answer_contract_remains_valid() -> None:
    report = Report.model_validate(
        {"summary": "Legacy", "claims": [{"statement": "A claim", "evidence_ids": ["e1"]}]}
    )
    assert report.decision == "answer"
    assert report.abstention_reason == ""
