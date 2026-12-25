"""Review a pull request with agy on Gemini Neon High and post its verdict on GitHub as nn-agy.

Usage on ned-box, through the merge gate's launcher, which passes --token-file and alone can read the nn-agy token:
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy-review NUMBER [--repo OWNER/REPO] [--dry-run]

Usage without --token-file, where agy is signed in and gh acts as nn-agy (agy's Mac):
    git -C ~/NN pull --ff-only
    uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_agy_review NUMBER [--repo OWNER/REPO] [--dry-run]

pull_request_merge counts an nn-agy approval of a gate file's PR only when it carries this tool's marker for the head
and base and names this model (the user, 2026-12-22: "pin agy's reviews to gemini neon high"), so this tool is a gate
file itself. The marker shows which model reviewed; it doesn't prove it, since whoever holds nn-agy's token could
write one by hand. It:
  1. With --token-file, does every GitHub call with that token alone; without it, with gh's own sign-in. Either way it
     stops unless that acts as nn-agy. Without --token-file it also stops unless the NN code it runs from matches main;
     the launcher always runs main's.
  2. Does what pull_request_second_family_review__common describes with pull_request_review's gemini reviewer: reviews
     the head, then posts APPROVE, or COMMENT with its findings, once for each head and base.

--dry-run does everything except the post, and prints the review body it would post.

Output is one JSON object on stdout. output_state approve (exit 0), planned (exit 0, --dry-run),
request_changes, already_reviewed, not_open, too_large or head_moved (exit 1; also a changed base), or error (exit 2).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    PULL_REQUEST_MINI_AGENT_REVIEW_PACK_REF,
    PullRequestMiniAgentReviewError,
    check_pull_request_mini_agent_review_source_is_main,
    run_command,
)
from nn.design_to_main.code_review.pull_request_review.pull_request_review import REVIEWERS, review_pull_request, run_gh
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_NN_DIR,
    GhRunner,
    Review,
    SecondFamilyReviewError,
    SecondFamilyReviewTool,
    build_second_family_review_gh,
    read_second_family_review_token,
    run_second_family_review_cli,
)

PULL_REQUEST_AGY_REVIEW_COMMAND = "uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_agy_review"
PULL_REQUEST_AGY_REVIEW_TOOL = SecondFamilyReviewTool(
    name="pull_request_agy_review",
    github_login="nn-agy",
    agent="agy",
    reviewer=next(r for r in REVIEWERS if r.family == "gemini"),
    posted_through="with nn-agy's own GitHub sign-in",
)


def check_pull_request_agy_review_source_is_main(runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
    """Fetch main and raise unless the NN code this runs from matches it."""
    nn_dir = SECOND_FAMILY_REVIEW_NN_DIR
    try:
        run_command(runner, ["git", "-C", str(nn_dir), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"])
        check_pull_request_mini_agent_review_source_is_main(
            runner, nn_dir, PULL_REQUEST_MINI_AGENT_REVIEW_PACK_REF, command=f"{PULL_REQUEST_AGY_REVIEW_COMMAND} NUMBER"
        )
    except PullRequestMiniAgentReviewError as exc:
        raise SecondFamilyReviewError(str(exc)) from exc


def build_pull_request_agy_review_gh(gh: GhRunner = run_gh, check_source: Callable[[], None] = check_pull_request_agy_review_source_is_main) -> GhRunner:
    """gh as the caller is signed in, once it is known to act as nn-agy and this code to be main's."""
    check_source()
    login = gh(["api", "user", "--jq", ".login"]).decode("utf-8", "replace").strip()
    if login != PULL_REQUEST_AGY_REVIEW_TOOL.github_login:
        raise SecondFamilyReviewError(
            f"gh acts as {login or 'nobody'}, not nn-agy, so nothing was reviewed; without --token-file only agy runs this, from its own session on its Mac"
        )
    return gh


def run_pull_request_agy_review_cli(
    argv: list[str] | None = None,
    *,
    review: Review = review_pull_request,
    build_gh: Callable[[], GhRunner] = build_pull_request_agy_review_gh,
    build_token_gh: Callable[[str], GhRunner] = build_second_family_review_gh,
) -> int:
    parser = argparse.ArgumentParser(prog=PULL_REQUEST_AGY_REVIEW_COMMAND, description=__doc__.split("\n\n")[0])
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument("--token-file", type=Path, help="the nn-agy token, which only the merge gate holds (default: gh's own sign-in)")
    parser.add_argument("--dry-run", action="store_true", help="review, but print the body instead of posting it")
    args = parser.parse_args(argv)
    tool = PULL_REQUEST_AGY_REVIEW_TOOL
    if args.token_file:
        tool = replace(tool, posted_through="through the merge gate")

        def build_gh() -> GhRunner:
            token_gh = build_token_gh(read_second_family_review_token(tool, args.token_file))
            return build_pull_request_agy_review_gh(token_gh, check_source=lambda: None)

    return run_second_family_review_cli(tool, args, build_gh, review)


if __name__ == "__main__":
    sys.stderr.write(f"{PULL_REQUEST_AGY_REVIEW_TOOL.name}: run it as: {PULL_REQUEST_AGY_REVIEW_COMMAND} NUMBER\n")
    sys.exit(2)
