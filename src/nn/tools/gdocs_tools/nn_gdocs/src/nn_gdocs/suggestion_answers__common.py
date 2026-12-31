"""Which suggestion answers which comment, and what became of it: the state of a comment thread that suggestions answer.

An agent whose suggestion answers a person's comment doesn't say so in the thread. nn-gdocs notes it in Drive's file properties instead, one property for
each pair (suggestion_answers_note.py writes them). read, delete-dead-threads and comment_thread_sweep_resolve all go by the state that this module works out.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal, NamedTuple

from nn_gdocs.find_new_suggestions__common import all_suggestion_ids

NOTE_PREFIX = "nn_answer_"  # then the suggestion's ID, a / and the comment's ID; the value is the time of the person's last act in the thread
ANSWER_NOTES = "answer_notes"  # in the result of read_doc, only until add_threads_awaiting_agent has put answered_by into its threads

IsAgent = Callable[[dict[str, Any]], bool]
AnswerNotes = dict[str, dict[str, str]]  # the noted time, by the comment's ID and then the suggestion's
SuggestionStatus = Literal["pending", "accepted", "rejected", "gone"]
AnswerState = Literal["void", "pending", "accepted"]

_GOOGLE_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")


class PersonsAct(NamedTuple):
    """The last thing that a person did in a thread: wrote or edited a post, or reopened it."""

    time: str  # as Google gives it
    message: str


def parse_answer_notes(file: dict[str, Any]) -> AnswerNotes:
    """The notes in a Drive file's ``properties``. One whose value isn't a time counts as missing."""
    notes: AnswerNotes = {}
    for name, time in sorted((file.get("properties") or {}).items()):
        suggestion_id, slash, comment_id = name.removeprefix(NOTE_PREFIX).partition("/")
        if name.startswith(NOTE_PREFIX) and slash and _GOOGLE_TIME_RE.fullmatch(time):
            notes.setdefault(comment_id, {})[suggestion_id] = time
    return notes


def suggestion_statuses(raw: dict[str, Any]) -> dict[str, SuggestionStatus]:
    """What became of each suggestion in ``raw``, which must be read with comments. One that isn't in the result is gone."""
    standing = all_suggestion_ids(raw.get("tabs"))
    statuses: dict[str, SuggestionStatus] = {}
    for thread in raw.get("suggestions") or []:
        suggestion_id = str(thread.get("suggestionId"))
        match thread.get("status"):
            case "ACCEPTED":
                statuses[suggestion_id] = "accepted"
            case "REJECTED":
                statuses[suggestion_id] = "rejected"
            case "OPEN" if suggestion_id in standing:
                statuses[suggestion_id] = "pending"
            case _:  # its author withdrew it
                statuses[suggestion_id] = "gone"
    return statuses


def post_time(thread: dict[str, Any], post: dict[str, Any]) -> str:
    """When this post of the thread got the words that it has now, as Google gives it: the time of its last edit, or else of its creation."""
    edited, created = post.get("updateTime"), post["createTime"]
    # Google also moves the first post's updateTime to the time of each new reply, so there only a later one shows an edit.
    others = thread.get("replies") or [] if post is thread.get("headPost") else []
    newest = max(datetime.fromisoformat(other["createTime"]) for other in (post, *others))
    return edited if edited and datetime.fromisoformat(edited) > newest else created


def last_act_of_a_person(thread: dict[str, Any], is_agent: IsAgent) -> PersonsAct | None:
    """The last act in the thread by an account that isn't an agent's, or None if there is none. A deleted post, which may have no author, is none."""
    posts = [thread.get("headPost") or {}, *(thread.get("replies") or [])]
    acts = [
        PersonsAct(post_time(thread, post), str(post.get("content") or "").strip())
        for post in posts
        if post.get("deleted") is not True and not is_agent(post.get("author") or {})
    ]
    return max(acts, key=lambda act: datetime.fromisoformat(act.time), default=None)


def is_older(noted_time: str, act: PersonsAct | None) -> bool:
    """Whether a person did something in the thread after the time in a note, so that the suggestion doesn't answer it any more."""
    return act is not None and datetime.fromisoformat(noted_time) < datetime.fromisoformat(act.time)


def answer_state(thread: dict[str, Any], noted: dict[str, str], statuses: dict[str, SuggestionStatus], is_agent: IsAgent) -> AnswerState:
    """The state of a comment thread that has these notes, a time for each suggestion."""
    found = {statuses.get(suggestion_id, "gone") for suggestion_id in noted}
    act = last_act_of_a_person(thread, is_agent)
    if found & {"rejected", "gone"} or any(is_older(time, act) for time in noted.values()):
        return "void"
    return "pending" if "pending" in found else "accepted"


def with_answered_by(threads: list[dict[str, Any]], notes: AnswerNotes, statuses: dict[str, SuggestionStatus], is_agent: IsAgent) -> list[dict[str, Any]]:
    """The comment threads, each open one that has notes with answered_by."""

    def with_state(thread: dict[str, Any]) -> dict[str, Any]:
        noted = notes.get(str(thread.get("commentId")))
        if not noted or thread.get("status") != "OPEN":
            return thread
        return {**thread, "answered_by": {"suggestion_ids": sorted(noted), "state": answer_state(thread, noted, statuses, is_agent)}}

    return [with_state(thread) for thread in threads]


def last_acceptance(raw: dict[str, Any], suggestion_ids: list[str]) -> datetime | None:
    """When the last of these suggestions was accepted, or None if that isn't known for each of them."""
    threads = {thread.get("suggestionId"): thread for thread in raw.get("suggestions") or []}
    times = []
    for suggestion_id in suggestion_ids:
        replies = (threads.get(suggestion_id) or {}).get("replies") or []
        accepted = [datetime.fromisoformat(reply["createTime"]) for reply in replies if reply.get("suggestionAction") == "ACCEPT"]
        if not accepted:
            return None
        times.append(max(accepted))
    return max(times, default=None)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs read --help\n")
    sys.exit(2)
