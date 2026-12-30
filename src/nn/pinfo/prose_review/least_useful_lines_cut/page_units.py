"""A page in units, which are what a reader can cut: a sentence, a table row or a block of code. A list item's mark belongs to no unit."""

from __future__ import annotations

import re
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import HEADING_MARK, INLINE_LINK, TABLE_ROW, find_sentences

NUMBERED_ITEM = re.compile(r"\d+\. (?=.*\S)")
LIST_MARK = re.compile(rf"(?:- (?=\S)|{NUMBERED_ITEM.pattern})")  # what nn-gdocs read writes in front of a list item
SHORT_LINK = re.compile(r"\[\[([^\[\]\n]+)\]\]")
LEAD_LINE = re.compile(r"\W*(?:When to read this|Who does it|Done when)\b", re.IGNORECASE)
SENSITIVE_WORDS = re.compile(r"secret|token|password|credential|key|private", re.IGNORECASE)


@dataclass(frozen=True)
class Unit:
    number: int
    start: int  # where it starts and stops in the page's text
    stop: int
    line: int  # units with the same number here are in one paragraph
    may_be_cut: bool

    @property
    def id(self) -> str:
        return f"s{self.number}"


@dataclass(frozen=True)
class Page:
    title: str
    text: str
    units: tuple[Unit, ...]

    def show_with_ids(self) -> str:
        shown, done = "", 0
        for unit in self.units:
            shown += f"{self.text[done : unit.start]}[{unit.id}] "
            done = unit.start
        return shown + self.text[done:]

    def words_of(self, unit: Unit) -> str:
        return self.text[unit.start : unit.stop]


def compare_form(text: str) -> str:
    """The words alone, in small letters with a space around each: how two texts are compared."""
    return f" {' '.join(re.findall(r'\w+', text.lower()))} "


def split_into_units(
    title: str,
    text: str,
    *,
    header: str = "",
    code_blocks: Sequence[tuple[int, int]] = (),
    open_threads: Sequence[tuple[int, int]] = (),
    put_back: Collection[str] = (),
    known: Collection[str] = (),
    repeated_may_be_cut: bool = True,
) -> Page:
    """The page in units, each with whether a reader may cut it.

    header: the page's header, as find_header gives it. code_blocks: where Google's own code blocks stand in the text. open_threads: where the words of
    open comments and suggestions do. put_back: old words that were cut from this page before. known: the compare_form of the units that an earlier
    pass has seen. repeated_may_be_cut: False if the doc has open suggestions, because nn-gdocs then counts the copies of a sentence in another text
    than this one, and could cut the wrong copy.
    """
    header_lines = set(header.splitlines())
    put_back_forms = [compare_form(words) for words in put_back]
    units: list[Unit] = []
    in_header = bool(header_lines)
    for match, sentences in find_sentences(text):
        block = match[0]
        line = text.count("\n", 0, match.start())  # not by match, because a paragraph with line breaks inside is several
        header_line = block.strip().replace("\\_", "_")
        in_header = in_header and (header_line in header_lines or not units)  # a title can stand above the header
        is_fixed = (
            in_header
            or bool(match["fence"] or HEADING_MARK.match(block) or TABLE_ROW.fullmatch(block) or LEAD_LINE.match(block))
            or any(start < match.end() and match.start() < stop for start, stop in code_blocks)
        )
        for start, stop in sentences:
            if start == match.start() and (mark := LIST_MARK.match(block)):
                start += mark.end()
            start += len(text[start:stop]) - len(text[start:stop].lstrip())
            words = text[start:stop].rstrip()
            form = compare_form(words)
            is_discussed = any(first <= start + len(words) and start <= last for first, last in open_threads)
            may_be_cut = not (is_fixed or is_discussed or SENSITIVE_WORDS.search(words) or form in known or any(form in old for old in put_back_forms))
            may_be_cut = may_be_cut and (repeated_may_be_cut or count_as_in_doc(show_as_in_doc("." + words)[1:], text) == 1)
            units.append(Unit(len(units) + 1, start, start + len(words), line, may_be_cut and bool(form.strip())))
    return Page(title, text, tuple(units))


def show_as_in_doc(text: str) -> str:
    """The text without the marks that nn-gdocs read writes for headings, list items and links with an address."""
    text = re.sub(rf"^{LIST_MARK.pattern}", "", HEADING_MARK.sub("", text), flags=re.MULTILINE)
    return INLINE_LINK.sub(r"\1", text)


def count_as_in_doc(find: str, text: str) -> int:
    """How often nn-gdocs finds this in the doc. It takes [[NAME]] for NAME, so a linked and an unlinked copy of a sentence are the same to it."""
    return SHORT_LINK.sub(r"\1", show_as_in_doc(text)).count(SHORT_LINK.sub(r"\1", find))


if __name__ == "__main__":
    print("page_units: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.least_useful_lines_cut", file=sys.stderr)
    sys.exit(2)
