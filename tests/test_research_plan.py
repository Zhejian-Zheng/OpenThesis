from typing import Any

import pytest

from openthesis.domain import Claim, Report, ResearchRequest


def test_plan_tracks_candidates_without_claiming_semantic_completion() -> None:
    from openthesis.research.planning import (
        QuestionAnswerDraft,
        complete_plan,
        make_plan,
        update_progress,
    )

    request = ResearchRequest(
        topic="Compare methods", subquestions=["What changed?", "Are settings comparable?"]
    )
    plan = make_plan(request)
    assert [item["id"] for item in plan["subquestions"]] == ["q1", "q2"]
    windows: list[dict[str, Any]] = [
        {"evidence_id": "e1", "start": 0, "end": 40, "content_hash": "a" * 64}
    ]
    update_progress(plan, "q1", ["e1"], ["Need appendix"], windows)
    assert plan["subquestions"][0]["status"] == "evidence_provided"
    report = Report(
        summary="Fact",
        claims=[
            Claim(
                statement="A bounded finding",
                evidence_ids=["e1"],
                supporting_quotes=["The method uses persistent checkpoints."],
            )
        ],
    )
    final = complete_plan(
        plan,
        report,
        [QuestionAnswerDraft(subquestion_id="q1", claim_indexes=[0], gaps=[])],
        windows,
    )
    assert final["subquestions"][0]["status"] == "answer_candidate"
    assert final["subquestions"][1]["status"] == "unresolved"
    assert final["semantic_completion_verified"] is False
    assert "percent" not in str(final)


def test_plan_rejects_unknown_subquestions_unread_sources_and_claim_indexes() -> None:
    from openthesis.research.planning import (
        QuestionAnswerDraft,
        complete_plan,
        make_plan,
        update_progress,
    )

    plan = make_plan(ResearchRequest(topic="Scope"))
    with pytest.raises(ValueError):
        update_progress(plan, "q1", ["invented"], [], [])
    report = Report(summary="Fact", claims=[Claim(statement="Fact", evidence_ids=["e1"])])
    with pytest.raises(ValueError):
        complete_plan(
            plan, report, [QuestionAnswerDraft(subquestion_id="q1", claim_indexes=[9], gaps=[])], []
        )
    with pytest.raises(ValueError):
        complete_plan(
            plan,
            report,
            [QuestionAnswerDraft(subquestion_id="unknown", claim_indexes=[0], gaps=[])],
            [],
        )
