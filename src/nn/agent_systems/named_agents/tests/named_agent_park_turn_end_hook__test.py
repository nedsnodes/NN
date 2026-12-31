"""Tests what section 21 of agent_systems__contract promises: a park with a saved note ends the agent's turn, and nothing else does."""

import io
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_park import main as park_main
from nn.agent_systems.named_agents.named_agent_park_turn_end_hook import run_park_turn_end_hook
from nn.agent_systems.named_agents.named_agent_start_inputs import NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE
from nn.agent_systems.named_agents.tests.waiting_messages_in_transcripts__common import deliver_at_a_prompt, keep

REPOSITORY = next(folder for folder in Path(__file__).resolve().parents if (folder / ".claude" / "settings.json").is_file())
NAME, ACCOUNT = "trial", "test-account"
SESSION_ID, ANOTHER_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8", "11111111-2222-4333-8444-555555555555"
NOW = datetime(2026, 12, 30, 20, tzinfo=UTC)
PARK_COMMAND = f"uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park {NAME} {ACCOUNT} --note - <<'END_OF_NOTE'\nNOTE\nEND_OF_NOTE"
ANOTHER_OBJECT = json.dumps({"output_state": "saved", "name": NAME, "changed": True, "reasons": [], "warnings": []}, indent=2)
REFUSED_REPORT = json.dumps({"output_state": "refused", "changed": False, "reasons": ["The quote isn't in the file."], "warnings": []}, indent=2)
PARK_CALL_ID, PARK_MESSAGE_ID = "toolu_park", "msg_park"


def user_wrote(moment):
    return record("user", moment, "Please go on.", origin={"kind": "human"})


def agent_wrote(moment):
    message = '<cross-session-message from="uds:/tmp/1.sock" from-name="agy_manager" from-mode="bypass">\nPlease review.\n</cross-session-message>'
    origin = {"kind": "peer", "from": "uds:/tmp/1.sock", "name": "agy_manager"}
    return record("user", moment, f"Another Claude session sent a message:\n{message}", origin=origin, isMeta=True)


def record(role, moment, content, **fields):
    timestamp = moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"type": role, "timestamp": timestamp, "message": {"role": role, "content": content}, **fields}


def user_wrote_unread(moment):
    """A message of the user's that Claude Code queued and never passed on to the session."""
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": user_wrote(moment)["timestamp"], "content": "Please stay here."}


def agent_said(block, message_id, minutes_ago=0):
    """One line of a message of trial's. Claude Code writes each block of a message on a line of its own, with the message's ID."""
    line = record("assistant", NOW - timedelta(minutes=minutes_ago), [block])
    line["message"]["id"] = message_id
    return line


def sends_a_message(call_id, message_id, minutes_ago=0):
    call = {"type": "tool_use", "id": call_id, "name": "SendMessage", "input": {"to": "agy_manager", "message": "It is reviewed."}}
    return agent_said(call, message_id, minutes_ago)


def result_of(call_id, minutes_ago=0):
    return record("user", NOW - timedelta(minutes=minutes_ago), [{"type": "tool_result", "tool_use_id": call_id, "content": "It arrived."}])


ANOTHER_CALL = sends_a_message("toolu_beside_the_park", PARK_MESSAGE_ID)


class ParkingTurn:
    """The turn in which trial ran the park command, just after that command. A test changes one thing in it."""

    def __init__(self, box, capsys, monkeypatch):
        self.box, self.capsys, self.monkeypatch = box, capsys, monkeypatch
        box.start_session(status="busy", sessionId=SESSION_ID)
        box.write_record(SESSION_ID)
        self.environment = {"NN_AGENT_NAME": NAME}
        self.hook_input = {
            "session_id": SESSION_ID,
            "cwd": str(box.worktree),
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": PARK_COMMAND, "description": "Park"},
            "tool_response": {"stdout": "", "stderr": "", "interrupted": False, "isImage": False},
            "tool_use_id": PARK_CALL_ID,
        }
        self.write_transcript()
        self.park("--note", "-")

    def write_transcript(self, *messages, before_the_park=(), after_the_park=()):
        """What trial got, and then its last two messages: one with a SendMessage, and the one that holds the park, with these lines around that call."""
        park = {"type": "tool_use", "id": PARK_CALL_ID, "name": "Bash", "input": self.hook_input["tool_input"]}
        records = [
            *(messages or (user_wrote(NOW - timedelta(seconds=3_601)), agent_wrote(NOW - timedelta(minutes=5)))),
            sends_a_message("toolu_earlier", "msg_earlier", minutes_ago=2),
            result_of("toolu_earlier", minutes_ago=2),
            agent_said({"type": "text", "text": "Nothing is open, so I park."}, PARK_MESSAGE_ID),
            *before_the_park,
            agent_said(park, PARK_MESSAGE_ID),
            *after_the_park,
        ]
        self.hook_input["transcript_path"] = str(self.box.write_transcript(SESSION_ID, text="".join(json.dumps(each) + "\n" for each in records)))

    def park(self, *options, note="- Nothing is open.\n"):
        """The real command prints the object that the hook then finds. Returns it."""
        self.monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(note.encode()), encoding="utf-8"))
        self.box.tmux = {NAME}
        park_main([NAME, ACCOUNT, *options], paths=self.box.park_paths, run=self.box.run, python="PY")
        self.stdout = self.capsys.readouterr().out
        return json.loads(self.stdout)

    @property
    def stdout(self):
        return self.hook_input["tool_response"]["stdout"]

    @stdout.setter
    def stdout(self, text):
        self.hook_input["tool_response"]["stdout"] = text

    def change_object(self, **fields):
        self.stdout = json.dumps({**json.loads(self.stdout), **fields}, indent=2) + "\n"

    def run_hook(self):
        before = self.box.files_and_contents()
        printed = run_park_turn_end_hook(self.hook_input, self.environment, self.box.start_paths, now=NOW.timestamp())
        assert self.box.files_and_contents() == before
        return printed


@pytest.fixture
def turn(box, capsys, monkeypatch):
    return ParkingTurn(box, capsys, monkeypatch)


def assert_ends_the_turn(printed):
    output = json.loads(printed)
    assert output["continue"] is False and isinstance(output["stopReason"], str) and output["stopReason"].strip()


ENDS_THE_TURN = {
    "the ordinary case": lambda turn: None,
    "the user never wrote": lambda turn: turn.write_transcript(agent_wrote(NOW - timedelta(minutes=5))),
    "other output around the object": lambda turn: setattr(turn, "stdout", f"{ANOTHER_OBJECT}\nOne report is saved.\n{turn.stdout}All done.\n"),
}


@pytest.mark.parametrize("change", ENDS_THE_TURN.values(), ids=ENDS_THE_TURN)
def test_a_park_with_a_saved_note_ends_the_turn(turn, change):
    change(turn)
    assert_ends_the_turn(turn.run_hook())


THREE_HOURS_AGO = NOW - timedelta(hours=3)
LAUNCH_COMMANDS_LAST_LINE = NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE.read_text()


def user_wrote_and_then_came(text, **fields):
    """A text that doesn't count as a message, right after the user's last one."""
    return lambda turn: turn.write_transcript(user_wrote(THREE_HOURS_AGO), record("user", NOW - timedelta(minutes=5), text, **fields))


def user_wrote_and_got_a_waiting_message(turn):
    """The hook adds the message to the user's own prompt, as it does with each that can wait."""
    keep(turn.box, "agy_manager", NAME, "Please review.", THREE_HOURS_AGO - timedelta(hours=1))
    added = {"type": "hook_additional_context", "content": [deliver_at_a_prompt(turn.box, NAME)], "hookEvent": "UserPromptSubmit"}
    assert "Please review." in added["content"][0]
    turn.box.write_record(SESSION_ID)
    prompt = user_wrote(THREE_HOURS_AGO)
    turn.write_transcript(prompt, {"type": "attachment", "timestamp": prompt["timestamp"], "attachment": added})


def user_wrote_unread_and_then_came(*messages):
    """The user's message is 8 minutes old."""
    before = [agent_wrote(NOW - timedelta(minutes=10)), user_wrote_unread(NOW - timedelta(minutes=8))]
    return lambda turn: turn.write_transcript(*before, *messages)


RESTART_PROMPT = record(
    "user", NOW - timedelta(minutes=5), f"You were restarted after a probable crash.\n\n{LAUNCH_COMMANDS_LAST_LINE}", origin={"kind": "human"}
)


def prints_the_park_of_an_earlier_session(turn):
    """trial runs a new session, and reads there what the park of its earlier one had printed."""
    turn.box.start_session(status="busy", sessionId=ANOTHER_ID)
    turn.box.write_record(ANOTHER_ID)
    output = turn.park("--note", "-")
    assert output["output_state"] == "parking" and Path(output["note_file"]).stem == ANOTHER_ID and not output["warnings"]
    turn.box.start_session(status="busy", sessionId=SESSION_ID)
    turn.box.write_record(SESSION_ID)


def is_refused(turn):
    (turn.box.worktree / "new").write_text("new")
    output = turn.park("--note", "-")
    assert output["output_state"] == "not_ready_to_park" and output["note_file"]


def ends_with_error(turn):
    turn.box.answers.append(lambda command: subprocess.CompletedProcess(command, 1, "", "it failed") if command[0] == "git" else None)
    output = turn.park("--note", "-")
    turn.box.answers.clear()
    assert output["output_state"] == "error" and output["note_file"]


def hands_off(turn):
    output = turn.park("--hand-off", "--note", "-")
    assert output["output_state"] == "handing_off" and output["note_file"] and not output["warnings"]


def is_a_dry_run(turn):
    output = turn.park("--dry-run", "--note", "-")
    assert output["output_state"] == "parking" and output["note_file"] and not output["warnings"]


def saves_no_note(turn):
    output = turn.park()
    assert output["output_state"] == "parking" and "note_file" not in output and not output["warnings"]


def has_an_empty_note(turn):
    output = turn.park("--note", "-", note="")
    assert output["output_state"] == "parking" and output["note_file"] is None and output["warnings"]


THE_TURN_GOES_ON = {
    "a hand-off": hands_off,
    "a refused park": is_refused,
    "a park that ends with error": ends_with_error,
    "a dry run": is_a_dry_run,
    "a park without --note": saves_no_note,
    "an empty note": has_an_empty_note,
    "a warning": lambda turn: turn.change_object(warnings=["The helper of an earlier park didn't end."]),
    "the object of an earlier session": prints_the_park_of_an_earlier_session,
    "the object of another agent": lambda turn: turn.change_object(name="trial_coder"),
    "a subagent's call": lambda turn: turn.hook_input.update(agent_id="a1b2c3d4", agent_type="general-purpose"),
    "no named agent": lambda turn: turn.environment.clear(),
    "another session": lambda turn: turn.hook_input.update(session_id=ANOTHER_ID),
    "another call before the park, with its result": lambda turn: turn.write_transcript(before_the_park=[ANOTHER_CALL, result_of("toolu_beside_the_park")]),
    "another call before the park, without a result": lambda turn: turn.write_transcript(before_the_park=[ANOTHER_CALL]),
    "another call after the park": lambda turn: turn.write_transcript(after_the_park=[ANOTHER_CALL]),
    "no tool_use_id": lambda turn: turn.hook_input.pop("tool_use_id"),
    "a tool_use_id that no call has": lambda turn: turn.hook_input.update(tool_use_id="toolu_unknown"),
    "a refused report before the park's object": lambda turn: setattr(turn, "stdout", f"{REFUSED_REPORT}\n{turn.stdout}"),
    "a refused report after the park's object": lambda turn: setattr(turn, "stdout", f"{turn.stdout}{REFUSED_REPORT}\n"),
    "another command": lambda turn: turn.hook_input["tool_input"].update(command="cat output.json"),
    "no JSON object": lambda turn: setattr(turn, "stdout", "The park has begun.\n"),
    "the user wrote last, long ago": lambda turn: turn.write_transcript(agent_wrote(NOW - timedelta(hours=4)), user_wrote(THREE_HOURS_AGO)),
    "only a waiting message came after the user's": user_wrote_and_got_a_waiting_message,
    "only a program's text came after the user's": user_wrote_and_then_came(f"You had parked.\n\n{LAUNCH_COMMANDS_LAST_LINE}", origin={"kind": "human"}),
    "only a subagent's report came after the user's": user_wrote_and_then_came(
        "<task-notification>\ndone</task-notification>", origin={"kind": "task-notification"}
    ),
    "the user wrote within the hour": lambda turn: turn.write_transcript(user_wrote(NOW - timedelta(seconds=3_599)), agent_wrote(NOW - timedelta(minutes=5))),
    "the user wrote what the session never read, and then an agent": user_wrote_unread_and_then_came(agent_wrote(NOW - timedelta(minutes=2))),
    "the user wrote what the session never read, and then came a restart and an agent": user_wrote_unread_and_then_came(
        RESTART_PROMPT, agent_wrote(NOW - timedelta(minutes=2))
    ),
    "no transcript": lambda turn: Path(turn.hook_input["transcript_path"]).unlink(),
}


@pytest.mark.parametrize("change", THE_TURN_GOES_ON.values(), ids=THE_TURN_GOES_ON)
def test_in_every_other_case_the_turn_goes_on(turn, change):
    change(turn)
    assert not turn.run_hook()


def test_claude_code_runs_the_hook_and_starts_no_python_after_other_commands(turn, tmp_path):
    """Runs the command in .claude/settings.json, which may hide errors, so that only its output shows whether it worked."""
    groups = json.loads((REPOSITORY / ".claude" / "settings.json").read_text())["hooks"]["PostToolUse"]
    [(group, command)] = [(group, hook["command"]) for group in groups for hook in group["hooks"] if "named_agent_park_turn_end_hook" in hook["command"]]
    assert group.get("matcher", "") in ("", "*") or re.fullmatch(group["matcher"], "Bash")
    calls, programs = tmp_path / "calls", tmp_path / "programs"
    (programs / "bin").mkdir(parents=True)
    for program in ("uv", "python", "python3"):
        (programs / "bin" / program).write_text(f'#!/bin/sh\necho "{program} $*" >> "{calls}"\n')
        (programs / "bin" / program).chmod(0o755)

    def run_registered_hook(*, with_small_programs=False):
        home = tmp_path / ("home_with_small_programs" if with_small_programs else "home")
        links = {
            "NN/.venv": programs if with_small_programs else Path(sys.prefix),
            "NN/src": REPOSITORY / "src",
            "NN-worktrees": turn.box.park_paths.worktrees_folder,
            ".config/nn-agents": turn.box.park_paths.instructions_folder,
            ".local/state/nn-agents": turn.box.park_paths.state_folder,
        }
        for link, target in links.items():
            (home / link).parent.mkdir(parents=True, exist_ok=True)
            if not (home / link).is_symlink():
                (home / link).symlink_to(target)
        path = f"{programs / 'bin'}{os.pathsep}{os.environ['PATH']}" if with_small_programs else os.environ["PATH"]
        environment = {"PATH": path, "HOME": str(home), "CLAUDE_PROJECT_DIR": str(REPOSITORY), "NN_AGENT_NAME": NAME}
        result = subprocess.run(
            ["sh", "-c", command], env=environment, cwd=turn.box.worktree, input=json.dumps(turn.hook_input), capture_output=True, text=True, check=False
        )
        assert result.returncode == 0
        return result.stdout

    now = datetime.now(UTC)
    turn.write_transcript(user_wrote(now - timedelta(hours=2)), agent_wrote(now - timedelta(minutes=5)))
    assert_ends_the_turn(run_registered_hook())
    run_registered_hook(with_small_programs=True)
    assert calls.exists()  # so the check below can fail
    calls.unlink()

    hands_off(turn)
    assert run_registered_hook() == ""

    turn.hook_input["tool_input"]["command"], turn.stdout = "ls", "README.md\n"
    assert "named_agent_park" not in json.dumps(turn.hook_input)
    assert run_registered_hook(with_small_programs=True) == "" and not calls.exists()
