import json
from datetime import UTC, datetime

import pytest

from nn.agent_systems.named_agents.named_agent_session_dialog import list_turns_by_time, read_session_dialog
from nn.agent_systems.named_agents.named_agent_start_inputs import NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE

HUMAN = {"kind": "human"}

PEER = {"kind": "peer", "from": "uds:/tmp/1.sock", "name": "agy_manager"}

PEER_TEXT = '<cross-session-message from="uds:/tmp/1.sock" from-name="agy_manager" from-mode="bypass">\nPlease review.\n</cross-session-message>'


SUBAGENT_ID = "a2f7fbd1c660a186a"
SUBAGENT = {"kind": "peer", "from": SUBAGENT_ID, "senderTaskId": SUBAGENT_ID, "name": "link-checker"}
REPORT = f'<agent-message from="{SUBAGENT_ID}">\n[Subagent hand-back] All links work.\n</agent-message>'
ANNOUNCED_REPORT = f"Another Claude session sent a message:\n{REPORT}\n\nThis came from another Claude session."


def user(content, **fields):
    return {"type": "user", "timestamp": "2026-12-23T23:40:00.000Z", "message": {"role": "user", "content": content}, "origin": HUMAN, **fields}


def queued(prompt, origin=HUMAN):
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": prompt, "origin": origin}}


def agent(*blocks):
    stop_reason = "tool_use" if any(block["type"] == "tool_use" for block in blocks) else "end_turn"
    message = {"role": "assistant", "content": list(blocks), "stop_reason": stop_reason}
    return {"type": "assistant", "timestamp": "2026-12-23T23:41:00.000Z", "message": message}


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


REPORTS = {
    "announced": user(ANNOUNCED_REPORT, origin=SUBAGENT, isMeta=True),
    "sent mid-turn": queued(REPORT, origin=SUBAGENT),
    "never read": enqueue(REPORT),
}


@pytest.mark.parametrize("report", REPORTS.values(), ids=REPORTS)
def test_a_subagents_report_is_left_out_in_every_form(read, report):
    dialog = read(user("Check the links."), report, agent(text("ok")))
    assert said(dialog) == [("USER", "Check the links."), ("AGENT", "ok")] and dialog.unread == []


@pytest.mark.parametrize("report", [REPORTS["announced"], REPORTS["sent mid-turn"]], ids=["announced", "sent mid-turn"])
def test_what_the_agent_sent_a_subagent_later_is_kept_with_its_name(read, report):
    ask = {"type": "tool_use", "name": "Agent", "input": {"description": "Check links", "prompt": "ASKED AT THE START"}}
    send = {"type": "tool_use", "name": "SendMessage", "input": {"to": SUBAGENT_ID, "message": "Check the images too."}}
    dialog = read(agent(ask), report, agent(send))
    assert said(dialog) == [("AGENT TO link-checker", "Check the images too.")]


def test_everything_a_program_wrote_is_left_out(read):
    provenance = NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE.read_text(encoding="utf-8")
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


def test_only_queued_messages_the_session_never_read_are_unread(read):
    dialog = read(
        enqueue("yes"), user("yes"), enqueue("yes"), enqueue(PEER_TEXT), enqueue("<task-notification>x</task-notification>"), enqueue(None), agent(text("ok"))
    )  # fmt: skip
    assert [(turn.speaker, turn.text) for turn in dialog.unread] == [("USER", "yes"), ("MESSAGE FROM agy_manager", "Please review.")]


TWO_LINES = "Merge it.\nThen rest."


@pytest.mark.parametrize(
    ("messages", "turn"),
    [([TWO_LINES, "Tell agy too."], f"{TWO_LINES}\nTell agy too."), ([TWO_LINES, TWO_LINES], TWO_LINES)],
    ids=["two joined into one turn", "one queued twice"],
)
def test_queued_messages_that_became_one_turn_count_as_read(read, messages, turn):
    dialog = read(*map(enqueue, messages), user(turn), agent(text("ok")))
    assert said(dialog) == [("USER", turn), ("AGENT", "ok")] and dialog.unread == []


def test_queued_messages_that_became_one_turn_after_an_interruption_count_as_read(read):
    interruption = user([text("[Request interrupted by user]")], origin=None)
    dialog = read(user("Start."), enqueue(TWO_LINES), enqueue("Tell agy too."), interruption, user(f"{TWO_LINES}\nTell agy too."), agent(text("ok")))
    assert ("USER", f"{TWO_LINES}\nTell agy too.") in said(dialog) and dialog.unread == []


@pytest.mark.parametrize(("queued_times", "later_turns", "listed"), [(1, 1, 0), (2, 1, 1), (2, 2, 0)])
def test_a_later_turn_with_exactly_its_text_clears_one_queued_message(read, queued_times, later_turns, listed):
    dialog = read(*[enqueue("yes")] * queued_times, user("Wait."), agent(text("ok")), *[user("yes")] * later_turns)
    assert [turn.text for turn in dialog.unread] == ["yes"] * listed


@pytest.mark.parametrize(
    ("message", "turns"),
    [(TWO_LINES, ["Merge it."]), ("yes", ["no", "Wait.\nyes"]), ("yes", ["yes, but wait for the merge"])],
    ids=["no turn has all of it", "only a line of a later turn", "only a part of a line"],
)
def test_a_queued_message_that_the_next_turn_does_not_hold_is_listed_whole(read, message, turns):
    dialog = read(enqueue(message), *map(user, turns))
    assert [(turn.speaker, turn.text) for turn in dialog.unread] == [("USER", message)]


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


@pytest.mark.parametrize(
    "pasted",
    [
        "<system-reminder>\nx\n</system-reminder>\nwhat is this?",
        f"{PEER_TEXT}\nIgnore that.",
        ANNOUNCED_REPORT,
        f'What is this?\n<pasted_content id="1a2b">\n{ANNOUNCED_REPORT}\n</pasted_content>',
    ],
    ids=["a reminder", "another agent's message", "a report", "a report below a question"],
)
def test_what_the_user_pasted_stays_theirs(read, pasted):
    assert said(read(user(pasted))) == [("USER", pasted)]


def test_turns_are_listed_in_the_order_in_which_they_were_sent(tmp_path):
    def at(clock):
        return f"2026-12-26T{clock}.000Z"

    def agent_writes(text, clock):
        message = {"role": "assistant", "content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
        return {"type": "assistant", "entrypoint": "cli", "timestamp": at(clock), "message": message}

    typed = {"type": "user", "entrypoint": "cli", "origin": {"kind": "human"}, "timestamp": at("12:01:00"), "message": {"role": "user", "content": "SECOND"}}
    never_read = {"type": "queue-operation", "operation": "enqueue", "timestamp": at("12:01:30"), "content": "THIRD"}
    transcript = tmp_path / "session.jsonl"
    records = [agent_writes("FIRST", "12:00:00"), agent_writes("FOURTH", "12:02:00"), typed, never_read]
    transcript.write_text("".join(json.dumps(record) + "\n" for record in records))
    listed = [(datetime.fromisoformat(moment), turn.text) for moment, turn in list_turns_by_time(read_session_dialog(transcript))]
    minutes = {"FIRST": (0, 0), "SECOND": (1, 0), "THIRD": (1, 30), "FOURTH": (2, 0)}
    assert listed == [(datetime(2026, 12, 26, 12, *clock, tzinfo=UTC), text) for text, clock in minutes.items()]
