import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from openthesis.config import Settings
from openthesis.demo import DemoEngine
from openthesis.domain import Claim, Report, ResearchRequest
from openthesis.research.engine import Outcome
from openthesis.storage import Repository
from openthesis.worker import Worker


@pytest.fixture
async def repo(tmp_path):
    store = Repository(f"sqlite+aiosqlite:///{tmp_path}/worker.db")
    await store.initialize()
    yield store
    await store.close()


async def test_worker_completes_with_saved_evidence(repo):
    settings = Settings(_env_file=None, mode="demo", lease_seconds=3)
    worker = Worker(repo, DemoEngine(), settings)
    task = await repo.create_task(ResearchRequest(topic="checkpoints"), "demo")
    await worker.execute(await repo.claim(worker.owner, 3))
    done = await repo.get_task(task["id"])
    assert done["status"] == "completed"
    assert done["mode"] == "demo"
    assert done["report"]["claims"][0]["evidence_ids"] == ["demo-page-1"]


async def test_worker_refuses_report_with_unknown_evidence(repo):
    class InvalidEngine:
        async def run(self, *args):
            return Outcome(
                Report(
                    summary="Unsupported",
                    coverage="sufficient",
                    claims=[Claim(statement="Invented", evidence_ids=["missing"])],
                ),
                {},
            )

    worker = Worker(repo, InvalidEngine(), Settings(_env_file=None, lease_seconds=3))
    task = await repo.create_task(ResearchRequest(topic="checkpoints"), "live")
    await worker.execute(await repo.claim(worker.owner, 3))
    done = await repo.get_task(task["id"])
    assert done["status"] == "failed"
    assert done["report"] is None


async def test_cancel_interrupts_active_engine_and_preserves_status(repo):
    started = asyncio.Event()

    class BlockingEngine:
        async def run(self, *args):
            started.set()
            await asyncio.sleep(100)

    worker = Worker(repo, BlockingEngine(), Settings(_env_file=None, lease_seconds=3))
    task = await repo.create_task(ResearchRequest(topic="checkpoints"), "live")
    execution = asyncio.create_task(worker.execute(await repo.claim(worker.owner, 3)))
    await started.wait()
    await repo.cancel(task["id"])
    worker.cancel_active(task["id"])
    await asyncio.wait_for(execution, 1)
    assert (await repo.get_task(task["id"]))["status"] == "cancelled"


async def test_recovered_task_cannot_restart_an_expired_wall_budget(repo):
    class NeverRun:
        async def run(self, *args):
            raise AssertionError("An expired task must not restart the engine")

    worker = Worker(repo, NeverRun(), Settings(_env_file=None, lease_seconds=3))
    task = await repo.create_task(ResearchRequest(topic="test", timeout_seconds=5), "live")
    await repo.claim("old", 1, now=datetime.now(UTC) - timedelta(seconds=10))
    recovered = await repo.claim(worker.owner, 3)
    await worker.execute(recovered)
    result = await repo.get_task(task["id"])
    assert result["status"] == "failed"
    assert "时间上限" in result["error"]
