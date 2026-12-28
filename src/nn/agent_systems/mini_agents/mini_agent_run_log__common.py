"""Write down each run of a mini-agent: when, which kind, model and effort, who started it, what it cost and how it ended.

A mini-agent keeps no transcript, so without this log nothing would show it. The functions that run one, run_mini_agent_job for Claude and
run_codex_reader for GPT, have the decorator log_mini_agent_run. It appends one line to ~/.local/state/NN_logs/agent_systems/mini_agent_runs/DATE.jsonl
and never changes or stops a run. run and session are those of the calling program in program_run_log; pack_sha256 says which version of the prompt ran.
Claude's code reviews aren't in it: the merge gate's review log has them.
"""

from __future__ import annotations

import functools
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nn.common.program_run_log__common import RUN_VARIABLE, SESSION_VARIABLE, checkout_of_the_code, split_command_line, who_started_it

MINI_AGENT_RUNS_FOLDER = ".local/state/NN_logs/agent_systems/mini_agent_runs"
# The first keeps a review log of its own, and both promise to log nothing when they replay the review of an old commit.
UNLOGGED_PROGRAMS = ("pull_request_mini_agent_review", "pull_request_review_replay")
_COPIED_FIELDS = ("kind", "model", "pack_sha256", "cost_usd", "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


def write_mini_agent_run(record: dict[str, Any], effort: str | None, seconds: float) -> None:
    now = time.gmtime()
    program = split_command_line(sys.orig_argv)
    if program and program[0].rpartition(".")[2] in UNLOGGED_PROGRAMS:
        return
    line = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", now),
        **{key: record.get(key) for key in _COPIED_FIELDS},
        "effort": effort,
        "seconds": round(seconds, 1),
        "output_state": record.get("output_state"),
        "program": program[0] if program else "",
        "run": os.environ.get(RUN_VARIABLE, "").partition(" ")[0],
        "session": os.environ.get(SESSION_VARIABLE, ""),
        "started_by": who_started_it(),
        "checkout": checkout_of_the_code(),
    }
    file = Path.home() / MINI_AGENT_RUNS_FOLDER / time.strftime("%Y-%m-%d.jsonl", now)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as log:
        log.write(json.dumps(line) + "\n")


def log_mini_agent_run[**P](run_job: Callable[P, dict[str, Any]]) -> Callable[P, dict[str, Any]]:
    """For a function whose first argument is the MiniAgentSetup and whose result is the answer record."""

    @functools.wraps(run_job)
    def run_and_log(*args: P.args, **kwargs: P.kwargs) -> dict[str, Any]:
        began = time.monotonic()
        record = run_job(*args, **kwargs)
        if "PYTEST_VERSION" not in os.environ:
            try:
                write_mini_agent_run(record, getattr(args[0], "effort", None), time.monotonic() - began)
            except Exception as error:  # noqa: BLE001 - a run that was paid for must never fail because of its log
                print(f"mini_agent_run_log: this run isn't in the log: {type(error).__name__}: {error}", file=sys.stderr)
        return record

    return run_and_log


if __name__ == "__main__":
    sys.stderr.write("mini_agent_run_log__common isn't a command: the functions that run a mini-agent use it\n")
    sys.exit(2)
