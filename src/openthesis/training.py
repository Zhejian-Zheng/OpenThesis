"""Local, content-bound training preparation. No training or network operations."""

import json
import os
import re
import shutil
import stat
import tempfile
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from openthesis.domain import (
    Evidence,
    Report,
    ReportValidationError,
    ResearchError,
    ResearchRequest,
    Text,
)
from openthesis.research.documents import paper_from_url
from openthesis.research.reporting import CitationLedger, ReportDraft, materialize_report

MAX_INPUT_BYTES = 20_000_000
FORMAT_VERSION = "openthesis_report_text_v1"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(value: Any) -> str:
    return sha256(canonical_json(value).encode()).hexdigest()


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _review_projection(value: dict[str, Any]) -> dict[str, Any]:
    """Keep v1 approval hashes stable for additive, behavior-preserving defaults only."""
    projected = json.loads(canonical_json(value))
    request = projected.get("request", {})
    for key, default in {
        "structured_reading": False,
        "subquestions": [],
        "source_scope": "open",
        "semantic_review": False,
    }.items():
        if request.get(key) == default:
            request.pop(key, None)
    for key in ("report", "target", "draft"):
        report = projected.get(key)
        if (
            isinstance(report, dict)
            and report.get("decision", "answer") == "answer"
            and not report.get("abstention_reason", "")
        ):
            report.pop("decision", None)
            report.pop("abstention_reason", None)
    if isinstance(projected.get("capture"), dict):
        projected["capture"] = _review_projection(projected["capture"])
    return projected


class Rights(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed_for_training: bool | None = None
    allowed_for_redistribution: bool | None = None
    basis: str = ""
    scope: Literal["all_candidate_content"] = "all_candidate_content"


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer: Text
    decision: Literal["approved", "rejected"]
    rubric_version: Text
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    at: AwareDatetime
    notes: str = ""


class Withdrawal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer: Text
    reason: Text
    at: AwareDatetime


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    id: Text
    origin: Literal["live_capture", "expert", "synthetic"]
    task_id: str = ""
    request: ResearchRequest
    report: Report
    target: ReportDraft
    evidence: list[Evidence] = Field(min_length=1, max_length=1000)
    parser_versions: dict[str, str]
    # Additional known DOI/arXiv/upload aliases, keyed by evidence paper_id.
    paper_aliases: dict[str, list[str]] = Field(default_factory=dict)
    capture: dict[str, Any] | None = None
    split: Literal["train", "dev", "test"] = "train"
    rights: Rights = Field(default_factory=Rights)
    revision: int = Field(default=1, ge=1)
    history: list[dict[str, Any]] = Field(default_factory=list)
    reviews: list[Review] = Field(default_factory=list)
    withdrawal: Withdrawal | None = None

    def review_content(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"reviews", "history", "withdrawal"})

    def review_hash(self) -> str:
        return content_hash(
            {
                **_review_projection(self.review_content()),
                "history": [_review_projection(item) for item in self.history],
            }
        )


class ModelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instructions: str
    input: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    output_schema: dict[str, Any]
    phase: Text
    model: Text


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    task_id: Text
    mode: Literal["live"]
    status: Literal["completed", "partial"]
    request: ResearchRequest
    report: Report
    report_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    draft: ReportDraft
    evidence: list[Evidence] = Field(min_length=1, max_length=1000)
    parser_versions: dict[str, str]
    model_input: ModelInput
    captured_at: AwareDatetime


class TrainingGateError(ValueError):
    """Safe machine codes only: never interpolate candidate contents."""

    def __init__(self, codes: list[str]):
        self.codes = sorted(set(codes))
        super().__init__(", ".join(self.codes))


def canonical_family(value: str) -> str:
    """Recognize stable identifiers; unknown strings cannot assert a paper family."""
    normalized = value.strip().lower()
    arxiv = re.fullmatch(
        r"(?:https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/|arxiv:)?"
        r"((?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7}))(?:v\d+)?(?:\.pdf)?/?",
        normalized,
    )
    if arxiv:
        return "arxiv:" + arxiv[1]
    doi = re.fullmatch(r"(?:https?://(?:dx\.)?doi\.org/|doi:)?(10\.\d{4,9}/\S+)", normalized)
    if doi:
        return "doi:" + doi[1]
    digest = re.fullmatch(r"(?:upload[-:]|upload://|sha256:)?([a-f0-9]{64})", normalized)
    if digest:
        return "sha256:" + digest[1]
    if re.fullmatch(r"pdf-[a-f0-9]{32}", normalized):
        return normalized
    try:
        # Reuse application URL identities; OpenReview IDs and paths preserve case.
        return paper_from_url(value).id
    except ResearchError:
        raise ValueError("Unrecognized paper family identifier") from None


def paper_families(candidate: Candidate) -> set[str]:
    families: set[str] = set()
    for evidence in candidate.evidence:
        aliases = [evidence.paper_id, evidence.source_url]
        aliases.extend(candidate.paper_aliases.get(evidence.paper_id, []))
        recognized = set()
        for alias in aliases:
            try:
                recognized.add(canonical_family(alias))
            except ValueError:
                continue
        if evidence.snapshot_sha256:
            recognized.add("sha256:" + evidence.snapshot_sha256)
        if not recognized:
            raise TrainingGateError(["paper_family_unknown"])
        families.update(recognized)
    # Include requested but uncited papers: comparisons can leak through either input.
    for url in candidate.request.paper_urls:
        try:
            families.add(canonical_family(url))
        except ValueError:
            raise TrainingGateError(["paper_family_unknown"]) from None
    families.update("sha256:" + key for key in candidate.request.document_ids)
    return families


def _materialize(target: ReportDraft, evidence: list[Evidence]) -> Report:
    ledger = CitationLedger()
    for item in evidence:
        ledger.record(item, 0, item.text)
    return materialize_report(target, evidence, ledger)


def candidate_from_capture(value: Any) -> Candidate:
    capture = Capture.model_validate(value)
    # Hash the serialized source before new contract defaults are materialized.
    raw_report = (
        value["report"] if isinstance(value, dict) else capture.report.model_dump(mode="json")
    )
    if content_hash(raw_report) != capture.report_sha256:
        raise ValueError("Capture report fingerprint mismatch")
    materialized = _materialize(capture.draft, capture.evidence)
    # Input-coverage enforcement may add limitations after draft validation.
    if (
        materialized.claims != capture.report.claims
        or materialized.summary != capture.report.summary
    ):
        raise ValueError("Capture draft does not reproduce report claims")
    target = capture.draft.model_copy(
        update={
            "summary": capture.report.summary,
            "coverage": capture.report.coverage,
            "limitations": capture.report.limitations,
            "open_questions": capture.report.open_questions,
        }
    )
    return Candidate(
        id="task-" + capture.task_id,
        origin="live_capture",
        task_id=capture.task_id,
        request=capture.request,
        report=capture.report,
        target=target,
        evidence=capture.evidence,
        parser_versions=capture.parser_versions,
        capture={
            **capture.model_dump(mode="json"),
            "report": json.loads(canonical_json(raw_report)),
        },
    )


def validate_candidate(candidate: Candidate, *, require_review: bool = True) -> list[str]:
    codes = []
    if candidate.withdrawal:
        codes.append("withdrawn")
    if candidate.rights.allowed_for_training is not True or not candidate.rights.basis.strip():
        codes.append("training_rights")
    if len({item.id for item in candidate.evidence}) != len(candidate.evidence):
        codes.append("duplicate_evidence")
    if candidate.revision != len(candidate.history) + 1 or any(
        previous.get("revision") != index + 1 for index, previous in enumerate(candidate.history)
    ):
        codes.append("revision_history_invalid")
    for item in candidate.evidence:
        if item.content_hash != sha256(item.text.encode()).hexdigest():
            codes.append("evidence_hash")
        if not item.source_url.strip() or not item.text.strip():
            codes.append("evidence_incomplete")
        if item.source_kind == "pdf" and not item.snapshot_sha256:
            codes.append("snapshot_required")
    if any(item.id not in candidate.parser_versions for item in candidate.evidence) or any(
        not value.strip() or value.strip().lower() == "unknown"
        for value in candidate.parser_versions.values()
    ):
        codes.append("parser_version_required")
    if candidate.origin == "live_capture":
        try:
            original = candidate_from_capture(candidate.capture)
            if original.task_id != candidate.task_id or original.report != candidate.report:
                codes.append("capture_invalid")
            if original.request != candidate.request or original.evidence != candidate.evidence:
                first = _review_projection(candidate.history[0]) if candidate.history else {}
                original_fields = _review_projection(original.review_content())
                if not first or any(
                    first.get(key) != original_fields[key]
                    for key in ("task_id", "request", "report", "evidence", "capture")
                ):
                    codes.append("capture_source_changed")
        except (ValueError, TypeError, ReportValidationError):
            codes.append("capture_invalid")
    try:
        materialized = _materialize(candidate.target, candidate.evidence)
        if materialized.summary != candidate.target.summary:
            codes.append("summary_unbound")
    except (ValueError, ReportValidationError):
        codes.append("citation_invalid")
    try:
        paper_families(candidate)
    except TrainingGateError:
        codes.append("paper_family_unknown")
    if require_review:
        if not candidate.reviews or candidate.reviews[-1].decision != "approved":
            codes.append("review_required")
        elif candidate.reviews[-1].content_sha256 != candidate.review_hash():
            codes.append("stale_review")
    return sorted(set(codes))


def approve_candidate(
    candidate: Candidate,
    *,
    reviewer: str,
    decision: Literal["approved", "rejected"],
    rubric_version: str,
    allowed_for_training: bool | None = None,
    allowed_for_redistribution: bool | None = None,
    rights_basis: str | None = None,
    notes: str = "",
) -> Candidate:
    updated = candidate.model_copy(deep=True)
    if allowed_for_training is not None:
        updated.rights.allowed_for_training = allowed_for_training
    if allowed_for_redistribution is not None:
        updated.rights.allowed_for_redistribution = allowed_for_redistribution
    if rights_basis is not None:
        updated.rights.basis = rights_basis
    review = Review(
        reviewer=reviewer,
        decision=decision,
        rubric_version=rubric_version,
        content_sha256=updated.review_hash(),
        at=utc_now(),
        notes=notes,
    )
    # Mechanical checking precedes any explicit semantic approval.
    if decision == "approved":
        issues = [
            code
            for code in validate_candidate(updated, require_review=False)
            if code != "training_rights"
        ]
        if issues:
            raise TrainingGateError(issues)
    updated.reviews.append(review)
    return updated


def revise_candidate(candidate: Candidate, target: ReportDraft) -> Candidate:
    updated = candidate.model_copy(deep=True)
    updated.history.append(candidate.review_content())
    updated.revision += 1
    updated.target = target.model_copy(deep=True)
    return updated


def withdraw_candidate(candidate: Candidate, *, reviewer: str, reason: str) -> Candidate:
    updated = candidate.model_copy(deep=True)
    updated.withdrawal = Withdrawal(reviewer=reviewer, reason=reason, at=utc_now())
    return updated


def synthetic_candidate(identifier: str = "synthetic-example") -> Candidate:
    text = "Synthetic experiment: method A achieved 80 percent on the toy benchmark only."
    evidence = Evidence(
        id="synthetic-evidence",
        paper_id="synthetic-paper",
        title="Synthetic paper (not real)",
        source_url="synthetic://paper",
        page=1,
        text=text,
        snapshot_sha256=sha256(b"synthetic-pdf-placeholder").hexdigest(),
    ).with_hash()
    target = ReportDraft.model_validate(
        {
            "summary": "Synthetic result applies only to the toy benchmark.",
            "claims": [
                {
                    "statement": "Synthetic result applies only to the toy benchmark.",
                    "citations": [{"evidence_id": evidence.id, "start": 0, "end": len(text)}],
                    "kind": "author_result",
                    "limitations": "Purely synthetic demonstration",
                }
            ],
            "limitations": ["Purely synthetic demonstration; not a real research sample"],
        }
    )
    return Candidate(
        id=identifier,
        origin="synthetic",
        request=ResearchRequest(topic="Describe the synthetic toy result and its limits"),
        report=_materialize(target, [evidence]),
        target=target,
        evidence=[evidence],
        parser_versions={evidence.id: "synthetic-v1"},
    )


def _messages(candidate: Candidate) -> dict[str, Any]:
    return {
        "messages": [
            {
                "role": "system",
                "content": (
                    "Generate a source-grounded report using only the supplied evidence. "
                    "Copy exact citation evidence_id/start/end offsets; distinguish author_result, "
                    "synthesis and hypothesis. State missing evidence and conditions. "
                    "Return only JSON matching output_schema."
                ),
            },
            {
                "role": "user",
                "content": canonical_json(
                    {
                        "format": FORMAT_VERSION,
                        "request": candidate.request.model_dump(mode="json"),
                        "evidence": [item.model_dump(mode="json") for item in candidate.evidence],
                        "output_schema": ReportDraft.model_json_schema(),
                    }
                ),
            },
            {
                "role": "assistant",
                "content": canonical_json(candidate.target.model_dump(mode="json")),
            },
        ]
    }


def _check_splits(candidates: list[Candidate]) -> None:
    # Each comparison joins every source family; union overlapping components.
    components: list[tuple[set[str], set[str]]] = []
    for candidate in candidates:
        families, splits = paper_families(candidate), {candidate.split}
        remaining = []
        for known, assigned in components:
            if known & families:
                families.update(known)
                splits.update(assigned)
            else:
                remaining.append((known, assigned))
        remaining.append((families, splits))
        components = remaining
    if any(len(splits) > 1 for _, splits in components):
        raise TrainingGateError(["split_leakage"])


def validate_candidates(candidates: list[Candidate]) -> list[str]:
    codes = [code for candidate in candidates for code in validate_candidate(candidate)]
    if len({item.id for item in candidates}) != len(candidates):
        codes.append("duplicate_candidate")
    try:
        _check_splits(candidates)
    except TrainingGateError as error:
        codes.extend(error.codes)
    return sorted(set(codes))


def ensure_safe_path(path: Path) -> None:
    absolute = path.absolute()
    if any(part.is_symlink() for part in (absolute, *absolute.parents)):
        raise ValueError("Symlinks are not allowed for training files")


def read_json(path: Path) -> Any:
    ensure_safe_path(path)
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("Training input must be a regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read(MAX_INPUT_BYTES + 1)
    finally:
        os.close(descriptor)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("Training input exceeds size limit")
    return json.loads(data)


def write_candidate(candidate: Candidate, path: Path, inputs: list[Path] | None = None) -> None:
    ensure_safe_path(path)
    if any(path.resolve() == source.resolve() for source in inputs or []):
        raise ValueError("Candidate output cannot replace input")
    if path.exists():
        raise ValueError("Candidate output already exists")
    payload = (candidate.model_dump_json(indent=2) + "\n").encode()
    if len(payload) > MAX_INPUT_BYTES:
        raise ValueError("Candidate output exceeds readable size limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)  # Atomic create; never replaces an existing file.
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def export_candidates(candidates: list[Candidate], output: Path) -> dict[str, Any]:
    if not candidates:
        return {"status": "empty", "counts": {"train": 0, "dev": 0, "test": 0}}
    issues = validate_candidates(candidates)
    if issues:
        raise TrainingGateError(issues)
    if not any(item.split == "train" for item in candidates):
        return {
            "status": "empty",
            "counts": {
                split: sum(item.split == split for item in candidates)
                for split in ("train", "dev", "test")
            },
        }
    ensure_safe_path(output)
    if output.exists():
        raise ValueError("Export requires a new directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".training-", dir=output.parent))
    try:
        counts = {split: 0 for split in ("train", "dev", "test")}
        files = {}
        for split in counts:
            rows = []
            for candidate in candidates:
                if candidate.split != split:
                    continue
                counts[split] += 1
                row = (
                    _messages(candidate)
                    if split == "train"
                    else {
                        "id": candidate.id,
                        "split": split,
                        "request": candidate.request.model_dump(mode="json"),
                        "evidence": [item.model_dump(mode="json") for item in candidate.evidence],
                        "target": candidate.target.model_dump(mode="json"),
                    }
                )
                rows.append(canonical_json(row) + "\n")
            data = "".join(rows).encode()
            name = split + ".jsonl"
            (staging / name).write_bytes(data)
            files[name] = sha256(data).hexdigest()
        manifest = {
            "schema_version": 1,
            "format_version": FORMAT_VERSION,
            "conversion": "auditable report text; not original Responses protocol",
            "created_at": utc_now(),
            "counts": counts,
            "files": files,
            "contains_synthetic": any(item.origin == "synthetic" for item in candidates),
            "candidates": [
                {
                    "id": item.id,
                    "origin": item.origin,
                    "source_modified": bool(
                        item.origin == "live_capture"
                        and item.capture
                        and (
                            item.capture["request"] != item.request.model_dump(mode="json")
                            or item.capture["evidence"]
                            != [page.model_dump(mode="json") for page in item.evidence]
                        )
                    ),
                    "split": item.split,
                    "content_sha256": item.review_hash(),
                    "revision": item.revision,
                    "families": sorted(paper_families(item)),
                    "rights": item.rights.model_dump(mode="json"),
                    "review": item.reviews[-1].model_dump(mode="json"),
                    "parser_versions": item.parser_versions,
                }
                for item in candidates
            ],
        }
        manifest["version"] = content_hash({"files": files, "candidates": manifest["candidates"]})
        (staging / "manifest.json").write_text(canonical_json(manifest) + "\n", encoding="utf-8")
        staging.rename(output)
        return {
            "status": "exported",
            "counts": counts,
            "version": manifest["version"],
            "contains_synthetic": manifest["contains_synthetic"],
        }
    finally:
        if staging.exists():
            shutil.rmtree(staging)
