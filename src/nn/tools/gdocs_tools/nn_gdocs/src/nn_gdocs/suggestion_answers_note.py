"""Note, for a doc_change_list, which suggestion answers which comment: check what the changes say of it, and write the notes to Drive.

A change of the text says it with answers_comment, and the op note_answer does it for suggestions that exist already. Both give last_message_time, the time
of the last message that the agent has read in the thread, so that a message which a person writes meanwhile never counts as answered.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple

from nn_gdocs.google_docs_client import GoogleDocsClient, agent_account_matcher
from nn_gdocs.nn_gdocs_errors import WriteUnconfirmedError
from nn_gdocs.suggestion_answers__common import (
    NOTE_PREFIX,
    IsAgent,
    PersonsAct,
    SuggestionStatus,
    is_older,
    last_act_of_a_person,
    suggestion_statuses,
)

NOTE_ANSWER = "note_answer"
MAX_NOTES = 20  # Drive allows a file 30 properties, and the owner, the review, the approval and the notified agents need some

_Pair = tuple[str, str]  # the comment's ID and the suggestion's


@dataclass(frozen=True)
class CheckedAnswers:
    """What one read of the doc says of the comments that the changes answer."""

    invalid: dict[int, str] = field(default_factory=dict)  # why, by the change's place in the list
    acts: dict[str, PersonsAct] = field(default_factory=dict)  # the person's last act in each open thread that a valid change answers
    open_comments: frozenset[str] = frozenset()
    statuses: dict[str, SuggestionStatus] = field(default_factory=dict)


class NotedAnswers(NamedTuple):
    """What became of the notes of a list. A note_answer that failed has its status and reason in its own result."""

    has_changed: bool | None = False  # None if Drive gave no clear answer; in a dry run, whether a real run would write a note
    warnings: tuple[str, ...] = ()


def answers_a_comment(change: dict[str, Any]) -> bool:
    return change.get("op") == NOTE_ANSWER or "answers_comment" in change


def _comment_id(change: dict[str, Any]) -> Any:
    return change.get("comment_id" if change.get("op") == NOTE_ANSWER else "answers_comment")


def check_answers(raw: dict[str, Any], changes: list[dict[str, Any]]) -> CheckedAnswers:
    """Check each change that answers a comment against ``raw``, which must be read with comments if there is one."""
    if not any(answers_a_comment(change) for change in changes):
        return CheckedAnswers()
    is_agent = agent_account_matcher().matches
    threads = {str(thread.get("commentId")): thread for thread in raw.get("comments") or []}
    statuses = suggestion_statuses(raw)
    invalid: dict[int, str] = {}
    acts: dict[str, PersonsAct] = {}
    for i, change in enumerate(changes):
        if answers_a_comment(change):
            found = _check_answer(change, threads, statuses, is_agent)
            if isinstance(found, PersonsAct):
                acts[_comment_id(change)] = found
            else:
                invalid[i] = found
    return CheckedAnswers(invalid, acts, frozenset(cid for cid, thread in threads.items() if thread.get("status") == "OPEN"), statuses)


def _check_answer(change: dict[str, Any], threads: dict[str, dict[str, Any]], statuses: dict[str, SuggestionStatus], is_agent: IsAgent) -> PersonsAct | str:
    """The person's last act in the thread that the change answers, or why the change is invalid."""
    is_note = change.get("op") == NOTE_ANSWER
    if "answers_comment" in change and change.get("op") in ("comment", "reply", NOTE_ANSWER):
        return f"answers_comment goes only on a change of the doc's text, not on {change['op']}"
    name, comment_id = "comment_id" if is_note else "answers_comment", _comment_id(change)
    if not isinstance(comment_id, str) or not comment_id:
        return f"{name} must be the ID of a comment thread"
    without = "" if is_note else ", so send the change without answers_comment"
    thread = threads.get(comment_id)
    if thread is None:
        return f"the doc has no comment thread {comment_id}. A read with the comments gives the IDs"
    if thread.get("status") != "OPEN":
        return f"comment thread {comment_id} isn't open, so it waits for no answer{without}"
    act = last_act_of_a_person(thread, is_agent)
    if act is None:
        return f"no person has posted in comment thread {comment_id}, so it waits for no answer{without}"
    if why := _why_not_read(change.get("last_message_time"), act):
        said = f"says: {act.message}" if act.message else "has no words"
        return (
            f"{why}. The person's last message in comment thread {comment_id} {said}\n"
            f'If your suggestion answers that too, send the change again with "last_message_time": "{act.time}".'
        )
    if is_note:
        ids = change.get("suggestion_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(sid, str) and sid for sid in ids):
            return "suggestion_ids must be a non-empty list of suggestion IDs"
        if wrong := [f"{sid} is {statuses.get(sid, 'gone')}" for sid in ids if statuses.get(sid) not in ("pending", "accepted")]:
            return f"only a suggestion that is pending or accepted can answer a comment, but {', '.join(wrong)}. None of the IDs was noted"
    return act


def _why_not_read(last_message_time: Any, act: PersonsAct) -> str:
    """Why this last_message_time doesn't show that the agent has read the person's last act; "" if it does."""
    if last_message_time is None:
        return "last_message_time is missing: the time of the last message in the thread that you have read"
    try:
        read_until = datetime.fromisoformat(last_message_time)
        is_unread = read_until < datetime.fromisoformat(act.time)
    except (TypeError, ValueError):  # not a time, or one without a time zone
        return f"last_message_time {last_message_time!r} isn't a time such as {act.time}"
    return "a person wrote in the thread, or changed a message or reopened it, after last_message_time" if is_unread else ""


class _Answer(NamedTuple):
    """A change that was made and answers a comment, with the suggestions to note for it."""

    result: dict[str, Any]
    change: dict[str, Any]
    comment_id: str
    suggestion_ids: list[str]


def note_answers(
    client: GoogleDocsClient,
    doc_id: str,
    results: list[dict[str, Any]],
    changes: dict[int, dict[str, Any]],
    checked: CheckedAnswers,
    *,
    write_mode: str,
    dry_run: bool,
) -> NotedAnswers:
    """Write the notes for the changes that were made, after the doc's own write, and take away those that no longer hold.

    ``changes`` has each change by its index in ``results``. A note_answer that can't be noted gets another status and a reason there.
    """
    answers, warnings = _find_answers(results, changes, checked, write_mode=write_mode, dry_run=dry_run)
    if not answers:
        return NotedAnswers(False, tuple(warnings))
    try:
        old = {(comment_id, sid): time for comment_id, noted in client.get_answer_notes(doc_id).items() for sid, time in noted.items()}
    except Exception as exc:  # noqa: BLE001 - the doc's own write has landed, and its result must reach the caller
        return NotedAnswers(False, (*warnings, *_say_not_written(answers, exc)))
    new, to_write, over_limit = _plan_notes(old, answers, checked)
    warnings += [warning for answer in over_limit if (warning := _say_over_limit(answer))]
    if not to_write or dry_run:
        return NotedAnswers(bool(to_write), tuple(warnings))
    try:
        client.set_drive_properties(
            doc_id, {f"{NOTE_PREFIX}{sid}/{cid}": new.get((cid, sid)) for cid, sid in old | new if old.get((cid, sid)) != new.get((cid, sid))}
        )
    except Exception as exc:  # noqa: BLE001 - as above
        return NotedAnswers(None if isinstance(exc, WriteUnconfirmedError) else False, (*warnings, *_say_not_written(to_write, exc)))
    return NotedAnswers(True, tuple(warnings))


def _find_answers(
    results: list[dict[str, Any]], changes: dict[int, dict[str, Any]], checked: CheckedAnswers, *, write_mode: str, dry_run: bool
) -> tuple[list[_Answer], list[str]]:
    """The changes with suggestions to note, and a warning for each that was made without one. A change of the text has its suggestions only in a real run."""
    answers: list[_Answer] = []
    warnings: list[str] = []
    for result in results:
        change = changes[result["index"]]
        if not answers_a_comment(change) or result["status"] not in ("applied", "would_apply", "unverified"):
            continue
        ids = change["suggestion_ids"] if result["op"] == NOTE_ANSWER else result.get("suggestion_ids")
        if ids:
            answers.append(_Answer(result, change, _comment_id(change), ids))
        elif not dry_run:
            warnings.append(_what_to_do_instead(result, change, result.get("write_mode", write_mode)))
    return answers, warnings


def _plan_notes(old: dict[_Pair, str], answers: list[_Answer], checked: CheckedAnswers) -> tuple[dict[_Pair, str], list[_Answer], list[_Answer]]:
    """The notes as they should be, the answers for which that changes something, and those whose notes would be too many."""
    notes = {pair: time for pair, time in old.items() if pair[0] in checked.open_comments}
    added: set[_Pair] = set()  # their suggestions can be newer than the read that ``checked`` is from
    to_write: list[_Answer] = []
    over_limit: list[_Answer] = []
    for answer in answers:
        act = checked.acts[answer.comment_id]
        stale = [
            pair
            for pair, time in notes.items()
            if pair[0] == answer.comment_id and pair not in added and (checked.statuses.get(pair[1]) not in ("pending", "accepted") or is_older(time, act))
        ]
        for pair in stale:
            del notes[pair]
        wanted = {(answer.comment_id, sid): act.time for sid in answer.suggestion_ids}
        if len(notes | wanted) > MAX_NOTES:
            over_limit.append(answer)
            continue
        notes |= wanted
        added |= wanted.keys()
        if stale or any(old.get(pair) != time for pair, time in wanted.items()):
            to_write.append(answer)
    return notes, to_write, over_limit


def _say_over_limit(answer: _Answer) -> str | None:
    """Refuse a note_answer, or return the warning for a change of the text."""
    why = (
        f"nothing was noted, because the doc has as many notes of answers as nn-gdocs keeps ({MAX_NOTES}). "
        f"Nothing is to be done now: comment {answer.comment_id} will be listed as waiting for an answer"
    )
    if answer.result["op"] == NOTE_ANSWER:
        answer.result.update(status="refused", reason=why)
        return None
    return f"change {answer.result['index']}: the change was made, but {why}."


def _say_not_written(answers: list[_Answer], exc: Exception) -> list[str]:
    """Give each note_answer the status not_written, and return a warning for each change of the text."""
    why = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
    again = "It writes only what is missing. If it fails the same way, tell tools_manager."
    warnings = []
    for answer in answers:
        if answer.result["op"] == NOTE_ANSWER:
            answer.result.update(status="not_written", reason=f"Drive may not have the note ({why}). Send this change again once. {again}")
        else:
            warnings.append(
                f"change {answer.result['index']}: the change was made, but Drive may not have the note that it answers the comment ({why}). "
                f"Don't send the change again. Send this once: {_note_to_send(answer.change, answer.suggestion_ids)} {again}"
            )
    return warnings


def _note_to_send(change: dict[str, Any], suggestion_ids: list[str] | None = None) -> str:
    """The note_answer that says what the change's answers_comment says."""
    fields = {"comment_id": _comment_id(change), "last_message_time": change["last_message_time"], "suggestion_ids": suggestion_ids or ["SUGGESTION_ID"]}
    return json.dumps({"op": NOTE_ANSWER, **fields})


def _what_to_do_instead(result: dict[str, Any], change: dict[str, Any], write_mode: str) -> str:
    """The warning for a change that was made but has no suggestion to note."""
    comment_id = change["answers_comment"]
    done = f"reply in comment thread {comment_id}, starting with Done"
    note = f"send this, with the suggestion's ID: {_note_to_send(change)}"
    if result["status"] == "unverified":
        what = "it isn't known whether the change is in the doc"
        now = f"Read the doc. If the change is there, {done if write_mode == 'EDIT' else note}"
    elif write_mode == "EDIT":
        what, now = "it is in the doc as a direct edit, not as a suggestion", f"Now {done}"
    else:
        what, now = "the doc had this text already", f"If it stands in a pending suggestion, {note} Otherwise {done}"
    return f"change {result['index']}: nothing was noted for comment {comment_id}, because {what}. {now}."


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
