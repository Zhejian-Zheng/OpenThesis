"""A lease-fenced durable worker; browser connections do not own task execution."""

import asyncio
import contextlib
import logging
import time
from uuid import uuid4

from openthesis import capture
from openthesis.config import Settings
from openthesis.domain import (
    LeaseLost,
    ResearchError,
    ResearchRequest,
    TaskStatus,
    enforce_input_coverage,
    finalize_report,
)
from openthesis.research.documents import input_paper_ids
from openthesis.research.engine import Engine
from openthesis.storage import Repository
from openthesis.workspace import build_workspace

logger = logging.getLogger(__name__)


class Worker:
    def __init__(self, repo: Repository, engine: Engine, settings: Settings) -> None:
        self.repo, self.engine, self.settings = repo, engine, settings
        self.owner = str(uuid4())
        self.stopping = asyncio.Event()
        self.active_id: str | None = None
        self.active: asyncio.Task | None = None
        self.loop_task: asyncio.Task | None = None

    def start(self) -> None:
        self.loop_task = asyncio.create_task(self._loop())

    async def close(self) -> None:
        self.stopping.set()
        if self.loop_task:
            self.loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.loop_task
        elif self.active:
            self.active.cancel()

    def cancel_active(self, task_id: str) -> None:
        if self.active_id == task_id and self.active:
            self.active.cancel()

    async def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                task = await self.repo.claim(
                    self.owner, self.settings.lease_seconds, mode=self.settings.mode
                )
                if task:
                    await self.execute(task)
            except Exception as exc:
                logger.error("worker_loop_failed type=%s", type(exc).__name__)
            if not self.stopping.is_set():
                await asyncio.sleep(self.settings.worker_poll_seconds)

    async def _heartbeat(self, task_id: str) -> None:
        while True:
            await asyncio.sleep(self.settings.lease_seconds / 3)
            try:
                valid = await self.repo.heartbeat(task_id, self.owner, self.settings.lease_seconds)
            except Exception:
                valid = False
                logger.error("heartbeat_failed task=%s", task_id)
            if not valid:
                if self.active:
                    self.active.cancel()
                return

    async def execute(self, task: dict) -> None:
        task_id = task["id"]
        request = ResearchRequest.model_validate(task["request"])
        self.active_id = task_id
        heartbeat = asyncio.create_task(self._heartbeat(task_id))

        async def mark_unknown_usage() -> None:
            from openthesis.research.context_compiler import mark_unresolved_usage

            with contextlib.suppress(Exception):
                await mark_unresolved_usage(self.repo, task_id, attempt=task["attempts"])

        try:
            remaining = min(request.timeout_seconds, task["budget_deadline"] - time.time())
            if remaining <= 0:
                raise TimeoutError
            self.active = asyncio.create_task(
                self.engine.run(task_id, self.owner, request, self.repo)
            )
            async with asyncio.timeout(remaining):
                outcome = await self.active
            if outcome.report is None:
                from openthesis.conversation_store import task_context

                if not outcome.reply or await task_context(self.repo, task_id) is None:
                    raise ResearchError("任务未返回有效的报告或会话回复")
                outcome.usage["conversation_reply"] = outcome.reply
                await self.repo.finish(
                    task_id, self.owner, TaskStatus.COMPLETED, usage=outcome.usage
                )
                return
            evidence = await self.repo.evidence(task_id)
            outcome.report = enforce_input_coverage(
                outcome.report, evidence, input_paper_ids(request)
            )
            outcome.report, binding = finalize_report(outcome.report, evidence)
            outcome.usage.update(binding)
            workspace = None
            if request.structured_reading:
                workspace = build_workspace(
                    outcome.report,
                    evidence,
                    outcome.reading,
                    outcome.research_plan,
                )
                workspace["semantic_review"] = outcome.semantic_review or {
                    "status": "not_requested",
                    "assessments": [],
                    "reviewer_kind": "model",
                }
            status = (
                TaskStatus.COMPLETED
                if outcome.report.coverage == "sufficient"
                else TaskStatus.PARTIAL
            )
            await self.repo.finish(
                task_id,
                self.owner,
                status,
                report=outcome.report.model_dump(),
                usage=outcome.usage,
                workspace=workspace,
            )
            if (
                self.settings.training_capture_enabled
                and task["mode"] == "live"
                and outcome.training_capture
            ):
                # Capturing is ancillary: a disk failure must never replace a saved report
                # with a failed task, and failed/cancelled/uncommitted runs produce no capture.
                try:
                    await asyncio.to_thread(
                        capture.write_capture,
                        self.settings.training_capture_dir,
                        {
                            **outcome.training_capture,
                            "task_id": task_id,
                            "mode": task["mode"],
                            "status": str(status),
                            "request": request.model_dump(mode="json"),
                            "report": outcome.report.model_dump(mode="json"),
                        },
                    )
                except Exception as error:
                    logger.error(
                        "training_capture_failed task=%s type=%s", task_id, type(error).__name__
                    )
        except asyncio.CancelledError:
            await mark_unknown_usage()
            logger.info("task_interrupted task=%s", task_id)
            if self.stopping.is_set():
                raise
        except LeaseLost:
            await mark_unknown_usage()
            logger.info("lease_lost task=%s", task_id)
        except Exception as exc:
            await mark_unknown_usage()
            if isinstance(exc, TimeoutError):
                message = "任务达到时间上限；已保存证据可在重试时复用"
            elif isinstance(exc, ResearchError):
                message = str(exc)
            else:
                message = "研究执行失败；请检查配置后重试，或查看服务端错误类型日志"
            logger.error("task_failed task=%s type=%s", task_id, type(exc).__name__)
            with contextlib.suppress(LeaseLost):
                await self.repo.finish(task_id, self.owner, TaskStatus.FAILED, error=message)
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat
            self.active, self.active_id = None, None
