"""The hook in a real Git worktree: what it moves, what it only tells, what it never touches, and what it says when it fails."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from nn.PIA.directory_structure.new_file_check import new_file_check_hook
from nn.PIA.directory_structure.new_file_check.new_file_check_hook import EXPORT_MAPS, GLOSSARY, LOG_FILE, ROSTER, STATE_FOLDER, main

needs_proc = pytest.mark.skipif(not Path("/proc").exists(), reason="a Mac has no /proc, and there the hook moves nothing")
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
        self.id = uuid.uuid4().hex

    def write(self, path: str, text: str = "new\n") -> Path:
        file = self.worktree / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def call(self, command: str = "x", nn_folder: Path | None = None, tool: str = "Bash", **arguments: object) -> str:
        """The note that the agent reads after this call, or ""."""
        stdout = io.StringIO()
        data = {"session_id": self.id, "cwd": "/", "hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": {"command": command, **arguments}}
        assert main(io.StringIO(json.dumps(data)), stdout, self.home, str(self.worktree), nn_folder or self.worktree) == 0
        if not stdout.getvalue():
            return ""
        output = json.loads(stdout.getvalue())["hookSpecificOutput"]
        assert output["hookEventName"] == "PostToolUse"
        return output["additionalContext"]

    def run_process(self, number: int, session_id: str, command: str = "server") -> Path:
        """Makes the hook see a running process."""
        folder = new_file_check_hook.PROCESSES / str(number)
        folder.mkdir()
        (folder / "environ").write_bytes(f"HOME=/x\0CLAUDE_CODE_SESSION_ID={session_id}\0".encode())
        (folder / "cmdline").write_bytes(command.replace(" ", "\0").encode())
        return folder

    def findings(self) -> list[dict]:
        return [json.loads(line) for line in (self.home / LOG_FILE).read_text().splitlines()]


@pytest.fixture
def session(made_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Session:
    """A session that has made one call already, on a computer where no process runs."""
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(new_file_check_hook, "PROCESSES", tmp_path / "proc")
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
    assert f"mv -n {new} {old}" in note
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
    note = session.call()
    assert f"{TOOLS}/sort-lines.py should be {TOOLS}/sort_lines.py, but that file exists already" in note
    assert "Compare the two" in note and "move it yourself" not in note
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


@pytest.mark.parametrize("export_map", EXPORT_MAPS)
def test_an_export_of_a_google_doc_stays_where_the_next_export_looks_for_it(session: Session, export_map: str) -> None:
    page = session.write(f"{TOOLS}/sort__judge__prompt.md")
    session.write(export_map, json.dumps({f"{TOOLS}/sort__judge__prompt.md": "doc"}))
    note = session.call()
    assert "ask prose_info_manager with SendMessage to rename the doc and its export together" in note and page.exists()


def test_the_export_maps_name_real_files_the_way_the_hook_looks_for_them() -> None:
    repo = SETTINGS.parents[1]
    for export_map in EXPORT_MAPS:
        paths = re.findall(r'"(src/nn/[^"]+\.md)"', (repo / export_map).read_text(encoding="utf-8"))
        assert any((repo / path).exists() for path in paths)


def test_the_commands_in_the_notes_work_as_written(session: Session) -> None:
    old = session.write(f"{TOOLS}/sort-lines__test.py", "first\n")
    undo = session.call().split("To take it back: ")[1].split(" (it")[0]
    old.write_text("written again\n")
    subprocess.run(["bash", "-c", undo], check=False)
    assert old.read_text() == "written again\n"
    old.unlink()
    subprocess.run(["bash", "-c", undo], check=True)
    assert old.read_text() == "first\n"
    staged = session.write("src/nn/pages/cut_lines__test.py")
    _git(session.worktree, "add", "src/nn/pages")
    command = session.call().split("change whatever names it: ")[1].split("\n")[0]
    subprocess.run(["bash", "-c", command], check=True)
    listed = subprocess.run(["git", "-C", str(session.worktree), "ls-files", "src/nn/pages"], capture_output=True, text=True, check=True).stdout
    assert listed == "src/nn/pages/tests/cut_lines__test.py\n" and not staged.exists()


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


def test_a_folder_that_only_the_branch_has_can_be_renamed_with_a_plain_mv(session: Session) -> None:
    session.write("src/nn/pages/cut-lines.py")
    _git(session.worktree, "add", ".")
    _git(session.worktree, "commit", "--quiet", "--message", "x")
    session.call()
    (session.worktree / "src/nn/pages").rename(session.worktree / "src/nn/sheets")
    assert session.call() == "" and (session.worktree / "src/nn/sheets/cut-lines.py").exists()


def test_an_untracked_folder_that_the_session_saw_can_be_renamed(session: Session) -> None:
    session.write("src/nn/pages/cut_lines__words.json")
    assert "breaks a rule" in session.call()
    (session.worktree / "src/nn/pages").rename(session.worktree / "src/nn/sheets")
    assert session.call() == ""


def test_the_files_of_main_are_left_alone_in_the_middle_of_a_merge(session: Session) -> None:
    worktree = session.worktree
    _git(worktree, "switch", "--quiet", "--create", "theirs")
    session.write(f"{TOOLS}/cut-lines.py")
    session.write(f"{TOOLS}/old-name.py", "theirs\n")
    _git(worktree, "add", ".")
    _git(worktree, "commit", "--quiet", "--message", "x")
    _git(worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(worktree, "switch", "--quiet", "--create", "ours", "HEAD~1")
    session.write(f"{TOOLS}/old-name.py", "ours\n")
    _git(worktree, "commit", "--quiet", "--all", "--message", "x")
    with pytest.raises(subprocess.CalledProcessError):
        _git(worktree, "merge", "theirs")
    assert (worktree / TOOLS / "cut-lines.py").exists() and session.call() == ""


def test_calls_at_the_same_moment_move_a_file_once_and_lose_no_count(session: Session) -> None:
    session.write(f"{TOOLS}/sort-lines.py")
    with ThreadPoolExecutor(8) as pool:
        notes = list(pool.map(lambda _: session.call(), range(8)))
    assert sum("Moved" in note for note in notes) == 1 and len(session.findings()) == 1
    counts = json.loads((session.state / f"{session.id}.json").read_text())
    assert (counts["calls"], counts["new_files"]) == (9, 1)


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


def test_nothing_is_moved_while_a_command_of_the_session_is_running(session: Session) -> None:
    server = session.run_process(12, session.id)
    session.run_process(13, "another-session")
    session.run_process(14, session.id, "python /x/new_file_check_hook.py")
    (new_file_check_hook.PROCESSES / "15").mkdir()  # it ended while the hook was looking
    file = session.write(f"{TOOLS}/sort-lines.py")
    note = session.call(command=f"touch {TOOLS}/sort-lines.py")
    assert "It was not moved" in note and "Once no command is still writing it" in note and file.exists()
    shutil.rmtree(server)
    later = session.write(f"{TOOLS}/join-lines.py")
    assert "Moved" in session.call() and not later.exists()


@needs_proc
def test_a_real_command_that_outlives_its_shell_is_seen(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(new_file_check_hook, "PROCESSES", Path("/proc"))
    started = subprocess.run(
        ["bash", "-c", "setsid sleep 60 >/dev/null 2>&1 & echo $!"],
        env={**os.environ, "CLAUDE_CODE_SESSION_ID": session.id},
        capture_output=True,
        text=True,
        check=True,
    )
    file = session.write(f"{TOOLS}/sort-lines.py")
    try:
        assert "It was not moved" in session.call() and file.exists()
    finally:
        os.kill(int(started.stdout), signal.SIGKILL)


@pytest.mark.parametrize(
    "command", ["tmux -L trial new-session -d server", "cd /x\ntmux neww server", "tmux run-shell -b server", "cd /x\nsystemd-run --user server"]
)
def test_after_a_command_whose_processes_cant_be_seen_nothing_is_moved(session: Session, command: str) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "It was not moved" in session.call(command=command) and file.exists()
    later = session.write(f"{TOOLS}/join-lines.py")
    assert "It was not moved" in session.call() and later.exists()


def test_a_file_whose_text_names_tmux_is_moved(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "Moved" in session.call(tool="Write", content="tmux new-session -d server") and not file.exists()


def test_where_running_commands_cant_be_listed_it_only_tells(session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(new_file_check_hook, "PROCESSES", tmp_path / "missing")
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "It was not moved" in session.call() and file.exists()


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
    session.write(f"{TOOLS}/sort-lines.py")
    session.call()
    counts = json.loads((session.state / f"{session.id}.json").read_text())
    assert (counts["calls"], counts["new_files"], counts["worktree"]) == (2, 1, "tools_manager") and counts["max_ms"] > 0


def test_the_settings_run_the_hook_after_the_tools_that_make_files() -> None:
    hooks = json.loads(SETTINGS.read_text())["hooks"]
    commands = [(event, entry["matcher"], hook["command"]) for event in hooks for entry in hooks[event] if "matcher" in entry for hook in entry["hooks"]]
    script = "src/nn/" + str(Path(new_file_check_hook.__file__)).split("/src/nn/")[1]
    assert [(event, matcher) for event, matcher, command in commands if script in command] == [
        ("PostToolUse", "Bash|Edit|Write|NotebookEdit"),
        ("PostToolUseFailure", "Bash"),
    ]


@needs_proc
@pytest.mark.parametrize(("event", "tool"), [*(("PostToolUse", tool) for tool in ("Bash", "Edit", "Write", "NotebookEdit")), ("PostToolUseFailure", "Bash")])
def test_the_command_in_the_settings_moves_a_file_and_does_nothing_without_the_script(session: Session, event: str, tool: str) -> None:
    hooks = [hook["command"] for entry in json.loads(SETTINGS.read_text())["hooks"][event] for hook in entry["hooks"]]
    [command] = [command for command in hooks if "new_file_check" in command]
    environment = {"HOME": str(session.home), "CLAUDE_PROJECT_DIR": str(session.worktree), "PATH": "/usr/bin:/bin", "CLAUDE_CODE_SESSION_ID": session.id}
    call = json.dumps({"session_id": session.id, "cwd": "/", "hook_event_name": event, "tool_name": tool, "tool_input": {"file_path": "x"}})
    file = session.write(f"{TOOLS}/sort-lines.py")

    def run() -> str:
        return subprocess.run(["bash", "-c", command], input=call, env=environment, capture_output=True, text=True, check=True).stdout

    assert run() == "" and file.exists()
    main_checkout = session.home / "NN"
    script = main_checkout / "src/nn" / str(Path(new_file_check_hook.__file__)).split("/src/nn/")[1]
    for name in (GLOSSARY, ROSTER):
        (main_checkout / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(session.worktree / name, main_checkout / name)
    script.parent.mkdir(parents=True, exist_ok=True)
    script.symlink_to(new_file_check_hook.__file__)
    output = json.loads(run())["hookSpecificOutput"]
    assert "new_file_check could not start" in output["additionalContext"] and output["hookEventName"] == event
    python = main_checkout / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    python.chmod(0o755)
    assert "Moved" in json.loads(run())["hookSpecificOutput"]["additionalContext"] and not file.exists()
