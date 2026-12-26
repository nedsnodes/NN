"""Resolve one of the user's comment threads for comment_thread_sweep, the only tool the user lets do that (2026-12-08).

nn-gdocs refuses to resolve a thread the user started. The sweep (nn.PIA.prose_info.comment_thread_sweep) is the one exception,
so this is a module only it runs, not an option of the reply command or an MCP tool, which any agent could pass.
Agents: never run this yourself; reply on the thread and leave it open.

The sweep decides which threads are ready. This module reads the thread again and refuses unless it is open, its last reply
is still the one the sweep judged, an agent wrote that reply, and it starts with Done or Suggested. The reply must also be
at least 48 hours old, unless the text the comment is attached to is gone from the doc and the reply has no question mark
(the user, 2026-12-24).

    python -m nn_gdocs.comment_thread_sweep_resolve DOC --account claude --comment_id ID --last_reply_post_id ID --text AUDIT_REPLY

Prints one JSON object. Exit 0 if resolved, 1 if refused, 2 on error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from nn_gdocs.comment_text_gone import comments_with_text_gone
from nn_gdocs.google_docs_client import GoogleDocsClient, agent_account_matcher, build_reply_comment_requests

MIN_AGE = timedelta(hours=48)
_TOOL_NAME = "comment_thread_sweep_resolve"
AUDIT_REPLY_PREFIX = "Auto-resolved by comment-thread-sweep"
_READY_REPLY_RE = re.compile(r"(?:Done|Suggested)\b")


def sweep_resolve_refusal(
    raw: dict[str, Any], comment_id: str, last_reply_post_id: str, *, is_agent: Callable[[dict[str, Any]], bool], now: datetime
) -> str | None:
    """Return why the sweep may not resolve this thread, or None if it may. ``raw`` must be read with comments."""
    thread = next((t for t in comments_with_text_gone(raw) if t.get("commentId") == comment_id), None)
    if thread is None:
        return "the thread isn't in the doc"
    if thread.get("status") != "OPEN":
        return "the thread isn't open"
    try:
        replies = sorted(thread.get("replies") or [], key=lambda r: (datetime.fromisoformat(r["createTime"]), str(r.get("postId"))))
        written = datetime.fromisoformat(replies[-1]["createTime"]) if replies else None
        old_enough = written is not None and now - written >= MIN_AGE
    except (KeyError, TypeError, ValueError):
        return "a reply has no readable time"
    if not replies or replies[-1].get("postId") != last_reply_post_id:
        return "the last reply isn't the one the sweep judged"
    last = replies[-1]
    if last.get("deleted") is True or last.get("commentAction", "NO_COMMENT_ACTION_CHANGE") != "NO_COMMENT_ACTION_CHANGE":
        return "the last reply is deleted, or resolved or reopened the thread"
    if not is_agent(last.get("author") or {}):
        return "the last reply isn't by an agent account"
    if not _READY_REPLY_RE.match(str(last.get("content") or "").strip()):
        return "the last reply doesn't start with Done or Suggested"
    if not old_enough and not thread["text_gone"]:
        return "the last reply is less than 48 hours old, and the commented text isn't gone from the doc"
    if not old_enough and "?" in str(last.get("content") or ""):
        return "the last reply is less than 48 hours old and has a question mark"
    return None


def run_comment_thread_sweep_resolve(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn_gdocs.comment_thread_sweep_resolve",
        description="Only comment_thread_sweep runs this: resolve one ready thread. Exit 0 if resolved, 1 if refused, 2 on error.",
    )
    parser.add_argument("doc", help="Document ID or URL.")
    parser.add_argument("--account", help="The nn-gdocs account to post as.")
    parser.add_argument("--comment_id", required=True, help="The thread to resolve.")
    parser.add_argument("--last_reply_post_id", required=True, help="The postId of the last reply, as the sweep judged it.")
    parser.add_argument("--text", required=True, help=f"The audit reply; it must start with '{AUDIT_REPLY_PREFIX}'.")
    args = parser.parse_args(argv)
    if not args.text.startswith(AUDIT_REPLY_PREFIX):
        parser.error(f"--text must start with '{AUDIT_REPLY_PREFIX}'")
    try:
        is_agent = agent_account_matcher().matches
        with GoogleDocsClient(account=args.account) as client:
            raw = client.get_raw_doc(args.doc, include_comments=True)
            refusal = sweep_resolve_refusal(raw, args.comment_id, args.last_reply_post_id, is_agent=is_agent, now=datetime.now(UTC))
            if refusal:
                reason = f"Refusing to resolve comment thread {args.comment_id}: {refusal}."
                print(f"{_TOOL_NAME}: {reason}", file=sys.stderr)
                print(json.dumps({"output_state": "refused", "changed": False, "reasons": [reason]}))
                return 1
            result = client.batch_update(args.doc, build_reply_comment_requests(comment_id=args.comment_id, content=args.text, action="RESOLVE"))
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = " ".join(str(exc).split()) or type(exc).__name__
        print(f"{_TOOL_NAME}: {reason}", file=sys.stderr)
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return 2
    print(json.dumps({"output_state": "ok", "changed": True, "document_id": result.document_id, "comment_id": args.comment_id}))
    return 0


if __name__ == "__main__":
    sys.exit(run_comment_thread_sweep_resolve())
