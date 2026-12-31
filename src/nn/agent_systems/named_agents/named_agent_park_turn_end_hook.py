"""Claude Code PostToolUse hook for Bash: end a named agent's turn as soon as it has parked, so that it sends no further request for a closing line.

It ends the turn only after a park whose session handoff note is saved, and never when the user wrote to the agent lately, because the agent may
still owe them an answer. The rules are in agent_systems__contract, section 21.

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


def has_parked(name: str, stdout: str) -> bool:
    """Whether the last output of named_agent_park for NAME in stdout says that a park with a saved note has begun, with nothing left to do."""
    outputs = [found for found in find_JSON_objects(stdout) if found.get("name") == name and "hand_off" in found]
    if not outputs:
        return False
    park = outputs[-1]
    return park.get("output_state") == "parking" and park.get("dry_run") is False and bool(park.get("note_file")) and park.get("warnings") == []


def run_park_turn_end_hook(hook_input: Mapping[str, Any], environment: Mapping[str, str], paths: NamedAgentStartPaths, now: float | None = None) -> str | None:
    """The text to print, which ends the turn, or None if the turn goes on. now is in Unix seconds; None means the real time."""
    name = environment.get("NN_AGENT_NAME")
    if not name or hook_input.get("agent_id") or not is_own_session(hook_input.get("session_id"), paths.session_record(name)):
        return None
    if NAMED_AGENT_PARK_TOOL_NAME not in hook_input["tool_input"]["command"] or not has_parked(name, hook_input["tool_response"]["stdout"]):
        return None
    try:
        return None if did_user_write_lately(Path(hook_input["transcript_path"]), time.time() if now is None else now) else END_THE_TURN
    except (OSError, ValueError):
        return None


def main() -> int:
    try:
        output = run_park_turn_end_hook(json.load(sys.stdin), os.environ, NamedAgentStartPaths())
    except Exception as error:  # noqa: BLE001 - then the turn goes on, as it would without this hook
        print(f"named_agent_park_turn_end_hook: {type(error).__name__}: {error}", file=sys.stderr)
        return 0
    if output:
        print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
