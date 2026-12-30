"""Tests of what tool_message_cold_read takes from the transcripts of Claude sessions: how often a piece was seen, what that decides, and that nothing
secret gets out (prose_review__contract, section 3)."""

import itertools
import json
import os
import re
from datetime import timedelta

import pytest

from nn.common.transcript_read__common import default_roots
from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import (
    COMPARE,
    LIST,
    NOW,
    READ,
    read_tree,
    source,
    texts,
    tool_path,
)

NN_COMMAND = "uv run --project ~/NN python -m nn.tools.a go"
FAR_AWAY = "FAR-AWAY"
NOT_COUNTED = "Look in src/nn/tools/a.py now"  # only three of its words are made of letters only
FIRST, SECOND = "The first piece of it here", "The second piece of it here"
INSIDE_FIRST = "first piece of it here"
AROUND_FIRST = f"{FIRST} and some more words"
IN_PARTS = "The second piece of it {name} and the end of it"  # in a program, where {name} is a value that it fills in
TASK = "There was no task called {name} in the list"
NOT_FOUND = "Text {quote} (occurrence {number}) not found in document{where}: the text occurs only {times}."  # this one and the next two are NN's own
APPROVAL = "{agent}'s approval {state}: run pull_request_mini_agent_review on the head {commit}"
NO_APPROVAL = "no approval from {agent}: run pull_request_mini_agent_review on the head {commit}"


def as_piece(text):
    """A program's text with {..} for each value that it fills in."""
    return re.sub(r"{\w+}", "{..}", text)


def filled_in(text):
    return re.sub(r"{\w+}", "walrus", text)


def gap(length):
    """What stands between two parts of a message: this many characters, with the spaces beside the parts."""
    return (" word" * length)[: length - 1] + " "


class Transcripts:
    """Writes transcripts in the form that transcript_read__common describes, where it looks for them under the temporary home."""

    def __init__(self, home):
        self.folders = {root.machine: root.path / f"{root.folder_glob[:-1]}-worktrees-trial".replace("*", "x") for root in default_roots(home)}
        self.numbers = itertools.count(1)

    def write(self, *records, machine="ned-box", days_ago=1.0, session=None):
        """Writes records into a transcript, a new one unless it is given a session's name."""
        when = NOW - timedelta(days=days_ago)
        path = self.folders[machine] / f"{session or f'session{next(self.numbers)}'}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps({"timestamp": when.isoformat().replace("+00:00", "Z"), "uuid": f"uuid{next(self.numbers)}"} | record) + "\n")
        os.utime(path, (when.timestamp(), when.timestamp()))

    def result(self, text, command=NN_COMMAND, failed=False, tool=None):
        """The records of a command and its result, or of a call of another tool than Bash."""
        call = f"call{next(self.numbers)}"
        asked = {"type": "tool_use", "id": call, "name": tool or "Bash", "input": {"doc": "DOC-OF-THE-TOOL"} if tool else {"command": command}}
        got = {"type": "tool_result", "tool_use_id": call, "content": text, "is_error": failed}
        return [
            {"type": "assistant", "message": {"role": "assistant", "content": [asked]}},
            {"type": "user", "message": {"role": "user", "content": [got]}},
        ]

    def parallel_results(self, *results):
        """One record with the calls of several commands, and one with all their results."""
        calls, answers = zip(*(self.result(text, command) for text, command in results), strict=True)
        for records in (calls, answers):
            for record in records[1:]:
                records[0]["message"]["content"] += record["message"]["content"]
        return [calls[0], answers[0]]

    def see(self, text, times, **where):
        for _ in range(times):
            self.write(*self.result(text), **where)


@pytest.fixture
def transcripts(fresh):
    made = Transcripts(fresh.home)
    for machine in made.folders:
        made.write(*made.result("nothing that a program says"), machine=machine)
    return made


def count(world, pieces):
    """How often a trial says that each piece was seen."""
    world.commit({tool_path("a"): source(pieces)})
    world.verdicts = dict.fromkeys(pieces, "guessed")
    seen = {finding["message"]: finding["times_seen_at_most"] for finding in world.run("--program", tool_path("a"))["findings"]}
    return [seen[piece] for piece in pieces]


# What counts


def test_in_which_commands_a_piece_counts(world, transcripts):
    commands = {
        NN_COMMAND: 1,
        "cd ~/NN && python -m nn.tools.a": 1,
        "nn-gdocs read DOC": 1,
        "~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account claude read DOC": 1,
        "uv run python src/nn/tools/a.py go": 1,
        "uv run python -m nn.tools.a go | head -20": 1,
        "python -m nn.tools.a go <<'EOF'\npytest runs first\ncat the file\nEOF": 1,
        "nn-gdocs comment DOC --text 'see git log -p, or cat a.md'": 1,
        "ask_docs 'May I trash a doc that I made?'": 1,
        "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge 12": 1,
        "sudo -n -u nn-merge-gate id": 0,
        "uv run --project ~/NN python -m nn.pinfo.prose_review.tool_message_cold_read run --program src/nn/tools/a.py": 0,
        "uv run --project ~/NN python -m nn.pinfo.prose_review.tool_message_cold_read record_decision 12ab --decision accepted": 0,
        "uv run --project ~/NN python -m nn.operations.maintenance.transcript_search 'there was no task'": 0,
        "uv run --project ~/NN python -m nn.operations.maintenance.user_dialog_search 'there was no task'": 0,
        "uv run --project ~/NN python -m nn.operations.maintenance.transcript_part_read 12ab:34": 0,
        "uv run --project ~/NN python -m nn.operations.maintenance.transcript_sweep": 0,
        "uv run --project ~/NN python -m nn.operations.maintenance.recurrence_patterns": 0,
        "uv run --project ~/NN python -m nn.operations.maintenance.failed_calls_digest": 0,
        "echo hello": 0,
        "python -m json.tool a.json": 0,
        "uv run python -m nn.tools.a --help": 0,
        "nn-gdocs read --help": 0,
        "uv run pytest -q src/nn/tools/tests/a__test.py": 0,
        "uv run python -m nn.test_systems.affected_tests_run": 0,
        "uv run python -m nn.test_systems.durations_report show": 0,
        "cat src/nn/tools/a.py": 0,
        "git log -p src/nn/tools/a.py": 0,
        f"{NN_COMMAND}; cat src/nn/tools/a.py": 0,
        f"git log -p src/nn/tools/a.py && {NN_COMMAND}": 0,
    }
    pieces = texts("a", len(commands))
    for piece, command in zip(pieces, commands, strict=True):
        transcripts.write(*transcripts.result(f"error: {piece}.", command))
    assert dict(zip(commands, count(world, pieces), strict=True)) == commands


def test_a_record_with_the_results_of_two_commands_counts_a_piece_once(world, transcripts):
    in_both, only_printed = pieces = texts("a", 2)
    transcripts.write(*transcripts.parallel_results((in_both, NN_COMMAND), (in_both, "nn-gdocs read DOC")))
    transcripts.write(*transcripts.parallel_results(("nothing that is a piece", NN_COMMAND), (only_printed, "cat src/nn/tools/a.py")))
    assert count(world, pieces) == [1, 0]


def test_the_results_of_the_nn_gdocs_mcp_tools_count(world, transcripts):
    from_nn, from_another = pieces = texts("a", 2)
    transcripts.write(*transcripts.result(from_nn, tool="mcp__nn-gdocs__gdocs_read"))
    transcripts.write(*transcripts.result(from_another, tool="mcp__another__read"))
    assert count(world, pieces) == [1, 0]


def test_what_a_failed_command_or_a_hook_said_counts(world, transcripts):
    failed, context, success, blocked = pieces = texts("a", 4)
    transcripts.write(*transcripts.result(f"Exit code 2\n{failed}", failed=True))
    for attachment in (
        {"type": "hook_additional_context", "content": [context]},
        {"type": "hook_success", "content": success},
        {"type": "hook_blocking_error", "blockingError": {"blockingError": blocked}},
    ):
        transcripts.write({"type": "attachment", "attachment": {"toolUseID": "call", **attachment}})
    assert count(world, pieces) == [1, 1, 1, 1]


def test_what_agents_and_the_user_wrote_does_not_count(world, transcripts):
    by_agent, by_user = pieces = texts("a", 2)
    transcripts.write(
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": by_agent}]}},
        {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": by_user}},
    )
    assert count(world, pieces) == [0, 0]


def test_which_records_count(world, transcripts):
    new, old, copied, on_mac, twice = pieces = texts("a", 5)
    transcripts.see(new, 2, days_ago=6)
    transcripts.see(old, 1, days_ago=8)
    records = [record | {"uuid": f"copied{number}"} for number, record in enumerate(transcripts.result(copied))]
    transcripts.write(*records)
    transcripts.write(*records)
    transcripts.see(on_mac, 1, machine="mac")
    transcripts.see(f"{twice}\n{twice}", 1)
    assert count(world, pieces) == [2, 0, 1, 1, 1]


@pytest.mark.parametrize(
    ("code", "said", "times"),
    [
        ('"There was no task in the list"', "There was  no\n    task in the list", 1),
        (r'"There was no task.\n\nLook in the list"', "There was no task. Look in the list", 1),
        (r'"There was no task.\nLook in the list"', r'{"reasons": ["There was no task.\nLook in the list"]}', 1),
        (r'"There was no \"task\" in the list"', r'{"reasons": ["There was no \"task\" in the list"]}', 1),
        ('"There was no café in the list"', r'{"reasons": ["There was no caf\u00e9 in the list"]}', 1),
        ('f"There was no task called {name} in the list"', "There was no task called walrus in the list", 1),
        ('"There was no task called {number} in the list"', "There was no task called 12 in the list", 1),
        ('f"There was no task called {name} in the list"', "Nothing is in the list", 0),
        ('"There was no task in the list"', "There was no TASK in the list", 0),
        ('"It went wrong here"', "It went wrong here", 1),
        ('"It went wrong now"', "It went wrong now", 0),
        ('"Stop. (this) job, now!"', "Stop. (this) job, now!", 1),
        (r'"[Why?] `Look`: \'into\'; \"that\"…"', "[Why?] `Look`: 'into'; \"that\"…", 1),
        (f'"{NOT_COUNTED}"', NOT_COUNTED, 0),
        *((f'"{text}"', text, 0) for text in ("Look in --all folders", "Look- into that folder", "Look into folder/ again", "Look into ~folder again")),
        ('"Look into #folder again"', "Look into #folder again", 0),
        (f'f"{NOT_FOUND}"', filled_in(NOT_FOUND), 1),
        (f'f"{NOT_FOUND}"', "Suggestion (kix.12) not found in document 7", 0),
        (f'f"{TASK}"', "Look in the list. There was no task called walrus", 0),
        (f'f"{TASK}"', f"There was no task called{gap(1500)}in the list", 1),
        (f'f"{TASK}"', f"There was no task called{gap(1501)}in the list", 0),
        (f'f"{TASK}"', f"There was no task called{gap(1600)}{filled_in(TASK)}", 1),
    ],
    ids=[
        "spaces",
        "line breaks",
        "escaped line break",
        "escaped quotes",
        "escaped letter",
        "a filled-in value",
        "a field with a name",
        "a shorter part",
        "other words",
        "18",
        "17",
        "punctuation",
        "more punctuation",
        "a path",
        "an option",
        "a hyphen",
        "a slash",
        "a tilde",
        "a hash",
        "four parts",
        "only the longest part",
        "the parts in another order",
        "1,500 characters between the parts",
        "1,501 characters between the parts",
        "the first part twice",
    ],
)
def test_when_a_record_holds_a_piece(world, transcripts, code, said, times):
    transcripts.see(said, 1)
    world.commit({tool_path("a"): f"def report(name, quote, number, where, times):\n    print({code})\n"})
    world.run("--program", tool_path("a"))
    [[piece]] = world.batches()
    world.verdicts[piece] = "guessed"
    [finding] = world.run("--program", tool_path("a"))["findings"]
    assert finding["times_seen_at_most"] == times


@pytest.mark.parametrize("machines", [(), ("ned-box",), ("mac",), ("ned-box", "mac")], ids=lambda machines: " and ".join(machines) or "none")
def test_missing_transcripts_are_a_warning(world, machines):
    transcripts = Transcripts(world.home)
    [piece] = texts("a", 1)
    for machine in machines:
        transcripts.see(piece, 1, machine=machine)
    world.add(a=1)
    world.verdicts[piece] = "misled"
    ran = world.run()
    assert ran.code == 1 and ran["findings"][0]["times_seen_at_most"] == len(machines)
    assert bool(ran["warnings"]) == (len(machines) < 2)


# What the counts decide


def test_a_guessed_finding_waits_until_its_message_was_seen_5_times(world, transcripts):
    piece, _ = texts("a", 2)
    world.add(a=2)
    world.verdicts[piece] = "guessed"
    transcripts.see(piece, 4)
    ran = world.run()
    assert ran.code == 0 and ran["findings"] == [] and world.notices == []
    planned = world.run("--dry_run")
    assert planned.code == 0 and planned["findings_to_send"] == [] and planned["changed"] is False
    transcripts.see(piece, 1)
    planned = world.run("--dry_run")
    ran = world.run()
    assert ran.code == 1 and [(found["message"], found["times_seen_at_most"]) for found in ran["findings"]] == [(piece, 5)]
    assert planned.code == 1 and planned["findings_to_send"] == [ran["findings"][0]["id"]] and planned["changed"] is True
    assert world.calls == [] and len(world.notices) == 1
    assert world.run().code == 0 and world.notices == []


@pytest.mark.parametrize(
    ("counts", "verdict", "times_seen_at_most", "sent"),
    [
        pytest.param({"The first piece of it": 9, "The second piece of it": 5}, "guessed", 5, True, id="9 and 5"),
        pytest.param({"The first piece of it": 9, "The second piece of it": 4}, "guessed", 4, False, id="9 and 4"),
        pytest.param({NOT_COUNTED: 9, "The second piece of it": 5}, "guessed", 5, True, id="one that isn't counted and 5"),
        pytest.param({NOT_COUNTED: 9}, "guessed", 0, False, id="none that is counted"),
        pytest.param({NOT_COUNTED: 9}, "misled", 0, True, id="misled, none that is counted"),
    ],
)
def test_a_message_was_seen_as_often_as_its_rarest_counted_piece(world, transcripts, counts, verdict, times_seen_at_most, sent):
    for piece, times in counts.items():
        transcripts.see(piece, times)
    world.commit({tool_path("a"): source(list(counts))})
    world.messages = [tuple(counts)]
    world.verdicts[" ".join(counts)] = verdict
    [found] = world.run("--program", tool_path("a"))["findings"]
    assert found["times_seen_at_most"] == times_seen_at_most
    ran = world.run()
    assert ran.code == sent and [found["times_seen_at_most"] for found in ran["findings"]] == [times_seen_at_most] * sent and len(world.notices) == sent


def test_a_waiting_guessed_finding_is_dropped_when_one_of_its_pieces_is_gone_from_main(world, transcripts):
    first, second = texts("a", 2)
    world.add(a=2)
    world.messages = [(first, second)]
    world.verdicts[f"{first} {second}"] = "guessed"
    assert world.run().code == 0
    world.commit({tool_path("a"): source([first])})
    transcripts.see(f"{first}\n{second}", 5)
    ran = world.run()
    assert ran.code == 0 and ran["findings"] == [] and world.notices == []


THIRD = "The third piece of it here"
FILLED = "The name {name} of it is not on the list"  # in a program, where {name} is a value that it fills in


SAME_MESSAGE = [  # its second piece, and its text as each of two batches gives it
    (SECOND, [f"{FIRST} {SECOND}"] * 2),
    (FILLED, [f"{FIRST} {FILLED.replace('{name}', value)}" for value in ("{..}", "<name>")]),
]


@pytest.mark.parametrize(
    ("second", "wholes", "sent_again"),
    [
        pytest.param(*SAME_MESSAGE[0], False, id="the same text"),
        pytest.param(*SAME_MESSAGE[1], False, id="another filled-in value"),
        pytest.param(THIRD, [f"{FIRST} {SECOND}", f"{FIRST} {THIRD}"], True, id="another message with the same piece"),
        pytest.param(SECOND, [FIRST, f"{FIRST} {SECOND}"], True, id="a longer message that holds the first"),
        pytest.param(SECOND, [f"{FIRST} {SECOND}", SECOND], True, id="a shorter message that the first holds"),
    ],
)
def test_a_message_that_was_sent_is_not_sent_again_when_another_batch_gives_it(world, second, wholes, sent_again):
    """Each of two batches has one piece of the message, and its first call gives the whole text. The second batch fails on the first day."""
    world.commit({tool_path("a"): source([FIRST, *texts("a", 39), second])})
    world.verdicts = dict.fromkeys(wholes, "misled")

    def show_the_whole_message(answer):
        [message, *others] = answer["messages"]
        if message["text"] == FIRST:
            message["text"] = wholes[0]
        elif world.now == NOW:
            answer["messages"] = others
        else:
            message["text"] = wholes[1]

    world.spoil(LIST, "it", show_the_whole_message)
    ran = world.run()
    assert ran.code == 1 and [found["message"] for found in ran["findings"]] == wholes[:1]
    world.now += timedelta(days=1)
    ran = world.run()
    assert [list(call.given.values()) for call in world.calls if call.kind == COMPARE] == [wholes[1:]]
    assert [found["message"] for found in ran["findings"]] == (wholes[1:] if sent_again else []) and len(world.notices) == sent_again
    assert world.run().code == 0 and world.notices == []


@pytest.mark.parametrize(("second", "wholes"), SAME_MESSAGE, ids=["the same text", "another filled-in value"])
def test_a_message_that_two_batches_of_one_run_give_is_sent_once(world, second, wholes):
    """Each batch is a program of its own with one piece of the message, so the two findings share none."""
    world.commit({tool_path("a"): source([FIRST, *texts("a", 39)]), tool_path("b"): source([second, *texts("b", 39)])})
    world.verdicts = dict.fromkeys(wholes, "misled")
    world.spoil(LIST, "it", lambda answer: answer["messages"][0].update(text=wholes[answer["messages"][0]["text"] != FIRST]))
    ran = world.run()
    assert sorted(text for call in world.calls if call.kind == COMPARE for text in call.given.values() if text in wholes) == sorted(wholes)
    [found] = ran["findings"]
    [(_, notice)] = world.notices
    assert ran.code == 1 and found["message"] in wholes and found["id"] in notice and notice.count("SHOWN-WHEN") == 1
    for _ in range(2):
        world.now += timedelta(days=1)
        assert world.run().code == 0 and world.notices == []


@pytest.mark.parametrize(("second", "wholes"), SAME_MESSAGE, ids=["the same text", "another filled-in value"])
def test_a_message_that_was_sent_is_not_sent_again_when_its_second_piece_comes_later(world, second, wholes):
    """The first finding is saved with only one of the two pieces, so the lists of pieces differ."""
    sent = []
    for pieces, whole in zip(([FIRST], [FIRST, second]), wholes, strict=True):
        world.commit({tool_path("a"): source(pieces)})
        world.spoiled.clear()
        world.spoil(LIST, "it", lambda answer, whole=whole: answer["messages"][0].update(text=whole))
        world.verdicts = {whole: "misled"}
        ran = world.run()
        assert [list(call.given.values()) for call in world.calls if call.kind == COMPARE] == [[whole]] and len(world.notices) == len(ran["findings"])
        sent += [found["message"] for found in ran["findings"]]
        world.now += timedelta(days=1)
    assert sent == wholes[:1]


@pytest.mark.parametrize(("verdicts", "sent"), [(("guessed", "misled"), 1), (("misled", "guessed"), 0), (("guessed", "guessed"), 0)])
def test_of_two_findings_that_share_a_piece_one_is_sent(world, transcripts, verdicts, sent):
    first, shared, last = texts("a", 3)
    transcripts.see(f"{first}\n{shared}\n{last}", 5)
    world.add(a=3)
    world.messages = [(first, shared), (shared, last)]
    both = [" ".join(message) for message in world.messages]
    world.verdicts = dict(zip(both, verdicts, strict=True))
    ran = world.run()
    assert ran.code == 1 and [found["message"] for found in ran["findings"]] == [both[sent]] and len(world.notices) == 1
    for _ in range(2):
        assert world.run().code == 0 and world.notices == []


def test_old_programs_go_by_their_most_often_seen_piece_and_then_by_path(fresh, transcripts):
    fresh.add(**dict.fromkeys("abcdefg", 40))
    for program, times in {"d": 3, "e": 4, "f": 5}.items():
        transcripts.see(texts(program, 40)[-1], times)
    transcripts.see("\n".join(texts("c", 40)[:9]), 2)  # more in all than any other, but no single piece as often
    for expected in ("ef", "cd", "ab", "g"):
        assert fresh.run().code == 0
        assert [programs for programs, _ in fresh.programs_and_sizes()] == [[tool_path(program)] for program in expected]


# What the reader gets of a real case


def test_the_reader_gets_the_newest_case_of_a_message_with_its_command_and_nearby_text(world, transcripts):
    from_command, from_hook, from_tool, never_seen = texts("a", 4)
    pieces = [from_command, from_hook, from_tool, as_piece(TASK), never_seen]
    transcripts.write(*transcripts.result(f"OLD-BEFORE {from_command} OLD-AFTER", "nn-gdocs read OLD-DOC"), days_ago=3)
    transcripts.write(*transcripts.result(f"NEW-BEFORE {from_command} NEW-AFTER", "nn-gdocs read NEW-DOC"), days_ago=1)
    told = {"toolUseID": "call", "type": "hook_additional_context", "content": [f"HEARD-BEFORE {from_hook} HEARD-AFTER"]}
    transcripts.write({"type": "attachment", "attachment": told})
    transcripts.write(*transcripts.result(f"READ-BEFORE {from_tool} READ-AFTER", tool="mcp__nn-gdocs__gdocs_read"))
    far_before = f"FAR-BEFORE There was no task called{gap(1600)}"  # the longest part alone, too far from the message to be a part of it
    transcripts.write(*transcripts.result(f"{far_before}WHOLE-BEFORE {filled_in(TASK)} WHOLE-AFTER"), days_ago=3)
    transcripts.write(*transcripts.result("PART-BEFORE There was no task called walrus"), days_ago=1)  # the longest part
    world.commit({tool_path("a"): source([TASK if piece == as_piece(TASK) else piece for piece in pieces])})
    world.run()
    briefs = {text: call.brief for call in world.calls if call.kind == READ for text in call.given.values()}
    command_case, hook_case, tool_case, value_case, no_case = (briefs[piece].partition(f': "{piece}"')[2] for piece in pieces)
    shown_to = {start: [piece for piece in pieces if f"{start}-BEFORE" in briefs[piece]] for start in ("NEW", "HEARD", "READ", "WHOLE", "OLD", "PART", "FAR")}
    assert shown_to == {"NEW": [from_command], "HEARD": [from_hook], "READ": [from_tool], "WHOLE": [as_piece(TASK)], "OLD": [], "PART": [], "FAR": []}
    assert "nn-gdocs read NEW-DOC" in command_case and f"NEW-BEFORE {from_command} NEW-AFTER" in command_case
    assert "hook" in hook_case.lower() and f"HEARD-BEFORE {from_hook} HEARD-AFTER" in hook_case and "nn-gdocs" not in hook_case
    assert [part for part in ("mcp__nn-gdocs__gdocs_read", "DOC-OF-THE-TOOL", f"READ-BEFORE {from_tool} READ-AFTER") if part not in tool_case] == []
    assert f"WHOLE-BEFORE {filled_in(TASK)} WHOLE-AFTER" in value_case
    assert no_case.count(never_seen) == 1  # when it is shown


@pytest.mark.parametrize(
    ("counts", "shown"),
    [
        pytest.param({"The first piece of it": 3, "The second piece of it": 2}, [2], id="the rarest piece's, not the newest"),
        pytest.param({"The first piece of it": 2, "The second piece of it": 0}, [], id="none, because one never came"),
        pytest.param({NOT_COUNTED: 2, "The second piece of it": 2}, [2], id="beside a piece that isn't counted"),
    ],
)
def test_which_case_the_reader_gets_of_a_message_with_several_pieces(world, transcripts, counts, shown):
    """The first piece always came later than the second."""
    for number, (piece, times) in enumerate(counts.items(), 1):
        transcripts.see(f"CASE-OF-{number} {piece}", times, days_ago=number)
    world.commit({tool_path("a"): source(list(counts))})
    world.messages = [tuple(counts)]
    world.run()
    [brief] = [call.brief for call in world.calls if call.kind == READ]
    assert [number for number in (1, 2) if f"CASE-OF-{number}" in brief] == shown


@pytest.mark.parametrize(
    ("where", "other", "times", "whole", "taken", "sent"),
    [
        pytest.param("another batch", SECOND, 5, f"{SECOND} {FIRST}", True, (5, 2), id="another batch, seen 5 times"),
        pytest.param("another batch", SECOND, 5, f"{FIRST} {SECOND}", True, (5, 2), id="another batch, but later in the message"),
        pytest.param("another batch", SECOND, 4, f"{SECOND} {FIRST}", True, None, id="another batch, seen 4 times"),
        pytest.param("an earlier run", SECOND, 4, f"{SECOND} {FIRST}", True, None, id="read by an earlier run"),
        pytest.param("another program", SECOND, 4, f"{SECOND} {FIRST}", False, (9, 2), id="only in another program"),
        pytest.param("another batch", "This is not in the message", 4, f"Read this: {FIRST}", False, (9, 42), id="not in the message"),
        pytest.param("another batch", INSIDE_FIRST, 1, FIRST, False, (9, 42), id="only inside a longer piece"),
        pytest.param("another batch", INSIDE_FIRST, 1, f"{INSIDE_FIRST}: {FIRST}", False, (9, 2), id="inside a longer piece and beside it"),
        pytest.param("an earlier run", AROUND_FIRST, 5, AROUND_FIRST, True, (5, 2), id="a longer piece, seen 5 times"),
        pytest.param("an earlier run", AROUND_FIRST, 4, AROUND_FIRST, True, None, id="a longer piece, seen 4 times"),
        pytest.param("another batch", IN_PARTS, 4, f"{filled_in(IN_PARTS)} {FIRST}", True, None, id="one with two parts"),
        pytest.param("another batch", IN_PARTS, 4, f"and the end of it {FIRST} The second piece of it", False, (9, 42), id="its parts in another order"),
        pytest.param("another batch", NOT_COUNTED, 4, f"{NOT_COUNTED} {FIRST}", False, (9, 42), id="one that isn't counted"),
    ],
)
def test_which_pieces_outside_the_batch_are_the_messages_too(world, transcripts, where, other, times, whole, taken, sent):
    """The first call can't give them, but the message's text shows them. They decide on times_seen_at_most, the real case and the line."""
    transcripts.see(f"CASE-OF-GIVEN {FIRST}", 9, days_ago=1)
    transcripts.see(f"CASE-OF-OTHER {filled_in(other)}", times, days_ago=2)
    if where == "another batch":
        pieces = [other, *texts("a", 39), FIRST]
    else:
        in_program = "b" if where == "another program" else "a"
        world.commit({tool_path(in_program): source([other])})
        assert world.run()["pieces_read"] == 1
        pieces = [FIRST] if where == "another program" else [other, FIRST]
    world.commit({tool_path("a"): source(pieces)})

    def show_the_whole_message(answer):
        for message in answer["messages"]:
            if message["text"] == FIRST:
                message["text"] = whole

    world.spoil(LIST, "it", show_the_whole_message)
    world.verdicts[whole] = "guessed"
    ran = world.run()
    assert [(found["message"], found["times_seen_at_most"], found["line"]) for found in ran["findings"]] == ([(whole, *sent)] if sent else [])
    [brief] = [call.brief for call in world.calls if call.kind == READ and whole in call.given.values()]
    assert [name for name in ("CASE-OF-GIVEN", "CASE-OF-OTHER") if name in brief] == ["CASE-OF-OTHER" if taken else "CASE-OF-GIVEN"]


def test_a_piece_of_which_the_message_holds_only_the_longest_part_is_not_the_messages(world, transcripts):
    transcripts.see(filled_in(APPROVAL), 9)
    transcripts.see(filled_in(NO_APPROVAL), 4)
    world.commit({tool_path("a"): source([NO_APPROVAL])})
    assert world.run()["pieces_read"] == 1
    world.commit({tool_path("a"): source([NO_APPROVAL, APPROVAL])})
    world.verdicts[as_piece(APPROVAL)] = "guessed"
    ran = world.run()
    assert ran.code == 1 and [(found["times_seen_at_most"], found["line"]) for found in ran["findings"]] == [(9, 3)]


# Nothing secret gets out


def test_secrets_the_command_and_distant_text_stay_in_the_transcript(world, transcripts):
    [piece] = texts("a", 1)
    in_command, in_result = ("ghp_" + letter * 36 for letter in "Ab")
    said = f"{FAR_AWAY}{' word' * 400} {in_result} {piece} {in_result}{' word' * 400}{FAR_AWAY}"
    for _ in range(5):
        transcripts.write(*transcripts.result(said, f"{NN_COMMAND} walrus --token {in_command}"))
    kept_out = tuple(str(folder.relative_to(world.home)) for folder in transcripts.folders.values())
    world.add(a=1)
    world.verdicts[piece] = "guessed"
    ran = world.run()
    assert ran.code == 1 and ran["findings"][0]["times_seen_at_most"] == 5
    written = [text.decode(errors="replace") for name, text in read_tree(world.home).items() if not name.startswith(kept_out)]
    texts_out = [call.brief for call in world.calls] + [text for _, text in world.notices] + [json.dumps(ran)] + written
    assert [word for word in (in_command, in_result, FAR_AWAY) if any(word in text for text in texts_out)] == []
    assert not any(b"walrus" in text for text in (*read_tree(world.tool_folder).values(), world.log.read_bytes()))
