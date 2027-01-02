"""Connect named agents to Remote Control again, give them their names back, and tell those that the usage limit stopped to go on.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agents_reconnect_and_continue [--dry-run]

It runs every minute, on ned-box by the timer nn-named-agents-reconnect-and-continue and on the Mac by launchd. After the user signs a
machine in to another Claude account, each running session there stays off Remote Control until somebody types /remote-control in it. When
the usage limit is reached, the running turns end, and the agents do nothing until something is typed. This program types both, into the
tmux sessions of the named agents, and only into an empty prompt. It types into a session that is working only what Claude Code carries out
without disturbing the turn: /remote-control and /rename. The promises are in agent_systems__contract, section 18, and the design in
named_agents_reconnect_and_continue__HLD.

It also types /rename NAME where a session has another name, because the user can change it in the Claude app, and agents send messages to
the name. Right after a reconnect, the app can show an agent under a wrong title until its next new session, so an idle agent is asked to park.

When a session has got a new ID, as when the user had it copied to another account, the program writes that ID to the agent's session record,
because the hooks of named agents ignore a session that the record doesn't name.

After such a change of account, Claude Code stops each session from before it at its next prompt with the question "This session belongs to
another account". Only the user may answer that, and Enter would choose "Exit Claude Code". So this program types nothing there, and tells
a manager and nn-leader once for each change.

While a menu such as /plugins is open, Claude Code takes no message out of its queue. So the program presses Escape where a menu has been open, and
a message has waited, for FORGOTTEN_AFTER.

~/.local/state/named_agents_reconnect_and_continue/state.json holds what one run must tell the next: see RunState.
"""

from __future__ import annotations

import fcntl
import json
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import find_session_record
from nn.agent_systems.named_agents.named_agent_message_wake_hook import NN_LEADER, PROGRAM_ENTRYPOINT, find_live_session, is_same_name
from nn.agent_systems.named_agents.named_agent_park_helper_start import PARK_SESSION_SUFFIX
from nn.agent_systems.named_agents.named_agent_park_request import may_park_early, may_tmux_session_exist
from nn.agent_systems.named_agents.named_agent_session_account import belongs_to_another_account, find_signed_in_account, read_claude_json
from nn.agent_systems.named_agents.named_agent_session_record import (
    find_oldest_queued_message_time,
    find_session_transcript,
    find_usage_limit_line,
    read_recorded_session_id,
    replace_session_record,
)
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths
from nn.agent_systems.named_agents.send_named_agent_alert import build_alert_command
from nn.agent_systems.named_agents.send_named_agent_message import build_send_named_agent_message_command
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.json_file__common import write_state_file
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.prompt_file__common import read_prompt_file

TOOL_NAME = "named_agents_reconnect_and_continue"
EXIT_CODES = {"acted": 0, "would_act": 0, "nothing_to_do": 0}
AGENT_SYSTEMS_MANAGER = "agent_systems_manager"  # gets the alerts, unless it is in trouble itself
GO_ON_PROMPT_FILE = Path(__file__).with_name("named_agents_reconnect_and_continue_go_on__prompt.md")
PARK_PROMPT_FILE = Path(__file__).with_name("named_agents_reconnect_and_continue_park__prompt.md")

STATUS_IDLE = "idle"
STATUSES_WITHOUT_A_TURN = (STATUS_IDLE, "shell")  # shell: only a background command runs
STATUSES_FOR_A_COMMAND = (*STATUSES_WITHOUT_A_TURN, "busy")  # Claude Code carries out /remote-control and /rename at once, and the turn goes on
STATUS_AT_A_QUESTION = "waiting"
WAITING_FOR_A_MENU = "dialog open"  # waitingFor in the session's file; also for other dialogs, so the screen must show one of MENU_CLOSING_KEYS
# At the end of a menu, of one of its parts, and of a search in it. Not "esc to cancel", which stands at questions.
MENU_CLOSING_KEYS = ("esc to close", "esc to go back", "esc to clear")
MENU_LAST_LINES = 3
FORGOTTEN_AFTER = timedelta(minutes=10)
STILL_CONNECTING = timedelta(minutes=2)
WAIT_AFTER_FAILED_RECONNECT = timedelta(minutes=10)
FAILED_RECONNECTS_FOR_AN_ALERT = 3
WAIT_AFTER_FAILED_RENAME = timedelta(minutes=10)
WAIT_BETWEEN_LIMIT_CHECKS = timedelta(minutes=5)
WAIT_BEFORE_TELLING_AGAIN = timedelta(hours=1)
STATE_OF_ENDED_SESSION_IS_KEPT = timedelta(days=1)
WAIT_AFTER_FAILED_ALERT = timedelta(minutes=10)

PROMPT_MUST_STAY_EMPTY_S = 2
NO_PROMPT = "its screen shows no prompt"
PROMPT_HIDDEN = "its window is too small to show the prompt"
# The user's terminal tabs are attached to the agents' windows and can make them only three rows high, too few to show the prompt.
SMALL_WINDOW_ROWS = 20
WINDOW_SIZE = ("-x", "160", "-y", "50")
REDRAW_WAIT_S = 0.5
PAUSE_BEFORE_ENTER_S = 0.5  # in one tmux call, Claude Code takes the Enter for a part of a long text
CHECK_AFTER_ENTER_S = 1
FURTHER_ENTERS = 3
COMMAND_WAIT_S = 15  # for what /remote-control or /rename changes in the session's file
COMMAND_CHECK_EVERY_S = 0.5
LINES_TO_DELETE = 20  # Ctrl-U deletes one line of the screen, and on an empty prompt it does nothing
TMUX_TIMEOUT_S = 10
LIMIT_CHECK_TIMEOUT_S = 60
LIMIT_CHECK_FAILURE_CHARACTERS = 200
ALERT_TIMEOUT_S = 660  # one try to reach one manager can take over 5 minutes, because a parked one is started first
ALERT_FAILURE_CHARACTERS = 300
QUESTION_ALERT_RECIPIENTS = ("a manager", NN_LEADER)
LIMIT_CHECK_COMMAND = [
    *("claude", "-p", "--safe-mode", "--restricted", "--tools", "", "--strict-mcp-config", "--no-session-persistence"),
    *("--model", "claude-haiku-5-5", "Answer with the one word yes."),
]

TMUX_PLACE = re.compile(r"(?P<session>.+):@\d+\.(?P<pane>%\d+)")
PROMPT_SIGN = "❯"
SCREEN_STYLE = re.compile(r"\x1b\[[\d;]*m|\x1b\]8;.*?(?:\x1b\\|\x07)")
PLACEHOLDER_PROMPT = re.compile(rf"(?:\x1b\[[\d;]*m)*{PROMPT_SIGN}\xa0\x1b\[38;5;240m[^\x1b]*(?:\x1b\[[\d;]*m|\s)*")
PROMPT_BORDER = "─"
ACCOUNT_QUESTION = "This session belongs to another account"
# In the user's small tabs, the question's title has left the screen, whose last rows are all that is visible. The question has about 15 lines.
LINES_ABOVE_THE_SCREEN = 30
AT_ACCOUNT_QUESTION = f'Claude Code asks "{ACCOUNT_QUESTION}" there, and the user must choose which account to use'

Runner = Callable[..., subprocess.CompletedProcess]
Result = TypeVar("Result")


class TmuxError(Exception):
    """A tmux command failed."""


@dataclass(frozen=True)
class NamedAgentsReconnectAndContinuePaths:
    agents_state_folder: Path  # with NAME/session_record.json; no default, so that no test writes into the real one
    config: Path = field(default_factory=nn_agents_config_path)
    sessions_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "sessions")
    claude_projects_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")
    worktrees_folder: Path = field(default_factory=lambda: Path.home() / "NN-worktrees")
    claude_json: Path = field(default_factory=lambda: Path.home() / ".claude.json")
    state_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / TOOL_NAME)

    @property
    def state_file(self) -> Path:
        return self.state_folder / "state.json"

    @property
    def lock_file(self) -> Path:
        return self.state_folder / "lock"


@dataclass(frozen=True)
class AgentSession:
    """A named agent's running session, as Claude Code's file described it when it was read."""

    name: str  # the agent's
    session_name: str  # which the user may have changed
    session_id: str
    pane: str
    status: str
    is_connected: bool
    is_headless: bool  # claude -p, which the agent itself may have started
    started_at: datetime
    dialog_open_since: datetime | None  # None if no menu or other dialog is open


@dataclass
class SessionState:
    """Times are in ISO 8601."""

    failed_reconnects: int = 0  # in a row
    reconnect_failed_at: str | None = None
    told_line: str | None = None  # which line of its transcript, with the usage limit's error, it was last told to go on after
    told_at: str | None = None
    rename_failed_at: str | None = None


@dataclass
class AlertState:
    """Whether one recipient knows of the account question since the last change of account."""

    is_sent: bool = False
    failed_at: str | None = None


@dataclass
class RunState:
    limit_checked_at: str | None = None
    account: str | None = None  # the Claude account that this machine was signed in to at the last run
    question_alerts: dict[str, AlertState] = field(default_factory=dict)  # by recipient, one of QUESTION_ALERT_RECIPIENTS
    sessions: dict[str, SessionState] = field(default_factory=dict)  # by session ID


def read_state(file: Path) -> RunState:
    if not file.exists():
        return RunState()
    try:
        state = json.loads(file.read_text(encoding="utf-8"))
        state["sessions"] = {session_id: SessionState(**fields) for session_id, fields in state["sessions"].items()}
        state["question_alerts"] = {recipient: AlertState(**fields) for recipient, fields in state.get("question_alerts", {}).items()}
        return RunState(**state)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ValueError(f"{file}, which says who was told already, can't be read: {type(error).__name__}: {error}. Delete it if it is damaged") from error


def add_time(time_text: str | None, wait: timedelta) -> datetime | None:
    return datetime.fromisoformat(time_text) + wait if time_text else None


@contextmanager
def take_lock(file: Path) -> Iterator[bool]:
    """Whether no other run has the lock."""
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def read_session(name: str, paths: NamedAgentsReconnectAndContinuePaths) -> AgentSession | None:
    """NAME's live session, if it runs in the tmux session NAME."""
    record = find_live_session(name, paths.sessions_folder, paths.worktrees_folder)
    place = TMUX_PLACE.fullmatch(str(record.get("tmux") or "")) if record else None
    if not record or not place or place["session"] != name:
        return None
    is_dialog_open = record.get("status") == STATUS_AT_A_QUESTION and record.get("waitingFor") == WAITING_FOR_A_MENU and record.get("statusUpdatedAt")
    return AgentSession(
        name=name,
        session_name=str(record.get("name")),
        session_id=str(record["sessionId"]),
        pane=place["pane"],
        status=str(record.get("status")),
        is_connected=bool(record.get("bridgeSessionId")),
        is_headless=record.get("entrypoint") == PROGRAM_ENTRYPOINT,
        started_at=datetime.fromtimestamp((record.get("startedAt") or 0) / 1000, UTC),
        dialog_open_since=datetime.fromtimestamp(record["statusUpdatedAt"] / 1000, UTC) if is_dialog_open else None,
    )


def remove_styles(screen: str) -> list[str]:
    return [SCREEN_STYLE.sub("", line) for line in screen.split("\n")]


def read_prompt(screen: str) -> str | None:
    """What stands in the prompt of a screen that tmux capture-pane -e printed: "" for an empty one, None if there is no prompt."""
    styled, plain = screen.split("\n"), remove_styles(screen)
    start = max((number for number, line in enumerate(plain) if line.startswith(PROMPT_SIGN)), default=0)
    # Earlier prompts in the conversation start with the sign too, and are the last ones while a menu or a question is open. They have no border.
    if start == 0 or not plain[start - 1].startswith(PROMPT_BORDER):
        return None
    if PLACEHOLDER_PROMPT.fullmatch(styled[start]):
        return ""
    # A longer text goes on in the lines down to the border.
    end = next((number for number, line in enumerate(plain) if number > start and line.startswith(PROMPT_BORDER)), start + 1)
    return "\n".join(plain[start:end]).removeprefix(PROMPT_SIGN).strip()


def has_account_question(screen: str) -> bool:
    """Whether the question stands open at the end of a screen. Once it is answered, a prompt follows it; its own choices are indented."""
    plain = remove_styles(screen)
    titles = [number for number, line in enumerate(plain) if number and line.strip() == ACCOUNT_QUESTION and plain[number - 1].startswith(PROMPT_BORDER)]
    return bool(titles) and not any(line.startswith(PROMPT_SIGN) for line in plain[titles[-1] :])


def shows_menu_to_close(screen: str) -> bool:
    """Whether the last lines that aren't empty say that Escape closes what is open, or a part of it."""
    lines = [line for line in remove_styles(screen) if line.strip()]
    return any(key in line.lower() for line in lines[-MENU_LAST_LINES:] for key in MENU_CLOSING_KEYS)


def is_same_text(one: str | None, other: str) -> bool:
    """Whether they differ at most in white space: the screen breaks a long line."""
    return one is not None and "".join(one.split()) == "".join(other.split())


def build_question_alert(machine: str, agents: list[str]) -> str:
    return (
        f'Claude Code asks "{ACCOUNT_QUESTION}" in these sessions on {machine}, and they do nothing until it is answered: {", ".join(agents)}. '
        f"They began under another Claude account than the one that {machine} was signed in to when the question came. "
        f"Any other session on {machine} that belongs to another account than the one signed in now will stop in the same way at its next message.\n"
        "Nobody but the user may choose the answer, so press no key in these sessions.\n"
        "If you are nn-leader, tell the user now.\n"
        "If you are a manager, tell nn-leader at once, with SendMessage, because nn-leader sees this program's message only at its next prompt. "
        'Then do what agent_systems_manager__runbook, "Rescue an Agent After a Change of Account", says.\n'
        "Before you end a session or delete its record, check that it still can't go on: the user may have answered, or signed in to the old account again.\n"
        "This message comes once for each change of account."
    )


@dataclass
class ReconnectAndContinueRun:
    paths: NamedAgentsReconnectAndContinuePaths
    now: datetime
    run: Runner
    sleep: Callable[[float], None]
    output: dict[str, Any]
    state: RunState
    open_menus: dict[str, str] = field(default_factory=dict)  # from agent to the reason why this run left a forgotten menu open
    enlarged: list[AgentSession] = field(default_factory=list)  # whose windows this run made larger
    at_question: list[str] = field(default_factory=list)  # the agents whose session this run saw at the account question
    started: float = field(default_factory=time.monotonic)

    def read_agents(self) -> dict[str, Any]:
        agents = read_nn_agents_config(self.paths.config).get("agents", {})  # the Mac may have none
        if not isinstance(agents, dict):
            raise NnAgentsConfigError(f"{self.paths.config} has agents that aren't an object")
        return agents

    def list_sessions(self, agents: dict[str, Any]) -> list[AgentSession]:
        next(self.paths.sessions_folder.iterdir(), None)  # raises if it can't be read; find_live_session would find no session there
        return [session for name in dict.fromkeys([*agents, NN_LEADER]) if (session := read_session(name, self.paths))]

    def save_state(self) -> None:
        write_state_file(self.paths.state_file, asdict(self.state))

    def forget_ended_sessions(self, sessions: list[AgentSession]) -> None:
        running = {session.session_id for session in sessions}

        def is_recent(state: SessionState) -> bool:
            times = [state.reconnect_failed_at, state.told_at, state.rename_failed_at]
            return any((end := add_time(time_text, STATE_OF_ENDED_SESSION_IS_KEPT)) and end > self.now for time_text in times)

        self.state.sessions = {session_id: state for session_id, state in self.state.sessions.items() if session_id in running or is_recent(state)}

    def find_state(self, session: AgentSession) -> SessionState:
        return self.state.sessions.setdefault(session.session_id, SessionState())

    def clear_failed_reconnects(self, session: AgentSession) -> None:
        state = self.find_state(session)
        state.failed_reconnects, state.reconnect_failed_at = 0, None

    def correct_session_record(self, session: AgentSession) -> None:
        """Name the session in the agent's session record if that names another one. Claude Code gives a session a new ID when the user has it
        copied to another account, and after /clear."""
        if session.is_headless or self.now - session.started_at < STILL_CONNECTING:  # named_agent_start may not have written the record yet
            return
        record = find_session_record(self.paths.agents_state_folder, session.name)
        if read_recorded_session_id(record) in (None, session.session_id):
            return
        if may_tmux_session_exist(f"{session.name}{PARK_SESSION_SUFFIX}", self.run):  # it deletes the record, and a hand-off writes a new one
            return
        if self.output["dry_run"]:
            self.output["planned_actions"].append(f"name session {session.session_id} in the session record of {session.name}")
            return
        try:
            replace_session_record(record, {"session_id": session.session_id, "resumed_at": None})
        except OSError as error:
            self.output["reasons"].append(f"{session.name}: its session record {record} can't be written: {type(error).__name__}: {error}")
            return
        self.output["session_ids_corrected"].append(session.name)
        self.output["changed"] = True

    def needs_reconnect(self, session: AgentSession) -> bool:
        state = self.find_state(session)
        if session.is_connected:
            self.clear_failed_reconnects(session)
            return False
        if self.now - session.started_at < STILL_CONNECTING:
            return False
        next_try = add_time(state.reconnect_failed_at, WAIT_AFTER_FAILED_RECONNECT)
        if next_try and self.now < next_try:
            self.output["waiting"][session.name] = f"it couldn't be reconnected at {state.reconnect_failed_at}, and the next try comes 10 minutes after that"
            return False
        return True

    def needs_rename(self, session: AgentSession) -> bool:
        if session.session_name == session.name:
            return False
        if session.name == NN_LEADER and is_same_name(session.session_name, NN_LEADER):  # the user chose it, and messages go to its address
            return False
        failed_at = self.find_state(session).rename_failed_at
        next_try = add_time(failed_at, WAIT_AFTER_FAILED_RENAME)
        if next_try and self.now < next_try:
            self.name_waiting([session], f"it couldn't be renamed from {session.session_name} at {failed_at}, and the next try comes 10 minutes after that")
            return False
        return True

    def find_limit_line(self, session: AgentSession) -> str | None:
        """The line with which the usage limit stopped the session, if that is still its last one."""
        transcript = find_session_transcript(session.session_id, self.paths.claude_projects_folder)
        try:
            if transcript is None:
                raise FileNotFoundError(f"no transcript of session {session.session_id} in {self.paths.claude_projects_folder}")
            return find_usage_limit_line(transcript)
        except (OSError, ValueError) as error:
            self.output["warnings"].append(f"{session.name}: its transcript can't be read, so nobody knows whether the usage limit stopped it: {error}")
            return None

    def is_to_be_told(self, session: AgentSession) -> bool:
        """Whether the usage limit stopped the session, and it wasn't told lately to go on."""
        line, state = self.find_limit_line(session), self.find_state(session)
        if line is None or line == state.told_line:
            return False
        next_time = add_time(state.told_at, WAIT_BEFORE_TELLING_AGAIN)
        if next_time and self.now < next_time:
            self.output["waiting"][session.name] = (
                f"the usage limit stopped it again after it was told at {state.told_at} to go on, and it is told again an hour after that"
            )
            return False
        return True

    def run_tmux(self, *arguments: str) -> str:
        try:
            done = self.run(["tmux", *arguments], capture_output=True, text=True, timeout=TMUX_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise TmuxError(f"tmux {arguments[0]}: {type(error).__name__}: {error}") from error
        if done.returncode != 0:
            raise TmuxError(f"tmux {arguments[0]} exited {done.returncode}: {(done.stderr or '').strip()}")
        return done.stdout

    def use_pane(self, session: AgentSession, use: Callable[[AgentSession], Result]) -> Result | None:
        """What use returns, or None if tmux failed. That is a failure of the run, unless the session has just ended."""
        try:
            return use(session)
        except TmuxError as error:
            still_there = read_session(session.name, self.paths)
            if still_there and still_there.pane == session.pane:
                self.output["reasons"].append(f"{session.name}: {error}")
            return None

    def show_screen(self, session: AgentSession) -> str:
        return self.run_tmux("capture-pane", "-e", "-p", "-t", session.pane)

    def is_at_question(self, session: AgentSession) -> bool:
        """Whether the session shows the account question now; if so, remember that."""
        screen = self.run_tmux("capture-pane", "-e", "-p", "-S", f"-{LINES_ABOVE_THE_SCREEN}", "-t", session.pane)
        if not has_account_question(screen):
            return False
        if session.name not in self.at_question:
            self.at_question.append(session.name)
        return True

    def press(self, session: AgentSession, *keys: str) -> bool:
        self.run_tmux("send-keys", "-t", session.pane, *keys)
        return True

    def may_type(self, session: AgentSession, statuses: Sequence[str]) -> bool:
        """Whether the session has one of these statuses and an empty prompt; if not, name it in waiting."""

        def find_obstacle(session: AgentSession) -> str:
            if session.status not in statuses:
                return f"its status is {session.status}"
            if self.run_tmux("display-message", "-p", "-t", session.pane, "#{pane_in_mode}").strip() != "0":
                return "its tmux pane is in a mode, such as scrolling back"
            screen = self.show_screen(session)
            prompt = read_prompt(screen)
            if prompt is None:
                if self.is_at_question(session):
                    return AT_ACCOUNT_QUESTION
                return PROMPT_HIDDEN if len(screen.splitlines()) < SMALL_WINDOW_ROWS else NO_PROMPT
            return "something stands in its prompt, which the user may be writing" if prompt else ""

        obstacle = self.use_pane(session, find_obstacle)
        if obstacle:
            self.output["waiting"][session.name] = obstacle
        return obstacle == ""

    def enlarge_window(self, session: AgentSession) -> bool:
        """Whether the window was enlarged, which this run does at most once."""
        if session in self.enlarged:
            return False
        self.run_tmux("resize-window", "-t", session.pane, *WINDOW_SIZE)
        self.enlarged.append(session)
        return True

    def give_sizes_back(self) -> None:
        for session in self.enlarged:
            self.use_pane(session, lambda session: self.run_tmux("set-option", "-w", "-u", "-t", session.pane, "window-size"))

    def find_quiet(self, sessions: list[AgentSession], statuses: Sequence[str] = STATUSES_WITHOUT_A_TURN) -> list[AgentSession]:
        """Those that have one of these statuses and an empty prompt now, after the wait that a second look needs."""
        quiet = [session for session in sessions if self.may_type_now(session, statuses)]
        hidden = [session for session in sessions if self.output["waiting"].get(session.name) == PROMPT_HIDDEN and self.use_pane(session, self.enlarge_window)]
        if hidden:
            self.sleep(REDRAW_WAIT_S)
            for session in hidden:
                del self.output["waiting"][session.name]
            quiet += [session for session in hidden if self.may_type_now(session, statuses)]
        if quiet:
            self.sleep(PROMPT_MUST_STAY_EMPTY_S)
        return quiet

    def may_type_now(self, session: AgentSession, statuses: Sequence[str], *, only_if: Callable[[AgentSession], bool] | None = None) -> bool:
        """Whether the session may be typed into, by its file and its screen as they are now, which a reconnect or a message may have changed.

        only_if: whether the session, as its file describes it now, still needs the line."""
        current = read_session(session.name, self.paths)
        if not current or (current.session_id, current.pane) != (session.session_id, session.pane) or (only_if and not only_if(current)):
            return False
        return self.may_type(current, statuses)

    def type_lines(
        self,
        lines: dict[AgentSession, str],
        statuses: Sequence[str] = STATUSES_WITHOUT_A_TURN,
        *,
        only_if: Callable[[AgentSession], bool] | None = None,
    ) -> tuple[list[AgentSession], list[AgentSession]]:
        """Type a line into each session, after a second look at it. Return the sessions that took their line, and those that didn't."""

        def type_line(session: AgentSession) -> bool:
            return self.press(session, "-l", lines[session])

        def holds_line(session: AgentSession) -> bool:
            prompt = read_prompt(self.show_screen(session))
            if prompt is None:
                self.is_at_question(session)  # which the line, or a message that came meanwhile, can have brought up
            return is_same_text(prompt, lines[session])

        def is_line_hidden(session: AgentSession) -> bool:
            """Whether the line has pushed the start of the prompt off a small window, in which the empty prompt just fitted."""
            screen = self.show_screen(session)
            return read_prompt(screen) is None and len(screen.splitlines()) < SMALL_WINDOW_ROWS and session.name not in self.at_question

        def enter_line(session: AgentSession) -> bool:
            is_held = holds_line(session)
            if not is_held and is_line_hidden(session) and self.enlarge_window(session):
                self.sleep(REDRAW_WAIT_S)
                is_held = holds_line(session)
            return is_held and self.press(session, "Enter")

        def still_holds_line(session: AgentSession) -> bool:
            current = read_session(session.name, self.paths)
            return holds_line(session) and bool(current and current.status in statuses)

        def press_if_held(session: AgentSession, *keys: str) -> bool:
            if not self.use_pane(session, still_holds_line):
                return False
            self.use_pane(session, lambda session: self.press(session, *keys))
            return True

        typed = []
        for session in lines:
            if self.may_type_now(session, statuses, only_if=only_if) and self.use_pane(session, type_line):
                typed.append(session)
        if not typed:
            return [], []
        self.output["changed"] = True
        self.sleep(PAUSE_BEFORE_ENTER_S)
        entered = [session for session in typed if self.use_pane(session, enter_line)]
        self.name_waiting(
            [session for session in typed if session not in entered], "its prompt changed while this program typed into it, so Enter wasn't pressed"
        )
        stuck = entered
        for keys in [*[["Enter"]] * FURTHER_ENTERS, ["C-u"] * LINES_TO_DELETE]:
            if not stuck:
                break
            self.sleep(CHECK_AFTER_ENTER_S)
            # Each look comes right before its key, because a question can open late, and Enter would answer it.
            stuck = [session for session in stuck if press_if_held(session, *keys)]
        for session in stuck:
            self.output["waiting"][session.name] = f'Claude Code didn\'t take the line "{lines[session][:40]}", so it was deleted from the prompt'
        return [session for session in entered if session not in stuck], [session for session in typed if session not in entered or session in stuck]

    def wait_until(self, is_done: Callable[[AgentSession], bool], sessions: list[AgentSession]) -> list[AgentSession]:
        """Give Claude Code time to carry out a command, by what the sessions' files say. Return the sessions in which it didn't."""
        for _ in range(int(COMMAND_WAIT_S / COMMAND_CHECK_EVERY_S)):
            sessions = [session for session in sessions if not ((current := read_session(session.name, self.paths)) and is_done(current))]
            if not sessions:
                break
            self.sleep(COMMAND_CHECK_EVERY_S)
        return sessions

    def list_failed(self, sessions: list[AgentSession]) -> list[AgentSession]:
        """Those in which a command failed: not one that has ended meanwhile, or that stopped at the account question."""
        return [session for session in sessions if read_session(session.name, self.paths) and not self.use_pane(session, self.is_at_question)]

    def reconnect(self, sessions: list[AgentSession]) -> list[AgentSession]:
        """Return the sessions that are connected again."""
        quiet = self.find_quiet(sessions, STATUSES_FOR_A_COMMAND)
        # Not /remote-control NAME, which also sends NAME to the model as a prompt.
        lines = dict.fromkeys(quiet, "/remote-control")
        entered, failed = self.type_lines(lines, STATUSES_FOR_A_COMMAND, only_if=lambda current: not current.is_connected)
        typed = [session for session in entered if session.name not in self.at_question]
        missing = self.wait_until(lambda current: current.is_connected, typed)
        connected = [session for session in typed if session not in missing]
        for session in connected:
            self.output["reconnected"].append(session.name)
            self.clear_failed_reconnects(session)
        for session in self.list_failed([*missing, *failed]):
            state = self.find_state(session)
            state.failed_reconnects, state.reconnect_failed_at = state.failed_reconnects + 1, self.now.isoformat()
            self.output["waiting"].setdefault(session.name, f"/remote-control was typed, but it wasn't connected {COMMAND_WAIT_S} seconds later")
            if state.failed_reconnects >= FAILED_RECONNECTS_FOR_AN_ALERT:
                self.output["reasons"].append(
                    f"{session.name} couldn't be connected to Remote Control in {state.failed_reconnects} tries in a row. "
                    f"Look at its screen: tmux capture-pane -p -t '={session.name}:'. This program tries again every 10 minutes"
                )
        return connected

    def filter_now(self, sessions: list[AgentSession], fits: Callable[[AgentSession], bool]) -> list[AgentSession]:
        """Those that fit by what their files say now."""
        return [session for session in sessions if (current := read_session(session.name, self.paths)) and fits(current)]

    def rename(self, sessions: list[AgentSession]) -> None:
        def may_be_renamed(current: AgentSession) -> bool:
            return current.is_connected and self.needs_rename(current)

        quiet = self.find_quiet(self.filter_now(sessions, may_be_renamed), STATUSES_FOR_A_COMMAND)
        lines = {session: f"/rename {session.name}" for session in quiet}
        entered, failed = self.type_lines(lines, STATUSES_FOR_A_COMMAND, only_if=may_be_renamed)
        typed = [session for session in entered if session.name not in self.at_question]
        missing = self.wait_until(lambda current: current.session_name == current.name, typed)
        self.output["renamed"] += [session.name for session in typed if session not in missing]
        for session in self.list_failed([*missing, *failed]):
            self.find_state(session).rename_failed_at = self.now.isoformat()
            self.name_waiting([session], f"/rename was typed, but {COMMAND_WAIT_S} seconds later the session still had another name")

    def may_ask_to_park(self, session: AgentSession) -> bool:
        paths = self.paths
        return session.status == STATUS_IDLE and may_park_early(
            session.name, session.session_id, paths.claude_projects_folder, paths.claude_json, self.now.timestamp(), self.run
        )

    def ask_to_park(self, reconnected: list[AgentSession]) -> None:
        """Ask those that lose little by a new session. No later run tries this again, so nothing in the output says why one wasn't asked."""
        waiting = dict(self.output["waiting"])
        quiet = self.find_quiet(self.filter_now(reconnected, self.may_ask_to_park))
        # Looked at again right before the line, because the user may have written to the agent meanwhile, or signed in to another account.
        asked, _ = self.type_lines(dict.fromkeys(quiet, read_prompt_file(PARK_PROMPT_FILE)), only_if=self.may_ask_to_park)
        self.output["asked_to_park"] += [session.name for session in asked if session.name not in self.at_question]
        self.output["waiting"] = waiting

    def find_limit_check_failure(self) -> str:
        """What claude said when it couldn't answer, which is mostly that the usage limit still holds; empty if it answered."""
        self.state.limit_checked_at = self.now.isoformat()
        try:
            done = self.run(LIMIT_CHECK_COMMAND, capture_output=True, text=True, timeout=LIMIT_CHECK_TIMEOUT_S, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.output["warnings"].append(f"claude couldn't be asked whether the usage limit is over: {type(error).__name__}: {error}")
            return type(error).__name__
        if done.returncode == 0 and done.stdout.strip():
            return ""
        return " ".join(f"{done.stdout or ''} {done.stderr or ''}".split())[:LIMIT_CHECK_FAILURE_CHARACTERS] or f"exit {done.returncode} without a word"

    def was_limit_just_checked(self, sessions: list[AgentSession]) -> bool:
        """Whether it is too early to ask again; if so, name the sessions in waiting."""
        next_check = add_time(self.state.limit_checked_at, WAIT_BETWEEN_LIMIT_CHECKS)
        if not next_check or self.now >= next_check:
            return False
        reason = f"the usage limit stopped it, and whether that is over was last checked at {self.state.limit_checked_at}, less than 5 minutes ago"
        self.name_waiting(sessions, reason)
        return True

    def name_waiting(self, sessions: list[AgentSession], reason: str) -> None:
        for session in sessions:
            self.output["waiting"].setdefault(session.name, reason)

    def tell_to_go_on(self, stopped: list[AgentSession]) -> None:
        quiet = self.find_quiet(stopped)
        if not quiet or self.was_limit_just_checked(quiet):
            return
        failure = self.find_limit_check_failure()
        if failure:
            self.name_waiting(quiet, f"the usage limit stopped it, and claude can't answer yet: {failure}")
            return
        # A message that came in meanwhile, as right after the reconnect, may have set the agent going already.
        limit_lines = {session: line for session in quiet if (line := self.find_limit_line(session))}
        told, _ = self.type_lines(dict.fromkeys(limit_lines, read_prompt_file(GO_ON_PROMPT_FILE)))
        for session in told:
            state = self.find_state(session)
            state.told_line, state.told_at = limit_lines[session], self.now.isoformat()
            self.output["continued"].append(session.name)

    def note_account(self) -> None:
        """Learn whether the account has changed since the last run, so that the account question is alerted again."""
        try:
            account = find_signed_in_account(read_claude_json(self.paths.claude_json))["accountUuid"]
        except (OSError, ValueError, TypeError) as error:
            self.output["warnings"].append(
                f"{self.paths.claude_json} doesn't say which Claude account this machine uses, so the account counts as unchanged: {type(error).__name__}: {error}"
            )
            return
        if self.state.account not in (None, account):
            self.state.question_alerts = {}
        self.state.account = account

    def find_sessions_at_question(self, sessions: list[AgentSession]) -> list[AgentSession]:
        return [session for session in sessions if session.status == STATUS_AT_A_QUESTION and self.use_pane(session, self.is_at_question)]

    def holds_up_messages(self, session: AgentSession) -> bool:
        """Whether a dialog has been open, and a message has waited, for FORGOTTEN_AFTER."""
        transcript = find_session_transcript(session.session_id, self.paths.claude_projects_folder)
        if not session.dialog_open_since or self.now - session.dialog_open_since < FORGOTTEN_AFTER or not transcript:
            return False
        try:
            queued_at = find_oldest_queued_message_time(transcript)
        except (OSError, ValueError, KeyError) as error:
            self.output["warnings"].append(f"{session.name}: its transcript doesn't say whether a message waits: {type(error).__name__}: {error}")
            return False
        return queued_at is not None and self.now - queued_at >= FORGOTTEN_AFTER

    def close_forgotten_menu(self, session: AgentSession) -> None:
        def find_obstacle(session: AgentSession) -> str:
            if self.run_tmux("display-message", "-p", "-t", session.pane, "#{pane_in_mode}").strip() != "0":
                return "a dialog is open there and holds up its messages, but its tmux pane is in a mode, such as scrolling back"
            if self.is_at_question(session):
                return AT_ACCOUNT_QUESTION
            screen = self.show_screen(session)
            if not shows_menu_to_close(screen) and len(screen.splitlines()) < SMALL_WINDOW_ROWS and self.enlarge_window(session):
                self.sleep(REDRAW_WAIT_S)
                screen = self.show_screen(session)
            if shows_menu_to_close(screen):
                return ""
            return "a dialog is open there and holds up its messages, but its screen doesn't say that Escape closes it, so somebody must look at it"

        if not self.holds_up_messages(session):
            return
        obstacle = self.use_pane(session, find_obstacle)
        if obstacle:
            self.open_menus[session.name] = obstacle
        current = read_session(session.name, self.paths)
        is_still_open = current and (current.session_id, current.pane, current.dialog_open_since) == (
            session.session_id,
            session.pane,
            session.dialog_open_since,
        )
        if obstacle != "" or not is_still_open:
            return
        if self.output["dry_run"]:
            self.output["planned_actions"].append(f"close the menu that is open in the session of {session.name}")
        elif self.use_pane(session, lambda session: self.press(session, "Escape")):
            self.output["menus_closed"].append(session.name)
            self.output["changed"] = True

    def report_questions(self, *, has_agents: bool) -> None:
        """Name the sessions at the account question in waiting, and tell each recipient that doesn't know of it since the last change of account.

        has_agents: whether the config has agents. If not, as on the Mac, the only session is nn-leader's, which the user sees."""
        self.output["waiting"].update(dict.fromkeys(self.at_question, AT_ACCOUNT_QUESTION))
        if not self.at_question or not has_agents:
            return
        for recipient in QUESTION_ALERT_RECIPIENTS:
            state = self.state.question_alerts.setdefault(recipient, AlertState())
            next_try = add_time(state.failed_at, WAIT_AFTER_FAILED_ALERT)
            if state.is_sent or (next_try and self.now < next_try):
                continue
            if self.output["dry_run"]:
                self.output["planned_actions"].append(f"alert {recipient} that the user must answer the account question in {', '.join(self.at_question)}")
                continue
            problem = self.find_alert_failure(recipient)
            # Not self.now, when the run started: a command can take longer than the wait before the next try.
            ended_at = self.now + timedelta(seconds=int(time.monotonic() - self.started))
            state.is_sent, state.failed_at = not problem, ended_at.isoformat() if problem else None
            if problem:
                self.output["reasons"].append(
                    f"{recipient} couldn't be told that the user must answer the account question in {', '.join(self.at_question)}: {problem}. "
                    "This program tries again 10 minutes later, if a session is still at the question then"
                )

    def build_question_alert_command(self, recipient: str) -> list[str]:
        text = build_question_alert(socket.gethostname(), self.at_question)
        if recipient == NN_LEADER:
            return [*build_send_named_agent_message_command(TOOL_NAME, NN_LEADER, can_wait=True), text]
        # At the question it stays until the user answers, also if the machine is signed in to its own account again meanwhile.
        is_manager_stopped = AGENT_SYSTEMS_MANAGER in self.at_question or self.would_stop_at_question(AGENT_SYSTEMS_MANAGER)
        about = AGENT_SYSTEMS_MANAGER if is_manager_stopped else ""
        return build_alert_command(TOOL_NAME, text, self.paths.config, about=about)

    def would_stop_at_question(self, name: str) -> bool:
        """Whether NAME's running session belongs to another account, so that a message would only stop it."""
        record = find_live_session(name, self.paths.sessions_folder, self.paths.worktrees_folder)
        transcript = find_session_transcript(str(record["sessionId"]), self.paths.claude_projects_folder) if record else None
        return transcript is not None and belongs_to_another_account(transcript, self.paths.claude_json)

    def find_alert_failure(self, recipient: str) -> str:
        """Tell a recipient of the account question. Return why that failed, or empty text."""
        try:
            done = self.run(self.build_question_alert_command(recipient), capture_output=True, text=True, timeout=ALERT_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"{type(error).__name__}: {error}"
        if done.returncode == 0:
            return ""
        return f"exit {done.returncode}: {' '.join((done.stderr or done.stdout or '').split())[-ALERT_FAILURE_CHARACTERS:]}"

    def plan(self, disconnected: list[AgentSession], misnamed: list[AgentSession], stopped: list[AgentSession]) -> None:
        def find_ready(sessions: list[AgentSession], statuses: Sequence[str]) -> list[AgentSession]:
            return [session for session in self.find_quiet(sessions, statuses) if self.may_type_now(session, statuses)]

        quiet = find_ready(list(dict.fromkeys([*disconnected, *misnamed])), STATUSES_FOR_A_COMMAND)
        self.output["planned_actions"] += [f"connect {session.name} to Remote Control again" for session in quiet if session in disconnected]
        self.output["planned_actions"] += [f"rename {session.session_name} to {session.name}" for session in quiet if session in misnamed]
        to_ask = self.filter_now([session for session in quiet if session in disconnected], self.may_ask_to_park)
        self.output["planned_actions"] += [f"ask {session.name} to park, once it is connected" for session in to_ask]
        to_tell = find_ready(stopped, STATUSES_WITHOUT_A_TURN)
        if not self.was_limit_just_checked(to_tell):
            self.output["planned_actions"] += [f"tell {session.name} to go on, if the usage limit is over" for session in to_tell]
        self.output["changed"] = bool(self.output["planned_actions"])

    def act(self) -> None:
        agents = self.read_agents()
        sessions = self.list_sessions(agents)
        self.forget_ended_sessions(sessions)
        self.note_account()
        for session in sessions:
            self.correct_session_record(session)
        at_question = self.find_sessions_at_question(sessions)
        others = [session for session in sessions if session not in at_question]
        disconnected = [session for session in others if self.needs_reconnect(session)]
        stopped = [session for session in others if self.is_to_be_told(session)]
        try:
            for session in others:
                self.close_forgotten_menu(session)
            if self.output["dry_run"]:
                misnamed = [session for session in others if (session.is_connected or session in disconnected) and self.needs_rename(session)]
                self.plan(disconnected, misnamed, stopped)
            else:
                reconnected = self.reconnect(disconnected)
                self.rename(others)
                self.ask_to_park(reconnected)
                self.tell_to_go_on(stopped)
        finally:
            self.give_sizes_back()
            self.output["waiting"] |= self.open_menus  # last, because other steps name their own reasons for the same session
            self.report_questions(has_agents=bool(agents))
            if not self.output["dry_run"]:
                self.save_state()


def run_named_agents_reconnect_and_continue(
    paths: NamedAgentsReconnectAndContinuePaths,
    now: datetime,
    dry_run: bool = False,
    run: Runner = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Do what is due in each named agent's session, or with dry_run only find it. Return the output, with the exit code."""
    output: dict[str, Any] = {"output_state": "nothing_to_do", "dry_run": dry_run, "changed": False}
    output |= {"session_ids_corrected": [], "reconnected": [], "renamed": [], "asked_to_park": [], "continued": [], "menus_closed": [], "waiting": {}}
    output |= {"reasons": [], "warnings": []} | ({"planned_actions": []} if dry_run else {})

    def act() -> None:
        ReconnectAndContinueRun(paths, now, run, sleep, output, read_state(paths.state_file)).act()

    try:
        if dry_run:
            act()
        else:
            with take_lock(paths.lock_file) as is_alone:
                if is_alone:
                    act()
                else:
                    output["warnings"].append("another run is going on, so this one did nothing")
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output["reasons"].append(f"the run stopped partway: {type(error).__name__}: {error}")
    if output["reasons"]:
        output["output_state"] = "error"
    elif output["changed"]:
        output["output_state"] = "would_act" if dry_run else "acted"
    return output | {"exit_code": EXIT_CODES.get(output["output_state"], COULD_NOT_ANSWER_EXIT_CODE)}


def main(
    arguments: Sequence[str] | None = None,
    paths: NamedAgentsReconnectAndContinuePaths | None = None,
    run: Runner = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.agent_systems.named_agents.{TOOL_NAME}",
        description="Type /remote-control into each named agent's tmux session on this machine that lost Remote Control, and tell each agent that the usage limit "
        "stopped to go on, once the limit is over. It also types /rename into a session that has lost its agent's name, and asks an idle agent that it "
        "has just connected to park. It types only into an empty prompt, and into a session that is working only /remote-control and /rename. "
        "It presses Escape where a menu has been open, and has held up a message, for 10 minutes. "
        "If a session has got a new ID, it corrects the agent's session record. "
        "If a session asks which Claude account to use, it types nothing there and tells a manager and nn-leader, once for each change of account. "
        "Exit 0 if all went well, also if there was nothing to do or a session has to wait (see waiting); "
        "2 if something failed, such as three tries in a row to connect one session: see reasons.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="only show what would be typed and who would be alerted; type and send nothing, ask no model and write nothing. As in a real run, a window too small to show the prompt is enlarged for a moment",
    )
    options = parser.parse_args(arguments)
    output = run_named_agents_reconnect_and_continue(
        paths or NamedAgentsReconnectAndContinuePaths(NamedAgentStartPaths().state_folder), datetime.now(UTC), dry_run=options.dry_run, run=run, sleep=sleep
    )
    del output["exit_code"]  # print_tool_output takes it from the same table
    return print_tool_output(TOOL_NAME, output, EXIT_CODES, one_line=True)


if __name__ == "__main__":
    sys.exit(main())
