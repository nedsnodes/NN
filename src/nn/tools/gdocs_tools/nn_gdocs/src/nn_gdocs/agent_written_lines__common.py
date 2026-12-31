"""Keep which lines each direct edit of nn-gdocs changed in a doc that has a watcher, so that human-edits-watch doesn't report them as a person's.

Each such edit leaves one small file in a folder beside the watcher's state file. The watcher takes the files over, in order, into the lines that it compares
the doc with. A person's edit must never be taken for an agent's. So the lines are kept only if nobody else can have written between the two reads that
they are taken from, and only those are taken over that read, right before the edit, as the watcher expects. Where the edit wrote over
a person's change so that the comparison no longer shows it, the watcher gets the lines to report.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from nn_gdocs import log_unusual_event
from nn_gdocs.doc_body_elements__common import _flatten_tabs
from nn_gdocs.human_edits_doc_snapshot__common import parse_doc_snapshot
from nn_gdocs.human_edits_watch_state__common import default_state_file_path

_LAST_WRITE = "last_write"  # an empty file, whose time counts


def _folder(state_file: Path) -> Path:
    return state_file.with_suffix(".agent_writes")


def note_agent_write(doc_id: str) -> None:
    """Note the time of a write to a doc that has a watcher, right before and right after it, so that the watcher knows of it whatever comes between."""
    state_file = default_state_file_path(doc_id)
    if state_file.exists():
        with contextlib.suppress(OSError):  # the write doesn't depend on this
            _folder(state_file).mkdir(exist_ok=True)
            (_folder(state_file) / _LAST_WRITE).touch()


def last_agent_write_time(state_file: Path | None) -> float | None:
    """When nn-gdocs last wrote to the doc, by the clock of time.time()."""
    with contextlib.suppress(FileNotFoundError):
        return (_folder(state_file) / _LAST_WRITE).stat().st_mtime if state_file else None
    return None


def _hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()[:16]


def _lines_by_tab(raw: dict[str, Any]) -> dict[str, list[str]]:
    tab_ids = [tab.get("tabProperties", {}).get("tabId") for tab in _flatten_tabs(raw.get("tabs") or [])] or [None]
    return {str(tab_id or ""): parse_doc_snapshot(raw, tab_id=tab_id, tab_id_only=True).non_answer_lines for tab_id in tab_ids}


def _changes_between(old: list[str], new: list[str]) -> dict[str, Any]:
    opcodes = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    return {
        "hashes_before": [_hash(line) for line in old],
        "changes": [[i1, i2, old[i1:i2], new[j1:j2]] for kind, i1, i2, j1, j2 in opcodes if kind != "equal"],
    }


def read_before_watched_edit(read_doc: Callable[[], dict[str, Any]], doc_id: str, revision: str | None) -> dict[str, Any] | None:
    """The doc right before a direct edit, if a watcher will want to know what the edit changed, else None.

    ``revision`` is the one that the edit requires. If it requires none, the caller has it require the revision of the doc that this returns.
    """
    if not default_state_file_path(doc_id).exists():
        return None
    with contextlib.suppress(Exception):  # the edit doesn't depend on this
        raw = read_doc()
        if raw.get("revisionId") and revision in (None, raw["revisionId"]):
            return raw
    return None


def keep_agent_edit(read_doc: Callable[[], dict[str, Any]], doc_id: str, before: dict[str, Any] | None, revision_after: str | None) -> None:
    """Keep which lines a direct edit changed in a doc that has a watcher.

    If somebody else may have written between ``before`` and the edit, or since, only that is kept: some lines are the agent's, and nobody can tell which.
    """
    state_file = default_state_file_path(doc_id)
    if not state_file.exists():
        return
    tabs = None
    try:
        after = read_doc()
        if before and revision_after and after.get("revisionId") == revision_after:
            lines_after = _lines_by_tab(after)
            tabs = {tab_id: _changes_between(old, new) for tab_id, old in _lines_by_tab(before).items() if old != (new := lines_after.get(tab_id, []))}
    except Exception as error:  # noqa: BLE001 - the edit has landed, and its result must reach the caller
        log_unusual_event("f02219c0fc354734aed9f36588eaa150", "outside_service_failed", "Which lines an agent's edit changed can't be read", error)
    if tabs == {}:
        return
    try:
        path = _folder(state_file) / f"{time.time_ns()}_{os.getpid()}.json"
        unfinished = path.with_suffix(".tmp")
        try:
            unfinished.write_text(
                json.dumps({"revision_after": revision_after, "tabs": tabs or {}, "has_known_lines": tabs is not None}, ensure_ascii=False), encoding="utf-8"
            )
            unfinished.replace(path)
        finally:
            unfinished.unlink(missing_ok=True)
    except OSError as error:
        log_unusual_event("b8e59b6f6aca47b8b1441a119615c5ef", "file_unusable", "The lines that an agent's edit changed can't be kept for the watcher", error)


def load_agent_edits(state_file: Path | None) -> dict[Path, dict[str, Any]]:
    """The kept edits of the doc by their files, the oldest first."""
    if state_file is None:
        return {}
    return {path: json.loads(path.read_text(encoding="utf-8")) for path in sorted(_folder(state_file).glob("*.json"))}


def forget_agent_edits(paths: Iterable[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def has_edit_with_unknown_lines(edits: dict[Path, dict[str, Any]]) -> bool:
    return not all(edit.get("has_known_lines", True) for edit in edits.values())  # a file from before 2026-12-31 doesn't say it


def take_over_agent_lines(lines: list[str], edits: dict[Path, dict[str, Any]], tab_id: str | None) -> tuple[list[str], list[str]]:
    """Return ``lines`` as they read after the agents' edits, and what the comparison with them no longer shows of a person's changes, as lines of a text event.

    The first list has a line that a person changed as it was before that change.
    """
    overwritten: list[str] = []
    for edit in edits.values():
        if tab := edit["tabs"].get(tab_id or ""):
            lines, more = _take_over(lines, **tab)
            overwritten += more
    return lines, overwritten


def take_over_changes_between(lines: list[str], old: list[str], new: list[str]) -> tuple[list[str], list[str]]:
    """The same for one change by an agent, which led from ``old`` to ``new``."""
    return _take_over(lines, **_changes_between(old, new))


def _take_over(lines: list[str], hashes_before: list[str], changes: list[Any]) -> tuple[list[str], list[str]]:
    place: dict[int, int] = {}  # of a line before the edit: where it stands in lines, if it reads there as it did before the edit
    for block in SequenceMatcher(None, hashes_before, [_hash(line) for line in lines], autojunk=False).get_matching_blocks():
        place |= {block.a + n: block.b + n for n in range(block.size)}

    gone: set[int] = set()
    added: dict[int, list[str]] = {}
    overwritten: list[str] = []
    for start, end, old, new in changes:
        expected = [n for n in range(start, end) if n in place]
        # The lines of the watcher that a person took out or changed here.
        low = max((n for n in place if n < start), default=-1)
        high = min((n for n in place if n >= end), default=len(hashes_before))
        gap_start, gap_end = place.get(low, -1) + 1, place.get(high, len(lines))
        gap = Counter(lines[gap_start:gap_end]) - Counter(lines[place[n]] for n in expected)

        again = Counter(new) & gap  # a person had taken these lines out
        if len(expected) < end - start:  # a person had put in or changed some of the old lines: any of the new ones may stand for them
            overwritten += [f"- {old[n - start]}" for n in range(start, end) if n not in place]
            overwritten += [f"+ {line}" for line in new]
        overwritten += [f"- {line}" for line in again]
        taken = list((Counter(new) - again).elements()) if again else new
        gone |= {place[n] for n in expected}
        # Below as many of these lines as the doc had, right before the edit, of a person's lines above the change.
        at = place[expected[0]] if expected else min(gap_start + start - low - 1, gap_end)
        added.setdefault(at, []).extend(taken)

    result: list[str] = []
    for n, line in enumerate([*lines, None]):
        result += added.get(n, [])
        if line is not None and n not in gone:
            result.append(line)
    return result, overwritten


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
