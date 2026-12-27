"""Tell each doc's owner which of the agents' suggestions in it the user has accepted or rejected.

An agent that waits for the user's decision on a suggestion can then go on without the user saying in chat that they decided. It posts nothing in the docs.
Finding the decisions takes no model. Each message does, as in unanswered_comments.

Each doc gets one message per run. The state file keeps which decisions were reported. doc_change_watcher and the daily timer may run this at the
same time, so a lock covers each message from reading the state file to writing it.
"""

from __future__ import annotations

import fcntl
import html
import json
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_github_app import write_file_atomically
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.PIA.prose_info.comment_thread_sweep.unanswered_comments import SENDER, find_recipient, read_owner
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep import LEADER

REPORT_WITHIN = timedelta(days=2)  # an older decision is never reported, so the state file can forget it


def find_decided_suggestions(
    doc: dict[str, Any],
    doc_id: str,
    doc_title: str,
    human_user_ids: frozenset[str],
    agent_user_ids: frozenset[str],
    pending_suggestion_ids: set[str],
    now: datetime,
) -> dict[str, Any] | None:
    """The user's decisions of the last REPORT_WITHIN on agents' suggestions in one doc, or None if there are none. doc is what nn-gdocs read --include-closed printed."""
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
        if get_user(last) in human_user_ids and now - datetime.fromisoformat(last["createTime"]) < REPORT_WITHIN:
            decisions.append(
                {
                    "id": thread["suggestionId"],
                    "decision": "accepted" if last["suggestionAction"] == "ACCEPT" else "rejected",
                    "summary": html.unescape(thread.get("summaryText") or ""),  # Google gives it as HTML
                    "time": last["createTime"],
                }
            )
    if not decisions:
        return None
    decisions.sort(key=lambda decision: (datetime.fromisoformat(decision["time"]), decision["id"]))
    return {"doc_id": doc_id, "doc_title": doc_title, "owner": read_owner(doc), "decisions": decisions, "still_open": still_open}


def get_user(post: dict[str, Any]) -> str:
    return (post.get("author") or {}).get("user") or ""


def build_decisions_message(doc: dict[str, Any]) -> str:
    intro = (
        f"The user has decided on suggestions that agents made in [{doc['doc_title']}](https://docs.google.com/document/d/{doc['doc_id']}/edit) "
        f"(Owner: {doc['owner'] or 'none'}). Please go on with whatever waited for them."
    )
    parts = [intro]
    for word in ("accepted", "rejected"):
        lines = [
            f"- {decision['id']}: {' '.join(decision['summary'].split()) or '(no summary)'}" for decision in doc["decisions"] if decision["decision"] == word
        ]
        if lines:
            parts.append("\n".join([f"{word.capitalize()}:", *lines]))
    parts.append(f"Agents' suggestions still open in this doc: {doc['still_open']}.")
    parts.append(
        "If another agent made a suggestion or waits for it, please tell that agent. "
        f"You get this once, because you own the doc, or because it has no live owner. If the owner is {LEADER}, please pass it on."
    )
    return "\n\n".join(parts)


def tell_owners_of_decisions(
    docs: list[dict[str, Any]],
    agents_config: Path,
    state_path: Path,
    now: datetime,
    run: Callable[..., subprocess.CompletedProcess],
    reported: list[dict[str, Any]],
    *,
    dry_run: bool,
) -> list[str]:
    """Return what went wrong. reported gets each doc whose decisions were reported, or in a dry run would be, with its recipient in to, as soon as it is done."""
    agents = json.loads(agents_config.read_text(encoding="utf-8"))["agents"]
    errors: list[str] = []
    told = read_told(state_path)  # a damaged file stops the run, even if there is nothing to tell
    if dry_run:
        reported += [{**new, "to": find_recipient(doc["owner"], agents)} for doc in docs if (new := keep_untold(doc, told))]
        return errors
    state_path.parent.mkdir(parents=True, exist_ok=True)
    for doc in docs:
        with state_path.with_name(f"{state_path.name}.lock").open("a") as lock:  # closing the file releases the lock
            fcntl.flock(lock, fcntl.LOCK_EX)
            told = read_told(state_path)
            new = keep_untold(doc, told)
            if new is None:
                continue
            recipient = find_recipient(doc["owner"], agents)
            outcome = run_send_named_agent_message(SENDER, recipient, build_decisions_message(new), run)
            if not outcome.reached:
                errors.append(
                    f"{recipient} may not have been told about the user's decisions in {doc['doc_title']}: {outcome.problem}. The next run tries again."
                )
                continue
            reported.append({**new, "to": recipient})
            told |= {decision["id"]: decision["time"] for decision in new["decisions"]}
            told = {key: time for key, time in told.items() if now - datetime.fromisoformat(time) < REPORT_WITHIN}
            write_file_atomically(state_path, json.dumps(told, indent=1) + "\n", 0o600)
    return errors


def read_told(state_path: Path) -> dict[str, str]:
    """For each suggestion, the time of the decision that was reported last."""
    return json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}


def keep_untold(doc: dict[str, Any], told: dict[str, str]) -> dict[str, Any] | None:
    """The doc with only the decisions that weren't reported yet, or None if all were. A suggestion decided again counts as new,
    but not an older decision: a slow run may still hold one after another run has reported the newer one."""
    new = [
        decision
        for decision in doc["decisions"]
        if decision["id"] not in told or datetime.fromisoformat(decision["time"]) > datetime.fromisoformat(told[decision["id"]])
    ]
    return {**doc, "decisions": new} if new else None


if __name__ == "__main__":
    sys.stderr.write("decided_suggestions: Run the package instead: uv run python -m nn.PIA.prose_info.comment_thread_sweep --apply --tell_decisions\n")
    sys.exit(2)
