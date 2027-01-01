"""Run all of NN's unit tests on the newest main when that is due, and find the merge that broke a test (test_systems__contract, section 9).

Usage (a systemd timer on ned-box starts it every 15 minutes):
    uv run --project ~/NN python -m nn.test_systems.all_tests_timer_run [--dry-run]

Before a merge, only the tests that the change can affect run. This job catches what they miss. Several merges stand behind one run, so the
newest isn't always at fault: the failed test files run again on the merges in between, by halves, until the first one with the failure is found.
Once a day, when no such run is due, the tests with random input get an hour with new input.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from http.client import HTTPException
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.test_systems.affected_tests_run.affected_tests_run import AFFECTED_TESTS_MAX_PROCESSES, NN_GDOCS_PROJECT
from nn.test_systems.all_tests_timer_run.random_input_long_run import (
    RANDOM_INPUT_REPORT,
    RANDOM_INPUT_SECONDS,
    choose_random_input_files,
    name_random_input_day,
    run_random_input_file,
)
from nn.test_systems.test_temp_folder__common import find_test_memory_folder

ALL_TESTS_TIMER_TOOL_NAME = "all_tests_timer_run"
ALL_TESTS_TIMER_EXIT_CODES = {"not_due": 0, "due": 0, "passed": 0, "failed": 0, "random_input_due": 0, "random_input_tested": 0}
GITHUB_REPO = "nedsnodes/NN"
GITHUB_API = f"https://api.github.com/repos/{GITHUB_REPO}"
ALL_TESTS_OWNER = "test_systems_manager"
ALL_TESTS_WAIT_S = 3 * 3600
ALL_TESTS_WAIT_FACTOR = 20  # the tests take at most a twentieth of the time, however long they get
ALL_TESTS_LIMIT_S = 2 * 3600
SHOWN_TESTS_MAX = 10
ALL_TEST_FOLDERS = {"": ["src"], NN_GDOCS_PROJECT: ["src", "tests"]}  # by the folder of the uv project that runs them; "" is NN's own

MERGE_REPORT = """Tests on main fail since the merge of {branch}: {title}
{tests}
{who}
1. Run their files again on the newest main, in a worktree without changes, after git fetch origin && git switch --detach origin/main:
{commands}
2. If the merge caused the failure, fix it at once in a new pull request, or take the merge back with one: git revert {sha}
3. If a test fails for another reason, tell {owner} which one and why.
Others go on merging meanwhile."""
AUTHOR_ACTS = "{author} merged this, so {author} does the steps below and tells {owner} in one line what was done. Only {author} and {owner} get this message."
OWNER_ASKS_AUTHOR = (
    "{author} merged this, but may not have this message. {owner}: ask {author}, or find someone else who can fix it, and see that the steps below are done."
)
OWNER_ACTS = "It isn't known which agent merged this, so only {owner} has this message. {owner}: find who can fix it, and see that the steps below are done."
NO_MERGE_REPORT = """Tests on main fail at {sha}, and no merge was found that broke them, because {reason}
{tests}
{owner}: find the cause, and have the tests' owner fix it. To run their files again on the newest main:
{commands}"""
CHANCE_REPORT = """Tests on main failed once at {sha} and passed when they ran again, so they fail by chance:
{tests}
{owner}: have the tests' owner fix the cause. Nobody else has this message."""

Fetch = Callable[[str], object]
Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class AllTestsTimerPaths:
    checkout: Path = field(default_factory=lambda: Path.home() / "NN-all-tests")
    state: Path = field(default_factory=lambda: Path.home() / ".local/state/nn-tests/all_tests_timer.json")
    results: Path = field(default_factory=lambda: Path.home() / ".local/state/NN_logs/test_systems/all_tests.jsonl")


class AllTestsTimerError(Exception):
    """git or pytest gave no verdict, or a failure could be reported to nobody."""


def fetch_github_json(path: str) -> object:
    request = urllib.request.Request(GITHUB_API + path, headers={"Accept": "application/vnd.github+json", "User-Agent": ALL_TESTS_TIMER_TOOL_NAME})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.load(answer)


def find_merge_branch(sha: str, fetch: Fetch) -> str:
    """The branch of the pull request that was merged as this commit, or an empty text."""
    pulls = fetch(f"/commits/{sha}/pulls")
    return next((pull["head"]["ref"] for pull in pulls if pull.get("merge_commit_sha") == sha), "")


def git(checkout: Path, run: Runner, *arguments: str) -> str:
    completed = run(["git", "-C", str(checkout), *arguments], capture_output=True, text=True, timeout=300)
    if completed.returncode != 0:
        raise AllTestsTimerError(f"git {' '.join(arguments)} in {checkout} exited {completed.returncode}: {completed.stderr.strip()[-300:]}")
    return completed.stdout.strip()


def fetch_main(checkout: Path, run: Runner) -> str:
    """Bring the checkout, cloned the first time, up to date with GitHub, and return main's newest commit."""
    if not checkout.exists():
        checkout.parent.mkdir(parents=True, exist_ok=True)
        git(checkout.parent, run, "clone", "--quiet", f"https://github.com/{GITHUB_REPO}.git", str(checkout))
    git(checkout, run, "fetch", "--quiet", "origin")
    return git(checkout, run, "rev-parse", "origin/main")


def split_by_project(tests: Iterable[str]) -> dict[str, list[str]]:
    """What pytest must run to see these tests again, by project: their files, or all tests of a project where a whole folder failed.

    A folder fails when its conftest.py can't be loaded. Given that folder or a file in it, pytest doesn't even start.
    """
    files: dict[str, set[str]] = {"": set(), NN_GDOCS_PROJECT: set()}
    for test in tests:
        file = test.partition("::")[0]
        project = NN_GDOCS_PROJECT if file.startswith(f"{NN_GDOCS_PROJECT}/") else ""
        files[project].add(file.removeprefix(f"{project}/"))
    return {project: sorted(names) if all(name.endswith(".py") for name in names) else ALL_TEST_FOLDERS[project] for project, names in files.items()}


def find_failing_tests(checkout: Path, sha: str, run: Runner, only: Iterable[str] | None = None) -> set[str]:
    """The tests that fail at this commit: of all, or of the files of only. Files that don't exist there have no failing test."""
    git(checkout, run, "checkout", "--quiet", "--force", "--detach", sha)
    chosen = ALL_TEST_FOLDERS if only is None else split_by_project(only)
    failing = set()
    for project, files in chosen.items():
        folder = checkout / project
        files = [file for file in files if (folder / file).exists()]
        if not files:
            continue
        processes = [] if project else ["-n", str(AFFECTED_TESTS_MAX_PROCESSES)]  # nn_gdocs sets its own number
        with tempfile.TemporaryDirectory(prefix="nn-all-tests-", dir=find_test_memory_folder(), ignore_cleanup_errors=True) as temporary:
            cache = Path(temporary) / "cache"
            options = ["-q", "--tb=no", "--continue-on-collection-errors"]  # else one file that can't be imported stops all the others
            command = ["uv", "run", "--frozen", "pytest", *options, *processes, "-o", f"cache_dir={cache}", *files]
            environment = {**os.environ, "PYTEST_DEBUG_TEMPROOT": temporary}
            code = run(command, cwd=folder, env=environment, stdout=sys.stderr, timeout=ALL_TESTS_LIMIT_S).returncode
            if code in (0, 5):  # 5: these files hold no test at this commit
                continue
            record = cache / "v/cache/lastfailed"
            failed = json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
        if not failed:
            raise AllTestsTimerError(
                f"pytest in {folder} at {sha} exited {code} and names no failed test, so there is no verdict. Its output says why: journalctl --user -u nn-all-tests"
            )
        failing |= {f"{project}/{test}" if project else test for test in failed}
    return failing


def find_breaking_merges(checkout: Path, last_sha: str, sha: str, new: set[str], run: Runner) -> list[tuple[str | None, set[str]]]:
    """For each merge after last_sha that broke some of these tests: its commit and the tests. The commit is None for tests that now fail at last_sha too."""
    old = find_failing_tests(checkout, last_sha, run, new) & new
    breaks: list[tuple[str | None, set[str]]] = [(None, old)] if old else []
    left = new - old
    merges = git(checkout, run, "rev-list", "--first-parent", "--reverse", f"{last_sha}..{sha}").splitlines()
    while left:
        good, bad, broken = -1, len(merges) - 1, left  # merges[bad] has the failures in broken, and merges[good] has none of left
        while bad - good > 1:
            middle = (good + bad) // 2
            failing = find_failing_tests(checkout, merges[middle], run, left) & left
            if failing:
                bad, broken = middle, failing
            else:
                good = middle
        breaks.append((merges[bad], broken))
        left = left - broken
    return breaks


def list_tests(tests: Iterable[str]) -> str:
    names = sorted(tests)
    more = [f"- and {len(names) - SHOWN_TESTS_MAX} more"] if len(names) > SHOWN_TESTS_MAX else []
    return "\n".join([*(f"- {name}" for name in names[:SHOWN_TESTS_MAX]), *more])


def list_commands(tests: Iterable[str]) -> str:
    """The commands that run the tests' files without showing test code, from the top directory of a worktree."""
    lines = []
    for project, files in split_by_project(tests).items():
        if files:
            processes = f"-n {AFFECTED_TESTS_MAX_PROCESSES} " if files == ALL_TEST_FOLDERS[""] else ""
            command = f"uv run pytest {processes}--tb=no -q -rN --disable-warnings --continue-on-collection-errors {' '.join(files)}"
            lines.append(f"(cd {project} && {command})" if project else command)
    return "\n".join(lines)


def send(recipient: str, text: str, run: Runner, output: dict) -> bool:
    outcome = run_send_named_agent_message(ALL_TESTS_TIMER_TOOL_NAME, recipient, text, run)
    if outcome.problem:
        output["warnings"].append(f"{recipient} may not have the report that begins with {text.splitlines()[0]!r}: {outcome.problem}")
    return outcome.reached


def report_break(checkout: Path, sha: str | None, tests: set[str], reason: str, run: Runner, fetch: Fetch, output: dict) -> dict:
    """Tell the merge's author, if known, and then the owner. Raises if neither has the message."""
    values = {"owner": ALL_TESTS_OWNER, "tests": list_tests(tests), "commands": list_commands(tests)}
    branch, sent = "", []
    if sha is None:
        text = NO_MERGE_REPORT.format(sha=output["main_sha"], reason=reason, **values)
    else:
        try:
            branch = find_merge_branch(sha, fetch)
        except (OSError, HTTPException) as error:
            output["warnings"].append(f"GitHub didn't say which branch was merged as {sha}: {error}")
        author = branch.partition("/")[0] if "/" in branch else ""
        values |= {"sha": sha, "branch": branch or "an unknown branch", "title": git(checkout, run, "log", "-1", "--format=%s", sha), "author": author}
        if author not in ("", ALL_TESTS_OWNER) and send(author, MERGE_REPORT.format(who=AUTHOR_ACTS.format(**values), **values), run, output):
            sent.append(author)
        who = AUTHOR_ACTS if sent or author == ALL_TESTS_OWNER else OWNER_ASKS_AUTHOR if author else OWNER_ACTS
        text = MERGE_REPORT.format(who=who.format(**values), **values)
    if send(ALL_TESTS_OWNER, text, run, output):
        sent.append(ALL_TESTS_OWNER)
    if not sent:
        raise AllTestsTimerError(
            f"nobody is known to have the report on these failing tests: {', '.join(sorted(tests)[:SHOWN_TESTS_MAX])}. {'; '.join(output['warnings'])}"
        )
    return {"sha": sha, "branch": branch, "tests": sorted(tests), "sent_to": sent}


def try_random_input(paths: AllTestsTimerPaths, save: Callable[..., None], started: float, run: Runner, clock: Callable[[], float], output: dict) -> None:
    """Give the random-input tests of main their hour. Without such tests, output stays as it is."""
    sha = output["main_sha"]
    files = choose_random_input_files(git(paths.checkout, run, "ls-tree", "-r", "--name-only", sha).splitlines())
    if not files:
        return
    if output["dry_run"]:
        output |= {"output_state": "random_input_due", "changed": True, "planned_actions": [f"test {file} with random input on {sha}" for file in files]}
        return
    day = name_random_input_day(started)
    save(random_input_day=day)  # a run that breaks off isn't tried again every 15 minutes
    output |= {"changed": True, "random_input": []}
    git(paths.checkout, run, "checkout", "--quiet", "--force", "--detach", sha)
    failed = []
    for file in files:
        output_file = paths.results.parent / "random_input" / f"{day}_{Path(file).stem}.txt"
        output["random_input"].append(run_random_input_file(paths.checkout, file, RANDOM_INPUT_SECONDS / len(files), output_file, run, clock))
        if output["random_input"][-1]["output_state"] == "failed":
            failed.append(f"- {file}: {output_file}")
    started_at = datetime.fromtimestamp(started).astimezone().isoformat(timespec="seconds")
    append_json_line(paths.results.parent / "random_input.jsonl", {"started_at": started_at, "main_sha": sha, "random_input": output["random_input"]})
    if failed and not send(ALL_TESTS_OWNER, RANDOM_INPUT_REPORT.format(sha=sha, files="\n".join(failed), owner=ALL_TESTS_OWNER), run, output):
        raise AllTestsTimerError(f"nobody is known to have the report on random input: {'; '.join(failed)}. {'; '.join(output['warnings'])}")
    output["output_state"] = "random_input_tested"


def run_all_tests(paths: AllTestsTimerPaths, run: Runner, fetch: Fetch, clock: Callable[[], float], output: dict) -> None:
    """Fill in output as the run goes on, so that after an error it still says what was done."""
    state = json.loads(paths.state.read_text(encoding="utf-8")) if paths.state.exists() else {}
    main_sha = fetch_main(paths.checkout, run)
    output["main_sha"] = main_sha
    started = clock()
    wait = max(ALL_TESTS_WAIT_S, ALL_TESTS_WAIT_FACTOR * state.get("seconds", 0))

    def save(**changes: object) -> None:
        state.update(changes)
        write_file_atomically(paths.state, json.dumps(state, indent=2) + "\n", 0o600)

    if state and (main_sha == state["last_sha"] or started - state["started"] < wait):
        output["output_state"] = "not_due"
        if state.get("random_input_day") != name_random_input_day(started):
            try_random_input(paths, save, started, run, clock, output)
        return
    if output["dry_run"]:
        output |= {"output_state": "due", "changed": True, "planned_actions": [f"run all tests on {main_sha}"]}
        return

    last_sha = state.get("last_sha")
    save(started=started, last_sha=last_sha)  # a run without a verdict isn't tried again every 15 minutes
    output["changed"] = True
    try:
        once = find_failing_tests(paths.checkout, main_sha, run)
        failing = find_failing_tests(paths.checkout, main_sha, run, once) & once if once else set()
        chance = sorted(once - failing)
        output |= {"failing": sorted(failing), "chance_failures": chance}
        new = failing - set(state.get("failing", []))
        if new and last_sha:
            breaks = find_breaking_merges(paths.checkout, last_sha, main_sha, new, run)
        else:
            breaks = [(None, new)] if new else []
        reason = f"they now fail at {last_sha} too, where they passed before." if last_sha else "this was the job's first run."
        output["breaks"] = []
        for sha, tests in breaks:
            output["breaks"].append(report_break(paths.checkout, sha, tests, reason, run, fetch, output))
        chance_told = not chance or send(ALL_TESTS_OWNER, CHANCE_REPORT.format(sha=main_sha, tests=list_tests(chance), owner=ALL_TESTS_OWNER), run, output)
    finally:
        output["seconds"] = round(clock() - started)
        save(seconds=output["seconds"])
    save(last_sha=main_sha, failing=sorted(failing))
    output["output_state"] = "failed" if failing else "passed"
    append_json_line(paths.results, {"started_at": datetime.fromtimestamp(started).astimezone().isoformat(timespec="seconds"), **output})
    if not chance_told:
        raise AllTestsTimerError(
            f"nobody is known to have the report that these tests fail by chance: {', '.join(chance[:SHOWN_TESTS_MAX])}. {'; '.join(output['warnings'])}"
        )


def main(
    arguments: Sequence[str],
    paths: AllTestsTimerPaths | None = None,
    run: Runner = subprocess.run,
    fetch: Fetch = fetch_github_json,
    clock: Callable[[], float] = time.time,
) -> int:
    parser = ToolArgumentParser(
        tool_name=ALL_TESTS_TIMER_TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.test_systems.{ALL_TESTS_TIMER_TOOL_NAME}",
        description="Run all tests on main if that is due, and otherwise, once a day, the tests with random input. Exit 0 if nothing was due, or each new failure "
        "was reported; 2 if it couldn't tell or report.",
    )
    parser.add_argument("--dry-run", action="store_true", help="fetch main and say whether a run is due; test, send and save nothing")
    options = parser.parse_args(arguments)
    output: dict = {"output_state": "error", "dry_run": options.dry_run, "changed": False, "reasons": [], "warnings": []}
    if options.dry_run:
        output["planned_actions"] = []
    try:
        run_all_tests(paths or AllTestsTimerPaths(), run, fetch, clock, output)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        reason = str(error) if isinstance(error, AllTestsTimerError) else f"unexpected {type(error).__name__}: {error}"
        output |= {"output_state": "error", "reasons": [reason]}
    return print_tool_output(ALL_TESTS_TIMER_TOOL_NAME, output, ALL_TESTS_TIMER_EXIT_CODES)


if __name__ == "__main__":
    print(f"{ALL_TESTS_TIMER_TOOL_NAME}: run uv run --project ~/NN python -m nn.test_systems.{ALL_TESTS_TIMER_TOOL_NAME} instead", file=sys.stderr)
    sys.exit(2)
