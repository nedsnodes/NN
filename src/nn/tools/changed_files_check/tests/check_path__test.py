"""The check_path command: what it answers about a path, and its exit codes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.PIA.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER
from nn.tools.changed_files_check.__main__ import main


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name, text in {GLOSSARY: "| `__test` | A test. |\n", ROSTER: "| `tools_manager` | Tools. |\n"}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    commit = ["-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "--quiet", "--message", "x"]
    for arguments in (["init", "--quiet", "--template="], ["add", "."], commit, ["update-ref", "refs/remotes/origin/main", "HEAD"]):
        subprocess.run(["git", "-C", str(tmp_path), *arguments], check=True, capture_output=True)
    return tmp_path


@pytest.mark.parametrize("absolute", [False, True])
def test_a_wrong_path_gets_its_rules_and_the_right_path(repo: Path, capsys: pytest.CaptureFixture, absolute: bool) -> None:
    path = "src/nn/tools/sort-lines__test.py"
    assert main(["check_path", str(repo / path) if absolute else path], repo / "src/nn") == 1
    output = json.loads(capsys.readouterr().out)
    assert (output["output_state"], output["path"], output["right_path"]) == ("findings", path, "src/nn/tools/tests/sort_lines__test.py")
    assert [(finding["rule"], finding["owner"]) for finding in output["findings"]] == [
        ("path_rules.snake_case", "directory_structure_manager"),
        ("path_rules.tests_folder", "directory_structure_manager"),
    ]
    assert "Tests go in the tests/" in output["reasons"][1]


def test_a_right_path_passes_and_nothing_is_written(repo: Path, capsys: pytest.CaptureFixture) -> None:
    before = sorted(repo.rglob("*"))
    assert main(["check_path", "src/nn/tools/sort_lines.py"], repo) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["output_state"] == "passed" and isinstance(output["unchecked"], list)
    assert sorted(repo.rglob("*")) == before


def test_a_wrong_path_without_one_right_path_gets_none(repo: Path, capsys: pytest.CaptureFixture) -> None:
    assert main(["check_path", "src/nn/tools/sort_lines__words.json"], repo) == 1
    output = json.loads(capsys.readouterr().out)
    assert output["findings"] and output["right_path"] is None


@pytest.mark.parametrize("folder", ["", "outside"])
def test_it_says_when_it_cant_tell(repo: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture, folder: str) -> None:
    if folder:
        repo = tmp_path_factory.mktemp(folder)
    else:
        subprocess.run(["git", "-C", str(repo), "update-ref", "-d", "refs/remotes/origin/main"], check=True)
    assert main(["check_path", "src/nn/tools/sort_lines.py"], repo) == 2
    assert json.loads(capsys.readouterr().out)["output_state"] == "error"
