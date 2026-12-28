"""rule_counts and mark_false_alarm: how each finding ended, each one counted once."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.pinfo.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER
from nn.tools.changed_files_check.__main__ import main
from nn.tools.changed_files_check.findings_log import get_finding_id, write_lines

TOOLS = "src/nn/tools"
RULE = "path_rules.file_name"


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    worktree = tmp_path / "NN-worktrees" / "tools_manager"
    for name, text in {GLOSSARY: "| `__test` | A test. |\n", ROSTER: "| `tools_manager` | Tools. |\n"}.items():
        (worktree / name).parent.mkdir(parents=True, exist_ok=True)
        (worktree / name).write_text(text)
    commit = ["-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "--quiet", "--message", "x"]
    for arguments in (["init", "--quiet", "--template=", "-b", "tools_manager/task"], ["add", "."], commit, ["update-ref", "refs/remotes/origin/main", "HEAD"]):
        subprocess.run(["git", "-C", str(worktree), *arguments], check=True, capture_output=True)
    (worktree / TOOLS).mkdir(exist_ok=True)
    return worktree


def _log(home: Path, name: str, action: str = "told", branch: str = "tools_manager/task", **more: str) -> str:
    path = f"{TOOLS}/{name}"
    finding_id = get_finding_id("tools_manager", branch, path, RULE)
    about = {"id": finding_id, "worktree": "tools_manager", "branch": branch, "path": path, "rule": RULE, "action": action}
    write_lines(home, [about | {"to": None} | more])
    return finding_id


def _count(worktree: Path, home: Path, capsys: pytest.CaptureFixture[str]) -> dict:
    assert main(["rule_counts"], worktree, home) == 0
    [counts] = [rule for rule in json.loads(capsys.readouterr().out)["rules"] if rule["rule"] == RULE]
    return {name: count for name, count in counts.items() if isinstance(count, int) and count}


@pytest.mark.parametrize("branch", ["tools_manager/task", "tools_manager/gone"])
def test_each_finding_is_counted_once_by_how_it_ended(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], branch: str) -> None:
    on_disk = branch == "tools_manager/task"
    for name in ("open-one.py", "kept-one.py", "right_by_hand.py", "joinedname.py", "right_by_check.py"):
        (worktree / TOOLS / name).write_text("x\n")
    if not on_disk:  # its branch was merged and deleted, so main tells
        for arguments in (["add", "."], ["-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "--quiet", "--message", "x"]):
            subprocess.run(["git", "-C", str(worktree), *arguments], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(worktree), "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
        for name in ("open-one.py", "right_by_hand.py", "joinedname.py"):
            (worktree / TOOLS / name).unlink()
    _log(tmp_path, "open-one.py", branch=branch)
    _log(tmp_path, "open-one.py", branch=branch)  # the commit check found it too
    _log(tmp_path, "kept-one.py", branch=branch)
    _log(tmp_path, "kept-one.py", "kept", branch=branch, reason="A tool needs it.")
    _log(tmp_path, "right-by-hand.py", branch=branch)
    _log(tmp_path, "Joined-name.py", branch=branch)  # its maker left the hyphen out
    _log(tmp_path, "right-by-check.py", "moved", branch=branch, to=f"{TOOLS}/right_by_check.py")
    _log(tmp_path, "deleted-one.py", branch=branch)
    expected = {"open": 1, "kept": 1, "put_right_by_the_maker": 2, "put_right_by_the_check": 1, "gone": 1}
    assert _count(worktree, tmp_path, capsys) == expected


def test_a_file_that_is_still_set_aside_is_open(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    held = worktree / "temp/wrong_place" / TOOLS / "sort-lines.py"
    held.parent.mkdir(parents=True)
    held.write_text("x\n")
    _log(tmp_path, "sort-lines.py", "set_aside", to=f"temp/wrong_place/{TOOLS}/sort-lines.py")
    assert _count(worktree, tmp_path, capsys) == {"open": 1}
    subprocess.run(["git", "-C", str(worktree), "switch", "--quiet", "--detach"], check=True)  # the task is done, the file isn't
    assert _count(worktree, tmp_path, capsys) == {"open": 1}


def test_an_owner_marks_a_false_alarm(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    finding_id = _log(tmp_path, "sort-lines.py", time="2026-01-02T03:04:05+00:00")
    assert main(["mark_false_alarm", "no-such-id"], worktree, tmp_path) == 1
    capsys.readouterr()
    for changed in (True, False):  # the second time it is marked already
        assert main(["mark_false_alarm", finding_id], worktree, tmp_path) == 0
        assert json.loads(capsys.readouterr().out)["changed"] is changed
    assert _count(worktree, tmp_path, capsys) == {"false_alarm": 1}
    main(["rule_counts"], worktree, tmp_path)
    assert '"last_found": "2026-01-02T03:04:05+00:00"' in capsys.readouterr().out  # the mark is no finding


def test_without_a_log_every_rule_is_listed_with_nothing_found(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _count(worktree, tmp_path, capsys) == {}


def test_a_finding_without_a_branch_is_counted_after_its_worktree_is_gone(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _log(tmp_path, "sort-lines.py", branch="")
    repo = worktree.rename(tmp_path / "NN")
    assert _count(repo, tmp_path, capsys) == {"gone": 1}


def test_a_new_mistake_isnt_hidden_by_an_older_task_at_the_same_path(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (worktree / TOOLS / "sort-lines.py").write_text("x\n")
    _log(tmp_path, "sort-lines.py", "kept", branch="tools_manager/older")
    _log(tmp_path, "sort-lines.py", branch="")
    assert _count(worktree, tmp_path, capsys) == {"kept": 1, "open": 1}


def test_a_mark_with_the_id_from_before_the_branch_counts_for_the_same_mistake(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    earlier = _log(tmp_path, "sort-lines.py", branch="")
    _log(tmp_path, "sort-lines.py", "kept", reason="A tool needs it.")
    assert main(["mark_false_alarm", earlier], worktree, tmp_path) == 0 and capsys.readouterr()
    assert _count(worktree, tmp_path, capsys) == {"false_alarm": 1}


def test_a_branch_that_isnt_checked_out_now_is_read_from_git(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (worktree / TOOLS / "sort-lines.py").write_text("x\n")
    for arguments in (["add", "."], ["-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "--quiet", "--message", "x"]):
        subprocess.run(["git", "-C", str(worktree), *arguments], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(worktree), "switch", "--quiet", "--detach", "origin/main"], check=True)
    assert not (worktree / TOOLS / "sort-lines.py").exists()
    _log(tmp_path, "sort-lines.py")
    assert _count(worktree, tmp_path, capsys) == {"open": 1}


def test_every_reason_of_the_makers_is_listed(worktree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for reason in ("The first.", "The second."):
        _log(tmp_path, "sort-lines.py", "kept", reason=reason)
    main(["rule_counts"], worktree, tmp_path)
    [rule] = [rule for rule in json.loads(capsys.readouterr().out)["rules"] if rule["rule"] == RULE]
    assert (rule["kept"], rule["makers_reasons"]) == (1, ["The first.", "The second."])
