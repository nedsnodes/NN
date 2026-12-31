"""Tell each doc's owner which of the user's comments and suggestions in it nobody has answered, and which questions are on text that is gone.

A thread counts when it is open, its last post is the user's, and that post is more than WAIT old. nn-gdocs read already lists the open
threads whose last post isn't an agent's (threads_awaiting_agent). It posts nothing in the docs.
Finding them takes no model. Each message does: send_named_agent_message runs a short headless claude, and starts the owner if it is parked.

Each owner gets one message per run. The state file keeps when each thread was last reported, so that a second run on the same day doesn't
repeat it; the next day's run does, for as long as nobody has answered. An agent's question on text that is gone is reported once,
and again only if it is still there after FORGET_AFTER.
"""

from __future__ import annotations

import html
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.nn_agents_config__common import read_nn_agents_config
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import LEADER, normalize_agent_name, parse_doc_header
from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers

WAIT = timedelta(hours=2)
# The job runs daily, but not at exactly the same second: a full day here would skip every other run.
REPEAT_AFTER = timedelta(hours=20)
FORGET_AFTER = timedelta(days=30)
NO_OWNER_RECIPIENT = "pinfo_manager"
LEADER_CONTACT = "agent_systems_manager"  # a program can't message nn-leader, which runs on the Mac (agent_messaging__HLD, section 5)
SENDER = "comment_thread_sweep"
QUESTION_ON_GONE_TEXT = "question_on_gone_text"
NO_WORDS = {"comment": "(none, for example because the user reopened the thread)", "suggestion": "(none: it is a suggested edit)"}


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


def read_owner(doc: dict[str, Any]) -> str:
    """The owner in Drive or, if Drive has none, the one that the doc's header names. doc is what nn-gdocs read printed."""
    if doc.get("owner_from") == "drive":
        return doc["owner"]
    block = doc.get("header_before_first_hr") or ""
    text = f"{block}\n---\n" if block.strip() else doc.get("text") or ""
    # Until a suggested Owner is accepted, the present one stands.
    return parse_doc_header(remove_suggestion_markers(text)).owner


def build_question_on_gone_text(doc: dict[str, Any], doc_id: str, doc_title: str, comment: dict[str, Any], last_post: dict[str, Any]) -> dict[str, str]:
    return {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "owner": read_owner(doc),
        "kind": QUESTION_ON_GONE_TEXT,
        "id": comment["commentId"],
        "on": " ".join(html.unescape(comment.get("plainTextQuote") or "").split())[:200],
        "last_message": last_post.get("content") or "",
        "time": last_post["createTime"],
    }


def find_unanswered_threads(doc: dict[str, Any], doc_id: str, doc_title: str, human_user_ids: frozenset[str], now: datetime) -> list[dict[str, str]]:
    """doc is what nn-gdocs read printed."""
    owner = read_owner(doc)
    return [
        {
            "doc_id": doc_id,
            "doc_title": doc_title,
            "owner": owner,
            **{key: thread[key] for key in ("kind", "id", "on")},
            "last_message": post.get("content") or "",
            "time": post.get("createTime") or "",
        }
        for thread in doc.get("threads_awaiting_agent") or []
        if (post := find_users_last_post(thread, doc, human_user_ids)) is not None and now - datetime.fromisoformat(post["createTime"]) > WAIT
    ]


def find_recipient(owner: str, agents: dict[str, Any]) -> str:
    """Who gets a message about a doc with this Owner. agents has a key for each live agent."""
    owner = normalize_agent_name(owner)
    return LEADER_CONTACT if owner == LEADER else owner if owner in agents else NO_OWNER_RECIPIENT


def build_message(threads: list[dict[str, str]]) -> str:
    questions = [thread for thread in threads if thread["kind"] == QUESTION_ON_GONE_TEXT]
    unanswered = [thread for thread in threads if thread["kind"] != QUESTION_ON_GONE_TEXT]
    parts = [*([build_unanswered_message(unanswered)] if unanswered else []), *([build_questions_message(questions)] if questions else [])]
    return "\n\n".join(parts)


def build_questions_message(threads: list[dict[str, str]]) -> str:
    lines = [
        f"- [{thread['doc_title']}](https://docs.google.com/document/d/{thread['doc_id']}/edit) (Owner: {thread['owner'] or 'none'}), "
        f"comment {thread['id']}, asked {thread['time']}\n  On: {thread['on']}\n  The question: {' '.join(thread['last_message'].split())}"
        for thread in threads
    ]
    return "\n".join(
        [
            "In these Google Docs threads an agent asks something, but the text they were on is gone from the doc, so the user may never see the question.",
            "",
            *lines,
            "",
            "If the question still matters, ask it again on text that is in the doc now. Then reply in the old thread, starting with Done",
            "and without a question mark: comment_thread_sweep then resolves it.",
            f"You get this once, because you own the doc, or because it has no live owner. If the owner is {LEADER}, please pass it on.",
        ]
    )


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
            (
                "Start each answer with Done, Question, Deferred or Answered, and leave the thread open. If a suggestion of yours is the whole answer, write nothing about it in the thread: "
                "how_to_change, in the output of nn-gdocs read, says what to do instead. A thread is listed again each day until it is answered."
            ),
            f"You get this because you own the doc, or because it has no live owner. If the owner is {LEADER}, please pass the thread on to it. If a thread is listed by mistake, tell docs_manager.",
        ]
    )


def build_told_key(thread: dict[str, str]) -> str:
    """The thread's key in the state file. A reminder of an unanswered comment mustn't hold back the first report of a question in the same thread."""
    return f"{QUESTION_ON_GONE_TEXT}:{thread['id']}" if thread["kind"] == QUESTION_ON_GONE_TEXT else thread["id"]


def tell_owners_of_unanswered_threads(
    threads: list[dict[str, str]], agents_config: Path, state_path: Path, now: datetime, run: Callable[..., subprocess.CompletedProcess], *, dry_run: bool
) -> tuple[list[dict[str, str]], list[str]]:
    """Return the threads that were reported, or in a dry run would be, each with its recipient in to, and what went wrong."""
    agents = read_nn_agents_config(agents_config)["agents"]
    told = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    ages = {key: now - datetime.fromisoformat(time) for key, time in told.items()}
    told = {key: time for key, time in told.items() if ages[key] < FORGET_AFTER}
    by_recipient: dict[str, list[dict[str, str]]] = {}
    for thread in threads:
        if ages.get(build_told_key(thread), FORGET_AFTER) >= (FORGET_AFTER if thread["kind"] == QUESTION_ON_GONE_TEXT else REPEAT_AFTER):
            recipient = find_recipient(thread["owner"], agents)
            by_recipient.setdefault(recipient, []).append({**thread, "to": recipient})

    reported, errors = [], []
    told_at = now.astimezone(UTC).isoformat()

    # Only a few parked agents can be started at once, so the ones who have waited longest for a message come first.
    def get_order(item: tuple[str, list[dict[str, str]]]) -> tuple[str, str, str]:
        recipient, found = item
        return min(told.get(build_told_key(thread), "") for thread in found), min(thread["time"] for thread in found), recipient

    ordered = sorted(by_recipient.items(), key=get_order)
    if dry_run:
        return [thread for _, found in ordered for thread in found], []
    for recipient, found in ordered:
        outcome = run_send_named_agent_message(SENDER, recipient, build_message(found), run)
        if not outcome.reached:
            errors.append(f"{recipient} may not have been told about {len(found)} threads: {outcome.problem}. The next run tries again.")
            continue
        reported += found
        told |= {build_told_key(thread): told_at for thread in found}
        # After each message: starting several parked owners can take longer than the job may run.
        # The log holds the user's words, so only this account may read it.
        log_path = state_path.with_suffix(".alerts.jsonl")
        lines = "".join(json.dumps({"told_at": told_at, **thread}, ensure_ascii=False) + "\n" for thread in found)
        write_file_atomically(state_path, json.dumps(told, indent=1) + "\n", 0o600)
        with open(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as log:
            log.write(lines)
    return reported, errors


if __name__ == "__main__":
    sys.stderr.write("unanswered_comments: Run the package instead: uv run python -m nn.pinfo.docs_system.comment_thread_sweep --apply --tell_owners\n")
    sys.exit(2)
