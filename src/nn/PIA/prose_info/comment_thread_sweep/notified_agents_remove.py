"""Remove the header entry "Notified of user edits" from docs where no agent waits for the user any more.

nn-gdocs adds an agent to the entry when it makes a suggestion or asks something in a doc that it doesn't own. The entry goes as soon as
everyone has been told what the user did there and nothing by an agent is open. If the user does nothing, for example because an agent withdrew
its suggestion, it goes after IDLE_BEFORE_REMOVAL. Each removal is tied to a fresh read of the doc, so that an agent that has just made
a new suggestion keeps its place.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_github_app import write_file_atomically
from nn.PIA.prose_info.comment_thread_sweep.user_edits_tell import ToldState, get_user, is_everything_told

IDLE_BEFORE_REMOVAL = timedelta(days=7)
ASKS_RE = re.compile(r"\s*Question\b|.*\?", re.DOTALL)


class SweepError(Exception):
    """Configuration, CLI, or nn-gdocs execution error (exit 2)."""

    def __init__(self, message: str, *, nn_gdocs_exit_code: int | None = None) -> None:
        super().__init__(message)
        self.nn_gdocs_exit_code = nn_gdocs_exit_code


def has_open_item_by_agent(doc: dict[str, Any], agent_user_ids: frozenset[str], pending_suggestion_ids: set[str] | None = None) -> bool:
    """Whether an agent's suggestion is open, or a thread whose last post is an agent's question. doc is what nn-gdocs read printed.

    pending_suggestion_ids: if given, a suggestion counts only if it is among these, because the thread of a withdrawn one can say OPEN forever.
    Without it, the answer is on the safe side: these IDs leave out suggestions in other tabs and those that change only style.
    """
    for thread in [*(doc.get("suggestion_threads") or []), *(doc.get("comments") or [])]:
        suggestion_id = thread.get("suggestionId")
        if thread.get("status") != "OPEN" or (suggestion_id and pending_suggestion_ids is not None and suggestion_id not in pending_suggestion_ids):
            continue
        head = thread.get("headPost") or {}
        if suggestion_id and get_user(head) in agent_user_ids:
            return True
        replies = sorted(thread.get("replies") or [], key=lambda reply: datetime.fromisoformat(reply["createTime"]))
        posts = [post for post in (head, *replies) if post.get("deleted") is not True]
        if posts and get_user(posts[-1]) in agent_user_ids and ASKS_RE.match(posts[-1].get("content") or ""):
            return True
    return False


def update_idle_since(path: Path, docs_with_entry: list[dict[str, Any]], unread_doc_ids: Iterable[str], now: datetime, *, dry_run: bool) -> dict[str, datetime]:
    """Since when nothing by an agent has been open, for each doc with the entry where nothing is. A doc that couldn't be read keeps its time."""
    try:
        old = {doc_id: datetime.fromisoformat(time) for doc_id, time in json.loads(path.read_text(encoding="utf-8")).items()}
        if any(time.tzinfo is None for time in old.values()):
            raise ValueError("a time without its time zone")
    except (OSError, ValueError, TypeError, AttributeError):  # missing or damaged: the wait only starts again
        old = {}
    idle = {doc["doc_id"]: old.get(doc["doc_id"], now) for doc in docs_with_entry if not doc["has_pending_item"]}
    idle |= {doc_id: old[doc_id] for doc_id in unread_doc_ids if doc_id in old}
    if not dry_run and (idle or path.exists()):
        path.parent.mkdir(parents=True, exist_ok=True)
        times = {doc_id: time.astimezone(UTC).isoformat() for doc_id, time in idle.items()}
        write_file_atomically(path, json.dumps(times, indent=1) + "\n", 0o600)
    return idle


def remove_finished_entries(
    docs_with_entry: list[dict[str, Any]],
    idle_since: dict[str, datetime],
    now: datetime,
    run_gdocs: Callable[[list[str]], Any],
    read_state: Callable[[], ToldState],
    examine: Callable[[dict[str, Any], str, str], tuple[dict[str, Any] | None, dict[str, Any] | None]],
    removed: list[dict[str, Any]],
    *,
    dry_run: bool,
) -> list[str]:
    """Return what went wrong. removed gets each doc as soon as its entry is gone.

    examine gives, for a read doc, what the user did in it and its record as in docs_with_entry, or None for each. A dry run lists only the
    docs that have been idle long enough, since it tells nobody.
    """
    errors: list[str] = []
    for doc in docs_with_entry:
        doc_id, title = doc["doc_id"], doc["doc_title"]
        is_idle = doc_id in idle_since and now - idle_since[doc_id] >= IDLE_BEFORE_REMOVAL
        is_finished = not dry_run and doc["user_edits"] is not None and not doc["has_open_item"] and is_everything_told(doc["user_edits"], read_state())
        if not (is_idle or is_finished):
            continue
        if not dry_run:
            command = ["read", doc_id, "--include-closed"]
            try:
                fresh = run_gdocs(command)
                user_edits, record = examine(fresh, doc_id, title)
                if record is None or record["has_pending_item" if is_idle else "has_open_item"]:
                    continue
                if user_edits is not None and not is_everything_told(user_edits, read_state()):
                    continue
                doc = record
                command = ["notified_agents_change", doc_id, "--remove_all", "--if_revision_id", fresh["revision_id"]]
                run_gdocs(command)
            except SweepError as error:
                # Exit 1 of the change: the doc has changed since the read, or its header can't be written directly. A later run tries again.
                if command[0] == "read" or error.nn_gdocs_exit_code != 1:
                    errors.append(f"The entry Notified of user edits may still be in {title} ({doc_id}): {error}. The next run tries again.")
                continue
        removed.append({"doc_id": doc_id, "doc_title": title, "notified_agents": doc["notified_agents"]})
    return errors


if __name__ == "__main__":
    sys.stderr.write("notified_agents_remove: Run the package instead: uv run python -m nn.PIA.prose_info.comment_thread_sweep --apply --tell_decisions\n")
    sys.exit(2)
