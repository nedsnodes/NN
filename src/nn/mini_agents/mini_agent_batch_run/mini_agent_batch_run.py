"""Run one mini-agent job per brief, one after another, and total their cost. Imported by other tools; it has no CLI."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from nn.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentRecipe, run_mini_agent_job

JobRunner = Callable[..., dict]


def run_mini_agent_batch(
    recipe: MiniAgentRecipe,
    pack: MiniAgentContextPack,
    briefs: Sequence[str],
    *,
    cwd: Path,
    pack_dir: Path,
    job_runner: JobRunner = run_mini_agent_job,
) -> dict:
    """Run every brief on the same pack; return each job's record, in order, and the batch's total cost.

    A job that fails doesn't stop the batch: its record says output_state "error", and the caller decides what to do.
    """
    records = []
    total_cost_usd = 0.0
    for brief in briefs:
        record = job_runner(recipe, pack, brief, cwd=cwd, pack_dir=pack_dir)
        total_cost_usd += record.get("cost_usd") or 0.0  # a job that timed out has no cost
        records.append(record)
    return {"records": records, "total_cost_usd": round(total_cost_usd, 4)}


if __name__ == "__main__":
    print("mini_agent_batch_run: import run_mini_agent_batch from this module; it has no command of its own", file=sys.stderr)
    sys.exit(2)
