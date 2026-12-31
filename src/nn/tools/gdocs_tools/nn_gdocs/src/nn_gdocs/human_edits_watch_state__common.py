"""Keep the state file from which human-edits-watch goes on after a restart."""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn_gdocs.human_edits_doc_snapshot__common import AnswerEntry, DocSnapshot, SavedAnswers, SuggestionSnapshot, list_comment_replies, read_comment_quote

DEFAULT_STATE_DIR = Path.home() / ".local" / "state" / "nn-gdocs" / "human-edits-watch"


@dataclass
class _TrackedComment:
    content: str
    resolved: bool
    quote: str
    modified_time: str
    replies: dict[str, tuple[str, str | None]] = field(default_factory=dict)  # reply_id -> (content, action)


def default_state_file_path(doc_id: str) -> Path:
    """Return the default state-file path for a Google Doc ID."""
    safe_id = re.sub(r"[^A-Za-z0-9._-]", "_", doc_id)
    return DEFAULT_STATE_DIR / f"{safe_id}.json"


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_state_snapshot(
    *,
    meta: dict[str, Any],
    snapshot: DocSnapshot,
    comments: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return a compact JSON-serializable state summary for ``--print-state``."""
    return {
        "kind": "state",
        "output_state": "ok",
        "document_id": str(meta.get("document_id") or snapshot.document_id),
        "version": meta.get("version"),
        "modified_time": meta.get("modified_time"),
        "last_modifying_user": meta.get("last_modifying_user"),
        "text_sha": snapshot.text_sha,
        "suggestions_sha": snapshot.suggestions_sha,
        "comments_sha": snapshot.comments_sha,
        "answers": [
            {
                "index": a.index,
                "key": a.key,
                "item_title": a.item_title,
                "text": a.text,
            }
            for a in snapshot.answers
        ],
        "suggestions_count": len(snapshot.suggestions_by_id),
        "comments_count": len([c for c in comments if isinstance(c, dict) and not c.get("deleted")]),
        "timestamp_utc": _utc_now_iso(),
    }


def _list_live_comments(comments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [cm for cm in comments if isinstance(cm, dict) and cm.get("id") and not cm.get("deleted")]


def _track_comment(comment: dict[str, Any]) -> _TrackedComment:
    return _TrackedComment(
        content=str(comment.get("content") or ""),
        resolved=bool(comment.get("resolved")),
        quote=read_comment_quote(comment),
        modified_time=str(comment.get("modifiedTime") or ""),
        replies={reply.reply_id: (reply.content, reply.action) for reply in list_comment_replies(comment)},
    )


def _restore_tracked_comment(saved: dict[str, Any]) -> _TrackedComment:
    return _TrackedComment(
        content=str(saved.get("content") or ""),
        resolved=bool(saved.get("resolved")),
        quote=str(saved.get("quote") or ""),
        modified_time=str(saved.get("modified_time") or ""),
        replies={reply_id: (str(reply[0]), reply[1]) for reply_id, reply in saved.get("replies", {}).items()},
    )


def _last_modified_time(comment: dict[str, Any]) -> str:
    """When the comment or a reply on it last changed."""
    reply_times = [reply.modified_time for reply in list_comment_replies(comment)]
    return max(str(comment.get("modifiedTime") or ""), "", *reply_times)


def _load_watch_state(state_file: Path | None, doc_id: str) -> dict[str, Any] | None:
    """Load persisted watcher state; fail loudly if the state file is corrupt or for another doc."""
    if state_file is None or not state_file.exists():
        return None
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"Cannot read watch state file {state_file}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Corrupt watch state file {state_file} (invalid JSON): {exc}") from exc

    def _require(is_right: bool, what: str) -> None:
        if not is_right:
            raise TypeError(f"Corrupt watch state file {state_file}: {what}")

    _require(isinstance(raw, dict), "root must be a JSON object.")
    saved_doc_id = raw.get("document_id")
    if saved_doc_id != doc_id:
        raise ValueError(f"Watch state file {state_file} belongs to document {saved_doc_id!r}, not {doc_id!r}.")
    emitted_answers = raw.get("emitted_answers", {})
    tracked_comments = raw.get("tracked_comments", {})
    _require(isinstance(emitted_answers, dict) and isinstance(tracked_comments, dict), "emitted_answers and tracked_comments must be JSON objects.")
    if "answers" in raw:  # an older nn-gdocs doesn't save them
        answers = raw["answers"]
        _require(isinstance(answers, list) and all(isinstance(answer, dict) for answer in answers), "answers must be a JSON list of objects.")
        raw["answers"] = SavedAnswers([AnswerEntry(**answer) for answer in answers], raw["item_titles"])
    for cid, tc in tracked_comments.items():
        _require(isinstance(tc, dict), f"tracked_comments[{cid!r}] must be a JSON object.")
        replies = tc.get("replies", {})
        _require(isinstance(replies, dict), f"tracked_comments[{cid!r}].replies must be a JSON object.")
        for rid, val in replies.items():
            _require(isinstance(val, list) and len(val) >= 2, f"tracked_comments[{cid!r}].replies[{rid!r}] must be a [content, action] list.")
    _require(isinstance(raw.get("non_answer_lines"), list | None), "non_answer_lines must be a JSON list.")
    suggestions = raw.get("suggestions_by_id")
    _require(isinstance(suggestions, dict | None), "suggestions_by_id must be a JSON object.")
    for sid, suggestion in (suggestions or {}).items():
        _require(isinstance(suggestion, dict), f"suggestions_by_id[{sid!r}] must be a JSON object.")
    return raw


def _save_watch_state(
    state_file: Path | None,
    *,
    doc_id: str,
    emitted_answers: dict[str, str],
    last_read: DocSnapshot,
    tracked_comments: dict[str, _TrackedComment],
    comment_watermark: str,
    known_lines: list[str],
    known_suggestions: dict[str, SuggestionSnapshot],
    known_suggestion_replies: dict[str, str],
    overwritten_lines: list[str],
) -> None:
    if state_file is None:
        return
    payload = {
        "version": 1,
        "document_id": doc_id,
        "emitted_answers": emitted_answers,
        "answers": [asdict(answer) for answer in last_read.answers],
        "item_titles": last_read.item_titles,
        "comment_watermark": comment_watermark,
        "tracked_comments": {cid: asdict(comment) for cid, comment in tracked_comments.items()},
        "suggestion_replies": known_suggestion_replies,
        "non_answer_lines": known_lines,
        "overwritten_lines": overwritten_lines,
        "suggestions_by_id": {sid: {"deleted_text": s.deleted_text, "inserted_text": s.inserted_text} for sid, s in known_suggestions.items()},
    }
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_file.with_suffix(state_file.suffix + f".tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.replace(tmp_path, state_file)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
