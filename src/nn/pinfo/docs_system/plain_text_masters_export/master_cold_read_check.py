"""Say whether a plain-text master has text that no cold read has covered, and which command reads it.

nn-gdocs check_cold_read decides, with one exception: a read that this session made covers the fixes made from it. The Stop hook
cold_read_linked_docs_hook puts them into the cold_read_snapshot, but only when the agent ends its reply, and an agent usually reads, fixes
and exports in one turn. The caller doesn't ask about a master whose present text has a full read on record in Drive.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from nn.common.nn_gdocs_run__common import NnGdocsError, Runner
from nn.pinfo.prose_review.cold_read.cold_read_linked_docs_hook import CHANGED_PARAGRAPHS_COMMAND, reads_without_their_fixes
from nn.pinfo.prose_review.nn_gdocs_check__common import DUE_STATES, run_nn_gdocs_or_check

_WHOLE_READ_COMMAND = (
    "uv run --project ~/NN python -m nn.pinfo.prose_review.cold_read.run_cold_read --doc {doc_id} --account claude --full --doc_change_list_file CHANGES.json"
)


class ColdReadUnknownError(RuntimeError):
    """check_cold_read gave no answer; the message says why."""


def _is_read_by_this_session(doc_id: str, cold_read_snapshots_folder: Path) -> bool:
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session_id:
        return False
    try:
        snapshot = json.loads((cold_read_snapshots_folder / f"{doc_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):  # most often there is none, because nobody has read the doc
        return False
    return any(reads_without_their_fixes(snapshot, session_id))


def find_needed_cold_read(doc_id: str, *, account: str, nn_gdocs: Path, cold_read_snapshots_folder: Path, run: Runner = subprocess.run) -> str | None:
    """What to run for the cold read that the master needs before it is exported, or None if it needs none."""
    try:
        answer = run_nn_gdocs_or_check(["check_cold_read", doc_id], account=account, nn_gdocs=nn_gdocs, run=run)
    except NnGdocsError as error:
        raise ColdReadUnknownError(str(error)) from error
    state = answer.get("output_state")
    if state in ("current", "exempt"):
        return None
    if state not in DUE_STATES:
        raise ColdReadUnknownError(f"it answered {state}: {'; '.join(answer.get('reasons') or []) or 'it gave no reason'}")
    if _is_read_by_this_session(doc_id, cold_read_snapshots_folder):
        return None
    if state == "changed_a_little":
        return f"{CHANGED_PARAGRAPHS_COMMAND} {doc_id}"
    return f"{_WHOLE_READ_COMMAND.format(doc_id=doc_id)} (CHANGES.json stands for a new file in a folder that Git ignores, such as temp/)"


if __name__ == "__main__":
    sys.stderr.write("plain_text_masters_export: Run the package instead: uv run python -m nn.pinfo.docs_system.plain_text_masters_export\n")
    sys.exit(2)
