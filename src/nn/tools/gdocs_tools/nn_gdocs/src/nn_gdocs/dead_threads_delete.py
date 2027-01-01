"""Delete dead threads for good: closed comment threads, comments whose text is gone, and records of decided suggestions.

Google keeps no copy, so each thread is read again just before its deletion. It goes only if it is dead, the calling
account started it, and an agent has the last word in it (in an open thread, a Done), later edits included. Google itself also lets only a thread's author delete it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import functools
import re
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, Protocol

from nn_gdocs.comment_text_gone import comments_with_text_gone
from nn_gdocs.google_docs_client import GoogleDocsClient, agent_account_matcher
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError, RevisionConflictError, WriteUnconfirmedError
from nn_gdocs.print_cli_result__common import DOC_HELP, CommandList, _print_json, _print_reasons
from nn_gdocs.suggestion_answers__common import AnswerNotes

_CLOSED = {"comment": ("RESOLVED",), "suggestion": ("ACCEPTED", "REJECTED")}


class DeadThreadsClient(Protocol):
    def get_raw_doc(self, doc_id_or_url: str, *, include_comments: bool = True) -> dict[str, Any]: ...

    def batch_update(self, doc_id_or_url: str, payload: dict[str, Any]) -> Any: ...

    def get_answer_notes(self, doc_id: str) -> AnswerNotes: ...


def _refusal(thread: dict[str, Any], kind: str, is_agent: Callable[[dict[str, Any]], bool], not_newer_than: datetime | None) -> str | None:
    """Why this thread may not be deleted, or None."""
    status = thread.get("status")
    if status not in _CLOSED[kind] and not (kind == "comment" and status == "OPEN" and thread.get("text_gone") is True):
        but = ", and the text it is on is still in the doc" if kind == "comment" and status == "OPEN" else ""
        return f"it isn't dead: its status is {status or 'not given'}{but}"
    head = thread.get("headPost") or {}
    if (head.get("author") or {}).get("me") is not True:
        return f"{_name(head)} started it, not the calling account"
    posts = [head, *(thread.get("replies") or [])]
    try:
        written = {id(post): datetime.fromisoformat(post["createTime"]) for post in posts}
        # Google also moves the first post's updateTime to the time of each new reply.
        edited = {id(post): datetime.fromisoformat(post["updateTime"]) for post in posts if post.get("updateTime")}
        posts[1:] = sorted(posts[1:], key=lambda post: written[id(post)])
        if not_newer_than and max(*written.values(), *edited.values(), not_newer_than) > not_newer_than:
            return f"something in it was written or edited after {not_newer_than.isoformat()}"
    except (KeyError, TypeError, ValueError):
        return "a post in it has no readable time"
    # An accept, a reject or a bare resolve is a post without text, so it doesn't count as a last word.
    worded = [post for post in posts if _text(post)]
    if worded and not is_agent(worded[-1].get("author") or {}):
        return f"the last message in it is from {_name(worded[-1])}, not from an agent account"
    for post in worded:
        if not is_agent(post.get("author") or {}) and edited.get(id(post), written[id(post)]) > written[id(worded[-1])]:
            return f"{_name(post)} edited a message in it after the last message from an agent"
    if status == "OPEN":
        # Its last post must say that the comment was handled: a bare reopen after that, or a question in it, still waits for an answer.
        last = _text(posts[-1])
        if not re.match(r"Done\b", last) or "?" in last:
            return "it is open, and its last post isn't an agent's Done without a question"
    return None


def _answer_refusal(raw: dict[str, Any], suggestion_id: str, notes: AnswerNotes | None) -> str | None:
    """Why this accepted suggestion may not be deleted: without it, nobody could see any more that an open comment is answered."""
    if notes is None:
        return "Drive didn't say whether it answers a comment that is still open; run the command again for it"
    still_open = {thread.get("commentId") for thread in raw.get("comments") or [] if thread.get("status") == "OPEN"}
    answered = next((comment_id for comment_id, noted in notes.items() if suggestion_id in noted and comment_id in still_open), None)
    return answered and f"it is noted as the answer to comment {answered}, which is still open"


def _text(post: dict[str, Any]) -> str:
    return str(post.get("content") or "").strip()


def _threads_by_id(raw: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    comments = {("comment", str(t.get("commentId"))): t for t in comments_with_text_gone(raw)}
    return comments | {("suggestion", str(t.get("suggestionId"))): t for t in raw.get("suggestions") or []}


def _name(post: dict[str, Any]) -> str:
    return (post.get("author") or {}).get("displayName") or "an account that Google doesn't name"


def delete_dead_threads(
    client: DeadThreadsClient,
    doc: str,
    *,
    is_agent: Callable[[dict[str, Any]], bool],
    comment_ids: Sequence[str] = (),
    suggestion_ids: Sequence[str] = (),
    not_newer_than: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Delete these threads of one doc, one at a time, and say what happened to each; stop at the first call Google fails.

    ``not_newer_than`` refuses a thread in which anything was written or edited later, such as after the caller saved its copy.
    """
    wanted = [("comment", i) for i in dict.fromkeys(comment_ids)] + [("suggestion", i) for i in dict.fromkeys(suggestion_ids)]
    raw = client.get_raw_doc(doc, include_comments=True) if dry_run else {}
    threads: list[dict[str, Any]] = []
    stopped = False

    @functools.cache
    def answer_notes() -> AnswerNotes | None:
        try:
            return client.get_answer_notes(raw["documentId"])
        except Exception:  # noqa: BLE001 - whatever Drive's failure is, each accepted suggestion is then refused, and the reason says so
            return None

    for kind, thread_id in wanted:
        result: dict[str, Any] = {"id": thread_id, "kind": kind}
        threads.append(result)
        if stopped:
            result.update(status="not_tried", reason="an earlier call to Google failed; run the command again for this thread")
            continue
        try:
            if not dry_run:
                raw = client.get_raw_doc(doc, include_comments=True)
            thread = _threads_by_id(raw).get((kind, thread_id))
            if thread is None:
                result.update(status="not_found", reason=f"the doc has no {kind} thread with this ID; it may have been deleted before")
            elif (
                (refusal := _refusal(thread, kind, is_agent, not_newer_than))
                or thread.get("status") == "ACCEPTED"
                and (refusal := _answer_refusal(raw, thread_id, answer_notes()))
            ):
                result.update(status="refused", reason=refusal)
            elif dry_run:
                result["status"] = "would_delete"
            else:
                # A reply changes the doc's version too, so a delete pinned to this read can't take a reply that came after it.
                request = {f"delete{kind.capitalize()}": {f"{kind}Id": thread_id}}
                client.batch_update(doc, {"requests": [request], "writeControl": {"requiredRevisionId": raw["revisionId"]}})
                result["status"] = "deleted"
        except RevisionConflictError:
            result.update(status="refused", reason="the doc changed after this thread was checked; run the command again for it")
        except WriteUnconfirmedError as exc:
            stopped = True
            result.update(status="unknown", reason=f"{exc.what}. Run the command again for this thread: not_found then means that it is gone.")
        except Exception as exc:
            if isinstance(exc, ApiNotFoundError) and not raw:
                raise  # the doc itself isn't there
            stopped = True
            result.update(status="failed", reason=f"it was not deleted: {' '.join(str(exc).split()) or type(exc).__name__}")

    statuses = {t["status"] for t in threads}
    done = "would_delete" if dry_run else "deleted"
    if statuses == {done}:
        state = done
    elif statuses & {"unknown", "failed", "not_tried"}:
        state = "error"
    else:
        state = "partly_applied" if done in statuses else "refused"
    changed = done in statuses or (None if "unknown" in statuses else False)
    reasons = [f"{t['kind']} {t['id']}: {t['status']}: {t['reason']}" for t in threads if "reason" in t]
    return {"output_state": state, "changed": changed, "dry_run": dry_run, "threads": threads, "reasons": reasons}


def _time_with_zone(value: str) -> dt.datetime:
    try:
        time = dt.datetime.fromisoformat(value)
    except ValueError:
        time = None
    if time is None or time.tzinfo is None:
        raise argparse.ArgumentTypeError(f"{value!r} isn't an ISO 8601 time with a time zone, such as 2026-12-24T15:36:00Z")
    return time


def add_dead_threads_command(sub: CommandList) -> None:
    ddt = sub.add_parser(
        "delete-dead-threads",
        help="Delete dead threads that your account started, for good.",
        description=(
            "Delete dead threads from one doc: closed comment threads, and open ones whose text_gone is true (see read) and whose last post is an "
            "agent's Done, each with every reply in it, and the records of accepted or rejected suggestions. "
            "The doc's text stays as it is. Google keeps no copy, so save one first. Reads each thread again just before its deletion and "
            "refuses one that isn't dead, that another account started, or whose last message isn't from an agent account or was followed by someone else's edit. "
            "Exit 0 if all were deleted (or would be, with --dry-run), 1 if any was refused or not found, 2 on error."
        ),
    )
    ddt.add_argument("doc", help=DOC_HELP)
    ddt.add_argument("--comment-id", action="append", default=[], dest="comment_ids", metavar="ID", help="A comment thread; repeat for several.")
    ddt.add_argument("--suggestion-id", action="append", default=[], dest="suggestion_ids", metavar="ID", help="A suggestion; repeat for several.")
    ddt.add_argument(
        "--not-newer-than",
        type=_time_with_zone,
        metavar="TIME",
        help="Refuse a thread in which anything was written or edited after TIME (ISO 8601 with a time zone), such as the newest time in your saved copy.",
    )
    ddt.add_argument("--dry-run", action="store_true", help="List what would be deleted or refused, and delete nothing.")
    ddt.set_defaults(run=_run_delete_dead_threads)


def _run_delete_dead_threads(client: GoogleDocsClient, args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if not (args.comment_ids or args.suggestion_ids):
        parser.error("Name the threads to delete with --comment-id or --suggestion-id.")
    report = delete_dead_threads(
        client,
        args.doc,
        is_agent=agent_account_matcher().matches,
        comment_ids=args.comment_ids,
        suggestion_ids=args.suggestion_ids,
        not_newer_than=args.not_newer_than,
        dry_run=args.dry_run,
    )
    _print_json(report)
    if report["reasons"]:
        _print_reasons(report)
    return {"deleted": 0, "would_delete": 0, "error": 2}.get(report["output_state"], 1)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs delete-dead-threads --help\n")
    sys.exit(2)
