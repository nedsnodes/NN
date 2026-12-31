"""The talk between the user and one agent, from all of the agent's transcripts, cut into the stretches that have ended."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_record import find_claude_project_folder
from nn.pinfo.session_end_page_corrections.corrections__common import LEADER
from nn.pinfo.user_dialog_idea_check.dialog_ideas__common import refuse_direct_run
from nn.pinfo.user_talk__common import TalkTurn, by_time, drop_copies, read_turns

PAUSE = timedelta(minutes=10)
LONGEST = timedelta(minutes=60)
TURNS_BEFORE = 2
MAX_TURN_CHARACTERS = 20_000  # such as a pasted file


@dataclass(frozen=True)
class Stretch:
    before: tuple[TalkTurn, ...]  # the last turns of the talk before it
    turns: tuple[TalkTurn, ...]

    @property
    def session_id(self) -> str:
        return next(turn.session_id for turn in self.turns if turn.is_user)


def find_ready_stretches(home: Path, agent: str, cursor: datetime, now: datetime, without_talk: dict[str, float]) -> list[Stretch]:
    """The stretches after the cursor that have ended, oldest first. Raises OSError if a transcript can't be read.

    without_talk: by its path, when a transcript in which the user said nothing was last changed. Most are such, and each run would read them all
    again. Those that this call finds are added."""
    changed_at = {file: file.stat().st_mtime for file in _list_transcripts(home, agent)}
    transcripts = sorted((file for file, time in changed_at.items() if without_talk.get(str(file)) != time), key=changed_at.__getitem__, reverse=True)
    changed_since = [file for file in transcripts if changed_at[file] >= cursor.timestamp()]
    turns: set[TalkTurn] = set()
    for file in changed_since:
        if turns_of_file := read_turns(file, MAX_TURN_CHARACTERS):
            turns.update(turns_of_file)
        else:
            without_talk[str(file)] = changed_at[file]
    ready = cut_into_stretches(sorted((turn for turn in turns if turn.time > cursor), key=by_time), now)
    if not ready:
        return []
    older = iter(transcripts[len(changed_since) :])
    while sum(turn.time <= cursor for turn in turns) < TURNS_BEFORE and (file := next(older, None)):  # as after a new session's start
        turns.update(read_turns(file, MAX_TURN_CHARACTERS))
    talk = sorted(drop_copies(turns), key=by_time)
    return [Stretch(tuple([turn for turn in talk if by_time(turn) < by_time(stretch[0])][-TURNS_BEFORE:]), tuple(stretch)) for stretch in ready]


def cut_into_stretches(turns: list[TalkTurn], now: datetime) -> list[list[TalkTurn]]:
    """Those that have ended by now. What the agent says without an answer of the user's stays for later."""
    ended: list[list[TalkTurn]] = []
    current: list[TalkTurn] = []
    end: datetime | None = None  # none before the user's first message
    limit = now
    for turn in drop_copies(turns):
        if end and turn.time >= end:
            ended.append(current)
            current, end = [], None
        current.append(turn)
        if turn.is_user:
            limit = limit if end else turn.time + LONGEST
            end = min(turn.time + PAUSE, limit)
    if end and now >= end:
        ended.append(current)
    return ended


def _list_transcripts(home: Path, agent: str) -> list[Path]:
    if agent == LEADER:  # it runs on the Mac, which copies its transcripts here
        folders = list((home / ".local/state/nn-agents/mac-transcripts").glob(f"*-NN-worktrees-{LEADER}"))
    else:
        folders = [find_claude_project_folder(home / ".claude/projects", home / "NN-worktrees" / agent)]
    return [file for folder in folders for file in folder.glob("*.jsonl")]


if __name__ == "__main__":
    refuse_direct_run()
