"""Real-time monitor for human edits, answers, suggestions, and comments on a Google Doc.

Uses lightweight Drive API metadata probes (``files.get(fields="version,...")`` and
``comments.list?startModifiedTime=...``) so long-running watchers under harnesses like
Claude Code's ``Monitor`` spend zero model tokens and print nothing when quiet.

On every Drive version change the watcher reads ``SUGGESTIONS_INLINE`` so each
``Answer:`` line gets its own change timestamp. When Drive merges a person's edit into an
agent's version, answers, comments and suggestions are still reported, but the person's
other text is not, since nothing tells it from the agent's, unless nn-gdocs made the
agent's edit on this machine: then the edit left its lines in a file for this watcher
(``agent_written_lines__common``), and only those lines are the agent's. Drive's comments leave out the
replies on a suggestion, but such a reply raises the version within about a minute, so they
come from the same read of the doc. Comments and replies emit immediately (settled at once);
``Answer:`` edits follow the user's settled rule: an answer settles once a later
``Answer:`` line below it changes strictly after this answer stopped changing, or the
doc has been quiet for ``settle_seconds``. Non-answer prose and suggestions flush after
``quiet_seconds`` of quiet.
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO, TypeVar

import httpx

from nn_gdocs.agent_written_lines__common import (
    forget_agent_edits,
    has_edit_with_unknown_lines,
    last_agent_write_time,
    load_agent_edits,
    take_over_agent_lines,
    take_over_changes_between,
)
from nn_gdocs.compare_human_edits import (
    PendingAnswer,
    _author_label,
    _diff_non_answer_lines,
    _match_comment_quote,
    _version_delta,
    match_answers,
)
from nn_gdocs.doc_body_elements__common import select_tab
from nn_gdocs.doc_header_edit import without_notified_entry
from nn_gdocs.human_edits_doc_snapshot__common import (
    AnswerEntry,
    DocSnapshot,
    SuggestionSnapshot,
    compute_comments_sha,
    list_comment_replies,
    parse_doc_snapshot,
)
from nn_gdocs.human_edits_watch_state__common import (
    _last_modified_time,
    _list_live_comments,
    _load_watch_state,
    _restore_tracked_comment,
    _save_watch_state,
    _track_comment,
    _utc_now_iso,
)
from nn_gdocs.ignored_accounts__common import IgnoredAccounts

# Drive can put edits that several accounts make within this time into one version, which names only the last of them.
DRIVE_MERGES_EDITS_S = 60.0
# After this many failed ticks in a row the watcher stops, so that a dead one never looks like a quiet doc.
MAX_ERRORS = 10

T = TypeVar("T")

READ_ERRORS = (RuntimeError, OSError, ValueError, TypeError, httpx.HTTPError)


def _one_line(message: object) -> str:
    return " ".join(str(message).split())


def _print_event(event: dict[str, Any], out: TextIO) -> None:
    print(json.dumps(event, ensure_ascii=False), file=out, flush=True)


def _print_error_event(msg: str, out: TextIO) -> None:
    _print_event({"kind": "error", "output_state": "error", "reasons": [msg]}, out)


def print_first_human_edits_read_error(exc: Exception, out: TextIO, err: TextIO) -> None:
    """The error event and the log line for a failed first read, or for a failed lookup of the doc's title before it."""
    msg = f"first read failed: {_one_line(exc)}"
    print(f"nn-gdocs: human-edits-watch {msg}", file=err, flush=True)
    _print_error_event(msg, out)


def _list_persons_suggestions(current: DocSnapshot, known: dict[str, SuggestionSnapshot], ignored_accounts: IgnoredAccounts) -> list[SuggestionSnapshot]:
    """The suggestions that are new or changed since ``known`` and that no ignored account made. One without an author may be a person's."""
    return [sug for sid, sug in current.suggestions_by_id.items() if not ignored_accounts.matches(sug.author) and sug != known.get(sid)]


def _has_new_answer(before: DocSnapshot, current: DocSnapshot) -> bool:
    """Whether a filled answer is new or has other words than before."""
    old_keys = match_answers(before, current)
    old_texts = {a.key: a.text for a in before.answers}
    return any(a.text and a.text != old_texts.get(old_keys.get(a.key, "")) for a in current.answers)


def _has_persons_text(
    before: DocSnapshot, reported_before: dict[str, str], current: DocSnapshot, agent_edits: dict[Path, dict[str, Any]], tab_id: str | None
) -> bool:
    """Whether text changed from ``before`` to ``current`` that the kept edits don't account for.

    An answer is a person's, but not the empty Answer: line of an item that an agent adds or takes out, nor one that is gone with its item and
    that no event is due for: ``reported_before`` has the words of those reported by then or there at the first start.
    """
    if take_over_agent_lines(before.non_answer_lines, agent_edits, tab_id) != (current.non_answer_lines, []):
        return True
    new_keys = {old: new for new, old in match_answers(before, current).items()}
    filled = {a.key for a in current.answers if a.text}
    gone_items = Counter(before.item_titles) - Counter(current.item_titles)

    def is_gone_with_item(a: AnswerEntry) -> bool:
        return a.key not in new_keys and a.item_title in gone_items

    is_cleared_or_dropped = any(
        a.text and new_keys.get(a.key) not in filled and not (is_gone_with_item(a) and a.text == reported_before.get(a.key)) for a in before.answers
    )
    return is_cleared_or_dropped or _has_new_answer(before, current)


def _under_new_keys(by_old_key: dict[str, T], old_keys: dict[str, str]) -> dict[str, T]:
    """What is kept for each answer, by its new key, without the answers that are gone. ``old_keys``: see match_answers."""
    return {new: by_old_key[old] for new, old in old_keys.items() if old in by_old_key}


def watch_human_edits(
    *,
    probe_version: Callable[[], dict[str, Any]],
    list_comments: Callable[[str | None], list[dict[str, Any]]],
    read_raw_doc: Callable[[], dict[str, Any]],
    ignored_accounts: IgnoredAccounts,
    interval: float = 10.0,
    quiet_seconds: float = 60.0,
    settle_seconds: float = 180.0,
    once: bool = False,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    state_file: Path | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> int:
    """Poll a Google Doc for human edits, answers, suggestions, and comments.

    Emits one JSON line per event to ``out`` and prints nothing to ``out`` when quiet.
    Logs transient and fatal error summaries (prefixed with ``nn-gdocs: ``) to ``err``.
    Returns ``0`` when ``once=True`` after emitting events, or ``1`` with one JSON error
    line on stdout when the first read fails or ``MAX_ERRORS`` consecutive ticks fail.
    """
    if interval <= 0:
        raise ValueError("interval must be > 0.")
    if quiet_seconds < 0:
        raise ValueError("quiet_seconds must be >= 0.")
    if settle_seconds < 0:
        raise ValueError("settle_seconds must be >= 0.")

    def _emit_change(kind: str, tags: dict[str, Any] | None = None, **fields: Any) -> None:
        nonlocal has_emitted
        _print_event({"kind": kind, "document_id": doc_id, **fields, "timestamp_utc": _utc_now_iso(), **(tags or {})}, out)
        has_emitted = True

    def _emit_answer(pending: PendingAnswer, settle_reason: str) -> None:
        tags: dict[str, Any] = {}
        if pending.previous_answer:
            tags = {"updated": True, "previous_answer": pending.previous_answer}
        if pending.coalesced_with_agent_edit:
            tags["coalesced_with_agent_edit"] = True
        _emit_change(
            "answer",
            tags,
            item_title=pending.item_title,
            answer=pending.text,
            settled=True,
            settle_reason=settle_reason,
            text_sha=last_read.text_sha,
        )

    def _log_err(msg: str) -> None:
        print(f"nn-gdocs: human-edits-watch {_one_line(msg)}", file=err, flush=True)

    # 1. Baseline read (fail immediately on startup error so a bad doc/account never looks quiet).
    try:
        init_meta = probe_version()
        init_comments = list_comments(None)
        agent_edits = load_agent_edits(state_file)  # before the read, so that the doc read holds them all
        init_raw = read_raw_doc()
        init_snapshot = parse_doc_snapshot(init_raw, comments=init_comments, tab_id=tab_id, tab_id_only=tab_id_only)
    except READ_ERRORS as exc:
        print_first_human_edits_read_error(exc, out, err)
        return 1

    watched_tab_id = select_tab(init_raw, tab_id, id_only=tab_id_only)[1]
    doc_id = str(init_meta.get("document_id") or init_snapshot.document_id)
    last_version = init_meta.get("version")
    all_known_comments = {str(cm["id"]): cm for cm in _list_live_comments(init_comments)}

    last_read = init_snapshot
    # The text and the suggestions as they were at the last events about them.
    known_lines = init_snapshot.non_answer_lines
    known_suggestions = init_snapshot.suggestions_by_id
    overwritten_lines: list[str] = []  # what an agent wrote over a person's change since the last text event
    pending_answers: dict[str, PendingAnswer] = {}
    recent_human_answer_activity: dict[str, float] = {}
    prose_dirty = False
    last_human_change_at = float("inf")  # none yet
    last_human_author: str | None = None
    # A read can come between a write of nn-gdocs and the note of which lines it changed: the read before that one, the answers reported by then, and what was known then of a person's change.
    before_agent_write: tuple[DocSnapshot, dict[str, str], float, str | None, bool] | None = None
    agent_write_time = last_agent_write_time(state_file)
    agent_write_seen_at = float("-inf")
    if agent_write_time and time.time() - agent_write_time <= DRIVE_MERGES_EDITS_S:
        agent_write_seen_at = now()
    has_emitted = False

    def _process_comments(delta_comments: list[dict[str, Any]], snapshot_for_anchor: DocSnapshot) -> None:
        nonlocal comment_watermark
        comments = _list_live_comments(delta_comments)
        all_known_comments.update({str(cm["id"]): cm for cm in comments})
        comments_sha = compute_comments_sha(list(all_known_comments.values()))

        for cm in comments:
            cid = str(cm["id"])
            author = cm.get("author")
            comment = _track_comment(cm)
            item_title, orphaned = _match_comment_quote(snapshot_for_anchor, comment.quote)
            comment_watermark = max(comment_watermark, _last_modified_time(cm))

            known = tracked_comments.get(cid)
            known_replies = known.replies if known else {}
            # A resolve or reopen comes as a reply, whose event says it already.
            has_new_reply = not comment.replies.keys() <= known_replies.keys()
            has_news = known is None or comment.content != known.content or (comment.resolved != known.resolved and not has_new_reply)
            if has_news and not ignored_accounts.matches(author):
                _emit_change(
                    "comment",
                    settled=True,
                    **({"updated": True} if known else {}),
                    comment_id=cid,
                    author=_author_label(author),
                    quote=comment.quote,
                    text=comment.content,
                    resolved=comment.resolved,
                    item_title=item_title,
                    orphaned=orphaned,
                    comments_sha=comments_sha,
                    modified_time=comment.modified_time,
                )
            for reply in list_comment_replies(cm):
                known_reply = known_replies.get(reply.reply_id)
                if known_reply == (reply.content, reply.action) or ignored_accounts.matches(reply.author):
                    continue
                _emit_change(
                    "reply",
                    settled=True,
                    **({"updated": known_reply is not None} if known else {}),
                    comment_id=cid,
                    reply_id=reply.reply_id,
                    author=_author_label(reply.author),
                    quote=comment.quote,
                    text=reply.content,
                    action=reply.action,
                    item_title=item_title,
                    orphaned=orphaned,
                    comments_sha=comments_sha,
                    modified_time=reply.modified_time or comment.modified_time,
                )
            comment.replies = {**known_replies, **comment.replies}
            tracked_comments[cid] = comment

    def _process_suggestion_replies(snapshot: DocSnapshot) -> None:
        for reply in snapshot.suggestion_replies:
            known = known_suggestion_replies.get(reply.reply_id)
            if known == reply.content:
                continue
            known_suggestion_replies[reply.reply_id] = reply.content
            if ignored_accounts.matches(reply.author):
                continue
            _emit_change(
                "reply",
                settled=True,
                updated=known is not None,
                suggestion_id=reply.suggestion_id,
                reply_id=reply.reply_id,
                author=_author_label(reply.author),
                quote=reply.quote,
                text=reply.content,
                modified_time=reply.modified_time,
            )

    def _track_answers(old_keys: dict[str, str], current: DocSnapshot, changed_at: float, *, is_maybe_agents: bool) -> bool:
        """Make each answer that differs from the last emitted one pending. ``old_keys``: see match_answers. Return whether one is new or changed."""
        nonlocal emitted_answers, pending_answers, recent_human_answer_activity
        has_change = False
        emitted_answers = _under_new_keys(emitted_answers, old_keys)
        pending_answers = _under_new_keys(pending_answers, old_keys)
        recent_human_answer_activity = _under_new_keys(recent_human_answer_activity, old_keys)
        for ans in current.answers:
            if not ans.text:
                # Retracted/cleared answer: forget prior emission so retyping re-emits.
                emitted_answers.pop(ans.key, None)
            emitted = emitted_answers.get(ans.key, "")
            if ans.text == emitted:
                pending_answers.pop(ans.key, None)
                continue
            pending = pending_answers.get(ans.key)
            if pending is None:
                pending = PendingAnswer(ans.item_title, ans.index, "", changed_at, emitted or None)
                pending_answers[ans.key] = pending
            pending.index = ans.index
            pending.item_title = ans.item_title
            if pending.text != ans.text:
                pending.text = ans.text
                pending.last_changed_at = changed_at
                pending.coalesced_with_agent_edit = is_maybe_agents
                has_change = True
        return has_change

    def _save_state() -> None:
        _save_watch_state(
            state_file,
            doc_id=doc_id,
            emitted_answers=emitted_answers,
            last_read=last_read,
            tracked_comments=tracked_comments,
            comment_watermark=comment_watermark,
            known_lines=known_lines,
            known_suggestions=known_suggestions,
            known_suggestion_replies=known_suggestion_replies,
            overwritten_lines=overwritten_lines,
        )
        forget_agent_edits(agent_edits)

    try:
        saved = _load_watch_state(state_file, doc_id)
    except (ValueError, TypeError) as exc:
        msg = f"state file error: {_one_line(exc)}"
        _log_err(msg)
        _print_error_event(msg, out)
        return 2
    # A state file from before 2026-12-26 has no suggestion_replies: like a first run, it counts the replies there now as known.
    known_suggestion_replies = {reply.reply_id: reply.content for reply in init_snapshot.suggestion_replies}
    if saved:
        known_suggestion_replies = saved.get("suggestion_replies", known_suggestion_replies)
        startup_now = now()
        emitted_answers = {key: str(text) for key, text in saved.get("emitted_answers", {}).items()}
        if "answers" in saved:
            old_keys = match_answers(saved["answers"], init_snapshot)
        else:  # the state file of an older nn-gdocs, which has only the keys
            old_keys = {a.key: a.key for a in init_snapshot.answers}
        tracked_comments = {cid: _restore_tracked_comment(tracked) for cid, tracked in saved.get("tracked_comments", {}).items()}
        comment_watermark = str(saved.get("comment_watermark") or _utc_now_iso())

        # Restore persisted prose/suggestions baseline so changes made while down are detected.
        saved_lines = saved.get("non_answer_lines")
        saved_sugs = saved.get("suggestions_by_id")
        if saved_lines is not None and saved_sugs is not None:
            # A state file from before 2026-12-27 has the header line as it stood.
            saved_lines = [line if line in init_snapshot.non_answer_lines else without_notified_entry(line) for line in map(str, saved_lines)]
            known_lines, overwritten = take_over_agent_lines(saved_lines, agent_edits, watched_tab_id)
            overwritten_lines = [*(saved.get("overwritten_lines") or []), *overwritten]
            known_suggestions = {
                sid: SuggestionSnapshot(sid, str(sug.get("deleted_text") or ""), str(sug.get("inserted_text") or ""), author={})
                for sid, sug in saved_sugs.items()
            }
            if overwritten_lines or init_snapshot.non_answer_lines != known_lines or init_snapshot.suggestions_by_id != known_suggestions:
                # An agent editing last doesn't mean the user changed nothing before it, so the last editor is not checked.
                prose_dirty = True
                last_human_change_at = startup_now

        # Reconcile answers present in the live doc against persisted emitted_answers so
        # answers typed before a restart / --once exit are never silently swallowed.
        if _track_answers(old_keys, init_snapshot, startup_now, is_maybe_agents=False):
            last_human_change_at = startup_now

        _process_comments(init_comments, init_snapshot)
        _process_suggestion_replies(init_snapshot)
    else:
        tracked_comments = {cid: _track_comment(cm) for cid, cm in all_known_comments.items()}
        comment_watermark = max(map(_last_modified_time, all_known_comments.values()), default="") or _utc_now_iso()
        emitted_answers = {a.key: a.text for a in init_snapshot.answers if a.text}

    _save_state()
    if has_emitted and once:
        return 0

    consecutive_errors = 0

    def _is_last_error(exc: Exception, phase: str) -> bool:
        """Log a failed tick. Return whether it is one too many."""
        nonlocal consecutive_errors
        consecutive_errors += 1
        err_text = _one_line(exc)
        if consecutive_errors < MAX_ERRORS:
            _log_err(f"transient error ({consecutive_errors}/{MAX_ERRORS}, {phase}): {err_text}")
            return False
        msg = f"{consecutive_errors} ticks in a row failed ({phase}); stopping. Last error: {err_text}"
        _log_err(msg)
        _print_error_event(msg, out)
        return True

    while True:
        sleep(interval)
        tick_now = now()
        has_emitted = False
        state_changed = False

        try:
            meta = probe_version()
            delta_comments = list_comments(comment_watermark)
            agent_edits = load_agent_edits(state_file)
        except READ_ERRORS as exc:
            if _is_last_error(exc, "probe"):
                return 1
            continue

        # 2. Comments and replies settle immediately when submitted by a non-agent account.
        if delta_comments:
            _process_comments(delta_comments, last_read)
            state_changed = True

        # 3. Check Drive file version bump. Read on every version change so every Answer:
        # gets its own change timestamp and no concurrent human+agent edit can be lost.
        curr_version = meta.get("version")
        modifier = meta.get("last_modifying_user")
        is_new_version = curr_version is not None and curr_version != last_version
        is_agents_version = is_new_version and ignored_accounts.matches(modifier)
        is_agents_next_version = is_agents_version and _version_delta(last_version, curr_version) == 1
        if (written := last_agent_write_time(state_file)) != agent_write_time:
            agent_write_time, agent_write_seen_at = written, now()  # the requests since tick_now can take most of a minute
        is_near_agent_write = tick_now - agent_write_seen_at <= DRIVE_MERGES_EDITS_S
        if is_new_version or agent_edits:
            try:
                raw_doc = read_raw_doc()
                is_clean_agent = False
                # An agent's version may hold a person's edit too. Around a write by nn-gdocs it doesn't count as the agent's alone,
                # because the kept edits say what the agent's part is.
                if is_agents_next_version and not is_near_agent_write:
                    after_meta = probe_version()
                    after_modifier = after_meta.get("last_modifying_user")
                    is_clean_agent = after_meta.get("version") == curr_version and ignored_accounts.matches(after_modifier)
                    # Do NOT advance curr_version to after_version: raw_doc may have been read
                    # before after_version landed, so keeping curr_version forces the next tick
                    # to re-read after_version cleanly instead of losing edits between read and probe.
                    modifier = after_modifier or modifier
                current = parse_doc_snapshot(raw_doc, tab_id=tab_id, tab_id_only=tab_id_only)
            except READ_ERRORS as exc:
                # Do NOT advance last_version on failure; next tick retries cleanly.
                if _is_last_error(exc, "read"):
                    return 1
                continue

            _process_suggestion_replies(current)
            old_keys = match_answers(last_read, current)
            new_suggestions = _list_persons_suggestions(current, last_read.suggestions_by_id, ignored_accounts)
            known_lines, overwritten = take_over_agent_lines(known_lines, agent_edits, watched_tab_id)
            overwritten_lines += overwritten
            if agent_edits:
                # If the last of them led to the doc as it was read, and nobody else changed it, they are a clean agent bump of any number of versions.
                is_clean_agent = (
                    list(agent_edits.values())[-1]["revision_after"] == current.revision_id
                    and take_over_agent_lines(last_read.non_answer_lines, agent_edits, watched_tab_id) == (current.non_answer_lines, [])
                    and not _has_new_answer(last_read, current)
                    and not new_suggestions
                )
            # An agent's version can hold a person's suggestion, which names its own author.
            if overwritten or (is_clean_agent and new_suggestions):
                prose_dirty = True
                last_human_change_at = tick_now

            if is_clean_agent:
                # Agent-attributed bump: silently absorb non-answer prose, item additions/deletions,
                # and blank Answer: lines, but NEVER swallow a new or changed non-empty Answer: line
                # into emitted_answers (live Drive coalesces rapid human+agent edits within ~15-30s
                # into a single +1 version bump attributed to the agent).
                before_agent_write = None
                if not agent_edits:  # with kept edits, the lines are taken over already
                    known_lines, overwritten = take_over_changes_between(known_lines, last_read.non_answer_lines, current.non_answer_lines)
                    overwritten_lines += overwritten
                agents_suggestions = {sid: sug for sid, sug in current.suggestions_by_id.items() if ignored_accounts.matches(sug.author)}
                known_suggestions = {**known_suggestions, **agents_suggestions} if prose_dirty else current.suggestions_by_id
                if _track_answers(old_keys, current, tick_now, is_maybe_agents=True):
                    last_human_change_at = tick_now
            else:
                # Human edit, or multi-edit / concurrent window where a human may have edited.
                # Without a new version, Drive still names the editor of the last one, who needn't have made this change.
                is_mixed_agent_modifier = not is_new_version or ignored_accounts.matches(modifier)
                has_persons_text = _has_persons_text(last_read, emitted_answers, current, agent_edits, watched_tab_id)
                if before_agent_write and agent_edits and has_persons_text and not (overwritten or new_suggestions):
                    before, reported_before, *known_before = before_agent_write
                    has_persons_text = _has_persons_text(before, reported_before, current, agent_edits, watched_tab_id)
                    if not has_persons_text:
                        last_human_change_at, last_human_author, prose_dirty = known_before
                has_unkept_write = is_agents_version and is_near_agent_write and not agent_edits and not new_suggestions
                if not has_unkept_write:
                    before_agent_write = None
                elif not before_agent_write:
                    before_agent_write = (last_read, emitted_answers, last_human_change_at, last_human_author, prose_dirty)
                if has_persons_text or new_suggestions:
                    last_human_change_at = tick_now
                # A text event names an editor only if they alone changed the text it reports: filling in an Answer: line
                # claims no other lines, and lines an agent may have written have no known author.
                if (current.non_answer_lines != last_read.non_answer_lines and has_persons_text) or new_suggestions:
                    label = None if is_mixed_agent_modifier else _author_label(modifier)
                    last_human_author = label if not prose_dirty or label == last_human_author else None

                _track_answers(old_keys, current, tick_now, is_maybe_agents=is_mixed_agent_modifier)
                if current.non_answer_lines != known_lines or _list_persons_suggestions(current, known_suggestions, ignored_accounts):
                    prose_dirty = True

            if has_edit_with_unknown_lines(agent_edits):
                last_human_author = None
            last_read = current
            last_version = curr_version
            state_changed = True

        # Reset error counter ONLY after the entire tick's I/O succeeded.
        consecutive_errors = 0

        # 4. After quiet_seconds since the last human edit, flush non-answer prose & suggestions.
        if prose_dirty and tick_now - last_human_change_at >= quiet_seconds:
            for sug in _list_persons_suggestions(last_read, known_suggestions, ignored_accounts):
                _emit_change(
                    "suggestion",
                    settled=True,
                    updated=sug.suggestion_id in known_suggestions,
                    suggestion_id=sug.suggestion_id,
                    author=_author_label(sug.author) or last_human_author,
                    deleted_text=sug.deleted_text,
                    inserted_text=sug.inserted_text,
                    suggestions_sha=last_read.suggestions_sha,
                )

            changed_lines = _diff_non_answer_lines(known_lines, last_read.non_answer_lines, overwritten_lines)
            if changed_lines:
                agents_lines = {line for line in overwritten_lines if line.startswith("+ ")}
                author = last_human_author or "unknown"
                if not agents_lines.isdisjoint(changed_lines):
                    author = "unknown"
                _emit_change("text", settled=True, author=author, text_sha=last_read.text_sha, changed_lines=changed_lines)

            known_lines = last_read.non_answer_lines
            known_suggestions = last_read.suggestions_by_id
            overwritten_lines = []
            prose_dirty = False
            before_agent_write = None
            # The next window names its own editor; never carry this one's over.
            last_human_author = None
            state_changed = True

        # 5. Evaluate the user's settled rule on all pending answers.
        doc_quiet_for_settle = tick_now - last_human_change_at >= settle_seconds
        ordered_pending = sorted(pending_answers.items(), key=lambda item: item[1].index)
        current_index_by_key = {a.key: a.index for a in last_read.answers}
        changes = [(p.index, p.last_changed_at) for _, p in ordered_pending]
        changes += [(current_index_by_key.get(key, -1), changed_at) for key, changed_at in recent_human_answer_activity.items()]
        for key, p in ordered_pending:
            # Settle via later_answer ONLY if a later answer changed strictly AFTER p stopped changing.
            if any(index > p.index and changed_at > p.last_changed_at for index, changed_at in changes):
                _emit_answer(p, "later_answer")
            elif doc_quiet_for_settle:
                _emit_answer(p, "quiet_timeout")
            else:
                continue
            del pending_answers[key]
            emitted_answers[key] = p.text
            recent_human_answer_activity[key] = p.last_changed_at
            state_changed = True

        if state_changed:
            _save_state()

        if has_emitted and once:
            return 0


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
