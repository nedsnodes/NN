"""Find what a restart of ned-box would interrupt now. Each finding is a blocker with a kind, and without any blocker there is a pause.

ned_box_restart__runbook, "Before the Restart", has the same checks for a restart by hand.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_message_wake_hook import has_open_socket
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.transcript_read__common import EventKind, list_record_events, read_records
from nn.operations.maintenance.leftover_processes_stop.ned_box_processes import Process

ALWAYS_RUNNING = {"nn-named-agent-wake-daemon.service", "nn-doc-change-watcher.service"}
OWN_UNIT = "nn-ned-box-restart-in-a-pause.service"
USER_WRITES_FOR = timedelta(minutes=30)
HOUR_START_MINUTES = 10  # the backup and most hourly jobs start then
COMMAND_TIMEOUT_S = 30
AGENT_START_MODULE = "nn.agent_systems.named_agents.named_agent_start"
SHELLS = {"bash", "sh", "zsh", "dash", "fish"}
UPDATERS = {"apt", "apt-get", "dpkg", "unattended-upgrade"}
SNAPSHOT_PROGRAMS = {"timeshift", "btrbk"}
MAC_FETCH_START = ("tar", "--warning=no-file-ignored")  # how ned_box_records_fetch starts it
LIST_INHIBITORS = ("busctl", "--json=short", "call", "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "ListInhibitors")

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class Blocker:
    kind: str
    what: str


@dataclass(frozen=True)
class PausePaths:
    home: Path = field(default_factory=Path.home)

    @property
    def sessions(self) -> Path:
        return self.home / ".claude/sessions"

    @property
    def agents(self) -> Path:
        return self.home / ".local/state/nn-agents"

    @property
    def transcripts(self) -> Path:
        return self.home / ".claude/projects"


def name_program(process: Process) -> str:
    """The file name of the program, or of the script that an interpreter runs. A login shell's name starts with a hyphen."""
    first = process.argv[0].split(" ")[0].rpartition("/")[2].lstrip("-")
    if first.startswith(("python", "perl")):
        script = next((word for word in process.argv[1:] if not word.startswith("-")), "")
        return script.rpartition("/")[2] or first
    return first


@dataclass
class PauseLook:
    paths: PausePaths
    run: Runner
    now: datetime
    processes: list[Process]
    gate_uid: int | None  # of the merge gate's Unix user

    def find_blockers(self) -> list[Blocker]:
        """A part that can't be looked at blocks too: it may hide work."""
        found: list[Blocker] = []
        for part in (
            self.find_hour_start,
            self.find_working_sessions,
            self.find_starting_and_parking_agents,
            self.find_user_words,
            self.find_merge_gate_work,
            self.find_working_programs,
            self.find_ssh_work,
            self.find_jobs,
            self.find_containers,
            self.find_holds,
        ):
            try:
                found += part()
            except Exception as error:  # noqa: BLE001
                found.append(Blocker("unknown", f"{part.__name__.removeprefix('find_')}: {type(error).__name__}: {str(error)[:200]}"))
        return found

    def find_hour_start(self) -> Iterator[Blocker]:
        if self.now.minute < HOUR_START_MINUTES:
            yield Blocker("hour_start", f"the first {HOUR_START_MINUTES} minutes of the hour")

    def find_working_sessions(self) -> Iterator[Blocker]:
        for session in self._open_sessions:
            agent, status = self._find_agent(session), session.get("status")
            if agent is None:
                yield Blocker("session_of_no_agent", f"{session.get('name')} ({status})")
            elif status != "idle":
                yield Blocker(f"session_{status}", agent)

    def find_starting_and_parking_agents(self) -> Iterator[Blocker]:
        """NAME-park closes an agent right now. NAME-quiet-park and NAME-automatic-park only wait until it is quiet."""
        answering = {self._find_agent(session) for session in self._open_sessions}
        for name in self._run("tmux", "list-sessions", "-F", "#{session_name}").splitlines():
            if name in self._agents and name not in answering:
                yield Blocker("agent_starts", name)
            if name.endswith("-park") and not name.endswith(("-quiet-park", "-automatic-park")):
                yield Blocker("agent_parks", name)

    def find_user_words(self) -> Iterator[Blocker]:
        """The user wrote to an open session a short while ago, so may be reading its answer or writing the next message. In sessions that have
        ended, such as those of trials, programs often typed what counts as the user's. The session before a hand-off counts too."""
        since = self.now - USER_WRITES_FOR
        for session in self._open_sessions:
            files = [find_session_transcript(session_id, self.paths.transcripts) for session_id in self._list_recent_session_ids(session, since)]
            times = [
                when
                for file in files
                if file and file.stat().st_mtime >= since.timestamp()
                for _, when, record in read_records(file, since, self.now + timedelta(minutes=1))
                if any(event.kind is EventKind.USER and event.text.strip() for event in list_record_events(record))
            ]
            if times:
                yield Blocker("user_writes", f"{self._find_agent(session) or session.get('name')} at {max(times).isoformat(timespec='minutes')}")

    def _list_recent_session_ids(self, session: dict[str, Any], since: datetime) -> list[str]:
        """The open session, and those of the same agent that ended since then. A crashed one has no end, only a successor that names it.

        After a /clear, the open session has an ID that isn't in the list, and the newest one there is the talk before it."""
        ids = {session["sessionId"]}
        session_list = self.paths.agents / str(self._find_agent(session)) / "session_list.jsonl"
        events = [json.loads(line) for line in session_list.read_text(encoding="utf-8").splitlines()] if session_list.is_file() else []
        for event in events:
            if event is events[-1] or datetime.fromisoformat(event["at"]) >= since:
                ids |= {event.get("session_id"), event.get("previous_session_id")} - {None}
        return sorted(ids)

    def find_merge_gate_work(self) -> Iterator[Blocker]:
        names = Counter(name_program(process) for process in self.processes if process.uid == self.gate_uid)
        if names:
            yield Blocker("merge_gate", ", ".join(f"{count} {name}" for name, count in names.most_common(5)))

    def find_working_programs(self) -> Iterator[Blocker]:
        found = Counter(kind for process in self.processes if process.uid != self.gate_uid and (kind := self._name_work(process)))
        for (kind, what), count in sorted(found.items()):
            yield Blocker(kind, f"{count} {what}")

    def _name_work(self, process: Process) -> tuple[str, str] | None:
        name, options = name_program(process), process.argv[1:]
        if AGENT_START_MODULE in options:  # before the agent has a tmux session
            return "agent_starts", "named_agent_start"
        if name in UPDATERS:
            return "update", name
        if name in SNAPSHOT_PROGRAMS:
            return "snapshot", name
        if process.argv[:2] == MAC_FETCH_START:
            return "mac_fetch", "tar"
        if name == "pytest" or ("-m" in options and "pytest" in options):
            return "test_run", "pytest"
        if name == "claude" and "-p" in options:
            return "model_run", "claude -p"
        if name == "agy" and {"-p", "--print"} & set(options):
            return "model_run", "agy -p"
        if "/remote/ccd-cli/" in process.argv[0]:
            return "user_session", "Claude desktop app"
        if name == "codex":
            if "exec" in options:
                return "model_run", "codex exec"
            return ("codex_server", "codex app-server") if "app-server" in options else ("user_session", "codex")
        return None

    def find_ssh_work(self) -> Iterator[Blocker]:
        """What runs in the user's shells, or was started by a command over ssh. A terminal that only shows an agent's session may end."""
        for connection in self.processes:
            if not connection.argv[0].startswith("sshd-session:") or "@" not in connection.argv[0]:
                continue
            for shell in self._children.get(connection.pid, []):
                names = {name_program(process) for process in self._list_tree(shell)} - SHELLS
                if names - {"tmux"}:
                    yield Blocker("ssh_command" if "@notty" in connection.argv[0] else "user_shell", ", ".join(sorted(names))[:200])

    def find_jobs(self) -> Iterator[Blocker]:
        command = ("systemctl", "--user", "list-units", "--type=service,scope", "--state=running,activating", "--output=json")
        for unit in json.loads(self._run(*command)):
            name = unit["unit"]
            if name.startswith("nn-") and name not in ALWAYS_RUNNING | {OWN_UNIT}:
                yield Blocker("nn_job", name)
            elif unit["description"].startswith("[systemd-run]"):
                yield Blocker("one_time_job", name)

    def find_containers(self) -> Iterator[Blocker]:
        for name in self._run("docker", "ps", "--format", "{{.Names}}").split():
            yield Blocker("container", name)

    def find_holds(self) -> Iterator[Blocker]:
        """What systemd-inhibit --what=shutdown holds. One of mode delay, such as Ubuntu's own updater has, only puts a shutdown off by seconds."""
        for what, who, why, mode, *_ in json.loads(self._run(*LIST_INHIBITORS))["data"][0]:
            if mode == "block" and "shutdown" in what.split(":"):
                yield Blocker("hold", f"{who}: {why}"[:200])

    @cached_property
    def _agents(self) -> dict[str, Any]:
        return read_nn_agents_config(nn_agents_config_path(self.paths.home))["agents"]

    def _find_agent(self, session: dict[str, Any]) -> str | None:
        """The named agent whose session it is. /branch and /rename change the name, and keep the old ones in formerNames."""
        former = [str(name.get("name")) for name in session.get("formerNames") or []]
        names = [str(session.get("name")), str(session.get("tmux")).partition(":")[0], *former]
        return next((name for name in names if name in self._agents), None)

    @cached_property
    def _open_sessions(self) -> list[dict[str, Any]]:
        """The files of sessions that ended without closing stay behind, so only one whose socket answers counts. claude -p has no socket:
        find_working_programs sees it."""
        sessions = []
        for file in sorted(self.paths.sessions.glob("*.json")):
            try:
                session = json.loads(file.read_text(encoding="utf-8"))
            except (FileNotFoundError, ValueError):
                continue  # it ended just now, or is being written
            if has_open_socket(session):
                sessions.append(session)
        return sessions

    @cached_property
    def _children(self) -> dict[int, list[Process]]:
        children: dict[int, list[Process]] = {}
        for process in self.processes:
            children.setdefault(process.parent, []).append(process)
        return children

    def _list_tree(self, top: Process) -> list[Process]:
        return [top, *(below for child in self._children.get(top.pid, []) for below in self._list_tree(child))]

    def _run(self, *command: str) -> Any:
        done = self.run(list(command), capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S, check=False)
        if done.returncode != 0:
            raise RuntimeError(f"{' '.join(command[:3])} failed (exit {done.returncode}): {done.stderr.strip()[-150:]}")
        return done.stdout


if __name__ == "__main__":
    print("ned_box_restart_in_a_pause: Run the package instead: uv run python -m nn.operations.maintenance.ned_box_restart_in_a_pause", file=sys.stderr)
    sys.exit(2)
