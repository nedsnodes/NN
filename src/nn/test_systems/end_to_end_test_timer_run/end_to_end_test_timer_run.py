"""Decide whether an end_to_end_test suite is due, and if so run it once: the job ned-box's systemd user timer runs.

Usage (the timer runs it every 15 minutes; run it by hand the same way):
    uv run --project ~/NN python -m nn.test_systems.end_to_end_test_timer_run [--dry-run]

A suite is due when either holds (test_systems__HLD, sections 4 and 5):
  - origin/main's newest SHA hasn't been attempted, and the commits since the last attempted SHA change a path
    the suite watches (for the lifecycle suite: src/nn/agent_systems/named_agents/ and the end_to_end_test files in src/nn/test_systems/).
    Exported docs don't count: of the Markdown files there, only prompts change what an agent does;
  - the suite's last run started 7 or more days ago (catches outside changes, such as a claude update).
A SHA is attempted once, whatever its outcome, so a broken merge can't repeat a paid run every 15 minutes; the
weekly run or a run by hand tries again. The suite itself records results and alerts maintenance_manager; this job only
picks the SHA and keeps its own state in ~/.local/state/nn-tests/end_to_end_test_timer.json.

Output is one JSON object on stdout. output_state: "not_due" (nothing to do), "due" (--dry-run only: a suite
would run), "passed" (the suite ran and passed),
"not_passed" (it ran and reported fail, step_malfunctioned or error; the suite has already alerted where it should)
or "error" (this job couldn't decide: git, its state file, or the suite's output). A suite that reports busy (another
run holds its lock) ran nothing: the job records nothing and the next tick tries again. Exit 0 for not_due, due and
passed, 1 for not_passed, 2 for error. --dry-run fetches and reports what it would run, and runs nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

END_TO_END_TEST_TIMER_TOOL_NAME = "end_to_end_test_timer_run"
END_TO_END_TEST_TIMER_EXIT_CODES = {"not_due": 0, "due": 0, "passed": 0, "not_passed": 1}
END_TO_END_TEST_TIMER_WEEK_S = 7 * 24 * 3600
END_TO_END_TEST_TIMER_SUITE_TIMEOUT_S = 40 * 60  # the suite stops itself at 30 minutes; this is only a backstop


@dataclass(frozen=True)
class EndToEndTestSuite:
    name: str
    module: str
    watched_paths: tuple[str, ...]
    arguments: tuple[str, ...]


END_TO_END_TEST_SUITES = (
    EndToEndTestSuite(
        name="named_agent_lifecycle",
        module="nn.test_systems.named_agent_lifecycle_end_to_end_test",
        watched_paths=(
            "src/nn/agent_systems/named_agents/",
            "src/nn/test_systems/named_agent_lifecycle_end_to_end_test/",
            "src/nn/test_systems/end_to_end_test_timer_run/",
            "src/nn/test_systems/test_run_record__common.py",
        ),
        arguments=("--config", str(Path.home() / ".config" / "nn-agents" / "nn-agents__test.json")),
    ),
)

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class EndToEndTestTimerPaths:
    checkout: Path = field(default_factory=lambda: Path.home() / "NN-test")
    state: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-tests" / "end_to_end_test_timer.json")


class EndToEndTestTimerError(Exception):
    """git, the state file or a suite's output was unusable, so the job couldn't decide or record."""


def read_end_to_end_test_timer_state(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EndToEndTestTimerError(
            f"can't read {path} ({error}); it isn't overwritten. Fix or delete it, and every suite runs once on its next tick"
        ) from error
    if not isinstance(state, dict):
        raise EndToEndTestTimerError(f"{path} holds a JSON {type(state).__name__}, not an object; fix or delete it")
    return state


def write_end_to_end_test_timer_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(state, file, indent=2)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def git(paths: EndToEndTestTimerPaths, run: Runner, *arguments: str) -> str:
    command = ["git", "-C", str(paths.checkout), "-c", "core.quotepath=off", *arguments]  # else git writes café.py as "caf\303\251.py"
    try:
        completed = run(command, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise EndToEndTestTimerError(f"git {arguments[0]} failed to run: {error}") from error
    if completed.returncode != 0:
        raise EndToEndTestTimerError(f"git {' '.join(arguments)} in {paths.checkout} exited {completed.returncode}: {completed.stderr.strip()[-300:]}")
    return completed.stdout


def find_end_to_end_test_due_reason(suite: EndToEndTestSuite, record: dict, main_sha: str, now: float, paths: EndToEndTestTimerPaths, run: Runner) -> str:
    """Why suite should run on main_sha now, or "" if it shouldn't."""
    last_run_at = record.get("last_run_at")
    if not isinstance(last_run_at, (int, float)) or now - last_run_at >= END_TO_END_TEST_TIMER_WEEK_S:
        return "weekly run" if isinstance(last_run_at, (int, float)) else "first run"
    attempted = record.get("last_attempted_sha")
    if attempted == main_sha:
        return ""
    changed = git(paths, run, "diff", "--name-only", "--no-renames", f"{attempted}..{main_sha}").splitlines()
    code = [path for path in changed if not path.endswith(".md") or path.endswith("__prompt.md")]
    touched = sorted({path for path in code if path.startswith(suite.watched_paths)})
    return f"main changed {', '.join(touched[:5])}" if touched else ""


def run_end_to_end_test_suite(suite: EndToEndTestSuite, main_sha: str, run: Runner, python: str) -> dict:
    command = [python, "-m", suite.module, *suite.arguments, "--sha", main_sha]
    try:
        completed = run(command, capture_output=True, text=True, timeout=END_TO_END_TEST_TIMER_SUITE_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise EndToEndTestTimerError(f"{suite.name} failed to run: {error}; check tmux ls for trial sessions left running") from error
    try:
        output = json.loads(completed.stdout)
        output["output_state"]
    except (ValueError, KeyError, TypeError) as error:
        raise EndToEndTestTimerError(f"{suite.name} exited {completed.returncode} with no JSON result: {completed.stderr.strip()[-300:]}") from error
    return output


def run_end_to_end_test_timer(paths: EndToEndTestTimerPaths, run: Runner, clock: Callable[[], float], python: str, *, dry_run: bool) -> dict:
    state = read_end_to_end_test_timer_state(paths.state)
    git(paths, run, "fetch", "--quiet", "origin")
    main_sha = git(paths, run, "rev-parse", "origin/main").strip()
    output: dict = {"output_state": "not_due", "main_sha": main_sha, "dry_run": dry_run, "changed": False, "suites": {}, "reasons": [], "warnings": []}
    for suite in END_TO_END_TEST_SUITES:
        record = state.get(suite.name, {})
        reason = find_end_to_end_test_due_reason(suite, record, main_sha, clock(), paths, run)
        if not reason:
            output["suites"][suite.name] = {"due": False}
            continue
        if dry_run:
            output["suites"][suite.name] = {"due": True, "reason": reason}
            output["changed"] = True
            output["output_state"] = "due"
            output.setdefault("planned_actions", []).append(f"run {suite.name} on {main_sha[:12]} ({reason})")
            continue
        started = clock()
        result = run_end_to_end_test_suite(suite, main_sha, run, python)
        outcome = result["output_state"]
        output["suites"][suite.name] = {"due": True, "reason": reason, "outcome": outcome, "reasons": result.get("reasons", [])}
        if outcome == "busy":  # another run holds the lock: nothing ran or was recorded, so the next tick tries again
            continue
        output["changed"] = True
        record = {**record, "last_attempted_sha": main_sha, "last_run_at": started, "last_outcome": outcome}
        if outcome == "pass":
            record["last_passed_sha"] = main_sha
        state[suite.name] = record
        write_end_to_end_test_timer_state(paths.state, state)
        if outcome == "pass" and output["output_state"] == "not_due":
            output["output_state"] = "passed"
        elif outcome != "pass":
            output["output_state"] = "not_passed"
    return output


def build_end_to_end_test_timer_run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"uv run --project ~/NN python -m nn.test_systems.{END_TO_END_TEST_TIMER_TOOL_NAME}",
        allow_abbrev=False,
        description=(
            "Exit 0 if no suite was due or every suite that ran passed, 1 if a suite ran and didn't pass, 2 if it "
            "couldn't decide. Runs each end_to_end_test suite that is due (a new main SHA touching its paths, or weekly)."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="fetch and report which suites are due; run nothing, record nothing")
    return parser


def print_end_to_end_test_timer_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{END_TO_END_TEST_TIMER_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return END_TO_END_TEST_TIMER_EXIT_CODES.get(output["output_state"], 2)


def main(
    arguments: Sequence[str],
    paths: EndToEndTestTimerPaths | None = None,
    run: Runner = subprocess.run,
    clock: Callable[[], float] = time.time,
    python: str = sys.executable,
) -> int:
    args = build_end_to_end_test_timer_run_parser().parse_args(arguments)
    try:
        output = run_end_to_end_test_timer(paths or EndToEndTestTimerPaths(), run, clock, python, dry_run=args.dry_run)
    except EndToEndTestTimerError as error:
        return print_end_to_end_test_timer_output({"output_state": "error", "changed": None, "reasons": [str(error)]}, f"error: {error}")
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        reason = f"unexpected {type(error).__name__}: {error}"
        return print_end_to_end_test_timer_output({"output_state": "error", "changed": None, "reasons": [reason]}, f"error: {reason}")
    summary = None if output["output_state"] in ("not_due", "due", "passed") else f"{output['output_state']}: {json.dumps(output['suites'])}"
    return print_end_to_end_test_timer_output(output, summary)


if __name__ == "__main__":
    sys.stderr.write(
        f"{END_TO_END_TEST_TIMER_TOOL_NAME}: run it as a package: uv run --project ~/NN python -m nn.test_systems.{END_TO_END_TEST_TIMER_TOOL_NAME}\n"
    )
    sys.exit(2)
