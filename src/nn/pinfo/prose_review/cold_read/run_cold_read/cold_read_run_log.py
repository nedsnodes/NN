"""Write the line of a run_cold_read in the log of review results."""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import WRITING_GUIDE_READER, ListedFinding
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import ReaderJob
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import add_up_reader, build_finding, compare_form, write_run_line


def log_cold_read(
    records: Mapping[ReaderJob, dict[str, Any]],
    answers: Mapping[ReaderJob, list[dict[str, Any]] | None],
    listed: Sequence[ListedFinding],
    judge_cost_usd: float,
    kind: str,
    target: ReviewTarget,
    *,
    text: str,
    header: str | None,
    home: Path,
) -> str | None:
    """Write the line and return its run_id.

    records: with the answer records of all tries of a job as calls. answers: the findings of each job, None if it failed. listed: the findings in the order
    in which they are given out. text: that of the page, if possible as check_cold_read gives it, because settle compares with that.
    """
    text_form = compare_form(text).replace(compare_form(header or ""), "", 1)  # a quote in the header doesn't count, because settle doesn't see it

    def is_judged(finding: ListedFinding) -> bool:
        # No finding of writing_guide_checker is ever joined.
        others = [found for job, found in answers.items() if job.section == finding.section and job.reader not in (finding.reader, WRITING_GUIDE_READER)]
        return finding.is_judged or all(found == [] for found in others)

    findings = [build_finding(number, f.finding, f.found_by, text_form, repeats_judged=is_judged(f)) for number, f in enumerate(listed, 1)]
    readers = []
    for name in dict.fromkeys(job.reader for job in records):
        jobs = [job for job in records if job.reader == name]
        calls = [call for job in jobs for call in records[job]["calls"]]
        readers.append(add_up_reader(name, jobs[0].setup, jobs[0].prompt_files, calls, answered=all(answers[job] is not None for job in jobs)))
    return write_run_line(kind, target, readers, findings, home=home, other_cost_usd=judge_cost_usd)


if __name__ == "__main__":
    print("cold_read_run_log: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
