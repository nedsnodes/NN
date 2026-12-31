"""Build the Docs API requests for comments, replies and closing suggestions, and say why a reply is refused."""

from __future__ import annotations

import re
import sys
from typing import Any, Literal

from nn_gdocs.doc_body_elements__common import TextRange


def build_insert_comment_requests(
    anchor: TextRange,
    content: str,
    *,
    required_revision_id: str | None = None,
) -> dict[str, Any]:
    """Build a native Google Docs API v1 InsertCommentRequest payload."""
    if not content:
        raise ValueError("Comment text must not be empty.")
    req: dict[str, Any] = {
        "content": content,
        "range": anchor.to_api_range(),
    }
    payload: dict[str, Any] = {"requests": [{"insertComment": req}]}
    if required_revision_id:
        payload["writeControl"] = {"requiredRevisionId": required_revision_id}
    return payload


def build_reply_comment_requests(
    comment_id: str | None = None,
    content: str = "",
    *,
    suggestion_id: str | None = None,
    action: Literal["RESOLVE", "REOPEN"] | None = None,
) -> dict[str, Any]:
    """Build a native Google Docs API v1 AddCommentReplyRequest payload."""
    if bool(comment_id) == bool(suggestion_id):
        raise ValueError("Provide exactly one of comment_id or suggestion_id.")
    if suggestion_id and action:
        raise ValueError("Google Docs API does not allow resolve/reopen on suggestion-thread replies.")

    if not content.strip():
        raise ValueError("The reply is empty; give its text.")
    post: dict[str, Any] = {"content": content}
    if action:
        post["commentAction"] = action

    reply_req: dict[str, Any] = {"post": post}
    if comment_id:
        reply_req["commentId"] = comment_id
    else:
        reply_req["suggestionId"] = suggestion_id
    return {"requests": [{"addCommentReply": reply_req}]}


def build_reject_suggestion_requests(suggestion_id: str) -> dict[str, Any]:
    """Build a native Google Docs API v1 RejectSuggestionRequest payload."""
    sid = suggestion_id.strip()
    if not sid:
        raise ValueError("suggestion_id must not be empty.")
    return {"requests": [{"rejectSuggestion": {"suggestionId": sid}}]}


def build_delete_suggestion_requests(suggestion_id: str) -> dict[str, Any]:
    """Build a native Google Docs API v1 DeleteSuggestionRequest payload (author-only)."""
    sid = suggestion_id.strip()
    if not sid:
        raise ValueError("suggestion_id must not be empty.")
    return {"requests": [{"deleteSuggestion": {"suggestionId": sid}}]}


_SUGGESTION_ID_RE = re.compile(r"\bsuggest\.\w")
_TRACKED_WORK_RE = re.compile(r"https?://|\[\[[^\[\]\n]+\]\]|#\d|\bagent_tasks__list\b")


def reply_refusal_reason(text: str) -> str | None:
    """Return why a reply in a person's thread is refused, or None: it is about a suggestion, or it is a Deferred without a link."""
    if re.match(r"\s*Suggested\b", text) or _SUGGESTION_ID_RE.search(text):
        return (
            "The reply starts with Suggested or holds a suggestion's ID, so it wasn't posted: the user sees the suggestion in the text. "
            "If a suggestion of yours answers this thread, send no reply. If the thread is a comment's, and the change that made it had no answers_comment, note it once with "
            "doc_change_list_apply, whose --help or description explains the fields: "
            '{"op": "note_answer", "comment_id": ID, "last_message_time": TIME, "suggestion_ids": [ID, ...]}. If the reply says something else too, '
            "send only that, without the suggestion's ID, starting with Question, Deferred or Answered, or with Done, but only if no suggestion of yours "
            "for this thread still waits for the user: after a Done, a program can close a comment's thread by itself."
        )
    if re.match(r"\s*Deferred\b", text) and not _TRACKED_WORK_RE.search(text):
        return (
            "The reply starts with Deferred but doesn't say where the work is tracked, so it can be forgotten. Add a link to its row in "
            "agent_tasks__list or to its GitHub issue (create it first if there is none), and send the reply again."
        )
    return None


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
