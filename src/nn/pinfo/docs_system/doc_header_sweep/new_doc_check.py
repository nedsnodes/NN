"""Tell agents about their new Google Docs that aren't properly in Pinfo, and pinfo_manager about those still not fixed a day later. It changes no doc.

A new doc has one of four problems: it isn't in the Drive folder that matches the src/nn/ path in its header, its header has no Parent, the
Parent isn't the page that compare_parent accepts, or the parent page doesn't link to the doc. The parent of a top-level subsystem's main
page is NN__AA, but the list of subsystems stands on the agents roster, so for such a page a link there counts too.
The folder comes first, because the Parent is judged by it. Some kinds need no link back: SPECIAL_SUBTYPES (pinfo__runbook, "What Is on a Subsystem's Page")
and TITLE_ENDS_WITHOUT_LINK_BACK (docs_system__AA, section 3).
Docs in TEMP_FOLDER are only work in progress, so they aren't looked at. One that leaves the folder is new from then on.
Both pages are read as an export with the pending suggestions accepted, because only an export shows a link made as a smart chip.

Drive's list has no creation time, so "new" means that no earlier run listed the doc. The state file keeps, per doc, the time it was
first listed; then, if its author was told of a problem, "told AUTHOR TIME"; and in the end DONE. The first run records every doc as DONE,
so older docs are never reported. A doc is checked WAIT after it was first listed, since its author may still be writing it, and again
WAIT_FOR_AUTHOR after its author was told. All NN agents share a few Google accounts, so Drive can't say which agent made a doc:
nn-gdocs create writes that to a file on this machine.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import (
    SPECIAL_SUBTYPES,
    Doc,
    DocHeader,
    DocHeaderSweepConfig,
    DocHeaderSweepError,
    DocTree,
    GdocsRunner,
    compare_parent,
    extract_header_text,
    normalize_agent_name,
    parse_doc_header,
    read_doc_tree,
)
from nn.pinfo.docs_system.docs_export.docs_export import DOC_URL_RE, GOOGLE_REDIRECT_RE, INLINE_LINK_RE, unwrap_google_redirect

WAIT = timedelta(minutes=30)
WAIT_FOR_AUTHOR = timedelta(hours=24)
DONE = "done"
TEMP_FOLDER = "temp"
TITLE_ENDS_WITHOUT_LINK_BACK = ("__test_plan", "_risky_cases__list")  # the test_manager's instructions name them, and no page links them
LAST_RECIPIENT = "pinfo_manager"
_MASTER_OF_RE = re.compile(r"master of:?[ \t\[]*([\w./-]*\w)", re.IGNORECASE)
_TOLD_RE = re.compile(r"told (?P<author>\S+) (?P<time>\S+)")


def parse_record(record: str) -> tuple[str, datetime]:
    """The author who was told, or "" before that; and the time from which the next check is due. Not for DONE."""
    told = _TOLD_RE.fullmatch(record)
    if told:
        return told["author"], datetime.fromisoformat(told["time"]) + WAIT_FOR_AUTHOR
    return "", datetime.fromisoformat(record) + WAIT


def read_doc_authors(path: Path) -> dict[str, str]:
    """The agent that created each doc, "" where nn-gdocs create didn't know it. Without the file, no author is known."""
    authors = {}
    try:
        with path.open(encoding="utf-8") as lines:
            for number, line in enumerate(lines, start=1):
                try:
                    entry = json.loads(line)
                    authors[entry["doc_id"]] = normalize_agent_name(entry["agent"] or "")
                except (ValueError, KeyError, TypeError, AttributeError) as error:
                    raise DocHeaderSweepError(f"line {number} of {path} isn't a record of a doc: {error!r}. Repair or delete that line.") from error
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as error:
        raise DocHeaderSweepError(f"can't read {path}: {error}") from error
    return authors


def load_new_doc_records(state_path: Path) -> dict[str, str] | None:
    """None before the first run. A damaged file stops the check, since starting over would miss the docs that were waiting."""
    try:
        records = json.loads(state_path.read_text(encoding="utf-8"))
        for value in records.values():
            if value != DONE:
                parse_record(value)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise DocHeaderSweepError(
            f"can't read the state file {state_path}: {error}. No new doc was checked. Restore access to it, and keep the file."
        ) from error
    except (ValueError, TypeError, AttributeError) as error:
        raise DocHeaderSweepError(
            f"can't use the state file {state_path}: {error}. No new doc was checked. docs_manager: repair it; or delete it, and the next run "
            "counts every doc as old."
        ) from error
    return records


def unwrap_links(markdown: str) -> str:
    return GOOGLE_REDIRECT_RE.sub(lambda redirect: unwrap_google_redirect(redirect[0]), markdown)


def find_linked_doc_ids(markdown: str) -> set[str]:
    addresses = (link[2] for link in INLINE_LINK_RE.finditer(unwrap_links(markdown)))
    return {found[1] for address in addresses if (found := DOC_URL_RE.match(address))}


def name_drive_folder(folder: str) -> str:
    return f"the Drive folder {folder}/" if folder else "the top of the NN Drive folder"


def find_folder_of_git_path(header: DocHeader, header_text: str) -> str | None:
    """The Drive folder that matches the src/nn/ path in the header; None without one, or if it lies in a package with its own src/, as nn_gdocs has."""
    master = _MASTER_OF_RE.search(header_text)
    path = header.exports_to or (master[1] if master else "")
    below_nn = path.removeprefix("src/nn/")
    if below_nn == path or "/src/" in below_nn:
        return None
    return below_nn.rpartition("/")[0]


def find_parent_difference(doc: Doc, header: DocHeader, tree: DocTree) -> dict[str, str] | None:
    """compare_parent's difference, or None if the Parent is right or may be."""
    difference = compare_parent(doc, header, tree)
    parent = tree.docs.get(header.parent_id)
    # In a "needs_decision", the parent may be right: as the tool's own best guess, or because the folder has no clear page to compare with.
    if difference and difference["kind"] == "needs_decision" and parent and parent != doc and difference["best_guess"] in ("", header.parent_title):
        return None
    return difference


def export_all_tabs(doc_id: str, export_tab: Callable[..., dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """One at a time, so that no tab after the one with the link is read."""
    first_tab = export_tab(doc_id)
    yield first_tab
    for tab in first_tab.get("skipped_tabs") or []:
        yield export_tab(doc_id, tab["tab_id"])


def find_new_doc_problem(doc: Doc, tree: DocTree, export_tab: Callable[..., dict[str, Any]]) -> dict[str, str] | None:
    """What keeps the doc from being in Pinfo, and the parent page it should have; or None."""
    markdown = unwrap_links(export_tab(doc.doc_id)["markdown"])
    header = parse_doc_header(markdown)
    right_folder = find_folder_of_git_path(header, extract_header_text(markdown))
    parent = tree.docs.get(header.parent_id)
    difference = find_parent_difference(doc, header, tree)
    if right_folder is not None and doc.folder != right_folder:
        moved = replace(doc, folder=right_folder)
        moved_tree = replace(tree, docs={**tree.docs, doc.doc_id: moved})
        parent_fits = parent and not find_parent_difference(moved, header, moved_tree)
        expected_page = parent if parent_fits else moved_tree.find_expected_parent(moved)
        expected = expected_page.name if expected_page else ""
        missing = (
            f"it is in {name_drive_folder(doc.folder)}, but the Git path in its header belongs to {name_drive_folder(right_folder)}: "
            "move the doc there, or correct the path if that is what's wrong"
        )
    elif difference:
        expected = difference.get("should_be") or difference["best_guess"]
        missing = f"its Parent is {header.parent_title}, which is wrong or isn't a link" if header.parent_title else "its header has no Parent"
    elif parent and doc.subtype not in SPECIAL_SUBTYPES and not doc.name.endswith(TITLE_ENDS_WITHOUT_LINK_BACK):
        is_top_level_subsystem = parent == tree.main_pages.get("") and tree.main_pages.get(doc.system_folder) == doc
        linking_ids = [parent.doc_id, tree.roster_id] if is_top_level_subsystem else [parent.doc_id]
        if any(doc.doc_id in find_linked_doc_ids(tab["markdown"]) for page_id in linking_ids for tab in export_all_tabs(page_id, export_tab)):
            return None
        expected = parent.name
        missing = (
            f"the list of subsystems on {tree.docs[tree.roster_id].name} doesn't link to it" if is_top_level_subsystem else "its parent page doesn't link to it"
        )
    else:
        return None
    return {"doc": doc.name, "doc_id": doc.doc_id, "owner": doc.drive_owner or header.owner, "missing": missing, "expected_parent": expected}


def build_new_docs_message(problems: list[dict[str, str]], recipient: str, told: dict[str, str]) -> str:
    """told: by doc ID, the author who was told a day ago."""
    if recipient == LAST_RECIPIENT:
        opening = "These new Google Docs aren't properly in Pinfo. Please get each one fixed; each is reported to you only once."
    else:
        opening = (
            "You created these Google Docs, and they aren't properly in Pinfo. Please fix each one, or ask its Owner to. "
            f"If a problem is still there a day from now, {LAST_RECIPIENT} is told."
        )
    lines = [
        f"- [{re.sub(r'([][])', r'\\\1', found['doc'])}](https://docs.google.com/document/d/{found['doc_id']}/edit) (Owner: {found['owner'] or 'none'}): {found['missing']}. "
        f"Parent page: {found['expected_parent'] or 'unclear from its folder'}."
        + (f" Its author, {told[found['doc_id']]}, was told a day ago." if found["doc_id"] in told else "")
        for found in problems
    ]
    return "\n".join(
        [
            opening,
            "",
            *lines,
            "",
            "The rules are in pinfo__runbook, \"What Is on a Subsystem's Page\", and for a doc's folder in directory_structure__AA. If a doc is listed by mistake, tell docs_manager.",
        ]
    )


def check_new_docs(
    run: GdocsRunner,
    config: DocHeaderSweepConfig,
    state_path: Path,
    created_docs_path: Path,
    now: datetime,
    send: Callable[[str, str], str | None],
    *,
    dry_run: bool,
) -> dict[str, Any]:
    """send(recipient, text) returns why it failed, or None. Each doc listed in reasons is tried again by the next run."""
    old_records = load_new_doc_records(state_path)
    tree = read_doc_tree(run, config)
    first_run = old_records is None
    records = dict(old_records or {})
    reasons = []
    authors = read_doc_authors(created_docs_path)
    time = now.astimezone(UTC).isoformat()
    in_pinfo = [doc_id for doc_id, doc in tree.docs.items() if doc.folder.split("/")[0] != TEMP_FOLDER]
    unseen = [doc_id for doc_id in in_pinfo if doc_id not in records]
    records |= dict.fromkeys(unseen, DONE if first_run else time)

    @cache
    def export_tab(doc_id: str, tab_id: str = "") -> dict[str, Any]:
        return run(["export", doc_id, "--pending-suggestions", "apply", *(["--tab", tab_id] if tab_id else [])])

    unchecked = {doc_id: parse_record(records[doc_id]) for doc_id in in_pinfo if records[doc_id] != DONE}
    due = [tree.docs[doc_id] for doc_id, (_, due_at) in unchecked.items() if now >= due_at]
    told = {doc.doc_id: unchecked[doc.doc_id][0] for doc in due if unchecked[doc.doc_id][0]}
    checked, by_recipient = 0, {}
    for doc in sorted(due, key=lambda doc: (doc.folder, doc.name)):
        try:
            problem = find_new_doc_problem(doc, tree, export_tab)
        except Exception as error:  # noqa: BLE001 - one unreadable doc must not stop the others; it is listed and the run exits 2
            reasons.append(f"Not checked: {doc.name} ({doc.doc_id}): {' '.join(str(error).split())}. The next run tries again.")
            continue
        checked += 1
        if not problem:
            records[doc.doc_id] = DONE
            continue
        author = told.get(doc.doc_id) or authors.get(doc.doc_id, "")
        recipient = author if author in config.named_agents and doc.doc_id not in told else LAST_RECIPIENT
        by_recipient.setdefault(recipient, []).append({**problem, "author": author, "to": recipient})

    def save_records() -> None:
        if not dry_run and records != old_records:
            try:
                write_file_atomically(state_path, json.dumps(records, indent=1, sort_keys=True) + "\n", 0o600)
            except OSError as error:
                reasons.append(f"Couldn't save {state_path}: {error}. The next run may repeat a message.")

    save_records()
    sent = False
    log_path = state_path.with_suffix(".alerts.jsonl")
    for recipient, problems in sorted(by_recipient.items()):
        if dry_run:
            break
        if failure := send(recipient, build_new_docs_message(problems, recipient, told)):
            reasons.append(f"The message to {recipient} about new docs may not have arrived: {failure}. The next run sends it again.")
            continue
        sent = True
        records |= {found["doc_id"]: DONE if recipient == LAST_RECIPIENT else f"told {recipient} {time}" for found in problems}
        save_records()  # after each message: starting several parked agents can take longer than the job may run
        try:
            with log_path.open("a", encoding="utf-8") as log:
                log.writelines(json.dumps({"time": time, **found}, ensure_ascii=False) + "\n" for found in problems)
        except OSError as error:
            reasons.append(f"Couldn't write {log_path}: {error}. The message was sent, so nothing else is lost.")
    return {
        "changed": sent or (dry_run and bool(by_recipient)),  # like the owners written: what was done, or in a dry run what would be
        "checked": checked,
        "waiting": len(unchecked) - len(due),
        "problems": [found for _, problems in sorted(by_recipient.items()) for found in problems],
        "reasons": reasons,
    }


if __name__ == "__main__":
    sys.stderr.write("new_doc_check: Run the package instead: uv run python -m nn.pinfo.docs_system.doc_header_sweep --apply --check_new_docs\n")
    sys.exit(2)
