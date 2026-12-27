"""Tell the author of a merge when GitHub's test run on main fails after it (test_systems__contract, section 8).

Usage: uv run --project ~/NN python -m nn.test_systems.main_test_failure_alert [--dry-run]

Each merge gets its own run on main, so the first failed run after a passed one names the merge at fault. A systemd timer on ned-box starts this
every 5 minutes. It reads GitHub's public API without a token.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message

MAIN_TEST_FAILURE_ALERT_TOOL_NAME = "main_test_failure_alert"
MAIN_TEST_FAILURE_ALERT_OWNER = "test_systems_manager"
MAIN_TEST_FAILURE_ALERT_STATE_FILE = Path.home() / ".local/state/nn-tests/main_test_failure_alert.json"
GITHUB_REPO = "nedsnodes/NN"
GITHUB_API = f"https://api.github.com/repos/{GITHUB_REPO}"
MAIN_RUNS_PATH = "/actions/workflows/ci.yml/runs?branch=main&event=push&per_page=100"
FAILED_CONCLUSIONS = ("failure", "timed_out", "startup_failure")
UNREACHABLE_LIMIT = 6  # half an hour of failed reads in a row, then exit 2, which alerts maintenance_manager

MESSAGE = """GitHub's tests on main fail since your merge, and the merge just before it passed: {title}
Run: {url}
1. See what failed: gh run view {run_id} --repo {repo} --log-failed
2. If your change caused it, fix it at once in a new pull request, or take the change back with one: git revert {sha}
3. If the failed test has nothing to do with your change, it probably fails only now and then: tell {owner} which test it is.
Others go on merging meanwhile, and nobody else gets this message, apart from {owner}. Answer {owner} in one line with what you do."""
NO_AUTHOR = "No named agent was found for this merge (branch: {branch}), so you are the only one who gets this message: please find who can fix it.\n\n"

Fetch = Callable[[str], object]
Runner = Callable[..., subprocess.CompletedProcess]


def fetch_github_json(path: str) -> object:
    request = urllib.request.Request(GITHUB_API + path, headers={"Accept": "application/vnd.github+json", "User-Agent": MAIN_TEST_FAILURE_ALERT_TOOL_NAME})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.load(answer)


def find_new_main_runs(runs: Sequence[dict], last_run: int) -> list[dict]:
    """The runs after last_run that have ended, oldest first, up to the first one that still goes: its result decides who broke main."""
    new = []
    for run in sorted(runs, key=lambda run: run["run_number"]):
        if run["run_number"] <= last_run:
            continue
        if run["status"] != "completed":
            break
        new.append(run)
    return new


def find_merge_branch(sha: str, fetch: Fetch) -> str:
    """The branch of the pull request that was merged as this commit, or an empty text."""
    pulls = fetch(f"/commits/{sha}/pulls")
    return next((pull["head"]["ref"] for pull in pulls if pull.get("merge_commit_sha") == sha), "")


def alert_main_test_failure(state_file: Path, fetch: Fetch, run: Runner, *, dry_run: bool) -> dict:
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else None
    before = json.dumps(state)
    output: dict = {"output_state": "nothing_new", "dry_run": dry_run, "changed": False, "reasons": [], "warnings": []}
    try:
        runs = fetch(MAIN_RUNS_PATH)["workflow_runs"]
        if state is None:  # the first time: report nothing that is already over
            ended = [entry for entry in runs if entry["status"] == "completed"]
            state = {"last_run": max((entry["run_number"] for entry in ended), default=0), "red_since": None}
        for entry in find_new_main_runs(runs, state["last_run"]):
            failed = entry["conclusion"] in FAILED_CONCLUSIONS
            if failed and state["red_since"] is None:
                branch = find_merge_branch(entry["head_sha"], fetch)
                output |= {"output_state": "main_broken", "run_url": entry["html_url"], "branch": branch}
                if dry_run:
                    return output
                if not send_main_test_failure(entry, branch, run, output):
                    return output | {"output_state": "error"}  # last_run stays before this run, so the next start tries again
                state["red_since"] = entry["run_number"]
            elif entry["conclusion"] == "success":
                state["red_since"] = None
            state["last_run"] = entry["run_number"]
            save_main_test_state(state_file, state, dry_run=dry_run)
        state["unreachable"] = 0
    except OSError as error:  # urllib's errors are OSErrors
        state = state or {"last_run": 0, "red_since": None}
        state["unreachable"] = state.get("unreachable", 0) + 1
        output["output_state"] = "error" if state["unreachable"] >= UNREACHABLE_LIMIT else "unreachable"
        output["reasons"].append(f"GitHub didn't answer, {state['unreachable']} times in a row: {error}")
        if state_file.exists():  # without a state, the next start is still the first one
            save_main_test_state(state_file, state, dry_run=dry_run)
        return output
    output["changed"] = json.dumps(state) != before and not dry_run
    if output["changed"]:
        save_main_test_state(state_file, state, dry_run=dry_run)
    return output


def send_main_test_failure(entry: dict, branch: str, run: Runner, output: dict) -> bool:
    """Whether at least one recipient has the message. One who doesn't is named in the output's warnings."""
    title = (entry.get("head_commit") or {}).get("message", entry["head_sha"]).splitlines()[0]
    text = MESSAGE.format(title=title, url=entry["html_url"], run_id=entry["id"], repo=GITHUB_REPO, sha=entry["head_sha"], owner=MAIN_TEST_FAILURE_ALERT_OWNER)
    author = branch.partition("/")[0] if "/" in branch else ""
    recipients = list(dict.fromkeys(filter(None, [author, MAIN_TEST_FAILURE_ALERT_OWNER])))
    if not author:
        text = NO_AUTHOR.format(branch=branch or "unknown") + text
    outcome = run_send_named_agent_message(MAIN_TEST_FAILURE_ALERT_TOOL_NAME, ",".join(recipients), text, run)
    output["sent_to"] = list(outcome.sent)
    if outcome.problem:
        output["warnings" if outcome.reached else "reasons"].append(outcome.problem)
    return outcome.reached


def save_main_test_state(state_file: Path, state: dict, *, dry_run: bool) -> None:
    if not dry_run:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(state) + "\n", encoding="utf-8")


def main(
    arguments: Sequence[str],
    state_file: Path = MAIN_TEST_FAILURE_ALERT_STATE_FILE,
    fetch: Fetch = fetch_github_json,
    run: Runner = subprocess.run,
) -> int:
    parser = argparse.ArgumentParser(
        prog=f"uv run --project ~/NN python -m nn.test_systems.{MAIN_TEST_FAILURE_ALERT_TOOL_NAME}",
        description="Exit 0 if main's newest test results on GitHub are handled: nothing new, or the merge that broke them was reported. "
        "Exit 2 if a report couldn't be sent, or GitHub hasn't answered for half an hour.",
        allow_abbrev=False,
    )
    parser.add_argument("--dry-run", action="store_true", help="say what would be reported; send and save nothing")
    options = parser.parse_args(arguments)
    try:
        output = alert_main_test_failure(state_file, fetch, run, dry_run=options.dry_run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output = {"output_state": "error", "changed": None, "reasons": [f"unexpected {type(error).__name__}: {error}"], "warnings": []}
    if output["output_state"] == "error":
        print(f"{MAIN_TEST_FAILURE_ALERT_TOOL_NAME}: {' '.join(output['reasons'][0].split())}", file=sys.stderr)
    print(json.dumps(output, indent=2))
    return 2 if output["output_state"] == "error" else 0


if __name__ == "__main__":
    print(f"{MAIN_TEST_FAILURE_ALERT_TOOL_NAME}: run uv run --project ~/NN python -m nn.test_systems.{MAIN_TEST_FAILURE_ALERT_TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
