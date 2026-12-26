"""Tell each doc's owner which of the user's comments and suggestions in it nobody has answered.

A thread counts when it is open, its last post is the user's, and that post is more than WAIT old. nn-gdocs read already lists the open
threads whose last post isn't an agent's (threads_awaiting_agent). It posts nothing in the docs.
Finding them takes no model. Each message does: send_named_agent_message runs a short headless claude, and starts the owner if it is parked.

Each owner gets one message per run. The state file keeps when each thread was last reported, so that a second run on the same day doesn't
repeat it; the next day's run does, for as long as nobody has answered.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_github_app import write_file_atomically
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep import LEADER, normalize_agent_name, parse_doc_header

WAIT = timedelta(hours=2)
# The job runs daily, but not at exactly the same second: a full day here would skip every other run.
REPEAT_AFTER = timedelta(hours=20)
FORGET_AFTER = timedelta(days=30)
NO_OWNER_RECIPIENT = "pia_manager"
LEADER_CONTACT = "agent_systems_manager"  # a program can't message nn-leader, which runs on the Mac (agent_messaging__HLD, section 5)
SENDER = "comment_thread_sweep"
NO_WORDS = {"comment": "(none, for example because the user reopened the thread)", "suggestion": "(none: it is a suggested edit)"}


def is_overdue(time: str, now: datetime) -> bool:
    """A time that can't be read counts as overdue: a needless message is better than a lost question."""
    try:
        return now - datetime.fromisoformat(time) > WAIT
    except (ValueError, TypeError):
        return True


def find_users_last_post(thread: dict[str, str], doc: dict[str, Any], human_user_ids: frozenset[str]) -> dict[str, Any] | None:
    """The thread's last post if it is the user's, or None. threads_awaiting_agent only rules out the agents that nn-gdocs knows, and
    counts deleted posts, whose author may be empty."""
    key, id_key = ("comments", "commentId") if thread["kind"] == "comment" else ("suggestion_threads", "suggestionId")
    for found in doc.get(key) or []:
        if found.get(id_key) == thread["id"]:
            posts = [post for post in (found.get("headPost") or {}, *(found.get("replies") or [])) if post.get("deleted") is not True]
            if posts and (posts[-1].get("author") or {}).get("user") in human_user_ids:
                return posts[-1]
    return None


def find_unanswered_threads(doc: dict[str, Any], doc_id: str, doc_title: str, human_user_ids: frozenset[str], now: datetime) -> list[dict[str, str]]:
    """doc is what nn-gdocs read printed."""
    block = doc.get("header_before_first_hr") or ""
    text = f"{block}\n---\n" if block.strip() else doc.get("text") or ""
    # Until a suggested Owner is accepted, the present one stands.
    header = parse_doc_header(re.sub(r"\[\+SUGGESTED_INS:[^\]]*\]|\[-SUGGESTED_DEL:([^\]]*)\]", r"\1", text))
    return [
        {
            "doc_id": doc_id,
            "doc_title": doc_title,
            "owner": header.owner,
            **{key: thread[key] for key in ("kind", "id", "on")},
            "last_message": post.get("content") or "",
            "time": post.get("createTime") or "",
        }
        for thread in doc.get("threads_awaiting_agent") or []
        if (post := find_users_last_post(thread, doc, human_user_ids)) is not None and is_overdue(post.get("createTime") or "", now)
    ]


def build_unanswered_message(threads: list[dict[str, str]]) -> str:
    lines = [
        f"- [{thread['doc_title']}](https://docs.google.com/document/d/{thread['doc_id']}/edit) (Owner: {thread['owner'] or 'none'}), "
        f"{thread['kind']} {thread['id']}, waiting since {thread['time']}\n  On: {thread['on'] or '(no text)'}\n  The user's last words: {' '.join(thread['last_message'].split()) or NO_WORDS[thread['kind']]}"
        for thread in threads
    ]
    return "\n".join(
        [
            "The user is waiting for an answer in these Google Docs threads. Please do what each one asks, and answer it in its thread.",
            "",
            *lines,
            "",
            "Start each answer with Done, Suggested, Question or Deferred, and leave the thread open. A thread is listed again each day until it is answered.",
            f"You get this because you own the doc, or because it has no live owner. If the owner is {LEADER}, please pass the thread on to it. If a thread is listed by mistake, tell prose_info_manager.",
        ]
    )


def tell_owners_of_unanswered_threads(
    threads: list[dict[str, str]], agents_config: Path, state_path: Path, now: datetime, run: Callable[..., subprocess.CompletedProcess], *, dry_run: bool
) -> tuple[list[dict[str, str]], list[str]]:
    """Return the threads that were reported, or in a dry run would be, each with its recipient in to, and what went wrong."""
    try:
        agents = json.loads(agents_config.read_text(encoding="utf-8"))["agents"]
        if not agents or not isinstance(agents, dict):
            raise ValueError("its agents field must be an object with a key for each named agent")
    except (OSError, ValueError, KeyError, TypeError) as error:  # without the names, every thread would go to NO_OWNER_RECIPIENT
        return [], [f"Can't read the named agents from {agents_config}: {type(error).__name__}: {error}. No owner was told. The next run tries again."]
    try:
        told = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        ages = {thread_id: now - datetime.fromisoformat(time) for thread_id, time in told.items()}
    except (OSError, ValueError, TypeError, AttributeError) as error:
        return [], [
            f"Can't use the state file {state_path}: {error}. No owner was told. prose_info_manager: delete it; the next run then reports every thread."
        ]

    told = {thread_id: time for thread_id, time in told.items() if ages[thread_id] < FORGET_AFTER}
    by_recipient: dict[str, list[dict[str, str]]] = {}
    for thread in threads:
        if ages.get(thread["id"], REPEAT_AFTER) >= REPEAT_AFTER:
            owner = normalize_agent_name(thread["owner"])
            recipient = LEADER_CONTACT if owner == LEADER else owner if owner in agents else NO_OWNER_RECIPIENT
            by_recipient.setdefault(recipient, []).append({**thread, "to": recipient})

    reported, errors = [], []
    told_at = now.astimezone(UTC).isoformat()

    # Only a few parked agents can be started at once, so the ones who have waited longest for a message come first.
    def get_order(item: tuple[str, list[dict[str, str]]]) -> tuple[str, str, str]:
        recipient, found = item
        return min(told.get(thread["id"], "") for thread in found), min(thread["time"] for thread in found), recipient

    ordered = sorted(by_recipient.items(), key=get_order)
    if dry_run:
        return [thread for _, found in ordered for thread in found], []
    for recipient, found in ordered:
        outcome = run_send_named_agent_message(SENDER, recipient, build_unanswered_message(found), run)
        if not outcome.reached:
            errors.append(f"{recipient} may not have been told about {len(found)} unanswered threads: {outcome.problem}. The next run tries again.")
            continue
        reported += found
        told |= {thread["id"]: told_at for thread in found}
        # After each message: starting several parked owners can take longer than the job may run.
        # The log holds the user's words, so only this account may read it.
        log_path = state_path.with_suffix(".alerts.jsonl")
        lines = "".join(json.dumps({"told_at": told_at, **thread}, ensure_ascii=False) + "\n" for thread in found)
        try:
            write_file_atomically(state_path, json.dumps(told, indent=1) + "\n", 0o600)
        except OSError as error:
            errors.append(f"Couldn't save {state_path}: {error}. The next run may repeat the message to {recipient}.")
        try:
            with open(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as log:
                log.write(lines)
        except OSError as error:
            errors.append(f"Couldn't write {log_path}: {error}. {recipient} was told about {', '.join(thread['id'] for thread in found)}.")
    return reported, errors


if __name__ == "__main__":
    sys.stderr.write("unanswered_comments: Run the package instead: uv run python -m nn.PIA.prose_info.comment_thread_sweep --apply --tell_owners\n")
    sys.exit(2)
