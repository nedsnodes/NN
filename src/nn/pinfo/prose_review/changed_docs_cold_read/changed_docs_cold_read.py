"""Have the docs cold-read that changed and that nobody had read, and send each doc's owner the findings.

Usage:
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read run [--if_due] [--dry_run]
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read run_changed_paragraphs_cold_reads [--count_only]
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read record_findings_taken DOC_ID --taken N --real_faults N
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read findings_taken_report [--days N]

An owner should have a doc cold-read right after changing it. For fast reads, this job is the backstop. A doc is due for one if nn-gdocs
check_cold_read says that more than 100 of its words changed since its last cold read as a whole, or that it never had one. run reads a doc that was
already due at a run at least 20 hours earlier and has had no read since.

This job also makes the full reads of docs that have settled. That is so for the kinds in FULL_READ_KINDS. A doc has settled if no more than
100 of its words have changed since a run at least 20 hours earlier, whose text the job keeps in kept_texts.json. It is then due for a full read
if more than 100 of its words changed since its last one, or if it had none, unless Drive says that the present text has had one. A doc that is
due for both reads gets only the full one, or the fast one if the full one failed or had no place. After a change that lets full reads find more
(FULL_READ_CHECK_VERSION), each settled doc is due for one again.

A timer starts run --if_due every four hours. That makes reads only if the wait since the last round is over (job_pace__common). During the wait it
still looks at all docs, because it must see a doc several times to know that it has settled, and sends what is left to send.

In 20 hours, run makes at most MAX_FULL_READS full reads, one after another, and then at most MAX_FAST_READS fast ones. Full reads go first to
the docs that agents read most often (read_use_counts), and fast reads to those with the most changed words.
changed_docs_cold_read_left_out.json names the docs that it never reads. It also leaves out prompts, instructions, handoffs, the
folders temp and archived, tests' docs, and each doc whose owner hasn't recorded yet what they took of its last findings.

The owner gets only findings that are worth a look: none on text that hasn't changed since the last read, or for a full read since the last
full one, and none on its header (both except from writing_guide_checker, which looks at the page as a whole, and except "Bad name" findings, because
pinfo_manager's list gets old names too), and none that say a link is missing, because readers see a doc's text without its links. After the fixes the owner runs record_findings_taken. If it
took any, that also makes the doc's text as it is then the text that later changes are counted from, so that the fixes don't make the doc due
again. After a full read it also records the read in Drive. If there was nothing to send, run does that. record_findings_taken also works while a run
is going: each of them holds the lock on the records only while it changes them (Outside.change_records).

run_changed_paragraphs_cold_reads has a timer of its own, which starts it every 15 minutes. It is in run_changed_paragraphs_cold_reads.py.
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import hold_lock
from nn.pinfo.prose_review.changed_docs_cold_read.changed_docs__common import (
    ACCOUNT,
    COMMAND,
    READ_KINDS,
    STATE_FOLDER,
    TOOL_NAME,
    ChangedDocsColdReadError,
    DocRead,
    KeptText,
    Outside,
    Records,
    Runner,
    count_words_changed,
    describe_failed_command,
    find_doc_owner,
    list_docs,
    save_findings,
    send_notices,
)
from nn.pinfo.prose_review.changed_docs_cold_read.run_changed_paragraphs_cold_reads import (
    COUNT_LOG,
    DOC_FAILURES_TO_REPORT,
    MAX_CHANGED_PARAGRAPHS_COLD_READS,
    count_changed_paragraphs_cold_reads,
    run_changed_paragraphs_cold_reads,
)
from nn.pinfo.prose_review.cold_read.run_cold_read import run_cold_read
from nn.pinfo.prose_review.cold_read.run_cold_read.cold_readers import FAST_READER, SECOND_FAST_READER
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import COMMENT_START, WRITING_GUIDE_READER
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import find_last_full_read
from nn.pinfo.prose_review.job_pace__common import JobPace, start_round

USE_COUNTS_FOLDER = Path(".local/state/NN_logs/operations/skill_mini_agent_doc_uses")  # in the home folder
MAX_FAST_READS = 10  # in A_DAY: about $2.50
MAX_FULL_READS = 10  # in A_DAY: about $10
MAX_READS = {"fast": MAX_FAST_READS, "full": MAX_FULL_READS}
MAX_WORDS_CHANGED = 100  # as in nn-gdocs check_cold_read
FULL_READ_KINDS = ("__AA", "__best_practices", "__contract", "__glossary", "__HLD", "__runbook", "__test_plan")
A_DAY = timedelta(hours=20)  # under 24 hours, because a run can start a little earlier than the one before
READS_AT_ONCE = 2  # of Google Docs, whose quota all Claude agents share
CHANGED_PARAGRAPHS_LOCK = "changed_paragraphs_cold_reads_lock"  # run and run_changed_paragraphs_cold_reads hold it while they work
CHANGED_PARAGRAPHS_WAIT_S = 1800  # how long run waits for a run_changed_paragraphs_cold_reads that is going
READ_TIMEOUT_S = 2400  # more than run_cold_read needs if its first reader times out and another one stands in
EXIT_CODES = {"nothing_sent": 0, "counted": 0, "planned": 0, "recorded": 0, "reported": 0, "findings_sent": 1, "findings_to_send": 1, "refused": 1}
_WEEK_FILE = re.compile(r"(\d{4}-\d\d-\d\d)_to_(\d{4}-\d\d-\d\d)\.json")
_MISSES_LINK = re.compile(r"\bno (?:path, file name or |path or )?link\b", re.IGNORECASE)


class BothDefectHuntsFailedError(ChangedDocsColdReadError):
    """A full read failed in a way that says that codex is probably out of credits."""


class PartlyAnsweredReadError(ChangedDocsColdReadError):
    """A read failed although one of its readers had answered, so it cost something."""


@dataclass(frozen=True)
class DueDoc:
    """A doc that is due for a read of this kind. One that is due for both is there twice."""

    doc_id: str
    name: str
    kind: str
    last_read_at: str | None
    text: str
    old_text: str  # as the last read of any kind left it, or for a full read the last full one; empty if that isn't known or if all text counts as changed
    words_changed: int


# --- Which docs are next ---


def check_doc(outside: Outside, file: dict[str, Any], kept: KeptText | None, now: datetime) -> tuple[KeptText | None, list[DueDoc]]:
    """The text to keep of the doc, if its kind gets full reads, and what the doc is due for."""
    check = outside.nn_gdocs("check_cold_read", "--with_text", file["id"])
    state, text = check["output_state"], check.get("text")
    if state == "exempt":
        return None, []
    if state not in ("current", "changed_a_little", "changed", "never"):
        raise ChangedDocsColdReadError(f"check_cold_read says {state}: {'; '.join(check['reasons'])}")
    snapshot = outside.read_cold_read_snapshot(file["id"])

    def due_for(kind: str, old_text: str) -> DueDoc:
        return DueDoc(file["id"], file["name"], kind, check["read_at"], text, old_text, count_words_changed(old_text, text))

    due = []
    if state in ("changed", "never"):
        due.append(due_for("fast", snapshot["text"] if state == "changed" else ""))
    if not file["name"].endswith(FULL_READ_KINDS):
        return None, due
    if kept is None or count_words_changed(kept.text, text) > MAX_WORDS_CHANGED:
        kept = KeptText(text, now.isoformat())
    if now - datetime.fromisoformat(kept.since) >= A_DAY:
        in_drive = ((file.get("drive_values") or {}).get("last_full_review") or {}).get("fingerprint")
        last_full = find_last_full_read(snapshot)
        old_text = last_full.get("full_read_text")
        full = due_for("full", old_text or "")
        # Through the module, so that a test can replace the version.
        if old_text is not None and last_full.get("full_read_check_version", 1) < run_cold_read.FULL_READ_CHECK_VERSION:
            due.append(replace(full, old_text=""))
        elif (old_text is None or full.words_changed > MAX_WORDS_CHANGED) and (in_drive is None or in_drive != check["fingerprint"]):
            due.append(full)
    return kept, due


def note_due(records: Records, due: Sequence[DueDoc], unchecked: set[str], now: datetime) -> None:
    """Keep since when each doc is due for a fast read. A read in between starts it again, and a doc that is no longer due is forgotten, but not one that couldn't be checked."""
    earlier = records.due_since
    records.due_since = {doc_id: since for doc_id, since in earlier.items() if doc_id in unchecked} | {
        doc.doc_id: earlier[doc.doc_id] if earlier.get(doc.doc_id, [None, ""])[1] == doc.last_read_at else [now.isoformat(), doc.last_read_at]
        for doc in due
        if doc.kind == "fast"
    }


def read_use_counts(outside: Outside) -> dict[str, int]:
    """How often agents read each doc in the last two weeks that were counted, by the doc's title."""

    def is_week(file: Path) -> bool:
        dates = _WEEK_FILE.fullmatch(file.name)
        return dates is not None and date.fromisoformat(dates[2]) - date.fromisoformat(dates[1]) == timedelta(days=7)

    folder = outside.home / USE_COUNTS_FOLDER
    files = sorted(filter(is_week, folder.glob("*.json")))[-2:]
    if not files:
        raise ChangedDocsColdReadError(f"{folder} has no file for a week")
    counts: Counter[str] = Counter()
    for file in files:
        try:
            counts.update({title: doc["uses"] for title, doc in json.loads(file.read_text(encoding="utf-8"))["summary"]["doc"].items()})
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
            raise ChangedDocsColdReadError(f"{file} can't be read: {type(error).__name__}: {error}") from error
    return counts


def choose_docs(
    records: Records, due: Sequence[DueDoc], kind: str, now: datetime, *, left_out: Collection[str], uses: Mapping[str, int], is_paused: bool = False
) -> tuple[list[DueDoc], bool]:
    """The docs whose turn it is for a read of this kind, within what is left of its limit, and whether that leaves out any that could be read.
    left_out: the IDs of docs to pass over. is_paused: as if nothing were left of the limit."""

    def has_waited(doc: DueDoc) -> bool:  # a doc that is due for a full read has already waited until it settled
        return kind == "full" or now - datetime.fromisoformat(str(records.due_since[doc.doc_id][0])) >= A_DAY

    ready = [doc for doc in due if doc.kind == kind and doc.doc_id not in left_out and has_waited(doc)]
    times = [read.at for read in records.reads if read.kind == kind] + (records.failed_full_reads if kind == "full" else [])
    places = 0 if is_paused else max(0, MAX_READS[kind] - sum(now - datetime.fromisoformat(time) < A_DAY for time in times))
    return sorted(ready, key=lambda doc: (-uses.get(doc.name, 0), -doc.words_changed, doc.name))[:places], len(ready) > places


# --- Reading one ---


def _normalize(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip()


def split_comment(text: str) -> list[str]:
    """run_cold_read joins the findings on overlapping quotes to one comment, in which each starts with a COMMENT_START."""
    return re.split(rf"\n\n(?={COMMENT_START.pattern})", text)


def count_findings(changes: Sequence[dict[str, Any]]) -> int:
    return sum(len(split_comment(change["text"])) for change in changes)


def choose_findings(changes: Sequence[dict[str, Any]], unplaced: Sequence[dict[str, Any]], header: str, doc: DueDoc) -> list[dict[str, Any]]:
    """The findings to send: comments for a doc_change_list, then those whose quote has no single place in the doc, with why."""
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

    def is_wanted(quote: str, finding: str, from_writing_guide: bool) -> bool:
        place = _normalize(quote)
        on_whole_page = from_writing_guide or finding.startswith("Bad name")  # old names must reach pinfo_manager's list too
        if not on_whole_page and place and place not in whole_text and place in _normalize(header):  # changes of the header don't make a doc due
            return False
        if _MISSES_LINK.search(finding) and "__" in quote + finding:
            return False
        return on_whole_page or is_on_changed_text(quote)

    def is_wanted_comment(quote: str, comment: str) -> bool:
        start = COMMENT_START.match(comment)[0]
        return is_wanted(quote, comment.removeprefix(start), WRITING_GUIDE_READER in start)

    chosen = []
    for change in changes:
        kept = [comment for comment in split_comment(change["text"]) if is_wanted_comment(change["find"], comment)]
        if kept:
            chosen.append({**change, "text": "\n\n".join(kept)})
    for finding in unplaced:
        if is_wanted(finding["anchor"] if isinstance(finding["anchor"], str) else "", finding["problem"], finding["from_writing_guide"]):
            chosen.append({"op": "comment", "doc": doc.doc_id, "find": finding["anchor"], "text": finding["problem"], "not_placed_because": finding["reason"]})
    return chosen


def read_doc(outside: Outside, doc: DueDoc) -> tuple[DocRead, list[str]]:
    """The read, and the warnings of run_cold_read."""
    # First, because a failure after the read would lose its findings.
    owner = find_doc_owner(outside.nn_gdocs("read", doc.doc_id, "--pending_suggestions", "mark"))
    with tempfile.TemporaryDirectory() as folder:
        changes_file = Path(folder) / "changes.json"
        command = [sys.executable, "-m", "nn.pinfo.prose_review.cold_read.run_cold_read", "--doc", doc.doc_id, "--account", ACCOUNT]
        command += ["--doc_change_list_file", str(changes_file), *(["--full"] if doc.kind == "full" else [])]
        done = outside.run_reader_command(command, READ_TIMEOUT_S)
        if done.returncode not in (0, 1):
            readers = json.loads(done.stdout or "{}").get("readers", [])
            failed = {reader["reader"] for reader in readers if reader["output_state"] != "answered"}
            message = describe_failed_command("run_cold_read", done)
            if {FAST_READER, SECOND_FAST_READER} <= failed:
                raise BothDefectHuntsFailedError(message)
            if any(reader["output_state"] in ("answered", "unparsed_answer") for reader in readers):
                raise PartlyAnsweredReadError(message)
            raise ChangedDocsColdReadError(message)
        output = json.loads(done.stdout)
        changes = json.loads(changes_file.read_text(encoding="utf-8"))
    findings = choose_findings(changes, output["unplaced"], output["header"] or "", doc)
    now = outside.now()
    read = DocRead(
        doc_id=doc.doc_id,
        name=doc.name,
        owner=owner,
        at=now.isoformat(),
        snapshot_read_at=outside.read_cold_read_snapshot(doc.doc_id)["read_at"],
        found=count_findings(changes) + len(output["unplaced"]),
        sent=count_findings(findings),
        cost_usd=round(sum(reader.get("cost_usd") or 0 for reader in output["readers"]), 4),
        findings_file=save_findings(outside, findings, f"{now:%Y-%m-%dT%H%M}__{doc.name}__{doc.doc_id}.json"),
        readers=list(dict.fromkeys(reader["reader"] for reader in output["readers"] if reader["output_state"] == "answered")),
        kind=doc.kind,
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


def write_round_results(outside: Outside) -> None:
    """Write down what the reads and the owners' numbers now say of each round. Under the lock, so that a run and record_findings_taken don't write an older result."""

    def write(records: Records) -> None:
        found = {read.round_id for read in records.reads if read.real_faults}
        undecided = {read.round_id for read in records.reads if read.is_open}
        JobPace(outside.home / STATE_FOLDER).write_results(found=found, undecided=undecided, now=outside.now())

    outside.change_records(write)


def run_reads(outside: Outside, dry_run: bool, if_due: bool) -> dict[str, Any]:
    output: dict[str, Any] = {"output_state": "error", "changed": False, "reasons": [], "warnings": [], "docs_read": [], "sent": [], "cost_usd": 0.0}
    kept_before, now = outside.read_kept_texts(), outside.now()
    pace = JobPace(outside.home / STATE_FOLDER)
    running_round = start_round(now, was_early=not pace.is_wait_over(now))
    must_wait = if_due and running_round.was_early
    problems: list[tuple[str, str]] = []  # what failed, such as a doc's ID, and the text about it

    def report_problems() -> None:
        reported = pace.choose_failures_to_report({failure for failure, _ in problems}, now, once_a_day=if_due, save=not dry_run)
        for failure, text in problems:
            output["reasons" if failure in reported else "warnings"].append(text)

    # An owner can record while this runs. What the doc is due for, which is found out below, doesn't hold any more then, so the doc waits for the next run.
    open_docs = {read.doc_id for read in outside.read_records().reads if read.is_open}
    due: list[DueDoc] = []
    kept_texts, unchecked = {}, set()
    with ThreadPoolExecutor(READS_AT_ONCE) as pool:
        files = list_docs(outside)
        for file, future in [(file, pool.submit(check_doc, outside, file, kept_before.get(file["id"]), now)) for file in files]:
            try:
                kept, due_for = future.result()
            except Exception as error:  # noqa: BLE001 - one doc that can't be checked doesn't stop the others
                problems.append((file["id"], f"{file['name']} couldn't be checked: {error}. The next run tries it again."))
                unchecked.add(file["id"])
                kept, due_for = kept_before.get(file["id"]), []
            due += due_for
            if kept:
                kept_texts[file["id"]] = kept
    uses: Mapping[str, int] = {}
    try:
        uses = read_use_counts(outside)
    except ChangedDocsColdReadError as error:
        output["warnings"].append(f"how often agents read each doc isn't known: {error}. So full reads go first to the docs with the most changed words.")

    def choose(records: Records, kind: str, already_read: Collection[str] = ()) -> tuple[list[DueDoc], bool]:
        if must_wait:
            return [], False
        failed_at = records.both_defect_hunts_failed_at
        is_paused = kind == "full" and if_due and failed_at is not None and now - datetime.fromisoformat(failed_at) < A_DAY
        return choose_docs(records, due, kind, now, left_out={*open_docs, *already_read}, uses=uses if kind == "full" else {}, is_paused=is_paused)

    def plan_reads(records: Records) -> list[DueDoc]:
        """The docs to read now, if no read fails."""
        full_docs, _ = choose(records, "full")
        planned = [*full_docs, *choose(records, "fast", [doc.doc_id for doc in full_docs])[0]]
        output["reads_left_out_because"] = "wait" if must_wait else None if planned else "nothing_to_read"
        return planned

    if dry_run:
        records = outside.read_records()
        before = copy.deepcopy(records)
        note_due(records, due, unchecked, now)
        chosen = plan_reads(records)
        report_problems()
        docs = [{"doc": doc.name, "read": doc.kind, "words_changed": doc.words_changed} for doc in chosen]
        waiting = [read.name for read in records.reads if read.is_open and not read.notice_sent]
        to_record = [read.name for read in list_reads_for_drive(records)]
        return {
            "output_state": "error" if output["reasons"] else "findings_to_send" if waiting else "planned",
            "dry_run": True,
            "changed": bool(docs or waiting or to_record or records != before or kept_texts != kept_before),
            "reasons": output["reasons"],
            "warnings": output["warnings"],
            "due": len({doc.doc_id for doc in due}),
            "to_read": docs,
            "to_send": waiting,
            "to_record_in_drive": to_record,
            "reads_left_out_because": output["reads_left_out_because"],
            "next_round_at": pace.show_next_round_time(),
        }
    output["changed"] = outside.change_records(lambda records: note_due(records, due, unchecked, now))
    if kept_texts != kept_before:
        outside.save_kept_texts(kept_texts)
        output["changed"] = True

    plan_reads(outside.read_records())
    has_failed_read = False

    def note_read(doc: DueDoc, read: DocRead, warnings: list[str]) -> None:
        running_round.has_read = True
        read.round_id = running_round.id

        def add(records: Records) -> None:
            records.reads.append(read)
            records.due_since.pop(doc.doc_id, None)

        output["changed"] |= outside.change_records(add)
        output["warnings"] += [f"{doc.name} was read, but {warning}" for warning in warnings]
        output["docs_read"].append({"doc": read.name, "read": read.kind, "found": read.found, "to_send": read.sent})
        output["cost_usd"] = round(output["cost_usd"] + read.cost_usd, 4)

    def note_failure(doc: DueDoc, error: Exception) -> None:
        nonlocal has_failed_read
        has_failed_read = True
        running_round.has_read |= isinstance(error, PartlyAnsweredReadError)  # else each start would pay for it again
        text = f"{doc.name} got no {doc.kind} read: {type(error).__name__}: {error}. A later run tries it again if it is still due."
        problems.append((doc.doc_id, text))

    def note_failed_full_read(records: Records, both_defect_hunts_failed: bool) -> None:
        records.failed_full_reads = [time for time in records.failed_full_reads if now - datetime.fromisoformat(time) < A_DAY]
        records.failed_full_reads.append(outside.now().isoformat())
        if both_defect_hunts_failed:
            records.both_defect_hunts_failed_at = records.failed_full_reads[-1]

    fully_read = set()
    full_docs, has_more_full = choose(outside.read_records(), "full")
    for doc in full_docs:
        try:
            result = read_doc(outside, doc)
        except Exception as error:  # noqa: BLE001 - one failed read doesn't stop the others
            note_failure(doc, error)
            both_failed = isinstance(error, BothDefectHuntsFailedError)
            output["changed"] |= outside.change_records(lambda records, both_failed=both_failed: note_failed_full_read(records, both_failed))
            if both_failed:
                break
        else:
            note_read(doc, *result)
            fully_read.add(doc.doc_id)
    fast_docs, has_more_fast = choose(outside.read_records(), "fast", fully_read)
    with ThreadPoolExecutor(READS_AT_ONCE) as pool:
        docs_by_future = {pool.submit(read_doc, outside, doc): doc for doc in fast_docs}
        for future in as_completed(docs_by_future):
            try:
                result = future.result()
            except Exception as error:  # noqa: BLE001 - one failed read doesn't lose the others
                note_failure(docs_by_future[future], error)
            else:
                note_read(docs_by_future[future], *result)
    running_round.left_rest = has_more_full or has_more_fast or has_failed_read
    try:
        problems += [(f"notice to {owner}", problem) for owner, problem in send_notices(outside, output).items()]
        for read in list_reads_for_drive(outside.read_records()):
            try:
                record_in_drive(outside, read)
                output["changed"] = True
            except NnGdocsError as error:
                text = f"the full read of {read.name} couldn't be recorded in Drive: {error}. The next run tries it again."
                problems.append((f"record in Drive of {read.doc_id}", text))
    except Exception as error:  # noqa: BLE001 - so that the round counts, and the output still tells what was read and what it cost
        output["reasons"].append(f"{type(error).__name__}: {error}")
    try:
        report_problems()
        if running_round.has_read:
            pace.end_round(running_round, outside.now())
        write_round_results(outside)
    except (OSError, ValueError) as error:
        output["reasons"].append(f"when the next round may start couldn't be saved: {error}")
    output["next_round_at"] = JobPace(outside.home / STATE_FOLDER).show_next_round_time()
    output["output_state"] = "error" if output["reasons"] else "findings_sent" if output["sent"] else "nothing_sent"
    return output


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


def record_findings_taken(outside: Outside, doc_id: str, taken: int, real_faults: int) -> dict[str, Any]:
    read = next((read for read in reversed(outside.read_records().reads) if read.doc_id == doc_id and read.sent), None)
    if read is None:
        return {
            "output_state": "refused",
            "changed": False,
            "reasons": [f"this job sent no findings on a doc with the ID {doc_id}. Copy the command from the notice."],
        }
    if not 0 <= real_faults <= taken:
        reason = "--real_faults counts some of the findings in --taken, so it can't be larger, and neither can be negative. Nothing was saved."
        return {"output_state": "refused", "changed": False, "reasons": [reason]}
    # Without fixes, the text that was read still counts. A later call only corrects the numbers: the doc may have changed again since the fixes.
    if read.taken is None and taken:
        move_texts_on(outside, read)
    changed = outside.change_read(read, taken=taken, real_faults=real_faults)
    try:
        write_round_results(outside)
    except (OSError, ValueError) as error:
        raise ChangedDocsColdReadError(
            f"the numbers are saved, but not yet what they say about the pace of the job: {error}. Run the same command once more."
        ) from error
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


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Cold-read the docs that changed and that nobody had read, make the full cold read of those that have settled, and tell their owners.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run",
        help="read the docs that are next, and send the findings",
        description=f"Exit 0 if no findings were sent, 1 if some were, 2 if anything failed. If another reader stood in for one that failed, that is only a warning. Makes at most {MAX_FAST_READS} fast reads in 20 hours, of docs that have been due for as long, "
        f"and at most {MAX_FULL_READS} full reads, of docs that have settled: their text has hardly changed for 20 hours. "
        "With --dry_run: exit 0 if no findings of an earlier run wait to be sent, 1 if some do, 2 if anything failed.",
    )
    run.add_argument(
        "--if_due",
        action="store_true",
        help="for the timer: read only if the wait since the last round is over, which grows while no owner finds a real fault. "
        "The rest is done all the same. If another run is going, do nothing and exit 0",
    )
    run.add_argument("--dry_run", action="store_true", help="list the docs that a run would read now; read, save and send nothing")
    changed_paragraphs_parser = commands.add_parser(
        "run_changed_paragraphs_cold_reads",
        help="read what changed a little in docs that have been quiet for an hour, and send the findings",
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
        help="record how many findings on a doc you took",
        description="Exit 0 if it is recorded, 1 if it is refused, because the job sent no findings on the doc or the numbers don't fit, 2 on an error. "
        "Run it after your fixes: the first time, the doc's text at that moment becomes the text that later changes are counted from. After a full read it also records that read in Drive.",
    )
    record.add_argument("doc_id", metavar="DOC_ID", help="the doc's ID, from the notice")
    record.add_argument("--taken", type=int, required=True, metavar="N", help="how many of the findings you took, 0 or more")
    record.add_argument(
        "--real_faults",
        type=int,
        required=True,
        metavar="N",
        help="how many of those were real faults: the text was wrong, contradicted itself or would have made a reader do the wrong thing",
    )
    report = commands.add_parser(
        "findings_taken_report",
        help="count what the owners took",
        description="Exit 0 with the counts of the docs read in the last days, or 2 on an error. findings_of_recorded_reads, taken and real_faults count only docs whose owner has recorded them. by_readers gives the same counts for each team of readers, and by_read for reads of the changed paragraphs, fast and full reads. not_recorded_yet lists the others, however old.",
    )
    report.add_argument("--days", type=int, default=14, metavar="N", help="how many days back (default 14)")
    return parser


def run_alone(outside: Outside, if_due: bool) -> dict[str, Any]:
    """run, while no other run and no run_changed_paragraphs_cold_reads is going."""
    folder = outside.home / STATE_FOLDER
    with hold_lock(folder / "lock") as is_only_run:
        if not is_only_run and if_due:  # the timer starts it again soon
            return build_other_run_output()
        if not is_only_run:
            raise ChangedDocsColdReadError("another run is still going, and makes the reads that are next. This one did nothing, and needn't be repeated.")
        with hold_lock(folder / CHANGED_PARAGRAPHS_LOCK, CHANGED_PARAGRAPHS_WAIT_S) as is_held:
            if not is_held:
                raise ChangedDocsColdReadError(
                    f"run_changed_paragraphs_cold_reads was still going after {CHANGED_PARAGRAPHS_WAIT_S // 60} minutes, so this run did nothing. Run this again in an hour. "
                    "If it fails the same way, tell prose_review_system_manager."
                )
            return run_reads(outside, dry_run=False, if_due=if_due)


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
) -> int:
    args = build_parser().parse_args(argv)
    outside = Outside(home or Path.home(), now, runner, send)
    try:
        if args.command == "findings_taken_report":
            output = report_taken(outside, args.days)
        elif args.command == "record_findings_taken":
            output = record_findings_taken(outside, args.doc_id, args.taken, args.real_faults)
        elif args.command == "run_changed_paragraphs_cold_reads":
            output = run_changed_paragraphs_cold_reads_alone(outside, args.count_only)
        elif args.dry_run:
            output = run_reads(outside, dry_run=True, if_due=args.if_due)
        else:
            output = run_alone(outside, args.if_due)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
