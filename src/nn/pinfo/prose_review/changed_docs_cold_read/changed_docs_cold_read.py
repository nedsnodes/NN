"""Have the docs cold-read that changed or that nobody had read, one an hour, and send each doc's owner the findings.

Usage:
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read run [--without_codex_until TIME] [--dry_run]
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read run_changed_paragraphs_cold_reads [--count_only]
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read record_findings_taken DOC_ID --taken_numbers NUMBERS --real_fault_numbers NUMBERS
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read findings_taken_report [--days N]

An owner should have a doc cold-read right after changing it. For fast reads, this job is the backstop. A doc is due for one if nn-gdocs
check_cold_read says that more than 100 of its words changed since its last cold read as a whole, or that it never had one, and it is read once it has been
due for 20 hours without a read.

This job also makes the full reads of docs that have settled. That is so for the kinds in FULL_READ_KINDS. A doc has settled if no more than
100 of its words have changed since a run at least 20 hours earlier, whose text the job keeps in kept_texts.json. It is then due for a full read
if more than 100 of its words changed since its last one, or if it had none, unless Drive says that the present text has had one. A doc that is
due for both reads gets only the full one. After a change that lets full reads find more (FULL_READ_CHECK_VERSION), each settled doc is due for one again.

A timer starts run every hour. Each run looks at all docs, and reads the one that has waited longest, or two while the queue is long and grows
(page_queue.py). An agent that hasn't recorded what it took of the findings on two of its docs gets no further ones until it has.
changed_docs_cold_read_left_out.json names the docs that the job never reads. It also leaves out handoffs and the docs of trials, tests and the
folders temp and archived.

The owner gets only findings that are worth a look: none on text that hasn't changed since the last read, or for a full read since the last
full one, and none on its header (both except from writing_guide_checker, which looks at the page as a whole, and except "Bad name" findings, because
pinfo_manager's list gets old names too), and none that say a link is missing, because readers see a doc's text without its links. After the fixes the owner runs record_findings_taken. If it
took any, that also makes the doc's text as it is then the text that later changes are counted from, so that the fixes don't make the doc due
again. After a full read it also records the read in Drive. If there was nothing to send, run does that. record_findings_taken also works while a run
is going: each of them holds the lock on the records only while it changes them (Outside.change_records).

run_changed_paragraphs_cold_reads has a timer of its own, which starts it every 15 minutes. It is in run_changed_paragraphs_cold_reads.py.
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.file_lock__common import hold_lock
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.prose_review.changed_docs_cold_read.changed_docs__common import (
    ACCOUNT,
    COMMAND,
    READ_KINDS,
    STATE_FOLDER,
    TOOL_NAME,
    ChangedDocsColdReadError,
    DocRead,
    FailedRead,
    KeptText,
    Outside,
    Records,
    Runner,
    describe_failed_command,
    find_doc_owner,
    list_docs,
    log_nothing_sent,
    log_outcome,
    number_finding,
    read_failed_output,
    save_findings,
    send_notices,
)
from nn.pinfo.prose_review.changed_docs_cold_read.page_queue import (
    RETRY_AFTER,
    CheckedDoc,
    DueDoc,
    Queue,
    QueuePlan,
    are_reads_paused,
    check_doc,
    is_queue_logged,
    log_queue,
    note_due,
    read_reads_per_run,
)
from nn.pinfo.prose_review.changed_docs_cold_read.run_changed_paragraphs_cold_reads import (
    COUNT_LOG,
    DOC_FAILURES_TO_REPORT,
    MAX_CHANGED_PARAGRAPHS_COLD_READS,
    count_changed_paragraphs_cold_reads,
    run_changed_paragraphs_cold_reads,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_readers import FAST_READER, SECOND_FAST_READER
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import BAD_NAME, COMMENT_START, TERM_READERS, WRITING_GUIDE_READER, clean_anchor
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import PROMISES_UNCHECKED
from nn.pinfo.prose_review.doc_use_counts__common import DocUseCountsError, read_doc_use_counts

CHECKS_AT_ONCE = 2  # of Google Docs, whose quota all Claude agents share
CHANGED_PARAGRAPHS_LOCK = "changed_paragraphs_cold_reads_lock"  # run and run_changed_paragraphs_cold_reads hold it while they work
CHANGED_PARAGRAPHS_WAIT_S = 1800  # how long run waits for a run_changed_paragraphs_cold_reads that is going
REPORT_AGAIN_AFTER = timedelta(hours=24)
SHARE_WITH_TERM_CHECKERS = 0.5  # of the reads, by lot, to see whether these two readers are worth their cost
READ_TIMEOUT_S = 2400  # more than run_cold_read needs if its first reader times out and another one stands in
EXIT_CODES = {"nothing_sent": 0, "counted": 0, "planned": 0, "recorded": 0, "reported": 0, "findings_sent": 1, "findings_to_send": 1, "refused": 1}
_MISSES_LINK = re.compile(r"\bno (?:path, file name or |path or )?link\b", re.IGNORECASE)


class BothDefectHuntsFailedError(ChangedDocsColdReadError):
    """A full read failed in a way that says that codex is probably out of credits."""


@dataclass(frozen=True)
class TakenCounts:
    """How many findings the owner took, of a read from before they had numbers."""

    taken: int
    real_faults: int

    @property
    def counts(self) -> tuple[int, int]:
        return self.taken, self.real_faults


@dataclass(frozen=True)
class TakenNumbers:
    """Which findings the owner took, by their numbers."""

    taken_numbers: list[int]
    real_fault_numbers: list[int]

    @property
    def counts(self) -> tuple[int, int]:
        return len(self.taken_numbers), len(self.real_fault_numbers)


Taken = TakenCounts | TakenNumbers


# --- Reading one ---


def _normalize(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip()


def split_comment(text: str, findings: Iterator[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Each finding of a comment, in which run_cold_read joins those on overlapping quotes, as the comment has it and as found_by_file has it.

    findings: those of found_by_file that no comment before this one held.
    """
    parts = []
    while text:
        finding = next(findings, {"problem": None})
        start = COMMENT_START.match(text)
        part = f"{start[0] if start else ''}{finding['problem']}"
        if not text.startswith(part):
            raise ChangedDocsColdReadError("run_cold_read's found_by_file doesn't have the findings of its doc_change_list in the same order.")
        parts.append((part, finding))
        text = text[len(part) :].removeprefix("\n\n")
    return parts


def choose_findings(
    changes: Sequence[dict[str, Any]], unplaced: Sequence[dict[str, Any]], found_by: Sequence[dict[str, Any]], header: str, doc: DueDoc
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The findings to send: comments for a doc_change_list, then those whose quote has no single place in the doc, with why.

    Also the findings themselves, in the order of their numbers. found_by: all findings of the read, as found_by_file has them.
    """
    old_lines = {_normalize(line) for line in doc.old_text.split("\n")}
    whole_text, changed_spans = "", []
    for line in filter(None, map(_normalize, doc.text.split("\n"))):
        if line not in old_lines:
            changed_spans.append((len(whole_text), len(whole_text) + len(line)))
        whole_text += line + " "

    def is_on_changed_text(quote: str) -> bool:
        """Whether the quote touches a changed line, or can't be found. A quote can run over several lines: here each cell of a table is one."""
        place = _normalize(quote)
        if place not in whole_text:
            place = re.sub(r"^\d+ ", "", place)  # the readers see a list item's number, but doc.text leaves it out
        starts = [match.start() for match in re.finditer(re.escape(place), whole_text)] if place else []
        return not starts or any(start < span_end and span_start < start + len(place) for start in starts for span_start, span_end in changed_spans)

    def is_only_in_header(quote: str) -> bool:
        place = _normalize(quote)
        return bool(place) and place not in whole_text and place in _normalize(header)

    def is_wanted(finding: dict[str, Any]) -> bool:
        quotes = [clean_anchor(one["anchor"]) for one in (finding, *finding["joined"])]
        if WRITING_GUIDE_READER in finding["found_by"] or finding["problem"].startswith(BAD_NAME):  # old names must reach pinfo_manager's list too
            is_new = True
        else:
            is_new = any(is_on_changed_text(quote) for quote in quotes if not is_only_in_header(quote))  # changes of the header don't make a doc due
        return is_new and not (_MISSES_LINK.search(finding["problem"]) and "__" in quotes[0] + finding["problem"])

    chosen, numbered = [], []

    def number(text: str, finding: dict[str, Any]) -> str:
        numbered.append(finding)
        return number_finding(len(numbered), text)

    findings = iter(found_by)
    for change in changes:
        kept = [number(comment, finding) for comment, finding in split_comment(change["text"], findings) if is_wanted(finding)]
        if kept:
            chosen.append({**change, "text": "\n\n".join(kept)})
    for shown, finding in zip(unplaced, findings, strict=True):
        if is_wanted(finding):
            text = number(shown["problem"], finding)
            chosen.append({"op": "comment", "doc": doc.doc_id, "find": shown["anchor"], "text": text, "not_placed_because": shown["reason"]})
    return chosen, numbered


def read_doc(outside: Outside, doc: DueDoc, without_codex: bool, with_term_checkers: bool) -> tuple[DocRead | None, list[str]]:
    """The read, or None if the doc is a contract whose changed promises must be checked first, and the warnings of run_cold_read."""
    # First, because a failure after the read would lose its findings.
    owner = find_doc_owner(outside.nn_gdocs("read", doc.doc_id, "--pending_suggestions", "mark"))
    with tempfile.TemporaryDirectory() as folder:
        changes_file = Path(folder) / "changes.json"
        command = [sys.executable, "-m", "nn.pinfo.prose_review.cold_read.run_cold_read", "--doc", doc.doc_id, "--account", ACCOUNT]
        command += ["--doc_change_list_file", str(changes_file), *(["--full"] if doc.kind == "full" else ["--without_codex"] if without_codex else [])]
        command += [part for reader in TERM_READERS if with_term_checkers for part in ("--with_reader", reader)]
        done = outside.run_reader_command(command, READ_TIMEOUT_S)
        if done.returncode not in (0, 1):
            output = read_failed_output(done)
            readers, found_by_file = output.get("readers", []), output.get("found_by_file")
            found_by = json.loads(Path(found_by_file).read_text(encoding="utf-8")) if found_by_file else []  # none if it failed before its readers ended
            log_nothing_sent(outside, output.get("review_run_id"), [finding["id"] for finding in found_by])
            failed = {reader["reader"] for reader in readers if reader["output_state"] != "answered"}
            message = describe_failed_command("run_cold_read", done)
            if {FAST_READER, SECOND_FAST_READER} <= failed:
                raise BothDefectHuntsFailedError(message)
            raise ChangedDocsColdReadError(message)
        output = json.loads(done.stdout)
        if output["output_state"] == PROMISES_UNCHECKED:
            return None, []
        changes = json.loads(changes_file.read_text(encoding="utf-8"))
        found_by = json.loads(Path(output["found_by_file"]).read_text(encoding="utf-8"))
    findings, numbered = choose_findings(changes, output["unplaced"], found_by, output["header"] or "", doc)
    sent_ids = [finding["id"] for finding in numbered]
    costs: dict[str, float] = {}
    for reader in output["readers"]:
        costs[reader["reader"]] = round(costs.get(reader["reader"], 0) + (reader.get("cost_usd") or 0), 4)
    now = outside.now()
    read = DocRead(
        doc_id=doc.doc_id,
        name=doc.name,
        owner=owner,
        at=now.isoformat(),
        snapshot_read_at=outside.read_cold_read_snapshot(doc.doc_id)["read_at"],
        found=len(found_by),
        sent=len(numbered),
        cost_usd=round(sum(costs.values()) + output["repeats_judge_cost_usd"], 4),
        findings_file=save_findings(outside, findings, f"{now:%Y-%m-%dT%H%M}__{doc.name}__{doc.doc_id}.json"),
        readers=list(dict.fromkeys(reader["reader"] for reader in output["readers"] if reader["output_state"] == "answered")),
        kind=doc.kind,
        numbered_findings=[{"id": finding["id"], "found_by": finding["found_by"]} for finding in numbered],
        left_out=[finding["id"] for finding in found_by if finding["id"] not in sent_ids],
        review_run_id=output.get("review_run_id"),
        cost_usd_by_reader=costs,
    )
    return read, output.get("warnings") or []


def record_in_drive(outside: Outside, read: DocRead) -> None:
    """Record a full read in Drive as the doc's last one, unless someone has made another since."""
    snapshot = outside.read_cold_read_snapshot(read.doc_id)
    if snapshot.get("full_read_at") == read.snapshot_read_at:
        time = f"{datetime.fromisoformat(read.snapshot_read_at).astimezone(UTC):%Y-%m-%dT%H:%MZ}"
        fingerprint = snapshot.get("full_read_fingerprint")
        try:
            outside.nn_gdocs("doc_full_review_record", read.doc_id, *(["--fingerprint", fingerprint] if fingerprint else []), "--time", time)
        except NnGdocsError as error:
            if (error.output or {}).get("output_state") != "not_found":  # a doc that is gone needs no record
                raise
    outside.change_read(read, is_in_drive=True)


def list_reads_for_drive(records: Records) -> list[DocRead]:
    return [read for read in records.reads if read.kind == "full" and not read.is_in_drive and not read.is_open]


# --- The commands ---


def choose_failures_to_report(records: Records, failing: Collection[str], now: datetime) -> set[str]:
    """Those that make this run an error: each at most once in REPORT_AGAIN_AFTER, also if some runs in between didn't try it."""
    recent = {failure: at for failure, at in records.failures_reported_at.items() if now - datetime.fromisoformat(at) < REPORT_AGAIN_AFTER}
    due = {failure for failure in failing if failure not in recent}
    records.failures_reported_at = recent | dict.fromkeys(due, now.isoformat())
    return due


def check_docs(
    outside: Outside, kept_before: Mapping[str, KeptText], problems: list[tuple[str, str]]
) -> tuple[list[CheckedDoc], dict[str, KeptText], set[str]]:
    """The docs that are due, the texts to keep, and the IDs of the docs that couldn't be checked. problems gets those with the reason."""
    due, kept_texts, unchecked, now = [], {}, set(), outside.now()
    with ThreadPoolExecutor(CHECKS_AT_ONCE) as pool:
        files = list_docs(outside)
        for file, future in [(file, pool.submit(check_doc, outside, file, kept_before.get(file["id"]), now)) for file in files]:
            try:
                kept, checked = future.result()
            except Exception as error:  # noqa: BLE001 - one doc that can't be checked doesn't stop the others
                problems.append((file["id"], f"{file['name']} couldn't be checked: {error}. The next run tries it again."))
                unchecked.add(file["id"])
                kept, checked = kept_before.get(file["id"]), None
            if checked:
                due.append(checked)
            if kept:
                kept_texts[file["id"]] = kept
    return due, kept_texts, unchecked


def run_reads(outside: Outside, dry_run: bool, without_codex: bool) -> dict[str, Any]:
    """without_codex: make no full reads, and the fast ones without codex."""
    output: dict[str, Any] = {"output_state": "error", "changed": False, "reasons": [], "warnings": [], "docs_read": [], "sent": [], "cost_usd": 0.0}
    output["without_codex"] = without_codex
    problems: list[tuple[str, str]] = []  # what failed, such as a doc's ID, and the text about it

    def report_problems(records: Records) -> None:
        reported = choose_failures_to_report(records, {failure for failure, _ in problems}, outside.now())
        for failure, text in problems:
            output["reasons" if failure in reported else "warnings"].append(text)

    open_at_start = {read.doc_id for read in outside.read_records().reads if read.is_open}
    kept_before = outside.read_kept_texts()
    due, kept_texts, unchecked = check_docs(outside, kept_before, problems)
    uses: Mapping[str, int] = {}
    try:
        uses = read_doc_use_counts(outside.home)
    except DocUseCountsError as error:
        output["warnings"].append(f"how often agents read each doc isn't known: {error}. So the docs of one day go in the order of their titles.")
    agents = read_nn_agents_config(nn_agents_config_path(outside.home))["agents"]
    plan = QueuePlan({doc.doc_id: doc for doc in due}, agents, uses, without_codex, open_at_start)
    reads_per_run = read_reads_per_run(outside.home)

    def choose_next(records: Records) -> DueDoc | None:
        """The next read, or None, with the reason in the output."""
        are_paused = are_reads_paused(records, outside.now())
        doc = None if are_paused else plan.choose_next(records, outside.now())
        output["reads_left_out_because"] = "failed_reads" if are_paused else None if doc else "nothing_to_read"
        return doc

    if dry_run:
        records = outside.read_records()
        before = copy.deepcopy(records)
        note_due(records, due, unchecked, outside.now())
        queue, chosen = plan.build(records, outside.now()), []
        while len(chosen) < reads_per_run and (doc := choose_next(records)):
            chosen.append(doc)
            plan.note_read(doc)
        report_problems(records)
        has_changed = records != before or not is_queue_logged(outside.home, outside.now())
        waiting = [read.name for read in records.reads if read.is_open and not read.notice_sent]
        to_record = [read.name for read in list_reads_for_drive(records)]
        return {
            "output_state": "error" if output["reasons"] else "findings_to_send" if waiting else "planned",
            "dry_run": True,
            "changed": bool(chosen or waiting or to_record or has_changed or kept_texts != kept_before),
            "reasons": output["reasons"],
            "warnings": output["warnings"],
            "due": len(due),
            "queue": [
                {
                    "doc": queued.checked.name,
                    "read": queued.read.kind,
                    "words_changed": queued.read.words_changed,
                    "waiting_since": queued.waiting_since.isoformat(),
                }
                for queued in queue.docs
            ],
            "to_read": [{"doc": doc.name, "read": doc.kind, "words_changed": doc.words_changed} for doc in chosen],
            "to_send": waiting,
            "to_record_in_drive": to_record,
            "reads_left_out_because": output["reads_left_out_because"],
            "without_codex": without_codex,
            **describe_queue(queue, reads_per_run),
        }
    output["changed"] = outside.change_records(lambda records: note_due(records, due, unchecked, outside.now()))
    if kept_texts != kept_before:
        outside.save_kept_texts(kept_texts)
        output["changed"] = True
    reads_left = reads_per_run
    while reads_left and (doc := choose_next(outside.read_records())):
        with_term_checkers = outside.draw() < SHARE_WITH_TERM_CHECKERS
        try:
            read, warnings = read_doc(outside, doc, without_codex, with_term_checkers)
        except Exception as error:  # noqa: BLE001 - a failed read doesn't stop the rest of the run
            reads_left -= 1
            text = f"{doc.name} got no {doc.kind} read: {type(error).__name__}: {error}. A later run tries it again if it is still due."
            problems.append((doc.doc_id, text))
            both_failed = isinstance(error, BothDefectHuntsFailedError)
            outside.change_records(lambda records, doc=doc, both_failed=both_failed: note_failed_read(records, doc, outside.now(), both_failed))
            output["changed"] = True
            continue
        if read is None:  # that was no read, so the next doc gets its turn
            plan.note_unchecked_promises(doc)
            continue
        reads_left -= 1
        plan.note_read(doc)
        outside.change_records(lambda records, doc=doc, read=read: note_read(records, doc, read))
        output["changed"] = True
        if not read.sent:
            log_nothing_sent(outside, read.review_run_id, read.left_out)
        output["warnings"] += [f"{doc.name} was read, but {warning}" for warning in warnings]
        output["docs_read"].append({"doc": read.name, "read": read.kind, "found": read.found, "to_send": read.sent, "with_term_checkers": with_term_checkers})
        output["cost_usd"] = round(output["cost_usd"] + read.cost_usd, 4)
    try:
        problems += [(f"notice to {owner}", problem) for owner, problem in send_notices(outside, output)]
        for read in list_reads_for_drive(outside.read_records()):
            try:
                record_in_drive(outside, read)
                output["changed"] = True
            except NnGdocsError as error:
                text = f"the full read of {read.name} couldn't be recorded in Drive: {error}. The next run tries it again."
                problems.append((f"record in Drive of {read.doc_id}", text))
    except Exception as error:  # noqa: BLE001 - so that the output still tells what was read and what it cost
        output["reasons"].append(f"{type(error).__name__}: {error}")
    output["changed"] |= outside.change_records(report_problems)
    queue = plan.build(outside.read_records(), outside.now())
    output["changed"] |= log_queue(outside.home, queue, outside.now())
    output |= describe_queue(queue, read_reads_per_run(outside.home))
    output["output_state"] = "error" if output["reasons"] else "findings_sent" if output["sent"] else "nothing_sent"
    return output


def describe_queue(queue: Queue, reads_per_run: int) -> dict[str, int]:
    return {"queue_length": len(queue.docs), "docs_held_back_by_owner_limit": queue.held_back, "reads_per_run": reads_per_run}


def note_read(records: Records, doc: DueDoc, read: DocRead) -> None:
    records.reads.append(read)
    records.failures_in_a_row = 0
    due_since = records.due_since.pop(doc.doc_id, {})
    if doc.kind == "fast" and "full" in due_since:
        records.due_since[doc.doc_id] = {"full": due_since["full"]}


def note_failed_read(records: Records, doc: DueDoc, now: datetime, both_defect_hunts_failed: bool) -> None:
    if records.failures_in_a_row == 0:
        records.failed_reads = [failed for failed in records.failed_reads if now - datetime.fromisoformat(failed.at) < RETRY_AFTER]
    records.failed_reads.append(FailedRead(doc.doc_id, now.isoformat(), both_defect_hunts_failed))
    records.failures_in_a_row += 1
    if both_defect_hunts_failed:
        records.both_defect_hunts_failed_at = now.isoformat()


def move_texts_on(outside: Outside, read: DocRead) -> None:
    """Count later changes from the doc's text as it is now, after the fixes: since the last read, and since the last full one, if this read was that.

    After a read of the changed paragraphs only text_at_changed_paragraphs_cold_read moves: its fixes still count as changes since the last read of the whole doc.
    """
    snapshot = outside.read_cold_read_snapshot(read.doc_id)
    is_last_of_paragraphs = read.kind == "changed_paragraphs" and snapshot.get("changed_paragraphs_cold_read_at") == read.snapshot_read_at
    is_last = read.kind != "changed_paragraphs" and snapshot.get("read_at") == read.snapshot_read_at
    is_last_full = read.kind == "full" and snapshot.get("full_read_at") == read.snapshot_read_at
    if not (is_last_of_paragraphs or is_last or is_last_full):
        return
    try:
        check = outside.nn_gdocs("check_cold_read", "--with_text", read.doc_id)
    except NnGdocsError as error:
        if (error.output or {}).get("output_state") != "not_found":  # a doc that is gone has no text to count changes from
            raise
        return
    if is_last:
        snapshot["text"] = check["text"]
    if is_last_of_paragraphs or (
        is_last and "text_at_changed_paragraphs_cold_read" in snapshot
    ):  # after a whole read, an older one would make these fixes count as unread
        snapshot["text_at_changed_paragraphs_cold_read"] = check["text"]
    if is_last_full:
        snapshot |= {"full_read_text": check["text"], "full_read_fingerprint": check.get("fingerprint")}
    write_file_atomically(outside.cold_read_snapshot_file(read.doc_id), json.dumps(snapshot, indent=1, ensure_ascii=False) + "\n", 0o600)


def why_refused(read: DocRead, taken: Taken) -> str | None:
    """Why what the owner gave can't be recorded for this read, or None."""
    if not isinstance(taken, TakenNumbers):
        if read.numbered_findings is not None:
            return "the findings of this read have numbers, so give --taken_numbers and --real_fault_numbers, as in the notice. --taken and --real_faults are counts."
        if not 0 <= taken.real_faults <= taken.taken:
            return "--real_faults counts some of the findings in --taken, so it can't be larger, and neither can be negative."
        return None
    if read.numbered_findings is None:
        return "the findings of this read have no numbers, so give their counts with --taken and --real_faults, as in the notice."
    for option, numbers in (("--taken_numbers", taken.taken_numbers), ("--real_fault_numbers", taken.real_fault_numbers)):
        if unknown := sorted(number for number in set(numbers) if not 1 <= number <= read.sent):
            return f"{option} has {', '.join(map(str, unknown))}, but the findings in {read.findings_file} have the numbers 1 to {read.sent}."
        if len(numbers) != len(set(numbers)):
            return f"{option} has a number twice."
    if not_taken := sorted(set(taken.real_fault_numbers) - set(taken.taken_numbers)):
        return f"--real_fault_numbers has {', '.join(map(str, not_taken))}, but --taken_numbers doesn't. A real fault counts only if you took the finding."
    return None


def record_findings_taken(outside: Outside, doc_id: str, given: Taken) -> dict[str, Any]:
    read = next((read for read in reversed(outside.read_records().reads) if read.doc_id == doc_id and read.sent), None)
    if read is None:
        return {
            "output_state": "refused",
            "changed": False,
            "reasons": [f"this job sent no findings on a doc with the ID {doc_id}. Copy the command from the notice."],
        }
    if reason := why_refused(read, given):
        return {"output_state": "refused", "changed": False, "reasons": [f"{reason} Nothing was saved."]}
    taken, real_faults = given.counts
    # Without fixes, the text that was read still counts. A later call only corrects the numbers: the doc may have changed again since the fixes.
    if read.taken is None and taken:
        move_texts_on(outside, read)
    numbers = asdict(given) if isinstance(given, TakenNumbers) else {}
    changed = outside.change_read(read, **{"taken": taken, "real_faults": real_faults, **numbers})
    if isinstance(given, TakenNumbers):
        log_outcome(outside, read, given.taken_numbers, given.real_fault_numbers)
    if read.kind == "full" and not read.is_in_drive:
        try:
            record_in_drive(outside, read)
        except NnGdocsError as error:
            raise ChangedDocsColdReadError(f"the numbers are saved, but not yet that this was a full read: {error}. Run the same command once more.") from error
        changed = True
    return {"output_state": "recorded", "changed": changed}


def count_reads(reads: Sequence[DocRead]) -> dict[str, float]:
    """The counts of these reads. What the owners took is known only of those that they have recorded, so findings_of_recorded_reads leaves out the others too."""
    recorded = [read for read in reads if read.taken is not None]
    return {
        "docs_read": len(reads),
        "cost_usd": round(sum(read.cost_usd for read in reads), 2),
        "docs_recorded": len(recorded),
        "findings_of_recorded_reads": sum(read.sent for read in recorded),
        "taken": sum(read.taken or 0 for read in recorded),
        "real_faults": sum(read.real_faults or 0 for read in recorded),
    }


def report_taken(outside: Outside, days: int) -> dict[str, Any]:
    since = outside.now() - timedelta(days=days)
    all_reads = outside.read_records().reads
    reads = [read for read in all_reads if datetime.fromisoformat(read.at) >= since]
    teams = sorted({read.team for read in reads})
    return {
        "output_state": "reported",
        **count_reads(reads),
        "by_readers": {team: count_reads([read for read in reads if read.team == team]) for team in teams},
        "by_read": {kind: count_reads([read for read in reads if read.kind == kind]) for kind in READ_KINDS},
        "not_recorded_yet": [
            {"doc": read.name, "doc_id": read.doc_id, "owner": read.owner, "findings": read.sent, "read_at": read.at} for read in all_reads if read.is_open
        ],
    }


def read_minute(text: str) -> datetime:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z", text):
        raise argparse.ArgumentTypeError("give a time in UTC to the minute, such as 2027-01-06T01:48Z")
    try:
        return datetime.fromisoformat(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text} is no time: {error}") from error


def is_codex_spared(outside: Outside, args: argparse.Namespace) -> bool:
    return args.without_codex_until is not None and outside.now() < args.without_codex_until


def read_numbers(text: str) -> list[int]:
    if text == "none":
        return []
    if not re.fullmatch(r"[0-9]+(?:,[0-9]+)*", text):
        raise argparse.ArgumentTypeError("give the findings' numbers, separated by commas without spaces, such as 3,7,12, or the word none")
    return [int(number) for number in text.split(",")]


def read_taken(args: argparse.Namespace, parser: ToolArgumentParser) -> Taken:
    numbers, counts = (args.taken_numbers, args.real_fault_numbers), (args.taken, args.real_faults)
    if None not in numbers and counts == (None, None):
        return TakenNumbers(*numbers)
    if None not in counts and numbers == (None, None):
        return TakenCounts(*counts)
    parser.error(
        "record_findings_taken needs both --taken_numbers and --real_fault_numbers, and nothing else beside the DOC_ID. "
        "Only for a read whose findings have no numbers, it needs both --taken and --real_faults instead."
    )


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Cold-read the docs that changed and that nobody had read, make the full cold read of those that have settled, and tell their owners.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run",
        help="read the doc that has waited longest, and send the findings",
        description="Exit 0 if no findings were sent, 1 if some were, 2 if anything failed; a failure that lasts gives 2 only once in 24 hours, and else a warning. "
        "If another reader stood in for one that failed, that is only a warning. Makes one read, or two while the queue is long and grows. "
        "If another run is going, it does nothing: exit 0, with other_run_is_going true. "
        "With --dry_run: exit 0 if no findings of an earlier run wait to be sent, 1 if some do, 2 if anything failed.",
    )
    run.add_argument(
        "--without_codex_until",
        type=read_minute,
        metavar="TIME",
        help="until this time, in UTC, such as 2027-01-06T01:48Z, make the fast reads without codex and no full ones, and don't read a doc that needs a full read and was never read. After it, the option changes nothing",
    )
    run.add_argument(
        "--dry_run",
        action="store_true",
        help="list the queue, and the docs that a run would read now; read, save and send nothing. words_changed stops at 101, which means more than 100, "
        "or that the text of the last read isn't known",
    )
    changed_paragraphs_parser = commands.add_parser(
        "run_changed_paragraphs_cold_reads",
        help="read what changed a little in docs that have been quiet for an hour, and all changes in contracts after 20 quiet minutes, and send the findings",
        description="Exit 0 if no findings were sent, 1 if some were, 2 if something failed. With --count_only: exit 0 if nothing failed, else 2. "
        f"In both cases, a doc that can't be checked or read is at first only a warning. It gives exit 2 at its failure number {DOC_FAILURES_TO_REPORT} in a row, "
        "and while it goes on failing, again once every 24 hours. "
        f"Makes at most {MAX_CHANGED_PARAGRAPHS_COLD_READS} reads in 24 hours, each only of the changed paragraphs of a doc. "
        "While another run or run_changed_paragraphs_cold_reads is going, it does nothing: exit 0, with other_run_is_going true.",
    )
    changed_paragraphs_parser.add_argument(
        "--count_only",
        action="store_true",
        help=f"make no read and send nothing, but log in ~/{COUNT_LOG} what would be read, and go on from there as if it had been",
    )
    record = commands.add_parser(
        "record_findings_taken",
        help="record which findings on a doc you took",
        description="Exit 0 if it is recorded, 1 if it is refused, because the job sent no findings on the doc or the numbers don't fit, 2 on an error. "
        "Run it after your fixes: the first time, the doc's text at that moment becomes the text that later changes are counted from. After a full read it also records that read in Drive.",
    )
    record.add_argument("doc_id", metavar="DOC_ID", help="the doc's ID, from the notice")
    record.add_argument(
        "--taken_numbers",
        type=read_numbers,
        metavar="NUMBERS",
        help="the numbers of the findings that you took, such as 3,7,12, or none. They stand in square brackets before the findings",
    )
    record.add_argument(
        "--real_fault_numbers",
        type=read_numbers,
        metavar="NUMBERS",
        help="those of them that were real faults, or none: the text was wrong, contradicted itself or would have made a reader do the wrong thing",
    )
    record.add_argument("--taken", type=int, metavar="N", help="only for a read whose findings have no numbers: how many of them you took, 0 or more")
    record.add_argument("--real_faults", type=int, metavar="N", help="only with --taken: how many of those were real faults")
    report = commands.add_parser(
        "findings_taken_report",
        help="count what the owners took",
        description="Exit 0 with the counts of the docs read in the last days, or 2 on an error. findings_of_recorded_reads, taken and real_faults count only docs whose owner has recorded them. by_readers gives the same counts for each team of readers, and by_read for reads of the changed paragraphs, fast and full reads. not_recorded_yet lists the others, however old.",
    )
    report.add_argument("--days", type=int, default=14, metavar="N", help="how many days back (default 14)")
    return parser


def run_alone(outside: Outside, without_codex: bool) -> dict[str, Any]:
    """run, or nothing while another run or a run_changed_paragraphs_cold_reads is going: the timer starts it again soon."""
    folder = outside.home / STATE_FOLDER
    with hold_lock(folder / "lock") as is_only_run:
        if is_only_run:
            with hold_lock(folder / CHANGED_PARAGRAPHS_LOCK, CHANGED_PARAGRAPHS_WAIT_S) as is_held:
                if is_held:
                    return run_reads(outside, dry_run=False, without_codex=without_codex)
    return {**build_other_run_output(), "without_codex": without_codex}


def build_other_run_output() -> dict[str, Any]:
    return {"output_state": "nothing_sent", "changed": False, "other_run_is_going": True, "docs_read": [], "sent": [], "cost_usd": 0.0}


def run_changed_paragraphs_cold_reads_alone(outside: Outside, count_only: bool) -> dict[str, Any]:
    """run_changed_paragraphs_cold_reads, or nothing if run, which holds the same lock, or another run_changed_paragraphs_cold_reads is going: the next timer starts it again soon."""
    with hold_lock(outside.home / STATE_FOLDER / CHANGED_PARAGRAPHS_LOCK) as is_held:
        if not is_held:
            return build_other_run_output()
        return count_changed_paragraphs_cold_reads(outside) if count_only else run_changed_paragraphs_cold_reads(outside)


def send_notice(owner: str, text: str) -> str | None:
    return run_send_named_agent_message(TOOL_NAME, owner, text, subprocess.run).problem


def main(
    argv: Sequence[str] | None = None,
    *,
    home: Path | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    runner: Runner = subprocess.run,
    send: Callable[[str, str], str | None] = send_notice,
    draw: Callable[[], float] = random.random,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    taken = read_taken(args, parser) if args.command == "record_findings_taken" else None
    outside = Outside(home or Path.home(), now, runner, send, draw)
    try:
        if args.command == "findings_taken_report":
            output = report_taken(outside, args.days)
        elif taken:
            output = record_findings_taken(outside, args.doc_id, taken)
        elif args.command == "run_changed_paragraphs_cold_reads":
            output = run_changed_paragraphs_cold_reads_alone(outside, args.count_only)
        elif args.dry_run:
            output = run_reads(outside, dry_run=True, without_codex=is_codex_spared(outside, args))
        else:
            output = run_alone(outside, is_codex_spared(outside, args))
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
