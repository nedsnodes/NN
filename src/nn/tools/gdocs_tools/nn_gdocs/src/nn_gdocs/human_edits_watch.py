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
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, TextIO

import httpx

from nn_gdocs.agent_written_lines__common import AgentWriteWindow, forget_agent_edits, load_agent_edits, take_over_agent_lines, take_over_changes_between
from nn_gdocs.compare_human_edits import (
    PendingAnswer,
    _author_label,
    _diff_non_answer_lines,
    _match_comment_quote,
    _reconcile_title_renames,
    _version_delta,
)
from nn_gdocs.doc_body_elements__common import select_tab
from nn_gdocs.doc_header_edit import without_notified_entry
from nn_gdocs.human_edits_doc_snapshot__common import DocSnapshot, SuggestionSnapshot, _sha256_canonical, compute_comments_sha, parse_doc_snapshot
from nn_gdocs.human_edits_watch_state__common import _load_watch_state, _save_watch_state, _seed_tracked_comments, _TrackedComment, _utc_now_iso
from nn_gdocs.ignored_accounts__common import IgnoredAccounts

# Drive can put edits that several accounts make within this time into one version, which names only the last of them.
DRIVE_MERGES_EDITS_S = 60.0

READ_ERRORS = (RuntimeError, OSError, ValueError, TypeError, httpx.HTTPError)


def _one_line(message: object) -> str:
    return " ".join(str(message).split())


def print_first_human_edits_read_error(exc: Exception, out: TextIO, err: TextIO) -> None:
    """The error event and the log line for a failed first read, or for a failed lookup of the doc's title before it."""
    msg = f"first read failed: {_one_line(exc)}"
    print(f"nn-gdocs: human-edits-watch {msg}", file=err, flush=True)
    print(json.dumps({"kind": "error", "output_state": "error", "reasons": [msg]}, ensure_ascii=False), file=out, flush=True)


def watch_human_edits(
    *,
    probe_version: Callable[[], dict[str, Any]],
    list_comments: Callable[[str | None], list[dict[str, Any]]],
    read_raw_doc: Callable[[], dict[str, Any]],
    ignored_accounts: IgnoredAccounts,
    interval: float = 10.0,
    quiet_seconds: float = 60.0,
    settle_seconds: float = 180.0,
    max_errors: int = 10,
    once: bool = False,
    include_unsettled: bool = False,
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
    line on stdout when the first read fails or ``max_errors`` consecutive ticks fail.
    """
    if interval <= 0:
        raise ValueError("interval must be > 0.")
    if quiet_seconds < 0:
        raise ValueError("quiet_seconds must be >= 0.")
    if settle_seconds < 0:
        raise ValueError("settle_seconds must be >= 0.")
    if max_errors < 1:
        raise ValueError("max_errors must be >= 1.")

    def _emit(event: dict[str, Any]) -> None:
        print(json.dumps(event, ensure_ascii=False), file=out, flush=True)

    def _log_err(msg: str) -> None:
        print(f"nn-gdocs: {_one_line(msg)}", file=err, flush=True)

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
    all_known_comments: dict[str, dict[str, Any]] = {str(c["id"]): c for c in init_comments if isinstance(c, dict) and c.get("id") and not c.get("deleted")}

    last_read = init_snapshot
    emitted_baseline = init_snapshot
    overwritten_lines: list[str] = []  # what an agent wrote over a person's change since the last text event
    answer_body_shas: dict[str, str] = {a.key: a.body_sha for a in init_snapshot.answers}
    pending_answers: dict[str, PendingAnswer] = {}
    recent_human_answer_activity: dict[str, float] = {}
    prose_dirty = False
    last_human_change_at: float | None = None
    last_human_author: str | None = None
    agent_writes = AgentWriteWindow(state_file, DRIVE_MERGES_EDITS_S, now)
    agent_direct_edits = AgentWriteWindow(state_file, DRIVE_MERGES_EDITS_S, now, direct_edits_only=True)
    emitted_on_startup = False

    def _process_comments(delta_comments: list[dict[str, Any]], snapshot_for_anchor: DocSnapshot) -> bool:
        nonlocal comment_watermark
        emitted_any = False
        if not delta_comments:
            return False
        for cm in delta_comments:
            if not isinstance(cm, dict) or cm.get("deleted"):
                continue
            cid = str(cm.get("id") or "")
            if not cid:
                continue
            all_known_comments[cid] = cm
        comments_sha = compute_comments_sha(list(all_known_comments.values()))

        for cm in delta_comments:
            if not isinstance(cm, dict) or cm.get("deleted"):
                continue
            cid = str(cm.get("id") or "")
            if not cid:
                continue
            mod = str(cm.get("modifiedTime") or "")
            if mod and mod > comment_watermark:
                comment_watermark = mod
            quote = str((cm.get("quotedFileContent") or {}).get("value") or "")
            content = str(cm.get("content") or "")
            resolved = bool(cm.get("resolved"))
            author = cm.get("author") if isinstance(cm.get("author"), dict) else {}
            item_title, orphaned = _match_comment_quote(snapshot_for_anchor, quote)

            prev_cm = tracked_comments.get(cid)
            if prev_cm is None:
                replies_map: dict[str, tuple[str, str | None]] = {}
                if not ignored_accounts.matches(author):
                    _emit(
                        {
                            "kind": "comment",
                            "document_id": doc_id,
                            "settled": True,
                            "comment_id": cid,
                            "author": _author_label(author),
                            "quote": quote,
                            "text": content,
                            "resolved": resolved,
                            "item_title": item_title,
                            "orphaned": orphaned,
                            "comments_sha": comments_sha,
                            "modified_time": mod,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_any = True
                for rp in cm.get("replies") or []:
                    if not isinstance(rp, dict) or rp.get("deleted"):
                        continue
                    rid = str(rp.get("id") or "")
                    if not rid:
                        continue
                    rmod = str(rp.get("modifiedTime") or "")
                    if rmod and rmod > comment_watermark:
                        comment_watermark = rmod
                    r_content = str(rp.get("content") or "")
                    r_action = rp.get("action")
                    r_author = rp.get("author") if isinstance(rp.get("author"), dict) else {}
                    replies_map[rid] = (r_content, r_action)
                    if not ignored_accounts.matches(r_author):
                        _emit(
                            {
                                "kind": "reply",
                                "document_id": doc_id,
                                "settled": True,
                                "comment_id": cid,
                                "reply_id": rid,
                                "author": _author_label(r_author),
                                "quote": quote,
                                "text": r_content,
                                "action": r_action,
                                "item_title": item_title,
                                "orphaned": orphaned,
                                "comments_sha": comments_sha,
                                "modified_time": rmod or mod,
                                "timestamp_utc": _utc_now_iso(),
                            }
                        )
                        emitted_any = True
                tracked_comments[cid] = _TrackedComment(
                    comment_id=cid,
                    content=content,
                    resolved=resolved,
                    quote=quote,
                    modified_time=mod,
                    replies=replies_map,
                )
            else:
                if (content != prev_cm.content or resolved != prev_cm.resolved) and not ignored_accounts.matches(author):
                    new_replies_exist = any(
                        isinstance(rp, dict) and not rp.get("deleted") and str(rp.get("id") or "") not in prev_cm.replies for rp in (cm.get("replies") or [])
                    )
                    if content != prev_cm.content or not new_replies_exist:
                        _emit(
                            {
                                "kind": "comment",
                                "document_id": doc_id,
                                "settled": True,
                                "updated": True,
                                "comment_id": cid,
                                "author": _author_label(author),
                                "quote": quote,
                                "text": content,
                                "resolved": resolved,
                                "item_title": item_title,
                                "orphaned": orphaned,
                                "comments_sha": comments_sha,
                                "modified_time": mod,
                                "timestamp_utc": _utc_now_iso(),
                            }
                        )
                        emitted_any = True
                prev_cm.content = content
                prev_cm.resolved = resolved
                prev_cm.quote = quote
                prev_cm.modified_time = mod

                for rp in cm.get("replies") or []:
                    if not isinstance(rp, dict) or rp.get("deleted"):
                        continue
                    rid = str(rp.get("id") or "")
                    if not rid:
                        continue
                    rmod = str(rp.get("modifiedTime") or "")
                    if rmod and rmod > comment_watermark:
                        comment_watermark = rmod
                    r_content = str(rp.get("content") or "")
                    r_action = rp.get("action")
                    r_author = rp.get("author") if isinstance(rp.get("author"), dict) else {}
                    prev_rp = prev_cm.replies.get(rid)
                    if prev_rp != (r_content, r_action):
                        prev_cm.replies[rid] = (r_content, r_action)
                        if not ignored_accounts.matches(r_author):
                            _emit(
                                {
                                    "kind": "reply",
                                    "document_id": doc_id,
                                    "settled": True,
                                    "updated": prev_rp is not None,
                                    "comment_id": cid,
                                    "reply_id": rid,
                                    "author": _author_label(r_author),
                                    "quote": quote,
                                    "text": r_content,
                                    "action": r_action,
                                    "item_title": item_title,
                                    "orphaned": orphaned,
                                    "comments_sha": comments_sha,
                                    "modified_time": rmod or mod,
                                    "timestamp_utc": _utc_now_iso(),
                                }
                            )
                            emitted_any = True
        return emitted_any

    def _process_suggestion_replies(snapshot: DocSnapshot) -> bool:
        emitted_any = False
        for reply in snapshot.suggestion_replies:
            known = known_suggestion_replies.get(reply.reply_id)
            if known == reply.content:
                continue
            known_suggestion_replies[reply.reply_id] = reply.content
            if ignored_accounts.matches(reply.author):
                continue
            _emit(
                {
                    "kind": "reply",
                    "document_id": doc_id,
                    "settled": True,
                    "updated": known is not None,
                    "suggestion_id": reply.suggestion_id,
                    "reply_id": reply.reply_id,
                    "author": _author_label(reply.author),
                    "quote": reply.quote,
                    "text": reply.content,
                    "modified_time": reply.modified_time,
                    "timestamp_utc": _utc_now_iso(),
                }
            )
            emitted_any = True
        return emitted_any

    try:
        saved = _load_watch_state(state_file, doc_id) if state_file is not None else None
    except (ValueError, TypeError) as exc:
        msg = f"state file error: {_one_line(exc)}"
        _log_err(f"human-edits-watch {msg}")
        _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
        return 2
    # A state file from before 2026-12-26 has no suggestion_replies: like a first run, it counts the replies there now as known.
    known_suggestion_replies: dict[str, str] = (
        dict(saved["suggestion_replies"])
        if saved is not None and "suggestion_replies" in saved
        else {reply.reply_id: reply.content for reply in init_snapshot.suggestion_replies}
    )
    if saved is not None:
        startup_now = now()
        emitted_answers = {str(k): str(v) for k, v in (saved.get("emitted_answers") or {}).items()}
        saved_body_shas = {str(k): str(v) for k, v in (saved.get("answer_body_shas") or {}).items()}
        _reconcile_title_renames(saved_body_shas, init_snapshot.answers, emitted_answers, pending_answers, recent_human_answer_activity)

        tracked_comments = {}
        for cid, raw_tc in (saved.get("tracked_comments") or {}).items():
            if not isinstance(raw_tc, dict):
                continue
            replies_raw = raw_tc.get("replies") or {}
            replies_map = {str(rid): (str(val[0]), val[1]) for rid, val in replies_raw.items() if isinstance(val, list) and len(val) >= 2}
            tracked_comments[str(cid)] = _TrackedComment(
                comment_id=str(cid),
                content=str(raw_tc.get("content") or ""),
                resolved=bool(raw_tc.get("resolved")),
                quote=str(raw_tc.get("quote") or ""),
                modified_time=str(raw_tc.get("modified_time") or ""),
                replies=replies_map,
            )
        comment_watermark = str(saved.get("comment_watermark") or _utc_now_iso())

        # Restore persisted prose/suggestions baseline so changes made while down are detected.
        saved_lines = saved.get("non_answer_lines")
        saved_sugs = saved.get("suggestions_by_id")
        if isinstance(saved_lines, list) and isinstance(saved_sugs, dict):
            # A state file from before 2026-12-27 has the header line as it stood.
            known_lines = set(init_snapshot.non_answer_lines)
            saved_lines = [str(x) if x in known_lines else without_notified_entry(str(x)) for x in saved_lines]
            saved_lines, overwritten = take_over_agent_lines(saved_lines, agent_edits, watched_tab_id)
            overwritten_lines = [*(saved.get("overwritten_lines") or []), *overwritten]
            restored_sugs = {
                str(sid): SuggestionSnapshot(
                    suggestion_id=str(sid),
                    deleted_text=str(v.get("deleted_text") or ""),
                    inserted_text=str(v.get("inserted_text") or ""),
                    author={},
                )
                for sid, v in saved_sugs.items()
                if isinstance(v, dict)
            }
            emitted_baseline = replace(
                init_snapshot,
                non_answer_lines=saved_lines,
                non_answer_text_sha=_sha256_canonical(saved_lines),
                suggestions_by_id=restored_sugs,
                suggestions_sha=_sha256_canonical(
                    [{"id": sid, "deleted": s.deleted_text, "inserted": s.inserted_text} for sid, s in sorted(restored_sugs.items())]
                ),
            )
            if (
                overwritten_lines
                or init_snapshot.non_answer_text_sha != emitted_baseline.non_answer_text_sha
                or init_snapshot.suggestions_sha != emitted_baseline.suggestions_sha
            ):
                # An agent editing last doesn't mean the user changed nothing before it, so the last editor is not checked.
                prose_dirty = True
                last_human_change_at = startup_now

        # Reconcile answers present in the live doc against persisted emitted_answers so
        # answers typed before a restart / --once exit are never silently swallowed.
        live_keys = {a.key for a in init_snapshot.answers}
        saved_pending = saved.get("pending_answers") or {}
        for stale_key in [k for k in emitted_answers if k not in live_keys]:
            emitted_answers.pop(stale_key, None)
        for ans in init_snapshot.answers:
            if not ans.text:
                emitted_answers.pop(ans.key, None)
                continue
            prev_emitted = emitted_answers.get(ans.key, "")
            if ans.text != prev_emitted:
                known = saved_pending.get(ans.key) or {}
                pending_answers[ans.key] = PendingAnswer(
                    key=ans.key,
                    item_title=ans.item_title,
                    index=ans.index,
                    text=ans.text,
                    started_at=startup_now,
                    last_changed_at=startup_now,
                    updated=bool(prev_emitted),
                    previous_answer=prev_emitted or None,
                    coalesced_with_agent_edit=bool(known["coalesced_with_agent_edit"])
                    if known.get("text") == ans.text
                    else agent_direct_edits.is_open(startup_now),
                )
                last_human_change_at = startup_now

        emitted_on_startup = _process_comments(init_comments, init_snapshot)
        emitted_on_startup = _process_suggestion_replies(init_snapshot) or emitted_on_startup
    else:
        tracked_comments, max_comment_mod = _seed_tracked_comments(init_comments)
        comment_watermark = max_comment_mod or _utc_now_iso()
        emitted_answers = {a.key: a.text for a in init_snapshot.answers if a.text}

    _save_watch_state(
        state_file,
        doc_id=doc_id,
        emitted_answers=emitted_answers,
        answer_body_shas=answer_body_shas,
        tracked_comments=tracked_comments,
        comment_watermark=comment_watermark,
        emitted_baseline=emitted_baseline,
        known_suggestion_replies=known_suggestion_replies,
        overwritten_lines=overwritten_lines,
        pending_answers=pending_answers,
    )
    forget_agent_edits(agent_edits)
    if emitted_on_startup and once:
        return 0

    consecutive_errors = 0

    def _handle_tick_error(exc: Exception, phase: str) -> int | None:
        nonlocal consecutive_errors
        consecutive_errors += 1
        err_text = _one_line(exc)
        if consecutive_errors >= max_errors:
            msg = f"{consecutive_errors} ticks in a row failed ({phase}); stopping. Last error: {err_text}"
            _log_err(f"human-edits-watch {msg}")
            _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
            return 1
        _log_err(f"human-edits-watch transient error ({consecutive_errors}/{max_errors}, {phase}): {err_text}")
        return None

    while True:
        sleep(interval)
        tick_now = now()
        emitted_this_tick = False
        state_changed = False

        try:
            meta = probe_version()
            delta_comments = list_comments(comment_watermark)
            agent_edits = load_agent_edits(state_file)
        except READ_ERRORS as exc:
            rc = _handle_tick_error(exc, "probe")
            if rc is not None:
                return rc
            continue

        # 2. Comments and replies settle immediately when submitted by a non-agent account.
        if delta_comments:
            if _process_comments(delta_comments, last_read):
                emitted_this_tick = True
            state_changed = True

        # 3. Check Drive file version bump. Read on every version change so every Answer:
        # gets its own change timestamp and no concurrent human+agent edit can be lost.
        curr_version = meta.get("version")
        modifier = meta.get("last_modifying_user") if isinstance(meta.get("last_modifying_user"), dict) else {}
        is_new_version = curr_version is not None and curr_version != last_version
        is_near_agent_write = agent_writes.is_open(tick_now)
        is_near_agent_direct_edit = agent_direct_edits.is_open(tick_now)
        # An agent's version may hold a person's edit too. Around a write by nn-gdocs it doesn't count as the agent's alone, because the kept edits say
        # what the agent's part is.
        candidate_clean_agent = (
            is_new_version and ignored_accounts.matches(modifier) and _version_delta(last_version, curr_version) == 1 and not is_near_agent_write
        )
        if is_new_version or agent_edits:
            try:
                raw_doc = read_raw_doc()
                is_clean_agent = False
                if candidate_clean_agent:
                    after_meta = probe_version()
                    after_version = after_meta.get("version")
                    after_modifier = after_meta.get("last_modifying_user") if isinstance(after_meta.get("last_modifying_user"), dict) else {}
                    if after_version == curr_version and ignored_accounts.matches(after_modifier):
                        is_clean_agent = True
                    elif after_modifier:
                        # Do NOT advance curr_version to after_version: raw_doc may have been read
                        # before after_version landed, so keeping curr_version forces the next tick
                        # to re-read after_version cleanly instead of losing edits between read and probe.
                        modifier = after_modifier
                current = parse_doc_snapshot(
                    raw_doc,
                    comments=list(all_known_comments.values()),
                    tab_id=tab_id,
                    tab_id_only=tab_id_only,
                )
            except READ_ERRORS as exc:
                # Do NOT advance last_version on failure; next tick retries cleanly.
                rc = _handle_tick_error(exc, "read")
                if rc is not None:
                    return rc
                continue

            if _process_suggestion_replies(current):
                emitted_this_tick = True
            _reconcile_title_renames(answer_body_shas, current.answers, emitted_answers, pending_answers, recent_human_answer_activity)
            prev_read_answers = {a.key: a.text for a in last_read.answers}
            if agent_edits:
                baseline_lines, overwritten = take_over_agent_lines(emitted_baseline.non_answer_lines, agent_edits, watched_tab_id)
                overwritten_lines += overwritten
                emitted_baseline = replace(emitted_baseline, non_answer_lines=baseline_lines, non_answer_text_sha=_sha256_canonical(baseline_lines))
                # If the last of them led to the doc as it was read, and nobody else changed it, they are a clean agent bump of any number of versions.
                is_clean_agent = (
                    list(agent_edits.values())[-1]["revision_after"] == current.revision_id
                    and take_over_agent_lines(last_read.non_answer_lines, agent_edits, watched_tab_id) == (current.non_answer_lines, [])
                    and all(not a.text or a.text == prev_read_answers.get(a.key) for a in current.answers)
                    and all(
                        ignored_accounts.matches(sug.author) or ((known := last_read.suggestions_by_id.get(sid)) and sug.has_same_text(known))
                        for sid, sug in current.suggestions_by_id.items()
                    )
                )
                if overwritten:
                    prose_dirty = True
                    last_human_change_at = tick_now

            if is_clean_agent:
                # Agent-attributed bump: silently absorb non-answer prose, item additions/deletions,
                # and blank Answer: lines, but NEVER swallow a new or changed non-empty Answer: line
                # into emitted_answers (live Drive coalesces rapid human+agent edits within ~15-30s
                # into a single +1 version bump attributed to the agent).
                # The same bump can hold a person's suggestion, which names its own author. One without an author may be a person's.
                for sid, sug in current.suggestions_by_id.items():
                    known = last_read.suggestions_by_id.get(sid)
                    if not ignored_accounts.matches(sug.author) and not (known and sug.has_same_text(known)):
                        prose_dirty = True
                        last_human_change_at = tick_now
                if not prose_dirty:
                    emitted_baseline = current
                else:
                    adjusted_lines = emitted_baseline.non_answer_lines  # with kept edits, these are taken over already
                    if not agent_edits:
                        adjusted_lines, overwritten = take_over_changes_between(adjusted_lines, last_read.non_answer_lines, current.non_answer_lines)
                        overwritten_lines += overwritten
                    adjusted_sugs = dict(emitted_baseline.suggestions_by_id)
                    for sid, sug in current.suggestions_by_id.items():
                        if ignored_accounts.matches(sug.author):
                            adjusted_sugs[sid] = sug
                    emitted_baseline = replace(
                        emitted_baseline,
                        non_answer_lines=adjusted_lines,
                        non_answer_text_sha=_sha256_canonical(adjusted_lines),
                        suggestions_by_id=adjusted_sugs,
                        suggestions_sha=_sha256_canonical(
                            [{"id": sid, "deleted": s.deleted_text, "inserted": s.inserted_text} for sid, s in sorted(adjusted_sugs.items())]
                        ),
                    )
                active_keys = {a.key for a in current.answers}
                for dead_key in [k for k in pending_answers if k not in active_keys]:
                    del pending_answers[dead_key]
                for dead_key in [k for k in emitted_answers if k not in active_keys]:
                    del emitted_answers[dead_key]
                for ans in current.answers:
                    if not ans.text:
                        pending_answers.pop(ans.key, None)
                        emitted_answers.pop(ans.key, None)
                        continue
                    prev_emitted = emitted_answers.get(ans.key, "")
                    if ans.text == prev_emitted:
                        pending_answers.pop(ans.key, None)
                        continue
                    existing = pending_answers.get(ans.key)
                    if existing is None:
                        if ans.text != prev_read_answers.get(ans.key, ""):
                            pending_answers[ans.key] = PendingAnswer(
                                key=ans.key,
                                item_title=ans.item_title,
                                index=ans.index,
                                text=ans.text,
                                started_at=tick_now,
                                last_changed_at=tick_now,
                                updated=bool(prev_emitted),
                                previous_answer=prev_emitted or None,
                                coalesced_with_agent_edit=True,
                            )
                            last_human_change_at = tick_now
                    else:
                        existing.index = ans.index
                        existing.item_title = ans.item_title
                        if existing.text != ans.text:
                            existing.text = ans.text
                            existing.last_changed_at = tick_now
                            existing.coalesced_with_agent_edit = True
                            last_human_change_at = tick_now
            else:
                # Human edit, or multi-edit / concurrent window where a human may have edited.
                # Without a new version, Drive still names the editor of the last one, who needn't have made this change.
                is_mixed_agent_modifier = not is_new_version or ignored_accounts.matches(modifier)
                is_answer_near_agent_edit = is_mixed_agent_modifier or is_near_agent_direct_edit  # Drive may name the agent only later
                if agent_edits or current.text_sha != last_read.text_sha or current.suggestions_sha != last_read.suggestions_sha:
                    last_human_change_at = tick_now
                # A text event names an editor only if they alone changed the text it reports: filling in an Answer: line
                # claims no other lines, and lines an agent may have written have no known author.
                if current.non_answer_text_sha != last_read.non_answer_text_sha or current.suggestions_sha != last_read.suggestions_sha:
                    label = None if is_mixed_agent_modifier else _author_label(modifier)
                    last_human_author = label if not prose_dirty or label == last_human_author else None

                current_keys = {a.key for a in current.answers}
                for gone_key in [k for k in pending_answers if k not in current_keys]:
                    del pending_answers[gone_key]
                for gone_key in [k for k in emitted_answers if k not in current_keys]:
                    del emitted_answers[gone_key]

                for ans in current.answers:
                    if not ans.text:
                        # Retracted/cleared answer: forget prior emission so retyping re-emits.
                        pending_answers.pop(ans.key, None)
                        emitted_answers.pop(ans.key, None)
                        continue
                    prev_emitted = emitted_answers.get(ans.key, "")
                    if ans.text == prev_emitted:
                        pending_answers.pop(ans.key, None)
                        continue
                    existing = pending_answers.get(ans.key)
                    if existing is None:
                        pending_answers[ans.key] = PendingAnswer(
                            key=ans.key,
                            item_title=ans.item_title,
                            index=ans.index,
                            text=ans.text,
                            started_at=tick_now,
                            last_changed_at=tick_now,
                            updated=bool(prev_emitted),
                            previous_answer=prev_emitted or None,
                            coalesced_with_agent_edit=is_answer_near_agent_edit,
                        )
                    else:
                        existing.index = ans.index
                        existing.item_title = ans.item_title
                        if existing.text != ans.text:
                            existing.text = ans.text
                            existing.last_changed_at = tick_now
                            if is_answer_near_agent_edit:
                                existing.coalesced_with_agent_edit = True

                if current.non_answer_text_sha != emitted_baseline.non_answer_text_sha or current.suggestions_sha != emitted_baseline.suggestions_sha:
                    prose_dirty = True

            last_read = current
            answer_body_shas = {a.key: a.body_sha for a in current.answers}
            last_version = curr_version
            state_changed = True

        # Reset error counter ONLY after the entire tick's I/O succeeded.
        consecutive_errors = 0

        # 4. After quiet_seconds since the last human edit, flush non-answer prose & suggestions.
        if prose_dirty and last_human_change_at is not None and (tick_now - last_human_change_at) >= quiet_seconds:
            if last_read.suggestions_sha != emitted_baseline.suggestions_sha:
                for sid, sug in last_read.suggestions_by_id.items():
                    prev_sug = emitted_baseline.suggestions_by_id.get(sid)
                    if prev_sug and sug.has_same_text(prev_sug):
                        continue
                    if ignored_accounts.matches(sug.author):
                        continue
                    _emit(
                        {
                            "kind": "suggestion",
                            "document_id": doc_id,
                            "settled": True,
                            "updated": prev_sug is not None,
                            "suggestion_id": sid,
                            "author": _author_label(sug.author) or last_human_author,
                            "deleted_text": sug.deleted_text,
                            "inserted_text": sug.inserted_text,
                            "suggestions_sha": last_read.suggestions_sha,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_this_tick = True

            if overwritten_lines or last_read.non_answer_text_sha != emitted_baseline.non_answer_text_sha:
                changed_lines = _diff_non_answer_lines(emitted_baseline.non_answer_lines, last_read.non_answer_lines, overwritten_lines)
                if changed_lines:
                    _emit(
                        {
                            "kind": "text",
                            "document_id": doc_id,
                            "settled": True,
                            "author": last_human_author or "unknown",
                            "text_sha": last_read.text_sha,
                            "changed_lines": changed_lines,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_this_tick = True

            emitted_baseline = last_read
            overwritten_lines = []
            prose_dirty = False
            # The next window names its own editor; never carry this one's over.
            last_human_author = None
            state_changed = True

        # 5. Evaluate the user's settled rule on all pending answers.
        if pending_answers:
            doc_quiet_for_settle = (last_human_change_at is not None) and ((tick_now - last_human_change_at) >= settle_seconds)
            ordered_pending = sorted(pending_answers.values(), key=lambda p: p.index)
            current_index_by_key = {a.key: a.index for a in last_read.answers}
            to_settle: list[tuple[PendingAnswer, str]] = []
            for p in ordered_pending:
                # Settle via later_answer ONLY if a later answer changed strictly AFTER p stopped changing.
                has_later_pending = any(other.index > p.index and other.last_changed_at > p.last_changed_at for other in ordered_pending)
                has_later_recent = any(current_index_by_key.get(k, -1) > p.index and ts > p.last_changed_at for k, ts in recent_human_answer_activity.items())
                if has_later_pending or has_later_recent:
                    to_settle.append((p, "later_answer"))
                elif doc_quiet_for_settle:
                    to_settle.append((p, "quiet_timeout"))
                elif include_unsettled and (tick_now - p.last_changed_at) >= quiet_seconds and p.text != p.last_unsettled_emitted_text:
                    ev: dict[str, Any] = {
                        "kind": "answer",
                        "document_id": doc_id,
                        "item_title": p.item_title,
                        "answer": p.text,
                        "settled": False,
                        "text_sha": last_read.text_sha,
                        "timestamp_utc": _utc_now_iso(),
                    }
                    if p.updated:
                        ev["updated"] = True
                        ev["previous_answer"] = p.previous_answer
                    if p.coalesced_with_agent_edit:
                        ev["coalesced_with_agent_edit"] = True
                    _emit(ev)
                    p.last_unsettled_emitted_text = p.text
                    emitted_this_tick = True

            for p, reason in to_settle:
                ev = {
                    "kind": "answer",
                    "document_id": doc_id,
                    "item_title": p.item_title,
                    "answer": p.text,
                    "settled": True,
                    "settle_reason": reason,
                    "text_sha": last_read.text_sha,
                    "timestamp_utc": _utc_now_iso(),
                }
                if p.updated:
                    ev["updated"] = True
                    ev["previous_answer"] = p.previous_answer
                if p.coalesced_with_agent_edit:
                    ev["coalesced_with_agent_edit"] = True
                _emit(ev)
                emitted_answers[p.key] = p.text
                recent_human_answer_activity[p.key] = p.last_changed_at
                pending_answers.pop(p.key, None)
                emitted_this_tick = True
                state_changed = True

        if state_changed:
            _save_watch_state(
                state_file,
                doc_id=doc_id,
                emitted_answers=emitted_answers,
                answer_body_shas=answer_body_shas,
                tracked_comments=tracked_comments,
                comment_watermark=comment_watermark,
                emitted_baseline=emitted_baseline,
                known_suggestion_replies=known_suggestion_replies,
                overwritten_lines=overwritten_lines,
                pending_answers=pending_answers,
            )
            forget_agent_edits(agent_edits)

        if emitted_this_tick and once:
            return 0


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
