import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from openthesis.__main__ import run_cli
from openthesis.guidance import load_catalog
from openthesis.knowledge_pack import build_pack, evaluate_guidance


def test_pack_is_deterministic_and_all_documents_have_sources(tmp_path):
    first = build_pack(tmp_path)
    active = (tmp_path / "active.json").read_bytes()
    second = build_pack(tmp_path)
    assert first == second and active == (tmp_path / "active.json").read_bytes()
    release = tmp_path / first["release"]
    manifest = json.loads((release / "manifest.json").read_text())
    assert len(list((release / "units").glob("*.md"))) == len(load_catalog().units)
    assert len(manifest["files"]) >= 18
    assert "原文证据" in (release / "OpenThesis学术知识库.md").read_text()


def test_failed_build_keeps_active_release(tmp_path):
    original = build_pack(tmp_path)
    active = (tmp_path / "active.json").read_bytes()
    target = tmp_path / original["release"] / "units" / "core-contribution.md"
    target.write_text("corrupted")
    with pytest.raises(ValueError, match="发布"):
        build_pack(tmp_path)
    assert (tmp_path / "active.json").read_bytes() == active


def test_knowledge_cli_works_without_model_or_database_configuration(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENTHESIS_MODE", "invalid")
    assert run_cli(["knowledge", "build", "--output", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["unit_count"] >= 16
    assert run_cli(["knowledge", "search", "--query", "如何核查证据支持关系"]) == 0
    assert "evidence-relations" in capsys.readouterr().out


def test_controls_report_scope_and_invalid_expected_unit():
    suite = {
        "schema_version": 1,
        "cases": [
            {"id": "positive", "query": "核心论点", "expected_ids": ["core-contribution"]},
            {"id": "negative", "query": "台风天气预报", "expected_ids": []},
        ],
    }
    result = evaluate_guidance(load_catalog(), suite)
    assert result["case_count"] == 2 and result["expectations_failed"] == 0
    assert result["scope"] == "local_retrieval_controls" and not result["model_called"]
    suite["cases"][0]["expected_ids"] = ["invented-unit"]
    with pytest.raises(ValueError):
        evaluate_guidance(load_catalog(), suite)


def test_release_rejects_files_not_in_manifest(tmp_path):
    release = build_pack(tmp_path)
    (tmp_path / release["release"] / "units" / "stale.md").write_text("unregistered content")
    with pytest.raises(ValueError, match="发布"):
        build_pack(tmp_path)


def test_same_release_concurrent_publish_is_idempotent(tmp_path, monkeypatch):
    barrier = Barrier(2)
    rename = Path.rename

    def synchronized_rename(path, target):
        if path.name == "release":
            barrier.wait(timeout=5)
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", synchronized_rename)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(build_pack, tmp_path) for _ in range(2)]
        results = [future.result() for future in futures]
    assert results[0] == results[1]


def test_installed_default_controls_are_independent_of_cwd(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert run_cli(["knowledge", "evaluate"]) == 0
    assert json.loads(capsys.readouterr().out)["case_count"] == 50
