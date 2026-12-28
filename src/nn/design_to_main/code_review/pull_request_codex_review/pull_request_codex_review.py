"""Review a pull request with codex, the gpt model family, and post its verdict on GitHub as nn-codex.

Usage (only through the merge gate's launcher, which alone can read the nn-codex token):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER [--repo OWNER/REPO] [--dry-run]

pull_request_merge counts an nn-codex approval of a PR's head as the other model family's approval that every PR
needs. Steps 2 to 5 are pull_request_second_family_review__common's. It:
  1. Reads the nn-codex token (a fine-grained token of the GitHub user nn-codex) from --token-file, and does
     every GitHub call with it alone.
  2. Stops if the PR isn't open, or if nn-codex already has a standing review of this head against this base
     branch that read the PR's description as it is now (so a rerun after a failed post doesn't post twice, and a PR
     with another base or description is reviewed again).
  3. Runs pull_request_review's codex reviewer on the head commit: codex exec in bwrap, with the home folder
     hidden, a private CODEX_HOME holding only a copy of auth.json, and GitHub's tarball of the head as its only
     tree. codex reviews in two passes: the first reports every problem it suspects, without the context pack or the
     brief's reporting rules, and the second checks those findings with the same brief and pack as nn-review1.
  4. Checks the answer's shape. A blocking or important finding makes the verdict request_changes.
  5. Reads the PR again, and posts nothing if it closed or its head or base changed, except a request for changes
     if the PR only got a new commit or was merged. Otherwise it posts APPROVE,
     or COMMENT when the verdict is request_changes, pinned to the reviewed head, with a marker line naming that
     head, the base, the verdict and the model. A merge never gates on codex's verdict, so codex never posts a change request:
     its approval counts as the other family's, and its findings still appear on the PR.

--dry-run does steps 1 to 5 except the post, and prints the review body it would post.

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
    SecondFamilyReviewTool,
    build_second_family_review_gh,
    read_second_family_review_token,
    run_second_family_review_cli,
)

PULL_REQUEST_CODEX_REVIEW_TOKEN_FILE = Path.home() / ".config" / "nn-codex" / "github-token"
PULL_REQUEST_CODEX_REVIEW_TOOL = SecondFamilyReviewTool(
    name="pull_request_codex_review",
    github_login="nn-codex",
    agent="codex",
    reviewer=next(r for r in REVIEWERS if r.family == "gpt"),
)
build_pull_request_codex_review_gh = build_second_family_review_gh  # code_review__contract promises this name


def run_pull_request_codex_review_cli(
    argv: list[str] | None = None,
    *,
    review: Review = review_pull_request,
    build_gh: Callable[[str], GhRunner] = build_second_family_review_gh,
) -> int:
    parser = argparse.ArgumentParser(prog="uv run python -m nn.design_to_main.code_review.pull_request_codex_review", description=__doc__.split("\n\n")[0])
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument(
        "--token-file", type=Path, default=PULL_REQUEST_CODEX_REVIEW_TOKEN_FILE, help="the nn-codex token (default ~/.config/nn-codex/github-token)"
    )
    parser.add_argument("--dry-run", action="store_true", help="review, but print the body instead of posting it")
    args = parser.parse_args(argv)
    return run_second_family_review_cli(
        PULL_REQUEST_CODEX_REVIEW_TOOL, args, lambda: build_gh(read_second_family_review_token(PULL_REQUEST_CODEX_REVIEW_TOOL, args.token_file)), review
    )


if __name__ == "__main__":
    sys.stderr.write(
        f"{PULL_REQUEST_CODEX_REVIEW_TOOL.name}: Run it through the launcher instead: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER\n"
    )
    sys.exit(2)
