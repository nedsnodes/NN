"""Resolve one comment thread for comment_thread_sweep, the only tool the user lets resolve the user's threads (2026-12-08).

nn-gdocs refuses to resolve a thread the user started. The sweep (nn.pinfo.docs_system.comment_thread_sweep) is the one exception,
so this is a module only it runs, not an option of the reply command or an MCP tool, which any agent could pass.
Agents: never run this yourself; reply on the thread and leave it open.

The sweep decides which threads are ready. This module reads the thread again and refuses unless it is open, its last reply
is still the one the sweep judged, an agent wrote that reply, it starts with Done or Suggested, and it is at least 48 hours old.
If the text the comment is attached to is gone from the doc, it is enough that the last post is an agent's and asks nothing: it has no
question mark and doesn't start with Question (the user, 2026-12-26, asked for such comments to be cleaned up in near real time).

A comment can also be answered by suggestions, which nn-gdocs notes (suggestion_answers__common.py). While one of them is pending, the thread
stays open. When all are accepted, the last at least 48 hours ago, and the user has done nothing in the thread since they were noted, it is closed whatever its last
reply is, unless an agent asks something there or defers it. For this rule the user said "y" on 2026-12-30 to "May the cleanup program
close your comment two days after you've accepted the suggestion that answers it?"

    python -m nn_gdocs.comment_thread_sweep_resolve DOC --account claude --comment_id ID --last_reply_post_id ID --text AUDIT_REPLY

Prints one JSON object. Exit 0 if resolved, 1 if refused or if the doc changed after the thread was read, 2 on error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from nn_gdocs.build_thread_requests__common import build_reply_comment_requests
from nn_gdocs.comment_text_gone import comments_with_text_gone
from nn_gdocs.google_docs_client import GoogleDocsClient, agent_account_matcher
from nn_gdocs.nn_gdocs_errors import RevisionConflictError
from nn_gdocs.suggestion_answers__common import AnswerNotes, answer_state, last_acceptance, suggestion_statuses

MIN_AGE = timedelta(hours=48)
_TOOL_NAME = "comment_thread_sweep_resolve"
AUDIT_REPLY_PREFIX = "Auto-resolved by comment-thread-sweep"
_READY_REPLY_RE = re.compile(r"(?:Done|Suggested)\b")
_ASKS_RE = re.compile(r"Question\b|.*\?", re.DOTALL)
_WAITS_RE = re.compile(r"(?:Question|Deferred)\b|.*\?", re.DOTALL)


def sweep_resolve_refusal(
    raw: dict[str, Any],
    comment_id: str,
    last_reply_post_id: str | None,
    *,
    is_agent: Callable[[dict[str, Any]], bool],
    now: datetime,
    notes: AnswerNotes | None = None,
) -> str | None:
    """Return why the sweep may not resolve this thread, or None if it may. ``raw`` must be read with comments.

    ``last_reply_post_id`` is None if the thread had no replies when the sweep judged it. ``notes`` says which suggestions answer which comments.
    """
    thread = next((t for t in comments_with_text_gone(raw) if t.get("commentId") == comment_id), None)
    if thread is None:
        return "the thread isn't in the doc"
    if thread.get("status") != "OPEN":
        return "the thread isn't open"
    try:
        replies = sorted(thread.get("replies") or [], key=lambda r: (datetime.fromisoformat(r["createTime"]), str(r.get("postId"))))
    except (KeyError, TypeError, ValueError):
        return "a reply has no readable time"
    if (replies[-1].get("postId") if replies else None) != last_reply_post_id:
        return "the last reply isn't the one the sweep judged"
    last = replies[-1] if replies else thread.get("headPost") or {}
    if last.get("deleted") is True:
        return "the last reply is deleted"
    noted = (notes or {}).get(comment_id)
    if not noted:
        return _refusal_by_last_reply(thread, last, is_agent, now, has_replies=bool(replies))
    state = answer_state(thread, noted, suggestion_statuses(raw), is_agent)
    if state == "pending":
        return "a suggestion that answers the comment still waits for the user"
    accepted_at = last_acceptance(raw, list(noted)) if state == "accepted" else None
    by_answers = _refusal_by_answers(accepted_at, last, is_agent, now) if state == "accepted" else "a suggestion that answered the comment no longer does"
    if by_answers is None:
        return None
    by_last_reply = _refusal_by_last_reply(thread, last, is_agent, now, has_replies=bool(replies), accepted_at=accepted_at)
    return by_last_reply and f"{by_last_reply}, and {by_answers}"


def _refusal_by_answers(accepted_at: datetime | None, last: dict[str, Any], is_agent: Callable[[dict[str, Any]], bool], now: datetime) -> str | None:
    """Why a thread whose suggestions are all accepted may not be closed for that, or None. The user has written nothing there since they were noted."""
    if is_agent(last.get("author") or {}) and _WAITS_RE.match(str(last.get("content") or "").strip()):
        return "an agent's last reply asks something or is Deferred"
    if accepted_at is None:
        return "Google doesn't say when each suggestion that answers the comment was accepted"
    return None if now - accepted_at >= MIN_AGE else "the last suggestion that answers the comment was accepted less than 48 hours ago"


def _refusal_by_last_reply(
    thread: dict[str, Any],
    last: dict[str, Any],
    is_agent: Callable[[dict[str, Any]], bool],
    now: datetime,
    *,
    has_replies: bool,
    accepted_at: datetime | None = None,
) -> str | None:
    """Why the last reply, or the first post without one, doesn't let the sweep close the thread, or None if it does."""
    if last.get("commentAction", "NO_COMMENT_ACTION_CHANGE") != "NO_COMMENT_ACTION_CHANGE":
        return "the last reply resolved or reopened the thread"
    if not is_agent(last.get("author") or {}):
        return "the last reply isn't by an agent account"
    text = str(last.get("content") or "").strip()
    if thread["text_gone"] and not _ASKS_RE.match(text):
        return None
    if not _READY_REPLY_RE.match(text):
        return "the last reply doesn't start with Done or Suggested"
    written = datetime.fromisoformat(last["createTime"])
    if not has_replies or now - max(written, accepted_at or written) < MIN_AGE:  # an old Done doesn't close a thread right after an acceptance
        return "the last reply or acceptance is less than 48 hours old, and the commented text isn't gone from the doc or the reply asks something"
    return None


def run_comment_thread_sweep_resolve(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn_gdocs.comment_thread_sweep_resolve",
        description="Only comment_thread_sweep runs this: resolve one ready thread. Exit 0 if resolved, 1 if refused or if the doc changed meanwhile, 2 on error.",
    )
    parser.add_argument("doc", help="Document ID or URL.")
    parser.add_argument("--account", help="The nn-gdocs account to post as.")
    parser.add_argument("--comment_id", required=True, help="The thread to resolve.")
    parser.add_argument("--last_reply_post_id", help="The postId of the last reply, as the sweep judged it. Leave it out if there was none.")
    parser.add_argument("--text", required=True, help=f"The audit reply; it must start with '{AUDIT_REPLY_PREFIX}'.")
    args = parser.parse_args(argv)
    if not args.text.startswith(AUDIT_REPLY_PREFIX):
        parser.error(f"--text must start with '{AUDIT_REPLY_PREFIX}'")
    try:
        is_agent = agent_account_matcher().matches
        with GoogleDocsClient(account=args.account) as client:
            raw = client.get_raw_doc(args.doc, include_comments=True)
            notes = client.get_answer_notes(raw["documentId"])
            refusal = sweep_resolve_refusal(raw, args.comment_id, args.last_reply_post_id, is_agent=is_agent, now=datetime.now(UTC), notes=notes)
            if refusal:
                reason = f"Refusing to resolve comment thread {args.comment_id}: {refusal}."
                print(f"{_TOOL_NAME}: {reason}", file=sys.stderr)
                print(json.dumps({"output_state": "refused", "changed": False, "reasons": [reason]}))
                return 1
            payload = build_reply_comment_requests(comment_id=args.comment_id, content=args.text, action="RESOLVE")
            # A reply changes the doc's version too, so a resolve pinned to this read can't close a thread over a reply that came after it.
            result = client.batch_update(args.doc, {**payload, "writeControl": {"requiredRevisionId": raw["revisionId"]}})
    except RevisionConflictError:
        reason = f"Comment thread {args.comment_id} wasn't resolved: the doc changed after the thread was checked, so it must be checked again."
        print(f"{_TOOL_NAME}: {reason}", file=sys.stderr)
        print(json.dumps({"output_state": "conflict", "changed": False, "reasons": [reason]}))
        return 1
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = " ".join(str(exc).split()) or type(exc).__name__
        print(f"{_TOOL_NAME}: {reason}", file=sys.stderr)
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return 2
    print(json.dumps({"output_state": "ok", "changed": True, "document_id": result.document_id, "comment_id": args.comment_id}))
    return 0


if __name__ == "__main__":
    sys.exit(run_comment_thread_sweep_resolve())
