"""Write the header fields whose right value is certain: Owner, and the #last-edit time.

  - owner: every difference that doc_header_sweep calls a "fix", where the header has an Owner to replace and Drive has none. If Drive has one,
    nn-gdocs doc_owner_set corrects both places; a change of the header alone would make them contradict each other.
  - last_edit: when the text below the header differs from the last run's, the tag moves forward to the time Drive says the doc
    was last modified, in UTC to the minute (2026-12-24T15:36Z). It catches what nn-gdocs can't see: the user's own edits, and
    suggestions the user accepts. Header edits, comments, pending suggestions and links to Google Docs don't count. The time never moves back, a plain
    date stays until the text next changes, and a header with no such tag is left alone. A value this tool can't read is left
    too: the doc is listed in waiting and keeps its old record, so the change stays on file.

Drive gives only the last modified time, which a header edit, a comment or a value recorded in Drive's file properties moves too, so the time can be late by up to the time
since the doc's last record, normally the last run. That matters when a review or approval was recorded in between: writing its tag moves Drive's time past it, and
the doc would look changed since. So an edit in such a gap is dated no later than the review or approval, unless Drive already
showed the review or approval at that record. An edit the user makes after approving, but before the next run, is therefore
dated as if it came before. Running often keeps that gap short.

The state file keeps, per doc, Drive's modified time, a hash of the accepted text below the header, and the Owner. So a run reads
only the docs modified since the last one. A doc's time can move only from its second run on, when there is an older hash to
compare with; an Owner fix needs no older record, so the first run writes it too. A doc whose time could not be written keeps
its old record, so the next run tries again.

A header is written only when nn-gdocs would edit it directly: each write is a dry run first, since on a #suggest doc a change
that can't be direct would become a new suggestion on every run.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import sys
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.common.atomic_file_write__common import write_file_atomically
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import (
    OWNER_RE,
    PARALLEL_READS,
    Doc,
    DocHeader,
    DocHeaderSweepConfig,
    DocHeaderSweepError,
    DocTree,
    GdocsRunner,
    compare_owner,
    is_header_line,
    read_doc_tree,
    split_doc_header,
)
from nn.pinfo.docs_system.docs_export.docs_export import DOC_URL_RE, GOOGLE_REDIRECT_RE, INLINE_LINK_RE, DocsExportError, unwrap_google_redirect

WRITABLE_FIELDS = ("owner", "last_edit")
# A mistake in this tool must not reach every doc in one run. The docs left over wait for the next run.
MAX_DOCS_WRITTEN = 20
PACIFIC = ZoneInfo("America/Los_Angeles")
_LAST_EDIT_RE = re.compile(r"(?P<tag>#last[-_]edit:[ \t]*)(?P<value>(?:[^\s·|]*[^\s·|,.;)])?)")
_REVIEW_TIME_RE = re.compile(r"#last[-_](?:fast[-_]review|full[-_]review|user[-_]approval):[ \t]*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z)")
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_UTC_MINUTE_FORMAT = "%Y-%m-%dT%H:%MZ"
_READ_OWNER_AGAIN = "read the Owner again"  # as a record's owner_text: read the doc next time, whatever Drive's list says
_WITHOUT_DOC_LINKS = "without_doc_links:"  # starts a hash of text without the addresses of links to Google Docs; older hashes include them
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
    waiting: str = ""  # why the text changed but the time can't be written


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
            f"can't use the state file {state_path}: {why}. Nothing was written. docs_manager: delete the file. The next run then "
            "records every doc again and moves no time, so edits made since the last good run keep their old one."
        )
    return records


def parse_utc_minute(value: str) -> datetime:
    """Raises ValueError for any other form, and for an impossible time."""
    return datetime.strptime(value, _UTC_MINUTE_FORMAT).replace(tzinfo=UTC)


def find_edit_time(modified: datetime, last_known: str, review_times: list[str]) -> datetime:
    """The latest time the text can have changed, given Drive's modified time now and at the last run ("" if unknown), and when it was reviewed or approved."""
    if not last_known:
        return modified
    edited = modified
    for value in review_times:
        with suppress(ValueError):  # an impossible time says nothing, nor does a day or ""
            if parse_utc_minute(value) > datetime.fromisoformat(last_known):
                edited = min(edited, parse_utc_minute(value))
    return edited


def compare_last_edit(value: str, edited: datetime) -> tuple[str, str]:
    """For a doc whose text changed: the time to write, or "", and why the doc must wait, or ""."""
    try:
        if value == "pending":
            is_later = True
        elif _DAY_RE.fullmatch(value):  # a plain date is a Pacific day
            is_later = date.fromisoformat(value) <= edited.astimezone(PACIFIC).date()
        else:  # nn-gdocs reads the clock just before it writes, so its own write can fall in the next minute
            is_later = edited >= parse_utc_minute(value) + timedelta(minutes=2)
    except ValueError:
        return "", f"can't read {value!r}, which must be a UTC time such as 2026-12-24T15:36Z: set it to pending, and the next run writes the time"
    return (edited.astimezone(UTC).strftime(_UTC_MINUTE_FORMAT) if is_later else ""), ""


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def drop_doc_link_addresses(markdown: str) -> str:
    """nn-gdocs link_doc_names adds such links without setting #last_edit, since no words change."""
    unwrapped = GOOGLE_REDIRECT_RE.sub(lambda redirect: unwrap_google_redirect(redirect[0]), markdown)
    return INLINE_LINK_RE.sub(lambda link: link[1] if DOC_URL_RE.match(link[2]) else link[0], unwrapped)


@contextmanager
def hold_state_lock(state_path: Path) -> Iterator[None]:
    """Wait for another run on this state file to finish, since each run writes the whole file."""
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = state_path.with_suffix(".lock").open("w")
    except OSError:  # then the records can't be saved either, so there is nothing to protect; the save reports it
        yield
        return
    with lock:  # closing the file releases the lock
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def plan_doc(run: GdocsRunner, doc: Doc, tree: DocTree, old: dict[str, str] | None, fields: tuple[str, ...], *, always_read: bool) -> DocPlan:
    """What to write in one doc. Unless always_read, it is read only if Drive says it was modified since its record, or the record's hash is an old one."""
    changes, waiting = [], ""
    if old and "" < doc.modified_time < old["modified_time"]:  # Drive's list still lags behind what an earlier run saw
        doc = replace(doc, modified_time=old["modified_time"])
    has_new_hash = bool(old) and old["text_sha256"].startswith(_WITHOUT_DOC_LINKS)
    if not always_read and has_new_hash and old["modified_time"] == doc.modified_time != "" and old["owner_text"] != _READ_OWNER_AGAIN:
        record = old
    else:
        # Someone may edit the doc while it is read. The record gets the time from before the export, so the next run sees that Drive's time
        # has moved on, and reads the doc again. An edit is dated with the time from after it, which is never older than the edit.
        # Drive's list won't do for either, since it can lag behind a change.
        time_before = run(["probe-doc", doc.doc_id])["modified_time"]
        markdown = run(["export", doc.doc_id, "--pending-suggestions", "exclude"])["markdown"]
        time_after = run(["probe-doc", doc.doc_id])["modified_time"]
        header_text, text = split_doc_header(markdown)
        new_hash = _WITHOUT_DOC_LINKS + hash_text(split_doc_header(drop_doc_link_addresses(markdown))[1])
        owner = OWNER_RE.search(header_text)
        record = {
            "modified_time": time_before,
            "text_sha256": new_hash,
            "owner_text": owner[0] if owner else "",
        }
        last_edit = _LAST_EDIT_RE.search(header_text)
        if "last_edit" in fields and last_edit and old and old["text_sha256"] != (new_hash if has_new_hash else hash_text(text)):
            review_times = [*_REVIEW_TIME_RE.findall(header_text), doc.drive_approval_time, doc.drive_full_review_time]
            edited = find_edit_time(datetime.fromisoformat(time_after), old["modified_time"], review_times)
            time, waiting = compare_last_edit(last_edit["value"], edited)
            if time:
                changes.append(HeaderChange("last_edit", last_edit[0], last_edit["tag"] + time))
    owner = OWNER_RE.search(record["owner_text"])
    if "owner" in fields and owner and not doc.drive_owner:
        found = compare_owner(doc, DocHeader(owner=owner[1]), tree)
        if found and found["kind"] == "fix":
            changes.append(HeaderChange("owner", owner[0], owner[0].removesuffix(owner[1]) + found["should_be"]))
    return DocPlan(doc, record, changes, waiting)


@contextmanager
def write_doc_change_list(plan: DocPlan) -> Iterator[list[str]]:
    """The nn-gdocs command that makes this doc's changes, whose doc_change_list lives in a temporary file."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "changes.json"
        # The header comes before any text that repeats its words, so the first match is the header's.
        changes = [{"op": "replace", "find": change.find, "text": change.text, "occurrence": 1} for change in plan.changes]
        path.write_text(json.dumps(changes), encoding="utf-8")
        yield ["doc_change_list_apply", plan.doc.doc_id, "--changes", str(path)]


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
    if not all(is_header_line(change["paragraph"]) for change in planned["changes"]):
        return "the words to replace were first found outside a header line"
    if planned["last_edit"] and planned["last_edit"]["action"] == "would_stamp":
        return "nn-gdocs doesn't recognise the header, so it would count this as a text edit and set the time to now"
    return ""


def write_doc_headers(
    run: GdocsRunner, config: DocHeaderSweepConfig, fields: tuple[str, ...], state_path: Path, *, dry_run: bool, doc_ids: tuple[str, ...] = ()
) -> dict[str, Any]:
    """doc_ids: only these docs, or all if empty."""
    with nullcontext() if dry_run else hold_state_lock(state_path):
        return write_headers_and_records(run, config, fields, state_path, dry_run=dry_run, doc_ids=doc_ids)


def write_headers_and_records(
    run: GdocsRunner, config: DocHeaderSweepConfig, fields: tuple[str, ...], state_path: Path, *, dry_run: bool, doc_ids: tuple[str, ...]
) -> dict[str, Any]:
    old_records = load_header_records(state_path)
    tree = read_doc_tree(run, config)
    chosen = [doc for doc_id, doc in tree.docs.items() if not doc_ids or doc_id in doc_ids]
    errors: list[str] = []

    def try_plan(doc: Doc) -> DocPlan | str:
        try:
            return plan_doc(run, doc, tree, old_records.get(doc.doc_id), fields, always_read=bool(doc_ids))
        except Exception as error:  # noqa: BLE001 - one unreadable doc must not stop the others; it is listed and the run exits 2
            return f"Not read: {doc.name} ({doc.doc_id}): {' '.join(str(error).split())}. The next run tries again."

    ordered = sorted(chosen, key=lambda doc: (doc.folder, doc.name))
    with ThreadPoolExecutor(PARALLEL_READS) as pool:
        planned = list(pool.map(try_plan, ordered))
    errors += [plan for plan in planned if isinstance(plan, str)]
    plans = [plan for plan in planned if isinstance(plan, DocPlan)]

    records = {doc_id: record for doc_id, record in old_records.items() if doc_ids or doc_id in tree.docs}
    written, refused, left_over, attempts = [], [], [], 0
    for plan in plans:
        landed = not plan.changes
        if plan.changes:
            row = {"doc": plan.doc.name, "doc_id": plan.doc.doc_id, "changes": [f"{change.find} -> {change.text}" for change in plan.changes]}
            try:
                with write_doc_change_list(plan) as command:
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
                    "The next run reads the header again. If the write landed, it may set last_edit to the time of that write."
                )
        # Without last_edit, a new record would hide a text change from the next run that does look for one.
        if "last_edit" in fields and not plan.waiting and (landed or not any(change.field == "last_edit" for change in plan.changes)):
            records[plan.doc.doc_id] = plan.record
        if any(change.field == "owner" for change in plan.changes) and plan.doc.doc_id in records:
            # Drive's list shows a write's new modified time only later, so the time alone wouldn't make the next run read the doc.
            records[plan.doc.doc_id] = {**records[plan.doc.doc_id], "owner_text": _READ_OWNER_AGAIN}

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
        **({"not_covered": [doc_id for doc_id in dict.fromkeys(doc_ids) if doc_id not in tree.docs]} if doc_ids else {}),
    }


if __name__ == "__main__":
    sys.stderr.write(
        "doc_header_sweep: Run the package instead: uv run python -m nn.pinfo.docs_system.doc_header_sweep --apply --field owner --field last_edit\n"
    )
    sys.exit(2)
