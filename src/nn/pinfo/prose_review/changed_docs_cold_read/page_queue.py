"""Which docs wait for a fast or full read of changed_docs_cold_read, and which one is read next: the one that has waited longest.

prose_review__contract, section 6, "One page an hour, the one that has waited longest", has the rules.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.common.changed_words_count__common import count_words_changed
from nn.common.json_file__common import append_json_line, read_JSON_lines
from nn.pinfo.docs_system.comment_thread_sweep.unanswered_comments import find_recipient
from nn.pinfo.prose_review.changed_docs_cold_read.changed_docs__common import (
    COMMAND,
    TOOL_NAME,
    ChangedDocsColdReadError,
    DueSince,
    KeptText,
    Outside,
    Records,
    find_doc_owner,
)
from nn.pinfo.prose_review.cold_read.run_cold_read import run_cold_read
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_doc import has_unchecked_promises
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import find_last_full_read
from nn.pinfo.prose_review.nn_gdocs_check__common import MAX_WORDS_CHANGED

FULL_READ_KINDS = (
    "__AA",
    "__best_practices",
    "__contract",
    "__glossary",
    "__HLD",
    "__instructions",
    "__messages",
    "__path_scoped_rules",
    "__prompt",
    "__runbook",
    "__skills",
    "__test_plan",
)
A_DAY = timedelta(hours=20)  # under 24 hours, so that a doc is ready again at about the same time of the next day
RETRY_AFTER = timedelta(hours=4)
FAILURES_TO_PAUSE = 2
MAX_UNRECORDED_DOCS = 2  # of one agent
NEVER_READ_SINCE = datetime(2026, 12, 26, tzinfo=UTC)  # for the docs that nobody had read when the queue began
LONG_QUEUE = 24  # as many as one read an hour gets through in a day
GROWTH_PERIOD = timedelta(days=3)
QUEUE_LOG = Path(".local/state/NN_logs/pinfo/prose_review") / TOOL_NAME / "queue.jsonl"  # in the home folder
PACIFIC_TIME = ZoneInfo("America/Los_Angeles")


@dataclass(frozen=True)
class DueDoc:
    """A doc that is due for a read of this kind."""

    doc_id: str
    name: str
    kind: str
    text: str
    old_text: str  # as the last read of any kind left it, or for a full read the last full one; empty if that isn't known or if all text counts as changed
    words_changed: int  # at most 101, which means more than 100 or that the old text isn't known


@dataclass(frozen=True)
class CheckedDoc:
    """What a run found out about a doc that is due."""

    doc_id: str
    name: str
    owner: str
    due: dict[str, DueDoc]  # by the kind of read
    last_reads: dict[str, str | None]  # what tells the last read that ended the wait for this kind of read from an earlier one
    is_never_read: bool
    has_unchecked_promises: bool  # whether it is a contract whose changed paragraphs are still to be read, by run_changed_paragraphs_cold_reads

    @property
    def needs_first_full_read(self) -> bool:
        return self.is_never_read and self.name.endswith(FULL_READ_KINDS)


@dataclass(frozen=True)
class QueuedDoc:
    checked: CheckedDoc
    read: DueDoc
    waiting_since: datetime


@dataclass(frozen=True)
class Queue:
    docs: list[QueuedDoc]
    held_back: int
    busy_agents: list[str]  # those with MAX_UNRECORDED_DOCS docs whose findings they haven't recorded


# --- What a doc is due for ---


def check_doc(outside: Outside, file: dict[str, Any], kept: KeptText | None, now: datetime) -> tuple[KeptText | None, CheckedDoc | None]:
    """The text to keep of the doc, if its kind gets full reads, and what the doc is due for, or None if for nothing."""
    check = outside.nn_gdocs("check_cold_read", "--with_text", file["id"])
    state, text = check["output_state"], check.get("text")
    if state == "exempt":
        return None, None
    if state not in ("current", "changed_a_little", "changed", "never"):
        raise ChangedDocsColdReadError(f"check_cold_read says {state}: {'; '.join(check['reasons'])}")
    snapshot, drive_values = outside.read_cold_read_snapshot(file["id"]), file.get("drive_values") or {}
    in_drive = drive_values.get("last_full_review") or {}
    last_full = find_last_full_read(snapshot)
    gets_full_reads = file["name"].endswith(FULL_READ_KINDS)

    def due_for(kind: str, old_text: str | None) -> DueDoc:
        words = MAX_WORDS_CHANGED + 1 if old_text is None else count_words_changed(old_text, text, limit=MAX_WORDS_CHANGED)
        return DueDoc(file["id"], file["name"], kind, text, old_text or "", words)

    due = {}
    if state in ("changed", "never"):
        due["fast"] = due_for("fast", snapshot["text"] if state == "changed" else None)
    if gets_full_reads:
        if kept is None or count_words_changed(kept.text, text, limit=MAX_WORDS_CHANGED) > MAX_WORDS_CHANGED:
            kept = KeptText(text, now.isoformat())
        if now - datetime.fromisoformat(kept.since) >= A_DAY:
            old_text, fingerprint = last_full.get("full_read_text"), in_drive.get("fingerprint")
            full = due_for("full", old_text)
            # Through the module, so that a test can replace the version.
            if old_text is not None and last_full.get("full_read_check_version", 1) < run_cold_read.FULL_READ_CHECK_VERSION:
                due["full"] = replace(full, old_text="")
            elif full.words_changed > MAX_WORDS_CHANGED and (fingerprint is None or fingerprint != check["fingerprint"]):
                due["full"] = full
    if not due:
        return kept if gets_full_reads else None, None
    full_times = [read_minute(time) for time in (last_full.get("full_read_at"), in_drive.get("time")) if time]
    last_full_time = max(full_times).isoformat() if full_times else None
    return kept if gets_full_reads else None, CheckedDoc(
        doc_id=file["id"],
        name=file["name"],
        # Without an owner in Drive, the doc's header may name one, as the read of the doc finds out too.
        owner=drive_values.get("owner") or find_doc_owner(outside.nn_gdocs("read", file["id"], "--pending_suggestions", "mark")),
        due=due,
        last_reads={"fast": f"{check['read_at']} {last_full_time}", "full": last_full_time},  # a full read ends both waits
        is_never_read=state == "never" and not in_drive,
        has_unchecked_promises=has_unchecked_promises(file["name"], check),
    )


def read_minute(time: str) -> datetime:
    """The time to the minute, as Drive has that of a full read. Drive can also have only its day."""
    moment = datetime.fromisoformat(time).replace(second=0, microsecond=0)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def note_due(records: Records, checked: Sequence[CheckedDoc], unchecked: Collection[str], now: datetime) -> None:
    """Keep since when each doc is due for each kind of read. A read in between starts it again, and a doc that is no longer due is forgotten, but not one that
    couldn't be checked."""
    is_first_run = records.queue_began_at is None
    records.queue_began_at = records.queue_began_at or now.isoformat()
    earlier = records.due_since

    def find_since(doc: CheckedDoc, kind: str) -> DueSince:
        before, last_read = earlier.get(doc.doc_id, {}).get(kind), doc.last_reads[kind]
        if is_first_run and doc.is_never_read:
            return DueSince(NEVER_READ_SINCE.isoformat(), last_read)
        # One from before the queue began knows only the last read of any kind, without the last full one behind it.
        if before and (before.last_read == last_read or str(last_read).startswith(f"{before.last_read} ")):
            return DueSince(before.since, last_read)
        return DueSince(now.isoformat(), last_read)

    records.due_since = {doc_id: since for doc_id, since in earlier.items() if doc_id in unchecked} | {
        doc.doc_id: {kind: find_since(doc, kind) for kind in ("fast", "full") if kind in doc.due or doc.needs_first_full_read} for doc in checked
    }


# --- The queue ---


@dataclass
class QueuePlan:
    """What the queue is made from. The records can change while a run goes, so each question gets them anew."""

    checked: dict[str, CheckedDoc]
    agents: dict[str, Any]
    uses: Mapping[str, int]  # how often agents read each doc
    without_codex: bool
    open_at_start: set[str] = field(default_factory=set)  # an owner can record while a run goes: what the run knows of the doc doesn't hold then

    def build(self, records: Records, now: datetime) -> Queue:
        waiting = [queued for doc in self.checked.values() if (queued := self._find_place(doc, records, now))]
        open_reads = [read for read in records.reads if read.is_open]
        open_docs = self.open_at_start | {read.doc_id for read in open_reads}
        unrecorded = {(find_recipient(read.owner, self.agents), read.doc_id) for read in open_reads if read.kind != "changed_paragraphs"}
        busy = sorted(agent for agent, docs in Counter(agent for agent, _ in unrecorded).items() if docs >= MAX_UNRECORDED_DOCS)
        free = [queued for queued in waiting if queued.checked.doc_id not in open_docs and find_recipient(queued.checked.owner, self.agents) not in busy]

        def by_place(queued: QueuedDoc) -> tuple[Any, ...]:
            return queued.waiting_since.astimezone(UTC).date(), -self.uses.get(queued.checked.name, 0), queued.checked.name

        return Queue(sorted(free, key=by_place), len(waiting) - len(free), busy)

    def _find_place(self, doc: CheckedDoc, records: Records, now: datetime) -> QueuedDoc | None:
        since = {kind: datetime.fromisoformat(due.since) for kind, due in records.due_since.get(doc.doc_id, {}).items()}
        full, fast = doc.due.get("full"), doc.due.get("fast")
        is_fast_ready = fast is not None and now - since["fast"] >= A_DAY and not doc.needs_first_full_read
        read = full or (fast if is_fast_ready else None)
        return QueuedDoc(doc, read, min(since[kind] for kind in since if kind in doc.due)) if read else None

    def choose_next(self, records: Records, now: datetime) -> DueDoc | None:
        """The first doc in the queue that can be read now, with the read that it gets.

        After a pause, one of which no read has failed since the last read that worked goes first. Else a doc that always fails would get every try.
        """
        reads = [read for queued in self.build(records, now).docs if (read := self._choose_read(queued, records, now))]
        is_after_pause = records.failures_in_a_row >= FAILURES_TO_PAUSE
        failed = {failed.doc_id for failed in records.failed_reads[-records.failures_in_a_row :]} if is_after_pause else set()
        return next((read for read in reads if read.doc_id not in failed), reads[0] if reads else None)

    def _choose_read(self, queued: QueuedDoc, records: Records, now: datetime) -> DueDoc | None:
        doc, both_failed_at = queued.checked, records.both_defect_hunts_failed_at
        if doc.has_unchecked_promises:  # run_cold_read would refuse
            return None
        has_no_codex = self.without_codex or (both_failed_at is not None and now - datetime.fromisoformat(both_failed_at) < A_DAY)
        read = doc.due.get("fast") if has_no_codex else queued.read
        if read is None or (self.without_codex and doc.needs_first_full_read):
            return None
        failures = [failed for failed in records.failed_reads if failed.doc_id == doc.doc_id and now - datetime.fromisoformat(failed.at) < RETRY_AFTER]
        # A read that failed for want of codex says nothing of a fast one.
        return None if any(read.kind == "full" or not failed.both_defect_hunts_failed for failed in failures) else read

    def note_unchecked_promises(self, read: DueDoc) -> None:
        """The contract was changed after this run had looked at it."""
        self.checked[read.doc_id] = replace(self.checked[read.doc_id], has_unchecked_promises=True)

    def note_read(self, read: DueDoc) -> None:
        """The doc has had this read, so it is no longer due for it. A full read counts as a fast one too."""
        doc = self.checked[read.doc_id]
        left = {} if read.kind == "full" else {kind: due for kind, due in doc.due.items() if kind != "fast"}
        self.checked[read.doc_id] = replace(doc, due=left)


def are_reads_paused(records: Records, now: datetime) -> bool:
    """Whether the last reads failed so often that something else than a doc is probably at fault."""
    is_recent = any(now - datetime.fromisoformat(failed.at) < RETRY_AFTER for failed in records.failed_reads)
    return records.failures_in_a_row >= FAILURES_TO_PAUSE and is_recent


# --- The log of the queue ---


def read_reads_per_run(home: Path) -> int:
    lines = read_JSON_lines(home / QUEUE_LOG)
    return lines[-1]["reads_per_run"] if lines else 1


def is_queue_logged(home: Path, now: datetime) -> bool:
    """Whether QUEUE_LOG has this Pacific day's line already."""
    lines = read_JSON_lines(home / QUEUE_LOG)
    return bool(lines) and datetime.fromisoformat(lines[-1]["at"]).astimezone(PACIFIC_TIME).date() == now.astimezone(PACIFIC_TIME).date()


def log_queue(home: Path, queue: Queue, now: datetime) -> bool:
    """Once each Pacific day, write how long the queue is, and with it how many reads a run makes from then on. Return whether it was written."""
    if is_queue_logged(home, now):
        return False
    lines = read_JSON_lines(home / QUEUE_LOG)
    length, reads_per_run = len(queue.docs), lines[-1]["reads_per_run"] if lines else 1
    before = next((line["queue_length"] for line in reversed(lines) if now - datetime.fromisoformat(line["at"]) >= GROWTH_PERIOD), None)
    if length <= LONG_QUEUE:
        reads_per_run = 1
    elif before is not None and length > before:
        reads_per_run = 2
    longest = min(queue.docs, key=lambda queued: queued.waiting_since, default=None)
    line = {
        "at": now.isoformat(timespec="seconds"),
        "queue_length": length,
        "docs_held_back_by_owner_limit": queue.held_back,
        "owners_with_two_unrecorded_docs": queue.busy_agents,
        "longest_waiting_doc": longest.checked.name if longest else None,
        "longest_waiting_since": longest.waiting_since.isoformat() if longest else None,
        "reads_per_run": reads_per_run,
    }
    append_json_line(home / QUEUE_LOG, line)
    return True


if __name__ == "__main__":
    print(f"page_queue: a library module. Run this tool as: {COMMAND}", file=sys.stderr)
    sys.exit(2)
