"""Say whether pull requests of NN may go the short way: merge with Claude's approval alone (short_way__common). Reads GitHub and changes nothing.

Usage: uv run --project ~/NN python -m nn.design_to_main.merge.short_way_check NUMBER [NUMBER ...] [--past]

An author runs it once the pull request is open, before leaving out the contract and the separate tester. --past judges merged pull requests by
their change alone: it leaves out the label, the quoted request, the reviews by codex or agy and whether the short way is open now.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.design_to_main.merge.pull_request_merge.pull_request_merge_blockers__common import run_gh
from nn.design_to_main.merge.short_way_check.short_way__common import (
    SHORT_WAY_REPO,
    AskGitHub,
    count_code_lines,
    find_change_disqualifications,
    find_short_way_closed_reasons,
    find_short_way_disqualifications,
    read_changed_files,
    read_reviewer_texts,
    read_trial,
)

SHORT_WAY_CHECK_TOOL_NAME = "short_way_check"
READS_AT_ONCE = 8


def pull_request_number(text: str) -> int:
    number = int(text)
    if number <= 0:
        raise ValueError
    return number


def check_short_way(numbers: Sequence[int], ask: AskGitHub, now: datetime, *, past: bool) -> dict:
    repo = SHORT_WAY_REPO
    reviewer_texts = read_reviewer_texts(ask, repo)
    closed = [] if past else find_short_way_closed_reasons(read_trial(ask, repo), now)

    def check(number: int) -> dict:
        pr = json.loads(ask(["api", f"repos/{repo}/pulls/{number}"]))
        files = read_changed_files(ask, repo, pr, reviewer_texts)
        if past:
            reasons = find_change_disqualifications(files, reviewer_texts) if pr["merged_at"] else ["it isn't merged, and --past is only for merged ones"]
        else:
            pages = json.loads(ask(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews?per_page=100"]))
            reasons = find_short_way_disqualifications(pr, files, [review for page in pages for review in page], reviewer_texts)
        return {"number": number, "may_go_short_way": not (reasons or closed), "code_lines": count_code_lines(files), "reasons": reasons}

    with ThreadPoolExecutor(READS_AT_ONCE) as pool:
        pull_requests = list(pool.map(check, numbers))
    state = "all_may_go_short_way" if all(pr["may_go_short_way"] for pr in pull_requests) else "not_all_may_go_short_way"
    return {"output_state": state, "past": past, "reasons": closed, "pull_requests": pull_requests}


def main(arguments: Sequence[str], gh: Callable[[list[str], dict[str, str]], str] = run_gh, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> int:
    parser = ToolArgumentParser(
        tool_name=SHORT_WAY_CHECK_TOOL_NAME,
        prog="uv run --project ~/NN python -m nn.design_to_main.merge.short_way_check",
        description="Exit 0 if all of these pull requests of NN may go the short way (one approval before the merge), 1 if one may not, 2 if it couldn't tell. "
        "reasons says why the short way is closed to all, and each pull request's own reasons why it must go the long way.",
    )
    parser.add_argument("numbers", type=pull_request_number, nargs="+", metavar="NUMBER", help="a pull request's number")
    parser.add_argument("--past", action="store_true", help="judge merged pull requests by their change alone, to count how many would have qualified")
    options = parser.parse_args(arguments)
    return run_and_print_tool_output(
        SHORT_WAY_CHECK_TOOL_NAME,
        lambda: check_short_way(options.numbers, lambda args: gh(args, dict(os.environ)), clock(), past=options.past),
        {"all_may_go_short_way": 0, "not_all_may_go_short_way": 1},
        error_fields={"past": options.past, "pull_requests": []},
    )


if __name__ == "__main__":
    print("short_way_check: run the package instead: uv run --project ~/NN python -m nn.design_to_main.merge.short_way_check --help", file=sys.stderr)
    sys.exit(2)
