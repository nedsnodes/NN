"""Compare two versions of a doc for human-edits-watch, and name the account that made a change."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Any

from nn_gdocs import log_unusual_event
from nn_gdocs.human_edits_doc_snapshot__common import AnswerEntry, DocSnapshot


@dataclass
class PendingAnswer:
    item_title: str | None
    index: int
    text: str
    last_changed_at: float
    previous_answer: str | None = None  # the one emitted before, if any
    coalesced_with_agent_edit: bool = False


def _author_label(author: dict[str, Any] | None) -> str | None:
    if not isinstance(author, dict):
        return None
    for key in ("displayName", "display_name", "emailAddress", "email", "user"):
        val = author.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _version_delta(prev_version: str | None, curr_version: str | None) -> int | None:
    if prev_version is None or curr_version is None:
        return None
    try:
        return int(curr_version) - int(prev_version)
    except ValueError as error:
        log_unusual_event("f19aede04c168dabdf35e74bd97e5f27", "data_in_wrong_form", "A version that Drive gives for a doc isn't a number", error)
        return None


def match_answers(old: list[AnswerEntry], new: list[AnswerEntry]) -> dict[str, str]:
    """The key in ``old`` of each answer in ``new`` that is an old one, by its key in ``new``, whether its words changed or not.

    Its place, given by its item's title and its numbers in AnswerEntry, tells an answer as long as no Answer: line and no item with that title came
    or went. If one did, another answer can stand in its place with the same words, so what stands around it counts first. An old answer goes to
    one new one at most: when nothing tells which of two is new, the other one is taken for new.
    """

    def places(answers: list[AnswerEntry]) -> dict[str | None, set[tuple[int, int]]]:
        found: dict[str | None, set[tuple[int, int]]] = {}
        for a in answers:
            found.setdefault(a.item_title, set()).add((a.item_number, a.number_in_item))
        return found

    old_places, new_places = places(old), places(new)

    def has_moved(a: AnswerEntry) -> bool:
        return old_places.get(a.item_title) != new_places.get(a.item_title)

    def by_place(a: AnswerEntry) -> Hashable:
        return a.item_title, a.item_number, a.number_in_item

    def by_line_above(a: AnswerEntry) -> Hashable:
        return a.item_title, a.line_above

    def by_line_above_filled(a: AnswerEntry) -> Hashable:
        return by_line_above(a) if a.text or not has_moved(a) else None

    def by_line_above_if_moved(a: AnswerEntry) -> Hashable:
        return by_line_above(a) if has_moved(a) else None

    def by_context_if_moved(a: AnswerEntry) -> Hashable:  # also under another title
        return a.context_sha if has_moved(a) else None

    steps: list[tuple[Callable[[AnswerEntry], Hashable], bool]] = [  # what tells an answer, and whether its words must be the same too
        (by_line_above_filled, True),  # an empty line put in above an answer says nothing about it, but among the same lines, words can have moved
        (by_line_above_if_moved, False),
        (by_context_if_moved, False),
        (by_place, True),
        (by_line_above, False),
        (by_place, False),
    ]
    old_keys: dict[str, str] = {}
    for tell, needs_same_words in steps:
        old_by, new_by = _find_unique(old, tell), _find_unique(new, tell)
        for mark in old_by.keys() & new_by.keys():
            before, now = old_by[mark], new_by[mark]
            if now.key not in old_keys and before.key not in old_keys.values() and (before.text == now.text or not needs_same_words):
                old_keys[now.key] = before.key
    return old_keys


def _find_unique(answers: list[AnswerEntry], tell: Callable[[AnswerEntry], Hashable]) -> dict[Hashable, AnswerEntry]:
    """The answers by what ``tell`` gives for them, without those for which it gives nothing or the same as for another one."""
    counts = Counter(map(tell, answers))
    return {mark: a for a in answers if (mark := tell(a)) and counts[mark] == 1}


def _match_comment_quote(snapshot: DocSnapshot, quote: str) -> tuple[str | None, bool]:
    """Return ``(item_title, orphaned)`` for a comment's quoted anchor text. Words in several items give no title: nothing says which one is meant."""
    q = quote.strip()
    if not q:
        return None, True
    titles = [title for title, block in snapshot.item_blocks if q in block]
    title = titles[0] if len(titles) == 1 else None
    return title, not titles and q not in snapshot.full_accepted_text


def _list_surplus_lines(lines: list[str], others: list[str]) -> list[str]:
    """The lines that ``others`` lacks. Of a line that both have, the first ones count as those that ``lines`` has more of."""
    surplus = Counter(lines) - Counter(others)
    found: list[str] = []
    for line in lines:
        if surplus[line] > 0:
            found.append(line)
            surplus[line] -= 1
    return found


def _diff_non_answer_lines(prev_lines: list[str], curr_lines: list[str], overwritten_lines: list[str]) -> list[str]:
    """The new and the gone lines, and those of ``overwritten_lines``, where an agent wrote over a person's change, that still hold.

    The agent's own lines among them come last, so that the limit cuts off no line of a person for them.
    """
    changed = [f"+ {ln}" for ln in _list_surplus_lines(curr_lines, prev_lines)]
    changed += [f"- {ln}" for ln in _list_surplus_lines(prev_lines, curr_lines)]
    overwritten = list(dict.fromkeys(overwritten_lines))
    by_agents = [ln for ln in overwritten if ln.startswith("+ ") and ln[2:] in curr_lines and f"- {ln[2:]}" not in changed]
    changed = [ln for ln in changed if ln not in by_agents]
    changed += [ln for ln in overwritten if ln.startswith("- ") and ln not in changed and f"+ {ln[2:]}" not in changed]
    return [*changed, *by_agents][:20]


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
