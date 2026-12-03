"""Explicit local frozen benchmark commands; validation never invokes a model."""

import argparse
import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from openthesis.benchmark import (
    BenchmarkConfig,
    BenchmarkRun,
    FrozenSuite,
    GoldSet,
    ReviewSet,
    blind_outputs,
    blind_review_template,
    load_json,
    publish_json,
    run_benchmark,
    score_run,
)

logger = logging.getLogger(__name__)


def add_benchmark_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("benchmark", help="冻结资料评测与独立人工评分")
    commands = parser.add_subparsers(dest="benchmark_command", required=True)
    validate = commands.add_parser("validate", help="只校验冻结输入，不调用模型")
    validate.add_argument("--suite", type=Path, required=True)
    run = commands.add_parser("run", help="调用.env/环境配置的模型；只传题目和冻结页，gold不外发")
    run.add_argument("--suite", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--strategy", choices=("agent", "direct", "both"), default="both")
    run.add_argument("--repeats", type=int, default=1)
    run.add_argument("--max-turns", type=int, default=6)
    run.add_argument("--max-tool-calls", type=int, default=8)
    run.add_argument("--timeout-seconds", type=int, default=120)
    run.add_argument("--total-timeout-seconds", type=int, default=1800)
    run.add_argument(
        "--max-observed-total-tokens",
        type=int,
        default=100000,
        help="响应后观察的累计额度；不是供应商侧硬上限",
    )
    blind = commands.add_parser("blind", help="生成身份留空的评分模板或去策略输出")
    blind.add_argument("--run", type=Path, required=True)
    blind.add_argument("--output", type=Path, required=True)
    blind.add_argument("--outputs", action="store_true", help="导出去策略报告，默认导出评分模板")
    score = commands.add_parser("score", help="核对独立人工评分并报告原始计数")
    score.add_argument("--run", type=Path, required=True)
    score.add_argument("--reviews", type=Path, required=True)
    score.add_argument("--gold", type=Path, help="可选独立参考文件，仅校验绑定，不自动评分")
    score.add_argument("--output", type=Path, required=True)


def run_benchmark_cli(args: argparse.Namespace) -> int:
    """0 complete, 1 incomplete experiment/reviews, 2 invalid input/publication."""
    try:
        if args.benchmark_command == "validate":
            suite: FrozenSuite = load_json(args.suite, FrozenSuite)
            print(
                json.dumps(
                    {"valid": True, "cases": len(suite.cases), "papers": len(suite.papers)},
                    ensure_ascii=False,
                )
            )
            return 0
        if args.output.exists():
            raise ValueError("Output already exists")
        if args.benchmark_command == "run":
            suite = load_json(args.suite, FrozenSuite)
            config = BenchmarkConfig(
                strategies=("agent", "direct") if args.strategy == "both" else (args.strategy,),
                repeats=args.repeats,
                max_turns=args.max_turns,
                max_tool_calls=args.max_tool_calls,
                timeout_seconds=args.timeout_seconds,
                total_timeout_seconds=args.total_timeout_seconds,
                max_observed_total_tokens=args.max_observed_total_tokens,
            )
            run = asyncio.run(run_benchmark(suite, config))
            publish_json(args.output, run)
            complete = all(a.status == "completed" for a in run.attempts)
            print(
                json.dumps(
                    {
                        "published": str(args.output),
                        "planned_outputs": len(run.attempts),
                        "execution_complete": complete,
                        "human_review": "required",
                    },
                    ensure_ascii=False,
                )
            )
            return 0 if complete else 1
        run: BenchmarkRun = load_json(args.run, BenchmarkRun)
        if args.benchmark_command == "blind":
            publish_json(
                args.output, blind_outputs(run) if args.outputs else blind_review_template(run)
            )
            print(
                json.dumps(
                    {"published": str(args.output), "human_review": "required"}, ensure_ascii=False
                )
            )
            return 0
        if args.benchmark_command == "score":
            reviews: ReviewSet = load_json(args.reviews, ReviewSet)
            gold: GoldSet | None = load_json(args.gold, GoldSet) if args.gold else None
            report = score_run(run, reviews, gold)
            publish_json(args.output, report)
            print(
                json.dumps(
                    {
                        "published": str(args.output),
                        "complete": report["complete"],
                        "reviewed_outputs": report["reviewed_outputs"],
                        "missing_reviews": report["missing_reviews"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0 if report["complete"] else 1
        raise ValueError("Unknown benchmark command")
    except (OSError, ValueError, ValidationError):
        # Pydantic and upstream bodies may include source text; expose categories only.
        logger.warning("Benchmark command rejected invalid input or output path")
        print(json.dumps({"error": "benchmark_input_or_output_invalid"}, ensure_ascii=False))
        return 2
