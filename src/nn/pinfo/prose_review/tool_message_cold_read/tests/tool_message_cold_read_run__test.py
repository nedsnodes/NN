"""Tests of the command run of tool_message_cold_read (prose_review__contract, section 3): when a piece counts as read, what is sent and when, what a
failure leaves behind, trials and dry runs, and two commands at once."""

import json
import os
import re
import shlex
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import (
    CALL_COST,
    COMPARE,
    LIST,
    NO_ANSWER,
    READ,
    TOOLS_PAGE,
    UNPARSED_ANSWER,
    context_files,
    fail_without_a_folder,
    give_one_twice,
    in_batches,
    is_one_more_line,
    read_tree,
    run_git,
    source,
    texts,
    tool_path,
)

MODULE_COMMAND = "uv run --project ~/NN python -m nn.pinfo.prose_review.tool_message_cold_read "
CAUSE = NO_ANSWER["reasons"][0]
SENT_FIELDS = ("id", "program", "line", "message", "shown_when", "right_step", "reader_step", "reason", "better_wording")


def messages(answer):
    return [finding["message"] for finding in answer["findings"]]


def warning_about(answer, program):
    """The warning that names this program, in small letters."""
    [warning] = [warning.lower() for warning in answer["warnings"] if tool_path(program) in warning]
    return warning


def leave_one_out(answer):
    answer["messages"].pop()


def add_one(message_id):
    return lambda answer: answer["messages"].append(answer["messages"][0] | {"id": message_id})


def change_first(**fields):
    return lambda answer: answer["messages"][0].update(fields)


# When a piece counts as read


def test_pieces_with_usable_answers_are_not_read_again(world):
    world.add(a=2)
    ran = world.run()
    assert ran.code == 0 and ran["findings"] == [] and ran["pieces_read"] == 2 and ran["new_pieces_left"] == 0
    assert [call.kind for call in world.calls] == [LIST, READ, READ, COMPARE] and world.batches() == [texts("a", 2)]
    assert ran["cost_usd"] == pytest.approx(4 * CALL_COST)
    ran = world.run()
    assert ran.code == 0 and ran["pieces_read"] == 0 and world.calls == []


@pytest.mark.parametrize(
    ("kind", "change"),
    [
        pytest.param(LIST, NO_ANSWER, id="call 1 fails"),
        pytest.param(READ, NO_ANSWER, id="call 2 fails"),
        pytest.param(COMPARE, NO_ANSWER, id="call 3 fails"),
        pytest.param(READ, fail_without_a_folder, id="call 2 gets no temporary folder"),
        pytest.param(LIST, leave_one_out, id="a piece in no list"),
        pytest.param(LIST, lambda answer: answer["not_for_agents"].append(1), id="a piece in both lists"),
        pytest.param(LIST, lambda answer: answer["not_for_agents"].append(99), id="a number that isn't in the batch"),
        pytest.param(LIST, lambda answer: answer["messages"][0].pop("right_step"), id="a message without right_step"),
        pytest.param(LIST, lambda answer: answer["messages"][1].update(id=answer["messages"][0]["id"]), id="two messages with one id"),
        pytest.param(READ, leave_one_out, id="call 2 leaves its message out"),
        pytest.param(READ, add_one("m1"), id="call 2 gives the batch's first message too"),
        pytest.param(READ, give_one_twice, id="call 2 gives its message twice"),
        pytest.param(READ, lambda answer: answer["messages"][0].pop("next_step"), id="call 2 without next_step"),
        pytest.param(COMPARE, leave_one_out, id="call 3 leaves a message out"),
        pytest.param(COMPARE, add_one("m99"), id="call 3 invents a message"),
        pytest.param(COMPARE, give_one_twice, id="call 3 gives a message twice"),
        pytest.param(COMPARE, change_first(verdict="unsure"), id="an unknown verdict"),
        pytest.param(COMPARE, change_first(verdict="misled", reason="It misleads.", better_wording=None), id="misled without a better wording"),
    ],
)
def test_a_batch_with_a_missing_or_unusable_answer_is_read_again_and_the_other_batch_counts(world, kind, change):
    """Of the three second calls of the batch, only the one for its second message is changed."""
    world.add(a=3, b=40)
    misleading = texts("b", 40)[6]
    world.mislead(misleading)
    world.spoil(kind, "a", change, number=2)
    ran = world.run()
    assert ran.code == 1 and ran["pieces_read"] == 40 and messages(ran) == [misleading] and len(world.notices) == 1
    assert "next run" in warning_about(ran, "a") and tool_path("b") not in warning_about(ran, "a")
    world.spoiled.clear()
    ran = world.run()
    assert ran.code == 0 and ran["pieces_read"] == 3 and world.batches() == [texts("a", 3)] and world.notices == []


def test_a_run_that_changes_nothing_writes_only_its_line(world):
    world.add(a=1)
    first = world.run()
    before = read_tree(world.home)
    for name in before:
        os.utime(world.home / name, (0, 0))
    second = world.run()
    after = read_tree(world.home)
    [written] = [name for name in after if after[name] and (world.home / name).stat().st_mtime]  # an empty file is only a lock
    assert world.home / written == world.log and set(after) == set(before) and is_one_more_line(before[written], after[written])
    assert first["changed"] is True and second["changed"] is False


def test_a_piece_may_be_in_two_messages(world):
    first, second = texts("a", 2)
    world.add(a=2)
    world.messages = [(first, second), (second,)]
    ran = world.run()
    assert ran.code == 0 and ran["pieces_read"] == 2
    both = [f"{first} {second}", second]
    given = {kind: sorted(list(call.given.values()) for call in world.calls if call.kind == kind) for kind in (READ, COMPARE)}
    assert given == {READ: sorted([message] for message in both), COMPARE: [both]}
    assert world.run().code == 0 and world.calls == []


def test_a_batch_without_a_message_for_agents_counts_as_read_after_one_call(world):
    world.add(a=2)
    world.not_for_agents = set(texts("a", 2))
    ran = world.run()
    assert ran.code == 0 and ran["pieces_read"] == 2 and [call.kind for call in world.calls] == [LIST]
    assert world.run().code == 0 and world.calls == []


@pytest.mark.parametrize(("age", "change"), [("new", leave_one_out), ("old", UNPARSED_ANSWER)], ids=["new and unusable", "old and unparsed"])
def test_pieces_are_set_aside_after_three_unusable_answers(fresh, age, change):
    if age == "new":
        fresh.settle()
    fresh.add(a=20, b=3)
    fresh.spoil(LIST, "a", change)
    both = [texts("a", 20) + texts("b", 3)]
    for number in range(1, 4):
        ran = fresh.run()
        assert ran.code == 0 and fresh.batches() == both
        warnings = " ".join(ran["warnings"])
        assert (MODULE_COMMAND in warnings) == (number == 3)  # the command for a trial of the pieces that are set aside
        assert ("next run" if number < 3 else "set aside") in warnings.lower()
    fresh.spoiled.clear()
    ran = fresh.run()
    assert ran.code == 0 and fresh.calls == [] and ran[f"{age}_pieces_left"] == 0
    [warning] = [warning for warning in ran["warnings"] if MODULE_COMMAND in warning]
    assert re.search(r"\b23\b", warning)
    command, *words = shlex.split(warning.partition(MODULE_COMMAND)[2])  # the trial that the warning gives, as it stands
    assert command == "run" and fresh.run(*words)["pieces_read"] == 23 and fresh.batches() == both


@pytest.mark.parametrize(("kind", "with_another_batch"), [(LIST, True), (READ, False)], ids=["another batch got answers", "its own call 1 got an answer"])
def test_a_missing_answer_counts_against_a_piece_if_another_call_of_the_run_got_one(world, kind, with_another_batch):
    world.add(a=2)
    world.spoil(kind, "a", NO_ANSWER)
    for number in range(3):
        if with_another_batch:
            world.add(**{f"b{number}": 40})
        ran = world.run()
        assert ran.code == 0 and texts("a", 2) in world.batches() and any(tool_path("a") in text and CAUSE in text for text in ran["warnings"])
    world.spoiled.clear()
    assert world.run().code == 0 and world.calls == []


def test_an_outage_counts_against_no_piece(world):
    world.add(a=2, b=40)
    for program in ("a", "b"):
        world.spoil(LIST, program, NO_ANSWER)
    for _ in range(4):
        ran = world.run()
        assert ran.code == 2 and ran["pieces_read"] == 0 and ran["new_pieces_left"] == 42
        reasons = " ".join(ran["reasons"])
        assert [part for part in (tool_path("a"), tool_path("b"), CAUSE, "next run") if part.lower() not in reasons.lower()] == []
    world.spoiled.clear()
    ran = world.run()
    assert ran.code == 0 and ran["pieces_read"] == 42


def test_the_output_says_what_to_do_after_a_failed_batch(world):
    """The next runs try it again by themselves, but a trial has to be run again."""
    world.add(a=1)
    world.spoil(LIST, "a", leave_one_out)
    trial = world.run("--program", tool_path("a"))
    [reason] = trial["reasons"]
    assert trial.code == 2 and "trial again" in reason.lower() and "next run" not in reason.lower()
    ran = world.run()
    assert ran.code == 0 and "next run" in warning_about(ran, "a") and "trial again" not in warning_about(ran, "a")


def test_failed_trials_count_against_no_piece(world):
    world.add(a=2)
    world.spoil(LIST, "a", leave_one_out)
    for _ in range(3):
        assert world.run("--program", tool_path("a")).code == 2
    world.spoiled.clear()
    assert world.run()["pieces_read"] == 2 and world.batches() == [texts("a", 2)]


def test_a_moved_or_copied_program_has_no_unread_piece_but_a_changed_text_is_one(world):
    world.add(a=3)
    world.run()
    world.commit({tool_path("a"): None, tool_path("b"): source(texts("a", 3))})
    ran = world.run()
    assert ran.code == 0 and world.calls == [] and ran["new_pieces_left"] == 0
    world.commit({tool_path("c"): source(texts("a", 3))})
    assert world.run().code == 0 and world.calls == []
    changed = [*texts("a", 3)[:2], "Message 1 of a was changed after that"]
    world.commit({tool_path("b"): source(changed)})
    assert world.run()["pieces_read"] == 1 and world.batches() == [changed[2:]]


# Nothing is sent twice, and nothing is lost


def test_a_misled_finding_is_sent_once(world):
    world.add(a=2)
    world.mislead(texts("a", 2)[1])
    ran = world.run()
    assert ran.code == 1 and messages(ran) == [texts("a", 2)[1]] and [owner for owner, _ in world.notices] == ["tools_manager"]
    for _ in range(2):
        ran = world.run()
        assert ran.code == 0 and ran["findings"] == [] and world.notices == []


def test_an_unsent_finding_is_dropped_when_one_of_its_pieces_is_gone_from_main(world):
    first, second = texts("a", 2)
    world.add(a=2)
    world.messages = [(first, second)]
    world.mislead(f"{first} {second}")
    world.send_failures["tools_manager"] = "no such session"
    assert world.run().code == 2 and len(world.notices) == 1
    world.send_failures.clear()
    world.commit({tool_path("a"): source([first])})
    planned = world.run("--dry_run")
    assert planned.code == 0 and planned["findings_to_send"] == [] and planned["changed"] is True
    ran = world.run()
    assert ran.code == 0 and ran["findings"] == [] and ran["changed"] is True and world.notices == []
    assert world.run("--dry_run")["changed"] is False


@pytest.mark.parametrize("fails_first", [False, True])
def test_of_two_misled_findings_that_share_a_piece_only_the_first_is_sent(world, fails_first):
    """Also when its notice fails at first."""
    first, shared, last = texts("a", 3)
    world.add(a=3)
    world.messages = [(first, shared), (shared, last)]
    world.mislead(f"{first} {shared}", f"{shared} {last}")
    if fails_first:
        world.send_failures["tools_manager"] = "no such session"
        assert world.run().code == 2
        [(_, notice)] = world.notices
        assert first in notice and last not in notice
        world.send_failures.clear()
    ran = world.run()
    assert ran.code == 1 and messages(ran) == [f"{first} {shared}"] and len(world.notices) == 1
    for _ in range(2):
        assert world.run().code == 0 and world.notices == []


@pytest.mark.parametrize("same_message", [False, True])
def test_a_misled_finding_that_was_not_due_is_dropped_only_if_the_sent_one_is_on_the_same_message(world, same_message):
    """The two share a piece. When the first is sent, the message of the second hasn't come yet."""
    first, shared, last = texts("a", 3)
    world.add(a=3)
    world.messages = [(shared,), (shared, last)] if same_message else [(first, shared), (shared, last)]
    sent, other = f"{shared} {last}" if same_message else f"{first} {shared}", f"{shared} {last}"
    if same_message:  # then the first call names only one of the pieces for the first
        world.spoil(LIST, "a", lambda answer: answer["messages"][0].update(text=sent))
    world.verdicts = {sent: "misled", other: "misled"}
    world.transcripts.see(shared if same_message else sent, 1)
    ran = world.run()
    assert ran.code == 1 and messages(ran) == [sent]
    world.transcripts.see(other, 1)
    assert messages(world.run()) == ([] if same_message else [other]) and len(world.notices) == (not same_message)


def test_each_owner_gets_one_notice_with_all_that_it_needs(world):
    far_down = "\n" * 7000  # so that no line number stands in the notice by chance
    world.add(b=1)
    world.commit({tool_path("a"): far_down + source(texts("a", 2)), "src/nn/elsewhere/c.py": far_down + source(texts("c", 1))})
    world.mislead(*(texts("a", 2) + texts("b", 1) + texts("c", 1)))
    ran = world.run()
    assert ran.code == 1 and len(ran["findings"]) == 4
    assert sorted(owner for owner, _ in world.notices) == ["prose_review_system_manager", "tools_manager"]
    notices = {owner: " ".join(text.split()) for owner, text in world.notices}
    for finding in ran["findings"]:
        owner = "prose_review_system_manager" if finding["program"] == "src/nn/elsewhere/c.py" else "tools_manager"
        assert [field for field in SENT_FIELDS if str(finding[field]) not in notices[owner]] == []
        assert [name for name, text in notices.items() if finding["id"] in text] == [owner]


def test_the_record_decision_command_in_the_notice_works(world):
    """It is run as it stands, with only its placeholders filled in and the brackets of an optional part left out."""
    world.add(a=2)
    world.mislead(*texts("a", 2))
    world.run()
    [(_, notice)] = world.notices
    [command] = [line for line in notice.splitlines() if MODULE_COMMAND in line]
    start, _, rest = command.partition(MODULE_COMMAND)
    words = shlex.split(rest.replace("[", "").replace("]", ""))
    assert start == "" and words[0] == "record_decision"
    for option, value in {"--decision": "accepted", "--reason": "It is clearer now"}.items():
        words[words.index(option) + 1] = value
    assert world.command(*words).code == 0
    report = world.command("decisions_report")
    assert (report["accepted"], report["undecided"]) == (2, 0)


@pytest.mark.parametrize("fails_first", [False, True])
def test_without_a_fake_send_the_notice_is_kept_for_the_owner_and_no_claude_starts(world, tmp_path, monkeypatch, fails_first):
    """The real send_named_agent_message runs. It first fails if a file stands in the place of its folder."""
    programs = tmp_path / "programs"
    programs.mkdir()
    (programs / "claude").write_text(f"#!/bin/bash\necho started >> {programs}/calls\n")
    (programs / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", str(programs), prepend=os.pathsep)
    agents = Path.home() / ".config/nn-agents/nn-agents.json"
    agents.parent.mkdir(parents=True)
    agents.write_text(json.dumps({"agents": {"made_up_manager": {}}}))
    world.with_real_sender = True
    world.commit({TOOLS_PAGE: "Owner: made_up_manager\n"})  # so that a mistake can't reach a real agent
    world.add(a=1)
    world.mislead(*texts("a", 1))
    messages_folder = Path.home() / ".local/state/nn-agents"
    waiting = messages_folder / "waiting_messages"
    if fails_first:
        messages_folder.mkdir(parents=True)
        waiting.write_text("in the way")
        failed = world.run()
        assert failed.code == 2 and failed["findings"] == []
        waiting.unlink()
    ran = world.run()
    assert ran.code == 1 and messages(ran) == texts("a", 1)
    kept = [path.read_text() for path in (waiting / "made_up_manager").iterdir()]
    named = [Path(word) for text in kept for word in re.findall(r"/[\w./-]+\.md", text)]
    shown = "\n".join(kept + [path.read_text() for path in named if path.parent == messages_folder / "messages"])
    assert ran["findings"][0]["id"] in shown and f"{MODULE_COMMAND}record_decision" in shown
    assert world.run().code == 0 and not (programs / "calls").exists()


# A failed call or a failed send


@pytest.mark.parametrize("with_new_findings", [True, False])
def test_a_finding_whose_notice_failed_is_sent_by_the_next_run(world, with_new_findings):
    """Without new findings, the next run comes 8 days later, when its message doesn't count any more."""
    world.add(a=1)
    world.mislead(*(texts("a", 1) + texts("b", 1)))
    world.send_failures["tools_manager"] = "no such session"
    ran = world.run()
    assert ran.code == 2 and ran["findings"] == [] and ran["pieces_read"] == 1 and len(world.notices) == 1
    world.send_failures.clear()
    expected = texts("a", 1)
    if with_new_findings:
        world.add(b=1)
        expected += texts("b", 1)
    else:
        world.now += timedelta(days=8)
    ran = world.run()
    assert ran.code == 1 and sorted(messages(ran)) == expected and ran["changed"] is True
    [(owner, notice)] = world.notices
    assert owner == "tools_manager" and all(finding["id"] in notice for finding in ran["findings"])
    assert bool(world.calls) == with_new_findings
    assert world.run().code == 0 and world.notices == []


@pytest.mark.parametrize("gone", [False, True], ids=["pieces still on main", "pieces gone from main"])
def test_a_finding_with_a_decision_counts_as_sent_although_its_notice_failed(world, gone):
    """The notice did arrive, so the owner could decide."""
    world.add(a=2)
    world.mislead(*texts("a", 2))
    world.send_failures["tools_manager"] = "no answer in time"
    assert world.run().code == 2
    decided, waiting = world.run("--dry_run")["findings_to_send"]
    assert world.command("record_decision", decided, "--decision", "accepted").code == 0
    world.send_failures.clear()
    if gone:
        world.commit({tool_path("a"): None})
    expected = [] if gone else [waiting]
    assert world.run("--dry_run")["findings_to_send"] == expected
    assert [found["id"] for found in world.run()["findings"]] == expected and not any(decided in notice for _, notice in world.notices)
    assert world.run().code == 0 and world.notices == []
    report = world.command("decisions_report")
    assert (report["accepted"], report["undecided"]) == (1, len(expected))


def test_a_notice_that_fails_for_one_owner_holds_up_no_other(world):
    """The first run also has a failed batch, which is only a warning beside the reason for the exit."""
    world.add(a=1, d=40)
    world.spoil(READ, "d", NO_ANSWER)
    world.commit({"src/nn/elsewhere/c.py": source(texts("c", 1))})
    world.mislead(*(texts("a", 1) + texts("c", 1)))
    world.send_failures["tools_manager"] = "no such session"
    ran = world.run()
    assert ran.code == 2 and messages(ran) == texts("c", 1) and len(world.notices) == 2
    assert "next run" in warning_about(ran, "d") and not any(tool_path("d") in reason or CAUSE in reason for reason in ran["reasons"])
    world.send_failures.clear()
    world.spoiled.clear()
    ran = world.run()
    assert ran.code == 1 and messages(ran) == texts("a", 1) and [owner for owner, _ in world.notices] == ["tools_manager"]


@pytest.mark.parametrize("options", [(), ("--dry_run",), ("--program", tool_path("a"))], ids=["run", "dry run", "trial"])
def test_without_a_fetch_nothing_is_read_or_sent(world, options):
    world.add(a=1)
    world.mislead(*texts("a", 1))
    away = world.origin.rename(world.origin.with_name("away"))
    ran = world.run(*options)
    assert ran.code == 2 and world.calls == [] and world.notices == []
    away.rename(world.origin)
    ran = world.run()
    assert ran.code == 1 and messages(ran) == texts("a", 1) and len(world.notices) == 1


@pytest.mark.parametrize("find_folder", [lambda world: world.tool_folder, lambda world: world.log.parent], ids=["its own", "its log's"])
def test_without_its_folders_a_run_reads_and_sends_nothing(fresh, find_folder):
    fresh.add(a=1)
    fresh.mislead(*texts("a", 1))
    folder = find_folder(fresh)
    folder.parent.mkdir(parents=True)
    folder.write_text("in the way")
    assert fresh.run().code == 2 and fresh.calls == [] and fresh.notices == []


def test_the_run_after_a_killed_one_starts_normally_and_reads_its_pieces(world, tmp_path):
    world.add(a=2)
    child = (
        "import pathlib, sys; from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import World; "
        "World(pathlib.Path(sys.argv[1])).run_killed()"
    )
    env = os.environ | {"TMPDIR": str(tmp_path)}  # a killed run can't remove its temporary folder, so it goes where pytest removes it
    killed = subprocess.run([sys.executable, "-c", child, str(tmp_path)], check=False, capture_output=True, text=True, timeout=60, env=env)
    assert killed.returncode == -9, killed.stderr[-300:]
    ran = world.start()  # there is no wait, because a killed run is no round
    assert ran.code == 0 and ran["pieces_read"] == 2 and world.batches() == [texts("a", 2)]


@pytest.mark.parametrize(
    ("name", "options"),
    [
        *((name, ()) for name in context_files()),
        ("AGENTS.md", ("--dry_run",)),
    ],
)
def test_without_a_context_file_on_main_no_model_is_called(world, name, options):
    world.add(a=1)
    world.commit({name: None})
    before = read_tree(world.home)
    ran = world.run(*options)
    assert ran.code == 2 and world.calls == [] and world.notices == [] and Path(name).name in " ".join(ran["reasons"])
    assert not options or read_tree(world.home) == before
    world.commit({name: context_files()[name]})
    assert world.run()["pieces_read"] == 1 and world.batches() == [texts("a", 1)]


@pytest.mark.parametrize(
    ("name", "content", "options"),
    [
        *((f"tool_message_{call}__{kind}", None, ()) for call in ("list", "read", "compare") for kind in ("mini_agent_setup.json", "prompt.md")),
        ("tool_message_list__mini_agent_setup.json", b"{not JSON", ()),
        ("tool_message_list__mini_agent_setup.json", None, ("--dry_run",)),
        ("tool_message_read__prompt.md", None, ("--dry_run",)),
        ("tool_message_compare__mini_agent_setup.json", b"{not JSON", ("--dry_run",)),
    ],
)
def test_without_a_usable_setup_or_prompt_file_no_model_is_called(repo_copy, world, tmp_path, monkeypatch, name, content, options):
    world.add(a=1)
    child = (
        "import pathlib, sys; from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import World; "
        "world = World(pathlib.Path(sys.argv[1])); code = world.call_main('run', *sys.argv[2:]); print(); print(code, len(world.calls), len(world.notices))"
    )
    monkeypatch.setenv("PYTHONPATH", str(repo_copy / "src"))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    before = read_tree(world.home)
    [target] = (repo_copy / "src/nn/pinfo/prose_review").rglob(name)
    away = target.rename(target.with_name("away"))
    try:
        if content is not None:
            target.write_bytes(content)
        done = subprocess.run([sys.executable, "-c", child, str(tmp_path), *options], check=False, capture_output=True, text=True, timeout=60)
    finally:
        away.replace(target)
    assert "Traceback" not in done.stderr, done.stderr[-300:]
    shown, _, last = done.stdout.strip().rpartition("\n")
    answer = json.loads(shown)
    assert last == "2 0 0" and answer["output_state"] == "error" and name in " ".join(answer["reasons"])
    assert not options or read_tree(world.home) == before
    assert world.run()["pieces_read"] == 1 and world.batches() == [texts("a", 1)]


# Trials and dry runs


def test_a_trial_sends_and_saves_nothing_but_a_line_in_the_log_of_runs(world):
    world.add(a=3)
    world.run()
    misled, guessed, _ = texts("a", 3)
    world.mislead(misled)
    world.verdicts[guessed] = "guessed"
    before = read_tree(world.home)
    ran = world.run("--program", tool_path("a"))
    assert ran.code == 1 and messages(ran) == [misled, guessed] and [found["verdict"] for found in ran["findings"]] == ["misled", "guessed"]
    assert world.notices == [] and ran["changed"] is False
    after = read_tree(world.home)
    assert set(after) == set(before)
    [changed] = [name for name in after if after[name] != before[name]]
    assert world.home / changed == world.log and is_one_more_line(before[changed], after[changed])
    answer = world.command("record_decision", ran["findings"][0]["id"], "--decision", "accepted")
    assert answer.code == 1 and answer["unknown_ids"] == [ran["findings"][0]["id"]]


def test_a_trial_with_a_failed_batch_lists_what_the_other_one_found(world):
    world.add(a=2, b=40)
    [misleading] = texts("b", 1)
    world.mislead(misleading)
    world.spoil(READ, "a", NO_ANSWER)
    ran = world.run("--program", tool_path("a"), "--program", tool_path("b"))
    assert ran.code == 2 and messages(ran) == [misleading] and world.notices == [] and "trial again" in " ".join(ran["reasons"]).lower()


def test_a_trial_reads_all_pieces_of_its_program_and_marks_none_as_read(world):
    everything = texts("a", 13 * 40 + 1)
    world.add(a=len(everything))
    assert world.run()["pieces_read"] == 320
    ran = world.run("--program", tool_path("a"))
    assert ran.code == 0 and ran["findings"] == [] and ran["pieces_read"] == len(everything) and world.batches() == sorted(in_batches(everything))
    ran = world.run()
    assert ran["pieces_read"] == 201 and world.batches() == sorted(in_batches(everything)[8:])


def test_a_trial_reads_the_programs_that_it_is_given_and_no_other(world):
    world.add(a=1, b=1, c=1)
    assert world.run("--program", tool_path("c"), "--program", tool_path("a")).code == 0
    assert sorted(text for batch in world.batches() for text in batch) == texts("a", 1) + texts("c", 1)


@pytest.mark.parametrize(
    ("name", "others"),
    [
        ("src/nn/tools/missing.py", ("--program", tool_path("a"))),
        ("src/nn/tools/missing.py", ("--dry_run",)),
        ("src/nn/tools/only_here.py", ()),
        ("src/nn/tools/tests/a__test.py", ()),
        ("src/nn/tools/tools__AA.md", ()),
    ],
)
def test_a_trial_of_what_is_no_program_on_main_calls_no_model(world, name, others):
    world.add(a=1)
    world.commit({"src/nn/tools/tests/a__test.py": source(texts("t", 1))})
    (world.repo / "src/nn/tools/only_here.py").write_text(source(texts("h", 1)))
    assert world.run(*others, "--program", name).code == 2 and world.calls == []


def test_a_dry_run_plans_what_the_next_run_reads_and_writes_nothing(world):
    world.add(a=2, b=3, c=37, d=1, e=401)
    world.mislead(*texts("a", 2))
    before = read_tree(world.home)
    planned = world.run("--dry_run")
    assert planned.code == 0 and world.calls == [] and world.notices == [] and read_tree(world.home) == before
    world.run()
    assert sorted((sorted(batch["programs"]), batch["pieces"]) for batch in planned["batches"]) == world.programs_and_sizes()


def test_a_dry_run_says_whether_a_run_has_anything_to_do(world):
    [piece] = texts("a", 1)
    nothing = world.run("--dry_run")
    assert (nothing.code, nothing["batches"], nothing["findings_to_send"], nothing["changed"]) == (0, [], [], False)
    world.add(a=1)
    unread = world.run("--dry_run")
    assert unread.code == 0 and len(unread["batches"]) == 1 and unread["findings_to_send"] == [] and unread["changed"] is True
    world.mislead(piece)
    world.send_failures["tools_manager"] = "no such session"
    assert world.run().code == 2
    world.send_failures.clear()
    waiting = world.run("--dry_run")
    trial = world.run("--dry_run", "--program", tool_path("a"))
    world.add(b=1)
    both = world.run("--dry_run")
    [sent] = world.run()["findings"]
    for planned, batches in ((waiting, 0), (both, 1)):
        assert planned.code == 1 and len(planned["batches"]) == batches and planned["findings_to_send"] == [sent["id"]] and planned["changed"] is True
    assert trial.code == 0 and trial["findings_to_send"] == [] and trial["changed"] is False
    assert world.run("--dry_run")["changed"] is False


def test_a_dry_run_says_that_a_run_would_forget_a_piece_that_is_gone(world):
    """The piece was set aside, so no batch and no finding is waiting."""
    world.add(a=1)
    world.spoil(LIST, "a", leave_one_out)
    for _ in range(3):
        assert world.run().code == 0
    assert world.run("--dry_run")["changed"] is False
    world.commit({tool_path("a"): None})
    planned = world.run("--dry_run")
    assert (planned.code, planned["batches"], planned["findings_to_send"], planned["changed"]) == (0, [], [], True)
    assert world.run()["changed"] is True and world.run("--dry_run")["changed"] is False


def test_a_dry_run_of_a_trial_plans_all_its_batches(world):
    world.add(a=521, b=1)
    planned = world.run("--dry_run", "--program", tool_path("a"))
    assert planned.code == 0 and world.calls == [] and all(batch["programs"] == [tool_path("a")] for batch in planned["batches"])
    assert sorted(batch["pieces"] for batch in planned["batches"]) == [1] + [40] * 13


def test_a_trial_or_a_dry_run_does_not_settle_which_pieces_are_old(fresh):
    fresh.add(a=1)
    assert fresh.run("--program", tool_path("a")).code == 0 and fresh.run("--dry_run")["changed"] is True
    fresh.add(b=160)
    ran = fresh.run()
    assert ran["pieces_read"] == 41 and ran["old_pieces_left"] == 120 and ran["new_pieces_left"] == 0


# Two at once


def test_during_a_run_a_second_one_is_refused_and_every_other_command_works(world):
    world.add(a=1)
    world.mislead(*(texts("a", 1) + texts("b", 1)))
    [earlier] = world.run()["findings"]
    world.add(b=1)
    during = {}

    def run_the_others(kind):
        world.during_call = None
        before, calls = read_tree(world.home), len(world.calls)
        during["run"] = world.command("run").code
        started = world.command("run", "--if_due")
        assert started.code == 0 and started["other_run_is_going"] is True
        assert read_tree(world.home) == before and len(world.calls) == calls
        for name, argv in {
            "trial": ("run", "--program", tool_path("a")),
            "dry run": ("run", "--dry_run"),
            "decision": ("record_decision", earlier["id"], "--decision", "accepted"),
        }.items():
            during[name] = world.command(*argv).code

    world.during_call = run_the_others
    ran = world.run()
    assert during == {"run": 2, "trial": 1, "dry run": 0, "decision": 0}
    assert ran.code == 1 and messages(ran) == texts("b", 1) and len(world.notices) == 1
    report = world.command("decisions_report")
    assert report["accepted"] == 1 and report["undecided"] == 1


def test_a_run_leaves_the_clone_as_it_was(world):
    (world.repo / "src/nn/tools/tools__AA.md").write_text("changed here\n")
    world.add(a=1)

    def state():
        files = {name: text for name, text in read_tree(world.repo).items() if not name.startswith(".git/")}
        return files, run_git("-C", world.repo, "rev-parse", "HEAD"), run_git("-C", world.repo, "status", "--porcelain")

    before = state()
    assert world.run()["pieces_read"] == 1 and state() == before
