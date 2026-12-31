"""What the test's doc must hold: its paragraphs and table, and what each change does to them."""

from __future__ import annotations

import copy
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

HEADER_LINES = (
    "Owner: test_systems_manager · #edit",
    "A program rewrites this page again and again to test nn-gdocs. Change nothing here by hand, and rely on nothing here.",
)
TERM = "test_case"  # a glossary term that is no page's title: nn-gdocs gives it the code font


@dataclass(frozen=True)
class Look:
    bold: bool = False
    code: bool = False
    link: str = ""


PLAIN = Look()


@dataclass
class Paragraph:
    key: int
    kind: str  # normal, h1 to h6, bullet or number
    runs: list[tuple[str, Look]]
    level: int = 0
    list_key: int = 0  # the numbered list that a number belongs to

    @property
    def words(self) -> str:
        return "".join(text for text, _look in self.runs)

    @property
    def is_list_item(self) -> bool:
        return self.kind in ("bullet", "number")

    @property
    def is_uniform(self) -> bool:
        """Whether a new line in its place has only one possible look."""
        return len(self.runs) == 1 and not self.runs[0][1].link and not self.runs[0][1].bold

    @property
    def is_code(self) -> bool:
        return any(look.code for _text, look in self.runs)


Page = list[Paragraph]
Table = list[list[str]]


@dataclass
class Edit:
    """One change of the paragraphs. A pending suggestion counts only in the accepted page."""

    apply: Callable[[Page], None]
    touched: set[int]
    pending: bool = False
    suggestion_ids: set[str] = field(default_factory=set)
    changed_words: str = ""


@dataclass
class Change:
    """A change to ask nn-gdocs for: as an object of a doc_change_list, or as a command of its own, if there is one."""

    listed: dict
    edit: Edit


def describe_runs(runs: Sequence[tuple[str, Look]]) -> str:
    parts = []
    for text, look in runs:
        marks = [name for name, on in (("bold", look.bold), ("code", look.code), (look.link, look.link)) if on]
        parts.append(f"{{{text}}}({', '.join(marks)})" if marks else text)
    return "".join(parts)


def describe_page(page: Page, table: Table) -> list[str]:
    counts: dict[int, int] = {}
    lines = []
    for number, row in enumerate(table):
        cells = [describe_runs([(cell, Look(bold=number == 0, code=cell == TERM))]) for cell in row]
        lines.append(("header row " if number == 0 else "row ") + " | ".join(cells))
    for paragraph in page:
        kind = paragraph.kind
        if kind == "number":
            counts[paragraph.list_key] = counts.get(paragraph.list_key, 0) + 1
            kind = f"number {counts[paragraph.list_key]} level 0"
        elif kind == "bullet":
            kind = f"bullet level {paragraph.level}"
        lines.append(f"{kind}: {describe_runs(paragraph.runs)}")
    return lines


def position(page: Page, key: int) -> int:
    return next(number for number, paragraph in enumerate(page) if paragraph.key == key)


def swap_words(key: int, old: str, new: str) -> Callable[[Page], None]:
    def apply(page: Page) -> None:
        paragraph = page[position(page, key)]
        paragraph.runs = [(text.replace(old, new), look) for text, look in paragraph.runs]

    return apply


def put_beside(key: int, new: list[Paragraph], *, below: bool) -> Callable[[Page], None]:
    def apply(page: Page) -> None:
        at = position(page, key) + below
        page[at:at] = copy.deepcopy(new)

    return apply


def put_in_place(key: int, new: list[Paragraph]) -> Callable[[Page], None]:
    def apply(page: Page) -> None:
        at = position(page, key)
        page[at : at + 1] = copy.deepcopy(new)

    return apply


def give_kind(key: int, kind: str) -> Callable[[Page], None]:
    def apply(page: Page) -> None:
        paragraph = page[position(page, key)]
        if paragraph.kind != kind:
            paragraph.kind, paragraph.level = kind, 0

    return apply


def in_order(*applies: Callable[[Page], None]) -> Callable[[Page], None]:
    def apply(page: Page) -> None:
        for one in applies:
            one(page)

    return apply


if __name__ == "__main__":
    sys.stderr.write("nn_gdocs_end_to_end_test: run it as a package: uv run python -m nn.test_systems.nn_gdocs_end_to_end_test NUMBER\n")
    sys.exit(2)
