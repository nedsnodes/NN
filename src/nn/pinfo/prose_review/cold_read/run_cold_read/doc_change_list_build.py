"""Build run_cold_read's doc_change_list: each reader's findings become comments, each tied to an exact quote from the doc."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import MessageSection

WRITING_GUIDE_READER = "writing_guide_checker"
SENTENCE_ID = re.compile(r"\[s\d+\]\s?")
HARM_LEVELS = ("wrong_action", "stuck", "lost_time")  # as cold_read_answer_format__prompt.md names them, worst first
ANCHOR_TRIM = "\"'“”‘’`…. \n\t"
COMMENT_START = re.compile(r"Cold read(?: \([^)\n]*\))?: ")  # what build_comment_start writes. No group, because re.split would return it too
REPEATED_MARK = " (The last read reported this too.)"
SHORTEST_PART_QUOTE = 15  # characters: a shorter quote, such as a single word, stands inside many others by chance
LONG_WORD = re.compile(r"[^\W\d]{4,}")  # letters and _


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
    owner: str | None = None  # whose glossary the readers get beside NN_glossary
    owner_problem: str | None = None  # why nn-gdocs couldn't tell the owner
    sections: tuple[MessageSection, ...] = ()  # the messages, if it is a file of messages


@dataclass(frozen=True)
class ReaderFindings:
    """What one reader found, the most harmful first by its own judgment."""

    reader: str
    section: MessageSection | None  # the message that it read, in a file of messages
    findings: list[dict]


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
    """What stands before a finding in its comment. Only writing_guide_checker is named, so that the owner judges the others' findings and not their model."""
    labels = [*([reader] if reader == WRITING_GUIDE_READER else []), *(["zero-context"] if zero_context else [])]
    return f"Cold read ({', '.join(labels)}): " if labels else "Cold read: "


def is_same_finding(finding: dict, other: dict) -> bool:
    """Whether two reads gave the same finding: one quote holds the other, and the problems share at least 40% of the words of the one with fewer.

    In a sample of 20 such pairs, 2 were different problems on the same passage; with 25% of the words it was 5.
    """
    short, long = sorted((" ".join(clean_anchor(f.get("anchor")).split()) for f in (finding, other)), key=len)
    if short != long and (len(short) < SHORTEST_PART_QUOTE or short not in long):
        return False
    words, other_words = (set(LONG_WORD.findall(f["problem"].lower())) for f in (finding, other))
    return 5 * len(words & other_words) >= 2 * min(len(words), len(other_words))


def note_repeated_findings(findings: Sequence[dict], last_findings: Sequence[dict]) -> list[dict]:
    """The findings, each with a field repeated: whether the last read of the doc gave it too."""
    return [{**f, "repeated": any(is_same_finding(f, last) for last in last_findings)} for f in findings]


def build_doc_change_list(answers: Sequence[ReaderFindings], target: ColdReadTarget, *, zero_context: bool = False) -> tuple[list[dict], list[dict]]:
    """Comment changes (overlapping spans merged) and the findings that could not be placed, both with the most harmful first.

    A finding that note_repeated_findings calls repeated ends with REPEATED_MARK. A quote is looked for in the whole text, also if its reader saw only one
    section, because nn-gdocs needs a quote that the doc has only once.
    """
    placed, unplaced = [], []
    for answer in answers:
        reader = answer.reader
        for position, f in enumerate(answer.findings):
            harm = f.get("harm")
            # A finding whose reader named no known harm stands in the middle, so that it is neither pushed forward nor lost at the end.
            rank = (HARM_LEVELS.index(harm if harm in HARM_LEVELS else "stuck"), position)
            anchor = clean_anchor(f.get("anchor"))
            unsure = " (the reader was unsure)" if f.get("confidence") == "unsure" else ""
            problem = f"{f['problem'].strip()}{unsure}{REPEATED_MARK if f.get('repeated') else ''}"
            where = locate_anchor(anchor, target.text)
            if not isinstance(where, str) and touches_suggestion(*where, target):
                where = "the quote holds text that is only suggested, or runs across a suggested deletion, and nn-gdocs can't place a comment there"
            if isinstance(where, str):
                where += f". The finding is about the section {answer.section.name}" if answer.section else ""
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
