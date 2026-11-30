import pytest

from openthesis.domain import Evidence, Report
from openthesis.evaluation import EvaluationCase, EvaluationSuite, evaluate_suite


def case(statement: str, quote: str, expected: bool, label: str) -> EvaluationCase:
    evidence = Evidence(
        id="e1",
        paper_id="synthetic",
        title="Synthetic reference",
        source_url="demo://evaluation",
        page=1,
        text="The model scored 42.5 on Dataset A.",
    ).with_hash()
    return EvaluationCase(
        id="case1",
        expected_provenance_valid=expected,
        support_label=label,
        label_source="synthetic_reference",
        evidence=[evidence],
        report=Report(
            summary=statement,
            claims=[{"statement": statement, "evidence_ids": ["e1"], "supporting_quotes": [quote]}],
        ),
    )


def test_evaluation_distinguishes_valid_citations_from_supported_conclusions():
    misleading = case(
        "The model scored 99.", "The model scored 42.5 on Dataset A.", True, "unsupported"
    )
    result = evaluate_suite(EvaluationSuite(name="synthetic", cases=[misleading]))
    assert result["expectations_failed"] == 0
    assert result["provenance_valid_but_reference_unsupported"] == ["case1"]
    assert result["semantic_judge_used"] is False
    assert result["case_results"][0]["label_source"] == "synthetic_reference"


def test_evaluation_reports_failing_guard_expectations():
    fabricated = case("A false score.", "The model scored 99 on Dataset A.", True, "unsupported")
    result = evaluate_suite(EvaluationSuite(name="negative", cases=[fabricated]))
    assert result["expectations_failed"] == 1
    assert result["case_results"][0]["errors"]


def test_evaluation_rejects_empty_and_duplicate_case_ids():
    with pytest.raises(ValueError):
        EvaluationSuite(name="empty", cases=[])
    item = case("Score 42.5.", "The model scored 42.5 on Dataset A.", True, "supported")
    with pytest.raises(ValueError):
        EvaluationSuite(name="duplicate", cases=[item, item])


def test_case_rejects_duplicate_evidence_ids():
    item = case("Score 42.5.", "The model scored 42.5 on Dataset A.", True, "supported")
    payload = item.model_dump()
    payload["evidence"].append(payload["evidence"][0])
    with pytest.raises(ValueError):
        EvaluationCase.model_validate(payload)
