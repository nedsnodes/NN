"""Tests what section 25 of agent_systems__contract promises: after a turn that ended with a closing request, the next prompt reminds the agent of the marker, and in no other case."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from nn.agent_systems.named_agents.named_agent_turn_end_reminder_hook import run_turn_end_reminder_hook
from nn.agent_systems.named_agents.tests.hooks_that_end_a_turn__common import (
    REPOSITORY,
    Call,
    RegisteredHook,
    agent_wrote,
    bash,
    record,
    send_message,
    user_wrote,
)
from nn.common.prompt_file__common import read_prompt_file

NAME, SESSION_ID, ANOTHER_ID = "trial", "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8", "11111111-2222-4333-8444-555555555555"
TEXT = read_prompt_file(REPOSITORY / "src/nn/agent_systems/named_agents/named_agent_turn_end_reminder__prompt.md").strip()
CLOSED = datetime(2026, 12, 31, 20, tzinfo=UTC)  # when the agent sent its closing request
NOW = CLOSED + timedelta(hours=2)
SENT, REFUSED = send_message(success=True, message="It is in that session's inbox."), send_message(success=False, message="No such agent.")
THE_MARKER = bash("echo named_agent_turn_end", "named_agent_turn_end")
LOOK = bash("git status", "nothing to commit")
TO_A_DOC = "nn-gdocs doc_change_list_apply agent_tasks__list --changes $TMPDIR/changes.json"
IN_BACKGROUND = "Command running in background with ID: b1. You will be notified when it completes."


def ago(**time):
    """A time before the closing request."""
    return CLOSED - timedelta(**time)


def request(message_id, *calls, text=None, moment=CLOSED, answered=True):
    """The lines of one message of the agent, each part on a line of its own, and the results of its calls."""
    lines = []
    parts = [{"type": "thinking", "thinking": "", "signature": "x"}] + ([] if text is None else [{"type": "text", "text": text}])
    results = []
    for number, call in enumerate(calls):
        call_id = f"toolu_{message_id}_{number}"
        parts.append({"type": "tool_use", "id": call_id, "name": call.tool, "input": call.tool_input})
        results.append(record("user", moment, [{"type": "tool_result", "tool_use_id": call_id, "content": call.result, **call.is_error}]))
    for part in parts:
        line = record("assistant", moment, [part], isSidechain=False)
        line["message"] |= {"id": message_id, "model": "claude-opus-5-6"}
        lines.append(line)
    return lines + (results if answered else [])


def of_the_model(model, lines):
    for line in lines:
        line["message"]["model"] = model
    return lines


class EndedTurn:
    """A turn of trial's that ended with a closing request, just before the next prompt. A test changes one part of it."""

    def __init__(self, box):
        self.box = box
        box.worktree.mkdir(parents=True, exist_ok=True)
        box.start_session(sessionId=SESSION_ID)
        box.write_record(SESSION_ID)
        box.write_config(turn_end_reminder_agents=["agy_manager", NAME])
        self.environment = {"NN_AGENT_NAME": NAME}
        self.hook_input = {"session_id": SESSION_ID, "cwd": str(box.worktree), "hook_event_name": "UserPromptSubmit", "prompt": "The tests are in."}
        self.prompts = [user_wrote(ago(seconds=3_601)), agent_wrote(ago(minutes=5))]
        self.calls = request("msg_calls", SENT, moment=ago(minutes=1))
        self.between = []
        self.closing = request("msg_closing", text="I'm waiting for the review.")
        self.after = []

    def run_hook(self):
        lines = [*self.prompts, *self.calls, *self.between, *self.closing, *self.after]
        transcript = self.box.write_transcript(self.hook_input["session_id"], text="".join(f"{json.dumps(line)}\n" for line in lines))
        self.hook_input["transcript_path"] = str(transcript)
        return self.run_hook_again()

    def run_hook_again(self):
        return run_turn_end_reminder_hook(self.hook_input, self.environment, self.box.park_paths, now=NOW.timestamp())

    def log(self):
        file = self.box.park_paths.state_folder / "turn_end_reminders.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


@pytest.fixture
def turn(box_without_git):
    return EndedTurn(box_without_git)


def assert_reminds(printed):
    assert json.loads(printed)["hookSpecificOutput"] == {"hookEventName": "UserPromptSubmit", "additionalContext": TEXT}


def set_parts(**parts):
    """A change of a turn: these parts of it are now these lines."""
    return lambda turn: vars(turn).update(parts)


def made_calls(*calls, **options):
    return set_parts(calls=request("msg_calls", *calls, moment=ago(minutes=1), **options))


REMINDS = {
    "a message that was sent, and a short text": lambda turn: None,
    "every kind of hand-over": made_calls(
        SENT,
        Call("Agent", {"prompt": "Check the plan."}, [{"type": "text", "text": "Async agent launched successfully."}]),
        bash("sleep 900", IN_BACKGROUND, run_in_background=True),
        bash("git add . && git commit -m 'Add a test'", "1 file changed"),
        bash("git push", ""),
        bash("git -C ~/NN-worktrees/trial merge origin/main", "Already up to date."),
        bash("python -m nn.agent_systems.named_agents.send_named_agent_message --to agy_manager --can_wait < report.md", '{"reasons": []}'),
        bash(TO_A_DOC, "{}"),
        bash("nn-gdocs edit-replace NN__AA --find a --replace b", "{}"),
    ),
    "a text of 300 characters with space around it": set_parts(closing=request("msg_closing", text=f"\n {'x' * 300} \n")),
    "no text": set_parts(closing=request("msg_closing")),
    "the marker alone, with a long text": set_parts(closing=request("msg_closing", THE_MARKER, text="x" * 301)),
    "the new prompt is in the transcript": set_parts(after=[agent_wrote(NOW)]),
    "a subagent's message and an error came later": set_parts(
        after=[
            *[line | {"isSidechain": True} for line in request("msg_of_a_subagent", LOOK, moment=NOW)],
            *of_the_model("<synthetic>", request("msg_error", text="API Error: 529", moment=NOW)),
        ]
    ),
}


@pytest.mark.parametrize("change", REMINDS.values(), ids=REMINDS)
def test_a_closing_request_brings_a_reminder(turn, change):
    change(turn)
    assert_reminds(turn.run_hook())


QUEUED = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "Please look.", "commandMode": "prompt", "origin": {"kind": "peer"}}}
NO_REMINDER = {
    "a long text": set_parts(closing=request("msg_closing", text="x" * 301)),
    "the last message has a call": set_parts(closing=request("msg_closing", LOOK, text="I look.")),
    "the marker beside the last calls": set_parts(closing=request("msg_closing", SENT, THE_MARKER)),
    "a call that is no hand-over": made_calls(LOOK),
    "a hand-over beside another call": made_calls(SENT, LOOK),
    "a subagent whose answer came at once": made_calls(
        Call("Agent", {"prompt": "Check the plan.", "run_in_background": False}, [{"type": "text", "text": "Two cases are missing."}])
    ),
    "a message without calls before it": made_calls(text="I wait."),
    "a park beside the hand-over": made_calls(SENT, bash("git push; python -m nn.agent_systems.named_agents.named_agent_park trial nn-claude", "{}")),
    "a hand-over failed": made_calls(SENT, bash("git push", "! [rejected]", failed=True)),
    "a message was refused": made_calls(REFUSED, SENT),
    "a change of a doc was refused": made_calls(bash(TO_A_DOC, 'Done.\n{"changed": false,\n "reasons": ["The text isn\'t there."]}')),
    "a call has no result": made_calls(SENT, answered=False),
    "a message came during the turn": set_parts(between=[QUEUED]),
    "a new turn began": set_parts(between=[agent_wrote(ago(seconds=30))]),
    "the user wrote last, long ago": set_parts(prompts=[agent_wrote(ago(hours=4)), user_wrote(ago(hours=3))]),
    "the user wrote within the hour before it": set_parts(prompts=[user_wrote(ago(seconds=3_599)), agent_wrote(ago(minutes=5))]),
    "an agent that the config doesn't list": lambda turn: turn.box.write_config(turn_end_reminder_agents=["agy_manager"]),
    "a config without the list": lambda turn: turn.box.write_config(),
    "no named agent": lambda turn: turn.environment.clear(),
    "another session": lambda turn: turn.box.write_record(ANOTHER_ID),
}


@pytest.mark.parametrize("change", NO_REMINDER.values(), ids=NO_REMINDER)
def test_in_every_other_case_nothing_is_printed_or_logged(turn, change):
    change(turn)
    assert turn.run_hook() is None and turn.log() == []


def test_a_closing_request_counts_once_and_a_session_gets_three_reminders(turn):
    def close_again(number):
        turn.closing = request(f"msg_closing_{number}", text="I'm waiting.")
        return turn.run_hook()

    for number in range(3):
        assert_reminds(close_again(number))
        assert turn.run_hook_again() is None
    assert close_again(3) is None

    turn.hook_input["session_id"] = ANOTHER_ID
    turn.box.write_record(ANOTHER_ID)
    assert_reminds(close_again(4))

    expected = [(NAME, SESSION_ID, f"msg_closing_{number}") for number in range(3)] + [(NAME, ANOTHER_ID, "msg_closing_4")]
    assert [(line["agent"], line["session_id"], line["message_id"]) for line in turn.log()] == expected
    assert all(datetime.fromisoformat(line["at"]) == NOW for line in turn.log())


def test_claude_code_runs_the_hook_and_starts_no_python_while_the_config_names_nobody(turn, tmp_path):
    hook = RegisteredHook(turn.box, tmp_path, "UserPromptSubmit", "named_agent_turn_end_reminder_hook", NAME)
    turn.hook_input["transcript_path"] = str(tmp_path / "none.jsonl")  # as at a session's first prompt
    assert hook.run(turn.hook_input) == ""

    assert_reminds(turn.run_hook())
    (turn.box.park_paths.state_folder / "turn_end_reminders.jsonl").unlink()
    assert_reminds(hook.run(turn.hook_input))
    assert hook.run(turn.hook_input) == ""

    hook.run(turn.hook_input, with_small_programs=True)
    assert hook.python_calls.exists()  # so the check below can fail
    hook.python_calls.unlink()
    turn.box.write_config()
    assert hook.run(turn.hook_input, with_small_programs=True) == "" and not hook.python_calls.exists()
