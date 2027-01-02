"""Which programs are due for a comparison with their contract, for compare_due: those never compared, and those whose code has grown since.

Everything here only reads: the worktree, its Git history, and the texts and records that the caller passes in.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.code_to_design.design_code_differences_find.texts_to_compare import (
    CODE_FOLDER,
    CompareInputError,
    ContractSection,
    find_code_files,
    find_contract_title,
    find_program_files,
    pick_sections,
)

LINES_LIMIT = 400


@dataclass(frozen=True)
class Program:
    name: str
    files: frozenset[str]
    sections: frozenset[str]  # the headings of its own sections in the contract


@dataclass(frozen=True)
class DueProgram:
    name: str
    lines: int | None  # changed since the last comparison; None if there is none that Git can count from


def find_programs(repo: Path, contracts: Mapping[str, list[ContractSection]]) -> list[Program]:
    """The programs that compare finds by their name alone. contracts: the sections of each contract, by its title."""
    code_files = find_code_files(repo)
    names = {path.stem for path in code_files} | {path.parent.name for path in code_files}
    programs = []
    for name in sorted(names):
        try:
            files = find_program_files(name, code_files)
            sections = pick_sections(name, contracts[find_contract_title(files, contracts)], None)
        except CompareInputError:
            continue
        programs.append(Program(name, frozenset(map(str, files)), frozenset(section.heading for section in sections)))
    return [program for program in programs if not any(takes_the_place_of(other, program) for other in programs)]


def takes_the_place_of(one: Program, other: Program) -> bool:
    """Whether only one of the two is compared, and it is this one: the larger, unless its own sections leave out those of the smaller."""
    if one.files > other.files:
        return one.sections >= other.sections
    return one.files < other.files and not one.sections <= other.sections


def count_changed_lines(numstat: str) -> dict[str, int]:
    """The lines added plus deleted in each file, by its new name, from git diff --numstat -z."""
    lines = {}
    fields = iter(numstat.split("\0"))
    for field in fields:
        if not field:
            continue
        added, deleted, path = field.split("\t", 2)
        if not path:  # a moved file: its old and its new name follow
            next(fields)
            path = next(fields)
        lines[path] = 0 if added == "-" else int(added) + int(deleted)
    return lines


def find_due_programs(
    programs: Sequence[Program],
    comparisons: Sequence[Mapping[str, Any]],
    findings: Sequence[Mapping[str, Any]],
    diff_since: Callable[[str], str | None],
) -> list[DueProgram]:
    """The due programs, those never compared first, then by changed lines, most first.

    diff_since: git diff --numstat -z from a commit to now, or None if Git doesn't have the commit."""
    last = {comparison["program"]: comparison for comparison in comparisons}
    undecided = {(finding["program"], finding["found_at"]) for finding in findings if finding["answer"] is None}
    counts: dict[str, dict[str, int] | None] = {}
    due = []
    for program in programs:
        comparison = last.get(program.name)
        if comparison is None:
            due.append(DueProgram(program.name, None))
            continue
        if (program.name, comparison["compared_at"]) in undecided:
            continue
        commit = comparison["commit"]
        if commit not in counts:
            numstat = diff_since(commit)
            counts[commit] = None if numstat is None else count_changed_lines(numstat)
        changed = counts[commit]
        lines = None if changed is None else sum(changed.get(file, 0) for file in program.files)
        if lines is None or lines > LINES_LIMIT:
            due.append(DueProgram(program.name, lines))
    return sorted(due, key=lambda program: (program.lines is not None, -(program.lines or 0), program.name))


if __name__ == "__main__":
    print(f"due_programs isn't a command ({CODE_FOLDER}): run uv run python -m nn.code_to_design.design_code_differences_find compare_due", file=sys.stderr)
    sys.exit(2)
