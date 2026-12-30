"""Tell a doc's Owner, and the agents that nn-gdocs notes for it because they suggested or asked something there, what the user decided and wrote there.

The user's decisions are on agents' suggestions. What they wrote is a comment or reply that no agent has answered yet. So an agent that waits for
the user can go on without the user saying in chat that they are done. It posts nothing in the docs. Finding all this takes no model. Each message
does, as in unanswered_comments.

Each doc gives each recipient one message per run. The state file keeps, for each decision and post, who is to be told and who still waits. That is
settled when it is first found, so an agent that is noted later gets no old news. doc_change_watcher and the daily timer may run this
at the same time, so a lock covers each doc's messages from reading the state file to writing it.
"""

from __future__ import annotations

import fcntl
import html
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from itertools import takewhile
from pathlib import Path
from textwrap import indent
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.nn_agents_config__common import read_nn_agents_config
from nn.pinfo.docs_system.comment_thread_sweep.unanswered_comments import LEADER_CONTACT, SENDER, find_recipient, read_owner
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import LEADER, normalize_agent_name

REPORT_WITHIN = timedelta(days=2)  # older news is never told, so the state file can forget it

ToldState = dict[str, dict[str, Any]]  # by build_told_key: time, recipients, and waiting, those of them that weren't reached yet


def find_user_edits(
    doc: dict[str, Any],
    doc_id: str,
    doc_title: str,
    human_user_ids: frozenset[str],
    agent_user_ids: frozenset[str],
    pending_suggestion_ids: set[str],
    now: datetime,
) -> dict[str, Any] | None:
    """The user's decisions and unanswered posts of the last REPORT_WITHIN in one doc, or None if there are none. doc is what nn-gdocs read --include-closed printed."""
    decisions, still_open = [], 0
    for thread in doc.get("suggestion_threads") or []:
        if get_user(thread.get("headPost") or {}) not in agent_user_ids:
            continue
        # The thread of a suggestion that is no longer in the doc can still say OPEN.
        still_open += thread.get("status") == "OPEN" and thread["suggestionId"] in pending_suggestion_ids
        actions = [reply for reply in thread.get("replies") or [] if reply.get("suggestionAction") in ("ACCEPT", "REJECT")]
        if thread.get("status") not in ("ACCEPTED", "REJECTED") or not actions:
            continue
        last = max(actions, key=lambda reply: datetime.fromisoformat(reply["createTime"]))
        if get_user(last) not in human_user_ids:
            continue
        posts = find_unanswered_posts(thread, human_user_ids)
        # Words that the user adds after the decision make it news again, since a decided thread is no longer among threads_awaiting_agent.
        time = max((post["createTime"] for post in (last, *posts)), key=datetime.fromisoformat)
        if now - datetime.fromisoformat(time) < REPORT_WITHIN:
            decisions.append(
                {
                    "id": thread["suggestionId"],
                    "decision": "accepted" if last["suggestionAction"] == "ACCEPT" else "rejected",
                    "summary": html.unescape(thread.get("summaryText") or ""),  # Google gives it as HTML
                    "messages": [post["content"] for post in posts],
                    "time": time,
                }
            )
    new_comments = []
    for awaiting in doc.get("threads_awaiting_agent") or []:
        key, id_key = ("comments", "commentId") if awaiting["kind"] == "comment" else ("suggestion_threads", "suggestionId")
        thread = next((found for found in doc.get(key) or [] if found.get(id_key) == awaiting["id"]), {})
        posts = find_unanswered_posts(thread, human_user_ids)
        if posts and now - datetime.fromisoformat(posts[-1]["createTime"]) < REPORT_WITHIN:
            words = [post["content"] for post in posts]
            fields = {key: awaiting[key] for key in ("kind", "id", "on")}
            new_comments.append({**fields, "last_message": words[-1], "messages": words, "time": posts[-1]["createTime"]})
    if not decisions and not new_comments:
        return None
    for items in (decisions, new_comments):
        items.sort(key=lambda item: (datetime.fromisoformat(item["time"]), item["id"]))
    return {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "owner": read_owner(doc),
        "decisions": decisions,
        "still_open": still_open,
        "new_comments": new_comments,
        "notified_agents": doc["notified_agents"],
    }


def find_unanswered_posts(thread: dict[str, Any], human_user_ids: frozenset[str]) -> list[dict[str, Any]]:
    """The user's posts with words at the end of the thread, after anyone else's last one. The user may write twice before anyone is told, or write and
    then accept, reject or reopen, which are posts without words."""
    posts = [post for post in (thread.get("headPost") or {}, *(thread.get("replies") or [])) if post.get("deleted") is not True]
    last_ones = takewhile(lambda post: get_user(post) in human_user_ids, reversed(posts))
    return [post for post in reversed(list(last_ones)) if (post.get("content") or "").strip()]


def get_user(post: dict[str, Any]) -> str:
    return (post.get("author") or {}).get("user") or ""


def find_recipients(doc: dict[str, Any], agents: dict[str, Any]) -> list[str]:
    """Who is told about this doc, the Owner's recipient first. agents has a key for each live agent."""
    listed = [normalize_agent_name(name) for name in doc["notified_agents"]]
    found = [find_recipient(doc["owner"], agents), *(LEADER_CONTACT if name == LEADER else name for name in listed if name == LEADER or name in agents)]
    return list(dict.fromkeys(found))


def quote_users_words(item: dict[str, Any]) -> str:
    """With their line breaks and spaces, which the user's request may be about."""
    return f"\n  The user's words:\n{indent(chr(10).join(item['messages']), '    ')}" if item["messages"] else ""


def build_user_edits_message(doc: dict[str, Any], recipient: str, others: list[str], *, is_for_owner: bool) -> str:
    """doc holds only what this recipient hasn't been told; it goes to others too, whether or not they are reached."""
    place = f"[{doc['doc_title']}](https://docs.google.com/document/d/{doc['doc_id']}/edit) (Owner: {doc['owner'] or 'none'})"
    parts = []
    if doc["decisions"]:
        parts.append(f"The user has decided on suggestions that agents made in {place}. Please go on with whatever waited for them.")
        for word in ("accepted", "rejected"):
            lines = [
                f"- {decision['id']}: {' '.join(decision['summary'].split()) or '(no summary)'}{quote_users_words(decision)}"
                for decision in doc["decisions"]
                if decision["decision"] == word
            ]
            if lines:
                parts.append("\n".join([f"{word.capitalize()}:", *lines]))
        parts.append(f"Agents' suggestions still open in this doc: {doc['still_open']}.")
    if doc["new_comments"]:
        lines = [
            f"- {comment['kind']} {comment['id']}, written {comment['time']}\n  On: {comment['on'] or '(no text)'}{quote_users_words(comment)}"
            for comment in doc["new_comments"]
        ]
        parts.append("\n".join([f"The user {'also wrote there' if doc['decisions'] else f'wrote in {place}'}:", *lines]))
    if doc["new_comments"] or any(decision["messages"] for decision in doc["decisions"]):
        parts.append(
            "The agent whose question or suggestion the user's words are about does what they ask and answers in the thread; for any other thread, the doc's "
            "Owner does. If the answer is new wording, suggest it at its place right away, without asking first, and reply in one line: Suggested, and the "
            "ID of each suggestion that you made for it. What the page's #edit or #suggest tag lets you change directly, such as PAC, you may change directly: then the reply is Done. A reply that asks the user anything is a Question, even if it has a suggestion too. Start the answer with Done, Suggested, Question, Deferred or Answered, and leave the thread open."
        )
    listed = [normalize_agent_name(name) for name in doc["notified_agents"]]
    named = "you" if recipient in listed else LEADER
    why = "you own the doc, or because it has no live owner" if is_for_owner else f"the agents to tell about this doc include {named}"
    sent_too = f"It also goes to {', '.join(others)}." if others else "It goes to nobody else."
    parts.append(f"You get this once, because {why}. {sent_too}")
    if is_for_owner:  # an agent that did so without nn-gdocs, or before nn-gdocs noted names, isn't known
        parts.append(
            "If another agent, not named here, made one of these suggestions, asked the user something there or waits for an answer, please tell that agent."
        )
    if recipient == LEADER_CONTACT and LEADER in (normalize_agent_name(doc["owner"]), *listed):
        parts.append(f"It is also meant for {LEADER}, which a program can't message: please pass it on.")
    return "\n\n".join(parts)


def tell_user_edits(
    docs: list[dict[str, Any]],
    agents_config: Path,
    state_path: Path,
    now: datetime,
    run: Callable[..., subprocess.CompletedProcess],
    reported: list[dict[str, Any]],
    *,
    dry_run: bool,
) -> list[str]:
    """Return what went wrong. reported gets what each recipient was told about each doc, or in a dry run would be, with its name in to, as soon as it is done."""
    agents = read_nn_agents_config(agents_config)["agents"]
    state = read_told(state_path)  # a damaged file stops the run, even if there is nothing to tell
    if dry_run:
        for doc in docs:
            recipients = find_recipients(doc, agents)
            note_new_items(state, doc, recipients)
            reported += [{**new, "to": name} for name in find_waiting(state, doc) if (new := keep_waiting_items(state, doc, name))]
        return []
    errors: list[str] = []
    for doc in docs:
        with hold_state_lock(state_path):
            state = read_told(state_path)
            recipients = find_recipients(doc, agents)
            if note_new_items(state, doc, recipients):
                write_told(state_path, state, now)
            for recipient in find_waiting(state, doc):
                new = keep_waiting_items(state, doc, recipient)
                entries = [state[key] for key, _ in iterate_items(new)]
                others = list(dict.fromkeys(name for entry in entries for name in entry["recipients"] if name != recipient))
                message = build_user_edits_message(new, recipient, others, is_for_owner=recipient == recipients[0])
                outcome = run_send_named_agent_message(SENDER, recipient, message, run)
                if not outcome.reached:
                    errors.append(
                        f"{recipient} may not have been told what the user did in {doc['doc_title']}: {outcome.problem}. "
                        "The next run tries again, but not with what is more than 2 days old by then."
                    )
                    continue
                reported.append({**new, "to": recipient})
                for entry in entries:
                    entry["waiting"].remove(recipient)
                write_told(state_path, state, now)
    return errors


def build_told_key(kind: str, item_id: str) -> str:
    """A decision's key is its suggestion's ID, as in the older form of the state file."""
    return item_id if kind == "decisions" else f"new_comment:{item_id}"


def iterate_items(doc: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for kind in ("decisions", "new_comments"):
        for item in doc[kind]:
            yield build_told_key(kind, item["id"]), item


def note_new_items(state: ToldState, doc: dict[str, Any], recipients: list[str]) -> bool:
    """Put the doc's items that the state doesn't know yet into it, with everyone waiting. A suggestion decided again counts as new, and so does a later
    post, but not an older one: a slow run may still hold it after another run has told the newer one."""
    new = {
        key: {"time": item["time"], "recipients": recipients, "waiting": list(recipients)}
        for key, item in iterate_items(doc)
        if key not in state or datetime.fromisoformat(item["time"]) > datetime.fromisoformat(state[key]["time"])
    }
    state |= new
    return bool(new)


def is_waiting(state: ToldState, key: str, item: dict[str, Any], recipient: str) -> bool:
    entry = state[key]
    return recipient in entry["waiting"] and datetime.fromisoformat(entry["time"]) == datetime.fromisoformat(item["time"])


def find_waiting(state: ToldState, doc: dict[str, Any]) -> list[str]:
    names = dict.fromkeys(name for key, _ in iterate_items(doc) for name in state[key]["waiting"])
    return [name for name in names if keep_waiting_items(state, doc, name)]


def keep_waiting_items(state: ToldState, doc: dict[str, Any], recipient: str) -> dict[str, Any] | None:
    """The doc with only what this recipient still has to be told, or None."""
    kept = {
        kind: [item for item in doc[kind] if is_waiting(state, build_told_key(kind, item["id"]), item, recipient)] for kind in ("decisions", "new_comments")
    }
    return {**doc, **kept} if any(kept.values()) else None


def is_everything_told(doc: dict[str, Any], state: ToldState) -> bool:
    return all(
        key in state and not state[key]["waiting"] and datetime.fromisoformat(state[key]["time"]) >= datetime.fromisoformat(item["time"])
        for key, item in iterate_items(doc)
    )


@contextmanager
def hold_state_lock(state_path: Path) -> Iterator[None]:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    with state_path.with_name(f"{state_path.name}.lock").open("a") as lock:  # closing the file releases the lock
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_told(state_path: Path) -> ToldState:
    """The older form of the file has only the time of each decision, and everyone was told of those."""
    saved = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    return {key: {"time": entry, "recipients": [], "waiting": []} if isinstance(entry, str) else entry for key, entry in saved.items()}


def write_told(state_path: Path, state: ToldState, now: datetime) -> None:
    kept = {key: entry for key, entry in state.items() if now - datetime.fromisoformat(entry["time"]) < REPORT_WITHIN}
    write_file_atomically(state_path, json.dumps(kept, indent=1) + "\n", 0o600)


if __name__ == "__main__":
    sys.stderr.write("user_edits: Run the package instead: uv run python -m nn.pinfo.docs_system.comment_thread_sweep --apply --tell_decisions\n")
    sys.exit(2)
