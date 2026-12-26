"""Merge a pull request as the merge identity, only when it is ready. Plain code, no model.

Agents push branches and open PRs but never merge (NN GitHub Accounts and
Tokens__hld). This tool merges for them, as the GitHub App nn-merge (--app
nn-merge, with a token minted for this run) or as the account whose token is in
--token-file, once a PR is ready:
  - it is open and not a draft;
  - every status check on its head commit has passed (at least one must exist,
    unless --no-checks-required is given for a repo with no CI);
  - the review tool's App, nn-review1[bot], has approved the current head
    commit (its latest review); no other approval counts (the user,
    2026-12-10). No reviewer's latest review asks for changes. Besides
    nn-review1[bot], only reviews by the repo's owner, org members and
    collaborators count: on a public repo anyone can leave a review.
  - changes to merge gate files also have an approval of the head commit from an
    agent of another model family than nn-review1's (GATE_FILE_OTHER_FAMILY_APPROVERS).
    nn-agy's counts only when pull_request_agy_review posted it: its marker names the head,
    the base and the pinned Gemini model (the user, 2026-12-22);
    no person approves by hand (the user, 2026-12-10). nn-codex's doesn't count if its marker names another base.
Then it tests the PR combined with the latest commit of its base branch
(pull_request_combined_test) and merges only if every test passes. A lock per
repo keeps it to one PR at a time, since each merge changes what the next is
combined with.
It squash-merges with the head commit pinned (so a push after the checks
can't slip in), then deletes the branch if it lives in the same repo and no other
open PR is based on it (GitHub would close that PR).

The token (minted for --app, or read from --token-file) is passed to gh as
GH_TOKEN for this process only and never printed. Output is one JSON object on
stdout: output_state "merged", "blocked" (with the reasons, nothing changed) or
"error" (with the reasons), plus "changed", "reasons" and "warnings". Exit 0
for merged, 1 for blocked, 2 for error. Each failure is also summarized in one
line on stderr. --dry-run runs every readiness check and the combined test, and
reports what it would merge and delete, without calling either.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn

from nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review import PULL_REQUEST_AGY_REVIEW_COMMAND, PULL_REQUEST_AGY_REVIEW_TOOL
from nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review import PULL_REQUEST_CODEX_REVIEW_TOOL
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import parse_pull_request_mini_agent_review_marker
from nn.design_to_main.code_review.pull_request_second_family_review__common import SecondFamilyReviewMarker, parse_second_family_review_marker
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import (
    CombinedTestNotRunError,
    CombinedTestResult,
    find_newer_nn_files,
    run_pull_request_combined_test,
)
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError, mint_github_token
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

GhRunner = Callable[[list[str], dict[str, str]], str]
TRUSTED_REVIEWERS = ("OWNER", "MEMBER", "COLLABORATOR")
# Changes here also need an approval from another model family (GATE_FILE_OTHER_FAMILY_APPROVERS): the merge tool, CI, the merge skill, and the review tool whose approval is
# the only one that counts, with the mini-agent runner, setup and token minter it depends on.
GATE_FILE_PREFIXES = (
    ".github/",
    ".agents/skills/merge/",
    "src/nn/design_to_main/merge/pull_request_merge/",
    "src/nn/design_to_main/code_review/pull_request_mini_agent_review/",
    # Post as nn-codex and nn-agy, whose approvals count as the other model family's, with the reviewers they run.
    "src/nn/design_to_main/code_review/pull_request_codex_review/",
    "src/nn/design_to_main/code_review/pull_request_agy_review/",
    "src/nn/design_to_main/code_review/pull_request_second_family_review__common.py",
    "src/nn/design_to_main/code_review/pull_request_review/",
    # Pushes reviewed workflows as nn-tools, the one App that may change .github/workflows/.
    "src/nn/design_to_main/git_and_github/pull_request_workflow_push/",
    "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json",
    "src/nn/agent_systems/mini_agents/mini_agent_start/",
    "src/nn/agent_systems/mini_agents/claude_request_capture__common.py",
    "src/nn/identity_and_security/github_token_mint/",
    "src/nn/identity_and_security/github_tokens__common.py",
    # Stores nn-agy's token in the merge gate, run by its launcher.
    "src/nn/identity_and_security/github_account_token_store/",
    # The Mac's ssh forced command: what ned-box may make the user's Mac do.
    "src/nn/identity_and_security/mac_requests/",
    "src/nn/design_to_main/merge/merge_gate/",
    # The old paths: a branch from before the move may still change files there, and git's rename detection would apply
    # its changes to the moved files.
    "src/nn/pull_requests/",
    "src/nn/merge_gate/",
    "src/nn/github_tokens/",
    "src/nn/mac_requests/",
    "src/nn/mini_agents/",
    "src/nn/claude_api_price__shared.py",
    "src/nn/prompt_file__shared.py",
    "src/nn/agent_systems/mini_agents/claude_request_capture__shared.py",
    "src/nn/design_to_main/code_review/pull_request_second_family_review__shared.py",
    "src/nn/identity_and_security/github_tokens__shared.py",
    # The rules every agent works by. A change also needs the user's yes, which this tool can't check (merge__HLD §2.3).
    "AGENTS.md",
    # What the launcher's uv sync installs, as the user holding both App keys.
    "pyproject.toml",
    "uv.lock",
    # Everything else the gate tools import (a test keeps this list complete).
    "src/nn/__init__.py",
    "src/nn/identity_and_security/__init__.py",
    "src/nn/agent_systems/__init__.py",
    "src/nn/agent_systems/mini_agents/__init__.py",
    "src/nn/design_to_main/__init__.py",
    "src/nn/design_to_main/code_review/__init__.py",
    "src/nn/design_to_main/git_and_github/__init__.py",
    "src/nn/design_to_main/merge/__init__.py",
    "src/nn/common/__init__.py",
    "src/nn/common/claude_api_price__common.py",
    "src/nn/common/prompt_file__common.py",
)
# The only approval that lets a PR merge: the review tool's GitHub App (pull_request_mini_agent_review).
REVIEW_APPROVER_LOGIN = "nn-review1[bot]"
# nn-review1's reviewer is a Claude model, so a gate change also needs one of these: agents of other model families
# (Gemini, GPT). The stand-in until code-review-manager's review-and-release design replaces it.
GATE_FILE_OTHER_FAMILY_APPROVERS = ("nn-agy", "nn-codex")
# The --app token is narrowed to the PR's repository and what merging needs: read checks, merge, delete the branch.
PULL_REQUEST_MERGE_TOKEN_PERMISSIONS = {"checks": "read", "contents": "write", "pull_requests": "write"}
PULL_REQUEST_MERGE_TOOL_NAME = "pull_request_merge"
PULL_REQUEST_MERGE_COMMAND = "uv run python -m nn.design_to_main.merge.pull_request_merge"
PULL_REQUEST_MERGE_EXIT_CODES = {"merged": 0, "blocked": 1}
# The wait for the merge lock has its own limit, so a long queue never shortens a test. Both limits, with time to spare for
# the checks before and after, must fit in the launcher's limit for a merge (MERGE_GATE_TIMEOUT_S).
PULL_REQUEST_MERGE_WAIT_LIMIT_S = 1800
PULL_REQUEST_MERGE_TEST_LIMIT_S = 480  # NN's pytest alone took 145 to 263 seconds on 2026-12-25
PULL_REQUEST_MERGE_TEST_MINIMUM_S = 300  # with less left, a second test, after the base moved, isn't started


class GhError(Exception):
    """A gh call failed."""


class GhTimeoutError(GhError):
    """A gh call did not finish in time, so whether it took effect is unknown."""


@dataclass
class PullRequestMergeResult:
    output_state: str  # "merged", "blocked" or "error"
    repo: str
    number: int
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False
    # Whether the PR was merged (with --dry-run: whether a real run would merge it);
    # None when the merge call got no clear answer, so the outcome is unknown.
    changed: bool | None = False
    planned_actions: list[str] = field(default_factory=list)
    merged_sha: str | None = None
    branch_deleted: bool = False

    def to_json(self) -> dict:
        return self.__dict__.copy()


def run_gh(args: list[str], env: dict[str, str]) -> str:
    """Run gh with the given environment and return stdout; raise GhError on failure."""
    try:
        done = subprocess.run(["gh", *args], check=False, capture_output=True, text=True, timeout=60, env=env)
    except FileNotFoundError as exc:
        raise GhError("gh CLI not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise GhTimeoutError(f"gh {' '.join(args[:3])} timed out") from exc
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise GhError(f"gh {' '.join(args[:3])} failed: {lines[-1] if lines else 'no output'}")
    return done.stdout


def find_merge_blockers(pr: dict, reviews: list[dict], checks: list[dict], *, checks_required: bool = True, gate_files: tuple[str, ...] = ()) -> list[str]:
    """Return why a PR can't merge yet; an empty list means it's ready."""
    blockers: list[str] = []
    if pr.get("state") != "open":
        blockers.append(f"PR is {pr.get('state')}, not open")
    if pr.get("draft"):
        blockers.append("PR is a draft")
    head = pr["head"]["sha"]
    # GitHub gives "user": null for a deleted account, on the PR and on its reviews.
    author = None if pr["user"] is None else pr["user"]["login"]

    base = pr["base"]["ref"]
    # GitHub starts no checks for a PR that conflicts, so without this its author is told only that there are none.
    if pr.get("mergeable") is False:
        blockers.append(f"conflicts with {base}: merge origin/{base} into the branch, resolve the conflict and get the new head reviewed")
    if checks_required and not checks:
        reason = "no status checks ran on the head commit"
        if pr.get("mergeable") is None:
            reason += f"; GitHub starts none for a PR that conflicts, so if this one conflicts with {base}, merge origin/{base} into the branch"
        blockers.append(reason)
    for check in checks:
        if check.get("status") != "completed":
            blockers.append(f"check {check['name']} is still {check.get('status')}")
        elif check.get("conclusion") not in ("success", "skipped", "neutral"):
            blockers.append(f"check {check['name']} concluded {check.get('conclusion')}")

    latest: dict[str, dict] = {}
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        # On a public repo anyone can leave a review; only people with access count, and NN's own Apps: the review
        # tool's and each named agent's (nn-NAME[bot]), whose reviews GitHub marks NONE. Only an App installed on the
        # repo can review, and only the user installs Apps; a bot's login ends in [bot], which no user account can have.
        user = review["user"]
        if user is None:
            continue  # A deleted account's review neither approves nor blocks.
        login = user["login"]
        is_nn_app = login.startswith("nn-") and login.endswith("[bot]") and user.get("type") == "Bot"
        if not is_nn_app and review.get("author_association") not in TRUSTED_REVIEWERS:
            continue
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[login] = review
    for login, review in latest.items():
        if review["state"] == "CHANGES_REQUESTED":
            blockers.append(f"{login} requested changes")
    approvers = [login for login, review in latest.items() if login != author and review["state"] == "APPROVED" and review.get("commit_id") == head]
    if REVIEW_APPROVER_LOGIN in approvers:
        # The approval covers the diff against the base it names; a retargeted PR (a stacked PR moved onto main)
        # brings in commits it never saw, though its head is unchanged.
        marker = parse_pull_request_mini_agent_review_marker(latest[REVIEW_APPROVER_LOGIN].get("body"))
        if marker is None:
            problem = "has no readable marker on its last line"
        elif marker[1] != base:
            problem = f"was made against {marker[1]}, not the current base {base}"
        elif marker != (head, base, "approve"):
            problem = "has a marker naming another commit or verdict"
        if marker != (head, base, "approve"):
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s approval {problem}: run pull_request_mini_agent_review on the head {head[:7]}")
    else:
        review = latest.get(REVIEW_APPROVER_LOGIN)
        if review is not None and review["state"] == "APPROVED":
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s approval is for an older commit; run pull_request_mini_agent_review on the head {head[:7]}")
        elif review is None:
            blockers.append(f"no approval from {REVIEW_APPROVER_LOGIN}: run pull_request_mini_agent_review on the head {head[:7]}")
        elif review["state"] == "DISMISSED":
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s review was dismissed: run pull_request_mini_agent_review on the head {head[:7]}")
    other_family_approvers = set(GATE_FILE_OTHER_FAMILY_APPROVERS) & set(approvers)
    agy = PULL_REQUEST_AGY_REVIEW_TOOL
    unpinned = ""
    codex = PULL_REQUEST_CODEX_REVIEW_TOOL
    if codex.github_login in other_family_approvers:
        codex_marker = parse_second_family_review_marker(codex.name, latest[codex.github_login].get("body"))
        if codex_marker is not None and codex_marker.base_ref != base:
            other_family_approvers.remove(codex.github_login)
            unpinned = f"; nn-codex's approval was made against {codex_marker.base_ref}, not the current base {base}, so ask codex to review again, on a new commit if it already reviewed this one against {base}"
    if agy.github_login in other_family_approvers:
        pinned = SecondFamilyReviewMarker(head, base, "approve", agy.reviewer.model)
        if parse_second_family_review_marker(agy.name, latest[agy.github_login].get("body")) != pinned:
            other_family_approvers.remove(agy.github_login)
            unpinned += f"; nn-agy's approval has no marker for this head, base and {agy.reviewer.model}, so agy must run {PULL_REQUEST_AGY_REVIEW_COMMAND} {pr['number']} --repo {pr['base']['repo']['full_name']}"
    if gate_files and not other_family_approvers:
        blockers.append(
            f"changes to gate files need an approval of head {head[:7]} from another model family "
            f"({' or '.join(GATE_FILE_OTHER_FAMILY_APPROVERS)}) besides {REVIEW_APPROVER_LOGIN}: {', '.join(gate_files)}{unpinned}"
        )
    return blockers


def merge_pull_request(
    repo: str,
    number: int,
    token: str,
    *,
    checks_required: bool = True,
    dry_run: bool = False,
    gh: GhRunner = run_gh,
) -> PullRequestMergeResult:
    """Merge one PR as the token's account if it's ready; otherwise report why not.

    With dry_run, run every readiness check and list what a real run would do,
    without merging or deleting anything.
    """
    env = {**{key: value for key, value in os.environ.items() if key not in GITHUB_CREDENTIAL_VARIABLES}, "GH_TOKEN": token}
    result = PullRequestMergeResult(output_state="error", repo=repo, number=number, dry_run=dry_run)
    try:
        pr, result.reasons = read_pull_request_blockers(repo, number, env, gh, checks_required=checks_required)
        if result.reasons:
            result.output_state = "blocked"
            return result
        with hold_merge_lock(repo, time.monotonic() + PULL_REQUEST_MERGE_WAIT_LIMIT_S) as is_held:
            if not is_held:
                result.output_state = "blocked"
                result.reasons = [f"another merge into {repo} is still running; run this again"]
                return result
            # An earlier merge in the queue may have changed the rules, and this process still has the old ones.
            newer = find_newer_nn_files(Path(__file__).parent, GATE_FILE_PREFIXES)
            if newer:
                result.output_state = "blocked"
                result.reasons = [f"the merge gate's own files changed on NN's main since this run started ({', '.join(newer)}); run this again"]
                return result
            return merge_tested_pull_request(result, pr, env, gh, time.monotonic() + PULL_REQUEST_MERGE_TEST_LIMIT_S, checks_required=checks_required)
    except (GhError, CombinedTestNotRunError, json.JSONDecodeError, KeyError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))
    return result


def read_pull_request_blockers(repo: str, number: int, env: dict[str, str], gh: GhRunner, *, checks_required: bool) -> tuple[dict, list[str]]:
    """Read the PR and everything its readiness depends on; return it with why it can't merge yet."""
    pr_path = f"repos/{repo}/pulls/{number}"
    pr = json.loads(gh(["api", pr_path], env))
    head = pr["head"]["sha"]
    reviews = json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews"], env))
    reviews = [r for page in reviews for r in page]
    checks = read_check_runs(repo, head, env, gh)
    file_pages = json.loads(gh(["api", "--paginate", "--slurp", f"{pr_path}/files?per_page=100"], env))
    files = [item for page in file_pages for item in page]
    current_pr = json.loads(gh(["api", pr_path], env))
    if current_pr["head"]["sha"] != head or current_pr["base"]["sha"] != pr["base"]["sha"] or current_pr["base"]["ref"] != pr["base"]["ref"]:
        raise GhError(f"PR {number} head or base changed while checking gate files. Run the merge check again.")
    if len({item["filename"] for item in files}) != current_pr["changed_files"]:
        raise GhError(f"GitHub returned an incomplete changed-file list for PR {number}. Verify its changed files before merging.")
    gate_files = tuple(
        sorted({path for item in files for path in (item["filename"], item.get("previous_filename", "")) if path.startswith(GATE_FILE_PREFIXES)})
    )
    # The second reading: GitHub may have found a conflict in the meantime.
    return current_pr, find_merge_blockers(current_pr, reviews, checks, checks_required=checks_required, gate_files=gate_files)


def read_check_runs(repo: str, head: str, env: dict[str, str], gh: GhRunner) -> list[dict]:
    """The latest run of every check on the head commit; GitHub gives 30 per page.

    GitHub itself leaves out older runs only within one check suite, and reopening a PR starts CI in a new suite.
    """
    checks: list[dict] = []
    page = 1
    while True:
        query = f"?page={page}" if page > 1 else ""
        answer = json.loads(gh(["api", f"repos/{repo}/commits/{head}/check-runs{query}"], env))
        found = answer.get("check_runs", [])
        checks += found
        if len(checks) >= answer.get("total_count", 0):
            break
        if not found:
            raise GhError(f"GitHub listed only {len(checks)} of the {answer['total_count']} check runs on {head[:7]}. Run the merge check again.")
        page += 1
    latest: dict[tuple[int | None, str], dict] = {}
    for check in checks:
        key = ((check.get("app") or {}).get("id"), check["name"])  # GitHub allows a null app.
        if key not in latest or check["id"] > latest[key]["id"]:  # A later run has a higher ID.
            latest[key] = check
    return list(latest.values())


@contextmanager
def hold_merge_lock(repo: str, wait_deadline: float) -> Iterator[bool]:
    """Hold the repo's merge lock; yields False if another run still has it at wait_deadline."""
    folder = Path.home() / ".local" / "state" / PULL_REQUEST_MERGE_TOOL_NAME
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{repo.replace('/', '-')}.lock").open("w") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= wait_deadline:
                    yield False
                    return
                time.sleep(1)
        yield True


def run_combined_test_on_latest_base(repo: str, pr: dict, env: dict[str, str], gh: GhRunner, test_deadline: float) -> CombinedTestResult:
    """Test the PR combined with its base branch, once more if the base moved during the test."""
    base = pr["base"]["ref"]
    for _attempt in range(2):
        left_s = test_deadline - time.monotonic()
        if left_s < PULL_REQUEST_MERGE_TEST_MINIMUM_S:
            break
        tested = run_pull_request_combined_test(repo, pr["number"], pr["head"]["sha"], base, left_s)
        if tested.output_state == "not_run" or read_branch_commit(repo, base, env, gh) == tested.base_sha:
            return tested
    return CombinedTestResult("not_run", reasons=[f"{base} moved during the test, then moved again or left too little time for another test; run this again"])


def read_branch_commit(repo: str, branch: str, env: dict[str, str], gh: GhRunner) -> str:
    return json.loads(gh(["api", f"repos/{repo}/git/ref/heads/{branch}"], env))["object"]["sha"]


def find_untested_merge_warning(repo: str, merged_sha: str | None, tested: CombinedTestResult, env: dict[str, str], gh: GhRunner) -> str | None:
    """GitHub can't pin the base branch in a merge, so check afterwards that what merged is what was tested."""
    if merged_sha is None:
        return "GitHub merged the PR without naming the new commit, so it couldn't be compared with what was tested: check main's latest CI run, and tell nn-leader if it fails"
    try:
        commit = json.loads(gh(["api", f"repos/{repo}/git/commits/{merged_sha}"], env))
        if commit["tree"]["sha"] == tested.tree_sha and [parent["sha"] for parent in commit["parents"]] == [tested.base_sha]:
            return None
        problem = "isn't the combination that was tested"
    except (GhError, json.JSONDecodeError, KeyError) as exc:
        problem = f"couldn't be compared with the combination that was tested ({exc})"
    return f"the merged commit {merged_sha[:7]} {problem}: check its CI run, and tell nn-leader if it fails"


def find_reason_to_keep_branch(repo: str, branch: str, base: str, env: dict[str, str], gh: GhRunner) -> str | None:
    """Why the merged PR's branch must stay, and who deletes it later; None if it can go. GitHub closes a PR whose base branch is deleted."""

    listing = f"gh pr list --repo {repo} --base {branch}"

    def build_advice(numbers: list) -> str:
        edits = " && ".join(f"gh pr edit {number} --repo {repo} --base {base}" for number in numbers)
        delete = f"gh api -X DELETE repos/{repo}/git/refs/heads/{branch}"
        return f"Whoever merged this PR points each at {base} ({edits}), lists them again ({listing}), and only when none is left deletes the branch: {delete}"

    try:
        pulls = json.loads(gh(["api", "-X", "GET", f"repos/{repo}/pulls", "-f", "state=open", "-f", f"base={branch}", "-f", "per_page=100"], env))
        if not isinstance(pulls, list):
            raise TypeError("GitHub's answer isn't a list")
        stacked = [int(pull["number"]) for pull in pulls]
    except (GhError, ValueError, KeyError, TypeError) as exc:
        return f"couldn't check whether open PRs are based on it ({exc}). List them with: {listing} . {build_advice(['NUMBER'])}"
    if not stacked:
        return None
    return f"open PRs are based on it: {', '.join(str(number) for number in stacked)}. {build_advice(stacked)}"


def merge_tested_pull_request(
    result: PullRequestMergeResult, pr: dict, env: dict[str, str], gh: GhRunner, test_deadline: float, *, checks_required: bool
) -> PullRequestMergeResult:
    """Under the merge lock: run the combined test, check again that the PR is ready, and merge it."""
    repo, number, dry_run = result.repo, result.number, result.dry_run
    head = pr["head"]["sha"]
    try:
        tested = run_combined_test_on_latest_base(repo, pr, env, gh, test_deadline)
        result.warnings += tested.warnings
        if tested.output_state != "passed":
            result.output_state = "blocked"
            result.reasons = tested.reasons
            return result
        # Waiting and testing take minutes, in which a reviewer may object or the author may push.
        pr, result.reasons = read_pull_request_blockers(repo, number, env, gh, checks_required=checks_required)
        if pr["head"]["sha"] != head:
            result.reasons.append(f"the head moved from {head[:7]} to {pr['head']['sha'][:7]} during the combined test")
        if read_branch_commit(repo, pr["base"]["ref"], env, gh) != tested.base_sha:
            result.reasons.append(f"{pr['base']['ref']} moved after the combined test; run this again")
        if result.reasons:
            result.output_state = "blocked"
            return result
        deletes_branch = (pr["head"].get("repo") or {}).get("full_name") == repo
        if dry_run:
            result.planned_actions.append(f"squash-merge PR {number} in {repo} at head {head}")
            if deletes_branch:
                keep = find_reason_to_keep_branch(repo, pr["head"]["ref"], pr["base"]["ref"], env, gh)
                if keep:
                    result.warnings.append(f"after a real merge, and only then, this applies: the branch {pr['head']['ref']} would be kept: {keep}")
                else:
                    result.planned_actions.append(f"delete branch {pr['head']['ref']} in {repo}")
            result.changed = True
            result.output_state = "merged"
            return result
        try:
            merged = json.loads(gh(["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/merge", "-f", "merge_method=squash", "-f", f"sha={head}"], env))
            if not isinstance(merged, dict) or merged.get("merged") is False:
                raise GhError("GitHub's answer to the merge call doesn't say that it merged")
        except (GhError, json.JSONDecodeError) as exc:
            # Only a 4xx answer says that GitHub refused. After any other failure it may have merged.
            if re.search(r"\(HTTP 4\d\d\)", str(exc)):
                raise
            result.changed = None
            raise GhError(
                f"{exc}, so the PR may have merged. Don't run the merge again before you know. Check: gh pr view {number} --repo {repo} --json state. "
                "MERGED: it worked, and only the branch is left to delete, unless open PRs are based on it. OPEN after a minute: it didn't, and you can run this again"
            ) from exc
        result.merged_sha = merged.get("sha")
        result.output_state = "merged"
        result.changed = True
        keep = find_reason_to_keep_branch(repo, pr["head"]["ref"], pr["base"]["ref"], env, gh) if deletes_branch else None
        if keep:
            result.warnings.append(f"merged, but the branch {pr['head']['ref']} was kept: {keep}")
        elif deletes_branch:
            try:
                gh(["api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{pr['head']['ref']}"], env)
                result.branch_deleted = True
            except GhError as exc:
                result.warnings.append(
                    f"merged, but the branch wasn't deleted: {exc}. Delete it with: gh api -X DELETE repos/{repo}/git/refs/heads/{pr['head']['ref']}"
                )
        warning = find_untested_merge_warning(repo, result.merged_sha, tested, env, gh)
        if warning:
            result.warnings.append(warning)
    except (GhError, json.JSONDecodeError, KeyError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))
    return result


class PullRequestMergeArgumentParser(argparse.ArgumentParser):
    """argparse, with its error line starting with the tool's name."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{PULL_REQUEST_MERGE_TOOL_NAME}: error: {message}\n")


def print_pull_request_merge_failure(message: str) -> None:
    """Print a one-line failure summary on stderr, starting with the tool's name."""
    print(f"{PULL_REQUEST_MERGE_TOOL_NAME}: {' '.join(message.split())}", file=sys.stderr)


def run_pull_request_merge_cli(argv: list[str] | None = None, gh: GhRunner | None = None, mint_token: Callable[..., GitHubToken] = mint_github_token) -> int:
    parser = PullRequestMergeArgumentParser(
        prog=PULL_REQUEST_MERGE_COMMAND,
        description=(
            "Exit 0 if merged (with --dry-run: if it would merge), 1 if blocked, 2 if it could not tell. "
            f"Squash-merges a PR as the merge identity once {REVIEW_APPROVER_LOGIN} has approved its head commit and its checks pass."
        ),
    )
    parser.add_argument("repo", help="owner/repo, for example nedsnodes/NN")
    parser.add_argument("number", type=int, help="PR number")
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--app", metavar="ROLE", help="merge as this GitHub App (nn-merge), with a token minted for this run")
    identity.add_argument("--token-file", type=Path, help="merge as the account whose token is in this file")
    parser.add_argument("--no-checks-required", action="store_true", help="allow a PR with no status checks (repo has no CI)")
    parser.add_argument("--dry-run", action="store_true", help="run every readiness check and report what it would do; merge and delete nothing")
    # argparse's own exits pass through: 0 with help on stdout, 2 with usage on stderr.
    args = parser.parse_args(argv)
    try:
        if args.app is not None:
            try:
                token = mint_token(args.app, [args.repo.rpartition("/")[2]], PULL_REQUEST_MERGE_TOKEN_PERMISSIONS).token
            except GitHubTokenMintError as exc:
                return print_pull_request_merge_error(f"can't mint a token for the GitHub App {args.app}: {exc}", args)
        else:
            try:
                token = args.token_file.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeDecodeError) as exc:
                return print_pull_request_merge_error(f"can't read token file {args.token_file}: {exc}", args)
            if not token:
                return print_pull_request_merge_error(f"token file {args.token_file} is empty", args)
        result = merge_pull_request(
            args.repo,
            args.number,
            token,
            checks_required=not args.no_checks_required,
            dry_run=args.dry_run,
            gh=gh or run_gh,
        )
        if result.output_state != "merged":
            print_pull_request_merge_failure(f"{result.output_state}: {'; '.join(result.reasons)}")
        for warning in result.warnings:
            print_pull_request_merge_failure(f"warning: {warning}")
        json.dump(result.to_json(), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return PULL_REQUEST_MERGE_EXIT_CODES.get(result.output_state, 2)
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reason = f"unexpected {type(exc).__name__}: {exc}"
        if args.dry_run:
            return print_pull_request_merge_error(reason, args)
        return print_pull_request_merge_error(
            f"{reason}. The PR may or may not have been merged; check before running this again: gh pr view {args.number} --repo {args.repo} --json state",
            args,
            changed=None,
        )


def print_pull_request_merge_error(reason: str, args: argparse.Namespace, changed: bool | None = False) -> int:
    """Report a failure before or around the merge: one line on stderr, error JSON on stdout; return 2."""
    print_pull_request_merge_failure(f"error: {reason}")
    result = PullRequestMergeResult(output_state="error", repo=args.repo, number=args.number, reasons=[reason], dry_run=args.dry_run, changed=changed)
    json.dump(result.to_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 2


if __name__ == "__main__":
    sys.stderr.write(f"{PULL_REQUEST_MERGE_TOOL_NAME}: Run the package instead: {PULL_REQUEST_MERGE_COMMAND}\n")
    sys.exit(2)
