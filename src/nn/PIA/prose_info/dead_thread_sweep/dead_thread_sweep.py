"""Delete dead comment threads and the records of decided suggestions in NN's Google Docs.

Plain code, no model. Without --apply it only lists them. Google keeps no copy of a deleted thread, so each one is
saved to a file, and the file read back, before nn-gdocs delete-dead-threads deletes it. That command reads the thread
again and refuses one that is no longer dead. After deleting in a doc, this reads the doc again and stops if the text of its
first tab changed or a thread that it didn't delete is gone.

The rules and promises are in prose_info__contract, section 10. It is separate from comment_thread_sweep, which promises
never to touch a thread that an agent started.

    uv run python -m nn.PIA.prose_info.dead_thread_sweep --doc ID_OR_URL --apply
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.PIA.prose_info.comment_thread_sweep.comment_thread_sweep import (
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
_DELETE_TIMEOUT_S = 60.0
_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
_TOOL_NAME = "dead_thread_sweep"
_DONE_RE = re.compile(r"Done\b")
_DOC_URL_RE = re.compile(r"/document/(?:u/\d+/)?d/([A-Za-z0-9_-]+)")
_CLOSED_STATUSES = {"comment": {"RESOLVED"}, "suggestion": {"ACCEPTED", "REJECTED"}}

ThreadKey = tuple[str, str]  # kind ("comment" or "suggestion") and ID


class _StopRunError(Exception):
    """Something went wrong after which no more threads may be deleted."""

    def __init__(self, *problems: dict[str, str]):
        super().__init__("; ".join(problem["error"] for problem in problems))
        self.problems = problems  # each has error, and id if it is about one thread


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
    stopped: bool = False
    unsettled: bool = False  # a deletion had no clear result, and the doc couldn't be read to find out


# --- Which threads are dead ---


def _posts(thread: dict[str, Any]) -> list[dict[str, Any]]:
    return [thread.get("headPost") or {}, *(thread.get("replies") or [])]


def _text(post: dict[str, Any]) -> str:
    return str(post.get("content") or "").strip()


def _time(raw: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def _threads(doc: dict[str, Any]) -> dict[ThreadKey, dict[str, Any]]:
    """Every thread of the doc by kind and ID: comments first, each kind in the order the threads were started."""
    found: dict[ThreadKey, dict[str, Any]] = {}
    for kind, list_key, id_key in (("comment", "comments", "commentId"), ("suggestion", "suggestion_threads", "suggestionId")):
        threads = doc.get(list_key)
        if not isinstance(threads, list) or not all(isinstance(t, dict) and t.get(id_key) for t in threads):
            raise SweepError(f"read gave no usable list of {list_key}")
        for thread in sorted(threads, key=lambda t: (str((t.get("headPost") or {}).get("createTime") or ""), t[id_key])):
            found[(kind, thread[id_key])] = thread
    return found


def _text_of_open_threads(threads: dict[ThreadKey, dict[str, Any]]) -> str:
    # A thread whose status is missing may be open.
    return "\n".join(_text(post) for (kind, _), thread in threads.items() if thread.get("status") not in _CLOSED_STATUSES[kind] for post in _posts(thread))


def _newest_time(thread: dict[str, Any]) -> datetime | None:
    """The newest createTime or updateTime of the thread's posts, or None if one can't be read."""
    raw = [t for post in _posts(thread) for t in (post.get("createTime") or "", post.get("updateTime")) if t is not None]
    times = [_time(t) for t in raw]
    return None if None in times else max(times)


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
    if newest is None:
        return ["a post has no readable time"]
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
        why.append("an open thread names this suggestion")
    if thread.get("status") == "OPEN":
        last = posts[-1]
        done = by_agent(last) and _DONE_RE.match(_text(last)) and "?" not in _text(last)
        if not done or last.get("deleted") is True or last.get("commentAction", "NO_COMMENT_ACTION_CHANGE") != "NO_COMMENT_ACTION_CHANGE":
            why.append("it is open, and its last post isn't an agent's Done without a question")
    return why


# --- Saving and deleting ---


def _save_copy(copies_dir: Path, doc_id: str, doc_title: str, threads: dict[ThreadKey, dict[str, Any]]) -> Path:
    """Save the threads in a new file that only this user can read, and check that it reads back the same."""
    now = datetime.now(UTC)
    copy = {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "saved_at_utc": now.isoformat(),
        "threads": [{"kind": kind, "id": thread_id, "thread": thread} for (kind, thread_id), thread in threads.items()],
    }
    path = copies_dir / doc_id / f"{now:%Y-%m-%dT%H%M%S.%fZ}.json"
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            json.dump(copy, file, ensure_ascii=False, indent=1)
            file.flush()
            os.fsync(file.fileno())
        same = json.loads(path.read_text(encoding="utf-8")) == copy
    except (OSError, ValueError) as exc:
        raise _StopRunError(
            {
                "error": f"The copy {path} couldn't be saved and read back, so nothing in this doc was deleted: {exc}. The run stopped here. Check the disk and --copies-dir, then run it again."
            }
        ) from exc
    if not same:
        raise _StopRunError(
            {"error": f"The copy {path} doesn't read back the same, so nothing in this doc was deleted. The run stopped here. Tell prose_info_manager."}
        )
    return path


def _make_deleter(nn_gdocs_bin: str, account: str | None) -> Callable[[str, ThreadKey, datetime], tuple[str, str]]:
    """Return a function that deletes one thread, if it has no post or edit newer than the given time, and gives nn-gdocs's status for it and the reason.

    nn-gdocs gives its result as JSON whatever the exit code, so make_gdocs_runner, which drops the output of a failed call, doesn't fit.
    """

    def _delete(doc_id: str, key: ThreadKey, newest: datetime) -> tuple[str, str]:
        kind, thread_id = key
        account_args = ["--account", account] if account else []
        command = [nn_gdocs_bin, *account_args, "delete-dead-threads", doc_id, f"--{kind}-id", thread_id, "--not-newer-than", newest.isoformat()]
        try:
            done = subprocess.run(command, check=False, capture_output=True, text=True, errors="replace", timeout=_DELETE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return "unknown", f"nn-gdocs gave no answer in {_DELETE_TIMEOUT_S:g} seconds"
        except OSError as exc:
            return "failed", f"nn-gdocs didn't run: {exc}"
        try:
            [thread] = json.loads(done.stdout)["threads"]
            if thread["id"] != thread_id:
                raise ValueError("the result is for another thread")
            return str(thread["status"]), str(thread.get("reason") or "")
        except (ValueError, KeyError, TypeError):
            said = " ".join((done.stderr or done.stdout).split())[:400]
            return "unknown", f"nn-gdocs gave no clear result (exit {done.returncode}): {said}"

    return _delete


def _next_step(doc_id: str) -> str:
    return (
        "The run stopped here, so later docs weren't swept. Run the same command with the same options, but with "
        f"--dry-run --doc {doc_id} in place of --apply and any --doc, to see what is left. Then run it with --apply --doc {doc_id}, "
        "and at last as you first ran it, for the remaining docs. "
        "If it stops the same way again, tell prose_info_manager."
    )


def _read(run_gdocs: Callable[[list[str]], Any], doc_id: str) -> tuple[dict[str, Any], dict[ThreadKey, dict[str, Any]]]:
    doc = run_gdocs(["read", doc_id, "--include-closed", "--link-addresses"])
    if not isinstance(doc, dict) or not isinstance(doc.get("text"), str):
        raise SweepError("read gave no text")
    return doc, _threads(doc)


def _delete_in_doc(
    run: _Run,
    doc: dict[str, Any],
    before: dict[ThreadKey, dict[str, Any]],
    records: dict[ThreadKey, dict[str, Any]],
    *,
    copies_dir: Path,
    run_gdocs: Callable[[list[str]], Any],
    delete: Callable[[str, ThreadKey, datetime], tuple[str, str]],
) -> None:
    """Save and delete these threads of one doc, then check the doc. Raises _StopRunError if the run must stop."""
    doc_id, doc_title = next((r["doc_id"], r["doc_title"]) for r in records.values())
    run.copies.append(str(_save_copy(copies_dir, doc_id, doc_title, {key: before[key] for key in records})))

    unclear: tuple[ThreadKey, str] | None = None
    said_deleted: list[ThreadKey] = []
    may_be_gone: set[ThreadKey] = set()
    for key, record in records.items():
        # nn-gdocs refuses a thread that has changed since the copy was saved.
        status, reason = delete(doc_id, key, _newest_time(before[key]))
        if status not in ("refused", "failed"):
            may_be_gone.add(key)
        if status == "deleted":
            said_deleted.append(key)
            run.deleted.append(record)
        elif status in ("refused", "not_found"):
            run.not_deleted.append({**record, "status": status, "why": [reason or status]})
        else:
            unclear = key, reason or status
            break

    def unclear_problems(next_step: str) -> list[dict[str, str]]:
        if not unclear:
            return []
        (_, thread_id), reason = unclear
        return [{"id": thread_id, "error": f"the deletion of {thread_id} failed or had no clear result: {reason}. {next_step}"}]

    try:
        doc_after, after = _read(run_gdocs, doc_id)
    except SweepError as exc:
        run.unsettled = unclear is not None and unclear[0] in may_be_gone
        unread = {"error": f"the doc couldn't be read again after the deletions, so it is unchecked: {exc}. {_next_step(doc_id)}"}
        raise _StopRunError(*unclear_problems(_next_step(doc_id)), unread) from exc

    if unclear and unclear[0] in may_be_gone and unclear[0] not in after:
        run.deleted.append(records[unclear[0]])
    still_there = [key for key in said_deleted if key in after]
    run.deleted[:] = [r for r in run.deleted if r["doc_id"] != doc_id or (r["kind"], r["id"]) not in still_there]
    lost = [thread_id for kind, thread_id in before if (kind, thread_id) not in after and (kind, thread_id) not in may_be_gone]
    # When a thread is gone that shouldn't be, no error may advise another deletion.
    next_step = "The run stopped here. Tell prose_info_manager before you run it with --apply again." if lost else _next_step(doc_id)
    problems = [{"id": thread_id, "error": f"nn-gdocs said that {thread_id} was deleted, but it is still there. {next_step}"} for _, thread_id in still_there]
    problems += unclear_problems(next_step)
    if lost:
        problems.append({"error": f"threads that this run didn't delete are gone: {', '.join(lost)}. {next_step}"})
    if doc_after["text"] != doc["text"]:
        problems.append(
            {"error": f"the doc's text changed during the deletions; someone may have edited it at that moment. Check its latest edits. {next_step}"}
        )
    if problems:
        raise _StopRunError(*problems)


# --- The run ---


def _docs_to_scan(config: SweepConfig, run_gdocs: Callable[[list[str]], Any], wanted: list[str] | None) -> list[tuple[str, str]]:
    listing = run_gdocs(["list-folder", config.folder_id])
    files = listing.get("files") if isinstance(listing, dict) else None
    if not isinstance(files, list):
        raise SweepError("list-folder gave no list of files")
    docs = {str(f["id"]): str(f.get("name") or "") for f in files if isinstance(f, dict) and f.get("id") and f.get("mimeType") == _GOOGLE_DOC_MIME}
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
        doc, threads = _read(run_gdocs, doc_id)
    except SweepError as exc:
        run.errors.append({"doc_id": doc_id, "doc_title": title, "error": str(exc)})
        return
    title = str(doc.get("title") or title)
    if _is_protected(doc_id, title, config):
        run.skipped_docs.append({"doc_id": doc_id, "doc_title": title, "reason": "protected_doc"})
        return

    run.docs_scanned += 1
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
        try:
            _delete_in_doc(run, doc, threads, records, copies_dir=copies_dir, run_gdocs=run_gdocs, delete=delete)
        except _StopRunError as exc:
            run.stopped = True
            run.errors.extend({"doc_id": doc_id, "doc_title": title, **problem} for problem in exc.problems)


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise ValueError
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.PIA.prose_info.dead_thread_sweep",
        allow_abbrev=False,  # --ap must not delete anything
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
    parser.add_argument("--max-delete", default=str(DEFAULT_MAX_DELETE), help=f"The most threads to delete in one run (default: {DEFAULT_MAX_DELETE}).")
    parser.add_argument("--min-age-hours", default="0", help="Keep a thread with a post or edit newer than this (default: 0).")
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
        try:
            max_delete = _positive_int(args.max_delete)
        except ValueError:
            raise SweepError(f"--max-delete must be a whole number of at least 1, not {args.max_delete!r}") from None
        try:
            min_age_hours = float(args.min_age_hours)
        except ValueError:
            min_age_hours = math.nan
        if not (math.isfinite(min_age_hours) and min_age_hours >= 0):
            raise SweepError(f"--min-age-hours must be a finite number of at least 0, not {args.min_age_hours!r}")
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
                max_delete=max_delete,
                min_age_hours=min_age_hours,
                copies_dir=Path(args.copies_dir),
                run_gdocs=run_gdocs,
                delete=_make_deleter(nn_gdocs_bin, args.account),
            )
            if run.stopped:
                break
    except SweepNotFoundError as exc:
        print(f"{_TOOL_NAME}: {exc}", file=sys.stderr)
        print(json.dumps({"output_state": "not_found", **base, "reasons": [str(exc)]}, indent=2, ensure_ascii=False))
        return 1
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = " ".join(str(exc).split()) or type(exc).__name__
        print(f"{_TOOL_NAME}: {reason}", file=sys.stderr)
        done = {"changed": bool(run.deleted), "deleted": run.deleted, "copies": run.copies}
        print(json.dumps({"output_state": "error", **base, **done, "reasons": [reason]}, indent=2, ensure_ascii=False))
        return 2

    for error in run.errors:
        print(f"{_TOOL_NAME}: {error['doc_title']}: {error['error']}", file=sys.stderr)
    lists = {name: getattr(run, name) for name in ("dead", "capped", "deleted", "not_deleted", "kept", "errors")}
    refused = [item["id"] for item in run.not_deleted if item["status"] == "refused"]
    if refused:
        print(f"{_TOOL_NAME}: nn-gdocs refused {', '.join(refused)}; not_deleted says why", file=sys.stderr)
    output = {
        "output_state": "error" if run.errors else "refused" if refused else "swept",
        **base,
        # In a dry run: whether --apply would change anything.
        "changed": bool(run.deleted if args.apply else run.dead) or (None if run.unsettled else False),
        "stopped": run.stopped,
        "run_at_utc": started.isoformat(),
        "min_age_hours": min_age_hours,
        "max_delete": max_delete,
        "counts": {"docs_scanned": run.docs_scanned, "docs_skipped": len(run.skipped_docs), **{name: len(items) for name, items in lists.items()}},
        **lists,
        "skipped_docs": run.skipped_docs,
        "copies": run.copies,
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 2 if run.errors else 1 if refused else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.PIA.prose_info.dead_thread_sweep\n")
    sys.exit(2)
