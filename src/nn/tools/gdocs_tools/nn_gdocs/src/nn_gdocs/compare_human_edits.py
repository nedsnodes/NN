"""Compare two versions of a doc for human-edits-watch, and name the account that made a change."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Any

from nn_gdocs import log_unusual_event
from nn_gdocs.human_edits_doc_snapshot__common import AnswerEntry, DocSnapshot, SavedAnswers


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


_Tell = Callable[[AnswerEntry], Hashable]


def match_answers(old: DocSnapshot | SavedAnswers, new: DocSnapshot) -> dict[str, str]:
    """The key in ``old`` of each answer in ``new`` that is an old one, by its key in ``new``, whether its words changed or not.

    The rules are in tools__contract, section 12, "an unchanged answer" and "a new title". The place of an answer, given by its item's title and its numbers
    in AnswerEntry, comes last: when one question is taken out and another added, a new answer can stand in the place of an old one with the same words.
    An old answer goes to one new one at most, so the place that a moved one left is free for a new one.
    """
    old_titles, new_titles = Counter(old.item_titles), Counter(new.item_titles)
    under_gone_title = [a for a in old.answers if old_titles[a.item_title or ""] > new_titles[a.item_title or ""]]
    under_new_title = [a for a in new.answers if new_titles[a.item_title or ""] > old_titles[a.item_title or ""]]
    places = [{(a.item_title, a.item_number, a.number_in_item) for a in answers} for answers in (old.answers, new.answers)]
    changed_titles = {title for title, *_ in places[0] ^ places[1]}  # under which an Answer: line or an item came or went
    filled = [a for a in new.answers if a.text]  # an old empty Answer: line below the same line could have been filled in
    # What tells an answer in both lists, and whether it does so only if its words are the same.
    steps: list[tuple[list[AnswerEntry], list[AnswerEntry], _Tell, bool]] = [
        (old.answers, new.answers, lambda a: a.line_above and (a.item_title, a.line_above), False),
        (old.answers, new.answers, lambda a: a.item_sha and (a.item_title, a.item_sha, a.number_in_item), False),
        (under_gone_title, under_new_title, lambda a: a.item_sha and (a.item_sha, a.number_in_item), False),
        (old.answers, filled, lambda a: a.item_title in changed_titles and (a.item_title, a.line_above), True),
        (old.answers, new.answers, lambda a: (a.item_title, a.item_number, a.number_in_item), False),
    ]
    old_keys: dict[str, str] = {}
    for old_answers, new_answers, tell, needs_same_words in steps:
        old_by, new_by = _find_unique(old_answers, tell), _find_unique(new_answers, tell)
        for mark in old_by.keys() & new_by.keys():
            before, now = old_by[mark], new_by[mark]
            if now.key not in old_keys and before.key not in old_keys.values() and (before.text == now.text or not needs_same_words):
                old_keys[now.key] = before.key
    return old_keys


def _find_unique(answers: list[AnswerEntry], tell: _Tell) -> dict[Hashable, AnswerEntry]:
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
