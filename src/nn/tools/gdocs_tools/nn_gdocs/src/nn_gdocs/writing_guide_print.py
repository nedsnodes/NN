"""Print the guide for writing a kind of page, once a session, when the read command first reads such a page: a trial in half of the sessions.

tools__contract, section 8, "read: a writing guide on stderr", says which reads count. While the trial runs, the kinds, the draws and the log
change only with prose_review_system_manager's word. A new kind of page is one line in GUIDES.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from nn_gdocs import log_unusual_event


class Guide(NamedTuple):
    file: str  # below ~/NN
    draw: str  # which of DRAWS decides whether a session gets it


_NN_GDOCS_GUIDES = "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/writing_guides"
# By the end of the page's title.
GUIDES = {
    "__contract": Guide("src/nn/test_systems/docs/contract_writing__runbook.md", "contract_guide"),
    "__HLD": Guide(f"{_NN_GDOCS_GUIDES}/HLD_writing_rules__prompt.md", "page_rules"),
    "__AA": Guide(f"{_NN_GDOCS_GUIDES}/AA_writing_rules__prompt.md", "page_rules"),
    "__runbook": Guide(f"{_NN_GDOCS_GUIDES}/runbook_writing_rules__prompt.md", "page_rules"),
}
DRAWS = {"contract_guide": "", "page_rules": "page_rules"}  # the word that each draw's hash takes besides the session's ID
LOG = ".local/state/NN_logs/tools/writing_guide_prints.jsonl"  # below HOME
_RELATIVE_LINK_RE = re.compile(r"\]\((?!https?://|#)")


def _is_read_by_an_agent_of_the_trial(args: argparse.Namespace) -> bool:
    """Whether the read counts: not one by a program, or by an agent that never writes such pages."""
    if not os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("NN_AGENT_NAME", "").endswith(("_coder", "_test_manager")):
        return False
    if args.link_addresses or args.include_closed or args.pending_suggestions == "apply":
        return False
    with contextlib.suppress(OSError, ValueError):  # a stderr that is no file isn't /dev/null either
        return not os.path.samestat(os.fstat(sys.stderr.fileno()), os.stat(os.devnull))
    return True


def _text_to_print(kind: str) -> str | None:
    """The whole guide below a line that says what it is, or None if the guide can't be read."""
    path = Path.home() / "NN" / GUIDES[kind].file
    try:
        guide = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        log_unusual_event("23137c9e98e460f1238eda2453323984", "file_unusable", "The writing guide to print can't be read", error)
        return None
    links = " Its links start from that file's folder." if _RELATIVE_LINK_RE.search(guide) else ""
    return (
        f"nn-gdocs: below is the guide for writing a page whose title ends in {kind}, from {path}. "
        f"Follow it if you change such a page. If you only read, ignore it.{links}\n{guide}"
    )


def _take_first_read(kind: str, document_id: str) -> str | None:
    """Log the session's first read of a page of this kind, and return what to print for it. None after an earlier read, or in the half without guides."""
    session = os.environ["CLAUDE_CODE_SESSION_ID"]
    draw = GUIDES[kind].draw
    path = Path.home() / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600), "r+", encoding="utf-8") as log:
        fcntl.flock(log, fcntl.LOCK_EX)  # two reads of one session at the same moment
        if any((line["session_id"], line["kind"]) == (session, kind) for line in map(json.loads, log)):
            return None
        gets_guide = hashlib.sha256((session + DRAWS[draw]).encode()).digest()[0] % 2 == 0
        text = _text_to_print(kind) if gets_guide else None
        entry = {
            "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "session_id": session,
            "agent": os.environ.get("NN_AGENT_NAME", ""),
            "kind": kind,
            "draw": draw,
            "document_id": document_id,
            "half": "guide" if gets_guide else "no_guide",
            "printed": text is not None,
        }
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return text


def print_writing_guide(args: argparse.Namespace, read: dict[str, Any]) -> None:
    """After the result of the read command: print the guide for the page's kind on stderr, if this read is due one. It never makes the read fail."""
    title = str(read["title"]).rstrip()
    kind = next((kind for kind in GUIDES if title.endswith(kind)), None)
    if not kind or not _is_read_by_an_agent_of_the_trial(args):
        return
    with contextlib.suppress(Exception):
        sys.stdout.flush()  # where both go to one place, the result comes first
        if text := _take_first_read(kind, str(read["document_id"])):
            print(text, file=sys.stderr)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs read --help\n")
    sys.exit(2)
