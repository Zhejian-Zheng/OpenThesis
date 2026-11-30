import asyncio
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
import pytest
from agents import Model, ModelResponse, Usage
from openai.types.responses import (
    Response,
    ResponseCompletedEvent,
    ResponseCreatedEvent,
    ResponseFunctionToolCall,
    ResponseIncompleteEvent,
    ResponseOutputMessage,
    ResponseOutputText,
    ResponseTextDeltaEvent,
    ResponseUsage,
)

from openthesis.config import Settings
from openthesis.domain import Evidence, Paper, ResearchError, ResearchRequest
from openthesis.guidance import GuidanceService, load_catalog
from openthesis.knowledge import DifyClient, KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from openthesis.storage import Repository
from tests.test_sources import write_pdf


class ScriptedModel(Model):
    def __init__(self, evidence_id="e1", first_tools=None):
        self.calls = 0
        self.evidence_id = evidence_id
        self.first_tools = first_tools

    async def get_response(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            output = self.first_tools or [
                ResponseFunctionToolCall(
                    type="function_call",
                    id="fc1",
                    call_id="call1",
                    name="read_evidence",
                    arguments=json.dumps({"evidence_id": "e1", "start": 0, "length": 8000}),
                )
            ]
        else:
            report = {
                "summary": "Persistent checkpoints are used.",
                "coverage": "limited",
                "claims": [
                    {
                        "statement": "Checkpoints persist state.",
                        "citations": [
                            {
                                "evidence_id": self.evidence_id,
                                "start": 0,
                                "end": len(
                                    "Synthetic paper evidence."
                                    if self.first_tools
                                    else "The method uses persistent checkpoints."
                                ),
                            }
                        ],
                        "kind": "author_result",
                        "limitations": "One synthetic fixture.",
                    }
                ],
                "limitations": ["A scripted SDK test, not a real model evaluation."],
                "open_questions": [],
            }
            output = [
                ResponseOutputMessage(
                    type="message",
                    id="msg1",
                    status="completed",
                    role="assistant",
                    content=[
                        ResponseOutputText(
                            type="output_text", text=json.dumps(report), annotations=[]
                        )
                    ],
                )
            ]
        return ModelResponse(
            output=output, usage=Usage(requests=1, total_tokens=20), response_id=None
        )

    async def stream_response(self, *args, **kwargs):
        result = await self.get_response(*args, **kwargs)
        response = Response(
            id=f"resp-{self.calls}",
            created_at=0,
            model="scripted-test",
            object="response",
            output=result.output,
            parallel_tool_calls=False,
            tool_choice="auto",
            tools=[],
            usage=ResponseUsage(
                input_tokens=result.usage.input_tokens,
                input_tokens_details={"cached_tokens": 0, "cache_write_tokens": 0},
                output_tokens=result.usage.output_tokens,
                output_tokens_details={"reasoning_tokens": 0},
                total_tokens=result.usage.total_tokens,
            ),
        )
        yield ResponseCreatedEvent(
            type="response.created",
            response=response.model_copy(update={"output": [], "usage": None}),
            sequence_number=0,
        )
        sequence = 1
        for index, item in enumerate(result.output):
            if item.type == "message":
                text = item.content[0].text
                for start in range(0, len(text), 31):
                    yield ResponseTextDeltaEvent(
                        type="response.output_text.delta",
                        content_index=0,
                        delta=text[start : start + 31],
                        item_id=item.id,
                        logprobs=[],
                        output_index=index,
                        sequence_number=sequence,
                    )
                    sequence += 1
        yield ResponseCompletedEvent(
            type="response.completed", response=response, sequence_number=sequence
        )


async def test_incomplete_model_output_is_safe_and_retains_usage(tmp_path):
    class IncompleteModel(ScriptedModel):
        async def stream_response(self, *args, **kwargs):
            response = Response(
                id="incomplete",
                created_at=0,
                model="scripted-test",
                object="response",
                output=[],
                status="incomplete",
                parallel_tool_calls=False,
                tool_choice="auto",
                tools=[],
                incomplete_details={"reason": "max_output_tokens"},
                usage=ResponseUsage(
                    input_tokens=10,
                    input_tokens_details={"cached_tokens": 0, "cache_write_tokens": 0},
                    output_tokens=7,
                    output_tokens_details={"reasoning_tokens": 7},
                    total_tokens=17,
                ),
            )
            yield ResponseIncompleteEvent(
                type="response.incomplete", response=response, sequence_number=0
            )

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/incomplete.db")
    await repo.initialize()
    request = ResearchRequest(topic="test")
    task = await repo.create_task(request, "live")
    await repo.claim("incomplete", 60)
    async with httpx.AsyncClient() as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None),
            ArxivClient(http),
            KnowledgeService(),
            model_override=IncompleteModel(),
        )
        with pytest.raises(ResearchError, match="模型未完成报告"):
            await engine.run(task["id"], "incomplete", request, repo)
    saved = await repo.get_task(task["id"])
    assert saved["report"] is None
    assert saved["usage"]["total_tokens"] == 17
    await repo.close()


async def test_guidance_off_ablation_removes_tool_and_prompt(tmp_path):
    class InspectModel(ScriptedModel):
        async def get_response(self, *args, **kwargs):
            assert "search_guidance" not in args[0]
            assert "search_guidance" not in {tool.name for tool in args[3]}
            assert args[2].reasoning.effort == "none"
            state = json.loads(args[1][0]["content"])
            if self.calls == 0:
                assert state["remaining_model_requests"] == 2
                assert "read_evidence" in {tool.name for tool in args[3]}
            else:
                assert state["remaining_model_requests"] == 1
                assert state["finalize_now"] is True
            return await super().get_response(*args, **kwargs)

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/ablation.db")
    await repo.initialize()
    request = ResearchRequest(topic="checkpoints", max_turns=2)
    task = await repo.create_task(request, "live")
    await repo.claim("off", 60)
    await repo.save_evidence(
        task["id"],
        "off",
        [
            Evidence(
                id="e1",
                paper_id="p1",
                title="Synthetic",
                source_url="demo://ablation",
                page=1,
                text="The method uses persistent checkpoints.",
            )
        ],
    )
    async with httpx.AsyncClient() as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None, guidance_enabled=False, model_reasoning_effort="none"),
            ArxivClient(http),
            KnowledgeService(),
            model_override=InspectModel(),
        )
        result = await engine.run(task["id"], "off", request, repo)
        assert result.usage["guidance_enabled"] is False
        assert result.report.summary == result.report.claims[0].statement
    await repo.close()


@pytest.mark.parametrize("allow_remote", [False, True])
async def test_sdk_guidance_is_reachable_and_cloud_queries_require_consent(tmp_path, allow_remote):
    calls = []
    catalog = load_catalog()

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200, json={"records": [{"segment": {"content": catalog.units[0].content}}]}
        )

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/guidance.db")
    await repo.initialize()
    request = ResearchRequest(topic="核心论点", allow_cloud_knowledge=allow_remote)
    task = await repo.create_task(request, "live")
    await repo.claim("guidance", 60)
    await repo.save_evidence(
        task["id"],
        "guidance",
        [
            Evidence(
                id="e1",
                paper_id="p1",
                title="Synthetic",
                source_url="https://arxiv.org/abs/2401.00001",
                page=1,
                text="Synthetic paper evidence.",
            )
        ],
    )
    tools = [
        ResponseFunctionToolCall(
            type="function_call",
            id=f"fc{i}",
            call_id=f"call{i}",
            name=name,
            arguments=json.dumps(arguments),
        )
        for i, (name, arguments) in enumerate(
            [
                ("search_guidance", {"query": "核心论点"}),
                ("search_evidence", {"query": "Synthetic"}),
                ("read_evidence", {"evidence_id": "e1", "start": 0, "length": 1000}),
            ]
        )
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        dify = DifyClient(http, "https://dify.test/v1", "guidance", "secret")
        engine = SDKResearchEngine(
            Settings(_env_file=None),
            ArxivClient(http),
            KnowledgeService(dify),
            guidance=GuidanceService(catalog, dify),
            model_override=ScriptedModel(first_tools=tools),
        )
        outcome = await engine.run(task["id"], "guidance", request, repo)
        assert outcome.report.claims[0].evidence_ids == ["e1"]
    assert bool(calls) is allow_remote
    persisted = await repo.get_task(task["id"])
    assert persisted["usage"]["tool_calls"] == 3
    assert len(await repo.evidence(task["id"])) == 1
    await repo.close()


async def test_guidance_budget_survives_engine_reentry(tmp_path):
    calls = []
    catalog = load_catalog()

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200, json={"records": [{"segment": {"content": catalog.units[0].content}}]}
        )

    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/resume-guidance.db")
    await repo.initialize()
    request = ResearchRequest(topic="核心论点", allow_cloud_knowledge=True)
    task = await repo.create_task(request, "live")
    await repo.claim("resume", 60)
    await repo.save_evidence(
        task["id"],
        "resume",
        [
            Evidence(
                id="e1",
                paper_id="p1",
                title="Synthetic",
                source_url="https://arxiv.org/abs/2401.00001",
                page=1,
                text="Synthetic paper evidence.",
            )
        ],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        for queries in [["核心论点", "证据关系", "实验比较"], ["论文阅读"]]:
            tools = [
                ResponseFunctionToolCall(
                    type="function_call",
                    id=f"g{i}",
                    call_id=f"g{i}",
                    name="search_guidance",
                    arguments=json.dumps({"query": q}),
                )
                for i, q in enumerate(queries)
            ]
            tools.append(
                ResponseFunctionToolCall(
                    type="function_call",
                    id="read-source",
                    call_id="read-source",
                    name="read_evidence",
                    arguments=json.dumps({"evidence_id": "e1", "start": 0, "length": 100}),
                )
            )
            engine = SDKResearchEngine(
                Settings(_env_file=None),
                ArxivClient(http),
                KnowledgeService(),
                guidance=GuidanceService(
                    catalog, DifyClient(http, "https://dify.test/v1", "guide", "secret")
                ),
                model_override=ScriptedModel(first_tools=tools),
            )
            await engine.run(task["id"], "resume", request, repo)
    assert len(calls) == 3
    await repo.close()


async def test_actual_sdk_loop_executes_tool_and_validates_report(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/sdk.db")
    await repo.initialize()
    request = ResearchRequest(topic="checkpoints")
    task = await repo.create_task(request, "live")
    await repo.claim("sdk-test", 60)
    await repo.save_evidence(
        task["id"],
        "sdk-test",
        [
            Evidence(
                id="e1",
                paper_id="p1",
                title="Synthetic fixture",
                source_url="https://arxiv.org/abs/2401.00001",
                page=2,
                text="The method uses persistent checkpoints.",
            )
        ],
    )
    model = ScriptedModel()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None, openai_api_key=None),
            ArxivClient(http, interval=0),
            KnowledgeService(),
            model_override=model,
        )
        outcome = await engine.run(task["id"], "sdk-test", request, repo)
    assert model.calls == 2
    assert outcome.usage["tool_calls"] == 1
    assert outcome.report.claims[0].supporting_quotes == ["The method uses persistent checkpoints."]
    await repo.close()


async def test_parallel_read_tools_respect_paper_limit_and_import_once(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/parallel.db")
    await repo.initialize()
    request = ResearchRequest(topic="checkpoints", max_papers=1, allow_cloud_knowledge=True)
    task = await repo.create_task(request, "live")
    await repo.claim("parallel", 60)
    for paper_id in ["2401.00001v1", "2401.00002v1"]:
        await repo.save_paper(
            task["id"],
            "parallel",
            Paper(
                id=paper_id,
                title="Synthetic fixture",
                abstract="test",
                url=f"https://arxiv.org/abs/{paper_id}",
                pdf_url=f"https://arxiv.org/pdf/{paper_id}",
            ),
        )
    downloads, imported = [], []

    class Source:
        async def download(self, url, destination, max_bytes):
            downloads.append(url)
            await asyncio.sleep(0.05)
            destination.parent.mkdir(parents=True, exist_ok=True)
            write_pdf(destination)
            return destination

    async def handler(request):
        if request.method == "POST":
            document = f"doc{len(imported) + 1}"
            imported.append(document)
            await asyncio.sleep(0.02)
            return httpx.Response(200, json={"document": {"id": document}, "batch": document})
        return httpx.Response(
            200, json={"data": [{"id": d, "indexing_status": "completed"} for d in imported]}
        )

    tools = [
        ResponseFunctionToolCall(
            type="function_call",
            id=f"f{i}",
            call_id=f"c{i}",
            name="read_paper",
            arguments=json.dumps({"paper_id": paper, "reason": "test"}),
        )
        for i, paper in enumerate(["2401.00001v1", "2401.00001v1", "2401.00002v1"])
    ]
    evidence_id = sha256(b"2401.00001v1:1:Synthetic paper evidence.").hexdigest()[:24]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None, openai_api_key=None, artifact_dir=tmp_path / "papers"),
            Source(),
            KnowledgeService(DifyClient(http, "https://dify.test/v1", "dataset", "secret")),
            model_override=ScriptedModel(evidence_id, tools),
        )
        await engine.run(task["id"], "parallel", request, repo)
    assert {e.paper_id for e in await repo.evidence(task["id"])} == {"2401.00001v1"}
    assert len(downloads) == 1
    assert len(imported) == 1
    await repo.close()


async def test_automatic_resume_keeps_spent_tool_budget(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/budget.db")
    await repo.initialize()
    request = ResearchRequest(topic="checkpoints", max_tool_calls=3)
    task = await repo.create_task(request, "live")
    now = datetime.now(UTC)
    await repo.claim("old", 1, now=now)
    await repo.save_evidence(
        task["id"],
        "old",
        [
            Evidence(
                id="e1",
                paper_id="p1",
                title="Test",
                source_url="https://arxiv.org/abs/2401.00001",
                page=1,
                text="The method uses persistent checkpoints.",
            )
        ],
    )
    # Consume the budget but leave the task running, like a lost final commit.
    calls = [
        ResponseFunctionToolCall(
            type="function_call",
            id=f"f{i}",
            call_id=f"c{i}",
            name="read_evidence",
            arguments=json.dumps({"evidence_id": "e1", "start": 0, "length": 8000}),
        )
        for i in range(3)
    ]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None, openai_api_key=None),
            ArxivClient(http, interval=0),
            KnowledgeService(),
            model_override=ScriptedModel(first_tools=calls),
        )
        # Override only the scripted report's quote to match the stored fixture.
        evidence = (await repo.evidence(task["id"]))[0]
        await repo.save_evidence(
            task["id"], "old", [evidence.model_copy(update={"text": "Synthetic paper evidence."})]
        )
        await engine.run(task["id"], "old", request, repo)
        await repo.claim("new", 60, now=now + timedelta(seconds=2))
        engine.model_override = ScriptedModel(first_tools=calls)
        await engine.run(task["id"], "new", request, repo)
    assert sum(event["kind"] == "evidence" for event in await repo.events(task["id"])) == 3
    await repo.close()


async def test_model_request_budget_is_reserved_before_recovered_calls(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/model-budget.db")
    await repo.initialize()
    request = ResearchRequest(topic="test", max_turns=2)
    task = await repo.create_task(request, "live")
    now = datetime.now(UTC)
    await repo.claim("old", 1, now=now)
    await repo.save_evidence(
        task["id"],
        "old",
        [
            Evidence(
                id="e1",
                paper_id="p1",
                title="Test",
                source_url="demo://test",
                page=1,
                text="The method uses persistent checkpoints.",
            )
        ],
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(500))
    ) as http:
        engine = SDKResearchEngine(
            Settings(_env_file=None, openai_api_key=None),
            ArxivClient(http, interval=0),
            KnowledgeService(),
            model_override=ScriptedModel(),
        )
        await engine.run(task["id"], "old", request, repo)
        await repo.claim("new", 60, now=now + timedelta(seconds=2))
        next_model = ScriptedModel()
        engine.model_override = next_model
        with pytest.raises(ResearchError, match="模型轮次"):
            await engine.run(task["id"], "new", request, repo)
        assert next_model.calls == 0
    usage = (await repo.get_task(task["id"]))["usage"]
    assert usage["model_requests"] == 2
    assert usage["total_tokens"] == 40
    await repo.close()
