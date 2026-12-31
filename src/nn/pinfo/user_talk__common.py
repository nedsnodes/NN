"""What the programs that read the user's talks with agents share: the turns of a talk, whether a turn holds a quote, and a mini-agent's answer."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.agent_systems.agent_memory.user_decision_check.user_decision_messages import list_turns_by_time
from nn.agent_systems.named_agents.named_agent_session_dialog import SessionDialog, keep_user_talk, read_session_dialog, read_typed_text
from nn.agent_systems.named_agents.named_agent_session_record import was_started_by_program
from nn.common.transcript_read__common import LAUNCH_OPENING, hide_secrets
from nn.pinfo.docs_system.citation_check.quote_match import find_quote

LEFT_OUT_WORDS = re.compile(r"\[?(?:\.\.\.|…)\]?")
ENDS_OF_PART = re.compile(r"\A(?:[\s,]|\.(?!\d))+|[\s.,]+\Z")  # but not the point of .5


@dataclass(frozen=True)
class TalkTurn:
    time: datetime
    is_user: bool
    text: str
    session_id: str


def read_talk(transcripts: Iterable[Path]) -> list[TalkTurn]:
    """All turns of the transcripts, each with its whole text, oldest first. Raises OSError if a transcript can't be read."""
    return drop_copies({turn for transcript in transcripts for turn in read_turns(transcript)})


def read_turns(transcript: Path, max_characters: int | None = None) -> list[TalkTurn]:
    if was_started_by_program(transcript):
        return []
    whole = read_session_dialog(transcript)
    # Until 2026-12-10, a launch text didn't end as those of programs do now, so it counts as the user's.
    turns_typed = [turn for turn in whole.turns if not (turn.speaker == "USER" and LAUNCH_OPENING.match(turn.text))]
    dialog = keep_user_talk(replace(whole, turns=turns_typed))
    unread = [turn for turn in dialog.unread if turn.speaker == "USER" and read_typed_text(turn.text)]
    turns = []
    for sent, turn in list_turns_by_time(SessionDialog(dialog.turns, unread)):
        if sent and turn.speaker in ("USER", "AGENT"):
            is_user = turn.speaker == "USER"
            text = hide_secrets(read_typed_text(turn.text) if is_user else turn.text)[:max_characters]
            time = datetime.fromisoformat(sent)
            turns.append(TalkTurn(time if time.tzinfo else time.replace(tzinfo=UTC), is_user, text, transcript.stem))
    return turns


def by_time(turn: TalkTurn) -> tuple[datetime, bool, str, str]:
    return turn.time, not turn.is_user, turn.text, turn.session_id  # the rest only so that equal times always sort alike


def drop_copies(turns: list[TalkTurn] | set[TalkTurn]) -> list[TalkTurn]:
    """Without the second copy of a turn that stands in two transcripts, as after a fork."""
    return list({(turn.time, turn.is_user, turn.text): turn for turn in sorted(turns, key=by_time, reverse=True)}.values())[::-1]


def holds_quote(text: str, quote: str) -> bool:
    """Dots stand for words left out: the parts between them must be in the text, in their order."""
    parts = [part for piece in LEFT_OUT_WORDS.split(quote) if (part := ENDS_OF_PART.sub("", piece))]
    end = 0
    for part in parts:
        ends = [there[1] for there in find_quote(part, text, is_prose=True) if there[0] >= end]
        if not ends:
            return False
        end = min(ends)
    return bool(parts)


def read_last_object(text: str, names: Collection[str]) -> dict[str, Any] | None:
    """The last JSON object in the text that has one of these fields: sentences, also with braces, can stand around it."""
    found, start = None, text.find("{")
    while start != -1:
        try:
            value, end = json.JSONDecoder().raw_decode(text, start)
        except ValueError:
            end = start + 1
        else:
            if any(name in value for name in names):
                found = value
        start = text.find("{", end)
    return found


if __name__ == "__main__":
    sys.stderr.write("user_talk__common isn't a command: user_decision_ask and user_dialog_idea_check use it\n")
    sys.exit(2)
