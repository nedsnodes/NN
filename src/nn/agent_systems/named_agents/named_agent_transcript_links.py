"""Keep every session's transcript under a name that says when it started and whose it was.

Claude Code calls a transcript SESSION-ID.jsonl and deletes it after some weeks. So each start of a named agent gives every
transcript of an NN session that has no link yet a hard link in transcript_links_folder, such as
2026-12-26_0759__pinfo_manager__SESSION-ID.jsonl: the Pacific time of its first entry, the agent's name on that day and its
session ID. A chat whose title isn't a name, as in the desktop app, is named after its worktree. A link takes no space, follows the transcript while the session writes it, and outlives it.

It covers this machine's sessions and, on ned-box, the copies of the Mac's. A session can have two files: a changed copy of
the Mac's is a new file, and another project folder can hold a copy. The link leads to the one changed last.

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
from nn.agent_systems.named_agents.named_agent_session_record import was_started_by_program
from nn.common.transcript_read__common import read_worktree_name

# Claude Code's folders for ~/NN and ~/NN-worktrees, on ned-box and on the Mac. The user's other projects stay out.
NN_PROJECT_PATTERN = re.compile(r"-(home|Users)-[^-]+-NN(-worktrees(-.*)?)?")
AGENT_NAME_PATTERN = re.compile(r'"agentName":"([A-Za-z0-9_-]+)"')
TIMESTAMP_PATTERN = re.compile(r'"timestamp":"([^"]+)"')
# A transcript with no timestamp in its first lines has no entry yet. The agent's name can come much later.
TRANSCRIPT_HEAD_LINES = 60
UNNAMED = "unnamed"


def link_transcripts(folders: Iterable[Path], transcript_links_folder: Path) -> None:
    """Link each transcript in folders (as PROJECT/SESSION-ID.jsonl) that has no link yet; one with no time yet waits for the next start."""
    transcript_links_folder.mkdir(parents=True, exist_ok=True)
    links = {link.stem.rpartition("__")[2]: link for link in transcript_links_folder.glob("*__*.jsonl")}
    for folder in folders:
        for transcript in folder.glob("*/*.jsonl"):
            if not NN_PROJECT_PATTERN.fullmatch(transcript.parent.name):
                continue
            link = links.get(transcript.stem)
            if link and not needs_new_link(transcript, link):
                continue
            name = link.name if link and not is_unnamed(link) else build_transcript_link_name(transcript)
            if name and not (link and link.name == name and link.samefile(transcript)):
                if link:
                    link.unlink()
                links[transcript.stem] = transcript_links_folder / name
                os.link(transcript, links[transcript.stem])


def needs_new_link(transcript: Path, link: Path) -> bool:
    """Whether link was made before the transcript had its agent's name, or leads to an older file of the same session."""
    if link.samefile(transcript):
        return is_unnamed(link)
    return transcript.stat().st_mtime_ns > link.stat().st_mtime_ns


def is_unnamed(link: Path) -> bool:
    return f"__{UNNAMED}__" in link.name


def build_transcript_link_name(transcript: Path) -> str | None:
    """None if the transcript has no time yet."""
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        head = "".join(islice(lines, TRANSCRIPT_HEAD_LINES))
        started = TIMESTAMP_PATTERN.search(head)
        if not started:
            return None
        agent = AGENT_NAME_PATTERN.search(head) or next(filter(None, map(AGENT_NAME_PATTERN.search, lines)), None)
    time = datetime.fromisoformat(started.group(1)).astimezone(PACIFIC).strftime("%Y-%m-%d_%H%M")
    if agent:
        name = agent.group(1)
    else:  # a claude -p that an agent started in its worktree isn't a chat with that agent
        name = "" if was_started_by_program(transcript) else read_worktree_name(transcript.parent.name)
    return f"{time}__{name or UNNAMED}__{transcript.stem}.jsonl"


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
