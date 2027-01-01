"""Merge a pull request as the merge identity, only when it is ready. Plain code, no model.

Agents push branches and open PRs but never merge (NN GitHub Accounts and
Tokens__hld). This tool merges for them, as the GitHub App nn-merge (--app
nn-merge, with a token minted for this run), once a PR is ready:
  - it is open and not a draft;
  - every status check on its head commit has passed (at least one must exist, unless the project's github_checks is none);
  - the review tool's App, nn-review1[bot], has approved the current head
    commit (its latest review); no other approval replaces it (the user,
    2026-12-10). No reviewer's latest review asks for changes. Besides
    nn-review1[bot], only reviews by the repo's owner, org members and
    collaborators count: on a public repo anyone can leave a review.
  - if the project's reviewers include codex_or_agy, an agent of another model family than
    nn-review1's (OTHER_FAMILY_APPROVERS) has approved the head commit too.
    nn-agy's counts only when pull_request_second_family_review posted it: its marker names the head,
    the base and one of agy's models (AGY_MODELS in agy_medium_trial__common);
    no person approves by hand (the user, 2026-12-10). nn-codex's doesn't count if its marker names another base.
The project's settings are those of project_settings.json on GitHub's default branch, so a PR can't change them for itself.
Then it tests the PR combined with the latest commit of its base branch
(pull_request_combined_test) and merges only if the tests pass: for NN, those
that the PR can affect, since all_tests_timer_run runs all of them on main every few hours.
A lock per repo lets one run at a time test and merge, since each merge changes
what the next is combined with. The run that has the lock takes the ready PRs of
the runs that wait for it then, at most PULL_REQUEST_MERGE_GROUP_LIMIT with its
own, tests them together once, and merges them all, each as its own commit. If
that test doesn't pass, each is tested and merged alone.
It squash-merges with the head commit pinned (so a push after the checks
can't slip in), then deletes the branch if it lives in the same repo and no other
open PR is based on it (GitHub would close that PR).

The token is passed to gh as
GH_TOKEN for this process only and never printed. Output is one JSON object on
stdout: output_state "merged", "blocked" (with the reasons, nothing changed) or
"error" (with the reasons), plus "changed", "reasons" and "warnings". Exit 0
for merged, 1 for blocked, 2 for error. Each failure is also summarized in one
line on stderr. SIGTERM stops a run that hasn't begun to merge (error); one that has goes on to its end, so that every
merge is recorded. --dry-run runs every readiness check and the combined test, and
reports what it would merge and delete, without calling either.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from types import FrameType

from nn import log_unusual_event
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME, MergeSettings, ProjectSettingsError, parse_merge_settings
from nn.design_to_main.code_review.agy_medium_trial__common import AGY_MODELS
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import parse_pull_request_mini_agent_review_marker
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_TOOLS,
    SecondFamilyReviewMarker,
    parse_second_family_review_marker,
)
from nn.design_to_main.merge.merge_gate.merge_gate_launch import MERGE_GATE_COMMAND
from nn.design_to_main.merge.pull_request_merge.commits_past_merge_gate import find_commits_past_merge_gate
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import run_pull_request_combined_test, run_pull_request_group_combined_test
from nn.design_to_main.merge.pull_request_merge.pull_request_merge_waiting_notes import (
    WaitingNote,
    find_first_alone_number,
    find_waiting_notes,
    hold_waiting_note,
    is_waiting_note_held,
    read_waiting_note,
)
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError, mint_github_token
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES
from nn.test_systems.nn_gdocs_end_to_end_test.result_comment__common import CHECK_NAME as NN_GDOCS_CHECK_NAME
from nn.test_systems.nn_gdocs_end_to_end_test.result_comment__common import COMMAND as NN_GDOCS_CHECK_COMMAND
from nn.test_systems.nn_gdocs_end_to_end_test.result_comment__common import changes_nn_gdocs, find_result

GhRunner = Callable[[list[str], dict[str, str]], str]
TRUSTED_REVIEWERS = ("OWNER", "MEMBER", "COLLABORATOR")
# No PR merges without the approval of the review tool's GitHub App (pull_request_mini_agent_review).
REVIEW_APPROVER_LOGIN = "nn-review1[bot]"
# nn-review1's reviewer is a Claude model, so a project can also ask for the approval of one of these: agents of other model
# families (Gemini, GPT).
OTHER_FAMILY_APPROVERS = ("nn-agy", "nn-codex")
# The --app token is narrowed to the PR's repository and what merging needs: read checks, merge, delete the branch.
PULL_REQUEST_MERGE_TOKEN_PERMISSIONS = {"checks": "read", "contents": "write", "pull_requests": "write"}
PULL_REQUEST_MERGE_TOOL_NAME = "pull_request_merge"
PULL_REQUEST_MERGE_COMMAND = "uv run python -m nn.design_to_main.merge.pull_request_merge"
PULL_REQUEST_MERGE_EXIT_CODES = {"merged": 0, "blocked": 1}
# The wait for the merge lock has its own limit, so a long queue never shortens a test. Both limits, with time to spare for
# the checks before and after, must fit in the launcher's limit for a merge (MERGE_GATE_TIMEOUT_S).
PULL_REQUEST_MERGE_WAIT_LIMIT_S = 1800
PULL_REQUEST_MERGE_TEST_LIMIT_S = 480  # all of NN's tests take about 60 seconds, but several times that on a busy machine
# A group's test comes before the run's own test, if it doesn't pass, so it gets less: all of NN's tests take about 60 seconds.
PULL_REQUEST_MERGE_GROUP_TEST_LIMIT_S = 240
# GitHub can refuse a merge that comes seconds after another one, until it has caught up with the new base.
PULL_REQUEST_MERGE_BASE_MODIFIED = "Base branch was modified"
PULL_REQUEST_MERGE_TRIES = 5
# With more PRs in it, a group fails more often, and each of them is then tested alone. A replay of ten times the merges of
# 2026-12-26 went best with 8.
PULL_REQUEST_MERGE_GROUP_LIMIT = 8
# Deletes a branch only if it is still at the given commit, which GitHub's REST API can't.
PULL_REQUEST_MERGE_DELETE_BRANCH_QUERY = (
    "mutation($repo:ID!,$ref:GitRefname!,$head:GitObjectID!,$none:GitObjectID!)"
    "{updateRefs(input:{repositoryId:$repo,refUpdates:[{name:$ref,beforeOid:$head,afterOid:$none}]}){clientMutationId}}"
)


class GhError(Exception):
    """A gh call failed."""


class GhTimeoutError(GhError):
    """A gh call did not finish in time, so whether it took effect is unknown."""


class MergeUnknownError(GhError):
    """The merge call got no clear answer, so the PR may have merged."""


class MergeStoppedError(Exception):
    """SIGTERM stopped the run before it merged anything. Not a GhError, which some callers take for GitHub's failure and go on."""


class MergeStop:
    """This process's answer to SIGTERM: it stops until it has begun to merge, or another run has decided on its PR, and not after that."""

    requested = False
    is_too_late = False


def stop_merge_on_sigterm(_signal_number: int, _frame: FrameType | None) -> None:
    """The command's SIGTERM handler."""
    if MergeStop.is_too_late:
        return
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # uv passes on its own SIGTERM, so a second one can come during the cleanup
    MergeStop.requested = True
    raise MergeStoppedError


def end_if_merge_was_stopped() -> None:
    """A stop during the combined test can end as a failed command there, instead of the exception."""
    if MergeStop.requested:
        raise MergeStoppedError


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
    group: list[int] = field(default_factory=list)  # The PRs that were tested together with this one, itself included.
    # "passed"; or why each PR of the group was tested again alone: the test's "failed", "conflict" or "not_run", or
    # "member_not_ready" after it passed. None if this PR was in no group, or in one that didn't pass and that another run tested.
    group_state: str | None = None
    main_branch: str = ""  # Only for this run, like group_reasons: the repo's default branch.
    group_reasons: list[str] = field(default_factory=list)  # Only for the log: why the group's test didn't pass, or a merge after it was refused.
    wait_s: float | None = None  # How long it waited for its turn.
    test_s: float | None = None  # How long its own run's tests took, a group's included.

    def to_json(self) -> dict:
        return {name: value for name, value in self.__dict__.items() if name not in ("main_branch", "group_reasons")}


def run_gh(args: list[str], env: dict[str, str]) -> str:
    """Run gh with the given environment and return stdout; raise GhError on failure."""
    try:
        # In a process group of its own, so that a stop, which goes to the launcher's whole group, can't cut off a merge call.
        done = subprocess.run(["gh", *args], check=False, capture_output=True, text=True, timeout=60, env=env, process_group=0)
    except FileNotFoundError as exc:
        raise GhError("gh CLI not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise GhTimeoutError(f"gh {' '.join(args[:3])} timed out") from exc
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise GhError(f"gh {' '.join(args[:3])} failed: {lines[-1] if lines else 'no output'}")
    return done.stdout


def is_by_trusted_author(post: dict) -> bool:
    """Whether a review or a comment on a PR counts.

    On a public repo anyone can post; only people with access count, and NN's own Apps: the review tool's and each named agent's
    (nn-NAME[bot]), whose posts GitHub marks NONE. Only an App installed on the repo can post, and only the user installs Apps; a bot's
    login ends in [bot], which no user account can have. A deleted account's post doesn't count.
    """
    user = post["user"]
    if user is None:
        return False
    is_nn_app = user["login"].startswith("nn-") and user["login"].endswith("[bot]") and user.get("type") == "Bot"
    return is_nn_app or post.get("author_association") in TRUSTED_REVIEWERS


def find_nn_gdocs_blockers(repo: str, number: int, head: str, env: dict[str, str], gh: GhRunner) -> list[str]:
    """A PR that changes nn-gdocs needs a run of its head on real Google Docs, whose result is a comment on the PR."""
    if not changes_nn_gdocs(read_all_pages(f"repos/{repo}/pulls/{number}/files", env, gh)):
        return []
    comments = [comment for comment in read_all_pages(f"repos/{repo}/issues/{number}/comments", env, gh) if is_by_trusted_author(comment)]
    result = find_result(comments, head)
    if result == "success":
        return []
    found = f"says {result}" if result else "has no result"
    advice = "repair what it found, and run it again on the new commit" if result else "run it"
    return [f"{NN_GDOCS_CHECK_NAME} {found} for the head {head[:7]}: {advice}, from your worktree on ned-box: {NN_GDOCS_CHECK_COMMAND} {number}"]


def read_all_pages(path: str, env: dict[str, str], gh: GhRunner) -> list[dict]:
    return [entry for page in json.loads(gh(["api", "--paginate", "--slurp", path], env)) for entry in page]


def find_merge_blockers(pr: dict, reviews: list[dict], checks: list[dict], settings: MergeSettings) -> list[str]:
    """Return why a PR can't merge yet; an empty list means it's ready."""
    blockers: list[str] = []
    run_reviews = f"{MERGE_GATE_COMMAND} run_reviews {pr['number']} --repo {pr['base']['repo']['full_name']}"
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
    if settings.github_checks == "required" and not checks:
        reason = "no status checks ran on the head commit"
        if pr.get("mergeable") is None:
            reason += f"; GitHub starts none for a PR that conflicts, so if this one conflicts with {base}, merge origin/{base} into the branch"
        blockers.append(reason)
    for check in checks:
        if check.get("status") != "completed":
            blockers.append(f"check {check['name']} is still {check.get('status')}")
        elif check.get("conclusion") == "skipped":
            here = f"{pr['number']} --repo {pr['base']['repo']['full_name']}"
            blockers.append(
                f"check {check['name']} was skipped, so nothing was tested: start a new run by closing and reopening the PR (gh pr close {here} && gh pr reopen {here}). "
                "If that skips it too, the workflow in .github/workflows/ leaves it out for this PR: tell test_systems_manager"
            )
        elif check.get("conclusion") not in ("success", "neutral"):
            blockers.append(f"check {check['name']} concluded {check.get('conclusion')}")

    latest: dict[str, dict] = {}
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        if is_by_trusted_author(review) and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[review["user"]["login"]] = review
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
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s approval of the head {head[:7]} {problem}: run {run_reviews}")
    else:
        review = latest.get(REVIEW_APPROVER_LOGIN)
        if review is not None and review["state"] == "APPROVED":
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s approval is for an older commit, not the head {head[:7]}: run {run_reviews}")
        elif review is None:
            blockers.append(f"no approval from {REVIEW_APPROVER_LOGIN} of the head {head[:7]}: run {run_reviews}")
        elif review["state"] == "DISMISSED":
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s review was dismissed, so the head {head[:7]} has no approval: run {run_reviews}")
        elif review.get("commit_id") == head:
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s latest review asks for changes to the head {head[:7]}: settle its findings as the merge skill says")
        else:
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s latest review asks for changes to an older commit, not the head {head[:7]}: run {run_reviews}")
    other_family_approvers = set(OTHER_FAMILY_APPROVERS) & set(approvers)
    agy = SECOND_FAMILY_REVIEW_TOOLS["agy"]
    unpinned = ""
    codex = SECOND_FAMILY_REVIEW_TOOLS["codex"]
    if codex.github_login in other_family_approvers:
        codex_marker = parse_second_family_review_marker(codex.name, latest[codex.github_login].get("body"))
        if codex_marker is not None and codex_marker.base_ref != base:
            other_family_approvers.remove(codex.github_login)
            unpinned = f"; nn-codex's approval was made against {codex_marker.base_ref}, not the current base {base}, so ask codex to review again, on a new commit if it already reviewed this one against {base}"
    if agy.github_login in other_family_approvers:
        pinned = [SecondFamilyReviewMarker(head, base, "approve", model) for model in AGY_MODELS]
        if parse_second_family_review_marker(agy.name, latest[agy.github_login].get("body")) not in pinned:
            other_family_approvers.remove(agy.github_login)
            unpinned += f"; nn-agy's approval has no marker for this head, base and one of its models ({', '.join(AGY_MODELS)}), so run {MERGE_GATE_COMMAND} agy_review {pr['number']} --repo {pr['base']['repo']['full_name']}"
    if "codex_or_agy" in settings.reviewers and not other_family_approvers:
        blockers.append(
            f"no approval of head {head[:7]} from another model family ({' or '.join(OTHER_FAMILY_APPROVERS)}) besides {REVIEW_APPROVER_LOGIN}: "
            f"run {run_reviews}{unpinned}"
        )
    return blockers


def merge_pull_request(
    repo: str,
    number: int,
    token: str,
    *,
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
        pr, result.reasons = read_pull_request_blockers(repo, number, env, gh)
        result.main_branch = pr["base"]["repo"]["default_branch"]
        if result.reasons:
            result.output_state = "blocked"
            return result
        if dry_run:
            with hold_merge_lock(repo, number, time.monotonic() + PULL_REQUEST_MERGE_WAIT_LIMIT_S) as is_held:
                if is_held:
                    return merge_tested_pull_request(result, pr, env, gh)
            result.output_state = "blocked"
            result.reasons = [f"another merge into {repo} is still running; run this again"]
            return result
        merge_in_turn(result, pr, env, gh)
        log_merge_run(result)
    except MergeStoppedError:
        report_stopped_merge(result)
    except (GhError, json.JSONDecodeError, KeyError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))
    return result


def report_stopped_merge(result: PullRequestMergeResult) -> None:
    result.output_state = "error"
    result.reasons = ["the run was stopped before it merged anything"]
    if result.changed is None:
        result.reasons = [describe_unknown_merge(result.repo, result.number, "this run was stopped while another run could merge its PR in a group")]


def get_merge_state_folder() -> Path:
    return Path.home() / ".local" / "state" / PULL_REQUEST_MERGE_TOOL_NAME


def get_waiting_notes_folder(repo: str) -> Path:
    return get_merge_state_folder() / f"{repo.replace('/', '-')}.waiting"


def merge_in_turn(result: PullRequestMergeResult, pr: dict, env: dict[str, str], gh: GhRunner) -> None:
    """Wait for the merge lock, then merge this PR and the others that wait; or, if another run merged it meanwhile, report that."""
    repo, number = result.repo, result.number
    folder = get_waiting_notes_folder(repo)
    note = WaitingNote(number, pr["head"]["sha"], pr["base"]["ref"])
    started = time.monotonic()
    result.changed = None  # while this run waits, another one can merge the PR

    def is_settled() -> bool:
        nonlocal note
        note = read_waiting_note(folder, number) or note
        return note.state in ("merged", "unknown")

    try:
        with hold_waiting_note(folder, note) as has_note, hold_merge_lock(repo, number, started + PULL_REQUEST_MERGE_WAIT_LIMIT_S, is_settled) as is_held:
            result.wait_s = round(time.monotonic() - started, 1)
            if is_held and not (has_note and is_settled()):
                result.changed = False
                others = find_waiting_notes(folder, note) if has_note and note.state == "waiting" else []
                if not (others and merge_group(result, note, others, folder, env, gh)):
                    merge_tested_pull_request(result, pr, env, gh)
                return
        MergeStop.is_too_late = True
        result.group = note.group
        result.group_state = "passed" if note.group else None
        if note.state == "merged":
            finish_merged_pull_request(result, pr, note.merged_sha, env, gh)
            return
        # Another run may have merged it in this very second, or got no clear answer; no other run merges it from here on.
        try:
            pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"], env))
        except (GhError, json.JSONDecodeError) as exc:
            raise MergeUnknownError(describe_unknown_merge(repo, number, f"couldn't see whether another run merged this PR: {exc}")) from exc
        if pr.get("merged"):
            finish_merged_pull_request(result, pr, pr.get("merge_commit_sha"), env, gh)
        elif note.state == "unknown":
            raise MergeUnknownError(f"another run made the merge call for this PR: {note.problem}")
        else:
            result.changed = False
            result.output_state = "blocked"
            result.reasons = [f"another merge into {repo} is still running; run this again"]
    except (GhError, json.JSONDecodeError, KeyError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))


def merge_group(result: PullRequestMergeResult, own: WaitingNote, others: list[WaitingNote], folder: Path, env: dict[str, str], gh: GhRunner) -> bool:
    """Under the merge lock: test this PR and the ready ones among the others together, and merge them all, this one first.

    False if nothing was merged or decided, so this PR is still to be tested alone.
    """
    repo = result.repo

    def is_ready(note: WaitingNote) -> bool:
        try:
            pr, blockers = read_pull_request_blockers(repo, note.number, env, gh)
        except GhError:  # often ordinary, such as a push while the PR was read
            return False
        except (json.JSONDecodeError, KeyError) as exc:
            log_unusual_event(
                "a5d70d304f06624b5e47da4cc0e16d6f",
                "outside_service_failed",
                "GitHub's answer about a waiting PR can't be used",
                exc,
                repo=repo,
                number=note.number,
            )
            return False
        return not blockers and pr["head"]["sha"] == note.head and pr["base"]["ref"] == note.base and is_waiting_note_held(folder, note.number)

    others = list(islice(filter(is_ready, others), PULL_REQUEST_MERGE_GROUP_LIMIT - 1))  # checks no more of them than it needs
    if not others or not is_ready(own):
        return False
    group = [own, *others]
    started = time.monotonic()
    tested = run_pull_request_group_combined_test(
        repo, {note.number: note.head for note in group}, own.base, PULL_REQUEST_MERGE_GROUP_TEST_LIMIT_S, env["GH_TOKEN"]
    )
    end_if_merge_was_stopped()
    result.test_s = round(time.monotonic() - started, 1)
    result.group = [note.number for note in group]
    result.group_state = tested.output_state
    result.group_reasons = tested.reasons
    if tested.output_state == "not_run":
        # Values of over 30 characters aren't logged; merge_runs.jsonl has the whole group and the reasons.
        log_unusual_event(
            "5014f46c2af19f335516388dbb3cda82",
            "other",
            "The combined test of a group of PRs didn't run",
            repo=repo,
            number=result.number,
            group_size=len(group),
        )
    if tested.output_state == "passed" and not all(is_ready(note) for note in others):
        result.group_state = "member_not_ready"
    if result.group_state != "passed":
        for note in others:
            # A run that has ended meanwhile gets no new note, and one that has replaced it keeps its own.
            if is_waiting_note_held(folder, note.number) and read_waiting_note(folder, note.number) == note:
                note.state = "alone"
                note.write(folder)
        return False
    merge_ready_pull_request(result, own.head, own.base, tested.base_sha, env, gh)
    if result.output_state != "merged":
        return True
    for note in others:
        # The merges before this one took seconds, in which a reviewer may object or the PR's own run may give up waiting.
        if not is_ready(note):
            break
        try:
            note.merged_sha = merge_and_check_base(result, note.number, note.head, note.base, env, gh)
            note.state = "merged"
        except MergeUnknownError as exc:
            note.state, note.problem = "unknown", str(exc)
        except (GhError, json.JSONDecodeError, KeyError) as exc:
            log_unusual_event(
                "c539a607a6172e8addc6c045f9fe5937",
                "outside_service_failed",
                "GitHub refused to merge a PR of a tested group",
                exc,
                repo=repo,
                number=note.number,
            )
            result.group_reasons.append(f"GitHub refused to merge PR {note.number}: {exc}")
            break  # This one and the rest are tested again on their own turn.
        note.group = result.group
        note.write(folder)
        if note.state == "unknown":
            break
    return True


def log_merge_run(result: PullRequestMergeResult) -> None:
    """Add a line on this run to merge_runs.jsonl, which shows what testing PRs together saves."""
    line = {"time": datetime.now(UTC).isoformat(timespec="seconds")}
    line |= {name: getattr(result, name) for name in ("repo", "number", "output_state", "group", "group_state", "group_reasons", "wait_s", "test_s")}
    try:
        append_json_line(Path.home() / ".local/state/NN_logs/design_to_main/merge/merge_runs.jsonl", line)
    except OSError as exc:
        result.warnings.append(
            f"this run's line in the merge log may be missing or incomplete ({exc}). Only the log is affected: output_state, changed and "
            "reasons are right, so go by them. Don't run the merge again because of this warning. Send this warning to "
            "design_to_main_manager, who repairs the log (the call-agent skill says how to message an agent)."
        )


def read_pull_request_blockers(repo: str, number: int, env: dict[str, str], gh: GhRunner) -> tuple[dict, list[str]]:
    """Read the PR and everything its readiness depends on; return it with why it can't merge yet."""
    pr_path = f"repos/{repo}/pulls/{number}"
    pr = json.loads(gh(["api", pr_path], env))
    head = pr["head"]["sha"]
    reviews = read_all_pages(f"repos/{repo}/pulls/{number}/reviews", env, gh)
    checks = read_check_runs(repo, head, env, gh)
    settings = read_merge_settings(repo, pr, env, gh)
    nn_gdocs_blockers = find_nn_gdocs_blockers(repo, number, head, env, gh)
    current_pr = json.loads(gh(["api", pr_path], env))
    # Not base.sha: GitHub changes it in its own time after each merge into the base, and read_branch_commit checks for that.
    if current_pr["head"]["sha"] != head or current_pr["base"]["ref"] != pr["base"]["ref"]:
        raise GhError(f"PR {number} head or base changed while its state was being read. Run the merge check again.")
    # The second reading: GitHub may have found a conflict in the meantime.
    return current_pr, find_merge_blockers(current_pr, reviews, checks, settings) + nn_gdocs_blockers


def read_merge_settings(repo: str, pr: dict, env: dict[str, str], gh: GhRunner) -> MergeSettings:
    """The project's settings on GitHub's default branch. The locks go by the repo's name, so only the name that GitHub gives it will do."""
    its_repo = pr["base"]["repo"]
    name, branch = its_repo["full_name"], its_repo["default_branch"]
    if name != repo:
        raise GhError(f"GitHub's name for {repo} is {name}: run this again with that name")
    try:
        raw = ["-H", "Accept: application/vnd.github.raw+json"]
        settings = parse_merge_settings(gh(["api", *raw, f"repos/{repo}/contents/{PROJECT_SETTINGS_FILE_NAME}?ref={branch}"], env))
    except GhError as exc:
        if "(HTTP 404)" in str(exc):
            raise GhError(
                f"{PROJECT_SETTINGS_FILE_NAME} is missing on {branch} of {repo}, and no PR can merge without it: tell the project's manager, who asks the user to have it put there"
            ) from exc
        raise GhError(f"couldn't read {PROJECT_SETTINGS_FILE_NAME} on {branch} of {repo}: {exc}. Run this again") from exc
    except ProjectSettingsError as exc:
        raise GhError(f"{exc}, on {branch} of {repo}: tell the project's manager") from exc
    if settings.main_branch != branch:
        raise GhError(
            f"main_branch in {PROJECT_SETTINGS_FILE_NAME} is {settings.main_branch}, but GitHub's default branch of {repo} is {branch}: tell the project's manager"
        )
    return settings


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
def hold_merge_lock(repo: str, number: int, wait_deadline: float, is_settled: Callable[[], bool] = lambda: False) -> Iterator[bool]:
    """Hold the repo's merge lock; yields False if another run still has it at wait_deadline, or once is_settled says there is no need.

    PRs whose group didn't merge go first, one after another: no group takes them, so they could otherwise wait to the end of their time.
    """
    folder = get_merge_state_folder()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{repo.replace('/', '-')}.lock").open("w") as lock:
        while True:
            try:
                if find_first_alone_number(get_waiting_notes_folder(repo)) not in (None, number):
                    raise BlockingIOError
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if is_settled() or time.monotonic() >= wait_deadline:
                    yield False
                    return
                try:
                    time.sleep(1)
                except MergeStoppedError:
                    if not is_settled():  # if it is, another run has merged this PR, and this one goes on to report that
                        raise
        yield True


def read_branch_commit(repo: str, branch: str, env: dict[str, str], gh: GhRunner) -> str:
    return json.loads(gh(["api", f"repos/{repo}/git/ref/heads/{branch}"], env))["object"]["sha"]


def build_branch_deletion_command(repo: str, branch: str, head: str) -> str:
    """The command that deletes the branch only if it is still at the merged head."""
    return f"git push --force-with-lease={branch}:{head} https://github.com/{repo}.git :{branch}"


def find_reason_to_keep_branch(repo: str, branch: str, head: str, base: str, env: dict[str, str], gh: GhRunner) -> str | None:
    """Why the merged PR's branch must stay, and who deletes it later; None if it can go. GitHub closes a PR whose base branch is deleted."""

    listing = f"gh pr list --repo {repo} --base {branch}"

    def build_advice(numbers: list) -> str:
        edits = " && ".join(f"gh pr edit {number} --repo {repo} --base {base}" for number in numbers)
        delete = build_branch_deletion_command(repo, branch, head)
        return f"Whoever merged this PR points each at {base} ({edits}), lists them again ({listing}), and only when none is left deletes the branch: {delete}"

    try:
        pulls = json.loads(gh(["api", "-X", "GET", f"repos/{repo}/pulls", "-f", "state=open", "-f", f"base={branch}", "-f", "per_page=100"], env))
        stacked = [pull["number"] for pull in pulls]
    except (GhError, json.JSONDecodeError) as exc:
        return f"couldn't check whether open PRs are based on it ({exc}). List them with: {listing} . {build_advice(['NUMBER'])}"
    if not stacked:
        return None
    return f"open PRs are based on it: {', '.join(str(number) for number in stacked)}. {build_advice(stacked)}"


def describe_unknown_merge(repo: str, number: int, problem: str) -> str:
    return (
        f"{problem}, so the PR may have merged. Don't run the merge again before you know. Check: gh pr view {number} --repo {repo} --json state. "
        "MERGED: it worked, and only the branch is left to delete, unless open PRs are based on it. OPEN after a minute: it didn't, and you can run this again"
    )


def call_squash_merge(repo: str, number: int, head: str, env: dict[str, str], gh: GhRunner) -> str | None:
    """Squash-merge the PR at this head and return the new commit; raise MergeUnknownError if it may have merged."""
    end_if_merge_was_stopped()
    MergeStop.is_too_late = True
    tries = 0
    while True:
        try:
            return json.loads(gh(["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/merge", "-f", "merge_method=squash", "-f", f"sha={head}"], env)).get("sha")
        except (GhError, json.JSONDecodeError) as exc:
            # Only a 4xx answer says that GitHub refused. After any other failure it may have merged.
            if not re.search(r"\(HTTP 4\d\d\)", str(exc)):
                raise MergeUnknownError(describe_unknown_merge(repo, number, str(exc))) from exc
            tries += 1
            if PULL_REQUEST_MERGE_BASE_MODIFIED not in str(exc) or tries == PULL_REQUEST_MERGE_TRIES:
                raise
        time.sleep(2)
        pr, blockers = read_pull_request_blockers(repo, number, env, gh)
        if pr["head"]["sha"] != head:
            blockers.append(f"the head moved from {head[:7]} to {pr['head']['sha'][:7]}")
        if blockers:
            raise GhError(
                f"GitHub refused the merge ({PULL_REQUEST_MERGE_BASE_MODIFIED}), and before the next try the PR was no longer ready: {'; '.join(blockers)}"
            )


def merge_and_check_base(result: PullRequestMergeResult, number: int, head: str, base: str, env: dict[str, str], gh: GhRunner) -> str | None:
    """Squash-merge the PR and return the new commit. If others came to the main branch without the merge gate, this run's warnings name them.
    Any other base is somebody's own branch, to which its author pushes."""
    repo = result.repo

    def check_base(merged_sha: str | None) -> None:
        if base != result.main_branch:
            return
        newest_commits_file = get_merge_state_folder() / f"{repo.replace('/', '-')}.newest_commits.json"
        try:
            warning = find_commits_past_merge_gate(newest_commits_file, repo, base, merged_sha, lambda path: json.loads(gh(["api", path], env)))
        except (GhError, OSError, ValueError, KeyError, TypeError) as exc:
            warning = f"couldn't check whether commits came to {base} without the merge gate ({exc}). The merge itself is fine. Tell design_to_main_manager"
        if warning:
            result.warnings.append(warning)

    try:
        merged_sha = call_squash_merge(repo, number, head, env, gh)
    except MergeUnknownError:
        check_base(None)
        raise
    check_base(merged_sha)
    return merged_sha


def merge_tested_pull_request(result: PullRequestMergeResult, pr: dict, env: dict[str, str], gh: GhRunner) -> PullRequestMergeResult:
    """Under the merge lock: run the combined test on this PR alone, check again that it is ready, and merge it."""
    head, base = pr["head"]["sha"], pr["base"]["ref"]
    end_if_merge_was_stopped()
    started = time.monotonic()
    tested = run_pull_request_combined_test(result.repo, result.number, head, base, PULL_REQUEST_MERGE_TEST_LIMIT_S, env["GH_TOKEN"])
    end_if_merge_was_stopped()
    result.test_s = round((result.test_s or 0) + time.monotonic() - started, 1)
    if tested.output_state != "passed":
        result.output_state = "blocked"
        result.reasons = tested.reasons
        return result
    return merge_ready_pull_request(result, head, base, tested.base_sha, env, gh)


def merge_ready_pull_request(
    result: PullRequestMergeResult, head: str, base: str, base_sha: str | None, env: dict[str, str], gh: GhRunner
) -> PullRequestMergeResult:
    """After a passed test on base_sha: check again that the PR is ready, and merge it."""
    repo, number = result.repo, result.number
    try:
        # Waiting and testing take minutes, in which a reviewer may object or the author may push.
        pr, result.reasons = read_pull_request_blockers(repo, number, env, gh)
        if pr["head"]["sha"] != head:
            result.reasons.append(f"the head moved from {head[:7]} to {pr['head']['sha'][:7]} during the combined test")
        if read_branch_commit(repo, pr["base"]["ref"], env, gh) != base_sha:
            result.reasons.append(f"{pr['base']['ref']} moved during the combined test; run this again")
        if result.reasons:
            result.output_state = "blocked"
            return result
        if result.dry_run:
            result.planned_actions.append(f"squash-merge PR {number} in {repo} at head {head}")
            if (pr["head"].get("repo") or {}).get("full_name") == repo:
                keep = find_reason_to_keep_branch(repo, pr["head"]["ref"], head, base, env, gh)
                if keep:
                    result.warnings.append(f"after a real merge, and only then, this applies: the branch {pr['head']['ref']} would be kept: {keep}")
                else:
                    result.planned_actions.append(f"delete branch {pr['head']['ref']} in {repo}")
            result.changed = True
            result.output_state = "merged"
            return result
        finish_merged_pull_request(result, pr, merge_and_check_base(result, number, head, base, env, gh), env, gh)
    except (GhError, json.JSONDecodeError, KeyError) as exc:
        if isinstance(exc, MergeUnknownError):
            result.changed = None
        result.output_state = "error"
        result.reasons.append(str(exc))
    return result


def finish_merged_pull_request(result: PullRequestMergeResult, pr: dict, merged_sha: str | None, env: dict[str, str], gh: GhRunner) -> None:
    """Report the PR as merged, and delete its branch if that is in the same repo, has no newer commit and no open PR is based on it."""
    repo, branch = result.repo, pr["head"]["ref"]
    result.merged_sha = merged_sha
    result.output_state = "merged"
    result.changed = True
    if (pr["head"].get("repo") or {}).get("full_name") != repo:
        return
    head, url = pr["head"]["sha"], f"https://github.com/{repo}.git"
    keep = find_reason_to_keep_branch(repo, branch, head, pr["base"]["ref"], env, gh)
    if keep:
        result.warnings.append(f"merged, but the branch {branch} was kept: {keep}")
        return
    fields = {
        "query": PULL_REQUEST_MERGE_DELETE_BRANCH_QUERY,
        "repo": pr["base"]["repo"]["node_id"],
        "ref": f"refs/heads/{branch}",
        "head": head,
        "none": "0" * 40,
    }
    try:
        gh(["api", "graphql", *(part for name, value in fields.items() for part in ("-f", f"{name}={value}"))], env)
        result.branch_deleted = True
    except GhError as exc:
        result.warnings.append(
            f"merged, but the call that deletes the branch {branch} failed: {exc}. See where the branch is now: git ls-remote {url} refs/heads/{branch}\n"
            f"If it shows nothing, the branch is gone, and nothing is left to do.\n"
            f"If it shows {head}, the merged head, make sure that no open PR is based on the branch (gh pr list --repo {repo} --base {branch}), "
            f"because GitHub would close that PR. Then run: {build_branch_deletion_command(repo, branch, head)}\n"
            f"If it shows another commit, the branch has changed since the merge. Leave it to its author"
        )


def run_pull_request_merge_cli(argv: list[str] | None = None, gh: GhRunner | None = None, mint_token: Callable[..., GitHubToken] = mint_github_token) -> int:
    parser = ToolArgumentParser(
        tool_name=PULL_REQUEST_MERGE_TOOL_NAME,
        prog=PULL_REQUEST_MERGE_COMMAND,
        description=(
            "Exit 0 if merged (with --dry-run: if it would merge), 1 if blocked, 2 if it could not tell. "
            f"Squash-merges a PR as the merge identity once {REVIEW_APPROVER_LOGIN} and, if the project's reviewers include codex_or_agy, "
            f"{' or '.join(OTHER_FAMILY_APPROVERS)} have approved its head commit and its checks pass."
        ),
    )
    parser.add_argument("repo", help="owner/repo, for example nedsnodes/NN")
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--app", metavar="ROLE", required=True, help="merge as this GitHub App (nn-merge), with a token minted for this run")
    parser.add_argument("--dry-run", action="store_true", help="run every readiness check and report what it would do; merge and delete nothing")
    # argparse's own exits pass through: 0 with help on stdout, 2 with usage on stderr.
    args = parser.parse_args(argv)
    # What is reported if the merge gives no result of its own. changed is None once it may have merged.
    result = PullRequestMergeResult(output_state="error", repo=args.repo, number=args.number, dry_run=args.dry_run)
    try:
        try:
            token = mint_token(args.app, [args.repo.rpartition("/")[2]], PULL_REQUEST_MERGE_TOKEN_PERMISSIONS).token
        except GitHubTokenMintError as exc:
            result.reasons = [f"can't mint a token for the GitHub App {args.app}: {exc}"]
        else:
            result = merge_pull_request(args.repo, args.number, token, dry_run=args.dry_run, gh=gh or run_gh)
    except MergeStoppedError:
        report_stopped_merge(result)
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result.reasons = [f"unexpected {type(exc).__name__}: {exc}"]
        if not args.dry_run:
            result.changed = None
            result.reasons[0] += (
                f". The PR may or may not have been merged; check before running this again: gh pr view {args.number} --repo {args.repo} --json state"
            )
    exit_code = print_tool_output(PULL_REQUEST_MERGE_TOOL_NAME, result.to_json(), PULL_REQUEST_MERGE_EXIT_CODES)
    for warning in result.warnings:
        print(f"{PULL_REQUEST_MERGE_TOOL_NAME}: warning: {' '.join(warning.split())}", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    sys.stderr.write(f"{PULL_REQUEST_MERGE_TOOL_NAME}: Run the package instead: {PULL_REQUEST_MERGE_COMMAND}\n")
    sys.exit(2)
