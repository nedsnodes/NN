"""Start a parked named agent on this machine when a message arrives for it.

An agent's SendMessage to a parked agent waits in named_agent_message_wake_hook, which asks for the start with a request
file. This daemon looks for request files about every second. It starts one agent at a time, by running named_agent_start
as a process of its own. If an error stops the start, it says so in a reply file and keeps nothing pending: the sender
decides whether to send again.

It starts nothing while the agent runs, or while named_agent_park ends its session (tmux session NAME-park exists).

It reads the agents in nn-agents.json when it starts, and again within about a minute of a change. If it can't use the
changed file, it keeps the agents it has and alerts a manager. When its own code changed, it starts afresh in the same
process, once no request is waiting and nn-agents.json can be used (daemon_loop__common). The state file and the lock file beside it only keep a second
daemon from serving the same requests: what the state file holds is never read.

Stdout has one JSON object per line for each event: kind "woke", "wake_refused" or "error". The daemon runs until it is
stopped: exit 130 on Ctrl-C, or 2 on an error, which also alerts a manager unless the config was the problem.
That alert reaches only a manager that is already running, because nothing but this daemon starts a parked one.

Run via:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_wake_daemon
"""

from __future__ import annotations

import argparse
import fcntl
import json
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn, TextIO

from nn.agent_systems.named_agents.named_agent_message_wake_hook import DAEMON_PID_FILE_NAME, PARK_SESSION_SUFFIX, wake_requests_folder
from nn.agent_systems.named_agents.named_agent_start_inputs import (
    NAMED_AGENT_START_COMMAND,
    NAMED_AGENT_START_MODULE,
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    check_named_agent_start_argument,
)
from nn.agent_systems.named_agents.named_agent_wake_requests import WakeRequest, open_wake_requests_folder, read_wake_requests, refuse_wake_request
from nn.agent_systems.named_agents.send_named_agent_alert import start_named_agent_alert
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.daemon_loop__common import LoadedCode, read_file_time, replace_this_program, tell_systemd_alive, with_sign_of_life
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config

TOOL_NAME = "named_agent_wake_daemon"
DAEMON_ALERT_SENDER = "named_agent_wake_daemon"
DEFAULT_NN_AGENTS_CONFIG_PATH = nn_agents_config_path()
DEFAULT_WAKE_DAEMON_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "named_agent_wake_daemon_state.json"
WAKE_REQUESTS_INTERVAL_S = 1.0
CONFIG_LOOK_INTERVAL_S = 60.0
TMUX_TIMEOUT_S = 15
NAMED_AGENT_START_SUBPROCESS_TIMEOUT_S = 180

CommandRunner = Callable[..., subprocess.CompletedProcess]
# (name, github_account) -> the tmux command it ran; raises NamedAgentAlreadyRunningError or NamedAgentStartError.
NamedAgentStarter = Callable[[str, str], list[str]]


class NamedAgentWakeDaemonError(Exception):
    """The config, the state file, the wake-requests folder or tmux can't be used."""


def _one_line(message: object) -> str:
    return " ".join(str(message).split())


def load_named_agent_wake_daemon_config(path: Path) -> dict[str, str]:
    """Each agent's GitHub account, by the agent's name, from nn-agents.json."""
    try:
        agents = {
            check_named_agent_start_argument(name): check_named_agent_start_argument(spec["github_account"])
            for name, spec in read_nn_agents_config(path)["agents"].items()
        }
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise NamedAgentWakeDaemonError(f"Can't use config file {path}: {type(exc).__name__}: {exc}") from exc
    if not agents:
        raise NamedAgentWakeDaemonError(f"Can't use config file {path}: it lists no agents")
    return agents


class WatchedConfig:
    """The agents in nn-agents.json, read again when the file changes. One that can't be used changes nothing, and is told once."""

    def __init__(self, agents: dict[str, str], path: Path | None, wall_time: Callable[[], float]) -> None:
        """agents is what path holds now. Without path, they stay as they are."""
        self.agents = agents
        self._path = path
        self._wall_time = wall_time
        self._last_look = wall_time()
        self._file_time = read_file_time(path) if path else None
        self.is_usable = True

    def look(self) -> str | None:
        """Read the file if it changed. Returns what is wrong with it, only at the look that finds it. Looks at most once in CONFIG_LOOK_INTERVAL_S."""
        if self._path is None or self._wall_time() - self._last_look < CONFIG_LOOK_INTERVAL_S:
            return None
        self._last_look = self._wall_time()
        file_time = read_file_time(self._path)
        if file_time == self._file_time:
            return None
        self._file_time = file_time
        try:
            self.agents = load_named_agent_wake_daemon_config(self._path)
        except NamedAgentWakeDaemonError as error:
            self.is_usable = False
            return _one_line(error)
        self.is_usable = True
        return None


def alert_config_unusable(problem: str, agents: dict[str, str], state_file: Path, log: Callable[[str], None], run: CommandRunner) -> None:
    """The alert finds its recipients in a config, so it gets one with the agents that the daemon still knows."""
    alert_config = state_file.with_name(f"{state_file.stem}_alert_agents.json")
    try:
        write_file_atomically(alert_config, json.dumps({"agents": {name: {"github_account": account} for name, account in agents.items()}}), 0o600)
    except OSError as error:
        log(f"can't write {alert_config}, so no manager is told: {error}")
        return
    text = f"{TOOL_NAME} goes on with the agents it already knew, because it can't use the changed config. Correct the file: it is then read within about a minute. {problem}"
    start_named_agent_alert(DAEMON_ALERT_SENDER, text, alert_config, log, run=run)


def _tmux_session_exists(session_name: str, run: CommandRunner) -> bool:
    try:
        proc = run(["tmux", "has-session", "-t", f"={session_name}"], capture_output=True, text=True, check=False, timeout=TMUX_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NamedAgentWakeDaemonError(f"tmux has-session failed for {session_name!r}: {type(exc).__name__}: {exc}") from exc
    return proc.returncode == 0


def start_named_agent_in_fresh_process(name: str, github_account: str, *, run: CommandRunner = subprocess.run, python: str = sys.executable) -> list[str]:
    """Run named_agent_start as its own process and return its tmux command.

    A fresh process imports the code on disk now, so each wake uses main's current named_agent_start. Importing it
    into the daemon would keep the code from the daemon's own start until the daemon restarts: a merged start-path
    change (such as an agent's GitHub App preparation) would then be skipped without any error.
    """
    command = [python, "-m", NAMED_AGENT_START_MODULE, name, github_account]
    try:
        done = run(command, capture_output=True, text=True, timeout=NAMED_AGENT_START_SUBPROCESS_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NamedAgentStartError(f"couldn't run named_agent_start for {name}: {type(exc).__name__}: {exc}") from exc
    try:
        output = json.loads(done.stdout)
        state = output["output_state"]
    except (json.JSONDecodeError, TypeError, KeyError):
        detail = (done.stderr or "").strip().splitlines()[-1:] or ["no stderr"]
        raise NamedAgentStartError(f"named_agent_start for {name} exited {done.returncode} without its JSON output ({detail[0]})") from None
    reasons = "; ".join(str(reason) for reason in output.get("reasons") or []) or f"named_agent_start exited {done.returncode}"
    if state == "already_running":
        raise NamedAgentAlreadyRunningError(reasons)
    if state != "started":
        raise NamedAgentStartError(reasons)
    for warning in output.get("warnings") or []:
        print(f"{TOOL_NAME}: named_agent_start warned: {_one_line(warning)}", file=sys.stderr)
    return list(output.get("tmux_command") or [])


def _lock_state_file(state_file: Path) -> TextIO:
    """The open lock file, which holds the lock until it is closed. Also checks that the state file can be written."""
    lock_path = state_file.with_suffix(state_file.suffix + ".lock")
    lock = None
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = lock_path.open("w", encoding="utf-8")
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        state_file.open("a", encoding="utf-8").close()
    except OSError as exc:
        if lock is not None:
            lock.close()
        problem = f"another {TOOL_NAME} holds {lock_path}" if isinstance(exc, BlockingIOError) else f"can't write {state_file} or its lock file: {exc}"
        raise NamedAgentWakeDaemonError(problem) from exc
    return lock


def run_named_agent_wake_daemon(
    *,
    config: dict[str, str],
    config_file: Path | None = None,
    start: NamedAgentStarter | None = None,
    run: CommandRunner = subprocess.run,
    state_file: Path,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    sleep: Callable[[float], None] = time.sleep,
    wall_time: Callable[[], float] = time.time,
    tell_alive: Callable[[], None] = tell_systemd_alive,
    loaded_code: LoadedCode | None = None,
    replace: Callable[[str], NoReturn] = replace_this_program,
) -> NoReturn:
    """Serve wake requests until something stops it. config is what load_named_agent_wake_daemon_config read from config_file, which is read again when it changes."""
    watched = WatchedConfig(config, config_file, wall_time)
    run = with_sign_of_life(run, tell_alive)
    loaded_code = loaded_code or LoadedCode()

    def log(message: str) -> None:
        print(f"{TOOL_NAME}: {_one_line(message)}", file=err, flush=True)

    def emit(kind: str, output_state: str, request: WakeRequest, **details: Any) -> None:
        event = {"kind": kind, "output_state": output_state, "agent": request.name, "trigger": f"message from {request.sender}", **details}
        event["timestamp_utc"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(json.dumps(event, ensure_ascii=False), file=out, flush=True)

    def refuse(request: WakeRequest, reason: str, explanation: str) -> None:
        refuse_wake_request(request, f"{request.name} couldn't be started: {explanation}")
        log(f"refused to start {request.name} for a message from {request.sender}: {explanation}")
        emit("wake_refused", "refused", request, reason=reason)

    started_for: set[Path] = set()  # the request files that are still there after their agent was started

    def serve(request: WakeRequest) -> None:
        """Start the request's agent, or refuse. Do nothing while the agent is parking or starting: its hook sees that end."""
        name = request.name
        account = watched.agents.get(name)
        if account is None:
            refuse(
                request,
                "unknown_agent",
                "it isn't in the nn-agents.json that the daemon last read. If it was added less than 2 minutes ago, send again then. Otherwise tell agent_systems_manager.",
            )
            return
        try:
            # NAME-park first: until its helper ends NAME, NAME's session is still live.
            if _tmux_session_exists(f"{name}{PARK_SESSION_SUFFIX}", run) or _tmux_session_exists(name, run):
                return
        except NamedAgentWakeDaemonError as exc:
            refuse(request, "tmux_failed", f"{_one_line(exc).rstrip('.')}. Tell agent_systems_manager.")
            return
        if request.file in started_for:
            command = f"{NAMED_AGENT_START_COMMAND} {name} {account}"
            refuse(request, "session_ended", f"its new session ended at once. Tell agent_systems_manager; to see why, run: {command}")
            return
        if not request.file.exists():
            return  # withdrawn, for example while an earlier start ran
        try:
            tmux_command = start(name, account) if start else start_named_agent_in_fresh_process(name, account, run=run)
        except NamedAgentAlreadyRunningError:
            return
        except NamedAgentStartError as exc:
            refuse(request, "start_failed", f"{_one_line(exc).rstrip('.')}. Tell agent_systems_manager.")
            return
        started_for.add(request.file)
        emit("woke", "ok", request, github_account=account, changed=True, tmux_command=tmux_command)

    def serve_all() -> bool:
        """Whether no request is left waiting."""
        requests = read_wake_requests(requests_folder, wall_time())
        started_for.intersection_update({request.file for request in requests})
        for request in requests:
            if not request.reply_file.exists():  # else refused; its hook hasn't read the reply yet
                serve(request)
        return not requests

    def look_for_changes(nothing_waits: bool) -> None:
        if problem := watched.look():
            log(problem)
            alert_config_unusable(problem, watched.agents, state_file, log, run)
        # started_for is lost in a fresh start, and a daemon that can't read its config would stay stopped.
        if loaded_code.is_new_code_ready() and nothing_waits and watched.is_usable:
            replace(TOOL_NAME)  # from inside the loop, so that the daemon's pid file, which stays right, isn't deleted

    requests_folder = wake_requests_folder(state_file)
    with _lock_state_file(state_file):
        try:
            open_wake_requests_folder(requests_folder)  # after the lock, so its pid is this daemon's
        except OSError as exc:
            raise NamedAgentWakeDaemonError(f"can't write the folder for wake requests {requests_folder}: {exc}") from exc
        try:
            while True:
                tell_alive()
                nothing_waits = False
                try:
                    nothing_waits = serve_all()
                except OSError as exc:  # the folder can't be read or written just now; the next look tries again
                    log(f"can't use {requests_folder}: {exc}")
                look_for_changes(nothing_waits)
                sleep(WAKE_REQUESTS_INTERVAL_S)
        finally:
            (requests_folder / DAEMON_PID_FILE_NAME).unlink(missing_ok=True)


def build_named_agent_wake_daemon_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        allow_abbrev=False,
        description="Start parked named agents on this machine when messages arrive for them. "
        "Runs until it is stopped: exit 2 if the config or a file it needs can't be used, 130 on Ctrl-C.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_NN_AGENTS_CONFIG_PATH,
        help=f"the nn-agents.json that lists the agents (default: {DEFAULT_NN_AGENTS_CONFIG_PATH})",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_WAKE_DAEMON_STATE_PATH,
        help=f"keeps a second daemon with the same file from running; the wake requests are in a folder beside it (default: {DEFAULT_WAKE_DAEMON_STATE_PATH})",
    )
    return parser


def run_named_agent_wake_daemon_cli(
    argv: Sequence[str] | None = None,
    *,
    run: CommandRunner = subprocess.run,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    args = build_named_agent_wake_daemon_parser().parse_args(argv)

    def log(message: str) -> None:
        print(f"{TOOL_NAME}: {_one_line(message)}", file=err, flush=True)

    config = None
    try:
        config = load_named_agent_wake_daemon_config(args.config)
        run_named_agent_wake_daemon(config=config, config_file=args.config, run=run, state_file=args.state_file, out=out, err=err)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        problem = _one_line(exc if isinstance(exc, NamedAgentWakeDaemonError) else f"unexpected {type(exc).__name__}: {exc}")
        log(problem)
        print(json.dumps({"kind": "error", "output_state": "error", "reasons": [problem]}, ensure_ascii=False), file=out, flush=True)
        if config is not None:
            start_named_agent_alert(DAEMON_ALERT_SENDER, f"{TOOL_NAME} stopped: {problem}", args.config, log, run=run)
        return 2


if __name__ == "__main__":
    sys.exit(run_named_agent_wake_daemon_cli())
