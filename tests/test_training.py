import argparse
import json
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from openthesis.training import (
    Candidate,
    TrainingGateError,
    approve_candidate,
    candidate_from_capture,
    canonical_family,
    export_candidates,
    revise_candidate,
    synthetic_candidate,
    validate_candidate,
    withdraw_candidate,
    write_candidate,
)
from openthesis.training_cli import add_training_parser, run_training

SCHOLARLY_URL_PAIRS = [
    (
        "https://openreview.net/forum?id=WE_vluYUL-X",
        "https://openreview.net/pdf?id=%57E_vluYUL-X",
    ),
    (
        "https://aclanthology.org/2023.emnlp-main.1/",
        "https://aclanthology.org/2023.emnlp-main.1.pdf",
    ),
    (
        "https://proceedings.mlr.press/v202/le23a.html",
        "https://proceedings.mlr.press/v202/le23a/le23a.pdf",
    ),
]


def approved(identifier="sample", family="2401.12345v1", split="train"):
    candidate = synthetic_candidate(identifier)
    data = candidate.model_dump(mode="json")
    data["split"] = split
    for item in data["evidence"]:
        item["paper_id"] = family
        item["source_url"] = "https://arxiv.org/abs/" + family
        item["snapshot_sha256"] = sha256(family.encode()).hexdigest()
    candidate = Candidate.model_validate(data)
    return approve_candidate(
        candidate,
        reviewer="Researcher Example",
        decision="approved",
        rubric_version="pilot-1",
        allowed_for_training=True,
        rights_basis="Original synthetic content; explicit local test permission",
    )


def cli(arguments):
    parser = argparse.ArgumentParser()
    add_training_parser(parser.add_subparsers(dest="command"))
    return run_training(parser.parse_args(["training", *arguments]))


def save(path, candidate):
    path.write_text(candidate.model_dump_json(indent=2), encoding="utf-8")
    return str(path)


def test_export_only_approved_training_messages_and_separate_holdouts(tmp_path):
    train = approved()
    dev = approved("dev", "2401.54321", "dev")
    test = approved("test", "2401.98765", "test")
    result = export_candidates([train, dev, test], tmp_path / "release")
    assert result["counts"] == {"train": 1, "dev": 1, "test": 1}
    release = tmp_path / "release"
    row = json.loads((release / "train.jsonl").read_text())
    assert set(row) == {"messages"}
    assert [message["role"] for message in row["messages"]] == ["system", "user", "assistant"]
    assert "Researcher Example" not in json.dumps(row)
    assert json.loads(row["messages"][-1]["content"])["claims"][0]["citations"]
    assert "messages" not in json.loads((release / "dev.jsonl").read_text())
    assert "messages" not in json.loads((release / "test.jsonl").read_text())
    manifest = json.loads((release / "manifest.json").read_text())
    assert manifest["schema_version"] == 1
    assert manifest["contains_synthetic"] is True
    assert manifest["candidates"][0]["rights"]["allowed_for_redistribution"] is None
    for name, digest in manifest["files"].items():
        assert sha256((release / name).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(
    "change,code",
    [
        ("unreviewed", "review_required"),
        ("rights", "training_rights"),
        ("text", "evidence_hash"),
        ("span", "citation_invalid"),
        ("target", "stale_review"),
        ("input", "stale_review"),
        ("withdrawn", "withdrawn"),
    ],
)
def test_export_revalidates_hand_edited_candidates(tmp_path, change, code):
    candidate = approved()
    data = candidate.model_dump(mode="json")
    if change == "unreviewed":
        data["reviews"] = []
    elif change == "rights":
        data["rights"]["allowed_for_training"] = None
    elif change == "text":
        data["evidence"][0]["text"] += " tampered"
    elif change == "span":
        data["target"]["claims"][0]["citations"][0]["end"] = 100000
    elif change == "target":
        data["target"]["claims"][0]["statement"] = "Unsupported revised assertion"
    elif change == "input":
        data["request"]["topic"] = "Edited question"
    else:
        data["withdrawal"] = {
            "reviewer": "owner",
            "reason": "source withdrawn",
            "at": "2026-12-01T00:00:00Z",
        }
    candidate = Candidate.model_validate(data)
    assert code in validate_candidate(candidate)
    with pytest.raises(TrainingGateError):
        export_candidates([candidate], tmp_path / "release")
    assert not (tmp_path / "release").exists()


def test_revision_preserves_prior_target_and_requires_new_explicit_review():
    candidate = approved()
    target = candidate.target.model_copy(deep=True)
    target.claims[0].statement = "A corrected synthetic conclusion"
    target.summary = "A corrected synthetic conclusion"
    revised = revise_candidate(candidate, target)
    assert revised.history[-1]["target"] == candidate.target.model_dump(mode="json")
    assert revised.reviews == candidate.reviews
    assert "stale_review" in validate_candidate(revised)
    with pytest.raises(ValueError):
        approve_candidate(revised, reviewer=" ", decision="approved", rubric_version="v1")
    reviewed = approve_candidate(
        revised, reviewer="Second reviewer", decision="approved", rubric_version="v2"
    )
    assert validate_candidate(reviewed) == []
    assert "withdrawn" in validate_candidate(
        withdraw_candidate(reviewed, reviewer="owner", reason="Permission revoked")
    )


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://arxiv.org/pdf/2401.12345v3.pdf", "arxiv:2401.12345"),
        ("arXiv:hep-th/9901001v2", "arxiv:hep-th/9901001"),
        ("https://doi.org/10.1000/ABC", "doi:10.1000/abc"),
        ("doi:10.1000/abc", "doi:10.1000/abc"),
        ("upload-" + "a" * 64, "sha256:" + "a" * 64),
    ],
)
def test_paper_identity_normalizes_versions_and_identifiers(value, expected):
    assert canonical_family(value) == expected


def test_compare_task_connects_paper_families_across_splits(tmp_path):
    train = approved("a", "2401.11111", "train")
    comparison = approved("comparison", "2401.11111v2", "train")
    second = comparison.evidence[0].model_copy(
        update={
            "id": "second-evidence",
            "paper_id": "2401.22222",
            "source_url": "https://arxiv.org/abs/2401.22222",
        }
    )
    comparison = comparison.model_copy(update={"evidence": [*comparison.evidence, second]})
    comparison.parser_versions[second.id] = "synthetic-v1"
    comparison = approve_candidate(
        comparison, reviewer="Reviewer", decision="approved", rubric_version="v1"
    )
    heldout = approved("heldout", "2401.22222v3", "test")
    with pytest.raises(TrainingGateError, match="split_leakage"):
        export_candidates([train, comparison, heldout], tmp_path / "release")


def test_snapshot_alias_connects_doi_arxiv_and_upload(tmp_path):
    train = approved("a", "2401.11111", "train")
    heldout = approved("b", "doi:10.1000/abc", "test")
    heldout.evidence[0].snapshot_sha256 = train.evidence[0].snapshot_sha256
    heldout = approve_candidate(
        heldout, reviewer="Reviewer", decision="approved", rubric_version="v1"
    )
    with pytest.raises(TrainingGateError, match="split_leakage"):
        export_candidates([train, heldout], tmp_path / "release")


def test_failed_export_preserves_existing_release(tmp_path):
    destination = tmp_path / "release"
    export_candidates([approved()], destination)
    original = {file.name: file.read_bytes() for file in destination.iterdir()}
    with pytest.raises(TrainingGateError):
        export_candidates([synthetic_candidate()], destination)
    assert {file.name: file.read_bytes() for file in destination.iterdir()} == original


def test_cli_empty_invalid_and_gate_exit_codes_and_no_source_stdout(tmp_path, capsys):
    source = tmp_path / "candidate.json"
    candidate = synthetic_candidate()
    save(source, candidate)
    assert cli(["validate", str(source)]) == 1
    assert cli(["export", "--output", str(tmp_path / "empty")]) == 3
    assert cli(["collect", "--capture", str(source), "--output", str(tmp_path / "new")]) == 2
    assert cli(["export", str(source), "--output", str(tmp_path / "blocked")]) == 1
    assert candidate.evidence[0].text not in capsys.readouterr().out


def test_cli_demo_is_unreviewed_and_review_requires_explicit_reviewer(tmp_path):
    demo = tmp_path / "demo.json"
    assert cli(["demo", "--output", str(demo)]) == 0
    candidate = Candidate.model_validate_json(demo.read_text())
    assert candidate.origin == "synthetic"
    assert candidate.reviews == []
    with pytest.raises(SystemExit):
        cli(["review", str(demo), "--decision", "approved", "--output", str(tmp_path / "x")])
    reviewed = tmp_path / "reviewed.json"
    assert (
        cli(
            [
                "review",
                str(demo),
                "--reviewer",
                "Test Reviewer",
                "--decision",
                "approved",
                "--rubric",
                "synthetic-smoke",
                "--allow-training",
                "--rights-basis",
                "Synthetic only",
                "--output",
                str(reviewed),
            ]
        )
        == 0
    )
    assert cli(["export", str(reviewed), "--output", str(tmp_path / "release")]) == 0


def test_cli_refuses_same_path_and_symlinks_and_oversize_input(tmp_path, capsys):
    source = tmp_path / "candidate.json"
    original = synthetic_candidate().model_dump_json()
    source.write_text(original)
    assert (
        cli(
            [
                "review",
                str(source),
                "--reviewer",
                "Reviewer",
                "--decision",
                "rejected",
                "--rubric",
                "v1",
                "--output",
                str(source),
            ]
        )
        == 2
    )
    assert source.read_text() == original
    alias = tmp_path / "alias.json"
    alias.symlink_to(source)
    assert cli(["validate", str(alias)]) == 2
    oversized = tmp_path / "big.json"
    with oversized.open("wb") as stream:
        stream.truncate(20_000_001)
    assert cli(["validate", str(oversized)]) == 2
    assert original not in capsys.readouterr().out


def capture():
    candidate = synthetic_candidate()
    report = candidate.report
    return {
        "schema_version": 1,
        "task_id": "live-task",
        "mode": "live",
        "status": "partial",
        "request": candidate.request.model_dump(mode="json"),
        "report": report.model_dump(mode="json"),
        "report_sha256": sha256(
            json.dumps(
                report.model_dump(mode="json"),
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
        "draft": candidate.target.model_dump(mode="json"),
        "evidence": [item.model_dump(mode="json") for item in candidate.evidence],
        "parser_versions": {"pypdf": "test-version"},
        "model_input": {
            "instructions": "Generate a report",
            "input": [{"role": "user", "content": "Input"}],
            "tools": [],
            "output_schema": {},
            "phase": "finalization",
            "model": "test-model",
        },
        "captured_at": "2026-12-01T00:00:00Z",
    }


def test_legacy_capture_hash_remains_bound_to_original_serialized_report():
    from openthesis.training import content_hash

    captured = capture()
    for key in ("decision", "abstention_reason"):
        captured["report"].pop(key)
        captured["draft"].pop(key)
    captured["report_sha256"] = content_hash(captured["report"])
    candidate = candidate_from_capture(captured)
    assert candidate.report.decision == "answer"
    assert candidate.capture["report"] == captured["report"]
    assert "capture_invalid" not in validate_candidate(candidate)
    captured["report"]["summary"] = "tampered"
    with pytest.raises(ValueError, match="fingerprint"):
        candidate_from_capture(captured)


def test_legacy_approved_candidate_keeps_review_binding_for_unchanged_defaults(tmp_path):
    from openthesis.training import content_hash

    data = approved().model_dump(mode="json")
    for key in ("structured_reading", "subquestions", "source_scope", "semantic_review"):
        data["request"].pop(key)
    for key in ("report", "target"):
        data[key].pop("decision")
        data[key].pop("abstention_reason")
    original = {key: value for key, value in data.items() if key not in {"reviews", "withdrawal"}}
    data["reviews"][-1]["content_sha256"] = content_hash(original)
    candidate = Candidate.model_validate(data)
    assert validate_candidate(candidate) == []
    export_candidates([candidate], tmp_path / "legacy-release")
    changed = candidate.model_copy(deep=True)
    changed.request.semantic_review = True
    assert "stale_review" in validate_candidate(changed)


def test_collect_requires_live_successful_hash_bound_capture(tmp_path):
    captured = capture()
    candidate = candidate_from_capture(captured)
    assert candidate.task_id == "live-task"
    assert candidate.origin == "live_capture"
    assert candidate.capture["model_input"]["model"] == "test-model"
    assert candidate.reviews == []
    for field, value in [("mode", "demo"), ("status", "failed"), ("report_sha256", "a" * 64)]:
        modified = {**captured, field: value}
        with pytest.raises(ValueError):
            candidate_from_capture(modified)
    source = tmp_path / "capture.json"
    source.write_text(json.dumps(captured))
    assert cli(["collect", "--capture", str(source), "--output", str(tmp_path / "candidate")]) == 0


def test_review_rejects_unbound_summary_and_unknown_parser():
    candidate = approved()
    candidate.target.summary = "A summary that is not supported by the target claims"
    with pytest.raises(TrainingGateError, match="summary_unbound"):
        approve_candidate(candidate, reviewer="Reviewer", decision="approved", rubric_version="v1")
    candidate = synthetic_candidate()
    candidate.parser_versions = {candidate.evidence[0].id: "unknown"}
    assert "parser_version_required" in validate_candidate(candidate)


def test_collect_uses_page_parser_versions_and_needs_review_before_export(tmp_path):
    captured = capture()
    captured["parser_versions"] = {captured["evidence"][0]["id"]: "synthetic:1"}
    candidate = candidate_from_capture(captured)
    candidate = approve_candidate(
        candidate,
        reviewer="Reviewer",
        decision="approved",
        rubric_version="pilot-1",
        allowed_for_training=True,
        rights_basis="Synthetic local fixture permission",
    )
    assert export_candidates([candidate], tmp_path / "release")["counts"]["train"] == 1


def test_no_release_becomes_visible_when_a_file_write_fails(tmp_path, monkeypatch):
    original = type(tmp_path).write_bytes

    def fail_on_second_file(path, data):
        if path.name == "dev.jsonl":
            raise OSError("injected disk failure")
        return original(path, data)

    monkeypatch.setattr(type(tmp_path), "write_bytes", fail_on_second_file)
    with pytest.raises(OSError):
        export_candidates([approved()], tmp_path / "release")
    assert not (tmp_path / "release").exists()
    assert not list(tmp_path.glob(".training-*"))


def test_review_timestamps_require_timezone():
    candidate = approved()
    data = candidate.model_dump(mode="json")
    data["reviews"][0]["at"] = "yesterday"
    with pytest.raises(ValueError):
        Candidate.model_validate(data)
    data["reviews"][0]["at"] = "2026-12-01T00:00:00"
    with pytest.raises(ValueError):
        Candidate.model_validate(data)
    data["reviews"][0]["at"] = datetime.now(UTC).isoformat()
    assert Candidate.model_validate(data).reviews


def test_history_edit_invalidates_review():
    original = approved()
    revised = revise_candidate(original, original.target)
    revised = approve_candidate(
        revised, reviewer="Reviewer", decision="approved", rubric_version="v2"
    )
    revised.history[0]["request"]["topic"] = "Tampered historical input"
    assert "stale_review" in validate_candidate(revised)


def test_live_source_changes_require_explicit_revision_history():
    captured = capture()
    captured["parser_versions"] = {captured["evidence"][0]["id"]: "synthetic:1"}
    original = candidate_from_capture(captured)
    edited = original.model_copy(deep=True)
    edited.request.topic = "A newly corrected question"
    assert "capture_source_changed" in validate_candidate(edited)
    revised = revise_candidate(original, original.target)
    revised.request.topic = "A newly corrected question"
    reviewed = approve_candidate(
        revised,
        reviewer="Reviewer",
        decision="approved",
        rubric_version="pilot-1",
        allowed_for_training=True,
        rights_basis="Synthetic local fixture permission",
    )
    assert validate_candidate(reviewed) == []


def test_holdout_only_export_is_empty_and_does_not_publish(tmp_path):
    heldout = approved("dev", "2401.54321", "dev")
    result = export_candidates([heldout], tmp_path / "release")
    assert result["status"] == "empty"
    assert not (tmp_path / "release").exists()
    source = tmp_path / "dev.json"
    save(source, heldout)
    assert cli(["export", str(source), "--output", str(tmp_path / "release")]) == 3


def test_validate_rejects_duplicate_candidates_and_missing_page_parser_version(tmp_path):
    candidate = approved()
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    save(first, candidate)
    save(second, candidate)
    assert cli(["validate", str(first), str(second)]) == 1
    candidate.parser_versions = {"unrelated-page": "synthetic-v1"}
    assert "parser_version_required" in validate_candidate(candidate)


def test_candidate_writer_does_not_publish_file_that_cannot_be_read(tmp_path):
    candidate = synthetic_candidate()
    candidate.history = [{"large_note": "x" * 20_000_000}]
    with pytest.raises(ValueError):
        write_candidate(candidate, tmp_path / "oversized.json")
    assert not (tmp_path / "oversized.json").exists()


def test_semantic_approval_and_training_permission_are_separate():
    candidate = approve_candidate(
        synthetic_candidate(), reviewer="Reviewer", decision="approved", rubric_version="v1"
    )
    assert candidate.reviews[-1].decision == "approved"
    assert validate_candidate(candidate) == ["training_rights"]


def test_root_capture_writer_output_collects_without_shape_translation(tmp_path):
    from openthesis.capture import write_capture

    payload = capture()
    payload["parser_versions"] = {payload["evidence"][0]["id"]: "synthetic:1"}
    payload["report_sha256"] = "deliberately-replaced-by-writer"
    source = write_capture(tmp_path / "captures", payload)
    destination = tmp_path / "candidate.json"
    assert cli(["collect", "--capture", str(source), "--output", str(destination)]) == 0
    candidate = Candidate.model_validate_json(destination.read_text())
    assert candidate.task_id == payload["task_id"]
    assert (
        candidate.capture["report_sha256"]
        == sha256(
            json.dumps(
                payload["report"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
    )
    assert validate_candidate(candidate) == ["review_required", "training_rights"]


def scholarly_capture_candidate(url: str, source_url: str) -> Candidate:
    from openthesis.research.documents import paper_from_url

    payload = capture()
    payload["request"]["paper_urls"] = [url]
    evidence = payload["evidence"][0]
    evidence["paper_id"] = paper_from_url(url).id
    evidence["source_url"] = source_url
    evidence["snapshot_sha256"] = sha256(url.encode()).hexdigest()
    payload["parser_versions"] = {evidence["id"]: "synthetic:1"}
    return candidate_from_capture(payload)


@pytest.mark.parametrize("url,alternate", SCHOLARLY_URL_PAIRS)
def test_supported_scholarly_capture_exports_with_normalized_family(tmp_path, url, alternate):
    candidate = scholarly_capture_candidate(url, alternate)
    assert canonical_family(url) == canonical_family(alternate)
    assert canonical_family(candidate.evidence[0].paper_id) == canonical_family(url)
    candidate = approve_candidate(
        candidate,
        reviewer="Synthetic fixture reviewer",
        decision="approved",
        rubric_version="fixture-1",
        allowed_for_training=True,
        rights_basis="Synthetic local test fixture; no actual paper content",
    )
    assert export_candidates([candidate], tmp_path / "release")["counts"]["train"] == 1


@pytest.mark.parametrize("url,alternate", SCHOLARLY_URL_PAIRS)
def test_uncited_scholarly_comparison_input_blocks_cross_split(tmp_path, url, alternate):
    comparison = approved("comparison", "2401.11111", "train")
    # No evidence page from this second input: its identity must still connect splits.
    comparison.request.paper_urls = [url]
    comparison = approve_candidate(
        comparison,
        reviewer="Synthetic fixture reviewer",
        decision="approved",
        rubric_version="fixture-1",
    )
    heldout = scholarly_capture_candidate(alternate, alternate)
    heldout.split = "test"
    heldout = approve_candidate(
        heldout,
        reviewer="Synthetic fixture reviewer",
        decision="approved",
        rubric_version="fixture-1",
        allowed_for_training=True,
        rights_basis="Synthetic local test fixture; no actual paper content",
    )
    with pytest.raises(TrainingGateError, match="split_leakage"):
        export_candidates([comparison, heldout], tmp_path / "release")
    assert not (tmp_path / "release").exists()


@pytest.mark.parametrize(
    "upper,lower",
    [
        ("https://openreview.net/forum?id=AbCd", "https://openreview.net/forum?id=abcd"),
        ("https://aclanthology.org/P23-1001/", "https://aclanthology.org/p23-1001/"),
        (
            "https://proceedings.mlr.press/v202/Le23a.html",
            "https://proceedings.mlr.press/v202/le23a.html",
        ),
    ],
)
def test_scholarly_family_preserves_case_sensitive_source_identity(upper, lower):
    assert canonical_family(upper) != canonical_family(lower)


@pytest.mark.parametrize(
    "url",
    [
        "https://openreview.net/forum?id=abc&id=def",
        "https://openreview.net/forum?id=abc&tracking=1",
        "https://aclanthology.org/2023.emnlp-main.1/?tracking=1",
        "https://proceedings.mlr.press/v202/le23a.html?tracking=1",
    ],
)
def test_scholarly_family_rejects_ambiguous_or_unsupported_queries(url):
    with pytest.raises(ValueError):
        canonical_family(url)
