import asyncio
import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import psutil

from openthesis.config import ResearchToolSettings
from openthesis.domain import ResearchError
from openthesis.mcp.contracts import ParsedPDF
from openthesis.mcp.processes import child_environment, stop_process_group


async def parse_docling(
    path: Path, settings: ResearchToolSettings, options: dict[str, Any]
) -> ParsedPDF:
    if importlib.util.find_spec("docling") is None:
        raise ResearchError("Docling 未安装；请运行 uv sync --extra docling")
    settings.artifact_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=settings.artifact_dir, prefix=".docling-") as directory:
        output = Path(directory) / "result.json"
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "openthesis.mcp.docling_worker",
            str(path),
            str(output),
            json.dumps(options),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            env=child_environment("docling"),
            start_new_session=True,
        )
        try:
            async with asyncio.timeout(settings.mcp_timeout_seconds - 2):
                monitor = psutil.Process(process.pid)
                while process.returncode is None:
                    try:
                        rss = monitor.memory_info().rss
                        for child in monitor.children(recursive=True):
                            try:
                                rss += child.memory_info().rss
                            except psutil.NoSuchProcess:
                                continue
                        if rss > settings.docling_memory_mb * 1024 * 1024:
                            raise ResearchError("Docling 超过内存预算")
                    except psutil.NoSuchProcess:
                        break
                    except psutil.Error:
                        raise ResearchError("无法监测 Docling 内存；已停止转换") from None
                    await asyncio.sleep(0.1)
                code = await process.wait()
            if code or not output.is_file() or output.stat().st_size > 2_000_000:
                raise ResearchError("Docling 子进程失败或结果过大")
            result = json.loads(await asyncio.to_thread(output.read_text, encoding="utf-8"))
            if not result["ok"]:
                raise ResearchError("Docling 解析失败；请检查本地模型缓存、页数与 PDF 格式")
            return ParsedPDF.model_validate(result["result"])
        except TimeoutError:
            raise ResearchError("Docling 解析超时；可先下载模型或缩小页码范围") from None
        finally:
            await stop_process_group(process)
