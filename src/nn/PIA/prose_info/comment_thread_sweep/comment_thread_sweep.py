"""Auto-resolve human Google Docs comment threads that meet all four safety conditions.

Plain code; only --tell_owners uses a model, to deliver its messages. Scans Google Docs inside the configured NN Drive folder in
deterministic order, always skipping the read-only manifesto by configured doc ID
(and title). Dry-run is the default; pass ``--apply`` to resolve threads.
Touches ONLY OPEN threads started by a configured human user where ALL 4 conditions hold:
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
     latest named suggestion ACCEPT reply createTime), OR nn-gdocs reports text_gone for the
     comment (the text it is attached to is no longer in the doc) and the final reply asks
     nothing.

Apply mode resolves each thread with nn_gdocs.comment_thread_sweep_resolve, which reads the thread again and refuses one whose
status or last reply no longer fits (it doesn't look for later edits of other posts), posts an audit reply stamped with the local time, and caps closes per run at --max-close (default 20).

The result also lists the user's threads that nobody has answered (unanswered_comments.py). ``--tell_owners`` sends them to the docs' owners, and starts an owner that is parked; without --apply it only lists who would be told.

Run via:
    uv run python -m nn.PIA.prose_info.comment_thread_sweep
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
from nn.PIA.prose_info.comment_thread_sweep.unanswered_comments import find_unanswered_threads, tell_owners_of_unanswered_threads

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "nedsnodes" / "comment-thread-sweep.json"
DEFAULT_UNANSWERED_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "comment_thread_sweep" / "unanswered_told.json"
DEFAULT_MIN_AGE_HOURS = 48.0
DEFAULT_MAX_CLOSE = 20
_SUBPROCESS_TIMEOUT_S = 60.0
_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
_ALWAYS_SKIP_TITLES = frozenset({"what is nedsnodes (nn)"})
_TOOL_NAME = "comment_thread_sweep"
# nn-gdocs refuses to resolve the user's threads; the user approved this sweep doing it (2026-12-08), through this module alone.
_RESOLVE_COMMAND = "comment_thread_sweep_resolve"
_RESOLVE_MODULE = "nn_gdocs.comment_thread_sweep_resolve"

_STATUS_PREFIX_RE = re.compile(r"^(Done|Suggested)(?:\b|[:.\-—\s])")
_SUGGESTION_ID_RE = re.compile(r"\bsuggest\.[A-Za-z0-9_-]+\b")
_PROSE_SUGGESTION_RE = re.compile(r"\bsuggest(?:ed|ion|ions)\b", re.IGNORECASE)

GdocsRunner = Callable[[list[str]], Any]


class SweepError(Exception):
    """Configuration, CLI, or nn-gdocs execution error (exit 2)."""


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
    """Resolve the nn-gdocs CLI binary without hardcoding machine-specific paths."""
    default_venv_bin = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    chosen = explicit or os.environ.get("NN_GDOCS_BIN") or (str(default_venv_bin) if default_venv_bin.is_file() else None) or shutil.which("nn-gdocs")
    if not chosen:
        raise SweepError("Could not find nn-gdocs executable; pass --nn-gdocs-bin PATH or set NN_GDOCS_BIN.")
    return chosen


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
    """Create a subprocess-backed runner for nn-gdocs CLI commands returning parsed JSON.

    _RESOLVE_COMMAND isn't an nn-gdocs command: it runs _RESOLVE_MODULE with the python beside the nn-gdocs binary.
    """

    def _run(args: list[str]) -> Any:
        account_args = ["--account", account] if account else []
        if args and args[0] == _RESOLVE_COMMAND:
            python = Path(shutil.which(nn_gdocs_bin) or nn_gdocs_bin).resolve().with_name("python")
            cmd = [str(python), "-m", _RESOLVE_MODULE, *args[1:], *account_args]
        else:
            cmd = [nn_gdocs_bin, *account_args, *args]
        try:
            done = subprocess.run(
                cmd,
                check=False,
                capture_output=True,
                text=True,
                timeout=_SUBPROCESS_TIMEOUT_S,
            )
        except OSError as exc:
            raise SweepError(f"Failed to run nn-gdocs executable {nn_gdocs_bin}: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            if args and args[0] == _RESOLVE_COMMAND:
                raise SweepError(
                    f"{_RESOLVE_COMMAND} timed out after {_SUBPROCESS_TIMEOUT_S}s — the reply/resolve "
                    "may have already applied; run dry-run to check the thread before retrying."
                ) from exc
            raise SweepError(f"nn-gdocs {' '.join(args[:2])} timed out after {_SUBPROCESS_TIMEOUT_S}s.") from exc
        if done.returncode != 0:
            err = (done.stderr or done.stdout).strip().splitlines()
            tail = err[-1] if err else f"exit code {done.returncode}"
            raise SweepError(f"nn-gdocs {' '.join(args[:2])} failed: {tail}")
        try:
            return json.loads(done.stdout)
        except json.JSONDecodeError as exc:
            raise SweepError(f"nn-gdocs {' '.join(args[:2])} returned invalid JSON: {exc}") from exc

    return _run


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
    named_suggestions: list[str],
    age_hours: float,
    min_age_hours: float,
    qualified_by: str,
) -> str:
    run_ts = format_wall_timestamp(run_now)
    reply_ts = format_wall_timestamp(last_reply_dt)
    if named_suggestions:
        suggestion_clause = f"all named suggestions accepted ({', '.join(named_suggestions)})"
    else:
        suggestion_clause = "no suggestions named"
    if qualified_by == "text_gone":
        age_clause = f"and the text this comment was on is gone from the doc ({age_hours:.1f}h elapsed)"
    else:
        age_clause = f"and {age_hours:.1f}h elapsed (>= {min_age_hours:g}h)"
    return (
        f"Auto-resolved by comment-thread-sweep ({run_ts}): last agent reply "
        f"({agent_handle}, {reply_ts}) starts with {status_word}, {suggestion_clause}, "
        f"no human reply since, {age_clause}. "
        "Reopen anytime if anything still needs attention."
    )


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
      - ``"ignore"``: resolved thread or agent-authored thread (out of scope)
      - ``"eligible"``: human thread meeting all 4 conditions
      - ``"skipped"``: human (or unknown-author) open thread failing one or more conditions
    """
    if comment.get("status") != "OPEN":
        return "ignore", {}

    head_post = comment.get("headPost") if isinstance(comment.get("headPost"), dict) else {}
    head_user = _author_user_id(head_post)
    comment_id = str(comment.get("commentId") or "").strip()
    quote_preview = _preview(comment.get("plainTextQuote"))

    if head_user in config.agent_user_ids:
        return "ignore", {}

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

    # Condition 4: at least min_age_hours elapsed since anchor_time, or the commented text is gone and the reply asks nothing.
    anchor_dt = max([last_reply_dt, *accept_dts])
    age_hours = (now - anchor_dt).total_seconds() / 3600.0
    qualified_by = "age"
    if age_hours < min_age_hours and comment.get("text_gone") is True and "?" not in last_content:
        qualified_by = "text_gone"
    elif age_hours < min_age_hours:
        reasons.append(f"too_recent:{age_hours:.1f}h<{min_age_hours:g}h")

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
        named_suggestions=named_suggestions,
        age_hours=age_hours,
        min_age_hours=min_age_hours,
        qualified_by=qualified_by,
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
            "qualified_by": qualified_by,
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
) -> dict[str, Any]:
    """Scan docs in ``config.folder_id`` and dry-run (default) or apply comment resolution."""
    run_now = now or datetime.now(UTC)
    run_at_utc = run_now.astimezone(UTC).isoformat().replace("+00:00", "Z")

    files = run_gdocs(["list-folder", config.folder_id])["files"]
    docs_in_folder = [(file["id"], file["name"].strip()) for file in files if file.get("mimeType") == _GOOGLE_DOC_MIME]

    # Deterministic order so capped runs are repeatable.
    docs_in_folder.sort(key=lambda pair: (pair[1].casefold(), pair[1], pair[0]))

    if doc_ids:
        requested = {d.strip() for d in doc_ids if d.strip()}
        folder_id_set = {fid for fid, _ in docs_in_folder}
        outside = sorted(requested - folder_id_set)
        if outside:
            raise SweepNotFoundError(f"Requested --doc ID(s) not found as Google Docs in folder {config.folder_id}: {', '.join(outside)}")
        docs_to_scan = [(fid, name) for fid, name in docs_in_folder if fid in requested]
    else:
        docs_to_scan = docs_in_folder

    skipped_docs: list[dict[str, str]] = []
    candidates: list[dict[str, Any]] = []
    capped_candidates: list[dict[str, Any]] = []
    closed: list[dict[str, Any]] = closed_out if closed_out is not None else []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    docs_scanned = 0
    human_open_threads = 0
    unanswered: list[dict[str, str]] = []

    for doc_id, doc_title in docs_to_scan:
        if _is_skipped_doc(doc_id, doc_title, config):
            skipped_docs.append({"doc_id": doc_id, "doc_title": doc_title, "reason": "protected_doc"})
            continue

        try:
            doc = run_gdocs(["read", doc_id, "--include-closed"])
        except SweepError as exc:
            errors.append({"doc_id": doc_id, "doc_title": doc_title, "error": str(exc)})
            continue
        effective_title = str(doc.get("title") or doc_title).strip() or doc_title
        if _is_skipped_doc(doc_id, effective_title, config):
            skipped_docs.append({"doc_id": doc_id, "doc_title": effective_title, "reason": "protected_doc"})
            continue

        docs_scanned += 1
        unanswered += find_unanswered_threads(doc, doc_id, effective_title, config.human_user_ids, run_now)
        sthreads_by_id, pending_inline = _index_doc_suggestions(doc)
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
            if kind == "skipped":
                if "unknown_head_author" not in record.get("skip_reasons", []):
                    human_open_threads += 1
                skipped.append(record)
                continue
            human_open_threads += 1
            if len(candidates) < max_close:
                candidates.append(record)
            else:
                capped_candidates.append(record)

    if not dry_run:
        for cand in candidates:
            doc_id = cand["doc_id"]
            doc_title = cand["doc_title"]
            comment_id = cand["comment_id"]
            try:
                run_gdocs(
                    [
                        _RESOLVE_COMMAND,
                        doc_id,
                        "--comment_id",
                        comment_id,
                        "--last_reply_post_id",
                        cand["last_reply_post_id"],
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
        },
        "unanswered": unanswered,
        "told": [],
        "candidates": candidates,
        "capped_candidates": capped_candidates,
        "closed": closed,
        "skipped": skipped,
        "skipped_docs": skipped_docs,
        "errors": errors,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.PIA.prose_info.comment_thread_sweep",
        description=(
            "Auto-resolve open human comment threads in the NN Drive folder that meet all "
            "four safety conditions (Done or Suggested reply, accepted suggestions, no human activity "
            "since, and either >= 48h elapsed or the commented text gone from the doc). Dry-run is the default; pass --apply to resolve. "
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
        help="Optional doc ID filter (repeatable; must belong to the configured folder).",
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
        help="Message the owner of each doc about the user's threads in it that nobody has answered. Without --apply, only list who would be told.",
    )
    parser.add_argument(
        "--unanswered_state",
        type=Path,
        default=DEFAULT_UNANSWERED_STATE_PATH,
        help=f"With --tell_owners: the JSON file that remembers when each thread was reported (default: {DEFAULT_UNANSWERED_STATE_PATH}).",
    )
    parser.add_argument(
        "--agents_config",
        type=Path,
        default=None,
        help="With --tell_owners: the JSON file whose agents field names the live agents (default: ~/.config/nn-agents/nn-agents.json).",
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
        )
        if args.tell_owners:
            told, problems = tell_owners_of_unanswered_threads(
                result["unanswered"],
                args.agents_config or WakePaths().config,
                args.unanswered_state,
                run_time,
                run_message,
                dry_run=dry_run,
            )
            result["told"] = told
            result["changed"] = result["changed"] or bool(told)
            if problems:
                result["errors"] += [{"error": problem} for problem in problems]
                result["counts"]["errors"] = len(result["errors"])
                result["output_state"] = "error"
    except SweepNotFoundError as exc:
        print(f"{_TOOL_NAME}: {exc}", file=sys.stderr)
        print(
            json.dumps(
                {"output_state": "not_found", "dry_run": dry_run, "changed": False, "reasons": [str(exc)]},
                indent=2,
            )
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        one_line = " ".join(str(exc).split()) or type(exc).__name__
        print(f"{_TOOL_NAME}: {one_line}", file=sys.stderr)
        error_payload: dict[str, Any] = {
            "output_state": "error",
            "dry_run": dry_run,
            "changed": len(closed_so_far) > 0,
            "reasons": [one_line],
            "closed": closed_so_far,
        }
        print(json.dumps(error_payload, indent=2, ensure_ascii=False))
        return 2
    if result["output_state"] == "error":
        for err in result["errors"]:
            print(f"{_TOOL_NAME}: {err.get('error', 'unknown error')}", file=sys.stderr)
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 2 if result["output_state"] == "error" else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.PIA.prose_info.comment_thread_sweep\n")
    sys.exit(2)
