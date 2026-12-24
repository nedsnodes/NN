"""Write the header fields whose right value is certain: Owner, and the #last-edit date.

  - owner: every difference that doc_header_sweep calls a "fix", where the header has an Owner to replace.
  - last_edit: when the text below the header differs from the last run's, the date moves forward to the day Drive says the doc
    was last modified. It catches what nn-gdocs can't see: the user's own edits, and suggestions the user accepts. Header edits,
    comments and pending suggestions don't count. The date never moves back, and a header with no such tag is left alone.
    Drive gives only the last modified time, so the date can be late when a header edit or comment follows the text edit on a
    later day before the date is written, and a day early when Drive lists an edit made just before the run only after it.
    The tag may hold a time instead, in UTC to the minute (2026-12-24T15:36Z). Drive's time is too rough to replace one, so when
    the text changed and Drive's time is later, the doc is listed in waiting and keeps its old record: the change stays on file
    until this tool can tell the edit's time. The same goes for a value this tool can't read.

The state file keeps, per doc, Drive's modified time, a hash of the accepted text below the header, and the Owner. So a run reads
only the docs modified since the last one. A doc's date can move only from its second run on, when there is an older hash to
compare with; an Owner fix needs no older record, so the first run writes it too. A doc whose date could not be written keeps
its old record, so the next run tries again.

A header is written only when nn-gdocs would edit it directly: each write is a dry run first, since on a #suggest doc a change
that can't be direct would become a new suggestion on every run.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.agent_systems.named_agents.named_agent_github_app import write_file_atomically
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep import (
    HEADER_LINE_RE,
    OWNER_RE,
    PARALLEL_READS,
    Doc,
    DocHeader,
    DocHeaderSweepConfig,
    DocHeaderSweepError,
    DocTree,
    GdocsRunner,
    compare_owner,
    read_doc_tree,
    split_doc_header,
)
from nn.PIA.prose_info.docs_export.docs_export import DocsExportError

WRITABLE_FIELDS = ("owner", "last_edit")
# A mistake in this tool must not reach every doc in one run. The docs left over wait for the next run.
MAX_DOCS_WRITTEN = 20
PACIFIC = ZoneInfo("America/Los_Angeles")
_LAST_EDIT_RE = re.compile(r"(?P<tag>#last[-_]edit:[ \t]*)(?P<value>(?:[^\s·|]*[^\s·|,.;)])?)")
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_UTC_MINUTE_FORMAT = "%Y-%m-%dT%H:%MZ"
_RECORD_KEYS = {"modified_time", "text_sha256", "owner_text"}


@dataclass(frozen=True)
class HeaderChange:
    field: str
    find: str
    text: str


@dataclass
class DocPlan:
    doc: Doc
    record: dict[str, str]
    changes: list[HeaderChange] = field(default_factory=list)
    waiting: str = ""  # why the text changed but the date can't be written yet


def load_header_records(state_path: Path) -> dict[str, dict[str, str]]:
    """{} before the first run. A damaged file stops the run, since starting over would miss the edits made since the last one."""
    try:
        records = json.loads(state_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise DocHeaderSweepError(f"can't read the state file {state_path}: {error}. Nothing was written. Restore access to it, and keep the file.") from error
    except ValueError as error:
        records = error
    if not isinstance(records, dict) or not all(isinstance(entry, dict) and set(entry) == _RECORD_KEYS for entry in records.values()):
        why = records if isinstance(records, Exception) else "it doesn't hold one record per doc"
        raise DocHeaderSweepError(
            f"can't use the state file {state_path}: {why}. Nothing was written. prose_info_manager: delete the file. The next run then "
            "records every doc again and moves no date, so edits made since the last good run keep their old date."
        )
    return records


def compare_last_edit(value: str, modified_time: str) -> tuple[str, str]:
    """For a doc whose text changed: the date to write, or "", and why the doc must wait, or ""."""
    modified = datetime.fromisoformat(modified_time)
    day = modified.astimezone(PACIFIC).date()
    if value == "pending":
        return day.isoformat(), ""
    try:
        if _DAY_RE.fullmatch(value):  # a plain date is a Pacific day
            return (day.isoformat() if date.fromisoformat(value) < day else ""), ""
        stamped = datetime.strptime(value, _UTC_MINUTE_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return "", f"can't read the date {value!r}: it must be pending, YYYY-MM-DD, or a UTC time such as 2026-12-24T15:36Z"
    if modified < stamped + timedelta(minutes=2):  # nn-gdocs reads the clock just before it writes, so the write can fall in the next minute
        return "", ""
    return "", f"its text changed, and Drive's time, {modified_time}, is later than {value} but may be a header edit's or a comment's"


def plan_doc(run: GdocsRunner, doc: Doc, tree: DocTree, old: dict[str, str] | None, fields: tuple[str, ...]) -> DocPlan:
    """What to write in one doc, reading it only if Drive says it was modified since its record."""
    changes, waiting = [], ""
    if old and old["modified_time"] == doc.modified_time != "":
        record = old
    else:
        header_text, text = split_doc_header(run(["export", doc.doc_id, "--pending-suggestions", "exclude"])["markdown"])
        owner = OWNER_RE.search(header_text)
        record = {
            "modified_time": doc.modified_time,
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "owner_text": owner[0] if owner else "",
        }
        last_edit = _LAST_EDIT_RE.search(header_text)
        if "last_edit" in fields and last_edit and old and old["text_sha256"] != record["text_sha256"]:
            day, waiting = compare_last_edit(last_edit["value"], doc.modified_time)
            if day:
                changes.append(HeaderChange("last_edit", last_edit[0], last_edit["tag"] + day))
    owner = OWNER_RE.search(record["owner_text"])
    if "owner" in fields and owner:
        found = compare_owner(doc, DocHeader(owner=owner[1]), tree)
        if found and found["kind"] == "fix":
            changes.append(HeaderChange("owner", owner[0], owner[0].removesuffix(owner[1]) + found["should_be"]))
    return DocPlan(doc, record, changes, waiting)


@contextmanager
def write_change_list(plan: DocPlan) -> Iterator[list[str]]:
    """The nn-gdocs command that makes this doc's changes, whose change list lives in a temporary file."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "changes.json"
        # The header comes before any text that repeats its words, so the first match is the header's.
        changes = [{"op": "replace", "find": change.find, "text": change.text, "occurrence": 1} for change in plan.changes]
        path.write_text(json.dumps(changes), encoding="utf-8")
        yield ["change-list-apply", plan.doc.doc_id, "--changes", str(path)]


def find_refusal(run: GdocsRunner, command: list[str]) -> str:
    """Why these changes can't be made as direct header edits, or "" when they can. Writes nothing."""
    try:
        planned = run([*command, "--dry-run"])
    except DocsExportError as error:
        if not str(error).startswith("nn-gdocs exited 1 "):  # its code for a change it refuses
            raise
        return " ".join(str(error).split())
    if planned["write_mode"] != "EDIT":
        return "nn-gdocs would only suggest it: a pending suggestion touches that part of the header, or nn-gdocs doesn't recognise the header"
    if not all(HEADER_LINE_RE.match(change["paragraph"]) for change in planned["changes"]):
        return "the words to replace were first found outside a header line"
    if planned["last_edit"] and planned["last_edit"]["action"] == "would_stamp":
        return "nn-gdocs doesn't recognise the header, so it would count this as a text edit and set the date to today"
    return ""


def write_doc_headers(run: GdocsRunner, config: DocHeaderSweepConfig, fields: tuple[str, ...], state_path: Path, *, dry_run: bool) -> dict[str, Any]:
    old_records = load_header_records(state_path)
    tree = read_doc_tree(run, config)
    errors: list[str] = []

    def try_plan(doc: Doc) -> DocPlan | str:
        try:
            return plan_doc(run, doc, tree, old_records.get(doc.doc_id), fields)
        except Exception as error:  # noqa: BLE001 - one unreadable doc must not stop the others; it is listed and the run exits 2
            return f"Not read: {doc.name} ({doc.doc_id}): {' '.join(str(error).split())}. The next run tries again."

    ordered = sorted(tree.docs.values(), key=lambda doc: (doc.folder, doc.name))
    with ThreadPoolExecutor(PARALLEL_READS) as pool:
        planned = list(pool.map(try_plan, ordered))
    errors += [plan for plan in planned if isinstance(plan, str)]
    plans = [plan for plan in planned if isinstance(plan, DocPlan)]

    records = {doc_id: record for doc_id, record in old_records.items() if doc_id in tree.docs}
    written, refused, left_over, attempts = [], [], [], 0
    for plan in plans:
        landed = not plan.changes
        if plan.changes:
            row = {"doc": plan.doc.name, "doc_id": plan.doc.doc_id, "changes": [f"{change.find} -> {change.text}" for change in plan.changes]}
            try:
                with write_change_list(plan) as command:
                    if attempts == MAX_DOCS_WRITTEN:
                        left_over.append(row)
                    elif why := find_refusal(run, command):
                        refused.append({**row, "why": why})
                    else:
                        attempts += 1
                        if not dry_run:
                            run(command)
                        written.append(row)
                        landed = True
            except Exception as error:  # noqa: BLE001 - one doc's failed write must not stop the others; it is listed and the run exits 2
                errors.append(
                    f"Not confirmed as written: {plan.doc.name} ({plan.doc.doc_id}): {' '.join(str(error).split())}. "
                    "The next run reads the header again and writes only what is still wrong."
                )
        # Without last_edit, a new record would hide a text change from the next run that does look for one.
        if "last_edit" in fields and not plan.waiting and (landed or not any(change.field == "last_edit" for change in plan.changes)):
            records[plan.doc.doc_id] = plan.record
        if any(change.field == "owner" for change in plan.changes) and plan.doc.doc_id in records:
            # Drive's list shows a write's new modified time only later, so forget the time: the next run then reads the Owner again.
            records[plan.doc.doc_id] = {**records[plan.doc.doc_id], "modified_time": ""}

    if not dry_run and records != old_records:
        try:
            write_file_atomically(state_path, json.dumps(records, indent=1, sort_keys=True) + "\n", 0o600)
        except OSError as error:
            errors.append(f"Couldn't save {state_path}: {error}. The docs listed in written were written; the next run compares with the older records.")
    return {
        "output_state": "error" if errors else "refused" if refused else "done",
        "changed": bool(written),
        "dry_run": dry_run,
        "docs_read": sum(plan.record is not old_records.get(plan.doc.doc_id) for plan in plans),
        "docs_first_seen": sum(plan.doc.doc_id not in old_records for plan in plans),
        "written": written,
        "refused": refused,
        "left_over": left_over,
        "waiting": [{"doc": plan.doc.name, "doc_id": plan.doc.doc_id, "why": plan.waiting} for plan in plans if plan.waiting],
        "reasons": errors,
    }


if __name__ == "__main__":
    sys.stderr.write("doc_header_sweep: Run the package instead: uv run python -m nn.PIA.prose_info.doc_header_sweep --apply --field owner --field last_edit\n")
    sys.exit(2)
