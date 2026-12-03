"""Structured facts reuse checked claims; missing conditions never imply comparability."""

from importlib import import_module

import pytest
from pydantic import ValidationError

from openthesis.domain import Citation, Claim, Evidence, Report, ReportValidationError


def sample():
    pages = [
        Evidence(
            id=f"e{i}",
            paper_id=f"p{i}",
            title=f"Paper {i}",
            source_url=f"https://example.org/{i}.pdf",
            page=1,
            text=f"Paper {i} evaluated the method on dataset X and reports accuracy.",
        ).with_hash()
        for i in (1, 2)
    ]
    claims = [
        Claim(
            statement=p.text,
            evidence_ids=[p.id],
            supporting_quotes=[p.text],
            citations=[Citation(evidence_id=p.id, start=0, end=len(p.text))],
        )
        for p in pages
    ]
    return Report(summary="summary", claims=claims), pages


def workspace_module():
    try:
        return import_module("openthesis.workspace")
    except ModuleNotFoundError:
        pytest.fail("workspace contracts are not implemented")


def test_legacy_report_freezes_sources_without_inventing_reading_fields():
    module = workspace_module()
    report, pages = sample()
    payload = module.build_workspace(report, pages)
    assert payload["claims"][0]["id"] == "c0001"
    assert payload["evidence"][0]["content_hash"] == pages[0].content_hash
    assert payload["readcards"][0]["contribution"]["status"] == "not_extracted"
    assert payload["readcards"][0]["contribution"]["reason"]
    assert payload["reviews"] == []
    assert payload["claims"][0]["review_status"] == "unreviewed"
    assert payload["semantic_review"]["status"] == "not_requested"


def test_reading_fact_requires_known_index_and_same_paper():
    module = workspace_module()
    report, pages = sample()
    good = module.ReadingDraft.model_validate(
        {
            "readcards": [
                {
                    "paper_id": "p1",
                    "contribution": {"status": "present", "claim_indexes": [0], "reason": ""},
                }
            ]
        }
    )
    payload = module.build_workspace(report, pages, good)
    assert payload["readcards"][0]["contribution"]["claim_ids"] == ["c0001"]
    for index in (1, 7):
        bad = good.model_copy(deep=True)
        bad.readcards[0].contribution.claim_indexes = [index]
        with pytest.raises(ValueError):
            module.build_workspace(report, pages, bad)
    with pytest.raises(ValidationError):
        module.ReadingDraft.model_validate(
            {
                "readcards": [
                    {
                        "paper_id": "p1",
                        "contribution": {
                            "status": "not_reported",
                            "claim_indexes": [],
                            "reason": "",
                        },
                    }
                ]
            }
        )


def test_wrong_evidence_is_rejected_at_workspace_boundary():
    module = workspace_module()
    report, pages = sample()
    with pytest.raises(ReportValidationError):
        module.build_workspace(report, pages[1:])


def comparison_reading(module, status="matched", judgement="comparable", ranking=None):
    return module.ReadingDraft.model_validate(
        {
            "experiments": [
                {
                    "id": f"exp{i}",
                    "paper_id": f"p{i}",
                    "dataset": {"status": "present", "claim_indexes": [i - 1], "reason": ""},
                }
                for i in (1, 2)
            ],
            "comparisons": [
                {
                    "id": "cmp1",
                    "question": "Compare controlled accuracy",
                    "experiment_ids": ["exp1", "exp2"],
                    "required_conditions": ["dataset"],
                    "condition_checks": [
                        {
                            "field": "dataset",
                            "status": status,
                            "claim_indexes": [0, 1],
                            "reason": "Explicit controlled setting assessment",
                        }
                    ],
                    "judgement": judgement,
                    "reason": "Model assessment, not human review",
                    "claim_indexes": [0, 1],
                    "ranking_claim_indexes": ranking or [],
                }
            ],
        }
    )


def test_comparison_blocks_missing_different_or_conflicting_conditions():
    module = workspace_module()
    report, pages = sample()
    for status in ("different", "unknown", "conflicting"):
        draft = comparison_reading(module, status=status)
        with pytest.raises(ValueError):
            module.build_workspace(report, pages, draft)
    draft = comparison_reading(module)
    draft.experiments[1].dataset = module.FactDraft()
    with pytest.raises(ValueError):
        module.build_workspace(report, pages, draft)
    draft = comparison_reading(
        module, status="unknown", judgement="insufficient_information", ranking=[0]
    )
    with pytest.raises(ValueError):
        module.build_workspace(report, pages, draft)


def test_explicit_condition_assessment_keeps_model_and_human_status_separate():
    module = workspace_module()
    report, pages = sample()
    payload = module.build_workspace(report, pages, comparison_reading(module))
    comparison = payload["comparisons"][0]
    assert comparison["judgement"] == "comparable"
    assert comparison["review_status"] == "unreviewed"
    assert comparison["condition_checks"][0]["claim_ids"] == ["c0001", "c0002"]
