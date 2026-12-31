"""What the reads of whole docs and the reads of changed paragraphs in changed_docs_cold_read share: the records, the docs to look at, and the notices to their owners."""

from __future__ import annotations

import copy
import difflib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.file_lock__common import hold_lock
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.common.review_results_log__common import ReviewOutcome, log_review_outcome
from nn.pinfo.docs_system.comment_thread_sweep.unanswered_comments import find_recipient
from nn.pinfo.prose_review.cold_read.run_cold_read.kept_cases_reminder_build import build_kept_cases_reminder
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import SETTLED_BY_VARIABLE

TOOL_NAME = "changed_docs_cold_read"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
ACCOUNT = "claude"
LEFT_OUT_FILE = Path(__file__).with_name(f"{TOOL_NAME}_left_out.json")
NOTICE_FILE = Path(__file__).with_name("changed_docs_notice__prompt.md")
STATE_FOLDER = Path(".local/state") / TOOL_NAME  # in the home folder, like the next one
COLD_READ_SNAPSHOTS_FOLDER = Path(".local/state/nn-agents/cold_reads")  # run_cold_read keeps each doc's text there as last read
READ_KINDS = ("changed_paragraphs", "fast", "full")
RECORDS_LOCK_WAIT_S = 60  # each holds it for less than a second
_LEFT_OUT_FOLDER = re.compile(r"(?:temp|archived)(?:/|$)")
_LEFT_OUT_NAME = re.compile(r"trial_.*|.*__handoff|.*[^\w-].*", re.DOTALL)  # NN's own docs have no spaces in their names

Runner = Callable[..., subprocess.CompletedProcess]


def _make[T](kind: type[T], saved: dict[str, Any]) -> T:
    """The object without the fields that an older version of this code saved and that nothing needs any more."""
    names = {field.name for field in fields(kind)}
    return kind(**{name: value for name, value in saved.items() if name in names})


class ChangedDocsColdReadError(Exception):
    """The command can't go on; the message says why and what to do."""


@dataclass
class DocRead:
    doc_id: str
    name: str
    owner: str
    at: str
    snapshot_read_at: str  # the read_at of the cold_read_snapshot that this read left, or for one of the changed paragraphs its changed_paragraphs_cold_read_at
    found: int
    sent: int
    cost_usd: float
    findings_file: str | None
    notice_sent: bool = False  # a read without findings to send needs no notice
    taken: int | None = None  # null until the owner records it
    real_faults: int | None = None
    taken_numbers: list[int] | None = None  # which ones; None too if the findings have no numbers
    real_fault_numbers: list[int] | None = None
    readers: list[str] = field(default_factory=list)  # those that gave findings, or found nothing
    kind: str = "fast"  # one of READ_KINDS
    is_in_drive: bool = False  # whether a full read needs no record in Drive any more
    # The findings sent, in the order of their numbers, each with its id in the log of reviews and found_by. None if the read was before they had numbers.
    numbered_findings: list[dict[str, Any]] | None = None
    left_out: list[str] = field(default_factory=list)  # the ids of the findings that weren't sent
    review_run_id: str | None = None  # of the read's line in the log of reviews; None if it has none
    cost_usd_by_reader: dict[str, float] = field(default_factory=dict)

    @property
    def team(self) -> str:
        return " + ".join(sorted(self.readers)) or "not recorded"

    @property
    def is_open(self) -> bool:
        return self.sent > 0 and self.taken is None


@dataclass(frozen=True)
class FailingDoc:
    """A doc whose last check or read by run_changed_paragraphs_cold_reads failed."""

    failures: int  # in a row, checks and reads together
    read_failed_at: str | None  # when a read of it last failed, if any of these failures was a read
    reported_at: str | None  # when it last made a run fail


@dataclass(frozen=True)
class DueSince:
    since: str  # the first run that saw the doc due, with no later one that didn't
    last_read: str | None  # the read that this counts from


@dataclass(frozen=True)
class FailedRead:
    """A fast or full read that failed."""

    doc_id: str
    at: str
    both_defect_hunts_failed: bool


@dataclass
class Records:
    due_since: dict[str, dict[str, DueSince]] = field(default_factory=dict)  # by doc and kind of read
    queue_began_at: str | None = None  # the first run that kept due_since for each kind of read
    reads: list[DocRead] = field(default_factory=list)
    failed_reads: list[FailedRead] = field(default_factory=list)  # those of the last hours, and all of the present row
    failures_in_a_row: int = 0  # of fast and full reads, whichever docs they were of
    failures_reported_at: dict[str, str] = field(default_factory=dict)  # when a failure that lasts, such as that of a doc's check, last made a run fail
    both_defect_hunts_failed_at: str | None = None  # in the last full read in which they did: codex was probably out of credits
    failed_changed_paragraphs_cold_reads: list[str] = field(default_factory=list)
    failing_docs: dict[str, FailingDoc] = field(default_factory=dict)  # by doc, of run_changed_paragraphs_cold_reads alone


@dataclass(frozen=True)
class KeptText:
    """A doc's text at an earlier run, to see whether the doc has settled."""

    text: str
    since: str


@dataclass(frozen=True)
class Outside:
    """What the command works with outside itself, so that tests can replace it."""

    home: Path
    now: Callable[[], datetime]
    runner: Runner
    send: Callable[[str, str], str | None]

    @property
    def records_file(self) -> Path:
        return self.home / STATE_FOLDER / "records.json"

    @property
    def kept_texts_file(self) -> Path:
        return self.records_file.with_name("kept_texts.json")

    def cold_read_snapshot_file(self, doc_id: str) -> Path:
        return self.home / COLD_READ_SNAPSHOTS_FOLDER / f"{doc_id}.json"

    def read_cold_read_snapshot(self, doc_id: str) -> dict[str, Any]:
        file = self.cold_read_snapshot_file(doc_id)
        return json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}

    def read_kept_texts(self) -> dict[str, KeptText]:
        file = self.kept_texts_file
        return {doc_id: KeptText(**kept) for doc_id, kept in json.loads(file.read_text(encoding="utf-8")).items()} if file.exists() else {}

    def save_kept_texts(self, kept_texts: dict[str, KeptText]) -> None:
        text = json.dumps({doc_id: asdict(kept) for doc_id, kept in kept_texts.items()}, indent=1, ensure_ascii=False) + "\n"
        write_file_atomically(self.kept_texts_file, text, 0o600)

    def read_records(self) -> Records:
        if not self.records_file.exists():
            return Records()
        data = json.loads(self.records_file.read_text(encoding="utf-8"))
        failing_docs = {doc_id: FailingDoc(**failing) for doc_id, failing in data.get("failing_docs", {}).items()}
        due_since = {
            # Before there was a queue, it was a list for the fast read alone.
            doc_id: {"fast": DueSince(*since)} if isinstance(since, list) else {kind: DueSince(**due) for kind, due in since.items()}
            for doc_id, since in data["due_since"].items()
        }
        return _make(
            Records,
            data
            | {
                "due_since": due_since,
                "reads": [_make(DocRead, read) for read in data["reads"]],
                "failed_reads": [FailedRead(**failed) for failed in data.get("failed_reads", [])],
                "failing_docs": failing_docs,
            },
        )

    def change_records(self, change: Callable[[Records], None]) -> bool:
        """Read the records, change and save them, while no other process does. Return whether anything changed."""
        with hold_lock(self.records_file.with_name("records_lock"), RECORDS_LOCK_WAIT_S) as is_held:
            if not is_held:
                raise ChangedDocsColdReadError("another process has held the lock on the records for a minute. Run this again in 10 minutes.")
            records = self.read_records()
            before = copy.deepcopy(records)
            change(records)
            if records == before:
                return False
            write_file_atomically(self.records_file, json.dumps(asdict(records), indent=1, ensure_ascii=False) + "\n", 0o600)
            return True

    def change_read(self, read: DocRead, **fields: Any) -> bool:
        """Change these fields of one read in the records."""

        def change(records: Records) -> None:
            saved = next(saved for saved in records.reads if (saved.doc_id, saved.at) == (read.doc_id, read.at))
            for name, value in fields.items():
                setattr(saved, name, value)

        return self.change_records(change)

    def run_reader_command(self, command: Sequence[str], timeout_s: float) -> subprocess.CompletedProcess:
        # Without the session of an agent that starts this job by hand: the fixes are the owner's, not that agent's.
        env = {name: value for name, value in os.environ.items() if name != "CLAUDE_CODE_SESSION_ID"} | {SETTLED_BY_VARIABLE: "owner"}
        return self.runner(command, capture_output=True, text=True, timeout=timeout_s, env=env)

    def nn_gdocs(self, *arguments: str) -> dict[str, Any]:
        try:
            return run_nn_gdocs(arguments, account=ACCOUNT, run=self.runner)
        except NnGdocsError as error:
            if (
                error.exit_code == 1 and error.output and error.output.get("output_state") in ("changed_a_little", "changed", "never")
            ):  # check_cold_read's answer for a due doc
                return error.output
            raise


# --- The docs ---


def list_docs(outside: Outside) -> list[dict[str, Any]]:
    left_out = {name for names in json.loads(LEFT_OUT_FILE.read_text(encoding="utf-8")).values() for name in names}
    return [
        file
        for file in outside.nn_gdocs("list-folder", "--drive_values")["files"]
        if file["mimeType"] == "application/vnd.google-apps.document"
        and file["name"] not in left_out
        and not _LEFT_OUT_FOLDER.match(file["folder"])
        and not _LEFT_OUT_NAME.fullmatch(file["name"])
    ]


def count_words_changed(old: str, new: str) -> int:
    if old == new:
        return 0
    changes = difflib.SequenceMatcher(None, old.split(), new.split(), autojunk=False).get_opcodes()
    return sum(max(old_end - old_start, new_end - new_start) for kind, old_start, old_end, new_start, new_end in changes if kind != "equal")


def find_doc_owner(doc: dict[str, Any]) -> str:
    """The owner of a doc, or an empty text if it has none. doc: what nn-gdocs read gave."""
    if doc.get("drive_values_error"):
        raise ChangedDocsColdReadError(f"its owner is unknown: {doc['drive_values_error']}")
    return doc["owner"] or ""


# --- After a read ---


def describe_failed_command(name: str, done: subprocess.CompletedProcess) -> str:
    """The reasons that the command gave in its JSON, or else the end of its stderr."""
    reasons = "; ".join(read_failed_output(done).get("reasons") or [])
    return f"{name} exited {done.returncode}: {reasons or done.stderr.strip()[-300:]}"


def number_finding(number: int, text: str) -> str:
    """The text of a finding as the owner gets it. The owner records by these numbers which ones they took."""
    return f"[{number}] {text}"


def log_outcome(outside: Outside, read: DocRead, taken: Collection[int], real_faults: Collection[int]) -> None:
    """Write in the log of reviews what became of the read's findings. taken and real_faults: their numbers."""
    ids = {number: finding["id"] for number, finding in enumerate(read.numbered_findings or [], 1)}
    decided = {id_: "taken" if number in taken else "declined" for number, id_ in ids.items()}
    _write_outcome(outside, read.review_run_id, decided | dict.fromkeys(read.left_out, "not_sent"), [ids[number] for number in sorted(real_faults)])


def log_nothing_sent(outside: Outside, review_run_id: str | None, findings: Collection[str]) -> None:
    """The same for a read of which the owner gets nothing, such as one that failed. findings: their ids."""
    _write_outcome(outside, review_run_id, dict.fromkeys(findings, "not_sent"), None)


def _write_outcome(outside: Outside, review_run_id: str | None, results: dict[str, str], real_faults: list[str] | None) -> None:
    if review_run_id is None:
        return
    at = outside.now().isoformat(timespec="seconds")
    log_review_outcome(ReviewOutcome(run_id=review_run_id, at=at, source="owner", results=results, real_faults=real_faults), home=outside.home)


def read_failed_output(done: subprocess.CompletedProcess) -> dict[str, Any]:
    """What a reader command that failed printed, or an empty object if that is no JSON object."""
    try:
        output = json.loads(done.stdout)
    except ValueError:
        return {}
    return output if isinstance(output, dict) else {}


def save_findings(outside: Outside, changes: Sequence[dict[str, Any]], file_name: str) -> str | None:
    """Save the findings to send, a doc_change_list, and return the file's path, or None if there are none."""
    if not changes:
        return None
    file = outside.home / STATE_FOLDER / "findings" / file_name
    write_file_atomically(file, json.dumps(changes, indent=1, ensure_ascii=False) + "\n", 0o600)
    return str(file)


# --- Telling the owners ---


def build_record_command(read: DocRead) -> str:
    options = "--taken N --real_faults N" if read.numbered_findings is None else "--taken_numbers NUMBERS --real_fault_numbers NUMBERS"
    return f"{COMMAND} record_findings_taken {read.doc_id} {options}"


def build_notice(reads: Sequence[DocRead], home: Path) -> str:
    docs = "\n".join(f"- {read.name} (owner: {read.owner or 'none'}): {read.kind} read, {read.sent} finding(s) in {read.findings_file}" for read in reads)
    commands = "\n".join(f"- {read.name}: {build_record_command(read)}" for read in reads)
    reminders = [
        f"{read.name}: {reminder}" for read in reads if (reminder := build_kept_cases_reminder(read.name, home=home, account=ACCOUNT, doc=read.doc_id))
    ]
    return "\n\n".join([read_prompt_file(NOTICE_FILE, docs=docs, commands=commands), *reminders])


def send_notices(outside: Outside, output: dict[str, Any]) -> list[tuple[str, str]]:
    """Send the owners the notices of the findings that wait, and note it in the output. Return each owner whose notice failed, and why.

    A fast or full read has a notice of its own; the reads of changed paragraphs of one owner share one.
    """
    problems = []
    agents = read_nn_agents_config(nn_agents_config_path(outside.home))["agents"]
    by_notice: dict[tuple[str, str | None], list[DocRead]] = {}
    for read in outside.read_records().reads:
        if read.is_open and not read.notice_sent:
            by_notice.setdefault((find_recipient(read.owner, agents), None if read.kind == "changed_paragraphs" else read.doc_id), []).append(read)
    for (owner, _), reads in by_notice.items():
        if problem := outside.send(owner, build_notice(reads, outside.home)):
            names = ", ".join(read.name for read in reads)
            problems.append((owner, f"the notice to {owner} about {names} may not have arrived: {problem}. The next run sends it again, which can repeat it."))
            continue
        for read in reads:
            output["changed"] |= outside.change_read(read, notice_sent=True)
        output["sent"] += [{"doc": read.name, "owner": owner, "findings": read.sent} for read in reads]
    return problems


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
