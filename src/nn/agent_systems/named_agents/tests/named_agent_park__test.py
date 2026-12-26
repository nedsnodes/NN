from __future__ import annotations

import json
import re
import shlex
import subprocess
from datetime import datetime

import pytest

from nn.agent_systems.named_agents import named_agent_park
from nn.agent_systems.named_agents.named_agent_park import (
    main,
    report_named_agent_park_helper_failure,
    run_named_agent_park_helper,
)
from nn.agent_systems.named_agents.named_agent_start import main as start_main

CURSOR = "[2026-12-08 15:50 PST — agy → trial]"


# --- The promises in section 3 of agent_systems__contract, through the functions that it names.

NAME, ACCOUNT = "trial", "test-account"
SCRATCHPAD_ID, HANDOFF_ID, FOLDER_ID = "SCRATCHPAD", "HANDOFF", "FOLDER"
ALERT_MODULE = "nn.agent_systems.named_agents.send_named_agent_alert"
LATE = "[2026-12-08 15:54 PST — agy → other, trial]"
OLD_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
QUIET, PARK = f"{NAME}-quiet-park", f"{NAME}-park"


@pytest.fixture
def ready(box):
    """trial is in the turn that runs named_agent_park, and is ready for it."""
    box.start_session(status="busy", sessionId=OLD_ID)
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": None}))
    box.transcript = box.write_transcript(OLD_ID)
    return box


@pytest.fixture
def park(ready, capsys):
    """Runs the command and returns its exit code and its JSON object."""

    def run_main(*options, name=ready.name):
        code = main([name, ACCOUNT, *options], paths=ready.park_paths, run=ready.run, python="PY")
        output = json.loads(capsys.readouterr().out)
        assert {"output_state", "name", "hand_off", "dry_run", "changed", "reasons", "warnings"} <= output.keys()
        assert (output["name"], output["hand_off"], output["dry_run"]) == (name, "--hand-off" in options, "--dry-run" in options)
        return code, output

    return run_main


def set_status(box, status):
    box.docs[HANDOFF_ID] = box.docs[HANDOFF_ID].replace("Status: parked", f"Status: {status}")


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
    return files, box.git("rev-parse", "HEAD"), box.git("status", "--porcelain", "--branch"), box.git("branch", "--list"), dict(box.docs)


# --- the results


@pytest.mark.parametrize(
    ("options", "status", "setting", "output_state", "helper"),
    [
        ([], "parked", {}, "parking", QUIET),
        ([], "parked", {"park_quiet_wait_s": 30}, "parking", QUIET),
        ([], "parked", {"park_quiet_wait_s": 0}, "parking", PARK),
        (["--hand-off"], "active", {}, "handing_off", PARK),
    ],
)
def test_a_ready_agent_gets_a_helper_and_goes_on_running(ready, park, options, status, setting, output_state, helper):
    set_status(ready, status)
    ready.write_config(**setting)
    before = state(ready)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"]) == (0, output_state, True)
    assert f"tmux kill-session -t ={helper}" in output["next"] and "Status to active" in output["next"]  # how to cancel it
    assert re.search(r"\bend (your|the|this) turn now\b", output["next"]) and "shorten" not in output["next"]
    assert helpers(ready) == [helper] and NAME in ready.tmux
    assert state(ready) == before


@pytest.mark.parametrize(("options", "status", "output_state"), [([], "parked", "parking"), (["--hand-off"], "active", "handing_off")])
def test_a_dry_run_changes_nothing_and_leaves_an_earlier_helper(ready, park, options, status, output_state):
    set_status(ready, status)
    ready.tmux.add(QUIET)
    before = state(ready)
    code, output = park(*options, "--dry-run")
    assert (code, output["output_state"], output["changed"]) == (0, output_state, True)
    assert ready.started() == [] and ready.tmux == {NAME, QUIET} and state(ready) == before


@pytest.mark.parametrize(
    "arguments",
    [
        [], [NAME], [NAME, ACCOUNT, "extra"], [NAME, ACCOUNT, "--unknown"], ["_trial", ACCOUNT], ["tri.al", ACCOUNT], ["", ACCOUNT], [NAME, "../account"],
        ["trial-park", ACCOUNT], ["trial-PARK", ACCOUNT], ["trial-quiet-park", ACCOUNT],
    ],
)  # fmt: skip
def test_a_bad_argument_exits_2_with_usage_on_stderr_only(ready, capsys, arguments):
    with pytest.raises(SystemExit) as exit_info:
        main(arguments, paths=ready.park_paths, run=ready.run)
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out == "" and "usage" in printed.err
    assert ready.commands == []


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


def commit_on_a_branch(box, branch):
    box.git("switch", "-q", "-c", branch)
    box.commit("work")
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
    "no cursor": lambda box: box.docs.update({HANDOFF_ID: box.docs[HANDOFF_ID].replace(CURSOR, "")}),
    "no Status": lambda box: box.docs.update({HANDOFF_ID: box.docs[HANDOFF_ID].replace("Status", "State")}),
    "a cursor below the first body line": lambda box: box.docs.update({HANDOFF_ID: box.docs[HANDOFF_ID].replace(" · Last scratchpad", "\nLast scratchpad")}),
}
ONLY_FOR_A_PARK = {
    "a cursor that isn't there": lambda box: box.docs.update(
        {SCRATCHPAD_ID: "[2026-12-08 15:00 PST — agy → other] a\n[2026-12-08 16:00 PST — agy → other] b\n"}
    ),
    "a scratchpad with no entries": lambda box: box.docs.update({SCRATCHPAD_ID: "Intro\n"}),
    "a new entry": lambda box: box.docs.update({SCRATCHPAD_ID: f"{CURSOR} a\n{LATE} b\n"}),
    "a new entry after an archived cursor": lambda box: box.docs.update({SCRATCHPAD_ID: f"{LATE} b\n"}),
}


@pytest.mark.parametrize("change", (NOT_READY | ONLY_FOR_A_PARK).values(), ids=NOT_READY | ONLY_FOR_A_PARK)
def test_an_agent_that_is_not_ready_is_not_parked(ready, park, change):
    change(ready)
    before = state(ready)
    code, output = park()
    assert (code, output["output_state"], output["changed"], len(output["reasons"])) == (1, "not_ready_to_park", False, 1)
    assert ready.started() == [] and state(ready) == before


@pytest.mark.parametrize("change", NOT_READY.values(), ids=NOT_READY)
def test_an_agent_that_is_not_ready_is_not_handed_off(ready, park, change):
    set_status(ready, "active")
    change(ready)
    code, output = park("--hand-off")
    assert (code, output["output_state"], len(output["reasons"])) == (1, "not_ready_to_park", 1) and ready.started() == []


@pytest.mark.parametrize("change", ONLY_FOR_A_PARK.values(), ids=ONLY_FOR_A_PARK)
def test_a_hand_off_does_not_need_the_scratchpad_to_be_handled(ready, park, change):
    set_status(ready, "active")
    change(ready)
    assert park("--hand-off")[0] == 0


@pytest.mark.parametrize(("options", "status"), [([], "active"), (["--hand-off"], "parked")])
def test_the_handoff_docs_status_must_fit(ready, park, options, status):
    set_status(ready, status)
    assert park(*options)[0] == 1


def test_every_failed_check_is_listed_together(ready, park):
    set_status(ready, "active")
    ready.token.unlink()
    (ready.worktree / "new").write_text("new")
    ready.docs[SCRATCHPAD_ID] = f"{CURSOR} a\n{LATE} b\n"
    code, output = park()
    assert code == 1 and len(output["reasons"]) == 4


READY = {
    "a pushed branch": lambda box: (box.git("switch", "-q", "-c", "trial/task"), box.commit("work"), push(box, "trial/task")),
    "a merged pull request whose branch is gone": merge_and_delete_a_pull_request,
    "a merged pull request with someone else's last commit": merge_a_pull_request_that_someone_else_added_to,
    "another agent's unpushed branch": lambda box: commit_on_a_branch(box, "other/task"),
    "an unpushed branch of a longer name": lambda box: commit_on_a_branch(box, "trial2/task"),
    "a new entry for someone else": lambda box: box.docs.update({SCRATCHPAD_ID: f"{CURSOR} a\n[2026-12-08 15:51 PST — agy → other] b\n"}),
    "new entries from itself, helpers and the daemon": lambda box: box.docs.update(
        {SCRATCHPAD_ID: f"{CURSOR} a\n" + "".join(f"[2026-12-08 15:5{n} PST — {sender} → trial] b\n" for n, sender in enumerate(["Trial", "other-park", "named-agent-resume-daemon"], 1))}
    ),
    "an archived cursor": lambda box: box.docs.update({SCRATCHPAD_ID: "[2026-12-08 15:51 PST — agy → other] b\n"}),
    "no place in the config's agents": lambda box: box.write_config(agents={"other": {"github_account": ACCOUNT}}),
    "a repeated cursor header": lambda box: box.docs.update({SCRATCHPAD_ID: f"{CURSOR} a\n[2026-12-08 15:50 PST — other → trial] b\n{CURSOR} c\n"}),
}  # fmt: skip


@pytest.mark.parametrize("change", READY.values(), ids=READY)
def test_an_agent_is_ready_with(ready, park, change):
    change(ready)
    code, output = park()
    assert (code, output["output_state"]) == (0, "parking")


def test_nn_leader_can_hand_off_but_not_park(box, capsys):
    box.start_session("nn-leader")
    box.git("worktree", "add", "-q", "--detach", str(box.park_paths.worktrees_folder / "nn-leader"), folder=box.repository)
    (box.park_paths.instructions_folder / "nn-leader__instructions.md").write_text("Lead.")
    box.files.append({"id": "LEADER", "name": "nn-leader__handoff"})
    box.docs["LEADER"] = box.docs[HANDOFF_ID]
    assert main(["nn-leader", ACCOUNT], paths=box.park_paths, run=box.run) == 1
    assert len(json.loads(capsys.readouterr().out)["reasons"]) == 1
    box.docs["LEADER"] = box.docs["LEADER"].replace("parked", "active")
    assert main(["nn-leader", ACCOUNT, "--hand-off"], paths=box.park_paths, run=box.run) == 0


# --- it can't check


def is_program(name):
    return lambda command: command[0].endswith(name)


CANNOT_CHECK = {
    "no config": lambda box: box.config.unlink(),
    "config not JSON": lambda box: box.config.write_text("{"),
    "config not an object": lambda box: box.config.write_text("[]"),
    "config without folder_id": lambda box: box.write_config(folder_id=None),
    "config without scratchpad_id": lambda box: box.write_config(scratchpad_id=None),
    "no worktree": lambda box: box.git("worktree", "remove", "--force", str(box.worktree), folder=box.repository),
    "no handoff doc": lambda box: box.files.pop(0),
    "two handoff docs": lambda box: box.files.append({"id": "SECOND", "name": f"{NAME}__handoff"}),
    **{f"no {name}": lambda box, name=name: box.answers.append(fail(is_program(name), error=FileNotFoundError(name))) for name in ("git", "tmux", "nn-gdocs")},
    **{
        f"{name} hangs": lambda box, name=name: box.answers.append(fail(is_program(name), error=subprocess.TimeoutExpired(name, 1)))
        for name in ("git", "tmux", "nn-gdocs")
    },
    "nn-gdocs fails": lambda box: box.answers.append(fail(is_program("nn-gdocs"))),
    "the scratchpad can't be read": lambda box: box.answers.append(fail(lambda command: command[-2:] == ["read", SCRATCHPAD_ID])),
}


@pytest.mark.parametrize("change", CANNOT_CHECK.values(), ids=CANNOT_CHECK)
def test_a_park_that_cannot_check_is_an_error(ready, park, change):
    change(ready)
    code, output = park()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and output["reasons"]
    assert ready.tmux == {NAME}


def test_a_git_fetch_that_a_check_needs_and_that_fails_is_an_error(ready, park):
    merge_and_delete_a_pull_request(ready)
    ready.answers.append(fail(lambda command: command[0] == "git" and "fetch" in command))
    code, output = park()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and ready.started() == []


def test_a_check_that_cannot_be_made_outweighs_one_that_failed(ready, park):
    ready.token.unlink()
    (ready.worktree / "new").write_text("new")
    ready.answers.append(fail(is_program("nn-gdocs")))
    code, output = park()
    assert (code, output["output_state"]) == (2, "error") and ready.started() == []


def test_the_config_and_docs_account_can_be_chosen(ready, park):
    other = ready.folder / "other.json"
    other.write_text(ready.config.read_text())
    ready.config.unlink()
    assert park("--config", str(other), "--docs-account", "agy")[0] == 0
    accounts = {command[2] for command in ready.commands if command[0].endswith("nn-gdocs")}
    assert accounts == {"agy"}


# --- a long handoff doc


def make_handoff_doc_long(box, size=12_001, letter="x"):
    text = box.docs[HANDOFF_ID].strip()
    room = size - len(text.encode()) - len("END")
    width = len(letter.encode())
    box.docs[HANDOFF_ID] = text + "x" * (room % width) + letter * (room // width) + "END"
    assert len(box.docs[HANDOFF_ID].encode()) == size


def assert_warns(output, size):
    [warning] = output["warnings"]
    assert len(warning.splitlines()) == 1 and re.search(rf"\b{size}\b", re.sub(r"(?<=\d),(?=\d)", "", warning))
    assert re.search(r"\bdelete\b", warning, re.IGNORECASE) and re.search(r"\bmove\b", warning, re.IGNORECASE)


def warned_in_the_log(box):
    log = box.park_paths.state_folder / f"{NAME}-park.log"
    return [line for line in log.read_text().splitlines() if "warned:" in line] if log.exists() else []


@pytest.mark.parametrize(("options", "status", "output_state"), [([], "parked", "parking"), (["--hand-off"], "active", "handing_off")])
@pytest.mark.parametrize("letter", ["x", "→"])
def test_a_handoff_doc_of_more_than_12000_bytes_gives_a_warning_and_stops_nothing(ready, park, options, status, output_state, letter):
    set_status(ready, status)
    make_handoff_doc_long(ready, letter=letter)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"], output["reasons"]) == (0, output_state, True, [])
    assert_warns(output, 12_001)
    [line] = warned_in_the_log(ready)
    assert output["warnings"][0] in line and len(helpers(ready)) == 1
    assert re.search(r"\bshorten\b.*?\bend (your|the|this) turn\b", output["next"], re.DOTALL)
    assert not re.search(r"\bend (your|the|this) turn\b.*?\bshorten\b", output["next"], re.DOTALL)


@pytest.mark.parametrize("letter", ["x", "→"])
def test_a_handoff_doc_of_12000_bytes_gives_no_warning(ready, park, letter):
    make_handoff_doc_long(ready, size=12_000, letter=letter)
    code, output = park()
    assert (code, output["warnings"]) == (0, []) and warned_in_the_log(ready) == []


def test_a_dry_run_warns_but_logs_nothing(ready, park):
    make_handoff_doc_long(ready)
    before = state(ready)
    code, output = park("--dry-run")
    assert (code, output["output_state"]) == (0, "parking") and state(ready) == before
    assert_warns(output, 12_001)


def test_an_agent_that_is_not_ready_is_warned_too(ready, park):
    make_handoff_doc_long(ready)
    ready.token.unlink()
    before = state(ready)
    code, output = park()
    assert (code, output["output_state"], len(output["reasons"])) == (1, "not_ready_to_park", 1) and state(ready) == before
    assert_warns(output, 12_001)


@pytest.mark.parametrize(
    "match", [lambda command: command[-2:] == ["read", SCRATCHPAD_ID], lambda command: command[:2] == ["tmux", "new-session"]], ids=["can't check", "no helper"]
)
def test_an_error_gives_no_warning_about_the_handoff_doc(ready, park, match):
    make_handoff_doc_long(ready)
    ready.answers.append(fail(match))
    code, output = park()
    assert (code, output["output_state"], output["warnings"]) == (2, "error", []) and warned_in_the_log(ready) == []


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
    ready.docs[HANDOFF_ID] = ready.docs[HANDOFF_ID].replace("parked", "active")
    code, output = park()
    assert (code, output["output_state"]) == (2, "error") and ready.started() == []


def test_a_park_with_a_bad_quiet_wait_still_ends_a_helper_that_waits(ready, park):
    write_quiet_wait(ready, "null")
    ready.tmux.add(QUIET)
    assert park()[0] == 2 and ready.tmux == {NAME}


def test_a_hand_off_does_not_check_the_quiet_wait(ready, park):
    write_quiet_wait(ready, "600.0")
    ready.docs[HANDOFF_ID] = ready.docs[HANDOFF_ID].replace("parked", "active")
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
def test_a_helper_that_cannot_start_is_an_error_that_changed_nothing(ready, park, failure, earlier_helper):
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


@pytest.mark.parametrize(
    ("options", "status", "configured", "quiet_wait_s"),
    [([], "parked", None, 600), ([], "parked", 0, 0), ([], "parked", 45, 45), (["--hand-off"], "active", 45, 0)],
    ids=["default", "0", "45", "hand-off"],
)
def test_the_helper_gets_what_the_park_was_given(ready, park, monkeypatch, options, status, configured, quiet_wait_s):
    """Runs the command that park gives tmux, up to run_named_agent_park_helper, so that the two halves can't drift apart."""
    set_status(ready, status)
    ready.write_config(park_quiet_wait_s=configured)
    other = ready.folder / "other.json"
    ready.config.rename(other)
    assert park(*options, "--config", str(other), "--docs-account", "agy")[0] == 0
    [command] = ready.started()
    calls = []
    monkeypatch.setattr(named_agent_park, "run_named_agent_park_helper", lambda *arguments, **given: calls.append((arguments, given)) or 0)
    assert main(command[command.index("-m") + 2 :], paths=ready.park_paths, run=ready.run) == 0
    [(arguments, given)] = calls
    assert arguments == (NAME, ACCOUNT) and given["paths"].config == other
    assert (given["hand_off"], given["cursor"], given["docs_account"], given["quiet_wait_s"]) == (bool(options), CURSOR, "agy", quiet_wait_s)


# --- parking again


@pytest.mark.parametrize(("options", "status", "helper"), [([], "parked", QUIET), (["--hand-off"], "active", PARK)])
def test_parking_again_replaces_a_helper_that_still_waits(ready, park, options, status, helper):
    set_status(ready, status)
    ready.tmux.add(QUIET)
    assert park(*options)[0] == 0
    assert ready.tmux == {NAME, helper} and helpers(ready) == [helper]


@pytest.mark.parametrize(("change", "code"), [(lambda box: box.token.unlink(), 1), (lambda box: box.files.pop(0), 2)])
def test_a_refused_second_park_ends_the_first_one_too(ready, park, change, code):
    ready.tmux.add(QUIET)
    change(ready)
    result, output = park()
    assert (result, output["changed"]) == (code, False) and ready.tmux == {NAME}


# --- the helper


@pytest.fixture
def helper(ready):
    """Runs the helper to its end. Returns its exit code and its log lines."""

    def run_helper(*, hand_off=False, quiet_wait_s=0):
        ready.tmux.add(QUIET if quiet_wait_s else PARK)
        ready.renamed_at = ready.killed_at = None

        def watch(command):
            if command[:2] == ["tmux", "rename-session"]:
                assert command[2:] == ["-t", f"={QUIET}", PARK]
                ready.renamed_at = ready.now
            if command[:2] == ["tmux", "kill-session"] and command[-1] == f"={NAME}" and ready.killed_at is None:
                ready.killed_at = ready.now
                assert not ready.record.exists()  # deleted before the session ends

        ready.answers.append(watch)
        lines = []
        code = run_named_agent_park_helper(
            NAME, ACCOUNT, hand_off=hand_off, cursor=CURSOR, docs_account="claude", paths=ready.park_paths, quiet_wait_s=quiet_wait_s, run=ready.run,
            sleep=ready.sleep, log=lines.append,
        )  # fmt: skip
        return code, lines

    return run_helper


def busy(box, start, end, status="busy"):
    box.at(start, lambda: box.change_session(status=status))
    box.at(end, lambda: box.change_session(status="idle"))


def assert_parked(box, result):
    assert result[0] == 0 and NAME not in box.tmux and not box.record.exists() and box.alerts == []
    assert "Status: parked" in box.docs[HANDOFF_ID]


def assert_cancelled(box, result):
    assert result[0] == 0 and box.killed_at is None and NAME in box.tmux and box.record.exists() and box.alerts == []
    assert "Status: active" in box.docs[HANDOFF_ID] and "Status: parked" not in box.docs[HANDOFF_ID]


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
    assert NAME in ready.tmux and ready.record.exists() and "Status: parked" in ready.docs[HANDOFF_ID]
    assert [sender for sender, _ in ready.alerts] == [PARK]


@pytest.mark.parametrize("quiet_wait_s", [30, 600])
def test_a_park_waits_for_quiet_then_20_seconds_more(ready, helper, quiet_wait_s):
    busy(ready, 0, 50)
    assert_parked(ready, helper(quiet_wait_s=quiet_wait_s))
    assert 50 + quiet_wait_s <= ready.renamed_at <= 50 + quiet_wait_s + 5
    assert 20 <= ready.killed_at - ready.renamed_at <= 25


@pytest.mark.parametrize("status", ["busy", "waiting"])
@pytest.mark.parametrize(
    ("start", "end"), [(8, 12), (8, 300), (30, 32), (64, 67)], ids=["soon and short", "soon and long", "in the middle", "in the last quiet second"]
)
def test_a_turn_during_the_quiet_wait_cancels_the_park(ready, helper, status, start, end):
    busy(ready, 0, 5)
    busy(ready, start, end, status)
    assert_cancelled(ready, helper(quiet_wait_s=60))


@pytest.mark.parametrize("after", [0.5, 10, 18.5], ids=["just after the rename", "in the middle", "in the last second"])
def test_a_turn_after_the_rename_cancels_the_park_too(ready, helper, after):
    def on_rename(command):
        if command[:2] == ["tmux", "rename-session"]:
            busy(ready, ready.now + after, ready.now + after + 3)

    busy(ready, 0, 5)
    ready.answers.append(on_rename)
    assert_cancelled(ready, helper(quiet_wait_s=60))
    assert ready.renamed_at is not None


def test_a_cancelled_park_leaves_a_status_that_the_agent_changed_itself(ready, helper):
    busy(ready, 0, 5)
    busy(ready, 30, 40)
    changed = ready.docs[HANDOFF_ID].replace("Status: parked", "Status: active") + "An old note said Status: parked.\n"
    ready.at(20, lambda: ready.docs.update({HANDOFF_ID: changed}))
    code, _ = helper(quiet_wait_s=60)
    assert code == 0 and NAME in ready.tmux and ready.docs[HANDOFF_ID] == changed and ready.alerts == []


def is_edit(command):
    return "edit-replace" in command


@pytest.mark.parametrize(("failures", "code"), [(1, 0), (2, 0), (3, 2)])
def test_a_cancelled_park_tries_the_handoff_doc_three_times_before_it_alerts(ready, helper, failures, code):
    tries = []

    def fail_first(command):
        if is_edit(command):
            tries.append(command)
            if len(tries) <= failures:
                return subprocess.CompletedProcess(command, 2, "", "quota")

    busy(ready, 0, 5)
    busy(ready, 30, 40)
    ready.answers.append(fail_first)
    assert helper(quiet_wait_s=60)[0] == code
    assert len(ready.alerts) == (failures == 3) and NAME in ready.tmux and ready.record.exists()
    assert len(tries) == min(failures + 1, 3)


def test_a_helper_that_cannot_be_renamed_leaves_the_agent_running_and_alerts(ready, helper):
    busy(ready, 0, 5)
    ready.answers.append(fail(lambda command: command[:2] == ["tmux", "rename-session"]))
    assert helper(quiet_wait_s=60)[0] == 2
    assert NAME in ready.tmux and ready.record.exists() and len(ready.alerts) == 1


@pytest.mark.parametrize("quiet_wait_s", [0, 60])
def test_a_session_that_ended_by_itself_is_no_failure(ready, helper, quiet_wait_s):
    ready.at(5, ready.end_session)
    assert_parked(ready, helper(quiet_wait_s=quiet_wait_s))


@pytest.mark.parametrize("hand_off", [False, True])
def test_a_session_that_will_not_end_is_alerted_after_60_seconds_and_nothing_more_is_done(ready, helper, hand_off):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    ready.answers.insert(0, lambda command: subprocess.CompletedProcess(command, 0, "", "") if command == ["tmux", "kill-session", "-t", f"={NAME}"] else None)
    started = ready.now
    code, _ = helper(hand_off=hand_off)
    assert code == 2 and NAME in ready.tmux and ready.started() == [] and len(ready.alerts) == 1
    assert ready.now - started >= 20 + 60


# --- after the session has ended


def test_a_hand_off_starts_a_new_session_that_gets_the_old_transcript(ready, helper):
    busy(ready, 0, 5)
    set_status(ready, "active")
    code, lines = helper(hand_off=True)
    assert code == 0 and lines[-1].endswith("launcher exit 0") and ready.alerts == []
    [command] = ready.started()
    assert command[command.index("-s") + 1] == NAME and str(ready.transcript) in " ".join(command)
    record = json.loads(ready.record.read_text())
    assert record["session_id"] != OLD_ID and record["resumed_at"] is None
    assert "Status: active" in ready.docs[HANDOFF_ID]


def test_a_hand_off_passes_on_the_transcript_of_the_session_that_ran_last(ready, helper):
    """A session's ID can change while it runs, and the session record then names an older one."""
    ready.record.write_text(json.dumps({"session_id": "00000000-0000-4000-8000-000000000000", "resumed_at": None}))
    busy(ready, 0, 5)
    set_status(ready, "active")
    assert helper(hand_off=True)[0] == 0
    [command] = ready.started()
    assert str(ready.transcript) in " ".join(command)


@pytest.mark.parametrize("hand_off", [True, False], ids=["hand-off", "late entry"])
def test_a_restart_that_finds_the_agent_running_again_is_no_failure(ready, helper, hand_off):
    """The resume daemon, for example, started it between the end of its session and the helper's restart."""
    busy(ready, 0, 5)
    set_status(ready, "active" if hand_off else "parked")
    ready.docs[SCRATCHPAD_ID] += "" if hand_off else f"{LATE} b\n"
    before = ready.docs[HANDOFF_ID]
    checks = []

    def start_it_first(command):
        if command == ["tmux", "has-session", "-t", f"={NAME}"] and NAME not in ready.tmux:
            checks.append(command)
            if len(checks) == 2:
                ready.tmux.add(NAME)

    ready.answers.append(start_it_first)
    assert helper(hand_off=hand_off)[0] == 0 and ready.alerts == [] and ready.started() == [] and len(checks) >= 2
    assert ready.docs[HANDOFF_ID] == before


@pytest.mark.parametrize("hand_off", [False, True])
def test_a_restart_that_fails_leaves_the_agent_ended_and_its_handoff_doc_as_it_is_and_alerts(ready, helper, hand_off):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    ready.answers.append(fail(lambda command: command[:2] == ["tmux", "new-session"]))
    set_status(ready, "active" if hand_off else "parked")
    before = ready.docs[HANDOFF_ID]
    assert helper(hand_off=hand_off)[0] == 2 and ready.docs[HANDOFF_ID] == before
    assert NAME not in ready.tmux and [sender for sender, _ in ready.alerts] == [PARK]


@pytest.mark.parametrize("failing", ["new-session", "kill-session"], ids=["the restart fails", "the session won't end"])
@pytest.mark.parametrize("project", ["-worktrees-trial", "it's a project; $HOME", None], ids=["plain path", "path to quote", "no transcript"])
def test_after_a_failed_hand_off_the_alert_gives_a_command_that_starts_the_agent(ready, helper, capsys, failing, project):
    if project:
        ready.transcript = ready.transcript.parent.rename(ready.transcript.parent.with_name(project)) / ready.transcript.name
    else:
        ready.transcript.unlink()
    busy(ready, 0, 5)
    set_status(ready, "active")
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


@pytest.mark.parametrize("arrives", [10, 70])
def test_an_entry_that_arrives_before_the_agent_has_closed_starts_it_again_once(ready, helper, arrives):
    busy(ready, 0, 5)
    ready.at(arrives, lambda: ready.docs.update({SCRATCHPAD_ID: ready.docs[SCRATCHPAD_ID] + f"{LATE} b\n"}))
    code, _ = helper(quiet_wait_s=60)
    assert code == 0 and helpers(ready) == [NAME] and NAME in ready.tmux and ready.alerts == []
    assert str(ready.transcript) not in " ".join(ready.started()[0])  # only a hand-off passes it on


@pytest.mark.parametrize(
    "entry", [None, "[2026-12-08 15:54 PST — agy → other] b\n", "[2026-12-08 15:54 PST — other-park → trial] b\n", "[2026-12-08 15:54 PST — trial → trial] b\n"]
)
def test_without_an_entry_for_it_the_agent_stays_parked(ready, helper, entry):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += entry or ""
    assert_parked(ready, helper())
    assert ready.started() == []


def test_an_entry_that_the_last_turn_handled_does_not_start_the_agent(ready, helper):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    ready.at(4, lambda: ready.docs.update({HANDOFF_ID: ready.docs[HANDOFF_ID].replace(CURSOR, LATE)}))
    assert_parked(ready, helper())
    assert ready.started() == []


@pytest.mark.parametrize("entry_waits", [False, True])
def test_a_handoff_doc_that_has_lost_its_cursor_means_the_cursor_it_held_at_the_park(ready, helper, entry_waits):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n" if entry_waits else ""
    ready.at(4, lambda: ready.docs.update({HANDOFF_ID: ready.docs[HANDOFF_ID].replace(CURSOR, "")}))
    code, _ = helper()
    assert (code, ready.alerts) == (0, []) and helpers(ready) == ([NAME] if entry_waits else [])


def test_the_check_for_late_entries_does_not_ask_whether_the_cursor_is_usable(ready, helper):
    """The last turn wrote a cursor that no entry has and that is newer than the first entry. Every entry then follows it."""
    busy(ready, 0, 5)
    ready.at(4, lambda: ready.docs.update({HANDOFF_ID: ready.docs[HANDOFF_ID].replace(CURSOR, "[2026-12-08 15:59 PST — agy → nobody]")}))
    code, _ = helper()
    assert (code, ready.alerts) == (0, []) and helpers(ready) == [NAME]


# --- a scratchpad that can't be read after a park


FAILURES = {
    "exits 1": subprocess.CompletedProcess([], 1, "", "quota"),
    "prints no JSON": subprocess.CompletedProcess([], 0, "oops", ""),
    "hangs": subprocess.TimeoutExpired("nn-gdocs", 1),
}


@pytest.fixture
def close(ready):
    """Runs the helper of a park, whose first reads of the scratchpad fail. Returns its exit code and the number of those reads."""

    def run_helper(failure, failures):
        reads = []

        def respond(command):
            if command[-2:] == ["read", SCRATCHPAD_ID]:
                reads.append(command)
                if len(reads) <= failures:
                    if isinstance(failure, Exception):
                        raise failure
                    return failure

        busy(ready, 0, 5)
        ready.tmux.add(PARK)
        ready.answers.append(respond)
        code = run_named_agent_park_helper(
            NAME, ACCOUNT, hand_off=False, cursor=CURSOR, docs_account="claude", paths=ready.park_paths, run=ready.run, sleep=ready.sleep, log=lambda line: None
        )
        return code, len(reads)

    return run_helper


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
@pytest.mark.parametrize("entry_waits", [False, True])
def test_after_a_park_one_failed_read_of_the_scratchpad_is_tried_again(ready, close, failure, entry_waits):
    if entry_waits:
        ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    code, reads = close(failure, failures=1)
    assert (code, reads, ready.alerts) == (0, 2, [])
    assert (NAME in ready.tmux) is entry_waits and len(ready.started()) == entry_waits


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
def test_after_a_park_two_failed_reads_are_alerted_once(ready, close, failure):
    code, reads = close(failure, failures=99)
    assert (code, reads) == (2, 2) and [sender for sender, _ in ready.alerts] == [PARK]
    assert NAME not in ready.tmux and ready.started() == []


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
@pytest.mark.parametrize("handled", [False, True], ids=["the entry waits", "the last turn handled the entry"])
def test_after_a_park_one_failed_read_of_the_handoff_doc_is_tried_again(ready, helper, failure, handled):
    failed = []

    def fail_once(command):
        if command[-2:] == ["read", HANDOFF_ID] and NAME not in ready.tmux and not failed:
            failed.append(command)
            if isinstance(failure, Exception):
                raise failure
            return failure

    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    if handled:
        ready.at(4, lambda: ready.docs.update({HANDOFF_ID: ready.docs[HANDOFF_ID].replace(CURSOR, LATE)}))
    ready.answers.append(fail_once)
    code, _ = helper()
    assert failed and (code, ready.alerts) == (0, [])
    assert helpers(ready) == ([] if handled else [NAME]) and (NAME in ready.tmux) is not handled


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


# --- the session list


def assert_end_line(line, reason, session_id=OLD_ID):
    assert datetime.fromisoformat(line["at"]).tzinfo is not None
    assert {**line, "at": None} == {"event": "end", "at": None, "session_id": session_id, "reason": reason}


@pytest.mark.parametrize(("hand_off", "reason"), [(False, "parked"), (True, "handed off")])
@pytest.mark.parametrize("has_notes", [False, True])
def test_the_end_of_a_session_is_listed_just_before_it_ends(ready, helper, hand_off, reason, has_notes):
    """The session record names an older session, and the line must name the one that runs."""
    if has_notes:
        ready.use_session_notes()
    ready.record.write_text(json.dumps({"session_id": "00000000-0000-4000-8000-000000000000", "resumed_at": None}))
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


@pytest.mark.parametrize("case", ["cancelled", "the turn never ends", "the rename fails"])
def test_a_session_that_goes_on_gets_no_end_line(ready, helper, case):
    if case != "the turn never ends":
        busy(ready, 0, 5)
    if case == "cancelled":
        busy(ready, 30, 40)
    if case == "the rename fails":
        ready.answers.append(fail(lambda command: command[:2] == ["tmux", "rename-session"]))
    helper(quiet_wait_s=60)
    assert NAME in ready.tmux and ready.session_list() == []


# --- an agent with session notes


@pytest.fixture
def noted(ready):
    """trial has session notes. Its handoff doc isn't ready for any park, and an entry waits on the scratchpad."""
    ready.use_session_notes()
    ready.docs[HANDOFF_ID] = "Nothing here fits a park.\n" + "x" * 12_001
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    docs = dict(ready.docs)
    yield ready
    assert ready.docs == docs
    assert not [command for command in ready.commands if {HANDOFF_ID, SCRATCHPAD_ID} & set(command)]


DOCS_THAT_DO_NOT_MATTER = {
    "a doc that isn't ready": lambda box: None,
    "no handoff doc": lambda box: box.files.pop(0),
    "two handoff docs": lambda box: box.files.append({"id": "SECOND", "name": f"{NAME}__handoff"}),
    "nn-gdocs fails": lambda box: box.answers.append(fail(is_program("nn-gdocs"))),
    "no nn-gdocs": lambda box: box.answers.append(fail(is_program("nn-gdocs"), error=FileNotFoundError("nn-gdocs"))),
}


@pytest.mark.parametrize(("options", "output_state", "helper_name"), [([], "parking", QUIET), (["--hand-off"], "handing_off", PARK)])
@pytest.mark.parametrize("change", DOCS_THAT_DO_NOT_MATTER.values(), ids=DOCS_THAT_DO_NOT_MATTER)
def test_an_agent_with_notes_parks_whatever_its_docs_say_and_is_asked_for_its_note(noted, park, options, output_state, helper_name, change):
    change(noted)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"], output["warnings"]) == (0, output_state, True, [])
    assert helpers(noted) == [helper_name] and f"tmux kill-session -t ={helper_name}" in output["next"]
    assert re.search(r"\bsession note\b", output["next"], re.IGNORECASE) and re.search(r"\bend (your|the|this) turn\b", output["next"], re.IGNORECASE)
    assert "Status" not in output["next"] and "shorten" not in output["next"]


@pytest.mark.parametrize(
    ("options", "quiet_wait", "helper_name"),
    [([], "600", QUIET), ([], "0", PARK), (["--hand-off"], "600", PARK)],
    ids=["park with a quiet wait", "park without a quiet wait", "hand-off"],
)
def test_an_agent_with_notes_is_told_what_a_further_turn_does(noted, park, options, quiet_wait, helper_name):
    """Only the last message is passed on, so a further turn that ends with "Done" would lose the note."""
    write_quiet_wait(noted, quiet_wait)
    code, output = park(*options)
    assert (code, helpers(noted)) == (0, [helper_name])
    sentences = re.split(r"(?<=[.;:])\s+", output["next"])
    assert any(re.search(r"\bturn\b", said) and re.search(r"\b(whole|entire|full)\b.*\bnote\b", said) and re.search(r"\bagain\b", said) for said in sentences)
    says_that_a_turn_cancels = re.search(r"\bcancels\b|\busually\b", output["next"], re.IGNORECASE)
    assert bool(says_that_a_turn_cancels) == (helper_name == QUIET)


OTHER_CHECKS = ("NAME isn't running", "a helper is closing NAME", "no instructions", "no token", "an untracked file", "an unpushed commit on NAME's branch")


@pytest.mark.parametrize("change", [NOT_READY[case] for case in OTHER_CHECKS], ids=OTHER_CHECKS)
def test_an_agent_with_notes_still_needs_every_other_check(noted, park, change):
    change(noted)
    code, output = park()
    assert (code, output["output_state"], len(output["reasons"])) == (1, "not_ready_to_park", 1) and noted.started() == []


@pytest.mark.parametrize("key", ["folder_id", "scratchpad_id"])
def test_an_agent_with_notes_still_needs_a_usable_config(noted, park, key):
    noted.use_session_notes(**{key: None})
    code, output = park()
    assert (code, output["output_state"]) == (2, "error") and noted.started() == []


def test_a_dry_run_of_an_agent_with_notes_changes_nothing(noted, park):
    before = state(noted)
    code, output = park("--dry-run")
    assert (code, output["output_state"], output["warnings"]) == (0, "parking", []) and state(noted) == before and noted.started() == []


def test_the_helper_of_an_agent_with_notes_gets_no_cursor(noted, park, monkeypatch):
    assert park()[0] == 0
    [command] = noted.started()
    calls = []
    monkeypatch.setattr(named_agent_park, "run_named_agent_park_helper", lambda *arguments, **given: calls.append(given) or 0)
    assert main(command[command.index("-m") + 2 :], paths=noted.park_paths, run=noted.run) == 0
    assert calls[0]["cursor"] == "" and calls[0]["quiet_wait_s"] == 600


@pytest.fixture
def helper_with_notes(noted):
    def run_helper():
        noted.tmux.add(QUIET)
        return run_named_agent_park_helper(
            NAME, ACCOUNT, hand_off=False, cursor="", docs_account="claude", paths=noted.park_paths, quiet_wait_s=60, run=noted.run, sleep=noted.sleep,
            log=lambda line: None,
        )  # fmt: skip

    return run_helper


def test_a_waiting_entry_does_not_start_an_agent_with_notes_again(noted, helper_with_notes):
    busy(noted, 0, 5)
    assert (helper_with_notes(), noted.alerts, noted.started()) == (0, [], []) and NAME not in noted.tmux and not noted.record.exists()


def test_a_cancelled_park_of_an_agent_with_notes_changes_no_doc(noted, helper_with_notes):
    busy(noted, 0, 5)
    busy(noted, 30, 40)
    assert (helper_with_notes(), noted.alerts) == (0, []) and NAME in noted.tmux and noted.record.exists()
    assert not [command for command in noted.commands if is_edit(command)]


@pytest.mark.parametrize("value", [False, "true", 1, None], ids=repr)
def test_any_other_value_of_session_note_leaves_the_checks_of_the_docs(ready, park, value):
    ready.use_session_notes(value)
    set_status(ready, "active")
    assert park()[0] == 1
    ready.docs[HANDOFF_ID] = ready.docs[HANDOFF_ID].replace("Status: active", "Status: parked")
    code, output = park()
    assert code == 0 and "Status to active" in output["next"]


# --- a coder, which always has session notes, and whose session record stays when its context has room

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


USER = {"type": "user", "message": {"role": "user", "content": "Go on."}}
WITH_ROOM, FULL = said(499_999), said(500_000)
API_ERROR = {  # Claude Code writes this entry itself when a request fails
    "type": "assistant",
    "message": {
        "model": "<synthetic>",
        "role": "assistant",
        "content": [{"type": "text", "text": "API Error"}],
        "usage": {"input_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 0},
    },
}


def write_entries(box, *entries, session_id=OLD_ID):
    return box.write_transcript(session_id, text="".join(json.dumps(entry) + "\n" for entry in entries))


@pytest.fixture
def close_session(ready):
    """Runs the helper of an agent whose docs don't matter, to its end. Returns the exit code."""

    def run_helper(*, hand_off=False, quiet_wait_s=0):
        ready.tmux.add(QUIET.replace("trial", ready.name) if quiet_wait_s else f"{ready.name}-park")
        return run_named_agent_park_helper(
            ready.name, ACCOUNT, hand_off=hand_off, cursor="", docs_account="claude", paths=ready.park_paths, quiet_wait_s=quiet_wait_s, run=ready.run,
            sleep=ready.sleep, log=lambda line: None,
        )  # fmt: skip

    return run_helper


def record_after(box):
    return json.loads(box.record.read_text()) if box.record.exists() else None


@CODERS
@pytest.mark.parametrize("quiet_wait_s", [0, 60])
@pytest.mark.parametrize(("entries", "stays"), [([FULL, WITH_ROOM], True), ([WITH_ROOM, FULL], False)], ids=["499,999 tokens", "500,000 tokens"])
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
    ready.record.write_text(json.dumps({"session_id": OLD_ID if ended_by_itself else older, "resumed_at": 10_000}))
    write_entries(ready, FULL, session_id=older)
    write_entries(ready, WITH_ROOM)
    if ended_by_itself:
        ready.end_session()
    else:
        busy(ready, 0, 5)
    assert close_session() == 0 and record_after(ready) == PARKED_RECORD


@A_CODER
def test_a_coders_hand_off_starts_a_new_session_even_with_room(ready, close_session):
    write_entries(ready, WITH_ROOM)
    busy(ready, 0, 5)
    assert (close_session(hand_off=True), ready.alerts) == (0, [])
    record = record_after(ready)
    assert record["session_id"] != OLD_ID and "parked" not in record and ready.session_list()[-1]["resumed"] is False


@A_CODER
def test_a_coders_cancelled_park_leaves_its_record_as_it_was(ready, close_session):
    write_entries(ready, WITH_ROOM)
    before = ready.record.read_text()
    busy(ready, 0, 5)
    busy(ready, 30, 40)
    assert close_session(quiet_wait_s=60) == 0 and ready.name in ready.tmux and ready.record.read_text() == before


@pytest.mark.parametrize("agent_name", [NAME, "trial_coders", "trial_coder_x"])
def test_the_record_of_an_agent_that_is_no_coder_is_deleted_even_with_room(ready, close_session):
    ready.use_session_notes()
    write_entries(ready, said(20_000))
    busy(ready, 0, 5)
    assert close_session() == 0 and record_after(ready) is None


@CODERS
@pytest.mark.parametrize("agents", [{}, None, "session_note false"])
def test_a_coder_parks_with_session_notes_whatever_the_config_says(ready, park, agent_name, agents):
    if agents == "session_note false":
        agents = {agent_name: {"github_account": ACCOUNT, "session_note": False}}
    ready.write_config(agents=agents)
    ready.files.pop(0)  # it has no handoff doc
    code, output = park()
    assert (code, output["output_state"]) == (0, "parking")
    assert re.search(r"\bsession note\b", output["next"], re.IGNORECASE) and "Status" not in output["next"]
