"""Merge a pull request as the merge account, only when it is ready. Plain code, no model.

NN agents' own GitHub accounts can push branches, open PRs and approve each
other's PRs, but not merge (NN GitHub Identities & Permissions, section 4).
This tool merges for them, as ned-review-merge, once a PR is ready:
  - it is open and not a draft;
  - every status check on its head commit has passed (at least one must exist,
    unless --no-checks-required is given for a repo with no CI);
  - the latest review of at least one account other than the PR's author is an
    approval of the current head commit by a reviewer from another model
    family (ACCOUNT_MODEL_FAMILIES below), and no account's latest review asks
    for changes. Only reviews by the repo's owner, org members and
    collaborators count: on a public repo anyone can leave a review.
  - changes to merge gate files also have nedlern's approval of the head commit.
It squash-merges with the head commit pinned (so a push after the checks
can't slip in), then deletes the branch if it lives in the same repo.

The merge account's token is read from the file named by --token-file and
passed to gh as GH_TOKEN for this process only. Output is one JSON object on
stdout: output_state "merged", "blocked" (with the reasons, nothing changed) or
"error" (with the reasons), plus "changed", "reasons" and "warnings". Exit 0
for merged, 1 for blocked, 2 for error. Each failure is also summarized in one
line on stderr. --dry-run runs every readiness check and reports what it would
merge and delete, without calling either.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn

GhRunner = Callable[[list[str], dict[str, str]], str]
TRUSTED_REVIEWERS = ("OWNER", "MEMBER", "COLLABORATOR")
GATE_FILE_PREFIXES = (".github/", "src/nn/pull_requests/pull_request_merge/")
# Each GitHub account's model family (lowercase logins). An approval counts only
# when the approver's family differs from the author's; "human" counts for any PR.
# An account missing here never counts as an approver, and a PR whose author is
# missing here needs a human approval (fail closed). This file is a gate file,
# so changing the map needs nedlern's approval (NN Merge__hld §4).
HUMAN_MODEL_FAMILY = "human"
ACCOUNT_MODEL_FAMILIES = {
    "nedlern": HUMAN_MODEL_FAMILY,
    "mac-claude": "claude",
    # ubuntu-claude is agy's account (NN Merge__hld §4).
    "ubuntu-claude": "gemini",
    "mac-codex": "codex",
    "ubuntu-codex": "codex",
}
PULL_REQUEST_MERGE_TOOL_NAME = "pull_request_merge"
PULL_REQUEST_MERGE_COMMAND = "uv run python -m nn.pull_requests.pull_request_merge"
PULL_REQUEST_MERGE_EXIT_CODES = {"merged": 0, "blocked": 1}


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
    # None when a merge request timed out and the outcome is unknown.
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


def find_merge_blockers(
    pr: dict,
    reviews: list[dict],
    checks: list[dict],
    *,
    checks_required: bool = True,
    gate_files: tuple[str, ...] = (),
    account_model_families: dict[str, str] = ACCOUNT_MODEL_FAMILIES,
) -> list[str]:
    """Return why a PR can't merge yet; an empty list means it's ready."""
    blockers: list[str] = []
    if pr.get("state") != "open":
        blockers.append(f"PR is {pr.get('state')}, not open")
    if pr.get("draft"):
        blockers.append("PR is a draft")
    head = pr["head"]["sha"]
    author = pr["user"]["login"]
    author_key = author.lower()

    if checks_required and not checks:
        blockers.append("no status checks ran on the head commit")
    for check in checks:
        if check.get("status") != "completed":
            blockers.append(f"check {check['name']} is still {check.get('status')}")
        elif check.get("conclusion") not in ("success", "skipped", "neutral"):
            blockers.append(f"check {check['name']} concluded {check.get('conclusion')}")

    latest: dict[str, dict] = {}
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        # On a public repo anyone can leave a review; only people with access count.
        if review.get("author_association") not in TRUSTED_REVIEWERS:
            continue
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[review["user"]["login"]] = review
    for login, review in latest.items():
        if review["state"] == "CHANGES_REQUESTED":
            blockers.append(f"{login} requested changes")
    approvers = [login for login, review in latest.items() if login.lower() != author_key and review["state"] == "APPROVED" and review.get("commit_id") == head]
    author_family = account_model_families.get(author_key)
    cross_family = []
    same_family = []
    unmapped = []
    for login in approvers:
        family = account_model_families.get(login.lower())
        if family is None:
            unmapped.append(login)
        elif family == HUMAN_MODEL_FAMILY or (author_family is not None and family != author_family):
            cross_family.append(login)
        else:
            same_family.append(login)
    if not cross_family:
        stale = [login for login, r in latest.items() if login.lower() != author_key and r["state"] == "APPROVED" and r.get("commit_id") != head]
        if stale:
            blockers.append(f"approval by {', '.join(stale)} is for an older commit; re-review the head {head[:7]}")
        if author_family is None:
            blockers.append(f"author {author} has no model family in pull_request_merge's ACCOUNT_MODEL_FAMILIES, so only nedlern's approval counts")
        elif same_family:
            blockers.append(
                f"approval by {', '.join(same_family)} is from the author's own model family ({author_family}); a reviewer from another family must approve"
            )
        if unmapped:
            blockers.append(f"approval by {', '.join(unmapped)} doesn't count: no model family in pull_request_merge's ACCOUNT_MODEL_FAMILIES")
        if not approvers and not stale:
            blockers.append(f"no approval from an account other than the author ({author})")
    if gate_files and "nedlern" not in (login.lower() for login in approvers):
        blockers.append(f"nedlern must approve head {head[:7]} for changes to gate files: {', '.join(gate_files)}")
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
    env = {**os.environ, "GH_TOKEN": token}
    result = PullRequestMergeResult(output_state="error", repo=repo, number=number, dry_run=dry_run)
    try:
        pr_path = f"repos/{repo}/pulls/{number}"
        pr = json.loads(gh(["api", pr_path], env))
        head = pr["head"]["sha"]
        reviews = json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews"], env))
        reviews = [r for page in reviews for r in page]
        checks = json.loads(gh(["api", f"repos/{repo}/commits/{head}/check-runs"], env)).get("check_runs", [])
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
        result.reasons = find_merge_blockers(pr, reviews, checks, checks_required=checks_required, gate_files=gate_files)
        if result.reasons:
            result.output_state = "blocked"
            return result
        deletes_branch = (pr["head"].get("repo") or {}).get("full_name") == repo
        if dry_run:
            result.planned_actions.append(f"squash-merge PR {number} in {repo} at head {head}")
            if deletes_branch:
                result.planned_actions.append(f"delete branch {pr['head']['ref']} in {repo}")
            result.changed = True
            result.output_state = "merged"
            return result
        try:
            merged = json.loads(gh(["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/merge", "-f", "merge_method=squash", "-f", f"sha={head}"], env))
        except GhTimeoutError as exc:
            result.changed = None
            raise GhTimeoutError(
                f"{exc}, so the merge may already have happened. Check before running this again: gh pr view {number} --repo {repo} --json state"
            ) from exc
        result.merged_sha = merged.get("sha")
        result.output_state = "merged"
        result.changed = True
        if deletes_branch:
            try:
                gh(["api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{pr['head']['ref']}"], env)
                result.branch_deleted = True
            except GhError as exc:
                result.warnings.append(
                    f"merged, but the branch wasn't deleted: {exc}. Delete it with: gh api -X DELETE repos/{repo}/git/refs/heads/{pr['head']['ref']}"
                )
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


def run_pull_request_merge_cli(argv: list[str] | None = None, gh: GhRunner | None = None) -> int:
    parser = PullRequestMergeArgumentParser(
        prog=PULL_REQUEST_MERGE_COMMAND,
        description=(
            "Exit 0 if merged (with --dry-run: if it would merge), 1 if blocked, 2 if it could not tell. "
            "Squash-merges a PR as the merge account once it is approved by another account and its checks pass."
        ),
    )
    parser.add_argument("repo", help="owner/repo, for example nedsnodes/NN")
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--token-file", type=Path, required=True, help="file holding the merge account's token")
    parser.add_argument("--no-checks-required", action="store_true", help="allow a PR with no status checks (repo has no CI)")
    parser.add_argument("--dry-run", action="store_true", help="run every readiness check and report what it would do; merge and delete nothing")
    # argparse's own exits pass through: 0 with help on stdout, 2 with usage on stderr.
    args = parser.parse_args(argv)
    try:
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
