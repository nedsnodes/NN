"""Tests opening nn-leader (contract, sections 4.1 and 4.2): the command on ned-box and the forced command's part, with a fake ssh and a fake launchctl."""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import subprocess
import sys
import time
from itertools import pairwise

import pytest

from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, decide
from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command
from nn.identity_and_security.mac_requests import open_nn_leader_on_mac
from nn.identity_and_security.mac_requests.tests.mac_request_fakes__common import (
    DESTINATION,
    LATER_SECONDS,
    REFUSAL_START,
    Mac,
    NedBox,
    assert_promises_no_retry,
    files_under,
    log_time,
    who_is_to_be_told,
)

NAME = "open_nn_leader_on_mac"
REQUEST = "wake nn-leader"
ACKNOWLEDGEMENT = "nn-leader-open-ack"
SESSION = "session_01MadeUp"


def answer(state: str = "opened", session: str = SESSION, *reasons: str, seconds_ago: float = -30) -> str:
    """A line of the job's. Unless told otherwise, its time is after any request that a test makes, as a real answer's is."""
    return json.dumps(
        {"output_state": state, "bridge_session_id": session, "reasons": list(reasons), "start_tried": state == "opened", "time": log_time(seconds=seconds_ago)}
    )


def prints(*lines: str, exit_code: int = 0) -> str:
    """A script for the fake ssh."""
    return "".join(f"printf '%s\\n' {shlex.quote(line)}\n" for line in lines) + f"exit {exit_code}"


# The forced command


@pytest.mark.parametrize("after", [0, LATER_SECONDS], ids=["at once", "later"])
@pytest.mark.parametrize(("state", "outcome"), [("opened", "opened"), ("already_open", "already-open")])
def test_the_forced_command_starts_the_job_once_and_passes_its_answer_on(mac: Mac, state: str, outcome: str, after: float) -> None:
    line = answer(state)
    mac.answer_leader(line, after)
    result = mac.run(REQUEST)
    assert result.returncode == 0, result.stderr
    *_, given, last = result.stdout.splitlines()
    assert (json.loads(given), last) == (json.loads(line), ACKNOWLEDGEMENT)
    assert mac.launchctl_calls() == [["kickstart", f"gui/{os.getuid()}/com.nedsnodes.nn-leader-open"]]
    assert mac.outcomes() == ["accepted", outcome]
    assert [log_line.split(" ", 2)[2] for log_line in mac.log_lines()] == [repr(REQUEST)] * 2
    assert mac.open_calls() == []


def test_only_an_answer_added_after_the_request_counts(mac: Mac) -> None:
    mac.leader_answers.parent.mkdir(parents=True)
    old = answer(session="session_OLD", seconds_ago=60) + "\n"
    mac.leader_answers.write_text(old)
    new = answer("already_open")
    mac.answer_leader(new, after=LATER_SECONDS)
    result = mac.run(REQUEST)
    assert json.loads(result.stdout.splitlines()[-2])["bridge_session_id"] == SESSION
    assert mac.leader_answers.read_text() == f"{old}{new}\n"


def test_an_answer_that_is_written_in_two_parts_is_read_whole(mac: Mac) -> None:
    line, file = answer(), shlex.quote(str(mac.leader_answers))
    mac.leader_answers.parent.mkdir(parents=True)
    mac.launchctl_with(
        f"(printf '%s' {shlex.quote(line[:30])} >> {file}; sleep {LATER_SECONDS}; printf '%s\\n' {shlex.quote(line[30:])} >> {file}) >/dev/null 2>&1 &"
    )
    result = mac.run(REQUEST)
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, ACKNOWLEDGEMENT), result.stderr
    assert json.loads(result.stdout.splitlines()[-2]) == json.loads(line)


DAMAGED = {
    "cut off": answer()[:-9].encode(),
    "not text": b"\xff\xfe",
    "a list": b"[]",
    "no time": b'{"output_state": "opened", "bridge_session_id": "", "reasons": [], "start_tried": true}',
}


def add_damaged_line(mac: Mac, damage: str) -> str:
    """A script for the fake launchctl that adds the damaged line to the job's answers."""
    line = mac.folder / "damaged-line"
    line.write_bytes(DAMAGED[damage] + b"\n")
    mac.leader_answers.parent.mkdir(parents=True)
    return f"cat {shlex.quote(str(line))} >> {shlex.quote(str(mac.leader_answers))}"


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_damaged_last_line_is_no_answer(mac: Mac, damage: str) -> None:
    mac.leader_timeout = 2 * LATER_SECONDS
    mac.launchctl_with(add_damaged_line(mac, damage))
    result = mac.run(REQUEST)
    assert (result.returncode, result.stdout) == (8, "")
    assert any(line.startswith(REFUSAL_START) for line in result.stderr.splitlines())
    assert mac.outcomes() == ["accepted", "open-failed"]


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_good_answer_after_a_damaged_line_counts(mac: Mac, damage: str) -> None:
    line, file = answer("already_open"), shlex.quote(str(mac.leader_answers))
    mac.launchctl_with(f"{add_damaged_line(mac, damage)}\n(sleep {LATER_SECONDS}; printf '%s\\n' {shlex.quote(line)} >> {file}) >/dev/null 2>&1 &")
    result = mac.run(REQUEST)
    assert (result.returncode, result.stdout.splitlines()[-1:]) == (0, [ACKNOWLEDGEMENT]), result.stderr
    assert json.loads(result.stdout.splitlines()[-2]) == json.loads(line)


@pytest.mark.parametrize("failure", ["not_opened", "no answer", "only an old answer", "launchctl exits 1", "launchctl is missing"])
def test_a_leader_that_was_not_opened_exits_8(mac: Mac, failure: str) -> None:
    if "answer" in failure:
        mac.leader_timeout = 2 * LATER_SECONDS
    if failure == "not_opened":
        mac.answer_leader(answer("not_opened", "", "a reason from the job"))
    elif failure == "only an old answer":
        mac.leader_answers.parent.mkdir(parents=True)
        mac.leader_answers.write_text(answer(seconds_ago=60) + "\n")
    elif failure == "launchctl exits 1":
        mac.launchctl_with("echo 'no such job' >&2; exit 1")
    elif failure == "launchctl is missing":
        mac.launchctl_program.unlink()
    result = mac.run(REQUEST)
    assert (result.returncode, result.stdout) == (8, "")
    assert any(line.startswith(REFUSAL_START) for line in result.stderr.splitlines())
    assert failure != "not_opened" or "a reason from the job" in result.stderr
    assert mac.outcomes() == ["accepted", "open-failed"]
    assert len(mac.launchctl_calls()) == (0 if failure == "launchctl is missing" else 1)


def test_a_launchctl_that_takes_too_long_is_a_failure_even_with_an_answer(mac: Mac) -> None:
    mac.open_timeout = 1.0  # launchctl's limit too
    mac.leader_answers.parent.mkdir(parents=True)
    mac.launchctl_with(f"printf '%s\\n' {shlex.quote(answer())} >> {shlex.quote(str(mac.leader_answers))}\nexec sleep 20")
    started = time.monotonic()
    result = mac.run(REQUEST)
    assert time.monotonic() - started < 15
    assert (result.returncode, result.stdout) == (8, "")
    assert any(line.startswith(REFUSAL_START) for line in result.stderr.splitlines())
    assert mac.outcomes() == ["accepted", "open-failed"]
    assert len(mac.launchctl_calls()) == 1


def test_the_accepted_line_is_written_before_launchctl_runs(mac: Mac) -> None:
    seen = mac.folder / "log-when-launchctl-ran"
    mac.launchctl_with(f"cp '{mac.log}' '{seen}'; exit 1")
    mac.run(REQUEST)
    (line,) = seen.read_text().splitlines()
    assert line.endswith(f" accepted {REQUEST!r}")


def test_a_request_for_the_leader_that_cannot_be_logged_starts_nothing(mac: Mac) -> None:
    mac.write_log("")
    mac.log.chmod(0o400)
    result = mac.run(REQUEST)
    assert (result.returncode, result.stdout, mac.launchctl_calls()) == (3, "", [])


@pytest.mark.parametrize(("opens", "exit_code"), [(True, 0), (False, 8)])
def test_a_second_log_line_that_fails_keeps_the_exit_and_is_reported(mac: Mac, opens: bool, exit_code: int) -> None:
    mac.leader_answers.parent.mkdir(parents=True)
    then = f"printf '%s\\n' {shlex.quote(answer())} >> {shlex.quote(str(mac.leader_answers))}" if opens else "exit 1"
    mac.launchctl_with(f"rm '{mac.log}'; mkdir '{mac.log}'; {then}")
    result = mac.run(REQUEST)
    assert result.returncode == exit_code
    assert "log" in result.stderr.replace(str(mac.folder), "")  # pytest names the folder after the test


def test_the_leader_opens_when_the_log_can_be_added_to_but_not_read(mac: Mac) -> None:
    mac.write_log("")
    mac.log.chmod(0o200)
    mac.answer_leader(answer())
    result = mac.run(REQUEST)
    mac.log.chmod(0o600)
    assert (result.returncode, mac.outcomes()) == (0, ["accepted", "opened"]), result.stderr


def test_the_forced_command_writes_nothing_but_the_log(mac: Mac) -> None:
    mac.launchctl_with("exit 1")
    mac.run(REQUEST)
    assert [path for path, content in files_under(mac.home).items() if content is not None] == [".claude/mac-window-opened-for-ned-box.log"]


def test_the_leaders_part_runs_under_python_3_9(mac: Mac) -> None:
    python39 = subprocess.run(["uv", "python", "find", "--no-project", "3.9"], check=False, capture_output=True, text=True).stdout.strip()
    if not python39:
        pytest.skip("no Python 3.9 installed (uv python install 3.9)")
    mac.answer_leader(answer(), after=LATER_SECONDS)
    result = mac.run(REQUEST, program=mac.program(python39))
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, ACKNOWLEDGEMENT), result.stderr


# The command on ned-box


def run_raw(ned_box: NedBox, *arguments: str, change: str = "", **environment: str) -> subprocess.CompletedProcess[bytes]:
    module = f"nn.identity_and_security.mac_requests.{NAME}"
    start = ["-m", module]
    if change:
        imports = f"import sys\nfrom nn.identity_and_security.mac_requests import mac_request_send__common, {NAME}"
        start = ["-c", f"{imports}\n{change}\nsys.exit({NAME}.main())"]
    return subprocess.run(
        [sys.executable, *start, *arguments], check=False, capture_output=True, timeout=60, env=ned_box.environment(**environment), input=b"not for ssh\n"
    )


def run(ned_box: NedBox, *arguments: str, **options) -> dict:
    """The JSON, once it, the exit code and stderr are found to agree."""
    result = run_raw(ned_box, *arguments, **options)
    stderr = result.stderr.decode(errors="replace")
    assert result.stdout, stderr
    given = json.loads(result.stdout)
    state = given["output_state"]
    assert result.returncode == {"opened": 0, "already_open": 0, "refused": 1, "not_opened": 2, "error": 2}[state]
    assert isinstance(given["bridge_session_id"], str)
    assert all(isinstance(reason, str) for reason in given["reasons"])
    assert_promises_no_retry(given["reasons"])
    if state not in ("opened", "already_open"):
        assert given["reasons"] and given["bridge_session_id"] == ""
        assert stderr.startswith(NAME) and "Traceback" not in stderr
        assert who_is_to_be_told(" ".join(given["reasons"])) == []
    if state in ("opened", "already_open") or given.get("dry_run"):
        assert "warnings" not in given and "retries" not in stderr + " ".join(given["reasons"])
    else:
        (warning,) = given["warnings"]
        assert warning not in " ".join(given["reasons"])
        for text in (warning, stderr):
            assert "retries" in text and "user" in text  # nothing retries it, and when to tell the user
    return given


@pytest.mark.parametrize("session", [SESSION, ""], ids=["with a session", "without one"])
@pytest.mark.parametrize("state", ["opened", "already_open"])
def test_an_open_leader_is_reported_with_its_session(ned_box: NedBox, state: str, session: str) -> None:
    ned_box.answer_with(prints(answer(state, session), ACKNOWLEDGEMENT))
    result = run(ned_box)
    assert (result["output_state"], result["bridge_session_id"], result["request"]) == (state, session, REQUEST)
    assert ned_box.requests_sent() == [REQUEST]


def test_the_first_line_that_starts_with_a_brace_is_the_answer_and_the_acknowledgement_may_stand_anywhere(ned_box: NedBox) -> None:
    ned_box.answer_with(prints("a line of text", ACKNOWLEDGEMENT, answer("already_open"), answer("opened", "session_LATER"), "last"))
    result = run(ned_box)
    assert (result["output_state"], result["bridge_session_id"]) == ("already_open", SESSION)


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("exit 0", id="nothing printed"),
        pytest.param(r"printf '\377\376\n'", id="not text"),
        pytest.param(prints(answer()), id="no acknowledgement"),
        pytest.param(prints(answer("not_opened", "", "why"), ACKNOWLEDGEMENT), id="not_opened with an acknowledgement"),
        pytest.param(prints(answer(), f"got {ACKNOWLEDGEMENT}"), id="after other text on its line"),
        pytest.param(f"echo {ACKNOWLEDGEMENT} >&2; {prints(answer())}", id="an acknowledgement on stderr"),
        pytest.param(prints(answer(), ACKNOWLEDGEMENT + "x"), id="a longer acknowledgement"),
        pytest.param(prints(answer(), ACKNOWLEDGEMENT, exit_code=8), id="exit 8"),
        pytest.param(prints(answer(), ACKNOWLEDGEMENT, exit_code=255), id="the connection failed"),
        pytest.param(f"{prints(answer(), ACKNOWLEDGEMENT).removesuffix('exit 0')}kill -9 $$", id="ssh is killed"),
        pytest.param("echo 'login@mac.example: Permission denied (publickey).' >&2; exit 255", id="the key is refused"),
        pytest.param("echo 'sh: not found' >&2; exit 2", id="another program's exit 2"),
    ],
)
def test_anything_less_is_not_confirmed_and_not_tried_again(ned_box: NedBox, script: str) -> None:
    ned_box.answer_with(script)
    result = run(ned_box)
    assert (result["output_state"], result["request"]) == ("not_opened", REQUEST)
    assert ned_box.requests_sent() == [REQUEST]


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_byte_that_is_not_text_beside_the_answer_does_not_change_the_result(ned_box: NedBox, stream: str) -> None:
    ned_box.answer_with(rf"printf '\377\n' >&{1 if stream == 'stdout' else 2}" + "\n" + prints(answer(), ACKNOWLEDGEMENT))
    result = run(ned_box)
    assert (result["output_state"], result["bridge_session_id"]) == ("opened", SESSION)


@pytest.mark.parametrize(("exit_code", "state"), [(2, "refused"), (8, "not_opened")])
def test_a_refusal_or_failure_on_the_mac_is_reported_with_every_line_it_printed(ned_box: NedBox, exit_code: int, state: str) -> None:
    ned_box.answer_with(f"echo '{REFUSAL_START}first line' >&2; echo 'second line' >&2; echo 'on stdout'; exit {exit_code}")
    result = run(ned_box)
    assert result["output_state"] == state
    reasons = "\n".join(result["reasons"])
    assert all(line in reasons for line in ("first line", "second line", "on stdout"))


@pytest.mark.parametrize("state", ["opened", "already_open"])
def test_the_request_goes_to_the_forced_command_and_the_answer_comes_back(ned_box: NedBox, mac: Mac, state: str) -> None:
    mac.answer_leader(answer(state))
    ned_box.answer_from(mac)
    result = run(ned_box)
    assert (result["output_state"], result["bridge_session_id"]) == (state, SESSION)
    assert len(mac.launchctl_calls()) == 1


def test_the_jobs_reasons_come_back(ned_box: NedBox, mac: Mac) -> None:
    mac.answer_leader(answer("not_opened", "", "a reason from the job", "another of its reasons"))
    ned_box.answer_from(mac)
    result = run(ned_box)
    assert result["output_state"] == "not_opened"
    reasons = " ".join(result["reasons"])
    assert "a reason from the job" in reasons and "another of its reasons" in reasons


def test_the_reasons_are_the_jobs_and_then_what_the_forced_command_says_of_its_log(ned_box: NedBox, mac: Mac) -> None:
    mac.leader_answers.parent.mkdir(parents=True)
    line = answer("opened", SESSION, "first reason", "second reason")
    mac.launchctl_with(f"rm '{mac.log}'; mkdir '{mac.log}'; printf '%s\\n' {shlex.quote(line)} >> {shlex.quote(str(mac.leader_answers))}")
    ned_box.answer_from(mac)
    result = run(ned_box)
    assert (result["output_state"], result["reasons"][:2]) == ("opened", ["first reason", "second reason"])
    assert "log" in " ".join(result["reasons"][2:]).replace(str(mac.folder), "")


@pytest.mark.parametrize("bad", ["no config", "bad config", "no key", "impossible destination"])
def test_a_bad_setup_is_an_error_and_sends_nothing(ned_box: NedBox, bad: str) -> None:
    if bad == "no config":
        ned_box.config.unlink()
    elif bad == "bad config":
        ned_box.config.write_text(json.dumps({"mac_ssh_destination": "-oProxyCommand=x@y"}))
    elif bad == "no key":
        ned_box.key.unlink()
    else:
        ned_box.config.write_text(json.dumps({"mac_ssh_destination": "login@mac\0"}))
    assert run(ned_box)["output_state"] == "error"
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize("arguments", [["nn-leader"], [""], ["--dry-run", "x"], ["--dry-run", "--dry-run"], ["--fresh"], ["--help", "x"]], ids=repr)
def test_any_other_argument_prints_the_usage_and_sends_nothing(ned_box: NedBox, arguments: list[str]) -> None:
    result = run_raw(ned_box, *arguments)
    assert (result.returncode, result.stdout) == (2, b"")
    assert "usage" in result.stderr.decode().lower()
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize("option", ["--help", "-h"])
def test_help_sends_nothing(ned_box: NedBox, option: str) -> None:
    result = run_raw(ned_box, option)
    assert result.returncode == 0 and NAME in result.stdout.decode()
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize(("arguments", "expected"), [(["--help"], 0), (["x"], 2)])
def test_main_returns_the_exit_code(ned_box: NedBox, monkeypatch: pytest.MonkeyPatch, arguments: list[str], expected: int) -> None:
    monkeypatch.setenv("NN_MAC_SSH_PROGRAM", str(ned_box.ssh))
    out, err = io.StringIO(), io.StringIO()
    assert open_nn_leader_on_mac.main(arguments, out=out, err=err) == expected
    assert (bool(out.getvalue()), bool(err.getvalue())) == (expected == 0, expected == 2)


def test_ssh_gets_the_promised_arguments_and_no_input(ned_box: NedBox) -> None:
    run(ned_box)
    arguments = ned_box.ssh_arguments_file.read_text(encoding="utf-8").splitlines()
    assert arguments[-3:] == ["--", DESTINATION, REQUEST]
    for pair in [("-F", "none"), ("-i", str(ned_box.key)), ("-o", "IdentitiesOnly=yes"), ("-o", "BatchMode=yes")]:
        assert pair in list(pairwise(arguments))
    assert ned_box.ssh_stdin_file.read_bytes() == b""


def test_no_answer_within_the_time_limit_is_not_confirmed(ned_box: NedBox) -> None:
    ned_box.answer_with("exec sleep 30")
    started = time.monotonic()
    assert run(ned_box, change=f"{NAME}.TIMEOUT_SECONDS = 0.1")["output_state"] == "not_opened"
    assert time.monotonic() - started < 20


def test_the_time_limit_of_open_doc_on_mac_does_not_apply(ned_box: NedBox) -> None:
    ned_box.answer_with("sleep 0.5\n" + prints(answer(), ACKNOWLEDGEMENT))
    assert run(ned_box, change="mac_request_send__common.SSH_TIMEOUT_SECONDS = 0.1")["output_state"] == "opened"


def test_each_end_waits_longer_than_the_one_behind_it() -> None:
    assert (open_nn_leader_on_mac.TIMEOUT_SECONDS, forced_command.OPEN_NN_LEADER_TIMEOUT_SECONDS) == (138.0, 125)


def test_a_dry_run_checks_everything_but_ssh_and_sends_nothing(ned_box: NedBox) -> None:
    for environment in ({}, {"NN_MAC_SSH_PROGRAM": str(ned_box.folder / "no-such-ssh")}):
        result = run(ned_box, "--dry-run", **environment)
        assert (result["output_state"], result["dry_run"], result["changed"], result["bridge_session_id"]) == ("opened", True, True, "")
        (planned,) = result["planned_actions"]
        assert REQUEST in planned
    assert ned_box.requests_sent() == []


@pytest.mark.parametrize("missing", ["config", "key"])
def test_a_dry_run_that_could_not_be_sent_plans_nothing(ned_box: NedBox, missing: str) -> None:
    getattr(ned_box, missing).unlink()
    result = run(ned_box, "--dry-run")
    assert (result["output_state"], result["dry_run"], result["changed"], result["planned_actions"]) == ("error", True, False, [])
    assert ned_box.requests_sent() == []


def test_a_missing_ssh_program_is_not_confirmed(ned_box: NedBox) -> None:
    assert run(ned_box, NN_MAC_SSH_PROGRAM=str(ned_box.folder / "no-such-ssh"))["output_state"] == "not_opened"


def test_an_unknown_host_key_says_to_compare_its_fingerprint(ned_box: NedBox) -> None:
    ned_box.answer_with("echo 'Host key verification failed.' >&2; exit 255")
    assert re.search("fingerprint", " ".join(run(ned_box)["reasons"]))


def test_a_message_that_the_hook_denies_carries_only_the_hooks_own_advice(ned_box: NedBox) -> None:
    """Both programs together: the hook on SendMessage runs this command, whose ssh key the Mac refuses."""
    ned_box.answer_with("echo 'login@mac.example: Permission denied (publickey).' >&2; exit 255")
    answers = []

    def run_the_command(command: list[str], **options) -> subprocess.CompletedProcess[str]:
        assert [str(part) for part in command[1:]] == ["-m", f"nn.identity_and_security.mac_requests.{NAME}"]
        result = run_raw(ned_box)  # with the fake ssh, which the hook can't pass
        answers.append(json.loads(result.stdout))
        return subprocess.CompletedProcess(command, result.returncode, result.stdout.decode(), result.stderr.decode())

    event = {"tool_name": "SendMessage", "tool_input": {"to": "nn-leader", "message": "hi"}, "permission_mode": "default", "cwd": "/w/a_sender"}
    paths = WakePaths(config=ned_box.config, requests=ned_box.folder / "requests", sessions=ned_box.folder / "sessions")
    decision = decide(event, paths, run_the_command, platform="linux")
    (given,) = answers
    assert decision["permissionDecision"] == "deny"
    denial = decision["permissionDecisionReason"]
    assert all(reason in denial for reason in given["reasons"])
    assert set(who_is_to_be_told(denial)) == {"coordination_manager"}
    assert given["warnings"][0] not in denial


def test_a_run_changes_nothing_in_ned_boxs_home(ned_box: NedBox) -> None:
    before = ned_box.files_but_the_run_log()
    for script in (prints(answer(), ACKNOWLEDGEMENT), "exit 255"):
        ned_box.answer_with(script)
        run(ned_box)
    assert ned_box.files_but_the_run_log() == before
