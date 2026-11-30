"""Durable user-visible draft events and reconnectable server-sent events."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from openthesis.domain import ResearchError
from openthesis.storage import Repository

TERMINAL = {"completed", "partial", "failed", "cancelled"}


class ReportTextDecoder:
    """Stream only public summary/claim text from structured JSON, never reasoning events."""

    def __init__(self) -> None:
        self.in_string = False
        self.escape = False
        self.unicode_digits: str | None = None
        self.token = ""
        self.key: str | None = None
        self.colon = False
        self.capture = False
        self.fields = 0
        self.size = 0

    def feed(self, delta: str) -> str:
        self.size += len(delta)
        if self.size > 100000:
            raise ResearchError("报告流超过长度预算")
        output = []
        for char in delta:
            if not self.in_string:
                if char == '"':
                    self.in_string, self.token = True, ""
                    self.capture = self.colon and self.key in {"summary", "statement"}
                    if self.capture:
                        if self.fields:
                            output.append("\n\n")
                        self.fields += 1
                    self.colon = False
                elif char == ":":
                    self.colon = True
                elif not char.isspace():
                    self.key, self.colon = None, False
                continue
            decoded = ""
            if self.unicode_digits is not None:
                self.unicode_digits += char
                if len(self.unicode_digits) == 4:
                    try:
                        decoded = chr(int(self.unicode_digits, 16))
                    except ValueError:
                        raise ResearchError("报告流包含无效 JSON 转义") from None
                    self.unicode_digits = None
            elif self.escape:
                self.escape = False
                if char == "u":
                    self.unicode_digits = ""
                else:
                    decoded = {
                        "n": "\n",
                        "r": "\r",
                        "t": "\t",
                        "b": "\b",
                        "f": "\f",
                        '"': '"',
                        "\\": "\\",
                        "/": "/",
                    }.get(char, "")
            elif char == "\\":
                self.escape = True
            elif char == '"':
                self.in_string = False
                self.key = self.token if not self.capture else None
                self.capture = False
            else:
                decoded = char
            if self.capture:
                output.append(decoded)
            elif len(self.token) < 100:
                self.token += decoded
        return "".join(output)


class DraftWriter:
    def __init__(self, repo: Repository, task_id: str, owner: str):
        self.repo, self.task_id, self.owner = repo, task_id, owner
        self.reset()

    def reset(self) -> None:
        self.decoder = ReportTextDecoder()
        self.stream_id = str(uuid4())
        self.pending = ""
        self.started = False
        self.last_flush = time.monotonic()

    async def feed(self, delta: str) -> None:
        self.pending += self.decoder.feed(delta)
        if len(self.pending) >= 160 or time.monotonic() - self.last_flush >= 0.12:
            await self.flush()

    async def flush(self) -> None:
        if not self.pending:
            return
        if not self.started:
            await self.repo.event(
                self.task_id,
                self.owner,
                "report_start",
                json.dumps({"stream_id": self.stream_id, "verified": False}),
            )
            self.started = True
        while self.pending:
            chunk, self.pending = self.pending[:160], self.pending[160:]
            await self.repo.event(
                self.task_id,
                self.owner,
                "report_delta",
                json.dumps({"stream_id": self.stream_id, "text": chunk}),
            )
        self.last_flush = time.monotonic()


def sse(event: str, data: Any, event_id: int | None = None) -> str:
    identifier = f"id: {event_id}\n" if event_id is not None else ""
    return identifier + f"event: {event}\ndata: " + json.dumps(data, ensure_ascii=True) + "\n\n"


async def task_events(
    repo: Repository, task_id: str, after: int, disconnected: Any, poll_seconds: float = 0.15
) -> AsyncIterator[str]:
    cursor = after
    last_keepalive = time.monotonic()
    while not await disconnected():
        batch = await repo.events(task_id, cursor)
        for event in batch:
            cursor = event["id"]
            yield sse("task_event", event, cursor)
        if len(batch) == 200:
            continue
        task = await repo.get_task(task_id)
        if task and task["status"] in TERMINAL:
            # A finish can commit between the events query and status query.
            if await repo.events(task_id, cursor):
                continue
            yield sse("done", {"status": task["status"], "attempts": task["attempts"]})
            return
        if time.monotonic() - last_keepalive >= 10:
            yield ": keepalive\n\n"
            last_keepalive = time.monotonic()
        await asyncio.sleep(poll_seconds)
