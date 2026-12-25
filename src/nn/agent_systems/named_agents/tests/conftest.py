"""A temporary machine for the tests of the four tools that start, park, resume and wake named agents.

It is built from section 1 of agent_systems__contract: real git on a temporary repository, real Unix sockets, and a fake for every other program.
A command that the contract doesn't list fails the test."""

import json
import socket
import subprocess
import tempfile
from pathlib import Path

import pytest

# Import nothing from nn at the top: pytest reads this file before src/nn/conftest.py replaces HOME, and the tools build their default paths on import.

NAME = "trial"
ACCOUNT = "test-account"
TOKEN = "github_pat_test_secret"
FOLDER_ID = "FOLDER"
SCRATCHPAD_ID = "SCRATCHPAD"
HANDOFF_ID = "HANDOFF"
CURSOR = "[2026-12-08 15:50 PST — agy → trial]"
MODULES = "nn.agent_systems.named_agents."


HANDOFF_TEXT = f"""Parent: agents_roster · Owner: {NAME}

Last updated: 2026-12-08 16:00 PST · Status: parked · Last scratchpad entry handled: {CURSOR}
## 0. First Actions on Waking
Do the thing.
"""


class Machine:
    def __init__(self, folder: Path, sockets: Path) -> None:
        from nn.agent_systems.named_agents.named_agent_park import NamedAgentParkPaths
        from nn.agent_systems.named_agents.named_agent_start import NamedAgentStartPaths

        self.folder, self.sockets = folder, sockets
        shared = {
            "worktrees_folder": folder / "worktrees",
            "instructions_folder": folder / "instructions",
            "github_token_folder": folder / "tokens",
            "claude_json": folder / "claude.json",
            "state_folder": folder / "state",
            "claude_projects_folder": folder / "projects",
            "nn_gdocs_bin_folder": folder / "gdocs-bin",
        }
        self.config = folder / "instructions" / "nn-agents.json"
        self.sessions_folder = folder / "sessions"
        self.start_paths = NamedAgentStartPaths(**shared)
        self.park_paths = NamedAgentParkPaths(**shared, config=self.config, sessions_folder=self.sessions_folder, nn_gdocs=folder / "gdocs-bin" / "nn-gdocs")
        for path in ("worktrees", "instructions", "tokens", "sessions", "state", "projects"):
            (folder / path).mkdir()
        self.worktree = folder / "worktrees" / NAME
        self.instructions = folder / "instructions" / f"{NAME}__instructions.md"
        self.instructions.write_text("You are trial.")
        self.token = folder / "tokens" / f"{ACCOUNT}.token"
        self.token.write_text(TOKEN + "\n")
        self.record = folder / "state" / f"{NAME}-session.json"
        self.claude_json = folder / "claude.json"
        self.write_config()

        self.tmux: set[str] = set()
        self.docs = {SCRATCHPAD_ID: f"{CURSOR} old message\n", HANDOFF_ID: HANDOFF_TEXT}
        self.files = [{"id": HANDOFF_ID, "name": f"NN {NAME}__handoff"}, {"id": "OTHER", "name": "NN other__handoff"}]
        self.login = ACCOUNT  # whose token GitHub says it is
        self.commands: list[list[str]] = []
        self.alerts: list[tuple[str, str]] = []  # (sender, text)
        self.answers = []  # functions that may answer a command, or raise, before the machine does
        self.listeners: dict[str, socket.socket] = {}

    # --- setting things up

    def write_config(self, **changes) -> None:
        agents = {NAME: {"github_account": ACCOUNT}, "other": {"github_account": ACCOUNT}}
        config = {"folder_id": FOLDER_ID, "scratchpad_id": SCRATCHPAD_ID, "agents": agents, **changes}
        self.config.write_text(json.dumps({key: value for key, value in config.items() if value is not None}))

    def git(self, *arguments: str, folder: Path | None = None, check=True) -> str:
        identity = ["-c", "user.name=someone", "-c", "user.email=someone@example.invalid"] if "commit" in arguments else []
        done = subprocess.run(["git", "-C", str(folder or self.worktree), *identity, *arguments], capture_output=True, text=True, check=check)
        return done.stdout.strip()

    def commit(self, file: str, folder: Path | None = None) -> str:
        folder = folder or self.worktree
        (folder / file).write_text(file)
        self.git("add", file, folder=folder)
        self.git("commit", "-q", "-m", f"add {file}", folder=folder)
        return self.git("rev-parse", "HEAD", folder=folder)

    def make_repository(self) -> None:
        self.origin, self.repository = self.folder / "origin.git", self.folder / "NN"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repository)], check=True, capture_output=True)
        self.git("switch", "-q", "-c", "main", folder=self.repository)
        self.commit("first", self.repository)
        self.git("push", "-q", "origin", "main", folder=self.repository)
        self.git("worktree", "add", "-q", "--detach", str(self.worktree), "origin/main", folder=self.repository)

    def move_main(self) -> str:
        """A commit reaches origin's main that this machine hasn't fetched."""
        other = self.folder / "another-clone"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True, capture_output=True)
        commit = self.commit("newer", other)
        self.git("push", "-q", "origin", "HEAD:main", folder=other)
        return commit

    def write_transcript(self, session_id: str, text="{}\n") -> Path:
        transcript = self.folder / "projects" / "-worktrees-trial" / f"{session_id}.jsonl"
        transcript.parent.mkdir(exist_ok=True)
        transcript.write_text(text)
        return transcript

    def start_session(self, name: str = NAME, status: str = "idle", **fields) -> str:
        """Claude Code runs as name, in a tmux session. Returns its socket's path."""
        self.end_session(name)
        path = str(self.sockets / f"{name}.sock")
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(path)
        listener.listen(4096)
        listener.setblocking(False)
        self.listeners[name] = listener
        record = {"name": name, "sessionId": f"session-of-{name}", "status": status, "messagingSocketPath": path, **fields}
        (self.sessions_folder / f"{name}.json").write_text(json.dumps(record))
        self.tmux.add(name)
        return path

    def end_session(self, name: str = NAME) -> None:
        self.tmux.discard(name)
        if listener := self.listeners.pop(name, None):
            listener.close()
            (self.sockets / f"{name}.sock").unlink()
            (self.sessions_folder / f"{name}.json").unlink(missing_ok=True)

    def sleep(self, seconds: float) -> None:
        for listener in self.listeners.values():  # so that no session's queue of connections fills up
            try:
                while True:
                    listener.accept()[0].close()
            except BlockingIOError:
                pass

    # --- the programs

    def run(self, command, **options):
        command = [str(part) for part in command]
        self.commands.append(command)
        for answer in list(self.answers):
            result = answer(command)
            if result is not None:
                return result
        program = Path(command[0]).name
        if program == "git":
            return subprocess.run(command, check=False, **options)
        if program == "tmux":
            return done(command, *self._tmux(command[1:]))
        if command[:3] == ["gh", "api", "user"]:
            assert options["env"]["GH_TOKEN"] == TOKEN
            return done(command, 0, json.dumps({"login": self.login, "id": 42}))
        if program == "nn-gdocs" and command[1] == "--account":
            return done(command, *self._nn_gdocs(command[2], command[3:]))
        if command[1:3] == ["-m", MODULES + "send_named_agent_alert"]:
            self.alerts.append((command[command.index("--from") + 1], command[command.index("--") + 1]))
            return done(command, 0)
        if program == "osascript":  # on a Mac, a park that failed also shows a notification
            return done(command, 0)
        raise AssertionError(f"the contract lists no such command: {command}")

    def _tmux(self, arguments):
        verb, rest = arguments[0], arguments[1:]
        if verb == "has-session":
            assert rest[0] == "-t" and rest[1].startswith("="), rest
            return (0 if rest[1][1:] in self.tmux else 1), ""
        if verb == "new-session":
            assert rest[:2] == ["-d", "-s"], rest
            if rest[2] in self.tmux:
                return 1, "", "duplicate session"
            self.tmux.add(rest[2])
            return 0, ""
        if verb == "kill-session":
            assert rest[0] == "-t" and rest[1].startswith("="), rest
            name = rest[1][1:]
            existed = name in self.tmux
            self.end_session(name)
            return (0 if existed else 1), ""
        raise AssertionError(f"the contract lists no such tmux command: {arguments}")

    def _nn_gdocs(self, account, arguments):
        verb = arguments[0]
        if verb == "list-folder" and arguments[1] == FOLDER_ID:
            return 0, json.dumps({"files": self.files})
        if verb == "read":
            return 0, json.dumps({"text": self.docs[arguments[1]]})
        raise AssertionError(f"the contract lists no such nn-gdocs command: {arguments}")

    # --- looking back

    def started(self) -> list[list[str]]:
        return [command for command in self.commands if command[:2] == ["tmux", "new-session"]]


def done(command, returncode, stdout="", stderr=""):
    return subprocess.CompletedProcess(command, returncode, stdout, stderr)


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    with tempfile.TemporaryDirectory() as sockets:  # a socket's path must be short, and tmp_path may not be
        machine = Machine(tmp_path, Path(sockets))
        machine.make_repository()
        yield machine
        for name in list(machine.listeners):
            machine.end_session(name)
