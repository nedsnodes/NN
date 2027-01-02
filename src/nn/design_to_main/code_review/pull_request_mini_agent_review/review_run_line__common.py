"""What a code review by claude, codex or agy writes in the log of review results, which cold reads write to as well.

prose_review__contract, section 11, says what each field means, and code_review__contract, sections 2 and 5, what a code review puts there.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MINI_AGENT_START_PROMPT_FILE  # the head of the second pass's rules
from nn.common.review_results_log__common import ReviewFinding, ReviewReader, ReviewRun, ReviewTarget, hash_prompt_files, log_review_run, new_run_id
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import ReviewFocus
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_job__common import (
    PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
    PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH,
    SETUP_FILE,
    ReviewPrompts,
)

REVIEW_RESULTS_FOLDER = "review_results"  # beside the review tools' own logs, where review_results looks for it


@dataclass(frozen=True, kw_only=True)
class ReviewPass:
    """One of the two passes. findings: how many it gave on, or None if it gave no usable answer."""

    model: str
    seconds: float | None = None
    cost_usd: float | None = None
    findings: int | None = None


def count_words_on_changed_lines(diff: str) -> int:
    """The words in the added and removed lines."""
    return sum(len(line[1:].split()) for line in diff.splitlines() if line.startswith(("+", "-")) and not line.startswith(("+++ ", "--- ")))


def read_cited_line(finding: Mapping[str, Any], head_dir: Path) -> str | None:
    """The text of the line that the finding cites, or None if it cites none, or one that isn't there, is blank or can hold private data."""
    if finding.get("line") is None or finding["kind"] == "committed_private_data":
        return None
    try:
        lines = (head_dir / finding["file"]).read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return None
    return lines[finding["line"] - 1].strip() or None if finding["line"] <= len(lines) else None


def list_prompt_files(
    focus: ReviewFocus, prompts: ReviewPrompts, *, find_opening: Path, check_opening: Path | None = None, check_role: Path
) -> tuple[list[Path], list[Path]]:
    """The files that the first pass's prompt is made from, and those of the second. The openings: what a pass is told before its brief, if anything."""
    folder = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER
    brief = PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_PATH
    rules = [folder / focus.rules_prompt] if focus.rules_prompt else []
    check_openings = [check_opening] if check_opening else []
    return [find_opening, brief, *prompts.parts_files, folder / focus.find_prompt], [
        *check_openings,
        MINI_AGENT_START_PROMPT_FILE,
        SETUP_FILE,
        brief,
        *prompts.parts_files,
        *rules,
        folder / focus.check_prompt,
        check_role,
    ]


def log_code_review_run(
    log_folder: Path,
    *,
    reader: str,
    effort: str | None,
    prompt_files: tuple[list[Path], list[Path]],
    passes: Sequence[ReviewPass],
    answered: bool,
    findings: Sequence[Mapping[str, Any]],
    head_dir: Path,
    repo: str,
    pr: Mapping[str, Any],
    head_sha: str,
    diff: str,
    now: datetime,
    pass_names: Sequence[str] = ("find", "check"),
) -> None:
    """Write the line of one reader's review. passes: those that ran, in order. It never raises, because a review must not fail because of its log."""
    try:
        costs = [review_pass.cost_usd for review_pass in passes]
        cited_lines = [read_cited_line(finding, head_dir) for finding in findings]
        run = ReviewRun(
            run_id=new_run_id(now),
            at=now.isoformat(timespec="seconds"),
            kind="code_review",
            target=ReviewTarget(
                type="pull_request", id=f"{repo}#{pr['number']}", title=pr["title"], version=head_sha, words=count_words_on_changed_lines(diff)
            ),
            readers=[
                ReviewReader(
                    reader=reader,
                    model=passes[-1].model,
                    effort=effort,
                    prompt_version=hash_prompt_files([*prompt_files[0], *prompt_files[1]]),
                    output_state="answered" if answered else "error",
                    cost_usd=None if None in costs else sum(costs),
                    seconds=round(sum(review_pass.seconds or 0 for review_pass in passes), 1),
                    passes=[
                        {
                            "name": name,
                            "model": review_pass.model,
                            "effort": effort,
                            "prompt_version": hash_prompt_files(files),
                            "cost_usd": review_pass.cost_usd,
                            "seconds": review_pass.seconds,
                            "findings": review_pass.findings,
                        }
                        for name, files, review_pass in zip(pass_names, prompt_files, passes, strict=False)  # the second may not have run
                    ],
                )
            ],
            findings=[
                ReviewFinding(id=f"f{number}", severity=finding["severity"], found_by=[reader], quote=line, quote_found=line is not None, repeats_judged=True)
                for number, (finding, line) in enumerate(zip(findings, cited_lines, strict=True), start=1)
            ],
            other_cost_usd=0,
        )
    except Exception as error:  # noqa: BLE001
        log_unusual_event("5b1f0c7be2a94d0f9d3c6a8e417f2b60", "unexpected", "the run line of a code review couldn't be built", error)
        return
    log_review_run(run, home=Path.home(), folder=log_folder / REVIEW_RESULTS_FOLDER)


if __name__ == "__main__":
    print("review_run_line__common: a library module. The table of the log: uv run python -m nn.pinfo.prose_review.review_results report", file=sys.stderr)
    sys.exit(2)
