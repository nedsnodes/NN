"""Messages to named agents that are kept until the receiver's next prompt.

send_named_agent_message keeps those that can wait (--can_wait), so that they start no turn of their own, and those that it couldn't send because
claude failed. named_agent_context_handoff_hook gives them to their receiver at a prompt, and due_agent_messages_send sends what has waited a day
and, at its next run, what claude failed to send. agent_systems__contract, section 17, has the promises.

Each waiting message is one file in ~/.local/state/nn-agents/waiting_messages/NAME/ on ned-box. Whoever delivers it first deletes that
file: only one of two programs that try at the same moment can, so the message is delivered once. The file that the sender's command
named, message_file, stays.

nn-leader runs on the Mac, so its hook runs this file on ned-box over ssh:
    python3 ~/NN/src/nn/agent_systems/named_agents/waiting_messages__common.py NAME --room CHARACTERS --folder FOLDER
That takes NAME's messages and prints one JSON object: output_state, "taken" or "nothing_taken" (exit 0), or "error" (exit 2), with reasons;
text, what to show in at most CHARACTERS; files, the name and the text of each file that the caller must save in FOLDER, because text names
it there; and warnings, what went wrong with single messages.

It is stdlib only and imports nothing from nn, because the hook and ssh run it by path, without the nn package.
"""

import argparse
import json
import os
import re
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

AGENTS_STATE_FOLDER = Path.home() / ".local" / "state" / "nn-agents"
TOOL_NAME = "waiting_messages__common"
WAITING_MESSAGES_FOLDER_NAME = "waiting_messages"
WAITING_MESSAGES_LOG_NAME = "waiting_messages_log.jsonl"
SCRIPT_ON_NED_BOX = "~/NN/src/nn/agent_systems/named_agents/waiting_messages__common.py"  # for a shell, which replaces the ~
NN_LEADER = "nn-leader"
PACIFIC = ZoneInfo("America/Los_Angeles")
FIRST_LINE_MAX_CHARACTERS = 200
SEPARATOR = "\n\n"
INTRODUCTION = (
    "The messages below are from other agents. They were kept for this prompt, because they could wait or couldn't be sent at once. The user didn't type them."
)
AFTER_A_DAY_INTRODUCTION = (
    "These messages from other agents were kept, because they could wait for a prompt of their receiver, but none came for a day, "
    "or because they couldn't be sent at once. The user didn't type them."
)
# With the wording of transcripts and message files from before 2026-12-31.
INTRODUCTIONS = (INTRODUCTION, "The messages below are from other agents and could wait, so they were kept for this prompt. The user didn't type them.")
AFTER_A_DAY_INTRODUCTIONS = (
    AFTER_A_DAY_INTRODUCTION,
    "These messages from other agents could wait for a prompt of their receiver, but none came for a day. The user didn't type them.",
)
STILL_WAITING_OPENING = "--- Still waiting, because there was no room left at this prompt: "
# What WaitingMessage.show_whole and show_path put above a message, for read_shown_messages. due_agent_messages_send adds the line "For" when a name is gone.
SHOWN_MESSAGE_PATTERN = re.compile(
    r"(?<=\n\n)(?:--- For (?P<former>\S+):\n)?--- From (?P<sender>\S+), (?P<minute>\d{4}-\d\d-\d\d \d\d:\d\d) (?P<zone>PST|PDT)"
    r"(?:, too long to show here\. Read all of it in (?P<file>[^\n]+)\. It begins)?:\n"
)
PACIFIC_OFFSET_HOURS = {"PST": -8, "PDT": -7}


@dataclass(frozen=True)
class WaitingMessage:
    file: Path  # where it waits
    sender: str
    recipient: str
    kept_at: datetime
    message_file: str  # the lasting file with the text
    text: str
    is_due_at_once: bool = False  # claude failed to send it, so due_agent_messages_send needn't wait a day

    def describe_origin(self) -> str:
        return f"From {self.sender}, {self.kept_at.astimezone(PACIFIC):%Y-%m-%d %H:%M %Z}"

    def show_whole(self) -> str:
        return f"--- {self.describe_origin()}:\n{self.text}"

    def show_path(self, file: str) -> str:
        first_line = self.text.lstrip().partition("\n")[0][:FIRST_LINE_MAX_CHARACTERS]
        return f"--- {self.describe_origin()}, too long to show here. Read all of it in {file}. It begins:\n{first_line}"


def write_private_file(path: Path, text: str) -> None:
    """Write a new file that only the user can read, because the text may hold the user's words."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.write_text(text, encoding="utf-8")


def find_waiting_folder(state_folder: Path, name: str) -> Path:
    return state_folder / WAITING_MESSAGES_FOLDER_NAME / name


def keep_message(message: WaitingMessage) -> None:
    """Let message wait in its file, which appears there complete."""
    fields = {"from": message.sender, "kept_at": message.kept_at.isoformat(), "message_file": message.message_file, "text": message.text}
    fields |= {"is_due_at_once": True} if message.is_due_at_once else {}
    waiting_folder = message.file.parent
    waiting_folder.mkdir(parents=True, exist_ok=True)
    # In the state folder, because the waiting folder holds only waiting messages.
    temporary = waiting_folder.parent.parent / f".{uuid.uuid4().hex}.waiting_message"
    try:
        write_private_file(temporary, json.dumps(fields) + "\n")
        os.replace(temporary, message.file)
    finally:
        temporary.unlink(missing_ok=True)


def build_waiting_message(
    state_folder: Path, sender: str, recipient: str, kept_at: datetime, message_file: Path, text: str, *, is_due_at_once: bool = False
) -> WaitingMessage:
    file = find_waiting_folder(state_folder, recipient) / f"{kept_at.astimezone(UTC):%Y-%m-%d_%H%M%S_%f}_{uuid.uuid4().hex[:6]}.json"
    return WaitingMessage(file, sender, recipient, kept_at, str(message_file), text, is_due_at_once)


def read_waiting_messages(state_folder: Path, name: str) -> tuple[list[WaitingMessage], list[str]]:
    """name's waiting messages, oldest first, and what is wrong with each file that can't be read."""
    messages, problems = [], []
    for file in find_waiting_folder(state_folder, name).glob("*"):
        try:
            fields = json.loads(file.read_text(encoding="utf-8"))
            kept_at = datetime.fromisoformat(fields["kept_at"]).astimezone()
            is_due_at_once = fields.get("is_due_at_once") is True
            messages.append(WaitingMessage(file, fields["from"], name, kept_at, fields["message_file"], fields["text"], is_due_at_once))
        except FileNotFoundError:
            continue  # somebody else has just delivered it
        except (OSError, ValueError, KeyError, TypeError) as error:
            problems.append(f"the waiting message {file} can't be read, so it stays there: {type(error).__name__}: {error}")
    return sorted(messages, key=lambda message: (message.kept_at, message.file.name)), problems


def take_message(message: WaitingMessage) -> bool:
    """Take message out of waiting. False if somebody else was faster, and so delivers it."""
    try:
        message.file.unlink()
    except FileNotFoundError:
        return False
    return True


def log_delivery(state_folder: Path, message: WaitingMessage, how: str, delivered_at: datetime) -> list[str]:
    """Add the line of a delivered message to the log. Return what went wrong, which must not stop the delivery."""
    line = {"from": message.sender, "to": message.recipient, "kept_at": message.kept_at.isoformat(), "delivered_at": delivered_at.isoformat()}
    line |= {"how": how, "message_file": message.message_file}
    try:
        with (state_folder / WAITING_MESSAGES_LOG_NAME).open("a", encoding="utf-8") as log:
            log.write(json.dumps(line) + "\n")
    except OSError as error:
        return [f"the delivery of {message.message_file} to {message.recipient} couldn't be logged: {type(error).__name__}: {error}"]
    return []


def describe_still_waiting(count: int) -> str:
    return f"{STILL_WAITING_OPENING}{count}. They come at your next prompt."


@dataclass(frozen=True)
class ShownMessage:
    """A message as its receiver saw it."""

    sender: str
    kept_at: datetime  # to the minute
    text: str  # only its first line if file is set
    file: str | None  # the file with the text, if the message was too long to show


def read_shown_messages(text: str, introductions: Sequence[str] = INTRODUCTIONS) -> list[ShownMessage]:
    """The messages in a text that the hook added to a prompt, or with AFTER_A_DAY_INTRODUCTIONS in one that due_agent_messages_send sent.

    They come last in it, after the hook's other texts."""
    introduction = next((introduction for introduction in introductions if introduction in text), None)
    if introduction is None:
        return []
    shown = text.partition(introduction)[2]
    shown = shown.partition(SEPARATOR + STILL_WAITING_OPENING)[0]
    headings = list(SHOWN_MESSAGE_PATTERN.finditer(shown))
    ends = [heading.start() for heading in headings[1:]] + [len(shown)]
    messages = []
    for heading, end in zip(headings, ends, strict=True):
        zone = timezone(timedelta(hours=PACIFIC_OFFSET_HOURS[heading["zone"]]))
        kept_at = datetime.strptime(heading["minute"], "%Y-%m-%d %H:%M").replace(tzinfo=zone)
        former = f"(For {heading['former']}.)\n" if heading["former"] else ""  # the message was for another agent, whose name is gone
        messages.append(ShownMessage(heading["sender"], kept_at, former + shown[heading.end() : end].strip(), heading["file"]))
    return messages


@dataclass(frozen=True)
class PromptDelivery:
    text: str | None  # what to add to the prompt
    files: dict[str, str]  # with a folder: the name and the text of each file that text names there
    problems: list[str]


def deliver_at_prompt(state_folder: Path, name: str, room: int, folder: str | None = None) -> PromptDelivery:
    """Take name's waiting messages, as many as fit in room characters, and say what to add to the prompt.

    folder: where the caller will save the text of a message that comes only as a path, when the receiver can't open message_file.
    """
    messages, problems = read_waiting_messages(state_folder, name)
    if not messages:
        return PromptDelivery(None, {}, problems)
    parts, files = [INTRODUCTION], {}
    room -= len(INTRODUCTION) + len(SEPARATOR) + len(describe_still_waiting(len(messages)))
    still_waiting = 0
    for index, message in enumerate(messages):
        file_name = Path(message.message_file).name
        shown, how = message.show_whole(), "prompt"
        if len(SEPARATOR) + len(shown) > room:
            shown, how = message.show_path(f"{folder}/{file_name}" if folder else message.message_file), "path"
        if len(SEPARATOR) + len(shown) > room:
            still_waiting = len(messages) - index
            break
        try:
            if not take_message(message):
                continue
        except OSError as error:  # don't lose those that were taken before it
            problems.append(f"the waiting message {message.file} couldn't be taken out of waiting: {type(error).__name__}: {error}")
            continue
        room -= len(SEPARATOR) + len(shown)
        parts.append(shown)
        if folder and how == "path":
            files[file_name] = message.text
        problems += log_delivery(state_folder, message, how, datetime.now(PACIFIC))
    if still_waiting:
        parts.append(describe_still_waiting(still_waiting))
    return PromptDelivery(SEPARATOR.join(parts) if len(parts) > 1 else None, files, problems)


def main(arguments: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        allow_abbrev=False,
        description="Take the waiting messages of an agent on another machine, and print them. Exit 0 if that worked, also if none waited, 2 if it failed. "
        "Only named_agent_context_handoff_hook runs this.",
    )
    parser.add_argument("name", metavar="NAME")
    parser.add_argument("--room", type=int, required=True, help="the most characters that the text may have")
    parser.add_argument("--folder", required=True, help="where the caller saves the messages that don't fit")
    args = parser.parse_args(arguments)
    try:
        delivery = deliver_at_prompt(AGENTS_STATE_FOLDER, args.name, args.room, args.folder)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reason = f"{type(error).__name__}: {error}"
        print(f"{TOOL_NAME}: {reason}", file=sys.stderr)
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return 2
    state = "taken" if delivery.text else "nothing_taken"
    print(json.dumps({"output_state": state, "text": delivery.text, "files": delivery.files, "reasons": [], "warnings": delivery.problems}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
