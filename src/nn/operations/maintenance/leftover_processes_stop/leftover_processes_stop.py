"""Stop programs on ned-box that were left running for nothing, and report others that a person should look at.

Only an exact rule stops a program: a Claude app session unused for 3 days with what it started; an orphaned Google Docs
server or watcher; gvfsd-http grown over 300 MB; an orphaned test or NN tool that is a day old. Each gets SIGTERM, never
SIGKILL. Everything else that looks wrong is only reported. maintenance__contract, section 13, has the rules.

Without --apply it stops, sends and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.operations.maintenance.leftover_processes_stop.ned_box_processes import NedBoxProcesses, Process, send_stop_signal

_TOOL_NAME = "leftover_processes_stop"
SENDER = "leftover-processes-stop"
RECIPIENT = "maintenance_manager"
SESSION_UNUSED_FOR = timedelta(days=3)
GDOCS_HELPER_MIN_AGE = timedelta(hours=1)
NN_LEFTOVER_MIN_AGE = timedelta(hours=24)
GVFSD_HTTP = "/usr/libexec/gvfsd-http"
GVFSD_HTTP_MAX_MB = 300
LARGE_MB = 500
LARGE_MIN_AGE = timedelta(days=3)
COPIES_MIN_AGE = timedelta(days=1)
MAX_EXTRA_COPIES = 5
MAX_STOPS = 40  # a run; an idle session and what it started are never split
SWAP_MAX_PERCENT = 50
STOP_WAIT_S = 20

SHELLS = {"bash", "sh"}
CONTAINERS = {"docker", "dockerd", "containerd", "podman"}  # and containerd-shim-*
DATABASES = {"postgres", "mysqld", "mariadbd", "mongod", "redis-server"}
EDITORS = {"gnome-text-editor", "gedit", "code", "cursor", "vim", "vi", "nvim", "nano", "emacs", "soffice.bin"}
SYSTEM = {"tmux", "sshd", "sshd-session", "systemd"}
APP_SESSION = "claude-app-session"
SESSIONS = {"claude", "codex", APP_SESSION}
_SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

Runner = Callable[..., subprocess.CompletedProcess]


class ProcessReader(Protocol):
    own_uid: int
    own_pid: int

    def list(self) -> list[Process]: ...
    def swap_percent(self) -> float: ...


@dataclass
class LeftoverPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def claude(self) -> Path:
        return self.home / ".claude"

    @property
    def app_sessions_program(self) -> str:
        return f"{self.claude}/remote/ccd-cli/"

    @property
    def _state(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager"

    @property
    def log(self) -> Path:
        return self._state / "leftover-processes-stop.jsonl"

    @property
    def reported_file(self) -> Path:
        return self._state / "leftover-processes-reported.json"


def _first_word(argv0: str) -> str:
    """The program's file name. Some programs replace their command line with a title, such as "postgres: writer" or "-bash"."""
    return "".join(argv0.split()[:1]).strip("-:").rpartition("/")[2]


@dataclass(frozen=True)
class PythonTarget:
    """What a python command runs: a module or a script, by its name without folders, and the arguments that it gets."""

    name: str
    is_module: bool
    arguments: tuple[str, ...]


def find_python_target(argv: tuple[str, ...]) -> PythonTarget | None:
    """None if argv isn't python's, or if python runs code from -c or its input."""
    if not is_python(_first_word(argv[0])):
        return None
    rest = list(argv[1:])
    while rest:
        argument = rest.pop(0)
        if argument == "-":
            return None
        if not argument.startswith("-"):
            return PythonTarget(argument.rpartition("/")[2], False, tuple(rest))
        elif not argument.startswith("--") and (option := re.search(r"[cmWX]", argument)):  # these four take a value, here or next
            value = argument[option.end() :] or (rest.pop(0) if rest else "")
            if option[0] == "c":
                return None
            if option[0] == "m":
                return PythonTarget(value, True, tuple(rest))
    return None


def name_program(process: Process, paths: LeftoverPaths) -> str:
    """A short name: for python and node, the script or module they run."""
    if process.argv[0].startswith(paths.app_sessions_program):
        return APP_SESSION
    if target := find_python_target(process.argv):
        return target.name
    name = _first_word(process.argv[0])
    if name == "node":
        arguments = list(process.argv[1:])
        while arguments:
            argument = arguments.pop(0)
            if argument in ("-e", "--eval", "-p", "--print", "-pe", "-") or argument.startswith(("--eval=", "--print=")):
                break
            if argument in ("-r", "--require", "--import", "-C", "--conditions", "--loader", "--experimental-loader"):
                arguments = arguments[1:]
            elif not argument.startswith("-"):
                return argument.rpartition("/")[2]
    return name


def is_python(name: str) -> bool:
    return re.fullmatch(r"python[\d.]*", name) is not None


class ProcessTable:
    """One reading of all processes, with the questions the rules ask about them."""

    def __init__(self, processes: list[Process], own_uid: int, own_pid: int, paths: LeftoverPaths) -> None:
        self.paths = paths
        self.own_uid = own_uid
        self.by_pid = {process.pid: process for process in processes}
        self.programs = {process.pid: name_program(process, paths) for process in processes}
        self.children: dict[int, list[Process]] = defaultdict(list)
        for process in processes:
            self.children[process.parent].append(process)
        self.own_line = {own_pid, *(process.pid for process in self.list_ancestors(own_pid))}

    def list_ancestors(self, pid: int) -> list[Process]:
        found: list[Process] = []
        process = self.by_pid.get(pid)
        while process and (process := self.by_pid.get(process.parent)) and process not in found:
            found.append(process)
        return found

    def program(self, process: Process) -> str:
        return self.programs[process.pid]

    def is_kept(self, process: Process) -> bool:
        """Never stopped, whatever started it."""
        target = find_python_target(process.argv)
        runs_agents = target is not None and target.is_module and f"{target.name}.".startswith("nn.agent_systems.named_agents.")
        return runs_agents or process.pid in self.own_line or self.program(process) in SYSTEM or self.is_kept_and_reported(process)

    def is_kept_and_reported(self, process: Process) -> bool:
        program = self.program(process)
        named_agent = program in ("claude", APP_SESSION) and any(argument == "--name" or argument.startswith("--name=") for argument in process.argv)
        return named_agent or program in CONTAINERS | DATABASES | EDITORS or program.startswith("containerd-shim")

    def is_left_alone(self, process: Process) -> bool:
        """Kept, another user's, or a session that someone may be using."""
        return self.is_kept(process) or process.uid != self.own_uid or self.program(process) in SESSIONS

    def has_left_alone_below(self, process: Process) -> bool:
        """Then this one is left alone too, since sudo or timeout would pass the signal on."""
        below = [process]
        for parent in below:
            below += [child for child in self.children[parent.pid] if child not in below]
        return any(self.is_left_alone(child) for child in below[1:])

    def is_orphaned(self, process: Process) -> bool:
        for parent in self.list_ancestors(process.pid):
            wrapper = _first_word(parent.argv[0])
            if parent.pid == 1 or (wrapper == "systemd" and "--user" in parent.argv):
                return process.unit == "fleet-tmux.service" or re.fullmatch(r"session-c?\d+\.scope", process.unit) is not None
            if not (wrapper in SHELLS or wrapper == "uv" or is_python(wrapper)):
                return False
            process = parent
        return False

    def find_session(self, process: Process) -> int | None:
        return next((parent.pid for parent in self.list_ancestors(process.pid) if self.program(parent) in SESSIONS), None)


@dataclass
class Findings:
    due: list[tuple[str, Process]] = field(default_factory=list)  # rule and process; a session comes before what it started
    started_by: dict[int, int] = field(default_factory=dict)  # PID to the PID of the session being stopped that started it
    reports: list[tuple[str, Process]] = field(default_factory=list)  # kind and process
    reasons: list[str] = field(default_factory=list)  # what couldn't be read


def raise_error(error: OSError) -> None:
    raise error


def list_transcripts(session_id: str, paths: LeftoverPaths) -> list[Path]:
    """The session's transcript and its subagents', at any depth. A folder that can't be read is an error, since it may hold a newer one."""
    found = []
    for project in (paths.claude / "projects").iterdir():
        transcript = project / f"{session_id}.jsonl"
        try:
            transcript.stat()
        except (FileNotFoundError, NotADirectoryError) as _:
            continue
        found.append(transcript)
        subagents = project / session_id / "subagents"
        try:
            subagents.stat()
        except (FileNotFoundError, NotADirectoryError) as _:
            continue
        for folder, _folders, files in os.walk(subagents, onerror=raise_error):
            found += [Path(folder) / name for name in files if name.endswith(".jsonl")]
    return found


def is_session_unused(process: Process, paths: LeftoverPaths, now: datetime) -> bool | None:
    """Whether nobody used the app session for SESSION_UNUSED_FOR; None if its transcript can't be matched for sure.

    Raises OSError if a file or folder that is there can't be read."""
    try:
        session = json.loads((paths.claude / "sessions" / f"{process.pid}.json").read_text(encoding="utf-8"))
        if session["entrypoint"] != "claude-desktop" or str(session["procStart"]) != process.start or not _SESSION_ID.fullmatch(session["sessionId"]):
            return None
        transcripts = list_transcripts(session["sessionId"], paths)
        if not transcripts:
            return None
        last_used = max(transcript.stat().st_mtime for transcript in transcripts)
    except (FileNotFoundError, ValueError, KeyError, TypeError) as _:
        return None
    return now - datetime.fromtimestamp(last_used, UTC) >= SESSION_UNUSED_FOR


def is_gdocs_helper(target: PythonTarget) -> bool:
    """Whether it is nn-gdocs-mcp, or nn-gdocs with a command that watches a doc."""
    if target.name != "nn-gdocs":
        return target.name == "nn-gdocs-mcp"
    arguments = list(target.arguments)
    while arguments and arguments[0].startswith("-"):
        arguments = arguments[2 if arguments[0] in ("-a", "--account") else 1 :]
    return arguments[:1] in (["watch"], ["human-edits-watch"])


def find_single_rule(process: Process, table: ProcessTable) -> str | None:
    """The rule, other than app_session_idle, by which this process should stop."""
    if process.argv[0] == GVFSD_HTTP:
        return "gvfsd_http_large" if process.mb > GVFSD_HTTP_MAX_MB else None
    target = find_python_target(process.argv)
    if target is None:
        return None
    if is_gdocs_helper(target):
        return "gdocs_helper_orphaned" if process.age >= GDOCS_HELPER_MIN_AGE and table.is_orphaned(process) else None
    ours = target.name == "pytest" or (target.is_module and target.name.startswith("nn."))
    return "nn_leftover" if ours and process.age >= NN_LEFTOVER_MIN_AGE and table.is_orphaned(process) else None


def find_leftovers(table: ProcessTable, now: datetime) -> Findings:
    findings = Findings()
    own = [process for process in table.by_pid.values() if process.uid == table.own_uid]
    taken: set[int] = set()
    visited: set[int] = set()

    def take_descendants(session: Process, parent: Process) -> None:
        for child in table.children[parent.pid]:
            if child.pid in visited:
                continue
            visited.add(child.pid)
            if table.is_left_alone(child):
                if table.is_kept_and_reported(child) or table.program(child) in SESSIONS - {APP_SESSION}:  # an app session is judged by itself below
                    findings.reports.append(("kept_child", child))
                continue
            if not table.has_left_alone_below(child):
                taken.add(child.pid)
                findings.started_by[child.pid] = session.pid
                findings.due.append(("app_session_idle", child))
            take_descendants(session, child)

    for process in own:
        if table.program(process) != APP_SESSION or process.age < SESSION_UNUSED_FOR or table.is_kept(process) or process.pid in taken:
            continue
        try:
            unused = is_session_unused(process, table.paths, now)
        except OSError as error:
            findings.reasons.append(f"couldn't read the transcripts of session process {process.pid} ({type(error).__name__}), so it was left alone")
            continue
        if unused:
            taken.add(process.pid)
            findings.due.append(("app_session_idle", process))
            take_descendants(process, process)
        elif unused is None:
            findings.reports.append(("unmatched_session", process))
    for process in own:
        if process.pid in taken or table.is_kept(process):
            continue
        if (rule := find_single_rule(process, table)) and not table.has_left_alone_below(process):
            taken.add(process.pid)
            findings.due.append((rule, process))
    findings.reports = [(kind, process) for kind, process in findings.reports if process.pid not in taken]

    findings.reports += [
        ("large_old", process) for process in table.by_pid.values() if process.mb > LARGE_MB and process.age > LARGE_MIN_AGE and process.pid not in taken
    ]
    copies: dict[str, list[Process]] = defaultdict(list)
    for process in own:
        program = table.program(process)
        if process.age >= COPIES_MIN_AGE and process.pid not in taken and program not in SHELLS | SYSTEM | SESSIONS:
            copies[program].append(process)
    for same in copies.values():
        with_session: set[int] = set()
        extra = []
        for process in same:
            session = table.find_session(process)
            if session is None or session in with_session:
                extra.append(process)
            else:
                with_session.add(session)
        if len(extra) > MAX_EXTRA_COPIES:
            findings.reports += [("many_copies", process) for process in extra]
    return findings


def split_at_cap(findings: Findings) -> tuple[list[tuple[str, Process]], list[tuple[str, Process]]]:
    """What this run may stop, by PID and with each session before what it started, and what is left for the next run."""
    groups: dict[int, list[tuple[str, Process]]] = defaultdict(list)
    for rule, process in findings.due:
        groups[findings.started_by.get(process.pid, process.pid)].append((rule, process))
    now: list[tuple[str, Process]] = []
    later: list[tuple[str, Process]] = []
    for _root, group in sorted(groups.items()):
        fits = not later and (not now or len(now) + len(group) <= MAX_STOPS)
        (now if fits else later).extend(group)
    return now, later


def summarize_reports(reports: Iterable[tuple[str, Process]], table: ProcessTable) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[Process]] = defaultdict(list)
    for kind, process in reports:
        grouped[kind, table.program(process)].append(process)
    return [
        {
            "kind": kind,
            "program": program,
            "count": len(same),
            "pids": sorted(process.pid for process in same),
            "mb": round(max(process.mb for process in same)),
            "days": round(max(process.age for process in same) / timedelta(days=1), 1),
        }
        for (kind, program), same in sorted(grouped.items())
    ]


def describe_due(rule: str, process: Process, table: ProcessTable) -> dict[str, Any]:
    days = round(process.age / timedelta(days=1), 1)
    return {"rule": rule, "program": table.program(process), "pid": process.pid, "mb": round(process.mb), "days": days}


def stop_processes(
    due: list[tuple[str, Process]], processes: ProcessReader, signaler: Callable[[Process], None], sleep: Callable[[float], None], reasons: list[str]
) -> tuple[list[tuple[str, Process]], list[Process]]:
    """Send each a stop signal and wait. Returns those that stopped, and those that ignored it; neither if that can't be seen."""
    signaled: list[tuple[str, Process]] = []
    for rule, process in due:
        try:
            signaler(process)
        except ProcessLookupError:
            pass
        except OSError as error:
            reasons.append(f"couldn't stop process {process.pid} ({type(error).__name__}: {error})")
            continue
        signaled.append((rule, process))
    running: set[tuple[int, str]] = set()
    for look in range(STOP_WAIT_S + 1 if signaled else 0):
        try:
            running = {(process.pid, process.start) for process in processes.list()}
        except OSError as error:
            pids = ", ".join(str(process.pid) for _, process in signaled)
            reasons.append(f"sent a stop signal to {pids}, but couldn't see whether they stopped ({type(error).__name__}: {error})")
            return [], []
        if not any((process.pid, process.start) in running for _, process in signaled):
            break
        if look < STOP_WAIT_S:
            sleep(1)
    stopped = [(rule, process) for rule, process in signaled if (process.pid, process.start) not in running]
    return stopped, [process for _, process in signaled if (process.pid, process.start) in running]


def build_message(reports: list[dict[str, Any]]) -> str:
    lines = [
        "Programs on ned-box that someone should look at. Nothing was done about them, except that ignored_stop ones were sent a stop signal and still run:"
    ]
    for report in reports:
        if report["kind"] == "swap_high":
            lines.append(f"- swap_high: {report['percent']}% of swap is in use")
        else:
            pids = ", ".join(str(pid) for pid in report["pids"])
            size = f"the largest {report['mb']} MB, the oldest {report['days']} days"
            lines.append(f"- {report['kind']}: {report['program']}, {report['count']} running, {size}, PID {pids}")
    lines.append(
        "maintenance__contract, section 13, says what each kind means. Tell the owner if you know the cause, and nn-leader what needs a decision. "
        "You'll hear about the same kind and program again, even for another process, only after a run that found none."
    )
    return "\n".join(lines)


def read_reported(path: Path) -> set[tuple[str, str]]:
    if not path.exists():
        return set()
    try:
        pairs = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        pairs = None
    if isinstance(pairs, list) and all(isinstance(pair, list) and len(pair) == 2 and all(isinstance(item, str) for item in pair) for pair in pairs):
        return {(kind, program) for kind, program in pairs}
    raise ValueError(f"{path} isn't a list of pairs; nothing was stopped. Delete it, and every report counts as new")


def write_reported(path: Path, reported: set[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(json.dumps(sorted(reported), indent=1))
    os.replace(tmp.name, path)


def run_leftover_processes_stop(
    paths: LeftoverPaths,
    processes: ProcessReader,
    signaler: Callable[[Process], None],
    run: Runner,
    now: datetime,
    sleep: Callable[[float], None],
    apply: bool,
) -> dict[str, Any]:
    # Everything that can fail to be read comes before the first signal, so that an error can't hide what was stopped.
    before = read_reported(paths.reported_file)
    swap = processes.swap_percent()
    table = ProcessTable(processes.list(), processes.own_uid, processes.own_pid, paths)
    findings = find_leftovers(table, now)
    reasons = findings.reasons
    due, deferred = split_at_cap(findings)
    stopped = due
    if apply:
        first = [(rule, process) for rule, process in due if process.pid not in findings.started_by]
        stopped, ignored = stop_processes(first, processes, signaler, sleep, reasons)
        gone = {process.pid for _, process in stopped}
        # What a session started is left alone while the session itself still runs.
        rest = [(rule, process) for rule, process in due if findings.started_by.get(process.pid) in gone]
        stopped_after, ignored_after = stop_processes(rest, processes, signaler, sleep, reasons)
        stopped += stopped_after
        findings.reports += [("ignored_stop", process) for process in ignored + ignored_after]
    reports = summarize_reports(findings.reports, table)
    if swap > SWAP_MAX_PERCENT:
        reports.append({"kind": "swap_high", "program": "swap", "count": 1, "pids": [], "mb": 0, "days": 0, "percent": round(swap, 1)})
    new = [report for report in reports if (report["kind"], report["program"]) not in before]
    current = {(report["kind"], report["program"]) for report in reports}

    changed = bool(stopped or current != before)
    if apply:
        changed = bool(stopped)
        if new:
            outcome = run_send_named_agent_message(SENDER, RECIPIENT, build_message(new), run)
            if outcome.reached:
                changed = True
            else:
                reasons.append(f"couldn't send the reports to {RECIPIENT} ({outcome.problem}); the next run will retry")
                current &= before
        if current != before:
            try:
                write_reported(paths.reported_file, current)
                changed = True
            except OSError as error:
                reasons.append(f"couldn't write {paths.reported_file} ({type(error).__name__}: {error})")

    found = bool(stopped or reports)
    result: dict[str, Any] = {
        "output_state": "error" if reasons else "nothing_found" if not found else "done" if apply else "found",
        "dry_run": not apply,
        "changed": changed,
        "stopped": [describe_due(rule, process, table) for rule, process in stopped],
        "deferred": [describe_due(rule, process, table) for rule, process in deferred],
        "reports": reports,
    }
    if reasons:
        result["reasons"] = reasons
    if not apply:
        result["planned_actions"] = [f"stop {item['program']} ({item['rule']}, PID {item['pid']})" for item in result["stopped"]]
        result["planned_actions"] += [f"message {RECIPIENT} about {report['kind']}: {report['program']}" for report in new]
    return result


def run_leftover_processes_stop_cli(
    argv: list[str] | None = None,
    paths: LeftoverPaths | None = None,
    processes: ProcessReader | None = None,
    signaler: Callable[[Process], None] = send_stop_signal,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.operations.maintenance.leftover_processes_stop",
        description=(
            "Stop programs on ned-box that were left running for nothing, and report others that look wrong. Without --apply, only say what it "
            "would do. Exit 0 if that worked, 2 if something couldn't be read, stopped, sent or written."
        ),
        allow_abbrev=False,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="stop what is due, message maintenance_manager about new reports, and log the run")
    mode.add_argument("--dry-run", action="store_true", help="only say what it would do; the default")
    args = parser.parse_args(argv)
    paths = paths or LeftoverPaths()
    time_now = now()
    try:
        result = run_leftover_processes_stop(paths, processes or NedBoxProcesses(), signaler, run, time_now, sleep, args.apply)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    if args.apply:
        try:
            paths.log.parent.mkdir(parents=True, exist_ok=True)
            with paths.log.open("a", encoding="utf-8") as log:
                log.write(json.dumps({"time": time_now.isoformat(), **result}, ensure_ascii=False) + "\n")
        except OSError as error:
            result["output_state"] = "error"
            result.setdefault("reasons", []).append(f"couldn't write {paths.log} ({type(error).__name__}: {error})")
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {' '.join('; '.join(result['reasons']).split())}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if result["output_state"] == "error" else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.leftover_processes_stop\n")
    sys.exit(2)
