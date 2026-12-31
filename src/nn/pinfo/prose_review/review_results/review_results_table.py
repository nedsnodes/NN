"""The table of review_results: how much each reader finds, what it costs, and how much of it is taken. prose_review__contract, section 11, defines the columns."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_join import CONTRACT_CHECKER, NAME_READER, PAGE_READER, SOURCE_CHECKER
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import WRITING_GUIDE_READER

COLUMNS = (
    "runs",
    "findings_per_run",
    "findings_per_1000_words",
    "by_severity",
    "alone_share",
    "taken_share",
    "mistaken_share",
    "quote_gone_share",
    "settled_findings",
    "compared_findings",
    "cost_per_run",
    "cost_per_taken",
)
COLD_READS = ("fast", "full", "reader_choice", "changed_paragraphs")  # their owners can't record a mistaken finding
READERS_NEVER_JOINED = (WRITING_GUIDE_READER, NAME_READER, SOURCE_CHECKER)  # no finding of theirs is ever compared with another reader's
READERS_OF_ALL = (
    PAGE_READER,
    CONTRACT_CHECKER,
    SOURCE_CHECKER,
)  # they read the whole text, but words of a changed_paragraphs run counts only the changed paragraphs
Json = dict[str, Any]


@dataclass
class _Group:
    """The runs of one row, each with this reader's own object in it."""

    group: str
    kind: str
    reader: str
    runs: list[tuple[Json, Json]] = field(default_factory=list)

    @property
    def first_day(self) -> str:
        return min(run["at"] for run, _ in self.runs)[:10]


def _divide(number: float, by: float) -> float | None:
    return number / by if by else None


def find_newest_outcomes(outcomes: Sequence[Json]) -> dict[tuple[str, str], Json]:
    """The newest outcome line of each run and source."""
    return {(line["run_id"], line["source"]): line for line in sorted(outcomes, key=lambda line: datetime.fromisoformat(line["at"]))}


def build_rows(runs: Sequence[Json], outcomes: Sequence[Json], by: str) -> list[Json]:
    """by: week or prompt_version."""
    newest = find_newest_outcomes(outcomes)
    groups: dict[tuple[str, str, str], _Group] = {}
    for run in runs:
        day = datetime.fromisoformat(run["at"]).date()
        week = str(day - timedelta(days=day.weekday()))
        for reader in run["readers"]:
            key = (week if by == "week" else reader["prompt_version"], run["kind"], reader["reader"])
            groups.setdefault(key, _Group(*key)).runs.append((run, reader))
    first_days: dict[str, str] = {}
    for row in groups.values():
        first_days[row.group] = min(row.first_day, first_days.get(row.group, row.first_day))
    in_order = sorted(groups.values(), key=lambda row: (row.kind, row.reader))
    in_order.sort(key=lambda row: (first_days[row.group], row.group), reverse=True)
    return [_build_row(row, newest) for row in in_order]


def _build_row(row: _Group, newest: Mapping[tuple[str, str], Json]) -> Json:
    def own_findings(run: Json) -> list[Json]:
        return [finding for finding in run["findings"] if row.reader in finding["found_by"]]

    def count_results(run: Json, *sources: str) -> Counter[str] | None:
        """What became of this reader's findings, by the first of these sources that has an outcome of the run."""
        outcome = next((newest[run["run_id"], source] for source in sources if (run["run_id"], source) in newest), None)
        return outcome and Counter(outcome["results"].get(finding["id"]) for finding in own_findings(run))

    answered = [run for run, reader in row.runs if reader["output_state"] == "answered"]
    found = [finding for run in answered for finding in own_findings(run)]
    with_words = [run for run in answered if run["target"].get("words") and row.reader not in READERS_OF_ALL]
    judged = [
        finding
        for run, _ in row.runs
        if sum(reader["output_state"] == "answered" and reader["reader"] != SOURCE_CHECKER for reader in run["readers"]) >= 2
        for finding in own_findings(run)
        if finding["repeats_judged"]
    ]
    decided = [(counts, reader.get("cost_usd")) for run, reader in row.runs if (counts := count_results(run, "owner", "model")) is not None]
    decisions = sum((counts for counts, _ in decided), Counter())
    with_cost = [(counts, cost) for counts, cost in decided if cost is not None]
    settled = decisions["taken"] + decisions["declined"] + decisions["mistaken"]
    quotes = sum((counts for run, _ in row.runs if (counts := count_results(run, "text")) is not None), Counter())
    compared = quotes["quote_gone"] + quotes["quote_stands"]
    costs = [reader["cost_usd"] for _, reader in row.runs if reader.get("cost_usd") is not None]
    return {
        "group": row.group,
        "first_day": row.first_day,
        "kind": row.kind,
        "reader": row.reader,
        "runs": len(answered),
        "findings_per_run": _divide(len(found), len(answered)),
        "findings_per_1000_words": _divide(sum(len(own_findings(run)) for run in with_words) * 1000, sum(run["target"]["words"] for run in with_words)),
        "by_severity": dict(Counter(finding["severity"] for finding in found if finding.get("severity")).most_common()),
        "alone_share": None if row.reader in READERS_NEVER_JOINED else _divide(sum(finding["found_by"] == [row.reader] for finding in judged), len(judged)),
        "taken_share": _divide(decisions["taken"], settled),
        "mistaken_share": None if row.kind in COLD_READS else _divide(decisions["mistaken"], settled),
        "quote_gone_share": _divide(quotes["quote_gone"], compared),
        "settled_findings": settled,
        "compared_findings": compared,
        "cost_per_run": _divide(sum(costs), len(costs)),
        "cost_per_taken": _divide(sum(cost for _, cost in with_cost), sum(counts["taken"] for counts, _ in with_cost)),
    }


def show_value(value: Any) -> str:
    """With - for null and for what is empty."""
    if isinstance(value, dict):
        return ", ".join(f"{word} {number}" for word, number in value.items()) or "-"
    if isinstance(value, list):
        return " and ".join(map(str, value)) or "-"
    return "-" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)


def show_table(rows: Sequence[Json]) -> str:
    """The rows in columns."""
    names = ("group", "first_day", "kind", "reader", *COLUMNS)
    lines = [names, *([show_value(row[name]) for name in names] for row in rows)]
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    return "\n".join("  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True)).rstrip() for line in lines)


if __name__ == "__main__":
    print("review_results_table: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.review_results", file=sys.stderr)
    sys.exit(2)
