"""Keep the state file from which human-edits-watch goes on after a restart."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn_gdocs.compare_human_edits import PendingAnswer
from nn_gdocs.human_edits_doc_snapshot__common import DocSnapshot

DEFAULT_STATE_DIR = Path.home() / ".local" / "state" / "nn-gdocs" / "human-edits-watch"


@dataclass
class _TrackedComment:
    comment_id: str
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


def _seed_tracked_comments(comments: list[dict[str, Any]]) -> tuple[dict[str, _TrackedComment], str | None]:
    tracked: dict[str, _TrackedComment] = {}
    max_mod: str | None = None
    for cm in comments:
        if not isinstance(cm, dict) or cm.get("deleted"):
            continue
        cid = str(cm.get("id") or "")
        if not cid:
            continue
        mod = str(cm.get("modifiedTime") or "")
        if mod and (max_mod is None or mod > max_mod):
            max_mod = mod
        replies_map: dict[str, tuple[str, str | None]] = {}
        for rp in cm.get("replies") or []:
            if not isinstance(rp, dict) or rp.get("deleted"):
                continue
            rid = str(rp.get("id") or "")
            if not rid:
                continue
            rmod = str(rp.get("modifiedTime") or "")
            if rmod and (max_mod is None or rmod > max_mod):
                max_mod = rmod
            replies_map[rid] = (str(rp.get("content") or ""), rp.get("action"))
        quote = str((cm.get("quotedFileContent") or {}).get("value") or "")
        tracked[cid] = _TrackedComment(
            comment_id=cid,
            content=str(cm.get("content") or ""),
            resolved=bool(cm.get("resolved")),
            quote=quote,
            modified_time=mod,
            replies=replies_map,
        )
    return tracked, max_mod


def _load_watch_state(state_file: Path, doc_id: str) -> dict[str, Any] | None:
    """Load persisted watcher state; fail loudly if the state file is corrupt or for another doc."""
    if not state_file.exists():
        return None
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"Cannot read watch state file {state_file}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Corrupt watch state file {state_file} (invalid JSON): {exc}") from exc
    if not isinstance(raw, dict):
        raise TypeError(f"Corrupt watch state file {state_file}: root must be a JSON object.")
    if raw.get("document_id") != doc_id:
        raise ValueError(f"Watch state file {state_file} belongs to document {raw.get('document_id')!r}, not {doc_id!r}.")
    if not isinstance(raw.get("emitted_answers", {}), dict) or not isinstance(raw.get("tracked_comments", {}), dict):
        raise TypeError(f"Corrupt watch state file {state_file}: emitted_answers and tracked_comments must be JSON objects.")
    if not isinstance(raw.get("answer_body_shas", {}), dict):
        raise TypeError(f"Corrupt watch state file {state_file}: answer_body_shas must be a JSON object.")
    for cid, tc in (raw.get("tracked_comments") or {}).items():
        if not isinstance(tc, dict):
            raise TypeError(f"Corrupt watch state file {state_file}: tracked_comments[{cid!r}] must be a JSON object.")
        replies = tc.get("replies", {})
        if not isinstance(replies, dict):
            raise TypeError(f"Corrupt watch state file {state_file}: tracked_comments[{cid!r}].replies must be a JSON object.")
        for rid, val in replies.items():
            if not isinstance(val, list) or len(val) < 2:
                raise TypeError(f"Corrupt watch state file {state_file}: tracked_comments[{cid!r}].replies[{rid!r}] must be a [content, action] list.")
    if "non_answer_lines" in raw and raw["non_answer_lines"] is not None and not isinstance(raw["non_answer_lines"], list):
        raise TypeError(f"Corrupt watch state file {state_file}: non_answer_lines must be a JSON list.")
    if "suggestions_by_id" in raw and raw["suggestions_by_id"] is not None:
        if not isinstance(raw["suggestions_by_id"], dict):
            raise TypeError(f"Corrupt watch state file {state_file}: suggestions_by_id must be a JSON object.")
        for sid, s_val in raw["suggestions_by_id"].items():
            if not isinstance(s_val, dict):
                raise TypeError(f"Corrupt watch state file {state_file}: suggestions_by_id[{sid!r}] must be a JSON object.")
    return raw


def _save_watch_state(
    state_file: Path | None,
    *,
    doc_id: str,
    emitted_answers: dict[str, str],
    answer_body_shas: dict[str, str],
    tracked_comments: dict[str, _TrackedComment],
    comment_watermark: str,
    emitted_baseline: DocSnapshot,
    known_suggestion_replies: dict[str, str],
    overwritten_lines: Sequence[str] = (),
    pending_answers: Mapping[str, PendingAnswer] | None = None,
) -> None:
    if state_file is None:
        return
    payload = {
        "version": 1,
        "document_id": doc_id,
        "emitted_answers": dict(emitted_answers),
        "answer_body_shas": dict(answer_body_shas),
        "comment_watermark": comment_watermark,
        "tracked_comments": {
            cid: {
                "content": tc.content,
                "resolved": tc.resolved,
                "quote": tc.quote,
                "modified_time": tc.modified_time,
                "replies": {rid: [r_content, r_action] for rid, (r_content, r_action) in tc.replies.items()},
            }
            for cid, tc in tracked_comments.items()
        },
        "suggestion_replies": known_suggestion_replies,
        "non_answer_lines": list(emitted_baseline.non_answer_lines),
        "overwritten_lines": list(overwritten_lines),
        # A restart finds the pending answers in the doc, but not whether an agent was at work when they came.
        "pending_answers": {key: {"text": p.text, "coalesced_with_agent_edit": p.coalesced_with_agent_edit} for key, p in (pending_answers or {}).items()},
        "suggestions_by_id": {sid: {"deleted_text": s.deleted_text, "inserted_text": s.inserted_text} for sid, s in emitted_baseline.suggestions_by_id.items()},
    }
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_file.with_suffix(state_file.suffix + f".tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.replace(tmp_path, state_file)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
