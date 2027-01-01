"""The hook in a real Git worktree: what it moves, what it only tells, what it never touches, and what it says when it fails."""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from nn.pinfo.directory_structure.path_rules.path_rules import GLOSSARY, ROSTER
from nn.tools.changed_files_check import changed_files_check_hook, judging
from nn.tools.changed_files_check.__main__ import main as run_command
from nn.tools.changed_files_check.changed_files_check_hook import LOG_FILE, MAX_FINDINGS_IN_NOTE, STATE_FOLDER, main
from nn.tools.changed_files_check.judging import EXPORT_MAPS, get_kept_file
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet

needs_proc = pytest.mark.skipif(not Path("/proc").exists(), reason="a Mac has no /proc, and there the hook moves nothing")
SETTINGS = Path(__file__).parents[5] / ".claude" / "settings.json"
TOOLS = "src/nn/tools"


def _git(folder: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=x", "-c", "user.email=x@example.com", *arguments], check=True, capture_output=True)


@pytest.fixture(scope="module")
def made_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("made") / "home"
    repo = home / "repo"
    files = {
        GLOSSARY: "| `__prompt` | A prompt. |\n| `__test` | A test. |\n",
        ROSTER: "| `tools_manager` | Tools. |\n",
        f"{TOOLS}/old-name.py": "old\n",
        ".gitignore": "ignored-files/\n",
    }
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    _git(repo, "init", "--quiet", "--template=")
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "--message", "x")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "worktree", "add", "--quiet", "-b", "tools_manager/task", str(home / "NN-worktrees" / "tools_manager"))  # as an agent's: .git is a file
    return home


def _copy_home(made_home: Path, tmp_path: Path) -> Path:
    home = Path(shutil.copytree(made_home, tmp_path / "home"))
    _git(home / "repo", "worktree", "repair", str(home / "NN-worktrees" / "tools_manager"))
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

    def call(self, command: str = "x", rule_sets: tuple[RuleSet, ...] = RULE_SETS, tool: str = "Bash", **arguments: object) -> str:
        """The note that the agent reads after this call, or ""."""
        stdout = io.StringIO()
        data = {"session_id": self.id, "cwd": "/", "hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": {"command": command, **arguments}}
        assert main(io.StringIO(json.dumps(data)), stdout, self.home, str(self.worktree), rule_sets) == 0
        if not stdout.getvalue():
            return ""
        output = json.loads(stdout.getvalue())["hookSpecificOutput"]
        assert output["hookEventName"] == "PostToolUse"
        return output["additionalContext"]

    def run_process(self, number: int, session_id: str, *command: str) -> Path:
        """Makes the hook see a running process."""
        folder = changed_files_check_hook.PROCESSES / str(number)
        folder.mkdir()
        (folder / "environ").write_bytes(f"HOME=/x\0CLAUDE_CODE_SESSION_ID={session_id}\0".encode())
        (folder / "cmdline").write_bytes("\0".join(command or ["server"]).encode())
        return folder

    def findings(self) -> list[dict]:
        return [json.loads(line) for line in (self.home / LOG_FILE).read_text().splitlines()]


@pytest.fixture
def session(made_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Session:
    """A session that has made one call already, on a computer where no process runs."""
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(changed_files_check_hook, "PROCESSES", tmp_path / "proc")
    session = Session(_copy_home(made_home, tmp_path))
    assert session.call() == ""
    return session


def test_a_wrong_name_is_moved_and_the_note_says_how_to_take_it_back(session: Session) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py", "content\n")
    note = session.call()
    new = session.worktree / TOOLS / "sort_lines.py"
    assert new.read_text() == "content\n" and not old.exists()
    assert f"Moved {TOOLS}/sort-lines.py to {TOOLS}/sort_lines.py" in note
    assert "underscores between their words" in note and "tell directory_structure_manager at once" in note
    assert f'keep_file {old} --reason "..."' in note and note.index("underscores between their words") < note.index("keep_file")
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
    assert "Compare the two" in note and "choose the right path" not in note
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
    assert "ask docs_manager, as the call-agent skill says, to rename the doc and its export together" in note and page.exists()


def test_the_export_maps_name_real_files_the_way_the_hook_looks_for_them() -> None:
    repo = SETTINGS.parents[1]
    for export_map in EXPORT_MAPS:
        paths = re.findall(r'"(src/nn/[^"]+\.md)"', (repo / export_map).read_text(encoding="utf-8"))
        assert any((repo / path).exists() for path in paths)


def _keep(session: Session, path: Path, reason: str = "The tool finds it only here.") -> int:
    return run_command(["keep_file", str(path), "--reason", reason], session.home, session.home)


def test_keep_file_brings_a_moved_file_back_and_no_later_session_finds_it(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    old = session.write(f"{TOOLS}/sort-lines__test.py", "first\n")
    assert "Moved" in session.call()
    old.write_text("written again\n")
    assert _keep(session, old) == 1 and old.read_text() == "written again\n"
    assert json.loads(capsys.readouterr().out)["output_state"] == "refused"
    old.unlink()
    assert _keep(session, old) == 0 and old.read_text() == "first\n"
    assert not (session.worktree / TOOLS / "tests/sort_lines__test.py").exists()
    kept = json.loads((session.worktree / get_kept_file(f"{TOOLS}/sort-lines__test.py")).read_text())
    assert kept["rules"] == ["path_rules.file_name", "path_rules.tests_folder"] and kept["reason"] == "The tool finds it only here."
    assert session.call() == ""
    session.id = "a-later-session"
    assert session.call() == "" and old.exists()
    assert [finding["action"] for finding in session.findings()] == ["moved", "moved", "kept", "kept"]


def test_keep_file_refuses_and_changes_nothing_without_a_broken_rule_a_file_or_a_reason(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    right = session.write(f"{TOOLS}/sort_lines.py")
    before = _files(session.worktree)
    assert _keep(session, right) == 1 and "No rule forbids" in capsys.readouterr().out
    assert _keep(session, session.worktree / TOOLS / "gone.py") == 1 and "No file is at" in capsys.readouterr().out
    with pytest.raises(SystemExit) as error:
        _keep(session, right, " ")
    assert error.value.code == 2 and _files(session.worktree) == before


def test_keep_file_leaves_a_moved_file_that_is_staged_at_its_new_path(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py")
    session.call()
    _git(session.worktree, "add", ".")
    assert _keep(session, old) == 1 and not old.exists()
    [reason] = json.loads(capsys.readouterr().out)["reasons"]
    subprocess.run(["bash", "-c", reason.split("run this again: ")[1]], cwd=session.home, check=True)
    assert _keep(session, old) == 0


def test_keep_file_refuses_if_the_path_was_taken_again_after_a_move_from_before_the_branch(session: Session) -> None:
    _git(session.worktree, "switch", "--quiet", "--detach")
    old = session.write(f"{TOOLS}/sort-lines.py", "first\n")
    session.call()
    _git(session.worktree, "switch", "--quiet", "--create", "tools_manager/later")
    old.write_text("second\n")
    assert _keep(session, old) == 1 and old.read_text() == "second\n"
    assert (session.worktree / TOOLS / "sort_lines.py").read_text() == "first\n"


@pytest.mark.parametrize("later", [["--create", "tools_manager/later"], ["--detach"]])
def test_keep_file_isnt_stopped_by_an_older_move_whose_file_is_on_main(session: Session, later: list[str]) -> None:
    _git(session.worktree, "switch", "--quiet", "--detach")
    old = session.write(f"{TOOLS}/sort-lines.py")
    session.call()
    _git(session.worktree, "add", ".")
    _git(session.worktree, "commit", "--quiet", "--message", "x")
    _git(session.worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(session.worktree, "switch", "--quiet", *later)
    old.write_text("another file\n")
    assert _keep(session, old) == 0 and old.read_text() == "another file\n"


def test_a_move_is_told_even_if_it_cannot_be_logged(session: Session) -> None:
    log = session.home / LOG_FILE
    log.mkdir(parents=True)
    session.write(f"{TOOLS}/sort-lines.py")
    note = session.call()
    assert f"Moved {TOOLS}/sort-lines.py" in note and "could not write to" in note and "keep this note" in note


def test_each_line_has_its_own_way_back_and_the_id_that_an_owner_needs(session: Session) -> None:
    files = [session.write(f"{TOOLS}/{name}-lines.py") for name in ("cut", "sort")]
    note = session.call()
    for file, finding in zip(files, session.findings(), strict=True):
        assert f"ID of the finding: {finding['id']}\n" in note and f'keep_file {file} --reason "..."\n' in note
        assert run_command(["mark_false_alarm", finding["id"]], session.home, session.home) == 0


def test_a_file_that_one_rule_moved_is_judged_once_by_a_rule_that_was_skipped(session: Session, make_rule_set, monkeypatch: pytest.MonkeyPatch) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    later = make_rule_set("return [Finding(change.path, 'a_rule', None, {'word': 'later'}) for change in changes]")
    run = judging.run_rule_set
    skipped = [True]

    def run_or_skip(rule_set: RuleSet, *arguments: object) -> list:
        if rule_set is later and skipped.pop() if skipped else False:
            raise judging._Skipped
        return run(rule_set, *arguments)

    monkeypatch.setattr(judging, "run_rule_set", run_or_skip)
    rule_sets = (later, *RULE_SETS)
    note = session.call(rule_sets=rule_sets)
    assert "Moved" in note and "didn't judge" not in note and not file.exists()
    assert f"{TOOLS}/sort_lines.py breaks a rule. Why later." in session.call(rule_sets=rule_sets) and session.call(rule_sets=rule_sets) == ""


def test_a_cut_off_last_line_of_the_log_takes_no_other_with_it(session: Session) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py")
    log = session.home / LOG_FILE
    log.parent.mkdir(parents=True)
    log.write_text('{"id": "ab')
    session.call()
    assert _keep(session, old) == 0 and old.exists()


def test_keep_file_finds_a_file_that_was_moved_before_its_branch_was_made(session: Session) -> None:
    _git(session.worktree, "switch", "--quiet", "--detach")
    old = session.write(f"{TOOLS}/sort-lines.py")
    assert "Moved" in session.call()
    _git(session.worktree, "switch", "--quiet", "--create", "tools_manager/later")
    assert _keep(session, old) == 0 and old.exists()


def test_a_surely_wrong_file_without_one_right_path_is_set_aside(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort_lines__HLD.md", "design\n")
    held = session.worktree / f"temp/wrong_place/{TOOLS}/sort_lines__HLD.md"
    note = session.call()
    assert held.read_text() == "design\n" and not file.exists() and session.findings()[0]["action"] == "set_aside"
    assert f"Set {TOOLS}/sort_lines__HLD.md aside" in note and f"mv -n {held} FOLDER/NAME" in note and "goes in the docs/" in note
    file.write_text("written again\n")
    assert session.call() == "" and file.exists()  # its maker wants it there
    file.unlink()
    assert _keep(session, file) == 0 and file.read_text() == "design\n" and not held.exists()


def test_what_is_already_set_aside_is_not_overwritten(session: Session) -> None:
    held = session.write(f"temp/wrong_place/{TOOLS}/sort_lines__HLD.md", "older\n")
    file = session.write(f"{TOOLS}/sort_lines__HLD.md", "newer\n")
    assert "breaks a rule" in session.call()
    assert (held.read_text(), file.read_text()) == ("older\n", "newer\n")


def test_a_new_session_hears_of_the_files_that_are_still_set_aside(session: Session) -> None:
    session.write(f"{TOOLS}/sort_lines__HLD.md")
    assert "Set " in session.call() and session.call() == ""
    session.id = "a-later-session"
    note = session.call()
    assert f"temp/wrong_place/{TOOLS}/sort_lines__HLD.md" in note and "set aside earlier" in note and session.call() == ""


def test_a_file_from_before_the_session_is_not_moved_later_either(made_home: Path, tmp_path: Path, make_rule_set, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first look ran out of time, so the file is judged only at the second call."""
    monkeypatch.setattr(changed_files_check_hook, "PROCESSES", tmp_path)
    monkeypatch.setattr(changed_files_check_hook, "TIME_FOR_RULES_S", 0)
    session = Session(_copy_home(made_home, tmp_path))
    older = session.write(f"{TOOLS}/sort-lines.py")
    assert session.call() == "" and older.exists()
    monkeypatch.setattr(changed_files_check_hook, "TIME_FOR_RULES_S", 4)
    assert "It was not moved" in session.call() and older.exists()


def test_a_move_that_fails_leaves_the_file_and_the_other_moves_are_told(session: Session, make_rule_set) -> None:
    answer = "'src/nn/tools/old-name.py/x.py' if 'cut' in change.path else 'src/nn/a/b/c/sort.py'"
    rules = make_rule_set(f"return [Finding(change.path, 'a_rule', {answer}, {{'word': 'not'}}, 'move') for change in changes]")
    session.write(f"{TOOLS}/a.py")
    blocked = session.write(f"{TOOLS}/cut.py")
    note = session.call(rule_sets=(rules,))
    assert "Moved src/nn/tools/a.py to src/nn/a/b/c/sort.py" in note and "failed" not in note and blocked.exists()
    assert {finding["action"] for finding in session.findings()} == {"moved", "told"}


def test_an_error_after_a_move_loses_neither_the_log_nor_the_state(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    session.write(f"{TOOLS}/cut-lines.py")
    session.write(f"{TOOLS}/sort-lines.py")
    move_file = changed_files_check_hook.move_file

    def fail_later(old: Path, new: Path) -> bool:
        if "sort" in old.name:
            raise MemoryError
        return move_file(old, new)

    monkeypatch.setattr(changed_files_check_hook, "move_file", fail_later)
    assert "changed_files_check failed" in session.call()
    assert next((finding["action"], finding["to"]) for finding in session.findings()) == ("moved", f"{TOOLS}/cut_lines.py")
    assert f"{TOOLS}/cut-lines.py" in json.loads((session.state / f"{session.id}.json").read_text())["moved_from"]


def test_the_command_that_moves_a_staged_file_works_as_written(session: Session) -> None:
    staged = session.write("src/nn/pages/cut_lines__test.py")
    _git(session.worktree, "add", "src/nn/pages")
    command = session.call().split("change whatever names it: ")[1].split("\n")[0]
    subprocess.run(["bash", "-c", command], check=True)
    listed = subprocess.run(["git", "-C", str(session.worktree), "ls-files", "src/nn/pages"], capture_output=True, text=True, check=True).stdout
    assert listed == "src/nn/pages/tests/cut_lines__test.py\n" and not staged.exists()


def test_a_problem_without_one_right_path_is_only_told(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort_lines__words.json")
    assert "choose the right path" in session.call()
    assert file.exists() and session.findings()[0]["action"] == "told"


def test_a_new_session_only_tells_about_the_files_it_finds(made_home: Path, tmp_path: Path) -> None:
    session = Session(_copy_home(made_home, tmp_path))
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
    own = session.write(f"{TOOLS}/sort-lines.py")
    assert (worktree / TOOLS / "cut-lines.py").exists() and session.call() == ""
    _git(worktree, "checkout", "--ours", ".")
    _git(worktree, "add", f"{TOOLS}/old-name.py")
    _git(worktree, "commit", "--quiet", "--message", "x")
    note = session.call()
    assert "Moved src/nn/tools/sort-lines.py" in note and "cut-lines" not in note and not own.exists()


def _run_script(session: Session, script: str = changed_files_check_hook.__file__) -> str:
    """What the hook prints when it runs as a program, as Claude Code runs it."""
    call = json.dumps({"session_id": session.id, "cwd": "/", "tool_name": "Bash", "tool_input": {}})
    environment = os.environ | {"HOME": str(session.home), "CLAUDE_PROJECT_DIR": str(session.worktree)}
    return subprocess.run([sys.executable, script], input=call, env=environment, capture_output=True, text=True, check=True).stdout


@needs_proc
def test_calls_at_the_same_moment_move_a_file_once_and_lose_no_count(session: Session) -> None:
    session.write(f"{TOOLS}/sort-lines.py")
    with ThreadPoolExecutor(8) as pool:
        notes = list(pool.map(lambda _: _run_script(session), range(8)))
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
    session.run_process(14, session.id, "/x/python", "/x/changed_files_check_hook.py")
    commands = [hook["command"] for entry in json.loads(SETTINGS.read_text())["hooks"]["PostToolUse"] for hook in entry["hooks"]]
    [launcher] = [command for command in commands if "changed_files_check" in command]
    session.run_process(16, session.id, "sh", "-c", launcher)
    reader = session.run_process(17, session.id, "python", "edit.py", "/x/changed_files_check_hook.py")
    (changed_files_check_hook.PROCESSES / "15").mkdir()  # it ended while the hook was looking
    file = session.write(f"{TOOLS}/sort-lines.py")
    note = session.call(command=f"touch {TOOLS}/sort-lines.py")
    assert "It was not moved" in note and "Once no command is still writing it" in note and file.exists()
    shutil.rmtree(server)
    assert session.write(f"{TOOLS}/cut-lines.py") and "It was not moved" in session.call()
    shutil.rmtree(reader)
    later = session.write(f"{TOOLS}/join-lines.py")
    assert "Moved" in session.call() and not later.exists()


@needs_proc
def test_a_real_command_that_outlives_its_shell_is_seen(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(changed_files_check_hook, "PROCESSES", Path("/proc"))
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
    "command",
    [
        "tmux -L trial new-session -d server",
        "cd /x\ntmux neww server",
        "tmux run-shell -b server",
        "tmux set-option -g history-limit 50000 \\; new-session -d server",
        "tmux list-sessions ';' new-window -d server",
        "cd /x\nsystemd-run --user server",
        "tmux -L trial \\\n  new-session -d server",
    ],
)
def test_after_a_command_whose_processes_cant_be_seen_nothing_is_moved(session: Session, command: str) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "It was not moved" in session.call(command=command) and file.exists()
    later = session.write(f"{TOOLS}/join-lines.py")
    assert "It was not moved" in session.call() and later.exists()


@pytest.mark.parametrize("command", ["tmux ls && uv run pytest", "tmux capture-pane -p -t x | grep running", "tmux ls; git diff new_branch"])
def test_a_look_at_tmux_starts_nothing(session: Session, command: str) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "Moved" in session.call(command=command) and not file.exists()


def test_a_file_whose_text_names_tmux_is_moved(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "Moved" in session.call(tool="Write", content="tmux new-session -d server") and not file.exists()


def test_where_running_commands_cant_be_listed_it_only_tells(session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(changed_files_check_hook, "PROCESSES", tmp_path / "missing")
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "It was not moved" in session.call() and file.exists()


def test_a_failure_of_the_hook_is_said_once_with_what_git_said(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    _git(session.worktree, "update-ref", "-d", "refs/remotes/origin/main")
    note = session.call()
    assert note.startswith("changed_files_check failed") and "origin/main" in note
    assert "tell tools_manager" in note and "git status --untracked-files=all" in note
    assert file.exists() and session.call() == ""
    _git(session.worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert "Moved" in session.call()


def _call_while_git_is_too_slow(session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    slow_git = tmp_path / "slow" / "git"
    slow_git.parent.mkdir()
    slow_git.write_text("#!/bin/sh\nexec sleep 20\n")
    slow_git.chmod(0o755)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", str(slow_git.parent), prepend=os.pathsep)
        assert session.call(command=command) == ""
    assert [finding["action"] for finding in session.findings()] == ["git_too_slow"]


def test_when_git_is_too_slow_the_hook_is_silent_and_the_next_call_judges_the_files(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    _call_while_git_is_too_slow(session, tmp_path, monkeypatch, "x")
    assert file.exists()
    assert "Moved" in session.call() and not file.exists()
    assert run_command(["rule_counts"], session.worktree, session.home) == 0
    counts = json.loads(capsys.readouterr().out)
    [rule] = [rule for rule in counts["rules"] if rule["rule"] == "path_rules.file_name"]
    assert (counts["unreadable_lines"], rule["put_right_by_the_check"], rule["open"]) == (0, 1, 0)


@pytest.mark.parametrize("command", ["tmux new-session -d server", "systemd-run --user server"])
def test_a_command_whose_processes_cant_be_seen_counts_also_when_git_was_too_slow(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    _call_while_git_is_too_slow(session, tmp_path, monkeypatch, command)
    assert "It was not moved" in session.call() and file.exists()


@pytest.fixture
def make_rule_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Makes a rule set of one rule, whose judge has the body given."""
    monkeypatch.syspath_prepend(tmp_path)

    def make(body: str, owner: str = "maker") -> RuleSet:
        name = f"rules_{uuid.uuid4().hex}"
        code = "import re\nfrom nn.tools.changed_files_check.rule_set_types import Finding\n\ndef judge(changes, file_lookup):\n    " + body.replace(
            "\n", "\n    "
        )
        (tmp_path / f"{name}.py").write_text(code)
        (tmp_path / f"{name}__messages.md").write_text("# Messages\n\n## a_rule\n\nWhy {word}.\n")
        return RuleSet(name, name, owner, frozenset({"hook"}))

    return make


@pytest.mark.parametrize(
    ("body", "cause"),
    [
        ("raise ValueError('broken')", "ValueError: broken"),
        ("while True:\n    pass", "stopped after"),
        ("while True:\n    try:\n        while True:\n            pass\n    except Exception:\n        pass", "stopped after"),
        ("re.match('(a+)+$', 'a' * 40 + 'b')", "stopped after"),
        ("return [Finding(change.path, 'no_such_rule') for change in changes]", "KeyError"),
    ],
)
def test_a_rule_set_that_fails_or_hangs_doesnt_stop_the_others(session: Session, make_rule_set, monkeypatch: pytest.MonkeyPatch, body: str, cause: str) -> None:
    # The good rule sets must be done in this time too, also on a busy computer. Only a rule set that hangs uses it up.
    monkeypatch.setattr(changed_files_check_hook, "TIME_FOR_RULES_S", 3 if cause == "stopped after" else 60)
    monkeypatch.setattr(changed_files_check_hook, "TIME_LIMIT_S", 90)  # for the whole call, in which the file must also be moved
    broken = make_rule_set(body)
    first = session.write(f"{TOOLS}/sort-lines.py")
    note = session.call(rule_sets=(*RULE_SETS, broken))
    assert "Moved" in note and not first.exists()
    assert f"the rules {broken.name} didn't judge your new files" in note and cause in note and "tell maker" in note
    second = session.write(f"{TOOLS}/join-lines.py")
    note = session.call(rule_sets=(broken, *RULE_SETS))
    assert "Moved" in note and "didn't judge" not in note and not second.exists()


def test_rule_sets_skipped_when_the_time_is_up_judge_the_files_at_the_next_call(session: Session, make_rule_set, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(changed_files_check_hook, "TIME_FOR_RULES_S", 0.3)
    file = session.write(f"{TOOLS}/sort-lines.py")
    hanging = make_rule_set("while True:\n    pass")
    note = session.call(rule_sets=(hanging, *RULE_SETS))
    assert f"the rules {hanging.name} didn't judge" in note and "path_rules didn't judge" not in note and file.exists()
    monkeypatch.setattr(changed_files_check_hook, "TIME_FOR_RULES_S", 5)
    assert "Moved" in session.call(rule_sets=(hanging, *RULE_SETS)) and not file.exists()


def test_a_rule_set_that_cant_be_imported_is_named(session: Session) -> None:
    session.write(f"{TOOLS}/sort-lines.py")
    note = session.call(rule_sets=(RuleSet("gone", "nn.no_such_module", "maker", frozenset({"hook"})), *RULE_SETS))
    assert "the rules gone didn't judge" in note and "ModuleNotFoundError" in note and "Moved" in note


def test_two_rule_sets_that_want_different_places_move_nothing(session: Session, make_rule_set) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    other = make_rule_set("return [Finding(change.path, 'a_rule', 'src/nn/other/sort.py', {'word': 'not'}, 'move') for change in changes]")
    note = session.call(rule_sets=(*RULE_SETS, other))
    assert file.exists() and f"{TOOLS}/sort_lines.py" in note and "src/nn/other/sort.py" in note
    assert "Why not." in note and "directory_structure_manager and maker" in note


def test_a_later_file_with_the_name_of_a_moved_one_is_judged(session: Session) -> None:
    session.write(f"{TOOLS}/sort_lines__test.py")
    assert "Moved" in session.call()
    second = session.write("src/nn/pages/sort_lines__test.py")
    assert "Moved" in session.call() and not second.exists()


def test_a_file_that_was_taken_back_and_then_moved_on_is_left_alone(session: Session) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py")
    assert "Moved" in session.call()
    (session.worktree / TOOLS / "sort_lines.py").rename(old)
    assert session.call() == ""
    (session.worktree / "src/nn/pages").mkdir()
    old.rename(session.worktree / "src/nn/pages/sort-lines.py")
    assert session.call() == "" and (session.worktree / "src/nn/pages/sort-lines.py").exists()


def test_a_session_that_starts_in_an_unfinished_merge_only_tells_about_older_files(made_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(changed_files_check_hook, "PROCESSES", tmp_path)
    session = Session(_copy_home(made_home, tmp_path))
    older = session.write(f"{TOOLS}/sort-lines.py")
    merge_head = session.home / "repo/.git/worktrees/tools_manager/MERGE_HEAD"
    merge_head.write_text("0" * 40)
    assert session.call() == ""
    merge_head.unlink()
    assert "It was not moved" in session.call() and older.exists()


def test_nothing_is_judged_in_a_conflicted_squash_merge(session: Session) -> None:
    _git(session.worktree, "switch", "--quiet", "--create", "theirs")
    session.write(f"{TOOLS}/old-name.py", "theirs\n")
    _git(session.worktree, "commit", "--quiet", "--all", "--message", "x")
    _git(session.worktree, "switch", "--quiet", "tools_manager/task")
    session.write(f"{TOOLS}/old-name.py", "ours\n")
    _git(session.worktree, "commit", "--quiet", "--all", "--message", "x")
    with pytest.raises(subprocess.CalledProcessError):
        _git(session.worktree, "merge", "--squash", "theirs")
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert session.call() == "" and file.exists()


def test_a_branchs_files_arent_new_after_its_squash_merge(session: Session) -> None:
    session.write(f"{TOOLS}/sort-lines.py")
    _git(session.worktree, "add", ".")
    _git(session.worktree, "commit", "--quiet", "--message", "x")
    _git(session.worktree, "update-ref", "refs/remotes/origin/main", _squash(session.worktree))
    assert session.call() == ""


def _squash(worktree: Path) -> str:
    """A commit on main with the branch's files, as GitHub's squash merge makes it."""
    names = ["-c", "user.name=x", "-c", "user.email=x@example.com"]
    arguments = ["commit-tree", "HEAD^{tree}", "-p", "origin/main", "-m", "squash"]
    return subprocess.run(["git", "-C", str(worktree), *names, *arguments], check=True, capture_output=True, text=True).stdout.strip()


def test_one_place_and_one_finding_without_a_place_only_tell(session: Session, make_rule_set) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    vague = make_rule_set("return [Finding(change.path, 'a_rule', None, {'word': 'so'}) for change in changes]")
    note = session.call(rule_sets=(*RULE_SETS, vague))
    assert file.exists() and "choose the right path" in note and "different places" not in note


def test_a_note_of_long_paths_stays_below_claude_codes_limit(session: Session) -> None:
    folder = "/".join(["a_folder_with_quite_a_long_name"] * 6)
    for number in range(MAX_FINDINGS_IN_NOTE):
        session.write(f"src/nn/{folder}/sort-lines-{number:02}__test.py")
    note = session.call()
    assert len(note) < 10_000 and "more files" in note and str(session.home / LOG_FILE) in note and "tell directory_structure_manager" in note


def test_a_long_note_is_cut_and_names_the_log(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(changed_files_check_hook, "MAX_FINDINGS_CHARACTERS", 100_000)
    for number in range(MAX_FINDINGS_IN_NOTE + 3):
        session.write(f"{TOOLS}/sort-lines-{number:02}.py")
    note = session.call()
    assert note.count("- Moved") == MAX_FINDINGS_IN_NOTE and "3 more files" in note and str(session.home / LOG_FILE) in note
    assert len(session.findings()) == MAX_FINDINGS_IN_NOTE + 3


def test_the_hook_loads_only_the_standard_library_the_shared_part_and_the_rule_sets() -> None:
    code = (
        "import sys; before = set(sys.modules)\n"
        "from importlib import import_module\n"
        "from nn.tools.changed_files_check import changed_files_check_hook\n"
        "from nn.tools.changed_files_check.rule_sets import RULE_SETS\n"
        "[import_module(rule_set.module) for rule_set in RULE_SETS]\n"
        "print(*(name for name in set(sys.modules) - before if name.partition('.')[0] not in sys.stdlib_module_names))"
    )
    loaded = set(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split())
    shared = "nn.tools.changed_files_check"
    folders = {shared, *(rule_set.module.rpartition(".")[0] for rule_set in RULE_SETS)}
    above = {".".join(folder.split(".")[:depth]) for folder in folders for depth in range(1, folder.count(".") + 2)}
    allowed = above | {"nn.common", "nn.common.program_run_log__common"}  # src/nn/__init__.py loads these
    assert {name for name in loaded if name not in allowed and name.rpartition(".")[0] not in folders} == set()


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
    script = "src/nn/" + str(Path(changed_files_check_hook.__file__)).split("/src/nn/")[1]
    assert [(event, matcher) for event, matcher, command in commands if script in command] == [
        ("PostToolUse", "Bash|Edit|Write|NotebookEdit"),
        ("PostToolUseFailure", "Bash"),
    ]


@needs_proc
@pytest.mark.parametrize(("event", "tool"), [*(("PostToolUse", tool) for tool in ("Bash", "Edit", "Write", "NotebookEdit")), ("PostToolUseFailure", "Bash")])
def test_the_command_in_the_settings_moves_a_file_and_does_nothing_without_the_script(session: Session, event: str, tool: str) -> None:
    hooks = [hook["command"] for entry in json.loads(SETTINGS.read_text())["hooks"][event] for hook in entry["hooks"]]
    [command] = [command for command in hooks if "changed_files_check" in command]
    environment = {"HOME": str(session.home), "CLAUDE_PROJECT_DIR": str(session.worktree), "PATH": "/usr/bin:/bin", "CLAUDE_CODE_SESSION_ID": session.id}
    call = json.dumps({"session_id": session.id, "cwd": "/", "hook_event_name": event, "tool_name": tool, "tool_input": {"file_path": "x"}})
    file = session.write(f"{TOOLS}/sort-lines.py")

    def run() -> str:
        return subprocess.run(["bash", "-c", command], input=call, env=environment, capture_output=True, text=True, check=True).stdout

    assert run() == "" and file.exists()
    main_checkout = session.home / "NN"
    script = main_checkout / "src/nn" / str(Path(changed_files_check_hook.__file__)).split("/src/nn/")[1]
    for name in (GLOSSARY, ROSTER):
        (main_checkout / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(session.worktree / name, main_checkout / name)
    script.parent.mkdir(parents=True, exist_ok=True)
    script.symlink_to(changed_files_check_hook.__file__)
    output = json.loads(run())["hookSpecificOutput"]
    assert "changed_files_check could not start" in output["additionalContext"] and output["hookEventName"] == event
    python = main_checkout / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    python.chmod(0o755)
    assert "Moved" in json.loads(run())["hookSpecificOutput"]["additionalContext"] and not file.exists()


def _files(folder: Path) -> dict[str, bytes]:
    """The text of each file below the folder, Git's own left out."""
    paths = (path for path in folder.rglob("*") if path.is_file() and ".git" not in path.relative_to(folder).parts)
    return {str(path.relative_to(folder)): path.read_bytes() for path in paths}


@pytest.mark.parametrize("name", ["sort lines's.py", "sort-$(touch x) `y`.py", 'sort-"lines".py', "sört-lines.py", "-sort-lines.py", "sort-\nlines.py"])
def test_a_file_with_a_strange_name_is_never_lost(session: Session, name: str) -> None:
    before = _files(session.worktree)
    old = session.write(f"{TOOLS}/{name}", "content\n")
    note = session.call()
    new = {path: text for path, text in _files(session.worktree).items() if path not in before}
    assert list(new.values()) == [b"content\n"]
    if not old.exists():
        [_, _, path, option, _] = shlex.split(note[note.index("changed_files_check keep_file ") :].partition("\nKeep a file")[0])
        assert run_command(["keep_file", path, option, "A trial."], session.home, session.home) == 0
        assert old.read_text() == "content\n"
        kept = session.worktree / get_kept_file(f"{TOOLS}/{name}")
        assert json.loads(kept.read_text())["reason"] == "A trial."
        kept.unlink()
    assert before.items() <= _files(session.worktree).items()


def test_of_two_files_that_belong_at_one_path_neither_is_lost(session: Session) -> None:
    session.write(f"{TOOLS}/sort-lines.py", "first\n")
    session.write(f"{TOOLS}/Sort-Lines.py", "second\n")
    before = _files(session.worktree)
    note = session.call()
    assert "sort-lines.py" in note and "Sort-Lines.py" in note
    assert sorted(_files(session.worktree).values()) == sorted(before.values())


def test_a_link_is_not_moved(session: Session) -> None:
    link = session.worktree / TOOLS / "sort-lines.py"
    link.symlink_to("old-name.py")
    session.call()
    assert link.is_symlink() and link.read_text() == "old\n"


def test_nothing_is_moved_through_a_link_that_leads_out_of_the_worktree(session: Session) -> None:
    outside = session.home / "outside"
    outside.mkdir()
    (session.worktree / TOOLS / "tests").symlink_to(outside)
    file = session.write(f"{TOOLS}/sort_lines__test.py", "content\n")
    session.call()
    assert list(outside.iterdir()) == [] and file.read_text() == "content\n"


@pytest.mark.parametrize("right_path", ["../blue_manager/sort.py", "/{home}/sort.py", f"{TOOLS}/../../../../sort.py", f"{TOOLS}/old-name.py/sort.py"])
def test_a_rule_set_cannot_send_a_file_where_it_may_not_go(session: Session, make_rule_set, right_path: str) -> None:
    right_path = right_path.replace("/{home}", str(session.home))
    before = set(_files(session.home))
    file = session.write(f"{TOOLS}/sort_lines.py", "content\n")
    note = session.call(rule_sets=(make_rule_set(f"return [Finding(change.path, 'a_rule', {right_path!r}, {{'word': 'not'}}, 'move') for change in changes]"),))
    assert file.read_text() == "content\n" and "failed" not in note
    assert "old-name.py/" in right_path or right_path not in note
    made = {path for path in set(_files(session.home)) - before if not path.startswith(".local/")}
    assert made == {str(file.relative_to(session.home))}


@pytest.mark.parametrize("body", ["return None", "return ['x']", "raise SystemExit(3)", "print('x')\nreturn []"])
def test_a_rule_set_that_answers_nonsense_doesnt_stop_the_others(session: Session, make_rule_set, capsys: pytest.CaptureFixture[str], body: str) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "Moved" in session.call(rule_sets=(make_rule_set(body), *RULE_SETS)) and not file.exists()
    assert capsys.readouterr().out == ""  # it would stand beside the one JSON object


@pytest.mark.parametrize("text", ["", "not JSON", "[]", "{}", '{"session_id": null, "tool_name": 3}', '{"session_id": "s3", "tool_name": "Bash"}'])
def test_input_that_is_damaged_stops_nothing(session: Session, text: str) -> None:
    before = _files(session.worktree)
    stdout = io.StringIO()
    assert main(io.StringIO(text), stdout, session.home, str(session.worktree), RULE_SETS) == 0
    assert stdout.getvalue() == "" or set(json.loads(stdout.getvalue())) == {"hookSpecificOutput"}
    assert _files(session.worktree) == before


def test_a_finding_that_was_told_is_not_told_again_after_a_change(session: Session) -> None:
    file = session.write(f"{TOOLS}/sort_lines__words.json")
    assert "breaks a rule" in session.call()
    file.write_text("another text, and longer\n")
    assert session.call() == ""


def test_what_the_step_does_not_judge_yet_and_what_main_has_is_left_alone(session: Session) -> None:
    session.write(f"{TOOLS}/old-name.py", "changed\n")
    _git(session.worktree, "switch", "--quiet", "--create", "theirs")
    session.write(f"{TOOLS}/cut-lines.py", "of main\n")
    _git(session.worktree, "add", f"{TOOLS}/cut-lines.py")
    _git(session.worktree, "commit", "--quiet", "--message", "x")
    _git(session.worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(session.worktree, "switch", "--quiet", "--create", "ours", "HEAD~1")
    copied = session.write(f"{TOOLS}/cut-lines.py", "of main\n")
    assert session.call() == "" and copied.exists()
    session.write(f"{TOOLS}/new_one.py")
    session.call()
    assert json.loads((session.state / f"{session.id}.json").read_text())["new_files"] == 1  # the copy isn't new


@pytest.mark.parametrize("command", ["rebase", "cherry-pick", "revert"])
def test_nothing_is_judged_while_git_waits_for_a_conflict(session: Session, command: str) -> None:
    worktree = session.worktree
    for text in ("second\n", "third\n"):
        session.write(f"{TOOLS}/old-name.py", text)
        _git(worktree, "commit", "--quiet", "--all", "--message", text)
    _git(worktree, "branch", "theirs")
    if command != "revert":
        _git(worktree, "reset", "--quiet", "--hard", "HEAD~2")
        session.write(f"{TOOLS}/old-name.py", "ours\n")
        _git(worktree, "commit", "--quiet", "--all", "--message", "x")
    arguments = {"rebase": ["rebase", "theirs"], "cherry-pick": ["cherry-pick", "theirs"], "revert": ["revert", "--no-edit", "HEAD~1"]}[command]
    with pytest.raises(subprocess.CalledProcessError):
        _git(worktree, *arguments)
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert session.call() == "" and file.exists()
    _git(worktree, command, "--abort")
    assert "Moved" in session.call() and not file.exists()


# keep_file and the holding folder


def _new_files(session: Session, before: dict[str, bytes]) -> dict[str, bytes]:
    return {path: text for path, text in _files(session.worktree).items() if path not in before}


def test_keep_file_brings_back_what_its_maker_has_changed_since(session: Session) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py", "first\n")
    other = session.write(f"{TOOLS}/join-lines.py", "other\n")
    session.call()
    moved = session.worktree / TOOLS / "sort_lines.py"
    moved.write_text("changed there\n")
    assert _keep(session, old) == 0
    assert (old.read_text(), moved.exists()) == ("changed there\n", False)
    assert not other.exists() and (session.worktree / TOOLS / "join_lines.py").read_text() == "other\n"


def test_keep_file_takes_a_path_from_the_top_of_the_worktree(session: Session) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py")
    session.call()
    assert run_command(["keep_file", f"{TOOLS}/sort-lines.py", "--reason", "A tool needs it."], session.worktree, session.home) == 0
    assert old.exists()


def test_keep_file_makes_the_folder_again_that_is_gone(session: Session) -> None:
    file = session.write("src/nn/new_tool/sort_lines__HLD.md", "design\n")
    session.call()
    assert not file.exists()
    file.parent.rmdir()
    assert _keep(session, file) == 0
    assert file.read_text() == "design\n"


def test_a_second_reason_takes_the_place_of_the_first_and_the_same_one_changes_nothing(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    _git(session.worktree, "add", ".")
    reason = 'It\'s "needed" by $(a tool)\nin caf\u00e9.'
    assert _keep(session, file) == 0
    assert _keep(session, file, reason) == 0
    assert json.loads((session.worktree / get_kept_file(f"{TOOLS}/sort-lines.py")).read_text())["reason"].split() == reason.split()
    assert session.call() == ""
    assert "took the place of an earlier one: The tool finds it only here." in capsys.readouterr().out
    logged = session.findings()
    assert _keep(session, file, reason) == 0 and json.loads(capsys.readouterr().out)["changed"] is False
    assert session.findings() == logged
    assert run_command(["check_path", f"{TOOLS}/sort-lines.py"], session.worktree, session.home) == 0


@pytest.mark.parametrize("obstacle", ["damaged", "link"])
def test_a_reason_file_that_cannot_be_read_is_not_overwritten(session: Session, obstacle: str) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py")
    session.call(command="tmux new-session")  # only told
    reason_file = session.write(get_kept_file(f"{TOOLS}/sort-lines.py"), "{damaged")
    if obstacle == "link":
        reason_file.rename(session.home / "elsewhere.json")
        reason_file.symlink_to(session.home / "elsewhere.json")
    assert _keep(session, file) == 1 and reason_file.read_text() == "{damaged"


def test_one_mistake_found_by_the_hook_before_the_branch_and_then_by_the_commit_check_counts_once(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    _git(session.worktree, "switch", "--quiet", "--detach")
    file = session.write(f"{TOOLS}/sort-lines.py")
    assert "It was not moved" in session.call(command="tmux new-session")
    _git(session.worktree, "switch", "--quiet", "--create", "tools_manager/later")
    _git(session.worktree, "add", ".")

    def count() -> dict[str, int]:
        assert run_command(["rule_counts"], session.worktree, session.home) == 0
        [rule] = [rule for rule in json.loads(capsys.readouterr().out)["rules"] if rule["rule"] == "path_rules.file_name"]
        return {name: number for name, number in rule.items() if isinstance(number, int) and number}

    assert count() == {"open": 1}  # logged on no branch, and not on main
    assert run_command(["check_changes", "--staged"], session.worktree, session.home) == 1 and capsys.readouterr()
    assert count() == {"open": 1}
    assert _keep(session, file) == 0 and capsys.readouterr()
    assert count() == {"kept": 1}


def test_a_file_that_a_moved_namesake_hid_at_the_first_call_is_not_moved_later(made_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(changed_files_check_hook, "PROCESSES", tmp_path / "proc")
    session = Session(_copy_home(made_home, tmp_path))
    (session.worktree / TOOLS / "old-name.py").unlink()
    older = session.write("src/nn/pages/old-name.py")
    assert session.call() == ""
    session.write(f"{TOOLS}/old-name.py", "old\n")
    assert "It was not moved" in session.call() and older.exists()


@pytest.mark.parametrize("hindrance", ["reasons_cannot_be_written", "moved_on", "folder", "gone", "another_worktree"])
def test_keep_file_changes_nothing_when_it_cannot_do_all(session: Session, hindrance: str) -> None:
    old = session.write(f"{TOOLS}/sort-lines.py", "content\n")
    session.call()
    new = session.worktree / TOOLS / "sort_lines.py"
    if hindrance == "reasons_cannot_be_written":
        session.write(f"{TOOLS}/changed_files_check/kept_files", "in the way\n")
    elif hindrance == "moved_on":
        new.rename(new.with_name("sorting.py"))
    elif hindrance == "folder":
        old.mkdir()
    elif hindrance == "gone":
        new.unlink()
    else:
        other = session.home / "NN-worktrees/other_manager"
        _git(session.home / "repo", "worktree", "add", "--quiet", "-b", "other_manager/task", str(other))
        old = other / f"{TOOLS}/sort-lines.py"
    before = _files(session.home / "NN-worktrees")
    try:
        code = _keep(session, old)
    except OSError as error:
        pytest.fail(f"it stopped with {error!r}")
    assert code in ((1, 2) if hindrance == "reasons_cannot_be_written" else (1,))
    assert _files(session.home / "NN-worktrees") == before


@pytest.mark.parametrize("where", ["outside", "through_a_link"])
def test_keep_file_reaches_nothing_outside_the_worktree(session: Session, tmp_path: Path, where: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sort-lines.py").write_text("another's\n")
    path = outside / "sort-lines.py"
    if where == "through_a_link":
        (session.worktree / TOOLS / "linked").symlink_to(outside)
        path = session.worktree / TOOLS / "linked/sort-lines.py"
    before = _files(session.worktree)
    assert _keep(session, path) in (1, 2)
    assert (_files(session.worktree), _files(outside)) == (before, {"sort-lines.py": b"another's\n"})


SET_ASIDE = "return [Finding(change.path, 'a_rule', None, {'word': 'so'}, 'set_aside') for change in changes]"


@pytest.mark.parametrize("why", ["staged", "link", "running", "holding_folder_leads_out", "holding_folder_is_a_file"])
def test_a_file_that_may_not_move_is_not_set_aside(session: Session, tmp_path: Path, make_rule_set, why: str) -> None:
    file = session.worktree / TOOLS / "some_file.py"
    if why == "link":
        file.symlink_to("old-name.py")
    else:
        file.write_text("content\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    if why == "staged":
        _git(session.worktree, "add", ".")
    elif why == "running":
        session.run_process(77, session.id)
    elif why == "holding_folder_leads_out":
        (session.worktree / "temp").symlink_to(outside)
    elif why == "holding_folder_is_a_file":
        session.write("temp", "in the way\n")
    before = _files(session.worktree)
    assert "some_file.py" in session.call(rule_sets=(make_rule_set(SET_ASIDE),))
    assert os.path.lexists(file)
    assert (_files(session.worktree), _files(outside)) == (before, {})


@pytest.mark.parametrize("other", ["None, {'word': 'not'}, 'tell'", "'src/nn/other/sort.py', {'word': 'not'}, 'move'"])
def test_a_file_that_another_rule_wants_something_else_for_is_not_set_aside(session: Session, make_rule_set, other: str) -> None:
    session.write(f"{TOOLS}/some_file.py", "content\n")
    before = _files(session.worktree)
    judge_otherwise = f"return [Finding(change.path, 'a_rule', {other}) for change in changes]"
    note = session.call(rule_sets=(make_rule_set(SET_ASIDE), make_rule_set(judge_otherwise)))
    assert "Why so." in note and "Why not." in note
    assert _files(session.worktree) == before


def test_a_file_that_two_rules_want_set_aside_is_set_aside(session: Session, make_rule_set) -> None:
    file = session.write(f"{TOOLS}/some_file.py", "content\n")
    note = session.call(rule_sets=(make_rule_set(SET_ASIDE), make_rule_set(SET_ASIDE.replace("'so'", "'not'"))))
    held = session.worktree / "temp/wrong_place" / TOOLS / "some_file.py"
    assert (held.read_text(), file.exists()) == ("content\n", False)
    assert "Why so." in note and "Why not." in note


@pytest.mark.parametrize("name", ["sort lines's.py", "sort-$(touch x) `y`.py", "s\u00f6rt.py", "-sort.py", "sort\nlines.py"])
def test_a_file_with_a_strange_name_is_set_aside_and_the_note_has_its_path(session: Session, make_rule_set, name: str) -> None:
    file = session.write(f"{TOOLS}/{name}", "content\n")
    note = session.call(rule_sets=(make_rule_set(SET_ASIDE),))
    held = session.worktree / "temp/wrong_place" / TOOLS / name
    assert (held.read_text(), file.exists()) == ("content\n", False)
    [move] = [line for line in note.replace("sort\nlines", "sort\0lines").splitlines() if "mv -n" in line]
    words = shlex.split(move[move.index("mv -n") :].replace("\0", "\n").split(" FOLDER/NAME")[0])
    assert words[-1] == str(held)


def test_the_hook_and_the_commit_check_count_a_mistake_once(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    session.write(f"{TOOLS}/sort-lines.py")
    _git(session.worktree, "add", ".")
    assert "It was not moved" in session.call()
    for _ in range(2):
        assert run_command(["check_changes", "--staged"], session.worktree, session.home) == 1
    [finding_id] = {finding["id"] for finding in session.findings()}
    before = _files(session.worktree)

    def count() -> dict[str, int]:
        capsys.readouterr()
        assert run_command(["rule_counts"], session.worktree, session.home) == 0
        [rule] = [rule for rule in json.loads(capsys.readouterr().out)["rules"] if rule["rule"] == "path_rules.file_name"]
        return {name: number for name, number in rule.items() if isinstance(number, int) and number}

    assert count() == {"open": 1}
    assert _keep(session, session.worktree / TOOLS / "sort-lines.py") == 0
    assert count() == {"kept": 1}
    log_before = (session.home / LOG_FILE).read_text()
    assert run_command(["mark_false_alarm", "00000000"], session.worktree, session.home) == 1
    assert (session.home / LOG_FILE).read_text() == log_before
    for _ in range(2):
        assert run_command(["mark_false_alarm", finding_id], session.worktree, session.home) == 0
    assert count() == {"false_alarm": 1}
    assert set(_new_files(session, before)) == {get_kept_file(f"{TOOLS}/sort-lines.py")}


@pytest.mark.parametrize("damage", ['{"id": "ab', "[]", "3", "caf\\xe9"], ids=["cut_off", "list", "number", "no_text"])
def test_a_line_of_the_log_that_cannot_be_read_stops_no_command(session: Session, capsys: pytest.CaptureFixture[str], damage: str) -> None:
    for name in ("sort-lines.py", "join-lines.py"):
        session.write(f"{TOOLS}/{name}")
    session.call()
    log = session.home / LOG_FILE
    first, second = log.read_bytes().splitlines()
    log.write_bytes(b"\n".join([first, damage.encode().replace(b"\\xe9", b"\xe9"), second]) + b"\n")
    assert _keep(session, session.worktree / TOOLS / "join-lines.py") == 0  # the first: findings are logged by path
    assert run_command(["mark_false_alarm", json.loads(second)["id"]], session.worktree, session.home) == 0
    capsys.readouterr()
    assert run_command(["rule_counts"], session.worktree, session.home) == 0
    output = json.loads(capsys.readouterr().out)
    [rule] = [rule for rule in output["rules"] if rule["rule"] == "path_rules.file_name"]
    assert output["unreadable_lines"] == 1
    assert (rule["kept"], rule["false_alarm"]) == (1, 1)


def test_a_long_program_file_is_named_once_a_session_and_only_if_the_branch_changes_it(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    def commit() -> None:
        _git(session.worktree, "add", ".")
        _git(session.worktree, "commit", "--quiet", "--message", "x")

    old, of_others, moved, grows = (f"{TOOLS}/{name}" for name in ("cut_lines.py", "join_lines.sh", "count_lines.py", "sort_lines.mjs"))
    for path in (old, of_others, moved):
        session.write(path, f"{path}\n" * 900)
    commit()
    session.write(of_others, "x\n" * 950)
    commit()
    _git(session.worktree, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(session.worktree, "reset", "--quiet", "--hard", "HEAD~1")  # main is ahead of the branch
    _git(session.worktree, "mv", moved, f"{TOOLS}/number_lines.py")
    commit()
    session.write(grows, "x\n" * 800)
    session.write(f"{TOOLS}/tests/sort_lines__test.py", "x\n" * 900)
    assert session.call() == ""

    session.write(old, "x\n" * 901)
    commit()
    session.write(grows, "x\n" * 801)
    before = _files(session.worktree)
    note = session.call()
    assert all(text in note for text in (old, "901", grows, "801", "tool_and_meta_tool_writing__AA", "keep_file"))
    assert re.search("before[^.]* merge", note) and "the manager who owns the file" in note  # when to split a new file, and who splits one of main's
    assert not any(text in note for text in (of_others, moved, "number_lines.py", "sort_lines__test.py"))
    assert session.call() == "" and _files(session.worktree) == before

    session.write(grows, "x\n" * 802)
    _git(session.worktree, "add", ".")
    for command in (["check_changes", "--staged"], ["check_changes", "--base", "origin/main"], ["check_path", grows]):
        if "--base" in command:
            commit()  # the merge gate judges what is committed: now a long file that main doesn't have
        assert run_command(command, session.worktree, session.home) == 0
        assert "length" not in capsys.readouterr().out
    assert _keep(session, session.worktree / old, "Its parts share one table.") == 0
    session.id = "a-later-session"
    note = session.call()
    assert grows in note and old not in note


def test_a_reason_for_a_long_file_does_not_excuse_its_wrong_name(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    file = session.write(f"{TOOLS}/sort-lines.py", "x\n" * 801)
    _git(session.worktree, "add", ".")

    def check_names() -> list[str]:
        capsys.readouterr()
        exit_code = run_command(["check_changes", "--staged"], session.worktree, session.home)
        rules = [finding["rule"] for finding in json.loads(capsys.readouterr().out)["findings"]]
        assert exit_code == bool(rules)
        return rules

    assert "should be" in session.call()  # the name comes first, and the length at the next call
    [command] = re.findall(r"nn\.tools\.changed_files_check (keep_file .+)", session.call())
    assert run_command(shlex.split(command.replace('"..."', '"Its parts share one table."')), session.home, session.home) == 0
    _git(session.worktree, "add", ".")
    assert check_names() == ["path_rules.file_name"]
    assert _keep(session, file) == 0  # without --rule: only the rules about the path, and the first reason stays
    _git(session.worktree, "add", ".")
    assert check_names() == [] and session.call() == ""

    other = session.write(f"{TOOLS}/join-lines.py", "x\n" * 801)
    _git(session.worktree, "add", ".")
    assert _keep(session, other) == 0
    session.call()
    session.id = "a-later-session"
    note = session.call()
    assert "join-lines.py" in note and "801" in note and "sort-lines.py" not in note  # and a reason for the name doesn't silence the length
