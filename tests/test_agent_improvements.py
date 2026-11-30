import pytest

from openthesis.domain import Claim, Evidence, Report, ResearchError, finalize_report
from openthesis.knowledge import search_local
from openthesis.retrieval import best_excerpt_start, fuse_evidence


def evidence(key, text, paper="paper"):
    return Evidence(
        id=key,
        paper_id=paper,
        title=paper,
        source_url="demo://retrieval-control",
        page=1,
        text=text,
        snapshot_sha256="a" * 64,
    ).with_hash()


def test_summary_can_only_repeat_grounded_claims_and_exposes_offsets():
    page = evidence("e1", "前言。 The method\n uses a persistent checkpoint. 结束。")
    report = Report(
        summary="Invented unsupported breakthrough.",
        claims=[
            Claim(
                statement="The method uses a persistent checkpoint.",
                evidence_ids=[page.id],
                supporting_quotes=["The method uses a persistent checkpoint."],
            )
        ],
    )
    finalized, binding = finalize_report(report, [page])
    assert finalized.summary == report.claims[0].statement
    assert binding["summary_claim_indexes"] == [0]
    assert binding["semantic_validation"] == "unreviewed"
    span = binding["citation_spans"][0]
    assert page.text[span["start"] : span["end"]] == "The method\n uses a persistent checkpoint."
    assert span["content_hash"] == page.content_hash


def test_repeated_quote_does_not_invent_a_unique_span():
    quote = "The method uses a persistent checkpoint."
    page = evidence("e1", quote + "\n" + quote)
    report = Report(
        summary="test",
        claims=[
            Claim(statement="Checkpointing", evidence_ids=[page.id], supporting_quotes=[quote])
        ],
    )
    _, binding = finalize_report(report, [page])
    assert binding["citation_spans"][0]["ambiguous"] is True
    assert binding["citation_spans"][0]["start"] is None


def test_invalid_evidence_still_fails_before_summary_binding():
    report = Report(
        summary="test",
        claims=[
            Claim(
                statement="Unknown",
                evidence_ids=["missing"],
                supporting_quotes=["A supporting source quote."],
            )
        ],
    )
    with pytest.raises(ResearchError):
        finalize_report(report, [])


def test_chinese_multiterm_query_recalls_original_pages():
    page = evidence("e1", "该方法通过持久化检查点保存研究状态，并在任务中断后恢复执行。")
    assert search_local("如何通过持久化检查点恢复任务", [page]) == [page]


def test_retrieval_diversity_does_not_spend_all_slots_on_duplicate_pages():
    pages = [
        evidence(f"duplicate-{i}", "Persistent memory retrieval uses checkpoints to recover state.")
        for i in range(10)
    ]
    complement = evidence(
        "complement", "Memory retrieval has limitations under checkpoint corruption.", "other-paper"
    )
    result = search_local("memory retrieval checkpoints", pages + [complement])
    assert complement in result
    assert len([item for item in result if item.text == pages[0].text]) == 1


def test_fusion_preserves_local_complement_within_remotely_indexed_paper():
    intro = evidence("intro", "This paper introduces memory retrieval for research.")
    result = evidence(
        "result", "Memory retrieval is evaluated against the baseline using accuracy."
    )
    fused = fuse_evidence([intro], [result, intro])
    assert set(item.id for item in fused) == {intro.id, result.id}


def test_excerpt_centers_on_multiple_terms_instead_of_first_generic_match():
    text = "model " + "intro " * 500 + "The model improves HotpotQA exact match against a baseline."
    start = best_excerpt_start(text, "model HotpotQA exact match", window=500)
    assert start > 1000
    assert "HotpotQA" in text[start : start + 500]


@pytest.mark.parametrize(
    "query,text",
    [
        ("熵", "信息熵衡量不确定性。"),
        ("β", "The parameter β controls the objective."),
        ("μm", "The scale is 4 μm."),
        ("café", "The dataset contains the café label."),
    ],
)
def test_unicode_academic_terms_are_preserved(query, text):
    page = evidence("unicode", text)
    assert search_local(query, [page]) == [page]


def test_scientific_unit_does_not_match_a_different_unit():
    assert search_local("μm", [evidence("metre", "The scale is 4 m.")]) == []


def test_excerpt_uses_same_word_boundary_as_ranking():
    text = (
        "The modeling results were inconclusive. "
        + "Other text. " * 200
        + "The model achieved better accuracy against the baseline."
    )
    start = best_excerpt_start(text, "model")
    assert start > 1000 and "The model achieved" in text[start : start + 400]


def test_smoke_failure_details_never_include_provider_error_text():
    import httpx
    from openai import AuthenticationError

    from scripts.check_agent_ablation import safe_failure

    error = AuthenticationError(
        "Invalid API key: fake-test-secret",
        response=httpx.Response(
            401, request=httpx.Request("POST", "https://provider.test/responses")
        ),
        body=None,
    )
    result = safe_failure(error)
    assert result == {"error_type": "AuthenticationError", "http_status": 401}
    assert "fake-test-secret" not in str(result)


def test_smoke_failure_classifies_without_copying_model_text():
    from agents.exceptions import ModelBehaviorError

    from scripts.check_agent_ablation import safe_failure

    result = safe_failure(ModelBehaviorError("Invalid JSON when parsing fake-test-secret"))
    assert result == {
        "error_type": "ModelBehaviorError",
        "failure_categories": ["report_schema_invalid"],
    }
