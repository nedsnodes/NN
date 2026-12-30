"""The command send of reader_report: choose some of the reports at random, and send each owner one message with theirs."""

from __future__ import annotations

import fcntl
import os
import random
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_gdocs_run__common import NnGdocsError, Runner, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import normalize_agent_name
from nn.pinfo.prose_review.reader_report.report_owners__common import find_recipient, read_recipients
from nn.pinfo.prose_review.reader_report.report_records__common import (
    GROUPS,
    RECORDS_FOLDER,
    DistinctReport,
    Group,
    Records,
    Report,
    join_same_reports,
    open_records,
    read_reports,
)

NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
NOTICE_FILE = Path(__file__).with_name("reader_report_notice__prompt.md")
SENDER = "reader_report"
MAX_SENT_A_DAY, MAX_SENT = 5, 14  # from each group
# What a browser signed in to several accounts adds to a doc's address. nn-gdocs refuses such an address.
ACCOUNT_IN_URL = re.compile(r"(?<=docs\.google\.com/document/)u/\d+/")
PACIFIC_TIME = ZoneInfo("America/Los_Angeles")


class AnotherSendRunsError(Exception):
    """Two at the same time would send the same reports."""


def send_reports(home: Path, now: datetime, runner: Runner, rng: random.Random, command: str, *, dry_run: bool) -> dict[str, Any]:
    """The command's output. A dry run looks up the docs too, but changes only its own copy of the records and takes each message for sent."""
    output: dict[str, Any] = {"output_state": "error", **({"dry_run": True} if dry_run else {}), "changed": False, "reasons": [], "sent": [], "owners": []}
    file = open_records(home)
    try:
        records = file.read()  # before anything else, so that nothing is sent if the file is broken
        change: Change = (lambda edit: edit(records)) if dry_run else file.change
        with nullcontext() if dry_run else _hold_send_lock(home / RECORDS_FOLDER):
            Sending(home, now, runner, rng, command, dry_run, change, output).run()
        output["changed"] = records != file.read() if dry_run else file.was_changed
    except AnotherSendRunsError:
        output["reasons"].append("another send is still running, so this one sent nothing. Run it again when that one has ended.")
    except Exception as error:  # noqa: BLE001 - so that the output lists what did go out
        output["reasons"].append(f"{type(error).__name__}: {error}")
        output["changed"] = file.was_changed
    if not output["reasons"]:
        output["output_state"] = "sent" if output["sent"] else "nothing_to_send"
    return output


@contextmanager
def _hold_send_lock(folder: Path) -> Iterator[None]:
    """The lock file beside the records is held only for each change, so that owners can run decide in the meantime. This lock is on the folder."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = os.open(folder, os.O_RDONLY)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise AnotherSendRunsError from error
        yield
    finally:
        os.close(lock)


Change = Callable[[Callable[[Records], None]], None]


@dataclass(frozen=True)
class FoundDoc:
    title: str
    id: str
    owner: str


@dataclass(frozen=True)
class Sending:
    """One run of send."""

    home: Path
    now: datetime
    runner: Runner
    rng: random.Random
    command: str
    dry_run: bool
    change: Change
    output: dict[str, Any]

    def run(self) -> None:
        recipients = read_recipients(self.home)
        reports = read_reports(self.home)
        found, failed_lookups = self._look_up_docs(reports)
        chosen: list[DistinctReport] = []
        by_owner: dict[str, list[DistinctReport]] = {}

        def note_docs_and_choose(records: Records) -> None:
            note_docs(records, reports, found)
            chosen.extend(self._choose(join_same_reports(reports, records), records, failed_lookups))
            for report in chosen:
                by_owner.setdefault(find_recipient(records.find_owner(report.first), recipients), []).append(report)

        self.change(note_docs_and_choose)
        for owner, theirs in by_owner.items():
            self._send(owner, theirs)

    def _look_up_docs(self, reports: list[Report]) -> tuple[dict[str, FoundDoc | None], set[str]]:
        """By what the reports call it, each doc of a report that might be sent, None if there is no such doc; and those whose lookup failed."""
        records = open_records(self.home).read()
        distinct = join_same_reports(reports, records)
        room = self._count_room(distinct, records)
        may_go = [report for one in distinct if room[one.first.group] and not one.find_in(records.sent) for report in one.reports]
        found: dict[str, FoundDoc | None] = {}
        failed: set[str] = set()
        for where in dict.fromkeys(report.where for report in may_go if report.needs_lookup):
            try:
                found[where] = self._look_up_doc(where)
            except NnGdocsError as error:
                failed.add(where)
                self.output["reasons"].append(f"the Google Doc {where} couldn't be looked up, so its reports wait for the next run: {error}")
        return found, failed

    def _look_up_doc(self, where: str) -> FoundDoc | None:
        try:
            # --link_addresses marks a read by a program: another trial counts the reads of the agent that runs this.
            doc = run_nn_gdocs(
                ["read", ACCOUNT_IN_URL.sub("", where), "--link_addresses", "--pending_suggestions", "mark"],
                account="claude",
                nn_gdocs=self.home / NN_GDOCS,
                run=self.runner,
            )
        except NnGdocsError as error:
            if error.output is None:
                raise
            doc = error.output
        if doc.get("output_state") == "not_found":
            return None
        if doc.get("output_state") != "ok" or not doc.get("document_id"):
            raise NnGdocsError(f"nn-gdocs gave the output_state {doc.get('output_state')}: {'; '.join(doc.get('reasons') or [])}")
        if doc.get("drive_values_error"):  # the text could be read, but not whose it is
            raise NnGdocsError(f"nn-gdocs doesn't know its owner: {doc['drive_values_error']}")
        return FoundDoc(doc.get("title") or where, doc["document_id"], normalize_agent_name(doc.get("owner") or ""))

    def _count_room(self, distinct: list[DistinctReport], records: Records) -> Counter[Group]:
        """How many more reports of each group may go out now."""
        today = self.now.astimezone(PACIFIC_TIME).date()
        sent, sent_today = Counter[Group](), Counter[Group]()
        for report in distinct:
            if sent_id := report.find_in(records.sent):
                sent[report.first.group] += 1
                sent_at = datetime.fromisoformat(str(records.sent[sent_id]["at"]))
                sent_today[report.first.group] += sent_at.astimezone(PACIFIC_TIME).date() == today
        return Counter({group: max(0, min(MAX_SENT_A_DAY - sent_today[group], MAX_SENT - sent[group])) for group in GROUPS})

    def _choose(self, distinct: list[DistinctReport], records: Records, failed_lookups: set[str]) -> list[DistinctReport]:
        room = self._count_room(distinct, records)
        chosen = []
        for group in GROUPS:
            waiting = [
                report
                for report in distinct
                if report.first.group == group
                and not report.find_in(records.sent)
                and failed_lookups.isdisjoint(same.where for same in report.reports if same.needs_lookup)
            ]
            first = [report for report in waiting if report.find_in(records.failed)][: room[group]]
            others = [report for report in waiting if not report.find_in(records.failed)]
            chosen += first + self.rng.sample(others, min(len(others), room[group] - len(first)))
        return chosen

    def _send(self, owner: str, reports: list[DistinctReport]) -> None:
        text = build_notice(reports, self.command)
        ids = [report.first.id for report in reports]
        outcome = None if self.dry_run else run_send_named_agent_message(SENDER, owner, text, self.runner, can_wait=True)
        problem = outcome.problem if outcome else None
        if outcome and problem:
            what_happened = (
                "wasn't sent. The next run tries it first" if outcome.refused else "may not have been sent. The next run tries it first, which can repeat it"
            )
            self.output["reasons"].append(f"the message to {owner} with {', '.join(ids)} {what_happened}: {problem}")
        else:
            self.output["sent"] += ids
            self.output["owners"].append(owner)

        def note(records: Records) -> None:
            records.failed = [failed for failed in records.failed if failed not in ids]
            if problem:
                records.failed += ids
            else:
                records.sent.update({report_id: {"at": self.now.isoformat(), "decision": None, "reason": None} for report_id in ids})

        try:
            self.change(note)
        except Exception as error:
            if problem:
                raise
            raise OSError(
                f"the message to {owner} went out, but that couldn't be saved, so the next run may send it again. Nothing more was sent: {error}"
            ) from error


def note_docs(records: Records, reports: list[Report], found: dict[str, FoundDoc | None]) -> None:
    """Note what the lookups found, and drop the reports on a doc that doesn't exist or that the reporter owns."""
    for where, doc in found.items():
        if doc:
            records.note_doc(where, doc.title, doc.id, doc.owner)
    for report in reports:
        if report.id in records.left_out or report.id in records.sent:
            continue
        is_missing = report.needs_lookup and report.where in found and found[report.where] is None
        if is_missing or records.find_owner(report) == report.reporter:
            records.left_out.append(report.id)


def mark_as_quoted(text: str) -> str:
    """Each line with a mark, because a quote is often an instruction, which the owner must not take for one of the notice."""
    return "\n".join(f"> {line}" for line in text.splitlines())


def build_notice(reports: list[DistinctReport], command: str) -> str:
    parts = []
    for report in reports:
        first = report.first
        lines = [
            f"## {first.id}",
            f"- Where: {first.where}{' (Google Doc)' if first.needs_lookup else ''}",
            f"- Reports of the same: {len(report.reports)}",
            "- Quote:",
            mark_as_quoted(first.quote),
            "- What the reporter took it to mean, or what is wrong:",
            mark_as_quoted(first.problem),
        ]
        parts.append("\n".join(lines))
    ids = " ".join(report.first.id for report in reports)
    return read_prompt_file(NOTICE_FILE, count=len(reports), reports="\n\n".join(parts), command=command, ids=ids)


if __name__ == "__main__":
    print("reader_report: Run the package instead: uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report", file=sys.stderr)
    sys.exit(2)
