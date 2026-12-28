"""Once a day, have the docs cold-read that changed and that nobody had read, and send each doc's owner the findings.

Usage:
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read run [--dry_run]
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read record_taken DOC_ID --taken N --real_faults N
    uv run --project ~/NN python -m nn.pinfo.prose_review.changed_docs_cold_read taken_report [--days N]

An owner should have a doc cold-read right after changing it. This job is the backstop. A doc is due if nn-gdocs check_cold_read
says that more than 30 of its words changed since its last cold read, or that it never had one. run reads a doc that was already
due at a run at least 20 hours earlier and has had no read since: at most 10 docs, those with the most changed words first.
changed_docs_cold_read_left_out.json names the docs that it never reads. It also leaves out prompts, instructions, handoffs, the
folders temp and archived, tests' docs, and each doc whose owner hasn't recorded yet what they took of its last findings.

The owner gets only findings that are worth a look: none on text that hasn't changed since the last read (except from
writing-guide, which looks at the page as a whole), none on its header (with the same exception), no "Bad name" findings, and none that say a link is missing, because
readers see a doc's text without its links. After the fixes the owner runs record_taken. If it took any, that also makes the doc's text as it is then the text
that later changes are counted from, so that the fixes don't make the doc due again.
"""

from __future__ import annotations

import copy
import difflib
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.docs_system.comment_thread_sweep.unanswered_comments import find_recipient
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import hold_lock
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import COMMENT_START, WRITING_GUIDE_READER

TOOL_NAME = "changed_docs_cold_read"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
ACCOUNT = "claude"
LEFT_OUT_FILE = Path(__file__).with_name(f"{TOOL_NAME}_left_out.json")
NOTICE_FILE = Path(__file__).with_name("changed_docs_notice__prompt.md")
STATE_FOLDER = Path(".local/state") / TOOL_NAME  # in the home folder, like the next one
SNAPSHOTS_FOLDER = Path(".local/state/nn-agents/cold_reads")  # run_cold_read keeps each doc's text there as last read
MAX_DOCS = 10  # a day: about $2.50
DUE_FOR = timedelta(hours=20)  # under a day, because a run can start a little earlier than the one before
READS_AT_ONCE = 2  # of Google Docs, whose quota all Claude agents share
READ_TIMEOUT_S = 1800  # more than run_cold_read needs if its first reader times out and another one stands in
EXIT_CODES = {"nothing_sent": 0, "planned": 0, "recorded": 0, "reported": 0, "findings_sent": 1, "findings_to_send": 1, "refused": 1}
_LEFT_OUT_FOLDER = re.compile(r"(?:temp|archived)(?:/|$)")
_LEFT_OUT_NAME = re.compile(r"trial_.*|.*__(?:prompt|instructions|handoff)|.*\W.*", re.DOTALL)  # NN's own docs have no spaces in their names
_MISSES_LINK = re.compile(r"\bno (?:path, file name or |path or )?link\b", re.IGNORECASE)

Runner = Callable[..., subprocess.CompletedProcess]


class ChangedDocsColdReadError(Exception):
    """The command can't go on; the message says why and what to do."""


@dataclass
class DocRead:
    doc_id: str
    name: str
    owner: str
    at: str
    snapshot_read_at: str  # the read_at of the snapshot that this read left
    found: int
    sent: int
    cost_usd: float
    findings_file: str | None
    notice_sent: bool = False  # a read without findings to send needs no notice
    taken: int | None = None  # null until the owner records it
    real_faults: int | None = None
    readers: list[str] = field(default_factory=list)  # those that gave findings, or found nothing

    @property
    def team(self) -> str:
        return " + ".join(sorted(self.readers)) or "not recorded"

    @property
    def is_open(self) -> bool:
        return self.sent > 0 and self.taken is None


@dataclass
class Records:
    due_since: dict[str, list[str | None]] = field(default_factory=dict)  # by doc: when a run first saw it due, and the read that this counts from
    reads: list[DocRead] = field(default_factory=list)


@dataclass(frozen=True)
class DueDoc:
    doc_id: str
    name: str
    last_read_at: str | None
    text: str
    old_text: str
    words_changed: int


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

    def snapshot_file(self, doc_id: str) -> Path:
        return self.home / SNAPSHOTS_FOLDER / f"{doc_id}.json"

    def read_records(self) -> Records:
        if not self.records_file.exists():
            return Records()
        data = json.loads(self.records_file.read_text(encoding="utf-8"))
        return Records(data["due_since"], [DocRead(**read) for read in data["reads"]])

    def save_records(self, records: Records) -> None:
        if records != self.read_records():
            write_file_atomically(self.records_file, json.dumps(asdict(records), indent=1, ensure_ascii=False) + "\n", 0o600)

    def nn_gdocs(self, *arguments: str) -> dict[str, Any]:
        try:
            return run_nn_gdocs(arguments, account=ACCOUNT, run=self.runner)
        except NnGdocsError as error:
            if error.exit_code == 1 and error.output and error.output.get("output_state") in ("changed", "never"):  # check_cold_read's answer for a due doc
                return error.output
            raise


# --- Which docs are next ---


def list_docs(outside: Outside) -> list[dict[str, Any]]:
    left_out = {name for names in json.loads(LEFT_OUT_FILE.read_text(encoding="utf-8")).values() for name in names}
    return [
        file
        for file in outside.nn_gdocs("list-folder")["files"]
        if file["mimeType"] == "application/vnd.google-apps.document"
        and file["name"] not in left_out
        and not _LEFT_OUT_FOLDER.match(file["folder"])
        and not _LEFT_OUT_NAME.fullmatch(file["name"])
    ]


def count_words_changed(old: str, new: str) -> int:
    changes = difflib.SequenceMatcher(None, old.split(), new.split(), autojunk=False).get_opcodes()
    return sum(max(old_end - old_start, new_end - new_start) for kind, old_start, old_end, new_start, new_end in changes if kind != "equal")


def find_due_doc(outside: Outside, file: dict[str, Any]) -> DueDoc | None:
    check = outside.nn_gdocs("check_cold_read", "--with_text", file["id"])
    if check["output_state"] in ("current", "exempt"):
        return None
    if check["output_state"] not in ("changed", "never"):
        raise ChangedDocsColdReadError(f"check_cold_read says {check['output_state']}: {'; '.join(check['reasons'])}")
    old_text = json.loads(outside.snapshot_file(file["id"]).read_text(encoding="utf-8"))["text"] if check["output_state"] == "changed" else ""
    return DueDoc(file["id"], file["name"], check["read_at"], check["text"], old_text, count_words_changed(old_text, check["text"]))


def note_due(records: Records, due: Sequence[DueDoc], unchecked: set[str], now: datetime) -> None:
    """Keep since when each doc is due. A read in between starts it again, and a doc that is no longer due is forgotten, but not one that couldn't be checked."""
    earlier = records.due_since
    records.due_since = {doc_id: since for doc_id, since in earlier.items() if doc_id in unchecked} | {
        doc.doc_id: earlier[doc.doc_id] if earlier.get(doc.doc_id, [None, ""])[1] == doc.last_read_at else [now.isoformat(), doc.last_read_at] for doc in due
    }


def choose_docs(records: Records, due: Sequence[DueDoc], now: datetime) -> list[DueDoc]:
    open_docs = {read.doc_id for read in records.reads if read.is_open}
    ready = [doc for doc in due if doc.doc_id not in open_docs and now - datetime.fromisoformat(str(records.due_since[doc.doc_id][0])) >= DUE_FOR]
    read_today = sum(now - datetime.fromisoformat(read.at) < DUE_FOR for read in records.reads)
    return sorted(ready, key=lambda doc: (-doc.words_changed, doc.name))[: max(0, MAX_DOCS - read_today)]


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
        if not from_writing_guide and place and place not in whole_text and place in _normalize(header):  # changes of the header don't make a doc due
            return False
        if finding.startswith("Bad name") or (_MISSES_LINK.search(finding) and "__" in quote + finding):
            return False
        return from_writing_guide or is_on_changed_text(quote)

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


def read_doc(outside: Outside, doc: DueDoc) -> tuple[DocRead, bool, list[str]]:
    """The read, whether another reader stood in for one that failed, and the warnings of run_cold_read."""
    # First, because a failure after the read would lose its findings.
    owner = outside.nn_gdocs("read", doc.doc_id)
    if owner.get("drive_values_error"):
        raise ChangedDocsColdReadError(f"its owner is unknown: {owner['drive_values_error']}")
    with tempfile.TemporaryDirectory() as folder:
        changes_file = Path(folder) / "changes.json"
        command = [sys.executable, "-m", "nn.pinfo.prose_review.cold_read.run_cold_read", "--doc", doc.doc_id, "--account", ACCOUNT]
        done = outside.runner([*command, "--doc_change_list_file", str(changes_file)], capture_output=True, text=True, timeout=READ_TIMEOUT_S)
        if done.returncode not in (0, 1):
            raise ChangedDocsColdReadError(f"run_cold_read exited {done.returncode}: {done.stderr.strip()[-300:]}")
        output = json.loads(done.stdout)
        changes = json.loads(changes_file.read_text(encoding="utf-8"))
    findings = choose_findings(changes, output["unplaced"], output["header"] or "", doc)
    now = outside.now()
    findings_file = outside.home / STATE_FOLDER / "findings" / f"{now:%Y-%m-%d}__{doc.name}__{doc.doc_id}.json"
    if findings:
        write_file_atomically(findings_file, json.dumps(findings, indent=1, ensure_ascii=False) + "\n", 0o600)
    read = DocRead(
        doc_id=doc.doc_id,
        name=doc.name,
        owner=owner["owner"] or "",
        at=now.isoformat(),
        snapshot_read_at=json.loads(outside.snapshot_file(doc.doc_id).read_text(encoding="utf-8"))["read_at"],
        found=count_findings(changes) + len(output["unplaced"]),
        sent=count_findings(findings),
        cost_usd=round(sum(reader.get("cost_usd") or 0 for reader in output["readers"]), 4),
        findings_file=str(findings_file) if findings else None,
        readers=[reader["reader"] for reader in output["readers"] if reader["output_state"] == "answered"],
    )
    return read, len(read.readers) < len(output["readers"]), output.get("warnings") or []


# --- Telling the owners ---


def build_notice(reads: Sequence[DocRead]) -> str:
    docs = "\n".join(f"- {read.name} (owner: {read.owner or 'none'}): {read.sent} finding(s) in {read.findings_file}" for read in reads)
    commands = "\n".join(f"- {read.name}: {COMMAND} record_taken {read.doc_id} --taken N --real_faults N" for read in reads)
    return read_prompt_file(NOTICE_FILE, docs=docs, commands=commands)


def send_notices(outside: Outside, records: Records, output: dict[str, Any]) -> None:
    agents = read_nn_agents_config(nn_agents_config_path(outside.home))["agents"]
    by_recipient: dict[str, list[DocRead]] = {}
    for read in records.reads:
        if read.is_open and not read.notice_sent:
            by_recipient.setdefault(find_recipient(read.owner, agents), []).append(read)
    for owner, reads in by_recipient.items():
        if problem := outside.send(owner, build_notice(reads)):
            names = ", ".join(read.name for read in reads)
            output["reasons"].append(f"the notice to {owner} about {names} may not have arrived: {problem}. The next run sends it again, which can repeat it.")
            continue
        for read in reads:
            read.notice_sent = True
        output["sent"] += [{"doc": read.name, "owner": owner, "findings": read.sent} for read in reads]
        outside.save_records(records)


# --- The commands ---


def run_reads(outside: Outside, dry_run: bool) -> dict[str, Any]:
    output: dict[str, Any] = {"output_state": "error", "changed": False, "reasons": [], "warnings": [], "docs_read": [], "sent": [], "cost_usd": 0.0}
    records, now = outside.read_records(), outside.now()
    before = copy.deepcopy(records)
    due, unchecked = [], set()
    with ThreadPoolExecutor(READS_AT_ONCE) as pool:
        files = list_docs(outside)
        for file, future in [(file, pool.submit(find_due_doc, outside, file)) for file in files]:
            try:
                if doc := future.result():
                    due.append(doc)
            except Exception as error:  # noqa: BLE001 - one doc that can't be checked doesn't stop the others
                output["reasons"].append(f"{file['name']} couldn't be checked: {error}. The next run tries it again.")
                unchecked.add(file["id"])
    note_due(records, due, unchecked, now)
    chosen = choose_docs(records, due, now)
    if dry_run:
        docs = [{"doc": doc.name, "words_changed": doc.words_changed} for doc in chosen]
        waiting = [read.name for read in records.reads if read.is_open and not read.notice_sent]
        state = "error" if output["reasons"] else "findings_to_send" if waiting else "planned"
        changed = bool(docs or waiting or records != before)
        return {"output_state": state, "dry_run": True, "changed": changed, "reasons": output["reasons"], "due": len(due), "to_read": docs, "to_send": waiting}
    outside.save_records(records)
    with ThreadPoolExecutor(READS_AT_ONCE) as pool:
        docs_by_future = {pool.submit(read_doc, outside, doc): doc for doc in chosen}
        for future in as_completed(docs_by_future):
            doc = docs_by_future[future]
            try:
                read, has_stand_in, warnings = future.result()
            except Exception as error:  # noqa: BLE001 - one failed read doesn't lose the others
                output["reasons"].append(f"{doc.name} wasn't read: {type(error).__name__}: {error}. The next run tries it again if it is still due.")
                continue
            output["reasons" if has_stand_in else "warnings"] += [f"{doc.name} was read, but {warning}" for warning in warnings]
            records.reads.append(read)
            records.due_since.pop(doc.doc_id, None)
            outside.save_records(records)
            output["docs_read"].append({"doc": read.name, "found": read.found, "to_send": read.sent})
            output["cost_usd"] = round(output["cost_usd"] + read.cost_usd, 4)
    send_notices(outside, records, output)
    output["changed"] = records != before
    output["output_state"] = "error" if output["reasons"] else "findings_sent" if output["sent"] else "nothing_sent"
    return output


def record_taken(outside: Outside, doc_id: str, taken: int, real_faults: int) -> dict[str, Any]:
    records = outside.read_records()
    read = next((read for read in reversed(records.reads) if read.doc_id == doc_id and read.sent), None)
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
        snapshot_file = outside.snapshot_file(read.doc_id)
        snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
        if snapshot["read_at"] == read.snapshot_read_at:  # else someone has cold-read the doc since
            try:
                text = outside.nn_gdocs("check_cold_read", "--with_text", read.doc_id)["text"]
            except NnGdocsError as error:
                if (error.output or {}).get("output_state") != "not_found":  # a doc that is gone has no text to count changes from
                    raise
            else:
                write_file_atomically(snapshot_file, json.dumps({**snapshot, "text": text}, indent=1, ensure_ascii=False) + "\n", 0o600)
    changed = (read.taken, read.real_faults) != (taken, real_faults)
    read.taken, read.real_faults = taken, real_faults
    outside.save_records(records)
    return {"output_state": "recorded", "changed": changed}


def count_taken(reads: Sequence[DocRead]) -> dict[str, int]:
    return {
        "docs_recorded": len(reads),
        "findings_sent": sum(read.sent for read in reads),
        "taken": sum(read.taken or 0 for read in reads),
        "real_faults": sum(read.real_faults or 0 for read in reads),
    }


def report_taken(outside: Outside, days: int) -> dict[str, Any]:
    since = outside.now() - timedelta(days=days)
    all_reads = outside.read_records().reads
    reads = [read for read in all_reads if datetime.fromisoformat(read.at) >= since]
    recorded = [read for read in reads if read.taken is not None]
    teams = sorted({read.team for read in recorded})
    return {
        "output_state": "reported",
        "docs_read": len(reads),
        "cost_usd": round(sum(read.cost_usd for read in reads), 2),
        **count_taken(recorded),
        "by_readers": {readers: count_taken([read for read in recorded if read.team == readers]) for readers in teams},
        "not_recorded_yet": [
            {"doc": read.name, "doc_id": read.doc_id, "owner": read.owner, "findings": read.sent, "read_at": read.at} for read in all_reads if read.is_open
        ],
    }


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME, prog=COMMAND, description="Cold-read the docs that changed and that nobody had read, and tell their owners."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run",
        help="read the docs that are next, and send the findings",
        description=f"Exit 0 if no findings were sent, 1 if some were, 2 if anything failed. Reads at most {MAX_DOCS} docs a day that have been due for a day. "
        "With --dry_run: exit 0 if no findings of an earlier run wait to be sent, 1 if some do, 2 if anything failed.",
    )
    run.add_argument("--dry_run", action="store_true", help="list the docs that a run would read now; read, save and send nothing")
    record = commands.add_parser(
        "record_taken",
        help="record how many findings on a doc you took",
        description="Exit 0 if it is recorded, 1 if it is refused, because the job sent no findings on the doc or the numbers don't fit, 2 on an error. "
        "Run it after your fixes: the first time, the doc's text at that moment becomes the text that later changes are counted from.",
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
        "taken_report",
        help="count what the owners took",
        description="Exit 0 with the counts of the docs read in the last days, or 2 on an error. findings_sent, taken and real_faults count only docs whose owner has recorded them. by_readers gives the same counts for each team of readers. not_recorded_yet lists the others, however old.",
    )
    report.add_argument("--days", type=int, default=14, metavar="N", help="how many days back (default 14)")
    return parser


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
        if args.command == "taken_report":
            output = report_taken(outside, args.days)
        elif args.command == "run" and args.dry_run:
            output = run_reads(outside, dry_run=True)
        else:
            with hold_lock(outside.home / STATE_FOLDER / "lock") as is_held:
                if not is_held:
                    raise ChangedDocsColdReadError("a run or another record_taken is still going. Nothing was done. Run this again in 10 minutes.")
                if args.command == "run":
                    output = run_reads(outside, dry_run=False)
                else:
                    output = record_taken(outside, args.doc_id, args.taken, args.real_faults)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
