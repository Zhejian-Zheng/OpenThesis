"""Explicit local review commands; stdout contains summaries, never source text."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from openthesis.domain import ReportValidationError
from openthesis.research.reporting import ReportDraft
from openthesis.training import (
    Candidate,
    TrainingGateError,
    approve_candidate,
    candidate_from_capture,
    ensure_safe_path,
    export_candidates,
    read_json,
    revise_candidate,
    synthetic_candidate,
    validate_candidates,
    withdraw_candidate,
    write_candidate,
)


def add_training_parser(subparsers: argparse._SubParsersAction[Any]) -> None:
    training = subparsers.add_parser("training", help="Prepare local reviewed training data")
    commands = training.add_subparsers(dest="training_command", required=True)
    demo = commands.add_parser("demo", help="Create an unreviewed synthetic example")
    demo.add_argument("--output", type=Path, required=True)
    collect = commands.add_parser("collect", help="Collect a successful live task input capture")
    collect.add_argument("--capture", type=Path, required=True)
    collect.add_argument("--output", type=Path, required=True)
    validate = commands.add_parser("validate", help="Recheck all export gates without writing")
    validate.add_argument("candidates", type=Path, nargs="+")
    review = commands.add_parser("review", help="Record an explicit human review and rights")
    review.add_argument("candidate", type=Path)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--decision", choices=["approved", "rejected"], required=True)
    review.add_argument("--rubric", required=True)
    review.add_argument("--notes", default="")
    training_rights = review.add_mutually_exclusive_group()
    training_rights.add_argument(
        "--allow-training", dest="training_rights", action="store_const", const=True, default=None
    )
    training_rights.add_argument(
        "--deny-training", dest="training_rights", action="store_const", const=False
    )
    redistribution = review.add_mutually_exclusive_group()
    redistribution.add_argument(
        "--allow-redistribution",
        dest="redistribution_rights",
        action="store_const",
        const=True,
        default=None,
    )
    redistribution.add_argument(
        "--deny-redistribution", dest="redistribution_rights", action="store_const", const=False
    )
    review.add_argument("--rights-basis")
    review.add_argument("--output", type=Path, required=True)
    revise = commands.add_parser("revise", help="Preserve the current target and revise it")
    revise.add_argument("candidate", type=Path)
    revise.add_argument("--target", type=Path, required=True)
    revise.add_argument("--output", type=Path, required=True)
    withdraw = commands.add_parser("withdraw", help="Revoke a candidate's export eligibility")
    withdraw.add_argument("candidate", type=Path)
    withdraw.add_argument("--reviewer", required=True)
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--output", type=Path, required=True)
    export = commands.add_parser("export", help="Publish a new local dataset directory")
    export.add_argument("candidates", type=Path, nargs="*")
    export.add_argument("--output", type=Path, required=True)


def _emit(result: dict[str, Any]) -> None:
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def run_training(args: argparse.Namespace) -> int:
    try:
        command = args.training_command
        if command in {"validate", "export"}:
            if len(args.candidates) > 1000:
                raise ValueError("Too many candidate files")
            if command == "export":
                ensure_safe_path(args.output)
                if any(
                    args.output.resolve() == path.resolve()
                    or args.output.resolve() in path.resolve().parents
                    for path in args.candidates
                ):
                    raise ValueError("Export output overlaps input")
            candidates = [Candidate.model_validate(read_json(path)) for path in args.candidates]
            if command == "validate":
                codes = validate_candidates(candidates)
                _emit(
                    {
                        "status": "blocked" if codes else "valid",
                        "codes": sorted(set(codes)),
                        "candidate_count": len(candidates),
                    }
                )
                return 1 if codes else 0
            result = export_candidates(candidates, args.output)
            _emit(result)
            return 3 if result["status"] == "empty" else 0
        inputs: list[Path] = []
        if command == "demo":
            candidate = synthetic_candidate()
        elif command == "collect":
            inputs = [args.capture]
            candidate = candidate_from_capture(read_json(args.capture))
        else:
            inputs = [args.candidate]
            candidate = Candidate.model_validate(read_json(args.candidate))
            if command == "review":
                candidate = approve_candidate(
                    candidate,
                    reviewer=args.reviewer,
                    decision=args.decision,
                    rubric_version=args.rubric,
                    allowed_for_training=args.training_rights,
                    allowed_for_redistribution=args.redistribution_rights,
                    rights_basis=args.rights_basis,
                    notes=args.notes,
                )
            elif command == "revise":
                inputs.append(args.target)
                candidate = revise_candidate(
                    candidate, ReportDraft.model_validate(read_json(args.target))
                )
            elif command == "withdraw":
                candidate = withdraw_candidate(
                    candidate, reviewer=args.reviewer, reason=args.reason
                )
            else:
                raise ValueError("Unknown training command")
        write_candidate(candidate, args.output, inputs)
        _emit(
            {
                "status": "saved",
                "origin": candidate.origin,
                "reviewed": bool(candidate.reviews),
                "withdrawn": candidate.withdrawal is not None,
            }
        )
        return 0
    except TrainingGateError as error:
        _emit({"status": "blocked", "codes": error.codes})
        return 1
    except (ValueError, TypeError, OSError, ValidationError, ReportValidationError):
        # Pydantic/upstream errors may contain raw source text. Emit only a fixed label.
        _emit({"status": "invalid", "message": "训练输入或路径无效，请核对本地文件与字段"})
        return 2
