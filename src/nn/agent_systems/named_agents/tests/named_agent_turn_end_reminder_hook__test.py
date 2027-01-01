"""Tests named_agent_turn_end_reminder_hook (section 25 of agent_systems__contract) in ordinary use. The rest of its promises do no harm when they break, so they get no test."""

import json
from datetime import UTC, datetime, timedelta

from nn.agent_systems.named_agents.tests.hooks_that_end_a_turn__common import REPOSITORY, RegisteredHook, agent_wrote, record, user_wrote
from nn.common.prompt_file__common import read_prompt_file

NAME, SESSION_ID = "trial", "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
TEXT = read_prompt_file(REPOSITORY / "src/nn/agent_systems/named_agents/named_agent_turn_end_reminder__prompt.md").strip()


def test_a_closing_request_brings_one_reminder(box_without_git, tmp_path):
    """trial sent a message and then only said that it waits. Claude Code runs the hook at the next prompt."""
    box = box_without_git
    box.worktree.mkdir(parents=True, exist_ok=True)
    box.start_session(sessionId=SESSION_ID)
    box.write_record(SESSION_ID)
    box.write_config(turn_end_reminder_agents=["agy_manager", NAME])

    closed = datetime(2026, 12, 31, 20, tzinfo=UTC)
    call = {"type": "tool_use", "id": "toolu_1", "name": "SendMessage", "input": {"to": "agy_manager", "message": "It is reviewed."}}
    sent = {"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": '{"success":true,"message":"It is in the inbox."}'}]}
    lines = [
        user_wrote(closed - timedelta(hours=2)),
        agent_wrote(closed - timedelta(minutes=5)),
        record("assistant", closed - timedelta(minutes=1), [call]),
        record("user", closed - timedelta(minutes=1), [sent]),
        record("assistant", closed, [{"type": "text", "text": "I'm waiting for the review."}]),
    ]
    lines[2]["message"] |= {"id": "msg_call", "model": "claude-opus-5-6"}
    lines[4]["message"] |= {"id": "msg_closing", "model": "claude-opus-5-6"}
    transcript = box.write_transcript(SESSION_ID, text="".join(f"{json.dumps(line)}\n" for line in lines))

    hook = RegisteredHook(box, tmp_path, "UserPromptSubmit", "named_agent_turn_end_reminder_hook", NAME)
    hook_input = {
        "session_id": SESSION_ID,
        "transcript_path": str(transcript),
        "cwd": str(box.worktree),
        "hook_event_name": "UserPromptSubmit",
        "prompt": "The tests are in.",
    }
    assert json.loads(hook.run(hook_input))["hookSpecificOutput"] == {"hookEventName": "UserPromptSubmit", "additionalContext": TEXT}
    assert hook.run(hook_input) == ""
