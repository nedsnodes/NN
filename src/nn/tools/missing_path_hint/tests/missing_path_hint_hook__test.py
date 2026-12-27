"""The hint after a shell command that failed on a missing path: which paths get one, what it names, and when nothing is said."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nn.tools.missing_path_hint import missing_path_hint_hook
from nn.tools.missing_path_hint.missing_path_hint_hook import main

SETTINGS = Path(__file__).parents[5] / ".claude" / "settings.json"

TRACKED = [
    "AGENTS.md",
    "docs/guide.md",
    "src/tools/sort.py",
    "src/pages/list.md",
    "old/list.md",
    "src/deep folder/two words.md",
    *(f"five/{n}/five.md" for n in range(5)),
    *(f"six/{n}/six.md" for n in range(6)),
]


def _git(folder: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(folder), *arguments], check=True, capture_output=True)


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A home folder with two NN checkouts, ~/NN and ~/NN-worktrees/helper, and a folder of notes. No test may change it."""
    home = tmp_path_factory.mktemp("shared") / "home"
    checkout = home / "NN"
    for name in TRACKED:
        (checkout / name).parent.mkdir(parents=True, exist_ok=True)
        (checkout / name).write_text("SECRET CONTENT\n")
    _git(checkout, "init", "--quiet", "--template=")
    _git(checkout, "add", ".")
    (checkout / "src/untracked.md").write_text("SECRET CONTENT\n")
    shutil.copytree(checkout, home / "NN-worktrees" / "helper")
    (home / "notes" / "2026").mkdir(parents=True)
    return home


@pytest.fixture
def own_home(home: Path, tmp_path: Path) -> Path:
    """A copy of home that a test may change."""
    return Path(shutil.copytree(home, tmp_path / "home"))


@pytest.fixture(autouse=True)
def no_project_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)


def _hints(home: Path, error: str, cwd: str = "NN", project: str | None = "NN") -> list[str]:
    """The lines of the hint, after checking everything that is the same for every hint."""
    stdout = io.StringIO()
    data = {"hook_event_name": "PostToolUseFailure", "tool_name": "Bash", "tool_input": {"command": "x"}, "error": error, "cwd": str(home / cwd)}
    assert main(io.StringIO(json.dumps(data)), stdout, home, home / project if project else None) == 0
    if not stdout.getvalue():
        return []
    output = json.loads(stdout.getvalue())["hookSpecificOutput"]
    assert output["hookEventName"] == "PostToolUseFailure" and "SECRET" not in stdout.getvalue()
    heading, *lines = output["additionalContext"].splitlines()
    assert "this machine" in heading and lines and all(lines)
    return lines


def _missing(*paths: object) -> str:
    return "Exit code 1\n" + "".join(f"cat: {path}: No such file or directory\n" for path in paths)


@pytest.mark.parametrize(
    "line",
    [
        "cat: docs/guide.md: No such file or directory",
        "sed: can't read docs/guide.md: No such file or directory",
        "ls: cannot access 'docs/guide.md': No such file or directory",
        "grep: docs/guide.md: No such file or directory",
        "ugrep: warning: docs/guide.md: No such file or directory",
        "bash: line 1: docs/guide.md: No such file or directory",
        "/bin/bash: line 3: cd: docs/guide.md: No such file or directory",
        "head: cannot open 'docs/guide.md' for reading: No such file or directory",
        "bfs: error: docs/guide.md: No such file or directory.",
        "python3: can't open file 'docs/guide.md': [Errno 2] No such file or directory",
    ],
    ids=["cat", "sed", "ls", "grep", "ugrep", "bash", "bash_cd", "head", "bfs", "python3"],
)
def test_a_path_from_the_top_of_the_checkout_gives_its_full_path(home, line) -> None:
    [hint] = _hints(home, f"Exit code 1\nsome output\n{line}\nmore output", cwd="NN/src")
    assert hint.startswith("docs/guide.md")
    assert f"it is at {home / 'NN/docs/guide.md'}" in hint and "if the command ran in another folder, use that full path" in hint


@pytest.mark.parametrize(
    "line", ["cat: 'src/deep folder/two words.md': No such file or directory", "ls: cannot access 'src/deep folder/two words.md': No such file or directory"]
)
def test_a_quoted_path_with_spaces_is_read_whole(home, line) -> None:
    [hint] = _hints(home, line, cwd="NN/docs")
    assert hint.startswith("src/deep folder/two words.md") and str(home / "NN/src/deep folder/two words.md") in hint


@pytest.mark.parametrize("line", ["sed: can't read /tmp/old AGENTS.md: No such file or directory", "grep: old:AGENTS.md: No such file or directory"])
def test_a_path_without_quotes_that_has_a_space_or_a_colon_gives_nothing(home, line) -> None:
    assert _hints(home, line, cwd="NN/src") == []


def test_a_relative_path_that_exists_from_the_sessions_folder_gives_its_full_path(own_home) -> None:
    """The command had moved to another folder, which the hook isn't told."""
    [hint] = _hints(own_home, _missing("guide.md"), cwd="NN/docs")
    assert hint.startswith("guide.md") and str(own_home / "NN/docs/guide.md") in hint
    (own_home / "notes/plan.md").write_text("SECRET CONTENT\n")
    [hint] = _hints(own_home, _missing("plan.md"), cwd="notes", project=None)
    assert hint.startswith("plan.md") and str(own_home / "notes/plan.md") in hint


def test_a_wrong_folder_gives_every_tracked_file_with_that_name(home) -> None:
    [hint] = _hints(home, _missing("wrong/list.md"))
    assert hint.startswith("wrong/list.md") and "that name is at" in hint and "src/pages/list.md" in hint and "old/list.md" in hint
    [hint] = _hints(home, _missing(home / "NN/wrong/sort.py"), cwd="notes")
    assert hint.startswith(str(home / "NN/wrong/sort.py")) and "src/tools/sort.py" in hint


def test_a_folder_is_found_by_its_name(home) -> None:
    [hint] = _hints(home, _missing("wrong/pages"))
    assert hint.startswith("wrong/pages") and "src/pages" in hint


def test_a_full_path_is_looked_up_in_its_own_checkout(own_home) -> None:
    other = own_home / "NN-worktrees/helper"
    (other / "only/here").mkdir(parents=True)
    (other / "only/here/new.md").write_text("SECRET CONTENT\n")
    _git(other, "add", "only")
    [hint] = _hints(own_home, _missing(other / "wrong/new.md"))
    assert "only/here/new.md" in hint
    assert _hints(own_home, _missing(own_home / "NN/wrong/new.md")) == []


def test_a_relative_path_is_looked_up_in_the_checkout_of_the_sessions_folder_before_the_project(own_home) -> None:
    other = own_home / "NN-worktrees/helper"
    (other / "only").mkdir()
    (other / "only/new.md").write_text("SECRET CONTENT\n")
    _git(other, "add", "only")
    [hint] = _hints(own_home, _missing("wrong/new.md"), cwd="NN-worktrees/helper/docs", project="NN")
    assert "only/new.md" in hint
    assert _hints(own_home, _missing("wrong/new.md"), cwd="notes", project="NN") == []
    [hint] = _hints(own_home, _missing("wrong/sort.py"), cwd="notes", project="NN")
    assert "src/tools/sort.py" in hint


def test_a_relative_path_that_leaves_the_checkout(own_home) -> None:
    """It is looked up in the checkout that it points into, or else in that of the session's folder, but not in the project."""
    other = own_home / "NN-worktrees/helper"
    (other / "only").mkdir()
    (other / "only/new.md").write_text("SECRET CONTENT\n")
    _git(other, "add", "only")
    [hint] = _hints(own_home, _missing("../../../gone/new.md"), cwd="NN-worktrees/helper/docs", project="NN")
    assert "only/new.md" in hint
    [hint] = _hints(own_home, _missing("../NN-worktrees/helper/gone/new.md"), cwd="NN", project="NN")
    assert "only/new.md" in hint


def test_a_path_through_a_missing_folder_does_not_exist(home) -> None:
    [hint] = _hints(home, _missing("gone/../AGENTS.md"))
    assert "that name is at" in hint and "it is at" not in hint


def test_the_project_is_found_from_the_variable_of_claude_code(home, monkeypatch) -> None:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(home / "NN/src"))
    hints = _hints(home, _missing("docs/guide.md", "wrong/sort.py"), cwd="notes", project=None)
    assert len(hints) == 2 and str(home / "NN/docs/guide.md") in hints[0] and "src/tools/sort.py" in hints[1]


def test_a_file_in_an_unresolved_merge_conflict_is_given_once(own_home) -> None:
    checkout = own_home / "NN"
    _git(checkout, "rm", "--quiet", "--cached", "src/tools/sort.py")
    blob = subprocess.run(["git", "-C", str(checkout), "hash-object", "-w", "AGENTS.md"], check=True, capture_output=True, text=True).stdout.strip()
    stages = "".join(f"100644 {blob} {stage}\tsrc/tools/sort.py\n" for stage in (1, 2, 3))
    subprocess.run(["git", "-C", str(checkout), "update-index", "--index-info"], input=stages, check=True, capture_output=True, text=True)
    [hint] = _hints(own_home, _missing("wrong/sort.py"))
    assert hint.count("src/tools/sort.py") == 1


def test_a_file_that_git_tracks_but_that_was_deleted_is_not_given(own_home) -> None:
    (own_home / "NN/src/tools/sort.py").unlink()
    (own_home / "NN/old/list.md").unlink()
    assert _hints(own_home, _missing("src/tools/sort.py", own_home / "NN/src/tools/sort.py")) == []
    [hint] = _hints(own_home, _missing("old/list.md"))
    assert "src/pages/list.md" in hint and hint.count("old/list.md") == 1


def test_five_files_with_the_name_are_all_given_and_six_are_not(home) -> None:
    [hint] = _hints(home, _missing("wrong/five.md"))
    assert all(f"five/{n}/five.md" in hint for n in range(5))
    assert _hints(home, _missing("wrong/six.md")) == []


def test_a_name_that_git_does_not_track_gives_nothing(home) -> None:
    assert _hints(home, _missing("wrong/nowhere.md", "wrong/untracked.md", home / "NN/wrong/nowhere.md")) == []


def test_another_path_below_the_home_folder_gives_the_nearest_folder_that_exists(home) -> None:
    [hint] = _hints(home, _missing(home / "notes/2026/12/26/day.md"))
    assert hint.startswith(str(home / "notes/2026/12/26/day.md"))
    assert f"the nearest folder that exists is {home / 'notes/2026'}" in hint.removeprefix(str(home / "notes/2026/12/26/day.md"))


def test_a_path_in_a_worktree_that_is_gone_gives_the_folder_of_the_worktrees(home) -> None:
    path = str(home / "NN-worktrees/gone/src/tools/sort.py")
    [hint] = _hints(home, _missing(path))
    assert hint.startswith(path) and str(home / "NN-worktrees") in hint.removeprefix(path) and "helper" not in hint


def test_a_path_with_no_folder_but_the_home_folder_or_outside_it_gives_nothing(home, tmp_path) -> None:
    (tmp_path / "elsewhere").mkdir()
    assert _hints(home, _missing(home / "gone/day.md", tmp_path / "elsewhere/gone/day.md", "/nowhere/day.md")) == []


def test_a_full_path_that_exists_by_now_gives_nothing(home) -> None:
    assert _hints(home, _missing(home / "NN/docs/guide.md", home / "notes/2026")) == []


def test_only_the_first_five_paths_get_a_line_each_in_order(home) -> None:
    paths = [f"wrong{n}/list.md" for n in range(6)]
    hints = _hints(home, _missing(*paths))
    assert len(hints) == 5 and all(hint.startswith(path) for hint, path in zip(hints, paths[:5], strict=True))


def test_the_same_path_on_several_lines_counts_once(home) -> None:
    paths = [f"wrong{n}/list.md" for n in range(5)]
    hints = _hints(home, _missing(paths[0], paths[0], *paths))
    assert len(hints) == 5 and hints[4].startswith(paths[4])


def test_a_path_without_a_hint_does_not_stop_the_next_one(home) -> None:
    [hint] = _hints(home, _missing("wrong/nowhere.md", "wrong/sort.py"))
    assert hint.startswith("wrong/sort.py")


@pytest.mark.parametrize("error", ["", "Exit code 1", "docs/guide.md: Permission denied", "No such file or directory: docs/guide.md was the title"])
def test_another_failure_gives_nothing(home, error) -> None:
    assert _hints(home, error, cwd="NN/src") == []


def test_without_a_checkout_only_a_full_path_gets_a_hint(home) -> None:
    [hint] = _hints(home, _missing("wrong/sort.py", home / "notes/2026/gone.md"), cwd="notes", project=None)
    assert hint.startswith(str(home / "notes/2026/gone.md"))


def test_settings_json_runs_the_hook_after_a_failed_shell_command() -> None:
    """The command hides errors, so nobody would see that it names a wrong file."""
    entries = json.loads(SETTINGS.read_text())["hooks"]["PostToolUseFailure"]
    [(matcher, command)] = [(entry["matcher"], hook["command"]) for entry in entries for hook in entry["hooks"] if "missing_path_hint" in hook["command"]]
    script = re.search(r"~/NN/(\S+)", command)
    assert script and (SETTINGS.parents[1] / script.group(1)).samefile(missing_path_hint_hook.__file__), command
    assert re.fullmatch(matcher, "Bash") and not re.fullmatch(matcher, "Read")
