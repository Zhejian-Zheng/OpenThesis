"""Narrow subprocess environments and POSIX process-group cleanup."""

import asyncio
import os
import signal
from typing import Literal

import anyio

BASE_ENV = {
    "HOME",
    "USER",
    "PATH",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
}
MODEL_ENV = {"HF_HOME", "HF_HUB_CACHE", "HF_HUB_OFFLINE", "DOCLING_CACHE_DIR"}
FIRECRAWL_ENV = {"XDG_CONFIG_HOME", "LOCALAPPDATA", "FIRECRAWL_API_KEY", "FIRECRAWL_API_URL"}


def child_environment(provider: Literal["docling", "firecrawl"]) -> dict[str, str]:
    allowed = BASE_ENV | (MODEL_ENV if provider == "docling" else FIRECRAWL_ENV)
    result = {key: value for key, value in os.environ.items() if key in allowed}
    result.update(NO_COLOR="1", FIRECRAWL_NO_ENDPOINT_FEEDBACK="1", HF_HUB_DISABLE_TELEMETRY="1")
    return result


async def stop_process_group(process: asyncio.subprocess.Process) -> None:
    cleanup = asyncio.create_task(_stop_process_group(process))
    cancelled: asyncio.CancelledError | None = None
    # AnyIO scope cancellation and native task.cancel() need separate protection.
    with anyio.CancelScope(shield=True):
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as exc:
                cancelled = exc
        await cleanup
    if cancelled is not None:
        raise cancelled


async def _stop_process_group(process: asyncio.subprocess.Process) -> None:
    # All our subprocesses start a new session. Kill the group even if its leader exited,
    # because a surviving descendant may still hold resources or stdout pipes.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    async with asyncio.timeout(3):
        await process.wait()
