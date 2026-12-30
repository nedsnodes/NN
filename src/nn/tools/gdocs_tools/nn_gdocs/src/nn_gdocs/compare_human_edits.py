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
    key: str
    item_title: str | None
    index: int
    text: str
    started_at: float
    last_changed_at: float
    updated: bool = False
    previous_answer: str | None = None
    last_unsettled_emitted_text: str | None = None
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
    gone_keys = [k for k in prev_body_shas if k not in curr_keys and prev_body_shas[k]]
    new_entries = [a for a in curr_answers if a.key not in prev_body_shas and a.body_sha]
    if not gone_keys or not new_entries:
        return

    gone_sha_counts = Counter(prev_body_shas[k] for k in gone_keys)
    new_sha_counts = Counter(a.body_sha for a in new_entries)
    gone_by_sha = {prev_body_shas[k]: k for k in gone_keys if gone_sha_counts[prev_body_shas[k]] == 1}

    for entry in new_entries:
        if new_sha_counts[entry.body_sha] != 1:
            continue
        old_key = gone_by_sha.get(entry.body_sha)
        if old_key is None or old_key == entry.key:
            continue
        if old_key in emitted_answers and entry.key not in emitted_answers:
            emitted_answers[entry.key] = emitted_answers.pop(old_key)
        if old_key in pending_answers and entry.key not in pending_answers:
            p = pending_answers.pop(old_key)
            p.key = entry.key
            p.item_title = entry.item_title
            p.index = entry.index
            pending_answers[entry.key] = p
        if old_key in recent_human_answer_activity and entry.key not in recent_human_answer_activity:
            recent_human_answer_activity[entry.key] = recent_human_answer_activity.pop(old_key)


def _match_comment_quote(snapshot: DocSnapshot, quote: str) -> tuple[str | None, bool]:
    """Return ``(item_title, orphaned)`` for a comment's quoted anchor text. Words in several items give no title: nothing says which one is meant."""
    q = quote.strip()
    if not q:
        return None, True
    titles = [title for title, block in snapshot.item_blocks if q in block]
    return titles[0] if len(titles) == 1 else None, not titles and q not in snapshot.full_accepted_text


def _diff_non_answer_lines(prev_lines: list[str], curr_lines: list[str], overwritten_lines: list[str]) -> list[str]:
    """The new and the gone lines, and those of ``overwritten_lines``, where an agent wrote over a person's change, that still hold.

    The agent's own lines among them come last, so that the limit cuts off no line of a person for them.
    """
    prev_counts = Counter(prev_lines)
    curr_counts = Counter(curr_lines)
    changed: list[str] = []
    seen_added: Counter[str] = Counter()
    for ln in curr_lines:
        extra = curr_counts[ln] - prev_counts[ln]
        if extra > 0 and seen_added[ln] < extra:
            changed.append(f"+ {ln}")
            seen_added[ln] += 1
    seen_removed: Counter[str] = Counter()
    for ln in prev_lines:
        missing = prev_counts[ln] - curr_counts[ln]
        if missing > 0 and seen_removed[ln] < missing:
            changed.append(f"- {ln}")
            seen_removed[ln] += 1
    by_agents = [ln for ln in dict.fromkeys(overwritten_lines) if ln.startswith("+ ") and ln[2:] in curr_counts and f"- {ln[2:]}" not in changed]
    changed = [ln for ln in changed if ln not in by_agents]
    changed += [ln for ln in dict.fromkeys(overwritten_lines) if ln.startswith("- ") and ln not in changed and f"+ {ln[2:]}" not in changed]
    return [*changed, *by_agents][:20]


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
