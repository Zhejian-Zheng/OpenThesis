"""Run against tests.http_fixture (scripted model) or a configured local live workbench."""

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import httpx


async def events(client: httpx.AsyncClient, task_id: str, after: int = 0):
    async with client.stream(
        "GET", f"/api/tasks/{task_id}/stream", headers={"Last-Event-ID": str(after)}
    ) as response:
        response.raise_for_status()
        block = []
        async for line in response.aiter_lines():
            if line:
                block.append(line)
            elif block:
                fields = dict(value.split(": ", 1) for value in block if ": " in value)
                block = []
                if "data" in fields:
                    yield fields.get("event"), json.loads(fields["data"])


async def run_task(client: httpx.AsyncClient, body: dict) -> dict:
    response = await client.post("/api/tasks", json=body)
    response.raise_for_status()
    task_id = response.json()["id"]
    started = time.monotonic()
    seen = []
    first_delta = None
    async for name, item in events(client, task_id):
        if name == "task_event":
            seen.append(item["id"])
            if item["kind"] == "report_delta":
                first_delta = time.monotonic() - started
                break  # Intentionally disconnect; the worker must continue independently.
        elif name == "done":
            raise AssertionError("No incremental draft arrived before the terminal event")
    assert first_delta is not None
    resume_after = seen[-1]
    async for name, item in events(client, task_id, resume_after):
        if name == "task_event":
            assert item["id"] > resume_after and item["id"] not in seen
            seen.append(item["id"])
        elif name == "done":
            break
    finished = time.monotonic() - started
    task = (await client.get(f"/api/tasks/{task_id}")).json()
    assert task["status"] in {"completed", "partial"}, task
    assert task["report"] and first_delta < finished
    usage = task["usage"]
    assert 0 < usage["context_peak_input_bytes"] <= usage["context_input_limit_bytes"]
    catalog = (await client.get(f"/api/tasks/{task_id}/evidence/catalog")).json()
    assert catalog["evidence"] and "text" not in catalog["evidence"][0]
    paper = (await client.get(f"/api/tasks/{task_id}/papers")).json()[0]
    pdf = await client.get(f"/api/tasks/{task_id}/pdf", params={"paper_id": paper["id"]})
    pdf.raise_for_status()
    return {
        "task_id": task_id,
        "status": task["status"],
        "first_draft_seconds": round(first_delta, 3),
        "terminal_seconds": round(finished, 3),
        "reconnected_after_id": resume_after,
        "duplicate_events": False,
        "pdf_sha256": sha256(pdf.content).hexdigest(),
        "first_catalog_count": len(catalog["evidence"]),
        "next_catalog_offset": catalog["next_offset"],
        "usage": usage,
    }


async def main(args):
    async with httpx.AsyncClient(base_url=args.base_url, timeout=180) as client:
        data = args.pdf.read_bytes()
        uploaded = await client.post(
            "/api/documents", content=data, headers={"Content-Type": "application/pdf"}
        )
        uploaded.raise_for_status()
        result = {
            "check": "pdf_input_streaming_http",
            "checked_at": datetime.now(UTC).isoformat(),
            "model": "scripted_fixture" if args.scripted_model else "configured_live_model",
            "source_pdf_bytes": len(data),
            "source_pdf_sha256": sha256(data).hexdigest(),
            "checks": [],
        }
        result["checks"].append(
            {
                "input": "uploaded_pdf",
                **await run_task(
                    client,
                    {
                        "topic": "分析输入论文的方法与实验结果",
                        "document_ids": [uploaded.json()["document_id"]],
                    },
                ),
            }
        )
        if args.paper_url:
            result["checks"].append(
                {"input": "paper_url", **await run_task(client, {"topic": args.paper_url})}
            )
        result["status"] = "passed"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8011")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--paper-url")
    parser.add_argument("--scripted-model", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/streaming-http.json"))
    asyncio.run(main(parser.parse_args()))
