"""Stop programs on ned-box that were left running for nothing, and report others that a person should look at.

Only an exact rule stops a program: a Claude app session unused for 3 days with what it started; an orphaned Google Docs
server or watcher; gvfsd-http grown over 300 MB; an orphaned test or NN tool that is a day old; a worker whose program is
gone. Each gets SIGTERM, never SIGKILL. Everything else that looks wrong is only reported. maintenance__contract, section 13, has the rules.

Without --apply it stops, sends and writes nothing.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.operations.maintenance.leftover_processes_stop.ned_box_processes import NedBoxProcesses, Process, send_stop_signal

_TOOL_NAME = "leftover_processes_stop"
SENDER = "leftover-processes-stop"
RECIPIENT = "maintenance_manager"
SESSION_UNUSED_FOR = timedelta(days=3)
GDOCS_HELPER_MIN_AGE = timedelta(hours=1)
NN_LEFTOVER_MIN_AGE = timedelta(hours=24)
WORKER_MIN_AGE = timedelta(minutes=10)
GVFSD_HTTP = "/usr/libexec/gvfsd-http"
GVFSD_HTTP_MAX_MB = 300
LARGE_MB = 500
LARGE_MIN_AGE = timedelta(days=3)
COPIES_MIN_AGE = timedelta(days=1)
MAX_EXTRA_COPIES = 5
SWAP_MAX_PERCENT = 50
STOP_WAIT_S = 20

SHELLS = {"bash", "sh"}
CONTAINERS = {"docker", "dockerd", "containerd", "podman"}  # and containerd-shim-*
DATABASES = {"postgres", "mysqld", "mariadbd", "mongod", "redis-server"}
EDITORS = {"gnome-text-editor", "gedit", "code", "cursor", "vim", "vi", "nvim", "nano", "emacs", "soffice.bin"}
SYSTEM = {"tmux", "sshd", "sshd-session", "systemd"}
APP_SESSION = "claude-app-session"
SESSIONS = {"claude", "codex", APP_SESSION}

# How the workers of Python's process pools and of pytest-xdist start. Their parent alone can use what they do. If it is killed, they go on, at full
# speed if they hang. Python's resource tracker isn't here: it ignores SIGTERM, and ends once they are gone.
WORKER_CODE = (
    "import sys; from multiprocessing.forkserver import main; main(",
    "from multiprocessing.spawn import spawn_main; spawn_main(",
    "import sys;exec(eval(sys.stdin.readline()))",
)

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


def read_python_command(argv: tuple[str, ...]) -> tuple[str, str, tuple[str, ...]] | None:
    """What a python command runs: "c", "m" or "script", then the code, module or path, then the arguments that it gets. None if argv isn't python's, or
    if python reads its input."""
    if not is_python(_first_word(argv[0])):
        return None
    rest = list(argv[1:])
    while rest:
        argument = rest.pop(0)
        if argument == "-":
            return None
        if not argument.startswith("-"):
            return "script", argument, tuple(rest)
        elif not argument.startswith("--") and (option := re.search(r"[cmWX]", argument)):  # these four take a value, here or next
            value = argument[option.end() :] or (rest.pop(0) if rest else "")
            if option[0] in "cm":
                return option[0], value, tuple(rest)
    return None


def find_python_target(argv: tuple[str, ...]) -> PythonTarget | None:
    """None if argv isn't python's, or if python runs code from -c or its input."""
    command = read_python_command(argv)
    if command is None or command[0] == "c":
        return None
    kind, name, arguments = command
    return PythonTarget(name if kind == "m" else name.rpartition("/")[2], kind == "m", arguments)


def name_program(process: Process, paths: LeftoverPaths) -> str:
    """A short name: for python and node, the script or module they run."""
    if process.argv[0].startswith(paths.app_sessions_program):
        return APP_SESSION
    if target := find_python_target(process.argv):
        return target.name
    name = _first_word(process.argv[0])
    if name == "node":
        scripts = (argument for argument in process.argv[1:] if argument.endswith((".js", ".mjs", ".cjs", "/codex")))
        return next(scripts, name).rpartition("/")[2]
    return name


def is_python(name: str) -> bool:
    return re.fullmatch(r"python[\d.]*", name) is not None


def is_wrapper(process: Process) -> bool:
    """Whether it is a shell, uv or python, which only waits for what it started, or may."""
    name = _first_word(process.argv[0])
    return name in SHELLS or name == "uv" or is_python(name)


def is_worker(process: Process) -> bool:
    command = read_python_command(process.argv)
    return command is not None and command[0] == "c" and command[1].startswith(WORKER_CODE)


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
        program = self.program(process)
        target = find_python_target(process.argv)
        runs_agents = target is not None and target.is_module and f"{target.name}.".startswith("nn.agent_systems.named_agents.")
        named_agent = program in ("claude", APP_SESSION) and any(argument == "--name" or argument.startswith("--name=") for argument in process.argv)
        kept_program = program in CONTAINERS | DATABASES | EDITORS | SYSTEM or program.startswith("containerd-shim")
        return process.pid in self.own_line or runs_agents or named_agent or kept_program

    def is_left_alone(self, process: Process) -> bool:
        """Kept, another user's, or a session that someone may be using."""
        return self.is_kept(process) or process.uid != self.own_uid or self.program(process) in SESSIONS

    def list_below(self, process: Process) -> tuple[list[Process], list[Process]]:
        """What runs below it, at any depth: first what may be stopped, then what is left alone, without going below that."""
        below = [process]
        left_alone: list[Process] = []
        for parent in below:
            for child in self.children[parent.pid]:
                if child not in below and child not in left_alone:
                    (left_alone if self.is_left_alone(child) else below).append(child)
        return below[1:], left_alone

    def is_orphaned(self, process: Process) -> bool:
        for parent in self.list_ancestors(process.pid):
            wrapper = _first_word(parent.argv[0])
            if parent.pid == 1 or (wrapper == "systemd" and "--user" in parent.argv):
                return process.unit == "fleet-tmux.service" or re.fullmatch(r"session-c?\d+\.scope", process.unit) is not None
            if not is_wrapper(parent):
                return False
            process = parent
        return False

    def is_worker_without_program(self, process: Process) -> bool:
        above = (parent for parent in self.list_ancestors(process.pid) if is_wrapper(parent))
        return is_worker(process) and self.is_orphaned(process) and all(is_worker(parent) for parent in above)

    def find_session(self, process: Process) -> int | None:
        return next((parent.pid for parent in self.list_ancestors(process.pid) if self.program(parent) in SESSIONS), None)


@dataclass
class Findings:
    due: list[tuple[str, Process]] = field(default_factory=list)  # rule and process
    reports: list[tuple[str, Process]] = field(default_factory=list)  # kind and process


def is_session_unused(process: Process, paths: LeftoverPaths, now: datetime) -> bool | None:
    """Whether nobody used the app session for SESSION_UNUSED_FOR; None if its transcript can't be matched for sure."""
    try:
        session = json.loads((paths.claude / "sessions" / f"{process.pid}.json").read_text(encoding="utf-8"))
        if session["entrypoint"] != "claude-desktop" or str(session["procStart"]) != process.start:
            return None
        transcripts = list((paths.claude / "projects").glob(f"*/{session['sessionId']}.jsonl"))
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
    if process.age >= WORKER_MIN_AGE and table.is_worker_without_program(process):
        return "worker_orphaned"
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

    for process in own:
        if table.program(process) != APP_SESSION or process.age < SESSION_UNUSED_FOR or table.is_kept(process):
            continue
        unused = is_session_unused(process, table.paths, now)
        if unused:
            below, left_alone = table.list_below(process)
            if left_alone:  # it could end with the session, so the session is left alone too
                findings.reports += [("kept_child", child) for child in left_alone if table.program(child) != APP_SESSION and child.pid not in table.own_line]
                continue
            taken.update(due.pid for due in (process, *below))
            findings.due += [("app_session_idle", due) for due in (*reversed(below), process)]  # parents last
        elif unused is None:
            findings.reports.append(("unmatched_session", process))
    for process in own:
        if process.pid in taken or table.is_kept(process):
            continue
        if (rule := find_single_rule(process, table)) and not table.list_below(process)[1]:  # sudo or timeout would pass the signal on
            taken.add(process.pid)
            findings.due.append((rule, process))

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
    """Send each a stop signal and wait. Returns those that stopped, and those that ignored it."""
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
        running = {(process.pid, process.start) for process in processes.list()}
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
    return {(kind, program) for kind, program in json.loads(path.read_text(encoding="utf-8"))}


def write_reported(path: Path, reported: set[tuple[str, str]]) -> None:
    write_file_atomically(path, json.dumps(sorted(reported), indent=1), 0o600)


def run_leftover_processes_stop(
    paths: LeftoverPaths,
    processes: ProcessReader,
    signaler: Callable[[Process], None],
    run: Runner,
    now: datetime,
    sleep: Callable[[float], None],
    apply: bool,
) -> dict[str, Any]:
    before = read_reported(paths.reported_file)
    swap = processes.swap_percent()
    table = ProcessTable(processes.list(), processes.own_uid, processes.own_pid, paths)
    findings = find_leftovers(table, now)
    reasons: list[str] = []
    stopped = findings.due
    if apply:
        stopped, ignored = stop_processes(stopped, processes, signaler, sleep, reasons)
        findings.reports += [("ignored_stop", process) for process in ignored]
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
            write_reported(paths.reported_file, current)
            changed = True

    found = bool(stopped or reports)
    result: dict[str, Any] = {
        "output_state": "error" if reasons else "nothing_found" if not found else "done" if apply else "found",
        "dry_run": not apply,
        "changed": changed,
        "stopped": [describe_due(rule, process, table) for rule, process in stopped],
        "reports": reports,
    }
    if reasons:
        result["reasons"] = reasons
    if not apply:
        result["planned_actions"] = [f"stop {item['program']} ({item['rule']}, PID {item['pid']})" for item in result["stopped"]]
        result["planned_actions"] += [f"message {RECIPIENT} about {report['kind']}: {report['program']}" for report in new]
        if current != before:
            result["planned_actions"].append(f"update {paths.reported_file}")
    return result


_EXIT_CODES = {"nothing_found": 0, "found": 0, "done": 0}


def run_leftover_processes_stop_cli(
    argv: list[str] | None = None,
    paths: LeftoverPaths | None = None,
    processes: ProcessReader | None = None,
    signaler: Callable[[Process], None] = send_stop_signal,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.leftover_processes_stop",
        description=(
            "Stop programs on ned-box that were left running for nothing, and report others that look wrong. Without --apply, only say what it "
            "would do. Exit 0 if that worked, 2 if something couldn't be read, stopped, sent or written."
        ),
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
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.leftover_processes_stop\n")
    sys.exit(2)
