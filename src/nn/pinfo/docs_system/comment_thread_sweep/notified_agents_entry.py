"""Empty a doc's list of notified agents, which nn-gdocs keeps in Drive, where no agent waits for the user any more.

nn-gdocs adds an agent to the list when it makes a suggestion or asks something in a doc that it doesn't own. Older docs also have names in their header,
after "Notified of user edits". "The entry" below means both places. It goes as soon as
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

from nn.common.atomic_file_write__common import write_file_atomically
from nn.pinfo.docs_system.comment_thread_sweep.user_edits import ToldState, get_user, is_everything_told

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


def read_idle_since(path: Path) -> dict[str, str]:
    """By doc ID: since when nothing by an agent has been open in it. A damaged file stops the run."""
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(saved, dict):  # it would pass unnoticed while no doc has the entry
        raise SweepError(f"{path} doesn't hold a JSON object. docs_manager: delete it, and the 7 days start again for every doc")
    return saved


def update_idle_since(old: dict[str, str], docs_with_entry: list[dict[str, Any]], unread_doc_ids: Iterable[str], now: datetime) -> dict[str, str]:
    """The times for each doc with the entry where nothing is open. A doc that couldn't be read keeps its time."""
    idle = {doc["doc_id"]: old.get(doc["doc_id"], now.astimezone(UTC).isoformat()) for doc in docs_with_entry if not doc["has_pending_item"]}
    return idle | {doc_id: old[doc_id] for doc_id in unread_doc_ids if doc_id in old}


def write_idle_since(path: Path, idle_since: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_file_atomically(path, json.dumps(idle_since, indent=1) + "\n", 0o600)


def remove_finished_entries(
    docs_with_entry: list[dict[str, Any]],
    idle_since: dict[str, str],
    now: datetime,
    run_gdocs: Callable[[list[str]], Any],
    read_state: Callable[[], ToldState],
    examine: Callable[[dict[str, Any], str, str], tuple[dict[str, Any] | None, dict[str, Any] | None]],
    removed: list[dict[str, Any]],
    refused: list[dict[str, Any]],
    *,
    dry_run: bool,
) -> list[str]:
    """Return what went wrong. removed gets each doc as soon as its entry is gone, and refused each one where nn-gdocs refused.

    examine gives, for a read doc, what the user did in it and its record as in docs_with_entry, or None for each. idle_since loses the docs
    whose entry is gone or where the fresh read finds something open, so that a later entry gets its full time. A dry run takes it that everyone
    who is still to be told would be reached.
    """
    errors: list[str] = []
    for doc in docs_with_entry:
        doc_id, title = doc["doc_id"], doc["doc_title"]
        is_idle = doc_id in idle_since and now - datetime.fromisoformat(idle_since[doc_id]) >= IDLE_BEFORE_REMOVAL
        is_finished = doc["user_edits"] is not None and not doc["has_open_item"] and (dry_run or is_everything_told(doc["user_edits"], read_state()))
        if not (is_idle or is_finished):
            continue
        if not dry_run:
            command = ["read", doc_id, "--include-closed"]
            try:
                fresh = run_gdocs(command)
                if fresh.get("notified_agents") is None:
                    raise SweepError(fresh.get("drive_values_error") or "nn-gdocs read gave no notified_agents")
                user_edits, record = examine(fresh, doc_id, title)
                if record is None or record["has_pending_item"]:
                    idle_since.pop(doc_id, None)
                    continue
                if record["has_open_item"] and not is_idle:
                    continue
                if user_edits is not None and not is_everything_told(user_edits, read_state()):
                    continue
                doc = record
                if not fresh.get("revision_id"):  # as for an account that may only comment on the doc, so that no later run can do it either
                    why = "Google gives this account no revision ID of the doc, so its list can't be emptied safely"
                    refused.append({"doc_id": doc_id, "doc_title": title, "why": why})
                    continue
                command = ["notified_agents_change", doc_id, "--remove_all", "--if_revision_id", fresh["revision_id"]]
                run_gdocs(command)
            except SweepError as error:
                # Exit 1 of the change: the doc has changed since the read, or a name in its header can't be removed directly. A later run tries again.
                if command[0] != "read" and error.nn_gdocs_exit_code == 1:
                    refused.append({"doc_id": doc_id, "doc_title": title, "why": str(error)})
                else:
                    errors.append(f"The list of notified agents may still be there for {title} ({doc_id}): {error}. The next run tries again.")
                continue
        idle_since.pop(doc_id, None)
        removed.append({"doc_id": doc_id, "doc_title": title, "notified_agents": doc["notified_agents"]})
    return errors


if __name__ == "__main__":
    sys.stderr.write("notified_agents_entry: Run the package instead: uv run python -m nn.pinfo.docs_system.comment_thread_sweep --apply --tell_decisions\n")
    sys.exit(2)
