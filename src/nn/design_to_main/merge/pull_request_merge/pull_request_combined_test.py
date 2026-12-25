"""Test a pull request combined with the latest commit of its base branch, just before pull_request_merge merges it.

PRs that each pass alone can still break main together (merge__HLD §2.5). This makes the files that the squash merge
would make, in a throwaway clone, and has the Unix user nn-merge-test run the repo's CI commands on them
(pull_request_combined_test_run). uv sync and the tests both run code from the PR, so neither runs as the user that
holds the merge gate's keys. Only a "passed" result lets a PR merge.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

COMBINED_TEST_USER = "nn-merge-test"
COMBINED_TEST_RUN_PATH = Path(__file__).with_name("pull_request_combined_test_run.py")
COMBINED_TEST_GIT_TIMEOUT_S = 60
# How long nn-merge-test's process may take, beyond the tests' own limit, to unpack the files and delete them. After the
# shorter time, timeout ends it as that user, since the merge gate can't kill another user's process.
COMBINED_TEST_STOP_GRACE_S = 8
COMBINED_TEST_REPORT_GRACE_S = 15
# What downloads each repo's packages. It runs first: when a download fails, the tests didn't run.
COMBINED_TEST_SYNC_COMMANDS: dict[str, tuple[tuple[str, str], ...]] = {
    "nedsnodes/NN": (("", "uv sync"), ("src/nn/tools/gdocs_tools/nn_gdocs", "uv sync --frozen")),
    "nedsnodes/nn-gdocs": (("", "uv sync"),),
}
# Each repo's CI commands after uv sync, with the folder each runs in. A test keeps NN's the same as ci.yml's.
COMBINED_TEST_COMMANDS: dict[str, tuple[tuple[str, str], ...]] = {
    "nedsnodes/NN": (
        ("", "uv run ruff check ."),
        ("", "uv run pytest"),
        ("src/nn/tools/gdocs_tools/nn_gdocs", "uv run --frozen pytest"),
        ("", "uv run python -m nn.PIA.prose_info.docs_export --verify-gate"),
    ),
    "nedsnodes/nn-gdocs": (("", "uv run ruff check ."), ("", "uv run pytest")),
}

Runner = Callable[..., subprocess.CompletedProcess]


class CombinedTestNotRunError(Exception):
    """The tests couldn't run, which says nothing about whether they would pass."""


class CombinedTestConflictError(Exception):
    """The PR and its base branch change the same lines, so only the author can combine them."""


@dataclass
class CombinedTestResult:
    output_state: str  # "passed", "failed", "conflict" or "not_run"
    base_sha: str | None = None
    tree_sha: str | None = None
    reasons: list[str] = field(default_factory=list)


def run_step(runner: Runner, cmd: list[str], what: str, timeout: float, stdin: bytes | None = None, conflict_exit: int | None = None) -> bytes:
    """Run one command and return its stdout. conflict_exit is the exit code that means a conflict, whose files stdout lists."""
    # A clean environment: the caller's holds the merge token.
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": "/dev/null"}
    try:
        done = runner(cmd, env=env, cwd="/", input=stdin, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CombinedTestNotRunError(f"couldn't {what}: {type(exc).__name__}") from None
    if done.returncode == conflict_exit:
        raise CombinedTestConflictError(", ".join(done.stdout.decode("utf-8", "replace").splitlines()[1:]))
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).decode("utf-8", "replace").strip().splitlines()
        raise CombinedTestNotRunError(f"couldn't {what} (exit {done.returncode}: {lines[-1] if lines else 'no message'})")
    return done.stdout


def describe_failure(result: dict) -> str:
    tests = f"; failed tests: {', '.join(result['failed_tests'])}" if result["failed_tests"] else ""
    return f"{result['command']} exited {result['returncode']}{tests}. The end of its output:\n{result['output_tail'].strip()}"


def run_pull_request_combined_test(repo: str, number: int, head: str, base: str, limit_s: float, runner: Runner = subprocess.run) -> CombinedTestResult:
    """Combine the PR's head with the latest base and run the repo's CI commands on the result, within limit_s seconds."""
    deadline = time.monotonic() + limit_s
    result = CombinedTestResult("not_run")
    try:
        commands = COMBINED_TEST_COMMANDS.get(repo)
        if commands is None:
            raise CombinedTestNotRunError(f"{repo} has no commands in COMBINED_TEST_COMMANDS")
        with tempfile.TemporaryDirectory(prefix="combined-test-") as folder:
            clone = f"{folder}/clone"
            url = f"https://github.com/{repo}.git"
            run_step(runner, ["git", "clone", "--quiet", "--bare", url, clone], f"clone {repo}", COMBINED_TEST_GIT_TIMEOUT_S)
            git = ["git", "-C", clone]
            run_step(
                runner, [*git, "fetch", "--quiet", "origin", f"refs/pull/{number}/head:refs/combined-test/head"], "fetch the PR", COMBINED_TEST_GIT_TIMEOUT_S
            )
            fetched = run_step(runner, [*git, "rev-parse", "refs/combined-test/head"], "read the PR's head", COMBINED_TEST_GIT_TIMEOUT_S).decode().strip()
            if fetched != head:
                raise CombinedTestNotRunError(f"GitHub served head {fetched[:7]}, not {head[:7]}; right after a push this clears in under a minute")
            result.base_sha = run_step(runner, [*git, "rev-parse", f"refs/heads/{base}"], f"read {base}", COMBINED_TEST_GIT_TIMEOUT_S).decode().strip()
            merge = [*git, "merge-tree", "--write-tree", "--name-only", "--no-messages", result.base_sha, head]
            merged = run_step(runner, merge, f"combine the PR with {base}", COMBINED_TEST_GIT_TIMEOUT_S, conflict_exit=1)
            result.tree_sha = merged.decode().strip()
            files = run_step(runner, [*git, "archive", "--format=tar", result.tree_sha], "pack the combined files", COMBINED_TEST_GIT_TIMEOUT_S)
        left_s = deadline - time.monotonic() - COMBINED_TEST_REPORT_GRACE_S
        spec = json.dumps({"limit_s": left_s, "sync": COMBINED_TEST_SYNC_COMMANDS[repo], "commands": commands})
        stop_s = max(1.0, left_s + COMBINED_TEST_STOP_GRACE_S)
        script = COMBINED_TEST_RUN_PATH.read_text(encoding="utf-8")
        report = json.loads(
            run_step(
                runner,
                ["sudo", "-n", "-H", "-u", COMBINED_TEST_USER, "/usr/bin/timeout", "-k", "5", str(stop_s), "/usr/bin/python3", "-I", "-c", script, spec],
                f"run the tests as {COMBINED_TEST_USER}",
                max(1.0, left_s + COMBINED_TEST_REPORT_GRACE_S),
                files,
            )
        )
        if report["state"] != "ran":
            raise CombinedTestNotRunError(report["reason"])
        failures = [describe_failure(command) for command in report["results"] if command["returncode"] != 0]
        ran_all = len(report["results"]) == len(commands)
    except CombinedTestConflictError as exc:
        result.output_state = "conflict"
        result.reasons = [
            f"conflicts with {base} at {result.base_sha[:7]} in {exc}: merge origin/{base} into the branch, resolve the conflict and get the new head reviewed"
        ]
        return result
    except (CombinedTestNotRunError, OSError, ValueError, KeyError, IndexError) as exc:
        result.reasons = [
            f"the combined test didn't run, so nothing is known about the PR's tests: {exc}. Run the merge again; if this repeats, tell design_to_main_manager"
        ]
        return result
    if failures or not ran_all:
        result.output_state = "failed"
        result.reasons = [f"failed when combined with {base} at {result.base_sha[:7]}: {failure}" for failure in failures] or ["a command gave no result"]
        return result
    result.output_state = "passed"
    return result


if __name__ == "__main__":
    sys.stderr.write("pull_request_combined_test: Run the merge tool instead: uv run python -m nn.design_to_main.merge.pull_request_merge\n")
    sys.exit(2)
