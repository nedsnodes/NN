"""Tests of the promises in section 3 of agent_systems__contract, through the functions that it names."""

import json
import subprocess

import pytest

from nn.agent_systems.named_agents.named_agent_park import main, run_named_agent_park_helper

NAME, ACCOUNT = "trial", "test-account"
SCRATCHPAD_ID, HANDOFF_ID = "SCRATCHPAD", "HANDOFF"
CURSOR = "[2026-12-08 15:50 PST — agy → trial]"
LATE = "[2026-12-08 15:54 PST — agy → other, trial]"
OLD_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
QUIET, PARK = f"{NAME}-quiet-park", f"{NAME}-park"


@pytest.fixture
def ready(box):
    """trial is ready to park."""
    box.start_session(sessionId=OLD_ID)
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": None}))
    return box


@pytest.fixture
def park(ready, capsys):
    """Runs the command and returns its exit code and its JSON object."""

    def run_main(*options):
        code = main([NAME, ACCOUNT, *options], paths=ready.park_paths, run=ready.run, python="PY")
        return code, json.loads(capsys.readouterr().out)

    return run_main


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
@pytest.mark.parametrize(
    ("options", "status", "output_state", "helper"),
    [([], "parked", "parking", QUIET), (["--hand-off"], "active", "handing_off", PARK)],
    ids=["park", "hand-off"],
)
def test_changed_is_true_when_the_helper_started_or_in_a_dry_run_would_start(ready, park, options, status, output_state, helper, dry_run):
    ready.docs[HANDOFF_ID] = ready.docs[HANDOFF_ID].replace("Status: parked", f"Status: {status}")
    code, output = park(*options, *(["--dry-run"] if dry_run else []))
    assert (code, output["output_state"], output["changed"], output["dry_run"]) == (0, output_state, True, dry_run)
    assert ready.tmux == ({NAME} if dry_run else {NAME, helper})


def write_quiet_wait(box, value):
    """value is JSON text, because null and 600.0 matter."""
    text = json.dumps({**json.loads(box.config.read_text()), "park_quiet_wait_s": "VALUE"})
    box.config.write_text(text.replace('"VALUE"', value))


BAD_QUIET_WAITS = ["-1", "600.0", "0.0", "1.5", "1e3", '"600"', '""', "true", "false", "null", "[]", "{}"]


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real", "dry-run"])
@pytest.mark.parametrize("value", BAD_QUIET_WAITS)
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


@pytest.mark.parametrize("value", BAD_QUIET_WAITS)
def test_a_hand_off_does_not_check_the_quiet_wait(ready, park, value):
    write_quiet_wait(ready, value)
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

        ready.tmux.add(PARK)
        ready.answers.append(respond)
        code = run_named_agent_park_helper(
            NAME,
            ACCOUNT,
            hand_off=False,
            cursor=CURSOR,
            docs_account="claude",
            paths=ready.park_paths,
            run=ready.run,
            sleep=lambda seconds: None,
            log=lambda line: None,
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
