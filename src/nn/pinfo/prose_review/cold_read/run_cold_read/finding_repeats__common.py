"""Find which findings of several readers of one text are the same problem, so that they come out as one.

An AI judge gets the whole list. prose_review__contract, section 10, "One list without repeats", has the rules.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    JobRunner,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_job_in_empty_folder,
)

COLD_READ_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[6]
SETUP_FILE = COLD_READ_DIR / "finding_repeats__mini_agent_setup.json"
PROMPT_FILE = COLD_READ_DIR / "finding_repeats__prompt.md"
TRIES = 2


@dataclass(frozen=True)
class NamedFinding:
    """A finding as the judge gets it."""

    reader: str
    anchor: str
    problem: str
    shown_reader: str | None = None  # the name that the judge sees, if it isn't reader


@dataclass(frozen=True)
class Repeats:
    """Which findings are the same, by their places in the list that was judged."""

    groups: list[list[int]]
    cost_usd: float
    why_failed: str  # empty if the judge gave a usable answer


def read_judge_prompt() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8").rstrip()


def judge_repeats(
    findings: Sequence[NamedFinding],
    is_same: Callable[[NamedFinding, NamedFinding], bool],
    *,
    job_runner: JobRunner,
    pack_dir: Path,
    one_for_each_reader: bool = True,
) -> Repeats:
    """is_same decides if the judge fails twice. one_for_each_reader: ignore a group with two findings of one reader, because one of them would be lost."""
    setup = read_mini_agent_setup(SETUP_FILE)
    pack = build_mini_agent_context_pack(setup, REPO_ROOT)
    shown = [
        f'f{number}, {finding.shown_reader or finding.reader}, on "{_in_one_line(finding.anchor)}": {_in_one_line(finding.problem)}'
        for number, finding in enumerate(findings, 1)
    ]
    brief = "\n\n".join([read_judge_prompt(), *shown]) + "\n"
    cost_usd, why = 0.0, ""
    for _ in range(TRIES):
        record = run_job_in_empty_folder(job_runner, setup, pack, brief, pack_dir=pack_dir, folder_prefix="nn_finding_repeats_")
        cost_usd += record.get("cost_usd") or 0.0
        groups = _read_groups(record, len(findings))
        if groups is not None:
            return Repeats([group for group in groups if _can_join(group, findings, one_for_each_reader)], cost_usd, "")
        why = "; ".join(record.get("reasons") or []) or "its answer has no list of groups of the findings' IDs"
    return Repeats(group_by_rule(findings, is_same, one_for_each_reader), cost_usd, why)


def _in_one_line(text: str) -> str:
    """Other spaces stay, because a finding can be about them."""
    return " ".join(text.splitlines())


def _read_groups(record: dict[str, Any], count: int) -> list[list[int]] | None:
    answer = record.get("answer")
    if record.get("output_state") != "answered" or not isinstance(answer, dict) or answer.get("output_state") != "answered":
        return None
    groups, places = answer.get("groups"), {f"f{number}": number - 1 for number in range(1, count + 1)}
    if not isinstance(groups, list) or not all(isinstance(group, list) and all(isinstance(id_, str) and id_ in places for id_ in group) for group in groups):
        return None
    ids = [id_ for group in groups for id_ in group]
    return [[places[id_] for id_ in group] for group in groups] if len(ids) == len(set(ids)) else None


def _can_join(group: Sequence[int], findings: Sequence[NamedFinding], one_for_each_reader: bool) -> bool:
    readers = {findings[place].reader for place in group}
    return len(readers) > 1 and (len(readers) == len(group) or not one_for_each_reader)


def group_by_rule(findings: Sequence[NamedFinding], is_same: Callable[[NamedFinding, NamedFinding], bool], one_for_each_reader: bool) -> list[list[int]]:
    """Each finding joins the first group in which it is the same as every other one."""
    groups: list[list[int]] = []
    for place, finding in enumerate(findings):

        def fits(group: Sequence[int], finding: NamedFinding = finding) -> bool:
            others = [findings[other] for other in group]
            is_new = all(other.reader != finding.reader for other in others)
            return (is_new or not one_for_each_reader) and all(is_same(finding, other) for other in others)

        fitting = next((group for group in groups if fits(group)), None)
        if fitting is None:
            groups.append([place])
        else:
            fitting.append(place)
    return [group for group in groups if _can_join(group, findings, one_for_each_reader)]


if __name__ == "__main__":
    print("finding_repeats__common: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
