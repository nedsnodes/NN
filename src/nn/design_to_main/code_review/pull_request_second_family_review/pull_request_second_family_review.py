"""Review a pull request with codex or agy, and post the verdict on GitHub as nn-codex or nn-agy.

Usage (only through the merge gate's launcher, which alone can read the two tokens):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex_review NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy_review NUMBER [--repo OWNER/REPO] [--dry-run]

--reviewer says who reviews: codex (the gpt model family) or agy (Gemini Neon High, and Medium for some PRs in a trial: agy_medium_trial__common). It:
  1. Reads the token from --token-file, does every GitHub call with it alone, and stops unless it is that reviewer's account's.
  2. Does what pull_request_second_family_review__common describes with that reviewer of pull_request_review: reviews the
     head, then posts APPROVE, or COMMENT with its findings, once for each head, base and PR description.

pull_request_merge counts either approval of a PR's head as the other model family's approval that every PR needs. It counts
nn-agy's only with this tool's marker for the head and base that names one of AGY_MODELS
(agy_medium_trial__common, which quotes the user's words on them). The marker shows which model reviewed; it doesn't prove it, since
whoever holds nn-agy's token could write one by hand.

--dry-run does everything except the post, and prints the review body it would post.

Output is one JSON object on stdout. output_state approve (exit 0), planned (exit 0, --dry-run),
request_changes, already_reviewed, not_open, too_large or head_moved (exit 1; also a changed base), or error (exit 2).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser
from nn.common.installation_settings__common import INSTALLATION_SETTINGS_PATH
from nn.design_to_main.code_review.pull_request_review.pull_request_review import review_pull_request
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_TOOLS,
    GhRunner,
    Review,
    SecondFamilyReviewError,
    SecondFamilyReviewTool,
    build_second_family_review_gh,
    read_second_family_review_token,
    run_second_family_review_cli,
)

EXIT_CODE_HELP = (
    " Exit 0 if it approved (with --dry-run: if it got a verdict to post), 1 if it requested changes, or posted nothing because the PR is closed, "
    "too large, already reviewed or has moved, 2 on an error."
)


def check_second_family_review_login(tool: SecondFamilyReviewTool, gh: GhRunner) -> GhRunner:
    """Return gh once it is known to act as the tool's account."""
    login = gh(["api", "user", "--jq", ".login"]).decode("utf-8", "replace").strip()
    if login != tool.github_login:
        raise SecondFamilyReviewError(f"the token in --token-file is {login or 'nobody'}'s, not {tool.github_login}'s, so nothing was reviewed; tell nn-leader")
    return gh


def run_pull_request_second_family_review_cli(
    argv: list[str] | None = None,
    *,
    review: Review = review_pull_request,
    build_gh: Callable[[str], GhRunner] = build_second_family_review_gh,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    installation_settings: Path = INSTALLATION_SETTINGS_PATH,
) -> int:
    parser = ToolArgumentParser(
        tool_name="pull_request_second_family_review",
        prog="uv run python -m nn.design_to_main.code_review.pull_request_second_family_review",
        description=__doc__.split("\n\n")[0] + EXIT_CODE_HELP,
    )
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--reviewer", required=True, choices=sorted(SECOND_FAMILY_REVIEW_TOOLS), help="who reviews")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument("--token-file", type=Path, required=True, help="the reviewer's GitHub token, which only the merge gate holds")
    parser.add_argument("--dry-run", action="store_true", help="review, but print the body instead of posting it")
    args = parser.parse_args(argv)
    tool = SECOND_FAMILY_REVIEW_TOOLS[args.reviewer]

    def build_checked_gh() -> GhRunner:
        return check_second_family_review_login(tool, build_gh(read_second_family_review_token(tool, args.token_file)))

    return run_second_family_review_cli(tool, args, build_checked_gh, review, now, installation_settings)


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_second_family_review: Run it through the launcher instead: "
        "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex_review NUMBER (or agy_review NUMBER)\n"
    )
    sys.exit(2)
