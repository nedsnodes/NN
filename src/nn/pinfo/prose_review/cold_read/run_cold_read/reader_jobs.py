"""One reader's job in a cold read: the files that keep its brief and its report, the findings in its answer, and why it failed if it gave none."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_readers import COLD_READ_SENTENCE_ID_READERS
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ColdReadTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import MessageSection
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import add_sentence_ids

LOG_TITLE_MAX_CHARS = 45  # keeps a log file's name under the 255 bytes a file system allows, in any script


@dataclass(frozen=True, eq=False)
class ReaderJob:
    """One reader, with what it is given."""

    reader: str
    setup: MiniAgentSetup
    pack: MiniAgentContextPack
    target: ColdReadTarget  # its text is what this reader sees: the whole doc, or one section
    brief: str
    section: MessageSection | None  # in a file of messages
    prompt_files: tuple[Path, ...]  # those that its brief and its setup come from

    @property
    def file_label(self) -> str:
        return f"section_{self.section.number}__{self.reader}" if self.section else self.reader

    @property
    def description(self) -> str:
        return f"the {self.reader} reader" + (f" of the section {self.section.name}" if self.section else "")


def cold_read_report_file(doc_change_list_file: Path, job: ReaderJob) -> Path:
    """Where a reader's report goes: next to the doc_change_list, named after it."""
    resolved = doc_change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__{job.file_label}__report.md")


def cold_read_brief_file(doc_change_list_file: Path, job: ReaderJob) -> Path:
    """Where a reader's context pack and brief go: next to the doc_change_list, so another company's model can be given both."""
    resolved = doc_change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__{job.file_label}__brief.md")


def cold_read_log_file(cold_read_snapshots_dir: Path, read_at: datetime, title: str, ending: str) -> Path:
    """Where the log of all cold reads keeps a reader's report, or which readers found what: new files for each read, sorted by time."""
    name = re.sub(r"[^\w.-]+", "_", title)[:LOG_TITLE_MAX_CHARS]
    return cold_read_snapshots_dir.with_name("cold_read_reports") / f"{read_at:%Y-%m-%dT%H%M%S.%fZ}__{name}__{ending}"


def found_by_file(doc_change_list_file: Path) -> Path:
    """Where it goes which readers named each finding: next to the doc_change_list, named after it."""
    resolved = doc_change_list_file.resolve()
    return resolved.with_name(f"{resolved.stem}__found_by.json")


def build_cold_read_report(job: ReaderJob, reply: str) -> str:
    """The doc's text as the reader saw it (with sentence ids, for readers that get them), then the reader's whole reply."""
    shown = add_sentence_ids(job.target.text) if job.reader in COLD_READ_SENTENCE_ID_READERS else job.target.text
    title = f"{job.target.title}, section {job.section.name}" if job.section else job.target.title
    return f"# Cold read ({job.reader}) of {title}\n\n## The doc as the reader saw it\n\n{shown.rstrip()}\n\n## The reader's report\n\n{reply.rstrip()}\n"


def usable_findings(answer: dict) -> list[dict] | None:
    """The answer's findings, or None unless they are a list of objects that each have a problem in words. build_doc_change_list deals with any anchor."""
    findings = answer.get("findings")
    if not isinstance(findings, list):
        return None
    return findings if all(isinstance(f, dict) and isinstance(f.get("problem"), str) and f["problem"].strip() for f in findings) else None


def kept_findings(answer: dict) -> list[dict] | None:
    """usable_findings after dropping each finding whose problem is a blank text, or None too if all are blank, because then the answer is lost."""
    findings = answer.get("findings")
    if not isinstance(findings, list):
        return None
    with_problem = [f for f in findings if not (isinstance(f, dict) and isinstance(f.get("problem"), str) and not f["problem"].strip())]
    return usable_findings({"findings": with_problem or findings})


def why_reader_failed(record: dict) -> tuple[str, str] | None:
    """The state and the reason of a reader that gave no usable findings, or None if it gave some or found nothing."""
    output_state = record.get("output_state")
    if output_state != "answered":
        return str(output_state), "; ".join(record.get("reasons") or []) or "it gave no answer"
    if kept_findings(record["answer"]) is None:
        return "unparsed_answer", "its answer has no list of findings that each have a problem"
    return None


def describe_failures(jobs: Sequence[ReaderJob], records: dict[ReaderJob, dict]) -> list[str]:
    """Each reader that failed, and why. A reader that failed for the same reason in several sections is named once, with these sections."""
    sections: dict[tuple[str, tuple[str, str]], list[str]] = {}
    for job in jobs:
        if failure := why_reader_failed(records[job]):
            sections.setdefault((job.reader, failure), []).extend([job.section.name] if job.section else [])
    return [
        f"the {reader} reader failed ({output_state}){f' in the sections {", ".join(names)}' if len(names) > 1 else f' in the section {names[0]}' if names else ''}: {why.rstrip('.')}."
        for (reader, (output_state, why)), names in sections.items()
    ]


def add_up(values: Sequence[float | None]) -> float | None:
    """The sum of those that are known, or None if none is."""
    known = [value for value in values if value is not None]
    return sum(known) if known else None


if __name__ == "__main__":
    print("reader_jobs: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
