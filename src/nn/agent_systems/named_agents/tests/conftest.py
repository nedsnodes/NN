"""A temporary machine for the tests of the four tools that start, park, resume and wake named agents.

It is built from section 1 of agent_systems__contract: real git on a temporary repository, real Unix sockets, and a fake for every other program.
A command that the contract doesn't list fails the test."""

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.tests.nn_gdocs_read__common import without_mark_option

NAME = "trial"
ACCOUNT = "test-account"
TOKEN = "github_pat_test_secret"
GITHUB_TOKEN_VARIABLES = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"}
FOLDER_ID = "FOLDER"
INSTRUCTIONS_ID = "INSTRUCTIONS"
TASKS_ID = "TASKS"
START_DOCS_LIST = "src/nn/agent_systems/agent_instructions/agent_start_files.json"
GLOSSARIES_LIST = "src/nn/pinfo/glossaries/glossaries_list.json"
ONLY_THE_SHARED_GLOSSARY = ({"file": "src/nn/pinfo/glossaries/docs/NN_glossary.md", "agent_name_starts": []},)  # so it adds no start doc
MODULES = "nn.agent_systems.named_agents."
SHARED_TEXTS = {  # the made-up shared texts that go into a standing text: the one for all named agents, and one for each kind
    "named_agent": "FOR ALL AGENTS: you are {name}.\n\n- It has a list.",
    "test_manager": "FOR THE PLANNERS OF TESTS, such as {name}.",
    "coder": "FOR THE WRITERS OF CODE, such as {name}.",
    "test_coder": "FOR THE WRITERS OF TESTS, such as {name}.",
}
NO_TASKS = """| ID | Title | Owner | $task_progress | #blocked_by | NN_savings | NN_cost | Next step |
| --- | --- | --- | --- | --- | --- | --- | --- |
"""


class Machine:
    def __init__(self, folder: Path, sockets: Path, name: str = NAME) -> None:
        from nn.agent_systems.named_agents.named_agent_park import NamedAgentParkPaths
        from nn.agent_systems.named_agents.named_agent_start import NamedAgentStartPaths

        self.folder, self.sockets, self.name = folder, sockets, name
        shared = {
            "worktrees_folder": folder / "worktrees",
            "instructions_folder": folder / "instructions",
            "github_token_folder": folder / "tokens",
            "claude_json": folder / "claude.json",
            "state_folder": folder / "state",
            "claude_projects_folder": folder / "projects",
            "nn_gdocs_bin_folder": folder / "gdocs-bin",
            "shared_texts": folder / "shared-texts",
            "reader_report_settings": folder / "reader_report_trial.json",  # not there unless a test writes it
        }
        self.config = folder / "instructions" / "nn-agents.json"
        self.sessions_folder = folder / "sessions"
        self.start_paths = NamedAgentStartPaths(**shared, transcript_links_folder=folder / "transcript-links")
        self.page_check_log = folder / "logs" / "page-check" / "program_output.log"  # no folder of it is there unless a test makes it
        park_only = {"main_checkout": folder / "NN", "session_end_page_corrections_log": self.page_check_log}
        self.park_paths = NamedAgentParkPaths(**shared, **park_only, config=self.config, sessions_folder=self.sessions_folder)
        for path in ("worktrees", "instructions", "tokens", "sessions", "state", "projects", "shared-texts"):
            (folder / path).mkdir()
        for kind, text in SHARED_TEXTS.items():
            self.shared_text(kind).write_text(text + "\n")
        state = folder / "state" / name  # the agent's own folder, which no test finds there unless it wrote something: the tools must make it
        self.record, self.session_list_file, self.park_log = state / "session_record.json", state / "session_list.jsonl", state / "park.log"
        self.dialog, self.first_prompt, self.standing_text = state / "previous_dialog.md", state / "first_prompt.md", state / "standing_text.md"
        self.start_docs = state / "start_docs"
        self.worktree = folder / "worktrees" / name
        self.instructions = folder / "instructions" / f"{name}__instructions.md"
        self.instructions.write_text("You are trial.")
        self.token = folder / "tokens" / f"{ACCOUNT}.token"
        self.token.write_text(TOKEN + "\n")
        self.claude_json = folder / "claude.json"
        self.write_config()

        self.tmux: set[str] = set()
        self.docs = {INSTRUCTIONS_ID: "You are trial, as the doc says now.", TASKS_ID: NO_TASKS}
        self.files = [{"id": "OTHER", "name": "other__instructions"}, {"id": INSTRUCTIONS_ID, "name": f"{name}__instructions"}]
        self.login = ACCOUNT  # whose token GitHub says it is
        self.saved_sign_in: str | None = None  # the active account of gh's saved sign-in
        self.logins: dict[str, str] = {}  # whose the other tokens are that a test gives the process
        self.pull_requests: dict[str, list[dict]] = {}  # the pull requests that GitHub lists for a commit
        self.open_pull_requests = ""  # the text that gh pr list prints
        self.commands: list[list[str]] = []
        self.environments: list[dict] = []  # the environment that each of these commands got
        self.unlisted: list[list[str]] = []  # commands that the contract doesn't list, because a tool may survive the exception that they raise
        self.tmux_environments: list[dict | None] = []
        self.alerts: list[tuple[str, str]] = []  # (sender, text)
        self.messages: list[tuple[str, set[str]]] = []  # what a park helper told the agent, and the tmux sessions at that moment
        self.answers = []  # functions that may answer a command, or raise, before the machine does
        self.now = 0.0
        self.events: list[tuple[float, object]] = []
        self.listeners: dict[str, socket.socket] = {}
        self.socket_paths: dict[str, Path] = {}

    # --- setting things up

    def write_config(self, **changes) -> None:
        agents = {self.name: {"github_account": ACCOUNT}, "other": {"github_account": ACCOUNT}}
        config = {"folder_id": FOLDER_ID, "agent_tasks_id": TASKS_ID, "agents": agents, **changes}
        self.config.write_text(json.dumps({key: value for key, value in config.items() if value is not None}))

    def note_file(self, session_id: str, name: str | None = None) -> Path:
        """Where an agent writes the session handoff note of this session."""
        return self.folder / "state" / (name or self.name) / "session_handoff_notes" / f"{session_id}.md"

    def write_note(self, session_id: str, text: str, name: str | None = None) -> Path:
        file = self.note_file(session_id, name)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def write_state(self, file: Path, text: str) -> None:
        """Writes one of the files in the agent's own folder, which may not be there yet."""
        file.parent.mkdir(exist_ok=True)
        file.write_text(text)

    def write_record(self, session_id: str, *, resumed_at: float | None = None, **more) -> None:
        self.write_state(self.record, json.dumps({"session_id": session_id, "resumed_at": resumed_at, **more}))

    def shared_text(self, kind: str) -> Path:
        return self.start_paths.shared_texts / f"{kind}_standing_text__prompt.md"

    def instruct(self, text: str) -> None:
        """The instructions doc says this now, and so does the file from the last export."""
        self.docs[INSTRUCTIONS_ID] = text
        self.instructions.write_text(text)

    def write_reader_report_window(self, first_day: int, last_day: int) -> None:
        """The trial of reader reports runs between these days, counted from now."""
        start, end = ((datetime.now(UTC) + timedelta(days=day)).isoformat() for day in (first_day, last_day))
        self.start_paths.reader_report_settings.write_text(json.dumps({"start": start, "end": end}))

    def write_ignored_keys(self, session_note) -> None:
        """Keys that no tool uses any more, with values of the wrong type."""
        agents = {self.name: {"github_account": ACCOUNT, "session_note": session_note}}
        self.write_config(agents=agents, mac_agents="agy")

    def session_list(self) -> list[dict]:
        file = self.session_list_file
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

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

    def copy_repository(self, template: "Machine") -> None:
        """What make_repository made on another machine. Copying it is much quicker, because it runs no git."""
        self.origin, self.repository = self.folder / "origin.git", self.folder / "NN"
        for source, target in ((template.origin, self.origin), (template.repository, self.repository), (template.worktree, self.worktree)):
            shutil.copytree(source, target, symlinks=True)
        for file in (self.worktree / ".git", self.repository / ".git" / "config", self.repository / ".git" / "worktrees" / NAME / "gitdir"):
            file.write_text(file.read_text().replace(str(template.worktree), str(self.worktree)).replace(str(template.folder), str(self.folder)))

    def move_main(self) -> str:
        """A commit reaches origin's main that this machine hasn't fetched."""
        other = self.folder / "another-clone"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True, capture_output=True)
        commit = self.commit("newer", other)
        self.git("push", "-q", "origin", "HEAD:main", folder=other)
        return commit

    def push_to_main(self, files: dict[str, str | None]) -> None:
        """A commit with these files reaches origin's main, and this machine has fetched it. None deletes a file."""
        for name, text in files.items():
            file = self.repository / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.unlink(missing_ok=True)
            if text is not None:
                file.write_text(text, encoding="utf-8")
        self.git("add", "--all", folder=self.repository)
        self.git("commit", "-q", "--allow-empty", "-m", "files", folder=self.repository)
        self.git("push", "-q", "origin", "main", folder=self.repository)

    def push_start_docs(self, docs: dict[str, str | None], kinds: dict[str, list[dict]], glossaries: Sequence[dict] = ONLY_THE_SHARED_GLOSSARY) -> None:
        """These docs, the list of what each kind of agent gets and the list of glossaries are on origin's main, and every agent gets them."""
        lists = {START_DOCS_LIST: json.dumps({"kinds": kinds}), GLOSSARIES_LIST: json.dumps({"glossaries": list(glossaries)})}
        self.push_to_main({**lists, **docs})
        self.give_start_docs_to("all")

    def give_start_docs_to(self, agents) -> None:
        self.config.write_text(json.dumps({**json.loads(self.config.read_text()), "start_docs_agents": agents}))

    def write_transcript(self, session_id: str, *, written_at: float | None = None, text="{}\n") -> Path:
        transcript = self.folder / "projects" / "-worktrees-trial" / f"{session_id}.jsonl"
        transcript.parent.mkdir(exist_ok=True)
        transcript.write_text(text)
        if written_at is not None:
            os.utime(transcript, (written_at, written_at))
        return transcript

    def project_folder(self, worktree: str | None = None) -> Path:
        """Where Claude Code keeps the transcripts of the sessions in this worktree."""
        path = self.start_paths.worktrees_folder / (worktree or self.name)
        return self.folder / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(path))

    def start_session(self, name: str | None = None, status: str = "idle", **fields) -> str:
        """Claude Code runs as name, in a tmux session. Returns its socket's path."""
        name = name or self.name
        self.end_session(name)
        path = str(self.socket_paths.setdefault(name, self.sockets / str(len(self.socket_paths))))  # not the name, which may be too long
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(path)
        listener.listen(4096)
        listener.setblocking(False)
        self.listeners[name] = listener
        record = {"name": name, "sessionId": f"session-of-{name}", "status": status, "messagingSocketPath": path, **fields}
        (self.sessions_folder / f"{name}.json").write_text(json.dumps(record))
        self.tmux.add(name)
        return path

    def change_session(self, name: str | None = None, **fields) -> None:
        file = self.sessions_folder / f"{name or self.name}.json"
        file.write_text(json.dumps({**json.loads(file.read_text()), **fields}))

    def end_session(self, name: str | None = None) -> None:
        name = name or self.name
        self.tmux.discard(name)
        if listener := self.listeners.pop(name, None):
            listener.close()
            self.socket_paths[name].unlink()
            (self.sessions_folder / f"{name}.json").unlink(missing_ok=True)

    # --- time

    def at(self, moment: float, event) -> None:
        self.events.append((moment, event))

    def sleep(self, seconds: float) -> None:
        end = self.now + seconds
        while due := [event for event in self.events if event[0] <= end]:
            first = min(due, key=lambda event: event[0])
            self.events.remove(first)
            self.now = max(self.now, first[0])
            first[1]()
        self.now = end
        for listener in self.listeners.values():  # so that no session's queue of connections fills up
            try:
                while True:
                    listener.accept()[0].close()
            except OSError:  # nobody is waiting, or a test closed the socket
                pass

    # --- the programs

    def run(self, command, **options):
        command = [str(part) for part in command]
        self.commands.append(command)
        self.environments.append(dict(os.environ if options.get("env") is None else options["env"]))
        for answer in list(self.answers):
            result = answer(command)
            if result is not None:
                return result
        try:
            return self._answer(command, options)
        except AssertionError:
            self.unlisted.append(command)
            raise

    def _answer(self, command, options):
        program = Path(command[0]).name
        if program == "git":
            return subprocess.run(command, check=False, **options)
        if program == "tmux":
            self.tmux_environments.append(options.get("env"))
            return done(command, *self._tmux(command[1:]))
        if command[:3] == ["gh", "api", "user"]:
            token = options["env"].get("GH_TOKEN")
            login = {TOKEN: self.login, None: self.saved_sign_in, **self.logins}.get(token)
            assert login, "nobody has signed in"
            return done(command, 0, json.dumps({"login": login, "id": 42}))
        if command == ["gh", "config", "get", "--host", "github.com", "user"]:
            assert not GITHUB_TOKEN_VARIABLES & set(options["env"])  # gh could answer from one of them
            return done(command, 0, self.saved_sign_in + "\n") if self.saved_sign_in else done(command, 1)
        if command[:2] == ["gh", "api"] and command[2].startswith("repos/{owner}/{repo}/commits/") and command[2].endswith("/pulls"):
            assert len(command) == 3 and Path(options["cwd"]) == self.worktree, (command, options.get("cwd"))
            return done(command, 0, json.dumps(self.pull_requests.get(command[2].split("/")[4], [])))
        if program == "nn-gdocs" and command[1:3] == ["--account", "claude"]:
            return done(command, *self._nn_gdocs(command[3:]))
        if command[1:3] == ["-m", MODULES + "send_named_agent_alert"]:
            self.alerts.append((command[command.index("--from") + 1], command[command.index("--") + 1]))
            return done(command, 0)
        if command[1:] == ["-m", MODULES + "send_named_agent_message", "--from", "named_agent_park", "--to", self.name]:
            self.messages.append((options["input"], set(self.tmux)))
            return done(command, 0)
        if program == "osascript":  # on a Mac, a park that failed also shows a notification
            return done(command, 0)
        if command[:5] == ["gh", "pr", "list", "--repo", "nedsnodes/NN"]:
            assert command[5:10] == ["--limit", "200", "--json", "url,title,headRefName", "--jq"] and len(command) == 11, command
            assert re.search(rf"(?<![\w-]){self.name}/", command[10]), command  # the filter keeps the pull requests of this agent's branches
            return done(command, 0, self.open_pull_requests)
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
        if verb == "rename-session":
            assert rest[0] == "-t" and rest[1].startswith("="), rest
            old, new = rest[1][1:], rest[2]
            if new in self.tmux:
                return 1, "", "duplicate session"
            self.tmux.discard(old)  # the helper itself runs in this session, so it isn't in self.tmux unless a test put it there
            self.tmux.add(new)
            return 0, ""
        raise AssertionError(f"the contract lists no such tmux command: {arguments}")

    def _nn_gdocs(self, arguments):
        verb = arguments[0]
        if arguments == ["auth", "status"]:
            return 0, json.dumps({"accounts": [{"account": "claude", "status": "ok"}]})
        if verb == "list-folder" and arguments[1] == FOLDER_ID:
            return 0, json.dumps({"files": self.files})
        if without_mark_option(arguments) == ["read", TASKS_ID, "--link_addresses"]:
            return 0, json.dumps({"text": self.docs[TASKS_ID]})
        if verb == "export":
            assert arguments[2:5] == ["--pending-suggestions", "apply", "-o"] and len(arguments) == 6, arguments
            Path(arguments[5]).write_text(self.docs[arguments[1]])
            return 0, "{}"
        raise AssertionError(f"the contract lists no such nn-gdocs command: {arguments}")

    # --- looking back

    def gdocs_commands(self) -> list[list[str]]:
        return [command for command in self.commands if Path(command[0]).name == "nn-gdocs"]

    def started(self) -> list[list[str]]:
        return [command for command in self.commands if command[:2] == ["tmux", "new-session"]]

    def misplaced_files(self) -> list[str]:
        """The files that stand beside the agent's own folder, under its name, and not in it."""
        return [path.name for path in self.start_paths.state_folder.glob("*") if path.is_file() and path.name.startswith((f"{self.name}-", f"{self.name}_"))]

    @staticmethod
    def start_doc_copies(prompt: str) -> list[Path]:
        """The files that a first prompt has Claude Code attach: each is @ and an absolute path, alone on its line."""
        return [Path(line[1:]) for line in prompt.splitlines() if line.startswith("@/")]

    def read_start_docs(self, prompt: str) -> list[str]:
        return [file.read_bytes().decode() for file in self.start_doc_copies(prompt)]

    def files_and_contents(self) -> dict[str, bytes]:
        """Everything on the machine that a tool could change, but not git's own bookkeeping of what it read."""
        skip = {"index", "FETCH_HEAD", "ORIG_HEAD"}
        return {str(path): path.read_bytes() for path in self.folder.rglob("*") if path.is_file() and path.name not in skip}


def done(command, returncode, stdout="", stderr=""):
    return subprocess.CompletedProcess(command, returncode, stdout, stderr)


def set_git_environment(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")


@pytest.fixture(scope="session")
def machine_with_a_repository(tmp_path_factory):
    folder = tmp_path_factory.mktemp("template")
    machine = Machine(folder, folder)
    with pytest.MonkeyPatch.context() as monkeypatch:
        set_git_environment(monkeypatch)
        machine.make_repository()
    return machine


@pytest.fixture
def box(box_without_git, machine_with_a_repository):
    box_without_git.copy_repository(machine_with_a_repository)
    return box_without_git


@pytest.fixture
def agent_name():
    """The name of the machine's agent. A test that needs a coder parametrizes it."""
    return NAME


@pytest.fixture
def box_without_git(tmp_path, monkeypatch, agent_name):
    """For the daemon and the message hook, which use no repository."""
    set_git_environment(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    with tempfile.TemporaryDirectory() as sockets:  # a socket's path must be short, and tmp_path may not be
        machine = Machine(tmp_path, Path(sockets), agent_name)
        yield machine
        assert machine.unlisted == [] and machine.misplaced_files() == []
        for name in list(machine.listeners):
            machine.end_session(name)


# --- a start, up to claude


@pytest.fixture
def start(box, capsys):
    """Runs the command and returns its exit code, its JSON object and its stderr."""

    from nn.agent_systems.named_agents.named_agent_start import main

    fields = {"output_state", "name", "account", "worktree", "dry_run", "changed", "reasons", "warnings"}

    def run_main(*options):
        code = main([box.name, ACCOUNT, *options], box.start_paths, run=box.run)
        printed = capsys.readouterr()
        output = json.loads(printed.out)
        assert fields <= output.keys()
        assert (output["name"], output["account"], output["worktree"]) == (box.name, ACCOUNT, str(box.worktree))
        assert output["dry_run"] is ("--dry-run" in options)
        assert TOKEN not in printed.out + printed.err
        return code, output, printed.err

    return run_main


@pytest.fixture
def read_command(box, monkeypatch):
    """Runs the command that a start gave tmux, up to claude. Returns claude's arguments."""

    from nn.agent_systems.named_agents import named_agent_start

    def run_inside(tmux_command):
        monkeypatch.chdir(box.worktree)  # where the tmux session starts
        calls, launched = [], []
        with monkeypatch.context() as patch:
            patch.setattr(named_agent_start, "exec_named_agent_claude", lambda *arguments, **keywords: calls.append((arguments, keywords)))
            named_agent_start.main(tmux_command[tmux_command.index("-m") + 2 :], box.start_paths, run=box.run)
        [(arguments, keywords)] = calls
        assert arguments[:2] == (box.name, ACCOUNT)
        fakes = {"environment": {"PATH": "/bin"}, "execvpe": lambda *call: launched.append(call), "run": box.run}
        named_agent_start.exec_named_agent_claude(box.name, ACCOUNT, box.start_paths, **{**keywords, **fakes})
        [(_, command, _)] = launched
        return list(command)

    return run_inside


@pytest.fixture
def read_prompt(read_command):
    """Claude's first prompt, which is its last argument."""
    return lambda tmux_command: read_command(tmux_command)[-1]


@pytest.fixture
def start_and_read_prompt(start, read_prompt):
    """Runs the command, and then the command that it gives tmux, up to claude. Returns the first's JSON object and claude's first prompt."""

    def run_both(*options):
        code, output, _ = start(*options)
        assert (code, output["output_state"]) == (0, "started")
        return output, read_prompt(output["tmux_command"])

    return run_both
