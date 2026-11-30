import json
import os
import subprocess
import sys

import pytest

from openthesis.__main__ import run_cli


def test_doctor_is_read_only_and_redacts_credentials(monkeypatch, capsys):
    monkeypatch.setenv("OPENTHESIS_OPENAI_API_KEY", "private-test-key")
    monkeypatch.setenv(
        "OPENTHESIS_DATABASE_URL", "postgresql+asyncpg://private-user:private-password@host/db"
    )
    assert run_cli(["doctor"]) == 0
    output = capsys.readouterr().out
    assert "private-test-key" not in output
    assert "private-password" not in output
    assert "private-user" not in output
    assert json.loads(output)["live_model_ready"] is True


def test_evaluate_cli_has_nonzero_exit_for_incorrect_expectations(tmp_path, capsys):
    source = tmp_path / "suite.json"
    source.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "failing",
                "cases": [
                    {
                        "id": "missing-source",
                        "expected_provenance_valid": True,
                        "report": {
                            "summary": "Unknown",
                            "claims": [
                                {
                                    "statement": "Unknown",
                                    "evidence_ids": ["missing"],
                                    "supporting_quotes": ["A complete source sentence."],
                                }
                            ],
                        },
                        "evidence": [],
                    }
                ],
            }
        )
    )
    output = tmp_path / "report.json"
    assert run_cli(["evaluate", str(source), "--output", str(output)]) == 1
    assert json.loads(output.read_text())["expectations_failed"] == 1


def test_evaluation_output_cannot_replace_its_input(tmp_path, capsys):
    source = tmp_path / "suite.json"
    original = json.dumps(
        {
            "name": "original input",
            "cases": [
                {
                    "id": "unknown",
                    "expected_provenance_valid": False,
                    "report": {
                        "summary": "Unknown",
                        "claims": [
                            {
                                "statement": "Unknown",
                                "evidence_ids": ["missing"],
                                "supporting_quotes": ["A complete source sentence."],
                            }
                        ],
                    },
                    "evidence": [],
                }
            ],
        }
    )
    source.write_text(original)
    assert run_cli(["evaluate", str(source), "--output", str(source)]) == 2
    assert source.read_text() == original


def test_doctor_invalid_configuration_does_not_echo_input(monkeypatch, capsys):
    monkeypatch.setenv("OPENTHESIS_MODE", "private-value-that-must-not-be-printed")
    assert run_cli(["doctor"]) == 2
    assert "private-value-that-must-not-be-printed" not in capsys.readouterr().out


def test_help_does_not_launch_a_server(capsys):
    with pytest.raises(SystemExit) as result:
        run_cli(["--help"])
    assert result.value.code == 0
    assert "check-sources" in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [[], ["serve"]])
def test_invalid_serve_configuration_never_prints_credentials(arguments):
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENTHESIS_")}
    env.update(
        OPENTHESIS_OPENAI_API_KEY="private-openai-key",
        OPENTHESIS_KNOWLEDGE_BACKEND="dify",
        OPENTHESIS_DIFY_API_KEY="private-dify-key",
        OPENTHESIS_DIFY_BASE_URL="",
        OPENTHESIS_DIFY_DATASET_ID="",
    )
    result = subprocess.run(
        [sys.executable, "-m", "openthesis", *arguments],
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 2
    assert "private-openai-key" not in result.stdout + result.stderr
    assert "private-dify-key" not in result.stdout + result.stderr


def test_doctor_lists_a_missing_model(monkeypatch, capsys):
    monkeypatch.setenv("OPENTHESIS_OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("OPENTHESIS_MODEL", " ")
    assert run_cli(["doctor", "--require-live"]) == 1
    assert json.loads(capsys.readouterr().out)["missing_for_live"] == ["OPENTHESIS_MODEL"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO is a POSIX file type")
def test_evaluate_rejects_fifo_without_blocking(tmp_path):
    source = tmp_path / "input.fifo"
    os.mkfifo(source)
    result = subprocess.run(
        [sys.executable, "-m", "openthesis", "evaluate", str(source)],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 2


@pytest.mark.parametrize(
    "setting,field",
    [("OPENTHESIS_DATABASE_URL", "database_url"), ("OPENTHESIS_DIFY_BASE_URL", "dify_base_url")],
)
def test_doctor_only_reports_safe_invalid_field_names(monkeypatch, capsys, setting, field):
    monkeypatch.setenv(setting, "invalid-private-config-value")
    assert run_cli(["doctor"]) == 2
    output = capsys.readouterr().out
    assert json.loads(output)["invalid_fields"] == [field]
    assert "invalid-private-config-value" not in output
