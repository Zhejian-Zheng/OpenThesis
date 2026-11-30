import pytest
from pydantic import ValidationError

from openthesis.domain import Evidence, Report, ResearchRequest, verify_report


def test_request_rejects_empty_topic_and_unbounded_work():
    with pytest.raises(ValidationError):
        ResearchRequest(topic="  ")
    with pytest.raises(ValidationError):
        ResearchRequest(topic="agent memory", max_papers=1000)


def test_report_rejects_unknown_or_inaccurate_quotes():
    evidence = Evidence(
        id="e1",
        paper_id="p1",
        title="Example",
        source_url="https://arxiv.org/abs/2401.00001",
        page=2,
        text="The method uses a persistent checkpoint.",
    ).with_hash()
    report = Report.model_validate(
        {
            "summary": "Checkpointing is used.",
            "claims": [{"statement": "Persistent checkpoints", "evidence_ids": ["missing"]}],
        }
    )
    assert "missing" in " ".join(verify_report(report, [evidence]))
    report.claims[0].evidence_ids = ["e1"]
    report.claims[0].supporting_quotes = ["The method uses a persistent checkpoint."]
    assert verify_report(report, [evidence]) == []


def test_report_requires_evidence_for_each_claim():
    with pytest.raises(ValidationError):
        Report.model_validate({"summary": "Unverified", "claims": [{"statement": "A fact"}]})


def test_supporting_quote_must_exist_in_original_evidence():
    evidence = Evidence(
        id="e1",
        paper_id="p1",
        title="Paper",
        source_url="https://arxiv.org/abs/2401.00001",
        page=1,
        text="The reported score is 42.5 on Dataset A.",
    )
    report = Report.model_validate(
        {
            "summary": "Score",
            "claims": [
                {
                    "statement": "The score is 99",
                    "evidence_ids": ["e1"],
                    "supporting_quotes": ["The reported score is 99 on Dataset A."],
                }
            ],
        }
    )
    assert any("quote" in error.lower() for error in verify_report(report, [evidence]))


def test_blank_source_and_missing_hash_fail_closed():
    evidence = Evidence(
        id="e1",
        paper_id="p1",
        title="Paper",
        source_url=" ",
        page=1,
        text="A complete original source sentence.",
    )
    report = Report(
        summary="Test",
        claims=[
            {"statement": "Test", "evidence_ids": ["e1"], "supporting_quotes": [evidence.text]}
        ],
    )
    assert verify_report(report, [evidence])
    valid = evidence.model_copy(
        update={"source_url": "https://arxiv.org/abs/2401.00001"}
    ).with_hash()
    assert verify_report(report, [valid]) == []
    assert verify_report(report, [valid.model_copy(update={"content_hash": ""})])
