"""Connect named agents to Remote Control again, and tell those that the usage limit stopped to go on.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agents_reconnect_and_continue [--dry-run]

It runs every minute, on ned-box by the timer nn-named-agents-reconnect-and-continue and on the Mac by launchd. After the user signs a
machine in to another Claude account, each running session there stays off Remote Control until somebody types /remote-control in it. When
the usage limit is reached, the running turns end, and the agents do nothing until something is typed. This program types both, into the
tmux sessions of the named agents, and only into an empty prompt of a session that isn't working. The promises are in
agent_systems__contract, section 18, and the design in named_agent_lifecycle__HLD, section 5.

~/.local/state/named_agents_reconnect_and_continue/state.json holds what one run must tell the next: see RunState.
"""

from __future__ import annotations

import fcntl
import json
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from nn.agent_systems.named_agents.named_agent_message_wake_hook import find_live_session
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript, find_usage_limit_line
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.prompt_file__common import read_prompt_file

TOOL_NAME = "named_agents_reconnect_and_continue"
EXIT_CODES = {"acted": 0, "would_act": 0, "nothing_to_do": 0}
NN_LEADER = "nn-leader"  # on the Mac, and not in the config
GO_ON_PROMPT_FILE = Path(__file__).with_name("named_agents_reconnect_and_continue_go_on__prompt.md")

STATUSES_WITHOUT_A_TURN = ("idle", "shell")  # shell: only a background command runs
STILL_CONNECTING = timedelta(minutes=2)
WAIT_AFTER_FAILED_RECONNECT = timedelta(minutes=10)
FAILED_RECONNECTS_FOR_AN_ALERT = 3
WAIT_BETWEEN_LIMIT_CHECKS = timedelta(minutes=5)
WAIT_BEFORE_TELLING_AGAIN = timedelta(hours=1)
STATE_OF_ENDED_SESSION_IS_KEPT = timedelta(days=1)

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
CONNECT_WAIT_S = 15
CONNECT_CHECK_EVERY_S = 0.5
LINES_TO_DELETE = 20  # Ctrl-U deletes one line of the screen, and on an empty prompt it does nothing
TMUX_TIMEOUT_S = 10
LIMIT_CHECK_TIMEOUT_S = 60
LIMIT_CHECK_FAILURE_CHARACTERS = 200
LIMIT_CHECK_COMMAND = [
    *("claude", "-p", "--safe-mode", "--restricted", "--tools", "", "--strict-mcp-config", "--no-session-persistence"),
    *("--model", "claude-haiku-5-5", "Answer with the one word yes."),
]

TMUX_PLACE = re.compile(r"(?P<session>.+):@\d+\.(?P<pane>%\d+)")
PROMPT_SIGN = "❯"
SCREEN_STYLE = re.compile(r"\x1b\[[\d;]*m|\x1b\]8;.*?(?:\x1b\\|\x07)")
PLACEHOLDER_PROMPT = re.compile(rf"(?:\x1b\[[\d;]*m)*{PROMPT_SIGN}\xa0\x1b\[38;5;240m[^\x1b]*(?:\x1b\[[\d;]*m|\s)*")
PROMPT_BORDER = "─"

Runner = Callable[..., subprocess.CompletedProcess]
Result = TypeVar("Result")


class TmuxError(Exception):
    """A tmux command failed."""


@dataclass(frozen=True)
class NamedAgentsReconnectAndContinuePaths:
    config: Path = field(default_factory=nn_agents_config_path)
    sessions_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "sessions")
    claude_projects_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")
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

    name: str
    session_id: str
    pane: str
    status: str
    is_connected: bool
    started_at: datetime


@dataclass
class SessionState:
    """Times are in ISO 8601."""

    failed_reconnects: int = 0  # in a row
    reconnect_failed_at: str | None = None
    told_line: str | None = None  # which line of its transcript, with the usage limit's error, it was last told to go on after
    told_at: str | None = None


@dataclass
class RunState:
    limit_checked_at: str | None = None
    sessions: dict[str, SessionState] = field(default_factory=dict)  # by session ID


def read_state(file: Path) -> RunState:
    if not file.exists():
        return RunState()
    try:
        state = json.loads(file.read_text(encoding="utf-8"))
        return RunState(state["limit_checked_at"], {session_id: SessionState(**fields) for session_id, fields in state["sessions"].items()})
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


def read_session(name: str, sessions_folder: Path) -> AgentSession | None:
    """NAME's live session, if it runs in the tmux session NAME."""
    record = find_live_session(name, sessions_folder)
    place = TMUX_PLACE.fullmatch(str(record.get("tmux") or "")) if record else None
    if not record or not place or place["session"] != name:
        return None
    return AgentSession(
        name=name,
        session_id=str(record["sessionId"]),
        pane=place["pane"],
        status=str(record.get("status")),
        is_connected=bool(record.get("bridgeSessionId")),
        started_at=datetime.fromtimestamp((record.get("startedAt") or 0) / 1000, UTC),
    )


def read_prompt(screen: str) -> str | None:
    """What stands in the prompt of a screen that tmux capture-pane -e printed: "" for an empty one, None if there is no prompt."""
    styled = screen.split("\n")
    plain = [SCREEN_STYLE.sub("", line) for line in styled]
    # Earlier prompts in the conversation start with the sign too.
    start = max((number for number, line in enumerate(plain) if line.startswith(PROMPT_SIGN)), default=None)
    if start is None:
        return None
    if PLACEHOLDER_PROMPT.fullmatch(styled[start]):
        return ""
    # A longer text goes on in the lines down to the border.
    end = next((number for number, line in enumerate(plain) if number > start and line.startswith(PROMPT_BORDER)), start + 1)
    return "\n".join(plain[start:end]).removeprefix(PROMPT_SIGN).strip()


def is_same_text(one: str | None, other: str) -> bool:
    """Whether they differ at most in white space: the screen breaks a long line."""
    return one is not None and "".join(one.split()) == "".join(other.split())


@dataclass
class ReconnectAndContinueRun:
    paths: NamedAgentsReconnectAndContinuePaths
    now: datetime
    run: Runner
    sleep: Callable[[float], None]
    output: dict[str, Any]
    state: RunState
    enlarged: list[AgentSession] = field(default_factory=list)  # whose windows this run made larger

    def list_sessions(self) -> list[AgentSession]:
        agents = read_nn_agents_config(self.paths.config).get("agents", {})  # the Mac may have none
        if not isinstance(agents, dict):
            raise NnAgentsConfigError(f"{self.paths.config} has agents that aren't an object")
        next(self.paths.sessions_folder.iterdir(), None)  # raises if it can't be read; find_live_session would find no session there
        return [session for name in dict.fromkeys([*agents, NN_LEADER]) if (session := read_session(name, self.paths.sessions_folder))]

    def save_state(self) -> None:
        text = json.dumps(asdict(self.state), indent=1) + "\n"
        if not self.paths.state_file.exists() or self.paths.state_file.read_text(encoding="utf-8") != text:
            write_file_atomically(self.paths.state_file, text, 0o600)

    def forget_ended_sessions(self, sessions: list[AgentSession]) -> None:
        running = {session.session_id for session in sessions}

        def is_recent(state: SessionState) -> bool:
            ends = [add_time(state.reconnect_failed_at, STATE_OF_ENDED_SESSION_IS_KEPT), add_time(state.told_at, STATE_OF_ENDED_SESSION_IS_KEPT)]
            return any(end and end > self.now for end in ends)

        self.state.sessions = {session_id: state for session_id, state in self.state.sessions.items() if session_id in running or is_recent(state)}

    def find_state(self, session: AgentSession) -> SessionState:
        return self.state.sessions.setdefault(session.session_id, SessionState())

    def clear_failed_reconnects(self, session: AgentSession) -> None:
        state = self.find_state(session)
        state.failed_reconnects, state.reconnect_failed_at = 0, None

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
            still_there = read_session(session.name, self.paths.sessions_folder)
            if still_there and still_there.pane == session.pane:
                self.output["reasons"].append(f"{session.name}: {error}")
            return None

    def show_screen(self, session: AgentSession) -> str:
        return self.run_tmux("capture-pane", "-e", "-p", "-t", session.pane)

    def press(self, session: AgentSession, *keys: str) -> bool:
        self.run_tmux("send-keys", "-t", session.pane, *keys)
        return True

    def may_type(self, session: AgentSession) -> bool:
        """Whether the session has an empty prompt and isn't working; if not, name it in waiting."""

        def find_obstacle(session: AgentSession) -> str:
            if session.status not in STATUSES_WITHOUT_A_TURN:
                return f"its status is {session.status}"
            if self.run_tmux("display-message", "-p", "-t", session.pane, "#{pane_in_mode}").strip() != "0":
                return "its tmux pane is in a mode, such as scrolling back"
            screen = self.show_screen(session)
            prompt = read_prompt(screen)
            if prompt is None:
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

    def find_quiet(self, sessions: list[AgentSession]) -> list[AgentSession]:
        """Those whose prompt is empty now, after the wait that a second look needs."""
        quiet = [session for session in sessions if self.may_type_now(session)]
        hidden = [session for session in sessions if self.output["waiting"].get(session.name) == PROMPT_HIDDEN and self.use_pane(session, self.enlarge_window)]
        if hidden:
            self.sleep(REDRAW_WAIT_S)
            for session in hidden:
                del self.output["waiting"][session.name]
            quiet += [session for session in hidden if self.may_type_now(session)]
        if quiet:
            self.sleep(PROMPT_MUST_STAY_EMPTY_S)
        return quiet

    def may_type_now(self, session: AgentSession, *, only_disconnected: bool = False) -> bool:
        """Whether the session may be typed into, by its file and its screen as they are now, which a reconnect or a message may have changed."""
        current = read_session(session.name, self.paths.sessions_folder)
        if not current or (current.session_id, current.pane) != (session.session_id, session.pane) or (only_disconnected and current.is_connected):
            return False
        return self.may_type(current)

    def type_lines(self, lines: dict[AgentSession, str], *, only_disconnected: bool = False) -> tuple[list[AgentSession], list[AgentSession]]:
        """Type a line into each session, after a second look at it. Return the sessions that took their line, and those that didn't."""

        def type_line(session: AgentSession) -> bool:
            return self.press(session, "-l", lines[session])

        def still_holds_line(session: AgentSession) -> bool:
            current = read_session(session.name, self.paths.sessions_folder)
            # Without a prompt, as while a menu is open, the line in the conversation above would pass for it.
            return bool(current and current.status in STATUSES_WITHOUT_A_TURN) and is_same_text(read_prompt(self.show_screen(session)), lines[session])

        typed = []
        for session in lines:
            if self.may_type_now(session, only_disconnected=only_disconnected) and self.use_pane(session, type_line):
                typed.append(session)
        if not typed:
            return [], []
        self.output["changed"] = True
        self.sleep(PAUSE_BEFORE_ENTER_S)
        entered = [session for session in typed if self.use_pane(session, lambda session: self.press(session, "Enter"))]
        self.sleep(CHECK_AFTER_ENTER_S)
        stuck = [session for session in entered if self.use_pane(session, still_holds_line)]
        for _ in range(FURTHER_ENTERS):
            if not stuck:
                break
            for session in stuck:
                self.use_pane(session, lambda session: self.press(session, "Enter"))
            self.sleep(CHECK_AFTER_ENTER_S)
            stuck = [session for session in stuck if self.use_pane(session, still_holds_line)]
        for session in stuck:
            self.use_pane(session, lambda session: self.press(session, *["C-u"] * LINES_TO_DELETE))
            self.output["waiting"][session.name] = f'Claude Code didn\'t take the line "{lines[session][:40]}", so it was deleted from the prompt'
        return [session for session in entered if session not in stuck], [session for session in typed if session not in entered or session in stuck]

    def reconnect(self, sessions: list[AgentSession]) -> None:
        quiet = self.find_quiet(sessions)
        # Not /remote-control NAME, which also sends NAME to the model as a prompt.
        missing, failed = self.type_lines({session: "/remote-control" for session in quiet}, only_disconnected=True)
        for _ in range(int(CONNECT_WAIT_S / CONNECT_CHECK_EVERY_S)):
            connected = [session for session in missing if self.is_connected_now(session)]
            for session in connected:
                self.output["reconnected"].append(session.name)
                self.clear_failed_reconnects(session)
            missing = [session for session in missing if session not in connected]
            if not missing:
                break
            self.sleep(CONNECT_CHECK_EVERY_S)
        for session in [*missing, *failed]:
            if not read_session(session.name, self.paths.sessions_folder):  # it ended meanwhile
                continue
            state = self.find_state(session)
            state.failed_reconnects, state.reconnect_failed_at = state.failed_reconnects + 1, self.now.isoformat()
            self.output["waiting"].setdefault(session.name, f"/remote-control was typed, but it wasn't connected {CONNECT_WAIT_S} seconds later")
            if state.failed_reconnects >= FAILED_RECONNECTS_FOR_AN_ALERT:
                self.output["reasons"].append(
                    f"{session.name} couldn't be connected to Remote Control in {state.failed_reconnects} tries in a row. "
                    f"Look at its screen: tmux capture-pane -p -t '={session.name}:'. This program tries again every 10 minutes"
                )

    def is_connected_now(self, session: AgentSession) -> bool:
        current = read_session(session.name, self.paths.sessions_folder)
        return bool(current and current.is_connected)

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

    def plan(self, disconnected: list[AgentSession], stopped: list[AgentSession]) -> None:
        quiet = [session for session in self.find_quiet(list(dict.fromkeys([*disconnected, *stopped]))) if self.may_type_now(session)]
        self.output["planned_actions"] += [f"connect {session.name} to Remote Control again" for session in quiet if session in disconnected]
        to_tell = [session for session in quiet if session in stopped]
        if not self.was_limit_just_checked(to_tell):
            self.output["planned_actions"] += [f"tell {session.name} to go on, if the usage limit is over" for session in to_tell]
        self.output["changed"] = bool(self.output["planned_actions"])

    def act(self) -> None:
        sessions = self.list_sessions()
        self.forget_ended_sessions(sessions)
        disconnected = [session for session in sessions if self.needs_reconnect(session)]
        stopped = [session for session in sessions if self.is_to_be_told(session)]
        try:
            if self.output["dry_run"]:
                self.plan(disconnected, stopped)
            else:
                self.reconnect(disconnected)
                self.tell_to_go_on(stopped)
        finally:
            self.give_sizes_back()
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
    output: dict[str, Any] = {"output_state": "nothing_to_do", "dry_run": dry_run, "changed": False, "reconnected": [], "continued": [], "waiting": {}}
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
        "stopped to go on, once the limit is over. It types only into an empty prompt of a session that isn't working. "
        "Exit 0 if all went well, also if there was nothing to do or a session has to wait (see waiting); "
        "2 if something failed, such as three tries in a row to connect one session: see reasons.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="only show what would be typed; type nothing, ask no model and write nothing. As in a real run, a window too small to show the prompt is enlarged for a moment",
    )
    options = parser.parse_args(arguments)
    output = run_named_agents_reconnect_and_continue(
        paths or NamedAgentsReconnectAndContinuePaths(), datetime.now(UTC), dry_run=options.dry_run, run=run, sleep=sleep
    )
    del output["exit_code"]  # print_tool_output takes it from the same table
    return print_tool_output(TOOL_NAME, output, EXIT_CODES, one_line=True)


if __name__ == "__main__":
    sys.exit(main())
