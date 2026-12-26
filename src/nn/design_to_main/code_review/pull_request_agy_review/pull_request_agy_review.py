"""Review a pull request with agy on Gemini Neon High and post its verdict on GitHub as nn-agy.

Usage (only through the merge gate's launcher, which alone can read the nn-agy token):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy-review NUMBER [--repo OWNER/REPO] [--dry-run]

pull_request_merge counts an nn-agy approval of a gate file's PR only when it carries this tool's marker for the head
and base and names this model (the user, 2026-12-22: "pin agy's reviews to gemini neon high"), so this tool is a gate
file itself. The marker shows which model reviewed; it doesn't prove it, since whoever holds nn-agy's token could
write one by hand. It:
  1. Reads the token from --token-file, does every GitHub call with it alone, and stops unless it is nn-agy's.
  2. Does what pull_request_second_family_review__common describes with pull_request_review's gemini reviewer: reviews
     the head, then posts APPROVE, or COMMENT with its findings, once for each head and base.

--dry-run does everything except the post, and prints the review body it would post.

Output is one JSON object on stdout. output_state approve (exit 0), planned (exit 0, --dry-run),
request_changes, already_reviewed, not_open, too_large or head_moved (exit 1; also a changed base), or error (exit 2).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from nn.design_to_main.code_review.pull_request_review.pull_request_review import REVIEWERS, review_pull_request
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    GhRunner,
    Review,
    SecondFamilyReviewError,
    SecondFamilyReviewTool,
    build_second_family_review_gh,
    read_second_family_review_token,
    run_second_family_review_cli,
)

PULL_REQUEST_AGY_REVIEW_TOOL = SecondFamilyReviewTool(
    name="pull_request_agy_review",
    github_login="nn-agy",
    agent="agy",
    reviewer=next(r for r in REVIEWERS if r.family == "gemini"),
)


def check_pull_request_agy_review_login(gh: GhRunner) -> GhRunner:
    """Return gh once it is known to act as nn-agy."""
    login = gh(["api", "user", "--jq", ".login"]).decode("utf-8", "replace").strip()
    if login != PULL_REQUEST_AGY_REVIEW_TOOL.github_login:
        raise SecondFamilyReviewError(f"the token in --token-file is {login or 'nobody'}'s, not nn-agy's, so nothing was reviewed; tell nn-leader")
    return gh


def run_pull_request_agy_review_cli(
    argv: list[str] | None = None,
    *,
    review: Review = review_pull_request,
    build_gh: Callable[[str], GhRunner] = build_second_family_review_gh,
) -> int:
    parser = argparse.ArgumentParser(prog="uv run python -m nn.design_to_main.code_review.pull_request_agy_review", description=__doc__.split("\n\n")[0])
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument("--token-file", type=Path, required=True, help="the nn-agy token, which only the merge gate holds")
    parser.add_argument("--dry-run", action="store_true", help="review, but print the body instead of posting it")
    args = parser.parse_args(argv)
    tool = PULL_REQUEST_AGY_REVIEW_TOOL
    return run_second_family_review_cli(
        tool, args, lambda: check_pull_request_agy_review_login(build_gh(read_second_family_review_token(tool, args.token_file))), review
    )


if __name__ == "__main__":
    sys.stderr.write(
        f"{PULL_REQUEST_AGY_REVIEW_TOOL.name}: Run it through the launcher instead: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy-review NUMBER\n"
    )
    sys.exit(2)
