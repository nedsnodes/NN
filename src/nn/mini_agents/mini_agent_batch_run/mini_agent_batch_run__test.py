from pathlib import Path

from nn.mini_agents.mini_agent_batch_run.mini_agent_batch_run import run_mini_agent_batch
from nn.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentRecipe

RECIPE = MiniAgentRecipe(kind="cold-read", model="claude-sonnet-5-5", files=("AGENTS.md",), tools=("Read",), timeout_s=60)
PACK = MiniAgentContextPack(text="pack", sha256="0" * 64)


def run_batch(records: list[dict], tmp_path: Path) -> tuple[dict, list[str]]:
    briefs_run = []

    def job_runner(recipe, pack, brief, *, cwd, pack_dir):
        briefs_run.append(brief)
        return records[len(briefs_run) - 1]

    briefs = [f"brief {n}" for n in range(len(records))]
    return run_mini_agent_batch(RECIPE, PACK, briefs, cwd=tmp_path, pack_dir=tmp_path, job_runner=job_runner), briefs_run


def test_batch_runs_every_brief_in_order_and_totals_the_cost(tmp_path):
    records = [{"output_state": "answered", "cost_usd": 0.25}, {"output_state": "answered", "cost_usd": 0.5}]
    result, briefs_run = run_batch(records, tmp_path)
    assert result == {"records": records, "total_cost_usd": 0.75}
    assert briefs_run == ["brief 0", "brief 1"]


def test_a_failed_job_does_not_stop_the_batch(tmp_path):
    records = [{"output_state": "error", "wall_s": 60.0, "reasons": ["claude timed out after 60s"]}, {"output_state": "answered", "cost_usd": 0.5}]
    result, briefs_run = run_batch(records, tmp_path)
    assert result == {"records": records, "total_cost_usd": 0.5}
    assert briefs_run == ["brief 0", "brief 1"]
