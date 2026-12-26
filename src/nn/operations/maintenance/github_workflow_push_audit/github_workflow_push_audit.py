"""Check every nn-tools push on GitHub against the one route allowed to make it, pull_request_workflow_push.

nn-tools is the one GitHub App with the Workflows permission, and only pull_request_workflow_push may use it: to move a
reviewed PR's staged workflows into .github/workflows/. transcript_sweep sees misuse only in the transcripts it reads
(ned-box and the Mac's Claude sessions); this reads GitHub itself, so it also sees agy, codex or any other machine.

Each run lists the nedsnodes organization's repositories, then each one's activity by nn-tools[bot] over the last week
(hourly runs, so an outage of up to a week loses nothing).
A push passes only when GitHub's own records show all of these:
  - after's only parent is before (one commit, fast-forward);
  - comparing the two commits' trees blob by blob, the only changes move each .github/workflows-staged/X to
    .github/workflows/X with the same blob, and no staged file is left;
  - the pushed branch is the head of an open or closed PR in that repository, and nn-review1[bot] approved before,
    against the PR's base, by the marker on its review's last line (the marker survives a dismissal, which the
    push itself causes);
  - an agent of another model family (pull_request_merge's GATE_FILE_OTHER_FAMILY_APPROVERS) approved before too: its
    latest review up to the push is of before, and approving, or dismissed (by the push) from an approval, as the PR's
    timeline records.
These are pull_request_workflow_push's own conditions, since it pushes only a PR that would merge as it stands.
Any other nn-tools activity (a branch created or deleted, a force-push, a type this doesn't know) is a flag.
pull_request_workflow_push.jsonl, the tool's own log on ned-box, only corroborates: a passing push with no log line,
and a pushed log line with no matching push on GitHub, are flags too, since any local process can write the log.

It can't see a workflow change pushed with any other token that carries the workflow scope (a person's own token):
GitHub records that push under the person, not nn-tools.

With --post-new (the hourly timer) it posts each flag, and each failure to check, not posted in the last 8 days to
maintenance_manager and code_review_system_manager in a message, keeping keys in ~/.local/state/nn-agents/maintenance_manager/.
A failed post is retried by the next run. Exit 0 if nothing is flagged, 1 if anything is, 2 if it could not check.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import parse_pull_request_mini_agent_review_marker
from nn.design_to_main.git_and_github.pull_request_workflow_push.pull_request_workflow_push import WORKFLOW_FOLDER, WORKFLOW_STAGING_FOLDER
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import GATE_FILE_OTHER_FAMILY_APPROVERS, TRUSTED_REVIEWERS

_TOOL_NAME = "github_workflow_push_audit"
ORGANIZATION = "nedsnodes"
NN_TOOLS_ACTOR = "nn-tools[bot]"
REVIEW_APPROVER_LOGIN = "nn-review1[bot]"
SENDER = "github-workflow-push-audit"
INVESTIGATOR = "code_review_system_manager"  # checks the flagged pushes, so flags it didn't get are posted again
RECIPIENTS = f"maintenance_manager,{INVESTIGATOR}"
ACTIVITY_PERIOD = "week"
SEEN_KEEP = timedelta(days=8)  # longer than the week of activity each run reads, so no flag is posted twice
# A log line newer than this may not show in GitHub's activity yet; older than a week, it has left the window read.
LOG_MATCH_DELAY = timedelta(minutes=10)
LOG_MATCH_WINDOW = timedelta(days=6, hours=23)
GH_TIMEOUT_S = 60
ZERO_SHA = "0" * 40

Runner = Callable[..., subprocess.CompletedProcess]


class GitHubWorkflowPushAuditError(RuntimeError):
    """GitHub couldn't be read, so the audit can't say whether nn-tools was misused."""


@dataclass
class AuditPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def push_log(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "code-review" / "pull_request_workflow_push.jsonl"

    @property
    def seen_file(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager" / "github-workflow-push-audit-seen.json"


def run_gh_api(run: Runner, path: str, paginate: bool = False) -> Any:
    """GitHub's JSON for one API path (every page's items in one list when paginating)."""
    command = ["gh", "api", *(["--paginate", "--slurp"] if paginate else []), path]
    try:
        done = run(command, capture_output=True, text=True, timeout=GH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GitHubWorkflowPushAuditError(f"gh api {path} failed: {type(error).__name__}: {error}") from error
    if done.returncode != 0:
        raise GitHubWorkflowPushAuditError(f"gh api {path} exited {done.returncode}: {done.stderr.strip()[-300:]}")
    try:
        data = json.loads(done.stdout)
    except ValueError as error:
        raise GitHubWorkflowPushAuditError(f"gh api {path} printed no JSON: {error}") from error
    return [item for page in data for item in page] if paginate else data


def read_blob_shas(run: Runner, repo: str, sha: str) -> tuple[list[str], dict[str, str]]:
    """A commit's parents, and path -> blob sha for every file in its tree."""
    commit = run_gh_api(run, f"repos/{repo}/git/commits/{sha}")
    tree = run_gh_api(run, f"repos/{repo}/git/trees/{commit['tree']['sha']}?recursive=1")
    if tree.get("truncated"):
        raise GitHubWorkflowPushAuditError(f"{repo}'s tree at {sha[:7]} is too big for one read (truncated), so its push went unchecked")
    return [parent["sha"] for parent in commit["parents"]], {entry["path"]: entry["sha"] for entry in tree["tree"] if entry["type"] == "blob"}


def find_tree_change_problems(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Why the change from before to after isn't only staged workflows moved, blob for blob (empty if it is)."""
    problems = []
    changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    moved = 0
    for path in changed:
        if path.startswith(WORKFLOW_STAGING_FOLDER):
            if path in after:
                problems.append(f"{path} changed but is still staged")
            elif after.get(WORKFLOW_FOLDER + path[len(WORKFLOW_STAGING_FOLDER) :]) != before[path]:
                problems.append(f"{path} was removed but not moved")
        elif path.startswith(WORKFLOW_FOLDER):
            staged = WORKFLOW_STAGING_FOLDER + path[len(WORKFLOW_FOLDER) :]
            if after.get(path) is None or after[path] != before.get(staged):
                problems.append(f"{path} isn't the staged {staged} byte for byte")
            else:
                moved += 1
        else:
            problems.append(f"{path} changed outside the workflow folders")
    problems += [f"{path} is still staged" for path in sorted(after) if path.startswith(WORKFLOW_STAGING_FOLDER)]
    if not changed:
        problems.append("the push changed no file")
    elif not moved and not problems:
        problems.append("the push moved no staged workflow")
    return problems


def has_marker_approval(reviews: list[dict[str, Any]], sha: str, base: str) -> bool:
    """Whether nn-review1[bot] approved sha against base, by its marker (a later push dismisses the review, not the marker)."""
    for review in reviews:
        user = review.get("user") or {}
        is_review_app = user.get("login") == REVIEW_APPROVER_LOGIN and user.get("type") == "Bot"
        if (
            is_review_app
            and review.get("state") in ("APPROVED", "DISMISSED")
            and parse_pull_request_mini_agent_review_marker(review.get("body")) == (sha, base, "approve")
        ):
            return True
    return False


def find_other_family_approver(
    reviews: list[dict[str, Any]], dismissed_states: Callable[[], dict[int, str]], sha: str, pushed_at: str, author: str
) -> str | None:
    """Which GATE_FILE_OTHER_FAMILY_APPROVERS agent's latest review up to pushed_at approves sha (None if none does).
    A dismissed review counts only if the PR's timeline says it was an approval; dismissed_states reads that lazily."""
    latest: dict[str, dict[str, Any]] = {}
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        login = (review.get("user") or {}).get("login")
        if (
            login in GATE_FILE_OTHER_FAMILY_APPROVERS
            and login != author
            and review.get("author_association") in TRUSTED_REVIEWERS
            and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")
            and (review.get("submitted_at") or "") <= pushed_at
        ):
            latest[login] = review
    for login, review in sorted(latest.items()):
        if review.get("commit_id") != sha:
            continue
        if review["state"] == "APPROVED" or (review["state"] == "DISMISSED" and dismissed_states().get(review["id"]) == "approved"):
            return login
    return None


def read_dismissed_states(run: Runner, repo: str, number: int) -> dict[int, str]:
    """review id -> the state each dismissed review had before its dismissal, from the PR's timeline."""
    events = run_gh_api(run, f"repos/{repo}/issues/{number}/timeline?per_page=100", paginate=True)
    return {e["dismissed_review"]["review_id"]: e["dismissed_review"]["state"] for e in events if e.get("event") == "review_dismissed"}


def check_nn_tools_push(run: Runner, repo: str, activity: dict[str, Any]) -> tuple[int | None, list[str]]:
    """The PR an nn-tools push went to (None if none), and why GitHub's records don't show it as pull_request_workflow_push's."""
    before, after, branch = activity["before"], activity["after"], activity["ref"].removeprefix("refs/heads/")
    parents, after_blobs = read_blob_shas(run, repo, after)
    problems = [] if parents == [before] else [f"its commit's parents are {[p[:7] for p in parents]}, not just {before[:7]}"]
    _, before_blobs = read_blob_shas(run, repo, before)
    problems += find_tree_change_problems(before_blobs, after_blobs)
    pulls = [
        pull for pull in run_gh_api(run, f"repos/{repo}/commits/{after}/pulls") if pull["head"]["ref"] == branch and pull["head"]["repo"]["full_name"] == repo
    ]
    if not pulls:
        return None, [*problems, f"no PR in {repo} has {branch} as its head"]
    pull = pulls[0]
    reviews = run_gh_api(run, f"repos/{repo}/pulls/{pull['number']}/reviews?per_page=100", paginate=True)
    if not has_marker_approval(reviews, before, pull["base"]["ref"]):
        problems.append(f"{REVIEW_APPROVER_LOGIN} never approved {before[:7]} on PR {pull['number']}")
    dismissed_states = functools.cache(lambda: read_dismissed_states(run, repo, pull["number"]))
    author = (pull.get("user") or {}).get("login", "")
    if not find_other_family_approver(reviews, dismissed_states, before, activity["timestamp"], author):
        problems.append(f"no approval of {before[:7]} from another model family ({' or '.join(GATE_FILE_OTHER_FAMILY_APPROVERS)}) on PR {pull['number']}")
    return pull["number"], problems


def read_push_log(path: Path) -> list[dict[str, Any]]:
    """pull_request_workflow_push's real pushes, from its log (empty if it has never pushed here)."""
    if not path.exists():
        return []
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [line for line in lines if line.get("output_state") == "pushed" and not line.get("dry_run") and line.get("changed")]


def audit_github_workflow_pushes(paths: AuditPaths, run: Runner, now: datetime) -> dict[str, Any]:
    """Flags for nn-tools activity on GitHub that isn't a reviewed pull_request_workflow_push. A repository that can't be read
    is a check error that keeps every other repository's flags; raises only if the repository list can't be read."""
    repos = sorted(repo["full_name"] for repo in run_gh_api(run, f"orgs/{ORGANIZATION}/repos?per_page=100", paginate=True))
    log = read_push_log(paths.push_log)
    logged = {(line["repo"], line["reviewed_head"], line["pushed_head"]) for line in log}
    flags: list[dict[str, Any]] = []
    checked: list[str] = []
    errors: list[str] = []
    seen_pushes: set[tuple[str, str, str]] = set()
    unread: set[str] = set()
    for repo in repos:
        try:
            found, checked_here, seen_here = audit_repo_activity(run, repo, logged)
        except GitHubWorkflowPushAuditError as error:
            unread.add(repo)
            errors.append(f"{repo}: {error}; its nn-tools activity went unchecked, so nothing there was judged clean. The next run retries")
            continue
        flags += found
        checked += checked_here
        seen_pushes |= seen_here
    for line in log:
        at = datetime.fromisoformat(line["at"])
        key = (line["repo"], line["reviewed_head"], line["pushed_head"])
        if LOG_MATCH_DELAY < now - at < LOG_MATCH_WINDOW and line["repo"] in set(repos) - unread and key not in seen_pushes:
            flags.append(
                {"kind": "workflow_push_log_unmatched", "repo": line["repo"], "pull_request": line["number"], "after": line["pushed_head"], "at": line["at"]}
            )
    return {
        "output_state": "error" if errors else "flagged" if flags else "clean",
        "repos": repos,
        "checked_pushes": checked,
        "flags": flags,
        "reasons": [describe_flag(f) for f in flags] + errors,
    }


def audit_repo_activity(run: Runner, repo: str, logged: set[tuple[str, str, str]]) -> tuple[list[dict[str, Any]], list[str], set[tuple[str, str, str]]]:
    """One repository's flags, checked pushes and (repo, before, after) keys; a read failure raises, so none of it is judged clean."""
    found: list[dict[str, Any]] = []
    checked_here: list[str] = []
    seen_here: set[tuple[str, str, str]] = set()
    activities = run_gh_api(
        run, f"repos/{repo}/activity?per_page=100&time_period={ACTIVITY_PERIOD}&actor={NN_TOOLS_ACTOR.replace('[', '%5B').replace(']', '%5D')}", paginate=True
    )
    for activity in sorted(activities, key=lambda a: a["timestamp"]):
        base = {
            "repo": repo,
            "activity_id": activity["id"],
            "ref": activity["ref"],
            "before": activity["before"],
            "after": activity["after"],
            "at": activity["timestamp"],
        }
        if activity["activity_type"] != "push" or ZERO_SHA in (activity["before"], activity["after"]):
            found.append({**base, "kind": "nn_tools_activity_unexpected", "activity_type": activity["activity_type"]})
            continue
        number, problems = check_nn_tools_push(run, repo, activity)
        key = (repo, activity["before"], activity["after"])
        seen_here.add(key)
        checked_here.append(f"{repo}@{activity['after'][:7]}")
        if problems:
            found.append({**base, "kind": "nn_tools_push_unverified", "pull_request": number, "problems": problems})
        elif key not in logged:
            found.append({**base, "kind": "nn_tools_push_unlogged", "pull_request": number})
    return found, checked_here, seen_here


def describe_flag(flag: dict[str, Any]) -> str:
    where = f"{flag['repo']} {flag.get('ref', '').removeprefix('refs/heads/')} at {flag['at']}".replace("  ", " ")
    if flag["kind"] == "nn_tools_activity_unexpected":
        return (
            f"nn-tools did a {flag['activity_type']} on {where} ({flag['before'][:7]}→{flag['after'][:7]}). Only pull_request_workflow_push "
            "may use nn-tools, and it only fast-forwards a PR branch; whoever minted the token says why in a message, or nn-leader "
            "asks the user whether the App's key is exposed"
        )
    if flag["kind"] == "nn_tools_push_unverified":
        return (
            f"nn-tools pushed {flag['before'][:7]}→{flag['after'][:7]} to {where}, which GitHub doesn't show as a reviewed workflow move: "
            f"{'; '.join(flag['problems'])}. code_review_system_manager: check whether pull_request_workflow_push made it; if not, nn-leader "
            "reverts it and asks who minted nn-tools"
        )
    if flag["kind"] == "nn_tools_push_unlogged":
        return (
            f"nn-tools pushed {flag['after'][:7]} to {where} (PR {flag['pull_request']}), a valid reviewed workflow move, but "
            "pull_request_workflow_push.jsonl on ned-box has no line for it, so it was run elsewhere (the Mac?) or by hand; "
            "whoever ran it says so in a message"
        )
    return (
        f"pull_request_workflow_push.jsonl says it pushed {flag['after'][:7]} to {flag['repo']} PR {flag['pull_request']} at "
        f"{flag['at']}, but GitHub shows no such nn-tools push; code_review_system_manager checks the PR's branch history (a forged or edited log line?)"
    )


def flag_key(flag: dict[str, Any]) -> str:
    return "|".join((flag["kind"], flag["repo"], str(flag.get("activity_id") or flag.get("pull_request")), flag["after"]))


def read_seen(path: Path, now: datetime) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise GitHubWorkflowPushAuditError(f"{path} is not valid JSON ({error}); delete it to start fresh (open findings are then posted once more)") from error
    if not isinstance(seen, dict):
        raise GitHubWorkflowPushAuditError(f"{path} is not a JSON object; delete it to start fresh (open flags are then posted once more)")
    return {key: when for key, when in seen.items() if now - datetime.fromisoformat(when) < SEEN_KEEP}


def post_new_flags(result: dict[str, Any], paths: AuditPaths, run: Runner, now: datetime) -> list[str]:
    """Post flags and check errors not posted within SEEN_KEEP; return their keys. Keys are saved only once INVESTIGATOR has the message.

    If only the other recipient missed it, result gets a warning.
    """
    seen = read_seen(paths.seen_file, now)
    keyed = [(flag_key(flag), reason) for flag, reason in zip(result.get("flags", []), result["reasons"], strict=False)]
    keyed += [(f"error|{reason}", f"Check error: {reason}") for reason in result["reasons"][len(result.get("flags", [])) :]]
    new = [(key, reason) for key, reason in keyed if key not in seen]
    if new:
        text = "\n".join([f"nn-tools GitHub audit ({len(new)} new):"] + [f"- {reason}" for _, reason in new])
        outcome = run_send_named_agent_message(SENDER, RECIPIENTS, text, run)
        if INVESTIGATOR not in outcome.sent:
            raise GitHubWorkflowPushAuditError(outcome.problem)
        if outcome.problem:
            result.setdefault("warnings", []).append(f"not every recipient got the new flags ({outcome.problem})")
    seen.update({key: now.isoformat() for key, _ in new})
    paths.seen_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=paths.seen_file.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(json.dumps(seen, indent=2))
    os.replace(tmp.name, paths.seen_file)
    return [key for key, _ in new]


def run_github_workflow_push_audit_cli(
    argv: list[str] | None = None, paths: AuditPaths | None = None, run: Runner = subprocess.run, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.operations.maintenance.github_workflow_push_audit",
        description=(
            "Check the last week of nn-tools activity on GitHub, in every nedsnodes repository, against pull_request_workflow_push's "
            "reviewed workflow moves. Exit 0 if nothing is flagged, 1 if anything is, 2 if it could not check."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "--post-new",
        action="store_true",
        help="post flags not posted in the last 8 days to maintenance_manager and code_review_system_manager (the hourly timer)",
    )
    args = parser.parse_args(argv)
    paths = paths or AuditPaths()
    started = now()
    try:
        result = audit_github_workflow_pushes(paths, run, started)
    except Exception as exc:  # noqa: BLE001 -- an unreadable GitHub is posted under --post-new, so a failing timer is heard
        result = {"output_state": "error", "flags": [], "reasons": [f"{type(exc).__name__}: {exc}; nothing was judged clean. Rerun once gh api works."]}
    result["dry_run"], result["changed"] = not args.post_new, False
    if args.post_new:
        try:
            result["posted"] = post_new_flags(result, paths, run, started)
            result["changed"] = bool(result["posted"])
        except Exception as exc:  # noqa: BLE001 -- keep the audit's result in the output
            result["output_state"] = "error"
            result["reasons"].append(f"couldn't post new flags ({type(exc).__name__}: {exc}); the next run retries")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {result['reasons'][-1]}\n")
        return 2
    return 1 if result["flags"] else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.github_workflow_push_audit\n")
    sys.exit(2)
