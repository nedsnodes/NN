"""Build the Docs API requests for comments, replies and closing suggestions, and say what a reply lacks."""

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


def what_reply_lacks(text: str) -> str | None:
    """Return why a reply to the user can't be posted as it is: a Suggested without a suggestion's ID, or a Deferred without a link."""
    if re.match(r"\s*Suggested\b", text) and not _SUGGESTION_ID_RE.search(text):
        return (
            "The reply starts with Suggested but names no suggestion, so nobody can tell when the user has accepted it and the thread is settled. "
            "Add the ID of each suggestion you made for this thread, such as suggest.abc123, and send the reply again. "
            "doc_change_list_apply gives them as suggestion_ids with each change it has made, and nn-gdocs read DOC --pending_suggestions mark lists them under suggestions. If you changed the text directly, start with Done instead."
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
