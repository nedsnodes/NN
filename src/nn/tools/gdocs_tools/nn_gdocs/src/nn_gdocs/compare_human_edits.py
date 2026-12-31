"""Compare two versions of a doc for human-edits-watch, and name the account that made a change."""

from __future__ import annotations

import sys
from collections import Counter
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


def _reconcile_title_renames(
    prev_body_shas: dict[str, str],
    curr_answers: list[AnswerEntry],
    emitted_answers: dict[str, str],
    pending_answers: dict[str, PendingAnswer],
    recent_human_answer_activity: dict[str, float],
) -> None:
    """Transfer answer state when an item's title changes while its body stays identical."""
    curr_keys = {a.key for a in curr_answers}
    gone = {key: sha for key, sha in prev_body_shas.items() if sha and key not in curr_keys}
    new_entries = [a for a in curr_answers if a.key not in prev_body_shas and a.body_sha]
    gone_sha_counts = Counter(gone.values())
    new_sha_counts = Counter(a.body_sha for a in new_entries)
    gone_by_sha = {sha: key for key, sha in gone.items() if gone_sha_counts[sha] == 1}

    answer_states: tuple[dict[str, Any], ...] = (emitted_answers, pending_answers, recent_human_answer_activity)
    for entry in new_entries:
        old_key = gone_by_sha.get(entry.body_sha)
        if old_key is None or new_sha_counts[entry.body_sha] != 1:
            continue
        for state in answer_states:
            if old_key in state and entry.key not in state:
                state[entry.key] = state.pop(old_key)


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
