"""Run the frozen always-on AGENTS.md vs. Glossary+Naming A/B benchmark.

Verifies that always_on_ab_score.py matches scorer_sha256 in
always_on_ab__plan.json, isolates every harness call in an empty temporary cwd
so repo-root AGENTS.md/CLAUDE.md cannot leak outside prereq_files, runs
ab_benchmark_run, and prints efficiency_report summaries for --later-calls 10
and 20.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from experiments.ab_always_on_glossary_naming.always_on_ab_score import (
    score_always_on_ab_task,
)
from nn.operations.efficiency.ab_benchmark_run import load_ab_plan, run_ab_benchmark
from nn.operations.efficiency.efficiency_report import render_markdown, summarize_variants

EXP_DIR = Path(__file__).resolve().parent
DEFAULT_PLAN = EXP_DIR / "always_on_ab__plan.json"


def verify_scorer_hash(plan_path: Path) -> str:
    raw = json.loads(plan_path.read_text(encoding="utf-8"))
    scorer_rel = raw.get("scorer_file")
    expected = raw.get("scorer_sha256")
    if not scorer_rel or not expected:
        raise ValueError(f"{plan_path}: missing scorer_file or scorer_sha256")
    scorer_path = (plan_path.parent / scorer_rel).resolve()
    actual = hashlib.sha256(scorer_path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"scorer hash mismatch: {scorer_path} has {actual}, plan pins {expected}")
    return actual


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the frozen always-on AGENTS vs Glossary+Naming A/B.")
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN, help="Path to always_on_ab__plan.json")
    parser.add_argument("--output", type=Path, required=True, help="Output runs.jsonl path")
    parser.add_argument("--logs-dir", type=Path, default=None, help="Directory for harness logs")
    args = parser.parse_args(argv)

    scorer_sha = verify_scorer_hash(args.plan)
    plan = load_ab_plan(args.plan)
    logs_dir = args.logs_dir or (args.output.parent / "logs")

    # Isolate every variant in an empty temp directory outside the NN repo so
    # neither agy (--add-dir) nor claude auto-loads repo-root AGENTS.md/CLAUDE.md.
    with tempfile.TemporaryDirectory(prefix="nn_always_on_ab_cwd_") as empty_cwd:
        isolated_variants = tuple(replace(v, cwd=empty_cwd) for v in plan.variants)
        isolated_plan = replace(plan, variants=isolated_variants)
        records = run_ab_benchmark(
            isolated_plan,
            output_jsonl=args.output,
            logs_dir=logs_dir,
            scorer=score_always_on_ab_task,
            base_dir=args.plan.parent,
        )

    failures = [r for r in records if r.status != "ok"]
    print(f"Plan: {plan.name} | seed={plan.seed} | order={plan.order} | scorer_sha256={scorer_sha}")
    print(f"Total runs: {len(records)} | OK: {len(records) - len(failures)} | Failed: {len(failures)}")
    for later in (10, 20):
        print(f"\n=== Efficiency Report (--later-calls {later}) ===")
        summaries = summarize_variants(records, later)
        print(render_markdown(summaries, failures, later))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
