"""Claude Code PostToolBatch hook: end the turn of a named agent that only waits, so that it sends no further request for a closing line.

The agent asks for it with a marker, echo named_agent_turn_end, behind its last command or as a Bash call beside its last calls. The turn goes on
if any call of that message failed, if one of them is a park, which has a hook of its own, or if the user wrote to the agent lately. The rules are
in agent_systems__contract, section 24.

.claude/settings.json runs ~/NN's copy, and only if the hook's input holds the text named_agent_turn_end, because the hook comes after every
message with tool calls of every session. It isn't a command for agents.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import is_own_session
from nn.agent_systems.named_agents.named_agent_park_helper import NAMED_AGENT_PARK_TOOL_NAME, did_user_write_lately
from nn.agent_systems.named_agents.named_agent_park_turn_end_hook import find_JSON_objects
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths
from nn.common.transcript_read__common import EventKind, TranscriptEvent, list_record_events

MARKER = "named_agent_turn_end"
MARKER_COMMAND = f"echo {MARKER}"
FOLDER_RESET_OPENING = "Shell cwd was reset to "  # Claude Code adds such a line after a command that leaves the allowed folders
END_THE_TURN = json.dumps({"continue": False, "stopReason": "turn ended by the agent"})
RESULTS_WAIT_S = 2  # Claude Code usually writes the results to the transcript about 0.2 seconds after it has started the hook
RESULTS_LOOK_EVERY_S = 0.25


def read_command(call: Mapping[str, Any]) -> str:
    """The command of a Bash call; "" for any other call, and for a Bash call that came without one and so failed."""
    return call["tool_input"].get("command", "").strip() if call["tool_name"] == "Bash" else ""


def has_marker_command(call: Mapping[str, Any]) -> bool:
    command = read_command(call)
    return command == MARKER_COMMAND or f"&& {MARKER_COMMAND}" in command


def ends_with_marker(result: str) -> bool:
    lines = [line for line in result.splitlines() if line.strip() and not line.startswith(FOLDER_RESET_OPENING)]
    return bool(lines) and lines[-1] == MARKER


def has_failed(result: TranscriptEvent) -> bool:
    """Whether a call failed. Claude Code reports a refused SendMessage only by a JSON object in its text."""
    return result.kind == EventKind.FAILED or any(output.get("success") is False or output.get("reasons") for output in find_JSON_objects(result.text))


def read_results(call_ids: set[str], transcript: Path) -> dict[str, TranscriptEvent]:
    """The results of these tool calls that the transcript has by now, by the call's ID."""
    results = {}
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"tool_result"' not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:  # Claude Code is still writing the line, or it is damaged
                continue
            results.update((event.call_id, event) for event in list_record_events(record) if event.call_id in call_ids and event.kind != EventKind.CALL)
    return results


def wait_for_results(call_ids: set[str], transcript: Path, sleep: Callable[[float], object]) -> dict[str, TranscriptEvent] | None:
    """The results of all these tool calls, by the call's ID, or None if one is still missing after RESULTS_WAIT_S."""
    waited_s = 0.0
    while (results := read_results(call_ids, transcript)).keys() != call_ids:
        if waited_s >= RESULTS_WAIT_S:
            return None
        sleep(RESULTS_LOOK_EVERY_S)
        waited_s += RESULTS_LOOK_EVERY_S
    return results


def run_turn_end_hook(
    hook_input: Mapping[str, Any],
    environment: Mapping[str, str],
    paths: NamedAgentStartPaths,
    now: float | None = None,
    sleep: Callable[[float], object] = time.sleep,
) -> str | None:
    """The text to print, which ends the turn, or None if the turn goes on. now is in Unix seconds; None means the real time."""
    name = environment.get("NN_AGENT_NAME")
    if not name or hook_input.get("agent_id") or not is_own_session(hook_input["session_id"], paths.session_record(name)):
        return None
    transcript, calls = Path(hook_input["transcript_path"]), hook_input["tool_calls"]
    marker_ids = {call["tool_use_id"] for call in calls if has_marker_command(call)}
    if not marker_ids or any(NAMED_AGENT_PARK_TOOL_NAME in read_command(call) for call in calls):
        return None
    try:
        results = wait_for_results({call["tool_use_id"] for call in calls}, transcript, sleep)
        if results is None or any(has_failed(result) for result in results.values()):
            return None
        if not any(ends_with_marker(results[marker_id].text) for marker_id in marker_ids):
            return None
        if did_user_write_lately(transcript, time.time() if now is None else now):
            return None
    except (OSError, ValueError) as error:
        log_unusual_event(
            "756e494efca036a6f4641aa7853a1cb9",
            "file_unusable",
            "The transcript of an agent that ends its turn can't be read, so its turn goes on",
            error,
            agent=name,
        )
        return None
    return END_THE_TURN


def main() -> int:
    try:
        output = run_turn_end_hook(json.load(sys.stdin), os.environ, NamedAgentStartPaths())
    except Exception as error:  # noqa: BLE001 - then the turn goes on, as it would without this hook
        log_unusual_event(
            "1e3a11619bc515974f5af3bb6aedbf25", "unexpected", "The hook that ends the turn of an agent that waits failed, so the turn goes on", error
        )
        return 0
    if output:
        print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
