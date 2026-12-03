import pytest
from pydantic import ValidationError

from openthesis.research.dialogue import ConversationDraft, dialogue_reply


def test_clarification_and_acknowledgement_do_not_require_fake_scientific_claims() -> None:
    for kind in ("clarification", "acknowledgement"):
        draft = ConversationDraft(reply_kind=kind, reply_text="请指定要核对哪篇论文。")
        assert dialogue_reply(draft)["kind"] == kind
    with pytest.raises(ValidationError):
        ConversationDraft(reply_kind="acknowledgement", reply_text=" ")


def test_factual_answers_still_require_valid_report_contract() -> None:
    with pytest.raises(ValidationError):
        ConversationDraft(reply_kind="answer", reply_text="Unsupported fact")
    with pytest.raises(ValidationError):
        ConversationDraft(
            reply_kind="acknowledgement",
            reply_text="Claim bypass",
            claims=[
                {
                    "statement": "A result",
                    "citations": [{"evidence_id": "e1", "start": 0, "end": 15}],
                }
            ],
        )
    draft = ConversationDraft(
        summary="State",
        claims=[
            {
                "statement": "Persistent checkpoints.",
                "citations": [{"evidence_id": "e1", "start": 0, "end": 15}],
            }
        ],
    )
    assert dialogue_reply(draft) is None


def test_no_report_body_cannot_publish_scientific_facts_under_a_confirmation_label() -> None:
    for kind in ("acknowledgement", "clarification"):
        draft = ConversationDraft(
            reply_kind=kind, reply_text="The method improves accuracy by 50% on dataset X."
        )
        reply = dialogue_reply(draft)
        assert "50%" not in reply["text"]
        assert "dataset" not in reply["text"]
