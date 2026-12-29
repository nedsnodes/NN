"""ned_box_answer_check: the user hears of a real outage once, and of nothing when it is the Mac that slept, moved or lost its network."""

from __future__ import annotations

import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.ned_box_answer_check.ned_box_answer_check import run_ned_box_answer_check_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

ANSWERS = (0, "")
NO_ANSWER = (255, "ssh: connect to host ned-box port 22: Operation timed out")
HOME_ROUTER, OTHER_ROUTER = "a4:2b:b0:11:22:33", "0:1c:42:0:0:18"
SshResult = tuple[int, str] | Exception


class Mac:
    """The Mac at home, with fakes for ssh, route, arp and osascript. ned-box has just answered."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.capsys = folder, capsys
        self.memory = folder / ".local/state/nn-agents/ned-box-answer-check.json"
        self.now = datetime(2026, 12, 28, 16, 0, tzinfo=UTC)
        self.ssh: SshResult = ANSWERS
        self.router: str | None = HOME_ROUTER  # None: no network
        self.alerts: list[str] = []
        self.alert_failure: int | Exception = 0  # the exit code of osascript, or why it gives none
        self.somebody_clicks = True
        assert self.look() == "answers"

    def run(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        program = Path(command[0]).name
        if program == "ssh":
            assert command[-2:] == ["ned-box", "true"]
            if isinstance(self.ssh, Exception):
                raise self.ssh
            return subprocess.CompletedProcess(command, self.ssh[0], "", self.ssh[1])
        if program == "route":
            if self.router is None:
                return subprocess.CompletedProcess(command, 1, "", "route: writing to routing socket: not in table")
            return subprocess.CompletedProcess(command, 0, "   route to: default\ndestination: default\n    gateway: 192.168.1.1\n  interface: en0\n", "")
        if program == "arp":
            return subprocess.CompletedProcess(command, 0, f"? (192.168.1.1) at {self.router} on en0 ifscope [ethernet]\n", "")
        assert program == "osascript", command
        if isinstance(self.alert_failure, Exception):
            raise self.alert_failure
        if self.alert_failure:
            return subprocess.CompletedProcess(command, self.alert_failure, "", "it failed")
        self.alerts.append(" ".join(command))
        said = "button returned:OK, gave up:false\n" if self.somebody_clicks else "button returned:, gave up:true\n"
        return subprocess.CompletedProcess(command, 0, said, "")

    def check(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        code = run_ned_box_answer_check_cli(list(arguments), home=self.home, now=self.now, run=self.run)
        return code, read_command_output("ned_box_answer_check", code, *self.capsys.readouterr())

    def look(self, minutes: float = 0) -> str:
        """Look again after so many minutes. An alert is shown exactly when the output says so."""
        self.now += timedelta(minutes=minutes)
        shown = len(self.alerts)
        code, output = self.check()
        assert code == 0 and len(self.alerts) - shown == (output["output_state"] == "told")
        state: str = output["output_state"]
        return state

    def looks(self, count: int) -> list[str]:
        """What the next looks say, five minutes apart."""
        return [self.look(5) for _ in range(count)]


NEW_OUTAGE = ["no_answer_yet"] * 3 + ["told", "told_before"]  # the looks after 0, 5, 10, 15 and 20 minutes without an answer


@pytest.fixture
def mac(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Mac:
    return Mac(tmp_path, capsys)


@pytest.mark.parametrize(
    "ssh",
    [NO_ANSWER, (255, "ssh: connect to host ned-box port 22: Connection refused"), subprocess.TimeoutExpired("ssh", 30)],
    ids=["no route", "refused", "hangs"],
)
def test_each_outage_is_told_once_after_15_minutes(mac: Mac, ssh: SshResult) -> None:
    mac.ssh = ssh
    assert mac.looks(5) == NEW_OUTAGE
    mac.ssh = ANSWERS
    assert mac.looks(1) == ["answers"]
    mac.ssh = ssh
    assert mac.looks(5) == NEW_OUTAGE


@pytest.mark.parametrize(
    "ssh", [(1, ""), (255, "nedlern@ned-box: Permission denied (publickey)."), (255, "Host key verification failed.")], ids=["exit 1", "denied", "host key"]
)
def test_a_ned_box_that_refuses_the_login_answers(mac: Mac, ssh: SshResult) -> None:
    mac.ssh = ssh
    assert mac.looks(5) == ["answers"] * 5


@pytest.mark.parametrize("router", [None, OTHER_ROUTER], ids=["no network", "another router"])
def test_when_the_mac_is_offline_or_away_nothing_is_told_and_the_time_starts_afresh(mac: Mac, router: str | None) -> None:
    mac.ssh = NO_ANSWER
    assert mac.looks(2) == ["no_answer_yet"] * 2
    mac.router = router
    assert mac.looks(5) == ["not_judged"] * 5
    mac.router = HOME_ROUTER
    assert mac.looks(5) == NEW_OUTAGE
    mac.router = router
    mac.looks(2)
    mac.router = HOME_ROUTER
    assert mac.looks(5) == ["told_before"] * 5  # it is still the same outage


def test_after_the_mac_slept_the_time_starts_at_the_first_look(mac: Mac) -> None:
    mac.ssh = NO_ANSWER
    assert mac.looks(2) == ["no_answer_yet"] * 2
    mac.now += timedelta(hours=8)
    assert mac.looks(5) == NEW_OUTAGE
    mac.now += timedelta(hours=8)
    assert mac.looks(5) == ["told_before"] * 5


def test_a_look_that_comes_a_little_late_is_no_sleep(mac: Mac) -> None:
    mac.ssh = NO_ANSWER
    assert [mac.look(minutes) for minutes in (5, 7.9, 7.2)] == ["no_answer_yet", "no_answer_yet", "told"]


@pytest.mark.parametrize("content", [None, "{half", "[]"], ids=["missing", "half", "a list"])
def test_without_a_memory_nothing_is_judged_until_ned_box_answers(mac: Mac, content: str | None) -> None:
    mac.memory.unlink()
    if content:
        mac.memory.write_text(content)
    mac.ssh = NO_ANSWER
    assert mac.looks(5) == ["not_judged"] * 5
    mac.ssh = ANSWERS
    assert mac.looks(1) == ["answers"]
    mac.ssh = NO_ANSWER
    assert mac.looks(5) == NEW_OUTAGE


def test_a_dry_run_remembers_and_shows_nothing(mac: Mac) -> None:
    assert len(mac.check("--dry-run")[1]["planned_actions"]) == 1
    mac.ssh = NO_ANSWER
    mac.looks(3)
    mac.now += timedelta(minutes=5)
    before = mac.memory.read_bytes()
    code, output = mac.check("--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"], len(output["planned_actions"])) == (0, "told", True, True, 2)
    assert datetime.fromisoformat(output["silent_since"]) == mac.now - timedelta(minutes=15)
    assert mac.memory.read_bytes() == before and mac.alerts == []
    assert mac.look() == "told"


def test_show_alert_only_shows_the_alert(mac: Mac) -> None:
    before = mac.memory.read_bytes()
    assert mac.check("--show_alert")[0] == 0
    assert len(mac.alerts) == 1 and mac.memory.read_bytes() == before
    mac.ssh = NO_ANSWER
    mac.looks(4)
    assert ["trial" in alert.lower() for alert in mac.alerts] == [True, False]  # the user can tell it from a real one


@pytest.mark.parametrize(
    ("failure", "minutes"),  # launchd skips a look while an alert hangs, so the next one can come after 10 minutes
    [(1, 5), (FileNotFoundError("osascript"), 5), (subprocess.TimeoutExpired("osascript", 300), 5), (subprocess.TimeoutExpired("osascript", 300), 10)],
    ids=["exit 1", "missing", "hangs", "hangs, a look skipped"],
)
def test_an_alert_that_fails_is_an_error_and_the_next_look_tries_again(mac: Mac, failure: int | Exception, minutes: float) -> None:
    mac.ssh = NO_ANSWER
    mac.looks(3)
    mac.alert_failure = failure
    for wait in (5, minutes):
        mac.now += timedelta(minutes=wait)
        code, output = mac.check()
        assert (code, output["output_state"]) == (2, "error") and output["reasons"]
    mac.alert_failure = 0
    assert [mac.look(minutes), mac.look(5)] == ["told", "told_before"]


@pytest.mark.parametrize("minutes", [5, 10], ids=["next look", "a look skipped"])
def test_an_alert_that_nobody_clicked_is_shown_again_at_the_next_look(mac: Mac, minutes: float) -> None:
    mac.ssh = NO_ANSWER
    mac.looks(3)
    mac.somebody_clicks = False
    assert [mac.look(wait) for wait in (5, minutes, minutes)] == ["told"] * 3
    mac.somebody_clicks = True
    assert [mac.look(wait) for wait in (minutes, 5)] == ["told", "told_before"]


def test_an_alert_that_nobody_clicked_is_not_shown_again_once_ned_box_answers(mac: Mac) -> None:
    mac.ssh = NO_ANSWER
    mac.somebody_clicks = False
    assert mac.looks(4)[-1] == "told"
    stands = re.search(r"giving up after (\d+)", mac.alerts[0])
    assert stands and int(stands[1]) <= 240  # launchd starts no look while the alert stands, so it must go by itself
    mac.ssh = ANSWERS
    assert mac.looks(2) == ["answers"] * 2 and len(mac.alerts) == 1


def test_when_ssh_is_missing_it_is_an_error(mac: Mac) -> None:
    mac.ssh = FileNotFoundError("ssh")
    code, output = mac.check()
    assert (code, output["output_state"]) == (2, "error") and output["reasons"]
