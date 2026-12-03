"""Opt-in local model-input captures; no training approval is inferred here."""

import json
import os
import tempfile
from datetime import UTC, datetime
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from openthesis.domain import Evidence, Report

MAX_CAPTURE_BYTES = 20_000_000


def content_sha256(value: Any) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def parser_version(distribution: str) -> str:
    try:
        return f"{distribution}:{version(distribution)}"
    except PackageNotFoundError:
        return "unknown"


def visible_model_input(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Exclude provider reasoning records, while preserving ordinary visible messages."""
    return json.loads(json.dumps([item for item in items if item.get("type") != "reasoning"]))


def build_capture(
    model_input: dict[str, Any], report: Report, evidence: list[Evidence]
) -> dict[str, Any]:
    from openthesis.research.reporting import ReportDraft

    return {
        "model_input": model_input,
        "draft": ReportDraft(
            summary=report.summary,
            coverage=report.coverage,
            claims=[
                {
                    "statement": claim.statement,
                    "citations": claim.citations,
                    "kind": claim.kind,
                    "limitations": claim.limitations,
                }
                for claim in report.claims
            ],
            limitations=report.limitations,
            open_questions=report.open_questions,
            decision=report.decision,
            abstention_reason=report.abstention_reason,
        ).model_dump(mode="json"),
        "evidence": [page.model_dump(mode="json") for page in evidence],
        "parser_versions": {page.id: page.parser_version or "unknown" for page in evidence},
    }


def write_capture(directory: Path, payload: dict[str, Any]) -> Path:
    """Publish a private local capture after its corresponding live report was committed."""
    if payload["mode"] != "live" or payload["status"] not in {"completed", "partial"}:
        raise ValueError("Only successful live outcomes can be captured")
    payload = {**payload, "schema_version": 1, "captured_at": datetime.now(UTC).isoformat()}
    payload["report_sha256"] = content_sha256(payload["report"])
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if len(text.encode()) > MAX_CAPTURE_BYTES:
        raise ValueError("Training capture exceeds 20 MB")
    directory.mkdir(parents=True, exist_ok=True)
    identifier = sha256(payload["task_id"].encode()).hexdigest()[:16]
    destination = directory / f"{identifier}-{payload['report_sha256'][:16]}.json"
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory, prefix=".capture-", delete=False
        ) as output:
            temporary = Path(output.name)
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination
