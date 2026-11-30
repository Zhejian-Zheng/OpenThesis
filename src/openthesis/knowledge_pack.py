"""Deterministic import artifacts and explicitly scoped retrieval controls."""

import errno
import json
import os
import tempfile
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openthesis.guidance import (
    BUNDLE_PREAMBLE,
    KnowledgeCatalog,
    load_catalog,
    search_local_guidance,
)


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def verify_release(target: Path, payload: dict[str, bytes]) -> None:
    entries = list(target.rglob("*"))
    actual = {path.relative_to(target).as_posix() for path in entries if path.is_file()}
    if (
        actual != set(payload)
        or any(path.is_symlink() or not (path.is_file() or path.is_dir()) for path in entries)
        or any((target / name).read_bytes() != data for name, data in payload.items())
    ):
        raise ValueError("已有发布文件不一致；请核对，不覆盖原发布")


def default_guidance_controls() -> dict[str, Any]:
    return json.loads(files("openthesis").joinpath("knowledge_data/controls.json").read_bytes())


def build_pack(destination: Path, catalog: KnowledgeCatalog | None = None) -> dict[str, Any]:
    catalog = catalog or load_catalog()
    payload = {f"units/{unit.id}.md": catalog.render(unit).encode() for unit in catalog.units}
    payload["sources.json"] = json_bytes([source.model_dump() for source in catalog.sources])
    payload["OpenThesis学术知识库.md"] = (
        BUNDLE_PREAMBLE
        + "\n\n---OPENTHESIS-UNIT---\n\n".join(catalog.render(u) for u in catalog.units)
    ).encode()
    manifest = {
        "schema_version": 1,
        "catalog_version": catalog.version,
        "scope": catalog.scope,
        "unit_count": len(catalog.units),
        "source_count": len(catalog.sources),
        "human_reviewed": False,
        "files": {name: sha256(data).hexdigest() for name, data in sorted(payload.items())},
    }
    payload["manifest.json"] = json_bytes(manifest)
    release = "v-" + catalog.version[:16]
    result = {
        "release": release,
        "catalog_version": catalog.version,
        "unit_count": len(catalog.units),
        "source_count": len(catalog.sources),
    }
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / release
    if target.exists():
        verify_release(target, payload)
    else:
        with tempfile.TemporaryDirectory(prefix=".knowledge-", dir=destination) as temporary:
            stage = Path(temporary) / "release"
            stage.mkdir()
            for name, data in payload.items():
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            try:
                stage.rename(target)
            except OSError as exc:
                if exc.errno not in {errno.EEXIST, errno.ENOTEMPTY}:
                    raise
                verify_release(target, payload)
    temporary_active: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination, prefix=".active-", delete=False
        ) as active:
            temporary_active = Path(active.name)
            active.write(json_bytes(result))
        os.replace(temporary_active, destination / "active.json")
    finally:
        if temporary_active is not None:
            temporary_active.unlink(missing_ok=True)
    return result


class GuidanceCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    query: str = Field(min_length=1, max_length=250)
    expected_ids: list[str] = Field(max_length=10)


class GuidanceSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    cases: list[GuidanceCase] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_ids(self) -> "GuidanceSuite":
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("评测问题 ID 必须唯一")
        return self


def evaluate_guidance(catalog: KnowledgeCatalog, suite: dict[str, Any]) -> dict[str, Any]:
    controls = GuidanceSuite.model_validate(suite)
    known = {unit.id for unit in catalog.units}
    rows = []
    positives = negatives = negative_passes = 0
    recalls = reciprocal = 0.0
    for case in controls.cases:
        expected = set(case.expected_ids)
        if not expected <= known:
            raise ValueError("评测预期包含未知知识单元")
        actual = [unit.id for unit in search_local_guidance(catalog, case.query)]
        if expected:
            positives += 1
            recalls += len(expected & set(actual)) / len(expected)
            reciprocal += next(
                (1 / rank for rank, key in enumerate(actual, 1) if key in expected), 0
            )
        else:
            negatives += 1
            negative_passes += int(not actual)
        rows.append(
            {
                "id": case.id,
                "query": case.query,
                "expected_ids": case.expected_ids,
                "actual_ids": actual,
                "expectation_met": bool(expected & set(actual)) if expected else not actual,
            }
        )
    return {
        "schema_version": 1,
        "scope": "local_retrieval_controls",
        "label_source": "author_defined_controls_not_human_gold",
        "model_called": False,
        "dify_called": False,
        "semantic_support_measured": False,
        "catalog_version": catalog.version,
        "case_count": len(rows),
        "positive_count": positives,
        "negative_count": negatives,
        "recall_at_3": recalls / positives if positives else None,
        "mrr_at_3": reciprocal / positives if positives else None,
        "negative_zero_hit_rate": negative_passes / negatives if negatives else None,
        "expectations_failed": sum(not row["expectation_met"] for row in rows),
        "cases": rows,
    }
