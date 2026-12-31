"""Build run_cold_read's doc_change_list: each reader's findings become comments, each tied to an exact quote from the doc."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace

from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import MessageSection

WRITING_GUIDE_READER = "writing_guide_checker"
GENERAL_READER = "general_prompt_reader"
TERM_READERS = ("misused_terms_checker", "paraphrased_terms_checker")  # they look only at the terms of the glossaries, and only if --with_reader asks for them
# Of findings with the same harm that are joined, the one whose reader comes first stays.
READER_ORDER = (GENERAL_READER, "defect_hunt", "defect_hunt_2", "sentence_restater", "place_reader", "page_reader", WRITING_GUIDE_READER, *TERM_READERS)
BAD_NAME = "Bad name"
SENTENCE_ID = re.compile(r"\[s\d+\]\s?")
HARM_LEVELS = ("wrong_action", "stuck", "lost_time")  # as cold_read_answer_format__prompt.md names them, worst first
ANCHOR_TRIM = "\"'“”‘’`…. \n\t"
COMMENT_START = re.compile(r"Cold read(?: \([^)\n]*\))?: ")  # what build_comment_start writes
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
    text_with_links: str | None = None  # a Google Doc's whole text with its links' addresses, and with every pending suggestion accepted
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


@dataclass(frozen=True)
class ListedFinding:
    """A finding as the doc_change_list gives it out."""

    reader: str
    section: MessageSection | None
    finding: dict  # as its reader gave it
    rank: tuple[int, int]  # its harm, then its place in its reader's list
    where: tuple[int, int] | str  # the quote's start and end in the text, or why it can't be placed
    joined: tuple[ListedFinding, ...] = ()  # the same problem, named by other readers
    is_judged: bool = False  # whether a judge has said which others are the same
    is_repeated: bool = False  # whether the last read of the doc gave it too

    @property
    def is_placed(self) -> bool:
        return not isinstance(self.where, str)

    @property
    def found_by(self) -> list[str]:
        return [self.reader, *(other.reader for other in self.joined)]

    @property
    def problem(self) -> str:
        """As the comment says it."""
        unsure = " (the reader was unsure)" if self.finding.get("confidence") == "unsure" else ""
        return f"{self.finding['problem'].strip()}{unsure}{REPEATED_MARK if self.is_repeated else ''}"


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
    shared = len(words & other_words)
    return shared > 0 and 5 * shared >= 2 * min(len(words), len(other_words))


def place_findings(answers: Sequence[ReaderFindings], target: ColdReadTarget) -> list[ListedFinding]:
    """Each finding with its place in the order of harm, and where its quote stands.

    A quote is looked for in the whole text, also if its reader saw only one section, because nn-gdocs needs a quote that the doc has only once.
    """
    listed = []
    for answer in answers:
        for position, f in enumerate(answer.findings):
            harm = f.get("harm")
            # A finding whose reader named no known harm stands in the middle, so that it is neither pushed forward nor lost at the end.
            rank = (HARM_LEVELS.index(harm if harm in HARM_LEVELS else "stuck"), position)
            where = locate_anchor(clean_anchor(f.get("anchor")), target.text)
            if not isinstance(where, str) and touches_suggestion(*where, target):
                where = "the quote holds text that is only suggested, or runs across a suggested deletion, and nn-gdocs can't place a comment there"
            if isinstance(where, str):
                where += f". The finding is about the section {answer.section.name}" if answer.section else ""
            listed.append(ListedFinding(answer.reader, answer.section, f, rank, where))
    return listed


def can_be_joined(finding: ListedFinding) -> bool:
    """Whether the judge of repeats gets it. changed_docs_cold_read treats the others in its own way."""
    return finding.reader != WRITING_GUIDE_READER and finding.is_placed and not finding.finding["problem"].strip().startswith(BAD_NAME)


def join_findings(group: Sequence[ListedFinding]) -> ListedFinding:
    """The group as one finding: the one with the worst harm, in the place of the first."""
    best = min(group, key=lambda f: (f.rank[0], READER_ORDER.index(f.reader)))
    is_sure = any(f.finding.get("confidence") != "unsure" for f in group)
    finding = {**best.finding, "confidence": "sure"} if is_sure else best.finding
    return replace(best, finding=finding, rank=min(f.rank for f in group), joined=tuple(f for f in group if f is not best))


def note_repeated(finding: ListedFinding, last_findings: Sequence[dict]) -> ListedFinding:
    """The finding with whether the last read of the doc gave it too, or one that was joined into it."""
    is_repeated = any(is_same_finding(f.finding, last) for f in (finding, *finding.joined) for last in last_findings)
    return replace(finding, is_repeated=is_repeated)


def build_doc_change_list(
    listed: Sequence[ListedFinding], target: ColdReadTarget, *, zero_context: bool = False
) -> tuple[list[dict], list[dict], list[ListedFinding]]:
    """Comment changes (overlapping spans merged), the findings that could not be placed, both with the most harmful first, and all findings in this order."""

    def comment(finding: ListedFinding) -> str:
        return f"{build_comment_start(finding.reader, zero_context=zero_context)}{finding.problem}"

    def by_harm(finding: ListedFinding) -> tuple[tuple[int, int], str]:
        return finding.rank, comment(finding)

    merged: list[list] = []
    for finding in sorted((f for f in listed if f.is_placed), key=lambda f: (*f.where, by_harm(f))):
        start, end = finding.where
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2].append(finding)
        else:
            merged.append([start, end, [finding]])
    changes, in_order = [], []
    for start, end, findings in sorted(merged, key=lambda span: min(map(by_harm, span[2]))):
        findings.sort(key=by_harm)
        in_order += findings
        about_doc = {"doc": target.doc} if target.doc else {}
        changes.append({"op": "comment", **about_doc, "find": target.text[start:end], "text": "\n\n".join(map(comment, findings))})
    unplaced = sorted((f for f in listed if not f.is_placed), key=lambda f: f.rank)
    shown = [
        {"from_writing_guide": f.reader == WRITING_GUIDE_READER, "anchor": f.finding.get("anchor"), "problem": f.problem, "reason": f.where} for f in unplaced
    ]
    return changes, shown, [*in_order, *unplaced]


def build_found_by(findings: Sequence[ListedFinding]) -> list[dict]:
    """For each finding, which readers named it, and what was joined into it. The doc_change_list doesn't say it, so that a finding is judged and not its reader."""
    return [
        {
            "id": f"f{number}",
            "anchor": f.finding.get("anchor"),
            "problem": f.problem,
            "found_by": f.found_by,
            "joined": [{"reader": other.reader, "anchor": other.finding.get("anchor"), "problem": other.finding["problem"].strip()} for other in f.joined],
        }
        for number, f in enumerate(findings, 1)
    ]


if __name__ == "__main__":
    print("doc_change_list_build: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
