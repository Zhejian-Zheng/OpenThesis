"""Explicit paper preparation and local atomic review commands; never calls a model."""

import argparse
import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from openthesis.benchmark import BenchmarkRun, load_json, publish_json
from openthesis.evaluation_materials import (
    AtomicReviewSet,
    MaterialPlan,
    atomic_review_template,
    prepare_materials,
    score_atomic_reviews,
)

logger = logging.getLogger(__name__)


def add_materials_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("evaluation-materials", help="真实论文冻结与逐主张双人审核")
    commands = parser.add_subparsers(dest="materials_command", required=True)
    validate = commands.add_parser("validate", help="只校验选材计划；无网络/模型调用")
    validate.add_argument("--plan", type=Path, required=True)
    prepare = commands.add_parser("prepare", help="下载或复用公开 PDF 到源码目录以外的新目录")
    prepare.add_argument("--plan", type=Path, required=True)
    prepare.add_argument("--output", type=Path, required=True)
    prepare.add_argument("--cache", type=Path, help="仅读缓存；精确版本ID.pdf或现有PDF哈希名")
    template = commands.add_parser("template", help="从冻结评测输出导出未审核原子评分模板")
    template.add_argument("--run", type=Path, required=True)
    template.add_argument("--output", type=Path, required=True)
    score = commands.add_parser("score", help="核对双人/仲裁绑定并统计原始计数")
    score.add_argument("--run", type=Path, required=True)
    score.add_argument("--reviews", type=Path, required=True)
    score.add_argument("--output", type=Path, required=True)


def run_materials_cli(args: argparse.Namespace) -> int:
    """0 complete preparation/annotation, 1 incomplete, 2 invalid; never implies quality."""
    try:
        if args.materials_command == "validate":
            plan = load_json(args.plan, MaterialPlan)
            print(
                json.dumps(
                    {
                        "valid": True,
                        "papers": len(plan.papers),
                        "cases": len(plan.cases),
                        "groups": len({paper.group_id for paper in plan.papers}),
                        "human_review": "unreviewed",
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.output.exists():
            raise ValueError("Output already exists")
        if args.materials_command == "prepare":
            plan = load_json(args.plan, MaterialPlan)
            summary = asyncio.run(prepare_materials(plan, args.output, cache=args.cache))
            print(json.dumps({"published": str(args.output), **summary}, ensure_ascii=False))
            return 0 if summary["complete"] else 1
        run = load_json(args.run, BenchmarkRun)
        if args.materials_command == "template":
            publish_json(args.output, atomic_review_template(run))
            print(
                json.dumps(
                    {"published": str(args.output), "human_review": "unreviewed"},
                    ensure_ascii=False,
                )
            )
            return 0
        if args.materials_command == "score":
            reviews = load_json(args.reviews, AtomicReviewSet)
            result = score_atomic_reviews(run, reviews)
            publish_json(args.output, result)
            print(
                json.dumps(
                    {
                        "published": str(args.output),
                        "complete": result["complete"],
                        "resolved_targets": result["resolved_targets"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0 if result["complete"] else 1
        raise ValueError("Unknown materials command")
    except (OSError, ValueError):
        logger.warning("Evaluation materials command rejected invalid input or output")
        print(json.dumps({"error": "evaluation_materials_input_or_output_invalid"}))
        return 2
