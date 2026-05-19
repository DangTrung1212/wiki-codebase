"""Evaluation harness for retrieval recall@K.

Exercises :class:`coco_wiki.retrieval.service.RetrievalService` against a
populated database and reports how often the expected wiki page / code
symbol appears in the top-K results.

This is **not** a CI gate. It requires a real Postgres + pgvector + ollama
deployment with the corpus indexed. Run it locally after a fresh index
to detect retrieval regressions.

Usage::

    uv run python tests/eval/run_eval.py --config config.yml [--k 3] [--threshold 0.85]

Exit codes:
    0 - both recall metrics are >= threshold (or eval set is empty).
    1 - one or both recall metrics are below threshold.
    2 - runtime error (config missing, DB unreachable, etc.).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from coco_wiki.config import load_config
from coco_wiki.retrieval.service import RetrievalService

DEFAULT_K = 3
DEFAULT_THRESHOLD = 0.85
DEFAULT_EVAL_SET = Path(__file__).parent / "eval_set.yml"


def _load_eval_set(path: Path) -> dict[str, list[dict[str, Any]]]:
    """Load eval YAML; tolerate empty/null sections by returning empty lists."""
    if not path.exists():
        raise FileNotFoundError(f"eval set not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        "wiki_questions": raw.get("wiki_questions") or [],
        "implementation_questions": raw.get("implementation_questions") or [],
    }


def _check_wiki_hit(
    item: dict[str, Any],
    results: list[dict[str, Any]],
) -> bool:
    """Return True iff one of ``results`` matches the expected wiki path."""
    expected_path: str = item["expected_wiki_path"]
    expected_section: str | None = item.get("expected_section")
    for result in results:
        if expected_path not in result.get("wiki_path", ""):
            continue
        if expected_section is None:
            return True
        if (result.get("section") or "") == expected_section:
            return True
    return False


def _check_impl_hit(
    item: dict[str, Any],
    results: list[dict[str, Any]],
) -> bool:
    """Return True iff one of ``results`` matches the expected symbol."""
    expected: str = item["expected_symbol"]
    expected_kind: str | None = item.get("expected_kind")
    for result in results:
        names = {result.get("symbol_name"), result.get("qualified_name")}
        if expected not in names:
            continue
        if expected_kind is None:
            return True
        if result.get("kind") == expected_kind:
            return True
    return False


def run_eval(
    config_path: Path,
    eval_set_path: Path = DEFAULT_EVAL_SET,
    k: int = DEFAULT_K,
) -> dict[str, Any]:
    """Run the eval and return a metrics dict.

    Returns:
        ``{"wiki_recall_at_k": float, "wiki_correct": int, "wiki_total": int,
           "impl_recall_at_k": float, "impl_correct": int, "impl_total": int,
           "k": int}``
    """
    config = load_config(config_path)
    retrieval = RetrievalService(
        db_dsn=config.postgres.dsn,
        embedding_config=config.embedding.model_dump(),
    )

    eval_set = _load_eval_set(eval_set_path)

    wiki_total = len(eval_set["wiki_questions"])
    wiki_correct = 0
    for item in eval_set["wiki_questions"]:
        results = retrieval.search_wiki(item["question"], limit=k)
        if _check_wiki_hit(item, results):
            wiki_correct += 1

    impl_total = len(eval_set["implementation_questions"])
    impl_correct = 0
    for item in eval_set["implementation_questions"]:
        results = retrieval.get_implementation(item["expected_symbol"], limit=k)
        if _check_impl_hit(item, results):
            impl_correct += 1

    wiki_recall = wiki_correct / wiki_total if wiki_total > 0 else 1.0
    impl_recall = impl_correct / impl_total if impl_total > 0 else 1.0

    return {
        "k": k,
        "wiki_recall_at_k": wiki_recall,
        "wiki_correct": wiki_correct,
        "wiki_total": wiki_total,
        "impl_recall_at_k": impl_recall,
        "impl_correct": impl_correct,
        "impl_total": impl_total,
    }


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="coco-wiki retrieval eval")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.yml"),
        help="Path to coco-wiki config.yml (default: ./config.yml)",
    )
    parser.add_argument(
        "--eval-set",
        type=Path,
        default=DEFAULT_EVAL_SET,
        help=f"Path to eval YAML (default: {DEFAULT_EVAL_SET})",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=DEFAULT_K,
        help=f"Top-K cutoff for recall (default: {DEFAULT_K})",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"Pass/fail threshold for both recalls (default: {DEFAULT_THRESHOLD})",
    )
    args = parser.parse_args(argv)

    try:
        metrics = run_eval(args.config, args.eval_set, args.k)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # broad: runtime issues, DB down, etc.
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print()
    print("=== Evaluation Results ===")
    print(f"k = {metrics['k']}")
    print(
        f"Wiki Recall@{metrics['k']}: "
        f"{metrics['wiki_recall_at_k']:.2%} "
        f"({metrics['wiki_correct']}/{metrics['wiki_total']})"
    )
    print(
        f"Impl Recall@{metrics['k']}: "
        f"{metrics['impl_recall_at_k']:.2%} "
        f"({metrics['impl_correct']}/{metrics['impl_total']})"
    )

    if metrics["wiki_total"] == 0 and metrics["impl_total"] == 0:
        print()
        print("WARN: eval set is empty. Edit tests/eval/eval_set.yml.")
        return 0

    threshold = args.threshold
    failed = (
        metrics["wiki_recall_at_k"] < threshold
        or metrics["impl_recall_at_k"] < threshold
    )

    print()
    if failed:
        print(f"FAIL: recall below {threshold:.0%} threshold")
        return 1

    print(f"PASS: recall above {threshold:.0%} threshold")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
