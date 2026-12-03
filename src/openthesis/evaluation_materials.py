"""Explicit public-paper freezing and model-independent atomic human review.

Originals and gold remain outside the source checkout and production retrieval. Public
access is recorded independently from permission to train on or redistribute a paper.
"""

import asyncio
import contextlib
import logging
import os
import stat
from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
from pydantic import Field, StringConstraints, model_validator

from openthesis.benchmark import (
    RUBRIC,
    BenchmarkRun,
    Contract,
    Digest,
    FrozenCase,
    FrozenPage,
    FrozenPaper,
    FrozenSuite,
    Identifier,
    Required,
    fingerprint,
    publish_json,
)
from openthesis.domain import ResearchError
from openthesis.research.sources import ArxivClient, parse_pdf, pdf_snapshot_path

logger = logging.getLogger(__name__)
SafeName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")]
VersionedArxiv = Annotated[str, StringConstraints(pattern=r"^\d{4}\.\d{4,5}v[1-9]\d*$")]
MAX_PDF_BYTES = 20_000_000
CLAIM_FIELDS = ("factual_correctness", "semantic_support", "condition_retention", "severe_error")
OUTPUT_FIELDS = ("omissions", "appropriate_insufficiency")
LABELS = {
    "factual_correctness": {"correct", "incorrect", "uncertain"},
    "semantic_support": {"supported", "unsupported", "uncertain"},
    "condition_retention": {"preserved", "missing", "uncertain", "not_applicable"},
    "omissions": {"none", "material", "uncertain"},
    "appropriate_insufficiency": {"appropriate", "inappropriate", "uncertain", "not_applicable"},
    "severe_error": {"yes", "no", "uncertain"},
}
BINDING_FIELDS = (
    "id",
    "attempt_id",
    "case_id",
    "case_sha256",
    "output_sha256",
    "materials_sha256",
    "scope",
    "claim_id",
    "claim_sha256",
)


class MaterialPaper(Contract):
    id: SafeName
    group_id: Identifier
    arxiv_id: VersionedArxiv
    title: Required
    source_checked_at: Required
    public_accessibility: Literal["public"] = "public"
    training_rights: Literal["unknown"] = "unknown"
    redistribution_rights: Literal["unknown"] = "unknown"
    selected_pages: list[int] | None = Field(default=None, min_length=1, max_length=300)
    attachments_status: Literal["unverified", "none_declared"] = "unverified"
    missing_attachments: list[Required] = Field(default_factory=list, max_length=30)
    selection_note: str = Field(
        default="All extractable pages; no automatic truncation.", max_length=2000
    )

    @model_validator(mode="after")
    def valid_selection(self) -> "MaterialPaper":
        checked = datetime.fromisoformat(self.source_checked_at.replace("Z", "+00:00"))
        if checked.tzinfo is None:
            raise ValueError("Source check requires explicit timezone")
        if self.selected_pages is not None and (
            len(set(self.selected_pages)) != len(self.selected_pages)
            or any(p < 1 or p > 300 for p in self.selected_pages)
        ):
            raise ValueError("Invalid selected page numbers")
        return self

    @property
    def pdf_url(self) -> str:
        return f"https://arxiv.org/pdf/{self.arxiv_id}"

    @property
    def source_url(self) -> str:
        return f"https://arxiv.org/abs/{self.arxiv_id}"


class MaterialPlan(Contract):
    schema_version: Literal[1] = 1
    name: Required
    version: Required
    papers: list[MaterialPaper] = Field(min_length=1, max_length=100)
    cases: list[FrozenCase] = Field(min_length=1, max_length=500)
    notes: list[Required] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def validate_references(self) -> "MaterialPlan":
        ids = {p.id for p in self.papers}
        if len(ids) != len(self.papers) or len({p.arxiv_id for p in self.papers}) != len(ids):
            raise ValueError("Duplicate paper or exact version")
        if len({c.id for c in self.cases}) != len(self.cases):
            raise ValueError("Duplicate case")
        if any(
            len(set(c.paper_ids)) != len(c.paper_ids) or not set(c.paper_ids) <= ids
            for c in self.cases
        ):
            raise ValueError("Unknown or duplicate case paper")
        # The existing FrozenSuite family/split guard also applies before any download.
        marker = "Plan reference validation only."
        FrozenSuite(
            name=self.name,
            version=self.version,
            cases=self.cases,
            papers=[
                FrozenPaper(
                    id=p.id,
                    group_id=p.group_id,
                    version=p.arxiv_id,
                    title=p.title,
                    source_url=p.source_url,
                    parser_version="plan-validation-only",
                    pages=[
                        FrozenPage(
                            id=f"{p.id}-p1",
                            page=1,
                            text=marker,
                            content_sha256=sha256(marker.encode()).hexdigest(),
                        )
                    ],
                )
                for p in self.papers
            ],
        )
        return self


def _copy_original(source: Path, destination: Path) -> None:
    """Read only regular bounded cached files, then publish an independent copy."""
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_PDF_BYTES:
            raise ValueError("Cached original is not a bounded regular PDF")
        data = stream.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Cached original is not a bounded PDF")
    with destination.open("xb") as output:
        output.write(data)


async def prepare_materials(
    plan: MaterialPlan,
    output: Path,
    *,
    cache: Path | None = None,
    http: httpx.AsyncClient | None = None,
    request_interval: float = 3,
) -> dict[str, Any]:
    """Never overwrite a freeze; record failures without upstream exception bodies.

    Reuse is explicit and read-only: either exact version-named PDFs or existing
    ArxivClient hash-named cache entries. Version provenance of imported cache files
    is an operator assertion and is labelled as such, not independently verified.
    """
    output = await asyncio.to_thread(output.resolve)
    if any((parent / ".git").exists() for parent in [output, *output.parents]):
        raise ValueError("Freeze output must be outside the source checkout")
    if output.exists():
        raise ValueError("Output already exists; choose a new directory")
    output.mkdir(parents=True, exist_ok=False)
    (output / "originals").mkdir()
    (output / "pages").mkdir()
    publish_json(output / "plan.json", plan)
    records: list[dict[str, Any]] = []
    papers: list[FrozenPaper] = []
    parser_version = f"pypdf/{version('pypdf')};openthesis.parse_pdf-v1"
    async with contextlib.AsyncExitStack() as stack:
        client = http or await stack.enter_async_context(httpx.AsyncClient())
        arxiv = ArxivClient(client, interval=request_interval)
        for paper in plan.papers:
            record: dict[str, Any] = {
                **paper.model_dump(mode="json"),
                "source_url": paper.source_url,
                "pdf_url": paper.pdf_url,
                "parser_version": parser_version,
                "preparation_status": "pending",
                "diagnostic": None,
                "snapshot_sha256": None,
                "parsed_pages": [],
                "selected_pages": [],
                "material_scope": "unavailable",
                "original": None,
                "page_text": None,
                "text_extraction_note": "Only extractable text; no OCR or image verification.",
                "attachment_note": "Embedded appendices retained in original; separate attachments "
                "and errata have not been exhaustively checked.",
            }
            records.append(record)
            original = output / "originals" / f"{paper.id}.pdf"
            try:
                cached = None
                if cache is not None:
                    named = cache / f"{paper.arxiv_id}.pdf"
                    hashed = pdf_snapshot_path(cache, paper.pdf_url)
                    cached = named if named.exists() else hashed if hashed.exists() else None
                if cached is not None:
                    _copy_original(cached, original)
                    record["acquisition"] = "cache_operator_asserted_version"
                else:
                    await arxiv.download(paper.pdf_url, original, MAX_PDF_BYTES)
                    record["acquisition"] = "official_versioned_url"
            except (OSError, ValueError, ResearchError, httpx.HTTPError):
                record.update(preparation_status="download_failed", diagnostic="download_failed")
                logger.warning("Evaluation material download failed for %s", paper.id)
                continue
            with original.open("rb") as stream:
                snapshot = sha256(stream.read()).hexdigest()
            record.update(original=f"originals/{paper.id}.pdf", snapshot_sha256=snapshot)
            try:
                extracted = await parse_pdf(original, max_pages=300)
                all_pages = [
                    {"page": n, "text": text, "content_sha256": sha256(text.encode()).hexdigest()}
                    for n, text in extracted
                ]
                publish_json(
                    output / "pages" / f"{paper.id}.json",
                    {
                        "paper_id": paper.id,
                        "version": paper.arxiv_id,
                        "snapshot_sha256": snapshot,
                        "parser_version": parser_version,
                        "pages": all_pages,
                    },
                )
                record.update(
                    parsed_pages=[n for n, _ in extracted], page_text=f"pages/{paper.id}.json"
                )
                by_number = {n: text for n, text in extracted}
                selected = sorted(paper.selected_pages or list(by_number))
                if any(n not in by_number or len(by_number[n]) < 12 for n in selected):
                    raise ValueError("Selected page has insufficient extractable text")
                pages = [
                    FrozenPage(
                        id=f"{paper.id}-p{n}",
                        page=n,
                        text=by_number[n],
                        content_sha256=sha256(by_number[n].encode()).hexdigest(),
                    )
                    for n in selected
                ]
                papers.append(
                    FrozenPaper(
                        id=paper.id,
                        group_id=paper.group_id,
                        version=paper.arxiv_id,
                        title=paper.title,
                        source_url=paper.source_url,
                        parser_version=parser_version,
                        snapshot_sha256=snapshot,
                        pages=pages,
                    )
                )
                record.update(
                    preparation_status="ready",
                    selected_pages=selected,
                    material_scope="selected_pages"
                    if paper.selected_pages is not None
                    else "all_extracted_pages",
                )
            except (OSError, ValueError, ResearchError):
                record.update(
                    preparation_status="parse_failed", diagnostic="parse_or_selection_failed"
                )
                logger.warning("Evaluation material parsing or selection failed for %s", paper.id)
    ready_ids = {paper.id for paper in papers}
    cases = [case for case in plan.cases if set(case.paper_ids) <= ready_ids]
    suite = None
    if cases:
        suite = FrozenSuite(name=plan.name, version=plan.version, papers=papers, cases=cases)
        publish_json(output / "suite.json", suite)
        publish_json(
            output / "gold-template.json",
            {
                "schema_version": 1,
                "suite_sha256": fingerprint(suite.model_dump(mode="json")),
                "review_status": "unreviewed",
                "review_protocol": "two_independent_then_adjudicate",
                "cases": [
                    {
                        "case_id": case.id,
                        "case_sha256": fingerprint(case.model_dump()),
                        "expected_facts": [],
                        "required_conditions": [],
                        "unacceptable_claims": [],
                        "expected_insufficiency": None,
                        "source_spans": [],
                        "reviews": [],
                        "adjudication": None,
                    }
                    for case in cases
                ],
                "note": "Blank human authoring template, not benchmark GoldSet or approved gold. "
                "Keep separate from runner inputs and production retrieval.",
            },
        )
    summary = {
        "complete": len(papers) == len(plan.papers) and len(cases) == len(plan.cases),
        "planned_papers": len(plan.papers),
        "ready_papers": len(papers),
        "planned_cases": len(plan.cases),
        "ready_cases": len(cases),
        "human_review": "unreviewed",
        "attachments_review": "unverified",
    }
    publish_json(
        output / "manifest.json",
        {
            "schema_version": 1,
            "prepared_at": datetime.now(UTC).isoformat(),
            "plan_sha256": fingerprint(plan.model_dump(mode="json")),
            **summary,
            "suite_sha256": fingerprint(suite.model_dump(mode="json")) if suite else None,
            "papers": records,
            "cases": [
                {
                    "id": case.id,
                    "preparation_status": "ready" if case in cases else "blocked",
                    "missing_paper_ids": sorted(set(case.paper_ids) - ready_ids),
                    "selected_text_bytes": sum(
                        len(page.text.encode())
                        for paper in papers
                        if paper.id in case.paper_ids
                        for page in paper.pages
                    ),
                    "context_note": "No silent truncation. Direct runner may reject its context "
                    "budget; selected pages must be changed in a new plan/freeze.",
                }
                for case in plan.cases
            ],
        },
    )
    return summary


class AtomicReview(Contract):
    reviewer: str = Field(default="", max_length=200)
    reviewed_at: str | None = None
    status: Literal["unreviewed", "reviewed"] = "unreviewed"
    labels: dict[str, str] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=10000)


class Adjudication(Contract):
    reviewer: Required
    reviewed_at: Required
    labels: dict[str, str]
    reason: Required
    target_sha256: Digest


class AtomicTarget(Contract):
    id: Identifier
    attempt_id: Identifier
    case_id: Identifier
    case_sha256: Digest
    output_sha256: Digest
    materials_sha256: Digest
    scope: Literal["claim", "output"]
    claim_id: Identifier
    claim_sha256: Digest
    statement: str = Field(max_length=10000)
    reviews: list[AtomicReview] = Field(default_factory=list, max_length=2)
    adjudication: Adjudication | None = None


class AtomicReviewSet(Contract):
    schema_version: Literal[1] = 1
    run_id: Identifier
    run_sha256: Digest
    suite_sha256: Digest
    review_status: Literal["unreviewed", "in_progress", "reviewed"] = "unreviewed"
    rubric: dict[str, str] = Field(default_factory=lambda: dict(RUBRIC))
    targets: list[AtomicTarget] = Field(max_length=100000)


def atomic_review_template(run: BenchmarkRun) -> dict[str, Any]:
    targets = []
    for attempt in run.attempts:
        if attempt.status != "completed" or attempt.report is None:
            continue
        report = attempt.report.model_dump(mode="json")
        subjects = [("output", "output", report, attempt.report.summary)]
        subjects.extend(
            ("claim", f"claim-{n}", claim.model_dump(mode="json"), claim.statement)
            for n, claim in enumerate(attempt.report.claims, 1)
        )
        for scope, claim_id, subject, statement in subjects:
            targets.append(
                {
                    "id": f"{attempt.id}:{claim_id}",
                    "attempt_id": attempt.id,
                    "case_id": attempt.case_id,
                    "case_sha256": attempt.case_sha256,
                    "output_sha256": attempt.output_sha256,
                    "materials_sha256": attempt.materials_sha256,
                    "scope": scope,
                    "claim_id": claim_id,
                    "claim_sha256": fingerprint(subject),
                    "statement": statement,
                    "reviews": [],
                    "adjudication": None,
                }
            )
    return {
        "schema_version": 1,
        "run_id": run.run_id,
        "run_sha256": fingerprint(run.model_dump(mode="json")),
        "suite_sha256": run.suite_sha256,
        "review_status": "unreviewed",
        "rubric": dict(RUBRIC),
        "targets": targets,
    }


def _review_time(value: str | None, started_at: datetime) -> datetime:
    if value is None:
        raise ValueError("Reviewed entries require time")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if (
        stamp.tzinfo is None
        or stamp < started_at
        or stamp > datetime.now(UTC) + timedelta(minutes=5)
    ):
        raise ValueError("Review time is stale or invalid")
    return stamp


def _valid_labels(labels: dict[str, str], scope: str) -> None:
    fields = CLAIM_FIELDS if scope == "claim" else OUTPUT_FIELDS
    if set(labels) != set(fields) or any(value not in LABELS[key] for key, value in labels.items()):
        raise ValueError("Labels require all and only the fields for this scope")


def score_atomic_reviews(run: BenchmarkRun, reviews: AtomicReviewSet) -> dict[str, Any]:
    """Count raw human labels; identity declarations are not identity authentication.

    A matching pair (including an explicit uncertain judgement) completes annotation,
    not a declaration that the model passed. Missing/disputed targets and failed model
    attempts stay in denominators. No model judge is called or implied.
    """
    expected = AtomicReviewSet.model_validate(atomic_review_template(run))
    if (
        reviews.run_id != expected.run_id
        or reviews.run_sha256 != expected.run_sha256
        or reviews.suite_sha256 != expected.suite_sha256
    ):
        raise ValueError("Stale run binding")
    index = {target.id: target for target in expected.targets}
    if len({target.id for target in reviews.targets}) != len(reviews.targets):
        raise ValueError("Duplicate target")
    metrics: dict[str, dict[str, Any]] = {}
    for name in LABELS:
        scope = "claim" if name in CLAIM_FIELDS else "output"
        metrics[name] = {
            "counts": {},
            "planned_denominator": sum(target.scope == scope for target in expected.targets),
            "resolved_denominator": 0,
            "independent_review_counts": {},
            "scope": scope,
        }
    counts: dict[str, Counter[str]] = {key: Counter() for key in LABELS}
    raw_counts: dict[str, Counter[str]] = {key: Counter() for key in LABELS}
    resolved = disagreements = adjudicated = 0
    for target in reviews.targets:
        canonical = index.get(target.id)
        if canonical is None or any(
            getattr(target, key) != getattr(canonical, key)
            for key in (*BINDING_FIELDS, "statement")
        ):
            raise ValueError("Stale case/output/claim binding")
        declared = [review for review in target.reviews if review.status == "reviewed"]
        if any(review.labels for review in target.reviews if review.status == "unreviewed"):
            raise ValueError("Unreviewed entry cannot contain labels")
        identities = [review.reviewer.strip().casefold() for review in declared]
        if any(not identity for identity in identities) or len(set(identities)) != len(identities):
            raise ValueError("Independent reviews require distinct nonempty reviewers")
        times = []
        for review in declared:
            times.append(_review_time(review.reviewed_at, run.started_at))
            _valid_labels(review.labels, target.scope)
            for key, value in review.labels.items():
                raw_counts[key][value] += 1
        if len(declared) != 2:
            if target.adjudication:
                raise ValueError("Adjudication requires two independent reviews")
            continue
        disagreement = declared[0].labels != declared[1].labels
        labels = declared[0].labels if not disagreement else None
        if disagreement:
            disagreements += 1
        arbitration = target.adjudication
        if arbitration is not None:
            if not disagreement:
                raise ValueError("Adjudication requires preserved disagreement")
            if arbitration.reviewer.strip().casefold() in identities:
                raise ValueError("Adjudication requires a distinct third reviewer")
            at = _review_time(arbitration.reviewed_at, run.started_at)
            if at < max(times):
                raise ValueError("Adjudication predates independent reviews")
            binding = fingerprint({key: getattr(target, key) for key in BINDING_FIELDS})
            if arbitration.target_sha256 != binding:
                raise ValueError("Stale adjudication target binding")
            _valid_labels(arbitration.labels, target.scope)
            labels = arbitration.labels
            adjudicated += 1
        if labels is not None:
            resolved += 1
            for key, value in labels.items():
                counts[key][value] += 1
                metrics[key]["resolved_denominator"] += 1
    for key, metric in metrics.items():
        metric["counts"] = dict(counts[key])
        metric["independent_review_counts"] = dict(raw_counts[key])
        metric["missing_or_disputed"] = (
            metric["planned_denominator"] - metric["resolved_denominator"]
        )
    completed = sum(attempt.status == "completed" for attempt in run.attempts)
    return {
        "schema_version": 1,
        "run_id": run.run_id,
        "review_protocol": "two_independent_then_third_person_adjudication",
        "complete": completed == len(run.attempts) and resolved == len(index),
        "planned_outputs": len(run.attempts),
        "completed_outputs": completed,
        "failed_or_skipped_outputs": len(run.attempts) - completed,
        "planned_targets": len(index),
        "resolved_targets": resolved,
        "missing_or_disputed_targets": len(index) - resolved,
        "disagreements": disagreements,
        "adjudicated_targets": adjudicated,
        "metrics": metrics,
        "quality_pass": None,
        "identity_assurance": "declared_reviewers_not_authenticated",
        "note": "Annotation completeness is not model quality. No automatic pass threshold "
        "or model-generated semantic labels.",
    }
