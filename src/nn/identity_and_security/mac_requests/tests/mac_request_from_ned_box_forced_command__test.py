from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

PROGRAM_PATH = Path(forced_command.__file__)
# The forwarder the Mac's ~/.ssh/authorized_keys names.
OLD_PROGRAM_PATH = PROGRAM_PATH.parents[2] / "mac_requests" / PROGRAM_PATH.name
LOG_UNDER_HOME = Path(".claude") / "mac-window-opened-for-ned-box.log"
WAKE_UNDER_HOME = Path(".local") / "state" / "nn-agents" / "wake"


def _run(
    home: Path, request: str | None, python: str = sys.executable, program: Path = PROGRAM_PATH
) -> tuple[subprocess.CompletedProcess, str, dict[str, str]]:
    """Run the program as sshd would; return (result, request log text, {agent: wake file text})."""
    environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home)}
    if request is not None:
        environment["SSH_ORIGINAL_COMMAND"] = request
    result = subprocess.run([python, "-I", str(program)], check=False, capture_output=True, text=True, env=environment)
    log_path = home / LOG_UNDER_HOME
    wake_directory = home / WAKE_UNDER_HOME
    woken = {path.name: path.read_text() for path in wake_directory.iterdir()} if wake_directory.is_dir() else {}
    return result, log_path.read_text() if log_path.is_file() else "", woken


@pytest.mark.parametrize("agent", forced_command.WAKE_AGENT_NAMES)
def test_a_wake_writes_only_that_agents_file_with_the_utc_time_after_logging_it(tmp_path: Path, agent: str) -> None:
    assert forced_command.wake_agent_name(f"wake {agent}") == agent
    result, log, woken = _run(tmp_path, f"wake {agent}")
    assert result.returncode == forced_command.EXIT_WOKEN, result.stderr
    assert list(woken) == [agent]
    assert result.stdout.splitlines()[-1] == f"{forced_command.WAKE_ACK} {agent}"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z\n", woken[agent])
    assert f" accepted 'wake {agent}'" in log and log.index(" accepted ") < log.index(" woken ")


@pytest.mark.parametrize(
    "request_text",
    [
        None,
        "",
        "wake",
        "wake ",
        "wake agy nn-leader",
        "wake agy ",
        "wake  agy",
        "wake codex",
        "wake ../agy",
        "wake AGY",
        "wake agy\n",
        "wake -agy",
        "wake nn-leader;touch /tmp/x",
        "wake .",
        "open-window tmux attach",
        "open-agent-seat-window merge-lane-2",
        "read-agent-seat-task-lists",
    ],
)
def test_anything_but_an_exact_wake_is_refused_logged_and_writes_nothing(tmp_path: Path, request_text: str | None) -> None:
    result, log, woken = _run(tmp_path, request_text)
    assert (result.returncode, woken) == (forced_command.EXIT_REFUSED, {})
    assert "nothing was done, because" in result.stderr
    assert " refused " in log


def test_the_old_path_answers_as_the_new_one_does(tmp_path: Path) -> None:
    woke, log, woken = _run(tmp_path, "wake agy", program=OLD_PROGRAM_PATH)
    assert (woke.returncode, list(woken)) == (forced_command.EXIT_WOKEN, ["agy"]), woke.stderr
    assert woke.stdout.splitlines()[-1] == f"{forced_command.WAKE_ACK} agy" and " accepted 'wake agy'" in log
    refused, log, _ = _run(tmp_path, "wake codex", program=OLD_PROGRAM_PATH)
    assert refused.returncode == forced_command.EXIT_REFUSED and " refused 'wake codex'" in log


def test_a_wake_file_that_cannot_be_written_has_its_own_exit_status_and_is_logged(tmp_path: Path) -> None:
    (tmp_path / WAKE_UNDER_HOME).parent.mkdir(parents=True)
    (tmp_path / WAKE_UNDER_HOME).write_text("a file where the wake directory belongs")
    result, log, _ = _run(tmp_path, "wake agy")
    assert result.returncode == forced_command.EXIT_WAKE_FAILED
    assert "could not be written" in result.stderr
    assert "wake-failed" in log


def test_a_refusal_that_cannot_be_logged_is_still_refused_and_says_so(tmp_path: Path) -> None:
    (tmp_path / LOG_UNDER_HOME).mkdir(parents=True)
    result, _, woken = _run(tmp_path, "wake codex")
    assert (result.returncode, woken) == (forced_command.EXIT_REFUSED, {})
    assert "could not be added to the request log" in result.stderr
    assert forced_command.WAKE_ACK not in result.stdout


def test_a_wake_that_cannot_be_logged_writes_nothing(tmp_path: Path) -> None:
    (tmp_path / LOG_UNDER_HOME).mkdir(parents=True)
    result, _, woken = _run(tmp_path, "wake agy")
    assert (result.returncode, woken) == (forced_command.EXIT_LOG_UNWRITABLE, {})
    assert "logged first" in result.stderr


def test_an_outcome_line_that_cannot_be_written_still_exits_0_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    original_append = forced_command.append_to_request_log

    def append_then_fail(outcome: str, request: str | None) -> str | None:
        return "disk full" if outcome == "woken" else original_append(outcome, request)

    monkeypatch.setattr(forced_command, "REQUEST_LOG_PATH", tmp_path / LOG_UNDER_HOME)
    monkeypatch.setattr(forced_command, "append_to_request_log", append_then_fail)
    monkeypatch.setattr(forced_command.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "wake agy")
    monkeypatch.setattr(sys, "argv", ["forced_command"])
    assert forced_command.main() == forced_command.EXIT_WOKEN
    assert (tmp_path / WAKE_UNDER_HOME / "agy").is_file()
    assert "was woken, but the outcome could not be added" in capsys.readouterr().err


def test_a_failed_wake_write_leaves_the_old_wake_file_whole_and_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wake_file = tmp_path / WAKE_UNDER_HOME / "agy"
    wake_file.parent.mkdir(parents=True)
    wake_file.write_text("2026-01-01T00:00:00Z\n")

    def replace_fails(source: str, destination: str) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(forced_command, "REQUEST_LOG_PATH", tmp_path / LOG_UNDER_HOME)
    monkeypatch.setattr(forced_command.os, "replace", replace_fails)
    monkeypatch.setattr(forced_command.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "wake agy")
    monkeypatch.setattr(sys, "argv", ["forced_command"])
    assert forced_command.main() == forced_command.EXIT_WAKE_FAILED
    assert wake_file.read_text() == "2026-01-01T00:00:00Z\n"
    assert [path.name for path in wake_file.parent.iterdir()] == ["agy"]
    assert forced_command.WAKE_ACK not in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is needed to fetch a Python 3.9")
@pytest.mark.parametrize("program", [PROGRAM_PATH, OLD_PROGRAM_PATH], ids=["new path", "old path"])
def test_it_runs_under_the_macs_python_3_9(tmp_path: Path, program: Path) -> None:
    python39 = subprocess.run(["uv", "python", "find", "3.9"], check=False, capture_output=True, text=True).stdout.strip()
    if not python39:
        pytest.skip("no Python 3.9 installed (uv python install 3.9)")
    result, _, woken = _run(tmp_path, "wake agy", python=python39, program=program)
    assert result.returncode == 0, result.stderr
    assert list(woken) == ["agy"]
