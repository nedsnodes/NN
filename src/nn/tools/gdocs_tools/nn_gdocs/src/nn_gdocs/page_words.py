"""Say after a change how many words went in and out of a page, and on a long page ask which lines could go.

Pages grow with each change, and nobody sees it while they make one. tools__contract, section 4, has the rules: page_words and page_growth.
"""

from __future__ import annotations

import bisect
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, NamedTuple

from nn_gdocs.doc_body_elements__common import _has_deletion_marker, _tab_body, select_tab
from nn_gdocs.doc_header_lines__common import has_header_line
from nn_gdocs.doc_text_index import _build_char_index_map_with_links, short_links_as_words
from nn_gdocs.parse_new_text__common import parse_inline_links
from nn_gdocs.render_doc_read__common import render_document_markdown

LONG_PAGE_WORDS = 1500  # page_growth comes only on a page with more
MIN_WORDS_GROWN = 20  # and only for a change that adds at least so many more than it takes out
# These pages grow by nature, so nobody needs to act on the numbers there.
_GROWING_TITLE = "NN_glossary"
_GROWING_TITLE_ENDINGS = ("__list", "__glossary", "__contract", "__test_plan", "__messages")


def count_words(text: str) -> int:
    return len(text.split())


class WordChange(NamedTuple):
    added: int = 0
    removed: int = 0

    def plus(self, other: WordChange) -> WordChange:
        return WordChange(self.added + other.added, self.removed + other.removed)


def words_replaced(old: str, new: str) -> WordChange:
    """The words of a replacement, both texts as they were given. One that only sets or takes off a link changes no words."""
    if _words_without_links(old) == _words_without_links(new):
        return WordChange()
    return WordChange(count_words(new), count_words(old))


def _words_without_links(text: str) -> list[str]:
    return short_links_as_words(parse_inline_links(text)[0]).split()


def words_changed_between(old: Sequence[str], new: Sequence[str]) -> WordChange:
    """The words added and removed between two versions of a text, given as lines."""
    total = WordChange()
    for kind, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind != "equal":
            old_words, new_words = " ".join(old[i1:i2]).split(), " ".join(new[j1:j2]).split()
            kept = sum(block.size for block in SequenceMatcher(None, old_words, new_words, autojunk=False).get_matching_blocks())
            total = total.plus(WordChange(len(new_words) - kept, len(old_words) - kept))
    return total


def _with_suggestions_accepted(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Body content as it reads once its pending suggestions are accepted, in all that adds a word or a mark to the text of a read."""
    accepted: list[dict[str, Any]] = []
    unended: list[dict[str, Any]] = []  # what stands before a line break that a suggestion deletes, which goes on in the next paragraph
    for element in content:
        if table := element.get("table"):
            if not _has_deletion_marker(table):
                rows = [
                    {
                        **row,
                        "tableCells": [
                            {**cell, "content": _with_suggestions_accepted(cell.get("content") or [])}
                            for cell in row.get("tableCells") or []
                            if not _has_deletion_marker(cell)
                        ],
                    }
                    for row in table.get("tableRows") or []
                    if not _has_deletion_marker(row)
                ]
                accepted.append({**element, "table": {**table, "tableRows": rows}})
            continue
        paragraph = element.get("paragraph")
        if paragraph is None:
            accepted.append(element)
            continue
        runs = paragraph.get("elements") or []
        kept = [run for run in runs if not any(isinstance(value, dict) and _has_deletion_marker(value) for value in run.values())]
        if runs and kept[-1:] != runs[-1:]:
            unended += kept
            continue
        style = paragraph.get("paragraphStyle") or {}
        for change in (paragraph.get("suggestedParagraphStyleChanges") or {}).values():
            if (change.get("paragraphStyleSuggestionState") or {}).get("namedStyleTypeSuggested"):
                style = {**style, "namedStyleType": (change.get("paragraphStyle") or {}).get("namedStyleType")}
        bullet = paragraph.get("bullet")
        for change in (paragraph.get("suggestedBulletChanges") or {}).values():
            if (change.get("bulletSuggestionState") or {}).get("listIdSuggested"):
                bullet = change.get("bullet") or None
        others = {key: value for key, value in paragraph.items() if key != "bullet"}
        accepted.append({**element, "paragraph": {**others, "elements": unended + kept, "paragraphStyle": style, **({"bullet": bullet} if bullet else {})}})
        unended = []
    return [*accepted, {"paragraph": {"elements": unended}}] if unended else accepted


@dataclass(frozen=True)
class PageBeforeChange:
    """What the two fields need of the page as the command read it before its write."""

    words: int  # of the tab, with its suggestions accepted
    words_below_rule: int  # those below the first horizontal line, or all without one
    is_named_to_grow: bool
    first_tab_text: str | None  # None if the change is in the first tab itself

    @classmethod
    def of(cls, raw: dict[str, Any], tab_id: str | None, tab_id_only: bool) -> PageBeforeChange:
        title = str(raw.get("title") or "").strip()
        if title == _GROWING_TITLE or title.endswith(_GROWING_TITLE_ENDINGS):
            return cls(words=0, words_below_rule=0, is_named_to_grow=True, first_tab_text=None)
        doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
        first_tab, _ = select_tab(raw)
        body = doc_tab.get("body") or {}
        accepted = {**doc_tab, "body": {**body, "content": _with_suggestions_accepted(body.get("content") or [])}}
        shown = render_document_markdown({"title": raw.get("title"), "tabs": [{"tabProperties": {}, "documentTab": accepted}]})
        words = count_words(shown["text"])
        return cls(
            words=words,
            words_below_rule=words - count_words(shown["header_before_first_hr"]),
            is_named_to_grow=False,
            first_tab_text=None if doc_tab is first_tab else _plain_text(raw, None, False, is_edit=True)[0],
        )

    def fields(self, change: WordChange, tab_text_after: str) -> dict[str, Any]:
        """page_words and page_growth for the result of a change, each only if it applies. ``tab_text_after`` is the plain text of the changed tab after it."""
        first_tab_text = tab_text_after if self.first_tab_text is None else self.first_tab_text
        if not any(change) or self.is_named_to_grow or not has_header_line(first_tab_text.split("\n")):
            return {}
        added, removed = change
        now = self.words + added - removed
        fields: dict[str, Any] = {"page_words": {"added": added, "removed": removed, "now": now}}
        if added - removed >= MIN_WORDS_GROWN and now > LONG_PAGE_WORDS:
            fields["page_growth"] = (
                f"This change puts {added} words into the page and takes {removed} out, so that it has {now} words, and long pages are read less well: "
                f"which lines of the page are now the least useful? Take out about {added - removed} words of them, but nothing that is still needed."
            )
        return fields


def _plain_text(raw: dict[str, Any], tab_id: str | None, tab_id_only: bool, *, is_edit: bool) -> tuple[str, list[int]]:
    """A tab's text without marks, and the place in the doc of each character. A direct edit leaves out what is only suggested."""
    text, starts, *_ = _build_char_index_map_with_links(_tab_body(raw, tab_id, tab_id_only), skip_suggested_insertions=is_edit)
    return text, starts


def text_after_change(raw: dict[str, Any], start: int, end: int, new_text: str, *, tab_id: str | None, tab_id_only: bool, is_edit: bool) -> str:
    """The tab's plain text once ``new_text`` stands in place of what lies between two places in the doc."""
    text, starts = _plain_text(raw, tab_id, tab_id_only, is_edit=is_edit)
    return text[: bisect.bisect_left(starts, start)] + new_text + text[bisect.bisect_left(starts, end) :]


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
