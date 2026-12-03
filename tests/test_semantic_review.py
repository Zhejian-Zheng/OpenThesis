import json
from pathlib import Path
from typing import Any

import pytest
from agents import ModelResponse, Usage
from openai.types.responses import ResponseOutputMessage, ResponseOutputText

from openthesis.config import Settings
from openthesis.domain import Claim, Evidence, Report, ResearchRequest
from openthesis.storage import Repository
from tests.test_sdk_engine import ScriptedModel


class AssessmentModel(ScriptedModel):
    def __init__(self, label: str = "supported", invalid: bool = False) -> None:
        super().__init__()
        self.label, self.invalid = label, invalid

    async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
        assert not (args[3] if len(args) > 3 else kwargs["tools"])
        self.calls += 1
        result = {
            "assessments": [
                {
                    "claim_index": 100 if self.invalid else 0,
                    "label": self.label,
                    "rationale": "Synthetic fixture classification, not expert review.",
                    "evidence_ids": ["e1"],
                }
            ]
        }
        return ModelResponse(
            output=[
                ResponseOutputMessage(
                    id="assessment",
                    type="message",
                    status="completed",
                    role="assistant",
                    content=[
                        ResponseOutputText(
                            type="output_text", text=json.dumps(result), annotations=[]
                        )
                    ],
                )
            ],
            usage=Usage(requests=1, input_tokens=10, output_tokens=10, total_tokens=20),
            response_id=None,
        )


@pytest.mark.parametrize("long_quote", [False, True])
async def test_semantic_review_consumes_existing_budget_and_never_claims_human_approval(
    tmp_path: Path,
    long_quote: bool,
) -> None:
    from openthesis.semantic import assess_report

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/semantic.db")
    try:
        await repo.initialize()
        request = ResearchRequest(topic="state", max_turns=2)
        task = await repo.create_task(request, "live")
        await repo.claim("owner", 60)
        page = Evidence(
            id="e1",
            paper_id="p1",
            title="Fixture",
            source_url="synthetic://source",
            page=1,
            text="字" * 1000 if long_quote else "The method uses persistent checkpoints.",
        ).with_hash()
        report = Report(
            summary="State",
            claims=[
                Claim(
                    statement="The method persists state.",
                    evidence_ids=["e1"],
                    supporting_quotes=[page.text],
                )
            ],
        )
        model = AssessmentModel("supported" if long_quote else "contradicted")
        result = await assess_report(
            report,
            [page],
            Settings(_env_file=None),
            repo,
            task["id"],
            "owner",
            request,
            model_override=model,
        )
        assert result["status"] == "assessed"
        assert result["reviewer_kind"] == "model"
        assert result["assessments"][0]["label"] == ("uncertain" if long_quote else "contradicted")
        assert "human_reviewed" not in json.dumps(result)
        saved = await repo.get_task(task["id"])
        assert saved["usage"]["model_requests"] == 1
        assert saved["usage"]["total_tokens"] == 20
        await repo.consume_model(task["id"], "owner", 2)
        exhausted = await assess_report(
            report,
            [page],
            Settings(_env_file=None),
            repo,
            task["id"],
            "owner",
            request,
            model_override=model,
        )
        assert exhausted["status"] == "budget_exhausted"
        assert model.calls == 1
    finally:
        await repo.close()


async def test_semantic_review_rejects_unrelated_claim_indexes(tmp_path: Path) -> None:
    from openthesis.semantic import assess_report

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/invalid.db")
    try:
        await repo.initialize()
        request = ResearchRequest(topic="state")
        task = await repo.create_task(request, "live")
        await repo.claim("owner", 60)
        page = Evidence(
            id="e1",
            paper_id="p1",
            title="Fixture",
            source_url="synthetic://source",
            page=1,
            text="The method uses persistent checkpoints.",
        ).with_hash()
        report = Report(
            summary="State",
            claims=[Claim(statement="State", evidence_ids=["e1"], supporting_quotes=[page.text])],
        )
        result = await assess_report(
            report,
            [page],
            Settings(_env_file=None),
            repo,
            task["id"],
            "owner",
            request,
            model_override=AssessmentModel(invalid=True),
        )
        assert result["status"] == "unavailable"
        assert result["assessments"] == []
    finally:
        await repo.close()
