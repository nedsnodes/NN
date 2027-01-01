"""Fake tmux terminals in which Claude Code sessions run, for the tests of named_agents_reconnect_and_continue and of what it types.

They are built from section 18 of agent_systems__contract. The messaging sockets are real, and a fake answers every other program.
What the contract forbids, such as keys into a terminal in which the user is writing, fails the test, even if the program catches the exception."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import tempfile
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

NOW = datetime(2026, 12, 1, 18, tzinfo=UTC)  # the moment when a test's clock says 0
MINUTE = 60
RECONNECT, RENAME = "/remote-control", "/rename"
SENDER = "named_agents_reconnect_and_continue"
END_OF_THE_LINE = "the user did not type it."
NEVER = float("inf")
FIRST_ACCOUNT, SECOND_ACCOUNT, THIRD_ACCOUNT = (f"{digit * 8}-1111-4111-8111-111111111111" for digit in "abc")
ORGANIZATION = "dddddddd-1111-4111-8111-111111111111"
EXIT_CODES = {"acted": 0, "would_act": 0, "nothing_to_do": 0, "error": 2}
FIELDS = {
    "output_state",
    "dry_run",
    "changed",
    "reconnected",
    "renamed",
    "asked_to_park",
    "continued",
    "session_ids_corrected",
    "menus_closed",
    "waiting",
    "reasons",
    "warnings",
}

DEFAULT_COLOR, GREY = "\x1b[39m", "\x1b[38;5;240m"
SIGN = "❯\N{NO-BREAK SPACE}"
SCREEN_ABOVE = [f"{GREY}❯{DEFAULT_COLOR} An older message of the user's", "", "● An older answer.", "", "─" * 80]
SCREEN_BELOW = ["─" * 80, "  ⏵⏵ bypass permissions on (shift+tab to cycle)"]
SMALL_SCREEN = ["  An older answer.", "─" * 36, "  ⏵⏵ bypass permissions on"]  # a window of 36 by 3, which has no room for the prompt
REDRAWN_AFTER = 0.4  # seconds from a change of the window's size
MENU = ["● May I run this command?", "", "  1. Yes", "  2. No", "", "  Esc to cancel"]
MENU_WITH_THE_SIGN = [*SCREEN_ABOVE, "May I run this command?", "", "❯ 1. Yes", "  2. No", "", "  Esc to cancel"]
MENU_BELOW_WHAT_READS_LIKE_A_PROMPT = ["● An older answer.", f"{DEFAULT_COLOR}{SIGN}", "", *MENU]
# The menu of /plugins, a plugin's details in it, and its search
PLUGINS_MENU, PLUGIN_DETAILS, PLUGIN_SEARCH = (
    [
        *SCREEN_ABOVE,
        "  Plugins  Discover  Installed  Marketplaces",
        "",
        "  ❯ a_plugin",
        "",
        f"{GREY}  enter to select · \x1b[1mesc\x1b[22m {rest}{DEFAULT_COLOR}",
        "",
        "",
    ]
    for rest in ("to close", "to go back", "to clear")
)

# What Claude Code asks in a session from before the user signed in to another account
QUESTION_TITLE = "This session belongs to another account"
QUESTION_COLOR = "\x1b[38;5;153m"
QUESTION = [
    *SCREEN_ABOVE[:4], f"{QUESTION_COLOR}{'─' * 80}", f"  \x1b[1m{QUESTION_TITLE}\x1b[0m{DEFAULT_COLOR}", "", "  Started as    old@example.com",
    "  Logged in as  new@example.com", "", f"  {QUESTION_COLOR}❯ Exit Claude Code{DEFAULT_COLOR}", "", "", "  enter to confirm · esc to exit",
    f"{QUESTION_COLOR}{'─' * 60} an_agent ──{DEFAULT_COLOR}",
]  # fmt: skip
QUESTION_IN_A_NARROW_WINDOW = [  # 44 columns wide, so that the line above the title takes up two rows
    "❯ The usage limit that stopped you is over.", "Go on with what", "  … +4 lines", "", f"{QUESTION_COLOR}{'─' * 44}", "─" * 18,
    f"  \x1b[1m{QUESTION_TITLE}\x1b[0m{DEFAULT_COLOR}", "", "  Started as    old@example.com", "  Logged in as  new@example.com", "",
    f"  {QUESTION_COLOR}❯ Exit Claude Code{DEFAULT_COLOR}", *[""] * 6, "  enter to confirm · esc to exit", f"{QUESTION_COLOR}{'─' * 33} an_agent ─{DEFAULT_COLOR}",
]  # fmt: skip
LINES_ABOVE = 30  # how many lines above the screen the program may read

# What Claude Code writes when somebody types /remote-control
RECONNECT_RECORD = {
    "type": "system",
    "subtype": "local_command",
    "content": "<command-name>/remote-control</command-name>\n            <command-message>remote-control</command-message>\n            <command-args></command-args>",
    "level": "info",
    "isMeta": False,
    "entrypoint": "cli",
}


def answer(text: str = "Done.", **fields) -> dict:
    """The last line of a turn that ended in the ordinary way."""
    message = {"role": "assistant", "model": "claude-opus-5-6", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
    return {"type": "assistant", "isSidechain": False, "uuid": str(uuid.uuid4()), "message": message, **fields}


def api_error(error: str = "rate_limit", **fields) -> dict:
    """What Claude Code itself writes when a request fails, such as at the usage limit."""
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    content = [{"type": "text", "text": "You've hit your weekly limit · resets Dec 4, 3am (America/Los_Angeles)" if error == "rate_limit" else "API Error"}]
    message = {"role": "assistant", "model": "<synthetic>", "stop_reason": "stop_sequence", "usage": usage, "content": content}
    return {**answer(), "message": message, "error": error, "isApiErrorMessage": True, "apiErrorStatus": 429 if error == "rate_limit" else 500, **fields}


def session_owner(account: str, organization: str = ORGANIZATION) -> dict:
    """What Claude Code writes to say which account the session belongs to."""
    return {"type": "session-owner", "accountUuid": account, "organizationUuid": organization, "via": "login"}


def user_wrote(moment: datetime, text: str = "Please go on.") -> dict:
    message = {"role": "user", "content": text}
    return {"type": "user", "entrypoint": "cli", "origin": {"kind": "human"}, "timestamp": write_timestamp(moment), "message": message}


def agent_wrote(moment: datetime) -> dict:
    """A message from another agent."""
    message = '<cross-session-message from="uds:/tmp/1.sock" from-name="agy_manager" from-mode="bypass">\nPlease review.\n</cross-session-message>'
    origin = {"kind": "peer", "from": "uds:/tmp/1.sock", "name": "agy_manager"}
    return {**user_wrote(moment, f"Another Claude session sent a message:\n{message}"), "origin": origin, "isMeta": True}


def queue_line(operation: str, moment: datetime) -> dict:
    """What Claude Code writes when a message comes into a session's queue (enqueue) or leaves it (dequeue or remove)."""
    content = {} if operation == "dequeue" else {"content": "Please review."}
    return {"type": "queue-operation", "operation": operation, "timestamp": write_timestamp(moment), **content}


def write_timestamp(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def notification() -> dict:
    content = "<task-notification>\n<task-id>b1</task-id>\n</task-notification>"
    return {"type": "user", "isSidechain": False, "message": {"role": "user", "content": content}, "origin": {"kind": "task-notification"}}


class Terminal:
    """One session of Claude Code in a tmux session: its file, its transcript, its socket and its screen."""

    def __init__(self, trial: ClaudeTerminals, name: str, number: int, records: list[dict], fields: dict) -> None:
        self.trial, self.name, self.pane = trial, name, f"%{number}"
        self.session_id = str(uuid.uuid4())
        self.file = trial.paths.sessions_folder / f"{1_000 + number}.json"
        self.worktree = trial.paths.worktrees_folder / name
        self.worktree.mkdir(exist_ok=True)
        self.transcript = trial.paths.claude_projects_folder / re.sub(r"[^A-Za-z0-9]", "-", str(self.worktree)) / f"{self.session_id}.jsonl"
        self.transcript.parent.mkdir(exist_ok=True)
        self.transcript.touch()
        self.listener = socket.socket(socket.AF_UNIX)
        path = trial.sockets / str(number)
        self.listener.bind(str(path))
        self.listener.listen(4096)
        self.listener.setblocking(False)
        self.record = {
            "name": name, "sessionId": self.session_id, "status": "idle", "messagingSocketPath": str(path), "tmux": f"{name}:@{number}.{self.pane}",
            "startedAt": trial.milliseconds(-60 * MINUTE), "bridgeSessionId": f"session_{number}", "cwd": str(self.worktree), "entrypoint": "cli",
        }  # fmt: skip
        self.change(**fields)
        self.write(*(records or [answer()]))
        self.session_record = trial.paths.agents_state_folder / name / "session_record.json"
        if self.record["entrypoint"] != "sdk-cli":  # a headless session, which has no session record
            self.write_session_record(session_id=self.session_id, resumed_at=None)

        self.prompt = ""  # the text that stands in the prompt
        self.placeholder = ""  # the grey text that Claude Code shows while the prompt is empty
        self.is_the_programs = False  # whether the program typed what stands in the prompt
        self.above = SCREEN_ABOVE  # the lines on the screen above the prompt
        self.below = SCREEN_BELOW
        self.scrolled_out: list[str] = []  # the lines above the screen
        self.menu: list[str] | None = None  # the whole screen while Claude Code asks something
        self.in_mode = False
        self.is_small = False  # whether the terminal that shows the window is too small for the prompt
        self.height: int | None = None  # how many lines the window shows, the last ones, or None if it has room for all
        self.enlarged_at: float | None = None  # when the program enlarged the window, or None if it has the size of that terminal
        self.ignored_enters = 0.0
        self.connects_after: float | None = 0.0  # seconds from the Enter of /remote-control, or None if it fails
        self.is_renamed_after: float | None = 0.0  # seconds from the Enter of /rename, or None if the name stays
        self.asks_after: float | None = None  # seconds from the next Enter, which then brings up the account question
        self.asks_after_typing: float | None = None  # the same, but from the next text that is typed, before any Enter
        self.works_on = False  # whether a line that it gets starts a turn, as with the real Claude Code
        self.after_first_look: Callable[[], object] | None = None  # happens a second after the program first looks at the screen
        self.after_enlarging: Callable[[], object] | None = None  # happens while the program waits for the enlarged window
        self.typed: list[str] = []
        self.escapes = 0  # how often the program pressed Escape, which closes the menu or goes back in it
        self.sent: list[tuple[float, str]] = []

    def change(self, **fields) -> None:
        """Changes the session's file. A field that is set to ... goes away."""
        self.record = {key: value for key, value in {**self.record, **fields}.items() if value is not ...}
        self.file.write_text(json.dumps(self.record))

    def write_session_record(self, **fields) -> None:
        """What named_agent_start writes in the agent's folder, and what other programs then go by."""
        self.session_record.parent.mkdir(parents=True, exist_ok=True)
        self.session_record.write_text(json.dumps(fields))

    def write(self, *records: dict) -> None:
        """Adds these records to the transcript."""
        with self.transcript.open("a") as file:
            file.writelines(json.dumps({"timestamp": self.trial.timestamp(), "sessionId": self.session_id, **record}) + "\n" for record in records)

    def texts(self) -> list[str]:
        """What was sent to Claude Code, in order."""
        return [text for _, text in self.sent]

    def rows(self) -> list[str]:
        """The rows that the prompt takes up. A long line, such as the one to go on, has two."""
        middle = self.prompt.rfind(" ", 0, len(self.prompt) // 2)
        return [self.prompt[:middle], self.prompt[middle + 1 :]] if len(self.prompt) > 80 and middle > 0 else [self.prompt]

    def has_room(self) -> bool:
        return not (self.is_small or self.height) or (self.enlarged_at is not None and self.trial.clock >= self.enlarged_at + REDRAWN_AFTER)

    def shows_the_prompt(self) -> bool:
        """Whether the prompt is on the screen, with the line above it. A text of two rows can push that line out of a window that has room for an empty prompt."""
        lines = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in self.screen().splitlines()]
        starts = [number for number, line in enumerate(lines) if line.startswith("❯")]
        return bool(starts) and starts[-1] > 0 and lines[starts[-1] - 1].startswith("─")

    def screen(self, lines_above: int = 0) -> str:
        """What the window shows, with up to this many lines above it."""
        lines = SMALL_SCREEN if self.is_small and not self.has_room() else self.lines()
        shown = self.height if self.height and not self.has_room() else len(lines)
        return "\n".join([*self.scrolled_out, *lines][-shown - lines_above :]) + "\n"

    def lines(self) -> list[str]:
        """What a window with room for everything shows."""
        if self.menu is not None:
            return self.menu
        color = GREY if self.record["status"] in ("busy", "waiting") else DEFAULT_COLOR
        first, *more = self.rows()
        shown = f"{GREY}{self.placeholder}{DEFAULT_COLOR}" if self.placeholder and not self.prompt else first
        return [*self.above, f"{color}{SIGN}{shown}", *(f"  {row}" for row in more), *self.below]

    def ask_which_account(self) -> None:
        """Claude Code's question after the user signed in to another account."""
        self.menu = QUESTION
        self.change(status="waiting")

    def answer_which_account(self) -> None:
        """The user answers. The question stays among the lines above the screen."""
        self.menu, self.scrolled_out, self.above = None, QUESTION, ["", "─" * 80]
        self.change(status="idle")

    def press(self, keys: list[str]) -> None:
        """tmux send-keys with these arguments."""
        if keys == ["Escape"]:
            assert self.menu in (PLUGINS_MENU, PLUGIN_DETAILS, PLUGIN_SEARCH) and self.has_room() and not self.in_mode, (
                f"Escape in {self.name}, which shows no such menu"
            )
            self.escapes += 1
            if self.menu is PLUGIN_DETAILS:  # back to the list: the menu stays open, its time in the file stays, and so does the message in the queue
                self.menu = PLUGINS_MENU
                return
            self.menu = None
            self.change(status="idle", waitingFor=...)
            self.write(queue_line("dequeue", NOW + timedelta(seconds=self.trial.clock)))
            return
        commands = (RECONNECT, f"{RENAME} {self.name}")  # Claude Code carries these out at once, also while it is busy
        text = keys[1] if keys[0] == "-l" else self.prompt
        takes_text = self.record["status"] in ("idle", "shell") or (self.record["status"] == "busy" and (not text or text in commands))
        assert takes_text and not self.in_mode and self.menu is None and self.shows_the_prompt(), f"{keys} into {self.name}, which can't take them"
        assert not self.prompt or self.is_the_programs, f"{keys} into the prompt of {self.name}, in which the user is writing"
        if keys[0] == "-l":
            assert len(keys) == 2, keys
            self.type(keys[1])
            return
        has_text = False
        for key in keys:
            if key == "C-u":
                self.prompt = " ".join(self.rows()[:-1])
            elif key == "Enter" and has_text:
                self.prompt += "\n"
            elif key == "Enter":
                self.enter()
            else:
                self.type(key)
                has_text = True

    def type(self, text: str) -> None:
        self.typed.append(text)
        self.prompt += text
        self.is_the_programs = True
        if self.asks_after_typing is not None:
            self.trial.after(self.asks_after_typing, self.ask_which_account)
            self.asks_after_typing = None

    def enter(self) -> None:
        if self.ignored_enters > 0:
            self.ignored_enters -= 1
            return
        if not self.prompt:
            return
        if self.asks_after is not None:
            self.trial.after(self.asks_after, self.take_the_text_and_ask)
            self.asks_after = None
            return
        text, self.prompt, self.is_the_programs = self.prompt, "", False
        self.sent.append((self.trial.clock, text))
        if text.split()[0] == RECONNECT:
            assert not self.record.get("bridgeSessionId"), f"{text} in {self.name}, which is connected"
            if self.connects_after is not None:
                self.trial.after(self.connects_after, self.connect)
        elif text.split()[0] == RENAME:
            assert text == f"{RENAME} {self.name}" and self.record["name"] != self.name, f"{text!r} in a session of {self.name} called {self.record['name']}"
            assert self.record.get("bridgeSessionId"), f"{text} in {self.name}, which isn't connected"
            if self.is_renamed_after is not None:
                self.trial.after(self.is_renamed_after, lambda: self.change(name=self.name))
        elif self.works_on:
            self.change(status="busy")

    def take_the_text_and_ask(self) -> None:
        self.sent.append((self.trial.clock, self.prompt))
        self.prompt, self.is_the_programs = "", False
        self.ask_which_account()

    def connect(self) -> None:
        self.change(bridgeSessionId=f"session_{uuid.uuid4().hex}")


class ClaudeTerminals:
    """A temporary machine with named agents' sessions. Use it through claude_terminals."""

    def __init__(self, folder: Path, sockets: Path) -> None:
        from nn.agent_systems.named_agents.named_agents_reconnect_and_continue import NamedAgentsReconnectAndContinuePaths

        self.folder, self.sockets = folder, sockets
        self.paths = NamedAgentsReconnectAndContinuePaths(
            config=folder / "nn-agents.json", sessions_folder=folder / "sessions", claude_projects_folder=folder / "projects",
            worktrees_folder=folder / "worktrees", claude_json=folder / "claude.json", state_folder=folder / "state",
            agents_state_folder=folder / "agents",
        )  # fmt: skip
        self.sign_in(FIRST_ACCOUNT)
        self.paths.sessions_folder.mkdir()
        self.paths.claude_projects_folder.mkdir()
        self.paths.worktrees_folder.mkdir()
        self.agents: list[str] = []
        self.write_config()
        self.terminals: list[Terminal] = []
        self.clock = 0.0
        self.events: list[tuple[float, Callable[[], object]]] = []
        self.commands: list[list[str]] = []
        self.violations: list[str] = []
        self.claude_exit_code = 0
        self.claude_error: Exception | None = None
        self.while_claude_answers: Callable[[], object] | None = None  # happens during the next claude -p
        self.tmux_exit_code = 0
        self.tmux_error: Exception | None = None
        self.failing_tmux_command: str | None = None  # the only tmux command that fails, such as send-keys
        self.parks: set[str] = set()  # the tmux sessions of the helpers that park agents, such as trial-quiet-park
        self.park_look_up_error: Exception | None = None  # what tmux has-session raises
        self.enlarged: list[str] = []  # the sessions whose windows the program enlarged
        self.alerts: list[str] = []  # the texts for a manager, also those of a command that failed
        self.alerts_about: list[str] = []  # the options --about of these alerts
        self.kept_for_nn_leader: list[str] = []  # the same for the messages to nn-leader
        self.alert_fails: int | Exception = 0  # the exit code, or what running the command raises
        self.message_fails: int | Exception = 0

    # --- setting things up

    def write_config(self) -> None:
        self.paths.config.write_text(json.dumps({"folder_id": "FOLDER", "agents": {name: {"github_account": "nn-claude"} for name in self.agents}}))

    def add(self, name: str, /, *records: dict, in_config: bool = True, **fields) -> Terminal:
        """A live session of the agent with this name. Its transcript has these records, or else an ordinary answer. fields go into its file, also another name."""
        if in_config and name not in self.agents:
            self.agents.append(name)
            self.write_config()
        self.terminals.append(Terminal(self, name, len(self.terminals) + 1, list(records), fields))
        return self.terminals[-1]

    def sign_in(self, account: str) -> None:
        """The user signs the machine in to this account."""
        self.paths.claude_json.write_text(json.dumps({"numStartups": 7, "oauthAccount": {"accountUuid": account, "organizationUuid": ORGANIZATION}}))
        self.claude_json = self.read_claude_json()

    def read_claude_json(self) -> bytes | None:
        return self.paths.claude_json.read_bytes() if self.paths.claude_json.exists() else None

    def milliseconds(self, seconds: float) -> int:
        """Unix time in milliseconds, this long after the test's clock said 0."""
        return round((NOW.timestamp() + seconds) * 1000)

    def timestamp(self) -> str:
        return write_timestamp(NOW + timedelta(seconds=getattr(self, "clock", 0.0)))

    # --- time

    def after(self, seconds: float, event: Callable[[], object]) -> None:
        if seconds == 0:
            event()
        else:
            self.events.append((self.clock + seconds, event))

    def sleep(self, seconds: float) -> None:
        end = self.clock + seconds
        while due := [event for event in self.events if event[0] <= end]:
            first = min(due, key=lambda event: event[0])
            self.events.remove(first)
            self.clock = max(self.clock, first[0])
            first[1]()
        self.clock = end
        for terminal in self.terminals:  # so that no session's queue of connections fills up
            try:
                while True:
                    terminal.listener.accept()[0].close()
            except OSError:  # nobody is waiting, or a test closed the socket
                pass

    # --- the programs

    def run(self, command, **_options):
        command = [str(part) for part in command]
        self.commands.append(command)
        try:
            return self.respond(command)
        except AssertionError as error:
            self.violations.append(str(error) or repr(command))
            raise

    def respond(self, command: list[str]):
        program = Path(command[0]).name
        if program == "claude" and "-p" in command:
            if self.while_claude_answers:
                self.while_claude_answers()
                self.while_claude_answers = None
            if self.claude_error:
                raise self.claude_error
            return subprocess.CompletedProcess(command, self.claude_exit_code, "" if self.claude_exit_code else "OK\n", "")
        match command[1:]:
            case ["-m", "nn.agent_systems.named_agents.send_named_agent_alert", "--from", sender, "--config", config, *about, "--", text] if (
                sender == SENDER and config == str(self.paths.config) and about in ([], ["--about=agent_systems_manager"])
            ):
                self.alerts.append(text)
                self.alerts_about += about
                return self.end(command, self.alert_fails)
            case ["-m", "nn.agent_systems.named_agents.send_named_agent_message", "--from", sender, "--to", "nn-leader", "--can_wait", text] if (
                sender == SENDER
            ):
                self.kept_for_nn_leader.append(text)
                return self.end(command, self.message_fails)
        assert program == "tmux", f"the contract lists no such command: {command}"
        if self.tmux_error:
            raise self.tmux_error
        if self.tmux_exit_code or command[1] == self.failing_tmux_command:
            return subprocess.CompletedProcess(command, self.tmux_exit_code or 1, "", "no server running")
        if command[1] == "has-session":
            helpers = {f"={terminal.name}-{kind}" for terminal in self.terminals for kind in ("park", "quiet-park", "automatic-park")}
            assert command[2] == "-t" and len(command) == 4 and command[3] in helpers, f"the contract lists no such tmux command: {command}"
            if self.park_look_up_error:
                raise self.park_look_up_error
            return subprocess.CompletedProcess(command, 0 if command[3][1:] in self.parks else 1, "", "")
        return subprocess.CompletedProcess(command, 0, self.tmux(command[1:]), "")

    @staticmethod
    def end(command: list[str], failure: int | Exception):
        if isinstance(failure, Exception):
            raise failure
        return subprocess.CompletedProcess(command, failure, "", "it failed" if failure else "")

    def tmux(self, arguments: list[str]) -> str:
        panes = {terminal.pane: terminal for terminal in self.terminals}
        match arguments:
            case ["display-message", "-p", "-t", pane, "#{pane_in_mode}"] if pane in panes:
                return "1\n" if panes[pane].in_mode else "0\n"
            case ["capture-pane", "-e", "-p", *above, "-t", pane] if pane in panes and above in ([], ["-S", f"-{LINES_ABOVE}"]):
                terminal = panes[pane]
                if terminal.after_first_look:
                    self.after(1, terminal.after_first_look)
                    terminal.after_first_look = None
                return terminal.screen(LINES_ABOVE if above else 0)
            case ["resize-window", "-t", pane, "-x", "160", "-y", "50"] if pane in panes:
                panes[pane].enlarged_at = self.clock
                self.enlarged.append(panes[pane].name)
                if event := panes[pane].after_enlarging:
                    self.after(REDRAWN_AFTER / 2, event)
                return ""
            case ["set-option", "-w", "-u", "-t", pane, "window-size"] if pane in panes:
                panes[pane].enlarged_at = None
                return ""
            case ["send-keys", "-t", pane, *keys] if pane in panes and keys:
                panes[pane].press(keys)
                return ""
        raise AssertionError(f"the contract lists no such tmux command: {arguments}")

    # --- running it

    def check(self, minute: float | None = None, *, dry_run: bool = False) -> dict:
        """Runs the program, at this minute of the test's clock or right away. Checks what holds for every run."""
        from nn.agent_systems.named_agents.named_agents_reconnect_and_continue import run_named_agents_reconnect_and_continue

        if minute is not None:
            assert minute * MINUTE >= self.clock
            self.sleep(minute * MINUTE - self.clock)
        self.claude_json = self.read_claude_json()  # as it is unless the user signs in during the run
        session_records = self.session_records()
        typed_before = sum(len(terminal.typed) + terminal.escapes for terminal in self.terminals)
        result = run_named_agents_reconnect_and_continue(self.paths, NOW + timedelta(seconds=self.clock), dry_run=dry_run, run=self.run, sleep=self.sleep)
        assert self.violations == []
        assert self.claude_json == self.read_claude_json()
        assert result.keys() >= FIELDS and result["exit_code"] == EXIT_CODES[result["output_state"]] and result["dry_run"] is dry_run, result
        typed = sum(len(terminal.typed) + terminal.escapes for terminal in self.terminals) > typed_before
        now = self.session_records()
        corrected = {name for name in session_records.keys() | now.keys() if session_records.get(name) != now.get(name)}
        assert corrected == set(result["session_ids_corrected"]) and not (dry_run and corrected), result
        if not dry_run:
            acted = typed or bool(corrected)
            assert result["changed"] is acted and (result["output_state"] in ("error", "acted" if acted else "nothing_to_do")), result
        left_behind = [terminal.name for terminal in self.terminals if terminal.is_the_programs and terminal.prompt and terminal.menu is not QUESTION]
        assert left_behind == []  # but at the question, the program can't delete what it typed
        assert [terminal.name for terminal in self.terminals if terminal.enlarged_at is not None] == []  # each window has its size back
        return result

    def session_records(self) -> dict[str, bytes]:
        """The bytes of each agent's session record."""
        return {file.parent.name: file.read_bytes() for file in self.paths.agents_state_folder.glob("*/session_record.json")}

    def claude_runs(self) -> int:
        return sum(Path(command[0]).name == "claude" for command in self.commands)

    def sent(self) -> dict[str, list[str]]:
        """What each session got, without those that got nothing."""
        return {terminal.name: terminal.texts() for terminal in self.terminals if terminal.sent}


@contextmanager
def claude_terminals() -> Iterator[ClaudeTerminals]:
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as sockets:  # a socket's path must be short, and pytest's tmp_path may not be
        trial = ClaudeTerminals(Path(folder), Path(sockets))
        try:
            yield trial
        finally:
            for terminal in trial.terminals:
                terminal.listener.close()


def type_line_to_go_on() -> str:
    """The line that named_agents_reconnect_and_continue types into a session that the usage limit stopped, from a run of it."""
    with claude_terminals() as trial:
        stopped = trial.add("trial", api_error())
        trial.check()
        [line] = stopped.texts()
        return line
