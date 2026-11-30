"""A lease-fenced durable worker; browser connections do not own task execution."""

import asyncio
import contextlib
import logging
import time
from uuid import uuid4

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
        try:
            remaining = min(request.timeout_seconds, task["budget_deadline"] - time.time())
            if remaining <= 0:
                raise TimeoutError
            self.active = asyncio.create_task(
                self.engine.run(task_id, self.owner, request, self.repo)
            )
            async with asyncio.timeout(remaining):
                outcome = await self.active
            evidence = await self.repo.evidence(task_id)
            outcome.report = enforce_input_coverage(
                outcome.report, evidence, input_paper_ids(request)
            )
            outcome.report, binding = finalize_report(outcome.report, evidence)
            outcome.usage.update(binding)
            status = (
                TaskStatus.COMPLETED
                if outcome.report.coverage == "sufficient"
                else TaskStatus.PARTIAL
            )
            await self.repo.finish(
                task_id, self.owner, status, report=outcome.report.model_dump(), usage=outcome.usage
            )
        except asyncio.CancelledError:
            logger.info("task_interrupted task=%s", task_id)
            if self.stopping.is_set():
                raise
        except LeaseLost:
            logger.info("lease_lost task=%s", task_id)
        except Exception as exc:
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
