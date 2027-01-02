"""When one of NN's glossaries changes, compare its changed entries with all entries of all glossaries, with glossary_conflict_check.

Its conflicts are advice, so a check that fails gives a warning, and the read goes on without it.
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
from nn.pinfo.prose_review.changed_paragraphs_cold_read.doc_changed_paragraphs import DocChange
from nn.pinfo.prose_review.changed_paragraphs_cold_read.text_change_find import Change, words_to_compare
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import words_without_marks
from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import list_lines_with_rows, show_link_words
from nn.pinfo.prose_review.glossary_read__common import Glossary

CONFLICT_CHECK_COMMAND = "uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_conflict_check"
TIME_LIMIT_S = 60  # for both tries together. One takes 5 to 60 seconds, and nobody should wait longer for advice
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
    if conflicts is None and records and records[-1].get("state") == "timed_out":
        # The mini-agent's own reason says to raise timeout_s, but the time left here decides.
        why_failed = f"it didn't finish within the {TIME_LIMIT_S} seconds that changed_paragraphs_cold_read gives it"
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
            f"{conflict.what_goes_wrong.strip()} Possible fix: {conflict.fix.strip()}"
        )
        findings.append((this.last_line, {"anchor": this.entry.names[0].replace("\\", ""), "problem": problem, "anchor_found": True}))
    return findings


def find_entries_to_compare(title: str, text: str, doc: DocChange | None, change: Change, glossaries: Sequence[Glossary]) -> EntriesToCompare | None:
    """None if the page is no glossary of NN's, or no entry of it has changed."""
    if title not in [glossary.name for glossary in glossaries]:
        return None
    texts = [(glossary.name, glossary.text if glossary.name != title else doc.page_text if doc else text) for glossary in glossaries]

    def words_of(line: str) -> str:
        words = words_to_compare(show_link_words(line), in_code=False)  # the rows are read without the links' addresses
        return words_without_marks(words) if doc and doc.has_text_from_file else words

    to_compare = find_changed_entries(
        title,
        texts,
        [words_of(line.text) for line in change.lines],
        {words_of(change.paragraph(number).text) for number in change.changed},
        words_of=words_of,
        cells_are_lines=doc is not None,
    )
    return to_compare if to_compare.changed else None


def list_glossary_files(title: str, file: str, glossaries: Sequence[Glossary], repo: Path) -> list[str]:
    """The files that glossary_conflict_check needs to see a change that is only in this file."""
    return [file if glossary.name == title else str(repo / glossary.listed.file) for glossary in glossaries]


if __name__ == "__main__":
    print("changed_paragraphs_cold_read: run it as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
