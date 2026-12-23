"""Run either v2 always-on A/B plan (tools-off or read-only MCP) with frozen scorer verification."""

from __future__ import annotations

import argparse
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from experiments.ab_always_on_glossary_naming.always_on_ab_run import verify_scorer_hash
from experiments.ab_always_on_glossary_naming.always_on_ab_v2_score import (
    score_always_on_ab_v2_task,
)
from nn.operations.efficiency.ab_benchmark_run import load_ab_plan, run_ab_benchmark
from nn.operations.efficiency.efficiency_report import render_markdown, summarize_variants


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a frozen v2 always-on A/B plan.")
    parser.add_argument("--plan", type=Path, required=True, help="Path to v2 plan JSON")
    parser.add_argument("--output", type=Path, required=True, help="Output runs.jsonl path")
    parser.add_argument("--logs-dir", type=Path, default=None, help="Directory for harness logs")
    args = parser.parse_args(argv)

    scorer_sha = verify_scorer_hash(args.plan)
    plan = load_ab_plan(args.plan)
    logs_dir = args.logs_dir or (args.output.parent / "logs")

    with tempfile.TemporaryDirectory(prefix="nn_always_on_ab_v2_cwd_") as empty_cwd:
        isolated_variants = tuple(replace(v, cwd=empty_cwd) for v in plan.variants)
        isolated_plan = replace(plan, variants=isolated_variants)
        records = run_ab_benchmark(
            isolated_plan,
            output_jsonl=args.output,
            logs_dir=logs_dir,
            scorer=score_always_on_ab_v2_task,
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
