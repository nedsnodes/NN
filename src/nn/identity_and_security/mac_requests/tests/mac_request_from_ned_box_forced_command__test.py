"""Tests the forced command as sshd runs it: in its own process, with a temporary HOME and a fake open (contract, section 1.2)."""

from __future__ import annotations

import os
import re
import resource
import subprocess
import sys
from collections.abc import Callable

import pytest

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command
from nn.identity_and_security.mac_requests.tests.mac_request_fakes__common import (
    DOC_ID,
    DOC_URL,
    FORCED_COMMAND_PATH,
    REFUSAL_START,
    Mac,
    files_under,
    log_time,
)

TIME = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z"
OPEN_REQUEST = f"open {DOC_ID}"


def assert_reason_on_stderr(result: subprocess.CompletedProcess[str]) -> None:
    assert any(line.startswith(REFUSAL_START) for line in result.stderr.splitlines()), result.stderr


def assert_says_the_log_failed(mac: Mac, result: subprocess.CompletedProcess[str]) -> None:
    assert "log" in result.stderr.replace(str(mac.folder), "")  # pytest names the folder after the test, so its path may hold "log"


def test_the_names_that_may_be_woken() -> None:
    assert forced_command.WAKE_AGENT_NAMES == ("agy",)


def test_a_wake_replaces_agys_file_with_the_time_and_acknowledges_it(mac: Mac) -> None:
    result = mac.run("wake agy")
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, "nn-wake-ack agy"), result.stderr
    assert list(mac.wake_files()) == ["agy"]
    assert re.fullmatch(TIME + "\n", mac.wake_files()["agy"])
    assert mac.outcomes() == ["accepted", "woken"]
    assert (mac.open_calls(), mac.launchctl_calls()) == ([], [])


@pytest.mark.parametrize("doc_id", [DOC_ID, "a" * 20, "Z" * 100, "-a" * 10, "0123456789" * 2, "_" * 20])
def test_an_open_runs_open_once_with_exactly_the_promised_arguments(mac: Mac, doc_id: str) -> None:
    result = mac.run(f"open {doc_id}")
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, f"nn-open-ack {doc_id}"), result.stderr
    assert mac.open_calls() == [["-a", "Brave Browser", f"https://docs.google.com/document/d/{doc_id}/edit"]]
    assert mac.outcomes() == ["accepted", "opened"]
    assert mac.wake_files() == {}


BAD_REQUESTS = [
    None,
    "",
    "wake",
    "wake agy ",
    " wake agy",
    "wake  agy",
    "wake agy\n",
    "wake agy nn-leader",
    "wake AGY",
    "wake nn-leader ",
    "wake nn-leader\n",
    "wake  nn-leader",
    "wake NN-LEADER",
    "wake nn-leader agy",
    "open nn-leader",
    "wake codex",
    "wake ../agy",
    "wake agy;touch x",
    "open",
    f"OPEN {DOC_ID}",
    f"open  {DOC_ID}",
    f" open {DOC_ID}",
    f"open {DOC_ID} ",
    f"open {DOC_ID}\n",
    f"open {DOC_ID}\nopen {DOC_ID}",
    f"open {DOC_ID} {DOC_ID}",
    f"open {DOC_ID}/export",
    f"open -a {DOC_ID}",
    f"open {DOC_URL}",
    "open " + "a" * 19,
    "open " + "a" * 101,
    "open " + "٣" * 30,
    DOC_ID,
    "ls",
]


@pytest.mark.parametrize("request_text", BAD_REQUESTS, ids=repr)
def test_anything_else_is_refused_logged_on_one_line_and_does_nothing(mac: Mac, request_text: str | None) -> None:
    result = mac.run(request_text)
    assert (result.returncode, result.stdout) == (2, "")
    assert_reason_on_stderr(result)
    assert (mac.open_calls(), mac.launchctl_calls(), mac.wake_files()) == ([], [], {})
    (line,) = mac.log_lines()
    time, outcome, request = line.split(" ", 2)
    assert re.fullmatch(TIME, time) and (outcome, request) == ("refused", repr(request_text))


@pytest.mark.parametrize("failure", ["exits 1", "is missing", "takes too long"])
def test_an_open_that_fails_exits_7(mac: Mac, failure: str) -> None:
    if failure == "exits 1":
        mac.open_with("echo 'no such application' >&2; exit 1")
    elif failure == "is missing":
        mac.open_program.unlink()
    else:
        mac.open_with("exec sleep 30")
        mac.open_timeout = 0.5
    result = mac.run(OPEN_REQUEST)
    assert (result.returncode, result.stdout) == (7, "")
    assert_reason_on_stderr(result)
    assert mac.outcomes() == ["accepted", "open-failed"]


# The wake file


def test_two_wakes_in_a_row_leave_different_text(mac: Mac) -> None:
    mac.run("wake agy")
    first = mac.wake_files()["agy"]
    mac.run("wake agy")
    assert mac.wake_files()["agy"] != first


def test_the_wake_file_is_replaced_whole_not_written_in_place(mac: Mac) -> None:
    mac.wake_folder.mkdir(parents=True)
    wake_file = mac.wake_folder / "agy"
    wake_file.write_text("the old line\n")
    opened_before = mac.folder / "what a reader that opened the old file sees"
    os.link(wake_file, opened_before)
    assert mac.run("wake agy").returncode == 0
    assert opened_before.read_text() == "the old line\n"
    assert re.fullmatch(TIME + "\n", mac.wake_files()["agy"])


def test_a_wake_that_fails_exits_6_and_keeps_the_old_file_alone(mac: Mac) -> None:
    mac.wake_folder.mkdir(parents=True)
    (mac.wake_folder / "agy").write_text("the old line\n")
    mac.wake_folder.chmod(0o500)
    try:
        result = mac.run("wake agy")
    finally:
        mac.wake_folder.chmod(0o700)
    assert (result.returncode, result.stdout) == (6, "")
    assert_reason_on_stderr(result)
    assert mac.wake_files() == {"agy": "the old line\n"}
    assert mac.outcomes() == ["accepted", "wake-failed"]


def test_a_wake_folder_that_cannot_be_created_exits_6(mac: Mac) -> None:
    mac.wake_folder.parent.mkdir(parents=True)
    mac.wake_folder.write_text("a file where the folder belongs")
    result = mac.run("wake agy")
    assert (result.returncode, result.stdout, mac.outcomes()) == (6, "", ["accepted", "wake-failed"])


# The hourly limit


def log_line(outcome: str, request: str = OPEN_REQUEST, **ago: float) -> str:
    return f"{log_time(**(ago or {'minutes': 10}))} {outcome} {request!r}\n"


def nine() -> str:
    return log_line("accepted") * 9


@pytest.mark.parametrize(
    ("make_log", "opens"),  # a function, so that the times are those of the test and not of its collection
    [
        pytest.param(lambda: nine(), True, id="9 opens"),
        pytest.param(lambda: nine() + log_line("accepted"), False, id="10 opens"),
        pytest.param(lambda: nine() + log_line("accepted") * 3, False, id="12 opens"),
        pytest.param(lambda: nine() + log_line("accepted", minutes=59), False, id="the tenth 59 minutes ago"),
        pytest.param(lambda: nine() + log_line("accepted", minutes=61), True, id="the tenth 61 minutes ago"),
        pytest.param(lambda: log_line("accepted", minutes=61) * 20 + nine(), True, id="many old ones first"),
        pytest.param(lambda: (log_line("accepted") + log_line("open-failed")) * 10, False, id="10 that then failed"),
        pytest.param(lambda: (log_line("accepted") + log_line("opened")) * 9, True, id="9 that opened, each logged twice"),
        pytest.param(lambda: nine() + log_line("refused") * 5, True, id="refused ones"),
        pytest.param(lambda: nine() + log_line("accepted", "wake agy") * 5, True, id="wakes"),
        pytest.param(lambda: nine() + "\nnot a log line\n", True, id="other lines"),
        pytest.param(lambda: nine() + log_line("accepted").replace(" accepted ", "  accepted  "), True, id="two spaces"),
        pytest.param(lambda: nine() + log_line("accepted").replace("'", ""), True, id="no quotes"),
        pytest.param(lambda: nine() + re.sub(r"\S+", "yesterday", log_line("accepted"), count=1), True, id="no time"),
        pytest.param(lambda: nine().encode() + b"\xff\xfe\n", True, id="bytes that aren't text"),
        pytest.param(lambda: nine() + log_line("refused", f"x\n{log_line('accepted')}"), True, id="a refused request that holds an accepted line"),
    ],
)
def test_an_open_is_refused_when_10_were_accepted_in_the_last_hour(mac: Mac, make_log: Callable[[], str | bytes], opens: bool) -> None:
    mac.write_log(make_log())
    result = mac.run(OPEN_REQUEST)
    assert (result.returncode, len(mac.open_calls())) == ((0, 1) if opens else (2, 0)), result.stderr
    if not opens:
        assert_reason_on_stderr(result)
        assert result.stdout == "" and "hour" in result.stderr and "give the user the link" in result.stderr
        assert mac.outcomes()[-1] == "refused"


def test_a_loop_opens_10_docs_and_wakes_still_work(mac: Mac) -> None:
    assert [mac.run(OPEN_REQUEST).returncode for _ in range(12)] == [0] * 10 + [2] * 2
    assert len(mac.open_calls()) == 10
    assert mac.run("wake agy").returncode == 0


# The log


def test_existing_log_lines_are_never_changed(mac: Mac) -> None:
    old = b"an old line\n\xff not text\n" + log_line("accepted", minutes=600).encode()
    mac.write_log(old)
    for request in ("wake agy", "wake codex", OPEN_REQUEST):
        mac.run(request)
    assert mac.log.read_bytes().startswith(old)
    assert len(mac.log.read_bytes().splitlines()) == 3 + 2 + 1 + 2


def test_the_accepted_line_is_written_before_open_runs(mac: Mac) -> None:
    seen = mac.folder / "log-when-open-ran"
    mac.open_with(f"cp '{mac.log}' '{seen}'")
    mac.run(OPEN_REQUEST)
    (line,) = seen.read_text().splitlines()
    assert re.fullmatch(f"{TIME} accepted {OPEN_REQUEST!r}", line)


READ_ONLY, FOLDER_AT_LOG, FILE_AT_FOLDER = "a read-only log", "a folder at the log's path", "a file at its folder's path"


@pytest.mark.parametrize(
    ("in_the_way", "request_text", "exit_code"),
    [
        *((in_the_way, OPEN_REQUEST, 3) for in_the_way in (READ_ONLY, FOLDER_AT_LOG, FILE_AT_FOLDER)),
        *((in_the_way, *case) for in_the_way in (READ_ONLY, FOLDER_AT_LOG, FILE_AT_FOLDER) for case in (("wake agy", 3), ("wake codex", 2))),
    ],
)
def test_a_request_that_cannot_be_logged_does_nothing(mac: Mac, in_the_way: str, request_text: str, exit_code: int) -> None:
    if in_the_way == READ_ONLY:
        mac.write_log("")
        mac.log.chmod(0o400)
    elif in_the_way == FOLDER_AT_LOG:
        mac.log.mkdir(parents=True)
    else:
        mac.log.parent.write_text("")
    result = mac.run(request_text)
    assert (result.returncode, result.stdout) == (exit_code, "")
    assert_reason_on_stderr(result)
    assert (mac.open_calls(), mac.wake_files()) == ([], {})


@pytest.mark.parametrize(("open_exit", "exit_code"), [(0, 0), (1, 7)])
def test_an_open_whose_second_log_line_fails_keeps_its_exit_and_says_so(mac: Mac, open_exit: int, exit_code: int) -> None:
    mac.open_with(f"rm '{mac.log}'; mkdir '{mac.log}'; exit {open_exit}")
    result = mac.run(OPEN_REQUEST)
    assert result.returncode == exit_code
    assert_says_the_log_failed(mac, result)


def test_a_wake_whose_second_log_line_fails_still_exits_0_and_says_so(mac: Mac) -> None:
    accepted_line = log_line("accepted", "wake agy")
    old = "x" * 200 + "\n"
    mac.write_log(old)
    room = len(old) + len(accepted_line)  # the log may grow by the accepted line and no more
    result = mac.run("wake agy", before_start=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (room, room)))
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, "nn-wake-ack agy")
    assert re.fullmatch(TIME + "\n", mac.wake_files()["agy"])
    assert_says_the_log_failed(mac, result)


# What a run changes, and the Mac's own Python


def test_a_run_changes_only_the_wake_file_and_the_log(mac: Mac) -> None:
    for request in ("wake agy", OPEN_REQUEST, "wake codex"):
        mac.run(request)
    files = {path for path, content in files_under(mac.home).items() if content is not None}
    assert files == {".claude/mac-window-opened-for-ned-box.log", ".local/state/nn-agents/wake/agy"}


def test_it_runs_as_a_file_under_python_3_9(mac: Mac) -> None:
    python39 = subprocess.run(["uv", "python", "find", "--no-project", "3.9"], check=False, capture_output=True, text=True).stdout.strip()
    if not python39:
        pytest.skip("no Python 3.9 installed (uv python install 3.9)")
    result = mac.run("wake agy", program=[python39, "-I", str(FORCED_COMMAND_PATH)])
    assert (result.returncode, list(mac.wake_files())) == (0, ["agy"]), result.stderr
    result = mac.run(OPEN_REQUEST, program=mac.program(python39))
    assert (result.returncode, len(mac.open_calls())) == (0, 1), result.stderr


def test_it_runs_as_a_file_under_this_python(mac: Mac) -> None:
    result = mac.run("wake agy", program=[sys.executable, "-I", str(FORCED_COMMAND_PATH)])
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, "nn-wake-ack agy")
