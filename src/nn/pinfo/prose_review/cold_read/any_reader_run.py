"""Run one reader with the program of its model's company: claude, codex or agy. run_cold_read and glossary_definition_check call it; it is no command."""

from __future__ import annotations

import sys
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, run_mini_agent_job
from nn.pinfo.prose_review.cold_read.codex_reader_run import CODEX_MODEL_START, run_codex_reader
from nn.pinfo.prose_review.glossary_definition_check.agy_reader_run import AGY_MODEL_START, run_agy_reader


def run_any_reader(setup: MiniAgentSetup, pack: MiniAgentContextPack, brief: str, *, cwd: Path, pack_dir: Path) -> dict:
    """The reader's answer record, with its whole reply in result."""
    if setup.model.startswith(CODEX_MODEL_START):
        return run_codex_reader(setup, pack, brief, cwd=cwd)
    if setup.model.startswith(AGY_MODEL_START):
        return run_agy_reader(setup, pack, brief, cwd=cwd)
    return run_mini_agent_job(setup, pack, brief, cwd=cwd, pack_dir=pack_dir)


if __name__ == "__main__":
    print("any_reader_run: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
