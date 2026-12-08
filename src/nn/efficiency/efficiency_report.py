"""Summarize A/B efficiency runs: quality first, then context-weighted cost.

Reads a runs.jsonl written by ab_benchmark_run (one RunRecord per line) and
prints, per variant, the measures in NN Token and Context Efficiency HLD,
section 2. Only status-ok runs are averaged; failed and timed-out runs are
counted and listed separately, never averaged in as zeros.

Context-weighted cost is in tokens, not money: tokens spent in the run, plus
the run's context growth times --later-calls (how many more calls the session
is expected to make, each of which re-reads that context). Prices differ by
provider and cache tier, so pricing is left to the reader.

The winner is the variant with the best mean quality; a variant whose quality
is unscored can't win on quality, and ties go to the lower context-weighted
cost. With no scored variant, the report says so and ranks by cost alone.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

from nn.efficiency.run_record__shared import RunRecord, RunRecordError, read_run_records


@dataclass(frozen=True)
class VariantSummary:
    variant: str
    harness: str
    model: str
    ok_runs: int
    failed_runs: int
    quality_mean: float | None
    quality_min: float | None
    quality_max: float | None
    tokens_spent_mean: float
    cache_read_mean: float
    context_end_mean: float
    context_fraction_mean: float
    context_growth_mean: float
    context_peak_max: int
    compactions_total: int
    wall_s_mean: float
    context_weighted_cost_mean: float


def tokens_spent(record: RunRecord) -> int:
    t = record.tokens
    return t.input_uncached + t.cache_write + t.cache_read + t.output


def context_weighted_cost(record: RunRecord, later_calls: int) -> int:
    return tokens_spent(record) + record.context.growth * later_calls


def summarize_variants(records: list[RunRecord], later_calls: int) -> list[VariantSummary]:
    groups: dict[str, list[RunRecord]] = {}
    for record in records:
        groups.setdefault(record.variant, []).append(record)
    summaries = []
    for variant, runs in groups.items():
        ok = [r for r in runs if r.status == "ok"]
        if not ok:
            summaries.append(_empty_summary(variant, runs))
            continue
        scores = [r.quality.value for r in ok if r.quality.value is not None]
        summaries.append(
            VariantSummary(
                variant=variant,
                harness=ok[0].harness,
                model=ok[0].model,
                ok_runs=len(ok),
                failed_runs=len(runs) - len(ok),
                quality_mean=statistics.fmean(scores) if scores else None,
                quality_min=min(scores) if scores else None,
                quality_max=max(scores) if scores else None,
                tokens_spent_mean=statistics.fmean(tokens_spent(r) for r in ok),
                cache_read_mean=statistics.fmean(r.tokens.cache_read for r in ok),
                context_end_mean=statistics.fmean(r.context.filled_end for r in ok),
                context_fraction_mean=statistics.fmean(r.context.fraction_end for r in ok),
                context_growth_mean=statistics.fmean(r.context.growth for r in ok),
                context_peak_max=max(r.context.filled_peak for r in ok),
                compactions_total=sum(r.context.compactions for r in ok),
                wall_s_mean=statistics.fmean(r.wall_s for r in ok),
                context_weighted_cost_mean=statistics.fmean(context_weighted_cost(r, later_calls) for r in ok),
            )
        )
    return rank_variants(summaries)


def rank_variants(summaries: list[VariantSummary]) -> list[VariantSummary]:
    """Best first: has ok runs, then scored, then higher mean quality, then lower context-weighted cost."""

    def key(s: VariantSummary):
        return (
            s.ok_runs == 0,
            s.quality_mean is None,
            -(s.quality_mean or 0.0),
            s.context_weighted_cost_mean,
        )

    return sorted(summaries, key=key)


def render_markdown(summaries: list[VariantSummary], failures: list[RunRecord], later_calls: int) -> str:
    lines = [
        f"Context-weighted cost = tokens spent + context growth x {later_calls} later calls (unpriced tokens).",
        "",
        "| Rank | Variant | Harness / model | OK / failed | Quality mean (min-max) | Tokens spent | Cache read | Context end (fraction) | Growth | Peak | Compactions | Wall s | Context-weighted cost |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for rank, s in enumerate(summaries, start=1):
        quality = "unscored" if s.quality_mean is None else f"{s.quality_mean:.3f} ({s.quality_min:.3f}-{s.quality_max:.3f})"
        lines.append(
            f"| {rank} | {s.variant} | {s.harness} / {s.model} | {s.ok_runs} / {s.failed_runs} | {quality} | "
            f"{s.tokens_spent_mean:,.0f} | {s.cache_read_mean:,.0f} | {s.context_end_mean:,.0f} ({s.context_fraction_mean:.1%}) | "
            f"{s.context_growth_mean:,.0f} | {s.context_peak_max:,} | {s.compactions_total} | {s.wall_s_mean:.1f} | "
            f"{s.context_weighted_cost_mean:,.0f} |"
        )
    if summaries and all(s.quality_mean is None for s in summaries):
        lines += ["", "No variant has quality scores, so the ranking is by context-weighted cost alone."]
    if failures:
        lines += ["", "Failed runs (not averaged):"]
        lines += [f"- {r.variant} / {r.task_id} / run {r.run_index}: {r.status}: {r.error}" for r in failures]
    return "\n".join(lines) + "\n"


def _empty_summary(variant: str, runs: list[RunRecord]) -> VariantSummary:
    return VariantSummary(
        variant=variant, harness=runs[0].harness, model=runs[0].model, ok_runs=0, failed_runs=len(runs),
        quality_mean=None, quality_min=None, quality_max=None, tokens_spent_mean=0.0, cache_read_mean=0.0,
        context_end_mean=0.0, context_fraction_mean=0.0, context_growth_mean=0.0, context_peak_max=0,
        compactions_total=0, wall_s_mean=0.0, context_weighted_cost_mean=0.0,
    )


def run_efficiency_report_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn.efficiency.efficiency_report",
        description="Summarize A/B efficiency runs from a runs.jsonl file.",
    )
    parser.add_argument("runs", type=Path, help="runs.jsonl written by ab_benchmark_run")
    parser.add_argument("--later-calls", type=int, default=10, help="later calls that re-read the context (default 10)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a Markdown table")
    args = parser.parse_args(argv)
    if args.later_calls < 0:
        parser.error("--later-calls must not be negative")
    try:
        records = list(read_run_records(args.runs))
    except (OSError, RunRecordError) as exc:
        print(f"efficiency_report: {exc}", file=sys.stderr)
        return 2
    if not records:
        print(f"efficiency_report: {args.runs} has no runs", file=sys.stderr)
        return 2
    summaries = summarize_variants(records, args.later_calls)
    failures = [r for r in records if r.status != "ok"]
    if args.json:
        json.dump({"later_calls": args.later_calls, "variants": [s.__dict__ for s in summaries]}, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render_markdown(summaries, failures, args.later_calls))
    return 0


if __name__ == "__main__":
    sys.exit(run_efficiency_report_cli())
