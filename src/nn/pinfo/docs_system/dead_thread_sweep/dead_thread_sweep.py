"""Delete dead comment threads and the records of decided suggestions in NN's Google Docs.

Plain code, no model. Without --apply it only lists them. Google keeps no copy of a deleted thread, so each one is
saved to a file before nn-gdocs delete-dead-threads deletes it. That command reads the thread again and refuses one that is no
longer dead. If it fails or gives no clear result, the run stops there.

The rules and promises are in docs_system__contract, section 10. It is separate from comment_thread_sweep, which promises
never to touch a thread that an agent started and whose text is still in the doc.

    uv run python -m nn.pinfo.docs_system.dead_thread_sweep --doc ID_OR_URL --apply
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.pinfo.docs_system.comment_thread_sweep.comment_thread_sweep import (
    DEFAULT_CONFIG_PATH,
    SweepConfig,
    SweepError,
    SweepNotFoundError,
    load_sweep_config,
    make_gdocs_runner,
    resolve_nn_gdocs_bin,
)

DEFAULT_COPIES_DIR = Path.home() / ".local" / "state" / "nn-agents" / "deleted_threads"
DEFAULT_MAX_DELETE = 20
_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
_TOOL_NAME = "dead_thread_sweep"
_EXIT_CODES = {"swept": 0, "not_found": 1, "refused": 1}
_DONE_RE = re.compile(r"Done\b")
_DOC_URL_RE = re.compile(r"/document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)")
_CLOSED_STATUSES = {"comment": {"RESOLVED"}, "suggestion": {"ACCEPTED", "REJECTED"}}

ThreadKey = tuple[str, str]  # kind ("comment" or "suggestion") and ID


@dataclass
class _Run:
    """What one run found and did; the fields are the output's."""

    dead: list[dict[str, Any]] = field(default_factory=list)
    capped: list[dict[str, Any]] = field(default_factory=list)
    deleted: list[dict[str, Any]] = field(default_factory=list)
    not_deleted: list[dict[str, Any]] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)
    skipped_docs: list[dict[str, Any]] = field(default_factory=list)
    copies: list[str] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    docs_scanned: int = 0


# --- Which threads are dead ---


def _posts(thread: dict[str, Any]) -> list[dict[str, Any]]:
    return [thread.get("headPost") or {}, *(thread.get("replies") or [])]


def _text(post: dict[str, Any]) -> str:
    return str(post.get("content") or "").strip()


def _time(raw: str) -> datetime:
    return datetime.fromisoformat(raw)


def _threads(doc: dict[str, Any]) -> dict[ThreadKey, dict[str, Any]]:
    """Every thread of the doc by kind and ID: comments first, each kind in the order the threads were started."""
    found: dict[ThreadKey, dict[str, Any]] = {}
    for kind, list_key, id_key in (("comment", "comments", "commentId"), ("suggestion", "suggestion_threads", "suggestionId")):
        for thread in sorted(doc[list_key], key=lambda t: (str((t.get("headPost") or {}).get("createTime") or ""), t[id_key])):
            found[(kind, thread[id_key])] = thread
    return found


def _text_of_open_threads(threads: dict[ThreadKey, dict[str, Any]]) -> str:
    """What the open threads say, and the IDs of the suggestions that nn-gdocs notes as their answers."""
    # A thread whose status is missing may be open.
    still_open = [thread for (kind, _), thread in threads.items() if thread.get("status") not in _CLOSED_STATUSES[kind]]
    noted = [suggestion_id for thread in still_open for suggestion_id in (thread.get("answered_by") or {}).get("suggestion_ids", [])]
    return "\n".join([*(_text(post) for thread in still_open for post in _posts(thread)), *noted])


def _newest_time(thread: dict[str, Any]) -> datetime:
    """The newest createTime or updateTime of the thread's posts."""
    return max(_time(raw) for post in _posts(thread) for raw in (post.get("createTime"), post.get("updateTime")) if raw)


def _is_ours(thread: dict[str, Any], agent_ids: frozenset[str]) -> bool:
    """Whether the calling account started it and is an agent's, so that nobody deletes the user's threads by signing in as the user."""
    author = (thread.get("headPost") or {}).get("author") or {}
    return author.get("me") is True and author.get("user") in agent_ids


def _is_finished(kind: str, thread: dict[str, Any]) -> bool:
    """Whether the thread is closed or decided, or is an open comment whose text is gone."""
    gone = kind == "comment" and thread.get("status") == "OPEN" and thread.get("text_gone") is True
    return gone or thread.get("status") in _CLOSED_STATUSES[kind]


def _why_kept(key: ThreadKey, thread: dict[str, Any], *, open_text: str, agent_ids: frozenset[str], now: datetime, min_age_hours: float) -> list[str]:
    """Why a finished thread that this account started must stay; empty if it is dead."""
    kind, thread_id = key
    why: list[str] = []
    newest = _newest_time(thread)
    posts = sorted(_posts(thread), key=lambda post: _time(post["createTime"]))
    if (now - newest).total_seconds() < min_age_hours * 3600:
        why.append(f"its newest post or edit is less than {min_age_hours:g} hours old")

    def by_agent(post: dict[str, Any]) -> bool:
        return (post.get("author") or {}).get("user") in agent_ids

    with_text = [post for post in posts if _text(post)]
    if with_text and not by_agent(with_text[-1]):
        why.append("its last message isn't by an agent")
    elif with_text:
        # The user may have added a question to an earlier post after the agent's answer.
        answered = _time(with_text[-1]["createTime"])
        if any(not by_agent(post) and post.get("updateTime") and _time(post["updateTime"]) > answered for post in with_text):
            why.append("a message that isn't by an agent was edited after the agents' last message")
    if kind == "suggestion" and thread_id in open_text:
        why.append("an open thread names this suggestion, or it answers one")
    if thread.get("status") == "OPEN":
        if (thread.get("answered_by") or {}).get("state") == "pending":
            why.append("the user hasn't decided yet on a suggestion that answers it")
        last = posts[-1]
        done = by_agent(last) and _DONE_RE.match(_text(last)) and "?" not in _text(last)
        if not done or last.get("deleted") is True or last.get("commentAction", "NO_COMMENT_ACTION_CHANGE") != "NO_COMMENT_ACTION_CHANGE":
            why.append("it is open, and its last post isn't an agent's Done without a question")
    return why


# --- Saving and deleting ---


def _save_copy(copies_dir: Path, doc_id: str, doc_title: str, threads: dict[ThreadKey, dict[str, Any]]) -> Path:
    """Save the threads in a new file that only this user can read."""
    now = datetime.now(UTC)
    copy = {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "saved_at_utc": now.isoformat(),
        "threads": [{"kind": kind, "id": thread_id, "thread": thread} for (kind, thread_id), thread in threads.items()],
    }
    path = copies_dir / doc_id / f"{now:%Y-%m-%dT%H%M%S.%fZ}.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        json.dump(copy, file, ensure_ascii=False, indent=1)
    return path


def _make_deleter(nn_gdocs_bin: str, account: str | None) -> Callable[[str, ThreadKey, datetime], tuple[str, str]]:
    """Return a function that deletes one thread, if it has no post or edit newer than the given time, and gives nn-gdocs's status for it and the reason.

    nn-gdocs gives its result as JSON whatever the exit code, so make_gdocs_runner, which drops the output of a failed call, doesn't fit.
    """

    def _delete(doc_id: str, key: ThreadKey, newest: datetime) -> tuple[str, str]:
        kind, thread_id = key
        arguments = ["delete-dead-threads", doc_id, f"--{kind}-id", thread_id, "--not-newer-than", newest.isoformat()]
        try:
            output = run_nn_gdocs(arguments, account=account, nn_gdocs=nn_gdocs_bin)
        except NnGdocsError as exc:
            if exc.output is None:
                raise SweepError(f"nn-gdocs gave no clear result for {thread_id} in {doc_id}, so it may be gone: {exc}") from exc
            output = exc.output
        try:
            [thread] = output["threads"]
        except (ValueError, KeyError) as exc:
            raise SweepError(f"nn-gdocs gave no clear result for {thread_id} in {doc_id}: {json.dumps(output, ensure_ascii=False)[:400]}") from exc
        if thread["status"] not in ("deleted", "refused", "not_found"):
            raise SweepError(f"nn-gdocs couldn't delete {thread_id} in {doc_id}: {thread.get('reason') or thread['status']}")
        return thread["status"], thread.get("reason") or ""

    return _delete


def _delete_in_doc(
    run: _Run,
    threads: dict[ThreadKey, dict[str, Any]],
    records: dict[ThreadKey, dict[str, Any]],
    *,
    copies_dir: Path,
    delete: Callable[[str, ThreadKey, datetime], tuple[str, str]],
) -> None:
    """Save and delete these threads of one doc."""
    first = next(iter(records.values()))
    run.copies.append(str(_save_copy(copies_dir, first["doc_id"], first["doc_title"], {key: threads[key] for key in records})))
    for key, record in records.items():
        # nn-gdocs refuses a thread that has changed since the copy was saved.
        status, reason = delete(record["doc_id"], key, _newest_time(threads[key]))
        if status == "deleted":
            run.deleted.append(record)
        else:
            run.not_deleted.append({**record, "status": status, "why": [reason or status]})


# --- The run ---


def _docs_to_scan(config: SweepConfig, run_gdocs: Callable[[list[str]], Any], wanted: list[str] | None) -> list[tuple[str, str]]:
    files = run_gdocs(["list-folder", config.folder_id])["files"]
    docs = {file["id"]: file["name"] for file in files if file.get("mimeType") == _GOOGLE_DOC_MIME}
    if wanted:
        ids = {match.group(1) if (match := _DOC_URL_RE.search(doc)) else doc.strip() for doc in wanted}
        if missing := sorted(ids - set(docs)):
            raise SweepNotFoundError(f"Not a Google Doc in folder {config.folder_id}: {', '.join(missing)}")
        docs = {doc_id: title for doc_id, title in docs.items() if doc_id in ids}
    return sorted(docs.items(), key=lambda pair: (pair[1].casefold(), pair[1], pair[0]))


def _is_protected(doc_id: str, title: str, config: SweepConfig) -> bool:
    return doc_id in config.skip_doc_ids or title.strip().casefold() in config.skip_doc_titles


def _sweep_doc(
    run: _Run,
    doc_id: str,
    title: str,
    *,
    config: SweepConfig,
    apply: bool,
    max_delete: int,
    min_age_hours: float,
    copies_dir: Path,
    run_gdocs: Callable[[list[str]], Any],
    delete: Callable[[str, ThreadKey, datetime], tuple[str, str]],
) -> None:
    if _is_protected(doc_id, title, config):
        run.skipped_docs.append({"doc_id": doc_id, "doc_title": title, "reason": "protected_doc"})
        return
    try:
        doc = run_gdocs(["read", doc_id, "--include-closed", "--link_addresses", "--pending_suggestions", "mark"])
    except SweepError as exc:
        run.errors.append({"doc_id": doc_id, "doc_title": title, "error": str(exc)})
        return
    title = str(doc.get("title") or title)
    if _is_protected(doc_id, title, config):
        run.skipped_docs.append({"doc_id": doc_id, "doc_title": title, "reason": "protected_doc"})
        return

    run.docs_scanned += 1
    threads = _threads(doc)
    open_text = _text_of_open_threads(threads)
    records: dict[ThreadKey, dict[str, Any]] = {}
    for key, thread in threads.items():
        kind, thread_id = key
        if not _is_ours(thread, config.agent_user_ids) or not _is_finished(kind, thread):
            continue
        about = thread.get("summaryText") if kind == "suggestion" else _text(thread.get("headPost") or {})
        record = {"doc_id": doc_id, "doc_title": title, "kind": kind, "id": thread_id, "preview": " ".join(str(about or "").split())[:120]}
        why = _why_kept(key, thread, open_text=open_text, agent_ids=config.agent_user_ids, now=datetime.now(UTC), min_age_hours=min_age_hours)
        if why:
            run.kept.append({**record, "why": why})
        elif len(run.dead) >= max_delete:
            run.capped.append(record)
        else:
            run.dead.append(record)
            records[key] = record

    if apply and records:
        _delete_in_doc(run, threads, records, copies_dir=copies_dir, delete=delete)


def _build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(  # it refuses shortened options: --ap must not delete anything
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.pinfo.docs_system.dead_thread_sweep",
        description=(
            "List, or with --apply delete for good, the dead threads that this account started in NN's Google Docs: accepted or "
            "rejected suggestions, resolved comments, and open comments whose text is gone and that end in an agent's Done. "
            "A copy is saved first. Exit 0 if it finished, 1 if a --doc isn't in the folder or nn-gdocs refused a thread, 2 if anything failed."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Only list the dead threads (default).")
    mode.add_argument("--apply", action="store_true", help="Save a copy of the dead threads and delete them.")
    parser.add_argument("--doc", dest="docs", action="append", metavar="ID_OR_URL", help="Only this doc; may be repeated (default: every doc in the folder).")
    parser.add_argument("--max-delete", type=int, default=DEFAULT_MAX_DELETE, help=f"The most threads to delete in one run (default: {DEFAULT_MAX_DELETE}).")
    parser.add_argument("--min-age-hours", type=float, default=0.0, help="Keep a thread with a post or edit newer than this (default: 0).")
    parser.add_argument("--copies-dir", default=str(DEFAULT_COPIES_DIR), help=f"Where to save the copies (default: {DEFAULT_COPIES_DIR}).")
    parser.add_argument("--folder", help="Drive folder ID (default: folder_id in the config).")
    parser.add_argument("--account", "-a", help="nn-gdocs account (default: NN_GDOCS_ACCOUNT).")
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_CONFIG_PATH, help=f"Config file, the one of comment_thread_sweep (default: {DEFAULT_CONFIG_PATH})."
    )
    parser.add_argument("--nn-gdocs-bin", help="Path of nn-gdocs.")
    return parser


def run_dead_thread_sweep_cli(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    run = _Run()
    base = {"dry_run": not args.apply, "changed": False}
    try:
        if not args.copies_dir.strip():  # it would mean the current folder, which may be the public repo
            raise SweepError("--copies-dir must not be empty")
        config = load_sweep_config(args.config, folder_override=args.folder)
        nn_gdocs_bin = resolve_nn_gdocs_bin(args.nn_gdocs_bin)
        run_gdocs = make_gdocs_runner(nn_gdocs_bin, account=args.account)
        started = datetime.now(UTC)
        for doc_id, title in _docs_to_scan(config, run_gdocs, args.docs):
            _sweep_doc(
                run,
                doc_id,
                title,
                config=config,
                apply=args.apply,
                max_delete=args.max_delete,
                min_age_hours=args.min_age_hours,
                copies_dir=Path(args.copies_dir),
                run_gdocs=run_gdocs,
                delete=_make_deleter(nn_gdocs_bin, args.account),
            )
    except SweepNotFoundError as exc:
        return print_tool_output(_TOOL_NAME, {"output_state": "not_found", **base, "reasons": [str(exc)]}, _EXIT_CODES)
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = " ".join(str(exc).split()) or type(exc).__name__
        done = {"changed": bool(run.deleted), "deleted": run.deleted, "copies": run.copies}
        return print_tool_output(_TOOL_NAME, {"output_state": "error", **base, **done, "reasons": [reason]}, _EXIT_CODES)

    for error in run.errors:
        print(f"{_TOOL_NAME}: {error['doc_title']}: {error['error']}", file=sys.stderr)
    lists = {name: getattr(run, name) for name in ("dead", "capped", "deleted", "not_deleted", "kept", "errors")}
    refused = [item["id"] for item in run.not_deleted if item["status"] == "refused"]
    if refused:
        print(f"{_TOOL_NAME}: nn-gdocs refused {', '.join(refused)}; not_deleted says why", file=sys.stderr)
    output = {
        "output_state": "error" if run.errors else "refused" if refused else "swept",
        **base,
        "changed": bool(run.deleted if args.apply else run.dead),  # in a dry run: whether --apply would change anything
        "run_at_utc": started.isoformat(),
        "min_age_hours": args.min_age_hours,
        "max_delete": args.max_delete,
        "counts": {"docs_scanned": run.docs_scanned, "docs_skipped": len(run.skipped_docs), **{name: len(items) for name, items in lists.items()}},
        **lists,
        "skipped_docs": run.skipped_docs,
        "copies": run.copies,
    }
    return print_tool_output(_TOOL_NAME, output, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.dead_thread_sweep\n")
    sys.exit(2)
