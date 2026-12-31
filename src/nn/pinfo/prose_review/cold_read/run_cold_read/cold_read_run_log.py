"""Write the line of a run_cold_read in the log of review results."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_readers import list_prompt_files
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import ReaderJob, kept_findings, why_reader_failed
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import add_up_reader, build_finding, compare_form, write_run_line


def log_cold_read(
    records: Mapping[ReaderJob, dict[str, Any]],
    kind: str,
    target: ReviewTarget,
    *,
    text: str,
    header: str | None,
    zero_context: bool,
    setup_files: Mapping[str, Path],
    home: Path,
) -> str | None:
    """Write the line and return its run_id. text: that of the page, if possible as check_cold_read gives it, because settle compares with that. records: with the answer records of all tries of a job as calls. setup_files: by the kind of the setup."""
    text_form = compare_form(text).replace(compare_form(header or ""), "", 1)  # a quote in the header doesn't count, because settle doesn't see it
    answers = {job: None if why_reader_failed(record) else kept_findings(record["answer"]) for job, record in records.items()}
    findings = []
    for job, given in answers.items():
        found_all = all(others == [] for other, others in answers.items() if other is not job and other.section == job.section)
        for finding in given or []:
            findings.append(build_finding(len(findings) + 1, finding, job.reader, text_form, repeats_judged=found_all))
    readers = []
    for name in dict.fromkeys(job.reader for job in records):
        jobs = [job for job in records if job.reader == name]
        prompt_files = [*list_prompt_files(name, zero_context=zero_context, is_one_message=jobs[0].section is not None), setup_files[jobs[0].setup.kind]]
        calls = [call for job in jobs for call in records[job]["calls"]]
        readers.append(add_up_reader(name, jobs[0].setup, prompt_files, calls, answered=all(answers[job] is not None for job in jobs)))
    return write_run_line(kind, target, readers, findings, home=home)


if __name__ == "__main__":
    print("cold_read_run_log: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
