"""Tests what section 24 of agent_systems__contract promises: the marker on an agent's last calls ends its turn, unless the agent must see something first."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_turn_end_hook import run_turn_end_hook
from nn.agent_systems.named_agents.tests.hooks_that_end_a_turn__common import (
    RegisteredHook,
    agent_wrote,
    assert_ends_the_turn,
    record,
    user_wrote,
    user_wrote_unread,
)

NAME, SESSION_ID, ANOTHER_ID = "trial", "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8", "11111111-2222-4333-8444-555555555555"
NOW = datetime(2026, 12, 31, 20, tzinfo=UTC)
MARKER = "named_agent_turn_end"
REFUSED_REPORT = json.dumps({"output_state": "refused", "changed": False, "reasons": ["The quote isn't in the file."], "warnings": []}, indent=2)
SAVED_REPORT = json.dumps({"output_state": "saved", "changed": True, "reasons": [], "warnings": []}, indent=2)
IN_BACKGROUND = "Command running in background with ID: b1. You will be notified when it completes."


class Call:
    """One tool call with its result. Claude Code gives a Bash result as a text with is_error, and that of most other tools as a list of parts without it."""

    def __init__(self, tool, tool_input, result, **is_error):
        self.tool, self.tool_input, self.result, self.is_error = tool, tool_input, result, is_error


def bash(command, result, *, failed=False, **more):
    return Call("Bash", {"command": command, **more}, result, is_error=failed)


def send_message(**result):
    parts = [{"type": "text", "text": json.dumps(result, separators=(",", ":"))}]
    return Call("SendMessage", {"to": "agy_manager", "message": "It is reviewed."}, parts)


SENT = send_message(success=True, message="It is in that session's inbox.")
REFUSED = send_message(success=False, message="No agent named 'agy_manager' is reachable.")
THE_MARKER = bash(f"echo {MARKER}", MARKER)
FAILED = bash("git push", "Exit code 1\n! [rejected]", failed=True)


class LastCalls:
    """trial's message with its last calls, just after they ended. A test changes one thing in it."""

    def __init__(self, box):
        self.box = box
        box.worktree.mkdir(parents=True, exist_ok=True)
        box.start_session(status="busy", sessionId=SESSION_ID)
        box.write_record(SESSION_ID)
        self.environment = {"NN_AGENT_NAME": NAME}
        self.hook_input = {"session_id": SESSION_ID, "cwd": str(box.worktree), "hook_event_name": "PostToolBatch"}
        self.messages = [user_wrote(NOW - timedelta(seconds=3_601)), agent_wrote(NOW - timedelta(minutes=5))]
        self.earlier_calls, self.slept = [bash("git fetch", "")], []
        self.make(SENT, THE_MARKER)

    def make(self, *calls, late=None, written=0):
        """These are the calls of the message. late is one of them: only this many characters of its result's line are in the transcript yet."""
        self.late, self.written = calls.index(late) if late else None, written
        self.hook_input["tool_calls"] = [
            {"tool_name": call.tool, "tool_input": call.tool_input, "tool_use_id": f"toolu_last_{number}", "tool_response": call.result}
            for number, call in enumerate(calls)
        ]
        self.calls = calls
        self.write_transcript()

    def write_transcript(self):
        lines, late_line = [json.dumps(message) for message in self.messages], ""
        for message, calls in (("earlier", self.earlier_calls), ("last", self.calls)):
            for number, call in enumerate(calls):
                call_id = f"toolu_{message}_{number}"
                said = record("assistant", NOW, [{"type": "tool_use", "id": call_id, "name": call.tool, "input": call.tool_input}])
                said["message"]["id"] = f"msg_{message}"
                result = json.dumps(record("user", NOW, [{"type": "tool_result", "tool_use_id": call_id, "content": call.result, **call.is_error}]))
                lines.append(json.dumps(said))
                if message == "last" and number == self.late:
                    late_line = result[: self.written]
                else:
                    lines.append(result)
        text = "".join(f"{line}\n" for line in lines) + late_line
        self.hook_input["transcript_path"] = str(self.box.write_transcript(SESSION_ID, text=text))

    def got(self, *messages):
        self.messages = messages
        self.write_transcript()

    def run_hook(self, *, result_comes=False):
        """result_comes: the late result reaches the transcript during the hook's first sleep."""

        def sleep(seconds):
            self.slept.append(seconds)
            assert sum(self.slept) < 10
            if result_comes:
                self.late = None
                self.write_transcript()

        before = self.box.files_and_contents()
        printed = run_turn_end_hook(self.hook_input, self.environment, self.box.start_paths, now=NOW.timestamp(), sleep=sleep)
        assert result_comes or self.box.files_and_contents() == before
        return printed


@pytest.fixture
def last(box_without_git):
    return LastCalls(box_without_git)


def failed_in_an_earlier_message(last):
    last.earlier_calls = [FAILED, REFUSED]
    last.write_transcript()


ENDS_THE_TURN = {
    "a message that was sent, and the marker": lambda last: None,
    "the marker alone, with space around it": lambda last: last.make(bash(f"  echo {MARKER}\n", MARKER)),
    "the marker before another call": lambda last: last.make(THE_MARKER, SENT),
    "a report that was saved": lambda last: last.make(bash("reader_report save", SAVED_REPORT), THE_MARKER),
    "a reason inside another object": lambda last: last.make(bash("cat reports.json", json.dumps({"reports": [json.loads(REFUSED_REPORT)]})), THE_MARKER),
    "a command and a subagent in the background": lambda last: last.make(
        bash("sleep 900", IN_BACKGROUND, run_in_background=True),
        Call("Agent", {"prompt": "Check the plan."}, [{"type": "text", "text": "Async agent launched successfully."}]),
        THE_MARKER,
    ),
    "a failure in an earlier message": failed_in_an_earlier_message,
}


@pytest.mark.parametrize("change", ENDS_THE_TURN.values(), ids=ENDS_THE_TURN)
def test_the_marker_ends_the_turn(last, change):
    change(last)
    assert_ends_the_turn(last.run_hook())


@pytest.mark.parametrize(("late", "written"), [(SENT, 0), (THE_MARKER, 60)], ids=["the other call's", "half of the marker's"])
def test_the_hook_waits_two_seconds_for_a_result_that_isnt_in_the_transcript(last, late, written):
    last.make(SENT, THE_MARKER, late=late, written=written)
    assert not last.run_hook()
    assert 1.99 < sum(last.slept) < 3
    assert_ends_the_turn(last.run_hook(result_comes=True))


THREE_HOURS_AGO = NOW - timedelta(hours=3)
THE_TURN_GOES_ON = {
    "no marker": lambda last: last.make(SENT),
    "a command that searches for the marker": lambda last: last.make(bash(f"grep -oh {MARKER} notes.md", MARKER)),
    "the marker behind a command": lambda last: last.make(bash(f"git fetch && echo {MARKER}", MARKER)),
    "another tool's input that quotes the marker": lambda last: last.make(
        Call("SendMessage", {"to": "agy_manager", "message": f"echo {MARKER}"}, [{"type": "text", "text": MARKER}])
    ),
    "the marker failed": lambda last: last.make(SENT, bash(f"echo {MARKER}", "The hook refused it.", failed=True)),
    "a park beside the marker": lambda last: last.make(bash("python -m nn.agent_systems.named_agents.named_agent_park trial nn-claude", "{}"), THE_MARKER),
    "a call before the marker failed": lambda last: last.make(FAILED, THE_MARKER),
    "a call after the marker failed": lambda last: last.make(THE_MARKER, FAILED),
    "a refused message": lambda last: last.make(REFUSED, THE_MARKER),
    "a refused message between others": lambda last: last.make(SENT, REFUSED, SENT, THE_MARKER),
    "a refused report among other text": lambda last: last.make(
        bash("reader_report save A; reader_report save B; date", f"Two reports.\n{SAVED_REPORT}\n{REFUSED_REPORT}\nThu Dec 31"), THE_MARKER
    ),
    "a subagent's call": lambda last: last.hook_input.update(agent_id="a1b2c3d4", agent_type="general-purpose"),
    "no named agent": lambda last: last.environment.clear(),
    "another session": lambda last: last.hook_input.update(session_id=ANOTHER_ID),
    "the user wrote last, long ago": lambda last: last.got(agent_wrote(NOW - timedelta(hours=4)), user_wrote(THREE_HOURS_AGO)),
    "only a background command's end came after the user's message": lambda last: last.got(
        user_wrote(THREE_HOURS_AGO),
        record("user", NOW - timedelta(minutes=5), "<task-notification>\ndone</task-notification>", origin={"kind": "task-notification"}),
    ),
    "the user wrote within the hour": lambda last: last.got(user_wrote(NOW - timedelta(seconds=3_599)), agent_wrote(NOW - timedelta(minutes=5))),
    "the user wrote what the session never read": lambda last: last.got(
        agent_wrote(NOW - timedelta(minutes=10)), user_wrote_unread(NOW - timedelta(minutes=8)), agent_wrote(NOW - timedelta(minutes=2))
    ),
    "no transcript": lambda last: Path(last.hook_input["transcript_path"]).unlink(),
}


@pytest.mark.parametrize("change", THE_TURN_GOES_ON.values(), ids=THE_TURN_GOES_ON)
def test_in_every_other_case_the_turn_goes_on(last, change):
    change(last)
    assert not last.run_hook()


def test_a_failure_that_reaches_the_transcript_late_is_seen(last):
    last.make(FAILED, THE_MARKER, late=FAILED)
    assert not last.run_hook(result_comes=True)


def test_claude_code_runs_the_hook_and_starts_no_python_without_the_marker(last, tmp_path):
    hook = RegisteredHook(last.box, tmp_path, "PostToolBatch", "named_agent_turn_end_hook", NAME)
    now = datetime.now(UTC)
    last.got(user_wrote(now - timedelta(hours=2)), agent_wrote(now - timedelta(minutes=5)))
    assert_ends_the_turn(hook.run(last.hook_input))
    hook.run(last.hook_input, with_small_programs=True)
    assert hook.python_calls.exists()  # so the check below can fail
    hook.python_calls.unlink()

    last.make(REFUSED, THE_MARKER)
    assert hook.run(last.hook_input) == ""

    last.make(SENT)
    assert MARKER not in json.dumps(last.hook_input)
    assert hook.run(last.hook_input, with_small_programs=True) == "" and not hook.python_calls.exists()
