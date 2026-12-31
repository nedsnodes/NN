"""The cuts of a page: read them from the first reader's answer, refuse those that would lose something, and turn the others into changes of the doc."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from nn.pinfo.prose_review.least_useful_lines_cut.page_units import LIST_MARK, NUMBERED_ITEM, Page, Unit, compare_form, count_as_in_doc, show_as_in_doc

REASONS = ("elsewhere", "anyway", "history")
MIN_QUOTE_WORDS = 4
_NUMBER = r"(?:\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twice|once|half)\b|\d[\d.,:]*)"
_LIMIT = r"\b(?:at most|at least|up to|no more than|more than|fewer than|less than|under|over|within|every)"
_COUNT = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+(?:[.,:]\d+)*)"
_THING = r"(?:%|(?:percent|words?|lines?|minutes?|hours?|days?|weeks?|months?|seconds?|times|MB|GB|KB|bytes|tokens?|rounds?|runs?|agents?|reviews?)\b)"
# What an agent couldn't find out by itself if the page no longer said it.
EXACT_FACTS = (
    re.compile(r"\[\[([^\]]+)\]\]"),
    re.compile(r"`([^`]+)`"),
    re.compile(r"(?<![\w/-])(--?[A-Za-z][\w-]*(?:=[^\s`]+)?)"),  # an option, with a value behind =
    re.compile(r"(?<![\w/-])(--?[A-Za-z][\w-]* +[^\s`-][^\s`]*)"),  # an option with the word after it, which can be its value
    re.compile(r"([\w$#~./-]*[A-Za-z]\w*_\w[\w./-]*)"),  # a name with _
    re.compile(r"([\w.~-]*/[\w./-]{3,})"),  # a path
    re.compile(r"(\bexit(?:s| codes?)? \d+)", re.IGNORECASE),
    re.compile(rf"({_NUMBER}[ -]?(?:[\w-]+ )?{_THING})", re.IGNORECASE),  # an amount with its unit, also with a word between, as in 4 Fable runs
    re.compile(rf"{_LIMIT} ({_COUNT}[ -][a-z][\w-]*)", re.IGNORECASE),  # any number behind such words, with the word after it
    re.compile(r"(\$\d[\d.,]*\w*)"),  # an amount of money
)


class PageFailedError(Exception):
    """A reader or a tool failed; the message says why."""


class UnusableAnswerError(Exception):
    """A reader's answer hasn't the form that its prompt asks for."""


@dataclass(frozen=True)
class Cut:
    """Neighboring units of one paragraph that go, and what takes their place."""

    units: tuple[Unit, ...]
    now: str
    reason: str
    quote: str
    proof: str | None = None  # the second reader's quote, if its verdict was said

    def old_words(self, page: Page) -> str:
        return page.text[self.units[0].start : self.units[-1].stop]

    def count_words(self, page: Page) -> int:
        """How many words fewer the page has after it."""
        return len(self.old_words(page).split()) - len(self.now.split())


@dataclass(frozen=True)
class Place:
    """What one change of the doc replaces: neighboring cuts are one, because nn-gdocs refuses a change that touches another."""

    cuts: tuple[Cut, ...]
    start: int
    stop: int
    now: str


def _list_cuts_in_answer(answer: dict[str, Any]) -> list[dict[str, Any]]:
    cuts = answer.get("cuts")
    if answer.get("output_state") != "answered" or not isinstance(cuts, list) or not all(isinstance(cut, dict) for cut in cuts):
        raise UnusableAnswerError("its answer has no list of cuts")
    return cuts


# --- The first reader's cuts ---


def read_cuts(answer: dict[str, Any], page: Page) -> tuple[list[Cut], int]:
    """The cuts that the page's units allow, the least useful first, and how many were refused. A deletion of units that stand apart becomes several cuts."""
    by_id = {unit.id: unit for unit in page.units}
    cuts: list[Cut] = []
    refused = 0
    used: set[str] = set()
    for item in _list_cuts_in_answer(answer):
        ids, joined, quote = item.get("ids"), "" if item.get("joined") is None else item["joined"], item.get("quote") or ""
        if not isinstance(ids, list) or not ids or not all(isinstance(id_, str) for id_ in ids) or not isinstance(joined, str) or not isinstance(quote, str):
            raise UnusableAnswerError("one of its cuts has no list of ids, or a joined or a quote that is no text")
        units = sorted((by_id[id_] for id_ in dict.fromkeys(ids) if id_ in by_id), key=lambda unit: unit.number)
        joined = " ".join(joined.split())
        if mark := LIST_MARK.match(joined):
            joined = joined[mark.end() :]
        groups = _group_neighbors(units)
        if (
            len(units) != len(set(ids))
            or used.intersection(ids)
            or item.get("reason") not in REASONS
            or not all(unit.may_be_cut for unit in units)
            or (joined and len(groups) > 1)
        ):
            refused += 1
            continue
        found = [Cut(tuple(group), joined, item["reason"], quote) for group in groups]
        if any(cut.count_words(page) <= 0 for cut in found):
            refused += 1
            continue
        used.update(ids)
        cuts += found
    return cuts, refused


def _group_neighbors(units: Sequence[Unit]) -> list[list[Unit]]:
    groups: list[list[Unit]] = []
    for unit in units:
        if groups and _are_neighbors(groups[-1][-1], unit):
            groups[-1].append(unit)
        else:
            groups.append([unit])
    return groups


def _are_neighbors(first: Unit, second: Unit) -> bool:
    return first.line == second.line and first.number + 1 == second.number


# --- What the page is after them ---


def find_places(page: Page, cuts: Sequence[Cut]) -> list[Place]:
    groups: list[list[Cut]] = []
    for cut in sorted(cuts, key=lambda cut: cut.units[0].number):
        if groups and _are_neighbors(groups[-1][-1].units[-1], cut.units[0]):
            groups[-1].append(cut)
        else:
            groups.append([cut])
    return [_find_place(page, group) for group in groups]


def _find_place(page: Page, group: Sequence[Cut]) -> Place:
    first, last = group[0].units[0], group[-1].units[-1]
    now = " ".join(cut.now for cut in group if cut.now)
    start, stop = first.start, last.stop
    before, after = page.units[: first.number - 1], page.units[last.number :]
    if not now:
        if before and before[-1].line == first.line:
            start = before[-1].stop
        elif after and after[0].line == last.line:
            stop = after[0].start
        else:  # the whole paragraph goes, with the line break before it, so that no empty one is left
            start = max(page.text.rfind("\n", 0, first.start), 0)
    return Place(tuple(group), start, stop, now)


def cut_text(page: Page, cuts: Sequence[Cut]) -> str:
    """The page's text after these cuts."""
    text = page.text
    for place in reversed(find_places(page, cuts)):
        text = text[: place.start] + place.now + text[place.stop :]
    return text


def list_facts(text: str) -> set[str]:
    facts = {
        match.rstrip(".,:;()\" '-").lstrip(",:;()\" '-") if not match.startswith("-") else match.rstrip(".,:;()\"'")
        for pattern in EXACT_FACTS
        for match in pattern.findall(text)
    }
    return {" ".join(fact.split()) for fact in facts if len(fact) > 1}


def _stands_in(fact: str, text: str) -> bool:
    """Whether the text has the whole fact, not only as a part of a longer name, number or path."""
    return re.search(rf"(?<![\w/~.])(?<!\w[.,-]){re.escape(fact)}(?![\w/]|[.,-]\w)", text, re.IGNORECASE) is not None


def _has_quote(quote: str, text_form: str) -> bool:
    return len(quote.split()) >= MIN_QUOTE_WORDS and compare_form(quote) in text_form


def keep_harmless(page: Page, cuts: Sequence[Cut], *, of_user: bool = False) -> list[Cut]:
    """The cuts that lose no exact fact, no quote that a cut relies on and no whole numbered item, looked at in the page as it is after all of them.

    What a cut relies on has to stand outside all cuts or in its own new words: those of another cut may never get into the doc.
    of_user: for a page that the user has edited. There the second reader's quote and every exact fact have to stand outside all cuts, also if the reason is history.
    """
    kept = list(cuts)
    while kept:
        stays = " ".join(cut_text(page, [replace(cut, now="") for cut in kept]).split())
        stays_form = compare_form(stays)
        gone = {unit.number for cut in kept if not cut.now for unit in cut.units}

        def is_harmful(cut: Cut, stays: str = stays, stays_form: str = stays_form, gone: set[int] = gone) -> bool:
            left = f"{stays}\n{cut.now}"
            left_form = compare_form(left)
            if cut.reason == "elsewhere" and not _has_quote(cut.quote, left_form):
                return True
            if cut.proof is not None and not _has_quote(cut.proof, stays_form if of_user else left_form):
                return True
            if (of_user or cut.reason != "history") and not all(_stands_in(fact, stays if of_user else left) for fact in list_facts(cut.old_words(page))):
                return True
            line = [unit for unit in page.units if unit.line == cut.units[0].line]
            line_start = page.text.rfind("\n", 0, line[0].start) + 1
            return NUMBERED_ITEM.match(page.text, line_start) is not None and all(unit.number in gone for unit in line)

        # One at a time, the reader's last one first: with it back, the others may lose nothing any more.
        harmful = next((cut for cut in reversed(kept) if is_harmful(cut)), None)
        if harmful is None:
            break
        kept.remove(harmful)
    return kept


# --- The second reader ---


def show_cut(number: int, old: str, now: str) -> str:
    return f"<<CUT {number}: {old} =>> {now}>>"


def show_with_cuts(page: Page, cuts: Sequence[Cut]) -> str:
    """The page with each cut in its place, numbered by its place in cuts, from 1."""
    text = page.text
    for number, cut in sorted(enumerate(cuts, 1), key=lambda item: item[1].units[0].number, reverse=True):
        start, stop = cut.units[0].start, cut.units[-1].stop
        text = f"{text[:start]}{show_cut(number, text[start:stop], cut.now)}{text[stop:]}"
    return text


def keep_proven(answer: dict[str, Any], page: Page, cuts: Sequence[Cut], *, of_user: bool = False) -> list[Cut]:
    """The cuts that the second reader lets through. One without a verdict stays out, and so does one with a verdict against it beside another.

    of_user: for a page that the user has edited. There the verdict has to be said, with a quote from outside all cuts.
    """
    items = [item for item in _list_cuts_in_answer(answer) if type(item.get("cut")) is int]  # True is no number of a cut
    proven = []
    for number, cut in enumerate(cuts, 1):
        verdicts = {item.get("verdict"): item for item in items if item["cut"] == number}
        if verdicts and verdicts.keys() <= ({"said"} if of_user else {"said", "needless"}):
            quote = verdicts["said"].get("quote") if "said" in verdicts else None
            proven.append(replace(cut, proof=quote if isinstance(quote, str) else "") if "said" in verdicts else cut)
    return keep_harmless(page, proven, of_user=of_user)


# --- The changes of the doc ---


def build_changes(page: Page, places: Sequence[Place]) -> list[dict[str, Any]]:
    """For each place, a change as nn-gdocs doc_change_list_apply takes it."""
    changes = []
    for place in places:
        old = page.text[place.start : place.stop]
        find = show_as_in_doc(old) if old.startswith("\n") else show_as_in_doc("." + old)[1:]  # what stands inside a line has no mark
        change: dict[str, Any] = {"op": "replace", "find": find, "text": place.now}
        if count_as_in_doc(find, page.text) > 1:
            change["occurrence"] = count_as_in_doc(find, page.text[: place.stop])
        changes.append(change)
    return changes


if __name__ == "__main__":
    print("page_cuts: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.least_useful_lines_cut", file=sys.stderr)
    sys.exit(2)
