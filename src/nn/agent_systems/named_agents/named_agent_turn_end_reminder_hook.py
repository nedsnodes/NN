"""Claude Code UserPromptSubmit hook: tell a named agent of the marker that ends a turn, if its last turn ended with a request only to close it.

named_agent_turn_end_hook ends a turn at the marker, so that the agent sends no such request. This hook adds a short text on that to the agent's
next prompt, so the text costs no turn of its own. The config's turn_end_reminder_agents names the agents that get it, each at most three times in
a session. The rules are in agent_systems__contract, section 25.

.claude/settings.json runs ~/NN's copy at every prompt of every session, but starts Python only for a named agent, and only if the config holds
turn_end_reminder_agents. It isn't a command for agents.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import is_own_session
from nn.agent_systems.named_agents.named_agent_park_helper import NAMED_AGENT_PARK_TOOL_NAME, NamedAgentParkPaths, did_user_write_lately
from nn.agent_systems.named_agents.named_agent_turn_end_hook import MARKER_COMMAND, has_failed
from nn.common.json_file__common import append_json_line, read_JSON_lines
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config
from nn.common.prompt_file__common import read_prompt_file
from nn.common.transcript_read__common import EventKind, join_text, list_record_events

CONFIG_KEY = "turn_end_reminder_agents"
REMINDER_FILE = Path(__file__).with_name("named_agent_turn_end_reminder__prompt.md")
LOG_NAME = "turn_end_reminders.jsonl"
MAX_REMINDERS_IN_A_SESSION = 3
CLOSING_TEXT_MAX_CHARACTERS = 300
HAND_OVER_COMMAND = re.compile(
    r"""\bgit(?:\s+-C\s+(?:"[^"]*"|'[^']*'|\S+))?\s+(?:commit|push|merge)(?![\w-])|send_named_agent_message|doc_change_list_apply|edit-replace"""
)


@dataclass(frozen=True)
class LastMessages:
    """The agent's last two messages in a transcript, each as its lines, and all lines from the first of them to the end."""

    before_closing: list[dict[str, Any]]
    closing: list[dict[str, Any]]
    lines: list[dict[str, Any]]


def is_agent_line(line: Mapping[str, Any]) -> bool:
    return line.get("type") == "assistant" and line["message"].get("model") != "<synthetic>"


def read_last_messages(transcript: Path) -> LastMessages | None:
    """None if the agent has written fewer than two messages. Reads the lines from the end, because a transcript can have tens of megabytes."""
    lines: list[dict[str, Any]] = []
    messages: dict[str, list[dict[str, Any]]] = {}  # by ID, last one first
    for text in reversed(transcript.read_bytes().split(b"\n")):
        try:
            line = json.loads(text)
        except ValueError:  # empty, damaged or not written to its end
            continue
        if line.get("isSidechain"):
            continue
        if is_agent_line(line):
            message_id = line["message"]["id"]
            if message_id not in messages and len(messages) == 2:
                break
            messages.setdefault(message_id, []).insert(0, line)
        lines.insert(0, line)
    if len(messages) < 2:
        return None
    closing, before_closing = messages.values()
    return LastMessages(before_closing, closing, lines[lines.index(before_closing[0]) :])


def list_parts(message: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [part for line in message for part in line["message"]["content"]]


def list_calls(message: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Also those of tools that run at Anthropic, such as the advisor."""
    return [part for part in list_parts(message) if part["type"] in ("tool_use", "server_tool_use")]


def read_command(call: Mapping[str, Any]) -> str:
    return call["input"].get("command", "") if call["name"] == "Bash" else ""


def is_closing_request(message: list[dict[str, Any]]) -> bool:
    calls = list_calls(message)
    if calls:
        return len(calls) == 1 and read_command(calls[0]).strip() == MARKER_COMMAND
    return len(join_text(list_parts(message)).strip()) <= CLOSING_TEXT_MAX_CHARACTERS


def is_hand_over(call: Mapping[str, Any]) -> bool:
    """Whether the agent can wait after this call, because its result matters only if it failed."""
    runs_in_background = call["input"].get("run_in_background")
    if call["name"] == "Agent":  # which runs in the background unless the call says otherwise
        return runs_in_background is not False
    if call["name"] == "Bash":
        return runs_in_background is True or HAND_OVER_COMMAND.search(read_command(call)) is not None
    return call["name"] == "SendMessage"


def has_handed_over(calls: list[dict[str, Any]], lines: list[dict[str, Any]]) -> bool:
    """Whether the message with these calls only handed work over, and did so without a failure."""
    if not calls or not all(is_hand_over(call) for call in calls) or any(NAMED_AGENT_PARK_TOOL_NAME in read_command(call) for call in calls):
        return False
    results = {event.call_id: event for line in lines for event in list_record_events(line) if event.kind in (EventKind.RESULT, EventKind.FAILED)}
    return all(call["id"] in results and not has_failed(results[call["id"]]) for call in calls)


def brings_a_message(line: Mapping[str, Any]) -> bool:
    """Whether something else than the results of tool calls reached the agent with this line."""
    if line.get("type") == "attachment":
        return line["attachment"].get("type") == "queued_command"
    if line.get("type") != "user":
        return False
    content = line["message"]["content"]
    return isinstance(content, str) or any(part["type"] != "tool_result" for part in content)


def find_needless_closing_request(transcript: Path) -> list[dict[str, Any]] | None:
    """The agent's last message, if it only closed a turn that the marker could have ended one request earlier."""
    last = read_last_messages(transcript)
    if last is None or not is_closing_request(last.closing) or not has_handed_over(list_calls(last.before_closing), last.lines):
        return None
    if any(brings_a_message(line) for line in last.lines[: last.lines.index(last.closing[0])]):
        return None
    closed_at = datetime.fromisoformat(last.closing[-1]["timestamp"]).timestamp()
    # Last, because it reads the whole transcript.
    return None if did_user_write_lately(transcript, closed_at, ignore_later=True) else last.closing


def gets_reminders(name: str, config_file: Path) -> bool:
    agents = read_nn_agents_config(config_file).get(CONFIG_KEY, []) if config_file.exists() else []
    if not isinstance(agents, list) or not all(isinstance(agent, str) for agent in agents):
        raise NnAgentsConfigError(f"{CONFIG_KEY} in {config_file} isn't a list of names")
    return name in agents


def run_turn_end_reminder_hook(
    hook_input: Mapping[str, Any], environment: Mapping[str, str], paths: NamedAgentParkPaths, now: float | None = None
) -> str | None:
    """The text to print, or None for nothing. now is the time for the log, in Unix seconds; None means the real time."""
    session_id, transcript = hook_input["session_id"], Path(hook_input["transcript_path"])
    name = environment.get("NN_AGENT_NAME")
    if not name or not is_own_session(session_id, paths.session_record(name)) or not gets_reminders(name, paths.config) or not transcript.exists():
        return None
    log = paths.state_folder / LOG_NAME
    reminded = [reminder["message_id"] for reminder in read_JSON_lines(log) if reminder["session_id"] == session_id]
    if len(reminded) >= MAX_REMINDERS_IN_A_SESSION:
        return None
    closing = find_needless_closing_request(transcript)
    if closing is None or (message_id := closing[0]["message"]["id"]) in reminded:
        return None
    reminder = read_prompt_file(REMINDER_FILE).strip()
    at = datetime.fromtimestamp(time.time() if now is None else now, UTC).isoformat()
    append_json_line(log, {"at": at, "agent": name, "session_id": session_id, "message_id": message_id})
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": reminder}})


def main(stdin: IO[str] = sys.stdin, stdout: IO[str] = sys.stdout, environ: Mapping[str, str] = os.environ, paths: NamedAgentParkPaths | None = None) -> int:
    try:
        output = run_turn_end_reminder_hook(json.load(stdin), environ, paths or NamedAgentParkPaths())
    except Exception as error:  # noqa: BLE001 - the agent goes on without a reminder
        log_unusual_event(
            "3be31b3506be7a76bf32744b11690dd1",
            "unexpected",
            "The hook that reminds agents of the marker that ends a turn failed, so nobody was reminded",
            error,
        )
        return 0
    if output:
        stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
