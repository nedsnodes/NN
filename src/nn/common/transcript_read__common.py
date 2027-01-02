"""Read the transcripts of NN's Claude sessions: which files there are, and what was said, run and answered in them.

Claude Code writes one JSON object per line and can change the form. What this module knows about it:
- A message that starts a turn is a line of type "user". One that arrived during a turn is an "attachment" of type "queued_command".
- origin.kind says who wrote it: "human", "peer" (another agent) or "task-notification". A line without an origin, such as a
  reminder or a skill's text, was written by a program, except a slash command: the user typed what stands in its <command-args>.
- What a program types into a session, such as named_agent_start's launch text, has the origin "human", like the user's own words.
- An "assistant" line from the model "<synthetic>" is Claude Code's own text, such as an API error.
- A resumed or forked session copies old lines into a new file, with the same uuid. A subagent has a file of its own.
- What hooks told the agent is in "attachment" lines. A hook_success has it in content if the hook printed plain text; its stdout is raw output.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from nn.design_to_main.git_and_github.git_hooks_install.git_hook_check import TOKEN_SHAPES, TOKEN_START

# A subagent's report has the origin "peer", like another agent's message. Claude Code may put a line in front, whose wording varies.
SUBAGENT_REPORT_OPENING = re.compile(r"(?:Another Claude session sent a message[^\n]*:\n)?<agent-message")
_DAY = re.compile(r'"timestamp"\s*:\s*"(\d{4}-\d\d-\d\d)')
# How a program ends the text that it types into a session, because Claude Code records such text as the user's.
PROGRAM_TEXT_ENDING = re.compile(r"the user did not type it\.?\s*\Z")
_TYPIST = re.compile(r"program (\w+) typed this line; the user did not type it")
LAUNCH_OPENING = re.compile(r"Start up as [\w-]+\.")
_APP_REMINDER = re.compile(r"\s*<system-reminder>.*?</system-reminder>\s*", re.DOTALL)
_PEER_MESSAGE = re.compile(r"<cross-session-message\b.*</cross-session-message>", re.DOTALL)
_SENDER = re.compile(r'<cross-session-message [^>]*?from-name="([^"]*)"')
_COMMAND = re.compile(r"\s*<command-(?:name|message)>.*<command-args>(.*?)</command-args>", re.DOTALL)
_NN_FOLDER = re.compile(r"-(?:(?!-NN).)*-NN(-worktrees(-.*)?)?")  # of ~/NN and ~/NN-worktrees, and not of another project such as ~/NN-notes
# The hook's shapes, but any of them from 20 characters on: a false alarm costs nothing here, a leak does. The widest sk- comes first.
_SECRET_SHAPES = [rb"sk-[\w-]{20,}", *(re.sub(rb"\{\d+,\}", b"{20,}", shape) for _, shape in TOKEN_SHAPES)]
_CREDENTIAL_FIELD = re.compile(r"(?:password|passwd|secret|token|api_?key)$", re.IGNORECASE)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [^\n]*?-----|\Z)", re.DOTALL)  # one cut off has no end
_SECRET = re.compile(TOKEN_START + rb"(?:" + b"|".join(_SECRET_SHAPES) + rb")")
# A variable or a field that holds a credential, by its name: a password has no shape of its own, so _SECRET can't know it. What a command works
# out, such as "$(cat FILE)", is no secret.
_CREDENTIAL_WORD = "[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY)"
_HIDDEN = r"\[REDACTED\]"
_SHELL_VALUE = r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|\\.|[^\s"'\\;&|])+"""  # quoted and unquoted parts can stand side by side
_CREDENTIAL_IN_JSON = re.compile(rf'("(?i:{_CREDENTIAL_WORD})"\s*:\s*)"(?:[^"\\]|\\.)*"')
_CREDENTIAL_LINE = re.compile(rf'^({_CREDENTIAL_WORD}=)(?!"?\$[({{]|{_HIDDEN}).+$', re.MULTILINE)  # as env prints it
_CREDENTIAL = re.compile(rf"""\b({_CREDENTIAL_WORD}["']?(?:=|:[ ]?))(?!"?\$[({{\w]|{_HIDDEN}){_SHELL_VALUE}""", re.DOTALL)


class EventKind(StrEnum):
    USER = "user"  # what the user typed
    PEER = "peer"  # a message from another agent
    PROGRAM = "program"  # what a program wrote to the agent: the launch text, a reminder, a skill, a task notification
    AGENT = "agent"  # what the agent wrote
    CALL = "call"  # a tool call
    RESULT = "result"  # the result of a call
    FAILED = "failed"  # the result of a call that failed or was refused
    HOOK = "hook"  # what a hook told the agent


@dataclass(frozen=True)
class TranscriptRoot:
    machine: str
    path: Path
    folder_glob: str
    required: bool = True  # whether a program that finds no such folder can't answer


@dataclass(frozen=True)
class TranscriptEvent:
    kind: EventKind
    text: str
    speaker: str = ""  # of PEER: the agent that sent it; of PROGRAM: the program that typed it, such as named_agent_start, or ""
    tool: str = ""  # of CALL
    call_id: str = ""  # of CALL, RESULT, FAILED and HOOK: the same for a call and all that answers it


def default_roots(home: Path) -> list[TranscriptRoot]:
    return [
        TranscriptRoot("ned-box", home / ".claude" / "projects", f"-{str(home).strip('/').replace('/', '-')}-NN*"),
        TranscriptRoot("mac", home / ".local" / "state" / "nn-agents" / "mac-transcripts", "-*-NN*", required=False),
    ]


def list_transcripts(roots: list[TranscriptRoot], since: datetime) -> Iterator[tuple[Path, str]]:
    """Each transcript that was changed since a time, subagents' included, and its label (label_transcript). A missing root that isn't required is
    skipped."""
    for root in roots:
        if root.required and not root.path.is_dir():
            raise FileNotFoundError(f"transcript folder not found: {root.path}; check the home path, then rerun")
        for folder in sorted(folder for folder in root.path.glob(root.folder_glob) if _NN_FOLDER.fullmatch(folder.name)):
            for path in sorted(folder.rglob("*.jsonl")):
                if path.stat().st_mtime >= since.timestamp():
                    yield path, label_transcript(root.machine, root.path, path)


def read_worktree_name(folder_name: str) -> str:
    """The worktree of the sessions in one of Claude Code's folders, by the folder's name; "" for one of ~/NN."""
    name = re.sub(r"^-.*?-NN(-worktrees(-|$)|$)", "", folder_name)
    if re.fullmatch(r"(?!nn-)[a-z0-9-]+-(?:manager|expert|tester|coder)(?:-\d+)?", name):
        return name.replace("-", "_")  # Claude Code writes the worktree tools_manager as tools-manager in the folder's name
    return name


def label_transcript(machine: str, root: Path, path: Path) -> str:
    """The machine and the worktree, such as ned-box:tools_manager, or ned-box:NN for a session in ~/NN."""
    label = f"{machine}:{read_worktree_name(path.relative_to(root).parts[0]) or 'NN'}"
    if "subagents" in path.parts:
        label += f" subagent {shorten_session_id(path)}"
    return label


def shorten_session_id(path: Path) -> str:
    """The first 8 characters of a session's ID, or of a subagent's, whose file is agent-ID.jsonl or, for a compaction, agent-acompact-ID.jsonl."""
    return (path.stem.rpartition("-")[2] if path.stem.startswith("agent-") else path.stem)[:8]


def read_records(path: Path, start: datetime, end: datetime) -> Iterator[tuple[int, datetime, dict[str, Any]]]:
    """The records of a transcript from start until before end, each with its line number and time. A line that can't be read is left out: the
    transcript sweep reports those."""
    # A day more on each side, for a time with an offset. Comparing days first is cheaper than reading each line's JSON.
    first, last = (str(time.astimezone(UTC).date()) for time in (start - timedelta(days=1), end + timedelta(days=1)))
    with path.open(encoding="utf-8", errors="replace") as lines:
        for number, line in enumerate(lines, 1):
            if not any(first <= day <= last for day in _DAY.findall(line)):
                continue
            try:
                record = json.loads(line)
                when = datetime.fromisoformat(record["timestamp"])
            except (ValueError, KeyError, TypeError):
                continue
            if when.tzinfo and start <= when < end:
                yield number, when, record


def redact(text: str) -> str:
    """Without private keys and tokens, which have a shape of their own. hide_secrets hides passwords too."""
    without_keys = _PRIVATE_KEY.sub("[REDACTED]", text)
    return _SECRET.sub(b"[REDACTED]", without_keys.encode(errors="replace")).decode(errors="replace")


def hide_secrets(text: str, *, is_shell_command: bool = False) -> str:
    """Without private keys, tokens, and what stands after a credential's name, such as PASSWORD=. This hides the usual forms; whoever reads the
    transcripts themselves sees everything."""
    text = _CREDENTIAL_IN_JSON.sub(r"\1[REDACTED]", redact(text))
    if not is_shell_command:  # in one, another command can follow the value on the same line
        text = _CREDENTIAL_LINE.sub(r"\1[REDACTED]", text)
    return _CREDENTIAL.sub(r"\1[REDACTED]", text)


def join_text(content: Any, image_mark: str = "") -> str:
    """The text of a message's or a result's content, which is a string or a list of blocks. image_mark, if any, stands for each image."""
    if isinstance(content, list):
        texts = (image_mark if block.get("type") == "image" else block.get("text") for block in content if isinstance(block, dict))
        return "\n".join(str(text) for text in texts if text)
    return str(content or "")


def was_put_in_by_app(record: dict[str, Any]) -> bool:
    """Whether the desktop app, and not the user, wrote this record's text, such as the brief of a session that another one started."""
    return record.get("hostSaysNotTyped") is True or record.get("turnOrigin") == "host_synthetic"


def list_record_events(record: dict[str, Any]) -> list[TranscriptEvent]:
    """What one line of a transcript, read as JSON, says: often one event, several for an answer with parallel calls, or none."""
    attachment = record.get("attachment")
    if record.get("type") == "attachment" and isinstance(attachment, dict):
        return _list_attachment_events(attachment)
    message = record.get("message")
    if record.get("type") not in ("assistant", "user") or not isinstance(message, dict):
        return []
    content = message.get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else [b for b in content or [] if isinstance(b, dict)]
    texts = [block for block in blocks if block.get("type") == "text"]
    events = []
    if texts and record["type"] == "user":
        text, origin = join_text(texts), record.get("origin")
        # Only here: in a queued message, words without an origin must not count as the user's.
        if origin is None and (command := _COMMAND.match(text)):
            text, origin = command[1], {"kind": "human"}
        event = _read_incoming(text, origin)
        if event.kind == EventKind.USER and was_put_in_by_app(record):  # the app gives some of its own texts the origin human
            event = TranscriptEvent(EventKind.PROGRAM, text, speaker="the desktop app")
        events.append(event)
    elif texts:
        kind = EventKind.PROGRAM if message.get("model") == "<synthetic>" else EventKind.AGENT
        events.append(TranscriptEvent(kind, join_text(texts)))
    for block in blocks:
        if block.get("type") == "tool_use":
            events.append(_read_call(block))
        elif block.get("type") == "tool_result":
            decision = record.get("permissionDecision")
            refused = isinstance(decision, dict) and decision.get("decision") not in (None, "accept")
            kind = EventKind.FAILED if block.get("is_error") or refused else EventKind.RESULT
            events.append(TranscriptEvent(kind, join_text(block.get("content")), call_id=str(block.get("tool_use_id") or "")))
    return events


def _list_attachment_events(attachment: dict[str, Any]) -> list[TranscriptEvent]:
    kind = attachment.get("type")
    if kind == "queued_command":
        return [_read_incoming(join_text(attachment.get("prompt")), attachment.get("origin"))]
    call_id = str(attachment.get("toolUseID") or "")
    if kind == "hook_additional_context" or (kind == "hook_success" and attachment.get("content")):
        content = attachment.get("content")
        return [TranscriptEvent(EventKind.HOOK, "\n".join(map(str, content)) if isinstance(content, list) else str(content or ""), call_id=call_id)]
    if kind == "hook_blocking_error":
        error = attachment.get("blockingError")
        return [TranscriptEvent(EventKind.HOOK, str(error.get("blockingError") if isinstance(error, dict) else error), call_id=call_id)]
    return []


def _read_incoming(text: str, origin: Any) -> TranscriptEvent:
    """What reached the agent from outside, without what the app or Claude Code put around it."""
    source = origin.get("kind") if isinstance(origin, dict) else None
    if source == "human":
        while reminder := _APP_REMINDER.match(text):  # the app puts these before the user's words
            text = text[reminder.end() :]
        if LAUNCH_OPENING.match(text) or PROGRAM_TEXT_ENDING.search(text):
            typist = _TYPIST.search(text)
            return TranscriptEvent(EventKind.PROGRAM, text, speaker=typist[1] if typist else "named_agent_start")
        return TranscriptEvent(EventKind.USER, text)
    if source == "peer" and not SUBAGENT_REPORT_OPENING.match(text):
        if element := _PEER_MESSAGE.search(text):  # Claude Code puts its own notices before and after it
            text = element[0]
        sender = _SENDER.match(text)
        return TranscriptEvent(EventKind.PEER, text, speaker=sender[1] if sender else "another agent")
    return TranscriptEvent(EventKind.PROGRAM, text)


def _read_call(block: dict[str, Any]) -> TranscriptEvent:
    """The text is the command of a Bash call, the recipient and the message of a SendMessage call, and otherwise a line NAME: VALUE for each field,
    also of nested ones."""
    tool, given = str(block.get("name") or "?"), block.get("input")
    if tool == "Bash" and isinstance(given, dict):
        text = str(given.get("command") or "")
    elif tool == "SendMessage" and isinstance(given, dict):
        text = f"to {given.get('to')}: {given.get('message') or ''}"
    else:
        text = "\n".join(_list_fields(given))
    return TranscriptEvent(EventKind.CALL, text, tool=tool, call_id=str(block.get("id") or ""))


def _list_fields(value: Any, name: str = "") -> Iterator[str]:
    """Not as JSON, in which a quote or a line break in a text would look different. A nested field is named OUTER.INNER."""
    if isinstance(value, dict | list):
        for key, part in value.items() if isinstance(value, dict) else (("", part) for part in value):
            yield from _list_fields(part, ".".join(filter(None, (name, key))))
    elif isinstance(value, str) and _CREDENTIAL_FIELD.search(name):  # here, because a password has no shape that redact could know
        yield f"{name}: [REDACTED]"
    else:
        yield f"{name}: {value}"
