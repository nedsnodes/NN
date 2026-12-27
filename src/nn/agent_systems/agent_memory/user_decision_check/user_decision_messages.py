"""What the user typed in an agent's chat, for user_decision_check.

It is a helper of user_decision_check, not a command.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import accumulate
from operator import itemgetter
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_dialog import read_session_dialog
from nn.agent_systems.named_agents.named_agent_session_record import was_started_by_program
from nn.operations.maintenance.transcript_sweep.transcript_sweep import redact

# After a shorter message, the user may still be answering the agent's last long one.
LONG_AGENT_TEXT_CHARACTERS = 400
LEADING_REMINDERS_PATTERN = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", re.DOTALL)
IMAGE_MARKER_PATTERN = re.compile(r"\[image\]|\[Image #\d+\]")  # read_session_dialog's own, and Claude Code's
SLASH_COMMAND_PATTERN = re.compile(r"/[\w:-]+")
PRIVATE_KEY_PATTERN = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [^\n]*?-----|\Z)", re.DOTALL)
# After a label, all goes up to the end of the first string with a letter or digit, so that no marks before a password can save it.
# The bare word "token" is no label, because decisions use it.
LABELED_SECRET_PATTERN = re.compile(
    r"""(
        (?P<marks>[*_]{0,3})(?:password|passwd|pwd)["'*_`]*\s*[:=](?P=marks)\s*  # the marks: **Password:** VALUE
        | \bbearer["'*_`]*[:=]?["'*_`]*\s+
    )
    (?:(?:```|~~~)[\w+.-]*[ \t]*\n\s*)?  # the line that opens a code block may name a language
    (?:(?:[^\w\s]|_)+\s+)*
    \S+""",
    re.IGNORECASE | re.VERBOSE,
)
NOT_TYPED_OPENINGS = ("<agent-message", "Another Claude session sent a message:\n<agent-message", "[Request interrupted")


@dataclass(frozen=True)
class UserMessage:
    text: str
    timestamp: str  # as the transcript has it
    session_id: str
    agent_texts: tuple[str, ...]  # what the agent wrote just before it

    @property
    def sent(self) -> datetime:
        return datetime.fromisoformat(self.timestamp)

    @property
    def characters(self) -> int:
        return len(self.text) + sum(map(len, self.agent_texts))


def read_typed_text(text: str) -> str:
    """What the user typed of a USER turn's text: "" for only images or a slash command without arguments, and for a subagent's report or an interruption, which Claude Code also records as the user's."""
    if text.startswith(NOT_TYPED_OPENINGS):
        return ""
    typed = LEADING_REMINDERS_PATTERN.sub("", text).strip()  # the desktop app puts these in front of what the user types
    return "" if not IMAGE_MARKER_PATTERN.sub("", typed).strip() or SLASH_COMMAND_PATTERN.fullmatch(typed) else typed


def blank_secrets(text: str) -> str:
    """The text without tokens, private keys and labeled passwords, because it goes to a mini-agent, a log and maybe another agent."""
    return redact(LABELED_SECRET_PATTERN.sub(r"\1[REDACTED]", PRIVATE_KEY_PATTERN.sub("[REDACTED]", text)))


def read_user_messages(transcript: Path) -> list[UserMessage]:
    """The user's messages in the transcript, oldest first, also those that the session never read."""
    dialog = read_session_dialog(transcript)
    messages = []
    last_text: str | None = None
    last_long_text: str | None = None
    # A message that the user sends while the agent works stands in the transcript after texts that the agent wrote later, so
    # go by the time. A turn without one gets the time of the turn before it.
    times = accumulate((turn.timestamp for turn in dialog.turns), lambda before, time: time or before)
    timed = [*zip(times, dialog.turns, strict=True), *((turn.timestamp, turn) for turn in dialog.unread)]
    for _, turn in sorted(timed, key=itemgetter(0)):
        if turn.speaker == "AGENT":
            last_text = turn.text
            if len(turn.text) >= LONG_AGENT_TEXT_CHARACTERS:
                last_long_text = turn.text
        elif turn.speaker == "USER" and turn.timestamp and (typed := read_typed_text(turn.text)):
            before = dict.fromkeys(text for text in (last_long_text, last_text) if text)
            messages.append(UserMessage(blank_secrets(typed), turn.timestamp, transcript.stem, tuple(map(blank_secrets, before))))
    return messages


def find_new_user_messages(transcripts: Sequence[Path], after: datetime, until: datetime) -> tuple[list[UserMessage], list[str]]:
    """The messages that the user sent after one moment and up to another, oldest first, and a problem for each transcript that can't be read.

    Sessions that a program started are left out. A message that stands in two transcripts, as after a fork, counts once."""
    found: dict[tuple[str, str], UserMessage] = {}
    problems = []
    for transcript in transcripts:
        try:
            messages = [] if was_started_by_program(transcript) else read_user_messages(transcript)
        except OSError as error:
            problems.append(f"the transcript {transcript} can't be read: {error}")
            continue
        for message in messages:
            if after < message.sent <= until:
                found.setdefault((message.timestamp, message.text), message)
    return sorted(found.values(), key=lambda message: message.sent), problems


if __name__ == "__main__":
    print("user_decision_messages is a helper; run: uv run --project ~/NN python -m nn.agent_systems.agent_memory.user_decision_check", file=sys.stderr)
    sys.exit(2)
