"""The hook in a real Git worktree: what it moves, what it only tells, what it never touches, and what it says when it fails."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from nn.PIA.directory_structure.new_file_check import new_file_check_hook
from nn.PIA.directory_structure.new_file_check.new_file_check_hook import GLOSSARY, ROSTER, STATE_FOLDER, main

SETTINGS = Path(__file__).parents[6] / ".claude" / "settings.json"
TOOLS = "src/nn/tools"


def _git(folder: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=x", "-c", "user.email=x@example.com", *arguments], check=True, capture_output=True)


@pytest.fixture(scope="module")
def made_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("made") / "home"
    worktree = home / "NN-worktrees" / "tools_manager"
    files = {
        GLOSSARY: "| `__prompt` | A prompt. |\n| `__test` | A test. |\n",
        ROSTER: "| `tools_manager` | Tools. |\n",
        f"{TOOLS}/old-name.py": "old\n",
        ".gitignore": "ignored-files/\n",
    }
    for name, text in files.items():
        (worktree / name).parent.mkdir(parents=True, exist_ok=True)
        (worktree / name).write_text(text)
    _git(worktree, "init", "--quiet", "--template=")
    _git(worktree, "add", ".")
    _git(worktree, "commit", "--quiet", "--message", "x")
    _git(worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    return home


class Session:
    def __init__(self, home: Path):
        self.home = home
        self.worktree = home / "NN-worktrees" / "tools_manager"
        self.state = home / STATE_FOLDER

    def write(self, path: str, text: str = "new\n") -> Path:
        file = self.worktree / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def call(self, command: str = "x", nn_folder: Path | None = None, **arguments: object) -> str:
        """The note that the agent reads after this call, or ""."""
        stdout = io.StringIO()
        data = {"session_id": "s1", "cwd": "/", "tool_name": "Bash", "tool_input": {"command": command, **arguments}}
        assert main(io.StringIO(json.dumps(data)), stdout, self.home, str(self.worktree), nn_folder or self.worktree) == 0
        if not stdout.getvalue():
            return ""
        output = json.loads(stdout.getvalue())["hookSpecificOutput"]
        assert output["hookEventName"] == "PostToolUse"
        return output["additionalContext"]

    def findings(self) -> list[dict]:
        return [json.loads(line) for line in (self.state / "findings.jsonl").read_text().splitlines()]


@pytest.fixture
def session(made_home: Path, tmp_path: Path) -> Session:
    """A session that has made one call already."""
    session = Session(Path(shutil.copytree(made_home, tmp_path / "home")))
    assert session.call() == ""
    return session


def test_a_wrong_name_is_moved_and_the_note_says_how_to_take_it_back(session: Session) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py", "content\n")
    note = session.call()
    new = session.worktree / TOOLS / "sort_lines.py"
    assert new.read_text() == "content\n" and not old.exists()
    assert f"Moved {TOOLS}/sort-lines.py to {TOOLS}/sort_lines.py" in note
    assert "snake_case" in note and "tell directory_structure_manager at once" in note
    assert f"mv '{new}' '{old}'" in note
    assert [(finding["action"], finding["path"], finding["right_path"]) for finding in session.findings()] == [
        ("moved", f"{TOOLS}/sort-lines.py", f"{TOOLS}/sort_lines.py")
    ]
    new.rename(old)
    assert session.call() == "" and old.exists()


def test_a_test_beside_its_code_moves_into_a_new_tests_folder(session: Session) -> None:
    session.write(f"{TOOLS}/sort_lines__test.py")
    session.call()
    assert (session.worktree / TOOLS / "tests" / "sort_lines__test.py").exists()


def test_a_file_already_at_the_right_path_is_never_overwritten(session: Session) -> None:
    right = session.write(f"{TOOLS}/sort_lines.py", "first\n")
    old = session.write(f"{TOOLS}/sort-lines.py", "second\n")
    assert f"{TOOLS}/sort-lines.py should be {TOOLS}/sort_lines.py" in session.call()
    assert (right.read_text(), old.read_text()) == ("first\n", "second\n")


def test_a_staged_or_committed_file_is_only_told_and_once(session: Session) -> None:
    staged = session.write(f"{TOOLS}/sort-lines.py")
    _git(session.worktree, "add", ".")
    assert "It was not moved" in session.call()
    _git(session.worktree, "commit", "--quiet", "--message", "x")
    assert session.call() == "" and staged.exists()
    session.write(f"{TOOLS}/join-lines.py")
    _git(session.worktree, "add", ".")
    _git(session.worktree, "commit", "--quiet", "--message", "x")
    assert "join-lines.py should be" in session.call()


def test_a_problem_without_one_right_path_is_only_told(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort_lines__words.json")
    assert "Choose the right path" in session.call()
    assert file.exists() and session.findings()[0]["action"] == "told"


def test_a_new_session_only_tells_about_the_files_it_finds(made_home: Path, tmp_path: Path) -> None:
    session = Session(Path(shutil.copytree(made_home, tmp_path / "home")))
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "It was not moved" in session.call() and file.exists()


def test_old_renamed_and_ignored_files_are_left_alone(session: Session) -> None:
    session.write("ignored-files/a-b.py")
    session.write(f"{TOOLS}/ignored-files/a-b.py")
    _git(session.worktree, "mv", f"{TOOLS}/old-name.py", f"{TOOLS}/other-name.py")
    assert session.call() == ""


@pytest.mark.parametrize("step", ["moved", "staged", "committed"])
def test_a_folder_renamed_with_edits_inside_its_files_is_left_alone(session: Session, step: str) -> None:
    """As in a rename of a subsystem: old names go to new folders, with other text, and Git learns of it only later."""
    for name in ("cut-lines.py", "cut_lines__test.py", "cut_lines__judge__prompt.md"):
        session.write(f"{TOOLS}/{name}", "from old import x\n")
    _git(session.worktree, "add", ".")
    _git(session.worktree, "commit", "--quiet", "--message", "x")
    _git(session.worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    (session.worktree / TOOLS).rename(session.worktree / "src/nn/implements")
    for file in (session.worktree / "src/nn/implements").iterdir():
        file.write_text("quite different text, so that Git sees no rename\n" * 3)
    if step != "moved":
        _git(session.worktree, "add", ".")
    if step == "committed":
        _git(session.worktree, "commit", "--quiet", "--message", "x")
    assert session.call() == ""
    session.write("src/nn/implements/new-name.py")
    assert "Moved src/nn/implements/new-name.py" in session.call()


@pytest.mark.parametrize("call", [{"run_in_background": True}, {"command": "server &"}, {"command": "(server &)"}, {"command": "nohup server > log"}])
def test_after_a_call_that_starts_a_background_command_nothing_is_moved(session: Session, call: dict) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "It was not moved" in session.call(**call) and file.exists()
    later = session.write(f"{TOOLS}/join-lines.py")
    assert "It was not moved" in session.call() and later.exists()
    named = session.write(f"{TOOLS}/cut-lines.py")
    assert "Moved" in session.call(command=f"touch {TOOLS}/cut-lines.py") and not named.exists()


def test_an_ordinary_and_or_redirect_is_no_background_command(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "Moved" in session.call(command="make a && make b > log 2>&1 &> all\ncurl 'x?a=1&b=2'") and not file.exists()


def test_tool_state_in_nn_agents_is_told_when_the_call_names_it(session: Session) -> None:
    nn_agents = session.home / ".local/state/nn-agents"
    for name in ("sort_lines", "tools_managers", "tools_manager", "tools_manager-park.log"):
        (nn_agents / name).mkdir(parents=True)
    assert session.call() == ""
    note = session.call(
        command="ls ~/.local/state/nn-agents/sort_lines/x ~/.local/state/nn-agents/tools_managers ~/.local/state/nn-agents/tools_manager-park.log ~/.local/state/nn-agents/gone"
    )
    assert "~/.local/state/nn-agents/sort_lines breaks a rule" in note and "nn-agents/tools_managers breaks" in note
    assert "park.log" not in note and "gone" not in note


def test_a_failure_is_said_once_and_the_work_goes_on(session: Session, tmp_path: Path) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    note = session.call(nn_folder=tmp_path / "missing")
    assert note.startswith("new_file_check failed") and "FileNotFoundError" in note and "tell directory_structure_manager" in note and "git status" in note
    assert file.exists() and session.call(nn_folder=tmp_path / "missing") == ""
    assert "Moved" in session.call()


def test_outside_an_agents_worktree_nothing_happens(session: Session) -> None:
    stdout = io.StringIO()
    data = {"session_id": "s2", "cwd": str(session.home), "tool_name": "Bash", "tool_input": {}}
    assert main(io.StringIO(json.dumps(data)), stdout, session.home, str(session.home / "NN")) == 0
    assert stdout.getvalue() == "" and not (session.state / "s2.json").exists()


def test_the_calls_and_new_files_are_counted(session: Session) -> None:
    session.write(f"{TOOLS}/sort_lines.py")
    session.call()
    counts = json.loads((session.state / "s1.json").read_text())
    assert (counts["calls"], counts["new_files"], counts["worktree"]) == (2, 1, "tools_manager") and counts["max_ms"] > 0


def test_the_settings_run_the_hook_after_the_tools_that_make_files() -> None:
    entries = json.loads(SETTINGS.read_text())["hooks"]["PostToolUse"]
    commands = [(entry["matcher"], hook["command"]) for entry in entries for hook in entry["hooks"]]
    script = "src/nn/" + str(Path(new_file_check_hook.__file__)).split("/src/nn/")[1]
    assert [matcher for matcher, command in commands if script in command] == ["Bash|Edit|Write|NotebookEdit"]
