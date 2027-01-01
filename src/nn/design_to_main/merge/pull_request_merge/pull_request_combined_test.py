"""Test pull requests combined with the latest commit of their base branch, just before pull_request_merge merges them.

Usually that is one PR; those that wait to merge at the same time are tested together. PRs that each pass alone can still break main together (merge__HLD §2.5). This makes the files that the squash merge
would make, in a throwaway clone, and has the Unix user nn-merge-test run the setup, checks and tests of the repo's
project_settings.json on them (pull_request_combined_test_run). For NN those run only the tests that the PR can affect: all_tests_timer_run runs
every test on main every few hours, which holds nobody up. uv sync and the tests both run code from the PR, so neither runs as the user that
holds the merge gate's keys. Only a "passed" result lets a PR merge.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from nn.common.installation_settings__common import PRIVATE_PROJECTS_FOLDERS
from nn.common.project_settings__common import (
    PROJECT_SETTINGS_FILE_NAME,
    ProjectSettings,
    ProjectSettingsError,
    has_required_test,
    parse_merge_settings,
    parse_project_settings,
    parse_review_settings,
)
from nn.design_to_main.git_and_github.fetch_with_token__common import CREDENTIAL_HELPER
from nn.test_systems.test_temp_folder__common import find_test_memory_folder

COMBINED_TEST_USER = "nn-merge-test"
COMBINED_TEST_END_TIMEOUT_S = 7  # longer than the 5 seconds after which timeout kills the tests
COMBINED_TEST_RUN_PATH = Path(__file__).with_name("pull_request_combined_test_run.py")
COMBINED_TEST_GIT_TIMEOUT_S = 60
COMBINED_TEST_GIT_LOGIN = ("-c", "credential.helper=", "-c", f"credential.helper={CREDENTIAL_HELPER}")
COMBINED_TEST_GIT_IDENTITY = ("-c", "user.name=nn-merge-gate", "-c", "user.email=nn-merge-gate@localhost")  # Git makes no commit without one.
# How long nn-merge-test's process may take, beyond the tests' own limit, to unpack the files and delete them. After the
# shorter time, timeout ends it as that user, since the merge gate can't kill another user's process.
COMBINED_TEST_STOP_GRACE_S = 8
COMBINED_TEST_REPORT_GRACE_S = 15
# Its exit 2 means that it couldn't tell whether the tests pass.
COMBINED_TEST_SELECTOR = "python -m nn.test_systems.affected_tests_run"

Runner = Callable[..., subprocess.CompletedProcess]


class CombinedTestNotRunError(Exception):
    """The tests couldn't run, which says nothing about whether they would pass."""


class ProjectSettingsFaultError(CombinedTestNotRunError):
    """A project_settings.json is wrong. The message says what to do, and running the merge again doesn't help."""


class CombinedTestConflictError(Exception):
    """The PR and its base branch change the same lines, so only the author can combine them."""


@dataclass
class CombinedTestResult:
    output_state: str  # "passed", "failed", "conflict" or "not_run"
    base_sha: str | None = None
    reasons: list[str] = field(default_factory=list)


def run_and_end_gently(
    cmd: list[str], *, env: dict[str, str], cwd: str, input: bytes | None, capture_output: bool, timeout: float, check: bool
) -> subprocess.CompletedProcess:
    """subprocess.run, but a command that is stopped or out of time first gets SIGTERM, and time to end. subprocess.run
    sends SIGKILL at once, which ends sudo before it has passed anything on, so the PR's tests would go on without it.
    The command gets a process group of its own, because some versions of sudo pass on no signal that comes from their own group."""
    pipe = subprocess.PIPE if capture_output else None
    with subprocess.Popen(cmd, env=env, cwd=cwd, stdin=None if input is None else subprocess.PIPE, stdout=pipe, stderr=pipe, process_group=0) as process:
        try:
            stdout, stderr = process.communicate(input, timeout=timeout)
        except BaseException:
            process.terminate()
            try:
                process.wait(timeout=COMBINED_TEST_END_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                process.kill()
            raise
    done = subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
    if check:
        done.check_returncode()
    return done


def run_step(
    runner: Runner, cmd: list[str], what: str, timeout: float, stdin: bytes | None = None, conflict_exit: int | None = None, token: str | None = None
) -> bytes:
    """Run one command and return its stdout. conflict_exit is the exit code that means a conflict, whose files stdout lists.
    token is only for git commands that read from GitHub."""
    # A clean environment: the caller's holds the merge token.
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": "/dev/null"}
    if token:
        env["GH_TOKEN"] = token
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


def read_settings(runner: Runner, git: list[str], tree_sha: str, base_sha: str, base: str) -> ProjectSettings:
    """The combined files' own settings, so that a PR that changes the commands is tested with them. But they must hold the test
    that the base's settings require, or a PR could pass with no tests run. They must also hold all that reviews and merges need:
    those read the settings on main, so once a wrong one is there, not even its repair could be reviewed and merged."""

    def find_files(revision: str, paths: list[str], what: str) -> list[str]:
        return run_step(runner, [*git, "ls-tree", "-z", "--name-only", revision, "--", *paths], what, COMBINED_TEST_GIT_TIMEOUT_S).decode().split("\0")[:-1]

    def read_text(revision: str, whose: str, repair: str) -> str:
        what = f"read {PROJECT_SETTINGS_FILE_NAME} of {whose}"
        if not find_files(revision, [PROJECT_SETTINGS_FILE_NAME], what):
            raise ProjectSettingsFaultError(f"{PROJECT_SETTINGS_FILE_NAME} is missing at the top of {whose}, and every repo needs it; {repair}")
        return run_step(runner, [*git, "show", f"{revision}:{PROJECT_SETTINGS_FILE_NAME}"], what, COMBINED_TEST_GIT_TIMEOUT_S).decode("utf-8", "replace")

    base_repair = f"no PR can merge until that is right on {base} itself, so tell the project's manager, who asks the user to have it repaired there"
    base_text = read_text(base_sha, base, base_repair)
    try:
        base_settings = parse_project_settings(base_text)
    except ProjectSettingsError as exc:
        raise ProjectSettingsFaultError(f"{exc}, in {base}; {base_repair}") from None

    whose, repair = f"the PR combined with {base}", "put that right in the PR"
    text = read_text(tree_sha, whose, repair)
    try:
        settings, review_settings = parse_project_settings(text), parse_review_settings(text)
        parse_merge_settings(text)
    except ProjectSettingsError as exc:
        raise ProjectSettingsFaultError(f"{exc}, in {whose}; {repair}") from None
    if settings.main_branch != base_settings.main_branch:
        raise ProjectSettingsFaultError(
            f"the PR changes main_branch in {PROJECT_SETTINGS_FILE_NAME}, and then no PR could merge until GitHub's default branch is changed too, "
            f"which only the user can do; take that change out of the PR, and tell the project's manager"
        )
    wanted = list(review_settings.reviewer_texts)
    if missing := sorted(set(wanted) - set(find_files(tree_sha, wanted, "look for the reviewers' files")) if wanted else []):
        raise ProjectSettingsFaultError(
            f"review_rules or review_brief_parts in {PROJECT_SETTINGS_FILE_NAME} names files that {whose} doesn't have: {', '.join(missing)}; {repair}"
        )
    if not has_required_test(settings.tests, base_settings.required_test):
        raise ProjectSettingsFaultError(
            f'tests in {PROJECT_SETTINGS_FILE_NAME} has no command with FOLDER "" that starts with {base_settings.required_test}, which required_test on {base} '
            "asks for; fix it in the PR"
        )
    return settings


def describe_failure(result: dict) -> str:
    ended = "ran out of time" if result["returncode"] is None else f"exited {result['returncode']}"
    tests = f"; failed tests: {', '.join(result['failed_tests'])}" if result["failed_tests"] else ""
    return f"{result['command']} {ended}{tests}. The end of its output:\n{result['output_tail'].strip()}"


def run_pull_request_combined_test(
    repo: str, number: int, head: str, base: str, limit_s: float, token: str, runner: Runner = run_and_end_gently
) -> CombinedTestResult:
    """Combine the PR's head with the latest base and run the repo's setup, checks and tests on the result, within limit_s seconds.
    token is one that may read the repo on GitHub."""
    return run_pull_request_group_combined_test(repo, {number: head}, base, limit_s, token, runner)


def run_pull_request_group_combined_test(
    repo: str, heads: dict[int, str], base: str, limit_s: float, token: str, runner: Runner = run_and_end_gently
) -> CombinedTestResult:
    """The same for several PRs, given as {number: head}: run the commands once, on the files that merging them all in this order would give."""
    deadline = time.monotonic() + limit_s
    # On ned-box's disk, whoever makes many files waits for everybody else who does, and the tests' time runs out.
    memory_folder = find_test_memory_folder()
    result = CombinedTestResult("not_run")

    def run_git(args: list[str], what: str, **options: int | str) -> bytes:
        return run_step(runner, ["git", *args], what, max(1.0, min(COMBINED_TEST_GIT_TIMEOUT_S, deadline - time.monotonic())), **options)

    try:
        with tempfile.TemporaryDirectory(prefix="combined-test-", dir=memory_folder) as folder:
            at = ["-C", f"{folder}/clone"]
            clone = [*COMBINED_TEST_GIT_LOGIN, "clone", "--quiet", "--bare", f"https://github.com/{repo}.git", f"{folder}/clone"]
            run_git(clone, f"clone {repo}", token=token)
            for number, head in heads.items():
                fetch = [*at, *COMBINED_TEST_GIT_LOGIN, "fetch", "--quiet", "origin", f"refs/pull/{number}/head:refs/combined-test/{number}"]
                run_git(fetch, f"fetch PR {number}", token=token)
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
            settings = read_settings(runner, ["git", *at], tree_sha, result.base_sha, base)
            # A repository of two commits, the base and the squash merge, so that the commands can ask Git what the PR changes.
            commit = [*at, *COMBINED_TEST_GIT_IDENTITY, "commit-tree", tree_sha, "-p", result.base_sha, "-m", f"PR {number}"]
            commit_sha = run_git(commit, "commit the combined files").decode().strip()
            run_git([*at, "update-ref", "refs/heads/combined-test", commit_sha], "commit the combined files")
            small_clone = ["clone", "--quiet", "--depth", "2", "--branch", "combined-test", f"file://{folder}/clone", f"{folder}/tree"]
            run_git(small_clone, "make a repository of the combined files")
            packed = io.BytesIO()
            with tarfile.open(fileobj=packed, mode="w") as archive:
                archive.add(f"{folder}/tree", arcname=".")
        left_s = deadline - time.monotonic() - COMBINED_TEST_REPORT_GRACE_S
        limits = {"limit_s": left_s, "memory_folder": memory_folder, "private_folders": [str(private) for private in PRIVATE_PROJECTS_FOLDERS]}
        spec = json.dumps(limits | {"sync": settings.setup, "commands": settings.checks + settings.tests})
        stop_s = max(1.0, left_s + COMBINED_TEST_STOP_GRACE_S)
        script = COMBINED_TEST_RUN_PATH.read_text(encoding="utf-8")
        report = json.loads(
            run_step(
                runner,
                ["sudo", "-n", "-H", "-u", COMBINED_TEST_USER, "/usr/bin/timeout", "-k", "5", str(stop_s), "/usr/bin/python3", "-I", "-c", script, spec],
                f"run the tests as {COMBINED_TEST_USER}",
                max(1.0, left_s + COMBINED_TEST_REPORT_GRACE_S),
                packed.getvalue(),
            )
        )
        if report["state"] != "ran":
            raise CombinedTestNotRunError(report["reason"])
        failed = [command for command in report["results"] if command["returncode"] != 0]
        failures = [describe_failure(command) for command in failed]
        # Exit 2 of the selector means that it couldn't tell, and a command that ran out of time (None) can't tell either.
        if failed and all(command["returncode"] is None or (command["returncode"] == 2 and COMBINED_TEST_SELECTOR in command["command"]) for command in failed):
            raise CombinedTestNotRunError("\n".join(failures))
    except CombinedTestConflictError as exc:
        result.output_state = "conflict"
        result.reasons = [
            f"conflicts with {base} at {result.base_sha[:7]} in {exc}: merge origin/{base} into the branch, resolve the conflict and get the new head reviewed"
        ]
        return result
    except (CombinedTestNotRunError, OSError, ValueError, KeyError, IndexError) as exc:
        what_to_do = "" if isinstance(exc, ProjectSettingsFaultError) else ". Run the merge again; if this repeats, tell design_to_main_manager"
        result.reasons = [f"the combined test didn't run, so nothing is known about the PR's tests: {exc}{what_to_do}"]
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
