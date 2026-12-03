"""Explicit two-turn provider smoke in an isolated local database, without research tools.

This checks execution and context continuity, not scientific correctness or a human memory score.
"""

import argparse
import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pydantic import SecretStr

from openthesis.api import create_app
from openthesis.config import Settings


def check(output: Path) -> dict[str, Any]:
    configured = Settings()
    if configured.mode != "live" or not configured.openai_api_key:
        raise ValueError("Configured live provider required")
    output.mkdir(parents=True, exist_ok=False)
    settings = configured.model_copy(
        update={
            "database_url": SecretStr(f"sqlite+aiosqlite:///{output / 'conversation.db'}"),
            "artifact_dir": output / "papers",
            "research_mcp_enabled": False,
            "guidance_enabled": False,
            "conversations_enabled": True,
            "worker_poll_seconds": 0.02,
        }
    )
    result: dict[str, Any] = {
        "execution_backend": "configured_provider",
        "model": settings.model,
        "context_max_input_bytes": settings.context_max_input_bytes,
        "human_review": "unreviewed",
        "quality_score": None,
        "turns": [],
    }
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        profile = client.post(
            "/api/longterm-memories",
            json={
                "key": "language",
                "content": "请使用中文回答，并保留实验条件。",
                "kind": "profile",
                "scope": "global",
                "origin": "user_declared",
            },
        )
        assert profile.status_code == 201, profile.text
        conversation = client.post(
            "/api/conversations", json={"title": "Isolated provider continuity check"}
        )
        assert conversation.status_code == 201, conversation.text
        identifier = conversation.json()["id"]
        questions = [
            "请按我保存的语言偏好简短确认：本会话代号为松树，后续可以继续追问。本轮不要提出科研事实或调用工具。",
            "刚才我给这个会话取了什么代号？请仅根据本对话回答，也确认你会使用什么语言。本轮不讨论论文事实。",
        ]
        for index, question in enumerate(questions):
            sent = client.post(
                f"/api/conversations/{identifier}/messages",
                json={
                    "content": question,
                    "idempotency_key": f"provider-smoke-{index}",
                    "source_policy": "existing",
                    "request": {
                        "topic": question,
                        "source_scope": "frozen",
                        "max_turns": 3,
                        "max_tool_calls": 3,
                        "timeout_seconds": 90,
                        "structured_reading": True,
                    },
                },
            )
            assert sent.status_code == 202, sent.text
            task_id = sent.json()["task"]["id"]
            deadline = time.monotonic() + 100
            task = None
            while time.monotonic() < deadline:
                task = client.get(f"/api/tasks/{task_id}").json()
                if task["status"] not in {"queued", "running"}:
                    break
                time.sleep(0.1)
            assert task is not None
            state = client.get(f"/api/conversations/{identifier}").json()
            reply = next(
                (item for item in reversed(state["messages"]) if item["role"] == "assistant"), None
            )
            result["turns"].append(
                {
                    "status": task["status"],
                    "reply_kind": reply["kind"] if reply else None,
                    "reply_text": reply["content"] if reply else None,
                    "usage": {
                        key: task["usage"].get(key)
                        for key in [
                            "model_requests",
                            "tool_calls",
                            "total_tokens",
                            "context_peak_input_bytes",
                        ]
                    },
                    "safe_error": task.get("error"),
                }
            )
            if task["status"] not in {"completed", "partial"}:
                break
        result["conversation_status"] = state["conversation"]["status"]
        result["message_count"] = len(state["messages"])
        result["status"] = (
            "passed"
            if len(result["turns"]) == 2
            and all(t["status"] in {"completed", "partial"} for t in result["turns"])
            else "failed"
        )
        result["observed_total_tokens"] = sum(
            t["usage"]["total_tokens"] or 0 for t in result["turns"]
        )
    (output / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
