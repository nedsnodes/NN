"""Write the line of a run_cold_read in the log of review results."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import ReaderJob, kept_findings, why_reader_failed
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import add_up_reader, build_finding, compare_form, write_run_line


def log_cold_read(
    records: Mapping[ReaderJob, dict[str, Any]],
    kind: str,
    target: ReviewTarget,
    *,
    text: str,
    header: str | None,
    home: Path,
) -> str | None:
    """Write the line and return its run_id. text: that of the page, if possible as check_cold_read gives it, because settle compares with that. records: with the answer records of all tries of a job as calls."""
    text_form = compare_form(text).replace(compare_form(header or ""), "", 1)  # a quote in the header doesn't count, because settle doesn't see it
    answers = {job: None if why_reader_failed(record) else kept_findings(record["answer"]) for job, record in records.items()}
    names = list(dict.fromkeys(job.reader for job in records))
    given = [(job.reader, finding) for job, found in answers.items() for finding in found or []]
    # Nothing compares the findings of several readers yet.
    findings = [build_finding(number, finding, name, text_form, repeats_judged=len(names) == 1) for number, (name, finding) in enumerate(given, 1)]
    readers = []
    for name in names:
        jobs = [job for job in records if job.reader == name]
        calls = [call for job in jobs for call in records[job]["calls"]]
        readers.append(add_up_reader(name, jobs[0].setup, jobs[0].prompt_files, calls, answered=all(answers[job] is not None for job in jobs)))
    return write_run_line(kind, target, readers, findings, home=home)


if __name__ == "__main__":
    print("cold_read_run_log: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
