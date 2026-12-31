"""What changed_paragraphs_cold_read --doc takes from a Google Doc, and what it notes in the doc's cold_read_snapshot after the read.

The text is the one that nn-gdocs check_cold_read compares: plain, without the header, each cell of a table on a line of its own. nn-gdocs
read tells which of its lines are headings. It gives only the first tab, so a heading in another tab counts as an ordinary line.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_doc import CONTRACT_ENDING
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import MESSAGE_HEADING
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import FENCED_BLOCK_OR_LINE, HEADING_MARK, accepted_visible_text
from nn.pinfo.prose_review.nn_gdocs_check__common import MAX_WORDS_UNREAD, run_nn_gdocs_or_check
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

COLD_READ_SNAPSHOTS_FOLDER = Path(".local/state/nn-agents/cold_reads")  # in the home folder, like the next one
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")
FIELDS_OF_A_READ = (
    "read_at",
    "text",
    "changed_paragraphs_cold_read_at",
    "text_at_changed_paragraphs_cold_read",
)  # one differs once another read, or the fixes made from one, came in
WHOLE_READ_COMMAND = "uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read --doc {doc} --account {account} --doc_change_list_file CHANGES.json"
FULL_READ_BEFORE_USE_KINDS = ("__instructions", "__messages", "__path_scoped_rules", "__prompt", "__skills")  # prose_review__AA, step 2

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class DocChange:
    """A doc whose changed paragraphs are due for a read."""

    title: str
    text: str  # as check_cold_read gives it, and as the cold_read_snapshot keeps it
    old_text: str
    headings: frozenset[str]
    message_headings: frozenset[str]  # those of them that start a message, if the doc is a file of messages
    page_text: str  # as nn-gdocs read gives it, with table rows, and with every pending suggestion accepted
    header_before_rule: str | None  # what stands above its first horizontal rule, as nn-gdocs read gives it
    owner: str | None
    owner_problem: str | None  # why Drive didn't give the owner
    cold_read_snapshot_file: Path
    cold_read_snapshot: dict[str, Any]
    fetched_at: str
    revision_id: str | None

    def mark_headings(self, text: str) -> str:
        return "\n".join(f"## {line}" if line.strip() in self.headings else line for line in text.splitlines())


def is_changed_contract(title: str, check: dict[str, Any]) -> bool:
    """Whether a contract has changed by over 100 words of which no reader has seen more than MAX_WORDS_UNREAD. check: what check_cold_read gave.

    Such a doc gets the read of its changed paragraphs too, because contract_promise_checker looks only there. It stays due for a read of the whole page.
    """
    return title.endswith(CONTRACT_ENDING) and check["output_state"] == "changed" and (check.get("words_unread") or 0) > MAX_WORDS_UNREAD


def read_doc_change(doc: str, account: str, home: Path, runner: Runner) -> DocChange | dict[str, Any]:
    """The change to read, or the command's whole output if this doc needs no read of its changed paragraphs, or not only that."""

    def nn_gdocs(*arguments: str) -> dict[str, Any]:
        try:
            return run_nn_gdocs_or_check(arguments, account=account, nn_gdocs=home / NN_GDOCS, run=runner)
        except NnGdocsError as error:
            raise ValueError(str(error)) from error

    fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
    check = nn_gdocs("check_cold_read", doc, "--with_text")
    state = check["output_state"]
    if state in ("current", "exempt"):
        return {"output_state": state, "title": check["title"]}
    has_changed_promises = is_changed_contract(check["title"], check)
    if state in ("never", "changed") and not has_changed_promises:
        why = "It has had no cold read yet" if state == "never" else "More than 100 of its words have changed since its last read as a whole"
        # run_cold_read reads only the tab that a URL names, or else the first.
        command = WHOLE_READ_COMMAND.format(doc=shlex.quote(doc) if "tab=" in doc else check["doc_id"], account=account)
        command += " --full" if check["title"].endswith(FULL_READ_BEFORE_USE_KINDS) else ""
        reason = f"{check['title']} needs a read of the whole page. {why}, so a read of its changed paragraphs isn't enough. Use the cold-read skill. If the doc has several tabs, run its command once for each tab that needs a read, with the tab's URL after --doc. The command for this doc: {command}"
        return {"output_state": "whole_read_due", "title": check["title"], "reasons": [reason]}
    if state != "changed_a_little" and not has_changed_promises:
        raise ValueError(f"nn-gdocs check_cold_read says {state} for {doc}: {'; '.join(check.get('reasons') or []) or 'it gave no reason'}")
    cold_read_snapshot_file = home / COLD_READ_SNAPSHOTS_FOLDER / f"{check['doc_id']}.json"
    snapshot = json.loads(cold_read_snapshot_file.read_text(encoding="utf-8"))
    page = nn_gdocs("read", check["doc_id"], "--link_addresses", "--pending_suggestions", "mark")  # without the tab of a URL: the text is that of all tabs
    return DocChange(
        title=check["title"],
        text=check["text"],
        old_text=snapshot.get("text_at_changed_paragraphs_cold_read", snapshot["text"]),
        headings=find_headings(page),
        message_headings=find_headings(page, MESSAGE_HEADING),
        page_text=accept_suggestions(page["text"], None if page.get("suggestions") is None else [suggestion["text"] for suggestion in page["suggestions"]]),
        header_before_rule=page.get("header_before_first_hr"),
        owner=page.get("owner"),
        owner_problem=page.get("drive_values_error"),
        cold_read_snapshot_file=cold_read_snapshot_file,
        cold_read_snapshot=snapshot,
        fetched_at=fetched_at,
        revision_id=check.get("revision_id"),
    )


def find_headings(page: dict[str, Any], mark: str = "") -> frozenset[str]:
    """The headings in what nn-gdocs read gave, as they stand in check_cold_read's text. mark: only those that start with it, such as "## "."""
    # A code block that Google itself makes has no fence in the text; read gives its place instead.
    code_blocks = page.get("code_blocks") or []
    parts = [part for part in FENCED_BLOCK_OR_LINE.finditer(page["text"]) if not any(start <= part.start() < end for start, end in code_blocks)]
    lines = [part[0] for part in parts if HEADING_MARK.match(part[0]) and part[0].startswith(mark)]
    shown, _ = accepted_visible_text("\n".join(lines), page.get("suggestions"))
    return frozenset(heading for line in shown.splitlines() if (heading := line.strip()))


def note_changed_paragraphs_cold_read(change: DocChange) -> str | None:
    """Note in the cold_read_snapshot that a reader has seen the doc's text. Return a warning if that failed."""
    try:
        snapshot = json.loads(change.cold_read_snapshot_file.read_text(encoding="utf-8"))
        if any(snapshot.get(name) != change.cold_read_snapshot.get(name) for name in FIELDS_OF_A_READ):
            return None  # its text is at least as new as ours
        snapshot.pop("changed_paragraphs_cold_read_fixes_included", None)
        snapshot |= {
            "text_at_changed_paragraphs_cold_read": change.text,
            "changed_paragraphs_cold_read_at": change.fetched_at,
            "changed_paragraphs_cold_read_session_id": os.environ.get("CLAUDE_CODE_SESSION_ID"),
        }
        write_file_atomically(change.cold_read_snapshot_file, json.dumps(snapshot, indent=1, ensure_ascii=False) + "\n", 0o600)
    except (OSError, ValueError) as error:
        return f"{change.cold_read_snapshot_file} couldn't be updated: {error}. The findings are complete, but nn-gdocs check_cold_read will ask for this read again."
    return None


if __name__ == "__main__":
    print("changed_paragraphs_cold_read: run it as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
