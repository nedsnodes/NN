"""Tests both ned-box commands as a caller runs them: each in its own process, with a temporary HOME and a fake ssh.

No test here may reach the user's Mac or run the real open program, so every run gets a fake ssh, even one that should send nothing.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.identity_and_security.mac_requests import mac_request_from_ned_box_forced_command as forced_command

DOC_ID = "aB3_-" * 8
DOC_URL = f"https://docs.google.com/document/d/{DOC_ID}"
REFUSAL_START = "mac-request-from-ned-box-forced-command: "
LOG_UNDER_HOME = Path(".claude") / "mac-window-opened-for-ned-box.log"


@dataclass(frozen=True)
class Command:
    name: str
    good_argument: str
    request: str
    not_confirmed: str


WAKE = Command("mac_agent_wake", "agy", "wake agy", "not_woken")
OPEN = Command("open_doc_on_mac", DOC_URL, f"open {DOC_ID}", "not_opened")
both_commands = pytest.mark.parametrize("command", [WAKE, OPEN], ids=lambda command: command.name)


class NedBox:
    """A made-up ned-box: its HOME, and a fake ssh that notes the request it was given and then runs a shell script."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.home = folder / "ned-box-home"
        self.requests_file = folder / "requests-sent"
        self.ssh = folder / "fake-ssh"
        config = self.home / ".config" / "nn-agents" / "nn-agents.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"mac_ssh_destination": "login@mac.example"}), encoding="utf-8")
        key = self.home / ".ssh" / "id_ed25519_mac_side_action"
        key.parent.mkdir()
        key.write_text("a made-up key\n", encoding="utf-8")
        self.answer_with("exit 255")

    def answer_with(self, script: str) -> None:
        note_request = f'for last; do :; done\nprintf "%s\\n" "$last" >> {shlex.quote(str(self.requests_file))}'
        self.ssh.write_text(f"#!/bin/sh\n{note_request}\n{script}\n", encoding="utf-8")
        self.ssh.chmod(0o755)

    def requests_sent(self) -> list[str]:
        return self.requests_file.read_text(encoding="utf-8").splitlines() if self.requests_file.exists() else []

    def run(self, command: Command, *arguments: str | bytes, **environment: str) -> tuple[int, dict, str]:
        """Return (exit code, the JSON on stdout, stderr)."""
        result = subprocess.run(
            [sys.executable, "-m", f"nn.identity_and_security.mac_requests.{command.name}", *arguments],
            check=False,
            capture_output=True,
            timeout=60,
            env={"PATH": os.environ["PATH"], "HOME": str(self.home), "NN_MAC_SSH_PROGRAM": str(self.ssh), **environment},
        )
        stderr = result.stderr.decode(errors="replace")
        assert result.stdout, f"exit {result.returncode} and no JSON; stderr: {stderr}"
        return result.returncode, json.loads(result.stdout), stderr


@pytest.fixture
def ned_box(tmp_path: Path) -> NedBox:
    return NedBox(tmp_path)


# Section 1.1: refused only when the forced command itself refused


@both_commands
@pytest.mark.parametrize(
    "script",
    [
        pytest.param("exit 2", id="nothing printed"),
        pytest.param("echo 'sh: 1: Syntax error' >&2; exit 2", id="another program's message"),
        pytest.param(f"echo '{REFUSAL_START}nothing was done'; exit 2", id="the line on stdout"),
        pytest.param(f"echo 'sh: {REFUSAL_START}not found' >&2; exit 2", id="the name later in a line"),
        pytest.param(f"echo '{REFUSAL_START.replace(': ', '.py: ')}not found' >&2; exit 2", id="a longer name"),
        pytest.param(f"echo '{REFUSAL_START.strip()}no space' >&2; exit 2", id="no space after the colon"),
    ],
)
def test_an_exit_2_without_the_forced_commands_own_line_is_not_confirmed(ned_box: NedBox, command: Command, script: str) -> None:
    ned_box.answer_with(script)
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (2, command.not_confirmed)
    assert stderr.startswith(command.name)
    assert ned_box.requests_sent() == [command.request]


@both_commands
def test_a_missing_forced_command_file_is_not_confirmed_and_says_to_tell_nn_leader(ned_box: NedBox, command: Command) -> None:
    ned_box.answer_with(f"exec {shlex.quote(sys.executable)} -I {shlex.quote(str(ned_box.folder / 'no-such-file.py'))}")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (2, command.not_confirmed)
    assert "nn-leader" in " ".join(result["reasons"])


@both_commands
@pytest.mark.parametrize("exit_code", [1, 3, 6, 7, 255])
def test_the_forced_commands_line_with_another_exit_code_is_not_confirmed(ned_box: NedBox, command: Command, exit_code: int) -> None:
    ned_box.answer_with(f"echo '{REFUSAL_START}it failed' >&2; exit {exit_code}")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (2, command.not_confirmed)


@both_commands
@pytest.mark.parametrize("line_before", ["", "echo 'Warning: a line from ssh' >&2; "], ids=["alone", "after another line"])
def test_the_forced_commands_own_refusal_is_refused_with_every_line_it_printed(ned_box: NedBox, command: Command, line_before: str) -> None:
    ned_box.answer_with(f"{line_before}echo '{REFUSAL_START}first line' >&2; echo 'second line' >&2; exit 2")
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (1, "refused")
    reasons = "\n".join(result["reasons"])
    assert "first line" in reasons and "second line" in reasons
    assert stderr.startswith(command.name)


@both_commands
@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param(f"printf '\\377'; echo '{REFUSAL_START}no' >&2; exit 2", "refused", id="refusal, bad stdout"),
        pytest.param(f"printf '{REFUSAL_START}\\377\\n' >&2; exit 2", "refused", id="refusal, bad stderr"),
        pytest.param("printf '\\377\\n' >&2; exit 2", "not confirmed", id="another program's exit 2"),
        pytest.param("printf '\\377\\n' >&2; exit 255", "not confirmed", id="no connection"),
        pytest.param("printf '\\377\\n'", "not confirmed", id="no acknowledgement"),
    ],
)
def test_an_answer_that_is_not_readable_text_keeps_its_state(ned_box: NedBox, command: Command, script: str, expected: str) -> None:
    ned_box.answer_with(script)
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == ((1, "refused") if expected == "refused" else (2, command.not_confirmed))
    assert "Traceback" not in stderr


@both_commands
def test_an_acknowledgement_beside_unreadable_text_still_counts(ned_box: NedBox, command: Command) -> None:
    acknowledgement, done = ("nn-wake-ack agy", "woken") if command is WAKE else (f"nn-open-ack {DOC_ID}", "opened")
    ned_box.answer_with(f"printf '\\377\\n' >&2; echo '{acknowledgement}'")
    code, result, _ = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"]) == (0, done)


def test_a_not_opened_from_a_strange_exit_2_says_to_give_the_user_the_link(ned_box: NedBox) -> None:
    ned_box.answer_with("exit 2")
    _, result, _ = ned_box.run(OPEN, DOC_URL)
    assert "give the user the link" in " ".join(result["reasons"])


def test_the_real_forced_commands_hourly_limit_is_refused_with_its_advice(ned_box: NedBox) -> None:
    mac_home = ned_box.folder / "mac-home"
    log = mac_home / LOG_UNDER_HOME
    log.parent.mkdir(parents=True)
    ten_minutes_ago = (datetime.now(UTC) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    log.write_text(f"{ten_minutes_ago} accepted 'open {DOC_ID}'\n" * 10, encoding="utf-8")
    opened = ned_box.folder / "opened"
    fake_open = ned_box.folder / "fake-open"
    fake_open.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(opened))}\n", encoding="utf-8")
    fake_open.chmod(0o755)
    runner = ned_box.folder / "run_forced_command.py"
    runner.write_text(
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('forced_command', {forced_command.__file__!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(module)\n"
        f"module.OPEN_PROGRAM = {str(fake_open)!r}\n"
        "sys.exit(module.main())\n",
        encoding="utf-8",
    )
    home, python, program = (shlex.quote(str(value)) for value in (mac_home, sys.executable, runner))
    ned_box.answer_with(f'SSH_ORIGINAL_COMMAND="$last" HOME={home} exec {python} -I {program}')

    code, result, _ = ned_box.run(OPEN, DOC_URL)

    assert (code, result["output_state"], opened.exists()) == (1, "refused", False)
    reasons = " ".join(result["reasons"])
    assert REFUSAL_START in reasons and "hour" in reasons and "give the user the link" in reasons


# Section 1.1: any argument gets a result, also one that isn't valid UTF-8


@pytest.mark.parametrize("locale", ["C.UTF-8", "C", "POSIX"])
@pytest.mark.parametrize(
    ("command", "arguments"),
    [
        pytest.param(WAKE, [b"\xff\xfe"], id="wake: only bad bytes"),
        pytest.param(WAKE, [b"agy\xff"], id="wake: a good name and a bad byte"),
        pytest.param(OPEN, [b"\xff\xfe"], id="open: only bad bytes"),
        pytest.param(OPEN, [DOC_URL.encode() + b"\xff"], id="open: a bad byte in the ID"),
        pytest.param(OPEN, [b"\xff" + DOC_URL.encode()], id="open: a bad byte before the link"),
        pytest.param(OPEN, ["--dry-run", DOC_ID.encode() + b"\xff"], id="open: a dry run"),
    ],
)
def test_an_argument_that_is_not_utf_8_is_refused_with_json(ned_box: NedBox, command: Command, arguments: list[str | bytes], locale: str) -> None:
    code, result, stderr = ned_box.run(command, *arguments, LC_ALL=locale)
    assert (code, result["output_state"]) == (1, "refused")
    assert result["reasons"] and {"agent" if command is WAKE else "url", "request"} <= result.keys()
    assert stderr.startswith(command.name) and "Traceback" not in stderr
    assert ned_box.requests_sent() == []


def test_bytes_that_are_not_utf_8_after_the_id_are_dropped_with_the_rest_of_the_link(ned_box: NedBox) -> None:
    ned_box.answer_with(f"echo 'nn-open-ack {DOC_ID}'")
    code, result, _ = ned_box.run(OPEN, f"{DOC_URL}/edit#".encode() + b"\xff")
    assert (code, result["output_state"], result["request"]) == (0, "opened", OPEN.request)
    assert ned_box.requests_sent() == [OPEN.request]


# Section 1.3: mac_ssh_destination is LOGIN@HOST


@both_commands
@pytest.mark.parametrize("destination", ["a@", "@b", "@"])
def test_a_destination_without_a_login_or_a_host_is_an_error_and_sends_nothing(ned_box: NedBox, command: Command, destination: str) -> None:
    config = ned_box.home / ".config" / "nn-agents" / "nn-agents.json"
    config.write_text(json.dumps({"mac_ssh_destination": destination}), encoding="utf-8")
    code, result, stderr = ned_box.run(command, command.good_argument)
    assert (code, result["output_state"], result["request"]) == (2, "error", command.request)
    assert stderr.startswith(command.name)
    assert ned_box.requests_sent() == []
