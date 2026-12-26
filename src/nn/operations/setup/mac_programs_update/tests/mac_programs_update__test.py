from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from nn.operations.setup.mac_programs_update.mac_programs_update import CODEX_CHECK_TEST, REPO, SEND, STEPS, run_mac_programs_update_cli


class Mac:
    def __init__(self) -> None:
        self.failures: dict[str, int | Exception] = {}  # step name to its exit code or error
        self.send_exit = 0
        self.ran: list[str] = []
        self.sent: list[str] = []

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess:
        if command == SEND:
            self.sent.append(options["input"])
            return subprocess.CompletedProcess(command, self.send_exit, "", "no route to host")
        name = next(name for name, step in STEPS.items() if step == command)
        self.ran.append(name)
        failure = self.failures.get(name, 0)
        if isinstance(failure, Exception):
            raise failure
        return subprocess.CompletedProcess(command, failure, "", f"{name} went wrong")


def update(mac: Mac, capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, Any]]:
    code = run_mac_programs_update_cli([], mac.run)
    return code, json.loads(capsys.readouterr().out)


def test_nothing_is_sent_when_every_step_succeeds(capsys: pytest.CaptureFixture[str]) -> None:
    mac = Mac()
    assert update(mac, capsys) == (0, {"output_state": "current"})
    assert (mac.ran, mac.sent) == (list(STEPS), [])


def test_every_step_runs_and_one_message_names_the_failed_ones(capsys: pytest.CaptureFixture[str]) -> None:
    mac = Mac()
    mac.failures = {"codex update": 2, "claude update": subprocess.TimeoutExpired("claude", 900)}
    code, result = update(mac, capsys)
    assert (code, result["output_state"], list(result["failed_steps"])) == (1, "steps_failed", ["codex update", "claude update"])
    assert mac.ran == list(STEPS)
    assert len(mac.sent) == 1
    assert "2 of 3 steps failed on the Mac: codex update, claude update." in mac.sent[0]
    assert "codex update went wrong" in mac.sent[0]
    assert "python -m nn.operations.setup.mac_programs_update" in mac.sent[0]


def test_a_message_that_cannot_be_sent_is_an_error_that_keeps_the_failures(capsys: pytest.CaptureFixture[str]) -> None:
    mac = Mac()
    mac.failures, mac.send_exit = {"codex update": 2}, 255
    code, result = update(mac, capsys)
    assert (code, result["output_state"], list(result["failed_steps"])) == (2, "error", ["codex update"])
    assert "no route to host" in result["reasons"][0]


def test_the_codex_test_that_it_runs_exists() -> None:
    assert (REPO / CODEX_CHECK_TEST).is_file()
