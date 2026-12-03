import argparse
import asyncio
import json
import logging
import os
import stat
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import uvicorn
from pydantic import ValidationError

from openthesis.benchmark_cli import add_benchmark_parser, run_benchmark_cli
from openthesis.config import Settings
from openthesis.domain import ResearchError
from openthesis.evaluation import EvaluationSuite, evaluate_suite
from openthesis.evaluation_materials_cli import add_materials_parser, run_materials_cli
from openthesis.guidance import GuidanceService, load_catalog, search_local_guidance
from openthesis.knowledge_pack import build_pack, default_guidance_controls, evaluate_guidance
from openthesis.mcp.validation import check_research_mcp
from openthesis.training_cli import add_training_parser, run_training
from openthesis.validation import check_public_source, configuration_report

MAX_SUITE_BYTES = 5_000_000


def read_json(path: Path) -> Any:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("Evaluation input must be a regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read(MAX_SUITE_BYTES + 1)
    finally:
        os.close(descriptor)
    if len(data) > MAX_SUITE_BYTES:
        raise ValueError("Evaluation suite exceeds 5 MB")
    return json.loads(data)


def read_suite(path: Path) -> EvaluationSuite:
    return EvaluationSuite.model_validate(read_json(path))


def emit_report(result: dict[str, Any], destination: Path | None) -> None:
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=destination.parent,
                prefix=f".{destination.name}.",
                delete=False,
            ) as output:
                temporary = Path(output.name)
                output.write(text + "\n")
            temporary.replace(destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    print(text)


def run_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenThesis local research workbench")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", help="Run the single-user workbench on 127.0.0.1:8000")
    doctor = commands.add_parser(
        "doctor", help="Inspect configuration without exposing secrets or connecting"
    )
    doctor.add_argument("--require-live", action="store_true")
    evaluation = commands.add_parser(
        "evaluate", help="Run provenance regression cases with reference labels"
    )
    evaluation.add_argument("suite", type=Path)
    evaluation.add_argument("--output", type=Path)
    sources = commands.add_parser(
        "check-sources", help="Read one public arXiv PDF without a model key"
    )
    sources.add_argument("--query", default="ti:ReAct AND ti:Synergizing")
    sources.add_argument("--work-dir", type=Path, default=Path("data/source-checks"))
    sources.add_argument("--output", type=Path)
    mcp_check = commands.add_parser(
        "check-mcp", help="Test all research MCP tools against real public sources"
    )
    mcp_check.add_argument("--page-end", type=int, choices=range(1, 41), default=5)
    mcp_check.add_argument("--output", type=Path)
    knowledge = commands.add_parser("knowledge", help="Build, search or evaluate method knowledge")
    knowledge_commands = knowledge.add_subparsers(dest="knowledge_command", required=True)
    build = knowledge_commands.add_parser("build", help="Build versioned Dify import files")
    build.add_argument("--output", type=Path, default=Path("docs/knowledge-base/releases"))
    search = knowledge_commands.add_parser("search", help="Search curated local method references")
    search.add_argument("--query", required=True)
    controls = knowledge_commands.add_parser("evaluate", help="Evaluate local retrieval controls")
    controls.add_argument("--suite", type=Path, help="Override the packaged retrieval controls")
    controls.add_argument("--output", type=Path)
    add_training_parser(commands)
    add_benchmark_parser(commands)
    add_materials_parser(commands)
    args = parser.parse_args(argv)
    try:
        if args.command == "training":
            return run_training(args)
        if args.command == "benchmark":
            return run_benchmark_cli(args)
        if args.command == "evaluation-materials":
            return run_materials_cli(args)
        if args.command == "knowledge":
            catalog = load_catalog()
            if args.knowledge_command == "build":
                emit_report(build_pack(args.output, catalog), None)
                return 0
            if args.knowledge_command == "search":
                units = search_local_guidance(catalog, args.query)
                emit_report({"results": GuidanceService(catalog).views(units)}, None)
                return 0
            if (
                args.suite is not None
                and args.output is not None
                and args.output.resolve() == args.suite.resolve()
            ):
                raise ValueError("Evaluation output cannot replace its input")
            result = evaluate_guidance(
                catalog,
                read_json(args.suite) if args.suite is not None else default_guidance_controls(),
            )
            emit_report(result, args.output)
            return 1 if result["expectations_failed"] else 0
        if args.command in {None, "serve"}:
            Settings()  # Validate safely before Uvicorn can render a startup traceback.
            uvicorn.run(
                "openthesis.api:create_app", factory=True, host="127.0.0.1", port=8000, workers=1
            )
            return 0
        if args.command == "doctor":
            result = configuration_report(Settings())
            emit_report(result, None)
            return 1 if args.require_live and not result["live_model_ready"] else 0
        if args.command == "evaluate":
            if args.output is not None and args.output.resolve() == args.suite.resolve():
                raise ValueError("Evaluation output cannot replace its input suite")
            suite = read_suite(args.suite)
            result = evaluate_suite(suite)
            emit_report(result, args.output)
            return 1 if result["expectations_failed"] else 0
        if args.command == "check-mcp":
            result = asyncio.run(check_research_mcp(Settings(), args.page_end))
            emit_report(result, args.output)
            return 0 if result["status"] == "passed" else 1
        result = asyncio.run(check_public_source(Settings(), args.query, args.work_dir))
        emit_report(result, args.output)
        return 0 if result["status"] == "passed" else 1
    except (ValidationError, ValueError, OSError, ResearchError) as exc:
        # ValidationError includes input values by default; never print its representation.
        failure: dict[str, Any] = {
            "status": "failed",
            "error_type": type(exc).__name__,
            "message": "输入文件或配置无效；请检查字段、文件格式与可用路径",
        }
        if isinstance(exc, ValidationError) and args.command not in {"evaluate", "knowledge"}:
            failure["invalid_fields"] = sorted(
                {
                    str(item["loc"][0])
                    if item["loc"] and item["loc"][0] in Settings.model_fields
                    else "dify_configuration"
                    for item in exc.errors(
                        include_input=False, include_context=False, include_url=False
                    )
                }
            )
        try:
            emit_report(failure, args.output if args.command == "check-mcp" else None)
        except OSError:
            emit_report(failure, None)
        return 2


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    raise SystemExit(run_cli())


if __name__ == "__main__":
    main()
