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
from http.client import HTTPException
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

MESSAGE = """GitHub's tests on main fail since the merge of {branch}, and the last run with a result before it passed: {title}
Run: {url}
{who}
1. See which tests failed: gh run view {run_id} --repo {repo} --log-failed | grep -oE '(FAILED|ERROR) [^ ]+[.]py[^ ]*' (if it prints nothing, an earlier step failed and not a test: leave out the grep)
2. If the merge caused it, fix it at once in a new pull request, or take the merge back with one: git revert {sha}
3. If the failed test has nothing to do with the merge, it probably fails only now and then: {owner} has the test's owner fix it.
Others go on merging meanwhile."""
AUTHOR_ACTS = "{author} merged this, so {author} does the steps below and tells {owner} in one line what was done or which test fails by chance. Only {author} and {owner} get this message."
OWNER_ASKS_AUTHOR = (
    "{author} merged this, but may not have this message. {owner}: ask {author}, or find someone else who can fix it, and see that the steps below are done."
)
OWNER_ACTS = "The merge's branch names no agent, so only {owner} has this message. {owner}: find who can fix it, and see that the steps below are done."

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
    output: dict = {"output_state": "nothing_new", "dry_run": dry_run, "changed": False, "planned_actions": [], "reasons": [], "warnings": []}

    def save() -> None:
        output["changed"] = True
        if not dry_run:
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(json.dumps(state) + "\n", encoding="utf-8")

    try:
        runs = fetch(MAIN_RUNS_PATH)["workflow_runs"]
        is_first_start = state is None  # it only notes how main stands: nothing that is already over is reported
        state = state or {"last_run": 0, "red_since": None}
        for entry in find_new_main_runs(runs, state["last_run"]):
            failed = entry["conclusion"] in FAILED_CONCLUSIONS
            if failed and state["red_since"] is None and not is_first_start:
                branch = find_merge_branch(entry["head_sha"], fetch)
                if dry_run:
                    output["planned_actions"].append(f"report that {entry['html_url']} failed after the merge of {branch or 'an unknown branch'}")
                elif not send_main_test_failure(entry, branch, run, output):
                    return output | {"output_state": "error"}  # last_run stays before this run, so the next start tries again
                output |= {"output_state": "main_broken", "run_url": entry["html_url"], "branch": branch}
            if failed:
                state["red_since"] = state["red_since"] or entry["run_number"]
            elif entry["conclusion"] == "success":
                state["red_since"] = None
            state["last_run"] = entry["run_number"]
            save()
        if is_first_start or state.get("unreachable"):
            state["unreachable"] = 0
            save()
    except (OSError, HTTPException) as error:  # urllib raises OSErrors, but HTTPException when the connection drops in the middle of an answer
        unreachable = (state or {}).get("unreachable", 0) + 1
        output["output_state"] = "error" if unreachable >= UNREACHABLE_LIMIT else "unreachable"
        output["reasons"].append(f"GitHub didn't answer, {unreachable} times in a row: {error}")
        if state:  # without a state, the next start is still the first one
            state["unreachable"] = unreachable
            save()
    return output


def send_main_test_failure(entry: dict, branch: str, run: Runner, output: dict) -> bool:
    """Tell the author, then the owner, who also hears whether the author has the message. Whether at least one of them has it."""
    author = branch.partition("/")[0] if "/" in branch else ""
    values = {
        "branch": branch or "an unknown branch",
        "title": (entry.get("head_commit") or {}).get("message", entry["head_sha"]).splitlines()[0],
        "url": entry["html_url"],
        "run_id": entry["id"],
        "repo": GITHUB_REPO,
        "sha": entry["head_sha"],
        "owner": MAIN_TEST_FAILURE_ALERT_OWNER,
        "author": author,
    }
    sent, problems = [], []

    def send(recipient: str, who: str) -> None:
        text = MESSAGE.format(who=who.format(**values), **values)
        outcome = run_send_named_agent_message(MAIN_TEST_FAILURE_ALERT_TOOL_NAME, recipient, text, run)
        sent.extend(outcome.sent)
        problems.extend([f"{recipient} may not know that {entry['html_url']} failed: {outcome.problem}"] if outcome.problem else [])

    if author:
        send(author, AUTHOR_ACTS)
    if author != MAIN_TEST_FAILURE_ALERT_OWNER:
        send(MAIN_TEST_FAILURE_ALERT_OWNER, AUTHOR_ACTS if sent else OWNER_ASKS_AUTHOR if author else OWNER_ACTS)
    if sent:
        output["sent_to"], output["changed"] = sent, True
    output["warnings" if sent else "reasons"].extend(problems)
    return bool(sent)


def main(
    arguments: Sequence[str],
    state_file: Path = MAIN_TEST_FAILURE_ALERT_STATE_FILE,
    fetch: Fetch = fetch_github_json,
    run: Runner = subprocess.run,
) -> int:
    parser = argparse.ArgumentParser(
        prog=f"uv run --project ~/NN python -m nn.test_systems.{MAIN_TEST_FAILURE_ALERT_TOOL_NAME}",
        description="Exit 0 if main's newest test results on GitHub are handled: nothing new, or the merge that broke them was reported. "
        "Exit 2 if a report couldn't be sent, or GitHub hasn't answered for half an hour; until then, a failed read exits 0.",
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
