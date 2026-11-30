import json

import pytest
from agents import Agent
from agents.run_config import CallModelData, ModelInputData

from openthesis.config import Settings
from openthesis.domain import Evidence, ResearchError, ResearchRequest, TaskStatus
from openthesis.research.context import (
    ContextPolicy,
    bounded_list,
    evidence_excerpt,
    select_context,
    workspace,
)
from openthesis.storage import Repository
from openthesis.streaming import DraftWriter, ReportTextDecoder, task_events


@pytest.mark.parametrize("chunk_size", [1, 3, 31])
def test_stream_decoder_handles_fragmented_json_unicode_and_quotes(chunk_size):
    text = json.dumps(
        {
            "summary": '中文\n"quote" 😀',
            "claims": [
                {"statement": "A conclusion", "supporting_quotes": ["private source quote"]}
            ],
        }
    )
    decoder = ReportTextDecoder()
    result = "".join(
        decoder.feed(text[i : i + chunk_size]) for i in range(0, len(text), chunk_size)
    )
    # A surrogate pair may be delivered across chunks; normalize like the browser's JS strings.
    result = result.encode("utf-16", errors="surrogatepass").decode("utf-16")
    assert result == '中文\n"quote" 😀\n\nA conclusion'
    assert "private source quote" not in result


def test_context_drops_whole_exchanges_and_counts_schemas_and_system_prompt():
    history = [{"role": "user", "content": "old workspace"}]
    for i in range(20):
        history.extend(
            [
                {
                    "type": "function_call",
                    "call_id": str(i),
                    "name": "read_evidence",
                    "arguments": "{}",
                },
                {"type": "function_call_output", "call_id": str(i), "output": "中" * 2000},
            ]
        )
    selected, metrics = select_context(
        history, "current workspace", "instructions", [{"schema": "x" * 1000}], {}, 16000
    )
    assert metrics["input_bytes"] <= 16000 and metrics["dropped_items"] > 0
    calls = {i["call_id"] for i in selected if i.get("type") == "function_call"}
    outputs = {i["call_id"] for i in selected if i.get("type") == "function_call_output"}
    assert calls == outputs and "19" in calls and "0" not in calls
    assert selected[0]["content"] == "current workspace"
    with pytest.raises(ResearchError):
        select_context(history, "x" * 20000, "instructions", [], {}, 16000)


def test_context_preserves_shared_reasoning_with_parallel_calls_and_excludes_orphans():
    items = [
        {"role": "user", "content": "q"},
        {"type": "reasoning", "id": "r", "summary": []},
        {"type": "function_call", "call_id": "a", "arguments": "{}"},
        {"type": "function_call", "call_id": "b", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "a", "output": "ok"},
        {"type": "function_call_output", "call_id": "b", "output": "ok"},
        {"type": "function_call_output", "call_id": "orphan", "output": "bad"},
    ]
    result, _ = select_context(items, "workspace", "system", [], {}, 16000)
    assert len(result) == 6
    assert any(x.get("id") == "r" for x in result)
    assert not any(x.get("call_id") == "orphan" for x in result)


def test_tool_outputs_remain_valid_json_and_bounded_with_unicode():
    item = Evidence(
        id="e",
        paper_id="p",
        title="title",
        source_url="https://arxiv.org/abs/2210.03629",
        page=80,
        text='中文\\"' * 10000,
    ).with_hash()
    # Escaping can expand JSON, so the response limit applies after serialization.
    response = evidence_excerpt(item, 0, 16000, 8000)
    parsed = json.loads(response)
    assert len(response.encode()) <= 8000
    assert parsed["has_more"] and parsed["next_start"] == len(parsed["text"])
    packed = bounded_list([{"description": "中" * 400} for _ in range(20)], 2000)
    assert len(packed.encode()) <= 2000 and json.loads(packed)["omitted"] > 0


async def test_long_paper_stays_in_storage_and_model_context_remains_bounded(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/context.db")
    await repo.initialize()
    request = ResearchRequest(topic="Find methods and experiment settings")
    task = await repo.create_task(request, "live")
    await repo.claim("context", 120)
    await repo.save_evidence(
        task["id"],
        "context",
        [
            Evidence(
                id=f"e{i}",
                paper_id="long-paper",
                title="Long paper",
                page=i,
                source_url="https://arxiv.org/abs/2210.03629",
                text="NEVER_SEND_THE_FULL_BODY " + "x" * 4000,
            )
            for i in range(1, 151)
        ],
    )
    root = await workspace(repo, task["id"], request, 12000)
    assert "NEVER_SEND_THE_FULL_BODY" not in root
    assert len(json.loads(root)["evidence_directory"]) <= 24
    history = [{"role": "user", "content": "initial"}]
    for i in range(40):
        history.extend(
            [
                {
                    "type": "function_call",
                    "call_id": str(i),
                    "name": "read_evidence",
                    "arguments": "{}",
                },
                {"type": "function_call_output", "call_id": str(i), "output": "excerpt " * 1000},
            ]
        )
    policy = ContextPolicy(Settings(_env_file=None), repo, task["id"], "context", request)
    result = await policy.filter(
        CallModelData(
            model_data=ModelInputData(input=history, instructions="system"),
            agent=Agent(name="test"),
            context=None,
        )
    )
    assert policy.peak_input_bytes <= 48000 and policy.compactions == 1
    assert len(result.input) < len(history)
    assert "NEVER_SEND_THE_FULL_BODY" not in json.dumps(result.input)
    refs = await repo.evidence_catalog(task["id"], "long-paper", offset=144, limit=12)
    assert [r["page"] for r in refs] == list(range(145, 151))
    await repo.close()


async def test_durable_drafts_replay_in_order_before_terminal_and_resume_by_id(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/stream.db")
    await repo.initialize()
    task = await repo.create_task(ResearchRequest(topic="stream"), "demo")
    await repo.claim("stream", 60)

    async def connected():
        return False

    stream = task_events(repo, task["id"], 0, connected, poll_seconds=0.001)
    first = await anext(stream)
    assert "queued" in first and (await repo.get_task(task["id"]))["status"] == "running"
    await stream.aclose()
    writer = DraftWriter(repo, task["id"], "stream")
    await writer.feed(json.dumps({"summary": "中" * 500, "claims": []}))
    await writer.flush()
    events = await repo.events(task["id"])
    deltas = [e for e in events if e["kind"] == "report_delta"]
    assert "".join(json.loads(e["message"])["text"] for e in deltas) == "中" * 500
    assert all(len(e["message"]) <= 2000 for e in deltas)
    await repo.finish(task["id"], "stream", TaskStatus.FAILED, error="test end")
    last_id = deltas[0]["id"]
    resumed = [x async for x in task_events(repo, task["id"], last_id, connected)]
    assert all(f"id: {last_id}\n" not in x for x in resumed)
    assert "event: done" in resumed[-1]
    await repo.close()
