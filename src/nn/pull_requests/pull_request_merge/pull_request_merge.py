"""Merge a pull request as the merge account, only when it is ready. Plain code, no model.

NN agents' own GitHub accounts can push branches, open PRs and approve each
other's PRs, but not merge (NN GitHub Identities & Permissions, section 4).
This tool merges for them, as ned-review-merge, once a PR is ready:
  - it is open and not a draft;
  - every status check on its head commit has passed (at least one must exist,
    unless --no-checks-required is given for a repo with no CI);
  - the latest review of at least one account other than the PR's author is an
    approval of the current head commit, and no account's latest review asks
    for changes. Only reviews by the repo's owner, org members and
    collaborators count: on a public repo anyone can leave a review.
It squash-merges with the head commit pinned (so a push after the checks
can't slip in), then deletes the branch if it lives in the same repo.

The merge account's token is read from the file named by --token-file and
passed to gh as GH_TOKEN for this process only. Output is JSON on stdout:
output_state "merged", "blocked" (with the reasons, nothing changed) or
"error". Exit 0 for merged, 1 for blocked, 2 for error.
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

GhRunner = Callable[[list[str], dict[str, str]], str]
TRUSTED_REVIEWERS = ("OWNER", "MEMBER", "COLLABORATOR")


class GhError(Exception):
    """A gh call failed."""


@dataclass
class PullRequestMergeResult:
    output_state: str  # "merged", "blocked" or "error"
    repo: str
    number: int
    reasons: list[str] = field(default_factory=list)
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
        raise GhError(f"gh {' '.join(args[:3])} timed out") from exc
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise GhError(f"gh {' '.join(args[:3])} failed: {lines[-1] if lines else 'no output'}")
    return done.stdout


def find_merge_blockers(pr: dict, reviews: list[dict], checks: list[dict], *, checks_required: bool = True) -> list[str]:
    """Return why a PR can't merge yet; an empty list means it's ready."""
    blockers: list[str] = []
    if pr.get("state") != "open":
        blockers.append(f"PR is {pr.get('state')}, not open")
    if pr.get("draft"):
        blockers.append("PR is a draft")
    head = pr["head"]["sha"]
    author = pr["user"]["login"]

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
    approvers = [
        login
        for login, review in latest.items()
        if login != author and review["state"] == "APPROVED" and review.get("commit_id") == head
    ]
    if not approvers:
        stale = [login for login, r in latest.items() if login != author and r["state"] == "APPROVED"]
        if stale:
            blockers.append(f"approval by {', '.join(stale)} is for an older commit; re-review the head {head[:7]}")
        else:
            blockers.append(f"no approval from an account other than the author ({author})")
    return blockers


def merge_pull_request(
    repo: str, number: int, token: str, *, checks_required: bool = True, gh: GhRunner = run_gh
) -> PullRequestMergeResult:
    """Merge one PR as the token's account if it's ready; otherwise report why not."""
    env = {**os.environ, "GH_TOKEN": token}
    result = PullRequestMergeResult(output_state="error", repo=repo, number=number)
    try:
        pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"], env))
        head = pr["head"]["sha"]
        reviews = json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews"], env))
        reviews = [r for page in reviews for r in page]
        checks = json.loads(gh(["api", f"repos/{repo}/commits/{head}/check-runs"], env)).get("check_runs", [])
        result.reasons = find_merge_blockers(pr, reviews, checks, checks_required=checks_required)
        if result.reasons:
            result.output_state = "blocked"
            return result
        merged = json.loads(
            gh(["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/merge", "-f", "merge_method=squash", "-f", f"sha={head}"], env)
        )
        result.merged_sha = merged.get("sha")
        result.output_state = "merged"
        if (pr["head"].get("repo") or {}).get("full_name") == repo:
            try:
                gh(["api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{pr['head']['ref']}"], env)
                result.branch_deleted = True
            except GhError as exc:
                result.reasons.append(f"merged, but the branch wasn't deleted: {exc}")
    except (GhError, json.JSONDecodeError, KeyError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))
    return result


def run_pull_request_merge_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.pull_requests.pull_request_merge",
        description="Squash-merge a PR as the merge account once it is approved by another account and its checks pass.",
    )
    parser.add_argument("repo", help="owner/repo, for example nedsnodes/NN")
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--token-file", type=Path, required=True, help="file holding the merge account's token")
    parser.add_argument("--no-checks-required", action="store_true", help="allow a PR with no status checks (repo has no CI)")
    args = parser.parse_args(argv)
    try:
        token = args.token_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        print(json.dumps({"output_state": "error", "reasons": [f"can't read token file: {exc}"]}))
        return 2
    if not token:
        print(json.dumps({"output_state": "error", "reasons": [f"token file {args.token_file} is empty"]}))
        return 2
    result = merge_pull_request(args.repo, args.number, token, checks_required=not args.no_checks_required, gh=run_gh)
    json.dump(result.to_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return {"merged": 0, "blocked": 1}.get(result.output_state, 2)


if __name__ == "__main__":
    sys.stderr.write("Run the package instead: uv run python -m nn.pull_requests.pull_request_merge\n")
    sys.exit(2)
