"""Why a pull request can't merge yet: read its state from GitHub and check it against the rules that pull_request_merge names."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from nn.common.project_settings__common import PROJECT_SETTINGS_FILE_NAME, MergeSettings, ProjectSettingsError, parse_merge_settings
from nn.design_to_main.code_review.agy_medium_trial__common import AGY_MODELS
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import parse_pull_request_mini_agent_review_marker
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_TOOLS,
    SecondFamilyReviewMarker,
    parse_second_family_review_marker,
)
from nn.design_to_main.merge.merge_gate.merge_gate_launch import MERGE_GATE_COMMAND
from nn.design_to_main.merge.short_way_check.short_way__common import BATCH_LABEL, asks_for_short_way, find_request, find_short_way_refusals, is_batch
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
NN_REPO = "nedsnodes/NN"
# The job that runs all tests. It runs only for a PR that asks for the short way, and GitHub reports it as skipped for every other one.
ALL_TESTS_CHECK = "all-tests"
# The PRs that this run has merged, which GitHub may not show as merged yet.
MERGED_IN_THIS_RUN: set[int] = set()


class GhError(Exception):
    """A gh call failed."""


class GhTimeoutError(GhError):
    """A gh call did not finish in time, so whether it took effect is unknown."""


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
    if is_batch(pr):
        blockers.append(f"PR has the label {BATCH_LABEL}, so it is only for reading and is never merged")
    # As if it weren't there, also for the rule that at least one check must have run.
    checks = [check for check in checks if not (check["name"] == ALL_TESTS_CHECK and check.get("conclusion") == "skipped")]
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
            guide = "the merge skill" if pr["base"]["repo"]["full_name"] == NN_REPO else "the page external_projects__AA"
            blockers.append(f"{REVIEW_APPROVER_LOGIN}'s latest review asks for changes to the head {head[:7]}: settle its findings as {guide} says")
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
    blockers = find_merge_blockers(current_pr, reviews, checks, settings)
    if asks_for_short_way(current_pr):
        blockers_on_short_way = find_merge_blockers(current_pr, reviews, checks, replace(settings, reviewers=("claude",)))
        if blockers != blockers_on_short_way:  # the approval by codex or agy is missing
            refusals = find_merge_short_way_refusals(repo, current_pr, reviews, checks, env, gh)
            blockers = [*blockers, f"the short way, without that approval, isn't open to this PR: {'; '.join(refusals)}"] if refusals else blockers_on_short_way
    return current_pr, blockers + nn_gdocs_blockers


def find_merge_short_way_refusals(repo: str, pr: dict, reviews: list[dict], checks: list[dict], env: dict[str, str], gh: GhRunner) -> list[str]:
    """Why this PR needs the approval by codex or agy, although it asks for the short way; an empty list means that it doesn't."""
    try:
        refusals = find_short_way_refusals(lambda args: gh(args, env), repo, pr, reviews, datetime.now(UTC), MERGED_IN_THIS_RUN)
    except Exception as exc:  # noqa: BLE001 - whatever goes wrong here, the PR can still merge with both approvals
        return [f"couldn't find out whether it may go the short way ({type(exc).__name__}: {exc})"]
    # An approval from before the author asked for the short way, or for another request, doesn't say that the request is exact.
    request, head = find_request(pr), pr["head"]["sha"]
    bodies = [
        review.get("body") or "" for review in reviews if review["user"] and review["user"]["login"] == REVIEW_APPROVER_LOGIN and review["commit_id"] == head
    ]
    if request and not any(request in body for body in bodies):
        refusals.append(
            f"{REVIEW_APPROVER_LOGIN}'s review of the head {head[:7]} doesn't repeat the line {request}, so it was made without it: run {MERGE_GATE_COMMAND} run_reviews {pr['number']} --repo {repo} again, without a new commit"
        )
    if not any(check["name"] == ALL_TESTS_CHECK and check.get("conclusion") == "success" for check in checks):
        refusals.append(
            f"the check {ALL_TESTS_CHECK}, which runs all tests, hasn't passed on the head {pr['head']['sha'][:7]}; if it was skipped, the label came too late: take it off and set it again"
        )
    return refusals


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


if __name__ == "__main__":
    print(
        "pull_request_merge_blockers__common: a library module; run the package instead: uv run python -m nn.design_to_main.merge.pull_request_merge --help",
        file=sys.stderr,
    )
    sys.exit(2)
