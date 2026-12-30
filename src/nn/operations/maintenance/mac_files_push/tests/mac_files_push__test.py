from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.mac_files_push.mac_files_push import MacFilesPushPaths, run_mac_files_push_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

NOW = datetime(2026, 12, 25, 20, 30, tzinfo=UTC)
COMMIT = "0123456789abcdef0123456789abcdef01234567"
STATE = ".local/state/nn-agents"
OUTBOX = f"{STATE}/mac-files-push-outbox"
COPIED_FOLDERS = ("mac-transcripts", "mac-codex-sessions", "mac-state")
LOGS = [
    "instructions-drift-check.log",
    "mac-transcripts-push.log",
    "ned-box-records-fetch.log",
    "nn-follow-agent-tabs.log",
    "nn-leader-park.log",
    "records-cloud-copy.log",
]
LOG_SOURCES = {name: name for name in LOGS} | {"nn-leader-park.log": "nn-leader/park.log"}  # the copy's name: the log on the Mac
PROGRAM_RUNS = ".local/state/NN_logs/tools/program_runs"
PROGRAM_FILES = {
    ".claude/CLAUDE.md": "claude-CLAUDE.md",
    ".gemini/config/GEMINI.md": "gemini-GEMINI.md",
    ".codex/AGENTS.md": "codex-AGENTS.md",
}
KEPT = "2026/12/25/rollout-keptprivate.jsonl"  # the session that a test expects to stay on the Mac
CHOSEN = "2026/12/25/rollout-chosen.jsonl"
CONTENT = "contentmarker"  # in every file, and never in the output
GIT_COMMANDS = [
    ["fetch", "--quiet", "origin", "main"],
    ["rev-list", "HEAD..origin/main"],
    ["merge", "--quiet", "--ff-only", "origin/main"],
    ["rev-parse", "HEAD"],
]
PAGES_FOLDERS = ("NN-pages", "NN-closed-pages")
PAGES_GIT_COMMANDS = {"init", "fetch", "rev-list", "checkout"}
GIT_ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
GIT_ENVIRONMENT |= {f"GIT_{role}_{field}": "t@t" for role in ("AUTHOR", "COMMITTER") for field in ("NAME", "EMAIL")}
Failure = int | Exception


def _tree(folder: Path) -> dict[str, tuple[str, int, bytes]]:
    """Every path below the folder, with its kind, mode and content. Links aren't followed."""
    found = {}
    for path in sorted(folder.rglob("*")):
        mode = stat.S_IMODE(path.lstat().st_mode)
        if path.is_symlink():
            entry = ("link", mode, os.readlink(path).encode())
        elif path.is_dir():
            entry = ("folder", mode, b"")
        else:
            entry = ("file", mode, path.read_bytes())
        found[str(path.relative_to(folder))] = entry
    return found


class Mac:
    """A temporary home folder for the Mac, and a local folder in place of ned-box's home."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home = root / "mac"
        self.box = root / "box"
        self.capsys = capsys
        self.commands: list[list[str]] = []
        self.failures: dict[str, Failure] = {}  # a program, a git command in HOME/NN such as "git fetch", a folder of pages, or "delete" for an ssh with paths
        self.failure_stderr = ""
        self.on_command: Callable[[str], None] = lambda program: None
        self.after_rsync: Callable[[], None] = lambda: None
        self.quick_copy = False  # copy in place of rsync, which takes most of a test's time
        self.keeps_source_modes = False  # as the Mac's own rsync does, which ignores the receiver's umask
        self.rsync_exit: int | None = None  # given in place of rsync's own, after it has copied
        self.real_git = False  # HOME/NN is a real repository. Otherwise there is never anything to update
        self.pages_source: Path | None = None  # a local folder with real repositories of pages, in place of ned-box's
        self.fetched_pages: set[str] = set()  # the folders of pages that the last run fetched from ned-box
        self.processes: list[str] = []  # the command lines that ps gives
        self.box_path = os.environ["PATH"]
        self.platform = "darwin"
        self.stderr = ""
        self.raw = ""
        (self.box / STATE).mkdir(parents=True)
        self.shell = root / "ned-box-shell"
        for folder in ("NN", "NN-worktrees/tester", "NN-other", "private", ".codex/sessions", ".claude/projects", PROGRAM_RUNS):
            (self.home / folder).mkdir(parents=True)
        for log, source in LOG_SOURCES.items():
            self.write(f"{STATE}/{source}", f"{CONTENT} {log}\n")
        self.write(".claude/mac-window-opened-for-ned-box.log", f"{CONTENT} window\n")
        self.write(f"{STATE}/agent_tool_call_check.jsonl", "")
        for source in PROGRAM_FILES:
            self.write(source, f"{CONTENT} {source}\n")
        self.write(".config/nn-agents/a_tester__instructions.md", f"{CONTENT} a_tester\n")
        self.write(".claude/settings.json", '{"secret": "settingssecret"}')

    def write(self, name: str, text: str | bytes) -> Path:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode() if isinstance(text, str) else text)
        return path

    def session(self, name: str, *records: Any, cwd: Any = "HOME/NN") -> Path:
        """Write a codex session. A record is a payload, or a whole line as text or bytes."""
        lines = [self._line({"type": "session_meta", "payload": {"id": CONTENT, "cwd": cwd}})]
        lines += [self._line(record if isinstance(record, str | bytes) else {"type": "response_item", "payload": record}) for record in records]
        return self.write(f".codex/sessions/{name}", b"\n".join(lines) + b"\n")

    def _line(self, record: Any) -> bytes:
        line = record if isinstance(record, bytes) else (record if isinstance(record, str) else json.dumps(record)).encode()
        return line.replace(b"HOME", str(self.home).encode())

    def on_box(self, folder: str = "") -> set[str]:
        top = self.box / STATE / folder
        return {str(path.relative_to(top)) for path in top.rglob("*") if path.is_symlink() or not path.is_dir()}

    def _box_environment(self) -> dict[str, str]:
        return {"HOME": str(self.box), "PATH": self.box_path}

    def _run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        command = [str(part) for part in command]
        self.commands.append(command)
        program = Path(command[0]).name
        self.on_command(program)
        paths = options.get("input") or ""
        folder = Path(command[2]).name if program == "git" else ""
        special = folder if folder in PAGES_FOLDERS else f"git {command[3]}" if program == "git" else "delete" if program == "ssh" and paths else program
        failure = self.failures.get(special, self.failures.get(program, 0))
        if isinstance(failure, subprocess.TimeoutExpired):
            assert options.get("timeout"), f"{program} hung, and the command gave it no time limit"
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return subprocess.CompletedProcess(command, failure, "", self.failure_stderr)
        if folder in PAGES_FOLDERS:
            if self.pages_source:
                command = [part.replace("ned-box:", f"{self.pages_source}/") for part in command]
                return subprocess.run(command, check=False, **options | {"env": GIT_ENVIRONMENT})
            return self._fetch_pages(folder, command)
        if program == "git":
            assert command[1:3] == ["-C", str(self.home / "NN")] and command[3:] in GIT_COMMANDS
            if self.real_git:
                return subprocess.run(command, check=False, capture_output=True, text=True, timeout=60, env=GIT_ENVIRONMENT)
            assert command[3] != "merge", "merged when nothing had changed"
            return subprocess.CompletedProcess(command, 0, COMMIT + "\n" if command[3] == "rev-parse" else "", "")
        if program == "ps":
            assert command[1:] == ["-axww", "-o", "command="]
            return subprocess.CompletedProcess(command, 0, "".join(f"{line}\n" for line in ["/sbin/launchd", *self.processes]), "")
        if program == "launchctl":
            assert command[1:] == ["list"]
            jobs = "PID\tStatus\tLabel\n-\t0\tcom.nedsnodes.mac-files\n812\t0\tcom.apple.otherjob\n77\t1\tcom.nedsnodes.tabs\n"
            return subprocess.CompletedProcess(command, 0, jobs, "")
        if program == "ssh":
            remote = " ".join(command[command.index("ned-box") + 1 :])
            assert remote
            shell = ["sh", "-c", remote]
            as_text = not isinstance(paths, bytes)
            return subprocess.run(shell, check=False, cwd=self.box, env=self._box_environment(), input=paths, capture_output=True, text=as_text, timeout=60)
        assert program == "rsync", f"a program that the contract doesn't name: {command}"
        return self._rsync(command)

    def _fetch_pages(self, folder: str, command: list[str]) -> subprocess.CompletedProcess[str]:
        """Do nothing, successfully, as when ned-box has nothing new. pages_fetch__test.py has the tests with real git."""
        assert command[1:3] == ["-C", str(self.home / folder)]
        [action] = PAGES_GIT_COMMANDS & set(command)
        if action == "init":
            (self.home / folder / ".git").mkdir(parents=True, exist_ok=True)
        if action == "fetch" and f"ned-box:{folder}" in command:
            self.fetched_pages.add(folder)
        return subprocess.CompletedProcess(command, 0, "", "")

    def _rsync(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        assert command[-1] == "ned-box:.local/state/nn-agents/"
        if self.quick_copy:
            return self._copy(command)
        rest = command[1:]
        for option in ("-e", "--rsh"):
            if option in rest:
                place = rest.index(option)
                del rest[place : place + 2]
        rest = [part for part in rest if not part.startswith("--rsh=")]
        variables = " ".join(f"{name}={shlex.quote(value)}" for name, value in self._box_environment().items())
        # rsync calls this as SCRIPT OPTIONS ned-box COMMAND. It never opens a connection.
        self.shell.write_text(
            f'#!/bin/sh\nwhile [ "$1" != ned-box ]; do [ $# -gt 0 ] || exit 99; shift; done\nshift\n'
            f'cd {shlex.quote(str(self.box))} || exit 99\nexec env {variables} sh -c "$*"\n'
        )
        self.shell.chmod(0o700)
        if self.keeps_source_modes:
            rest.append("-p")  # last, so that it wins over an option of the tool's
        done = subprocess.run(["rsync", "-e", str(self.shell), *rest], check=False, capture_output=True, text=True, timeout=60)
        self.after_rsync()
        if self.rsync_exit is not None:
            done.returncode = self.rsync_exit
        return done

    def _copy(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        """Copy the folders that rsync was given, for tests of what is chosen. Every other test runs the real rsync."""
        folders = [Path(part) for part in command[1:-1] if part.startswith("/") and not part.endswith("/")]
        assert folders and all(folder.is_dir() for folder in folders), "rsync was given something other than folders"
        for folder in folders:
            shutil.copytree(folder, self.box / STATE / folder.name, symlinks=True, dirs_exist_ok=True)
        return subprocess.CompletedProcess(command, 0, "", "")

    def run(self, *argv: str) -> tuple[int, dict[str, Any]]:
        self.commands, self.fetched_pages = [], set()
        code = run_mac_files_push_cli(list(argv), paths=MacFilesPushPaths(home=self.home), run=self._run, now=lambda: NOW, platform=lambda: self.platform)
        captured = self.capsys.readouterr()
        self.stderr, self.raw = captured.err, captured.out + captured.err
        assert CONTENT not in self.raw
        assert "settingssecret" not in self.raw
        return code, read_command_output("mac_files_push", code, *captured)

    def push(self) -> dict[str, Any]:
        code, output = self.run("--apply")
        assert (code, output["output_state"]) == (0, "pushed"), output
        assert output["dry_run"] is False
        return output

    def fail(self, *argv: str) -> dict[str, Any]:
        code, output = self.run(*argv)
        assert (code, output["output_state"]) == (2, "error")
        assert output["reasons"] and all(isinstance(reason, str) for reason in output["reasons"])
        return output


@pytest.fixture
def mac(tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]) -> Mac:
    # Not tmp_path: its name has underscores, and the contract says only how / is written in the name of a transcript folder.
    return Mac(tmp_path_factory.mktemp("push"), capsys)


def _copied_files(mac: Mac) -> dict[str, tuple[str, list[bytes]]]:
    """The kind and the lines of each file on ned-box, without the times of the last fetches, which differ from run to run."""
    files = {name: (kind, content.splitlines(keepends=True)) for name, (kind, _, content) in _tree(mac.box).items() if kind != "folder"}
    kind, lines = files[f"{STATE}/mac-state/mac-status.txt"]
    return files | {f"{STATE}/mac-state/mac-status.txt": (kind, [line for line in lines if not line.startswith(b"fetched ")])}


def test_quick_copy_is_what_rsync_copies(mac: Mac) -> None:
    mac.session(CHOSEN, {"cwd": "HOME/NN"})
    mac.session("2026/other.jsonl")
    mac.write(f".claude/projects/{str(mac.home).replace('/', '-')}-NN/deep/a.jsonl", CONTENT)
    mac.push()
    by_rsync = _copied_files(mac)
    shutil.rmtree(mac.box / STATE)
    (mac.box / STATE).mkdir()
    mac.quick_copy = True
    mac.push()
    assert _copied_files(mac) == by_rsync


def _call(text: str, key: str = "arguments") -> dict[str, Any]:
    return {"type": "function_call", "name": "exec", key: text}


# ---- Which codex sessions stay on the Mac

DEEP = '{"type": "response_item", "payload": ' + '{"a": ' * 200_000 + '{"cwd": "/tmp/x"}' + "}" * 200_000 + "}"

OUTSIDE: dict[str, list[Any]] = {
    "cwd": [{"cwd": "/tmp/x"}],
    "workdir": [{"workdir": "/tmp/x"}],
    "working_directory": [{"working_directory": "/tmp/x"}],
    "runtime_workspace_roots": [{"runtime_workspace_roots": ["HOME/NN", "/tmp/x"]}],
    "a root that isn't a list": [{"runtime_workspace_roots": "/tmp/x"}],
    "a list under cwd": [{"cwd": ["HOME/NN", "/tmp/x"]}],
    "deep in the payload": [{"a": [{"b": {"c": [1, {"workdir": "/tmp/x"}]}}]}],
    "a payload that is a list": [[{"cwd": "/tmp/x"}]],
    "below a value that counts": [{"cwd": "HOME/NN", "more": {"cwd": "/tmp/x"}}],
    "after many good records": [*[{"cwd": "HOME/NN"}] * 500, {"cwd": "/tmp/x"}],
    "before a good record": [{"cwd": "/tmp/x"}, {"cwd": "HOME/NN"}],
    "a second session_meta": ['{"type": "session_meta", "payload": {"cwd": "/tmp/x"}}'],
    "a record with no type": ['{"payload": {"cwd": "/tmp/x"}}'],
    "arguments": [_call('{"cmd": "ls", "workdir": "/tmp/x"}')],
    "input": [_call('{"cmd": "ls", "workdir": "/tmp/x"}', "input")],
    "deep in arguments": [_call('{"calls": [{"cmd": "ls", "at": {"workdir": "/tmp/x"}}]}')],
    "arguments that are a list": [_call('[{"workdir": "/tmp/x"}]')],
    "arguments in arguments": [_call(json.dumps({"arguments": json.dumps({"workdir": "/tmp/x"})}))],
    "arguments that are an object": [{"type": "function_call", "arguments": {"workdir": "/tmp/x"}}],
    "arguments deep in the payload": [{"item": {"calls": [_call('{"workdir": "/tmp/x"}')]}}],
    "a name written with an escape": ['{"type": "x", "payload": {"c\\u0077d": "/tmp/x"}}'],
    "a name written with an escape in arguments": [_call('{"work\\u0064ir": "/tmp/x"}')],
    "the same name twice, outside first": ['{"type": "x", "payload": {"cwd": "/tmp/x", "cwd": "HOME/NN"}}'],
    "the same name twice in arguments": [_call('{"workdir": "/tmp/x", "workdir": "HOME/NN"}')],
    "payload twice": ['{"type": "x", "payload": {"cwd": "/tmp/x"}, "payload": {}}'],
    "a line separator in the record": ['{"type": "x", "payload": {"text": "a\u2028b\u0085c", "cwd": "/tmp/x"}}'],
    "a carriage return at the end": ['{"type": "x", "payload": {"cwd": "/tmp/x"}}\r'],
    "HOME": [{"cwd": "HOME"}],
    "the root folder": [{"cwd": "/"}],
    "a name that begins with NN": [{"cwd": "HOME/NN-other"}],
    "a name that begins with NN-worktrees": [{"cwd": "HOME/NN-worktrees2/a"}],
    "NN elsewhere": [{"cwd": "/tmp/x/NN"}],
    "up with ..": [{"cwd": "HOME/NN/../private"}],
    "up from a folder that is gone": [{"cwd": "HOME/NN/gone/../../private"}],
    "a link that leads out": [{"cwd": "HOME/NN/way-out"}],
    "below a link that leads out": [{"cwd": "HOME/NN/way-out/a/b"}],
    "a relative link that leads out": [{"cwd": "way-out"}],
    "up from a link that leads out": [{"cwd": "HOME/NN/way-out/../a"}],  # the folder above the link's target
    "a file URI": [{"cwd": "file:///tmp/x"}],
    "a file URI with an escaped ..": [{"cwd": "file://HOME/NN/%2e%2e/private"}],
    "a file URI with an escaped slash": [{"cwd": "file://HOME/NN/..%2Fprivate"}],
    "a file URI in capitals": [{"cwd": "FILE:///tmp/x"}],
    "a name in capitals": [{"CWD": "/tmp/x"}],
    "a name with some capitals": [_call('{"Working_Directory": "/tmp/x"}')],
    "workingDirectory": [{"workingDirectory": "/tmp/x"}],
    "runtimeWorkspaceRoots in arguments": [_call('{"runtimeWorkspaceRoots": ["/tmp/x"]}')],
    "outside the payload": ['{"type": "x", "cwd": "/tmp/x", "payload": {}}'],
    "JSON in a JSON string": [_call(json.dumps(json.dumps({"workdir": "/tmp/x"})))],
    "JSON three strings deep": [_call(json.dumps(json.dumps(json.dumps({"workdir": "/tmp/x"}))), "input")],
    "JSON text under another name in arguments": [_call(json.dumps({"body": json.dumps({"workdir": "/tmp/x"})}))],
    "an escaped name in JSON in JSON": [_call(json.dumps({"body": '{"work\\u0064ir": "/tmp/x"}'}))],
    "a list of JSON strings": [{"arguments": ['{"workdir": "HOME/NN"}', '{"workdir": "/tmp/x"}']}],
    "an object with JSON text": [{"input": {"text": '{"workdir": "/tmp/x"}'}}],
    "arguments twice": ['{"type": "x", "payload": {"arguments": "{\\"cwd\\": \\"/tmp/x\\"}", "arguments": "{}"}}'],
    "a file URI in a list": [{"runtime_workspace_roots": ["file://HOME/NN", "file:///tmp/x"]}],
}
UNREADABLE: dict[str, list[Any]] = {
    "home by ~": [{"cwd": "~/private"}],
    "NN by ~": [{"cwd": "~/NN"}],
    "another user's home": [{"cwd": "~root"}],
    "a variable": [{"cwd": "$HOME/private"}],
    "a variable in arguments": [_call('{"workdir": "$OLDPWD"}')],
    "a number": [{"cwd": 5}],
    "true": [{"cwd": True}],
    "an object": [{"cwd": {"path": "/tmp/x"}}],
    "a number in a list": [{"runtime_workspace_roots": ["HOME/NN", 5]}],
    "a null character": [{"cwd": "HOME/NN/a\0b"}],
    "up from a relative path": [{"cwd": "../private"}],
    "up from a relative path in arguments": [_call('{"workdir": "a/../../private"}')],
    "a relative path with .. that stays in NN": [{"workdir": "a/.."}],
    "a relative path with .. to a worktree": [{"cwd": "../NN-worktrees/tester"}],
    "a relative path with .. in a list": [{"runtime_workspace_roots": ["HOME/NN", ".."]}],
    "a file URI with ~": [{"cwd": "file:~/private"}],
    "a file URI with ~ in capitals": [{"cwd": "FILE:~/NN"}],
    "a file URI with a relative path": [{"cwd": "file:private"}],
    "a file URI with nothing after it": [{"cwd": "file:"}],
    "a file URI with only slashes for a host": [{"cwd": "file://"}],
    "a command that mentions a name": [_call('{"cmd": "grep -n cwd a.py", "workdir": "HOME/NN"}')],
    "code inside a call's JSON": [_call(json.dumps({"code": 'f({workdir: "/tmp/x"})'}))],
    "a space at the start": [{"cwd": " /tmp/x"}],
    "a space at the start, in arguments": [_call('{"workdir": " /tmp/x"}')],
    "a space at the end": [{"cwd": "HOME/NN "}],
    "another scheme": [{"cwd": "vscode-remote://ssh/tmp/x"}],
    "a Windows drive": [{"cwd": "C:\\x"}],
    "a line that is a list": ['["cwd", "/tmp/x"]'],
    "a line that is a text": ['"cwd"'],
    "a line that is null": ["null"],
    "a broken line that names no folder": ['{"type": "x", "payl'],
    "a broken line with an escaped name": ['{"type": "x", "payload": {"c\\u0077d": "/tmp/x"'],
    "a line cut short": ['{"type": "x", "payload": {"cwd": "/tmp/x"'],
    "a line cut short, inside NN": ['{"type": "x", "payload": {"cwd": "HOME/NN"'],
    "two records on one line": ['{"payload": {}} {"payload": {"cwd": "/tmp/x"}}'],
    "arguments cut short": [_call('{"workdir": "/tmp/x"')],
    "arguments that are a command": [_call("cd /tmp/x # workdir")],
    "code with a folder outside": [{"type": "custom_tool_call", "name": "exec", "input": 'tools.exec_command({cmd:"ls", workdir:"/tmp/x"})'}],
    "code with a folder inside": [{"type": "custom_tool_call", "name": "exec", "input": 'tools.exec_command({cmd:"ls", workdir:"HOME/NN"})'}],
    "code with cwd": [{"type": "custom_tool_call", "input": "run({cwd: here})"}],
}


def _assert_stays(mac: Mac, reason: str | None, *, quick_copy: bool = True) -> None:
    mac.quick_copy = quick_copy
    mac.session(CHOSEN)
    code, planned = mac.run()
    assert code == 0
    assert "keptprivate" not in mac.raw
    output = mac.push()
    assert mac.on_box("mac-codex-sessions") == {CHOSEN}
    assert not [name for name in _tree(mac.home / OUTBOX) if "keptprivate" in name]
    assert "keptprivate" not in mac.raw
    for result in (planned, output):
        assert result["sources"]["codex"]["files"] == 1
        if reason:
            assert result["sources"]["codex"]["kept_on_mac"] == {reason: 1}


def _link_out(mac: Mac) -> None:
    (mac.home / "private/inner").mkdir()
    (mac.home / "NN/way-out").symlink_to(mac.home / "private/inner")


@pytest.mark.parametrize("records", OUTSIDE.values(), ids=OUTSIDE.keys())
def test_session_that_worked_outside_nn_stays(mac: Mac, records: list[Any]) -> None:
    _link_out(mac)
    mac.session(KEPT, *records)
    _assert_stays(mac, "outside_nn")
    assert "/tmp/x" not in mac.raw and "private" not in mac.raw


@pytest.mark.parametrize("records", UNREADABLE.values(), ids=UNREADABLE.keys())
def test_session_with_a_folder_that_cannot_be_read_stays(mac: Mac, records: list[Any]) -> None:
    mac.session(KEPT, *records)
    _assert_stays(mac, "folder_unreadable")


def test_folder_on_a_last_line_without_a_newline_counts(mac: Mac) -> None:
    path = mac.session(KEPT, {"cwd": "/tmp/x"})
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    _assert_stays(mac, "outside_nn")


def test_line_that_is_not_utf_8_and_names_a_folder_keeps_the_session(mac: Mac) -> None:
    mac.session(KEPT, b'{"type": "x", "payload": {"text": "\xff\xfe", "cwd": "/tmp/x"}}')
    _assert_stays(mac, None)


def test_list_in_a_list_does_not_hide_a_folder(mac: Mac) -> None:
    mac.session(KEPT, {"runtime_workspace_roots": [["HOME/NN"], ["HOME/NN", "/tmp/x"]]})
    _assert_stays(mac, None)


@pytest.mark.parametrize("place", ["first", "middle", "last without a line end", "in arguments"])
def test_record_nested_too_deep_to_read_keeps_only_its_own_session(mac: Mac, place: str) -> None:
    meta = '{"type": "session_meta", "payload": {"cwd": "HOME/NN"}}'
    if place == "first":
        text = DEEP.replace("response_item", "session_meta").replace('"payload": ', '"payload": {"cwd": "HOME/NN", "b": ', 1) + "}\n"
    elif place == "middle":
        text = f"{meta}\n{DEEP}\n{meta}\n"
    elif place == "in arguments":
        text = f"{meta}\n{json.dumps({'payload': _call(DEEP)})}\n"
    else:
        text = f"{meta}\n{DEEP}"
    mac.write(f".codex/sessions/{KEPT}", mac._line(text))
    _assert_stays(mac, None)


def test_session_that_cannot_be_opened_stays_and_its_earlier_copy_too(mac: Mac) -> None:
    mac.session(KEPT).chmod(0)
    _assert_stays(mac, "file_unreadable", quick_copy=False)
    (mac.home / ".codex/sessions" / KEPT).chmod(0o600)
    mac.push()
    assert mac.on_box("mac-codex-sessions") == {CHOSEN, KEPT}
    (mac.home / ".codex/sessions" / KEPT).chmod(0)
    output = mac.push()
    assert output["sources"]["codex"] == {"files": 1, "kept_on_mac": {"file_unreadable": 1}}
    assert "keptprivate" not in mac.raw
    assert mac.on_box("mac-codex-sessions") == {CHOSEN, KEPT}


@pytest.mark.parametrize("cwd", ["HOME", "HOME/NN-other", "HOME/NN/../private", "HOME/NN/way-out", "/tmp/x", "file:///tmp/x", "~/NN", "$HOME/NN", 5])
def test_first_folder_outside_nn(mac: Mac, cwd: Any) -> None:
    _link_out(mac)
    mac.session(KEPT, {"cwd": "HOME/NN"}, cwd=cwd)
    _assert_stays(mac, None if cwd == 5 else "folder_unreadable" if str(cwd)[0] in "~$" else "outside_nn")


@pytest.mark.parametrize(
    "first",
    [
        '{"type": "session_meta", "payload": {}}',
        '{"type": "session_meta", "payload": {"cwd": ""}}',
        '{"type": "session_meta", "payload": {"cwd": null}}',
        '{"type": "session_meta"}',
        '{"type": "turn_context", "payload": {"cwd": "HOME/NN"}}',
        '{"payload": {"cwd": "HOME/NN"}}',
        '["session_meta"]',
        "",
    ],
)
def test_session_whose_first_line_records_no_folder_stays(mac: Mac, first: str) -> None:
    good = '{"type": "session_meta", "payload": {"cwd": "HOME/NN"}}'
    mac.write(f".codex/sessions/{KEPT}", b"\n".join([mac._line(first), mac._line(good)]) + b"\n")
    _assert_stays(mac, "no_folder_recorded")


def test_empty_session_stays(mac: Mac) -> None:
    mac.write(f".codex/sessions/{KEPT}", "")
    _assert_stays(mac, "no_folder_recorded")


def test_compressed_session_stays(mac: Mac) -> None:
    mac.write(f".codex/sessions/{KEPT}.zst", CONTENT)
    _assert_stays(mac, "compressed")


def test_links_to_sessions_are_not_followed(mac: Mac) -> None:
    elsewhere = mac.session("../../elsewhere/rollout-keptprivate.jsonl")
    (mac.home / ".codex/sessions/2026/12/25").mkdir(parents=True)
    (mac.home / f".codex/sessions/{KEPT}").symlink_to(elsewhere)
    (mac.home / ".codex/sessions/2027").symlink_to(elsewhere.parent)
    _assert_stays(mac, None, quick_copy=False)


def test_reasons_are_counted_apart(mac: Mac) -> None:
    mac.session("a/1.jsonl", {"cwd": "/tmp/x"})
    mac.session("a/2.jsonl", {"cwd": "/tmp/y"})
    mac.session("a/3.jsonl", {"cwd": "~"})
    mac.session("a/4.jsonl", cwd="")
    mac.write(".codex/sessions/a/5.jsonl.zst", "")
    kept = {"outside_nn": 2, "folder_unreadable": 1, "no_folder_recorded": 1, "compressed": 1}
    assert mac.push()["sources"]["codex"] == {"files": 0, "kept_on_mac": kept}


# ---- Which codex sessions are copied

INSIDE: dict[str, list[Any]] = {
    "no other folder": [],
    "each name": [
        {"cwd": "HOME/NN", "workdir": "HOME/NN/src"},
        {"working_directory": "HOME/NN-worktrees", "runtime_workspace_roots": ["HOME/NN-worktrees/tester"]},
    ],
    "null": [{"cwd": None, "runtime_workspace_roots": [None, "HOME/NN"]}, _call('{"workdir": null}')],
    "relative paths": [{"cwd": "."}, {"workdir": "src/nn"}, _call('{"workdir": "./a"}')],
    "a name that begins with dots": [{"cwd": "..a/b"}],
    "an absolute path with .. to a worktree": [{"cwd": "HOME/NN/../NN-worktrees/tester"}],
    "a worktree that is gone": [{"cwd": "HOME/NN-worktrees/gone/src"}],
    "file URIs": [{"cwd": "file://HOME/NN"}, {"cwd": "file://HOME/NN/a%20b"}],
    "a link from outside into NN": [{"cwd": "HOME/private/way-in"}],
    "a path with a percent sign": [{"cwd": "HOME/NN/%2e%2e/a"}],
    "arguments and input": [_call('{"workdir": "HOME/NN"}'), _call('{"workdir": "HOME/NN"}', "input")],
    "a tool call's text that isn't JSON and names no folder": [_call("*** Begin Patch\n+x = {1: 2}\n", "input")],
    "text about a folder that isn't a tool call's": [
        {"type": "message", "content": [{"text": "my cwd: /tmp/x"}]},
        {"type": "function_call_output", "output": "workdir=/tmp/x {"},
    ],
    "a line separator": ['{"type": "x", "payload": {"text": "a\u2028b\u0085c", "cwd": "HOME/NN"}}'],
}


@pytest.mark.parametrize("records", INSIDE.values(), ids=INSIDE.keys())
def test_session_that_worked_only_in_nn_is_copied(mac: Mac, records: list[Any]) -> None:
    mac.quick_copy = True
    (mac.home / "private/way-in").symlink_to(mac.home / "NN")
    path = mac.session(CHOSEN, *records)
    assert mac.push()["sources"]["codex"] == {"files": 1, "kept_on_mac": {}}
    assert (mac.box / STATE / "mac-codex-sessions" / CHOSEN).read_bytes() == path.read_bytes()


def test_only_jsonl_files_are_sessions(mac: Mac) -> None:
    for name in ("top.jsonl", "2026/a b'\"c.jsonl", CHOSEN):
        mac.session(name)
    for name in ("notes.txt", "a.json", "a.jsonl.bak"):
        mac.session(name)
    mac.session("../history.jsonl")
    mac.push()
    assert mac.on_box("mac-codex-sessions") == {"top.jsonl", "2026/a b'\"c.jsonl", CHOSEN}


# ---- A codex session that is still being written


@pytest.mark.parametrize("replaced", [False, True])
def test_line_added_after_the_check_is_not_sent(mac: Mac, replaced: bool) -> None:
    path = mac.session(CHOSEN)
    checked = path.read_bytes()
    more = mac._line('{"payload": {"cwd": "/tmp/x"}}\n')

    def add(program: str) -> None:
        if program == "rsync" and replaced:
            path.unlink()
            path.write_bytes(checked + more)
        elif program == "rsync":
            with path.open("ab") as file:
                file.write(more)

    mac.on_command = add
    mac.push()
    assert (mac.box / STATE / "mac-codex-sessions" / CHOSEN).read_bytes() == checked
    mac.on_command = lambda program: None
    mac.push()  # now the check sees the new line
    assert mac.on_box("mac-codex-sessions") == set()


@pytest.mark.parametrize("first", ["git", "launchctl", "ssh"])
def test_line_added_at_any_other_moment_is_not_sent(mac: Mac, first: str) -> None:
    path = mac.session(CHOSEN)

    def add(program: str) -> None:
        if program == first:
            path.write_bytes(path.read_bytes() + b'{"payload": {"cwd": "/tmp/x"}}\n')

    mac.on_command = add
    mac.push()
    copy = mac.box / STATE / "mac-codex-sessions" / CHOSEN
    assert not copy.exists() or b"/tmp/x" not in copy.read_bytes()


@pytest.mark.parametrize("unfinished", ['{"type": "x", "payl', '{"payload": {"cwd": "/tmp/x"', '{"payload": {"text": "\u00e9'])
def test_last_line_still_being_written_is_left_out(mac: Mac, unfinished: str) -> None:
    path = mac.session(CHOSEN, {"cwd": "HOME/NN"})
    whole = path.read_bytes()
    path.write_bytes(whole + unfinished.encode())
    assert mac.push()["sources"]["codex"] == {"files": 1, "kept_on_mac": {}}
    assert (mac.box / STATE / "mac-codex-sessions" / CHOSEN).read_bytes() == whole


def test_whole_last_line_without_a_line_end_is_sent(mac: Mac) -> None:
    path = mac.session(CHOSEN, {"cwd": "HOME/NN", "text": "last"})
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    mac.push()
    assert b'"last"' in (mac.box / STATE / "mac-codex-sessions" / CHOSEN).read_bytes()


def test_first_line_still_being_written_records_no_folder(mac: Mac) -> None:
    mac.write(f".codex/sessions/{KEPT}", mac._line('{"type": "session_meta", "payload": {"cwd": "HOME/NN"'))
    _assert_stays(mac, "no_folder_recorded")


# ---- What happens to a codex session copied before


@pytest.mark.parametrize("name", [KEPT, '2026/keptprivate it\'s "$(x)" *.jsonl', "2026/keptprivate\nCHOSEN.jsonl", "-keptprivate.jsonl"])
@pytest.mark.parametrize("record", [{"cwd": "/tmp/x"}, {"cwd": "~"}], ids=["outside", "unreadable"])
def test_copy_is_deleted_when_the_session_leaves_nn(mac: Mac, name: str, record: Any) -> None:
    mac.session(CHOSEN)
    mac.session("2026/other.jsonl")
    mac.session(name)
    mac.push()
    assert mac.on_box("mac-codex-sessions") == {CHOSEN, "2026/other.jsonl", name}
    mac.session(name, record)
    before = _tree(mac.box)
    assert mac.run()[0] == 0
    assert _tree(mac.box) == before
    assert "keptprivate" not in mac.raw
    mac.push()
    assert mac.on_box("mac-codex-sessions") == {CHOSEN, "2026/other.jsonl"}
    assert not [path for path in _tree(mac.home / OUTBOX) if "keptprivate" in path]
    assert "keptprivate" not in mac.raw
    assert (mac.home / ".codex/sessions" / name).exists()


@pytest.mark.parametrize("compressed", [True, False])
def test_copy_stays_when_the_session_is_compressed_or_deleted(mac: Mac, compressed: bool) -> None:
    mac.session(CHOSEN)
    path = mac.session("2026/old.jsonl")
    mac.push()
    path.unlink()
    if compressed:
        mac.write(".codex/sessions/2026/old.jsonl.zst", "x")
    mac.push()
    assert mac.on_box("mac-codex-sessions") == {CHOSEN, "2026/old.jsonl"}


def test_failed_deletion_is_an_error_that_does_not_name_the_session(mac: Mac) -> None:
    mac.session(KEPT)
    mac.push()
    mac.session(KEPT, {"cwd": "/tmp/x"})
    mac.failures["delete"] = 1
    mac.failure_stderr = f"rm: cannot remove '{KEPT}': Permission denied"
    mac.fail("--apply")
    assert "keptprivate" not in mac.raw
    mac.failures.clear()
    mac.push()
    assert mac.on_box("mac-codex-sessions") == set()


# ---- Claude's transcripts, logs, instructions and the status file


def test_claude_transcripts(mac: Mac) -> None:
    prefix = str(mac.home).replace("/", "-")
    chosen = {
        f"{prefix}-NN/a.jsonl",
        f"{prefix}-NN/a/subagents/b.jsonl",
        f"{prefix}-NN-worktrees/a.jsonl",
        f"{prefix}-NN-worktrees-tester/a.jsonl",
    }
    others = [prefix, "-tmp-x", *(prefix + end for end in ("-NN-notes", "-NN-src", "-NNother", "-NN-worktrees2", "-private", "-private-NN"))]
    if not (mac.home / "nn").exists():  # the disk tells capitals apart, so -nn isn't the folder -NN
        others.append(f"{prefix}-nn")
    for name in chosen | {f"{folder}/keptprivate.jsonl" for folder in others}:
        mac.write(f".claude/projects/{name}", CONTENT + name)
    for name in ("keptprivate.txt", "a.jsonl.keptprivate", "memory/keptprivate.md"):
        mac.write(f".claude/projects/{prefix}-NN/{name}", CONTENT)
    outside = mac.write("private/keptprivate.jsonl", CONTENT)
    (mac.home / f".claude/projects/{prefix}-NN/link.jsonl").symlink_to(outside)
    (mac.home / f".claude/projects/{prefix}-NN/folder").symlink_to(outside.parent)
    (mac.home / f".claude/projects/{prefix}-NN-worktrees-link").symlink_to(outside.parent)
    output = mac.push()
    assert mac.on_box("mac-transcripts") == chosen
    assert output["sources"]["claude"]["files"] == 4
    for name in chosen:
        assert (mac.box / STATE / "mac-transcripts" / name).read_text() == CONTENT + name


def test_copies_of_other_files_stay_when_the_files_are_gone(mac: Mac) -> None:
    _fill(mac)
    mac.write(".config/nn-agents/old__instructions.md", CONTENT)
    mac.push()
    before = mac.on_box("mac-transcripts"), mac.on_box("mac-state")
    assert before[0] and "instructions/old__instructions.md" in before[1] and {f"logs/{LOGS[0]}", "program_runs/2026-12-25.jsonl"} <= before[1]
    for path in (
        *mac.home.glob(".claude/projects/*/a.jsonl"),
        mac.home / ".config/nn-agents/old__instructions.md",
        mac.home / STATE / LOGS[0],
        *mac.home.glob(f"{PROGRAM_RUNS}/*"),
    ):
        path.unlink()
    mac.push()
    assert (mac.on_box("mac-transcripts"), mac.on_box("mac-state")) == before


def test_claude_folders_that_may_not_be_in_nn_are_counted(mac: Mac) -> None:
    prefix = str(mac.home).replace("/", "-")
    for end in ("-NN", "-NN-worktrees", "-NN-worktrees-tester", "-NN-src", "-NN-notes", "-NNother", "-NN-worktrees2", "-private", ""):
        for name in ("a.jsonl", "b.jsonl", "deep/c.jsonl"):
            mac.write(f".claude/projects/{prefix}{end}/{name}", CONTENT)
    for result in (mac.run()[1], mac.push()):
        source = result["sources"]["claude"]
        assert (source["files"], source["kept_on_mac"]) == (9, {"folder_not_surely_nn": 4})


def test_logs_instructions_and_status(mac: Mac) -> None:
    mac.write(f"{STATE}/other.log", CONTENT)
    for name in ("nn-leader/park.log.1", "nn-leader/other.log", "a_tester/park.log", "nn-leader-park.log", "nn-leader-park.log.1"):
        mac.write(f"{STATE}/{name}", CONTENT)
    mac.write(".claude/other.log", CONTENT)
    mac.write(".config/nn-agents/nn-agents.json", CONTENT)
    mac.write(".config/nn-agents/notes.md", CONTENT)
    mac.push()
    logs = {f"logs/{name}" for name in (*LOGS, "mac-window-opened-for-ned-box.log")}
    instructions = {f"instructions/{name}" for name in (*PROGRAM_FILES.values(), "a_tester__instructions.md")}
    copied = mac.on_box("mac-state")
    assert copied - {"logs/agent_tool_call_check.jsonl"} == logs | instructions | {"mac-status.txt"}
    top = mac.box / STATE / "mac-state"
    for source, copy in PROGRAM_FILES.items():
        assert (top / "instructions" / copy).read_text() == f"{CONTENT} {source}\n"
    for name in LOGS:
        assert (top / "logs" / name).read_text() == f"{CONTENT} {name}\n"
    status = (top / "mac-status.txt").read_text()
    assert COMMIT in status
    assert "com.nedsnodes.mac-files" in status and "com.nedsnodes.tabs" in status
    assert "com.apple" not in status
    assert hashlib.sha256((mac.home / ".claude/settings.json").read_bytes()).hexdigest() in status
    assert "settingssecret" not in status
    assert "2026-12-25" in status


@pytest.mark.parametrize("failure", [1, OSError("missing"), subprocess.TimeoutExpired("x", 1)], ids=["exit 1", "missing", "hangs"])
@pytest.mark.parametrize("program", ["git rev-parse", "launchctl"])
def test_status_says_unknown(mac: Mac, program: str, failure: Failure) -> None:
    mac.quick_copy = True
    mac.failures[program] = failure
    mac.session(CHOSEN)
    mac.push()
    status = (mac.box / STATE / "mac-state/mac-status.txt").read_text()
    assert "unknown" in status
    assert (COMMIT in status) == (program != "git rev-parse")
    assert ("com.nedsnodes.tabs" in status) == (program != "launchctl")
    assert mac.on_box("mac-codex-sessions") == {CHOSEN}


def _hours_since_last_fetches(mac: Mac) -> dict[str, int]:
    """How long ago each folder's last good fetch was, by mac-status.txt. Its times are in the test machine's own zone."""
    lines = (mac.box / STATE / "mac-state/mac-status.txt").read_text().splitlines()
    fetched = [line.removeprefix("fetched ").split(": ", 1) for line in lines if line.startswith("fetched ")]
    times = {folder: datetime.strptime(time.rsplit(" ", 1)[0], "%Y-%m-%d %H:%M:%S").astimezone() for folder, time in fetched}
    return {folder: round((datetime.now(UTC) - time).total_seconds() / 3600) for folder, time in times.items()}


def _make_last_fetches_five_hours_old(mac: Mac) -> None:
    five_hours_ago = datetime.now(UTC).timestamp() - 5 * 3600
    for path in [path for folder in PAGES_FOLDERS for path in (mac.home / folder / ".git").iterdir()]:
        os.utime(path, (five_hours_ago,) * 2)  # the time of the last good fetch is that of a file in there


@pytest.mark.parametrize(
    ("failing", "other", "failure"),
    [(*PAGES_FOLDERS, 128), (*PAGES_FOLDERS[::-1], OSError("missing")), (*PAGES_FOLDERS, subprocess.TimeoutExpired("git", 60))],
    ids=["exit 128", "missing", "hangs"],
)
def test_pages_that_cannot_be_fetched_are_a_warning_and_keep_the_time_of_their_last_good_fetch(mac: Mac, failing: str, other: str, failure: Failure) -> None:
    mac.quick_copy = True
    mac.failures[failing] = failure
    mac.push()
    assert _hours_since_last_fetches(mac) == {other: 0}  # a folder that was never fetched has no line
    mac.failures.clear()
    assert mac.push()["warnings"] == []
    assert _hours_since_last_fetches(mac) == {failing: 0, other: 0}
    _make_last_fetches_five_hours_old(mac)
    mac.failures[failing] = failure
    mac.session(CHOSEN)
    [warning] = mac.push()["warnings"]
    assert failing in str(warning)
    assert mac.fetched_pages == {other}
    assert _hours_since_last_fetches(mac) == {failing: 5, other: 0}
    assert mac.on_box("mac-codex-sessions") == {CHOSEN}


@pytest.mark.parametrize("emptied", [True, False], ids=["emptied", "only another branch"])
def test_pages_without_a_master_keep_the_time_of_their_last_good_fetch(mac: Mac, tmp_path: Path, emptied: bool) -> None:
    def git(folder: str, *arguments: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path / folder), *arguments], check=True, capture_output=True, env=GIT_ENVIRONMENT)

    mac.quick_copy, mac.pages_source = True, tmp_path
    for folder in PAGES_FOLDERS:
        (tmp_path / folder).mkdir()
        git(folder, "init", "--quiet", "-b", "master")
        git(folder, "commit", "--quiet", "--allow-empty", "-m", "first")
    assert mac.push()["warnings"] == []
    _make_last_fetches_five_hours_old(mac)
    failing, other = PAGES_FOLDERS
    if emptied:
        shutil.rmtree(tmp_path / failing / ".git")
        git(failing, "init", "--quiet", "-b", "master")
    else:
        git(failing, "branch", "-m", "master", "work")
    [warning] = mac.push()["warnings"]
    assert failing in str(warning)
    assert _hours_since_last_fetches(mac) == {failing: 5, other: 0}


def test_only_the_three_program_files_may_be_links(mac: Mac) -> None:
    target = mac.write("private/target.md", CONTENT + "linked")
    for source in PROGRAM_FILES:
        (mac.home / source).unlink()
        (mac.home / source).symlink_to(target)
    (mac.home / ".config/nn-agents/link__instructions.md").symlink_to(target)
    (mac.home / STATE / LOGS[0]).unlink()
    (mac.home / STATE / LOGS[0]).symlink_to(target)
    runs = mac.write("private/runs/2026-12-24.jsonl", '{"run": "1"}\n')
    (mac.home / PROGRAM_RUNS / "2026-12-25.jsonl").symlink_to(runs)
    mac.push()
    top = mac.box / STATE / "mac-state"
    for copy in PROGRAM_FILES.values():
        assert not (top / "instructions" / copy).is_symlink()
        assert (top / "instructions" / copy).read_text() == CONTENT + "linked"
    copied = mac.on_box("mac-state")
    assert "instructions/link__instructions.md" not in copied
    assert f"logs/{LOGS[0]}" not in copied
    assert not [name for name in copied if name.startswith("program_runs/")]
    shutil.rmtree(mac.home / PROGRAM_RUNS)
    (mac.home / PROGRAM_RUNS).symlink_to(runs.parent)
    assert any("program_runs" in str(warning) for warning in mac.push()["warnings"])
    assert not [name for name in mac.on_box("mac-state") if name.startswith("program_runs/")]


@pytest.mark.parametrize("missing", [f"{STATE}/{LOGS[2]}", ".codex/AGENTS.md", ".claude/mac-window-opened-for-ned-box.log", PROGRAM_RUNS])
def test_missing_file_is_a_warning(mac: Mac, missing: str) -> None:
    mac.quick_copy = True
    before = len(mac.push()["warnings"])
    path = mac.home / missing
    path.rmdir() if path.is_dir() else path.unlink()
    mac.session(CHOSEN)
    warnings = mac.push()["warnings"]
    assert len(warnings) == before + 1
    assert any(Path(missing).name in str(warning) for warning in warnings)
    assert mac.on_box("mac-codex-sessions") == {CHOSEN}


def test_tool_call_lines(mac: Mac) -> None:
    _link_out(mac)
    inside = ["HOME/NN", "HOME/NN/src", "HOME/NN-worktrees", "HOME/NN-worktrees/gone"]
    outside = ["HOME", "/", "/tmp/x", "HOME/NN-other", "HOME/NN-worktrees2", "HOME/NN/../private", "HOME/NN/way-out", "HOME/NN/way-out/../a"]
    good = [mac._line({"cwd": cwd, "command": f"{CONTENT} \u2028"}) for cwd in inside]
    bad = [mac._line({"cwd": cwd, "command": "keptprivate"}) for cwd in outside]
    lines = [bad[0], good[0], *bad[1:], *good[1:]]
    mac.write(f"{STATE}/agent_tool_call_check.jsonl", b"\n".join(lines) + b"\n")
    output = mac.push()
    copy = (mac.box / STATE / "mac-state/logs/agent_tool_call_check.jsonl").read_bytes()
    assert copy.splitlines() == good
    assert output["sources"]["logs"]["kept_on_mac"] == {"tool_call_lines_not_in_nn": len(bad)}


@pytest.mark.parametrize(
    "line",
    [
        '{"command": "keptprivate"}',
        '{"cwd": null, "command": "keptprivate"}',
        '{"cwd": 5, "command": "keptprivate"}',
        '{"cwd": "HOME/NN", "command": "keptprivate"',
        '["HOME/NN", "keptprivate"]',
        "keptprivate",
        b'{"cwd": "/tmp/x", "command": "keptprivate \xff"}',
        '{"cwd": "/tmp/x", "command": "keptprivate \u2028"}',
    ],
)
def test_tool_call_line_not_known_to_be_in_nn_is_not_copied(mac: Mac, line: str | bytes) -> None:
    mac.quick_copy = True
    good = mac._line({"cwd": "HOME/NN", "command": CONTENT})
    mac.write(f"{STATE}/agent_tool_call_check.jsonl", b"\n".join([good, mac._line(line), good]) + b"\n")
    mac.push()
    copy = (mac.box / STATE / "mac-state/logs/agent_tool_call_check.jsonl").read_bytes()
    assert copy.splitlines() == [good, good]


def test_program_runs_are_copied_without_arguments_and_unknown_fields(mac: Mac) -> None:
    caller = {"started_by": "a_tester", "session": "0a1b2c3d", "started_by_run": "0"}
    start = {"at": "2026-12-25T20:29:00Z", "run": "1", "program": CONTENT, **caller, "checkout": "HOME/NN"}
    end = {"at": "2026-12-25T20:29:01Z", "run": "1", "seconds": 1.5, "cpu_seconds": 0.5, "cpu_seconds_of_children": 0.0, "exit_code": None}
    private = {"arguments": ["--text", "keptprivate"], "new_field": {"program": "keptprivate"}}
    unreadable = [
        '["keptprivate"]',
        '"keptprivate"',
        "keptprivate",
        json.dumps(private),
        "{}",
        b'{"run": "keptprivate \xff',
        '{"run": "3", "arguments": ["keptpri',
    ]
    lines = [json.dumps(private | start), *unreadable[:-1], json.dumps(end | private), unreadable[-1]]
    mac.write(f"{PROGRAM_RUNS}/2027-01-02.jsonl", b"\n".join(line if isinstance(line, bytes) else line.encode() for line in lines))
    older = ["2027-01-01", "2026-12-31", "2026-12-30", "2026-12-29", "2026-12-28", "2026-12-27", "2026-12-26", "2026-12-25"]
    for place, day in enumerate(older):
        path = mac.write(f"{PROGRAM_RUNS}/{day}.jsonl", json.dumps({"run": day}) + "\n")
        os.utime(path, (NOW.timestamp() + place,) * 2)  # the oldest day was changed last
    for name in ("week_2026-12-21.jsonl.gz", "week_2026-12-21.jsonl", "2027-01-03.jsonl.gz", "2027-01-03.txt", "2027-01-03-a.jsonl", "notes.jsonl"):
        mac.write(f"{PROGRAM_RUNS}/{name}", '{"run": "keptprivate"}\n')
    output = mac.push()
    copies = mac.box / STATE / "mac-state/program_runs"
    assert mac.on_box("mac-state/program_runs") == {f"{day}.jsonl" for day in ("2027-01-02", *older[:6])}
    assert [json.loads(line) for line in (copies / "2027-01-02.jsonl").read_text().split("\n") if line] == [start, end]
    for day in older[:6]:
        assert json.loads((copies / f"{day}.jsonl").read_text()) == {"run": day}
    assert not [name for name, (_, _, content) in _tree(mac.box).items() if b"keptpri" in content]
    assert output["sources"]["program_runs"] == {"files": 7, "kept_on_mac": {"lines_unreadable": len(unreadable)}}
    assert output["warnings"] == [] and "keptpri" not in mac.raw


# ---- Modes, the outbox, and what a run leaves alone


def _fill(mac: Mac) -> None:
    mac.session(CHOSEN)
    mac.write(f".claude/projects/{str(mac.home).replace('/', '-')}-NN/a.jsonl", CONTENT)
    mac.write(f"{PROGRAM_RUNS}/2026-12-25.jsonl", json.dumps({"run": "1", "program": CONTENT}) + "\n")


def _assert_private(mac: Mac) -> None:
    for folder in COPIED_FOLDERS:
        top = mac.box / STATE / folder
        assert stat.S_IMODE(top.stat().st_mode) == 0o700
        modes = {kind: {mode for found, mode, _ in _tree(top).values() if found == kind} for kind in ("folder", "file")}
        assert modes == {"folder": {0o700}, "file": {0o600}}, folder


def test_modes_on_ned_box(mac: Mac) -> None:
    _fill(mac)
    for folder in COPIED_FOLDERS:
        old = mac.box / STATE / folder / "old"
        old.mkdir(parents=True)
        (old / "it's old.jsonl").write_text("old")
        (old / "it's old.jsonl").chmod(0o644)
        old.chmod(0o755)
        old.parent.chmod(0o755)
    beside = mac.box / STATE / "beside.txt"
    beside.write_text("x")
    beside.chmod(0o644)
    mac.push()
    _assert_private(mac)
    assert stat.S_IMODE(beside.stat().st_mode) == 0o644
    mac.push()
    _assert_private(mac)


def _break_chmod(mac: Mac, folder: Path) -> None:
    """From now on, every chmod on ned-box fails."""
    chmod = folder / "chmod"
    chmod.write_text("#!/bin/sh\necho 'chmod: Operation not permitted' >&2\nexit 1\n")
    chmod.chmod(0o700)
    mac.box_path = f"{folder}:{mac.box_path}"


def _open_to_all(mac: Mac) -> None:
    """Give every source on the Mac the modes that let others read it."""
    for path in mac.home.rglob("*"):
        if not path.is_symlink():
            path.chmod(0o755 if path.is_dir() else 0o644)


@pytest.mark.parametrize("rsync_exit", [None, 23], ids=["rsync succeeds", "rsync copies and then fails"])
def test_modes_when_rsync_keeps_those_of_the_mac(mac: Mac, rsync_exit: int | None) -> None:
    mac.keeps_source_modes = True
    mac.rsync_exit = rsync_exit
    right_after: list[dict[str, int]] = []
    mac.after_rsync = lambda: right_after.append({name: stat.S_IMODE((mac.box / STATE / name).stat().st_mode) for name in COPIED_FOLDERS})
    _fill(mac)
    for more in (CHOSEN, "2027/new folder/later.jsonl"):  # the second run copies into folders that the first one closed
        mac.session(more)
        _open_to_all(mac)
        before = _mac_files(mac)
        if rsync_exit:
            mac.fail("--apply")
        else:
            mac.push()
        assert more in mac.on_box("mac-codex-sessions")
        _assert_private(mac)
        assert _mac_files(mac) == before
    # The top folders are closed before anything else runs, so nobody can reach the new copies meanwhile.
    assert right_after and all(modes == dict.fromkeys(COPIED_FOLDERS, 0o700) for modes in right_after)


def test_nothing_is_copied_when_modes_cannot_be_set(mac: Mac, tmp_path: Path) -> None:
    _fill(mac)
    old = mac.box / STATE / "mac-transcripts/old.jsonl"
    old.parent.mkdir()
    old.write_text("old")
    _break_chmod(mac, tmp_path)
    mac.fail("--apply")
    assert mac.on_box() == {"mac-transcripts/old.jsonl"}


def test_modes_that_cannot_be_set_after_the_copy(mac: Mac, tmp_path: Path) -> None:
    _fill(mac)
    _open_to_all(mac)
    mac.keeps_source_modes = True
    working_path = mac.box_path
    mac.after_rsync = lambda: _break_chmod(mac, tmp_path)
    mac.fail("--apply")
    assert mac.on_box("mac-codex-sessions") == {CHOSEN}
    assert len(mac.on_box("mac-transcripts")) == 1
    assert "mac-status.txt" in mac.on_box("mac-state")
    for folder in COPIED_FOLDERS:
        assert stat.S_IMODE((mac.box / STATE / folder).stat().st_mode) == 0o700
    mac.after_rsync = lambda: None
    mac.box_path = working_path
    mac.push()  # the next run tries again
    _assert_private(mac)


def _mac_files(mac: Mac) -> dict[str, tuple[str, int, bytes]]:
    ours = (OUTBOX, f"{STATE}/maintenance_manager", *PAGES_FOLDERS)
    return {name: entry for name, entry in _tree(mac.home).items() if not name.startswith(ours)}


def test_files_on_the_mac_are_not_changed(mac: Mac) -> None:
    _fill(mac)
    mac.session(KEPT, {"cwd": "/tmp/x"}).chmod(0o644)
    (mac.home / ".codex/sessions" / CHOSEN).chmod(0o640)
    (mac.home / ".claude/CLAUDE.md").chmod(0o444)
    before = _mac_files(mac)
    mac.push()
    mac.push()
    assert _mac_files(mac) == before


def test_outbox_is_rebuilt_from_hard_links(mac: Mac) -> None:
    _fill(mac)
    stale = [mac.write(f"{OUTBOX}/{folder}/stale.jsonl", "stale") for folder in COPIED_FOLDERS]
    mac.push()
    assert not [path for path in stale if path.exists()]
    assert not [name for name in mac.on_box() if "stale" in name]
    inodes = {path.stat().st_ino for path in (mac.home / OUTBOX).rglob("*") if path.is_file()}
    transcript = mac.home / f".claude/projects/{str(mac.home).replace('/', '-')}-NN/a.jsonl"
    assert transcript.stat().st_ino in inodes
    assert (mac.home / ".codex/sessions" / CHOSEN).stat().st_ino not in inodes
    (mac.home / ".codex/sessions" / CHOSEN).unlink()
    mac.push()
    assert not [name for name in _tree(mac.home / OUTBOX) if name.endswith("rollout-chosen.jsonl")]


# ---- Runs that copy nothing, and failures


def test_without_apply_nothing_changes(mac: Mac) -> None:
    _fill(mac)
    mac.session("2026/tree.jsonl", cwd="HOME/NN-worktrees/tester")
    mac.write(f"{OUTBOX}/mac-transcripts/earlier.jsonl", "x")
    before = _tree(mac.home), _tree(mac.box)
    code, output = mac.run()
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "pushed", True, True)
    assert (_tree(mac.home), _tree(mac.box)) == before
    assert not [command for command in mac.commands if Path(command[0]).name == "rsync" or "fetch" in command]
    assert "nn_update" not in output
    assert output["planned_actions"]
    sources = output["sources"]
    assert set(sources) == {"claude", "codex", "instructions_and_status", "logs", "program_runs"}
    assert sources["codex"]["folders"] == {"~/NN": 1, "~/NN-worktrees/tester": 1}
    assert sum(sources["claude"]["folders"].values()) == sources["claude"]["files"] == 1
    assert any("claude-CLAUDE.md" in path for path in sources["instructions_and_status"]["copies"])
    assert any("nn-leader-park.log" in path for path in sources["logs"]["copies"])
    assert [path.endswith("mac-state/program_runs/2026-12-25.jsonl") for path in sources["program_runs"]["copies"]] == [True]
    pushed = mac.push()
    assert {name: source["files"] for name, source in pushed["sources"].items()} == {name: source["files"] for name, source in sources.items()}


def test_output_of_a_push(mac: Mac) -> None:
    _fill(mac)
    output = mac.push()
    assert output["changed"] is True
    assert datetime.fromisoformat(output["time"]) == NOW
    assert output["warnings"] == []
    assert "reasons" not in output or output["reasons"] == []
    for source in output["sources"].values():
        assert set(source) == {"files", "kept_on_mac"}


@pytest.mark.parametrize("argv", [[], ["--apply"]])
def test_anywhere_but_on_the_mac_it_does_nothing(mac: Mac, argv: list[str]) -> None:
    _fill(mac)
    mac.platform = "linux"
    before = _tree(mac.home), _tree(mac.box)
    assert set(mac.fail(*argv)) == {"output_state", "reasons"}
    assert mac.commands == []
    assert (_tree(mac.home), _tree(mac.box)) == before


@pytest.mark.parametrize("failure", [1, 255, OSError("missing"), subprocess.TimeoutExpired("x", 1)], ids=["exit 1", "exit 255", "missing", "hangs"])
@pytest.mark.parametrize("program", ["ssh", "rsync"])
def test_failed_copy_is_an_error_and_the_next_run_tries_again(mac: Mac, program: str, failure: Failure) -> None:
    _fill(mac)
    mac.failures[program] = failure
    mac.fail("--apply")
    assert mac.on_box() == set()
    mac.failures.clear()
    mac.push()
    assert mac.on_box("mac-codex-sessions") == {CHOSEN}
    _assert_private(mac)


@pytest.mark.parametrize("argv", [["--unknown"], ["--appl"], ["extra"], ["--apply=yes"]])
def test_usage_error(mac: Mac, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        mac.run(*argv)
    captured = mac.capsys.readouterr()
    assert stopped.value.code == 2
    assert captured.out == "" and "usage" in captured.err.lower()
    assert mac.commands == []


def test_help(mac: Mac) -> None:
    with pytest.raises(SystemExit) as stopped:
        mac.run("--help")
    printed = mac.capsys.readouterr().out
    assert stopped.value.code == 0 and printed.startswith("usage") and "--apply" in printed
    assert mac.commands == []


# ---- The update of HOME/NN


PARK = "nn.agent_systems.named_agents.named_agent_park"
PYTHON = "/Users/x/NN/.venv/bin/python3"
OLD, NEW = "x = 1\n", "x = 2\n"


def _git(folder: Path, *arguments: str) -> str:
    command = ["git", "-C", str(folder), *arguments]
    return subprocess.run(command, check=True, capture_output=True, text=True, env=GIT_ENVIRONMENT).stdout.strip()


def _commit(repo: Path, *files: str, text: str = NEW) -> str:
    for file in files:
        (repo / file).parent.mkdir(parents=True, exist_ok=True)
        (repo / file).write_text(text)
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


class Repository:
    """HOME/NN as a real clone, and another clone that pushes changes to its origin's main."""

    def __init__(self, mac: Mac) -> None:
        self.mac, self.nn, self.other = mac, mac.home / "NN", mac.home.parent / "other"
        origin = mac.home.parent / "origin.git"
        _git(mac.home, "init", "--quiet", "--bare", "-b", "main", str(origin))
        _git(mac.home, "clone", "--quiet", str(origin), str(self.other))
        self.first = _commit(self.other, "a.py", "b.py", text=OLD)
        _git(self.other, "push", "--quiet", "origin", "HEAD:main")
        _git(mac.home, "clone", "--quiet", str(origin), str(self.nn))
        mac.real_git = mac.quick_copy = True
        mac.session(CHOSEN)

    def change_main(self, *files: str) -> str:
        commit = _commit(self.other, *(files or ("a.py",)))
        _git(self.other, "push", "--quiet", "origin", "HEAD:main")
        return commit

    def head(self) -> str:
        return _git(self.nn, "rev-parse", "HEAD")

    def ran(self, *words: str) -> bool:
        return any(all(word in command for word in words) for command in self.mac.commands)

    def assert_copied(self) -> None:
        """The pages were fetched, the copying was done, and mac-status.txt has the commit that HOME/NN is at now."""
        assert self.mac.fetched_pages == set(PAGES_FOLDERS)
        assert self.mac.on_box("mac-codex-sessions") == {CHOSEN}
        assert self.head() in (self.mac.box / STATE / "mac-state/mac-status.txt").read_text()


@pytest.fixture
def repository(mac: Mac) -> Repository:
    return Repository(mac)


def test_nn_is_updated_once(mac: Mac, repository: Repository) -> None:
    newest = repository.change_main()
    (repository.nn / "b.py").write_text("mine")  # a change that isn't in the way
    assert mac.push()["nn_update"] == "updated"
    assert (repository.head(), (repository.nn / "a.py").read_text(), (repository.nn / "b.py").read_text()) == (newest, NEW, "mine")
    repository.assert_copied()
    assert mac.push()["nn_update"] == "up_to_date"
    assert not repository.ran("ps") and not repository.ran("merge")


def test_own_commit_with_nothing_new_on_main_is_up_to_date(mac: Mac, repository: Repository) -> None:
    own = _commit(repository.nn, "b.py", text="mine")
    assert mac.push()["nn_update"] == "up_to_date" and repository.head() == own


def test_update_waits_for_named_agent_park(mac: Mac, repository: Repository) -> None:
    newest = repository.change_main("README.md")
    mac.processes = [f"{PYTHON} -m {PARK} tester"]
    output = mac.push()
    assert (output["nn_update"], output["warnings"], repository.head()) == ("waiting", [], repository.first)
    assert _git(repository.nn, "status", "--porcelain") == ""
    repository.assert_copied()
    mac.processes = []
    assert mac.push()["nn_update"] == "updated" and repository.head() == newest


def test_other_programs_and_mentions_of_named_agent_park_delay_nothing(mac: Mac, repository: Repository) -> None:
    repository.change_main("src/nn/identity_and_security/a.py")
    mac.processes = [
        f"{PYTHON} -m nn.identity_and_security.github_account_token_store",
        f"claude --append-system-prompt As your last act, run uv run python -m {PARK} tester",
        f"/bin/zsh -c uv run python -m {PARK} tester",
        f"{PYTHON} -m nn.tools.a_tool {PARK}",
        f"{PYTHON} -m nn.tools.a_tool python -m {PARK}",
        f"{PYTHON} -m {PARK}_other",
        f"vim {PARK}",
    ]
    assert mac.push()["nn_update"] == "updated"


@pytest.mark.parametrize("name", ["python", "/opt/homebrew/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python"])
def test_other_names_of_python_count(mac: Mac, repository: Repository, name: str) -> None:
    repository.change_main()
    mac.processes = [f"{name} -m {PARK} tester"]
    assert mac.push()["nn_update"] == "waiting"


@pytest.mark.parametrize(("program", "failure"), [("git fetch", 128), ("git fetch", subprocess.TimeoutExpired("git", 60)), ("ps", 1)], ids=str)
def test_update_that_fails_is_an_error_and_the_files_are_still_copied(mac: Mac, repository: Repository, program: str, failure: Failure) -> None:
    newest = repository.change_main()
    mac.failures[program] = failure
    mac.failure_stderr = "fatal: unable to access the remote"
    output = mac.fail("--apply")
    assert (output["nn_update"], repository.head()) == ("failed", repository.first)
    assert failure != 128 or mac.failure_stderr in " ".join(output["reasons"])
    repository.assert_copied()
    mac.failures.clear()
    assert mac.push()["nn_update"] == "updated" and repository.head() == newest


@pytest.mark.parametrize("committed", [True, False])
def test_own_work_in_the_way_is_an_error_and_is_kept(mac: Mac, repository: Repository, committed: bool) -> None:
    repository.change_main()
    if committed:
        _commit(repository.nn, "b.py", text="mine")
    else:
        (repository.nn / "a.py").write_text("mine")
    before = repository.head(), (repository.nn / "a.py").read_text(), (repository.nn / "b.py").read_text()
    output = mac.fail("--apply")
    assert output["nn_update"] == "failed"
    assert ("fast-forward" if committed else "a.py") in " ".join(output["reasons"])
    assert (repository.head(), (repository.nn / "a.py").read_text(), (repository.nn / "b.py").read_text()) == before
    repository.assert_copied()


@pytest.mark.parametrize("before_choosing", [False, True])
def test_nn_is_updated_even_if_the_copying_fails(mac: Mac, repository: Repository, before_choosing: bool) -> None:
    newest = repository.change_main()
    if before_choosing:
        (mac.home / ".claude/settings.json").chmod(0)
    else:
        mac.failures["ssh"] = 255
    output = mac.fail("--apply")
    assert (output["nn_update"], repository.head(), mac.on_box()) == ("updated", newest, set())
    assert mac.fetched_pages == set(PAGES_FOLDERS)
    assert not before_choosing or set(output) == {"output_state", "reasons", "nn_update"}


def test_quiet_shortens_the_output_unless_there_is_something_to_report(mac: Mac, repository: Repository) -> None:
    pushed = {"output_state": "pushed", "time": mac.run()[1]["time"]}
    assert mac.run("--quiet") == (0, pushed)
    assert mac.run("--apply", "--quiet") == (0, pushed | {"nn_update": "up_to_date"}) and mac.stderr == ""
    repository.assert_copied()
    repository.change_main()
    mac.processes = [f"{PYTHON} -m {PARK} tester"]
    assert mac.run("--apply", "--quiet") == (0, pushed | {"nn_update": "waiting"}) and mac.stderr == ""
    mac.processes = []
    code, output = mac.run("--apply", "--quiet")
    assert (code, output["output_state"], output["nn_update"]) == (0, "pushed", "updated") and "sources" in output
    mac.failures["git fetch"] = 128
    assert mac.fail("--apply", "--quiet")["nn_update"] == "failed"
    mac.failures = {"rsync": 23}
    assert mac.fail("--apply", "--quiet")["nn_update"] == "up_to_date"
    mac.failures = {}
    (mac.home / STATE / LOGS[0]).unlink()
    code, output = mac.run("--apply", "--quiet")
    assert code == 0 and len(output["warnings"]) == 1
