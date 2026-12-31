"""The talk between the user and one agent, from all of the agent's transcripts, cut into the stretches that have ended."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.agent_systems.agent_memory.user_decision_check.user_decision_messages import list_turns_by_time
from nn.agent_systems.named_agents.named_agent_session_dialog import SessionDialog, keep_user_talk, read_session_dialog, read_typed_text
from nn.agent_systems.named_agents.named_agent_session_record import find_claude_project_folder, was_started_by_program
from nn.common.transcript_read__common import LAUNCH_OPENING, hide_secrets
from nn.pinfo.session_end_page_corrections.corrections__common import LEADER
from nn.pinfo.user_dialog_idea_check.dialog_ideas__common import refuse_direct_run

PAUSE = timedelta(minutes=10)
LONGEST = timedelta(minutes=60)
TURNS_BEFORE = 2
MAX_TURN_CHARACTERS = 20_000  # such as a pasted file


@dataclass(frozen=True)
class TalkTurn:
    time: datetime
    is_user: bool
    text: str
    session_id: str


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
        if turns_of_file := _read_turns(file, MAX_TURN_CHARACTERS):
            turns.update(turns_of_file)
        else:
            without_talk[str(file)] = changed_at[file]
    ready = cut_into_stretches(sorted((turn for turn in turns if turn.time > cursor), key=_by_time), now)
    if not ready:
        return []
    older = iter(transcripts[len(changed_since) :])
    while sum(turn.time <= cursor for turn in turns) < TURNS_BEFORE and (file := next(older, None)):  # as after a new session's start
        turns.update(_read_turns(file, MAX_TURN_CHARACTERS))
    talk = sorted(_drop_copies(turns), key=_by_time)
    return [Stretch(tuple([turn for turn in talk if _by_time(turn) < _by_time(stretch[0])][-TURNS_BEFORE:]), tuple(stretch)) for stretch in ready]


def cut_into_stretches(turns: list[TalkTurn], now: datetime) -> list[list[TalkTurn]]:
    """Those that have ended by now. What the agent says without an answer of the user's stays for later."""
    ended: list[list[TalkTurn]] = []
    current: list[TalkTurn] = []
    end: datetime | None = None  # none before the user's first message
    limit = now
    for turn in _drop_copies(turns):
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


def read_talk(transcripts: Iterable[Path]) -> list[TalkTurn]:
    """All turns of the transcripts, each with its whole text, oldest first. Raises OSError if a transcript can't be read."""
    return _drop_copies({turn for transcript in transcripts for turn in _read_turns(transcript)})


def _read_turns(transcript: Path, max_characters: int | None = None) -> list[TalkTurn]:
    if was_started_by_program(transcript):
        return []
    dialog = keep_user_talk(read_session_dialog(transcript))
    unread = [turn for turn in dialog.unread if turn.speaker == "USER" and read_typed_text(turn.text)]
    turns = []
    for sent, turn in list_turns_by_time(SessionDialog(dialog.turns, unread)):
        if sent and turn.speaker in ("USER", "AGENT"):
            is_user = turn.speaker == "USER"
            if is_user and LAUNCH_OPENING.match(turn.text):  # until 2026-12-10, a launch text didn't end as those of programs do now
                continue
            text = hide_secrets(read_typed_text(turn.text) if is_user else turn.text)[:max_characters]
            time = datetime.fromisoformat(sent)
            turns.append(TalkTurn(time if time.tzinfo else time.replace(tzinfo=UTC), is_user, text, transcript.stem))
    return turns


def _by_time(turn: TalkTurn) -> tuple[datetime, bool, str, str]:
    return turn.time, not turn.is_user, turn.text, turn.session_id  # the rest only so that equal times always sort alike


def _drop_copies(turns: list[TalkTurn] | set[TalkTurn]) -> list[TalkTurn]:
    """Without the second copy of a turn that stands in two transcripts, as after a fork."""
    return list({(turn.time, turn.is_user, turn.text): turn for turn in sorted(turns, key=_by_time, reverse=True)}.values())[::-1]


if __name__ == "__main__":
    refuse_direct_run()
