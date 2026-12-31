"""Claude Code PostToolUse hook for Bash: end a named agent's turn as soon as it has parked, so that it sends no further request for a closing line.

It ends the turn only after a park whose session handoff note is saved. The turn goes on when the agent may still have something to do: when the
user wrote to it lately, when another tool call stands beside the park, such as a message that may not have gone out, or when another
command in the same shell call says that something failed. The rules are in agent_systems__contract, section 21.

.claude/settings.json runs ~/NN's copy, and only if the hook's input holds the text named_agent_park, because the hook comes after every
Bash call of every session. It isn't a command for agents.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import is_own_session
from nn.agent_systems.named_agents.named_agent_park_helper import NAMED_AGENT_PARK_TOOL_NAME, did_user_write_lately
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths

END_THE_TURN = json.dumps({"continue": False, "stopReason": "parked"})


def find_JSON_objects(text: str) -> Iterator[dict[str, Any]]:
    """The JSON objects in a text that may hold anything else too, without those inside another one."""
    start = text.find("{")
    while start != -1:
        try:
            found, end = json.JSONDecoder().raw_decode(text, start)
            yield found
        except ValueError:
            end = start + 1
        start = text.find("{", end)


def has_parked(name: str, session_id: str, stdout: str) -> bool:
    """Whether named_agent_park for NAME says in stdout that a park has begun with the note of this session saved, and nothing in stdout gives reasons for a failure.

    An earlier session's output, which the agent may only be reading, names that session's note."""
    outputs = list(find_JSON_objects(stdout))
    parks = [output for output in outputs if output.get("name") == name and "hand_off" in output]
    if not parks or any(output.get("reasons") for output in outputs):
        return False
    park = parks[-1]
    return (
        park.get("output_state") == "parking"
        and park.get("dry_run") is False
        and park.get("warnings") == []
        and Path(park.get("note_file") or "").stem == session_id
    )


def is_only_tool_call(tool_use_id: object, transcript: Path) -> bool:
    """Whether the agent's message with this tool call holds no other one; False if the transcript doesn't have the call.

    Each part of a message has a line of its own in the transcript, and other lines can stand between them."""
    calls: dict[str, set[str]] = {}  # the IDs of the tool calls, by message ID
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"tool_use"' not in line:
                continue
            message = json.loads(line).get("message") or {}
            parts = message.get("content") if message.get("role") == "assistant" else None
            calls.setdefault(message.get("id", ""), set()).update(part["id"] for part in parts or [] if part.get("type") == "tool_use")
    return next((ids for ids in calls.values() if tool_use_id in ids), None) == {tool_use_id}


def run_park_turn_end_hook(hook_input: Mapping[str, Any], environment: Mapping[str, str], paths: NamedAgentStartPaths, now: float | None = None) -> str | None:
    """The text to print, which ends the turn, or None if the turn goes on. now is in Unix seconds; None means the real time."""
    name = environment.get("NN_AGENT_NAME")
    if not name or hook_input.get("agent_id") or not is_own_session(hook_input.get("session_id"), paths.session_record(name)):
        return None
    if NAMED_AGENT_PARK_TOOL_NAME not in hook_input["tool_input"]["command"] or not has_parked(
        name, hook_input["session_id"], hook_input["tool_response"]["stdout"]
    ):
        return None
    transcript = Path(hook_input["transcript_path"])
    try:
        if not is_only_tool_call(hook_input.get("tool_use_id"), transcript) or did_user_write_lately(transcript, time.time() if now is None else now):
            return None
    except (OSError, ValueError) as error:
        log_unusual_event(
            "93ce1679ae5b4ee50d29d72ca7094d15", "file_unusable", "The transcript of an agent that parked can't be read, so its turn goes on", error, agent=name
        )
        return None
    return END_THE_TURN


def main() -> int:
    try:
        output = run_park_turn_end_hook(json.load(sys.stdin), os.environ, NamedAgentStartPaths())
    except Exception as error:  # noqa: BLE001 - then the turn goes on, as it would without this hook
        log_unusual_event("45f9b652c15dfe81f3dac59403aa3362", "unexpected", "The hook that ends the turn after a park failed, so the turn goes on", error)
        return 0
    if output:
        print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
