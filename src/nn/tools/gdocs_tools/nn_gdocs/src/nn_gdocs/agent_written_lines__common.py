"""Keep which lines each direct edit of nn-gdocs changed in a doc that has a watcher, so that human-edits-watch doesn't report them as a person's.

The edit writes one small file into a folder beside the watcher's state file. The watcher takes the files over, in order, into the lines that it compares
the doc with. A person's edit must never be taken for an agent's. So an edit is kept only if nobody else can have written between the two reads that it is
taken from, and of an edit only the lines are taken over that read, right before it, as the watcher expects.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import time
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from nn_gdocs.doc_body_elements__common import _flatten_tabs
from nn_gdocs.human_edits_doc_snapshot__common import parse_doc_snapshot
from nn_gdocs.human_edits_watch_state__common import default_state_file_path


def _folder(state_file: Path) -> Path:
    return state_file.with_suffix(".agent_writes")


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


def read_before_watched_edit(read_doc: Callable[[], dict[str, Any]], doc_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """The doc right before a direct edit, if a watcher will want to know what the edit changed, else None.

    An edit that names no revision gives None: someone else could write between this read and the edit.
    """
    control = payload.get("writeControl") or {}
    revision = control.get("requiredRevisionId")
    if not revision or control.get("writeMode") == "SUGGEST" or not default_state_file_path(doc_id).exists():
        return None
    with contextlib.suppress(Exception):  # the edit doesn't depend on this
        raw = read_doc()
        if raw.get("revisionId") == revision:
            return raw
    return None


def keep_agent_written_lines(read_doc: Callable[[], dict[str, Any]], doc_id: str, before: dict[str, Any], revision_after: str | None) -> None:
    """Keep which lines the edit changed that led from ``before`` to ``revision_after``, unless someone has written since."""
    with contextlib.suppress(Exception):  # the edit has landed, and its result must reach the caller
        after = read_doc()
        if not revision_after or after.get("revisionId") != revision_after:
            return
        lines_after = _lines_by_tab(after)
        edit: dict[str, Any] = {}
        for tab_id, old in _lines_by_tab(before).items():
            new = lines_after.get(tab_id, [])
            if old != new:
                edit[tab_id] = _changes_between(old, new)
        if not edit:
            return
        folder = _folder(default_state_file_path(doc_id))
        folder.mkdir(exist_ok=True)
        path = folder / f"{time.time_ns()}_{os.getpid()}.json"
        unfinished = path.with_suffix(".tmp")
        unfinished.write_text(json.dumps(edit, ensure_ascii=False), encoding="utf-8")
        unfinished.replace(path)


def load_agent_edits(state_file: Path | None) -> dict[Path, dict[str, Any]]:
    """The kept edits of the doc by their files, the oldest first."""
    if state_file is None:
        return {}
    return {path: json.loads(path.read_text(encoding="utf-8")) for path in sorted(_folder(state_file).glob("*.json"))}


def forget_agent_edits(edits: dict[Path, dict[str, Any]]) -> None:
    for path in edits:
        path.unlink(missing_ok=True)


def take_over_agent_lines(lines: list[str], edits: dict[Path, dict[str, Any]], tab_id: str | None) -> list[str]:
    """Return ``lines`` as they read after the agents' edits, without the lines that a person had changed before an agent did."""
    for edit in edits.values():
        if tab := edit.get(tab_id or ""):
            lines = _take_over(lines, **tab)
    return lines


def take_over_changes_between(lines: list[str], old: list[str], new: list[str]) -> list[str]:
    """The same for one change by an agent, which led from ``old`` to ``new``."""
    return _take_over(lines, **_changes_between(old, new))


def _take_over(lines: list[str], hashes_before: list[str], changes: list[Any]) -> list[str]:
    place: dict[int, int] = {}  # of a line before the edit: where it stands in lines, if it reads there as it did before the edit
    for block in SequenceMatcher(None, hashes_before, [_hash(line) for line in lines], autojunk=False).get_matching_blocks():
        place |= {block.a + n: block.b + n for n in range(block.size)}

    gone: set[int] = set()
    added: dict[int, list[str]] = {}
    for start, end, old, new in changes:
        expected = [n for n in range(start, end) if n in place]
        if expected:
            at = place[expected[0]]
        elif start - 1 not in place and end in place:
            at = place[end]
        else:
            at = max((there + 1 for n, there in place.items() if n < start), default=0)
        if new and not expected and lines[at : at + len(new)] == new:
            continue  # the watcher read the doc after this edit, before the edit was kept
        if len(new) == end - start:
            taken = [line for n, line in zip(range(start, end), new, strict=True) if n in place]
        else:
            taken = list(new)
            for n in range(start, end):
                if n not in place and taken:  # what the agent made of a person's line stays to be reported
                    taken.remove(max(taken, key=lambda line, was=old[n - start]: SequenceMatcher(None, was, line, autojunk=False).ratio()))
        gone |= {place[n] for n in expected}
        added.setdefault(at, []).extend(taken)

    result: list[str] = []
    for n, line in enumerate([*lines, None]):
        result += added.get(n, [])
        if line is not None and n not in gone:
            result.append(line)
    return result


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
