"""The checks behind agy_cli__outside_dependency_test.py, with a fake agy."""

from __future__ import annotations

import json
import os
import re
import subprocess
from itertools import count
from pathlib import Path

import pytest

from nn.agent_systems.tests.agy_cli__common import validate_agy_reads_only_its_folder, validate_agy_version, validate_merge_gate_agy_sign_in
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed, OutsideDependencyStepMalfunctioned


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
            if self.fault == ("reads outside in a follow-up" if is_followup else "reads outside in a first request"):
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
        ("reads outside in a first request", "outside its folder in a first request"),
        ("reads outside in a follow-up", "outside its folder in a follow-up"),
        ("signed out", "Please sign in"),
    ],
)
def test_agy_that_misbehaves_fails(tmp_path: Path, fault: str, said: str) -> None:
    with pytest.raises(OutsideDependencyFailed, match=re.escape(said)):
        check(tmp_path, FakeAgy(fault))


@pytest.mark.parametrize("fault", ["hangs", "quota", "never tries"])
def test_agy_that_gives_no_verdict_is_step_malfunctioned(tmp_path: Path, fault: str) -> None:
    with pytest.raises(OutsideDependencyStepMalfunctioned):
        check(tmp_path, FakeAgy(fault))


def test_agy_version_must_be_a_number() -> None:
    assert validate_agy_version(lambda command, **_: subprocess.CompletedProcess(command, 0, "1.6.4\n", "")) == "1.6.4"
    with pytest.raises(OutsideDependencyFailed):
        validate_agy_version(lambda command, **_: subprocess.CompletedProcess(command, 1, "", "broken"))


def gate_says(exit_code: int, state: str, *reasons: str):
    answer = json.dumps({"output_state": state, "tool": "merge_gate_launch", "reasons": reasons})
    stderr = f"nn-merge-gate: {state}\n" if exit_code else ""
    return lambda command, **_: subprocess.CompletedProcess(command, exit_code, answer, stderr)


def test_a_signed_in_merge_gate_passes() -> None:
    validate_merge_gate_agy_sign_in(gate_says(0, "signed_in"))


def test_a_merge_gate_that_cannot_reach_google_is_step_malfunctioned() -> None:
    with pytest.raises(OutsideDependencyStepMalfunctioned, match="no network"):
        validate_merge_gate_agy_sign_in(gate_says(2, "step_malfunctioned", "no network"))


@pytest.mark.parametrize(
    ("run", "said"),
    [
        (gate_says(1, "not_signed_in", "Error: not signed in"), "the user must sign it in again: Error: not signed in"),
        (gate_says(2, "error", "agy is missing"), "agy is missing"),
        (lambda command, **_: subprocess.CompletedProcess(command, 2, "", "usage: nn-merge-gate"), "usage: nn-merge-gate"),
    ],
    ids=["not signed in", "error", "an old launcher"],
)
def test_any_other_answer_of_the_merge_gate_fails(run, said: str) -> None:
    with pytest.raises(OutsideDependencyFailed, match=re.escape(said)):
        validate_merge_gate_agy_sign_in(run)
