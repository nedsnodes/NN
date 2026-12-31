"""What both kinds of cold reads, run_cold_read and changed_paragraphs_cold_read, write in the log of review results, and how a quote is looked for in a text.

prose_review__contract, section 11, has the rules.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentSetup
from nn.common.review_results_log__common import ReviewFinding, ReviewReader, ReviewRun, ReviewTarget, hash_prompt_files, log_review_run, new_run_id
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import HARM_LEVELS, SENTENCE_ID
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import INLINE_LINK

SETTLED_BY_VARIABLE = "NN_REVIEW_SETTLED_BY"  # owner: whoever starts the read lets the page's owner record what became of its findings


# The number of a list item or a heading, also behind the marks of a heading and of a changed paragraph
_LINE_NUMBER = re.compile(r"^[ \t]*(?:>>> )?(?:#{1,6}[ \t]+)?\d+\\?[.)][ \t]+", re.MULTILINE)


def compare_form(text: str) -> str:
    """Only the letters and digits, in lower case, with links as their words, and without the numbers at the start of lines: check_cold_read's text has none for
    list items, and nobody can tell there whether a line was one."""
    return re.sub(r"[\W_]+", "", _LINE_NUMBER.sub("", INLINE_LINK.sub(r"\1", text))).lower()


def stands_in(quote: str, text_form: str) -> bool:
    """text_form: the compare_form of the text."""
    form = compare_form(quote)
    return bool(form) and form in text_form


def add_up_reader(
    name: str, setup: MiniAgentSetup, prompt_files: Sequence[Path], calls: Sequence[Mapping[str, Any]], *, answered: bool, is_dropped: bool = False
) -> ReviewReader:
    """calls: the answer records of every call of this reader in the run, failed ones too."""
    costs = [call.get("cost_usd") for call in calls]
    return ReviewReader(
        reader=name,
        model=setup.model,
        effort=setup.effort,
        prompt_version=hash_prompt_files(prompt_files),
        output_state="answered" if answered else "dropped" if is_dropped else "error",
        cost_usd=None if None in costs else sum(costs),  # a call that timed out has no known cost
        seconds=max((call["wall_s"] for call in calls if call.get("wall_s") is not None), default=None),
    )


def build_finding(number: int, finding: Mapping[str, Any], found_by: list[str], text_form: str, *, repeats_judged: bool) -> ReviewFinding:
    anchor = finding.get("anchor")
    quote = SENTENCE_ID.sub("", anchor).strip() if isinstance(anchor, str) else ""
    harm = finding.get("harm")
    return ReviewFinding(
        id=f"f{number}",
        severity=harm if harm in HARM_LEVELS else None,
        found_by=found_by,
        quote=quote or None,
        quote_found=stands_in(quote, text_form),
        repeats_judged=repeats_judged,
    )


def write_run_line(
    kind: str, target: ReviewTarget, readers: Sequence[ReviewReader], findings: Sequence[ReviewFinding], *, home: Path, other_cost_usd: float = 0
) -> str | None:
    """Write the line of a cold read that has just ended. Return its run_id, or None if it couldn't be written."""
    now = datetime.now(UTC)
    by_owner = os.environ.get(SETTLED_BY_VARIABLE) == "owner"
    run = ReviewRun(
        run_id=new_run_id(now),
        at=now.isoformat(timespec="seconds"),
        kind=kind,
        started_by=os.environ.get("NN_AGENT_NAME") or None,
        target=target,
        settled_by=None if target.type != "google_doc" else "owner" if by_owner else "text",
        readers=list(readers),
        findings=list(findings),
        other_cost_usd=other_cost_usd,
    )
    return run.run_id if log_review_run(run, home=home) else None


def log_without_fail(write: Callable[[], str | None]) -> str | None:
    """What write gives, or None if it fails: a read must not fail because its run line can't be built."""
    try:
        return write()
    except Exception as error:  # noqa: BLE001
        log_unusual_event("8daa92d0e3c400d92bc8deb92546a996", "unexpected", "the run line of a cold read couldn't be built", error)
        return None


if __name__ == "__main__":
    print("cold_read_run_line__common: a library module. The tool here is: uv run python -m nn.pinfo.prose_review.review_results", file=sys.stderr)
    sys.exit(2)
