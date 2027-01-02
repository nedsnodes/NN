"""Which programs are due for a comparison with their contract, for compare_due: those never compared, and those whose code has grown since.

Everything here only reads: the worktree, its Git history, and the texts and records that the caller passes in.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.code_to_design.design_code_differences_find.texts_to_compare import (
    CODE_FOLDER,
    CODE_SUFFIXES,
    CompareInputError,
    ContractSection,
    find_code_files,
    find_contract_title,
    find_program_files,
    is_test,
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
    names = {path.stem for path in code_files} | {name for path in code_files for name in path.relative_to(CODE_FOLDER).parent.parts}
    in_headings = {word for sections in contracts.values() for section in sections for word in re.findall(r"\w+", section.heading)}
    programs = []
    for name in sorted(names & in_headings):
        try:
            files = find_program_files(name, code_files)
            sections = pick_sections(name, contracts[find_contract_title(files, contracts)], None)
        except CompareInputError:
            continue
        programs.append(Program(name, frozenset(map(str, files)), frozenset(section.heading for section in sections)))
    # A larger program goes if a smaller one in it has a section that its own leave out; then each smaller one goes that is part of a larger one.
    whole = [program for program in programs if not any(other.files < program.files and not other.sections <= program.sections for other in programs)]
    return [program for program in whole if not any(other.files > program.files for other in whole)]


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


def is_code_of(program: Program, path: Path) -> bool:
    """Whether the file is or was code of the program: one that has been deleted isn't among its files any more."""
    return path.suffix in CODE_SUFFIXES and not is_test(path) and (path.stem == program.name or program.name in path.parent.parts)


def find_due_programs(
    programs: Sequence[Program],
    comparisons: Sequence[Mapping[str, Any]],
    findings: Sequence[Mapping[str, Any]],
    diffs_since: Callable[[str], list[str]],
) -> list[DueProgram]:
    """The due programs, those never compared first, then by changed lines, most first.

    diffs_since: from a commit to now, git diff --numstat -z of the two states, and of what main changed since the commit's branch left it. None of
    them if Git doesn't have the commit. A comparison made on a branch is why there are two: before its merge only the second leaves out the
    branch's own lines, and after it only the first."""
    last = {comparison["program"]: comparison for comparison in comparisons}
    undecided = {(finding["program"], finding["found_at"]) for finding in findings if finding["answer"] is None}
    counts: dict[str, list[dict[str, int]]] = {}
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
            counts[commit] = [count_changed_lines(numstat) for numstat in diffs_since(commit)]
        sums = [sum(count for file, count in changed.items() if is_code_of(program, Path(file))) for changed in counts[commit]]
        lines = min(sums, default=None)
        if lines is None or lines > LINES_LIMIT:
            due.append(DueProgram(program.name, lines))
    return sorted(due, key=lambda program: (program.lines is not None, -(program.lines or 0), program.name))


if __name__ == "__main__":
    print(f"due_programs isn't a command ({CODE_FOLDER}): run uv run python -m nn.code_to_design.design_code_differences_find compare_due", file=sys.stderr)
    sys.exit(2)
