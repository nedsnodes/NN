"""Join the findings of a run_cold_read that are the same problem."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import JobRunner
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ListedFinding, can_be_joined, is_same_finding, join_findings
from nn.pinfo.prose_review.cold_read.run_cold_read.finding_repeats__common import NamedFinding, Repeats, judge_repeats

JUDGES_AT_ONCE = 10  # only a file of messages has more than one


@dataclass(frozen=True)
class JoinedFindings:
    findings: list[ListedFinding]
    cost_usd: float
    warnings: list[str]


def join_repeats(listed: Sequence[ListedFinding], *, job_runner: JobRunner, pack_dir: Path) -> JoinedFindings:
    """In a file of messages, each section has a judge of its own."""
    lists: dict[object, list[ListedFinding]] = {}
    for finding in filter(can_be_joined, listed):
        lists.setdefault(finding.section, []).append(finding)
    lists = {section: findings for section, findings in lists.items() if len({finding.reader for finding in findings}) > 1}

    def judge(findings: Sequence[ListedFinding]) -> Repeats:
        named = [NamedFinding(f.reader, str(f.finding["anchor"]), f.finding["problem"]) for f in findings]
        return judge_repeats(named, lambda one, other: is_same_finding(asdict(one), asdict(other)), job_runner=job_runner, pack_dir=pack_dir)

    with ThreadPoolExecutor(JUDGES_AT_ONCE) as pool:
        verdicts = list(pool.map(judge, lists.values()))
    in_lists = {id(finding) for findings in lists.values() for finding in findings}
    result, warnings = [finding for finding in listed if id(finding) not in in_lists], []
    for (section, findings), verdict in zip(lists.items(), verdicts, strict=True):
        judged = [replace(finding, is_judged=not verdict.why_failed) for finding in findings]
        grouped = {place for group in verdict.groups for place in group}
        result += [finding for place, finding in enumerate(judged) if place not in grouped]
        result += [join_findings([judged[place] for place in group]) for group in verdict.groups]
        if verdict.why_failed:
            where = f" of the section {section.name}" if section else ""
            warnings.append(
                f"The judge that finds which readers named the same problem gave no usable answer for the findings{where}: {verdict.why_failed.rstrip('.')}. "
                "So a simple rule joined them, and some problems may stand in the list twice."
            )
    return JoinedFindings(result, sum(verdict.cost_usd for verdict in verdicts), warnings)


if __name__ == "__main__":
    print("finding_joining: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
