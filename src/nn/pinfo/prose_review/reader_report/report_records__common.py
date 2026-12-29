"""The reports of reader_report, read from the log of unusual events, and what became of them, kept in reports.json."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.common.json_file__common import read_JSON_file
from nn.common.program_run_log__common import EVENTS_FOLDER
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import normalize_agent_name
from nn.pinfo.prose_review.reader_report.report_places__common import CODE, PAGE, normalize_text
from nn.pinfo.prose_review.records_file__common import RecordsFile
from nn.tools.unusual_events.unusual_events__common import read_events

RECORDS_FOLDER = Path(".local/state/nn-agents/prose_review_system_manager/reader_report")  # in the home folder
KINDS = {"unclear_page": PAGE, "wrong_code": CODE}  # by the event's kind
GROUPS = [(kind, half) for kind in (PAGE, CODE) for half in ("A", "B")]
_DOC_ID_IN_URL = re.compile(r"docs\.google\.com/.*?/d/([\w-]+)")

Group = tuple[str, str]  # the kind and the half


@dataclass(frozen=True)
class Report:
    id: str
    group: Group
    reporter: str  # a normalized name, like the next one
    owner: str  # "" if save found none: only nn-gdocs knows the owner of a Google Doc
    where: str
    quote: str
    problem: str

    @property
    def needs_lookup(self) -> bool:
        """Whether it is about a Google Doc whose owner save couldn't know. It knows the owner of the rules of another trial, whatever where says."""
        return not self.owner and self.group[0] == PAGE and not self.where.endswith(".md")  # save gives an exported page the title of its doc


@dataclass
class Records:
    """docs is by all names of a doc that send has met, normalized: its title, its ID, and what a report called it."""

    docs: dict[str, dict[str, str]]  # each with id and owner
    left_out: list[str]
    failed: list[str]  # their message didn't go out, so the next run takes them first
    sent: dict[str, dict[str, str | None]]  # by the ID of the distinct report: at, decision and reason

    def find_place_key(self, where: str) -> str:
        """The same for all names of a doc, as far as send has found out its ID."""
        key = normalize_text(where)
        if in_url := _DOC_ID_IN_URL.search(key):
            key = in_url[1]
        return self.docs[key]["id"] if key in self.docs else key

    def note_doc(self, where: str, title: str, doc_id: str, owner: str) -> None:
        doc = {"id": normalize_text(doc_id), "owner": owner}
        for name in (self.find_place_key(where), normalize_text(where), normalize_text(title), doc["id"]):
            self.docs[name] = doc

    def find_owner(self, report: Report) -> str:
        """ "" if nobody owns the text, or if send hasn't looked up its doc yet."""
        if not report.needs_lookup:
            return report.owner
        return self.docs.get(self.find_place_key(report.where), {}).get("owner", "")


@dataclass(frozen=True)
class DistinctReport:
    """All reports that are the same, the first one first."""

    reports: tuple[Report, ...]

    @property
    def first(self) -> Report:
        return self.reports[0]

    def find_in(self, ids: Iterable[str]) -> str | None:
        """The ID of the first of its reports that is in ids."""
        return next((report.id for report in self.reports if report.id in ids), None)


def open_records(home: Path) -> RecordsFile[Records]:
    file = home / RECORDS_FOLDER / "reports.json"

    def read() -> Records:
        if not file.exists():
            return Records(docs={}, left_out=[], failed=[], sent={})
        what_to_do = "tell prose_review_system_manager, who keeps this file"
        try:
            return Records(**read_JSON_file(file, dict, what_to_do))
        except TypeError as error:
            raise ValueError(f"{file} doesn't hold the records of reader_report ({error}); {what_to_do}") from error

    return RecordsFile(file, file.with_name("reports.lock"), read)


def read_reports(home: Path) -> list[Report]:
    """All reports, the oldest first."""
    events, _ = read_events(home / EVENTS_FOLDER, datetime.min.replace(tzinfo=UTC), datetime.max.replace(tzinfo=UTC))
    return [_read_report(event.fields) for event in events if event.fields["kind"] in KINDS]


def _read_report(fields: dict[str, Any]) -> Report:
    values, texts = fields["values"], fields["texts"]
    group = (KINDS[fields["kind"]], values["half"])
    return Report(
        values["report_id"],
        group,
        normalize_agent_name(fields["agent"]),
        normalize_agent_name(fields["owner"]),
        texts["page_or_file"],
        texts["quote"],
        texts["problem"],
    )


def join_same_reports(reports: list[Report], records: Records) -> list[DistinctReport]:
    same: dict[tuple[str, str], list[Report]] = {}
    for report in reports:
        if report.id not in records.left_out:
            same.setdefault((records.find_place_key(report.where), normalize_text(report.quote)), []).append(report)
    return [DistinctReport(tuple(group)) for group in same.values()]


if __name__ == "__main__":
    print("reader_report: Run the package instead: uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report", file=sys.stderr)
    sys.exit(2)
