"""What was said in a named agent's session, for its next session to read before it starts work, or for the agent itself after a compaction.

At each start of a new session, named_agent_start writes it to ~/.local/state/nn-agents/NAME/previous_dialog.md,
and the new session's first prompt tells it to read that file (named_agent_session_handoff_note.py). A program writes the file, so the retiring agent doesn't choose what its successor sees.

read_session_dialog reads the whole dialog, word for word: what the user typed, what the agent wrote, messages from other agents and the agent's
SendMessage texts. Queued messages that the old session never read come last. It leaves out tool calls and results,
thinking, subagents, task notifications, skill texts, compaction summaries, launch prompts and other lines that a program typed or that the desktop app put in.
It also leaves out messages that could wait (waiting_messages__common.py), because no record of the transcript holds those that the agent sent.

The file holds only the talk between the user and the agent (keep_user_talk), because the messages between agents distract the new session from what
the user wants; named_agent_last_agent_messages.py writes the beginnings of the newest of those to a file of their own. If the old session left a note and there is no such
talk, there is no file. If it left no note, there is always a file, with the whole dialog and the messages that could wait. Of a long dialog, the oldest
messages are left out.

After a compaction, named_agent_standing_text_hook has the talk with the user of the agent's own session written to NAME/talk_with_user.md
(write_talk_with_user).

It is a helper of named_agent_start and of that hook, not a command.
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from heapq import merge
from itertools import accumulate, pairwise
from operator import attrgetter, itemgetter
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.transcript_read__common import PROGRAM_TEXT_ENDING, SUBAGENT_REPORT_OPENING, was_put_in_by_app

PACIFIC = ZoneInfo("America/Los_Angeles")
PREVIOUS_DIALOG_MAX_CHARACTERS = 200_000
TALK_FILE_MAX_CHARACTERS = 50_000  # one call of the Read tool shows that much
PEER_MESSAGE_PATTERN = re.compile(r"<cross-session-message([^>]*)>\n?(.*?)\n?</cross-session-message>", re.DOTALL)
SLASH_COMMAND_PATTERN = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
SLASH_COMMAND_ARGUMENTS_PATTERN = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
# Openings of text that Claude Code, not the user, puts into a user record or the message queue. SUBAGENT_REPORT_OPENING is one more.
INJECTED_TEXT_OPENINGS = (
    "<task-notification",
    "<system-reminder>",
    "<local-command-",
    "<bash-stdout>",
    "<bash-stderr>",
    "Base directory for this skill:",
    "[Cross-session ",  # delivery and idle notices
)
LEADING_REMINDERS_PATTERN = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)+", re.DOTALL)
IMAGE_MARKER_PATTERN = re.compile(r"\[image\]|\[Image #\d+\]")  # join_text's own, and Claude Code's
BARE_SLASH_COMMAND_PATTERN = re.compile(r"/[\w:-]+")
INTERRUPTION_OPENING = "[Request interrupted"
# The question mark in a web address doesn't count.
QUESTION_PATTERN = re.compile(r"""\?(?=[\s"'”’»›)\]}*_]|\Z)""")
USER_TALK_HEADER = (
    "What the user and the agent said to each other in session {session}, word for word, written by a program from {transcript}.\n"
    "It holds what the user typed, where the user interrupted the agent, the agent's answer, which is the last text of its turn, and the agent's text before it that the user may be answering. "
    "Messages that the session never read come last, also those from other agents.\n"
    "Left out: other messages between agents, everything else that the agent wrote, tool calls and results, thinking, task notifications, "
    "and what {subagent_calls} subagent and workflow calls were asked and reported. "
)
OWN_TALK_HEADER = (
    "What the user and you said to each other in this session of yours, {session}, word for word, written by a program from {transcript}, "
    "because your conversation was compacted. Don't do again what you have already done of it: if you aren't sure whether something was done, check first. "
    "Your last turn may have been unfinished when the conversation was compacted.\n"
    "It holds what the user typed, where the user interrupted you, your answer, which is the last text of your turn, and your text before it that the "
    "user may be answering. Don't go on with work that the user stopped, unless they then told you to.\n"
    "Left out: messages that you haven't got yet, messages between agents, everything else that you wrote, tool calls and results, thinking, "
    "task notifications, and what {subagent_calls} subagent and workflow calls were asked and reported. "
)
PREVIOUS_DIALOG_LINE = " {previous_dialog} holds the talk of an earlier session: look there if the first message below answers a question that isn't here."
WHOLE_DIALOG_HEADER = (
    "The dialog of session {session}, written by a program from {transcript}.\n"
    "Left out: tool calls and results, thinking, task notifications, messages from programs that could wait for a prompt, "
    "and what {subagent_calls} subagent and workflow calls were asked and reported. "
    "AGENT TO shows a message the agent tried to send; the transcript says whether it was refused. "
)


@dataclass(frozen=True)
class Turn:
    speaker: str
    text: str
    timestamp: str = ""
    # Which of the agent's turns this belongs to (0 for a queued message). Such a turn goes from a message, or a program's text, until the agent stops working.
    agent_turn: int = field(default=0, compare=False)


@dataclass
class SessionDialog:
    turns: list[Turn] = field(default_factory=list)
    unread: list[Turn] = field(default_factory=list)  # queued and not taken back, but no later record shows the session reading them
    subagent_calls: int = 0
    unreadable_lines: int = 0


def dict_or_empty(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def join_text(content: object) -> str:
    """The text of a message's content, which is a string or a list of blocks; an image becomes "[image]"."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    texts = []
    for block in map(dict_or_empty, content):
        if block.get("type") == "text":
            texts.append(str(block.get("text") or ""))
        elif block.get("type") == "image":
            texts.append("[image]")
    return "\n".join(texts).strip()


def is_interruption(turn: Turn) -> bool:
    """Whether the turn is Claude Code's line for the user's interrupting the agent."""
    return turn.speaker == "USER" and turn.text.startswith(INTERRUPTION_OPENING)


def read_typed_text(text: str) -> str:
    """What the user typed of a USER turn's text: "" for only images or a slash command without arguments, and for an interruption, which Claude Code also records as the user's."""
    if text.startswith(INTERRUPTION_OPENING):
        return ""
    typed = LEADING_REMINDERS_PATTERN.sub("", text).strip()  # the desktop app puts these in front of what the user types
    return "" if not IMAGE_MARKER_PATTERN.sub("", typed).strip() or BARE_SLASH_COMMAND_PATTERN.fullmatch(typed) else typed


def read_incoming_turns(text: str, timestamp: str, agent_turn: int = 0, *, is_human: bool = False) -> list[Turn]:
    """The turns for text that reached the session from outside: the user's or, one for each message, other agents'; none for text that a program wrote.

    is_human: Claude Code recorded that the user typed it, so text they pasted from a program or an agent stays theirs.
    """
    may_be_from_agents = text.startswith(("<cross-session-message", "Another Claude session sent a message:")) and not is_human
    peers = PEER_MESSAGE_PATTERN.findall(text) if may_be_from_agents else []  # Claude Code sometimes joins several
    if peers:
        turns = []
        for attributes_text, message in peers:
            attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', attributes_text))
            sender = attributes.get("from-name") or attributes.get("from", "an agent")
            turns.append(Turn(f"MESSAGE FROM {sender}", message.strip(), timestamp, agent_turn))
        return turns
    if text.startswith(("<command-name>", "<command-message>")):
        name = SLASH_COMMAND_PATTERN.search(text)
        arguments = SLASH_COMMAND_ARGUMENTS_PATTERN.search(text)
        text = name[1].strip() if name else ""
        if arguments:
            text = f"{text} {arguments[1].strip()}".strip()
    if not text or PROGRAM_TEXT_ENDING.search(text) or (not is_human and (text.startswith(INJECTED_TEXT_OPENINGS) or SUBAGENT_REPORT_OPENING.match(text))):
        return []
    return [Turn("USER", text, timestamp, agent_turn)]


def format_transcript_time(time: datetime) -> str:
    """The time as a transcript writes it, so that the texts of two times sort like the times."""
    return time.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def read_sent_time(record: dict[str, Any]) -> str:
    """When a message was sent, as a transcript writes times. Its record's own time is that of the delivery, which can be minutes later."""
    if isinstance(sent_ms := record.get("sentAtMs"), int):
        return format_transcript_time(datetime.fromtimestamp(sent_ms / 1000, UTC))
    return str(record.get("timestamp") or "")


def find_user_parts(queued_turns: list[Turn], text: str) -> list[Turn]:
    """The user's queued messages that are whole lines of this text."""
    return [queued for queued in queued_turns if queued.speaker == "USER" and f"\n{queued.text}\n" in f"\n{text}\n"]


def read_session_dialog(transcript: Path) -> SessionDialog:
    dialog = SessionDialog()
    peer_names: dict[str, str] = {}  # a reply goes to the sender's address, so this turns it back into a name
    queued_since_user_turn: list[Turn] = []  # the queued messages whose next USER turn is still to come
    agent_turn, stopped = 0, True  # stopped: the agent's turn is over, so what comes in next starts another
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                dialog.unreadable_lines += line.endswith("\n")  # without one, the session is writing the line now
                continue
            if not isinstance(record, dict) or record.get("isSidechain") or record.get("isCompactSummary"):
                continue
            kind = record.get("type")
            timestamp = read_sent_time(record)
            message = record.get("message")
            content = dict_or_empty(message).get("content")
            if kind == "assistant" and isinstance(message, dict):
                if message.get("model") != "<synthetic>":  # Claude Code's own text, such as an API error
                    add_agent_turns(dialog, content, timestamp, peer_names, agent_turn)
                stopped = message.get("stop_reason") != "tool_use"  # one reply may be several records, all with the reply's stop_reason
                continue
            if kind == "queue-operation":
                operation = record.get("operation")
                if operation == "popAll":  # the user took their queued messages back into the input box
                    dialog.unread = [queued for queued in dialog.unread if queued.speaker != "USER"]
                if operation == "enqueue":
                    queued_turns = read_incoming_turns(join_text(record.get("content")), timestamp)
                    dialog.unread += queued_turns
                    queued_since_user_turn += queued_turns
                continue
            attachment = dict_or_empty(record.get("attachment"))
            if attachment.get("type") == "hook_stopped_continuation":  # such as named_agent_park_turn_end_hook after a park
                stopped = True
                continue
            if kind == "attachment" and attachment.get("type") == "queued_command":  # sent while the agent worked
                content = attachment.get("prompt")
                origin = dict_or_empty(attachment.get("origin"))
            elif kind == "user":
                origin = dict_or_empty(record.get("origin"))
            else:
                continue
            text = join_text(content)
            if text.startswith(INTERRUPTION_OPENING):  # the user stopped the agent, and may next answer what it last wrote
                stopped = True
            elif stopped and text:  # also a program's text, such as a task notification, or what the agent then writes would pass for its answer to the user
                agent_turn += 1
                stopped = False
            is_peer = origin.get("kind") == "peer"
            if is_peer and origin.get("name"):  # also from a subagent's report, which is no turn
                peer_names[str(origin.get("from"))] = str(origin["name"])
            if not is_peer and was_put_in_by_app(record):
                # It was queued like a text of the user's, sometimes without the lines that the app put around it.
                parts = find_user_parts(dialog.unread, text)
                app_text = max(parts, key=lambda queued: len(queued.text), default=None)
                dialog.unread = [queued for queued in dialog.unread if queued is not app_text]
                continue
            if not is_peer and record.get("isMeta"):  # a skill's text or a reminder
                continue
            for turn in read_incoming_turns(text, timestamp, agent_turn, is_human=origin.get("kind") == "human"):
                dialog.turns.append(turn)
                delivered = [queued for queued in dialog.unread if (queued.speaker, queued.text) == (turn.speaker, turn.text)][:1]
                if turn.speaker == "USER":
                    # Claude Code may join several queued messages into one turn, or queue a message twice for one turn. Only the
                    # next turn counts for this, so that a much later one doesn't hide a short message that was never read.
                    delivered += find_user_parts(queued_since_user_turn, turn.text)
                    if not turn.text.startswith(INTERRUPTION_OPENING):  # the queued messages come in the turn after it
                        queued_since_user_turn = []
                for read in delivered:
                    dialog.unread = [queued for queued in dialog.unread if queued is not read]  # two may be equal
    return dialog


def list_turns_by_time(dialog: SessionDialog) -> list[tuple[str, Turn]]:
    """Every turn with the time when it was sent, also those that the session never read."""
    # A message that the user sends while the agent works stands in the transcript after texts that the agent wrote later, so
    # go by the time. A turn without one gets the time of the turn before it.
    times = accumulate((turn.timestamp for turn in dialog.turns), lambda before, time: time or before)
    timed = [*zip(times, dialog.turns, strict=True), *((turn.timestamp, turn) for turn in dialog.unread)]
    return sorted(timed, key=itemgetter(0))


def add_agent_turns(dialog: SessionDialog, content: object, timestamp: str, peer_names: dict[str, str], agent_turn: int) -> None:
    text = join_text(content)
    if text:
        dialog.turns.append(Turn("AGENT", text, timestamp, agent_turn))
    if not isinstance(content, list):
        return
    for block in map(dict_or_empty, content):
        if block.get("type") != "tool_use":
            continue
        name = block.get("name")
        dialog.subagent_calls += name in ("Agent", "Workflow")
        tool_input = dict_or_empty(block.get("input"))
        if name == "SendMessage" and tool_input.get("message"):
            to = str(tool_input.get("to"))
            dialog.turns.append(Turn(f"AGENT TO {peer_names.get(to, to)}", str(tool_input["message"]).strip(), timestamp, agent_turn))


def insert_by_time(dialog: SessionDialog, added: Iterable[Turn]) -> SessionDialog:
    """The dialog with each added turn before the first turn that is later than it."""
    by_time = attrgetter("timestamp")
    turns = merge(dialog.turns, sorted(added, key=by_time), key=by_time)  # keeps the order of dialog.turns, even where their times are not in order
    return replace(dialog, turns=list(turns))


def keep_user_talk(dialog: SessionDialog, *, with_interruptions: bool = False) -> SessionDialog:
    """The dialog with only what the user typed, the agent's answers, what the user may be answering, and the messages that were never read.

    with_interruptions: also where the user interrupted the agent, if the user typed anything that the session read."""
    closing_texts = {turn.agent_turn: index for index, turn in enumerate(dialog.turns) if turn.speaker == "AGENT"}  # the last text of each turn
    kept: dict[int, Turn] = {}  # by index in dialog.turns
    typed_in: list[float] = [-1]  # the agent's turns in which it got what the user typed, after a start before all turns
    for index, turn in enumerate(dialog.turns):
        typed = read_typed_text(turn.text) if turn.speaker == "USER" else ""
        if typed:
            kept[index] = replace(turn, text=typed)
            typed_in.append(turn.agent_turn)
    agent_texts = [closing_texts[agent_turn] for agent_turn in typed_in if agent_turn in closing_texts]  # the answers
    if kept or any(turn.speaker == "USER" and read_typed_text(turn.text) for turn in dialog.unread):
        # The user may answer the newest texts in a message that was never read, or in the next session.
        typed_in.append(math.inf)
    for after, before in pairwise(typed_in):
        # The user may be answering the newest closing text in between and, if that one asks nothing, also the newest that asks something.
        newest_first = [index for agent_turn, index in reversed(closing_texts.items()) if after < agent_turn < before]
        asking = [index for index in newest_first if QUESTION_PATTERN.search(dialog.turns[index].text)]
        agent_texts += newest_first[:1] + asking[:1]
    if kept and with_interruptions:
        kept |= {index: turn for index, turn in enumerate(dialog.turns) if is_interruption(turn)}
    kept |= {index: dialog.turns[index] for index in agent_texts}
    return replace(dialog, turns=[kept[index] for index in sorted(kept)])


def format_turn(turn: Turn) -> str:
    try:
        sent = datetime.fromisoformat(turn.timestamp).astimezone(PACIFIC).strftime(" %Y-%m-%d %H:%M %Z")
    except ValueError:
        sent = ""
    return f"=== {turn.speaker}{sent} ===\n{turn.text}\n"


def format_first_lines(dialog: SessionDialog, transcript: Path, header: str, left_out: int, previous_dialog: Path | None) -> str:
    """left_out: how many characters of the dialog the file leaves out. previous_dialog: the file with the talk of an earlier session, if there is one."""
    first_lines = header.format(session=transcript.stem, transcript=transcript, subagent_calls=dialog.subagent_calls)
    first_lines += "The user's answers to the question tool, and their reasons for rejecting a tool call, are only in the transcript."
    if dialog.unreadable_lines:
        first_lines += f" {dialog.unreadable_lines} transcript lines could not be read."
    if left_out:
        first_lines += f" The dialog is long, so its oldest {left_out:,} characters are left out too: they are only in the transcript."
    elif previous_dialog:  # otherwise a missing question is among what was left out
        first_lines += PREVIOUS_DIALOG_LINE.format(previous_dialog=previous_dialog)
    return first_lines + "\n"


def format_session_dialog(
    dialog: SessionDialog, transcript: Path, header: str, max_characters: int, *, is_own_talk: bool = False, previous_dialog: Path | None = None
) -> str:
    """header, which is one of the three above, and the dialog's newest messages, up to max_characters. The newest one, and those that were never
    read, stay whole in any case.

    is_own_talk: the first lines count too, and the user's newest message and all after it stay whole."""
    turns = [format_turn(turn) for turn in dialog.turns]
    unread = [format_turn(turn) for turn in dialog.unread]
    if unread:
        unread.insert(0, "=== NEVER READ: queued messages that no record shows the old session reading ===\n")
    characters = sum(len(text) + 1 for text in turns + unread)
    first_kept = left_out = 0
    always_kept = (
        max(index for index, turn in enumerate(dialog.turns) if turn.speaker == "USER" and not is_interruption(turn)) if is_own_talk else len(turns) - 1
    )
    first_lines = format_first_lines(dialog, transcript, header, left_out, previous_dialog)
    while first_kept < always_kept and characters - left_out + (len(first_lines) if is_own_talk else 0) > max_characters:
        left_out += len(turns[first_kept]) + 1
        first_kept += 1
        first_lines = format_first_lines(dialog, transcript, header, left_out, previous_dialog)
    return "\n".join([first_lines, *turns[first_kept:], *unread])


def format_previous_dialog(dialog: SessionDialog, transcript: Path, *, has_note: bool) -> str:
    """The text of the previous dialog's file: the whole dialog if its session left no handoff note, else the user's talk with the agent, or "" if there was none."""
    if not has_note:
        return format_session_dialog(dialog, transcript, WHOLE_DIALOG_HEADER, PREVIOUS_DIALOG_MAX_CHARACTERS)
    talk = keep_user_talk(dialog, with_interruptions=True)
    return format_session_dialog(talk, transcript, USER_TALK_HEADER, PREVIOUS_DIALOG_MAX_CHARACTERS) if talk.turns or talk.unread else ""


def write_previous_dialog(transcript: Path, dialog_file: Path, *, has_note: bool, messages_that_could_wait: Iterable[Turn] = ()) -> tuple[SessionDialog, int]:
    """Write what format_previous_dialog returns to dialog_file, or remove that file if it is ""; return the whole dialog and the text's length in characters."""
    dialog = insert_by_time(read_session_dialog(transcript), messages_that_could_wait)
    text = format_previous_dialog(dialog, transcript, has_note=has_note)
    if text:
        write_file_atomically(dialog_file, text, 0o600)  # readable only by its owner, like the transcript that it comes from
    else:
        dialog_file.unlink(missing_ok=True)
    return dialog, len(text)


def write_talk_with_user(transcript: Path, talk_file: Path, previous_dialog: Path) -> bool:
    """Write the running session's talk with the user to talk_file, or remove that file if the session has read nothing that the user typed; return whether it is there."""
    dialog = read_session_dialog(transcript)
    talk = keep_user_talk(replace(dialog, unread=[]), with_interruptions=True)  # Claude Code still delivers what the session hasn't read
    if talk.turns:
        earlier = previous_dialog if previous_dialog.exists() else None
        text = format_session_dialog(talk, transcript, OWN_TALK_HEADER, TALK_FILE_MAX_CHARACTERS, is_own_talk=True, previous_dialog=earlier)
        write_file_atomically(talk_file, text, 0o600)  # readable only by its owner, like the transcript that it comes from
    else:
        talk_file.unlink(missing_ok=True)
    return bool(talk.turns)


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
