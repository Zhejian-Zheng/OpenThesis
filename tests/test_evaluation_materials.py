"""Material preparation must preserve originals and never invent human judgements."""

import argparse
import importlib
import json
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from openthesis.benchmark import FrozenSuite, load_json
from tests.test_benchmark import completed_run


def materials() -> Any:
    return importlib.import_module("openthesis.evaluation_materials")


def plan_data() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "name": "Offline synthetic preparation fixture",
        "version": "fixture-v1",
        "papers": [
            {
                "id": "react",
                "group_id": "agents",
                "arxiv_id": "2210.03629v3",
                "title": "ReAct: Synergizing Reasoning and Acting in Language Models",
                "source_checked_at": "2026-12-01T15:00:00Z",
            }
        ],
        "cases": [
            {"id": "c1", "question": "What changes?", "paper_ids": ["react"], "split": "test"}
        ],
    }


async def test_prepare_keeps_cached_original_and_all_pages_but_selects_explicit_pages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = materials()
    cache = tmp_path / "cache"
    cache.mkdir()
    raw = b"%PDF-offline fixture, parser boundary supplied by test"
    (cache / "2210.03629v3.pdf").write_bytes(raw)

    async def parse(*args: Any, **kwargs: Any) -> list[tuple[int, str]]:
        return [
            (1, "The first page describes reasoning and acting."),
            (2, "The appendix contains evaluation conditions."),
        ]

    monkeypatch.setattr(module, "parse_pdf", parse)
    data = plan_data()
    data["papers"][0]["selected_pages"] = [2]
    output = tmp_path / "freeze"
    summary = await module.prepare_materials(
        module.MaterialPlan.model_validate(data), output, cache=cache
    )
    assert summary["ready_papers"] == 1
    assert (output / "originals/react.pdf").read_bytes() == raw
    suite = load_json(output / "suite.json", FrozenSuite)
    assert [page.page for page in suite.papers[0].pages] == [2]
    record = json.loads((output / "manifest.json").read_text())["papers"][0]
    assert record["snapshot_sha256"] == sha256(raw).hexdigest()
    assert record["parsed_pages"] == [1, 2]
    assert record["selected_pages"] == [2]
    assert record["material_scope"] == "selected_pages"
    assert record["training_rights"] == "unknown"
    assert record["attachments_status"] == "unverified"
    assert len(json.loads((output / "pages/react.json").read_text())["pages"]) == 2
    gold = json.loads((output / "gold-template.json").read_text())
    assert gold["review_status"] == "unreviewed"
    assert gold["cases"][0]["expected_facts"] == []
    with pytest.raises(ValueError, match="exists"):
        await module.prepare_materials(
            module.MaterialPlan.model_validate(data), output, cache=cache
        )
    assert (cache / "2210.03629v3.pdf").read_bytes() == raw


async def test_prepare_network_failure_is_incomplete_and_does_not_echo_provider_body(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    module = materials()

    async def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="private-upstream-body", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        result = await module.prepare_materials(
            module.MaterialPlan.model_validate(plan_data()),
            tmp_path / "freeze",
            http=http,
            request_interval=0,
        )
    manifest = (tmp_path / "freeze/manifest.json").read_text()
    assert result["complete"] is False
    assert result["ready_cases"] == 0
    assert "private-upstream-body" not in manifest + caplog.text
    assert not (tmp_path / "freeze/suite.json").exists()
    assert json.loads(manifest)["papers"][0]["diagnostic"] == "download_failed"


@pytest.mark.parametrize("identifier", ["2210.03629", "../reactv3", "https://evil.test/pdf"])
def test_plan_requires_exact_arxiv_version(identifier: str) -> None:
    data = plan_data()
    data["papers"][0]["arxiv_id"] = identifier
    with pytest.raises(ValidationError):
        materials().MaterialPlan.model_validate(data)


async def test_atomic_template_and_two_distinct_reviewers_keep_unreviewed_in_denominator() -> None:
    module = materials()
    run = await completed_run()
    template = module.atomic_review_template(run)
    assert len(template["targets"]) == 2  # one output and its one claim
    score = module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(template))
    assert score["complete"] is False
    assert score["metrics"]["semantic_support"]["planned_denominator"] == 1
    assert score["metrics"]["semantic_support"]["resolved_denominator"] == 0
    assert score["metrics"]["semantic_support"]["counts"] == {}
    for target in template["targets"]:
        labels = (
            {"omissions": "none", "appropriate_insufficiency": "not_applicable"}
            if target["scope"] == "output"
            else {
                "factual_correctness": "correct",
                "semantic_support": "supported",
                "condition_retention": "preserved",
                "severe_error": "no",
            }
        )
        target["reviews"] = [
            {
                "reviewer": name,
                "reviewed_at": datetime.now(UTC).isoformat(),
                "status": "reviewed",
                "labels": labels,
                "notes": "Checked frozen source.",
            }
            for name in ["reviewer-a", "reviewer-b"]
        ]
    score = module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(template))
    assert score["complete"] is True
    assert score["metrics"]["semantic_support"]["counts"] == {"supported": 1}
    duplicated = deepcopy(template)
    duplicated["targets"][0]["reviews"][1]["reviewer"] = " REVIEWER-A "
    with pytest.raises(ValueError, match="distinct"):
        module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(duplicated))
    stale = deepcopy(template)
    stale["targets"][1]["claim_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="binding"):
        module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(stale))
    missing = deepcopy(template)
    missing["targets"] = missing["targets"][:1]
    assert not module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(missing))[
        "complete"
    ]


async def test_disagreement_requires_third_person_adjudication_with_hash_binding() -> None:
    module = materials()
    run = await completed_run()
    template = module.atomic_review_template(run)
    claim = template["targets"][1]
    labels = {
        "factual_correctness": "correct",
        "semantic_support": "supported",
        "condition_retention": "preserved",
        "severe_error": "no",
    }
    claim["reviews"] = [
        {
            "reviewer": name,
            "reviewed_at": datetime.now(UTC).isoformat(),
            "status": "reviewed",
            "labels": dict(labels, semantic_support=support),
            "notes": "Source checked.",
        }
        for name, support in [("a", "supported"), ("b", "unsupported")]
    ]
    score = module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(template))
    assert score["disagreements"] == 1
    assert score["metrics"]["semantic_support"]["counts"] == {}
    claim["adjudication"] = {
        "reviewer": "arbiter",
        "reviewed_at": datetime.now(UTC).isoformat(),
        "labels": labels,
        "reason": "Resolved against frozen paragraph.",
        "target_sha256": module.fingerprint({k: claim[k] for k in module.BINDING_FIELDS}),
    }
    score = module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(template))
    assert score["metrics"]["semantic_support"]["counts"] == {"supported": 1}
    assert score["adjudicated_targets"] == 1
    claim["adjudication"]["reviewer"] = "a"
    with pytest.raises(ValueError, match="third"):
        module.score_atomic_reviews(run, module.AtomicReviewSet.model_validate(template))


def test_materials_cli_validates_plan_without_model_or_env(tmp_path: Path, capsys: Any) -> None:
    cli = importlib.import_module("openthesis.evaluation_materials_cli")
    parser = argparse.ArgumentParser()
    cli.add_materials_parser(parser.add_subparsers(dest="command", required=True))
    source = tmp_path / "plan.json"
    source.write_text(json.dumps(plan_data()))
    args = parser.parse_args(["evaluation-materials", "validate", "--plan", str(source)])
    assert cli.run_materials_cli(args) == 0
    assert json.loads(capsys.readouterr().out)["papers"] == 1
