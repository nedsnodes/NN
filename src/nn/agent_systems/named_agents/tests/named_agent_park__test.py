from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from nn.agent_systems.named_agents import named_agent_park
from nn.agent_systems.named_agents.named_agent_park import (
    main,
    report_named_agent_park_helper_failure,
    run_named_agent_park_helper,
)
from nn.agent_systems.named_agents.named_agent_start import main as start_main
from nn.agent_systems.named_agents.named_agent_start_inputs import NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE
from nn.agent_systems.named_agents.tests.park_and_hand_off_texts__common import advice_by_kind
from nn.agent_systems.tests.claude_terminals__common import api_error
from nn.common.trial_share__common import find_trial_number

# --- The promises in section 3 of agent_systems__contract, through the functions that it names.

NAME, ACCOUNT = "trial", "test-account"
ALERT_MODULE = "nn.agent_systems.named_agents.send_named_agent_alert"
OLD_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
NOTE = """- "In the middle" of it's $HOME, `id` and a\\b.\n\n- Señor, the next step.\n"""  # a session handoff note
QUIET, AUTOMATIC, PARK, CANCELLED = (f"{NAME}-{kind}park" for kind in ("quiet-", "automatic-", "", "cancelled-"))
EPOCH = 1_800_000_000  # wall_time when the test's clock says 0


@pytest.fixture
def ready(box):
    """trial is in the turn that runs named_agent_park, and is ready for it."""
    box.start_session(status="busy", sessionId=OLD_ID)
    box.write_record(OLD_ID)
    box.transcript = box.write_transcript(OLD_ID)
    return box


def assert_says_how_to_go_on(output, name):
    """After exit 1 or 2: fix it and run the command again. An agent that can't fix it tells someone, and doesn't end its turn as if it had parked."""
    said = output["next"].lower()
    assert re.search(r"\bfix\b[^.]*\breasons?\b", said) and re.search(r"\bagain\b", said), said
    told = set(re.findall(r"\b(?:tell|message|ask) (nn-leader|the user)\b", said))
    assert told == {"the user" if name == "nn-leader" else "nn-leader"}, said
    assert re.search(r"(\bnot|n't|\bnever|\bwithout)\b[^.]*\bend(ing)?\b[^.]*\bturn\b", said), said


def ends_session(text, session):
    """Whether the text gives the tmux command that ends this session, with or without quotes for the shell."""
    return re.search(rf"\btmux kill-session -t (['\"]?)={session}\1(?![\w-])", text)


def sentences(text):
    return re.split(r"(?<=[.;:])\s+", text)


def assert_says_how_to_end_the_turn(said, helper):
    """After exit 0: the agent ends its turn without the note in the chat. It knows what cancels the park, and that a new turn doesn't."""
    assert re.search(r"\bend (your|the|this) turn\b", said) and ends_session(said, helper), said
    parts = sentences(said)
    assert any(re.search(r"\bchat\b", part) and re.search(r"\b(not|without|never)\b|n't\b", part) for part in parts), said
    says_that_no_turn_cancels = any(re.search(r"\bturn\b.*(\bnot|n't|\bnever)\b.*\bcancel", part) for part in parts)
    assert says_that_no_turn_cancels == (helper == QUIET), said


WORK_TO_CANCEL_FOR = r"\bhave work\b|\bwork that you can do\b|\bstarted yourself\b"


def asks_for_a_note(said):
    return re.search(r"\bwrite (your|the|a)\b[^.;:]*\bnote\b", said)


def assert_says_to_leave_it_to_the_running_helper(output, helper):
    """The exception: a park or hand-off is already ending the session. The agent does what its reason says, and only fixes whatever else is wrong."""
    [reason] = [reason.lower() for reason in output["reasons"] if ends_session(reason, helper)]
    assert re.search(r"\b(by itself|on its own)\b[^.]*\bturn\b", reason) and re.search(r"(\bnot|n't|\bnever)\b[^.]*\banother\b", reason), reason
    advice = advice_by_kind(reason)
    assert re.search(r"\bcancel\b", advice["park"]) and re.search(r"\bwork that you can do\b", advice["park"]), reason
    assert re.search(r"\bstarted yourself\b", advice["park"]) and not re.search(WORK_TO_CANCEL_FOR, advice["hand-off"] + advice["both"]), reason
    assert re.search(r"\bwork\b", advice["hand-off"]) and re.search(r"\bnote\b", advice["hand-off"]), reason
    assert not ends_session(advice["hand-off"], helper) and not re.search(r"(?<!don't )(?<!not )\bcancel\b", advice["hand-off"]), reason
    said = output["next"].lower()
    assert re.search(r"\bdo what\b[^.]*\b(says?|reasons?)\b", said), said
    again = [part for part in re.split(r"(?<=[.;:])\s+", said) if re.search(r"\bagain\b", part)]
    assert again and all(re.search(r"(\bnot|n't|\bnever)\b[^.]*\bagain\b", part) for part in again), said
    assert any(re.search(r"\b(unless|until|once|before)\b[^.]*\bcancel", part) for part in again), said  # after that, it may park again
    if len(output["reasons"]) > 1:
        first = r"\bfirst fix\b|\bfix\b[^.]*\b(before|then)\b|\bbefore\b[^.]*\bfix\b"  # that reason says to end the turn
        assert re.search(first, said), said


@pytest.fixture
def park(ready, capsys):
    """Runs the command and returns its exit code and its JSON object."""

    def run_main(*options, name=ready.name):
        code = main([name, ACCOUNT, *options], paths=ready.park_paths, run=ready.run, python="PY")
        printed = capsys.readouterr()
        output, ready.stderr = json.loads(printed.out), printed.err
        assert {"output_state", "name", "hand_off", "dry_run", "changed", "reasons", "warnings"} <= output.keys()
        assert (output["name"], output["hand_off"], output["dry_run"]) == (name, "--hand-off" in options, "--dry-run" in options)
        assert ready.gdocs_commands() == []
        if code == 1 and f"{name}-park" in ready.tmux:
            assert_says_to_leave_it_to_the_running_helper(output, f"{name}-park")
        elif code:
            assert_says_how_to_go_on(output, name)
        return code, output

    return run_main


@pytest.fixture
def give_stdin(monkeypatch):
    """The command finds this text on standard input."""
    return lambda text: monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8"))


def fail(match, returncode=1, stdout="", error=None):
    def respond(command):
        if not match(command):
            return None
        if error:
            raise error
        return subprocess.CompletedProcess(command, returncode, stdout, "it failed")

    return respond


def helpers(box):
    return [command[command.index("-s") + 1] for command in box.started()]


def state(box):
    """What a park may not change, leaving out what git fetched."""
    files = {path: content for path, content in box.files_and_contents().items() if "/.git/" not in path and "origin.git" not in path}
    return files, box.git("rev-parse", "HEAD"), box.git("status", "--porcelain", "--branch"), box.git("branch", "--list")


# --- the results


@pytest.mark.parametrize(
    ("options", "setting", "output_state", "helper"),
    [
        ([], {}, "parking", QUIET),
        ([], {"park_quiet_wait_s": 30}, "parking", QUIET),
        ([], {"park_quiet_wait_s": 0}, "parking", PARK),
        (["--hand-off"], {}, "handing_off", PARK),
    ],
    ids=["default", "a short quiet wait", "no quiet wait", "hand-off"],
)
def test_a_ready_agent_gets_a_helper_and_goes_on_running(ready, park, options, setting, output_state, helper):
    ready.write_config(**setting)
    ready.write_record("00000000-0000-4000-8000-000000000000")  # not the session that runs
    before = state(ready)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"], output["warnings"]) == (0, output_state, True, [])
    assert helpers(ready) == [helper] and NAME in ready.tmux
    assert state(ready) == before
    assert str(ready.note_file(OLD_ID)) in output["next"] and asks_for_a_note(output["next"])
    assert_says_how_to_end_the_turn(output["next"], helper)


LEAVE_WORK = r"\bleave\b[^.;]*\bwork\b"


def assert_says_what_to_do_with_unfinished_work(said, kind):
    """A park is cancelled for it. A hand-off leaves it to the next session. The text says which of the two this is."""
    says_which = [re.search(r"\bis a (park|hand-off)\b", part) for part in sentences(said) if not re.search(r"\b(if|when|because)\b", part, re.IGNORECASE)]
    assert {found[1] for found in says_which if found} == {kind}, said
    advice = advice_by_kind(said)
    if kind == "park":
        assert re.search(WORK_TO_CANCEL_FOR, advice["park"]) and re.search(r"\bstarted yourself\b", advice["park"]), said
        assert re.search(r"\bcancel\b", advice["park"]) and re.search(r"\bnamed_agent_park\b[^.;]*\bagain\b", advice["park"]), said
    else:
        assert re.search(r"\bnext session\b", advice["hand-off"]) and re.search(LEAVE_WORK, advice["hand-off"]), said
        assert re.search(r"\bnote\b[^.;]*\bno task row\b", advice["hand-off"]), said
    assert not re.search(WORK_TO_CANCEL_FOR, advice["hand-off"] + advice["both"]) and not re.search(LEAVE_WORK, advice["park"] + advice["both"]), said


def assert_only_a_hand_off_is_told_about_work_that_goes_on(of_a_park, of_a_hand_off):
    assert_says_what_to_do_with_unfinished_work(of_a_park, "park")
    assert_says_what_to_do_with_unfinished_work(of_a_hand_off, "hand-off")
    of_a_park = sentences(of_a_park)
    extra = " ".join(sentence for sentence in sentences(of_a_hand_off) if sentence not in of_a_park)
    topics = [r"\bstill (runs?|running)\b", r"\bwatchers?\b", r"\brows?\b", r"\bscratch\b", r"\buser\b", r"\b(other|another) agents?\b"]
    assert [topic for topic in topics if not re.search(topic, extra, re.IGNORECASE)] == [], extra
    assert not re.search(r"\bwatchers?\b|\bscratch\b", " ".join(of_a_park), re.IGNORECASE)


def test_only_a_hand_off_is_told_what_to_do_about_work_that_goes_on(ready, park):
    assert_only_a_hand_off_is_told_about_work_that_goes_on(park()[1]["next"], park("--hand-off")[1]["next"])


def test_an_agent_whose_session_cannot_be_found_is_asked_for_its_note_as_the_last_message(ready, park):
    (ready.sessions_folder / f"{NAME}.json").unlink()
    ready.record.unlink()
    ready.transcript.unlink()
    code, output = park()
    assert (code, output["output_state"]) == (0, "parking")
    assert "session_handoff_notes" not in output["next"] and re.search(r"\blast message\b", output["next"])


@pytest.mark.parametrize(("options", "output_state", "earlier"), [([], "parking", QUIET), (["--hand-off"], "handing_off", AUTOMATIC)])
def test_a_dry_run_changes_nothing_and_leaves_an_earlier_helper(ready, park, give_stdin, options, output_state, earlier):
    ready.tmux.add(earlier)
    before = state(ready)
    code, output = park(*options, "--dry-run")
    assert (code, output["output_state"], output["changed"], output["warnings"]) == (0, output_state, True, []) and "next" not in output
    assert ready.started() == [] and ready.tmux == {NAME, earlier} and state(ready) == before
    ready.write_note(OLD_ID, "AN OLDER NOTE")
    before = state(ready)
    give_stdin(NOTE)
    code, output = park(*options, "--dry-run", "--note", "-")
    assert (code, output["output_state"], output["changed"], output["warnings"]) == (0, output_state, True, [])
    assert output["note_file"] == str(ready.note_file(OLD_ID)) and ready.started() == [] and state(ready) == before


@pytest.mark.parametrize(
    "arguments",
    [
        [], [NAME], [NAME, ACCOUNT, "extra"], [NAME, ACCOUNT, "--unknown"], ["_trial", ACCOUNT], ["tri.al", ACCOUNT], ["", ACCOUNT], [NAME, "../account"],
        ["trial-park", ACCOUNT], ["trial-PARK", ACCOUNT], ["trial-quiet-park", ACCOUNT], [NAME, ACCOUNT, "--note", "note.md"],
    ],
)  # fmt: skip
def test_a_bad_argument_exits_2_with_usage_on_stderr_only(ready, capsys, give_stdin, arguments):
    give_stdin(NOTE)
    before = ready.files_and_contents()
    with pytest.raises(SystemExit) as exit_info:
        main(arguments, paths=ready.park_paths, run=ready.run)
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out == "" and "usage" in printed.err
    assert ready.commands == [] and ready.files_and_contents() == before


def test_help_exits_0(ready):
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"], paths=ready.park_paths, run=ready.run)
    assert exit_info.value.code == 0


# --- ready to park


def push(box, *refs):
    box.git("push", "-q", "origin", *refs)


def merge_and_delete_a_pull_request(box):
    box.git("switch", "-q", "-c", "trial/task")
    box.commit("task")
    push(box, "trial/task", "trial/task:refs/pull/7/head")
    push(box, "--delete", "trial/task")
    box.git("fetch", "-q", "--prune", "origin")


def merge_a_pull_request_that_someone_else_added_to(box):
    merge_and_delete_a_pull_request(box)
    identity = ("-c", "user.name=o", "-c", "user.email=o@example.invalid")
    added = box.git(*identity, "commit-tree", "main^{tree}", "-p", "refs/pull/7/head", "-m", "more", folder=box.origin)
    box.git("update-ref", "refs/pull/7/head", added, folder=box.origin)


def commit_on_a_branch(box, branch, file="work"):
    box.git("switch", "-q", "-c", branch)
    box.commit(file)
    box.git("switch", "-q", "--detach", "origin/main")


NOT_READY = {
    "NAME isn't running": lambda box: box.end_session(),
    "a helper is closing NAME": lambda box: box.tmux.add(PARK),
    "no instructions": lambda box: box.instructions.unlink(),
    "blank instructions": lambda box: box.instructions.write_text("\n"),
    "no token": lambda box: box.token.unlink(),
    "blank token": lambda box: box.token.write_text(" "),
    "an edited file": lambda box: (box.worktree / "first").write_text("edited"),
    "an untracked file": lambda box: (box.worktree / "new").write_text("new"),
    "an unpushed commit at HEAD": lambda box: box.commit("work"),
    "an unpushed commit on NAME's branch": lambda box: commit_on_a_branch(box, "trial/task"),
    "a commit made after the pull request": lambda box: (merge_and_delete_a_pull_request(box), box.commit("later")),
}


@pytest.mark.parametrize("options", [[], ["--hand-off"]], ids=["park", "hand-off"])
@pytest.mark.parametrize("change", NOT_READY.values(), ids=NOT_READY)
def test_an_agent_that_is_not_ready_is_not_parked(ready, park, change, options):
    change(ready)
    before = state(ready)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"], output["warnings"]) == (1, "not_ready_to_park", False, [])
    assert len(output["reasons"]) == 1 and ready.started() == [] and state(ready) == before


def pushes(reason, branch):
    """Whether the reason gives the git push command for this branch."""
    return re.search(rf"\bgit\b[^\n]*\bpush\b[^\n]*\b{re.escape(branch)}(?![\w/-])", reason)


UNPUSHED = {
    "on a branch that isn't checked out": (lambda box: commit_on_a_branch(box, "trial/holds-it"), "trial/holds-it"),
    "on the branch that is checked out": (lambda box: (box.git("switch", "-q", "-c", "trial/holds-it"), box.commit("work")), "trial/holds-it"),
    "on a checked-out branch that isn't named for NAME": (lambda box: (box.git("switch", "-q", "-c", "fix-x"), box.commit("work")), "fix-x"),
    "on no branch": (lambda box: box.commit("work"), None),
}


@pytest.mark.parametrize(("change", "holder"), UNPUSHED.values(), ids=UNPUSHED)
def test_the_reason_names_only_the_branch_that_holds_the_commit_and_says_how_to_push_it(ready, park, change, holder):
    commit_on_a_branch(ready, "trial/pushed", file="pushed")
    push(ready, "trial/pushed")
    change(ready)
    [reason] = park()[1]["reasons"]
    assert "trial/pushed" not in reason and [name for name in ("trial/holds-it", "fix-x") if name in reason] == ([holder] if holder else [])
    if holder == "trial/holds-it":
        assert pushes(reason, holder)
    else:  # Git hooks refuse to push another branch than NAME's
        assert re.search(r"\b(make|create|switch -c)\b.*\bpush\b", reason, re.DOTALL) and not pushes(reason, "fix-x")
        assert holder or re.search(r"\b(no|any) branch\b", reason)


def test_each_branch_with_an_unpushed_commit_gets_a_reason_of_its_own(ready, park):
    branches = ["trial/one", "trial/two"]
    for branch in branches:
        commit_on_a_branch(ready, branch, file=branch.replace("/", "-"))
    reasons = park()[1]["reasons"]
    assert len(reasons) == 2
    for branch, other in (branches, branches[::-1]):
        [reason] = [reason for reason in reasons if branch in reason]
        assert pushes(reason, branch) and other not in reason


def test_every_failed_check_is_listed_together(ready, park):
    """All of them stand in one line on stderr too, which operations' daily search of the transcripts finds by this pattern."""
    commit_on_a_branch(ready, "trial/task")
    ready.token.unlink()
    ready.tmux.add(PARK)
    (ready.worktree / "new").write_text("new")
    code, output = park()
    assert code == 1 and len(output["reasons"]) == 4
    [line] = [line for line in ready.stderr.splitlines() if re.search(r"named_agent_park: not_ready_to_park: .*commits not on origin", line)]
    assert all(" ".join(reason.split()) in " ".join(line.split()) for reason in output["reasons"]), line


READY = {
    "a pushed branch": lambda box: (box.git("switch", "-q", "-c", "trial/task"), box.commit("work"), push(box, "trial/task")),
    "a merged pull request whose branch is gone": merge_and_delete_a_pull_request,
    "a merged pull request with someone else's last commit": merge_a_pull_request_that_someone_else_added_to,
    "another agent's unpushed branch": lambda box: commit_on_a_branch(box, "other/task"),
    "an unpushed branch of a longer name": lambda box: commit_on_a_branch(box, "trial2/task"),
    "no place in the config's agents": lambda box: box.write_config(agents={"other": {"github_account": ACCOUNT}}),
    "no folder_id in the config": lambda box: box.write_config(folder_id=None),
    "ignored keys in the config": lambda box: box.write_ignored_keys(session_note="x"),
}


@pytest.mark.parametrize("change", READY.values(), ids=READY)
def test_an_agent_is_ready_with(ready, park, change):
    change(ready)
    code, output = park()
    assert (code, output["output_state"]) == (0, "parking")


def test_nn_leader_can_hand_off_but_not_park(box, capsys):
    box.start_session("nn-leader")
    box.git("worktree", "add", "-q", "--detach", str(box.park_paths.worktrees_folder / "nn-leader"), folder=box.repository)
    (box.park_paths.instructions_folder / "nn-leader__instructions.md").write_text("Lead.")
    assert main(["nn-leader", ACCOUNT], paths=box.park_paths, run=box.run) == 1
    output = json.loads(capsys.readouterr().out)
    assert len(output["reasons"]) == 1
    assert_says_how_to_go_on(output, "nn-leader")
    assert main(["nn-leader", ACCOUNT, "--hand-off"], paths=box.park_paths, run=box.run) == 0
    capsys.readouterr()
    box.config.unlink()
    assert main(["nn-leader", ACCOUNT, "--hand-off"], paths=box.park_paths, run=box.run) == 2
    assert_says_how_to_go_on(json.loads(capsys.readouterr().out), "nn-leader")


# --- it can't check


def is_program(name):
    return lambda command: command[0].endswith(name)


CANNOT_CHECK = {
    "no config": lambda box: box.config.unlink(),
    "config not JSON": lambda box: box.config.write_text("{"),
    "config not an object": lambda box: box.config.write_text("[]"),
    "no worktree": lambda box: box.git("worktree", "remove", "--force", str(box.worktree), folder=box.repository),
    **{f"no {name}": lambda box, name=name: box.answers.append(fail(is_program(name), error=FileNotFoundError(name))) for name in ("git", "tmux")},
    **{
        f"{name} hangs": lambda box, name=name: box.answers.append(fail(is_program(name), error=subprocess.TimeoutExpired(name, 1))) for name in ("git", "tmux")
    },
}


@pytest.mark.parametrize(("case", "options"), [*((case, []) for case in CANNOT_CHECK), *((case, ["--hand-off"]) for case in CANNOT_CHECK if "config" in case)])
def test_a_park_or_a_hand_off_that_cannot_check_is_an_error(ready, park, case, options):
    CANNOT_CHECK[case](ready)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"], output["warnings"]) == (2, "error", False, []) and output["reasons"]
    assert ready.tmux == {NAME}


@pytest.mark.parametrize("another_check_fails", [False, True])
def test_a_git_fetch_that_a_check_needs_and_that_fails_is_an_error(ready, park, another_check_fails):
    merge_and_delete_a_pull_request(ready)
    if another_check_fails:
        ready.token.unlink()
    ready.answers.append(fail(lambda command: command[0] == "git" and "fetch" in command))
    code, output = park()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and ready.started() == []


# --- --note -: the session handoff note on standard input


@pytest.mark.parametrize(
    ("change", "options", "code"),
    [
        (lambda box: None, [], 0),
        (lambda box: None, ["--hand-off"], 0),
        (lambda box: shutil.rmtree(box.record.parent), ["--hand-off"], 0),
        (lambda box: (box.worktree / "new").write_text("new"), [], 1),
        (lambda box: box.tmux.add(PARK), [], 1),
        (CANNOT_CHECK["git hangs"], [], 2),
    ],
    ids=["park", "hand-off", "hand-off, no folder yet", "uncommitted change", "a helper is closing NAME", "git fails"],
)
def test_a_note_on_standard_input_is_never_lost(ready, park, give_stdin, helper, read_prompt, change, options, code):
    next_of_a_park = park()[1]["next"]  # without --note
    ready.tmux = {NAME}
    ready.commands.clear()
    ready.write_record("00000000-0000-4000-8000-000000000000")  # not the session that runs
    file = ready.write_note(OLD_ID, "AN OLDER NOTE, which is longer than the new one. " * 20)
    change(ready)
    give_stdin(NOTE)
    result, output = park(*options, "--note", "-")
    assert (result, output["note_file"], output["changed"], output["warnings"]) == (code, str(file), True, [])
    assert file.read_bytes() == NOTE.encode()
    said = output["next"]
    if code == 0:
        assert str(file) in said and any(re.search(r"\bcorrect\b", part) and re.search(r"\bchang", part) for part in sentences(said)), said
        assert not asks_for_a_note(said), said
        assert_says_how_to_end_the_turn(said, PARK if options else QUIET)
        assert_says_what_to_do_with_unfinished_work(said, "hand-off" if options else "park")
    elif PARK not in ready.tmux:  # the park fixture checks what next says while NAME-park runs
        again = [part for part in sentences(said) if re.search(r"\bagain\b", part) and "without --note" in part]
        assert any(re.search(r"\bunless\b[^.]*\bnote\b", part) for part in again), said
    if options:
        assert_only_a_hand_off_is_told_about_work_that_goes_on(next_of_a_park, said)
        assert any(re.search(r"\badd\b", part) and re.search(r"\b(lacks?|missing|isn't (there|in it))\b", part) for part in sentences(said)), said
        busy(ready, 0, 5)
        assert helper(hand_off=True)[0] == 0
        assert NOTE.strip() in read_prompt(ready.started()[-1])
    if (ready.worktree / "new").exists():  # the refused park runs again without --note, once the change is pushed
        ready.git("switch", "-q", "-c", "trial/task")
        ready.commit("new")
        push(ready, "trial/task")
        result, output = park()
        assert (result, helpers(ready)) == (0, [QUIET]) and "note_file" not in output and file.read_bytes() == NOTE.encode()


def lose_the_session(box):
    (box.sessions_folder / f"{NAME}.json").unlink()
    box.record.unlink()
    box.transcript.unlink()


@pytest.mark.parametrize(
    ("change", "text", "options"),
    [
        (lambda box: box.write_note(OLD_ID, "AN OLDER NOTE"), "", []),
        (lambda box: box.write_note(OLD_ID, "AN OLDER NOTE"), " \n\t\n", []),
        (lose_the_session, NOTE, []),
        (lambda box: box.note_file(OLD_ID).mkdir(parents=True), NOTE, []),
        (lambda box: box.note_file(OLD_ID).mkdir(parents=True), NOTE, ["--hand-off"]),
    ],
    ids=["empty", "white space", "no session", "a folder there, park", "a folder there, hand-off"],
)
def test_without_a_note_that_can_be_saved_the_park_goes_on_and_asks_for_one(ready, park, give_stdin, change, text, options):
    change(ready)
    before = state(ready)
    give_stdin(text)
    code, output = park(*options, "--note", "-")
    helper = PARK if options else QUIET
    assert (code, output["note_file"], helpers(ready)) == (0, None, [helper]) and output["warnings"] and state(ready) == before
    said = output["next"]
    if change is lose_the_session:
        assert "session_handoff_notes" not in said and re.search(r"\blast message\b", said), said
    else:
        assert str(ready.note_file(OLD_ID)) in said and asks_for_a_note(said), said
        assert_says_how_to_end_the_turn(said, helper)


# --- park_quiet_wait_s, and a helper that can't start


def write_quiet_wait(box, value):
    """value is JSON text, because null and 600.0 matter."""
    text = json.dumps({**json.loads(box.config.read_text()), "park_quiet_wait_s": "VALUE"})
    box.config.write_text(text.replace('"VALUE"', value))


@pytest.mark.parametrize(("value", "options"), [("-1", []), ("600.0", []), ("true", []), ("600.0", ["--dry-run"])])
def test_a_quiet_wait_that_is_not_a_json_integer_of_0_or_more_is_an_error(ready, park, value, options):
    write_quiet_wait(ready, value)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and output["reasons"]
    assert ready.started() == [] and ready.tmux == {NAME}


def test_a_bad_quiet_wait_is_an_error_even_if_a_check_would_also_have_failed(ready, park):
    write_quiet_wait(ready, "600.0")
    (ready.worktree / "new").write_text("new")
    code, output = park()
    assert (code, output["output_state"]) == (2, "error") and ready.started() == []


def test_a_park_with_a_bad_quiet_wait_still_ends_a_helper_that_waits(ready, park):
    write_quiet_wait(ready, "null")
    ready.tmux.add(QUIET)
    assert park()[0] == 2 and ready.tmux == {NAME}


def test_a_hand_off_does_not_check_the_quiet_wait(ready, park):
    write_quiet_wait(ready, "600.0")
    code, output = park("--hand-off")
    assert (code, output["output_state"]) == (0, "handing_off") and ready.tmux == {NAME, PARK}


@pytest.mark.parametrize(("value", "helper"), [("0", PARK), ("1", QUIET), ("600", QUIET), ("86400", QUIET)])
def test_a_good_quiet_wait_parks(ready, park, value, helper):
    write_quiet_wait(ready, value)
    assert park()[0] == 0 and ready.tmux == {NAME, helper}


@pytest.mark.parametrize("earlier_helper", [False, True])
@pytest.mark.parametrize(
    "failure",
    [subprocess.CompletedProcess([], 1, "", "duplicate session"), FileNotFoundError("tmux"), subprocess.TimeoutExpired("tmux", 1)],
    ids=["exits 1", "can't run", "hangs"],
)
def test_a_helper_that_cannot_start_is_an_error_that_changed_nothing_but_the_note(ready, park, give_stdin, failure, earlier_helper):
    if earlier_helper:
        ready.tmux.add(QUIET)

    def respond(command):
        if command[:2] == ["tmux", "new-session"]:
            if isinstance(failure, Exception):
                raise failure
            return failure

    ready.answers.append(respond)
    code, output = park()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and output["reasons"]
    assert ready.tmux == {NAME} and ready.record.exists()
    give_stdin(NOTE)
    code, output = park("--note", "-")
    assert (code, output["output_state"], output["changed"]) == (2, "error", True) and output["reasons"]
    assert output["note_file"] == str(ready.note_file(OLD_ID)) and ready.note_file(OLD_ID).read_bytes() == NOTE.encode()


@pytest.mark.parametrize(
    ("options", "configured", "quiet_wait_s"), [([], None, 600), ([], 0, 0), ([], 45, 45), (["--hand-off"], 45, 0)], ids=["default", "0", "45", "hand-off"]
)
def test_the_helper_gets_what_the_park_was_given(ready, park, monkeypatch, options, configured, quiet_wait_s):
    """Runs the command that park gives tmux, up to run_named_agent_park_helper, so that the two halves can't drift apart. What the helper logs is kept."""
    shutil.rmtree(ready.record.parent)
    ready.write_config(park_quiet_wait_s=configured)
    other = ready.folder / "other.json"
    ready.config.rename(other)
    assert park(*options, "--config", str(other))[0] == 0
    [command] = ready.started()
    calls = []

    def log_one_step(*arguments, **given):
        calls.append((arguments, given))
        given["log"]("A STEP")
        return 0

    monkeypatch.setattr(named_agent_park, "run_named_agent_park_helper", log_one_step)
    assert main(command[command.index("-m") + 2 :], paths=ready.park_paths, run=ready.run) == 0
    [(arguments, given)] = calls
    assert arguments == (NAME, ACCOUNT) and given["paths"].config == other
    assert (given["hand_off"], given["quiet_wait_s"]) == (bool(options), quiet_wait_s) and not {"cursor", "docs_account"} & given.keys()
    assert not given.get("automatic")
    [line] = ready.park_log.read_text().splitlines()
    assert line.endswith("A STEP")


# --- parking again


@pytest.mark.parametrize(("options", "helper", "earlier"), [([], QUIET, QUIET), ([], QUIET, AUTOMATIC), (["--hand-off"], PARK, QUIET)])
def test_parking_again_replaces_a_helper_that_still_waits(ready, park, options, helper, earlier):
    ready.tmux.add(earlier)
    assert park(*options)[0] == 0
    assert ready.tmux == {NAME, helper} and helpers(ready) == [helper]


@pytest.mark.parametrize(
    ("change", "code", "earlier"),
    [(lambda box: box.token.unlink(), 1, QUIET), (lambda box: box.config.unlink(), 2, QUIET), (lambda box: box.token.unlink(), 1, AUTOMATIC)],
)
def test_a_refused_second_park_ends_the_first_one_too(ready, park, change, code, earlier):
    ready.tmux.add(earlier)
    change(ready)
    result, output = park()
    assert (result, output["changed"]) == (code, False) and ready.tmux == {NAME}


# --- the helper


def run_to_its_end(box, hand_off, quiet_wait_s, log, **options):
    code = run_named_agent_park_helper(
        box.name, ACCOUNT, hand_off=hand_off, paths=box.park_paths, quiet_wait_s=quiet_wait_s, run=box.run, sleep=box.sleep,
        wall_time=lambda: EPOCH + box.now, log=log, **options,
    )  # fmt: skip
    assert hand_off or box.gdocs_commands() == []  # the start after a hand-off exports the instructions
    return code


@pytest.fixture
def helper(ready):
    """Runs the helper to its end. Returns its exit code and its log lines."""

    def run_helper(*, hand_off=False, quiet_wait_s=0):
        ready.tmux.add(QUIET if quiet_wait_s else PARK)
        ready.killed_at = None
        ready.renames = []  # (when, the helper's new name)

        def watch(command):
            if command[:2] == ["tmux", "rename-session"]:
                assert command[2:] in (["-t", f"={QUIET}", PARK], ["-t", f"={PARK}", QUIET], ["-t", f"={QUIET}", CANCELLED]) and ready.record.exists()
                ready.renames.append((ready.now, command[-1]))
            if command[:2] == ["tmux", "kill-session"] and command[-1] == f"={NAME}" and ready.killed_at is None:
                ready.killed_at = ready.now
                assert not ready.record.exists()  # deleted before the session ends

        ready.answers.append(watch)
        lines = []
        return run_to_its_end(ready, hand_off, quiet_wait_s, lines.append), lines

    return run_helper


def busy(box, start, end, status="busy", then="idle"):
    box.at(start, lambda: box.change_session(status=status))
    box.at(end, lambda: box.change_session(status=then))


def assert_parked(box, result):
    assert result[0] == 0 and NAME not in box.tmux and not box.record.exists() and box.alerts == [] and box.started() == []


def assert_closed_after_a_whole_quiet_wait(box, result, quiet_since, quiet_wait_s):
    """The last rename is the one to NAME-park. 20 seconds later the session ends."""
    assert_parked(box, result)
    renamed_at, name = box.renames[-1]
    assert name == PARK and quiet_since + quiet_wait_s <= renamed_at <= quiet_since + quiet_wait_s + 5
    assert 20 <= box.killed_at - renamed_at <= 25


@pytest.mark.parametrize("status", ["busy", "waiting"])
@pytest.mark.parametrize(("ends", "earliest"), [(3, 20), (100, 100), (1_700, 1_700)])
def test_without_a_quiet_wait_the_session_ends_when_its_turn_is_over_but_not_within_20_seconds(ready, helper, status, ends, earliest):
    busy(ready, 0, ends, status)
    ready.change_session(status=status)
    assert_parked(ready, helper())
    assert earliest <= ready.killed_at <= earliest + 25


@pytest.mark.parametrize("quiet_wait_s", [0, 600])
def test_a_turn_that_lasts_over_1800_seconds_leaves_the_agent_running_and_alerts(ready, helper, quiet_wait_s):
    code, _ = helper(quiet_wait_s=quiet_wait_s)
    assert code == 2 and 1_800 <= ready.now < 1_900
    assert NAME in ready.tmux and ready.record.exists()
    assert [sender for sender, _ in ready.alerts] == [PARK]


@pytest.mark.parametrize("quiet_wait_s", [30, 600])
def test_a_park_waits_for_quiet_then_20_seconds_more(ready, helper, quiet_wait_s):
    busy(ready, 0, 50)
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=quiet_wait_s), 50, quiet_wait_s)
    assert len(ready.renames) == 1


NEW_TURNS = {
    "short, in the middle": [(30, 33)],
    "short, in the last quiet second": [(64, 67)],
    "long, in the middle": [(30, 10_030)],
    "long, in the last quiet second": [(64, 10_064)],
    "three": [(20, 23), (50, 53), (100, 103)],
}


@pytest.mark.parametrize(("turns", "status"), [*((turns, "busy") for turns in NEW_TURNS.values()), ([(30, 33)], "waiting")], ids=[*NEW_TURNS, "waiting"])
def test_a_new_turn_during_the_quiet_wait_only_starts_the_wait_again(ready, helper, turns, status):
    busy(ready, 0, 5)
    for start, end in turns:
        busy(ready, start, end, status)
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=60), turns[-1][1], 60)
    assert len(ready.renames) == 1


def new_turn_after_the_first_rename(box, after):
    """Returns a list that then holds the end of that turn."""
    ends = []

    def on_rename(command):
        if command[:2] == ["tmux", "rename-session"] and not ends:
            ends.append(box.now + after + 3)
            busy(box, box.now + after, ends[0])

    box.answers.append(on_rename)
    return ends


@pytest.mark.parametrize("after", [0.5, 18.5], ids=["just after the rename", "in the last second"])
def test_a_new_turn_after_the_rename_starts_the_wait_again_too(ready, helper, after):
    busy(ready, 0, 5)
    ends = new_turn_after_the_first_rename(ready, after)
    result = helper(quiet_wait_s=60)
    assert_closed_after_a_whole_quiet_wait(ready, result, ends[0], 60)
    assert [name for _, name in ready.renames] == [PARK, QUIET, PARK]
    assert [line["event"] for line in ready.session_list()] == ["end"]


@pytest.mark.parametrize("new_name", [PARK, QUIET], ids=["the first rename", "the one back"])
def test_a_helper_that_cannot_be_renamed_leaves_the_agent_running_and_alerts(ready, helper, new_name):
    busy(ready, 0, 5)
    new_turn_after_the_first_rename(ready, 5)
    ready.answers.append(fail(lambda command: command[:2] == ["tmux", "rename-session"] and command[-1] == new_name))
    assert helper(quiet_wait_s=60)[0] == 2
    assert NAME in ready.tmux and ready.record.exists() and len(ready.alerts) == 1 and ready.session_list() == []


def test_a_background_command_after_a_new_turn_is_not_quiet(ready, helper):
    busy(ready, 0, 5)
    busy(ready, 30, 33, then="shell")
    ready.at(300, lambda: ready.change_session(status="idle"))
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=60), 300, 60)


@pytest.mark.parametrize("new_turn", [False, True])
def test_a_background_command_that_ran_when_the_parking_turn_ended_counts_as_quiet(ready, helper, new_turn):
    busy(ready, 0, 5, then="shell")
    if new_turn:
        busy(ready, 30, 33, then="shell")
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=60), 33 if new_turn else 5, 60)


# --- a session that the usage limit stopped


def stop_at_the_limit_until_210(box, *before):
    """The parking turn ends at the limit. Three quiet waits of 60 seconds later, the agent goes on, in a turn that ends in the ordinary way."""
    stopped = [*before, api_error(), subagent_reported(0)]
    write_entries(box, *stopped)
    busy(box, 0, 5)
    busy(box, 200, 210)
    box.at(205, lambda: write_entries(box, *stopped, program_wrote(-195 / 60), WITH_ROOM))


def test_a_session_that_the_usage_limit_stopped_stays_open_until_it_has_gone_on(ready, helper):
    stop_at_the_limit_until_210(ready)
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=60), 210, 60)
    assert len(ready.renames) == 1


# --- how long the quiet wait is


def entry(minutes_ago, content, origin, **fields):
    """minutes_ago counts back from second 5, when the parking turn of these tests ends."""
    timestamp = datetime.fromtimestamp(EPOCH + 5 - 60 * minutes_ago, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"type": "user", "timestamp": timestamp, "message": {"role": "user", "content": content}, "origin": origin, **fields}


def user_wrote(minutes_ago):
    return entry(minutes_ago, "Please go on.", {"kind": "human"})


def user_wrote_unread(minutes_ago):
    """A message that Claude Code queued and never passed on to the session."""
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": user_wrote(minutes_ago)["timestamp"], "content": "Please go on."}


def agent_wrote(minutes_ago):
    message = '<cross-session-message from="uds:/tmp/1.sock" from-name="agy_manager" from-mode="bypass">\nPlease review.\n</cross-session-message>'
    origin = {"kind": "peer", "from": "uds:/tmp/1.sock", "name": "agy_manager"}
    return entry(minutes_ago, f"Another Claude session sent a message:\n{message}", origin, isMeta=True)


def program_wrote(minutes_ago):
    """named_agent_start's prompt, which Claude Code records like a message from the user."""
    return entry(minutes_ago, f"You had parked.\n\n{NAMED_AGENT_FIRST_PROMPT_PROVENANCE_FILE.read_text()}", {"kind": "human"})


def subagent_reported(minutes_ago):
    return entry(minutes_ago, "<task-notification>\ndone</task-notification>", {"kind": "task-notification"})


LENGTHS = {
    "the user wrote last, long ago": ([agent_wrote(130), user_wrote(120)], 600, 3_600),
    "the user wrote 55 minutes ago, and then an agent": ([user_wrote(55), agent_wrote(1)], 600, 3_600),
    "the user wrote 55 minutes ago what the session never read, and then an agent": ([user_wrote_unread(55), agent_wrote(1)], 600, 3_600),
    "the user wrote 65 minutes ago, and then an agent": ([user_wrote(65), agent_wrote(1)], 600, 600),
    "only agents wrote": ([agent_wrote(30), agent_wrote(1)], 600, 600),
    "a program wrote last": ([agent_wrote(30), program_wrote(1)], 600, 600),
    "a subagent reported last": ([agent_wrote(30), subagent_reported(1)], 600, 600),
    "no transcript": (None, 600, 600),
    "the configured wait is longer": ([user_wrote(1)], 7_200, 7_200),
}


@pytest.mark.parametrize(("entries", "configured", "length"), LENGTHS.values(), ids=LENGTHS)
def test_the_quiet_wait_is_at_least_an_hour_after_a_message_from_the_user(ready, helper, entries, configured, length):
    if entries is None:
        ready.transcript.unlink()
    else:
        write_entries(ready, *entries)
    busy(ready, 0, 5)
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=configured), 5, length)


def test_a_new_turn_that_the_user_starts_makes_the_quiet_wait_longer(ready, helper):
    write_entries(ready, agent_wrote(1))
    busy(ready, 0, 5)
    busy(ready, 100, 110)
    ready.at(101, lambda: write_entries(ready, agent_wrote(1), user_wrote(-95 / 60)))
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=600), 110, 3_600)


def test_a_new_turn_that_ends_over_an_hour_after_the_users_message_makes_the_quiet_wait_shorter(ready, helper):
    write_entries(ready, user_wrote(50))
    busy(ready, 0, 5)
    busy(ready, 100, 905)
    ready.at(101, lambda: write_entries(ready, user_wrote(50), agent_wrote(-95 / 60)))
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=600), 905, 600)


# --- the second check, after a new turn


LEFT_BEHIND = {  # what the turn leaves, and the branch that the message must name
    "an uncommitted change": (lambda box: (box.worktree / "new").write_text("new"), ""),
    "a commit that isn't on origin": (lambda box: box.commit("work"), ""),
    "such a commit on another branch of NAME's": (lambda box: commit_on_a_branch(box, "trial/other"), "trial/other"),
}


def assert_cancelled_with_a_message(box, code, park):
    """The message holds the reasons that the command itself now gives."""
    assert (code, box.killed_at, box.alerts, box.session_list()) == (0, None, [], [])
    assert json.loads(box.record.read_text()) == {"session_id": OLD_ID, "resumed_at": None}
    [(message, sessions)] = box.messages
    assert CANCELLED in sessions and not {QUIET, PARK} & sessions
    box.tmux.add(NAME)  # it may have ended by itself
    output = park()[1]
    assert output["reasons"] and all(reason in message for reason in output["reasons"]) and re.search(r"park again\b", message)


@pytest.mark.parametrize(("change", "branch"), LEFT_BEHIND.values(), ids=LEFT_BEHIND)
def test_a_new_turn_that_leaves_work_behind_cancels_the_park_and_tells_the_agent(ready, helper, park, change, branch):
    busy(ready, 0, 5)
    busy(ready, 30, 33)
    ready.at(31, lambda: change(ready))
    code, _ = helper(quiet_wait_s=60)
    assert NAME in ready.tmux and branch in ready.messages[0][0]
    assert_cancelled_with_a_message(ready, code, park)


def test_work_left_behind_in_a_turn_after_the_rename_cancels_the_park_too(ready, helper, park):
    busy(ready, 0, 5)
    new_turn_after_the_first_rename(ready, 5)
    ready.at(75, lambda: (ready.worktree / "new").write_text("new"))
    code, _ = helper(quiet_wait_s=60)
    assert NAME in ready.tmux and [name for _, name in ready.renames] == [PARK, QUIET, CANCELLED]
    assert_cancelled_with_a_message(ready, code, park)


@pytest.mark.parametrize("left_behind", [True, False])
def test_the_second_check_also_counts_for_a_session_that_ended_by_itself_after_a_new_turn(ready, helper, park, left_behind):
    busy(ready, 0, 5)
    busy(ready, 30, 33)
    if left_behind:
        ready.at(31, lambda: (ready.worktree / "new").write_text("new"))
    ready.at(40, ready.end_session)
    code, lines = helper(quiet_wait_s=60)
    if left_behind:
        assert_cancelled_with_a_message(ready, code, park)
    else:
        assert_parked(ready, (code, lines))
        assert ready.messages == []


def test_a_new_turn_whose_commit_is_on_origin_does_not_stop_the_park(ready, helper):
    busy(ready, 0, 5)
    busy(ready, 30, 33)
    ready.at(31, lambda: READY["a pushed branch"](ready))
    assert_closed_after_a_whole_quiet_wait(ready, helper(quiet_wait_s=60), 33, 60)
    assert ready.messages == []


@pytest.mark.parametrize("failing", ["git", "the message"])
def test_a_second_check_that_fails_leaves_the_agent_running_and_alerts(ready, helper, failing):
    busy(ready, 0, 5)
    busy(ready, 30, 33)
    if failing == "git":
        ready.at(40, lambda: ready.answers.append(fail(is_program("git"))))
    else:
        ready.at(31, lambda: (ready.worktree / "new").write_text("new"))
        ready.answers.append(fail(lambda command: "nn.agent_systems.named_agents.send_named_agent_message" in command))
    assert helper(quiet_wait_s=60)[0] == 2
    assert NAME in ready.tmux and ready.killed_at is None and ready.record.exists() and len(ready.alerts) == 1 and ready.messages == []


def test_an_agent_can_park_again_beside_the_helper_that_cancelled_its_park(ready, park):
    ready.tmux.add(CANCELLED)
    code, output = park()
    assert (code, output["output_state"]) == (0, "parking") and QUIET in ready.tmux


def test_without_a_quiet_wait_a_message_from_the_user_changes_nothing(ready, helper):
    write_entries(ready, user_wrote(1))
    busy(ready, 0, 5)
    assert_parked(ready, helper())
    assert 20 <= ready.killed_at <= 45


@pytest.mark.parametrize("hand_off", [False, True], ids=["a park without a quiet wait", "a hand-off"])
def test_without_a_quiet_wait_the_worktree_is_not_checked_again(ready, helper, hand_off):
    busy(ready, 0, 5)
    ready.at(3, lambda: (ready.worktree / "new").write_text("new"))
    assert helper(hand_off=hand_off)[0] == 0 and ready.killed_at is not None and ready.alerts == []


def end_after_the_limit(box, *before):
    """The usage limit ended the session's last turn, and the session ends by itself 195 seconds later. A helper that never stops waiting fails the test."""
    write_entries(box, *before, api_error())
    busy(box, 0, 5)
    box.at(200, box.end_session)
    box.at(20_000, lambda: pytest.fail("the helper waits for a session that has ended"))


@pytest.mark.parametrize(("quiet_wait_s", "is_stopped"), [(0, False), (60, False), (60, True)], ids=["no wait", "a wait", "stopped by the limit"])
def test_a_session_that_ended_by_itself_is_no_failure(ready, helper, quiet_wait_s, is_stopped):
    if is_stopped:
        end_after_the_limit(ready)
    else:
        ready.at(5, ready.end_session)
    assert_parked(ready, helper(quiet_wait_s=quiet_wait_s))


@pytest.mark.parametrize("hand_off", [False, True])
def test_a_session_that_will_not_end_is_alerted_after_60_seconds_and_nothing_more_is_done(ready, helper, hand_off):
    busy(ready, 0, 5)
    ready.answers.insert(0, lambda command: subprocess.CompletedProcess(command, 0, "", "") if command == ["tmux", "kill-session", "-t", f"={NAME}"] else None)
    started = ready.now
    code, _ = helper(hand_off=hand_off)
    assert code == 2 and NAME in ready.tmux and ready.started() == [] and len(ready.alerts) == 1
    assert ready.now - started >= 20 + 60


# --- after the session has ended


def test_a_hand_off_starts_a_new_session_that_gets_the_old_transcript(ready, helper):
    busy(ready, 0, 5)
    code, lines = helper(hand_off=True)
    assert code == 0 and lines[-1].endswith("launcher exit 0") and ready.alerts == []
    [command] = ready.started()
    assert command[command.index("-s") + 1] == NAME and str(ready.transcript) in " ".join(command)
    record = json.loads(ready.record.read_text())
    assert record["session_id"] != OLD_ID and record["resumed_at"] is None


def test_a_hand_off_passes_on_the_transcript_of_the_session_that_ran_last(ready, helper):
    """A session's ID can change while it runs, and the session record then names an older one."""
    ready.write_record("00000000-0000-4000-8000-000000000000")
    busy(ready, 0, 5)
    assert helper(hand_off=True)[0] == 0
    [command] = ready.started()
    assert str(ready.transcript) in " ".join(command)


def test_a_restart_that_finds_the_agent_running_again_is_no_failure(ready, helper):
    """The wake daemon, for example, started it between the end of its session and the helper's restart."""
    busy(ready, 0, 5)
    checks = []

    def start_it_first(command):
        if command == ["tmux", "has-session", "-t", f"={NAME}"] and NAME not in ready.tmux:
            checks.append(command)
            if len(checks) == 2:
                ready.tmux.add(NAME)

    ready.answers.append(start_it_first)
    assert helper(hand_off=True)[0] == 0 and ready.alerts == [] and ready.started() == [] and len(checks) >= 2


def test_a_restart_that_fails_leaves_the_agent_ended_and_alerts(ready, helper):
    busy(ready, 0, 5)
    ready.answers.append(fail(lambda command: command[:2] == ["tmux", "new-session"]))
    assert helper(hand_off=True)[0] == 2
    assert NAME not in ready.tmux and [sender for sender, _ in ready.alerts] == [PARK]


@pytest.mark.parametrize("failing", ["new-session", "kill-session"], ids=["the restart fails", "the session won't end"])
@pytest.mark.parametrize("project", ["-worktrees-trial", "it's a project; $HOME", None], ids=["plain path", "path to quote", "no transcript"])
def test_after_a_failed_hand_off_the_alert_gives_a_command_that_starts_the_agent(ready, helper, capsys, failing, project):
    if project:
        ready.transcript = ready.transcript.parent.rename(ready.transcript.parent.with_name(project)) / ready.transcript.name
    else:
        ready.transcript.unlink()
    busy(ready, 0, 5)
    ready.answers.insert(0, fail(lambda command: command[:2] == ["tmux", failing] and command[-1] != f"={PARK}"))
    assert helper(hand_off=True)[0] == 2
    [(_, alert)] = ready.alerts
    options = ["--previous_transcript", str(ready.transcript)] if project else []
    command = f"named_agent_start {shlex.join([NAME, ACCOUNT, *options])}"
    assert re.search(re.escape(command) + r"(?![\w./-])", alert), alert  # nothing is stuck to its end
    assert project or "--previous_transcript" not in alert

    ready.answers.clear()
    ready.tmux.clear()
    assert start_main(shlex.split(command)[1:], ready.start_paths, run=ready.run) == 0
    [started] = [command for command in ready.started() if command[command.index("-s") + 1] == NAME][-1:]
    assert json.loads(capsys.readouterr().out)["resumed"] is False and (str(ready.transcript) in started) is bool(project)


# --- when the alert itself fails


def is_alert(command):
    return ALERT_MODULE in command


@pytest.mark.parametrize(
    "failure", [{}, {"error": FileNotFoundError("PY")}, {"error": subprocess.TimeoutExpired("PY", 1)}], ids=["exits 1", "can't run", "hangs"]
)
def test_an_alert_that_fails_is_only_logged(ready, helper, failure):
    ready.answers.append(fail(is_alert, **failure))
    code, lines = helper()  # the turn never ends
    assert code == 2 and lines and NAME in ready.tmux


# --- on a Mac


@pytest.mark.parametrize(("platform", "notified"), [("linux", False), ("darwin", True)])
def test_a_failed_park_shows_a_notification_only_on_a_mac(ready, platform, notified):
    lines = []
    assert report_named_agent_park_helper_failure(NAME, 'it "broke"', ready.park_paths, ready.run, lines.append, platform=platform) == 2
    assert [command[0] for command in ready.commands].count("osascript") == notified and len(ready.alerts) == 1


def test_a_notification_that_cannot_be_shown_does_not_stop_the_alert(ready):
    ready.answers.append(fail(is_program("osascript"), error=FileNotFoundError("osascript")))
    assert report_named_agent_park_helper_failure(NAME, "x", ready.park_paths, ready.run, lambda line: None, platform="darwin") == 2
    assert len(ready.alerts) == 1


# --- the chime at nn-leader's hand-off


CHIME = [  # on a Mac whose built-in speakers have a volume of 6
    ["osascript", "-e", "get volume settings"],
    ["system_profiler", "SPAudioDataType", "-json"],
    ["osascript", "-e", "set volume output volume 30"],
    ["afplay", "/System/Library/Sounds/Glass.aiff"],
    ["osascript", "-e", "set volume output volume 6"],
]
CHIME_PROGRAMS = {command[0] for command in CHIME}
AUDIO_DEVICES = [
    {"_name": "LG Monitor", "coreaudio_device_transport": "coreaudio_device_type_displayport"},
    {"_name": "MacBook Air Speakers", "coreaudio_default_audio_output_device": "spaudio_yes", "coreaudio_device_transport": "coreaudio_device_type_builtin"},
]
NN_LEADER = pytest.mark.parametrize("agent_name", ["nn-leader"])


class HandOffOnMac:
    """The helper of a hand-off that a turn of 30 seconds asked for, on a Mac whose built-in speakers have a volume of 6."""

    def __init__(self, box):
        self.box, self.volume, self.is_muted = box, 6, False
        self.chime = []  # (when, command)
        self.failures = {}  # how a program fails, as arguments of fail
        self.while_it_plays = lambda: None
        self.ended_at = None
        box.answers.append(self.answer)

    def answer(self, command):
        if command == ["tmux", "kill-session", "-t", f"={self.box.name}"] and self.ended_at is None:
            self.ended_at = self.box.now
        if command[0] not in CHIME_PROGRAMS or (command[0] == "osascript" and "volume" not in command[-1]):
            return None  # a notification of a failed park isn't part of the chime
        self.chime.append((self.box.now, command))
        printed = ""
        if command[0] == "afplay":
            self.while_it_plays()
        if command[0] in self.failures:
            return fail(lambda _: True, **self.failures[command[0]])(command)
        if command[-1] == "get volume settings":
            printed = f"output volume:{self.volume}, input volume:50, alert volume:100, output muted:{str(self.is_muted).lower()}\n"
        elif command[0] == "osascript":
            self.volume = int(command[-1].split()[-1])
        elif command[0] == "system_profiler":
            printed = json.dumps({"SPAudioDataType": [{"_items": AUDIO_DEVICES, "_name": "coreaudio_device"}]})
        return subprocess.CompletedProcess(command, 0, printed, "")

    def run(self, platform="darwin"):
        self.box.tmux.add(f"{self.box.name}-park")
        busy(self.box, 0, 30)
        return run_to_its_end(self.box, True, 0, lambda line: None, platform=platform)

    def ends_the_session_20_seconds_after_the_chime(self):
        return 20 <= self.ended_at - self.chime[-1][0] <= 25

    def assert_handed_off(self, code):
        assert code == 0 and self.box.alerts == []
        assert len(self.box.started()) == 1 and self.box.name in self.box.tmux


@pytest.fixture
def mac(ready):
    return HandOffOnMac(ready)


@pytest.mark.parametrize(("agent_name", "platform", "has_chime"), [("nn-leader", "darwin", True), ("nn-leader", "linux", False), (NAME, "darwin", False)])
def test_only_nn_leaders_hand_off_on_a_mac_plays_a_chime_before_it_ends_the_session(ready, mac, platform, has_chime):
    mac.assert_handed_off(mac.run(platform))
    if has_chime:
        assert [command for _, command in mac.chime] == CHIME
        assert mac.chime[0][0] >= 30 and mac.ends_the_session_20_seconds_after_the_chime()
    else:
        assert not [command for command in ready.commands if command[0] in CHIME_PROGRAMS]


HOW_A_PROGRAM_FAILS = {
    "exits 1": {},
    "is missing": {"error": FileNotFoundError("missing")},
    "hangs": {"error": subprocess.TimeoutExpired("program", 20)},
}
NO_CHIME = {
    "a muted Mac": {},
    **{f"every program {how}": {program: failure for program in CHIME_PROGRAMS} for how, failure in HOW_A_PROGRAM_FAILS.items()},
    **{f"only afplay {how}": {"afplay": failure} for how, failure in HOW_A_PROGRAM_FAILS.items()},
}


@NN_LEADER
@pytest.mark.parametrize("case", NO_CHIME)
def test_a_hand_off_without_a_working_chime_goes_on_after_the_same_20_seconds(mac, case):
    mac.failures, mac.is_muted = NO_CHIME[case], case == "a muted Mac"
    mac.assert_handed_off(mac.run())
    assert mac.ends_the_session_20_seconds_after_the_chime() and mac.volume == 6
    if mac.is_muted:
        assert [command for _, command in mac.chime] == CHIME[:1]
    elif "afplay" in case:
        assert [command for _, command in mac.chime] == CHIME


@NN_LEADER
@pytest.mark.parametrize(
    ("begins_after", "lasts"), [(0, 100), (19.5, 1_790), (10, None)], ids=["while it plays", "in the last of the 20 seconds", "a turn that never ends"]
)
def test_a_message_at_the_chime_is_answered_before_the_session_ends(ready, mac, begins_after, lasts):
    turn = []

    def send_a_message():
        turn.append(ready.now + begins_after)
        if begins_after:
            ready.at(turn[0], lambda: ready.change_session(status="busy"))
        else:
            ready.change_session(status="busy")
        if lasts:
            ready.at(turn[0] + lasts, lambda: ready.change_session(status="idle"))

    mac.while_it_plays = send_a_message
    code = mac.run()
    assert len(turn) == 1  # it isn't played again
    if lasts:
        mac.assert_handed_off(code)
        assert turn[0] + lasts <= mac.ended_at <= turn[0] + lasts + 25
    else:
        assert code == 2 and mac.ended_at is None and ready.name in ready.tmux and ready.record.exists()
        assert [sender for sender, _ in ready.alerts] == [f"{ready.name}-park"]


# --- the session list


def assert_end_line(line, reason, session_id=OLD_ID):
    assert datetime.fromisoformat(line["at"]).tzinfo is not None
    assert {**line, "at": None} == {"event": "end", "at": None, "session_id": session_id, "reason": reason}


@pytest.mark.parametrize(("hand_off", "reason"), [(False, "parked"), (True, "handed off")])
def test_the_end_of_a_session_is_listed_just_before_it_ends(ready, helper, hand_off, reason):
    """The session record names an older session, and the line must name the one that runs."""
    ready.write_record("00000000-0000-4000-8000-000000000000")
    busy(ready, 0, 5)
    seen = []
    ready.answers.append(lambda command: seen.append(ready.session_list()) if command == ["tmux", "kill-session", "-t", f"={NAME}"] else None)
    assert helper(hand_off=hand_off)[0] == 0
    [line] = seen[0]
    assert_end_line(line, reason)
    after = ready.session_list()
    assert [entry["event"] for entry in after] == ["end", "start"][: 1 + hand_off]
    if hand_off:
        assert after[1]["previous_session_id"] == OLD_ID


def test_a_session_that_ended_by_itself_is_listed_too(ready, helper):
    ready.at(5, ready.end_session)
    assert helper()[0] == 0
    [line] = ready.session_list()
    assert_end_line(line, "parked")


def test_without_a_transcript_the_end_line_names_no_session(ready, helper):
    ready.transcript.unlink()
    busy(ready, 0, 5)
    assert helper()[0] == 0
    [line] = ready.session_list()
    assert_end_line(line, "parked", session_id=None)


@pytest.mark.parametrize("case", ["the turn never ends", "the rename fails"])
def test_a_session_that_goes_on_gets_no_end_line(ready, helper, case):
    if case != "the turn never ends":
        busy(ready, 0, 5)
    if case == "the rename fails":
        ready.answers.append(fail(lambda command: command[:2] == ["tmux", "rename-session"]))
    helper(quiet_wait_s=60)
    assert NAME in ready.tmux and ready.session_list() == []


# --- a coder, whose session record stays when its context has room or it is in the middle of a job

CODER = "trial_coder"
CODERS = pytest.mark.parametrize("agent_name", [CODER, "trial_test_coder", "trial_coder_2"])
A_CODER = pytest.mark.parametrize("agent_name", [CODER])
PARKED_RECORD = {"session_id": OLD_ID, "resumed_at": None, "parked": True}


def said(tokens, **fields):
    """An assistant entry with this many tokens of context in use. Each of the three parts counts, and output_tokens doesn't."""
    usage = {"input_tokens": 2, "cache_read_input_tokens": tokens - 2 - 1_000, "cache_creation_input_tokens": 1_000, "output_tokens": 90_000}
    return {
        "type": "assistant",
        "isSidechain": False,
        "message": {"role": "assistant", "content": [{"type": "text", "text": "A note."}], "usage": usage},
        **fields,
    }


def said_after_advice(first, last):
    """An entry that covers two requests, with a question to the advisor between them. Its usage holds the sum of the two."""
    one, two = said(first)["message"]["usage"], said(last)["message"]["usage"]
    advisor = {"input_tokens": first + 5_000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 7_000}
    requests = [{"type": "message", **one}, {"type": "advisor_message", **advisor}, {"type": "message", **two}]
    entry = said(last)
    entry["message"]["usage"] = {key: one[key] + two[key] for key in one} | {"iterations": requests}
    return entry


USER = {"type": "user", "message": {"role": "user", "content": "Go on."}}
WITH_ROOM, FULL = said(449_999), said(450_000)
API_ERROR = {  # Claude Code writes this entry itself when a request fails
    "type": "assistant",
    "message": {
        "model": "<synthetic>",
        "role": "assistant",
        "content": [{"type": "text", "text": "API Error"}],
        "usage": {"input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 0},
    },
}
COPIED_BEFORE_COMPACTION = {  # its own numbers are 0, but iterations still holds the old ones
    "type": "assistant",
    "message": {"usage": API_ERROR["message"]["usage"] | {"iterations": [{"type": "message", **said(498_084)["message"]["usage"]}]}},
}


def write_entries(box, *entries, session_id=OLD_ID):
    return box.write_transcript(session_id, text="".join(json.dumps(entry) + "\n" for entry in entries))


@pytest.fixture
def close_session(ready):
    """Runs the helper of a coder, whose session record may stay, to its end. Returns the exit code."""

    def run_helper(*, hand_off=False, quiet_wait_s=0, log=lambda line: None, **options):
        ready.tmux.add(QUIET.replace("trial", ready.name) if quiet_wait_s else f"{ready.name}-park")
        return run_to_its_end(ready, hand_off, quiet_wait_s, log, **options)

    return run_helper


def record_after(box):
    return json.loads(box.record.read_text()) if box.record.exists() else None


@CODERS
@pytest.mark.parametrize("quiet_wait_s", [0, 60])
@pytest.mark.parametrize(("entries", "stays"), [([FULL, WITH_ROOM], True), ([WITH_ROOM, FULL], False)], ids=["449,999 tokens", "450,000 tokens"])
def test_a_coders_record_stays_only_if_its_context_has_room(ready, close_session, quiet_wait_s, entries, stays):
    write_entries(ready, *entries)
    busy(ready, 0, 5)
    assert (close_session(quiet_wait_s=quiet_wait_s), ready.alerts) == (0, []) and ready.name not in ready.tmux
    assert record_after(ready) == (PARKED_RECORD if stays else None)


@A_CODER
@pytest.mark.parametrize(
    ("entries", "stays"),
    [
        ([WITH_ROOM, said(900_000, isSidechain=True), USER], True),
        ([FULL, said(20_000, isSidechain=True), USER], False),
        ([WITH_ROOM, API_ERROR], True),
        ([FULL, API_ERROR], False),
        ([API_ERROR], False),
        ([FULL, said_after_advice(283_355, 284_175)], True),
        ([WITH_ROOM, said_after_advice(449_999, 450_000)], False),
        ([said(54_808), COPIED_BEFORE_COMPACTION], True),
        ([said(20_000, isSidechain=True)], False),
        ([USER], False),
        ([], False),
        (None, False),
    ],
    ids=[
        "a full subagent",
        "a subagent with room",
        "room, then an API error",
        "full, then an API error",
        "only an API error",
        "two requests in one entry, the last with room",
        "two requests in one entry, the last full",
        "an entry copied from before a compaction",
        "only a subagent",
        "no assistant entry",
        "an empty transcript",
        "no transcript",
    ],
)
def test_only_the_coders_own_last_entry_says_how_full_its_context_is(ready, close_session, entries, stays):
    if entries is None:
        ready.transcript.unlink()
    else:
        write_entries(ready, *entries)
    busy(ready, 0, 5)
    assert (close_session(), ready.alerts) == (0, []) and record_after(ready) == (PARKED_RECORD if stays else None)


@A_CODER
def test_the_context_counts_as_it_is_at_the_end_of_the_session(ready, close_session):
    """The turn that parks goes on after the helper has started, and its last messages can pass the limit."""
    write_entries(ready, WITH_ROOM)
    busy(ready, 0, 100)
    ready.at(90, lambda: write_entries(ready, WITH_ROOM, FULL))
    assert close_session() == 0 and record_after(ready) is None


@A_CODER
@pytest.mark.parametrize("ended_by_itself", [False, True])
def test_a_coders_record_names_the_session_that_ran_last(ready, close_session, ended_by_itself):
    """A session's ID can change while it runs, and the record then names an older one. A resumed session's record also holds resumed_at."""
    older = "00000000-0000-4000-8000-000000000000"
    ready.write_record(OLD_ID if ended_by_itself else older, resumed_at=10_000)
    write_entries(ready, FULL, session_id=older)
    write_entries(ready, WITH_ROOM)
    if ended_by_itself:
        ready.end_session()
    else:
        busy(ready, 0, 5)
    assert close_session() == 0 and record_after(ready) == PARKED_RECORD


@A_CODER
@pytest.mark.parametrize("entry", [WITH_ROOM, FULL], ids=["with room", "in the middle of a job"])
def test_a_coders_hand_off_always_starts_a_new_session(ready, close_session, entry):
    write_entries(ready, entry)
    if entry is FULL:
        open_pull_request(ready)
    busy(ready, 0, 5)
    assert (close_session(hand_off=True), ready.alerts) == (0, [])
    record = record_after(ready)
    assert record["session_id"] != OLD_ID and "parked" not in record and ready.session_list()[-1]["resumed"] is False


@A_CODER
@pytest.mark.parametrize(("added", "stays"), [(FULL, False), (WITH_ROOM, True)], ids=["passes the limit", "has room"])
def test_a_new_turn_during_the_quiet_wait_counts_for_the_context(ready, close_session, added, stays):
    write_entries(ready, WITH_ROOM)
    busy(ready, 0, 5)
    busy(ready, 30, 40)
    ready.at(35, lambda: write_entries(ready, WITH_ROOM, added))
    assert (close_session(quiet_wait_s=60), ready.alerts) == (0, []) and ready.name not in ready.tmux
    assert record_after(ready) == (PARKED_RECORD if stays else None)


@pytest.mark.parametrize("agent_name", [NAME, "trial_coders", "trial_coder_x"])
def test_the_record_of_an_agent_that_is_no_coder_is_deleted_even_with_room_and_an_open_pull_request(ready, close_session):
    write_entries(ready, said(20_000))
    open_pull_request(ready)
    busy(ready, 0, 5)
    assert close_session() == 0 and record_after(ready) is None


def open_pull_request(box):
    box.open_pull_requests = f"https://github.com/nedsnodes/NN/pull/7 A TITLE {box.name}/task\n"


def is_pull_request_list(command):
    return command[:3] == ["gh", "pr", "list"]


@A_CODER
@pytest.mark.parametrize(
    "entries",
    [[FULL], [said(900_000)], None, [USER]],
    ids=["450,000 tokens", "900,000 tokens", "no transcript", "no assistant entry"],
)
def test_the_record_of_a_coder_in_the_middle_of_a_job_stays_however_full_its_context_is(ready, close_session, entries):
    ready.write_record("00000000-0000-4000-8000-000000000000", resumed_at=10_000)  # not the session that ran last
    if entries is None:
        ready.transcript.unlink()
    else:
        write_entries(ready, *entries)
    open_pull_request(ready)
    busy(ready, 0, 5)
    assert (close_session(), ready.alerts) == (0, []) and ready.name not in ready.tmux
    assert record_after(ready) == PARKED_RECORD


@A_CODER
def test_a_park_makes_the_agents_folder_if_it_is_missing(ready, close_session):
    shutil.rmtree(ready.record.parent)
    open_pull_request(ready)
    busy(ready, 0, 5)
    assert (close_session(), ready.alerts) == (0, []) and record_after(ready) == PARKED_RECORD
    [line] = ready.session_list()
    assert_end_line(line, "parked")


GH_FAILS = {
    "gh exits with an error": {},
    "gh hangs": {"error": subprocess.TimeoutExpired("gh", 1)},
    "no gh": {"error": FileNotFoundError("gh")},
}


@A_CODER
@pytest.mark.parametrize("failure", GH_FAILS.values(), ids=GH_FAILS)
def test_a_coder_whose_pull_requests_cannot_be_checked_counts_as_in_the_middle_of_a_job(ready, close_session, failure):
    write_entries(ready, said(900_000))
    ready.answers.append(fail(is_pull_request_list, **failure))
    busy(ready, 0, 5)
    lines = []
    assert (close_session(log=lines.append), ready.alerts) == (0, []) and ready.name not in ready.tmux
    assert record_after(ready) == PARKED_RECORD
    assert any(re.search(r"\bpull requests?\b|\bgh\b", line) for line in lines), lines


@A_CODER
@pytest.mark.parametrize("opened", [False, True], ids=["merged during the wait", "opened in a new turn during the wait"])
def test_the_pull_requests_count_as_they_are_at_the_end_of_the_session(ready, close_session, opened):
    write_entries(ready, said(900_000))
    busy(ready, 0, 5)
    if opened:
        busy(ready, 30, 40)
        ready.at(35, lambda: open_pull_request(ready))
    else:
        open_pull_request(ready)
        ready.at(35, lambda: setattr(ready, "open_pull_requests", ""))
    assert (close_session(quiet_wait_s=60), ready.alerts) == (0, []) and ready.name not in ready.tmux
    assert record_after(ready) == (PARKED_RECORD if opened else None)


# --- the check of Pinfo pages, which a park or hand-off starts in the background

EARLIER_ID = "2c9de0b7-5a41-4a0e-8b0c-3f1f6f0f9a11"
CHECK_KEYS = {"session_end_page_corrections_on": True, "session_end_page_corrections_min_context_tokens": 200_000}
HAND_OFF, PARK_AT_ONCE, PARK_AFTER_QUIET = {"hand_off": True}, {}, {"quiet_wait_s": 60}


class PageCheckStarter:
    """A fake start_program. Its program prints one line to each of the two outputs that it was given."""

    def __init__(self, box, error=None):
        self.box, self.error = box, error
        self.calls = []  # (when, whether the agent's session still ran, the arguments, the options)
        self.program = MagicMock()

    def __call__(self, arguments, **options):
        self.calls.append((self.box.now, self.box.name in self.box.tmux, arguments, options))
        if self.error:
            raise self.error
        output, errors = options["stdout"], options["stderr"]
        for file, line in ((output, b"PRINTED\n"), (output if errors == subprocess.STDOUT else errors, b"AN ERROR\n")):
            os.write(file if isinstance(file, int) else file.fileno(), line)
        return self.program


@pytest.fixture
def end_checked_session(ready, close_session):
    """Runs the helper for a session for which the check is due, unless the options say otherwise. Returns the exit code and how long the session went on."""

    def run_helper(start_program, *, keys=CHECK_KEYS, tokens=200_000, resumed=(False,), change=lambda box: None, turn=5, **kind):
        ready.tmux.clear()
        ready.write_config(**keys)
        ready.start_session(status="busy", sessionId=OLD_ID)
        ready.write_record(OLD_ID)
        write_entries(ready, said(900_000), session_id=EARLIER_ID)
        write_entries(ready, said(100_000), said(tokens), USER)
        starts = [(EARLIER_ID, False), *((OLD_ID, is_resumed) for is_resumed in resumed)]
        lines = [
            {"event": "start", "at": "2026-12-08T16:00:00-08:00", "session_id": ID, "resumed": is_resumed, "previous_session_id": None}
            for ID, is_resumed in starts
        ]
        ready.write_state(ready.session_list_file, "".join(json.dumps(line) + "\n" for line in lines))
        change(ready)
        began, ended = ready.now, []
        ready.at(began + turn, lambda: ready.change_session(status="idle"))
        ready.answers.append(lambda command: ended.append(ready.now) if command == ["tmux", "kill-session", "-t", f"={ready.name}"] else None)
        code = close_session(start_program=start_program, **kind)
        return code, ended[0] - began

    return run_helper


@pytest.mark.parametrize(
    ("agent_name", "kind", "options", "older_output", "is_due"),
    [
        (NAME, HAND_OFF, {}, None, True),
        (NAME, PARK_AT_ONCE, {}, "AN OLDER LINE\n", True),
        (NAME, PARK_AFTER_QUIET, {}, None, True),
        (NAME, PARK_AT_ONCE, {"resumed": (False, True)}, None, False),
        (NAME, PARK_AT_ONCE, {"keys": {}}, None, False),
        *((NAME, PARK_AT_ONCE, {"keys": {key: value}}, None, False) for key, value in CHECK_KEYS.items()),
        (NAME, PARK_AT_ONCE, {"keys": {**CHECK_KEYS, "session_end_page_corrections_on": False}}, None, False),
        (NAME, PARK_AT_ONCE, {"tokens": 199_999}, None, False),
        (CODER, PARK_AT_ONCE, {}, None, False),
        ("trial_test_coder", PARK_AT_ONCE, {}, None, False),
    ],
    ids=[
        "hand-off", "park at once", "park after a quiet wait", "new, then resumed", "no keys", "only turned on", "only the tokens",
        "turned off", "199,999 tokens", "coder", "test_coder",
    ],
)  # fmt: skip
def test_the_check_of_pinfo_pages_starts_once_after_the_turn_if_it_is_due(ready, end_checked_session, kind, options, older_output, is_due):
    if older_output:
        ready.page_check_log.parent.mkdir(parents=True)
        ready.page_check_log.write_text(older_output)
    start_program = PageCheckStarter(ready)
    code, _ = end_checked_session(start_program, turn=100, **options, **kind)
    assert (code, len(start_program.calls)) == (0, is_due)
    if not is_due:
        return
    [(started_at, still_ran, arguments, given)] = start_program.calls
    assert still_ran and 100 <= started_at < 100 + kind.get("quiet_wait_s", 25)
    program = ["-m", "nn.pinfo.session_end_page_corrections", "propose", "--agent", NAME, "--transcript", str(ready.transcript)]
    assert [str(argument) for argument in arguments] == [sys.executable, *program]
    assert str(given["cwd"]) == str(ready.park_paths.main_checkout) and given["start_new_session"] is True
    assert ready.page_check_log.read_text() == (older_output or "") + "PRINTED\nAN ERROR\n"
    waits = {"wait", "poll", "communicate", "__enter__", "__exit__"}  # leaving a with block waits for the program too
    assert [call[0] for call in start_program.program.mock_calls if call[0] in waits] == []


NO_CHECK_CAN_START = {
    "no transcript": {"change": lambda box: box.transcript.unlink()},
    "no assistant entry": {"change": lambda box: write_entries(box, USER)},
    "no session list": {"change": lambda box: box.session_list_file.unlink()},
    "a session list that isn't JSON": {"change": lambda box: box.session_list_file.write_text("not JSON\n")},
    "a session list without this session": {"resumed": ()},
    "a config that isn't JSON": {"change": lambda box: box.config.write_text("not JSON")},
    "turned on with a text": {"keys": {**CHECK_KEYS, "session_end_page_corrections_on": "true"}},
    "a text as the smallest context": {"keys": {**CHECK_KEYS, "session_end_page_corrections_min_context_tokens": "200000"}},
}


@pytest.mark.parametrize(
    ("case", "kind"),
    [
        pytest.param(case, kind, id=f"{case}, {name}")
        for case in ["the program can't start", *NO_CHECK_CAN_START]
        for name, kind in [("park", PARK_AT_ONCE), ("hand-off", HAND_OFF)]
        if (case, name) != ("a config that isn't JSON", "hand-off")  # the start after a hand-off needs the config itself
    ],
)
def test_a_check_of_pinfo_pages_that_cannot_start_never_stops_or_delays_a_park(ready, end_checked_session, case, kind):
    _, ordinary_length = end_checked_session(PageCheckStarter(ready), keys={}, **kind)
    ready.commands.clear()
    start_program = PageCheckStarter(ready, error=OSError("no such program") if case == "the program can't start" else None)
    code, length = end_checked_session(start_program, **NO_CHECK_CAN_START.get(case, {}), **kind)
    assert (code, ready.alerts) == (0, []) and length == pytest.approx(ordinary_length, abs=1)
    assert len(start_program.calls) == (case == "the program can't start")
    assert helpers(ready) == ([NAME] if "hand_off" in kind else []) and (NAME in ready.tmux) is ("hand_off" in kind)


# --- the automatic park of a coder's reopened session

REOPENED_RECORD = {"session_id": OLD_ID, "resumed_at": 1_000.0}  # what named_agent_start leaves


@pytest.fixture
def automatic(ready):
    """Runs the helper that named_agent_start starts with a reopened session, to its end. Returns its exit code."""
    names = [f"{ready.name}-{kind}park" for kind in ("automatic-", "", "cancelled-")]
    ready.write_record(**REOPENED_RECORD)
    write_entries(ready, WITH_ROOM)
    ready.killed_at, ready.renames = None, []  # ready.renames: (when, the helper's new name)

    def watch(command):
        assert ready.record.exists()  # it never deletes the record, not even for a moment
        if command[:2] == ["tmux", "rename-session"]:
            assert command[3][1:] in ready.tmux and command[4] in names, command
            ready.renames.append((ready.now, command[4].removeprefix(f"{ready.name}-")))
        if command == ["tmux", "kill-session", "-t", f"={ready.name}"]:
            ready.killed_at = ready.now

    ready.answers.append(watch)

    def run_helper(quiet_wait_s=60):
        ready.tmux.add(names[0])
        return run_to_its_end(ready, False, quiet_wait_s, lambda line: None, automatic=True)

    return run_helper


def assert_parked_by_itself(box, code, quiet_since, quiet_wait_s=60):
    """After a whole quiet wait and 20 seconds more. The next start reopens the session again."""
    assert (code, box.alerts, box.messages) == (0, [], []) and box.name not in box.tmux and record_after(box) == PARKED_RECORD
    renamed_at, name = box.renames[-1]
    assert name == "park" and quiet_since + quiet_wait_s <= renamed_at <= quiet_since + quiet_wait_s + 5
    assert 20 <= box.killed_at - renamed_at <= 25
    [line] = box.session_list()
    assert_end_line(line, "parked")


def assert_goes_on(box):
    """The session that was reopened still runs, and nothing says that it parked."""
    assert box.killed_at is None and box.name in box.tmux and record_after(box) == REOPENED_RECORD and box.session_list() == []


def assert_goes_on_with_a_message(box, code):
    """Returns the message. It comes after the rename, so that the hook doesn't say at that message that the park goes on."""
    assert (code, box.alerts) == (0, []) and box.renames[-1][1] == "cancelled-park"
    assert_goes_on(box)
    [(message, sessions)] = box.messages
    assert {session for session in sessions if session.endswith("-park")} == {f"{box.name}-cancelled-park"}
    return message


STILL_WORKS = {  # the times when it isn't quiet, with the status that Claude Code gives after each, and when quiet begins
    "a first turn of 5,000 seconds": ([(0, 5_000, "idle")], 5_000),
    "a monitor that runs on after the first turn": ([(0, 50, "shell"), (4_000, 4_000, "idle")], 4_000),
    "a later turn": ([(0, 50, "idle"), (80, 90, "idle")], 90),
    "a later turn that leaves a monitor": ([(0, 50, "idle"), (80, 90, "shell"), (300, 300, "idle")], 300),
}


@A_CODER
@pytest.mark.parametrize(("turns", "quiet_since"), STILL_WORKS.values(), ids=STILL_WORKS)
def test_an_automatic_park_waits_until_nothing_runs_in_the_session_any_more(ready, automatic, turns, quiet_since):
    for start, end, then in turns:
        busy(ready, start, end, then=then)
    assert_parked_by_itself(ready, automatic(), quiet_since)
    assert len(ready.renames) == 1


@A_CODER
def test_a_new_turn_in_the_last_20_seconds_gives_an_automatic_park_its_name_and_its_whole_wait_again(ready, automatic):
    busy(ready, 0, 5)
    ends = new_turn_after_the_first_rename(ready, 10)
    code = automatic()
    assert_parked_by_itself(ready, code, ends[0])
    assert [name for _, name in ready.renames] == ["park", "automatic-park", "park"]


@A_CODER
def test_an_automatic_park_leaves_a_session_that_the_usage_limit_stopped_open_until_it_has_gone_on(ready, automatic):
    stop_at_the_limit_until_210(ready, WITH_ROOM)
    assert_parked_by_itself(ready, automatic(), 210)
    assert len(ready.renames) == 1


@A_CODER
def test_the_wait_of_an_automatic_park_begins_only_when_the_session_is_live(ready, automatic):
    ready.end_session()
    ready.tmux.add(CODER)  # Claude Code is still starting
    ready.at(700, lambda: ready.start_session(sessionId=OLD_ID))
    assert_parked_by_itself(ready, automatic(quiet_wait_s=600), 700, 600)


@A_CODER
@pytest.mark.parametrize(
    ("left_behind", "entry"),
    [("an uncommitted change", WITH_ROOM), ("a commit that isn't on origin", WITH_ROOM), ("an uncommitted change", FULL)],
    ids=["an uncommitted change", "an unpushed commit", "an uncommitted change and 450,000 tokens"],
)
def test_an_automatic_park_checks_the_worktree_even_after_the_first_turn_alone(ready, automatic, park, left_behind, entry):
    write_entries(ready, entry)
    busy(ready, 0, 5)
    ready.at(3, lambda: LEFT_BEHIND[left_behind][0](ready))
    message = assert_goes_on_with_a_message(ready, automatic())
    assert re.search(r"\bpark again\b|\bnamed_agent_park\b", message), message
    code, output = park()
    assert code == 1 and output["reasons"] and all(reason in message for reason in output["reasons"])


GONE_AT = {"the first turn": 3, "the wait": 30, "the last 20 seconds": 75, "the usage limit": 200}


@A_CODER
@pytest.mark.parametrize("moment", GONE_AT.values(), ids=GONE_AT)
def test_a_session_that_ends_before_an_automatic_park_closes_it_counts_as_crashed(ready, automatic, capsys, moment):
    if moment == GONE_AT["the usage limit"]:
        end_after_the_limit(ready, WITH_ROOM)
    else:
        busy(ready, 0, 5)
        ready.events = [event for event in ready.events if event[0] < moment]
        ready.at(moment, ready.end_session)
    before = ready.record.read_bytes()
    automatic()
    assert [name for _, name in ready.renames] == (["park"] if moment == GONE_AT["the last 20 seconds"] else [])
    assert ready.killed_at is None and ready.messages == [] and ready.record.read_bytes() == before and ready.session_list() == []
    assert start_main([CODER, ACCOUNT], ready.start_paths, run=ready.run) == 0
    assert json.loads(capsys.readouterr().out)["resumed"] is True and helpers(ready) == [CODER]  # after a crash there is no automatic park


@A_CODER
@pytest.mark.parametrize(
    "change", [lambda box: None, open_pull_request, lambda box: box.answers.append(fail(is_pull_request_list))], ids=["room", "a job", "gh fails"]
)
def test_an_automatic_park_closes_a_session_that_can_be_reopened(ready, automatic, change, request):
    write_entries(ready, WITH_ROOM if "room" in request.node.callspec.id else FULL)
    change(ready)
    busy(ready, 0, 5)
    assert_parked_by_itself(ready, automatic(), 5)


def merge_at(moment):
    """The coder's pull request is open until then."""
    return lambda box: (write_entries(box, FULL), open_pull_request(box), box.at(moment, lambda: setattr(box, "open_pull_requests", "")))


NEEDS_A_NOTE = {  # why Close would delete the session record
    "450,000 tokens": lambda box: write_entries(box, FULL),
    "450,000 tokens only since the reopening": lambda box: box.at(3, lambda: write_entries(box, WITH_ROOM, FULL)),
    "no transcript": lambda box: box.transcript.unlink(),
    "no assistant entry": lambda box: write_entries(box, USER),
    "merged during the wait": merge_at(30),
    "merged in the last 20 seconds": merge_at(75),
}


@A_CODER
@pytest.mark.parametrize("case", NEEDS_A_NOTE)
def test_an_automatic_park_leaves_a_session_that_would_not_be_reopened_and_asks_it_to_park(ready, automatic, case):
    busy(ready, 0, 5)
    NEEDS_A_NOTE[case](ready)
    assert "named_agent_park" in assert_goes_on_with_a_message(ready, automatic())
    assert [name for _, name in ready.renames] == (["park"] if "last" in case else []) + ["cancelled-park"]


@A_CODER
def test_an_automatic_park_that_cannot_ask_the_agent_to_park_leaves_it_running_and_alerts(ready, automatic):
    write_entries(ready, FULL)
    busy(ready, 0, 5)
    ready.answers.append(fail(lambda command: "nn.agent_systems.named_agents.send_named_agent_message" in command))
    assert automatic() == 2 and len(ready.alerts) == 1
    assert_goes_on(ready)


# --- the trial long_park_wait, section 23 of agent_systems__contract: a longer quiet wait for managers

LONG_WAIT, MANAGER = "long_park_wait", "trial_manager"
A_MANAGER = pytest.mark.parametrize("agent_name", [MANAGER])
ACCOUNT_A, ACCOUNT_B, ORGANIZATION = (f"{digit * 8}-1111-4111-8111-111111111111" for digit in "abc")
WAIT_BEGINS = 5  # when the turn that ran the park ends
LAST_REQUEST = WAIT_BEGINS - 100
FIELDS_OF_A_WAIT = {"at", "agent", "session_id", "context_tokens", "last_request_at", "quiet_s", "is_in", "ended_by"}


def written_at(moment):
    """The timestamp of a record from this second of the test's clock."""
    return datetime.fromtimestamp(EPOCH + moment, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ParkOfAManager:
    """The ordinary case. A test changes one thing in it."""

    def __init__(self, box, session_id=OLD_ID):
        self.box, self.session_id = box, session_id
        box.start_session(status="busy", sessionId=session_id)
        box.write_record(session_id)
        self.log = box.park_paths.state_folder / f"{LONG_WAIT}.jsonl"
        self.set_percentage(100)
        self.sign_in(ACCOUNT_A)
        owner = {"type": "session-owner", "accountUuid": ACCOUNT_A, "organizationUuid": ORGANIZATION, "via": "login"}
        self.records = [owner, agent_wrote(130)]
        self.write(self.request(LAST_REQUEST, 199_999))
        busy(box, 0, WAIT_BEGINS)
        self.closed_at = self.renamed_at = None
        box.answers.append(self.watch)

    def watch(self, command):
        if command[:2] == ["tmux", "rename-session"] and command[-1] == f"{self.box.name}-park":
            self.renamed_at = self.box.now
        if command == ["tmux", "kill-session", "-t", f"={self.box.name}"] and self.closed_at is None:
            self.closed_at = self.box.now

    @staticmethod
    def request(moment, tokens):
        return said(tokens, timestamp=written_at(moment))

    def write(self, *records):
        """Adds these records to the transcript."""
        self.records += records
        self.transcript = write_entries(self.box, *self.records, session_id=self.session_id)

    def answer_a_message(self, start, end, tokens):
        """Another agent's message starts a turn, whose last request is a second before its end."""
        busy(self.box, start, end)
        self.box.at(end - 1, lambda: self.write(agent_wrote((WAIT_BEGINS - start) / 60), self.request(end - 1, tokens)))

    def set_percentage(self, percentage):
        """None leaves the trial out of the config."""
        self.box.write_config(trial_percentages={"another_trial": 100} | ({} if percentage is None else {LONG_WAIT: percentage}))

    def sign_in(self, account, **more):
        self.box.claude_json.write_text(json.dumps({"oauthAccount": {"accountUuid": account, "organizationUuid": ORGANIZATION}, **more}))

    def run(self, *, hand_off=False, quiet_wait_s=600):
        """Runs the helper to its end. Returns its exit code."""
        self.box.tmux.add(f"{self.box.name}-{'quiet-' if quiet_wait_s else ''}park")
        return run_to_its_end(self.box, hand_off, quiet_wait_s, lambda line: None)

    def lines(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.is_file() else []

    def ends(self):
        """How each wait that was logged ended, and whether it was the longer one."""
        return [(line["ended_by"], line["is_in"]) for line in self.lines()]

    def assert_closes_after_the_longer_wait(self, last_request=LAST_REQUEST):
        assert self.run() == 0
        self.assert_closed_between(last_request + 3_319, last_request + 3_330)

    def assert_closes_after_the_usual_wait(self, began=WAIT_BEGINS, length=600):
        assert self.run() == 0
        self.assert_closed_between(began + length + 20, began + length + 40)

    def assert_closed_between(self, earliest, latest):
        assert self.closed_at is not None and earliest <= self.closed_at <= latest, self.closed_at
        assert self.box.name not in self.box.tmux and self.box.alerts == []
        assert "coder" in self.box.name or not self.box.record.exists()


def find_session_id(is_in):
    """A session ID that is in the trial at 50 percent, or one that isn't."""
    return next(each for each in (str(uuid.UUID(int=number, version=4)) for number in range(10_000)) if (find_trial_number(LONG_WAIT, each) < 50) is is_in)


def belongs_to_another_account(park):
    park.sign_in(ACCOUNT_B)


def requested_long_before(park):
    """A background subagent kept the session busy after its last request."""
    park.records.pop()
    park.write(park.request(WAIT_BEGINS - 2_800, 199_999))


def has_200_000_tokens(park):
    park.records.pop()
    park.write(park.request(LAST_REQUEST, 200_000))


def names_no_owner(park):
    park.records.pop(0)
    park.write()


def ended_before_the_wait(park):
    park.box.events.clear()
    park.box.at(3, park.box.end_session)


def has_later_entries_that_do_not_count(park):
    park.write(park.request(LAST_REQUEST + 40, 900_000) | {"isSidechain": True}, API_ERROR | {"timestamp": written_at(LAST_REQUEST + 60)})


UNCHANGED = lambda park: None
WAITS = {  # NAME, what is different, whether the wait is the longer one, and is_in of the line in the log, or None without a line
    "a manager": (MANAGER, UNCHANGED, True, True),
    "a test_manager": ("trial_test_manager", UNCHANGED, True, True),
    "a second manager": ("trial_manager_2", UNCHANGED, True, True),
    "later entries that don't count": (MANAGER, has_later_entries_that_do_not_count, True, True),
    "a transcript without an owner": (MANAGER, names_no_owner, True, True),
    "0 percent": (MANAGER, lambda park: park.set_percentage(0), False, False),
    "50 percent, and in": (MANAGER, lambda park: park.set_percentage(50), True, True),
    "50 percent, and out": (MANAGER, lambda park: park.set_percentage(50), False, False),
    "another name": (NAME, UNCHANGED, False, None),
    "a coder": (CODER, UNCHANGED, False, None),
    "a test_coder": ("trial_test_coder", UNCHANGED, False, None),
    "200,000 tokens": (MANAGER, has_200_000_tokens, False, None),
    "a last request long before": (MANAGER, requested_long_before, False, None),
    "another account": (MANAGER, belongs_to_another_account, False, None),
    "a config without the trial": (MANAGER, lambda park: park.set_percentage(None), False, None),
    "a text as the percentage": (MANAGER, lambda park: park.set_percentage("50"), False, None),
    "no config": (MANAGER, lambda park: park.box.config.unlink(), False, None),
}
SESSION_IDS = {"50 percent, and in": True, "50 percent, and out": False}  # whether the live session is in. The one in the session record is on the other side.


@pytest.mark.parametrize(
    ("agent_name", "case"),
    [*((name, case) for case, (name, *_) in WAITS.items()), *((MANAGER, each) for each in ("the user wrote last", "it ended before", "no wait", "a hand-off"))],
)
def test_a_managers_park_waits_until_55_minutes_after_its_last_request_and_logs_the_wait(box, case):
    park = ParkOfAManager(box, find_session_id(SESSION_IDS[case]) if case in SESSION_IDS else OLD_ID)
    if case == "the user wrote last":
        park.write(user_wrote(1))
        park.assert_closes_after_the_usual_wait(length=3_600)
        assert park.lines() == []
        return
    if case == "it ended before":
        ended_before_the_wait(park)
        assert park.run() == 0
        assert 603 <= park.renamed_at <= 613 and not box.record.exists() and box.alerts == [] and park.lines() == []
        return
    if case in ("no wait", "a hand-off"):
        assert park.run(hand_off=case == "a hand-off", quiet_wait_s=0) == 0
        assert 20 <= park.closed_at <= 45 and park.lines() == [] and box.alerts == []
        return

    if case in SESSION_IDS:
        box.write_record(find_session_id(not SESSION_IDS[case]))
    _, change, is_longer, is_in = WAITS[case]
    earlier = '{"agent": "an_earlier_wait"}\n' if box.name in ("trial_test_manager", "trial_manager_2") else ""
    if earlier:
        park.log.write_text(earlier)
    change(park)
    if is_longer:
        park.assert_closes_after_the_longer_wait()
    else:
        park.assert_closes_after_the_usual_wait()
    lines = park.lines()[bool(earlier) :]
    assert not earlier or park.log.read_text().startswith(earlier)
    if is_in is None:
        assert lines == []
        return
    [line] = lines
    assert line.keys() == FIELDS_OF_A_WAIT
    assert (line["agent"], line["session_id"], line["context_tokens"]) == (box.name, park.session_id, 199_999)
    assert (line["is_in"], line["ended_by"]) == (is_in, "closed")
    at, last_request_at = (datetime.fromisoformat(line[field]) for field in ("at", "last_request_at"))
    assert at.utcoffset() == last_request_at.utcoffset() == timedelta(0)
    assert last_request_at.timestamp() == pytest.approx(EPOCH + LAST_REQUEST, abs=0.001) and at.timestamp() == pytest.approx(EPOCH + park.closed_at, abs=5)
    assert park.closed_at - WAIT_BEGINS - 5 <= line["quiet_s"] <= park.closed_at - WAIT_BEGINS


def assert_is_about_the_wait_before_the_message(line):
    assert line["quiet_s"] == pytest.approx(1_800, abs=10) and line["context_tokens"] == 199_999
    assert datetime.fromisoformat(line["last_request_at"]).timestamp() == pytest.approx(EPOCH + LAST_REQUEST, abs=0.001)


def new_turn_with_150_000_tokens(park):
    park.answer_a_message(1_805, 1_835, 150_000)
    park.assert_closes_after_the_longer_wait(1_834)
    assert_is_about_the_wait_before_the_message(park.lines()[0])


def new_turn_with_200_000_tokens(park):
    park.answer_a_message(1_805, 1_835, 200_000)
    park.assert_closes_after_the_usual_wait(1_835)
    assert_is_about_the_wait_before_the_message(park.lines()[0])


def new_turn_in_the_last_20_seconds(park):
    turns = []

    def on_rename(command):
        if command[:2] == ["tmux", "rename-session"] and not turns:
            turns.append(park.box.now + 13)
            park.answer_a_message(park.box.now + 10, turns[0], 150_000)

    park.box.answers.append(on_rename)
    assert park.run() == 0
    assert LAST_REQUEST + 3_299 <= turns[0] - 13 <= LAST_REQUEST + 3_310
    park.assert_closed_between(turns[0] - 1 + 3_319, turns[0] - 1 + 3_330)


def new_turn_that_leaves_a_change(park):
    park.answer_a_message(1_805, 1_835, 150_000)
    park.box.at(1_810, lambda: (park.box.worktree / "new").write_text("new"))
    assert park.run() == 0
    assert park.closed_at is None and park.box.name in park.box.tmux and park.box.record.exists() and len(park.box.messages) == 1


def ends_by_itself(park):
    park.box.at(1_500, park.box.end_session)
    assert park.run() == 0
    assert park.box.name not in park.box.tmux and not park.box.record.exists() and park.box.alerts == []


def new_account_before_the_usual_wait_is_over(park):
    park.box.at(WAIT_BEGINS + 300, lambda: park.sign_in(ACCOUNT_B))
    assert park.run() == 0
    park.assert_closed_between(WAIT_BEGINS + 620, WAIT_BEGINS + 690)


def new_account_after_the_usual_wait(park):
    park.box.at(WAIT_BEGINS + 1_500, lambda: park.sign_in(ACCOUNT_B))
    assert park.run() == 0
    park.assert_closed_between(WAIT_BEGINS + 1_520, WAIT_BEGINS + 1_590)


def new_account_at_0_percent(park):
    park.set_percentage(0)
    park.box.at(WAIT_BEGINS + 300, lambda: park.sign_in(ACCOUNT_B))
    park.assert_closes_after_the_usual_wait()


def new_account_that_the_user_approved(park):
    move = f"login:{ACCOUNT_A}:{ORGANIZATION}>login:{ACCOUNT_B}:{ORGANIZATION}"
    park.box.at(WAIT_BEGINS + 300, lambda: park.sign_in(ACCOUNT_B, approvedAccountMoves={move: True}))
    park.assert_closes_after_the_longer_wait()


def account_that_cannot_be_read(park):
    park.box.at(WAIT_BEGINS + 300, lambda: park.box.claude_json.write_text("{"))
    park.assert_closes_after_the_longer_wait()


ENDS_OF_WAITS = {  # what happens during the wait and when the session then ends, and ended_by and is_in of each line in the log
    "a new turn, with 150,000 tokens after it": (new_turn_with_150_000_tokens, [("new_turn", True), ("closed", True)]),
    "a new turn, with 200,000 tokens after it": (new_turn_with_200_000_tokens, [("new_turn", True)]),
    "a new turn in the last 20 seconds": (new_turn_in_the_last_20_seconds, [("new_turn", True), ("closed", True)]),
    "a new turn that leaves a change": (new_turn_that_leaves_a_change, [("new_turn", True), ("cancelled", True)]),
    "the session ends by itself": (ends_by_itself, [("session_ended", True)]),
    "another account after 300 seconds": (new_account_before_the_usual_wait_is_over, [("account_changed", True)]),
    "another account after 1,500 seconds": (new_account_after_the_usual_wait, [("account_changed", True)]),
    "another account, at 0 percent": (new_account_at_0_percent, [("account_changed", False)]),
    "another account that the user approved": (new_account_that_the_user_approved, [("closed", True)]),
    "an account that can't be read": (account_that_cannot_be_read, [("closed", True)]),
}


@A_MANAGER
@pytest.mark.parametrize(("check", "ends"), ENDS_OF_WAITS.values(), ids=ENDS_OF_WAITS)
def test_the_log_says_how_each_wait_of_a_managers_park_ended(box, check, ends):
    park = ParkOfAManager(box)
    check(park)
    assert park.ends() == ends
    for line in park.lines():
        if line["ended_by"] in ("session_ended", "account_changed"):  # the 20 seconds after the rename count too
            assert park.renamed_at + 20 - WAIT_BEGINS - 5 <= line["quiet_s"] <= box.now - WAIT_BEGINS


def has_no_request_that_counts(park):
    park.records.pop()
    park.write(API_ERROR | {"timestamp": written_at(LAST_REQUEST)})


def has_a_last_request_from(timestamp):
    def change(park):
        park.records.pop()
        park.write(said(199_999, **timestamp))

    return change


FAULTS = {
    "no transcript": lambda park: park.transcript.unlink(),
    "no assistant entry that counts": has_no_request_that_counts,
    "a last request without a timestamp": has_a_last_request_from({}),
    "a last request whose timestamp is no time": has_a_last_request_from({"timestamp": "this morning"}),
    "a config that isn't JSON": lambda park: park.box.at(3, lambda: park.box.config.write_text("{")),
    "a folder in place of the log": lambda park: park.log.mkdir(),
}


@A_MANAGER
@pytest.mark.parametrize("case", FAULTS)
def test_the_trial_of_a_longer_wait_never_stops_a_park(box, case):
    park = ParkOfAManager(box)
    FAULTS[case](park)
    if case == "a folder in place of the log":
        park.assert_closes_after_the_longer_wait()
    else:
        park.assert_closes_after_the_usual_wait()
    assert park.lines() == []
