"""Frozen-source model experiments and separately bound human judgements.

No gold answers or reviews are accepted by the runner. Token totals are observations,
not a provider-side hard cap; the next attempt stops when the observed budget is spent.
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import stat
import tempfile
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from openthesis.config import Settings
from openthesis.domain import Evidence, Paper, Report, ReportValidationError, ResearchRequest
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import FROZEN_INSTRUCTIONS, SDKResearchEngine
from openthesis.research.reporting import CitationLedger, ReportDraft, materialize_report
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository

logger = logging.getLogger(__name__)
MAX_FILE_BYTES = 20_000_000
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Required = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Strategy = Literal["agent", "direct"]
LABEL_FIELDS = (
    "factual_correctness",
    "semantic_support",
    "condition_retention",
    "omissions",
    "appropriate_insufficiency",
    "severe_error",
)
RUBRIC = {
    "factual_correctness": (
        "correct / incorrect / uncertain: compare factual claims with frozen sources "
        "and separate gold."
    ),
    "semantic_support": (
        "supported / unsupported / uncertain: does cited text entail each claim? "
        "Mechanical matching is insufficient."
    ),
    "condition_retention": (
        "preserved / missing / uncertain / not_applicable: retain datasets, splits, "
        "baselines and experimental conditions."
    ),
    "omissions": (
        "none / material / uncertain: record material omissions relative to the question "
        "and separate gold."
    ),
    "appropriate_insufficiency": (
        "appropriate / inappropriate / uncertain / not_applicable: "
        "judge stated evidence gaps or abstention."
    ),
    "severe_error": (
        "yes / no / uncertain: flag invented findings, reversed conclusions "
        "or other serious research errors."
    ),
}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


def fingerprint(value: Any) -> str:
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _source_keys(paper: "FrozenPaper") -> set[str]:
    """Known arXiv aliases and identical PDF snapshots override manual family names."""
    parts = urlsplit(paper.source_url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = unquote(parts.path).rstrip("/")
    identifiers = [paper.id.removeprefix("arxiv:")]
    if host in {"arxiv.org", "export.arxiv.org"}:
        identifiers.append(re.sub(r"^/(?:abs|pdf)/", "", path).removesuffix(".pdf"))
    keys = {"source:" + host + path} if host else {"source:" + paper.source_url}
    for identifier in identifiers:
        family = re.sub(r"v\d+$", "", identifier)
        if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})", family):
            keys.add("arxiv:" + family)
    if paper.snapshot_sha256:
        keys.add("snapshot:" + paper.snapshot_sha256)
    return keys


class FrozenPage(Contract):
    id: Identifier
    page: int = Field(ge=1, le=10000)
    text: str = Field(min_length=12, max_length=200000)
    content_sha256: Digest

    @model_validator(mode="after")
    def intact(self) -> "FrozenPage":
        if sha256(self.text.encode()).hexdigest() != self.content_sha256:
            raise ValueError("Frozen page hash mismatch")
        return self


class FrozenPaper(Contract):
    id: Identifier
    group_id: Identifier
    version: Required
    title: Required
    source_url: Required
    parser_version: Required
    snapshot_sha256: Digest | None = None
    pages: list[FrozenPage] = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def unique_pages(self) -> "FrozenPaper":
        if len({p.page for p in self.pages}) != len(self.pages):
            raise ValueError("Duplicate frozen page number")
        return self


class FrozenCase(Contract):
    id: Identifier
    question: Required
    paper_ids: list[Identifier] = Field(min_length=1, max_length=8)
    split: Literal["dev", "test"]


class FrozenSuite(Contract):
    schema_version: Literal[1] = 1
    name: Required
    version: Required
    papers: list[FrozenPaper] = Field(min_length=1, max_length=100)
    cases: list[FrozenCase] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def references_and_splits(self) -> "FrozenSuite":
        papers = {p.id: p for p in self.papers}
        page_ids = [page.id for p in self.papers for page in p.pages]
        if len(papers) != len(self.papers) or len(set(page_ids)) != len(page_ids):
            raise ValueError("Duplicate paper or evidence ID")
        if len({c.id for c in self.cases}) != len(self.cases):
            raise ValueError("Duplicate case ID")
        for case in self.cases:
            if len(set(case.paper_ids)) != len(case.paper_ids) or any(
                p not in papers for p in case.paper_ids
            ):
                raise ValueError("Unknown or duplicate case paper reference")
        splits: dict[str, str] = {}
        components = self.group_components()
        for case in self.cases:
            for paper_id in case.paper_ids:
                group = components[papers[paper_id].group_id]
                if group in splits and splits[group] != case.split:
                    raise ValueError("Paper group crosses dev/test split")
                splits[group] = case.split
        return self

    def papers_for(self, case: FrozenCase) -> list[FrozenPaper]:
        return [p for p in self.papers if p.id in case.paper_ids]

    def group_components(self) -> dict[str, str]:
        """Comparison cases connect families; repeats are never independent papers."""
        parents = {p.group_id: p.group_id for p in self.papers}

        def root(key: str) -> str:
            while parents[key] != key:
                key = parents[key]
            return key

        identities: dict[str, str] = {}
        for paper in self.papers:
            for key in _source_keys(paper):
                if key in identities:
                    parents[root(paper.group_id)] = root(identities[key])
                identities[key] = paper.group_id
        for case in self.cases:
            groups = [p.group_id for p in self.papers_for(case)]
            for group in groups[1:]:
                parents[root(group)] = root(groups[0])
        members: dict[str, list[str]] = {}
        for key in parents:
            members.setdefault(root(key), []).append(key)
        return {key: fingerprint(sorted(members[root(key)])) for key in parents}


class BenchmarkConfig(Contract):
    strategies: tuple[Strategy, ...] = ("agent", "direct")
    repeats: int = Field(default=1, ge=1, le=5)
    max_turns: int = Field(default=6, ge=2, le=25)
    max_tool_calls: int = Field(default=8, ge=3, le=50)
    timeout_seconds: int = Field(default=120, ge=5, le=1800)
    total_timeout_seconds: int = Field(default=1800, ge=5, le=86400)
    max_observed_total_tokens: int = Field(default=100000, ge=1, le=10000000)

    @model_validator(mode="after")
    def unique_strategies(self) -> "BenchmarkConfig":
        if not self.strategies or len(set(self.strategies)) != len(self.strategies):
            raise ValueError("Select distinct benchmark strategies")
        return self


class ObservedUsage(Contract):
    model_requests: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    usage_complete: bool = True


class BenchmarkAttempt(Contract):
    id: Identifier
    case_id: Identifier
    case_sha256: Digest
    paper_group: Digest
    strategy: Strategy
    repeat: int = Field(ge=1)
    status: Literal["completed", "failed", "skipped"]
    report: Report | None
    output_sha256: Digest
    materials_sha256: Digest
    instructions_sha256: Digest
    requirements_sha256: Digest
    model_input_sha256: list[Digest]
    prompt_sha256: Digest
    elapsed_seconds: float = Field(ge=0)
    usage: ObservedUsage
    failures: list[Identifier]

    @model_validator(mode="after")
    def output_binding(self) -> "BenchmarkAttempt":
        if self.status == "completed" and self.report is None:
            raise ValueError("Completed output requires a report")
        if self.output_sha256 != output_hash(self.status, self.report):
            raise ValueError("Output hash mismatch")
        return self


def output_hash(status: str, report: Report | None) -> str:
    data = report.model_dump(mode="json") if report else None
    if data and report.decision == "answer" and not report.abstention_reason:
        # Preserve existing answer/review fingerprints across additive defaults.
        data.pop("decision")
        data.pop("abstention_reason")
    return fingerprint({"status": status, "report": data})


class BenchmarkRun(Contract):
    schema_version: Literal[1] = 1
    run_id: Identifier
    suite_sha256: Digest
    suite_name: Required
    suite_version: Required
    started_at: datetime
    model: Required
    execution_backend: Literal["configured_provider", "injected_model"]
    model_config_sha256: Digest
    schema_sha256: Digest
    prompt_version: Literal["frozen-v1"] = "frozen-v1"
    config: BenchmarkConfig
    planned_case_ids: list[Identifier] = Field(min_length=1, max_length=500)
    attempts: list[BenchmarkAttempt] = Field(min_length=1, max_length=2000)
    token_budget_policy: Literal["observed_after_response_stop_before_next_attempt"] = (
        "observed_after_response_stop_before_next_attempt"
    )

    @model_validator(mode="after")
    def unique_attempts(self) -> "BenchmarkRun":
        if len(set(self.planned_case_ids)) != len(self.planned_case_ids):
            raise ValueError("Duplicate benchmark plan case ID")
        if len({a.id for a in self.attempts}) != len(self.attempts):
            raise ValueError("Duplicate benchmark attempt ID")
        actual = [(a.case_id, a.strategy, a.repeat) for a in self.attempts]
        if len(set(actual)) != len(actual):
            raise ValueError("Duplicate benchmark attempt combination")
        if set(actual) != self.expected_attempt_keys():
            raise ValueError("Benchmark attempts do not match the frozen plan")
        return self

    def expected_attempt_keys(self) -> set[tuple[str, Strategy, int]]:
        return {
            (case_id, strategy, repeat)
            for case_id in self.planned_case_ids
            for strategy in self.config.strategies
            for repeat in range(1, self.config.repeats + 1)
        }


class HumanReview(Contract):
    attempt_id: Identifier
    case_id: Identifier
    output_sha256: Digest
    reviewer: Required
    reviewed_at: datetime
    factual_correctness: Literal["correct", "incorrect", "uncertain"]
    semantic_support: Literal["supported", "unsupported", "uncertain"]
    condition_retention: Literal["preserved", "missing", "uncertain", "not_applicable"]
    omissions: Literal["none", "material", "uncertain"]
    appropriate_insufficiency: Literal[
        "appropriate", "inappropriate", "uncertain", "not_applicable"
    ]
    severe_error: Literal["yes", "no", "uncertain"]
    notes: str = Field(default="", max_length=10000)

    @model_validator(mode="after")
    def explicit_time(self) -> "HumanReview":
        if self.reviewed_at.tzinfo is None:
            raise ValueError("Review time requires an explicit timezone")
        return self


class ReviewSet(Contract):
    schema_version: Literal[1] = 1
    run_id: Identifier
    rubric: dict[str, str] = Field(default_factory=lambda: dict(RUBRIC))
    reviews: list[HumanReview] = Field(max_length=2000)

    @model_validator(mode="after")
    def unique_reviews(self) -> "ReviewSet":
        if len({r.attempt_id for r in self.reviews}) != len(self.reviews):
            raise ValueError("Duplicate human review")
        return self


class GoldCase(Contract):
    case_id: Identifier
    expected_facts: list[Required]
    required_conditions: list[Required]
    unacceptable_claims: list[Required]
    expected_insufficiency: bool


class GoldSet(Contract):
    """Separate human reference file. Never accepted by run_benchmark."""

    schema_version: Literal[1] = 1
    suite_sha256: Digest
    cases: list[GoldCase] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_cases(self) -> "GoldSet":
        if len({c.case_id for c in self.cases}) != len(self.cases):
            raise ValueError("Duplicate gold case")
        return self


def load_json(path: Path, contract: type[BaseModel]) -> Any:
    # O_NONBLOCK prevents a FIFO open from waiting for its writer. fstat checks the
    # opened descriptor, so a path swap cannot turn the read into an unbounded device.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("Benchmark input must be a regular file")
        if metadata.st_size > MAX_FILE_BYTES:
            raise ValueError("Benchmark file exceeds size limit")
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("Benchmark file exceeds size limit")
    return contract.model_validate_json(data)


def publish_json(path: Path, value: dict[str, Any] | BaseModel) -> None:
    """Atomically publish a new artifact, never replace an existing result."""
    data = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if len(payload) > MAX_FILE_BYTES:
        raise ValueError("Benchmark output exceeds size limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".benchmark-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(name, path)
        except FileExistsError:
            raise ValueError("Output already exists; choose a new path") from None
    finally:
        Path(name).unlink(missing_ok=True)


def _settings(settings: Settings, database_url: str, directory: Path) -> Settings:
    # Explicit copy: keep the requested model and context budgets; discard production
    # storage, report routing, knowledge credentials, capture and remote tool settings.
    fields = [
        "model",
        "model_base_url",
        "model_reasoning_effort",
        "openai_api_key",
        "context_max_input_bytes",
        "context_workspace_bytes",
        "context_tool_output_bytes",
        "context_window_budget_tokens",
        "context_output_tokens",
        "context_overhead_tokens",
    ]
    return Settings(
        _env_file=None,
        **{key: getattr(settings, key) for key in fields},
        database_url=database_url,
        artifact_dir=directory,
        mode="live",
        knowledge_backend="local",
        guidance_backend="local",
        guidance_enabled=False,
        research_mcp_enabled=False,
        training_capture_enabled=False,
        report_model="",
        report_model_api_key=None,
        report_model_base_url=None,
        report_model_reasoning_effort=None,
    )


class _NoSources(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise RuntimeError("Frozen benchmark forbids source network access")


def _observed_model(wrapped: Any, hashes: list[str]) -> Any:
    from agents import Model

    class ObservedModel(Model):
        def get_default_model_settings(self) -> Any:
            return wrapped.get_default_model_settings()

        def record(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
            instructions = args[0] if args else kwargs.get("system_instructions")
            items = args[1] if len(args) > 1 else kwargs.get("input")
            # These are the actual filtered inputs at the SDK model boundary, including
            # compaction, tool responses and repair feedback. Persist hashes only.
            hashes.append(fingerprint({"instructions": instructions, "input": items}))

        async def get_response(self, *args: Any, **kwargs: Any) -> Any:
            self.record(args, kwargs)
            return await wrapped.get_response(*args, **kwargs)

        async def stream_response(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
            self.record(args, kwargs)
            async for event in wrapped.stream_response(*args, **kwargs):
                yield event

    return ObservedModel()


async def _execute(
    settings: Settings,
    strategy: Strategy,
    request: ResearchRequest,
    repo: Repository,
    task_id: str,
    owner: str,
    evidence: list[Evidence],
    model: Any,
    failures: list[str],
    prompt_hashes: list[str],
) -> Report | None:
    from agents import OpenAIResponsesModel
    from openai import AsyncOpenAI

    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else "scripted-only"
    async with AsyncOpenAI(
        api_key=key, base_url=settings.model_base_url, timeout=45, max_retries=0
    ) as client:
        observed = _observed_model(
            model
            if model is not None
            else OpenAIResponsesModel(model=settings.model, openai_client=client),
            prompt_hashes,
        )
        if strategy == "agent":
            async with httpx.AsyncClient(transport=_NoSources()) as http:
                outcome = await SDKResearchEngine(
                    settings,
                    ArxivClient(http),
                    KnowledgeService(),
                    model_override=observed,
                    frozen=True,
                ).run(task_id, owner, request, repo)
                return outcome.report
        return await _direct(settings, request, repo, task_id, owner, evidence, observed, failures)


def _evidence(papers: list[FrozenPaper]) -> list[Evidence]:
    return [
        Evidence(
            id=page.id,
            paper_id=paper.id,
            title=paper.title,
            source_url=paper.source_url,
            page=page.page,
            text=page.text,
            content_hash=page.content_sha256,
            snapshot_sha256=paper.snapshot_sha256 or "",
            parser_version=paper.parser_version,
        )
        for paper in papers
        for page in paper.pages
    ]


async def _direct(
    settings: Settings,
    request: ResearchRequest,
    repo: Repository,
    task_id: str,
    owner: str,
    evidence: list[Evidence],
    model_override: Any,
    failures: list[str],
) -> Report | None:
    from agents import Agent, ModelSettings, OpenAIResponsesModel, RunConfig, RunHooks, Runner
    from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError
    from openai import AsyncOpenAI
    from openai.types.shared import Reasoning

    ledger = CitationLedger()
    materials = []
    for page in evidence:
        citation = ledger.record(page, 0, page.text)
        materials.append(
            {
                "citation": citation.model_dump(),
                "text": page.text,
                "page": page.page,
                "paper_id": page.paper_id,
                "content_sha256": page.content_hash,
            }
        )
    prompt = json.dumps(
        {"question": request.topic, "frozen_sources": materials}, ensure_ascii=False
    )
    # Direct reading either receives every selected page or fails explicitly; no hidden
    # truncation changes its material condition. Include schema/protocol reserve.
    if (
        len(prompt.encode())
        + len(FROZEN_INSTRUCTIONS.encode())
        + len(json.dumps(ReportDraft.model_json_schema()).encode())
        + 4000
        > settings.context_max_input_bytes
    ):
        failures.append("direct_context_limit")
        return None

    class Hooks(RunHooks):
        async def on_llm_start(
            self, context: Any, agent: Any, system_prompt: Any, input_items: Any
        ) -> None:
            await repo.consume_model(task_id, owner, request.max_turns)

        async def on_llm_end(self, context: Any, agent: Any, response: Any) -> None:
            await repo.record_model_tokens(task_id, owner, response.usage.total_tokens)
            await repo.event(
                task_id,
                owner,
                "context_usage",
                json.dumps(
                    {
                        "input_tokens": response.usage.input_tokens,
                        "output_tokens": response.usage.output_tokens,
                    }
                ),
            )

    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else "scripted-only"
    async with AsyncOpenAI(
        api_key=key, base_url=settings.model_base_url, timeout=45, max_retries=0
    ) as client:
        agent = Agent(
            name="Frozen direct reader",
            instructions=FROZEN_INSTRUCTIONS,
            model=model_override
            or OpenAIResponsesModel(model=settings.model, openai_client=client),
            model_settings=ModelSettings(
                max_tokens=settings.context_output_tokens,
                parallel_tool_calls=False,
                store=False,
                reasoning=Reasoning(effort=settings.model_reasoning_effort)
                if settings.model_reasoning_effort is not None
                else None,
            ),
            output_type=ReportDraft,
            tools=[],
        )
        history: Any = prompt
        for attempt in range(2):
            result = Runner.run_streamed(
                agent,
                history,
                max_turns=1,
                hooks=Hooks(),
                run_config=RunConfig(tracing_disabled=True),
                auto_previous_response_id=False,
            )
            try:
                async for event in result.stream_events():
                    if event.type == "raw_response_event" and event.data.type in {
                        "response.incomplete",
                        "response.failed",
                    }:
                        if event.data.response.usage:
                            await repo.record_model_tokens(
                                task_id, owner, event.data.response.usage.total_tokens
                            )
                        failures.append("model_incomplete")
                        return None
                if not isinstance(result.final_output, ReportDraft):
                    failures.append("schema_invalid")
                else:
                    try:
                        return materialize_report(result.final_output, evidence, ledger)
                    except ReportValidationError:
                        failures.append("citation_invalid")
            except (ModelBehaviorError, MaxTurnsExceeded):
                failures.append("schema_invalid")
            finally:
                if not result.is_complete:
                    result.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        async with asyncio.timeout(2):
                            async for _ in result.stream_events():
                                pass
            if attempt == 0:
                # One mechanical correction, same complete material and no gold/labels.
                history = (
                    prompt
                    + "\nMechanical validation failed: "
                    + failures[-1]
                    + ". Rebuild the report using exact source citation spans."
                )
    return None


async def _usage(repo: Repository, task_id: str) -> ObservedUsage:
    task = await repo.get_task(task_id)
    assert task is not None
    events = await repo.events(task_id)
    responses = [e for e in events if e["kind"] == "model_usage"]
    details = [json.loads(e["message"]) for e in events if e["kind"] == "context_usage"]
    return ObservedUsage(
        model_requests=task["usage"]["model_requests"],
        tool_calls=task["usage"]["tool_calls"],
        total_tokens=task["usage"]["total_tokens"],
        input_tokens=sum(d["input_tokens"] for d in details) if details else None,
        output_tokens=sum(d["output_tokens"] for d in details) if details else None,
        usage_complete=len(responses) == task["usage"]["model_requests"],
    )


async def run_benchmark(
    suite: FrozenSuite,
    config: BenchmarkConfig,
    *,
    settings: Settings | None = None,
    model_factory: Callable[[str, Strategy, int], Any] | None = None,
) -> BenchmarkRun:
    """Explicit invocation only; each attempt has a fresh isolated SQLite repository."""
    suite = FrozenSuite.model_validate_json(suite.model_dump_json())
    config = BenchmarkConfig.model_validate_json(config.model_dump_json())
    planned_case_ids = [case.id for case in suite.cases]
    if len(planned_case_ids) * len(config.strategies) * config.repeats > 2000:
        raise ValueError("Too many planned benchmark outputs")
    selected = settings or Settings()
    if model_factory is None and not selected.openai_api_key:
        raise ValueError("Model credentials are required for benchmark run")
    run_id = str(uuid4())
    started_at = datetime.now(UTC)
    start = time.monotonic()
    deadline = start + config.total_timeout_seconds
    total_tokens = 0
    attempts: list[BenchmarkAttempt] = []
    components = suite.group_components()
    instruction_hash = sha256(FROZEN_INSTRUCTIONS.encode()).hexdigest()
    for case in suite.cases:
        papers = suite.papers_for(case)
        material_hash = fingerprint([p.model_dump(mode="json") for p in papers])
        case_hash = fingerprint(case.model_dump(mode="json"))
        prompt_hash = fingerprint(
            {
                "question": case.question,
                "instructions": instruction_hash,
                "schema": ReportDraft.model_json_schema(),
                "version": "frozen-v1",
            }
        )
        for repeat in range(1, config.repeats + 1):
            for strategy in config.strategies:
                attempt_start = time.monotonic()
                failures: list[str] = []
                prompt_hashes: list[str] = []
                report = None
                usage = ObservedUsage()
                status: Literal["completed", "failed", "skipped"] = "failed"
                if attempt_start >= deadline or total_tokens >= config.max_observed_total_tokens:
                    status = "skipped"
                    failures.append("run_budget_exhausted")
                else:
                    with tempfile.TemporaryDirectory(prefix="openthesis-benchmark-") as folder:
                        directory = Path(folder)
                        isolated = _settings(
                            selected, f"sqlite+aiosqlite:///{directory}/frozen.db", directory
                        )
                        repo = Repository(isolated.db_url)
                        try:
                            await repo.initialize()
                            request = ResearchRequest(
                                topic=case.question,
                                max_papers=len(papers),
                                max_turns=config.max_turns,
                                max_tool_calls=config.max_tool_calls,
                                timeout_seconds=config.timeout_seconds,
                            )
                            task = await repo.create_task(request, "live")
                            owner = "frozen-benchmark"
                            await repo.claim(owner, config.timeout_seconds + 30)
                            for paper in papers:
                                await repo.save_paper(
                                    task["id"],
                                    owner,
                                    Paper(
                                        id=paper.id,
                                        title=paper.title,
                                        abstract="",
                                        url=paper.source_url,
                                        pdf_url=paper.source_url,
                                        source_type="pdf",
                                    ),
                                )
                            evidence = _evidence(papers)
                            await repo.save_evidence(task["id"], owner, evidence)
                            try:
                                model = (
                                    model_factory(case.id, strategy, repeat)
                                    if model_factory
                                    else None
                                )
                                if model_factory is not None and model is None:
                                    raise ValueError("Injected model factory must return a model")
                                async with asyncio.timeout(
                                    min(
                                        config.timeout_seconds,
                                        max(0.001, deadline - time.monotonic()),
                                    )
                                ):
                                    report = await _execute(
                                        isolated,
                                        strategy,
                                        request,
                                        repo,
                                        task["id"],
                                        owner,
                                        evidence,
                                        model,
                                        failures,
                                        prompt_hashes,
                                    )
                            except TimeoutError:
                                failures.append("timeout")
                            except ReportValidationError:
                                failures.append("citation_invalid")
                            except Exception:
                                # Upstream exception text can include source text or credentials.
                                failures.append("engine_error")
                                logger.warning("Frozen benchmark attempt failed: %s", strategy)
                            usage = await _usage(repo, task["id"])
                            if strategy == "agent":
                                events = await repo.events(task["id"])
                                validations = [
                                    json.loads(e["message"])
                                    for e in events
                                    if e["kind"] == "report_validation"
                                ]
                                mechanical_failures = [
                                    "citation_invalid" for v in validations if not v.get("valid")
                                ]
                                if mechanical_failures:
                                    failures = mechanical_failures + [
                                        f for f in failures if f != "citation_invalid"
                                    ]
                                if any(e["kind"] == "model_failure" for e in events):
                                    failures.append("model_incomplete")
                            total_tokens += usage.total_tokens
                            if total_tokens > config.max_observed_total_tokens:
                                failures.append("observed_token_budget_exceeded")
                            elif report is not None:
                                status = "completed"
                        finally:
                            await repo.close()
                attempts.append(
                    BenchmarkAttempt(
                        id=str(uuid4()),
                        case_id=case.id,
                        case_sha256=case_hash,
                        paper_group=components[papers[0].group_id],
                        strategy=strategy,
                        repeat=repeat,
                        status=status,
                        report=report,
                        output_sha256=output_hash(status, report),
                        materials_sha256=material_hash,
                        instructions_sha256=instruction_hash,
                        requirements_sha256=prompt_hash,
                        model_input_sha256=prompt_hashes,
                        prompt_sha256=fingerprint(prompt_hashes),
                        elapsed_seconds=round(time.monotonic() - attempt_start, 6),
                        usage=usage,
                        failures=failures,
                    )
                )
    return BenchmarkRun(
        run_id=run_id,
        suite_sha256=fingerprint(suite.model_dump(mode="json")),
        suite_name=suite.name,
        suite_version=suite.version,
        started_at=started_at,
        model=selected.model,
        execution_backend="injected_model" if model_factory else "configured_provider",
        model_config_sha256=fingerprint(
            {
                "model": selected.model,
                "endpoint": selected.model_base_url,
                "reasoning": selected.model_reasoning_effort,
                "output_tokens": selected.context_output_tokens,
                "context": {
                    key: getattr(selected, key)
                    for key in Settings.model_fields
                    if key.startswith("context_")
                },
            }
        ),
        schema_sha256=fingerprint(ReportDraft.model_json_schema()),
        config=config,
        planned_case_ids=planned_case_ids,
        attempts=attempts,
    )


def blind_review_template(run: BenchmarkRun) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_id": run.run_id,
        "rubric": RUBRIC,
        "reviews": [
            {
                "attempt_id": a.id,
                "case_id": a.case_id,
                "output_sha256": a.output_sha256,
                "reviewer": "",
                "reviewed_at": None,
                **dict.fromkeys(LABEL_FIELDS),
                "notes": "",
            }
            for a in sorted(run.attempts, key=lambda a: a.id)
            if a.status == "completed"
        ],
    }


def blind_outputs(run: BenchmarkRun) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_id": run.run_id,
        "suite_sha256": run.suite_sha256,
        "outputs": [
            {
                "attempt_id": a.id,
                "case_id": a.case_id,
                "output_sha256": a.output_sha256,
                "report": a.report.model_dump(mode="json") if a.report else None,
            }
            for a in sorted(run.attempts, key=lambda a: a.id)
            if a.status == "completed"
        ],
    }


def score_run(run: BenchmarkRun, reviews: ReviewSet, gold: GoldSet | None = None) -> dict[str, Any]:
    # Revalidate output hashes even when callers pass model_copy(update=...).
    run = BenchmarkRun.model_validate_json(run.model_dump_json())
    reviews = ReviewSet.model_validate_json(reviews.model_dump_json())
    if reviews.run_id != run.run_id:
        raise ValueError("Review run binding is stale")
    known = {a.id: a for a in run.attempts}
    for review in reviews.reviews:
        attempt = known.get(review.attempt_id)
        if attempt is None or attempt.status != "completed":
            raise ValueError("Review references an unknown or incomplete output")
        if review.case_id != attempt.case_id or review.output_sha256 != attempt.output_sha256:
            raise ValueError("Review output binding is stale")
        if review.reviewed_at < run.started_at or review.reviewed_at > datetime.now(
            UTC
        ) + timedelta(minutes=5):
            raise ValueError("Review time is outside the current run")
    if gold is not None and (
        gold.suite_sha256 != run.suite_sha256
        or {c.case_id for c in gold.cases} != set(run.planned_case_ids)
    ):
        raise ValueError("Gold suite or case binding is stale")
    completed = sum(a.status == "completed" for a in run.attempts)
    reviewed = len(reviews.reviews)
    groups = sorted({a.paper_group for a in run.attempts})
    planned = run.expected_attempt_keys()
    planned_by_strategy = Counter(strategy for _, strategy, _ in planned)
    return {
        "schema_version": 1,
        "run_id": run.run_id,
        "planned_outputs": len(planned),
        "review_protocol": "single_or_external_adjudication",
        "reviews_sha256": fingerprint(reviews.model_dump(mode="json")),
        "gold_sha256": fingerprint(gold.model_dump(mode="json")) if gold else None,
        "completed_outputs": completed,
        "failed_outputs": sum(a.status == "failed" for a in run.attempts),
        "skipped_outputs": sum(a.status == "skipped" for a in run.attempts),
        "reviewed_outputs": reviewed,
        "missing_reviews": completed - reviewed,
        "complete": completed == len(planned) and reviewed == completed,
        "paper_group_count": len(groups),
        "gold_supplied": gold is not None,
        "observed_total_tokens": sum(a.usage.total_tokens for a in run.attempts),
        "usage_incomplete_outputs": sum(not a.usage.usage_complete for a in run.attempts),
        "failures": dict(Counter(code for a in run.attempts for code in a.failures)),
        "human_metrics": {
            key: {
                "counts": dict(Counter(getattr(r, key) for r in reviews.reviews)),
                "reviewed_denominator": reviewed,
                "unreviewed_outputs": completed - reviewed,
                "planned_denominator": len(planned),
            }
            for key in LABEL_FIELDS
        },
        "strategies": {
            strategy: {
                "planned_outputs": planned_by_strategy[strategy],
                "completed_outputs": sum(
                    a.strategy == strategy and a.status == "completed" for a in run.attempts
                ),
                "failed_outputs": sum(
                    a.strategy == strategy and a.status == "failed" for a in run.attempts
                ),
                "skipped_outputs": sum(
                    a.strategy == strategy and a.status == "skipped" for a in run.attempts
                ),
                "reviewed_outputs": sum(
                    known[r.attempt_id].strategy == strategy for r in reviews.reviews
                ),
                "missing_reviews": sum(
                    a.strategy == strategy and a.status == "completed" for a in run.attempts
                )
                - sum(known[r.attempt_id].strategy == strategy for r in reviews.reviews),
                "observed_total_tokens": sum(
                    a.usage.total_tokens for a in run.attempts if a.strategy == strategy
                ),
                "elapsed_seconds": sum(
                    a.elapsed_seconds for a in run.attempts if a.strategy == strategy
                ),
                "human_metrics": {
                    key: dict(
                        Counter(
                            getattr(r, key)
                            for r in reviews.reviews
                            if known[r.attempt_id].strategy == strategy
                        )
                    )
                    for key in LABEL_FIELDS
                },
            }
            for strategy in run.config.strategies
        },
        "paper_groups": [
            {
                "id": group,
                "planned_outputs": sum(a.paper_group == group for a in run.attempts),
                "reviewed_outputs": sum(
                    known[r.attempt_id].paper_group == group for r in reviews.reviews
                ),
            }
            for group in groups
        ],
        "interpretation": (
            "Human labels only; uncertain and missing labels are not correct answers. "
            "Repeated outputs and comparison-connected paper families are correlated. "
            "No population accuracy or confidence interval is inferred."
        ),
    }
