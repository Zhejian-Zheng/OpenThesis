"""Compare the pre-change baseline and current code on transparent synthetic controls."""

import argparse
import re
from pathlib import Path
from typing import Any

from openthesis.__main__ import emit_report
from openthesis.domain import Evidence
from openthesis.knowledge import search_local
from openthesis.retrieval import best_excerpt_start, fuse_evidence


def page(identifier: str, text: str, paper: str = "synthetic") -> Evidence:
    return Evidence(
        id=identifier,
        paper_id=paper,
        title="Synthetic retrieval control",
        source_url="demo://retrieval-controls",
        page=1,
        text=text,
    ).with_hash()


def old_rank(query: str, pages: list[Evidence]) -> list[Evidence]:
    """Exact snapshot of the former search_local scoring, not a dense/semantic baseline."""
    terms = set(re.findall(r"\w+", query.casefold()))
    ranked = [(sum(term in item.text.casefold() for term in terms), item) for item in pages]
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [item for score, item in ranked if score > 0][:8]


def run_controls() -> dict[str, Any]:
    duplicates = [
        page(f"duplicate-{i}", "Memory retrieval uses persistent checkpoints.") for i in range(10)
    ]
    cases: list[dict[str, Any]] = [
        {
            "id": "english-control",
            "query": "persistent checkpoints",
            "pages": [
                page("off-topic", "Unrelated source."),
                page("target", "The method uses persistent checkpoints."),
            ],
            "first": "target",
        },
        {
            "id": "token-boundary",
            "query": "model",
            "pages": [
                page("substring", "Modeling introduces a representation."),
                page("exact", "The model uses a checkpoint."),
            ],
            "first": "exact",
        },
        {
            "id": "chinese-question",
            "query": "如何通过持久化检查点恢复任务",
            "pages": [
                page("target", "该方法通过持久化检查点保存研究状态，并在任务中断后恢复执行。")
            ],
            "first": "target",
        },
        {
            "id": "duplicate-diversity",
            "query": "memory retrieval checkpoints",
            "pages": duplicates
            + [
                page(
                    "complement",
                    "Memory retrieval has checkpoint corruption limitations.",
                    "second-paper",
                )
            ],
            "required": ["complement"],
        },
        {
            "id": "no-answer",
            "query": "astronomy weather",
            "pages": [page("checkpoint", "The method saves checkpoints.")],
            "empty": True,
        },
        {
            "id": "empty-query",
            "query": "",
            "pages": [page("checkpoint", "The method saves checkpoints.")],
            "empty": True,
        },
    ]
    rows = []
    for case in cases:
        row: dict[str, Any] = {
            "id": case["id"],
            "expected_first": case.get("first"),
            "required_ids": case.get("required", []),
            "expected_empty": case.get("empty", False),
        }
        for label, ranker in [("before", old_rank), ("after", search_local)]:
            ids = [item.id for item in ranker(case["query"], case["pages"])]
            valid = (
                not ids
                if case.get("empty")
                else ids[0] == case["first"]
                if case.get("first") and ids
                else set(case.get("required", [case.get("first")])) <= set(ids)
            )
            row[label] = {"ids": ids, "passed": bool(valid)}
        rows.append(row)
    text = "model " + "intro " * 500 + "The model improves HotpotQA exact match against a baseline."
    query = "model HotpotQA exact match"
    before = max(0, text.casefold().find(query.casefold().split()[0]) - 150)
    after = best_excerpt_start(text, query, window=500)
    rows.append(
        {
            "id": "late-evidence-window",
            "before": {"start": before, "passed": "HotpotQA" in text[before : before + 500]},
            "after": {"start": after, "passed": "HotpotQA" in text[after : after + 500]},
        }
    )
    intro = page("intro", "This paper introduces memory retrieval.")
    experiment = page(
        "experiment", "Memory retrieval is evaluated against a baseline using accuracy."
    )
    # The former code excluded every page in a remotely indexed paper once any hit mapped.
    before_pages = [intro] + old_rank("memory baseline accuracy", [])
    after_pages = fuse_evidence(
        [intro], search_local("memory baseline accuracy", [intro, experiment])
    )
    rows.append(
        {
            "id": "indexed-paper-complement",
            "before": {"ids": [p.id for p in before_pages], "passed": experiment in before_pages},
            "after": {"ids": [p.id for p in after_pages], "passed": experiment in after_pages},
        }
    )
    return {
        "scope": "synthetic_retrieval_regression_comparison",
        "label_source": "author_defined_synthetic_controls",
        "semantic_quality_measured": False,
        "model_called": False,
        "dify_called": False,
        "case_count": len(rows),
        "before_passed": sum(r["before"]["passed"] for r in rows),
        "after_passed": sum(r["after"]["passed"] for r in rows),
        "cases": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/retrieval-controls.json"))
    args = parser.parse_args()
    result = run_controls()
    emit_report(result, args.output)
    raise SystemExit(0 if result["after_passed"] == result["case_count"] else 1)


if __name__ == "__main__":
    main()
