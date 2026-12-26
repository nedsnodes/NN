"""Tell pia_manager about new Google Docs that aren't properly in the PIA. It changes no doc.

A new doc has one of three problems: its header has no Parent, the Parent isn't the page that compare_parent accepts, or the parent page doesn't
link to the doc. Handoffs, instructions and prompts need no link back (PIA__runbook, "What Is on a Subsystem's Page").
Both pages are read as an export with the pending suggestions accepted, because only an export shows a link made as a smart chip.

Drive's list has no creation time, so "new" means that no earlier run listed the doc. The state file keeps, per doc, the time it was
first listed, or DONE once it has been checked. The first run records every doc as DONE, so older docs are never reported.
A doc is checked WAIT after it was first listed, since its author may still be writing it, and only once.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import chain
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_github_app import write_file_atomically
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep import (
    SPECIAL_SUBTYPES,
    Doc,
    DocHeaderSweepConfig,
    DocHeaderSweepError,
    DocTree,
    GdocsRunner,
    compare_parent,
    parse_doc_header,
    read_doc_tree,
)
from nn.PIA.prose_info.docs_export.docs_export import DOC_URL_RE, GOOGLE_REDIRECT_RE, INLINE_LINK_RE, unwrap_google_redirect

WAIT = timedelta(minutes=30)
DONE = "done"
# An escaped character, or inline code; its delimiters are longer when the code holds backquotes. An export writes a code block as
# inline code too, line by line, and escapes typed backquotes, so it never has a fenced block.
_ESCAPE_OR_CODE_RE = re.compile(r"\\(?P<escaped>.)|(?<!`)(?P<ticks>`+)(?!`)[^\n]+?(?<!`)(?P=ticks)(?!`)")


def load_new_doc_records(state_path: Path) -> dict[str, str] | None:
    """None before the first run. A damaged file stops the check, since starting over would miss the docs that were waiting."""
    try:
        records = json.loads(state_path.read_text(encoding="utf-8"))
        for value in records.values():
            if value != DONE:
                datetime.fromisoformat(value)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise DocHeaderSweepError(
            f"can't read the state file {state_path}: {error}. No new doc was checked. Restore access to it, and keep the file."
        ) from error
    except (ValueError, TypeError, AttributeError) as error:
        raise DocHeaderSweepError(
            f"can't use the state file {state_path}: {error}. No new doc was checked. prose_info_manager: repair it; or delete it, and the next run "
            "counts every doc as old."
        ) from error
    return records


def keep_only_real_links(markdown: str) -> str:
    """Without the brackets that are code, or that the export escaped: such text reads like a Markdown link, but can't be clicked."""

    def drop_brackets(match: re.Match[str]) -> str:
        if match["escaped"]:
            return "" if match["escaped"] in "[]" else match[0]
        return re.sub(r"[\[\]]", "", match[0])

    return GOOGLE_REDIRECT_RE.sub(lambda redirect: unwrap_google_redirect(redirect[0]), _ESCAPE_OR_CODE_RE.sub(drop_brackets, markdown))


def find_linked_doc_ids(markdown: str) -> set[str]:
    addresses = (link[2] for link in INLINE_LINK_RE.finditer(keep_only_real_links(markdown)))
    return {found[1] for address in addresses if (found := DOC_URL_RE.match(address))}


def find_new_doc_problem(doc: Doc, tree: DocTree, export_tab: Callable[..., dict[str, Any]]) -> dict[str, str] | None:
    """What keeps the doc from being in the PIA, and the parent page it should have; or None."""
    header = parse_doc_header(keep_only_real_links(export_tab(doc.doc_id)["markdown"]))
    parent = tree.docs.get(header.parent_id)
    difference = compare_parent(doc, header, tree)
    # In a "decide", the parent may be right: as the tool's own best guess, or because the folder has no clear page to compare with.
    if difference and not (difference["kind"] == "decide" and parent and parent != doc and difference["best_guess"] in ("", header.parent_title)):
        expected = difference.get("should_be") or difference["best_guess"]
        missing = f"its Parent is {header.parent_title}, which is wrong or isn't a link" if header.parent_title else "its header has no Parent"
    elif parent and doc.subtype not in SPECIAL_SUBTYPES:
        first_tab = export_tab(parent.doc_id)
        other_tabs = (export_tab(parent.doc_id, tab["tab_id"]) for tab in first_tab.get("skipped_tabs") or [])
        if any(doc.doc_id in find_linked_doc_ids(tab["markdown"]) for tab in chain([first_tab], other_tabs)):
            return None
        expected, missing = parent.name, "its parent page doesn't link to it"
    else:
        return None
    return {"doc": doc.name, "doc_id": doc.doc_id, "owner": header.owner, "missing": missing, "expected_parent": expected}


def build_new_docs_message(problems: list[dict[str, str]]) -> str:
    lines = [
        f"- [{re.sub(r'([][])', r'\\\1', found['doc'])}](https://docs.google.com/document/d/{found['doc_id']}/edit) (Owner: {found['owner'] or 'none'}): {found['missing']}. "
        f"Parent page: {found['expected_parent'] or 'unclear from its folder'}."
        for found in problems
    ]
    return "\n".join(
        [
            "These new Google Docs aren't properly in the PIA. Please get each one fixed; each is reported only once.",
            "",
            *lines,
            "",
            'The rule is in PIA__runbook, "What Is on a Subsystem\'s Page". If a doc is listed by mistake, tell prose_info_manager.',
        ]
    )


def check_new_docs(
    run: GdocsRunner, config: DocHeaderSweepConfig, state_path: Path, now: datetime, send: Callable[[str], str | None], *, dry_run: bool
) -> dict[str, Any]:
    """send delivers the message and returns why it failed, or None. Each doc listed in reasons is tried again by the next run."""
    old_records = load_new_doc_records(state_path)
    tree = read_doc_tree(run, config)
    first_run = old_records is None
    records = dict(old_records or {})
    unseen = [doc_id for doc_id in tree.docs if doc_id not in records]
    reasons = []
    records |= dict.fromkeys(unseen, DONE if first_run else now.astimezone(UTC).isoformat())

    @cache
    def export_tab(doc_id: str, tab_id: str = "") -> dict[str, Any]:
        return run(["export", doc_id, "--pending-suggestions", "apply", *(["--tab", tab_id] if tab_id else [])])

    unchecked = [doc for doc_id, doc in tree.docs.items() if records[doc_id] != DONE]
    due = [doc for doc in unchecked if now - datetime.fromisoformat(records[doc.doc_id]) >= WAIT]
    checked, problems = [], []
    for doc in sorted(due, key=lambda doc: (doc.folder, doc.name)):
        try:
            problem = find_new_doc_problem(doc, tree, export_tab)
        except Exception as error:  # noqa: BLE001 - one unreadable doc must not stop the others; it is listed and the run exits 2
            reasons.append(f"Not checked: {doc.name} ({doc.doc_id}): {' '.join(str(error).split())}. The next run tries again.")
            continue
        checked.append(doc.doc_id)
        if problem:
            problems.append(problem)

    failure = send(build_new_docs_message(problems)) if problems and not dry_run else None
    if failure:
        reasons.append(f"The message about new docs may not have arrived: {failure}. The next run sends it again.")
    reported = {found["doc_id"] for found in problems}
    records |= {doc_id: DONE for doc_id in checked if not (failure and doc_id in reported)}
    if not dry_run and records != old_records:
        try:
            write_file_atomically(state_path, json.dumps(records, indent=1, sort_keys=True) + "\n", 0o600)
        except OSError as error:
            reasons.append(f"Couldn't save {state_path}: {error}. The next run may repeat the message.")
    if not dry_run and problems and not failure:
        log_path = state_path.with_suffix(".alerts.jsonl")
        try:
            with log_path.open("a", encoding="utf-8") as log:
                log.writelines(json.dumps({"time": now.astimezone(UTC).isoformat(), **found}, ensure_ascii=False) + "\n" for found in problems)
        except OSError as error:
            reasons.append(f"Couldn't write {log_path}: {error}. The message was sent, so nothing else is lost.")
    # Like the header writes: what was done, or in a dry run what would be.
    return {"changed": bool(problems) and not failure, "checked": len(checked), "waiting": len(unchecked) - len(due), "problems": problems, "reasons": reasons}


if __name__ == "__main__":
    sys.stderr.write("new_doc_check: Run the package instead: uv run python -m nn.PIA.prose_info.doc_header_sweep --apply --field last_edit --check_new_docs\n")
    sys.exit(2)
