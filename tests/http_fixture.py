"""Local HTTP acceptance fixture: real PDF/SDK/SSE, explicitly scripted model, no AI key."""

import asyncio
import json
import os
from pathlib import Path

import httpx
from agents import ModelResponse, Usage
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

from openthesis.api import create_app
from openthesis.config import Settings
from openthesis.knowledge import KnowledgeService
from openthesis.research.engine import SDKResearchEngine
from openthesis.research.sources import ArxivClient
from tests.test_sdk_engine import ScriptedModel


class PDFModel(ScriptedModel):
    async def get_response(self, *args, **kwargs):
        items = args[1] if len(args) > 1 else kwargs["input"]
        outputs = [
            json.loads(i["output"]) for i in items if i.get("type") == "function_call_output"
        ]
        excerpt = next((i for i in reversed(outputs) if "text" in i), None)
        if excerpt:
            report = {
                "summary": "脚本模型管线验收：已按需读取真实 PDF 原文。",
                "coverage": "limited",
                "claims": [
                    {
                        "statement": "已读取并保存可核对的论文原文片段。",
                        "citations": [
                            {
                                "evidence_id": excerpt["evidence_id"],
                                "start": excerpt["start"],
                                "end": excerpt["start"] + len(excerpt["text"][:160]),
                            }
                        ],
                        "kind": "author_result",
                        "limitations": "只验证管线，不评价研究结论。",
                    }
                ],
                "limitations": ["本次使用脚本模型，不是自主研究质量评测。"],
                "open_questions": [],
            }
            output = [
                ResponseOutputMessage(
                    type="message",
                    id="msg",
                    status="completed",
                    role="assistant",
                    content=[
                        ResponseOutputText(
                            type="output_text", text=json.dumps(report), annotations=[]
                        )
                    ],
                )
            ]
        else:
            directory = next((i for i in reversed(outputs) if i.get("evidence")), None)
            if directory:
                name, arguments = (
                    "read_evidence",
                    {
                        "evidence_id": directory["evidence"][0]["evidence_id"],
                        "start": 0,
                        "length": 1600,
                    },
                )
            else:
                root = json.loads(items[0]["content"])
                name, arguments = (
                    "read_paper",
                    {"paper_id": root["saved_papers"][0]["id"], "reason": "HTTP PDF acceptance"},
                )
            output = [
                ResponseFunctionToolCall(
                    type="function_call",
                    id=f"fc-{self.calls}",
                    call_id=f"call-{self.calls}",
                    name=name,
                    arguments=json.dumps(arguments),
                )
            ]
        self.calls += 1
        return ModelResponse(
            output=output, usage=Usage(requests=1, total_tokens=20), response_id=None
        )

    async def stream_response(self, *args, **kwargs):
        async for event in super().stream_response(*args, **kwargs):
            if event.type == "response.output_text.delta":
                await asyncio.sleep(0.025)
            yield event


def make_app():
    directory = Path(os.environ["OPENTHESIS_TEST_DATA_DIR"])
    settings = Settings(
        _env_file=None,
        mode="live",
        openai_api_key=None,
        research_mcp_enabled=False,
        database_url=f"sqlite+aiosqlite:///{directory}/tasks.db",
        artifact_dir=directory / "papers",
        worker_poll_seconds=0.02,
    )
    # One long-lived client is closed with the server process. No real model connection.
    engine = SDKResearchEngine(
        settings, ArxivClient(httpx.AsyncClient()), KnowledgeService(), model_override=PDFModel()
    )
    return create_app(settings, engine=engine)
