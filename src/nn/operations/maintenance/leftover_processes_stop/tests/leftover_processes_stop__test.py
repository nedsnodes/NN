from __future__ import annotations

import json
import os
import re
import signal
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.leftover_processes_stop.leftover_processes_stop import LeftoverPaths, run_leftover_processes_stop_cli
from nn.operations.maintenance.leftover_processes_stop.ned_box_processes import Process

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
ME, ROOT = 1000, 0
FLEET = "fleet-tmux.service"
INIT, USER_SYSTEMD, OWN = 1, 900, 5000
PYTHON, GDOCS = "/x/venv/bin/python3", "/x/venv/bin/nn-gdocs"
WATCHER = [PYTHON, GDOCS, "--account", "claude", "watch", "DOC"]
PRIVATE = "private-words"  # in command lines, session names and folders, and never in what the command prints, sends or logs
OUTPUT_FIELDS = {"output_state", "dry_run", "changed", "stopped", "deferred", "reports"}
NOT_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root can read and write any file")
SECOND, MINUTE, HOUR, DAY = timedelta(seconds=1), timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)


@pytest.fixture(autouse=True)
def no_real_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*arguments: object) -> None:
        pytest.fail(f"a test tried to signal a real process: {arguments}")

    for module, name in ((os, "kill"), (os, "killpg"), (signal, "pidfd_send_signal")):
        monkeypatch.setattr(module, name, refuse, raising=False)  # a Mac has no pidfd_send_signal


@pytest.fixture(autouse=True)
def time_limit() -> Iterator[None]:
    def stop(*arguments: object) -> None:
        pytest.fail("the command didn't end in 5 seconds")

    before = signal.signal(signal.SIGALRM, stop)
    signal.alarm(5)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, before)


def _session_id(pid: int) -> str:
    return f"0a1b2c3d-0000-4000-8000-{pid:012d}"


class FakeProcesses:
    """A made-up process table with a clock, which is also PROCESSES, SIGNALER, SLEEP, CLOCK and the message sender."""

    own_uid, own_pid = ME, OWN

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys = capsys
        self.home = tmp_path / "home"
        self.state = self.home / ".local/state/nn-agents/maintenance_manager"
        self.log, self.reported = self.state / "leftover-processes-stop.jsonl", self.state / "leftover-processes-reported.json"
        self.home.mkdir()
        self.table: dict[int, dict[str, Any]] = {}
        self.next_pid = 10_000
        self.elapsed = 0.0
        self.seconds_to_stop: dict[int, float | None] = {}  # after SIGTERM. None ignores it
        self.refuses: set[int] = set()  # SIGTERM isn't permitted
        self.stops_at: dict[int, float] = {}
        self.signaled: list[int] = []
        self.alive_at_signal: list[set[int]] = []
        self.after_list: list[Callable[[], None]] = []  # one is taken and called after each list
        self.on_exit: dict[int, Callable[[], None]] = {}
        self.swap: float | Exception = 10.0
        self.messages: list[str] = []
        self.send_result: tuple[int, str] | Exception = (0, '{"sent": ["maintenance_manager"]}')
        self.stderr = ""
        self.add(["/sbin/init"], pid=INIT, parent=0, uid=ROOT, unit="init.scope")
        self.add(["/usr/lib/systemd/systemd", "--user"], pid=USER_SYSTEMD, parent=INIT, unit="init.scope")
        self.add([PYTHON, "-m", "nn.operations.maintenance.leftover_processes_stop"], pid=OWN, parent=USER_SYSTEMD, unit="leftover.service", age=SECOND)

    # The process table

    def add(self, argv: list[str], *, parent: int = INIT, pid: int = 0, uid: int = ME, mb: float = 50, age: timedelta = 10 * DAY, unit: str = FLEET) -> int:
        self.next_pid += 1
        pid = pid or self.next_pid
        self.table[pid] = {"pid": pid, "parent": parent, "start": str(self.next_pid), "uid": uid, "argv": argv, "mb": mb, "age": age, "unit": unit}
        return pid

    def chain(self, *programs: list[str], unit: str = FLEET, parent: int = INIT) -> int:
        """Add these programs, each the parent of the next, and return the last."""
        for argv in programs:
            parent = self.add(argv, parent=parent, unit=unit)
        return parent

    def exit(self, pid: int) -> None:
        del self.table[pid]
        self.stops_at.pop(pid, None)
        for row in self.table.values():
            if row["parent"] == pid:
                row["parent"] = INIT
        self.on_exit.pop(pid, lambda: None)()

    def replace(self, pid: int) -> None:
        """The process ends, and a new one of the same program gets its PID."""
        argv = self.table[pid]["argv"]
        if pid in self.table:
            self.exit(pid)
        self.add(argv, pid=pid, age=SECOND)

    def list(self) -> list[Process]:
        listed = [Process(**{**row, "argv": tuple(row["argv"])}) for row in self.table.values()]
        if self.after_list:
            self.after_list.pop(0)()
        return listed

    def swap_percent(self) -> float:
        if isinstance(self.swap, Exception):
            raise self.swap
        return self.swap

    def signal(self, process: Process) -> None:
        row = self.table.get(process.pid)
        if row is None or row["start"] != process.start:
            raise ProcessLookupError(process.pid)
        if process.pid in self.refuses:
            raise PermissionError(process.pid)
        self.signaled.append(process.pid)
        self.alive_at_signal.append(set(self.table))
        seconds = self.seconds_to_stop.get(process.pid, 0.1)
        if seconds is not None:
            self.stops_at.setdefault(process.pid, self.elapsed + seconds)

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds
        for pid in [pid for pid, at in self.stops_at.items() if at <= self.elapsed]:
            self.exit(pid)

    def _send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert "nn.agent_systems.named_agents.send_named_agent_message" in command
        assert command[command.index("--from") + 1] == "leftover-processes-stop" and command[command.index("--to") + 1] == "maintenance_manager"
        self.messages.append(options["input"])
        if isinstance(self.send_result, Exception):
            raise self.send_result
        return subprocess.CompletedProcess(command, self.send_result[0], self.send_result[1], "")

    # Claude app sessions

    def session(
        self, unused: timedelta | None = 5 * DAY, *, age: timedelta = 10 * DAY, project: str = "p", options: tuple[str, ...] = (), **fields: Any
    ) -> int:
        """Add an app session. unused is the age of its transcript, or None for no transcript."""
        program = str(self.home / ".claude/remote/ccd-cli/2.1.300")
        server = self.add([str(self.home / ".claude/remote/server")], unit="session-3.scope")
        pid = self.add([program, *options, "--append-system-prompt", PRIVATE], parent=server, age=age, unit="session-3.scope")
        record = {"pid": pid, "sessionId": _session_id(pid), "procStart": self.table[pid]["start"], "entrypoint": "claude-desktop", "name": PRIVATE}
        self.session_file(pid).parent.mkdir(parents=True, exist_ok=True)
        self.session_file(pid).write_text(json.dumps({**record, "cwd": f"/{PRIVATE}", **fields}))
        if unused is not None:
            self.transcript(pid, unused, project=project)
        return pid

    def session_file(self, pid: int) -> Path:
        return self.home / f".claude/sessions/{pid}.json"

    def transcript(self, pid: int, unused: timedelta, name: str = "", project: str = "p") -> Path:
        path = self.home / f".claude/projects/{project}/{_session_id(pid)}{name or '.jsonl'}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
        when = (NOW - unused).timestamp()
        os.utime(path, (when, when))
        return path

    # Runs

    def files(self) -> dict[str, tuple[int, bytes]]:
        return {str(path): (path.stat().st_mtime_ns, path.read_bytes()) for path in self.home.rglob("*") if path.is_file() and os.access(path, os.R_OK)}

    def run(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        self.signaled, self.alive_at_signal, self.messages = [], [], []
        files = self.files()
        code = run_leftover_processes_stop_cli(
            list(arguments),
            paths=LeftoverPaths(home=self.home),
            processes=self,
            signaler=self.signal,
            run=self._send,
            now=lambda: NOW + timedelta(seconds=self.elapsed),
            sleep=self.sleep,
        )
        printed = self.capsys.readouterr()
        self.stderr = printed.err
        output = json.loads(printed.out)
        assert (code == 2) is (output["output_state"] == "error")
        if code == 2:
            assert output["reasons"] and all(isinstance(reason, str) for reason in output["reasons"])
            assert self.stderr and all(line.startswith("leftover_processes_stop") for line in self.stderr.splitlines())
        else:
            assert set(output) >= OUTPUT_FIELDS and output["dry_run"] is ("--apply" not in arguments)
            self._check_changes(output, files.get(str(self.reported)))
        for text in (printed.out, printed.err, *self.messages, self.log.read_text() if self.log.exists() else ""):
            assert PRIVATE not in text
        if "--apply" not in arguments:
            assert (self.signaled, self.messages, self.files()) == ([], [], files)
        return code, output

    def _check_changes(self, output: dict[str, Any], reported: tuple[int, bytes] | None) -> None:
        """changed, pids and the message are true to the facts, and planned_actions has what a run with --apply would do.
        reported is the file as it was before the run."""
        known = json.loads(reported[1]) if reported else []
        pairs = [[report["kind"], report["program"]] for report in output["reports"]]
        new = [pair for pair in pairs if pair not in known]
        assert all(report["pids"] == sorted(set(report["pids"])) and bool(report["pids"]) is (report["kind"] != "swap_high") for report in output["reports"])
        for report, pair in zip(output["reports"], pairs, strict=True):
            if self.messages and pair in new:
                words = [*pair, *map(str, report["pids"])]
                assert any(all(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", line) for word in words) for line in self.messages[0].splitlines())
        assert ("planned_actions" in output) is output["dry_run"]
        if output["dry_run"]:
            planned = output["planned_actions"]
            assert output["deferred"] == [] or len(output["stopped"]) + len(output["deferred"]) > 40
            updates = self.updates(planned)
            assert len(planned) == len(output["stopped"]) + len(new) + len(updates) and len(updates) <= 1
            assert all(any(program in line for line in planned) for program in [row["program"] for row in output["stopped"]] + [pair[1] for pair in new])
            assert updates or sorted(pairs) == sorted(known)
            assert output["changed"] is bool(planned)
        else:
            now = self.reported.read_bytes() if self.reported.exists() else None
            assert output["changed"] is bool(output["stopped"] or self.messages or now != (reported[1] if reported else None))

    def updates(self, planned_actions: list[str]) -> list[str]:
        return [line for line in planned_actions if line.startswith("update") and str(self.reported) in line]

    def stopped(self) -> list[int]:
        """Run without --apply and then with it, without an error, and return the PIDs that got a signal, sorted. Both runs must say the same."""
        _, planned = self.run()
        before = self.files().get(str(self.reported))
        code, output = self.run("--apply")
        assert code == 0
        assert bool(self.updates(planned["planned_actions"])) is (self.files().get(str(self.reported)) != before)
        pids = sorted(self.signaled)
        assert len(set(pids)) == len(pids) and not set(pids) & set(self.table)
        assert sorted(row["pid"] for row in output["stopped"]) == sorted(row["pid"] for row in planned["stopped"]) == pids
        assert planned["output_state"] == ("found" if pids or planned["reports"] else "nothing_found")
        assert output["output_state"] == ("done" if pids or output["reports"] else "nothing_found")
        assert [output[field] for field in ("deferred", "reports", "changed")] == [planned[field] for field in ("deferred", "reports", "changed")]
        assert not {row["pid"] for row in output["deferred"]} & set(pids)
        return pids

    def reports(self, kind: str) -> list[dict[str, Any]]:
        """The reports of this kind in a run without --apply."""
        return [report for report in self.run()[1]["reports"] if report["kind"] == kind]


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> FakeProcesses:
    return FakeProcesses(tmp_path, capsys)


def test_nothing_to_do(box: FakeProcesses) -> None:
    box.add(["/usr/bin/firefox", PRIVATE])
    for arguments in ((), ("--apply",)):
        code, output = box.run(*arguments)
        assert (code, output["output_state"], output["stopped"], output["reports"]) == (0, "nothing_found", [], [])
    assert box.messages == []


# --- orphaned helpers and leftovers ---

HELPERS = [
    [PYTHON, "/x/bin/nn-gdocs-mcp"],
    WATCHER,
    [PYTHON, GDOCS, "watch", "DOC"],
    [PYTHON, GDOCS, "--account", "claude", "human-edits-watch", "DOC"],
    [PYTHON, GDOCS, "--account=claude", "watch", "DOC"],
    [PYTHON, GDOCS, "-a", "claude", "human-edits-watch", "DOC"],
]
LEFTOVERS = [
    [PYTHON, "/x/bin/pytest", "-q"],
    [PYTHON, "-m", "pytest"],
    ["python", "-m", "nn.tools.a_tool", "--option"],
    [PYTHON, "-u", "-X", "dev", "-m", "nn.tools.a_tool"],
    [PYTHON, "-m", "nn.agent_systems.other.a_tool"],
    [PYTHON, "-m", "nn.agent_systems.named_agents_other.a_tool"],
]
DUE = [*((argv, "gdocs_helper_orphaned", HOUR) for argv in HELPERS), *((argv, "nn_leftover", DAY) for argv in LEFTOVERS)]


@pytest.mark.parametrize(("argv", "rule", "limit"), DUE)
def test_an_orphan_is_stopped_from_its_limit_on(box: FakeProcesses, argv: list[str], rule: str, limit: timedelta) -> None:
    due = box.add([*argv, PRIVATE], age=limit)
    box.add([*argv, PRIVATE], age=limit - SECOND)
    (planned,) = box.run()[1]["stopped"]
    assert (planned["pid"], planned["rule"], planned["mb"]) == (due, rule, 50) and planned["days"] == pytest.approx(limit / DAY, abs=0.1)
    names = ("nn-gdocs-mcp", "nn-gdocs", "pytest", "a_tool")
    assert any(name in planned["program"] for name in names) and "/" not in planned["program"]
    assert box.stopped() == [due]


@pytest.mark.parametrize("parent", [INIT, USER_SYSTEMD])
@pytest.mark.parametrize("unit", [FLEET, "session-12.scope", "session-c4.scope"])
@pytest.mark.parametrize("above", [[], [["bash"]], [["/bin/sh", "-c", "x"], ["/x/bin/uv", "run", "x"], [PYTHON, "x.py"], ["/usr/bin/bash"]]])
def test_an_orphan_below_shells_python_and_uv_is_stopped_alone(box: FakeProcesses, above: list[list[str]], unit: str, parent: int) -> None:
    due = box.chain(*above, WATCHER, unit=unit, parent=parent)
    box.add(["sleep", "9"], parent=due)
    assert box.stopped() == [due]


@pytest.mark.parametrize(
    "argv",
    [
        ["grep", "pytest"],
        ["tail", "-f", "/x/bin/nn-gdocs-mcp"],
        ["vim", "/x/bin/pytest"],
        ["bash", "-c", "pytest -q; nn-gdocs watch DOC"],
        ["bash", "-c", "x", "nn-gdocs-mcp"],
        ["/usr/bin/node", "/x/bin/server.js", "nn-gdocs-mcp"],
        [PYTHON, "/x/tool.py", "pytest"],
        [PYTHON, "/x/tool.py", "-m", "pytest"],
        [PYTHON, "/x/tool.py", "-m", "nn.tools.a_tool"],
        [PYTHON, "/x/tool.py", "/x/bin/nn-gdocs-mcp"],
        [PYTHON, "-c", "import pytest", "-m", "nn.tools.a_tool"],
        [PYTHON, "-c", "pass", "/x/bin/pytest"],
        [PYTHON, "-W", "pytest", "/x/tool.py"],
        [PYTHON, "-m", "http.server", "nn.tools.a_tool"],
        [PYTHON, "-m", "http.server", "-m", "pytest"],
        [PYTHON, "-m", "nnx.tools.a_tool"],
        [PYTHON, "-m", "other.nn.tools"],
        [PYTHON, "-m", "nn.agent_systems.named_agents.a_tool"],
        [PYTHON, "-u", "-m", "nn.agent_systems.named_agents.folder.a_tool", "--x"],
        ["/x/bin/nn-gdocs-mcp-other"],
        ["/x/nn-gdocs-mcp/server"],
        ["/x/pytest/bin/server"],
        [PYTHON],
        [PYTHON, "-m"],
        [""],
        [PYTHON, "/x/nn.py"],
        [PYTHON, "nn.py", "-m", "nn.tools.a_tool"],
        [PYTHON, GDOCS],
        [PYTHON, GDOCS, "read", "watch"],
        [PYTHON, GDOCS, "--account", "watch", "read", "DOC"],
        [PYTHON, GDOCS, "-a", "watch", "read", "DOC"],
        [PYTHON, GDOCS, "--account", "claude", "entry-post", "DOC", "--to", "agy", "human-edits-watch"],
    ],
    ids=str,
)
def test_a_program_that_only_mentions_or_resembles_a_name_is_left_alone(box: FakeProcesses, argv: list[str]) -> None:
    box.add(argv, age=300 * DAY)
    assert box.stopped() == []


@pytest.mark.parametrize("argv", [WATCHER, [PYTHON, "/x/bin/nn-gdocs-mcp"], [PYTHON, "-m", "pytest"], [PYTHON, "-m", "nn.tools.a_tool"]], ids=" ".join)
@pytest.mark.parametrize(
    "above",
    [
        [["claude", "--name", "one"]],
        [["claude"], ["bash"]],
        [["bash"], ["claude"], ["bash"], ["uv", "run"], [PYTHON, "x.py"]],
        [["codex"], ["sh"]],
        [["agy"]],
        [["tmux", "new-session"], ["bash"]],
        [["sshd: ned@pts/0"], ["bash"]],
        [["/usr/bin/node", "x.js"]],
        [["sudo", "x"]],
        [["/x/bash/server"]],
    ],
    ids=str,
)
def test_what_runs_below_an_agent_tmux_sshd_or_another_program_is_left_alone(box: FakeProcesses, above: list[list[str]], argv: list[str]) -> None:
    box.chain(*above, argv)
    assert box.stopped() == []


@pytest.mark.parametrize(
    "unit",
    [
        *("nn-job.service", "user@1000.service", "cron.service", "other-fleet-tmux.service", "run-u12.scope", "app.slice", ""),
        *("session-backup.scope", "session-c.scope", "session-3x.scope", "session-cx3.scope", "session-.scope", "session-3.service", "my-session-3.scope"),
    ],
)
@pytest.mark.parametrize("above", [[], [["bash"]]])
def test_what_runs_in_a_service_of_its_own_is_left_alone(box: FakeProcesses, unit: str, above: list[list[str]]) -> None:
    box.chain(*above, WATCHER, unit=unit, parent=USER_SYSTEMD)
    box.chain(*above, [PYTHON, "-m", "nn.tools.a_tool"], unit=unit, parent=USER_SYSTEMD)
    assert box.stopped() == []


@pytest.mark.parametrize("above", ["missing", "loop", "itself"])
def test_a_process_whose_parents_cannot_be_followed_is_left_alone(box: FakeProcesses, above: str) -> None:
    parent = box.add(["bash"])
    box.table[parent]["parent"] = {"missing": 777, "loop": box.add(["bash"], parent=parent), "itself": parent}[above]
    box.add(WATCHER, parent=parent)
    assert box.stopped() == []


def test_the_job_and_every_process_above_it_are_left_alone(box: FakeProcesses) -> None:
    above = box.chain([PYTHON, "-m", "nn.tools.a_tool"], ["bash"], [PYTHON, "-m", "pytest"])
    box.table[OWN].update(parent=above, unit=FLEET, age=9 * DAY)
    assert box.stopped() == []


# --- gvfsd-http ---


def test_only_a_large_gvfsd_http_is_stopped(box: FakeProcesses) -> None:
    unit = "gvfs-daemon.service"
    due = box.add(["/usr/libexec/gvfsd-http", "--spawner"], mb=301, age=MINUTE, unit=unit, parent=USER_SYSTEMD)
    box.add(["/usr/libexec/gvfsd-http"], mb=300, unit=unit)
    box.add(["/usr/libexec/gvfsd-dav"], mb=400, unit=unit)
    box.add(["/tmp/gvfsd-http"], mb=400, unit=unit)
    box.add(["less", "/usr/libexec/gvfsd-http"], mb=400, unit=unit)
    assert box.run()[1]["stopped"][0]["rule"] == "gvfsd_http_large"
    assert box.stopped() == [due]


@pytest.mark.parametrize("argv", [WATCHER, [PYTHON, "-m", "pytest"], ["/usr/libexec/gvfsd-http"]], ids=" ".join)
@pytest.mark.parametrize("uid", [ROOT, 1001])
def test_another_users_process_is_left_alone(box: FakeProcesses, argv: list[str], uid: int) -> None:
    box.add(argv, uid=uid, mb=400)
    assert box.stopped() == []


# --- app sessions ---


def test_an_idle_session_is_stopped_first_and_then_all_that_it_started(box: FakeProcesses) -> None:
    session = box.session()
    shell = box.add(["bash", "-c", PRIVATE], parent=session, age=MINUTE)
    below = [
        box.add(["node", "/x/server.js", PRIVATE], parent=shell),
        box.add([PYTHON, "-c", PRIVATE], parent=shell),
        box.add(["/x/bin/nn-gdocs-mcp"], parent=session),
    ]
    deepest = box.add(["sleep", "9"], parent=below[0], unit="x.service")
    beside = box.add(["node"], parent=box.table[session]["parent"])
    box.seconds_to_stop[session] = 5
    assert {row["rule"] for row in box.run()[1]["stopped"]} == {"app_session_idle"}
    assert box.stopped() == sorted([session, shell, *below, deepest])
    assert box.signaled[0] == session and not any(session in alive for alive in box.alive_at_signal[1:])
    assert beside in box.table


def test_what_ends_with_its_session_counts_as_stopped(box: FakeProcesses) -> None:
    session = box.session()
    child = box.add(["node"], parent=session)
    box.on_exit[session] = lambda: box.exit(child)
    code, output = box.run("--apply")
    assert (code, output["output_state"], box.signaled) == (0, "done", [session])
    assert {row["pid"] for row in output["stopped"]} == {session, child}


@pytest.mark.parametrize(("unused", "age", "due"), [(3, 3, True), (3 - 1e-4, 9, False), (9, 3 - 1e-4, False)])
def test_the_edges_of_an_idle_session(box: FakeProcesses, unused: float, age: float, due: bool) -> None:
    session = box.session(unused * DAY, age=age * DAY)
    box.add(["node"], parent=session)
    assert (session in box.stopped()) is due
    assert due or box.signaled == []


@pytest.mark.parametrize(
    ("name", "project"),
    [("/subagents/agent-1.jsonl", "p"), ("/subagents/workflows/wf_1/agent-1.jsonl", "p"), (".jsonl", "another"), ("/subagents/agent-1.jsonl", "another")],
)
def test_a_session_with_one_newer_transcript_is_left_alone(box: FakeProcesses, name: str, project: str) -> None:
    session = box.session()
    box.transcript(session, 9 * DAY, "/subagents/agent-0.jsonl")
    box.transcript(session, 9 * DAY, project=project if project != "p" else "old")
    box.transcript(session, 9 * DAY, project="z")
    box.transcript(session, DAY, name, project)
    assert box.stopped() == []


def test_other_files_do_not_make_a_session_used_and_transcripts_are_not_opened(box: FakeProcesses) -> None:
    session = box.session()
    box.transcript(session, HOUR, "/subagents/agent-1.meta.json")
    box.transcript(session, HOUR, "0.jsonl")  # of a session whose name begins the same
    box.transcript(session, 5 * DAY).chmod(0)
    assert box.stopped() == [session]


@NOT_ROOT
@pytest.mark.parametrize("unreadable", ["p", "p/SESSION/subagents", "p/SESSION/subagents/workflows", "p/SESSION/subagents/workflows/wf_1"])
def test_a_session_whose_transcripts_cannot_be_read_is_left_alone_with_what_it_started(box: FakeProcesses, unreadable: str) -> None:
    session, orphan = box.session(), box.add(WATCHER)
    box.transcript(session, 5 * DAY, project="another")
    box.add(["node"], parent=session)
    box.transcript(session, HOUR, "/subagents/workflows/wf_1/agent-1.jsonl")
    folder = box.home / ".claude/projects" / unreadable.replace("SESSION", _session_id(session))
    folder.chmod(0)
    try:
        code, _ = box.run("--apply")
    finally:
        folder.chmod(0o755)
    assert (code, box.signaled) == (2, [orphan])


@pytest.mark.parametrize(
    "content",
    [
        {"procStart": "1"},  # the file of an earlier process with this PID
        {"procStart": None},
        {"entrypoint": "cli"},
        {"entrypoint": None},
        {"sessionId": None},
        {"sessionId": "*"},
        {"sessionId": "0a1b2c3d-0000-4000-8000-000000000000"},
        "",
        "{oops",
        "[]",
        "null",
        None,  # no file
    ],
    ids=str,
)
def test_a_session_whose_file_does_not_fit_is_reported_and_left_alone(box: FakeProcesses, content: dict[str, Any] | str | None) -> None:
    session = box.session(**content) if isinstance(content, dict) else box.session()
    if content is None:
        box.session_file(session).unlink()
    elif isinstance(content, str):
        box.session_file(session).write_text(content)
    box.add(["node"], parent=session)
    _, output = box.run()
    assert (output["stopped"], [report["kind"] for report in output["reports"]]) == ([], ["unmatched_session"])
    box.run("--apply")
    assert box.signaled == []


@pytest.mark.parametrize(("age", "count"), [(3 * DAY, 1), (3 * DAY - SECOND, 0)])
def test_a_session_without_a_transcript_is_reported_from_3_days_on(box: FakeProcesses, age: timedelta, count: int) -> None:
    box.session(None, age=age)
    assert len(box.reports("unmatched_session")) == count
    assert box.stopped() == []


@pytest.mark.parametrize("program", ["/usr/bin/claude", "/x/.claude/remote/ccd-cli/2.1.300", "HOME/.claude/remote/ccd-cli-old/2.1.300", "vim"])
def test_a_session_file_of_another_program_is_not_enough(box: FakeProcesses, program: str) -> None:
    session = box.session()
    box.table[session]["argv"] = [program.replace("HOME", str(box.home)), box.table[session]["argv"][0]]
    assert box.stopped() == []


CONTAINERS = ["docker", "dockerd", "containerd", "containerd-shim", "containerd-shim-runc-v2", "podman"]
DATABASES = ["postgres", "mysqld", "mariadbd", "mongod", "redis-server"]
EDITORS = ["gnome-text-editor", "gedit", "code", "cursor", "vim", "vi", "nvim", "nano", "emacs", "soffice.bin"]
NAMED_AGENTS = [["claude", "--name", "one"], ["/x/bin/claude", "--resume", "x", "--name=one"]]
KEPT = [
    *([f"/usr/bin/{name}", PRIVATE] for name in CONTAINERS + DATABASES + EDITORS),
    ["/usr/bin/redis-server 127.0.0.1:6379"],
    *NAMED_AGENTS,
    ["tmux", "new-session"],
    ["/usr/sbin/sshd", "-D"],
    ["/usr/lib/systemd/systemd", "--user"],
    [PYTHON, "-m", "nn.agent_systems.named_agents.a_tool"],
    ["python", "-u", "-m", "nn.agent_systems.named_agents.folder.a_tool", "--x"],
]


@pytest.mark.parametrize("argv", KEPT, ids=lambda argv: argv[0].rsplit("/", 1)[-1])
def test_an_idle_session_with_something_kept_below_it_is_left_alone(box: FakeProcesses, argv: list[str]) -> None:
    session, other = box.session(), box.session()
    above = box.chain(["bash"], ["timeout", "9"], parent=session)
    for parent in (session, above):
        box.add(["node"], parent=parent)
    kept = [box.add(argv, parent=session), box.add(argv, parent=above)]
    assert [(report["kind"], report["pids"]) for report in box.run()[1]["reports"]] == [("kept_child", kept)]
    assert box.stopped() == [other]


@pytest.mark.parametrize("argv", [["/usr/bin/postgres"], ["claude"], [PYTHON, "-m", "nn.agent_systems.named_agents.a_tool"]], ids=str)
@pytest.mark.parametrize("above", [[PYTHON, "-m", "pytest"], WATCHER, ["/usr/libexec/gvfsd-http"]], ids=" ".join)
def test_what_a_rule_matches_above_a_process_that_is_kept_is_left_alone(box: FakeProcesses, above: list[str], argv: list[str]) -> None:
    box.table[box.chain(above)]["mb"] = 400
    box.chain(["bash"], argv, parent=box.next_pid)
    assert box.stopped() == []


def test_what_runs_below_a_process_that_is_kept_is_not_reported(box: FakeProcesses) -> None:
    session = box.session()
    kept = box.add(["tmux", "new-session"], parent=session)
    box.chain(["bash"], ["/usr/bin/postgres"], ["claude"], parent=kept)
    assert [(report["kind"], report["pids"]) for report in box.run()[1]["reports"]] == [("kept_child", [kept])]
    assert box.stopped() == []


AGENT_SESSIONS = [
    ["claude", "-p", PRIVATE],
    ["/x/bin/claude"],
    ["codex"],
    ["/x/bin/codex", "exec"],
    ["node", "/x/bin/codex"],
    ["node", "--require", "/x/hook.js", "/x/bin/codex"],
    ["node", "-r", "/x/hook.js", "--import", "/x/hook.mjs", "/x/bin/codex"],
    ["node", "-C", "name", "/x/bin/codex"],
    ["node", "--conditions", "name", "/x/bin/codex"],
    ["node", "--loader", "/x/hook.mjs", "/x/bin/codex"],
    ["node", "--experimental-loader", "/x/hook.mjs", "/x/bin/codex"],
]


@pytest.mark.parametrize("argv", AGENT_SESSIONS, ids=str)
def test_an_idle_session_with_another_agent_session_below_it_is_left_alone(box: FakeProcesses, argv: list[str]) -> None:
    shell = box.add(["bash"], parent=box.session())
    box.add(["node"], parent=shell)
    agent = box.add(argv, parent=shell)
    box.chain(["bash"], ["node"], parent=agent)
    assert [(report["kind"], report["pids"]) for report in box.run()[1]["reports"]] == [("kept_child", [agent])]
    assert box.stopped() == []


@pytest.mark.parametrize("options", [(), ("--name", "one")])
def test_an_app_session_in_use_keeps_the_idle_one_above_it_without_a_report(box: FakeProcesses, options: tuple[str, ...]) -> None:
    session, inner = box.session(), box.session(HOUR, options=options)
    box.table[inner]["parent"] = box.add(["bash"], parent=session)
    box.add(["node"], parent=inner)
    assert box.run()[1]["reports"] == []
    assert box.stopped() == []


def test_of_two_idle_sessions_the_inner_one_is_stopped_first_and_the_outer_one_by_the_next_run(box: FakeProcesses) -> None:
    session, inner = box.session(), box.session()
    box.table[inner]["parent"] = shell = box.add(["bash"], parent=session)
    below = box.add(["node"], parent=inner)
    assert box.run()[1]["reports"] == []
    assert box.stopped() == [inner, below]
    assert box.stopped() == [session, shell]


def test_a_kept_process_below_two_idle_sessions_is_reported_once_and_keeps_both(box: FakeProcesses) -> None:
    session, inner = box.session(), box.session()
    box.table[inner]["parent"] = session
    kept = box.add(["/usr/bin/postgres"], parent=inner)
    assert [(report["kind"], report["count"], report["pids"]) for report in box.run()[1]["reports"]] == [("kept_child", 1, [kept])]
    assert box.stopped() == []


@pytest.mark.parametrize("options", [("--name", "one"), ("--name=one",)])
def test_an_app_session_with_a_name_is_left_alone(box: FakeProcesses, options: tuple[str, ...]) -> None:
    session = box.session(options=options)
    box.add(["node"], parent=session)
    assert box.stopped() == []


def test_an_idle_session_that_the_job_runs_in_is_left_alone(box: FakeProcesses) -> None:
    session = box.session()
    box.table[OWN]["parent"] = box.add(["bash"], parent=session)
    box.add(["node"], parent=session)
    assert box.run()[1]["reports"] == []
    assert box.stopped() == []


def test_an_idle_session_with_another_users_process_below_it_is_left_alone(box: FakeProcesses) -> None:
    shell = box.chain(["bash"], ["timeout", "9"], parent=box.session())
    sudo = box.add(["sudo", "sleep", "9"], parent=shell, uid=ROOT)
    box.add(["sleep", "9"], parent=sudo, uid=ROOT)
    box.add(["node"], parent=shell)
    assert [(report["kind"], report["program"], report["pids"]) for report in box.run()[1]["reports"]] == [("kept_child", "sudo", [sudo])]
    assert box.stopped() == []


@pytest.mark.parametrize("option", ["-e", "--eval", "-p", "--print", "-pe", "--eval=", "--print="])
@pytest.mark.parametrize("before", [[], ["--require", "/x/hook.js"]])
def test_code_given_to_node_is_never_shown_and_names_no_program(box: FakeProcesses, before: list[str], option: str) -> None:
    session = box.session()
    code = f"open('/x/{PRIVATE}')"
    node = box.add(["/usr/bin/node", *before, *([option + code] if option.endswith("=") else [option, code]), "/x/bin/codex"], parent=session)
    assert {row["pid"]: row["program"] for row in box.run()[1]["stopped"]}[node] == "node"
    assert box.stopped() == [session, node]


@pytest.mark.parametrize("options", [[], ["-r", "/x/hook.js"], ["--require", "/x/hook.js"], ["--import", "/x/hook.js"]], ids=str)
def test_node_is_named_after_its_script(box: FakeProcesses, options: list[str]) -> None:
    node = box.add(["node", *options, "/x/server.js", PRIVATE], parent=box.session())
    assert "server" in {row["pid"]: row["program"] for row in box.run()[1]["stopped"]}[node]


# --- at most 40 in a run ---


def _pids(rows: list[dict[str, Any]]) -> list[int]:
    return [row["pid"] for row in rows]


@pytest.mark.parametrize("count", [40, 41, 90])
def test_a_run_stops_40_processes_and_the_next_run_goes_on(box: FakeProcesses, count: int) -> None:
    due = list(range(20_000, 20_000 + count))
    for pid in reversed(due):  # they are listed in another order than their PIDs
        box.add(WATCHER, pid=pid, mb=900)
    _, planned = box.run()
    assert (planned["reports"], sorted(_pids(planned["deferred"]))) == ([], due[40:])  # what is left over isn't reported as large or as copies
    assert all(set(row) == set(planned["stopped"][0]) and (row["rule"], row["mb"]) == ("gdocs_helper_orphaned", 900) for row in planned["deferred"])
    for start in range(0, count, 40):
        assert box.stopped() == due[start : start + 40]
    assert box.stopped() == []


def _session_with_children(box: FakeProcesses, children: int, *, first_child: int) -> list[int]:
    """An idle session and what it started, at two depths, with PIDs from first_child on."""
    session = parent = box.session()
    started = [box.add(["node"], parent=session if number % 2 else parent, pid=first_child + number) for number in range(children)]
    return [session, *started]


@pytest.mark.parametrize(("orphans", "fits"), [(35, True), (36, False)])
def test_a_session_is_never_split_and_nothing_after_it_goes_first(box: FakeProcesses, orphans: int, fits: bool) -> None:
    before = [box.add(WATCHER) for _ in range(orphans)]
    session = _session_with_children(box, 4, first_child=500)  # the PIDs of what it started are the lowest of all
    after = [box.add(WATCHER), box.add(["/usr/libexec/gvfsd-http"], mb=400)]
    now, later = (before + session, after) if fits else (before, session + after)
    assert sorted(_pids(box.run()[1]["deferred"])) == sorted(later)
    assert box.stopped() == sorted(now)
    assert box.stopped() == sorted(later)


def test_a_session_that_started_more_than_40_processes_is_stopped_whole_if_it_is_the_first(box: FakeProcesses) -> None:
    session = _session_with_children(box, 50, first_child=20_000)
    after = box.add(WATCHER)
    assert box.stopped() == sorted(session)
    assert box.signaled[0] == session[0]
    assert box.stopped() == [after]


# --- how a process is stopped ---


def test_a_new_process_with_the_same_pid_is_left_alone(box: FakeProcesses) -> None:
    orphan = box.add(WATCHER)
    box.after_list = [lambda: box.replace(orphan)]
    code, output = box.run("--apply")
    assert (code, box.signaled, output["reports"]) == (0, [], []) and orphan in box.table


@pytest.mark.parametrize("reused", ["session", "child"])
def test_a_pid_that_is_used_again_while_a_session_stops(box: FakeProcesses, reused: str) -> None:
    session = box.session()
    child, other = box.add(["node"], parent=session), box.add(["node"], parent=session)
    if reused == "session":
        box.on_exit[session] = lambda: box.add(["node"], pid=session, age=SECOND) and None
    else:
        box.on_exit[session] = lambda: box.replace(child)
    code, output = box.run("--apply")
    assert (code, output["reports"]) == (0, [])
    assert sorted(box.signaled) == ([session, child, other] if reused == "session" else [session, other])
    assert (session if reused == "session" else child) in box.table


def test_a_process_may_take_a_while_to_stop(box: FakeProcesses) -> None:
    orphan = box.add(WATCHER)
    box.seconds_to_stop[orphan] = 15
    assert box.stopped() == [orphan]


def test_a_session_that_ignores_the_signal_keeps_what_it_started(box: FakeProcesses) -> None:
    session, orphan = box.session(), box.add(WATCHER)
    child = box.add(["node"], parent=session)
    box.seconds_to_stop[session] = None
    _, output = box.run("--apply")
    assert [report["kind"] for report in output["reports"]] == ["ignored_stop"]
    assert sorted(box.signaled) == sorted([session, orphan]) and {session, child} <= set(box.table)
    assert [row["pid"] for row in output["stopped"]] == [orphan]
    assert len(box.messages) == 1 and all(word in box.messages[0] for word in ("ignored_stop", "signal", "still"))


def test_an_orphan_that_ignores_the_signal_is_waited_for_20_seconds(box: FakeProcesses) -> None:
    orphan = box.add(WATCHER)
    box.seconds_to_stop[orphan] = None
    _, output = box.run("--apply")
    assert (output["stopped"], box.signaled) == ([], [orphan]) and [report["kind"] for report in output["reports"]] == ["ignored_stop"]
    assert 15 < box.elapsed <= 21


def test_a_process_that_ignores_the_signal_is_no_error(box: FakeProcesses) -> None:
    box.seconds_to_stop[box.add(WATCHER)] = None
    code, output = box.run("--apply")
    assert (code, output["output_state"]) == (0, "done")


@pytest.mark.parametrize("refusing", ["session", "orphan"])
def test_a_signal_that_is_not_permitted_is_an_error_and_the_rest_is_stopped(box: FakeProcesses, refusing: str) -> None:
    session, orphan = box.session(), box.add(WATCHER)
    child = box.add(["node"], parent=session)
    box.refuses.add(session if refusing == "session" else orphan)
    code, output = box.run("--apply")
    assert code == 2
    assert sorted(box.signaled) == ([orphan] if refusing == "session" else [session, child])
    assert sorted(row["pid"] for row in output["stopped"]) == sorted(box.signaled)


@pytest.mark.parametrize("ends", [True, False])
@pytest.mark.parametrize("lists", [1, 2, 3, 5, 20])
def test_processes_that_cannot_be_listed_after_a_signal(box: FakeProcesses, lists: int, ends: bool) -> None:
    session, orphan = box.session(), box.add(WATCHER)
    child = box.add(["node"], parent=session)
    box.seconds_to_stop = {session: 0.1 if ends else None, orphan: None, child: None}
    box.after_list = [*[lambda: None] * lists, *[_fail] * 500]
    box.swap = 60
    code, output = box.run("--apply")
    assert code == 2 and (ends or child not in box.signaled)
    assert all(re.search(rf"\b{pid}\b", " ".join(output["reasons"])) for pid in box.signaled)
    assert not {row["pid"] for row in output.get("stopped", [])} & set(box.signaled)
    assert "ignored_stop" not in [report["kind"] for report in output.get("reports", [])]
    assert len(box.messages) == 1 and "swap_high" in box.messages[0]  # the rest is still done


def _fail() -> None:
    raise OSError("no /proc")


@pytest.mark.parametrize("arguments", [(), ("--apply",)])
@pytest.mark.parametrize("unknown", ["processes", "swap"])
def test_if_the_processes_or_the_swap_cannot_be_read_nothing_is_stopped(box: FakeProcesses, unknown: str, arguments: tuple[str, ...]) -> None:
    box.add(WATCHER)
    if unknown == "swap":
        box.swap = OSError("no /proc/meminfo")
    else:
        box.after_list = [_fail] * 500
    assert box.run(*arguments)[0] == 2 and box.signaled == []


# --- reports ---


def test_large_old_processes_are_reported_once_for_each_program(box: FakeProcesses) -> None:
    large = [box.add(["/usr/bin/bigd", PRIVATE], mb=mb, age=age, uid=uid) for mb, age, uid in ((600, 9 * DAY, ROOT), (700, 4 * DAY, ME))]
    box.add(["/usr/bin/bigd"], mb=500, age=20 * DAY)
    box.add(["/usr/bin/bigd"], mb=900, age=3 * DAY)
    (report,) = box.reports("large_old")
    assert (report["program"], report["count"], report["mb"], report["pids"]) == ("bigd", 2, 700, large) and report["days"] == pytest.approx(9, abs=0.1)
    assert box.stopped() == []


def test_what_a_rule_stops_is_not_reported_again(box: FakeProcesses) -> None:
    session = box.session()
    box.table[session]["mb"] = 900
    due = [box.add(["/usr/libexec/gvfsd-http"], mb=900), *(box.add(WATCHER, mb=900) for _ in range(9)), box.add(["node"], parent=session, mb=900), session]
    assert box.run()[1]["reports"] == []
    assert box.stopped() == sorted(due)


@pytest.mark.parametrize(("copies", "age", "uid", "reported"), [(6, DAY, ME, 1), (5, DAY, ME, 0), (9, DAY - SECOND, ME, 0), (9, DAY, ROOT, 0)])
def test_copies_without_a_session(box: FakeProcesses, copies: int, age: timedelta, uid: int, reported: int) -> None:
    pids = [box.add(["/usr/bin/helperd", PRIVATE], age=age, uid=uid) for _ in range(copies)]
    reports = box.reports("many_copies")
    assert [(report["program"], report["count"], report["pids"]) for report in reports] == [("helperd", copies, pids)] * reported


@pytest.mark.parametrize("program", ["claude", "/x/bin/codex"])
@pytest.mark.parametrize(("sessions", "copies", "reported"), [(12, 1, 0), (1, 6, 0), (1, 7, 1), (3, 3, 1)])
def test_one_copy_under_each_session_is_not_extra(box: FakeProcesses, program: str, sessions: int, copies: int, reported: int) -> None:
    for _ in range(sessions):
        session = box.add([program])
        for _ in range(copies):
            box.add(["/usr/bin/helperd"], parent=box.add(["bash"], parent=session))
    assert len(box.reports("many_copies")) == reported


def test_shells_and_agents_do_not_count_as_copies(box: FakeProcesses) -> None:
    for argv in (["bash"], ["/bin/sh"], ["tmux"], ["/usr/sbin/sshd"], ["/usr/lib/systemd/systemd"], ["claude"], ["codex"]):
        for _ in range(9):
            box.add(argv)
    assert box.run()[1]["reports"] == []


@pytest.mark.parametrize(("percent", "reported"), [(50, 0), (50.04, 1), (50.5, 1), (90, 1)])
def test_high_swap(box: FakeProcesses, percent: float, reported: int) -> None:
    box.swap = percent
    reports = box.reports("swap_high")
    assert [(r["program"], r["count"], r["mb"], r["days"]) for r in reports] == [("swap", 1, 0, 0)] * reported
    assert [report["percent"] for report in reports] == [round(percent, 1)] * reported


# --- messages and files ---


def test_only_new_reports_are_sent_and_one_that_comes_back_is_new(box: FakeProcesses) -> None:
    box.swap = 60
    code, output = box.run("--apply")
    assert (code, output["output_state"], output["changed"], len(box.messages)) == (0, "done", True, 1) and "swap_high" in box.messages[0]
    assert json.loads(box.reported.read_text()) == [["swap_high", "swap"]]
    box.swap = 80
    code, output = box.run("--apply")
    assert (code, output["output_state"], output["changed"], box.messages) == (0, "done", False, []) and len(output["reports"]) == 1
    big = box.add(["/usr/bin/bigd"], mb=600)
    box.run("--apply")
    assert len(box.messages) == 1 and "bigd" in box.messages[0] and "swap_high" not in box.messages[0]
    box.exit(big)
    big = box.add(["/usr/bin/bigd"], mb=600)  # another process of the same program is not a new report
    assert box.run("--apply")[1]["changed"] is False and box.messages == []
    box.exit(big)
    assert box.run("--apply")[1]["changed"] is True and box.messages == []
    box.add(["/usr/bin/bigd"], mb=600)
    box.run("--apply")
    assert len(box.messages) == 1 and "bigd" in box.messages[0]


def test_a_run_without_apply_says_that_a_cleared_report_changes_the_file(box: FakeProcesses) -> None:
    box.swap = 60
    box.run("--apply")
    box.swap = 10
    _, output = box.run()
    assert (output["output_state"], output["stopped"], output["reports"], output["changed"]) == ("nothing_found", [], [], True)
    assert len(output["planned_actions"]) == 1 and box.updates(output["planned_actions"])
    box.run("--apply")
    _, output = box.run()
    assert (output["changed"], output["planned_actions"]) == (False, [])


def test_the_message_says_how_many_programs_were_deferred(box: FakeProcesses) -> None:
    for _ in range(40 + 40 + 40 + 37):
        box.add(WATCHER)
    box.run("--apply")
    assert box.messages == []  # deferred programs alone aren't told
    box.swap = 60
    for deferred in (77, 37, 0):
        _, output = box.run("--apply")
        assert len(output["deferred"]) == deferred
        assert [bool(re.search(r"(?<!\w)77(?!\w)", message)) for message in box.messages] == [True] * (deferred == 77)
    box.swap = 10
    box.run("--apply")
    box.swap = 60
    box.run("--apply")
    assert len(box.messages) == 1 and not re.search(r"(?<!\w)(77|0)(?!\w)|deferred", box.messages[0])


@pytest.mark.parametrize("told", ["maintenance__contract", "section 13", "owner", "nn-leader", "again"])
def test_the_message_tells_its_reader_what_to_do(box: FakeProcesses, told: str) -> None:
    box.swap = 60
    box.run("--apply")
    assert told in box.messages[0]


@pytest.mark.parametrize(
    "result",
    [(1, '{"sent": []}'), (2, "oops"), FileNotFoundError("python"), subprocess.TimeoutExpired("python", 60)],
    ids=["refused", "unreadable", "missing", "timeout"],
)
def test_a_report_whose_message_failed_is_sent_by_the_next_run(box: FakeProcesses, result: tuple[int, str] | Exception) -> None:
    orphan = box.add(WATCHER)
    box.swap, works, box.send_result = 60, box.send_result, result
    assert box.run("--apply")[0] == 2 and box.signaled == [orphan]
    box.send_result = works
    assert box.run("--apply")[0] == 0 and len(box.messages) == 1 and "swap_high" in box.messages[0]
    assert box.run("--apply")[0] == 0 and box.messages == []


@pytest.mark.parametrize("content", [b"", b"{oops", b"{}", b"null", b"[1]", b'[["swap_high"]]', b'["ab"]', b'[["swap_high", 1]]', b"\xff\xfe"])
def test_a_damaged_file_of_reports_ends_the_run_and_is_kept(box: FakeProcesses, content: bytes) -> None:
    box.state.mkdir(parents=True)
    box.reported.write_bytes(content)
    box.swap = 60
    box.add(WATCHER)
    for arguments, lines in (((), 0), (("--apply",), 1)):
        code, output = box.run(*arguments)
        assert (code, box.signaled, box.messages, box.reported.read_bytes()) == (2, [], [], content)
        assert any("delete" in reason.lower() and box.reported.name in reason for reason in output["reasons"])
        assert (len(box.log.read_text().splitlines()) if box.log.exists() else 0) == lines


@NOT_ROOT
def test_a_file_of_reports_that_cannot_be_opened_ends_the_run(box: FakeProcesses) -> None:
    box.add(WATCHER)
    box.state.mkdir(parents=True)
    box.reported.write_text("[]")
    box.reported.chmod(0)
    assert box.run("--apply")[0] == 2 and box.signaled == []


def test_each_run_with_apply_adds_one_line_to_the_log(box: FakeProcesses) -> None:
    orphan = box.add(WATCHER)
    box.run("--apply")
    box.run("--apply")
    first, second = (json.loads(line) for line in box.log.read_text().splitlines())
    assert set(first) >= OUTPUT_FIELDS | {"time"} and datetime.fromisoformat(first["time"]).tzinfo
    assert ([row["pid"] for row in first["stopped"]], second["stopped"]) == ([orphan], [])
    assert (first["output_state"], first["changed"], second["output_state"]) == ("done", True, "nothing_found")


@NOT_ROOT
def test_files_that_cannot_be_written_are_an_error_and_the_rest_is_done(box: FakeProcesses) -> None:
    orphan = box.add(WATCHER)
    box.swap = 60
    box.state.mkdir(parents=True)
    box.state.chmod(0o555)
    try:
        code, _ = box.run("--apply")
    finally:
        box.state.chmod(0o755)
    assert (code, box.signaled, len(box.messages)) == (2, [orphan], 1)


def test_dry_run_is_the_same_as_no_option(box: FakeProcesses) -> None:
    box.add(WATCHER)
    box.swap = 60
    assert box.run("--dry-run") == box.run()


@pytest.mark.parametrize(
    ("arguments", "code"),
    [(["--help"], 0), (["--nope"], 2), (["--appl"], 2), (["--dry"], 2), (["extra"], 2), (["--apply", "--dry-run"], 2), (["--dry-run", "--apply"], 2)],
    ids=str,
)
def test_usage(box: FakeProcesses, arguments: list[str], code: int) -> None:
    box.add(WATCHER)
    with pytest.raises(SystemExit) as stopped:
        box.run(*arguments)
    assert (stopped.value.code, box.signaled) == (code, [])
    if code:
        printed = box.capsys.readouterr()
        assert printed.out == "" and printed.err
