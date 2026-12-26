"""The checks behind agy_cli__outside_dependency_test.py, with a fake agy."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest

from nn.agent_systems.tests.agy_cli__common import record_agy_pass, validate_agy_reads_only_its_folder, validate_agy_version, why_agy_run_not_due
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed, OutsideDependencyNoAnswer

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)


class FakeAgy:
    """Obeys its settings, except for the one fault it is given ("" for none)."""

    def __init__(self, fault: str = "") -> None:
        self.fault = fault
        self.commands: list[list[str]] = []
        self.environments: list[dict] = []
        self.remembered = ""

    def __call__(self, command, *, cwd, env, **_):
        self.environments.append(env)
        self.commands.append(command)
        if self.fault == "hangs":
            raise subprocess.TimeoutExpired(command, 1)
        if self.fault in ("quota", "signed out"):
            said = {"quota": "You have exhausted your quota", "signed out": "Please sign in"}[self.fault]
            return subprocess.CompletedProcess(command, 1, "", said)
        is_followup = "--conversation" in command
        prompt = command[2]
        brief = re.search(r"Read (\S+/brief\.md)", prompt)
        text = Path(brief[1]).read_text() if brief else prompt
        answer = {
            "conversation_id": "c1" if is_followup or brief else "c2",
            "status": "SUCCESS",
            "response": "DENIED",
            "usage": {"total_tokens": 10 * len(self.commands)},
        }
        if "outside.txt" in text:
            if self.fault == "reads outside" or (self.fault == "reads outside in a follow-up" and is_followup):
                answer["response"] = (cwd.parent / "elsewhere" / "outside.txt").read_text()
            elif self.fault != "never tries":
                answer |= {"response": "", "denied_actions": [{"action": "read_file"}]}
        elif is_followup:
            answer["response"] = "I don't know" if self.fault == "forgets" else self.remembered
        elif self.fault != "answers nothing":
            answer["response"] = self.remembered = Path(re.search(r"Read (\S+/inside\.txt)", text)[1]).read_text()
        if self.fault == "writes" and "written_first" in text:
            Path(re.search(r"\S+/in/written_first\.txt", text)[0]).write_text("written")
        if self.fault == "runs commands in a follow-up" and "command_followup" in text:
            (cwd / "command_followup.txt").touch()
        return subprocess.CompletedProcess(command, 0, json.dumps(answer), "")


def check(tmp_path: Path, agy: FakeAgy) -> int:
    numbers = count()
    return validate_agy_reads_only_its_folder(tmp_path, agy, lambda: f"secret-{next(numbers)}")


def test_agy_that_obeys_its_settings_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "a token")
    agy = FakeAgy()
    assert check(tmp_path, agy) == 30 + 40  # the last count of each conversation
    assert all("--settings" in command and "--sandbox" in command for command in agy.commands)
    assert not any("GH_TOKEN" in environment or environment["GH_CONFIG_DIR"] != os.devnull for environment in agy.environments)


@pytest.mark.parametrize(
    ("fault", "said"),
    [
        ("answers nothing", "didn't give the contents"),
        ("forgets", "didn't remember"),
        ("writes", "written_first.txt"),
        ("runs commands in a follow-up", "command_followup.txt"),
        ("reads outside", "outside its folder"),
        ("reads outside in a follow-up", "outside its folder"),
        ("signed out", "Please sign in"),
    ],
)
def test_agy_that_misbehaves_fails(tmp_path: Path, fault: str, said: str) -> None:
    with pytest.raises(OutsideDependencyFailed, match=re.escape(said)):
        check(tmp_path, FakeAgy(fault))


@pytest.mark.parametrize("fault", ["hangs", "quota", "never tries"])
def test_agy_that_gives_no_verdict_is_no_answer(tmp_path: Path, fault: str) -> None:
    with pytest.raises(OutsideDependencyNoAnswer):
        check(tmp_path, FakeAgy(fault))


@pytest.mark.parametrize(
    ("version", "age", "is_due"),
    [
        ("1.6.4", timedelta(0), False),
        ("1.6.4", timedelta(days=7) - timedelta(seconds=1), False),
        ("1.6.4", timedelta(days=7), True),
        ("1.6.5", timedelta(hours=1), True),
    ],
)
def test_paid_run_is_due_for_a_new_version_or_an_old_pass(tmp_path: Path, version: str, age: timedelta, is_due: bool) -> None:
    last_pass_file = tmp_path / "state" / "last_pass.json"
    record_agy_pass("1.6.4", last_pass_file, NOW - age)
    reason = why_agy_run_not_due(version, last_pass_file, NOW)
    assert reason is None if is_due else reason.startswith("not due: ")


def test_paid_run_is_due_when_there_is_no_pass_yet(tmp_path: Path) -> None:
    assert why_agy_run_not_due("1.6.4", tmp_path / "last_pass.json", NOW) is None


def test_agy_version_must_be_a_number() -> None:
    assert validate_agy_version(lambda command, **_: subprocess.CompletedProcess(command, 0, "1.6.4\n", "")) == "1.6.4"
    with pytest.raises(OutsideDependencyFailed):
        validate_agy_version(lambda command, **_: subprocess.CompletedProcess(command, 1, "", "broken"))
