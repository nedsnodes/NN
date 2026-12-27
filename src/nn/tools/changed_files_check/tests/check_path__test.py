"""The check_path command: what it answers about a path, and its exit codes."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from nn.pinfo.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER
from nn.tools.changed_files_check import changed_files_check_hook
from nn.tools.changed_files_check.__main__ import main

MODULES = sorted(Path(changed_files_check_hook.__file__).parent.glob("*.py"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name, text in {GLOSSARY: "| `__test` | A test. |\n", ROSTER: "| `tools_manager` | Tools. |\n"}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    commit = ["-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "--quiet", "--message", "x"]
    for arguments in (["init", "--quiet", "--template="], ["add", "."], commit, ["update-ref", "refs/remotes/origin/main", "HEAD"]):
        subprocess.run(["git", "-C", str(tmp_path), *arguments], check=True, capture_output=True)
    return tmp_path


@pytest.mark.parametrize("before", ["", "./", "src/../", "{repo}/", "{repo}_linked/"])
def test_a_wrong_path_gets_its_rules_and_the_right_path(repo: Path, capsys: pytest.CaptureFixture, before: str) -> None:
    path = "src/nn/tools/sort-lines__test.py"
    Path(f"{repo}_linked").symlink_to(repo)
    assert main(["check_path", before.format(repo=repo) + path], repo / "src/nn") == 1
    output = json.loads(capsys.readouterr().out)
    assert (output["output_state"], output["path"], output["right_path"]) == ("findings", path, "src/nn/tools/tests/sort_lines__test.py")
    assert [(finding["rule"], finding["owner"]) for finding in output["findings"]] == [
        ("path_rules.file_name", "directory_structure_manager"),
        ("path_rules.tests_folder", "directory_structure_manager"),
    ]
    assert "goes in the tests/" in output["reasons"][1]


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
    output = json.loads(capsys.readouterr().out)
    assert output["output_state"] == "error" and ("not a git repository" if folder else "origin/main") in output["reasons"][0]


@pytest.mark.parametrize("path", ["../elsewhere/sort_lines.py", ".."])
def test_a_path_outside_the_worktree_is_an_error(repo: Path, capsys: pytest.CaptureFixture, path: str) -> None:
    assert main(["check_path", path], repo) == 2
    assert "outside" in json.loads(capsys.readouterr().out)["reasons"][0]


@pytest.mark.parametrize("module", [file.stem for file in MODULES if file.stem not in ("__init__", "__main__", "changed_files_check_hook")])
def test_the_other_modules_name_the_right_command(module: str) -> None:
    done = subprocess.run([sys.executable, "-m", f"nn.tools.changed_files_check.{module}"], capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout) == (2, "") and "uv run python -m nn.tools.changed_files_check" in done.stderr


def test_the_help_says_what_the_exit_codes_mean(capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "Exit 0 for yes or done, 1 for no, 2 if it could not tell." in " ".join(capsys.readouterr().out.split())


def test_a_relative_path_through_a_link_is_judged_where_it_leads(repo: Path, capsys: pytest.CaptureFixture) -> None:
    (repo / "src/nn/tools").mkdir(exist_ok=True)
    (repo / "short").symlink_to(repo / "src/nn/tools")
    assert main(["check_path", "short/sort-lines.py"], repo) == 1
    assert json.loads(capsys.readouterr().out)["path"] == "src/nn/tools/sort-lines.py"
