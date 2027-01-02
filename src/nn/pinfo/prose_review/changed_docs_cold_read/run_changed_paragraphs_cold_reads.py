"""The reads of changed paragraphs in changed_docs_cold_read: a doc that changed a little is read an hour after its last edit, only where it changed.

A contract is read 20 minutes after its last edit, and also if it changed more, because contract_promise_checker looks at its changed promises.

A doc is due if nn-gdocs check_cold_read says changed_a_little: at most 100 of its words changed since its last read as a whole, and more than
10 of them no reader has seen. It must also have been quiet for QUIET_TIME: nobody has changed its text, and the user hasn't commented. The read
is changed_paragraphs_cold_read --doc, which notes in the doc's cold_read_snapshot which text it has read. In 24 hours there are at most
MAX_CHANGED_PARAGRAPHS_COLD_READS, first of docs that the user changed.

A run starts every 15 minutes, and asking Google about every doc takes minutes. So it remembers, in docs_looked_at.json, the docs that weren't
changed_a_little, and looks at each again only once the doc or its cold_read_snapshot has changed.

A check or read that fails is only a warning at first, because Google often refuses a single request and the next run tries again. The run fails
(exit 2, which sends an alert) for a doc that failed DOC_FAILURES_TO_REPORT times in a row, and then once every REPORT_AGAIN_AFTER while that goes
on. Such a doc is read again only RETRY_AFTER its last failed read, because each failed read takes a place in MAX_CHANGED_PARAGRAPHS_COLD_READS.

With count_only it reads and sends nothing. It keeps each text that it would have read in changed_paragraphs_cold_reads_counted.json, and counts later changes
from there, as after a real read. Each such read is also a line in COUNT_LOG. The cold_read_snapshots stay as they are.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, as_completed, wait
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.changed_words_count__common import count_words_changed
from nn.common.json_file__common import append_json_line
from nn.pinfo.prose_review.changed_docs_cold_read.changed_docs__common import (
    ACCOUNT,
    COMMAND,
    STATE_FOLDER,
    TOOL_NAME,
    ChangedDocsColdReadError,
    DocRead,
    FailingDoc,
    KeptText,
    Outside,
    Records,
    describe_failed_command,
    find_doc_owner,
    list_docs,
    log_nothing_sent,
    number_finding,
    read_failed_output,
    save_findings,
    send_notices,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_doc import CONTRACT_ENDING, has_unchecked_promises
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ColdReadTarget, locate_anchor, touches_suggestion
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import accepted_visible_text
from nn.pinfo.prose_review.nn_gdocs_check__common import MAX_WORDS_CHANGED, MAX_WORDS_UNREAD

COUNT_LOG = Path(".local/state/NN_logs/pinfo/prose_review") / TOOL_NAME / "changed_paragraphs_cold_reads_counted.jsonl"  # in the home folder
QUIET_TIME = timedelta(hours=1)
QUIET_TIME_OF_CONTRACT = timedelta(minutes=20)  # so that code and tests are seldom built from a changed promise before it was checked
MAX_CHANGED_PARAGRAPHS_COLD_READS = 100  # in LIMIT_PERIOD: about $4 to $8, and up to about $1.70 more for each long contract
LIMIT_PERIOD = timedelta(hours=24)
CHECKS_AT_ONCE = 2  # of Google Docs, whose quota all Claude agents share
FAILURES_TO_STOP = 3  # in a row: then the cause is probably not the doc, as when claude has hit its usage limit
DOC_FAILURES_TO_REPORT = 3  # of the same doc in a row, one a run: then the cause probably doesn't pass by itself
REPORT_AGAIN_AFTER = timedelta(hours=24)
RETRY_AFTER = timedelta(hours=4)
READ_TIMEOUT_S = 1500  # more than one read needs if its slowest reader, contract_promise_checker, times out twice
READER = "changed_paragraphs_cold_read"  # stands for all its readers in findings_taken_report


@dataclass(frozen=True)
class SlightlyChangedDoc:
    """A doc whose changed paragraphs are due for a read."""

    doc_id: str
    name: str
    text: str
    words: int  # changed, and seen by no reader; 101 means more than 100
    by_user: bool  # whether the user has changed it since its last read
    last_activity: datetime | None  # None if nn-gdocs doesn't know it
    text_changed_at: datetime | None  # likewise; unlike last_activity, it leaves out the user's comments


@dataclass
class CountedReads:
    """What count_only remembers of the reads that it only counted."""

    texts: dict[str, KeptText] = field(default_factory=dict)  # by doc: the text that would have been read last, and when
    times: list[str] = field(default_factory=list)  # of the counted reads in the last LIMIT_PERIOD


@dataclass
class RunNotes:
    """What a run notes for report_problems. A doc that is due but waits is in none of these."""

    fine: set[str] = field(default_factory=set)  # the docs that were read, or found not due
    problems: dict[str, str] = field(default_factory=dict)  # by doc: why its check or read failed
    read_failed_at: dict[str, str] = field(default_factory=dict)  # by doc, if it was the read


Look = list[Any]  # a doc's modifiedTime, and when its cold_read_snapshot was last written, or None if there is none


def _state_file(outside: Outside, name: str) -> Path:
    return outside.home / STATE_FOLDER / name


def read_counted_reads(outside: Outside) -> CountedReads:
    file = _state_file(outside, "changed_paragraphs_cold_reads_counted.json")
    if not file.exists():
        return CountedReads()
    data = json.loads(file.read_text(encoding="utf-8"))
    return CountedReads({doc_id: KeptText(**kept) for doc_id, kept in data["texts"].items()}, data["times"])


def read_looks(outside: Outside) -> dict[str, Look]:
    file = _state_file(outside, "docs_looked_at.json")
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}


def save_state(file: Path, state: Any) -> None:
    write_file_atomically(file, json.dumps(state, indent=1, ensure_ascii=False) + "\n", 0o600)


# --- Which docs are due ---


def look_at(outside: Outside, file: dict[str, Any]) -> Look:
    cold_read_snapshot_file = outside.cold_read_snapshot_file(file["id"])
    return [file.get("modifiedTime"), cold_read_snapshot_file.stat().st_mtime_ns if cold_read_snapshot_file.exists() else None]


def check_doc(outside: Outside, file: dict[str, Any], counted: KeptText | None, now: datetime) -> tuple[bool, SlightlyChangedDoc | None]:
    """Whether the doc's changed paragraphs need a read, and the doc if that is due now. counted: the last read that was only counted."""
    check = outside.nn_gdocs("check_cold_read", file["id"], "--with_text", "--with_activity")
    state = check["output_state"]
    has_changed_promises = has_unchecked_promises(file["name"], check)
    if state in ("current", "changed", "never", "exempt") and not has_changed_promises:
        return False, None
    if state != "changed_a_little" and not has_changed_promises:
        raise ChangedDocsColdReadError(f"check_cold_read says {state}: {'; '.join(check.get('reasons') or [])}")
    changed_at, by_user_at, commented_at = (
        datetime.fromisoformat(time) if (time := check["activity"][name]) else None for name in ("text_changed_at", "user_changed_at", "user_commented_at")
    )
    last_activity = max(filter(None, (changed_at, by_user_at, commented_at)), default=None)
    if last_activity and now - last_activity < (QUIET_TIME_OF_CONTRACT if file["name"].endswith(CONTRACT_ENDING) else QUIET_TIME):
        return True, None
    snapshot = outside.read_cold_read_snapshot(file["id"])
    old_text = snapshot.get("text_at_changed_paragraphs_cold_read", snapshot["text"])
    last_read = max(datetime.fromisoformat(snapshot[name]) for name in ("read_at", "changed_paragraphs_cold_read_at") if snapshot.get(name))
    is_counted_last = counted is not None and datetime.fromisoformat(counted.since) > last_read
    if counted and is_counted_last:
        old_text, last_read = counted.text, datetime.fromisoformat(counted.since)
    words = count_words_changed(old_text, check["text"], limit=MAX_WORDS_CHANGED)
    if is_counted_last and words <= MAX_WORDS_UNREAD:  # check_cold_read doesn't know the counted read
        return True, None
    by_user = by_user_at is not None and by_user_at > last_read
    return True, SlightlyChangedDoc(file["id"], file["name"], check["text"], words, by_user, last_activity, changed_at)


def find_due_docs(outside: Outside, counted: CountedReads, now: datetime, notes: RunNotes) -> list[SlightlyChangedDoc]:
    """The docs to read now, in this order. A doc whose owner still has findings to record waits, and so does one that keeps failing."""
    records = outside.read_records()
    open_docs = {read.doc_id for read in records.reads if read.is_open}
    paused_docs = {doc_id for doc_id, failing in records.failing_docs.items() if is_paused(failing, now)}
    looks_before, looks, due = read_looks(outside), {}, []
    with ThreadPoolExecutor(CHECKS_AT_ONCE) as pool:
        checks = {}
        for file in list_docs(outside):
            doc_id, look = file["id"], look_at(outside, file)
            if look[0] and looks_before.get(doc_id) == look:
                looks[doc_id] = look
            elif doc_id not in open_docs:
                checks[pool.submit(check_doc, outside, file, counted.texts.get(doc_id), now)] = file, look
        for check in as_completed(checks):
            file, look = checks[check]
            try:
                needs_read, doc = check.result()
            except Exception as error:  # noqa: BLE001 - one doc that can't be checked doesn't stop the others
                notes.problems[file["id"]] = f"{file['name']} couldn't be checked: {str(error).rstrip('.')}."
                continue
            if not needs_read:
                looks[file["id"]] = look
            if doc is None:
                notes.fine.add(file["id"])
            elif doc.doc_id not in paused_docs:
                due.append(doc)
    if looks != looks_before:
        save_state(_state_file(outside, "docs_looked_at.json"), looks)
    return sorted(due, key=lambda doc: (not doc.by_user, doc.last_activity or now, doc.name))


def count_places(read_times: Sequence[str], now: datetime) -> int:
    return max(0, MAX_CHANGED_PARAGRAPHS_COLD_READS - sum(now - datetime.fromisoformat(time) < LIMIT_PERIOD for time in read_times))


# --- Reading one ---


def build_changes(findings: Sequence[dict[str, Any]], doc: SlightlyChangedDoc, page: dict[str, Any]) -> list[dict[str, Any]]:
    """The findings as comments of a doc_change_list. One that nn-gdocs would refuse to place says why. page: what nn-gdocs read gave for the doc."""
    shown, suggested = accepted_visible_text(page["text"], page.get("suggestions"))
    target = ColdReadTarget(text=shown, doc=doc.doc_id, title=doc.name, revision_id=None, suggested=suggested)
    placed: list[tuple[int, int]] = []  # where the comments so far go in doc.text

    def why_not_placed(finding: dict[str, Any]) -> str | None:
        if finding["anchor"] is None:
            return "the reader gave no quote"
        if not finding["anchor_found"]:
            return "the quote isn't in the text that the reader saw"
        where, where_shown = locate_anchor(finding["anchor"], doc.text), locate_anchor(finding["anchor"], shown)
        if isinstance(where, str):
            return where
        if not isinstance(where_shown, str) and touches_suggestion(*where_shown, target):
            return "the quote touches a pending suggestion"
        if any(where[0] < end and start < where[1] for start, end in placed):
            return "the quote overlaps the one of another finding above: add this text to that comment"
        placed.append(where)
        return None

    changes = [
        {"op": "comment", "doc": doc.doc_id, "find": finding["anchor"], "text": number_finding(number, finding["problem"])}
        for number, finding in enumerate(findings, 1)
    ]
    return [change | ({"not_placed_because": why} if (why := why_not_placed(finding)) else {}) for change, finding in zip(changes, findings, strict=True)]


def read_changed_paragraphs(outside: Outside, doc: SlightlyChangedDoc) -> tuple[DocRead | None, list[str]]:
    """The read, or None if the doc has changed meanwhile so that it isn't due for this read now, and the reader command's warnings."""
    _, due_now = check_doc(outside, {"id": doc.doc_id, "name": doc.name}, None, outside.now())
    if due_now is None:  # the doc can have waited long for its turn, and someone can be editing it again
        return None, []
    doc = due_now
    page = outside.nn_gdocs(
        "read", doc.doc_id, "--link_addresses", "--pending_suggestions", "mark"
    )  # first, because a failure after the read would lose its findings
    owner = find_doc_owner(page)
    command = [sys.executable, "-m", "nn.pinfo.prose_review.changed_paragraphs_cold_read", "--doc", doc.doc_id, "--account", ACCOUNT, "--no_hurry"]
    done = outside.run_reader_command(command, READ_TIMEOUT_S)
    if done.returncode not in (0, 1):
        failed = read_failed_output(done)
        log_nothing_sent(outside, failed.get("review_run_id"), [finding["id"] for finding in failed.get("findings", [])])
        raise ChangedDocsColdReadError(describe_failed_command(READER, done))
    output = json.loads(done.stdout)
    if output["output_state"] in ("current", "exempt", "whole_read_due"):
        return None, []
    now, changes = outside.now(), build_changes(output["findings"], doc, page)
    read = DocRead(
        doc_id=doc.doc_id,
        name=doc.name,
        owner=owner,
        at=now.isoformat(),
        snapshot_read_at=outside.read_cold_read_snapshot(doc.doc_id).get("changed_paragraphs_cold_read_at") or "",
        found=len(changes),
        sent=len(changes),
        cost_usd=output["cost_usd"],
        findings_file=save_findings(outside, changes, f"{now:%Y-%m-%dT%H%M}_changed_paragraphs__{doc.name}__{doc.doc_id}.json"),
        readers=[READER],
        kind="changed_paragraphs",
        numbered_findings=[{"id": finding["id"], "found_by": finding["found_by"]} for finding in output["findings"]],
        review_run_id=output.get("review_run_id"),
        cost_usd_by_reader=output["cost_usd_by_reader"],
        text_changed_at=doc.text_changed_at.isoformat() if doc.text_changed_at else None,
    )
    return read, output.get("warnings") or []


# --- The command ---


def note_failed_read(records: Records, failed_at: datetime) -> None:
    records.failed_changed_paragraphs_cold_reads = [
        time for time in records.failed_changed_paragraphs_cold_reads if failed_at - datetime.fromisoformat(time) < LIMIT_PERIOD
    ]
    records.failed_changed_paragraphs_cold_reads.append(failed_at.isoformat())


def is_paused(failing: FailingDoc, now: datetime) -> bool:
    """Whether no read of the doc may start yet, because it keeps failing."""
    read_failed_at = failing.read_failed_at
    return failing.failures >= DOC_FAILURES_TO_REPORT and read_failed_at is not None and now - datetime.fromisoformat(read_failed_at) < RETRY_AFTER


def report_problems(outside: Outside, notes: RunNotes, output: dict[str, Any]) -> None:
    """Add each problem to the output's warnings, or to its reasons if the doc keeps failing and that wasn't reported lately."""

    def note(records: Records) -> None:
        now = outside.now()
        records.failing_docs = {doc_id: failing for doc_id, failing in records.failing_docs.items() if doc_id not in notes.fine}
        for doc_id, problem in notes.problems.items():
            before = records.failing_docs.get(doc_id, FailingDoc(0, None, None))
            failing = replace(before, failures=before.failures + 1, read_failed_at=notes.read_failed_at.get(doc_id, before.read_failed_at))
            keeps_failing = failing.failures >= DOC_FAILURES_TO_REPORT
            is_reported_now = keeps_failing and (failing.reported_at is None or now - datetime.fromisoformat(failing.reported_at) >= REPORT_AGAIN_AFTER)
            if is_reported_now:
                failing = replace(failing, reported_at=now.isoformat())
            if keeps_failing:
                problem += f" That was failure {failing.failures} in a row, so the cause probably doesn't pass by itself: find it."
            if is_paused(failing, now):
                problem += f" Each run checks the doc again, but starts a read of it only {RETRY_AFTER // timedelta(hours=1)} hours after the last failed one."
            else:
                problem += " The next run tries it again if it is still due."
            output["reasons" if is_reported_now else "warnings"].append(problem)
            records.failing_docs[doc_id] = failing

    output["changed"] |= outside.change_records(note)


def run_changed_paragraphs_cold_reads(outside: Outside) -> dict[str, Any]:
    """Make the reads that are due, and send the findings."""
    output: dict[str, Any] = {"output_state": "error", "changed": False, "reasons": [], "warnings": [], "docs_read": [], "sent": [], "cost_usd": 0.0}
    now, notes = outside.now(), RunNotes()
    due = find_due_docs(outside, CountedReads(), now, notes)
    records = outside.read_records()
    places = count_places([*(read.at for read in records.reads if read.kind == "changed_paragraphs"), *records.failed_changed_paragraphs_cold_reads], now)
    waiting, failures_in_a_row = due[:places][::-1], 0
    docs: dict[Future[tuple[DocRead | None, list[str]]], SlightlyChangedDoc] = {}
    with ThreadPoolExecutor(FAILURES_TO_STOP) as pool:
        while docs or (waiting and failures_in_a_row < FAILURES_TO_STOP):
            while waiting and len(docs) + failures_in_a_row < FAILURES_TO_STOP:  # so that no more start than may fail in a row
                doc = waiting.pop()
                docs[pool.submit(read_changed_paragraphs, outside, doc)] = doc
            for future in wait(docs, return_when=FIRST_COMPLETED).done:
                doc = docs.pop(future)
                try:
                    read, warnings = future.result()
                except Exception as error:  # noqa: BLE001 - one failed read doesn't lose the others
                    failures_in_a_row += 1
                    failed_at = outside.now()
                    output["changed"] |= outside.change_records(lambda records, failed_at=failed_at: note_failed_read(records, failed_at))
                    notes.read_failed_at[doc.doc_id] = failed_at.isoformat()
                    cause = f"{type(error).__name__}: {str(error).rstrip('.')}"
                    notes.problems[doc.doc_id] = f"{doc.name} got no read of its changed paragraphs: {cause}."
                    continue
                failures_in_a_row = 0
                notes.fine.add(doc.doc_id)
                if read is None:
                    continue
                output["changed"] |= outside.change_records(lambda records, read=read: records.reads.append(read))
                if not read.sent:
                    log_nothing_sent(outside, read.review_run_id, read.left_out)
                output["warnings"] += [f"{doc.name} was read, but {warning}" for warning in warnings]
                output["docs_read"].append({"doc": doc.name, "read": read.kind, "found": read.found, "to_send": read.sent})
                output["cost_usd"] = round(output["cost_usd"] + read.cost_usd, 4)
    if waiting:
        output["warnings"].append(
            f"{FAILURES_TO_STOP} reads of changed paragraphs failed in a row, so this run started no more. {len(waiting)} docs wait for the next run."
        )
    output["reasons"] += [problem for _, problem in send_notices(outside, output)]
    report_problems(outside, notes, output)
    output["output_state"] = "error" if output["reasons"] else "findings_sent" if output["sent"] else "nothing_sent"
    return output


def count_changed_paragraphs_cold_reads(outside: Outside) -> dict[str, Any]:
    """Log the reads that run_changed_paragraphs_cold_reads would make now, as if it had made them."""
    output: dict[str, Any] = {"output_state": "error", "changed": False, "reasons": [], "warnings": []}
    now, notes = outside.now(), RunNotes()
    counted = read_counted_reads(outside)
    docs = find_due_docs(outside, counted, now, notes)[: count_places(counted.times, now)]
    for doc in docs:
        append_json_line(outside.home / COUNT_LOG, {"at": now.isoformat(), "doc": doc.name, "doc_id": doc.doc_id, "words": doc.words, "by_user": doc.by_user})
        counted.texts[doc.doc_id] = KeptText(doc.text, now.isoformat())
        counted.times.append(now.isoformat())
    if docs:
        counted.times = [time for time in counted.times if now - datetime.fromisoformat(time) < LIMIT_PERIOD]
        save_state(_state_file(outside, "changed_paragraphs_cold_reads_counted.json"), asdict(counted))
    output["changed"] = bool(docs)
    report_problems(outside, notes, output)
    output["output_state"] = "error" if output["reasons"] else "counted"
    return output | {"would_read": [{"doc": doc.name, "words": doc.words, "by_user": doc.by_user} for doc in docs]}


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
