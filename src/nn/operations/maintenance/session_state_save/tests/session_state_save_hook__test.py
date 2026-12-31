from __future__ import annotations

import json
import os
import re
import resource
import signal
import subprocess
import sys
import tarfile
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.session_state_save.session_state_save_hook import run_session_state_save_hook

Files = dict[str, tuple[int, bytes]]
Line = dict[str, Any]
PACIFIC = timezone(timedelta(hours=-8))
LINE_FIELDS = {"time", "session_id", "tool_use_id", "saved_new", "tar", "worktree", "head", "branch", "uncommitted", "temp_gone"}
REPO = Path(__file__).parents[6]
runs_the_process = pytest.mark.skipif(sys.platform != "linux", reason="on the Mac the hook ends without saving, on purpose")


# What Claude Code gives the hook on stdin, besides the session's ID
PUSH: Line = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git push"}}
START: Line = {"hook_event_name": "SessionStart", "source": "startup"}


class Session:
    """A temporary home folder with an agent's worktree, a real Git repository, and its two temporary folders.

    The hook gets the real time unless a test sets another, because a file's status-change time is always real.
    """

    def __init__(self, home: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
        self.home = home
        self.capfd = capfd
        self.state = home / ".local/state/nn-agents"
        self.temp = self.state / "claude_tmp/one"
        self.worktree = home / "NN-worktrees/one"
        self.worktree_temp = self.worktree / "temp"
        self.errors = self.state / "maintenance_manager/session_state_save_errors.log"
        self.environment = {"CLAUDE_CODE_TMPDIR": str(self.temp), "CLAUDE_PROJECT_DIR": str(self.worktree)}
        self.transcript = home / "transcript.jsonl"
        self.clock: datetime | None = None
        self.calls = 0
        self.id = "session-1"
        for name, value in {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}.items():
            monkeypatch.setenv(name, value)
        self.temp.mkdir(parents=True)
        # What makes a folder count as a copy of the NN repo, which is left out of a temporary folder, but the worktree isn't.
        self.write(self.worktree / "pyproject.toml", b"[project]")
        self.write(self.worktree / "src/nn/a.py", b"a")
        self.write(self.worktree / "src/nn/b.py", b"b")
        self.write(self.worktree / ".gitignore", b".venv\n/temp/\n")
        self.git("init", "--quiet", "--initial-branch=task")
        self.commit()

    def write(self, path: Path, content: bytes) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def git(self, *arguments: str) -> str:
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(self.worktree), *arguments]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self) -> None:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "x")

    @property
    def kept(self) -> Path:
        return self.state / f"agent_temp_files_kept/session_{self.id}"

    def lines(self) -> list[Line]:
        moments = self.kept / "moments.jsonl"
        return [json.loads(line) for line in moments.read_text().splitlines()] if moments.exists() else []

    def call(self, command: str = "git push", tool: str = "Bash", tool_input: Line | None = None) -> None:
        """Run the hook before a call of a tool. It must print nothing."""
        self.calls += 1
        self.called_at = self.clock or datetime.now(PACIFIC)
        self._run(PUSH | {"tool_use_id": f"call-{self.calls}", "tool_name": tool, "tool_input": tool_input or {"command": command}})

    def start(self) -> None:
        """Run the hook at the start of the session. It must print nothing."""
        self.called_at = self.clock or datetime.now(PACIFIC)
        self._run(START)

    def _run(self, call: Line) -> None:
        run_session_state_save_hook(
            call | {"session_id": self.id, "transcript_path": str(self.transcript)}, home=self.home, environment=self.environment, now=self.called_at
        )
        assert self.capfd.readouterr() == ("", "")

    def moment(self, at_start: bool = False) -> Line:
        """Run the hook before a push or at a start, and return the line that it adds, after checking that line against the facts."""
        lines, tar_files = self.lines(), self.tar_files()
        errors = self.errors.read_text() if self.errors.exists() else ""
        self.start() if at_start else self.call()
        assert (self.errors.read_text() if self.errors.exists() else "") == errors
        assert self.lines()[:-1] == lines
        line = self.lines()[-1]
        assert set(line) >= LINE_FIELDS
        assert abs(datetime.fromisoformat(line["time"]) - self.called_at) < timedelta(seconds=1)
        assert (line["session_id"], line["tool_use_id"], line["worktree"]) == (self.id, None if at_start else f"call-{self.calls}", str(self.worktree))
        assert line["head"] == self.git("rev-parse", "HEAD")
        new = self.tar_files() - tar_files
        assert line["saved_new"] is bool(new) and len(new) <= 1
        assert line["tar"] == max(self.tar_files(), default=None) and (not new or new == {line["tar"]})
        return line

    def tar_files(self) -> set[str]:
        return {path.name for path in self.kept.glob("*.tar.gz")}

    def saved(self, tar_name: str) -> Files:
        """The modification time and content of each file in a tar file, by its path inside the home folder."""
        files: Files = {}
        with tarfile.open(self.kept / tar_name, "r:gz") as archive:
            for member in archive:
                if not member.isdir():
                    content = archive.extractfile(member) if member.isreg() else None
                    assert content, f"{member.name} isn't a file"
                    files[os.path.normpath(member.name)] = (int(member.mtime), content.read())
        return files

    def temporary(self) -> Files:
        """The temporary files that a moment should have now, in a test whose files are all kept unless they are too large."""
        paths = [*self.temp.rglob("*"), *self.worktree_temp.rglob("*")]
        return self.files(*(path for path in paths if path.is_file() and path.stat().st_size <= 1_000_000))

    def files(self, *paths: Path) -> Files:
        """What a tar file should hold of these files."""
        return {str(path.relative_to(self.home)): (int(path.stat().st_mtime), path.read_bytes()) for path in paths}

    def reopened(self, line: Line) -> tuple[Files, dict[str, bytes | str]]:
        """The temporary files, and the uncommitted files of the worktree, as the contract says how to get them back from a line."""
        temporary: Files = {}
        lines = self.lines()
        for earlier in lines[: lines.index(line) + 1]:
            for name in earlier["temp_gone"]:
                temporary.pop(name, None)
            if earlier["saved_new"]:
                for name, entry in self.saved(earlier["tar"]).items():
                    if any((self.home / name).is_relative_to(folder) for folder in (self.temp, self.worktree_temp)):
                        temporary[name] = entry
        inside_home = self.worktree.relative_to(self.home)
        uncommitted = {
            name: tar_name if tar_name in ("deleted", "left_out") else self.saved(tar_name)[str(inside_home / name)][1]
            for name, tar_name in line["uncommitted"].items()
        }
        return temporary, uncommitted


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> Session:
    return Session(tmp_path, monkeypatch, capfd)


# Which calls are moments

MOMENTS = [
    "cd ~/NN && git add -A && git commit -qm x",
    *(f"git {verb} x" for verb in ("push", "merge", "cherry-pick", "revert")),
    *(f"gh pr {verb} 7" for verb in ("create", "edit", "ready", "comment", "merge", "close", "reopen", "review", "update-branch")),
    "gh api -X POST repos/o/r/issues/1/comments -f body=hi",
    "gh api repos/o/r/pulls/1 --method PATCH -f title=x",
    "gh api -X PUT repos/o/r/x",
    "gh api --method DELETE repos/o/r/x",
    *(f"gh api repos/o/r/issues/1/comments {option}" for option in ("-f body=hi", "-F n=1", "--field n=1", "--raw-field body=hi", "--input body.json")),
    "git push; ls",
    "(git push)",
    "gh pr \\\n  comment 7 --body hi",
    # Any run of an NN module, the merge gate or nn-gdocs, also one that only reads
    "uv run python -m nn.tools.meta_tools.rename_or_move_everywhere plan names.json --docs_file docs.json --plan_file plan.json",
    "sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate_app_keys",
    'GATE="/usr/local/bin/nn-merge-gate"; sudo -n -u nn-merge-gate "$GATE" review 7',
    "~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account claude read DOC",
    'G="$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs --account claude"; $G doc_change_list_apply DOC --changes f',
]
OTHER_COMMANDS = [
    "ls",
    "git status",
    "git log --oneline -3",
    "gh pr view 7",
    "gh pr checks 7",
    "gh api repos/o/r/pulls/1",
    "uv run python -m pytest",
]


@pytest.mark.parametrize("command", MOMENTS)
def test_command_that_may_change_what_others_see_is_a_moment(session: Session, command: str) -> None:
    session.call(command)
    assert [line["tool_use_id"] for line in session.lines()] == ["call-1"]


@pytest.mark.parametrize("command", OTHER_COMMANDS)
def test_other_command_does_nothing(session: Session, command: str) -> None:
    session.write(session.temp / "a", b"a")
    before = set(session.home.rglob("*"))
    session.call(command)
    assert set(session.home.rglob("*")) == before


def test_every_nn_gdocs_tool_is_a_moment(session: Session) -> None:
    for name in ("read", "edit_replace"):
        session.call(tool=f"mcp__nn-gdocs__gdocs_{name}", tool_input={"doc": "D"})
    assert [line["tool_use_id"] for line in session.lines()] == ["call-1", "call-2"]


@pytest.mark.parametrize("folder", [None, "/tmp", "HOME/.local/state/nn-agents/claude_tmp", "HOME/elsewhere/claude_tmp/one"])
def test_session_with_another_temporary_folder_is_left_alone(session: Session, folder: str | None) -> None:
    session.environment["TMPDIR"] = session.environment.pop("CLAUDE_CODE_TMPDIR")  # which doesn't count
    if folder:
        session.environment["CLAUDE_CODE_TMPDIR"] = folder.replace("HOME", str(session.home))
    before = set(session.home.rglob("*"))
    session.call()
    session.start()
    assert set(session.home.rglob("*")) == before


# What a moment saves


def test_first_moment_saves_every_file_except_those_left_out(session: Session) -> None:
    temp, worktree = session.temp, session.worktree
    kept = [
        session.write(temp / "s/scratchpad/draft.md", b"draft"),
        session.write(temp / "just small enough", os.urandom(1_000_000)),
        session.write(temp / """it's a "log" $HOME;\n1""", b"odd name"),
        session.write(worktree / "src/nn/a.py", b"changed"),
        session.write(worktree / "new/nöw \n1.md", b"untracked"),
        session.write(worktree / "new/.cache/x", b"a folder that is left out only of the temporary folder"),
        session.write(worktree / "staged.md", b"staged"),
    ]
    ignored = session.write(session.worktree_temp / "folder/script.py", b"ignored by Git, but temporary")
    os.utime(kept[0], (1_000_000_000, 1_000_000_000))
    session.git("add", "staged.md")
    (worktree / "src/nn/b.py").unlink()
    secret = session.write(session.home / "secret", b"outside")
    for name in ("auth.json", "claude.json.backup", "a.key", ".git/config", "node_modules/a", "copy/pyproject.toml", "copy/src/nn/a.py"):
        session.write(temp / name, b"no")
        session.write(session.worktree_temp / name, b"no")
    for folder in (temp, session.worktree_temp):
        session.write(folder / "too large", os.urandom(1_000_001))
        (folder / "link").symlink_to(secret)
    left_out = ["large.bin", "link", "nn.pem", ".credentials.json", "unreadable", "another repo"]
    session.write(worktree / "large.bin", os.urandom(1_000_001))
    (worktree / "link").symlink_to(secret)
    for name in left_out[2:5]:
        session.write(worktree / name, b"no")
    (worktree / "unreadable").chmod(0)
    session.write(worktree / "another repo/a", b"no")
    subprocess.run(["git", "init", "--quiet", str(worktree / "another repo")], check=True)
    session.write(worktree / ".venv/lib/a.py", b"ignored by Git")
    before = os.umask(0o022)
    try:
        line = session.moment()
    finally:
        os.umask(before)
    assert line["tar"] == f"{session.called_at.astimezone(UTC):%Y-%m-%dT%H%M%SZ}.tar.gz"
    assert line["branch"] == "task"
    assert session.saved(line["tar"]) == session.files(*kept, ignored)
    uncommitted = {str(path.relative_to(worktree)): line["tar"] for path in kept[3:]}
    assert {os.path.normpath(name): where for name, where in line["uncommitted"].items()} == uncommitted | dict.fromkeys(left_out, "left_out") | {
        "src/nn/b.py": "deleted"
    }
    assert all(path.stat().st_mode & 0o077 == 0 for path in session.kept.iterdir())


def test_each_moment_can_be_reopened_after_later_ones(session: Session) -> None:
    temp, worktree = session.temp, session.worktree
    now: dict[str, bytes | str] = {}
    expected: list[tuple[Line, Files, dict[str, bytes | str]]] = []

    def moment(saves: list[Path], at_start: bool = False) -> None:
        line = session.moment(at_start)
        assert (session.saved(line["tar"]) if line["saved_new"] else {}) == session.files(*saves)
        expected.append((line, session.temporary(), dict(now)))

    moment([], at_start=True)  # there is nothing to save yet
    assert expected[0][0]["tar"] is None
    draft, notes = session.write(temp / "draft", b"1"), session.write(temp / "folder/notes", b"n")
    source = session.write(worktree / "src/nn/a.py", b"a1")
    now["src/nn/a.py"] = b"a1"
    moment([draft, notes, source])
    moment([], at_start=True)  # nothing changed, and the session was compacted
    assert expected[2][0]["tar"] == expected[1][0]["tar"]
    session.write(draft, b"2")
    os.utime(draft, (1_000_000_000, 1_000_000_000))  # it changed, although its modification time is old
    moment([draft])
    (temp / "folder").rename(temp / "renamed")  # its file didn't change, but is at a new path
    moment([temp / "renamed/notes"])
    in_worktree = session.worktree_temp / "folder/notes"
    in_worktree.parent.mkdir(parents=True)
    (temp / "renamed/notes").rename(in_worktree)  # to the other temporary folder
    session.write(draft, bytes(1_000_001))  # too large now
    moment([in_worktree])
    session.write(in_worktree, b"n2")
    moment([in_worktree])
    in_worktree.unlink()
    moment([])
    session.write(draft, b"3")
    moment([draft])
    session.write(source, b"a2")
    now["src/nn/a.py"] = b"a2"
    moment([source])
    session.commit()
    now.clear()
    moment([])  # nothing is uncommitted
    session.git("reset", "--soft", "HEAD~1")  # an unchanged file is uncommitted again
    now["src/nn/a.py"] = b"a2"
    line = session.moment()
    assert session.reopened(line)[1] == now
    session.git("checkout", "--quiet", "--detach")
    session.git("mv", "--force", "src/nn/b.py", "src/nn/c.py")
    now |= {"src/nn/b.py": "deleted", "src/nn/c.py": b"b"}
    line = session.moment()
    assert line["branch"] == "HEAD"
    assert session.reopened(line)[1] == now
    for line, temporary, uncommitted in expected:
        assert session.reopened(line) == (temporary, uncommitted)


def test_each_session_saves_everything_at_its_first_moment(session: Session) -> None:
    draft = session.write(session.temp / "draft", b"1")
    session.moment()
    session.id = "session-2"
    assert session.saved(session.moment()["tar"]) == session.files(draft)


@pytest.mark.parametrize(
    "first_line", [b'{"type": "summary"}\n', b'{"type": "user", "timestamp": "2020-01-01T00:00:00.000Z", "mess'], ids=["no time yet", "unfinished"]
)
def test_scratch_files_older_than_the_session_are_left_out_until_they_change(session: Session, first_line: bytes) -> None:
    def pause() -> None:
        time.sleep(0.05)  # so that the times of two files, or of a file and the session, differ

    scratch = session.temp / f"claude-{os.getuid()}/s/7"
    older, changed_later, deleted_later = (session.write(scratch / name, b"old") for name in ("older", "folder/changed later", "deleted later"))
    others = [session.write(session.temp / "notes", b"n"), session.write(session.worktree_temp / "draft", b"d")]  # as old, but no scratch files
    session.write(session.transcript, first_line)
    pause()
    line = session.moment(at_start=True)
    assert (session.saved(line["tar"]), line["temp_gone"]) == (session.files(*others), [])
    pause()
    began = datetime.now(UTC)
    pause()
    own, copied = session.write(scratch / "own", b"1"), session.write(scratch / "copied", b"2")
    os.utime(copied, (1_000_000_000, 1_000_000_000))  # it is new here, although its modification time is old
    deleted_later.unlink()
    pause()
    times = [f'{{"timestamp": "{at:%Y-%m-%dT%H:%M:%S.%f}Z"}}\n' for at in (began, datetime.now(UTC))]
    session.write(session.transcript, ('{"type": "summary"}\n' + "".join(times)).encode())
    line = session.moment()
    assert (session.saved(line["tar"]), line["temp_gone"]) == (session.files(own, copied), [])
    session.write(changed_later, b"new")
    own.unlink()
    line = session.moment()
    assert (session.saved(line["tar"]), line["temp_gone"]) == (session.files(changed_later), [str(own.relative_to(session.home))])
    assert older.exists()


@pytest.mark.parametrize("later", [0, -3600])
def test_tar_file_is_named_a_second_after_the_newest_if_the_time_is_not_later(session: Session, later: int) -> None:
    first = session.write(session.temp / "draft", b"1")
    session.clock = datetime.now(PACIFIC)
    old = session.moment()["tar"], session.files(first)
    session.write(first, b"2")
    next_second = session.clock.astimezone(UTC) + timedelta(seconds=1)
    session.clock += timedelta(seconds=later)
    assert session.moment()["tar"] == f"{next_second:%Y-%m-%dT%H%M%SZ}.tar.gz"
    assert session.saved(old[0]) == old[1]


# Failures


def test_failed_save_is_logged_and_made_up_for_by_the_next(session: Session) -> None:
    draft, notes = session.write(session.temp / "draft", b"1"), session.write(session.temp / "notes", b"n")
    session.moment()
    source = session.write(session.worktree / "src/nn/a.py", b"a1")
    session.write(draft, b"2")
    kept = session.kept.rename(session.home / "aside")
    session.kept.write_bytes(b"a file where the folder should be")
    session.call()
    (line,) = session.errors.read_text().splitlines()
    assert "session-1" in line and "call-2" in line
    session.kept.unlink()
    kept.rename(session.kept)
    assert len(session.lines()) == 1
    session.write(notes, b"n2")
    assert session.saved(session.moment()["tar"]) == session.files(draft, notes, source)


def test_moments_after_a_line_that_was_cut_off_are_saved(session: Session) -> None:
    session.write(session.temp / "draft", b"1")
    deleted = session.write(session.temp / "deleted", b"d")
    for _ in range(8):  # so that moments.jsonl is larger than any other file that the hook or git writes
        session.moment()
    moments = session.kept / "moments.jsonl"
    whole = moments.read_bytes()
    deleted.unlink()
    session.write(session.temp / "notes", b"n")
    source = session.write(session.worktree / "src/nn/a.py", b"changed")
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (len(whole) + 50, limits[1]))  # the next line is cut off after 50 bytes, as on a full disk
    try:
        session.call()
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    assert session.errors.exists()
    cut_off = moments.read_bytes()
    assert cut_off.startswith(whole) and len(whole) < len(cut_off) <= len(whole) + 50, "no line was cut off"

    session.call()
    session.call()
    added = moments.read_bytes().removeprefix(whole).splitlines(keepends=True)[-2:]
    assert [json.loads(line)["tool_use_id"] for line in added] == ["call-10", "call-11"]
    moments.write_bytes(whole + b"".join(added))  # a line that was cut off counts as not there
    for line in session.lines()[-2:]:
        assert session.reopened(line) == (session.temporary(), {"src/nn/a.py": source.read_bytes()})


# As Claude Code runs it


def _hooks(event: str) -> list[tuple[str, Line]]:
    """The entries in the repo's settings that run this hook, each with its matcher."""
    entries = json.loads((REPO / ".claude/settings.json").read_text())["hooks"][event]
    return [(entry.get("matcher", ""), hook) for entry in entries for hook in entry["hooks"] if "session_state_save_hook" in hook["command"]]


def _start(session: Session, call: Line) -> subprocess.Popen[str]:
    """Start the hook with the command in the repo's settings, in a home folder whose ~/NN is this repo. It waits for the end of its input."""
    python = session.home / "NN/.venv/bin/python"
    if not python.exists():
        session.write(python, f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'.encode()).chmod(0o755)
        (session.home / "NN/src").symlink_to(REPO / "src")
    [(_, hook)] = _hooks(call["hook_event_name"])
    environment = {name: value for name, value in os.environ.items() if name != "TMPDIR"} | session.environment | {"HOME": str(session.home)}
    pipes: dict[str, Any] = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    process = subprocess.Popen(hook["command"], shell=True, env=environment, text=True, cwd=session.worktree, start_new_session=True, **pipes)
    assert process.stdin
    process.stdin.write(json.dumps(call | {"session_id": session.id}))
    process.stdin.flush()
    return process


def _end_input(process: subprocess.Popen[str]) -> None:
    assert process.stdin
    process.stdin.close()
    process.stdin = None  # so that communicate() doesn't use it


def _signal_while_it_saves(session: Session, sent: signal.Signals) -> subprocess.Popen[str]:
    """Start the hook before a push, and send it a signal when it has written the first megabyte of its tar file."""
    process = _start(session, PUSH | {"tool_use_id": "signalled"})
    _end_input(process)
    while process.poll() is None and not any(path.is_file() and path.stat().st_size > 1_000_000 for path in session.kept.rglob("*")):
        time.sleep(0.001)
    assert process.poll() is None, "the hook ended before the test could send the signal"
    os.killpg(process.pid, sent)
    return process


def test_settings_run_the_hook_before_the_calls_that_can_be_moments_and_in_the_background_at_each_start() -> None:
    [(tools, _)] = _hooks("PreToolUse")
    assert all(re.fullmatch(tools, tool) for tool in ("Bash", "mcp__nn-gdocs__gdocs_edit_replace"))
    [(sources, hook)] = _hooks("SessionStart")
    assert not sources or all(re.fullmatch(sources, source) for source in ("startup", "resume", "compact"))
    assert hook["async"] is True


@runs_the_process
def test_a_start_and_calls_at_the_same_time_each_get_a_line_and_a_whole_tar_file(session: Session) -> None:
    drafts = [session.write(session.temp / f"draft {number}", os.urandom(200_000)) for number in range(5)]
    source = session.write(session.worktree / "src/nn/a.py", b"changed")
    names = [f"together-{number}" for number in range(3)]
    processes = [_start(session, START), *(_start(session, PUSH | {"tool_use_id": name}) for name in names)]
    for process in processes:
        _end_input(process)
    for process in processes:
        assert process.communicate(timeout=30) == ("", "") and process.returncode == 0
    lines = session.lines()
    assert len(lines) == 4 and {line["tool_use_id"] for line in lines} == {None, *names}
    assert sum(line["saved_new"] for line in lines) == len(session.tar_files())
    for line in lines:
        named = datetime.strptime(line["tar"], "%Y-%m-%dT%H%M%SZ.tar.gz").replace(tzinfo=UTC)
        assert all(abs(at - datetime.now(UTC)) < timedelta(minutes=2) for at in (named, datetime.fromisoformat(line["time"])))
        assert session.reopened(line) == (session.files(*drafts), {"src/nn/a.py": source.read_bytes()})


@runs_the_process
def test_hook_that_is_ended_while_it_saves_leaves_no_unfinished_tar_file(session: Session) -> None:
    drafts = [session.write(session.temp / f"draft {number}", os.urandom(1_000_000)) for number in range(40)]
    process = _signal_while_it_saves(session, signal.SIGKILL)
    process.communicate(timeout=30)  # returns when the hook, which the shell started, has ended too
    assert session.lines() == [] and session.tar_files() == set()
    assert session.saved(session.moment()["tar"]) == session.files(*drafts)


@runs_the_process
def test_files_that_vanish_while_the_hook_saves_are_not_named_as_saved(session: Session) -> None:
    drafts = [session.write(session.temp / f"draft {number}", os.urandom(1_000_000)) for number in range(20)]
    sources = [session.write(session.worktree / f"new{number}.py", os.urandom(1_000_000)) for number in range(20)]
    before = session.files(*drafts, *sources)
    process = _signal_while_it_saves(session, signal.SIGSTOP)
    for path in (*drafts[1::2], *sources[1::2]):
        path.unlink()
    os.killpg(process.pid, signal.SIGCONT)
    assert process.communicate(timeout=30) == ("", "") and process.returncode == 0
    assert not session.errors.exists()
    (line,) = session.lines()
    saved = session.saved(line["tar"])
    assert saved == {name: before[name] for name in saved}
    assert set(session.files(*drafts[::2], *sources[::2])) <= set(saved)
    # A file that vanished can have been saved just before, but not all of them were.
    in_tar = {path for path in (*drafts, *sources) if str(path.relative_to(session.home)) in saved}
    assert not in_tar.issuperset(drafts) and not in_tar.issuperset(sources)
    assert line["uncommitted"] == {path.name: line["tar"] if path in in_tar else "deleted" for path in sources}
    assert set(session.moment()["temp_gone"]) == {str(path.relative_to(session.home)) for path in drafts[1::2] if path in in_tar}
