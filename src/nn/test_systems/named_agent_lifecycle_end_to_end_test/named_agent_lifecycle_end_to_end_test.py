"""Run the named-agent lifecycle end_to_end_test: start, crash and resume, park with a late message, park, resume, hand off, park.

Usage (on ned-box):
    uv run --project ~/NN python -m nn.test_systems.named_agent_lifecycle_end_to_end_test --config ~/.config/nn-agents/nn-agents__test.json [--sha SHA] [--dry-run]
With --sha, run it from a worktree at SHA, without --project ~/NN: this file comes from where it runs, and must fit the tools at SHA.

Plain code drives a real trial agent (a name ending in -trial) through every lifecycle step and judges each
step only by what it can observe: tmux sessions and their pane PIDs, the trial sessions' transcripts, and the
park helper's log. A start counts once its session has finished a model turn, whatever the agent said in it: a
small model sometimes skips part of its instructions, and that says nothing about NN's code. No model runs the
steps or reads the results; the trial agent is only the subject, and its worktree's .claude/settings.local.json
must pin it to Haiku.

Isolation (end_to_end_test__HLD, section 4): every NN tool runs from the dedicated checkout ~/NN-test, moved to the
SHA under test (default: origin/main); the test config (--config) lists only the trial agent, and its park, its
helper and the wake daemon all use it; the wake daemon runs in
tmux session NAME-wake-daemon with its own state file, so the real one never sees the test's requests; one run at
a time (a lock file); teardown kills tmux sessions NAME, NAME-park and NAME-wake-daemon whatever happens; every wait stops at the 30-minute run limit (a running command may overrun it by its own timeout).

For each park or hand-off, the driver types the exact named_agent_park command into the agent's tmux session, so the
agent only runs a command it was given. Messages reach the agent as real ones do, through send_named_agent_message.

Results: one JSON line per run appended to ~/.local/state/nn-tests/named_agent_lifecycle.jsonl. On fail, step_malfunctioned or error, an alert file in ~/.local/state/nn-tests/alerts/ and one message to
TEST_ALERT_RECIPIENT. On pass, nobody is told.

Output is one JSON object on stdout. output_state: "pass" (every step passed), "fail" (a step failed: NN's
code or setup is wrong), "step_malfunctioned" (something outside was unavailable, such as claude or git fetch, so no
verdict), "busy" (another run holds the lock; nothing was done) or "error" (bad inputs, or the driver itself
crashed). Exit 0 for pass, 1 for fail, 2 otherwise. --dry-run runs the preflight checks only, starts nothing
and sends nothing.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import find_session_record
from nn.agent_systems.named_agents.named_agent_message_wake_hook import DAEMON_PID_FILE_NAME, PARK_SESSION_SUFFIX, wake_requests_folder
from nn.agent_systems.named_agents.named_agent_park_helper import NAMED_AGENT_PARK_HELPER_DELAY_S, NAMED_AGENT_PARK_KILL_WAIT_S
from nn.agent_systems.named_agents.named_agent_park_helper_start import NAMED_AGENT_PARK_COMMAND_TIMEOUT_S
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript
from nn.agent_systems.named_agents.send_named_agent_message import SEND_COMMAND_TIMEOUT_S
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.test_systems.test_run_record__common import (
    record_test_result,
    recorded_results_file,
)

END_TO_END_TEST_TOOL_NAME = "named_agent_lifecycle_end_to_end_test"
END_TO_END_TEST_SUITE = "named_agent_lifecycle"
END_TO_END_TEST_SENDER = "named-agent-lifecycle-end-to-end-test"
END_TO_END_TEST_NAME_SUFFIX = "-trial"
END_TO_END_TEST_DAEMON_SUFFIX = "-wake-daemon"
END_TO_END_TEST_DAEMON_START_TIMEOUT_S = 60
END_TO_END_TEST_EXIT_CODES = {"pass": 0, "fail": 1}
END_TO_END_TEST_RUN_TIMEOUT_S = 30 * 60
END_TO_END_TEST_FIRST_TURN_TIMEOUT_S = 120
# The helper waits while the session is busy, so this allows for one short turn, such as the one that ran named_agent_park.
END_TO_END_TEST_LAST_TURN_S = 120
# That turn, the park helper's own budget (delay, kill wait) and one command timeout of slack (HLD §4.2).
END_TO_END_TEST_SESSION_END_TIMEOUT_S = (
    END_TO_END_TEST_LAST_TURN_S + NAMED_AGENT_PARK_HELPER_DELAY_S + NAMED_AGENT_PARK_KILL_WAIT_S + NAMED_AGENT_PARK_COMMAND_TIMEOUT_S
)
# How long the agent may take to run named_agent_park once the request is typed into its session.
END_TO_END_TEST_PARK_REQUEST_TIMEOUT_S = 180
# After a clean park, how long the driver waits to be sure nothing restarts NAME.
END_TO_END_TEST_STAYS_PARKED_S = 30
END_TO_END_TEST_POLL_S = 5
# Between typing a request and pressing Enter, so claude doesn't take the Enter as part of pasted text.
END_TO_END_TEST_TYPING_PAUSE_S = 1
END_TO_END_TEST_TRIAL_MODEL = "haiku"
# send_named_agent_message has no options for a test's config and requests folder, so this calls its main with them.
END_TO_END_TEST_SEND_CODE = """
import sys
from pathlib import Path
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths
from nn.agent_systems.named_agents.send_named_agent_message import main
config, requests, folder, *arguments = sys.argv[1:]
sys.exit(main(arguments, folder=Path(folder), wake_paths=WakePaths(config=Path(config), requests=Path(requests))))
"""

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class EndToEndTestPaths:
    """Every path the end_to_end_test reads or writes; tests point these at a temporary folder."""

    checkout: Path = field(default_factory=lambda: Path.home() / "NN-test")
    worktrees_folder: Path = field(default_factory=lambda: Path.home() / "NN-worktrees")
    results_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-tests")
    park_log_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-agents")
    claude_projects_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "projects")  # Claude Code's transcripts

    def worktree(self, name: str) -> Path:
        return self.worktrees_folder / name

    def results(self) -> Path:
        return recorded_results_file(self.results_folder, END_TO_END_TEST_SUITE)

    def lock(self) -> Path:
        return self.results_folder / f"{END_TO_END_TEST_SUITE}.lock"

    def messages_folder(self) -> Path:
        """Always the same one, because the headless claude that sends a message runs in it, and Claude Code keeps a project folder for each."""
        return self.results_folder / f"{END_TO_END_TEST_SUITE}_messages"

    def alerts_folder(self) -> Path:
        return self.results_folder / "alerts"

    def park_log(self, name: str) -> Path:
        return self.park_log_folder / name / "park.log"

    def session_record(self, name: str) -> Path:
        return find_session_record(self.park_log_folder, name)

    def messaging_socket(self, name: str, pid: str) -> Path:
        """Where claude puts its socket when its CLAUDE_CODE_TMPDIR is the folder that named_agent_start gives name."""
        return self.park_log_folder / "claude_tmp" / name / "cc-socks" / f"{pid}.sock"


@dataclass(frozen=True)
class EndToEndTestSettings:
    name: str
    account: str
    config: Path
    sha: str | None


@dataclass(frozen=True)
class Clock:
    """Monotonic time and sleep, injected so tests run instantly."""

    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


class EndToEndTestStepFailed(Exception):
    """A step's pass condition was not met: NN's code or setup is wrong ($fail)."""


class EndToEndTestStepMalfunctioned(Exception):
    """Something outside NN was unavailable, so the step could not reach a verdict ($step_malfunctioned)."""


class EndToEndTestInputError(Exception):
    """The driver's own inputs are missing or unusable; nothing was started."""


class EndToEndTestBusy(Exception):
    """Another run holds the lock."""


@dataclass
class EndToEndTestRun:
    """One run's progress: what the driver did and saw, for the results line and the report."""

    settings: EndToEndTestSettings
    paths: EndToEndTestPaths
    run: Runner
    clock: Clock
    deadline: float = 0.0
    timings: dict[str, float] = field(default_factory=dict)
    step: str = "preflight"
    sha: str = ""
    session_id: str = ""  # the trial agent's newest Claude Code session that has finished a turn

    # --- outside programs -------------------------------------------------

    def command(
        self, command: list[str], *, timeout: float = NAMED_AGENT_PARK_COMMAND_TIMEOUT_S, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess:
        try:
            return self.run(command, capture_output=True, text=True, timeout=timeout, env=env)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise EndToEndTestStepMalfunctioned(f"{command[0]} failed to run: {error}") from error

    def nn_tool(self, module: str, arguments: list[str], *, timeout: float = 120) -> subprocess.CompletedProcess:
        """Run an NN tool from the checkout under test, never from ~/NN."""
        return self.command(["uv", "run", "--project", str(self.paths.checkout), "python", "-m", module, *arguments], timeout=timeout)

    def session_pane(self, session: str) -> tuple[str, str] | None:
        """(pane PID, current command) of session's first pane, or None if the session doesn't exist."""
        listed = self.command(["tmux", "list-panes", "-t", f"={session}", "-F", "#{pane_pid} #{pane_current_command}"])
        if listed.returncode != 0 or not listed.stdout.strip():
            return None
        pid, _, current = listed.stdout.strip().splitlines()[0].partition(" ")
        return pid, current

    def session_exists(self, session: str) -> bool:
        return self.command(["tmux", "has-session", "-t", f"={session}"]).returncode == 0

    def type_into_session(self, text: str) -> None:
        """Type one line into the trial agent's session and press Enter, as a user would."""
        target = f"={self.settings.name}:"
        for keys in (["-l", text], ["Enter"]):
            typed = self.command(["tmux", "send-keys", "-t", target, *keys])
            if typed.returncode != 0:
                raise EndToEndTestStepFailed(f"tmux couldn't type into session {self.settings.name}: {typed.stderr.strip()[-300:]}")
            self.clock.sleep(END_TO_END_TEST_TYPING_PAUSE_S)

    # --- transcripts --------------------------------------------------------

    def transcript_size(self) -> int:
        transcript = find_session_transcript(self.session_id, self.paths.claude_projects_folder)
        return transcript.stat().st_size if transcript else 0

    def has_finished_turn(self, session_id: str, after_byte: int = 0) -> bool:
        """Whether the session's transcript shows a finished model turn past after_byte. An API error there means no answer."""
        transcript = find_session_transcript(session_id, self.paths.claude_projects_folder)
        if transcript is None:
            return False
        with transcript.open("rb") as lines:
            lines.seek(after_byte)
            finished = [is_finished_model_turn(line) for line in lines]  # every line, so an API error after a finished turn still raises
        return any(finished)

    def has_new_session_finished_turn(self) -> bool:
        """Whether a session other than session_id has started and finished a turn; if so, it becomes session_id."""
        try:
            new = json.loads(self.paths.session_record(self.settings.name).read_text(encoding="utf-8"))["session_id"]
        except FileNotFoundError:  # named_agent_park deletes it, and the next start writes a new one
            return False
        if new == self.session_id or not self.has_finished_turn(new):
            return False
        self.session_id = new
        return True

    def count_received(self, text: str) -> int:
        """How many times a message holding text reached session_id, by its transcript."""
        transcript = find_session_transcript(self.session_id, self.paths.claude_projects_folder)
        if transcript is None:
            return 0
        with transcript.open("rb") as lines:
            return sum(is_delivered_text(line, text) for line in lines)

    # --- waiting ----------------------------------------------------------

    def wait_until(self, what: str, check: Callable[[], bool], timeout: float) -> float:
        """Poll check until it holds; return the seconds it took. Past timeout or the run deadline, the step fails."""
        start = self.clock.now()
        while True:
            if check():
                return round(self.clock.now() - start, 1)
            now = self.clock.now()
            if now - start >= timeout:
                raise EndToEndTestStepFailed(f"{what}: not seen within {timeout}s")
            if now >= self.deadline:
                raise EndToEndTestStepFailed(f"{what}: the run's {END_TO_END_TEST_RUN_TIMEOUT_S}s limit ran out")
            self.clock.sleep(END_TO_END_TEST_POLL_S)

    def park_command(self, *, hand_off: bool) -> str:
        command = (
            f"uv run --project {self.paths.checkout} python -m nn.agent_systems.named_agents.named_agent_park "
            f"{self.settings.name} {self.settings.account} --config {self.settings.config}"
        )
        return command + (" --hand-off" if hand_off else "")


def is_finished_model_turn(line: bytes) -> bool:
    """Whether a transcript line ends a turn the model answered; raise EndToEndTestStepMalfunctioned if it is an API error.

    Claude Code writes its own notes and API errors (a rate limit, a lapsed subscription) as model <synthetic>.
    """
    try:
        entry = json.loads(line)
    except ValueError:  # the last line may be half written
        return False
    if entry.get("type") != "assistant":
        return False
    message = entry["message"]
    if entry.get("isApiErrorMessage"):
        raise EndToEndTestStepMalfunctioned(f"the trial session's model call failed: {json.dumps(message.get('content'))[:300]}")
    return message["model"] != "<synthetic>" and message["stop_reason"] == "end_turn"


def is_delivered_text(line: bytes, text: str) -> bool:
    """Whether a transcript line is text that reached the session from outside and holds text.

    Between turns it arrives as a user turn, and during a turn as a queued command. Claude Code also writes a
    queue-operation line for the same message, which doesn't count. A tool's result is a user turn whose content is a list.
    """
    try:
        entry = json.loads(line)
    except ValueError:  # the last line may be half written
        return False
    if entry.get("type") == "user":
        content = entry["message"]["content"]
    elif entry.get("type") == "attachment" and entry["attachment"].get("type") == "queued_command":
        content = entry["attachment"].get("prompt")
    else:
        return False
    return isinstance(content, str) and text in content


# --- preflight ---------------------------------------------------------------


def check_end_to_end_test_config(path: Path, name: str) -> None:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise EndToEndTestInputError(f"can't read the test config {path} ({error}); it must be a JSON object with an agents entry for {name}") from error
    if not isinstance(config, dict):
        raise EndToEndTestInputError(f"the test config {path} holds a JSON {type(config).__name__}, not an object")
    agents = config.get("agents")
    if not isinstance(agents, dict) or name not in agents:
        raise EndToEndTestInputError(f"the test config {path} has no agents[{name!r}], so the wake daemon would never wake {name}")


def run_end_to_end_test_preflight(live: EndToEndTestRun, *, dry_run: bool) -> list[str]:
    """Check every input and move the checkout to the SHA under test; return the planned steps."""
    settings, paths = live.settings, live.paths
    if not settings.name.endswith(END_TO_END_TEST_NAME_SUFFIX):
        raise EndToEndTestInputError(
            f"{settings.name!r} doesn't end in {END_TO_END_TEST_NAME_SUFFIX!r}; end_to_end_tests only drive trial agents, never real ones"
        )
    check_end_to_end_test_config(settings.config, settings.name)
    worktree = paths.worktree(settings.name)
    if not worktree.is_dir():
        raise EndToEndTestInputError(
            f"no trial worktree {worktree}; create it: uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_create "
            f"{settings.name} {settings.account} --trial --no-start"
        )
    model_settings = worktree / ".claude" / "settings.local.json"
    try:
        model = json.loads(model_settings.read_text(encoding="utf-8")).get("model")
    except (OSError, ValueError, AttributeError):
        model = None
    if model != END_TO_END_TEST_TRIAL_MODEL:
        raise EndToEndTestInputError(
            f'{model_settings} must hold {{"model": "{END_TO_END_TEST_TRIAL_MODEL}"}}, so every trial session runs on the cheap model; '
            f'write it with: mkdir -p {worktree / ".claude"} && echo \'{{"model": "{END_TO_END_TEST_TRIAL_MODEL}"}}\' > {model_settings}'
        )
    if not (paths.checkout / ".git").exists():
        raise EndToEndTestInputError(f"no test checkout {paths.checkout}; create it with: git clone https://github.com/nedsnodes/NN.git {paths.checkout}")
    for session in end_to_end_test_sessions(settings.name):
        if live.session_exists(session):
            raise EndToEndTestInputError(
                f"tmux session {session} is already running; a run left it behind or someone is using it. Kill it: tmux kill-session -t ={session}"
            )
    if not dry_run:  # a dry run writes nothing, so it checks the checkout where it stands
        move_end_to_end_test_checkout(live)
    live.sha = live.command(["git", "-C", str(paths.checkout), "rev-parse", "HEAD"]).stdout.strip()
    started = live.nn_tool("nn.agent_systems.named_agents.named_agent_start", [settings.name, settings.account, "--dry-run"])
    try:
        start_check = json.loads(started.stdout)
    except json.JSONDecodeError:
        start_check = {}
    if start_check.get("output_state") != "started":
        raise EndToEndTestInputError(
            f"named_agent_start --dry-run says {start_check.get('output_state')!r}: {start_check.get('reasons') or started.stderr.strip()[-300:]}"
        )
    if start_check.get("presets_needed"):
        raise EndToEndTestInputError(
            f"named_agent_start would write ~/.claude.json for {settings.name}; unattended runs must never write it. "
            f"Start {settings.name} once by hand (named_agent_start {settings.name} {settings.account}), then kill it, and run again"
        )
    return [
        f"start {settings.name} on {live.sha[:12]} and wait for its first finished turn",
        "kill claude, start it again, and check that it resumes its session and finishes a turn",
        "start named_agent_wake_daemon and ask it to park; send it a message while it closes; check that a new session starts, gets the message once and finishes a turn",
        "ask it to park; check it stays parked while the daemon runs",
        "send it a message; check that it starts, gets the message once and finishes a turn; end the daemon",
        "ask it to hand off; wait for the new session's first finished turn",
        "ask it to park; check it and its park helper are gone and it stays parked",
    ]


def end_to_end_test_sessions(name: str) -> tuple[str, ...]:
    """Every tmux session a run can start. The daemon comes first, so that teardown leaves nothing that could start NAME again."""
    return (f"{name}{END_TO_END_TEST_DAEMON_SUFFIX}", f"{name}{PARK_SESSION_SUFFIX}", name)


def move_end_to_end_test_checkout(live: EndToEndTestRun) -> None:
    """Fetch, detach the test checkout at the SHA under test, and sync its venv; never touches ~/NN."""
    checkout_folder = str(live.paths.checkout)
    fetch = live.command(["git", "-C", checkout_folder, "fetch", "--quiet", "origin"], timeout=120)
    if fetch.returncode != 0:
        raise EndToEndTestStepMalfunctioned(f"git fetch in {checkout_folder} failed: {fetch.stderr.strip()[-300:]}")
    target = live.settings.sha or "origin/main"
    checkout = live.command(["git", "-C", checkout_folder, "checkout", "--quiet", "--detach", target])
    if checkout.returncode != 0:
        raise EndToEndTestInputError(f"can't check out {target} in {checkout_folder}: {checkout.stderr.strip()[-300:]}")
    sync = live.command(["uv", "sync", "--quiet", "--project", checkout_folder], timeout=300)
    if sync.returncode != 0:
        raise EndToEndTestStepMalfunctioned(f"uv sync in {checkout_folder} failed: {sync.stderr.strip()[-300:]}")


# --- steps -------------------------------------------------------------------


def run_end_to_end_test_start(live: EndToEndTestRun) -> None:
    live.step = "start"
    started = live.nn_tool("nn.agent_systems.named_agents.named_agent_start", [live.settings.name, live.settings.account, "--fresh"])
    try:
        output = json.loads(started.stdout)
    except json.JSONDecodeError:
        output = {}
    if output.get("output_state") != "started":
        raise EndToEndTestStepFailed(
            f"named_agent_start printed {output.get('output_state')!r}, expected 'started': {output.get('reasons') or started.stderr.strip()[-300:]}"
        )
    live.session_id = output.get("session_id") or ""
    pane = live.session_pane(live.settings.name)
    if pane is None:
        raise EndToEndTestStepFailed(f"named_agent_start said started, but tmux session {live.settings.name} doesn't exist")
    live.timings["start_first_turn_s"] = live.wait_until(
        f"a finished first turn from {live.settings.name}", lambda: live.has_finished_turn(live.session_id), END_TO_END_TEST_FIRST_TURN_TIMEOUT_S
    )
    messaging_socket = live.paths.messaging_socket(live.settings.name, check_end_to_end_test_claude_alive(live))
    if not messaging_socket.is_socket():
        raise EndToEndTestStepFailed(
            f"claude's messaging socket isn't at {messaging_socket}, so its temporary files aren't in {live.settings.name}'s own folder"
        )


def run_end_to_end_test_crash(live: EndToEndTestRun) -> None:
    """Kill claude outright, start NAME again, and check that it resumes its session and finishes a turn in it."""
    live.step = "crash"
    name = live.settings.name
    pid = check_end_to_end_test_claude_alive(live)
    live.command(["kill", "-KILL", pid])
    live.wait_until(f"tmux session {name} to end after claude was killed", lambda: not live.session_exists(name), END_TO_END_TEST_FIRST_TURN_TIMEOUT_S)
    before = live.transcript_size()
    started = live.nn_tool("nn.agent_systems.named_agents.named_agent_start", [name, live.settings.account])
    try:
        output = json.loads(started.stdout)
    except json.JSONDecodeError:
        output = {}
    if output.get("output_state") != "started" or output.get("resumed") is not True or output.get("session_id") != live.session_id:
        raise EndToEndTestStepFailed(
            f"named_agent_start after a crash printed output_state {output.get('output_state')!r} resumed {output.get('resumed')!r} and session_id {output.get('session_id')!r}, "
            f"expected 'started', True and {live.session_id!r}: {output.get('reasons') or started.stderr.strip()[-300:]}"
        )
    live.timings["crash_first_turn_s"] = live.wait_until(
        f"a finished turn from the resumed {name}", lambda: live.has_finished_turn(live.session_id, before), END_TO_END_TEST_FIRST_TURN_TIMEOUT_S
    )
    check_end_to_end_test_claude_alive(live)


def check_end_to_end_test_claude_alive(live: EndToEndTestRun) -> str:
    pane = live.session_pane(live.settings.name)
    if pane is None or pane[1] != "claude":
        raise EndToEndTestStepFailed(
            f"tmux session {live.settings.name} should be running claude, but its pane runs {pane[1] if pane else 'nothing (no session)'}"
        )
    return pane[0]


def request_end_to_end_test_park(live: EndToEndTestRun, *, hand_off: bool, step: str) -> None:
    """Type the request, and wait until the agent has started its park helper."""
    verb = "Hand off" if hand_off else "Park"
    command = live.park_command(hand_off=hand_off)
    before = live.transcript_size()
    live.type_into_session(
        f"{verb} now. Run exactly this command, then end your turn; if it prints not_ready_to_park, wait 10 seconds and run it once more. Command: `{command}`"
    )
    helper = f"{live.settings.name}{PARK_SESSION_SUFFIX}"

    def has_helper_started() -> bool:
        if live.session_exists(helper):
            return True
        live.has_finished_turn(live.session_id, before)  # raises if the request's model call failed
        return False

    live.timings[f"{step}_helper_started_s"] = live.wait_until(
        f"park helper session {helper} (the agent didn't run named_agent_park, or it refused; see the trial session)",
        has_helper_started,
        END_TO_END_TEST_PARK_REQUEST_TIMEOUT_S,
    )


def check_end_to_end_test_park_log(live: EndToEndTestRun, offset: int) -> None:
    log = live.paths.park_log(live.settings.name)
    try:
        new = log.read_text(encoding="utf-8")[offset:]
    except OSError:
        new = ""
    failed = [line for line in new.splitlines() if "FAILED" in line]
    if failed:
        raise EndToEndTestStepFailed(f"the park log {log} shows a failure: {failed[0]}")


def park_log_size(live: EndToEndTestRun) -> int:
    try:
        return len(live.paths.park_log(live.settings.name).read_text(encoding="utf-8"))
    except OSError:
        return 0


def wait_for_end_to_end_test_restart(live: EndToEndTestRun, old_pid: int, what: str) -> float:
    """Wait for the old session to go and a new one to start; return the seconds taken."""
    name = live.settings.name
    ended = live.wait_until(
        f"the old {name} session to end before {what}",
        lambda: (pane := live.session_pane(name)) is None or pane[0] != old_pid,
        END_TO_END_TEST_SESSION_END_TIMEOUT_S,
    )
    started = live.wait_until(what, lambda: (pane := live.session_pane(name)) is not None and pane[0] != old_pid, END_TO_END_TEST_FIRST_TURN_TIMEOUT_S)
    return round(ended + started, 1)


def run_end_to_end_test_late_message(live: EndToEndTestRun, folder: Path) -> None:
    """Send NAME a message while its park is closing it; the hook must hold it until the daemon has started NAME again."""
    live.step = "late_message"
    start_end_to_end_test_daemon(live, folder)
    offset = park_log_size(live)
    request_end_to_end_test_park(live, hand_off=False, step=live.step)
    send_end_to_end_test_message(live, folder, "This message arrived while you were parking. It needs no action.")
    check_end_to_end_test_park_log(live, offset)


def run_end_to_end_test_park(live: EndToEndTestRun, step: str) -> None:
    live.step = step
    old_pid = check_end_to_end_test_claude_alive(live)
    offset = park_log_size(live)
    request_end_to_end_test_park(live, hand_off=False, step=step)
    name = live.settings.name
    # Ended means the parked session's pane is gone; a wrongful restart can replace it between two polls.
    live.timings[f"{step}_session_ended_s"] = live.wait_until(
        f"tmux session {name} to end", lambda: (pane := live.session_pane(name)) is None or pane[0] != old_pid, END_TO_END_TEST_SESSION_END_TIMEOUT_S
    )
    helper = f"{name}{PARK_SESSION_SUFFIX}"
    live.wait_until(f"park helper {helper} to finish", lambda: not live.session_exists(helper), END_TO_END_TEST_SESSION_END_TIMEOUT_S)
    live.clock.sleep(END_TO_END_TEST_STAYS_PARKED_S)
    if live.session_exists(name):
        raise EndToEndTestStepFailed(f"{name} started again after a clean park, with no message for it")
    check_end_to_end_test_park_log(live, offset)


def run_end_to_end_test_resume(live: EndToEndTestRun, folder: Path) -> None:
    """Send the parked NAME a message, as a program does; the wake hook and the wake daemon must start NAME and deliver it once."""
    live.step = "resume"
    send_end_to_end_test_message(live, folder, "This message woke you. It needs no action.")
    live.command(["tmux", "kill-session", "-t", f"={live.settings.name}{END_TO_END_TEST_DAEMON_SUFFIX}"])


def end_to_end_test_daemon_state_file(folder: Path) -> Path:
    return folder / "wake-daemon-state.json"


def end_to_end_test_daemon_log(folder: Path) -> Path:
    return folder / "wake-daemon.log"


def start_end_to_end_test_daemon(live: EndToEndTestRun, folder: Path) -> None:
    """Start the test's own named_agent_wake_daemon in a tmux session, and wait until it takes requests."""
    state_file, log = end_to_end_test_daemon_state_file(folder), end_to_end_test_daemon_log(folder)
    daemon = f"{live.settings.name}{END_TO_END_TEST_DAEMON_SUFFIX}"
    command = ["uv", "run", "--project", str(live.paths.checkout), "python", "-m", "nn.agent_systems.named_agents.named_agent_wake_daemon"]
    command += ["--config", str(live.settings.config), "--state-file", str(state_file)]
    started = live.command(["tmux", "new-session", "-d", "-s", daemon, f"exec {shlex.join(command)} >{shlex.quote(str(log))} 2>&1"])
    if started.returncode != 0:
        raise EndToEndTestStepFailed(f"tmux couldn't start session {daemon}: {started.stderr.strip()[-300:]}")

    def is_daemon_ready() -> bool:
        if (wake_requests_folder(state_file) / DAEMON_PID_FILE_NAME).exists():
            return True
        if not live.session_exists(daemon):
            raise EndToEndTestStepFailed(f"named_agent_wake_daemon ended at once: {read_end_to_end_test_log(log)}")
        return False

    live.wait_until("named_agent_wake_daemon to take requests", is_daemon_ready, END_TO_END_TEST_DAEMON_START_TIMEOUT_S)


def send_end_to_end_test_message(live: EndToEndTestRun, folder: Path, text: str) -> None:
    """Send NAME a message that must start a new session; check that the session gets it exactly once and finishes a turn."""
    name, log = live.settings.name, end_to_end_test_daemon_log(folder)
    requests = wake_requests_folder(end_to_end_test_daemon_state_file(folder))
    started = live.clock.now()
    sent = live.command(
        ["uv", "run", "--project", str(live.paths.checkout), "python", "-c", END_TO_END_TEST_SEND_CODE]
        # --never_keep: a kept message would go to a real agent, because only the test's config has NAME.
        + [str(live.settings.config), str(requests), str(live.paths.messages_folder()), "--never_keep"]
        + ["--from", END_TO_END_TEST_SENDER, "--to", name, text],
        timeout=SEND_COMMAND_TIMEOUT_S,
    )
    try:
        output = json.loads(sent.stdout)
    except json.JSONDecodeError:
        output = {}
    if output.get("output_state") != "sent":
        unknown = output.get("unknown") or {}
        problem = {**(output.get("refused") or {}), **unknown} or output.get("reasons") or sent.stderr.strip()[-300:]
        is_outage = unknown or output.get("claude_failed")  # an error with neither is the tool's own crash
        kind = EndToEndTestStepMalfunctioned if is_outage else EndToEndTestStepFailed
        raise kind(f"send_named_agent_message printed {output.get('output_state')!r}, expected 'sent': {problem}. Daemon: {read_end_to_end_test_log(log)}")
    live.timings[f"{live.step}_message_sent_s"] = round(live.clock.now() - started, 1)  # with the wait until NAME could receive it
    live.timings[f"{live.step}_first_turn_s"] = live.wait_until(
        f"a finished first turn from {name}, started by a message", live.has_new_session_finished_turn, END_TO_END_TEST_FIRST_TURN_TIMEOUT_S
    )
    file = output["message_file"]
    live.wait_until(f"the message in {name}'s transcript", lambda: live.count_received(file) > 0, END_TO_END_TEST_FIRST_TURN_TIMEOUT_S)
    live.clock.sleep(END_TO_END_TEST_STAYS_PARKED_S)  # time for a second copy to arrive
    received = live.count_received(file)
    if received != 1:
        raise EndToEndTestStepFailed(f"{name} got the message that started it {received} times, expected once; see session {live.session_id}")
    check_end_to_end_test_claude_alive(live)


def read_end_to_end_test_log(log: Path) -> str:
    try:
        return " ".join(log.read_text(encoding="utf-8").split())[-300:] or "it printed nothing"
    except OSError:
        return "it left no log"


def run_end_to_end_test_hand_off(live: EndToEndTestRun) -> None:
    live.step = "hand_off"
    old_pid = check_end_to_end_test_claude_alive(live)
    offset = park_log_size(live)
    request_end_to_end_test_park(live, hand_off=True, step="hand_off")
    name = live.settings.name
    live.timings["hand_off_new_session_s"] = wait_for_end_to_end_test_restart(live, old_pid, f"a new {name} session after the hand-off")
    live.timings["hand_off_first_turn_s"] = live.wait_until(
        f"a finished first turn from {name} after the hand-off", live.has_new_session_finished_turn, END_TO_END_TEST_FIRST_TURN_TIMEOUT_S
    )
    check_end_to_end_test_claude_alive(live)
    check_end_to_end_test_park_log(live, offset)


def teardown_end_to_end_test(live: EndToEndTestRun) -> list[str]:
    """Kill every session of the run whatever happened, so no orphaned claude session keeps spending; return any session that survived."""
    survivors = []
    for session in end_to_end_test_sessions(live.settings.name):
        try:
            live.run(["tmux", "kill-session", "-t", f"={session}"], capture_output=True, text=True, timeout=NAMED_AGENT_PARK_COMMAND_TIMEOUT_S)
            if (
                live.run(["tmux", "has-session", "-t", f"={session}"], capture_output=True, text=True, timeout=NAMED_AGENT_PARK_COMMAND_TIMEOUT_S).returncode
                == 0
            ):
                survivors.append(session)
        except (OSError, subprocess.TimeoutExpired):
            survivors.append(session)
    return survivors


# --- the run -----------------------------------------------------------------


@contextmanager
def hold_end_to_end_test_lock(paths: EndToEndTestPaths) -> Iterator[None]:
    paths.results_folder.mkdir(parents=True, exist_ok=True)
    with paths.lock().open("w", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise EndToEndTestBusy(f"another {END_TO_END_TEST_TOOL_NAME} run holds {paths.lock()}; let it finish") from error
        yield


def run_named_agent_lifecycle_end_to_end_test(settings: EndToEndTestSettings, paths: EndToEndTestPaths, run: Runner, clock: Clock, *, dry_run: bool) -> dict:
    """Run the suite and return the output object (also the results line). Raises EndToEndTestBusy if locked."""
    live = EndToEndTestRun(settings=settings, paths=paths, run=run, clock=clock)
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    output: dict = {
        "output_state": "error",
        "suite": END_TO_END_TEST_SUITE,
        "name": settings.name,
        "config": str(settings.config),
        "dry_run": dry_run,
        "started_at": started_at,
        "reasons": [],
        "warnings": [],
    }
    with hold_end_to_end_test_lock(paths):
        live.deadline = clock.now() + END_TO_END_TEST_RUN_TIMEOUT_S
        sessions_started = False
        try:
            planned = run_end_to_end_test_preflight(live, dry_run=dry_run)
            output["sha"] = live.sha
            if dry_run:
                output.update(output_state="pass", changed=True, planned_actions=planned)
                return output
            sessions_started = True
            with tempfile.TemporaryDirectory(prefix="nn-lifecycle-resume-") as folder:
                run_end_to_end_test_start(live)
                run_end_to_end_test_crash(live)
                run_end_to_end_test_late_message(live, Path(folder))
                run_end_to_end_test_park(live, "park")
                run_end_to_end_test_resume(live, Path(folder))
                run_end_to_end_test_hand_off(live)
                run_end_to_end_test_park(live, "final_park")
            output.update(output_state="pass")
        except EndToEndTestStepFailed as error:
            output.update(output_state="fail", failed_step=live.step, reasons=[str(error)])
        except EndToEndTestStepMalfunctioned as error:
            output.update(output_state="step_malfunctioned", failed_step=live.step, reasons=[str(error)])
        except EndToEndTestInputError as error:
            output.update(output_state="error", failed_step=live.step, reasons=[str(error)])
        finally:
            if sessions_started:
                survivors = teardown_end_to_end_test(live)
                if survivors:
                    output["warnings"].append(f"teardown couldn't kill tmux sessions {survivors}; kill them by hand: tmux kill-session -t =SESSION")
            output["timings"] = live.timings
            output["sha"] = live.sha
        return output


def record_end_to_end_test_result(output: dict, paths: EndToEndTestPaths, run: Runner) -> None:
    sha = output.get("sha", "")
    command = f"python -m nn.test_systems.{END_TO_END_TEST_TOOL_NAME} --config {output['config']}"
    details = (
        f"Park log: {paths.park_log(output['name'])}.\n"
        f"To run it again on the newest main, on ned-box:\nuv run --project ~/NN {command}\n"
        f"To test a commit that isn't merged, push it, and run in its worktree on ned-box:\nuv run {command} --sha $(git rev-parse HEAD)"
    )
    record_test_result(
        output,
        paths.results_folder,
        END_TO_END_TEST_SUITE,
        subject=f"end_to_end_test {END_TO_END_TEST_SUITE}, on {sha[:12] or 'an unknown SHA'}, at step {output.get('failed_step')},",
        details=details,
        next_run=(
            "The timer runs it again only after a merge that changes what it tests, or 7 days after the timer's own last run. "
            "If that is too late, run it again as soon as what was unavailable is back."
        ),
        sender=END_TO_END_TEST_SENDER,
        run=run,
    )


def build_named_agent_lifecycle_end_to_end_test_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=END_TO_END_TEST_TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.test_systems.{END_TO_END_TEST_TOOL_NAME}",
        description=(
            "Exit 0 if every lifecycle step passed (with --dry-run: if the preflight checks passed), 1 if a step failed, "
            "2 if it could not reach a verdict. Runs the named-agent lifecycle end_to_end_test against a trial agent on ned-box."
        ),
    )
    parser.add_argument(
        "--config", type=lambda a: Path(a).expanduser().absolute(), required=True, help="the test config, e.g. ~/.config/nn-agents/nn-agents__test.json"
    )
    parser.add_argument("--name", default="nn-lifecycle-trial", help="the trial agent's name; must end in -trial (default nn-lifecycle-trial)")
    parser.add_argument("--account", default="nn-claude", help="the trial agent's GitHub account (default nn-claude)")
    parser.add_argument(
        "--sha",
        help="the commit to test (default: origin/main). Run the command from a worktree at that commit, without --project ~/NN: the test's own code comes from where it runs, and must fit the tools",
    )
    parser.add_argument("--dry-run", action="store_true", help="run the preflight checks only; start nothing, send nothing, record nothing")
    return parser


def main(arguments: Sequence[str], paths: EndToEndTestPaths | None = None, run: Runner = subprocess.run, clock: Clock | None = None) -> int:
    paths = paths or EndToEndTestPaths()
    args = build_named_agent_lifecycle_end_to_end_test_parser().parse_args(arguments)
    settings = EndToEndTestSettings(name=args.name, account=args.account, config=args.config, sha=args.sha)
    try:
        output = run_named_agent_lifecycle_end_to_end_test(settings, paths, run, clock or Clock(), dry_run=args.dry_run)
    except EndToEndTestBusy as error:
        busy = {"output_state": "busy", "suite": END_TO_END_TEST_SUITE, "changed": False, "reasons": [str(error)]}
        return print_tool_output(END_TO_END_TEST_TOOL_NAME, busy, END_TO_END_TEST_EXIT_CODES)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        reason = f"unexpected {type(error).__name__}: {error}. Check tmux ls for sessions named {args.name} or {args.name}-SOMETHING and kill any left running"
        output = {
            "output_state": "error",
            "suite": END_TO_END_TEST_SUITE,
            "name": args.name,
            "config": str(args.config),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "changed": None,
            "reasons": [reason],
            "warnings": [],
        }
    if not args.dry_run:  # a crash is recorded too, so a timer run never fails silently
        try:
            record_end_to_end_test_result(output, paths, run)
        except Exception as error:  # noqa: BLE001 - recording must never hide the verdict already reached
            output["warnings"].append(f"couldn't record the result under {paths.results_folder}: {error}")
    return print_tool_output(END_TO_END_TEST_TOOL_NAME, output, END_TO_END_TEST_EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(
        f"{END_TO_END_TEST_TOOL_NAME}: run it as a package: uv run --project ~/NN python -m nn.test_systems.{END_TO_END_TEST_TOOL_NAME} --config CONFIG\n"
    )
    sys.exit(2)
