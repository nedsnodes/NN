"""Build run_cold_read's doc_change_list: each reader's findings become comments, each tied to an exact quote from the doc."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

WRITING_GUIDE_READER = "writing_guide"
SENTENCE_ID = re.compile(r"\[s\d+\]\s?")
HARM_LEVELS = ("wrong_action", "stuck", "lost_time")  # as cold_read_answer_format__prompt.md names them, worst first
ANCHOR_TRIM = "\"'“”‘’`…. \n\t"
COMMENT_START = re.compile(r"Cold read(?: \([^)\n]*\))?: ")  # what build_comment_start writes. No group, because re.split would return it too


@dataclass(frozen=True)
class ColdReadTarget:
    text: str
    doc: str | None
    title: str
    revision_id: str | None
    doc_id: str | None = None  # the bare ID, when doc is a URL or a title
    tab_id: str | None = None  # the tab of the Google Doc that text is from
    before_rule: str | None = None  # what stands above a Google Doc's first horizontal rule, as nn-gdocs gave it. text has this part too, but not the rule
    suggested: tuple[tuple[int, int], ...] = ()  # where text is only suggested, as (start, end); empty where a deletion is suggested


def clean_anchor(anchor: object) -> str:
    """The anchor without [sN] ids or surrounding quotes, ellipses and spaces; "" if it is not text."""
    return SENTENCE_ID.sub("", anchor).strip(ANCHOR_TRIM) if isinstance(anchor, str) else ""


def locate_anchor(anchor: str, text: str) -> tuple[int, int] | str:
    """The anchor's (start, end) in text when it occurs exactly once; otherwise why it can't be placed."""
    if not anchor:
        return "the anchor is empty"
    count = text.count(anchor)
    if count == 1:
        start = text.index(anchor)
        return start, start + len(anchor)
    if count == 0:
        return "the anchor is not in the text"
    return f"the anchor occurs {count} times"


def touches_suggestion(start: int, end: int, target: ColdReadTarget) -> bool:
    """Whether a quote holds suggested text, or a deletion is suggested inside it. A deletion right beside it doesn't matter."""
    return any(start < suggested_end and suggested_start < end for suggested_start, suggested_end in target.suggested)


def build_comment_start(reader: str, *, zero_context: bool) -> str:
    """What stands before a finding in its comment. Only writing_guide is named, so that the owner judges the others' findings and not their model."""
    labels = [*([reader] if reader == WRITING_GUIDE_READER else []), *(["zero-context"] if zero_context else [])]
    return f"Cold read ({', '.join(labels)}): " if labels else "Cold read: "


def build_doc_change_list(findings_by_reader: dict[str, list[dict]], target: ColdReadTarget, *, zero_context: bool = False) -> tuple[list[dict], list[dict]]:
    """Comment changes (overlapping spans merged) and the findings that could not be placed, both with the most harmful first."""
    placed, unplaced = [], []
    for reader, findings in findings_by_reader.items():
        for position, f in enumerate(findings):
            harm = f.get("harm")
            # A finding whose reader named no known harm stands in the middle, so that it is neither pushed forward nor lost at the end.
            rank = (HARM_LEVELS.index(harm if harm in HARM_LEVELS else "stuck"), position)
            anchor = clean_anchor(f.get("anchor"))
            unsure = " (the reader was unsure)" if f.get("confidence") == "unsure" else ""
            problem = f"{f['problem'].strip()}{unsure}"
            where = locate_anchor(anchor, target.text)
            if not isinstance(where, str) and touches_suggestion(*where, target):
                where = "the quote holds text that is only suggested, or runs across a suggested deletion, and nn-gdocs can't place a comment there"
            if isinstance(where, str):
                unplaced.append((rank, {"from_writing_guide": reader == WRITING_GUIDE_READER, "anchor": f.get("anchor"), "problem": problem, "reason": where}))
                continue
            placed.append((where[0], where[1], rank, f"{build_comment_start(reader, zero_context=zero_context)}{problem}"))
    placed.sort()
    merged: list[list] = []
    for start, end, rank, comment in placed:
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2].append((rank, comment))
        else:
            merged.append([start, end, [(rank, comment)]])
    changes = []
    for start, end, ranked in sorted(merged, key=lambda span: min(span[2])):
        change = {"op": "comment", "find": target.text[start:end], "text": "\n\n".join(comment for _, comment in sorted(ranked))}
        if target.doc:
            change = {"op": "comment", "doc": target.doc, "find": change["find"], "text": change["text"]}
        changes.append(change)
    return changes, [finding for _, finding in sorted(unplaced, key=lambda item: item[0])]


if __name__ == "__main__":
    print("doc_change_list_build: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
