"""Say after a change how many words went in and out of a page, and on a long page ask which lines could go.

Pages grow with each change, and nobody sees it while they make one. tools__contract, section 4, has the rules: page_words and page_growth.
"""

from __future__ import annotations

import bisect
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, NamedTuple

from nn_gdocs.doc_body_elements__common import _has_deletion_marker, select_tab
from nn_gdocs.doc_header_lines__common import _first_horizontal_rule_index, has_header_line
from nn_gdocs.doc_text_index import _build_char_index_map_with_links, short_links_as_words
from nn_gdocs.parse_new_text__common import parse_inline_links
from nn_gdocs.render_doc_read__common import render_document_markdown

LONG_PAGE_WORDS = 1500  # page_growth comes only on a page with more
MIN_WORDS_GROWN = 20  # and only for a change that adds at least so many more than it takes out
# These pages grow by nature, so nobody needs to act on the numbers there.
_GROWING_TITLE = "NN_glossary"
_GROWING_TITLE_ENDINGS = ("__list", "__glossary", "__contract", "__test_plan", "__messages")

_LINE_MARK_RE = re.compile(r"^(?:- |#{1,6} |\d+\. )")  # what new text has in front of a list item or a heading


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
    """The words added and removed between two versions of a text, given as lines, without the addresses of links."""
    total = WordChange()
    for kind, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind != "equal":
            old_words, new_words = _words_without_links("\n".join(old[i1:i2])), _words_without_links("\n".join(new[j1:j2]))
            kept = sum(block.size for block in SequenceMatcher(None, old_words, new_words, autojunk=False).get_matching_blocks())
            total = total.plus(WordChange(len(new_words) - kept, len(old_words) - kept))
    return total


def _is_going(node: Any) -> bool:
    """Whether a suggestion deletes this part of a doc. The mark of that stands in the part itself, or one level down, as in {"textRun": {...}}."""
    return isinstance(node, dict) and any(_has_deletion_marker(part) for part in (node, *node.values()) if isinstance(part, dict))


def _accepted(node: Any) -> Any:
    """A part of a doc, of whatever kind, as it is once its pending suggestions are accepted: without what they delete, and without their marks."""
    if isinstance(node, list):
        return [_accepted(part) for part in _join_lines(node) if not _is_going(part)]
    if not isinstance(node, dict):
        return node
    changed = {**node, **_new_kind(node)}
    return {key: _accepted(value) for key, value in changed.items() if not key.startswith("suggested")}


def _new_kind(paragraph: dict[str, Any]) -> dict[str, Any]:
    """The style and the bullet that suggestions give a paragraph, because a read shows a heading and a list item with a mark."""
    new: dict[str, Any] = {}
    for change in (paragraph.get("suggestedParagraphStyleChanges") or {}).values():
        if (change.get("paragraphStyleSuggestionState") or {}).get("namedStyleTypeSuggested"):
            new["paragraphStyle"] = change.get("paragraphStyle") or {}
    for change in (paragraph.get("suggestedBulletChanges") or {}).values():
        if (change.get("bulletSuggestionState") or {}).get("listIdSuggested"):
            new["bullet"] = change.get("bullet") or None
    return new


def _join_lines(parts: list[Any]) -> list[Any]:
    """The parts, where a paragraph whose line break a suggestion deletes goes on in the next paragraph."""
    joined: list[Any] = []
    unended: list[Any] = []
    for part in parts:
        paragraph = part.get("paragraph") if isinstance(part, dict) else None
        runs = [*unended, *(paragraph.get("elements") or [])] if paragraph else []
        if runs and _is_going(runs[-1]):
            unended = runs
        elif paragraph:
            joined.append({**part, "paragraph": {**paragraph, "elements": runs}})
            unended = []
        else:
            joined.append(part)
    return [*joined, {"paragraph": {"elements": unended}}] if unended else joined


class TextEdit(NamedTuple):
    """Text that a change puts in place of what lies between two places in the doc, both the same for an insertion."""

    start: int
    end: int
    new_text: str


@dataclass(frozen=True)
class PageBeforeChange:
    """The page as a command read it before its write, for the two fields that its result gets."""

    raw: dict[str, Any]
    tab_id: str | None
    tab_id_only: bool

    def text(self, *, below_rule: bool = False) -> str:
        """The tab's text as a read shows it with the pending suggestions accepted: all of it, or what stands below the first horizontal line, if there is one."""
        doc_tab, _ = select_tab(self.raw, tab_id=self.tab_id, id_only=self.tab_id_only)
        body = doc_tab.get("body") or {}
        content = body.get("content") or []
        rule = _first_horizontal_rule_index(content) if below_rule else None
        accepted = _accepted(content if rule is None else content[rule + 1 :])
        shown = render_document_markdown({"tabs": [{"tabProperties": {}, "documentTab": {**doc_tab, "body": {**body, "content": accepted}}}]})
        return str(shown["text"])

    def fields(self, change: WordChange, edits: Iterable[TextEdit]) -> dict[str, Any]:
        """page_words and page_growth for the result of a change, each only if it applies. ``edits`` are its texts and their places in the tab."""
        title = str(self.raw.get("title") or "").strip()
        if not any(change) or title == _GROWING_TITLE or title.endswith(_GROWING_TITLE_ENDINGS) or not self._has_header_after(edits):
            return {}
        added, removed = change
        now = count_words(self.text()) + added - removed
        fields: dict[str, Any] = {"page_words": {"added": added, "removed": removed, "now": now}}
        if added - removed >= MIN_WORDS_GROWN and now > LONG_PAGE_WORDS:
            fields["page_growth"] = (
                f"This change puts {added} words into the page and takes {removed} out, so that it has {now} words, and long pages are read less well: "
                f"which lines of the page are now the least useful? Take out about {added - removed} words of them, but nothing that is still needed."
            )
        return fields

    def _has_header_after(self, edits: Iterable[TextEdit]) -> bool:
        """Whether the first tab has a header line once the edits are made. A line counts in both its versions while a suggestion that replaces it is pending."""
        first_tab, _ = select_tab(self.raw)
        content = (first_tab.get("body") or {}).get("content") or []
        text, starts, *_ = _build_char_index_map_with_links([e for e in content if "table" not in e], skip_suggested_deletions=False)
        if select_tab(self.raw, tab_id=self.tab_id, id_only=self.tab_id_only)[0] is first_tab:
            tables = [(e["startIndex"], e["endIndex"]) for e in content if "table" in e]
            for start, end, new_text in sorted(edits, reverse=True):
                if not any(first <= start < last for first, last in tables):  # no header line stands in a table
                    text = text[: bisect.bisect_left(starts, start)] + new_text + text[bisect.bisect_left(starts, end) :]
        return has_header_line(_LINE_MARK_RE.sub("", line) for line in text.split("\n"))


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
