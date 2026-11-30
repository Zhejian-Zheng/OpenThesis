import asyncio
import json
from pathlib import Path

import httpx
import pytest

from openthesis.config import Settings
from openthesis.domain import (
    Claim,
    Evidence,
    Report,
    ResearchError,
    ResearchRequest,
    finalize_report,
)
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from tests.test_sdk_engine import ScriptedModel


def page() -> Evidence:
    return Evidence(
        id="e1",
        paper_id="p1",
        title="Fixture",
        source_url="demo://fixture",
        page=1,
        text="😀 前言。 The method\n uses persistent checkpoints. 结尾。",
    ).with_hash()


def test_paired_spans_construct_quotes_on_the_server() -> None:
    from openthesis.research.reporting import CitationLedger, ReportDraft, materialize_report

    source = page()
    quote = "The method\n uses persistent checkpoints."
    start = source.text.index(quote)
    ledger = CitationLedger()
    ledger.record(source, start, quote)
    draft = ReportDraft.model_validate(
        {
            "summary": "Draft",
            "claims": [
                {
                    "statement": "The method uses checkpoints.",
                    "citations": [{"evidence_id": "e1", "start": start, "end": start + len(quote)}],
                }
            ],
        }
    )
    report = materialize_report(draft, [source], ledger)
    assert report.claims[0].supporting_quotes == [quote]
    assert report.claims[0].evidence_ids == ["e1"]
    _, usage = finalize_report(report, [source])
    assert usage["citation_spans"][0]["start"] == start


@pytest.mark.parametrize(
    "start,end,change_hash", [(0, 100000, False), (0, 2, False), (0, 20, True)]
)
def test_bad_span_or_source_hash_fails_closed(start: int, end: int, change_hash: bool) -> None:
    from openthesis.research.reporting import CitationLedger, ReportDraft, materialize_report

    source = page()
    ledger = CitationLedger()
    ledger.record(source, 0, source.text)
    draft = ReportDraft.model_validate(
        {
            "summary": "Draft",
            "claims": [
                {
                    "statement": "Claim",
                    "citations": [{"evidence_id": "e1", "start": start, "end": end}],
                }
            ],
        }
    )
    if change_hash:
        source = source.model_copy(update={"content_hash": "bad"})
    with pytest.raises(ResearchError, match="第1条主张"):
        materialize_report(draft, [source], ledger)


def test_legacy_mismatched_quotes_have_localized_claim_position() -> None:
    report = Report(summary="Draft", claims=[Claim(statement="Claim", evidence_ids=["e1"])])
    with pytest.raises(ResearchError, match="第1条主张.*引用数量"):
        finalize_report(report, [page()])


async def fixture_repo(
    tmp_path: Path, *, turns: int = 6
) -> tuple[Repository, dict, ResearchRequest]:
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/repair.db")
    await repo.initialize()
    request = ResearchRequest(topic="Checkpoint methods", max_turns=turns, max_tool_calls=4)
    task = await repo.create_task(request, "live")
    await repo.claim("repair", 120)
    await repo.save_evidence(task["id"], "repair", [page()])
    return repo, task, request


class RepairModel(ScriptedModel):
    def __init__(self, *, always_bad: bool = False, tools_until_forced: bool = False):
        super().__init__()
        self.always_bad = always_bad
        self.tools_until_forced = tools_until_forced

    async def get_response(self, *args, **kwargs):
        from agents import ModelResponse, Usage
        from openai.types.responses import (
            ResponseFunctionToolCall,
            ResponseOutputMessage,
            ResponseOutputText,
        )

        self.calls += 1
        if self.tools_until_forced and args[3]:
            output = [
                ResponseFunctionToolCall(
                    type="function_call",
                    id=f"fc{self.calls}",
                    call_id=f"c{self.calls}",
                    name="read_evidence",
                    arguments=json.dumps({"evidence_id": "e1", "start": 0, "length": 100}),
                )
            ]
        else:
            state = json.loads(args[1][0]["content"])
            bad = self.always_bad or (not self.tools_until_forced and self.calls == 1)
            if self.calls > 1 and not self.tools_until_forced:
                assert state["report_phase"] == "repair"
                assert not args[3]
                assert "citation_candidate" in json.dumps(state)
            data = {
                "summary": "Draft",
                "claims": [
                    {
                        "statement": "Checkpoints are used.",
                        "citations": [
                            {
                                "evidence_id": "e1",
                                "start": 0,
                                "end": 100000 if bad else len(page().text),
                            }
                        ],
                        "kind": "author_result",
                        "limitations": "Fixture only.",
                    }
                ],
                "coverage": "limited",
                "limitations": ["Fixture only."],
                "open_questions": [],
            }
            output = [
                ResponseOutputMessage(
                    type="message",
                    id=f"m{self.calls}",
                    status="completed",
                    role="assistant",
                    content=[
                        ResponseOutputText(
                            type="output_text", text=json.dumps(data), annotations=[]
                        )
                    ],
                )
            ]
        return ModelResponse(
            output=output, usage=Usage(requests=1, total_tokens=20), response_id=None
        )


async def test_one_citation_repair_uses_original_budget_and_safe_diagnostics(
    tmp_path: Path,
) -> None:
    repo, task, request = await fixture_repo(tmp_path)
    model = RepairModel()
    try:
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=model,
            )
            outcome = await engine.run(task["id"], "repair", request, repo)
        assert outcome.usage["report_repair_attempts"] == 1
        assert outcome.usage["model_requests"] == model.calls == 2
        events = await repo.events(task["id"])
        diagnostics = [event for event in events if event["kind"] == "report_validation"]
        assert diagnostics and "The method" not in str(diagnostics)
        assert outcome.report.claims[0].supporting_quotes == [page().text]
    finally:
        await repo.close()


async def test_invalid_repair_stops_after_one_attempt(tmp_path: Path) -> None:
    repo, task, request = await fixture_repo(tmp_path)
    model = RepairModel(always_bad=True)
    try:
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=model,
            )
            with pytest.raises(ResearchError, match="第1条主张"):
                await engine.run(task["id"], "repair", request, repo)
        assert model.calls == 2
        assert await repo.report_repair_count(task["id"]) == 1
    finally:
        await repo.close()


async def test_research_cannot_spend_reserved_finalization_turns(tmp_path: Path) -> None:
    repo, task, request = await fixture_repo(tmp_path, turns=4)
    model = RepairModel(tools_until_forced=True)
    try:
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=model,
            )
            outcome = await engine.run(task["id"], "repair", request, repo)
        assert outcome.usage["report_finalization_forced"] is True
        assert model.calls == 3 and outcome.usage["tool_calls"] <= request.max_tool_calls
    finally:
        await repo.close()


def test_repeated_quote_retains_explicit_position_across_publication() -> None:
    from openthesis.research.reporting import CitationLedger, ReportDraft, materialize_report

    source = page()
    source = source.model_copy(update={"text": source.text + "\n" + source.text}).with_hash()
    start = len(page().text) + 1
    ledger = CitationLedger()
    ledger.record(source, start, page().text)
    draft = ReportDraft.model_validate(
        {
            "summary": "Draft",
            "claims": [
                {
                    "statement": "Claim",
                    "citations": [{"evidence_id": "e1", "start": start, "end": len(source.text)}],
                }
            ],
        }
    )
    report = materialize_report(draft, [source], ledger)
    report = Report.model_validate(report.model_dump())
    _, usage = finalize_report(report, [source])
    assert usage["citation_spans"][0]["start"] == start
    assert usage["citation_spans"][0]["ambiguous"] is False


def test_citation_cannot_select_a_range_outside_the_read_excerpt() -> None:
    from openthesis.research.reporting import CitationLedger, ReportDraft, materialize_report

    source = page()
    ledger = CitationLedger()
    ledger.record(source, 0, source.text[:12])
    draft = ReportDraft.model_validate(
        {
            "summary": "Draft",
            "claims": [
                {
                    "statement": "Claim",
                    "citations": [{"evidence_id": "e1", "start": 0, "end": len(source.text)}],
                }
            ],
        }
    )
    with pytest.raises(ResearchError, match="尚未读取"):
        materialize_report(draft, [source], ledger)


async def test_repair_attempt_is_not_reset_by_engine_reentry(tmp_path: Path) -> None:
    repo, task, request = await fixture_repo(tmp_path)
    try:
        async with httpx.AsyncClient() as http:
            for expected_calls in [2, 1]:
                model = RepairModel(always_bad=True)
                engine = SDKResearchEngine(
                    Settings(_env_file=None),
                    ArxivClient(http),
                    KnowledgeService(),
                    model_override=model,
                )
                with pytest.raises(ResearchError):
                    await engine.run(task["id"], "repair", request, repo)
                assert model.calls == expected_calls
        assert await repo.report_repair_count(task["id"]) == 1
        assert (await repo.get_task(task["id"]))["usage"]["model_requests"] == 3
    finally:
        await repo.close()


async def test_cancel_during_repair_closes_stream_without_another_attempt(tmp_path: Path) -> None:
    started, closed = asyncio.Event(), asyncio.Event()

    class BlockingRepair(RepairModel):
        async def get_response(self, *args, **kwargs):
            if self.calls == 1:
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.set()
            return await super().get_response(*args, **kwargs)

    repo, task, request = await fixture_repo(tmp_path)
    try:
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=BlockingRepair(),
            )
            running = asyncio.create_task(engine.run(task["id"], "repair", request, repo))
            await asyncio.wait_for(started.wait(), 3)
            await repo.cancel(task["id"])
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
            await asyncio.wait_for(closed.wait(), 3)
        assert await repo.report_repair_count(task["id"]) == 1
        assert (await repo.get_task(task["id"]))["usage"]["model_requests"] == 2
    finally:
        await repo.close()


async def test_final_remaining_turn_cannot_start_an_extra_repair(tmp_path: Path) -> None:
    repo, task, request = await fixture_repo(tmp_path)
    for _ in range(request.max_turns - 1):
        await repo.consume_model(task["id"], "repair", request.max_turns)
    model = RepairModel(always_bad=True)
    try:
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=model,
            )
            with pytest.raises(ResearchError):
                await engine.run(task["id"], "repair", request, repo)
        assert model.calls == 1
        assert (await repo.get_task(task["id"]))["usage"]["model_requests"] == request.max_turns
        assert await repo.report_repair_count(task["id"]) == 0
    finally:
        await repo.close()


async def test_malformed_model_json_enters_the_same_bounded_repair(tmp_path: Path) -> None:
    class MalformedThenGood(RepairModel):
        async def get_response(self, *args, **kwargs):
            response = await super().get_response(*args, **kwargs)
            if self.calls == 1:
                response.output[0].content[0].text = '{"claims":"invalid"}'
            return response

    repo, task, request = await fixture_repo(tmp_path)
    model = MalformedThenGood()
    try:
        async with httpx.AsyncClient() as http:
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                model_override=model,
            )
            outcome = await engine.run(task["id"], "repair", request, repo)
        assert outcome.usage["report_repair_attempts"] == 1 and model.calls == 2
        events = await repo.events(task["id"])
        first = next(event for event in events if event["kind"] == "report_validation")
        assert json.loads(first["message"])["issues"][0]["code"] == "schema_invalid"
    finally:
        await repo.close()


async def test_manual_retry_starts_a_new_repair_budget_cycle(tmp_path: Path) -> None:
    from openthesis.domain import TaskStatus

    repo, task, _ = await fixture_repo(tmp_path)
    try:
        await repo.event(task["id"], "repair", "report_repair", '{"attempt":1}')
        assert await repo.report_repair_count(task["id"]) == 1
        await repo.finish(task["id"], "repair", TaskStatus.FAILED, error="Fixture failure")
        assert await repo.retry(task["id"])
        assert await repo.report_repair_count(task["id"]) == 0
    finally:
        await repo.close()
