import argparse
import importlib
import json
import os
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from agents import ModelResponse, Usage
from openai.types.responses import ResponseOutputMessage, ResponseOutputText
from pydantic import ValidationError

from openthesis.config import Settings
from tests.test_sdk_engine import ScriptedModel


def benchmark() -> Any:
    return importlib.import_module("openthesis.benchmark")


def suite_data() -> dict[str, Any]:
    text = "The method uses persistent checkpoints."
    return {
        "schema_version": 1,
        "name": "Synthetic fixture, not a quality benchmark",
        "version": "synthetic-v1",
        "papers": [
            {
                "id": "p1",
                "group_id": "synthetic-family",
                "version": "v1",
                "title": "Synthetic checkpoints",
                "source_url": "frozen://synthetic-paper",
                "parser_version": "synthetic-text-v1",
                "pages": [
                    {
                        "id": "e1",
                        "page": 1,
                        "text": text,
                        "content_sha256": sha256(text.encode()).hexdigest(),
                    }
                ],
            }
        ],
        "cases": [
            {
                "id": "c1",
                "question": "How is state preserved?",
                "paper_ids": ["p1"],
                "split": "test",
            }
        ],
    }


class FrozenModel(ScriptedModel):
    """SDK model boundary only; exercises real Runner, repository and citation checks."""

    def __init__(self, *, bad: bool = False, fail: bool = False) -> None:
        super().__init__()
        self.bad = bad
        self.fail = fail
        self.visible_inputs: list[str] = []

    async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
        self.visible_inputs.append(str(args))
        if self.fail:
            raise RuntimeError("private upstream body MUST NOT LEAK")
        if args[3] and self.calls == 0:
            return await super().get_response(*args, **kwargs)
        self.calls += 1
        draft = {
            "summary": "Draft",
            "coverage": "limited",
            "claims": [
                {
                    "statement": "State is preserved using checkpoints.",
                    "citations": [
                        {"evidence_id": "e1", "start": 0, "end": 9999 if self.bad else 38}
                    ],
                }
            ],
        }
        return ModelResponse(
            output=[
                ResponseOutputMessage(
                    id=f"m{self.calls}",
                    type="message",
                    status="completed",
                    role="assistant",
                    content=[
                        ResponseOutputText(
                            type="output_text", text=json.dumps(draft), annotations=[]
                        )
                    ],
                )
            ],
            usage=Usage(requests=1, input_tokens=12, output_tokens=8, total_tokens=20),
            response_id=None,
        )


def test_frozen_contract_rejects_page_tampering_and_gold_fields() -> None:
    module = benchmark()
    data = suite_data()
    data["papers"][0]["pages"][0]["text"] += " changed"
    with pytest.raises(ValidationError, match="hash"):
        module.FrozenSuite.model_validate(data)
    data = suite_data()
    data["cases"][0]["gold"] = "SECRET GOLD MUST NEVER ENTER MODEL"
    with pytest.raises(ValidationError, match="Extra inputs"):
        module.FrozenSuite.model_validate(data)


def test_family_split_guard_includes_comparison_papers() -> None:
    module = benchmark()
    data = suite_data()
    second = json.loads(json.dumps(data["papers"][0]))
    second.update(id="p2", group_id="second-family")
    second["pages"][0]["id"] = "e2"
    data["papers"].append(second)
    data["cases"].extend(
        [
            {"id": "comparison", "question": "Compare", "paper_ids": ["p1", "p2"], "split": "test"},
            {"id": "dev", "question": "Develop", "paper_ids": ["p2"], "split": "dev"},
        ]
    )
    with pytest.raises(ValidationError, match="split"):
        module.FrozenSuite.model_validate(data)


async def completed_run(*, strategies: tuple[str, ...] = ("direct",), repeats: int = 1) -> Any:
    module = benchmark()
    return await module.run_benchmark(
        module.FrozenSuite.model_validate(suite_data()),
        module.BenchmarkConfig(strategies=strategies, repeats=repeats),
        settings=Settings(_env_file=None),
        model_factory=lambda *_: FrozenModel(),
    )


async def test_legacy_answer_output_fingerprint_survives_refusal_contract_defaults() -> None:
    module = benchmark()
    run = await completed_run()
    data = run.model_dump(mode="json")
    attempt = data["attempts"][0]
    attempt["report"].pop("decision")
    attempt["report"].pop("abstention_reason")
    attempt["output_sha256"] = module.fingerprint(
        {"status": attempt["status"], "report": attempt["report"]}
    )
    loaded = module.BenchmarkRun.model_validate_json(json.dumps(data))
    assert loaded.attempts[0].report.decision == "answer"
    assert module.output_hash("completed", loaded.attempts[0].report) == attempt["output_sha256"]


async def test_two_strategies_are_offline_and_leave_semantics_unreviewed() -> None:
    module = benchmark()
    models: list[FrozenModel] = []

    def model_factory(*_: Any) -> FrozenModel:
        model = FrozenModel()
        models.append(model)
        return model

    result = await module.run_benchmark(
        module.FrozenSuite.model_validate(suite_data()),
        module.BenchmarkConfig(strategies=("agent", "direct")),
        settings=Settings(_env_file=None, research_mcp_enabled=True, guidance_enabled=True),
        model_factory=model_factory,
    )
    assert [row.status for row in result.attempts] == ["completed", "completed"]
    assert result.attempts[0].materials_sha256 == result.attempts[1].materials_sha256
    assert result.attempts[0].instructions_sha256 == result.attempts[1].instructions_sha256
    assert result.attempts[0].requirements_sha256 == result.attempts[1].requirements_sha256
    assert result.attempts[0].prompt_sha256 != result.attempts[1].prompt_sha256
    assert all(len(row.model_input_sha256) == row.usage.model_requests for row in result.attempts)
    assert all(row.usage.total_tokens >= 20 for row in result.attempts)
    report = module.score_run(result, module.ReviewSet(run_id=result.run_id, reviews=[]))
    assert report["reviewed_outputs"] == 0
    assert report["missing_reviews"] == 2
    assert report["paper_group_count"] == 1
    assert report["human_metrics"]["semantic_support"]["counts"] == {}
    assert report["review_protocol"] == "single_or_external_adjudication"
    assert "accuracy" not in report
    assert all("SECRET GOLD" not in text for model in models for text in model.visible_inputs)


async def test_failed_attempts_and_post_observed_token_budget_stay_in_denominator() -> None:
    module = benchmark()
    result = await module.run_benchmark(
        module.FrozenSuite.model_validate(suite_data()),
        module.BenchmarkConfig(strategies=("direct",), repeats=3, max_observed_total_tokens=10),
        settings=Settings(_env_file=None),
        model_factory=lambda *_: FrozenModel(),
    )
    assert [row.status for row in result.attempts] == ["failed", "skipped", "skipped"]
    assert result.attempts[0].failures[-1] == "observed_token_budget_exceeded"
    assert result.attempts[0].usage.total_tokens == 20
    report = module.score_run(result, module.ReviewSet(run_id=result.run_id, reviews=[]))
    assert (report["planned_outputs"], report["failed_outputs"], report["skipped_outputs"]) == (
        3,
        1,
        2,
    )
    assert report["complete"] is False


async def test_invalid_citations_retry_once_and_preserve_usage_without_provider_body() -> None:
    module = benchmark()
    result = await module.run_benchmark(
        module.FrozenSuite.model_validate(suite_data()),
        module.BenchmarkConfig(strategies=("direct",)),
        settings=Settings(_env_file=None),
        model_factory=lambda *_: FrozenModel(bad=True),
    )
    row = result.attempts[0]
    assert row.status == "failed"
    assert row.usage.model_requests == 2
    assert row.usage.total_tokens == 40
    assert row.failures == ["citation_invalid", "citation_invalid"]
    result = await module.run_benchmark(
        module.FrozenSuite.model_validate(suite_data()),
        module.BenchmarkConfig(strategies=("direct",)),
        settings=Settings(_env_file=None),
        model_factory=lambda *_: FrozenModel(fail=True),
    )
    assert result.attempts[0].status == "failed"
    assert "private upstream" not in result.model_dump_json()
    assert result.attempts[0].usage.usage_complete is False


def reviewed_data(run: Any) -> dict[str, Any]:
    row = run.attempts[0]
    return {
        "run_id": run.run_id,
        "reviews": [
            {
                "attempt_id": row.id,
                "case_id": row.case_id,
                "output_sha256": row.output_sha256,
                "reviewer": "human-1",
                "reviewed_at": datetime.now(UTC),
                "factual_correctness": "correct",
                "semantic_support": "uncertain",
                "condition_retention": "preserved",
                "omissions": "none",
                "appropriate_insufficiency": "not_applicable",
                "severe_error": "no",
            }
        ],
    }


async def test_reviews_require_explicit_identity_and_current_output_binding() -> None:
    module = benchmark()
    run = await completed_run()
    data = reviewed_data(run)
    data["reviews"][0]["reviewer"] = ""
    with pytest.raises(ValidationError):
        module.ReviewSet.model_validate(data)
    data = reviewed_data(run)
    data["reviews"].append(data["reviews"][0].copy())
    with pytest.raises(ValidationError, match="Duplicate"):
        module.ReviewSet.model_validate(data)
    data = reviewed_data(run)
    data["reviews"][0]["output_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="stale"):
        module.score_run(run, module.ReviewSet.model_validate(data))
    report = module.score_run(run, module.ReviewSet.model_validate(reviewed_data(run)))
    assert report["complete"] is True
    assert report["human_metrics"]["semantic_support"]["counts"] == {"uncertain": 1}
    assert report["human_metrics"]["semantic_support"]["reviewed_denominator"] == 1
    template = module.blind_review_template(run)
    assert template["reviews"][0]["reviewer"] == ""
    assert template["reviews"][0]["reviewed_at"] is None
    assert template["reviews"][0]["semantic_support"] is None
    assert "strategy" not in template["reviews"][0]


async def test_cli_validation_and_publication_do_not_overwrite_existing_output(
    tmp_path: Path,
) -> None:
    module = benchmark()
    cli = importlib.import_module("openthesis.benchmark_cli")
    parser = argparse.ArgumentParser()
    cli.add_benchmark_parser(parser.add_subparsers(dest="command"))
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps(suite_data()))
    args = parser.parse_args(["benchmark", "validate", "--suite", str(suite)])
    assert cli.run_benchmark_cli(args) == 0
    target = tmp_path / "result.json"
    target.write_text("old result")
    with pytest.raises(ValueError, match="exist"):
        module.publish_json(target, {"new": True})
    assert target.read_text() == "old result"
    suite.write_text("x" * (module.MAX_FILE_BYTES + 1))
    assert cli.run_benchmark_cli(args) == 2


async def test_incomplete_response_is_not_a_report_and_keeps_observed_usage() -> None:
    from openai.types.responses import Response, ResponseIncompleteEvent, ResponseUsage

    class IncompleteModel(FrozenModel):
        async def stream_response(self, *args: Any, **kwargs: Any) -> Any:
            response = Response(
                id="incomplete",
                created_at=0,
                model="synthetic-test",
                object="response",
                output=[],
                status="incomplete",
                parallel_tool_calls=False,
                tool_choice="auto",
                tools=[],
                incomplete_details={"reason": "max_output_tokens"},
                usage=ResponseUsage(
                    input_tokens=10,
                    output_tokens=7,
                    total_tokens=17,
                    input_tokens_details={"cached_tokens": 0, "cache_write_tokens": 0},
                    output_tokens_details={"reasoning_tokens": 7},
                ),
            )
            yield ResponseIncompleteEvent(
                type="response.incomplete", response=response, sequence_number=0
            )

    module = benchmark()
    result = await module.run_benchmark(
        module.FrozenSuite.model_validate(suite_data()),
        module.BenchmarkConfig(),
        settings=Settings(_env_file=None),
        model_factory=lambda *_: IncompleteModel(),
    )
    for row in result.attempts:
        assert row.status == "failed"
        assert row.report is None
        assert row.usage.model_requests == 1
        assert row.usage.total_tokens == 17
        assert "model_incomplete" in row.failures


async def test_json_round_trip_retains_review_binding_and_stratified_counts(tmp_path: Path) -> None:
    module = benchmark()
    run = await completed_run(strategies=("direct", "agent"))
    path = tmp_path / "run.json"
    module.publish_json(path, run)
    restored = module.load_json(path, module.BenchmarkRun)
    reviews = module.ReviewSet.model_validate(reviewed_data(restored))
    report = module.score_run(restored, reviews)
    assert report["strategies"]["direct"]["reviewed_outputs"] == 1
    assert report["strategies"]["agent"]["reviewed_outputs"] == 0
    assert report["strategies"]["agent"]["missing_reviews"] == 1
    assert report["complete"] is False
    assert restored.execution_backend == "injected_model"


async def test_changed_report_and_review_time_fail_closed() -> None:
    from datetime import timedelta

    module = benchmark()
    run = await completed_run()
    data = reviewed_data(run)
    data["reviews"][0]["reviewed_at"] = run.started_at - timedelta(days=1)
    with pytest.raises(ValueError, match="time"):
        module.score_run(run, module.ReviewSet.model_validate(data))
    changed = run.model_copy(deep=True)
    changed.attempts[0].report.claims[0].statement = "Altered claim"
    with pytest.raises(ValidationError, match="hash"):
        module.score_run(changed, module.ReviewSet.model_validate(reviewed_data(run)))


def test_reader_rejects_fifo_without_waiting_for_a_writer(tmp_path: Path) -> None:
    module = benchmark()
    fifo = tmp_path / "input.fifo"
    os.mkfifo(fifo)
    with pytest.raises(ValueError, match="regular"):
        module.load_json(fifo, module.FrozenSuite)


@pytest.mark.parametrize("shared_snapshot", [False, True])
def test_source_aliases_cannot_evade_family_split_guard(shared_snapshot: bool) -> None:
    module = benchmark()
    data = suite_data()
    data["papers"][0]["source_url"] = "https://arxiv.org/abs/2401.12345v1"
    second = json.loads(json.dumps(data["papers"][0]))
    second.update(
        id="p2", group_id="another-family", source_url="https://arxiv.org/pdf/2401.12345v3.pdf"
    )
    second["pages"][0]["id"] = "e2"
    if shared_snapshot:
        second["source_url"] = "https://example.org/different.pdf"
        data["papers"][0]["snapshot_sha256"] = "a" * 64
        second["snapshot_sha256"] = "a" * 64
    data["papers"].append(second)
    data["cases"].append({"id": "dev", "question": "Develop", "paper_ids": ["p2"], "split": "dev"})
    with pytest.raises(ValidationError, match="split"):
        module.FrozenSuite.model_validate(data)


async def test_cli_blind_and_score_files_keep_unreviewed_outputs_incomplete(tmp_path: Path) -> None:
    module = benchmark()
    cli = importlib.import_module("openthesis.benchmark_cli")
    parser = argparse.ArgumentParser()
    cli.add_benchmark_parser(parser.add_subparsers(dest="command"))
    run = await completed_run()
    run_path = tmp_path / "run.json"
    template_path = tmp_path / "template.json"
    module.publish_json(run_path, run)
    args = parser.parse_args(
        [
            "benchmark",
            "blind",
            "--run",
            str(run_path),
            "--output",
            str(template_path),
        ]
    )
    assert cli.run_benchmark_cli(args) == 0
    template = json.loads(template_path.read_text())
    assert template["reviews"][0]["reviewer"] == ""
    assert template["reviews"][0]["semantic_support"] is None
    outputs_path = tmp_path / "blind-outputs.json"
    args = parser.parse_args(
        [
            "benchmark",
            "blind",
            "--run",
            str(run_path),
            "--output",
            str(outputs_path),
            "--outputs",
        ]
    )
    assert cli.run_benchmark_cli(args) == 0
    assert "strategy" not in outputs_path.read_text()
    reviews_path = tmp_path / "reviews.json"
    module.publish_json(reviews_path, module.ReviewSet(run_id=run.run_id, reviews=[]))
    summary_path = tmp_path / "incomplete.json"
    args = parser.parse_args(
        [
            "benchmark",
            "score",
            "--run",
            str(run_path),
            "--reviews",
            str(reviews_path),
            "--output",
            str(summary_path),
        ]
    )
    assert cli.run_benchmark_cli(args) == 1
    assert json.loads(summary_path.read_text())["missing_reviews"] == 1
    reviewed_path = tmp_path / "reviewed.json"
    module.publish_json(reviewed_path, module.ReviewSet.model_validate(reviewed_data(run)))
    complete_path = tmp_path / "complete.json"
    args = parser.parse_args(
        [
            "benchmark",
            "score",
            "--run",
            str(run_path),
            "--reviews",
            str(reviewed_path),
            "--output",
            str(complete_path),
        ]
    )
    assert cli.run_benchmark_cli(args) == 0
    assert json.loads(complete_path.read_text())["human_metrics"]["semantic_support"]["counts"] == {
        "uncertain": 1
    }


async def test_truncated_run_is_rejected_before_scoring_remaining_success() -> None:
    module = benchmark()
    run = await completed_run(repeats=2)
    payload = run.model_dump()
    payload["attempts"] = payload["attempts"][:1]
    with pytest.raises(ValidationError, match="plan"):
        module.BenchmarkRun.model_validate(payload)
    truncated = run.model_copy(update={"attempts": run.attempts[:1]})
    reviews = module.ReviewSet.model_validate(reviewed_data(run))
    with pytest.raises(ValidationError, match="plan"):
        module.score_run(truncated, reviews)


@pytest.mark.parametrize("removed_status", ["failed", "skipped"])
async def test_deleting_failed_or_skipped_rows_cannot_shrink_the_plan(removed_status: str) -> None:
    module = benchmark()
    run = await module.run_benchmark(
        module.FrozenSuite.model_validate(suite_data()),
        module.BenchmarkConfig(strategies=("direct",), repeats=3, max_observed_total_tokens=30),
        settings=Settings(_env_file=None),
        model_factory=lambda *_: FrozenModel(),
    )
    assert [attempt.status for attempt in run.attempts] == ["completed", "failed", "skipped"]
    payload = run.model_dump()
    payload["attempts"] = [a for a in payload["attempts"] if a["status"] != removed_status]
    with pytest.raises(ValidationError, match="plan"):
        module.BenchmarkRun.model_validate(payload)


async def test_different_ids_cannot_duplicate_case_strategy_repeat() -> None:
    module = benchmark()
    run = await completed_run(repeats=2)
    payload = run.model_dump()
    payload["attempts"][1] = dict(payload["attempts"][0], id="another-output-id")
    with pytest.raises(ValidationError, match="Duplicate.*combination"):
        module.BenchmarkRun.model_validate(payload)


async def test_frozen_case_plan_keeps_case_and_strategy_denominators() -> None:
    module = benchmark()
    data = suite_data()
    data["cases"].append(dict(data["cases"][0], id="c2", question="What remains unknown?"))
    run = await module.run_benchmark(
        module.FrozenSuite.model_validate(data),
        module.BenchmarkConfig(strategies=("direct", "agent"), repeats=2),
        settings=Settings(_env_file=None),
        model_factory=lambda *_: FrozenModel(),
    )
    assert run.planned_case_ids == ["c1", "c2"]
    report = module.score_run(run, module.ReviewSet(run_id=run.run_id, reviews=[]))
    assert report["planned_outputs"] == 8
    assert report["strategies"]["direct"]["planned_outputs"] == 4
    assert report["strategies"]["agent"]["planned_outputs"] == 4
    payload = run.model_dump()
    payload["attempts"] = [a for a in payload["attempts"] if a["case_id"] != "c2"]
    with pytest.raises(ValidationError, match="plan"):
        module.BenchmarkRun.model_validate(payload)
