"""Keep every session's record under a name that says when it started and whose it was.

Claude Code calls a record SESSION-ID.jsonl and deletes it after some weeks. So each start of a named agent gives every
record of an NN session that has no second name yet a hard link in session_records_folder, such as
2026-12-26_0759__pia_manager__843963c1.jsonl: the Pacific time of its first entry, the agent's name on that day and the
start of its session ID. A link takes no space, follows the record while the session writes it, and outlives it.

It covers this machine's sessions and, on ned-box, the copies of the Mac's. A changed copy is a new file, so it is linked anew.

It is a helper of named_agent_start, not a command.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable
from datetime import datetime
from itertools import islice
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC

NN_PROJECT_PATTERN = "-*-NN*"  # Claude Code's folders for ~/NN and the worktrees below ~/NN-worktrees
AGENT_NAME_PATTERN = re.compile(r'"agentName":"([A-Za-z0-9_-]+)"')
TIMESTAMP_PATTERN = re.compile(r'"timestamp":"([^"]+)"')
# The name and the first time come in a record's first lines.
RECORD_HEAD_LINES = 60
SESSION_ID_START_LENGTH = 8


def link_session_records(folders: Iterable[Path], session_records_folder: Path) -> None:
    """Link each record in folders (as PROJECT/SESSION-ID.jsonl) that has only one name; one with no time yet waits for the next start."""
    session_records_folder.mkdir(parents=True, exist_ok=True)
    for folder in folders:
        for record in folder.glob(f"{NN_PROJECT_PATTERN}/*.jsonl"):
            if record.stat().st_nlink > 1:
                continue
            name = build_session_record_name(record)
            if name:
                # An earlier copy of the record may have had no agent name yet, so its link is found by the session ID.
                for old_link in list(session_records_folder.glob(f"*__{record.stem[:SESSION_ID_START_LENGTH]}.jsonl")):
                    old_link.unlink()
                os.link(record, session_records_folder / name)


def build_session_record_name(record: Path) -> str | None:
    with record.open(encoding="utf-8", errors="replace") as lines:
        head = "".join(islice(lines, RECORD_HEAD_LINES))
    started, agent = TIMESTAMP_PATTERN.search(head), AGENT_NAME_PATTERN.search(head)
    if not started:
        return None
    time = datetime.fromisoformat(started.group(1)).astimezone(PACIFIC).strftime("%Y-%m-%d_%H%M")
    return f"{time}__{agent.group(1) if agent else 'unnamed'}__{record.stem[:SESSION_ID_START_LENGTH]}.jsonl"


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
