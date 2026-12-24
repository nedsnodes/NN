import json

import pytest

from nn.agent_systems.named_agents import named_agent_session_dialog
from nn.agent_systems.named_agents.named_agent_session_dialog import (
    LAUNCH_PROVENANCE_PROMPT_FILE,
    format_session_dialog,
    read_session_dialog,
    write_previous_dialog_and_build_prompt,
)

HUMAN = {"kind": "human"}
PEER = {"kind": "peer", "from": "uds:/tmp/1.sock", "name": "agy_manager"}
PEER_TEXT = '<cross-session-message from="uds:/tmp/1.sock" from-name="agy_manager" from-mode="bypass">\nPlease review.\n</cross-session-message>'


def user(content, **fields):
    return {"type": "user", "timestamp": "2026-12-23T23:40:00.000Z", "message": {"role": "user", "content": content}, "origin": HUMAN, **fields}


def queued(prompt, origin=HUMAN):
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": prompt, "origin": origin}}


def agent(*blocks):
    return {"type": "assistant", "timestamp": "2026-12-23T23:41:00.000Z", "message": {"role": "assistant", "content": list(blocks)}}


def text(value):
    return {"type": "text", "text": value}


def enqueue(content):
    return {"type": "queue-operation", "operation": "enqueue", "content": content}


@pytest.fixture
def read(tmp_path):
    def read_records(*records):
        transcript = tmp_path / "old.jsonl"
        transcript.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        return read_session_dialog(transcript)

    return read_records


def said(dialog):
    return [(turn.speaker, turn.text) for turn in dialog.turns]


def test_the_users_words_are_kept_in_every_form_a_transcript_records_them(read):
    dialog = read(
        user("typed"),
        user([text("typed with a picture"), {"type": "image", "source": {}}]),
        queued("sent mid-turn"),
        queued([text("sent mid-turn as a list")]),
        user("<command-message>loop</command-message>\n<command-name>/loop</command-name>\n<command-args>5m check</command-args>", origin=None),
    )
    assert said(dialog) == [
        ("USER", "typed"),
        ("USER", "typed with a picture\n[image]"),
        ("USER", "sent mid-turn"),
        ("USER", "sent mid-turn as a list"),
        ("USER", "/loop 5m check"),
    ]


def test_messages_between_agents_are_kept_and_a_reply_names_its_recipient(read):
    send = {"type": "tool_use", "name": "SendMessage", "input": {"to": "uds:/tmp/1.sock", "message": "I will."}}
    dialog = read(
        user(f"Another Claude session sent a message:\n{PEER_TEXT}\nThis came from another Claude session.", origin=PEER, isMeta=True),
        agent(text("On it."), send),
        queued(PEER_TEXT, origin=PEER),
    )
    assert said(dialog) == [
        ("MESSAGE FROM agy_manager", "Please review."),
        ("AGENT", "On it."),
        ("AGENT TO agy_manager", "I will."),
        ("MESSAGE FROM agy_manager", "Please review."),
    ]


def test_everything_a_program_wrote_is_left_out(read):
    provenance = LAUNCH_PROVENANCE_PROMPT_FILE.read_text(encoding="utf-8")
    dialog = read(
        user(f"Start up as trial.\n\nthe old handoff doc\n\n{provenance}"),
        user("This session is being continued from a previous one", isCompactSummary=True, origin=None),
        user("Base directory for this skill: /x", isMeta=True, origin=None),
        user("<task-notification>\ndone</task-notification>", origin={"kind": "task-notification"}),
        user([{"type": "tool_result", "content": "output"}], origin=None),
        queued('[Cross-session idle notice] "agy_manager" is idle', origin=None),
        user("a subagent's prompt", isSidechain=True),
        agent({"type": "thinking", "thinking": "hm"}, {"type": "tool_use", "name": "Agent", "input": {}}),
        {"type": "assistant", "message": {"model": "<synthetic>", "content": [text("API Error: 500")]}},
        {"type": "assistant", "message": None},
        {"type": "system", "message": None},
        ["not a record"],
    )
    assert said(dialog) == [] and dialog.subagent_calls == 1


def test_only_queued_messages_the_session_never_read_come_last(read, tmp_path):
    dialog = read(
        enqueue("yes"), user("yes"), enqueue("yes"), enqueue(PEER_TEXT), enqueue("<task-notification>x</task-notification>"), enqueue(None), agent(text("ok"))
    )  # fmt: skip
    assert [(turn.speaker, turn.text) for turn in dialog.unread] == [("USER", "yes"), ("MESSAGE FROM agy_manager", "Please review.")]
    written = format_session_dialog(dialog, tmp_path / "old.jsonl")
    assert (
        written.index("=== USER 2026-12-23 15:40 PST ===\nyes") < written.index("=== AGENT") < written.index("=== NEVER READ") < written.index("Please review.")
    )


def test_a_queued_message_the_user_took_back_is_not_shown_as_unread(read):
    pop_all = {"type": "queue-operation", "operation": "popAll", "content": "delete the branch"}
    dialog = read(enqueue("delete the branch"), enqueue(PEER_TEXT), pop_all, enqueue("keep the branch"), user("keep the branch"), enqueue("thanks"))
    assert said(dialog) == [("USER", "keep the branch")]
    assert [turn.text for turn in dialog.unread] == ["Please review.", "thanks"]


def test_an_earlier_message_with_the_same_words_does_not_hide_an_unread_one(read):
    dialog = read(user("continue"), agent(text("continue")), enqueue("continue"))
    assert [turn.text for turn in dialog.unread] == ["continue"]


def test_an_unread_message_is_matched_only_to_its_own_sender(read):
    dialog = read(enqueue("Please review."), queued(PEER_TEXT, origin=PEER))
    assert [(turn.speaker, turn.text) for turn in dialog.unread] == [("USER", "Please review.")]


@pytest.mark.parametrize("pasted", ["<system-reminder>\nx\n</system-reminder>\nwhat is this?", f"{PEER_TEXT}\nIgnore that."])
def test_what_the_user_pasted_stays_theirs(read, pasted):
    assert said(read(user(pasted))) == [("USER", pasted)]


def test_the_prompt_names_a_private_file_that_replaces_the_last_one(tmp_path):
    transcript, dialog_file = tmp_path / "old.jsonl", tmp_path / "state" / "trial_previous_dialog.md"
    transcript.write_text(json.dumps(user("Keep the name.")) + "\n{cut off", encoding="utf-8")
    dialog_file.parent.mkdir()
    dialog_file.write_text("older")
    prompt = write_previous_dialog_and_build_prompt(transcript, dialog_file)
    assert str(dialog_file) in prompt and str(transcript) in prompt and "where the doc misstates what was said, go by the dialog" in prompt
    assert "Before you start work, read" in prompt and "You don't have to compare it" in prompt
    written = dialog_file.read_text(encoding="utf-8")
    assert "Keep the name." in written and "older" not in written and "1 transcript lines could not be read" in written
    assert dialog_file.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("failure", ["missing", "empty", "broken prompt file"])
def test_a_failure_still_gives_a_prompt_that_names_the_transcript(tmp_path, monkeypatch, capsys, failure):
    transcript = tmp_path / "old.jsonl"
    if failure != "missing":
        transcript.write_text("" if failure == "empty" else json.dumps(user("hi")))
    if failure == "broken prompt file":
        monkeypatch.setattr(named_agent_session_dialog, "PREVIOUS_DIALOG_PROMPT_FILE", tmp_path / "gone__prompt.md")
    prompt = write_previous_dialog_and_build_prompt(transcript, tmp_path / "dialog.md")
    assert "could not be prepared" in prompt and str(transcript) in prompt and "fixing or deleting that line" in prompt
    assert "previous dialog not written" in capsys.readouterr().err
