"""What has changed in a text: its paragraphs, the places that hold changed ones, and how a reader sees them."""

from __future__ import annotations

import itertools
import re
import sys
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from nn.pinfo.prose_review.changed_paragraphs_cold_read.doc_changed_paragraphs import DocChange
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import find_header
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import MESSAGE_HEADING, NO_MESSAGES
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import FENCED_BLOCK, HEADING_MARK

WORDS_PER_READER = 400
CHANGED_MARK = ">>> "

CODE_BLOCK = re.compile(FENCED_BLOCK, re.MULTILINE)
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
# Bold and italics with no other inside: taken out again and again, they go from the inside out. An underscore inside a name is no mark.
EMPHASIS = re.compile(
    r"(?<!\\)(\*{1,3})(?=\S)((?:[^*]|(?<=\s)\*(?=\s)|(?<=\\)\*)+)(?<=[^\s\\])\1"
    r"|(?<![\w\\])(_{1,3})(?=\S)((?:[^_]|(?<=\w)_(?=\w)|(?<=\\)_)+)(?<=[^\s\\])\3(?!\w)"
)
LIST_AND_HEADING_MARKS = re.compile(r"^(?:(?:[-*+]|\d+\\?[.)])\s+)*(?:#{1,6}\s+)?")  # an exported doc has 3\. for a list item's number
IN_CODE = "\0"  # stands for a character, or a whole code span, in which no Markdown mark counts


@dataclass(frozen=True)
class Line:
    """A line that isn't blank. It is a paragraph if it has words."""

    text: str
    words: str  # what is compared with the old text; empty if the line holds no letter or digit
    heading: str | None  # the nearest one at or above this line
    is_heading: bool


# --- The text ---


def list_lines(text: str, headings: Collection[str] | None = None) -> list[Line]:
    """The text's lines that aren't blank, without those of its header.

    headings: those of a Google Doc, whose text has "## " before each of them, and no header. No other line of it is a heading, whatever it starts with.
    """
    without_code = CODE_BLOCK.sub(lambda block: re.sub(r"\S", IN_CODE, block[0]), text)
    lines, heading = [], None
    for line, marked in zip(text.splitlines(), without_code.splitlines(), strict=True):
        if not line.strip():
            continue
        in_code = IN_CODE in marked
        is_heading = not in_code and bool(HEADING_MARK.match(line)) and (headings is None or line.removeprefix("## ").strip() in headings)
        if is_heading:
            heading = HEADING_MARK.sub("", line).strip()
        lines.append(Line(line.rstrip(), words_to_compare(line, in_code), heading, is_heading))
    header = ((find_header(text) if headings is None else None) or "").splitlines()
    as_in_header = [line.text.strip().replace("\\_", "_") for line in lines]  # find_header gives its lines so
    start = next((start for start in range(len(lines)) if as_in_header[start : start + len(header)] == header), 0)
    return lines[:start] + lines[start + len(header) :]


def words_to_compare(line: str, in_code: bool) -> str:
    if not re.search(r"[^\W_]", line):
        return ""
    if in_code:
        return line.rstrip()  # its indentation can be the whole change
    code_spans = [span[0] for span in CODE_SPAN.finditer(line)]
    line = CODE_SPAN.sub(IN_CODE, line).strip()
    while (plain := EMPHASIS.sub(lambda mark: mark[2] or mark[4], line)) != line:
        line = plain
    line = LIST_AND_HEADING_MARKS.sub("", line)
    for span in code_spans:
        line = line.replace(IN_CODE, span, 1)
    return " ".join(line.split())


@dataclass(frozen=True)
class Change:
    """The new text, and which of its paragraphs are changed. A paragraph is known by its number, a place is a range of these numbers."""

    lines: list[Line]
    paragraphs: list[int]  # for each paragraph, the number of its line
    changed: list[int]
    gone: list[str]  # the paragraphs of the old text that the new one has less often: deleted, or the old wording of a changed one
    messages: tuple[range, ...] = ()  # in a file of messages, the numbers of each message's lines
    old_messages: frozenset[tuple[str, ...]] = frozenset()  # the words of each one's paragraphs in the old text

    def paragraph(self, number: int) -> Line:
        return self.lines[self.paragraphs[number]]


def find_change(new: str, old: str | None, headings: Collection[str] | None = None) -> Change:
    lines, old_lines = list_lines(new, headings), list_lines(old or "", headings)
    paragraphs = [number for number, line in enumerate(lines) if line.words]
    copies = Counter(line.words for line in lines)
    old_copies = Counter(line.words for line in old_lines)
    changed = [number for number, line in enumerate(paragraphs) if copies[lines[line].words] > old_copies[lines[line].words]]
    gone = dict.fromkeys(line.text for line in old_lines if line.words and old_copies[line.words] > copies[line.words])
    return Change(lines, paragraphs, changed, list(gone))


def split_into_messages(change: Change, title: str, old: str | None, doc: DocChange | None) -> Change:
    """The change in a file of messages, without what changed above its first message, because no agent gets that."""

    def starts_message(line: Line) -> bool:
        # In a Google Doc's text, every heading has "## " before it.
        return line.is_heading and bool(line.heading) and line.text.startswith(MESSAGE_HEADING) and (doc is None or line.heading in doc.message_headings)

    def find_messages(lines: Sequence[Line]) -> tuple[range, ...]:
        starts = [number for number, line in enumerate(lines) if starts_message(line)]
        return tuple(range(start, end) for start, end in itertools.pairwise([*starts, len(lines)]))

    messages = find_messages(change.lines)
    if not messages:
        raise ValueError(f"{title} {NO_MESSAGES}")
    old_lines = list_lines(old or "", doc.headings if doc else None)
    return replace(
        change,
        messages=messages,
        old_messages=frozenset(_list_words(old_lines, message) for message in find_messages(old_lines)),
        changed=[number for number in change.changed if change.paragraphs[number] >= messages[0].start],
    )


def _list_words(lines: Sequence[Line], message: range) -> tuple[str, ...]:
    return tuple(lines[number].words for number in message if lines[number].words)


# --- Places: from the first changed paragraph to the last, without the one above and the one below ---


def group_in_places(changed: Sequence[int]) -> list[range]:
    places: list[range] = []
    for number in changed:
        if places and number - places[-1].stop <= 1:
            places[-1] = range(places[-1].start, number + 1)
        else:
            places.append(range(number, number + 1))
    return places


def count_words(place: range, change: Change) -> int:
    return sum(len(change.paragraph(number).text.split()) for number in place)


def split_place(place: range, change: Change) -> list[range]:
    """The place in parts that fit into WORDS_PER_READER, though a paragraph is never split. Like a place, each part goes from its first changed paragraph to its last."""
    parts = [range(place.start, place.start + 1)]
    for number in place[1:]:
        longer = range(parts[-1].start, number + 1)
        if count_words(longer, change) <= WORDS_PER_READER:
            parts[-1] = longer
        else:
            parts.append(range(number, number + 1))
    changed_in_parts = [[number for number in part if number in change.changed] for part in parts]
    return [range(numbers[0], numbers[-1] + 1) for numbers in changed_in_parts if numbers]


def share_out(parts: Sequence[range], change: Change) -> list[list[range]]:
    """The parts that each reader gets."""
    shares: list[list[range]] = []
    for part in parts:
        if shares and sum(count_words(given, change) for given in [*shares[-1], part]) <= WORDS_PER_READER:
            shares[-1].append(part)
        else:
            shares.append([part])
    return shares


def find_changed_messages(change: Change) -> list[range]:
    """The places in a file of messages: whole, each message with a changed paragraph, or that the old text has with other paragraphs or in another order."""
    places = []
    for message in change.messages:
        numbers = [number for number, line in enumerate(change.paragraphs) if line in message]
        if numbers and (not set(numbers).isdisjoint(change.changed) or _list_words(change.lines, message) not in change.old_messages):
            places.append(range(numbers[0], numbers[-1] + 1))
    return places


def find_shown_lines(part: range, change: Change) -> range:
    """The numbers of the lines that a reader sees: the part, with the paragraph above and the one below. A message is shown alone."""
    if change.messages:
        return next(message for message in change.messages if change.paragraphs[part.start] in message)
    first, last = max(0, part.start - 1), min(len(change.paragraphs) - 1, part.stop)
    return range(change.paragraphs[first], change.paragraphs[last] + 1)


def list_marked(part: range, change: Change) -> list[int]:
    """The paragraphs that the reader is asked about. A message from which some were only deleted or moved has no changed one, so there it is all of them."""
    return [number for number in part if number in change.changed] or list(part)


def find_first_heading(part: range, change: Change) -> str | None:
    return change.paragraph(list_marked(part, change)[0]).heading


def show_part(part: range, change: Change) -> str:
    """The prompt was tested with this layout. Only the part's own changes are marked, so that two readers don't report the same one."""
    marked = {change.paragraphs[number] for number in list_marked(part, change)}
    lines = [f"{CHANGED_MARK if number in marked else ''}{change.lines[number].text}" for number in find_shown_lines(part, change)]
    return "\n".join([f"--- Section: {find_first_heading(part, change) or '(top of the page)'} ---", *lines])


def show_plainly(text: str) -> str:
    """In one line and without the marks of changed paragraphs, as a reader may quote it."""
    return " ".join(text.replace(CHANGED_MARK, "").split())


if __name__ == "__main__":
    print("text_change_find: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
