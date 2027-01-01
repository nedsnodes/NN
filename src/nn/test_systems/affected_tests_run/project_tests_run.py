"""Run all the test commands of a project other than NN, for affected_tests_run (test_systems__contract, section 7)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, suppress
from pathlib import Path

from nn.common.project_settings__common import FolderCommand, environment_without_nn_python

COMMAND_LIMIT_S = 1200
CANT_RUN_CODES = {126: "can't be run", 127: "wasn't found"}  # bash's own exit codes

CommandRunner = Callable[[str, Path, Mapping[str, str], float], int | None]


def run_project_command(command: str, folder: Path, environment: Mapping[str, str], limit_s: float) -> int | None:
    """Run the command with bash and return its exit code, or None if it took longer than limit_s. Its output goes to stderr.
    Whatever it started is ended with it, also when this program is stopped."""
    with subprocess.Popen(["bash", "-c", command], cwd=folder, env=environment, stdin=subprocess.DEVNULL, stdout=sys.stderr, start_new_session=True) as program:
        try:
            return program.wait(limit_s)
        except subprocess.TimeoutExpired:
            return None
        finally:
            with suppress(ProcessLookupError):  # nothing is left
                os.killpg(program.pid, signal.SIGKILL)


def run_project_tests(root: Path, tests: tuple[FolderCommand, ...], run_command: CommandRunner, turn: Callable[[], AbstractContextManager[None]]) -> dict:
    environment = environment_without_nn_python(os.environ)
    results, reasons = [], []
    with turn():
        for folder, command in tests:
            problem = None
            try:
                code = run_command(command, root / folder, environment, COMMAND_LIMIT_S)
            except OSError as error:
                problem = f"couldn't be started: {error}"
            else:
                if code is None:
                    problem = f"was stopped, because it ran for over {COMMAND_LIMIT_S // 60} minutes"
                elif code in CANT_RUN_CODES:
                    problem = f"exited {code}, which means that a program {CANT_RUN_CODES[code]}: its output above says which"
            if problem:
                reasons.append(f"{command!r} in {root / folder} {problem}")
            results.append({"folder": folder, "command": command, "result": "error" if problem else "failed" if code else "passed"})
    found = {entry["result"] for entry in results}
    state = next(state for state in ("error", "failed", "passed") if state in found)
    return {"output_state": state, "dry_run": False, "reasons": reasons, "results": results, "warnings": []}


if __name__ == "__main__":
    print("project_tests_run: run uv run python -m nn.test_systems.affected_tests_run instead", file=sys.stderr)
    sys.exit(2)
