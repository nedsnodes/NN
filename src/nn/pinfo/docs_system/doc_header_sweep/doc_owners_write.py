"""Write each doc's owner to Drive's file properties, and report what only an agent can settle: owners and approvals to pinfo_manager, and wrong
links in a header (link_lines_check) to the doc's owner.

  - Owner: the one that the doc's folder gives, where Drive has none or another one. An owner that was set on purpose stays. nn-gdocs
    doc_owner_set writes it, and also corrects an Owner that the header still has.
  - Told once each: a doc without an owner, one whose owner isn't a live agent, and one whose #live or #aspirational and whose approval in
    Drive contradict each other.

A handoff is left out: nobody uses the old ones any more.

The owner depends only on Drive's list of the folder and on the roster, so no doc is read for it. The tag and the links are in the doc's header. So the state
file keeps, per doc, what was found there and Drive's modified time from the list, and a run reads only the docs whose time has changed. The list can lag
behind a change, but then a later list shows a newer time, and the doc is read again. The file also keeps which problems were reported. One that was
settled and comes back is reported again.
"""

from __future__ import annotations

import fcntl
import json
import re
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import (
    LEADER,
    PARALLEL_READS,
    Doc,
    DocHeaderSweepConfig,
    DocHeaderSweepError,
    DocTree,
    GdocsRunner,
    find_approval_problem,
    parse_doc_header,
    read_doc_tree,
)
from nn.pinfo.docs_system.doc_header_sweep.link_lines_check import build_link_line_message, find_link_line_problems
from nn.pinfo.docs_system.docs_export.docs_export import DocsExportError

# A mistake in this tool must not reach every doc in one run. The docs left over wait for the next run.
MAX_DOCS_WRITTEN = 20
PROBLEM_RECIPIENT = "pinfo_manager"


@dataclass
class DocRecords:
    """What the state file holds, by doc ID."""

    read: dict[str, dict[str, Any]] = field(default_factory=dict)  # modified_time, and approval_tag and link_problems as the header had them then
    told: dict[str, list[str]] = field(default_factory=dict)  # the kinds of problem that were reported


def load_doc_records(state_path: Path) -> DocRecords:
    """Empty before the first run. A damaged file stops the run, since starting over would report everything again."""
    try:
        text = state_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return DocRecords()
    except OSError as error:
        raise DocHeaderSweepError(f"can't read the state file {state_path}: {error}. Nothing was written. Restore access to it, and keep the file.") from error
    except ValueError as error:
        raise build_damaged_state_error(state_path, error) from error
    try:
        return DocRecords(**json.loads(text))
    except (ValueError, TypeError) as error:
        raise build_damaged_state_error(state_path, error) from error


def build_damaged_state_error(state_path: Path, why: object) -> DocHeaderSweepError:
    return DocHeaderSweepError(
        f"can't use the state file {state_path}: {why}. Nothing was written. docs_manager: delete the file. The next run then reads every doc again, "
        "and reports again each problem that is still there."
    )


@contextmanager
def hold_state_lock(state_path: Path) -> Iterator[None]:
    """Wait for another run on this state file to finish, since each run writes the whole file."""
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with state_path.with_suffix(".lock").open("w") as lock:  # closing the file releases the lock
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def update_read_records(
    run: GdocsRunner, docs: list[Doc], old: dict[str, dict[str, Any]], all_docs: dict[str, Doc]
) -> tuple[dict[str, dict[str, Any]], int, list[str]]:
    """The records of these docs, with those that changed read again; how many were read; and why others couldn't be. Those keep their old record."""

    def read_record(doc: Doc) -> dict[str, Any] | str:
        try:
            markdown = run(["export", doc.doc_id, "--pending-suggestions", "exclude"])["markdown"]
            link_problems = find_link_line_problems(doc, markdown, all_docs)
            if link_problems:  # a pending suggestion may already correct them, and agents follow it
                suggested = run(["export", doc.doc_id, "--pending-suggestions", "apply"])["markdown"]
                link_problems = find_link_line_problems(doc, suggested, all_docs)
            return {
                "modified_time": doc.modified_time,
                "approval_tag": parse_doc_header(markdown).approval_tag,
                "link_problems": link_problems,
            }
        except Exception as error:  # noqa: BLE001 - one unreadable doc must not stop the others; it is listed and the run exits 2
            return f"Not read: {doc.name} ({doc.doc_id}): {' '.join(str(error).split())}. The next run tries again."

    records = {doc.doc_id: old[doc.doc_id] for doc in docs if doc.doc_id in old}
    # A record from before the links were checked has no link_problems.
    due = [doc for doc in docs if (record := records.get(doc.doc_id, {})).get("modified_time") != doc.modified_time or "link_problems" not in record]
    with ThreadPoolExecutor(PARALLEL_READS) as pool:
        results = dict(zip([doc.doc_id for doc in due], pool.map(read_record, due), strict=True))
    errors = [result for result in results.values() if isinstance(result, str)]
    records |= {doc_id: result for doc_id, result in results.items() if not isinstance(result, str)}
    return records, len(due) - len(errors), errors


def find_doc_problems(doc: Doc, tree: DocTree, record: dict[str, Any] | None) -> list[str]:
    """The kinds of problem with its owner or approval that only an agent can settle. record is None for a doc that couldn't be read yet."""
    problems = []
    if not tree.find_expected_owner(doc) and not doc.drive_owner:
        problems.append("no_owner")
    elif doc.drive_owner not in tree.live_agents and (doc.owner_is_chosen or not tree.find_expected_owner(doc)):
        problems.append("owner_not_live")
    if record and (approval_problem := find_approval_problem(doc, record["approval_tag"])):
        problems.append(approval_problem)
    return problems


def build_problem_text(doc: Doc, kind: str, approval_tag: str) -> str:
    """What is wrong with the doc, and below it the command for each case."""
    title = re.sub(r"([][])", r"\\\1", doc.name)
    set_owner = [f"Set the right owner: nn-gdocs doc_owner_set {doc.doc_id} --owner AGENT"]
    record = f"nn-gdocs doc_approval_record {doc.doc_id}"
    withdraw = f"{record} --withdraw --approved_by_user WHY-IT-ENDS --said_in PLACE"
    what, commands = {
        "no_owner": ("no live agent is named after its folder, and Drive has no owner for it", set_owner),
        "owner_not_live": (f"its owner in Drive, {doc.drive_owner}, isn't a live agent on the roster", set_owner),
        "tag_without_approval": (
            f"its header says {approval_tag}, but Drive has no approval",
            [
                f"If the user approved it: {record} --tag {approval_tag.removeprefix('#')} --time TIME --approved_by_user WORDS --said_in PLACE",
                f"Otherwise take the tag away: {withdraw}",
            ],
        ),
        "approval_without_tag": (
            f"Drive has the user's approval of {doc.drive_approval_time}, but its header has neither #live nor #aspirational",
            [
                f"If the approval still holds: {record} --tag live-OR-aspirational --time {doc.drive_approval_time} --approved_by_user WORDS --said_in PLACE",
                f"Otherwise end it: {withdraw}",
            ],
        ),
    }[kind]
    return "\n".join([f"- [{title}](https://docs.google.com/document/d/{doc.doc_id}/edit): {what}.", *(f"  {command}" for command in commands)])


def write_doc_owners(
    run: GdocsRunner, config: DocHeaderSweepConfig, state_path: Path, send: Callable[[str, str], str | None], *, dry_run: bool
) -> dict[str, Any]:
    """send(recipient, text) returns why it failed, or None."""
    with nullcontext() if dry_run else hold_state_lock(state_path):
        old = load_doc_records(state_path)
        tree = read_doc_tree(run, config)
        docs = sorted((doc for doc in tree.docs.values() if doc.subtype != "handoff"), key=lambda doc: (doc.folder, doc.name))
        output, new_owners = write_owners(run, docs, tree, dry_run=dry_run)
        reasons = output["reasons"]
        read, docs_read, read_errors = update_read_records(run, docs, old.read, tree.docs)
        reasons += read_errors
        owner_problems = {doc.doc_id: find_doc_problems(doc, tree, read.get(doc.doc_id)) for doc in docs}
        link_problems = {doc.doc_id: read.get(doc.doc_id, {}).get("link_problems", []) for doc in docs}
        found = {doc_id: [*kinds, *link_problems[doc_id]] for doc_id, kinds in owner_problems.items()}
        told = {doc_id: [kind for kind in kinds if kind in old.told.get(doc_id, [])] for doc_id, kinds in found.items()}
        news = [(doc, kind) for doc in docs for kind in owner_problems[doc.doc_id] if kind not in told[doc.doc_id]]
        messages: list[tuple[str, str, list[tuple[Doc, str]]]] = []  # recipient, text, and the problems it reports
        if news:
            problems = [build_problem_text(doc, kind, read.get(doc.doc_id, {}).get("approval_tag", "")) for doc, kind in news]
            text = "\n".join(["Please settle the owner or the approval of these Google Docs. Each problem is reported to you only once.", "", *problems])
            messages.append((PROBLEM_RECIPIENT, text, news))
        by_owner: dict[str, list[tuple[Doc, str]]] = {}
        for doc in docs:
            owner = new_owners.get(doc.doc_id, doc.drive_owner)
            if owner is None:  # the next run reports the links, once Drive shows who owns the doc
                continue
            if owner != LEADER and owner not in config.named_agents:  # named_agents leaves out nn-leader, whom a message that can wait reaches too
                owner = PROBLEM_RECIPIENT
            by_owner.setdefault(owner, []).extend((doc, kind) for kind in link_problems[doc.doc_id] if kind not in told[doc.doc_id])
        messages += [(owner, build_link_line_message(problems), problems) for owner, problems in sorted(by_owner.items()) if problems]

        saved = old

        def save_records() -> None:
            nonlocal saved
            new = DocRecords(read, {doc_id: list(kinds) for doc_id, kinds in told.items() if kinds})
            if dry_run or new == saved:
                return
            try:
                write_file_atomically(state_path, json.dumps(vars(new), indent=1, sort_keys=True) + "\n", 0o600)
                saved = new
            except OSError as error:
                reasons.append(f"Couldn't save {state_path}: {error}. The owners were written; the next run may repeat a message.")

        save_records()
        told_now = 0
        for recipient, text, problems in messages:
            if not dry_run and (failure := send(recipient, text)):
                reasons.append(f"The message to {recipient} about doc headers may not have arrived: {failure}. The next run sends it again.")
                continue
            told_now += len(problems)
            for doc, kind in problems:
                told[doc.doc_id].append(kind)
            save_records()  # after each message, so that a run that is stopped repeats at most one
    return {
        "output_state": "error" if reasons else "refused" if output["refused"] else "done",
        "changed": bool(output["written"]) or bool(told_now),
        "dry_run": dry_run,
        "docs_read": docs_read,
        **output,
        "problems": [{"doc": doc.name, "doc_id": doc.doc_id, "kind": kind} for doc in docs for kind in found[doc.doc_id]],
        "told": told_now,
    }


def write_owners(run: GdocsRunner, docs: list[Doc], tree: DocTree, *, dry_run: bool) -> tuple[dict[str, list[Any]], dict[str, str | None]]:
    """What was done, and the owner that each doc has now, by doc ID: None if a write wasn't confirmed. A doc that needed no write is left out."""
    owners: dict[str, str | None] = {}
    written, refused, left_over, errors = [], [], [], []
    for doc in docs:
        owner = tree.find_expected_owner(doc)
        if not owner or doc.owner_is_chosen or doc.drive_owner == owner:
            continue
        row = {"doc": doc.name, "doc_id": doc.doc_id, "owner": owner, "now": doc.drive_owner}
        if len(written) + len(errors) == MAX_DOCS_WRITTEN:
            left_over.append(row)
            continue
        try:
            result = run(["doc_owner_set", doc.doc_id, "--folder_owner", owner, *(["--dry-run"] if dry_run else [])])
            # doc_owner_set keeps an owner that was set on purpose since the folder was listed, and returns the owner that holds.
            owners[doc.doc_id] = result["owner"]
            if result["changed"]:
                written.append(row)
        except DocsExportError as error:
            why = " ".join(str(error).split())
            if why.startswith("nn-gdocs exited 1 "):  # its code for a change it refuses
                refused.append({**row, "why": why})
            else:
                owners[doc.doc_id] = None
                errors.append(f"Not confirmed as written: {doc.name} ({doc.doc_id}): {why}. The next run tries again if Drive still has another owner.")
    return {"written": written, "refused": refused, "left_over": left_over, "reasons": errors}, owners


if __name__ == "__main__":
    sys.stderr.write("doc_header_sweep: Run the package instead: uv run python -m nn.pinfo.docs_system.doc_header_sweep --apply\n")
    sys.exit(2)
