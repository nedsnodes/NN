"""The findings of a changed_paragraphs_cold_read, each with its place in the text, and those that are the same problem joined into one.

prose_review__contract, section 10, "In changed_paragraphs_cold_read", has the rules.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import JobRunner
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import is_same_finding
from nn.pinfo.prose_review.cold_read.run_cold_read.finding_repeats__common import NamedFinding, Repeats, group_by_rule, judge_repeats

PLACE_READER = "place_reader"
PAGE_READER = "page_reader"
GENERAL_READER = "general_prompt_reader"
NAME_READER = "name_reader"
CONFLICT_CHECK = "glossary_conflict_check"
# The finding of the first of them stays when several are joined. The other two readers look for something else.
ORDER_OF_RULE = (PLACE_READER, PAGE_READER, GENERAL_READER)
ORDER_OF_JUDGE = (GENERAL_READER, PLACE_READER, PAGE_READER)
JUDGES_AT_ONCE = 10  # only a file of messages has more than one


@dataclass(frozen=True)
class PlacedFinding:
    where: tuple[int, float]  # the line and the place in it
    reader: str
    finding: dict[str, Any]
    job: int = 1  # which of the several place_readers, or general_prompt_readers, gave it
    joined: tuple[PlacedFinding, ...] = ()
    is_judged: bool = False  # whether a judge has said which others are the same

    @property
    def found_by(self) -> list[str]:
        return list(dict.fromkeys(finding.reader for finding in (self, *self.joined)))


SectionOf = Callable[[PlacedFinding], Hashable]


@dataclass(frozen=True)
class JudgedFindings:
    findings: list[PlacedFinding]
    cost_usd: float
    warnings: list[str]


def _name(finding: PlacedFinding) -> NamedFinding:
    return NamedFinding(finding.reader, str(finding.finding["anchor"] or ""), finding.finding["problem"])


def _name_for_judge(findings: Sequence[PlacedFinding]) -> list[NamedFinding]:
    """Each place_reader, and each general_prompt_reader, with a name of its own, because the prompt tells the judge to take only one finding of each reader."""
    jobs: dict[str, list[int]] = {}
    named = []
    for finding in findings:
        of_reader = jobs.setdefault(finding.reader, [])
        if finding.job not in of_reader:
            of_reader.append(finding.job)
        number = of_reader.index(finding.job) + 1
        named.append(replace(_name(finding), shown_reader=finding.reader if number == 1 else f"{finding.reader}_{number}"))
    return named


def _is_same(one: NamedFinding, other: NamedFinding) -> bool:
    return is_same_finding(asdict(one), asdict(other))


def _join(findings: Sequence[PlacedFinding], groups: Sequence[Sequence[int]], order: Sequence[str]) -> list[PlacedFinding]:
    result = [finding for place, finding in enumerate(findings) if not any(place in group for group in groups)]
    for group in groups:
        first, *others = sorted((findings[place] for place in group), key=lambda finding: (order.index(finding.reader), finding.where))
        result.append(replace(first, joined=tuple(others)))
    return result


def _list_by_section(findings: Sequence[PlacedFinding], section_of: SectionOf) -> list[list[PlacedFinding]]:
    lists: dict[Hashable, list[PlacedFinding]] = {}
    for finding in findings:
        lists.setdefault(section_of(finding), []).append(finding)
    return list(lists.values())


def join_by_rule(findings: Sequence[PlacedFinding], section_of: SectionOf) -> list[PlacedFinding]:
    """section_of: in a file of messages, the finding's message. An agent gets only one of them, so findings of two are never the same."""
    result = [finding for finding in findings if finding.reader not in ORDER_OF_RULE]
    for found in _list_by_section([finding for finding in findings if finding.reader in ORDER_OF_RULE], section_of):
        result += _join(found, group_by_rule([_name(finding) for finding in found], _is_same, one_for_each_reader=False), ORDER_OF_RULE)
    return result


def join_by_judge(findings: Sequence[PlacedFinding], section_of: SectionOf, *, job_runner: JobRunner, pack_dir: Path) -> JudgedFindings:
    """section_of: as in join_by_rule. Each message has a judge of its own.

    A finding whose quote wasn't found isn't given to it, as in run_cold_read: if it stood for the others, nobody could place their comment.
    """
    joinable = [finding for finding in findings if finding.reader in ORDER_OF_JUDGE and finding.finding["anchor_found"]]
    to_judge = [found for found in _list_by_section(joinable, section_of) if len({finding.reader for finding in found}) > 1]

    def judge(found: Sequence[PlacedFinding]) -> Repeats:
        return judge_repeats(_name_for_judge(found), _is_same, job_runner=job_runner, pack_dir=pack_dir, one_for_each_reader=False)

    with ThreadPoolExecutor(JUDGES_AT_ONCE) as pool:
        verdicts = list(pool.map(judge, to_judge))
    judged = {id(finding) for found in to_judge for finding in found}
    result, warnings = [finding for finding in findings if id(finding) not in judged], []
    for found, verdict in zip(to_judge, verdicts, strict=True):
        for finding in _join(found, verdict.groups, ORDER_OF_JUDGE):
            where = min(one.where for one in (finding, *finding.joined))
            result.append(replace(finding, where=where, is_judged=not verdict.why_failed))
        if verdict.why_failed:
            warnings.append(
                f"The judge that finds which readers named the same problem gave no usable answer: {verdict.why_failed.rstrip('.')}. "
                "So a simple rule joined them, and some problems may stand in the list twice."
            )
    return JudgedFindings(result, sum(verdict.cost_usd for verdict in verdicts), warnings)


if __name__ == "__main__":
    print("paragraph_findings_join: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
