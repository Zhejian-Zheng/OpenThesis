"""Reproducible provenance checks, separate from reference semantic annotations."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openthesis.domain import Evidence, Report, Text, verify_report


class EvaluationCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Text
    report: Report
    evidence: list[Evidence]
    expected_provenance_valid: bool
    support_label: Literal["supported", "unsupported", "unreviewed"] = "unreviewed"
    label_source: Literal["synthetic_reference", "human_review"] = "synthetic_reference"

    @model_validator(mode="after")
    def unique_evidence(self) -> "EvaluationCase":
        if len({item.id for item in self.evidence}) != len(self.evidence):
            raise ValueError("Evidence IDs within an evaluation case must be unique")
        return self


class EvaluationSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    name: Text
    description: str = ""
    cases: list[EvaluationCase] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_ids(self) -> "EvaluationSuite":
        if len({item.id for item in self.cases}) != len(self.cases):
            raise ValueError("Evaluation case IDs must be unique")
        return self


def evaluate_suite(suite: EvaluationSuite) -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    known_unsupported: list[str] = []
    for case in suite.cases:
        errors = verify_report(case.report, case.evidence)
        valid = not errors
        if valid and case.support_label == "unsupported":
            known_unsupported.append(case.id)
        cases.append(
            {
                "id": case.id,
                "provenance_valid": valid,
                "expected_provenance_valid": case.expected_provenance_valid,
                "expectation_met": valid == case.expected_provenance_valid,
                "support_label": case.support_label,
                "label_source": case.label_source,
                "errors": errors,
            }
        )
    failed = sum(not case["expectation_met"] for case in cases)
    return {
        "schema_version": 1,
        "suite": suite.name,
        "scope": "provenance_regression",
        "case_count": len(cases),
        "expectations_met": len(cases) - failed,
        "expectations_failed": failed,
        "semantic_judge_used": False,
        "provenance_valid_but_reference_unsupported": known_unsupported,
        "interpretation": (
            "Passing provenance checks establishes IDs, quote matching and source integrity only. "
            "Support labels are supplied reference annotations. This command does not infer "
            "support or measure real-world research accuracy."
        ),
        "case_results": cases,
    }
