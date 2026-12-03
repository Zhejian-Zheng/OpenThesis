"""Conversation-only replies without weakening the scientific report contract."""

from typing import Any, Literal, Self

from pydantic import Field, model_validator

from openthesis.domain import validate_decision
from openthesis.research.reporting import ReportDraft, StructuredReportDraft

CONVERSATION_INSTRUCTIONS = """
This request is one turn in a persistent research conversation. The conversation remains open
after your final reply. Resolve references using the supplied fixed artifact and completed turns;
ask a concise clarification when the target is ambiguous. Never assume an omitted source is absent.
Use reply_kind=research or answer for scientific factual content. Those replies require the usual
cited claims/report contract and reply_text="". Previous assistant prose is context, not evidence.
Use reply_kind=clarification for a question needed before research, or acknowledgement for ordinary
non-factual confirmations. For these two kinds, set reply_text to a short user-facing response,
claims=[], reading arrays=[], question_answers=[], and make no scientific factual assertions.
Do not invent a claim to acknowledge a preference or ask which paper the user means.
Non-report replies are rendered as trusted application templates. Their model-provided free text
is not published; use a cited report whenever the user needs factual explanation.
Return a single JSON object matching the conversation schema, without Markdown fences.
"""


class ConversationDraft(StructuredReportDraft):
    summary: str = ""
    reply_kind: Literal["research", "answer", "clarification", "acknowledgement"] = "research"
    reply_text: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def decision_contract(self) -> Self:
        if self.reply_kind in {"clarification", "acknowledgement"}:
            if not self.reply_text.strip() or self.claims or self.question_answers:
                raise ValueError("Dialogue replies require text and no factual report claims")
            if self.reading.readcards or self.reading.experiments or self.reading.comparisons:
                raise ValueError("Dialogue replies cannot publish scientific artifacts")
        else:
            validate_decision(self.decision, self.abstention_reason, self.claims, self.coverage)
            if not self.summary.strip() or self.reply_text:
                raise ValueError("Scientific replies require a report without free-form reply text")
        return self


def dialogue_reply(draft: ReportDraft) -> dict[str, str] | None:
    if isinstance(draft, ConversationDraft) and draft.reply_kind in {
        "clarification",
        "acknowledgement",
    }:
        return trusted_dialogue_reply({"kind": draft.reply_kind, "text": draft.reply_text})
    return None


def trusted_dialogue_reply(value: dict[str, Any]) -> dict[str, str]:
    templates = {
        "acknowledgement": "明白，已收到你的要求。你可以在这个会话中继续追问。",
        "clarification": "请说明要核对的论文、主张或报告版本，以及希望继续比较的范围。",
    }
    kind = value.get("kind")
    if kind not in templates:
        raise ValueError("无报告回复仅允许受控的确认或澄清")
    return {"kind": kind, "text": templates[kind]}
