"""Resolve Google Docs comment threads that are finished: the user's that meet all four safety conditions, and any on text that is gone.

Plain code; only --tell_owners and --tell_decisions use a model, to deliver their messages. Scans Google Docs inside the configured NN Drive folder in
deterministic order, always skipping the read-only manifesto by configured doc ID
(and title). Dry-run is the default; pass ``--apply`` to resolve threads.
doc_change_watcher runs it on each doc soon after an edit, and a daily timer on all docs.

A thread whose text is gone from the doc (nn-gdocs's text_gone) is resolved as soon as its last post is an agent's and asks nothing: it has
no question mark and doesn't start with Question. The user or an agent may have started it. Resolving can be undone, so it is safe minutes
after an edit; dead_thread_sweep deletes agents' resolved threads a day later. If the last post does ask something, the thread stays open and is listed in questions_on_gone_text; --tell_owners tells the doc's owner.

A thread of the user's is also resolved 48 hours after the user accepted the last of the suggestions that nn-gdocs notes as its answer
(threads_answered_by_suggestions.py), whoever has the last word, unless an agent asks or defers something there.

Otherwise it touches ONLY OPEN threads started by a configured human user where ALL 4 conditions hold:
  1. The final reply is an agent reply (not a REOPEN/system action, not deleted) whose
     stripped text starts with case-sensitive "Done" or "Suggested" followed by word
     boundary/punctuation. A "Suggested" reply must name at least one suggest.<id>, so
     condition 2 can verify that the suggestion it points to was accepted.
  2. Every suggest.<id> named in agent replies since the last human post exists in
     suggestion_threads with status == ACCEPTED (and not in pending inline suggestions),
     AND the tool fails closed if any remaining text after stripping those IDs still
     mentions a suggestion in prose.
  3. No human reply, REOPEN, or post-Done edit of the head comment or a human reply
     occurred after that agent Done or Suggested reply.
  4. At least 48 hours have elapsed since max(last_agent_reply.createTime,
     latest named suggestion ACCEPT reply createTime).

Apply mode resolves each thread with nn_gdocs.comment_thread_sweep_resolve, which reads the thread again and refuses one whose
status or last reply no longer fits (it doesn't look for later edits of other posts), posts an audit reply stamped with the local time, and caps closes per run at --max-close (default 20).

The result also lists the user's threads that nobody has answered (unanswered_comments.py). ``--tell_owners`` sends them to the docs' owners, and starts an owner that is parked; without --apply it only lists who would be told.
``--tell_decisions`` tells the owners, and the agents that nn-gdocs notes for a doc because they suggested or asked something there, what the user decided on agents'
suggestions and what they wrote (user_edits.py), and removes those notes when no agent waits any more (notified_agents_entry.py).

Run via:
    uv run python -m nn.pinfo.docs_system.comment_thread_sweep
    uv run comment-thread-sweep --apply
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_gdocs_run__common import NN_GDOCS_TIMEOUT_S, NnGdocsError, find_nn_gdocs, run_nn_gdocs
from nn.pinfo.docs_system.comment_thread_sweep.docs_in_folder import list_docs_in_folder, load_docs_in_folder
from nn.pinfo.docs_system.comment_thread_sweep.notified_agents_entry import (
    ASKS_RE,
    SweepError,
    has_open_item_by_agent,
    read_idle_since,
    remove_finished_entries,
    update_idle_since,
    write_idle_since,
)
from nn.pinfo.docs_system.comment_thread_sweep.threads_answered_by_suggestions import find_acceptance_time, may_close_after_acceptance
from nn.pinfo.docs_system.comment_thread_sweep.unanswered_comments import (
    build_question_on_gone_text,
    find_unanswered_threads,
    tell_owners_of_unanswered_threads,
)
from nn.pinfo.docs_system.comment_thread_sweep.user_edits import find_user_edits, read_told, tell_user_edits

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "nedsnodes" / "comment-thread-sweep.json"
DEFAULT_UNANSWERED_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "comment_thread_sweep" / "unanswered_told.json"
DEFAULT_DECISIONS_STATE_PATH = DEFAULT_UNANSWERED_STATE_PATH.with_name("decisions_told.json")
DEFAULT_NOTIFIED_STATE_PATH = DEFAULT_UNANSWERED_STATE_PATH.with_name("notified_idle_since.json")
DEFAULT_KEPT_LISTS = DEFAULT_UNANSWERED_STATE_PATH.with_name("folder_docs")
DEFAULT_MIN_AGE_HOURS = 48.0
DEFAULT_MAX_CLOSE = 20
_ALWAYS_SKIP_TITLES = frozenset({"what is nedsnodes (nn)"})
_TOOL_NAME = "comment_thread_sweep"
_EXIT_CODES = {"swept": 0, "not_found": 1}
# nn-gdocs refuses to resolve the user's threads; the user approved this sweep doing it (2026-12-08), through this module alone.
_RESOLVE_COMMAND = "comment_thread_sweep_resolve"
AUDIT_REPLY_PREFIX = "Auto-resolved by comment-thread-sweep"  # the resolve module refuses any other
ASKS_ON_GONE_TEXT = "last_post_asks_something"
_RESOLVE_MODULE = "nn_gdocs.comment_thread_sweep_resolve"

_STATUS_PREFIX_RE = re.compile(r"^(Done|Suggested)(?:\b|[:.\-—\s])")
_SUGGESTION_ID_RE = re.compile(r"\bsuggest\.[A-Za-z0-9_-]+\b")
_PROSE_SUGGESTION_RE = re.compile(r"\bsuggest(?:ed|ion|ions)\b", re.IGNORECASE)

GdocsRunner = Callable[[list[str]], Any]


class SweepNotFoundError(Exception):
    """A specifically requested target (--doc) was not found in the folder (exit 1)."""


@dataclass(frozen=True)
class SweepConfig:
    folder_id: str
    manifesto_doc_id: str
    human_user_ids: frozenset[str]
    agent_user_handles: dict[str, str]
    skip_doc_ids: frozenset[str] = field(default_factory=frozenset)
    skip_doc_titles: frozenset[str] = field(default_factory=frozenset)

    @property
    def agent_user_ids(self) -> frozenset[str]:
        return frozenset(self.agent_user_handles)


def resolve_nn_gdocs_bin(explicit: str | None = None) -> str:
    try:
        return find_nn_gdocs(explicit)
    except NnGdocsError as exc:
        raise SweepError(str(exc)) from exc


def load_sweep_config(
    path: Path,
    *,
    folder_override: str | None = None,
) -> SweepConfig:
    """Load the local comment-thread-sweep config."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise SweepError(f"Cannot read config file {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SweepError(f"Config file {path} is not valid JSON: {exc}") from exc

    folder_id = folder_override or raw.get("folder_id") or os.environ.get("NN_GDOCS_DEFAULT_FOLDER")
    if not folder_id:
        raise SweepError("No Drive folder_id configured; set folder_id in config or pass --folder.")
    missing = [name for name in ("manifesto_doc_id", "human_user_ids", "agent_user_ids") if not raw.get(name)]
    if missing:
        raise SweepError(f"Config file {path} lacks {', '.join(missing)}.")

    return SweepConfig(
        folder_id=folder_id,
        manifesto_doc_id=raw["manifesto_doc_id"],
        human_user_ids=frozenset(raw["human_user_ids"]),
        agent_user_handles=raw["agent_user_ids"],
        skip_doc_ids=frozenset(raw.get("skip_doc_ids", ())) | {raw["manifesto_doc_id"]},
        skip_doc_titles=frozenset(title.casefold() for title in raw.get("skip_doc_titles", ())) | _ALWAYS_SKIP_TITLES,
    )


def make_gdocs_runner(nn_gdocs_bin: str, account: str | None = None) -> GdocsRunner:
    """Create a runner that takes the arguments of an nn-gdocs command, or of _RESOLVE_COMMAND, and returns the JSON object it printed."""

    def _run(args: list[str]) -> dict[str, Any]:
        if args[0] == _RESOLVE_COMMAND:
            return _run_resolve_module(nn_gdocs_bin, account, args[1:])
        try:
            return run_nn_gdocs(args, account=account, nn_gdocs=nn_gdocs_bin)
        except NnGdocsError as exc:
            raise SweepError(str(exc), nn_gdocs_exit_code=exc.exit_code) from exc

    return _run


def _run_resolve_module(nn_gdocs_bin: str, account: str | None, args: list[str]) -> dict[str, Any]:
    """Run _RESOLVE_MODULE, which isn't an nn-gdocs command, with the python beside the nn-gdocs binary."""
    python = Path(shutil.which(nn_gdocs_bin) or nn_gdocs_bin).resolve().with_name("python")
    command = [str(python), "-m", _RESOLVE_MODULE, *args, *([] if account is None else ["--account", account])]
    try:
        done = subprocess.run(command, check=False, capture_output=True, text=True, timeout=NN_GDOCS_TIMEOUT_S)
    except OSError as exc:
        raise SweepError(f"Failed to run {python}: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise SweepError(
            f"{_RESOLVE_COMMAND} timed out after {NN_GDOCS_TIMEOUT_S:g}s — the reply/resolve "
            "may have already applied; run dry-run to check the thread before retrying."
        ) from exc
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise SweepError(f"{_RESOLVE_COMMAND} {args[0]} failed: {lines[-1] if lines else f'exit code {done.returncode}'}")
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError as exc:
        raise SweepError(f"{_RESOLVE_COMMAND} {args[0]} returned invalid JSON: {exc}") from exc


def format_wall_timestamp(dt: datetime) -> str:
    return f"{dt.astimezone():%Y-%m-%d %H:%M %Z}"


def _preview(text: Any, limit: int = 120) -> str:
    collapsed = " ".join(str(text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


def _author_user_id(post: dict[str, Any]) -> str:
    author = post.get("author")
    if not isinstance(author, dict):
        return ""
    return str(author.get("user") or "").strip()


def _format_audit_reply(
    *,
    run_now: datetime,
    agent_handle: str,
    last_reply_dt: datetime,
    status_word: str,
    suggestion_count: int,
    age_hours: float,
    min_age_hours: float,
) -> str:
    run_ts = format_wall_timestamp(run_now)
    reply_ts = format_wall_timestamp(last_reply_dt)
    suggestion_clause = f"all suggestions that the agents named are accepted ({suggestion_count})" if suggestion_count else "no suggestions named"
    return (
        f"{AUDIT_REPLY_PREFIX} ({run_ts}): last agent reply "
        f"({agent_handle}, {reply_ts}) starts with {status_word}, {suggestion_clause}, "
        f"no human reply since, and {age_hours:.1f}h elapsed (>= {min_age_hours:g}h). "
        "Reopen anytime if anything still needs attention."
    )


def _sorted_posts(comment: dict[str, Any]) -> list[dict[str, Any]]:
    """The first post, then the replies in the order they were written."""
    replies = sorted(comment.get("replies") or [], key=lambda reply: (datetime.fromisoformat(reply["createTime"]), str(reply.get("postId") or "")))
    return [comment.get("headPost") or {}, *replies]


def _why_open_on_gone_text(comment: dict[str, Any], config: SweepConfig) -> str | None:
    """Why a thread whose text is gone must stay open, or None if it is finished."""
    posts = _sorted_posts(comment)
    last = posts[-1]
    if last.get("deleted") is True or last.get("commentAction", "NO_COMMENT_ACTION_CHANGE") != "NO_COMMENT_ACTION_CHANGE":
        return "last_post_deleted_or_changed_the_state"
    if _author_user_id(last) not in config.agent_user_ids:
        return "last_post_not_by_an_agent"
    written = datetime.fromisoformat(last["createTime"])
    if any(
        _author_user_id(post) not in config.agent_user_ids and post.get("updateTime") and datetime.fromisoformat(post["updateTime"]) > written for post in posts
    ):
        return "edited_after_the_last_post"
    if ASKS_RE.match(str(last.get("content") or "")):
        return ASKS_ON_GONE_TEXT  # before the next reason, because the doc's owner is told of the question
    return "answering_suggestion_still_pending" if (comment.get("answered_by") or {}).get("state") == "pending" else None


def _evaluate_thread_on_gone_text(doc_id: str, doc_title: str, comment: dict[str, Any], config: SweepConfig, now: datetime) -> tuple[str, dict[str, Any]]:
    """Like evaluate_thread, for an open thread of the user's or an agent's whose text is gone from the doc."""
    posts = _sorted_posts(comment)
    record = {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "comment_id": str(comment.get("commentId") or ""),
        "quote_preview": _preview(comment.get("plainTextQuote")),
    }
    if why := _why_open_on_gone_text(comment, config):
        return "skipped", {**record, "skip_reasons": [why]}
    last = posts[-1]
    written = datetime.fromisoformat(last["createTime"])
    agent = config.agent_user_handles[_author_user_id(last)]
    return "eligible", {
        **record,
        "head_preview": _preview(posts[0].get("content")),
        "last_agent_author": agent,
        "last_reply_post_id": str(last.get("postId") or "") if len(posts) > 1 else None,
        "last_reply_time": last["createTime"],
        "last_reply_preview": _preview(last.get("content")),
        "named_suggestions": [],
        "age_hours": round((now - written).total_seconds() / 3600.0, 2),
        "qualified_by": "text_gone",
        "audit_reply": f"{AUDIT_REPLY_PREFIX} ({format_wall_timestamp(now)}): the text this comment was on is gone from the doc, and the last post "
        f"({agent}, {format_wall_timestamp(written)}) asks nothing. Reopen anytime if anything still needs attention.",
    }


def _evaluate_answered_thread(
    doc_id: str, doc_title: str, comment: dict[str, Any], accepted_at: datetime | None, config: SweepConfig, now: datetime, min_age_hours: float
) -> dict[str, Any] | None:
    """The record of an open thread of the user's that is finished because the user accepted the suggestions that answer it, else None."""
    posts = _sorted_posts(comment)
    last = posts[-1]
    agent = config.agent_user_handles.get(_author_user_id(last))
    if accepted_at is None or not may_close_after_acceptance(posts, config.agent_user_ids):
        return None
    age_hours = (now - accepted_at).total_seconds() / 3600.0
    if age_hours < min_age_hours:
        return None
    return {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "comment_id": str(comment.get("commentId") or ""),
        "quote_preview": _preview(comment.get("plainTextQuote")),
        "head_preview": _preview(posts[0].get("content")),
        "last_agent_author": agent,
        "last_reply_post_id": str(last.get("postId") or "") if len(posts) > 1 else None,
        "last_reply_time": last["createTime"],
        "last_reply_preview": _preview(last.get("content")),
        "named_suggestions": comment["answered_by"]["suggestion_ids"],
        "age_hours": round(age_hours, 2),
        "qualified_by": "accepted_answer",
        "audit_reply": f"{AUDIT_REPLY_PREFIX} ({format_wall_timestamp(now)}): what an agent suggested as the answer to this comment was accepted "
        f"({format_wall_timestamp(accepted_at)}), {age_hours:.1f}h ago (>= {min_age_hours:g}h). Reopen anytime if anything still needs attention.",
    }


def evaluate_thread(
    *,
    doc_id: str,
    doc_title: str,
    comment: dict[str, Any],
    suggestion_threads_by_id: dict[str, dict[str, Any]],
    pending_inline_suggestion_ids: set[str],
    config: SweepConfig,
    now: datetime,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
) -> tuple[str, dict[str, Any]]:
    """Evaluate a single OPEN comment thread.

    Returns ``(kind, record)`` where ``kind`` is:
      - ``"ignore"``: resolved thread, or agent-authored thread whose text is still there (out of scope)
      - ``"eligible"``: human thread meeting all 4 conditions or answered by accepted suggestions, or a finished thread whose text is gone
      - ``"skipped"``: human (or unknown-author) open thread failing one or more conditions, or an agent's unfinished thread whose text is gone
    """
    if comment.get("status") != "OPEN":
        return "ignore", {}

    head_post = comment.get("headPost") if isinstance(comment.get("headPost"), dict) else {}
    head_user = _author_user_id(head_post)
    comment_id = str(comment.get("commentId") or "").strip()
    quote_preview = _preview(comment.get("plainTextQuote"))

    text_gone = comment.get("text_gone") is True
    if head_user in config.agent_user_ids:
        return _evaluate_thread_on_gone_text(doc_id, doc_title, comment, config, now) if text_gone else ("ignore", {})

    if head_user not in config.human_user_ids:
        return (
            "skipped",
            {
                "doc_id": doc_id,
                "doc_title": doc_title,
                "comment_id": comment_id,
                "quote_preview": quote_preview,
                "skip_reasons": ["unknown_head_author"],
            },
        )

    accepted_at = find_acceptance_time(comment, suggestion_threads_by_id)
    if record := _evaluate_answered_thread(doc_id, doc_title, comment, accepted_at, config, now, min_age_hours):
        return "eligible", record

    raw_replies = comment.get("replies")
    replies = [r for r in raw_replies if isinstance(r, dict)] if isinstance(raw_replies, list) else []
    if not replies:
        return (
            "skipped",
            {
                "doc_id": doc_id,
                "doc_title": doc_title,
                "comment_id": comment_id,
                "quote_preview": quote_preview,
                "skip_reasons": ["no_replies"],
            },
        )

    parsed_replies = sorted(
        ((datetime.fromisoformat(reply["createTime"]), str(reply.get("postId") or ""), reply) for reply in replies), key=lambda item: item[:2]
    )

    last_reply_dt, last_reply_post_id, last_reply = parsed_replies[-1]
    last_author = _author_user_id(last_reply)
    last_action = str(last_reply.get("commentAction") or "NO_COMMENT_ACTION_CHANGE")
    last_content = str(last_reply.get("content") or "").strip()

    reasons: list[str] = []

    # Head comment or any human reply edited strictly after the final status reply fails closed.
    # (Google Docs sets headPost.updateTime == latest reply createTime when a reply is posted,
    # so only strictly greater updateTime indicates a subsequent edit.)
    def edited_since(post: dict[str, Any]) -> bool:
        return bool(post.get("updateTime")) and datetime.fromisoformat(post["updateTime"]) > last_reply_dt

    if edited_since(head_post):
        reasons.append("head_edited_after_done")
    if any(_author_user_id(reply) in config.human_user_ids and edited_since(reply) for _dt, _pid, reply in parsed_replies[:-1]):
        reasons.append("human_reply_edited_after_done")

    # Condition 1 + Condition 3: final entry must be an agent comment post (not human, not REOPEN,
    # not unknown) starting with case-sensitive Done or Suggested.
    if last_action != "NO_COMMENT_ACTION_CHANGE":
        reasons.append(f"last_reply_action:{last_action}")

    if last_author in config.human_user_ids:
        reasons.append("last_reply_is_human")
    elif last_author not in config.agent_user_ids:
        reasons.append("last_reply_unknown_author")
    status_match = _STATUS_PREFIX_RE.match(last_content)
    if last_author in config.agent_user_ids and status_match is None:
        reasons.append("last_reply_not_done_or_suggested")
    status_word = status_match.group(1) if status_match else ""

    # Condition 2: inspect all agent replies since the last human post in this thread.
    last_human_idx = -1
    for idx, (_dt, _pid, reply) in enumerate(parsed_replies):
        if _author_user_id(reply) in config.human_user_ids:
            last_human_idx = idx
    agent_tail_texts = [
        str(reply.get("content") or "")
        for _dt, _pid, reply in parsed_replies[last_human_idx + 1 :]
        if _author_user_id(reply) in config.agent_user_ids and reply.get("deleted") is not True
    ]
    named_suggestions: list[str] = []
    seen_sids: set[str] = set()
    for text in agent_tail_texts:
        for sid in _SUGGESTION_ID_RE.findall(text):
            if sid not in seen_sids:
                seen_sids.add(sid)
                named_suggestions.append(sid)

    accept_dts: list[datetime] = []
    for sid in named_suggestions:
        if sid in pending_inline_suggestion_ids:
            reasons.append(f"named_suggestion_still_pending_inline:{sid}")
            continue
        sthread = suggestion_threads_by_id.get(sid)
        if sthread is None:
            reasons.append(f"named_suggestion_not_found:{sid}")
            continue
        status = str(sthread.get("status") or "UNKNOWN")
        if status != "ACCEPTED":
            reasons.append(f"named_suggestion_not_accepted:{sid}:{status}")
            continue
        s_replies = sthread.get("replies") if isinstance(sthread.get("replies"), list) else []
        accept_dts += [datetime.fromisoformat(reply["createTime"]) for reply in s_replies if reply.get("suggestionAction") == "ACCEPT"]

    if (comment.get("answered_by") or {}).get("state") == "pending":
        reasons.append("answering_suggestion_still_pending")
    if accepted_at:
        accept_dts.append(accepted_at)

    if status_word == "Suggested" and not named_suggestions:
        reasons.append("suggested_reply_names_no_suggestion")

    # Always run prose-mention check on the text remaining AFTER removing named suggest.<id> tokens,
    # so "Done: suggest.x accepted; I also left a suggestion on para 3" fails closed. A leading
    # status word is stripped only from a reply that names a suggest.<id>, so "Suggested: suggest.x"
    # passes while an unindexed "Suggested. Left an edit." anywhere in the tail still fails closed.
    def _prose_after_ids(text: str) -> str:
        if _SUGGESTION_ID_RE.search(text):
            text = _STATUS_PREFIX_RE.sub("", text.strip(), count=1)
        return _SUGGESTION_ID_RE.sub("", text)

    if any(_PROSE_SUGGESTION_RE.search(_prose_after_ids(text)) for text in agent_tail_texts):
        reasons.append("unverifiable_suggestion_mention")

    # Condition 4: at least min_age_hours elapsed since anchor_time.
    anchor_dt = max([last_reply_dt, *accept_dts])
    age_hours = (now - anchor_dt).total_seconds() / 3600.0
    if age_hours < min_age_hours:
        reasons.append(f"too_recent:{age_hours:.1f}h<{min_age_hours:g}h")

    if reasons and text_gone and _why_open_on_gone_text(comment, config) is None:
        return _evaluate_thread_on_gone_text(doc_id, doc_title, comment, config, now)
    if reasons:
        return (
            "skipped",
            {
                "doc_id": doc_id,
                "doc_title": doc_title,
                "comment_id": comment_id,
                "quote_preview": quote_preview,
                "skip_reasons": reasons,
            },
        )

    agent_handle = config.agent_user_handles[last_author]
    audit_reply = _format_audit_reply(
        run_now=now,
        agent_handle=agent_handle,
        last_reply_dt=last_reply_dt,
        status_word=status_word,
        suggestion_count=len(named_suggestions),
        age_hours=age_hours,
        min_age_hours=min_age_hours,
    )
    return (
        "eligible",
        {
            "doc_id": doc_id,
            "doc_title": doc_title,
            "comment_id": comment_id,
            "quote_preview": quote_preview,
            "head_preview": _preview(head_post.get("content")),
            "last_agent_author": agent_handle,
            "last_reply_post_id": last_reply_post_id,
            "last_reply_time": last_reply_dt.isoformat().replace("+00:00", "Z"),
            "last_reply_preview": _preview(last_content),
            "named_suggestions": named_suggestions,
            "age_hours": round(age_hours, 2),
            "qualified_by": "age",
            "audit_reply": audit_reply,
        },
    )


def _index_doc_suggestions(doc: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], set[str]]:
    sthreads = doc.get("suggestion_threads") if isinstance(doc.get("suggestion_threads"), list) else []
    by_id = {str(t["suggestionId"]): t for t in sthreads if isinstance(t, dict) and isinstance(t.get("suggestionId"), str)}
    pending_inline: set[str] = set()
    inline = doc.get("suggestions") if isinstance(doc.get("suggestions"), list) else []
    for item in inline:
        if isinstance(item, dict) and isinstance(item.get("ids"), list):
            for sid in item["ids"]:
                if isinstance(sid, str):
                    pending_inline.add(sid)
    return by_id, pending_inline


def _is_skipped_doc(doc_id: str, doc_title: str, config: SweepConfig) -> bool:
    return doc_id in config.skip_doc_ids or doc_title.strip().casefold() in config.skip_doc_titles


def _sorted_open_comments(doc: dict[str, Any]) -> list[dict[str, Any]]:
    raw = doc.get("comments") if isinstance(doc.get("comments"), list) else []
    comments = [c for c in raw if isinstance(c, dict)]
    return sorted(
        comments,
        key=lambda c: (
            str((c.get("headPost") or {}).get("createTime") or "") if isinstance(c.get("headPost"), dict) else "",
            str(c.get("commentId") or ""),
        ),
    )


def examine_user_edits(doc: dict[str, Any], doc_id: str, doc_title: str, config: SweepConfig, now: datetime) -> tuple[dict | None, dict | None]:
    """What the user decided and wrote in a doc, or None; and, if agents besides its owner hear about it, whether an agent still waits, or None."""
    _, pending = _index_doc_suggestions(doc)
    user_edits = find_user_edits(doc, doc_id, doc_title, config.human_user_ids, config.agent_user_ids, pending, now)
    notified_agents = doc["notified_agents"]
    if not notified_agents:
        return user_edits, None
    return user_edits, {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "notified_agents": notified_agents,
        "revision_id": doc.get("revision_id"),
        "has_open_item": has_open_item_by_agent(doc, config.agent_user_ids),
        "has_pending_item": has_open_item_by_agent(doc, config.agent_user_ids, pending),
        "user_edits": user_edits,
    }


def sweep_comment_threads(
    *,
    config: SweepConfig,
    run_gdocs: GdocsRunner,
    dry_run: bool = True,
    max_close: int = DEFAULT_MAX_CLOSE,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
    doc_ids: list[str] | None = None,
    now: datetime | None = None,
    closed_out: list[dict[str, Any]] | None = None,
    kept_lists: Path | None = None,
) -> dict[str, Any]:
    """Scan docs in ``config.folder_id`` and dry-run (default) or apply comment resolution.

    With doc_ids and kept_lists, a folder, the list of docs may be one that an earlier run kept there (load_docs_in_folder).
    """
    run_now = now or datetime.now(UTC)
    run_at_utc = run_now.astimezone(UTC).isoformat().replace("+00:00", "Z")

    requested = {d.strip() for d in doc_ids or [] if d.strip()}
    if requested and kept_lists:
        titles = load_docs_in_folder(config.folder_id, run_gdocs, requested, kept_lists, run_now, dry_run=dry_run)
    else:
        titles = list_docs_in_folder(config.folder_id, run_gdocs)
    if outside := sorted(requested - titles.keys()):
        raise SweepNotFoundError(f"Requested --doc ID(s) not found as Google Docs in folder {config.folder_id}: {', '.join(outside)}")
    # Deterministic order so capped runs are repeatable.
    docs_in_folder = sorted(titles.items(), key=lambda pair: (pair[1].casefold(), pair[1], pair[0]))
    docs_to_scan = [(doc_id, title) for doc_id, title in docs_in_folder if doc_id in requested] if doc_ids else docs_in_folder

    skipped_docs: list[dict[str, str]] = []
    candidates: list[dict[str, Any]] = []
    capped_candidates: list[dict[str, Any]] = []
    closed: list[dict[str, Any]] = closed_out if closed_out is not None else []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    docs_scanned = 0
    human_open_threads = 0
    unanswered: list[dict[str, str]] = []
    questions_on_gone_text: list[dict[str, str]] = []
    decided_suggestions: list[dict[str, Any]] = []
    docs_with_entry: list[dict[str, Any]] = []

    for doc_id, doc_title in docs_to_scan:
        if _is_skipped_doc(doc_id, doc_title, config):
            skipped_docs.append({"doc_id": doc_id, "doc_title": doc_title, "reason": "protected_doc"})
            continue

        try:
            doc = run_gdocs(["read", doc_id, "--include-closed", "--pending_suggestions", "mark"])
        except SweepError as exc:
            errors.append({"doc_id": doc_id, "doc_title": doc_title, "error": str(exc)})
            continue
        effective_title = str(doc.get("title") or doc_title).strip() or doc_title
        if _is_skipped_doc(doc_id, effective_title, config):
            skipped_docs.append({"doc_id": doc_id, "doc_title": effective_title, "reason": "protected_doc"})
            continue

        if doc.get("notified_agents") is None:
            # Taken for nobody, those agents would never hear of what the user did there. The next run reads the doc again.
            why = doc.get("drive_values_error") or "nn-gdocs read gave no notified_agents"
            errors.append({"doc_id": doc_id, "doc_title": effective_title, "error": f"{effective_title} ({doc_id}) was left out of this run: {why}"})
            continue

        docs_scanned += 1
        unanswered += find_unanswered_threads(doc, doc_id, effective_title, config.human_user_ids, run_now)
        sthreads_by_id, pending_inline = _index_doc_suggestions(doc)
        user_edits, entry = examine_user_edits(doc, doc_id, effective_title, config, run_now)
        decided_suggestions += [user_edits] if user_edits else []
        docs_with_entry += [entry] if entry else []
        for comment in _sorted_open_comments(doc):
            kind, record = evaluate_thread(
                doc_id=doc_id,
                doc_title=effective_title,
                comment=comment,
                suggestion_threads_by_id=sthreads_by_id,
                pending_inline_suggestion_ids=pending_inline,
                config=config,
                now=run_now,
                min_age_hours=min_age_hours,
            )
            if kind == "ignore":
                continue
            starter = _author_user_id(comment.get("headPost") or {})
            human_open_threads += starter in config.human_user_ids
            if kind == "skipped":
                skipped.append(record)
                in_scope = comment.get("text_gone") is True and starter in config.human_user_ids | config.agent_user_ids
                if in_scope and _why_open_on_gone_text(comment, config) == ASKS_ON_GONE_TEXT:
                    questions_on_gone_text.append(build_question_on_gone_text(doc, doc_id, effective_title, comment, _sorted_posts(comment)[-1]))
                continue
            if len(candidates) < max_close:
                candidates.append(record)
            else:
                capped_candidates.append(record)

    if not dry_run:
        for cand in candidates:
            doc_id = cand["doc_id"]
            doc_title = cand["doc_title"]
            comment_id = cand["comment_id"]
            last_reply = ["--last_reply_post_id", cand["last_reply_post_id"]] if cand["last_reply_post_id"] else []  # none: nobody has replied
            try:
                run_gdocs(
                    [
                        _RESOLVE_COMMAND,
                        doc_id,
                        "--comment_id",
                        comment_id,
                        *last_reply,
                        "--text",
                        cand["audit_reply"],
                    ]
                )
            except SweepError as exc:
                errors.append({"doc_id": doc_id, "doc_title": doc_title, "comment_id": comment_id, "error": str(exc)})
                continue
            closed.append(cand)

    output_state = "error" if errors else "swept"
    return {
        "output_state": output_state,
        "dry_run": dry_run,
        "changed": len(closed) > 0,
        "run_at_utc": run_at_utc,
        "min_age_hours": min_age_hours,
        "max_close": max_close,
        "counts": {
            "docs_scanned": docs_scanned,
            "docs_skipped": len(skipped_docs),
            "human_open_threads": human_open_threads,
            "eligible_to_close": len(candidates) + len(capped_candidates),
            "capped": len(capped_candidates),
            "closed": len(closed),
            "skipped": len(skipped),
            "errors": len(errors),
            "unanswered": len(unanswered),
            "questions_on_gone_text": len(questions_on_gone_text),
            "decided_suggestions": sum(len(doc["decisions"]) for doc in decided_suggestions),
            "new_comments": sum(len(doc["new_comments"]) for doc in decided_suggestions),
        },
        "unanswered": unanswered,
        "questions_on_gone_text": questions_on_gone_text,
        "told": [],
        "decided_suggestions": decided_suggestions,
        "decisions_told": [],
        "docs_with_entry": docs_with_entry,
        "entries_removed": [],
        "entries_not_removed": [],
        "candidates": candidates,
        "capped_candidates": capped_candidates,
        "closed": closed,
        "skipped": skipped,
        "skipped_docs": skipped_docs,
        "errors": errors,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.pinfo.docs_system.comment_thread_sweep",
        description=(
            "Resolve finished comment threads in the NN Drive folder: the user's that have a Done or Suggested reply, accepted "
            "suggestions and no human activity for 48 hours, and the user's and agents' on text that is gone from the doc, if an agent's "
            "last post asks nothing. Dry-run is the default; pass --apply to resolve. "
            "Exit 0 if the sweep completed cleanly, 1 if a requested --doc was not found "
            "in the folder, 2 on usage error, bad config, API failure, or partial failure."
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help=f"Path to local config JSON (default: {DEFAULT_CONFIG_PATH}).",
    )
    parser.add_argument(
        "--account",
        "-a",
        default=None,
        help="Optional nn-gdocs account handle (otherwise uses NN_GDOCS_ACCOUNT).",
    )
    parser.add_argument(
        "--folder",
        default=None,
        help="Optional Drive folder ID override (defaults to folder_id in config).",
    )
    parser.add_argument(
        "--doc",
        dest="doc_ids",
        action="append",
        default=None,
        help="Optional doc ID filter (repeatable; must belong to the configured folder, by a list of its docs that is at most an hour old).",
    )
    parser.add_argument(
        "--kept_lists",
        type=Path,
        default=DEFAULT_KEPT_LISTS,
        help=f"With --doc: the folder that keeps the list of the NN folder's docs for an hour, so that not every run asks Drive (default: {DEFAULT_KEPT_LISTS}).",
    )
    parser.add_argument(
        "--max-close",
        type=int,
        default=DEFAULT_MAX_CLOSE,
        help=f"Maximum threads to close in one run (default: {DEFAULT_MAX_CLOSE}).",
    )
    parser.add_argument(
        "--min-age-hours",
        type=float,
        default=DEFAULT_MIN_AGE_HOURS,
        help=f"Minimum hours since last agent reply/accept (default: {DEFAULT_MIN_AGE_HOURS:g}).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="List eligible candidates and skip reasons without resolving any thread (default).",
    )
    mode_group.add_argument(
        "--apply",
        action="store_true",
        help="Resolve eligible threads.",
    )
    parser.add_argument(
        "--tell_owners",
        action="store_true",
        help="Message the owner of each doc about the user's threads in it that nobody has answered, and about questions on text that is gone. "
        "Without --apply, only list who would be told.",
    )
    parser.add_argument(
        "--unanswered_state",
        type=Path,
        default=DEFAULT_UNANSWERED_STATE_PATH,
        help=f"With --tell_owners: the JSON file that remembers when each thread was reported (default: {DEFAULT_UNANSWERED_STATE_PATH}).",
    )
    parser.add_argument(
        "--tell_decisions",
        action="store_true",
        help="Message the owner of each doc, and the agents that suggested or asked something there, once about the agents' suggestions "
        "in it that the user accepted or rejected and about the user's new comments, both of the last 2 days. Then empty the doc's list of these agents "
        "if no agent waits any more. "
        "Without --apply, only list who would be told.",
    )
    parser.add_argument(
        "--decisions_state",
        type=Path,
        default=DEFAULT_DECISIONS_STATE_PATH,
        help=f"With --tell_decisions: the JSON file that remembers who was told what (default: {DEFAULT_DECISIONS_STATE_PATH}).",
    )
    parser.add_argument(
        "--notified_state",
        type=Path,
        default=DEFAULT_NOTIFIED_STATE_PATH,
        help="With --tell_decisions and without --doc: the JSON file that remembers since when no agent has waited in each doc with such agents "
        f"(default: {DEFAULT_NOTIFIED_STATE_PATH}).",
    )
    parser.add_argument(
        "--agents_config",
        type=Path,
        default=None,
        help="With --tell_owners or --tell_decisions: the JSON file whose agents field names the live agents (default: ~/.config/nn-agents/nn-agents.json).",
    )
    parser.add_argument(
        "--nn-gdocs-bin",
        default=None,
        help="Optional path to nn-gdocs CLI executable.",
    )
    return parser


def run_comment_thread_sweep_cli(
    argv: list[str] | None = None,
    run_message: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = _build_parser()
    # Let argparse's SystemExit (0 on --help, 2 on usage errors with empty stdout) pass through.
    args = parser.parse_args(argv)
    dry_run = not args.apply
    closed_so_far: list[dict[str, Any]] = []
    decisions_told: list[dict[str, Any]] = []
    entries_removed: list[dict[str, Any]] = []
    try:
        run_time = now()
        config = load_sweep_config(args.config, folder_override=args.folder)
        nn_gdocs_bin = resolve_nn_gdocs_bin(args.nn_gdocs_bin)
        runner = make_gdocs_runner(nn_gdocs_bin, account=args.account)
        result = sweep_comment_threads(
            config=config,
            run_gdocs=runner,
            dry_run=dry_run,
            max_close=args.max_close,
            min_age_hours=args.min_age_hours,
            doc_ids=args.doc_ids,
            now=run_time,
            closed_out=closed_so_far,
            kept_lists=args.kept_lists,
        )
        agents_config = args.agents_config or WakePaths().config
        problems: list[str] = []
        if args.tell_decisions:
            problems = tell_user_edits(
                result["decided_suggestions"], agents_config, args.decisions_state, run_time, run_message, decisions_told, dry_run=dry_run
            )
            result["decisions_told"] = decisions_told
            old_idle_since, idle_since = {}, {}
            if not args.doc_ids:  # an error about a thread has a comment_id, and its doc was read
                unread = [error["doc_id"] for error in result["errors"] if "comment_id" not in error]
                old_idle_since = read_idle_since(args.notified_state)
                idle_since = update_idle_since(old_idle_since, result["docs_with_entry"], unread, run_time)
            problems += remove_finished_entries(
                result["docs_with_entry"],
                idle_since,
                run_time,
                runner,
                lambda: read_told(args.decisions_state),
                lambda doc, doc_id, title: examine_user_edits(doc, doc_id, title, config, run_time),
                entries_removed,
                result["entries_not_removed"],
                dry_run=dry_run,
            )
            result["entries_removed"] = entries_removed
            if idle_since != old_idle_since and not dry_run:
                write_idle_since(args.notified_state, idle_since)
        if args.tell_owners:
            result["told"], more_problems = tell_owners_of_unanswered_threads(
                result["unanswered"] + result["questions_on_gone_text"], agents_config, args.unanswered_state, run_time, run_message, dry_run=dry_run
            )
            problems += more_problems
        result["changed"] = result["changed"] or bool(result["told"]) or bool(result["decisions_told"]) or bool(result["entries_removed"])
        if problems:
            result["errors"] += [{"error": problem} for problem in problems]
            result["counts"]["errors"] = len(result["errors"])
            result["output_state"] = "error"
    except SweepNotFoundError as exc:
        return print_tool_output(_TOOL_NAME, {"output_state": "not_found", "dry_run": dry_run, "changed": False, "reasons": [str(exc)]}, _EXIT_CODES)
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        output = {
            "output_state": "error",
            "dry_run": dry_run,
            "changed": bool(closed_so_far or decisions_told or entries_removed),
            "reasons": [" ".join(str(exc).split()) or type(exc).__name__],
            "closed": closed_so_far,
            "decisions_told": decisions_told,
            "entries_removed": entries_removed,
        }
        return print_tool_output(_TOOL_NAME, output, _EXIT_CODES)
    for error in result["errors"]:
        print(f"{_TOOL_NAME}: {error['error']}", file=sys.stderr)
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.comment_thread_sweep\n")
    sys.exit(2)
