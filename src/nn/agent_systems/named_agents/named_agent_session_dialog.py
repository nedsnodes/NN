"""The dialog of a named agent's previous session, for its next session to read before it starts work.

At a hand-off, named_agent_park passes the ended session's transcript to named_agent_start, which writes the dialog to
~/.local/state/nn-agents/NAME_previous_dialog.md and puts the previous_dialog prompt file into the new session's first
prompt. A program writes the dialog, so the retiring agent doesn't choose what its successor sees.

The dialog keeps, word for word: what the user typed, what the agent wrote, messages from other agents and the agent's
SendMessage texts. Queued messages that the old session never read come last. It leaves out tool calls and results,
thinking, subagents, task notifications, skill texts, compaction summaries and launch prompts. It isn't shortened: the
longest of 517 sessions on ned-box (2026-12-23) came to about 127,000 characters.

It is a helper of named_agent_start, not a command.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nn.common.prompt_file__common import read_prompt_file

PACIFIC = ZoneInfo("America/Los_Angeles")
PREVIOUS_DIALOG_PROMPT_FILE = Path(__file__).with_name("named_agent_start_context__previous_dialog__prompt.md")
LAUNCH_PROVENANCE_PROMPT_FILE = Path(__file__).with_name("named_agent_start__provenance__prompt.md")
PEER_MESSAGE_PATTERN = re.compile(r"<cross-session-message([^>]*)>\n?(.*?)\n?</cross-session-message>", re.DOTALL)
SLASH_COMMAND_PATTERN = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
SLASH_COMMAND_ARGUMENTS_PATTERN = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
# Openings of text that Claude Code, not the user, puts into a user record or the message queue.
INJECTED_TEXT_OPENINGS = (
    "<task-notification",
    "<agent-message",
    "<system-reminder>",
    "<local-command-",
    "<bash-stdout>",
    "<bash-stderr>",
    "Base directory for this skill:",
    "[Cross-session ",  # delivery and idle notices
)


@dataclass(frozen=True)
class Turn:
    speaker: str
    text: str
    timestamp: str = ""


@dataclass
class SessionDialog:
    turns: list[Turn] = field(default_factory=list)
    unread: list[Turn] = field(default_factory=list)  # queued and not taken back, but no later record shows the session reading them
    subagent_calls: int = 0
    unreadable_lines: int = 0


def join_text(content: object) -> str:
    """The text of a message's content, which is a string or a list of blocks; an image becomes "[image]"."""
    if isinstance(content, str):
        return content.strip()
    blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
    texts = [str(block.get("text") or "") if block.get("type") == "text" else "[image]" for block in blocks if block.get("type") in ("text", "image")]
    return "\n".join(texts).strip()


def read_incoming_turn(text: str, timestamp: str, launch_provenance: str, *, is_human: bool = False) -> Turn | None:
    """The turn for text that reached the session from outside: the user's or another agent's; None for text that a program wrote.

    is_human: Claude Code recorded that the user typed it, so text they pasted from a program or an agent stays theirs.
    """
    peer = PEER_MESSAGE_PATTERN.search(text) if text.startswith(("<cross-session-message", "Another Claude session sent a message:")) and not is_human else None
    if peer:
        attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', peer.group(1)))
        return Turn(f"MESSAGE FROM {attributes.get('from-name') or attributes.get('from', 'an agent')}", peer.group(2).strip(), timestamp)
    if text.startswith(("<command-name>", "<command-message>")):
        name, arguments = SLASH_COMMAND_PATTERN.search(text), SLASH_COMMAND_ARGUMENTS_PATTERN.search(text)
        text = f"{name.group(1).strip() if name else ''} {arguments.group(1).strip() if arguments else ''}".strip()
    if not text or text.endswith(launch_provenance) or (text.startswith(INJECTED_TEXT_OPENINGS) and not is_human):
        return None
    return Turn("USER", text, timestamp)


def read_session_dialog(transcript: Path) -> SessionDialog:
    dialog = SessionDialog()
    launch_provenance = read_prompt_file(LAUNCH_PROVENANCE_PROMPT_FILE)
    peer_names: dict[str, str] = {}  # a reply goes to the sender's address, so this turns it back into a name
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                dialog.unreadable_lines += 1
                continue
            if not isinstance(record, dict) or record.get("isSidechain") or record.get("isCompactSummary"):
                continue
            kind, timestamp = record.get("type"), str(record.get("timestamp") or "")
            message = record.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if kind == "assistant" and isinstance(message, dict):
                if message.get("model") != "<synthetic>":  # Claude Code's own text, such as an API error
                    add_agent_turns(dialog, content, timestamp, peer_names)
                continue
            if kind == "queue-operation":
                if record.get("operation") == "popAll":  # the user took their queued messages back into the input box
                    dialog.unread = [queued for queued in dialog.unread if queued.speaker != "USER"]
                turn = read_incoming_turn(join_text(record.get("content")), timestamp, launch_provenance) if record.get("operation") == "enqueue" else None
                dialog.unread += [turn] if turn else []
                continue
            attachment = record.get("attachment")
            if kind == "attachment" and isinstance(attachment, dict) and attachment.get("type") == "queued_command":  # sent while the agent worked
                content, origin = attachment.get("prompt"), attachment.get("origin")
            elif kind == "user":
                origin = record.get("origin")
            else:
                continue
            origin = origin if isinstance(origin, dict) else {}
            if record.get("isMeta") and origin.get("kind") != "peer":  # a skill's text or a reminder
                continue
            turn = read_incoming_turn(join_text(content), timestamp, launch_provenance, is_human=origin.get("kind") == "human")
            if turn:
                dialog.turns.append(turn)
                delivered = next((queued for queued in dialog.unread if (queued.speaker, queued.text) == (turn.speaker, turn.text)), None)
                if delivered:
                    dialog.unread.remove(delivered)
                if origin.get("kind") == "peer" and origin.get("name"):
                    peer_names[str(origin.get("from"))] = str(origin["name"])
    return dialog


def add_agent_turns(dialog: SessionDialog, content: object, timestamp: str, peer_names: dict[str, str]) -> None:
    text = join_text(content)
    if text:
        dialog.turns.append(Turn("AGENT", text, timestamp))
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        dialog.subagent_calls += block.get("name") in ("Agent", "Workflow")
        tool_input = block.get("input")
        if block.get("name") == "SendMessage" and isinstance(tool_input, dict) and tool_input.get("message"):
            to = str(tool_input.get("to"))
            dialog.turns.append(Turn(f"AGENT TO {peer_names.get(to, to)}", str(tool_input["message"]).strip(), timestamp))


def format_turn(turn: Turn) -> str:
    try:
        sent = datetime.fromisoformat(turn.timestamp).astimezone(PACIFIC).strftime(" %Y-%m-%d %H:%M %Z")
    except ValueError:
        sent = ""
    return f"=== {turn.speaker}{sent} ===\n{turn.text}\n"


def format_session_dialog(dialog: SessionDialog, transcript: Path) -> str:
    parts = [
        f"The dialog of session {transcript.stem}, written by a program from {transcript}.\n"
        f"Left out: tool calls and results, thinking, task notifications, and what {dialog.subagent_calls} subagent and workflow calls were asked and reported. "
        "AGENT TO shows a message the agent tried to send; the transcript says whether it was refused. "
        "The user's answers to the question tool, and their reasons for rejecting a tool call, are only in the transcript."
        + (f" {dialog.unreadable_lines} transcript lines could not be read." if dialog.unreadable_lines else "")
        + "\n"
    ]
    parts += [format_turn(turn) for turn in dialog.turns]
    if dialog.unread:
        parts.append("=== NEVER READ: queued messages that no record shows the old session reading ===\n")
        parts += [format_turn(turn) for turn in dialog.unread]
    return "\n".join(parts)


def write_previous_dialog(transcript: Path, dialog_file: Path) -> tuple[SessionDialog, int]:
    """Write transcript's dialog to dialog_file; return it and the file's length in characters."""
    dialog = read_session_dialog(transcript)
    if not dialog.turns and not dialog.unread:
        raise ValueError("it holds no dialog")
    text = format_session_dialog(dialog, transcript)
    dialog_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=dialog_file.parent, prefix=f".{dialog_file.name}.", delete=False) as file:
        file.write(text)  # the temporary file is readable only by its owner, like the transcript
    os.replace(file.name, dialog_file)
    return dialog, len(text)


def write_previous_dialog_and_build_prompt(transcript: Path, dialog_file: Path) -> str:
    """Write transcript's dialog to dialog_file and return the prompt text that tells the new session to read it.

    It never raises: after any failure the text says what failed and names the transcript, because a hand-off must always start the new session.
    """
    try:
        _, characters = write_previous_dialog(transcript, dialog_file)
        return read_prompt_file(PREVIOUS_DIALOG_PROMPT_FILE, dialog=dialog_file, characters=f"{characters:,}", transcript=transcript)
    except Exception as error:  # noqa: BLE001 - see the docstring
        print(f"named_agent_start: previous dialog not written: {type(error).__name__}: {error}", file=sys.stderr)
        return (
            f"This session follows a hand-off, but your previous session's dialog could not be prepared ({type(error).__name__}: {error}). "
            f"Search its transcript, {transcript}, for what the user said, and go by that where your handoff doc misstates it, fixing or deleting that line of the doc."
        )


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
