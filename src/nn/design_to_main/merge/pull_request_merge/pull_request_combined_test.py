"""Test pull requests combined with the latest commit of their base branch, just before pull_request_merge merges them.

Usually that is one PR; those that wait to merge at the same time are tested together. PRs that each pass alone can still break main together (merge__HLD §2.5). This makes the files that the squash merge
would make, in a throwaway clone, and has the Unix user nn-merge-test run the repo's CI commands on them
(pull_request_combined_test_run). uv sync and the tests both run code from the PR, so neither runs as the user that
holds the merge gate's keys. Only a "passed" result lets a PR merge.
"""

from __future__ import annotations

import json
import re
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
COMBINED_TEST_GIT_IDENTITY = ("-c", "user.name=nn-merge-gate", "-c", "user.email=nn-merge-gate@localhost")  # Git makes no commit without one.
# How long nn-merge-test's process may take, beyond the tests' own limit, to unpack the files and delete them. After the
# shorter time, timeout ends it as that user, since the merge gate can't kill another user's process.
COMBINED_TEST_STOP_GRACE_S = 8
COMBINED_TEST_REPORT_GRACE_S = 15
# Each repo's commands, as [folder, command] pairs: sync downloads the packages and runs first, so a failed download means
# that the tests didn't run; commands are the rest of its CI, run at the same time. A test keeps NN's the same as ci.yml's.
# NN's are read from the combined files, so a PR that changes CI, or moves a folder CI uses, is tested with its own list.
COMBINED_TEST_COMMANDS_PATH = Path(__file__).resolve().with_name("pull_request_combined_test__commands.json")
COMBINED_TEST_NN_REPO = "nedsnodes/NN"
# Some command at the top of the repo must be this, or a PR could pass with no tests run.
COMBINED_TEST_REQUIRED_COMMAND = re.compile(r"uv run (--\S+ )*pytest( |$)")

Runner = Callable[..., subprocess.CompletedProcess]


class CombinedTestNotRunError(Exception):
    """The tests couldn't run, which says nothing about whether they would pass."""


class CombinedTestConflictError(Exception):
    """The PR and its base branch change the same lines, so only the author can combine them."""


@dataclass
class CombinedTestResult:
    output_state: str  # "passed", "failed", "conflict" or "not_run"
    base_sha: str | None = None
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


def read_commands(repo: str, runner: Runner, git: list[str], tree_sha: str) -> dict:
    """The repo's entry in COMBINED_TEST_COMMANDS_PATH: for NN, as the combined files have it, unless the PR moves the list."""
    text = COMBINED_TEST_COMMANDS_PATH.read_text(encoding="utf-8")
    if repo == COMBINED_TEST_NN_REPO:
        path = COMBINED_TEST_COMMANDS_PATH.relative_to(COMBINED_TEST_COMMANDS_PATH.parents[5]).as_posix()
        try:
            text = run_step(runner, [*git, "show", f"{tree_sha}:{path}"], "read the PR's own test commands", COMBINED_TEST_GIT_TIMEOUT_S).decode()
        except CombinedTestNotRunError:
            pass  # The PR moves the list, so the running copy's stands.
    return json.loads(text)[repo]


def describe_failure(result: dict) -> str:
    ended = "ran out of time" if result["returncode"] is None else f"exited {result['returncode']}"
    tests = f"; failed tests: {', '.join(result['failed_tests'])}" if result["failed_tests"] else ""
    return f"{result['command']} {ended}{tests}. The end of its output:\n{result['output_tail'].strip()}"


def run_pull_request_combined_test(repo: str, number: int, head: str, base: str, limit_s: float, runner: Runner = subprocess.run) -> CombinedTestResult:
    """Combine the PR's head with the latest base and run the repo's CI commands on the result, within limit_s seconds."""
    return run_pull_request_group_combined_test(repo, {number: head}, base, limit_s, runner)


def run_pull_request_group_combined_test(repo: str, heads: dict[int, str], base: str, limit_s: float, runner: Runner = subprocess.run) -> CombinedTestResult:
    """The same for several PRs, given as {number: head}: run the commands once, on the files that merging them all in this order would give."""
    deadline = time.monotonic() + limit_s
    result = CombinedTestResult("not_run")

    def run_git(args: list[str], what: str, **options: int) -> bytes:
        return run_step(runner, ["git", *args], what, max(1.0, min(COMBINED_TEST_GIT_TIMEOUT_S, deadline - time.monotonic())), **options)

    try:
        with tempfile.TemporaryDirectory(prefix="combined-test-") as folder:
            at = ["-C", f"{folder}/clone"]
            run_git(["clone", "--quiet", "--bare", f"https://github.com/{repo}.git", f"{folder}/clone"], f"clone {repo}")
            for number, head in heads.items():
                run_git([*at, "fetch", "--quiet", "origin", f"refs/pull/{number}/head:refs/combined-test/{number}"], f"fetch PR {number}")
                fetched = run_git([*at, "rev-parse", f"refs/combined-test/{number}"], f"read the head of PR {number}").decode().strip()
                if fetched != head:
                    raise CombinedTestNotRunError(f"GitHub served head {fetched[:7]}, not {head[:7]}; right after a push this clears in under a minute")
            result.base_sha = onto = run_git([*at, "rev-parse", f"refs/heads/{base}"], f"read {base}").decode().strip()
            for number, head in heads.items():
                merge = [*at, "merge-tree", "--write-tree", "--name-only", "--no-messages", onto, head]
                tree_sha = run_git(merge, f"combine PR {number} with {base}", conflict_exit=1).decode().strip()
                # The commit that a squash merge would make, for the next PR to be combined with.
                commit = [*at, *COMBINED_TEST_GIT_IDENTITY, "commit-tree", tree_sha, "-p", onto, "-m", f"PR {number}"]
                onto = run_git(commit, f"make the squashed commit of PR {number}").decode().strip()
            commands = read_commands(repo, runner, ["git", *at], tree_sha)
            if not any(folder == "" and COMBINED_TEST_REQUIRED_COMMAND.match(command) for folder, command in commands["commands"]):
                raise CombinedTestNotRunError(
                    f"{COMBINED_TEST_COMMANDS_PATH.name} has no command that starts with uv run pytest at the top of the repo; fix it in the PR"
                )
            files = run_git([*at, "archive", "--format=tar", tree_sha], "pack the combined files")
        left_s = deadline - time.monotonic() - COMBINED_TEST_REPORT_GRACE_S
        spec = json.dumps({"limit_s": left_s, "sync": commands["sync"], "commands": commands["commands"]})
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
    if failures:
        result.output_state = "failed"
        result.reasons = [f"failed when combined with {base} at {result.base_sha[:7]}: {failure}" for failure in failures]
        return result
    result.output_state = "passed"
    return result


if __name__ == "__main__":
    sys.stderr.write("pull_request_combined_test: Run the merge tool instead: uv run python -m nn.design_to_main.merge.pull_request_merge\n")
    sys.exit(2)
