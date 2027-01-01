"""Keep what a finished cold read leaves behind: the files beside the doc_change_list, the copies for the log of all cold reads, and the lines in the logs.

run_cold_read makes one FinishedColdRead and calls record_cold_read once. Nothing else there writes a file.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_read_rounds import add_cold_read_round
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import WRITING_GUIDE_READER, ColdReadTarget, ListedFinding, build_found_by
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import (
    ReaderJob,
    build_cold_read_report,
    cold_read_brief_file,
    cold_read_log_file,
    cold_read_report_file,
    found_by_file,
    why_reader_failed,
)
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import add_up_reader, build_finding, compare_form, log_without_fail, write_run_line


@dataclass(frozen=True)
class FinishedColdRead:
    """A cold read whose readers have all ended."""

    target: ColdReadTarget
    header: str | None  # the doc's header line
    kind: str  # fast, full or reader_choice
    read_at: datetime
    records: Mapping[ReaderJob, dict[str, Any]]  # with the answer records of all tries of a job as calls
    answers: Mapping[ReaderJob, list[dict[str, Any]] | None]  # the findings of each job, None if it failed
    listed: Sequence[ListedFinding]  # in the order in which they are given out
    changes: Sequence[dict[str, Any]]  # the doc_change_list
    judge_cost_usd: float
    current: dict[str, Any] | None  # the doc as check_cold_read gives it, if it was asked


@dataclass(frozen=True)
class ColdReadPlaces:
    """Where the read is kept."""

    doc_change_list_file: Path
    cold_read_snapshots_dir: Path  # without this folder, the machine keeps no snapshots and no copies of the reports
    home: Path
    cold_read_snapshot_file: Path | None  # None: this read saves none
    rounds_log: Path | None  # None: this read isn't counted among its agent's reads in a row
    file: Path | None  # the local file that was read


@dataclass(frozen=True)
class ColdReadRecord:
    reader_rows: list[dict[str, Any]]  # for the tool's output
    dropped: list[str]  # a warning for each reader that gave findings without a problem
    names_root_cause: bool  # by the rule of cold_read_rounds
    warnings: list[str]


def record_cold_read(
    read: FinishedColdRead, places: ColdReadPlaces, *, snapshot_fields: dict[str, Any], agent: str | None, session_id: str | None, logged: dict[str, str | None]
) -> ColdReadRecord:
    """snapshot_fields: what the cold_read_snapshot holds beside the doc's text. logged: gets review_run_id at once, for the output, also if a write fails after that."""
    if read.records:
        logged["review_run_id"] = log_without_fail(lambda: _log_cold_read(read, places))
    rows_and_warnings = [_write_reader_files(read, places, job) for job in read.answers]
    _write_lists(read, places)
    names_root_cause, warnings = False, []
    if places.cold_read_snapshot_file:
        snapshot = {**read.current, **snapshot_fields}
        write_file_atomically(places.cold_read_snapshot_file, json.dumps(snapshot, indent=1, ensure_ascii=False) + "\n", 0o600)
        if places.rounds_log:
            try:
                names_root_cause = _count_round(read, places.rounds_log, agent, session_id)
            except OSError as error:
                warnings.append(
                    f"the log of rounds, {places.rounds_log}, couldn't be read or written: {error.strerror or error}. So this read isn't counted among your reads in a row of this doc. "
                    "The read itself counts, so don't run it again for this.\nTell prose_review_system_manager what failed, with SendMessage."
                )
    return ColdReadRecord([row for row, _ in rows_and_warnings], [warning for _, warning in rows_and_warnings if warning], names_root_cause, warnings)


def _texts_read(read: FinishedColdRead) -> dict[object, str]:
    """What the readers saw, by section: the sections that were due, or the whole doc under None."""
    return {job.section: job.target.text for job in read.records}


def _log_cold_read(read: FinishedColdRead, places: ColdReadPlaces) -> str | None:
    """Write the read's line in the log of review results and return its run_id."""
    doc = read.target
    target = ReviewTarget(
        type="google_doc" if doc.doc else "file",
        id=doc.doc_id or doc.doc or str(places.file.resolve()),
        title=doc.title,
        tab_id=doc.tab_id,
        version=doc.revision_id,
        words=sum(len(text.split()) for text in _texts_read(read).values()),
    )
    # The text as check_cold_read gives it, if possible, because settle compares with that.
    # Without a fingerprint or a revision_id, it can be of a later revision than the one that the readers got.
    has_same_text = read.current and read.current["fingerprint"] and doc.revision_id
    text, header = (read.current["text"], None) if has_same_text else (doc.text, read.header)
    text_form = compare_form(text).replace(compare_form(header or ""), "", 1)  # a quote in the header doesn't count, because settle doesn't see it

    def is_judged(finding: ListedFinding) -> bool:
        # No finding of writing_guide_checker is ever joined.
        others = [found for job, found in read.answers.items() if job.section == finding.section and job.reader not in (finding.reader, WRITING_GUIDE_READER)]
        return finding.is_judged or all(found == [] for found in others)

    findings = [build_finding(number, f.finding, f.found_by, text_form, repeats_judged=is_judged(f)) for number, f in enumerate(read.listed, 1)]
    readers = []
    for name in dict.fromkeys(job.reader for job in read.records):
        jobs = [job for job in read.records if job.reader == name]
        calls = [call for job in jobs for call in read.records[job]["calls"]]
        readers.append(add_up_reader(name, jobs[0].setup, jobs[0].prompt_files, calls, answered=all(read.answers[job] is not None for job in jobs)))
    return write_run_line(read.kind, target, readers, findings, home=places.home, other_cost_usd=read.judge_cost_usd)


def _write_reader_files(read: FinishedColdRead, places: ColdReadPlaces, job: ReaderJob) -> tuple[dict[str, Any], str | None]:
    """Write the reader's brief and report. Its row for the output, and a warning if some of its findings were dropped."""
    record, findings, failure = read.records[job], read.answers[job], why_reader_failed(read.records[job])
    brief_file, report_file = cold_read_brief_file(places.doc_change_list_file, job), cold_read_report_file(places.doc_change_list_file, job)
    row = {
        "reader": job.reader,
        **({"section": job.section.name} if job.section else {}),
        "model": job.setup.model,
        "output_state": failure[0] if failure else "answered",
        "findings": None if findings is None else len(findings),
        "cost_usd": record["cost_usd"],
        "wall_s": record["wall_s"],
        "brief_file": str(brief_file),
    }
    write_file_atomically(brief_file, f"{job.pack.text.rstrip()}\n\n{job.brief}", 0o600)
    reply, log_file = record.get("result"), cold_read_log_file(places.cold_read_snapshots_dir, read.read_at, job.target.title, f"{job.file_label}.md")
    if isinstance(reply, str) and reply.strip():
        report = build_cold_read_report(job, reply)
        write_file_atomically(report_file, report, 0o600)
        if places.cold_read_snapshots_dir.is_dir():
            write_file_atomically(log_file, report, 0o600)
        row["report_file"] = str(report_file)
    if findings is None or not (blank := len(record["answer"]["findings"]) - len(findings)):
        return row, None
    # A caller such as changed_docs_cold_read deletes the report with its temporary folder, but not the log.
    lasting_copy = f", or in its lasting copy, {log_file}" if log_file.exists() else ""
    return row, (
        f"{job.description} gave {blank} of its {blank + len(findings)} findings with an empty problem, so they were dropped: "
        f"look for them in its report, {report_file}{lasting_copy}."
    )


def _write_lists(read: FinishedColdRead, places: ColdReadPlaces) -> None:
    """Write the doc_change_list, and which readers named each finding."""
    write_file_atomically(places.doc_change_list_file.resolve(), json.dumps(read.changes, indent=1, ensure_ascii=False) + "\n", 0o600)
    found_by = json.dumps(build_found_by(read.listed), indent=1, ensure_ascii=False) + "\n"
    write_file_atomically(found_by_file(places.doc_change_list_file), found_by, 0o600)
    if places.cold_read_snapshots_dir.is_dir():
        write_file_atomically(cold_read_log_file(places.cold_read_snapshots_dir, read.read_at, read.target.title, "found_by.json"), found_by, 0o600)


def _count_round(read: FinishedColdRead, rounds_log: Path, agent: str, session_id: str) -> bool:
    """Count the read among its agent's reads in a row of this doc. Whether the output must name the root-cause skill."""
    return add_cold_read_round(
        rounds_log,
        agent=agent,
        session_id=session_id,
        doc_id=read.current["doc_id"],
        tab_id=read.target.tab_id,
        title=read.target.title,
        revision_id=read.target.revision_id,
        text="".join(_texts_read(read).values()).rstrip(),  # as the briefs show it. A suggested deletion of the last paragraph leaves a line break at the end
        found_problems=bool(read.listed),
    ).root_cause_named


if __name__ == "__main__":
    print("cold_read_record: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
