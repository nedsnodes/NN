"""When one of NN's glossaries changes, compare its changed entries with all entries of all glossaries, with glossary_conflict_check.

Its conflicts are advice, so a check that fails gives a warning, and the quick read goes on without it.
"""

from __future__ import annotations

import re
import shlex
import sys
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentSetup, read_mini_agent_setup
from nn.pinfo.glossaries.glossary_conflict_check.glossary_conflict_check import SETUP_FILE, Conflict, find_conflicts
from nn.pinfo.glossaries.glossary_conflict_check.glossary_entries import GlossaryEntry, read_entries
from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import list_lines_with_rows

CONFLICT_CHECK_COMMAND = "uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_conflict_check"
TIME_LIMIT_S = 30  # for both tries together: the readers of a quick read take about ten seconds, and nobody should wait much longer for advice
ENTRY_ID = re.compile(r"\be\d+\b")
CELL_BORDER = re.compile(r"(?<!\\)\|")

JobRunner = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class ChangedEntry:
    entry: GlossaryEntry
    last_line: int  # the number of its last line in the new text


@dataclass(frozen=True)
class EntriesToCompare:
    entries: list[GlossaryEntry]  # of all glossaries
    changed: dict[int, ChangedEntry]  # by the entry's number


@dataclass(frozen=True)
class ConflictsFound:
    conflicts: list[Conflict]
    cost_usd: float = 0.0
    why_failed: str = ""


def find_changed_entries(
    glossary: str,
    glossaries: Sequence[tuple[str, str]],
    lines: Sequence[str],
    changed_lines: Collection[str],
    *,
    words_of: Callable[[str], str],
    cells_are_lines: bool,
) -> EntriesToCompare:
    """glossaries: the name and the text of each, with the changed one as it is now. lines: the new text's, as words_of gives each.

    cells_are_lines: whether the new text has each cell of a table on lines of its own, as nn-gdocs check_cold_read gives it, or each row on one line.
    """
    entries = read_entries(glossaries)
    rows = [line for line, row in list_lines_with_rows(dict(glossaries)[glossary]) if row and row.names]
    changed, search_from = {}, 0
    for entry, row in zip([entry for entry in entries if entry.glossary == glossary], rows, strict=True):
        shown = _list_cell_lines(row) if cells_are_lines else [row]
        own_lines = [words_of(line) for line in shown]
        if changed_lines_here := [line for line in own_lines if line and line in changed_lines]:
            starts = (start for start in range(search_from, len(lines)) if list(lines[start : start + len(own_lines)]) == own_lines)
            start = next(starts, None)
            last_line = lines.index(changed_lines_here[-1]) if start is None else start + len(own_lines) - 1
            changed[entry.number] = ChangedEntry(entry, last_line)
            search_from = search_from if start is None else last_line + 1
    return EntriesToCompare(entries, changed)


def _list_cell_lines(row: str) -> list[str]:
    cells = CELL_BORDER.split(row.strip())[1:-1]
    return [line for cell in cells for line in cell.replace(r"\|", "|").splitlines() if line.strip()]


def compare_changed_entries(to_compare: EntriesToCompare, home: Path, job_runner: JobRunner) -> ConflictsFound:
    deadline = time.monotonic() + TIME_LIMIT_S
    records: list[dict[str, Any]] = []

    def run_in_time(setup: MiniAgentSetup, *job: Any, **folders: Any) -> dict[str, Any]:
        seconds_left = int(deadline - time.monotonic())
        if records and seconds_left < 1:
            return records[-1]  # no second try: find_conflicts then gives the reason of the first one
        records.append(job_runner(replace(setup, timeout_s=min(setup.timeout_s, seconds_left)), *job, **folders))
        return records[-1]

    try:
        conflicts, _, why_failed = find_conflicts(to_compare.entries, to_compare.changed.keys(), read_mini_agent_setup(SETUP_FILE), home, run_in_time)
    except OSError as error:  # such as a full /tmp
        conflicts, why_failed = None, f"it couldn't start: {error}"
    cost_usd = sum(record.get("cost_usd") or 0.0 for record in records)
    return ConflictsFound(conflicts or [], cost_usd, why_failed)


def build_failure_warning(found: ConflictsFound, to_compare: EntriesToCompare, files: Sequence[str]) -> str:
    """files: the glossaries' files, if the change is in a file and not yet in the Google Doc."""
    names = [changed.entry.names[0] for changed in to_compare.changed.values()]
    command = " ".join([CONFLICT_CHECK_COMMAND, *(f"--file {shlex.quote(file)}" for file in files), *(f"--term {shlex.quote(name)}" for name in names)])
    return (
        f"glossary_conflict_check gave no usable answer: {found.why_failed.rstrip('.')}. So the changed entries weren't compared with the other entries of NN's glossaries. "
        f"The rest of this result holds. To compare them, which takes about a minute, run: {command}"
    )


def list_conflict_findings(found: ConflictsFound, to_compare: EntriesToCompare) -> list[tuple[int, dict[str, Any]]]:
    """For each conflict, the last line of the changed entry that it is listed at, and the finding, without its section."""
    names = {f"e{entry.number}": entry.names[0] for entry in to_compare.entries}

    def with_names(text: str) -> str:
        """The mini-agent may call an entry by its ID in the brief, which nobody else knows."""
        return ENTRY_ID.sub(lambda id_: names.get(id_[0], id_[0]), text.strip())

    findings, seen = [], set()
    for conflict in found.conflicts:
        numbers = frozenset(entry.number for entry in conflict.pair)
        if numbers in seen:
            continue
        seen.add(numbers)
        # If both entries have changed, the first one in the text.
        this = to_compare.changed[min(number for number in numbers if number in to_compare.changed)]
        other = next(entry for entry in conflict.pair if entry != this.entry)
        problem = (
            f"glossary_conflict_check: {conflict.verdict}, with the entry {other.names[0]} of {other.glossary}. "
            f"{with_names(conflict.what_goes_wrong)} Possible fix: {with_names(conflict.fix)}"
        )
        findings.append((this.last_line, {"anchor": this.entry.names[0].replace("\\", ""), "problem": problem, "anchor_found": True}))
    return findings


if __name__ == "__main__":
    print("changed_paragraphs_cold_read: run it as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
