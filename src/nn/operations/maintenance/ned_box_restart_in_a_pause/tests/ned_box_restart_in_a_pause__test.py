"""ned_box_restart_in_a_pause: whatever a restart of ned-box would interrupt is found, and what always runs there is no blocker."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.leftover_processes_stop.ned_box_processes import Process
from nn.operations.maintenance.ned_box_restart_in_a_pause.ned_box_restart_in_a_pause import PausePaths, run_ned_box_restart_in_a_pause_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.made_up_transcripts__common import PEER, Record, queued_record, user_record

ROOT, ME, GATE = 0, 1000, 1001
PYTHON = "/home/u/NN/.venv/bin/python"
LAUNCH_TEXT = "Start up as alpha_manager.\n\nThe text above this line came from named_agent_start's launch command; the user did not type it."


class QuietBox:
    """ned-box in a pause: only what always runs there, or doesn't count. The fakes accept only commands that look."""

    def __init__(self, folder: Path, sockets_folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.sockets_folder, self.capsys = folder / "home", sockets_folder, capsys
        self.now = datetime(2026, 12, 28, 16, 10, tzinfo=UTC)
        self.log = self.home / ".local/state/NN_logs/operations/maintenance/ned_box_restart_in_a_pause/looks.jsonl"
        self.mark = folder / "reboot-required"
        self.sockets: list[socket.socket] = []
        self.failures: dict[str, Exception | tuple[int, str]] = {}  # a program, and how it fails
        self.livepatch_exit_code = 1
        self.processes: list[Process] = []
        self.write(".config/nn-agents/nn-agents.json", json.dumps({"agents": {"alpha_manager": {"harness": "claude"}, "beta_manager": {"harness": "claude"}}}))

        self.session("alpha_manager", "idle")
        self.said("alpha_manager", 1, user_record(LAUNCH_TEXT), user_record(PEER.format("Please look."), origin="peer"))
        self.said("alpha_manager", 31, user_record("How far are you?"))
        self.ended("alpha_manager", 20, user_wrote=31)
        self.session("beta_manager", "busy", listens=False, session_id="id-closed")  # it crashed: its file and its socket are still there
        self.said("closed", 1, user_record("Are you there?"))
        self.write(".claude/sessions/7.json", json.dumps({"sessionId": "s7", "name": "beta_manager", "status": "busy"}))
        self.write(".claude/sessions/8.json", "{half")

        self.tmux = ["alpha_manager", "alpha_manager-quiet-park", "beta_manager-automatic-park", "fleet-anchor"]
        self.containers: list[str] = []
        self.units = [
            self.unit("nn-named-agent-wake-daemon.service"),
            self.unit("nn-doc-change-watcher.service"),
            self.unit("nn-ned-box-restart-in-a-pause.service", "activating"),
            self.unit("nn-old-job.service", "failed"),
            self.unit("nn-maintenance.timer"),
            self.unit("run-r13.timer", description="[systemd-run] /usr/bin/true"),
            self.unit("gvfs-daemon.service"),
        ]
        self.inhibitors = [["sleep:shutdown", "a", "b", "delay", ME, 5], ["sleep:handle-power-key", "a", "b", "block", ME, 6]]
        self.run_program("/sbin/init", uid=ROOT)
        self.run_program("/usr/bin/python3", "/usr/share/unattended-upgrades/unattended-upgrade-shutdown", "--wait-for-signal", uid=ROOT)
        self.run_program("claude", "--name=alpha_manager", "--append-system-prompt-file", "/home/u/pytest -p codex exec.md")
        self.over_ssh("pts/1", ["-bash"])
        self.over_ssh("pts/2", ["-bash"], ["tmux", "attach", "-t", "=alpha_manager"])
        self.over_ssh("pts/3", ["tmux", "attach", "-t", "=alpha_manager"])
        self.over_ssh("notty", ["bash", "-c", "tmux attach"], ["tmux", "attach"])

    def write(self, path: str, *lines: str) -> None:
        (self.home / path).parent.mkdir(parents=True, exist_ok=True)
        (self.home / path).write_text("".join(f"{line}\n" for line in lines))

    def session(self, name: str, status: str, *, listens: bool = True, session_id: str = "", **more_fields: object) -> None:
        path = self.sockets_folder / f"{len(self.sockets)}.sock"
        opened = socket.socket(socket.AF_UNIX)
        opened.bind(str(path))
        if listens:
            opened.listen(8)
        self.sockets.append(opened)
        fields = {"sessionId": session_id or f"id-{name}", "name": name, "status": status, "messagingSocketPath": str(path)} | more_fields
        self.write(f".claude/sessions/{len(self.sockets)}.json", json.dumps(fields))

    def said(self, session: str, minutes: float, *records: Record) -> None:
        """Add to a session's transcript what was said so many minutes ago. The oldest records come first in a real one."""
        path = self.home / f".claude/projects/-h-{session}/id-{session}.jsonl"
        at = (self.now - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
        lines = [json.dumps({"uuid": f"u{minutes}-{number}", "timestamp": at} | record) for number, record in enumerate(records)]
        old = path.read_text().splitlines() if path.exists() else []
        self.write(str(path.relative_to(self.home)), *sorted([*old, *lines], key=lambda line: str(json.loads(line)["timestamp"])))

    def ended(self, agent: str, minutes: float, user_wrote: float) -> None:
        """An agent's earlier session, which began long ago and ended so many minutes ago, and when the user last wrote there."""
        self.list_sessions(agent, minutes, {"event": "end", "session_id": "id-earlier"})
        self.said("earlier", user_wrote, user_record("One more thing."))

    def crashed(self, agent: str, minutes: float, user_wrote: float, **new_session: str | None) -> None:
        """An agent's earlier session, which crashed: only the start of the next one, so many minutes ago, tells of it."""
        self.list_sessions(agent, minutes, {"event": "start", "previous_session_id": "id-earlier"} | new_session)
        self.said("earlier", user_wrote, user_record("One more thing."))

    def cleared(self, agent: str, user_wrote: float) -> None:
        """An agent's session, which began long ago and got a new ID by /clear: the list still ends with the old ID."""
        self.list_sessions(agent, 900, {"event": "start", "session_id": "id-earlier"})
        self.said("earlier", user_wrote, user_record("One more thing."))

    def list_sessions(self, agent: str, minutes: float, last_event: dict[str, str | None]) -> None:
        """Write an agent's session list: a session that began long ago, lines without IDs, and what happened so many minutes ago."""
        events: list[tuple[float, dict[str, str | None]]] = [
            (900, {"event": "start", "session_id": "id-earlier", "previous_session_id": None}),
            (minutes, {"event": "start", "session_id": None, "previous_session_id": None}),
            (minutes, {"event": "end"}),
            (minutes, last_event),
        ]
        lines = [json.dumps({"at": (self.now - timedelta(minutes=age)).isoformat()} | event) for age, event in events]
        self.write(f".local/state/nn-agents/{agent}/session_list.jsonl", *lines)

    def copy_transcript(self, session: str, folder: str, *, minutes_old: float) -> None:
        """Copy a session's transcript, as it is now, to another folder, last written so many minutes ago."""
        path = f".claude/projects/{folder}/id-{session}.jsonl"
        self.write(path, *(self.home / f".claude/projects/-h-{session}/id-{session}.jsonl").read_text().splitlines())
        written = (self.now - timedelta(minutes=minutes_old)).timestamp()
        os.utime(self.home / path, (written, written))

    @staticmethod
    def unit(name: str, active: str = "active", description: str = "A job") -> dict[str, str]:
        return {"unit": name, "load": "loaded", "active": active, "sub": "running" if active == "active" else active, "description": description}

    def run_program(self, *argv: str, parent: int = 1, uid: int = ME) -> int:
        pid = len(self.processes) + 1
        self.processes.append(Process(pid=pid, parent=parent, start=str(pid), uid=uid, argv=argv, mb=1.0, age=timedelta(minutes=5), unit="u"))
        return pid

    def over_ssh(self, terminal: str, *programs: list[str]) -> int:
        """Start programs over ssh, each below the one before it, and give the pid of the last."""
        parent = self.run_program("sshd-session: u [priv]", uid=ROOT)
        parent = self.run_program(f"sshd-session: u@{terminal}", parent=parent)
        for argv in programs:
            parent = self.run_program(*argv, parent=parent)
        return parent

    def side_by_side(self, parent: int, *programs: list[str]) -> None:
        for argv in programs:
            self.run_program(*argv, parent=parent)

    def list_processes(self) -> list[Process]:
        if isinstance(failure := self.failures.get("processes"), Exception):
            raise failure
        return self.processes

    def run(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        program = Path(command[0]).name
        failure = self.failures.get(program)
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return subprocess.CompletedProcess(command, *failure, "it failed")
        if program == "canonical-livepatch":
            assert command == ["/snap/bin/canonical-livepatch", "kernel-upgrade-required"]
            return subprocess.CompletedProcess(command, self.livepatch_exit_code, "", "")
        if program == "tmux":
            assert "list-sessions" in command
            return subprocess.CompletedProcess(command, 0, "".join(f"{name}\n" for name in self.tmux), "")
        if program == "systemctl":
            assert {"--user", "list-units", "--output=json"} <= set(command)
            wanted = {name: values.split(",") for name, _, values in (option.partition("=") for option in command) if name in ("--state", "--type")}
            listed = [
                unit
                for unit in self.units
                if ("--state" not in wanted or {unit["active"], unit["sub"]} & set(wanted["--state"]))
                and ("--type" not in wanted or unit["unit"].rpartition(".")[2] in wanted["--type"])
            ]
            return subprocess.CompletedProcess(command, 0, json.dumps(listed), "")
        if program == "docker":
            assert command[1] == "ps"
            return subprocess.CompletedProcess(command, 0, "".join(f"{name}\n" for name in self.containers), "")
        assert program == "busctl" and "ListInhibitors" in command, command
        return subprocess.CompletedProcess(command, 0, json.dumps({"type": "a(ssssuu)", "data": [self.inhibitors]}), "")

    def look(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        code = run_ned_box_restart_in_a_pause_cli(
            list(arguments),
            paths=PausePaths(home=self.home),
            now=self.now,
            run=self.run,
            list_processes=self.list_processes,
            gate_uid=GATE,
            mark=self.mark,
        )
        return code, read_command_output("ned_box_restart_in_a_pause", code, *self.capsys.readouterr())

    def blockers(self) -> list[dict[str, str]]:
        code, output = self.look()
        found: list[dict[str, str]] = output["blockers"]
        assert (code, output["output_state"]) == (0, "no_pause" if found else "pause")
        return found


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Iterator[QuietBox]:
    with tempfile.TemporaryDirectory() as sockets_folder:  # a socket's path must be short, and tmp_path may not be
        quiet = QuietBox(tmp_path, Path(sockets_folder), capsys)
        yield quiet
        for opened in quiet.sockets:
            opened.close()


def test_a_pause_is_logged_and_a_dry_run_writes_nothing(box: QuietBox) -> None:
    code, output = box.look("--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"], len(output["planned_actions"])) == (0, "pause", True, True, 1)
    assert output["blockers"] == output["restart_reasons"] == [] and not box.log.exists()
    looks = [box.look()[1]]
    box.containers.append("web")
    box.mark.touch()
    box.livepatch_exit_code = 0
    looks.append(box.look()[1])
    assert all(look["changed"] and "planned_actions" not in look for look in looks) and [look["output_state"] for look in looks] == ["pause", "no_pause"]
    reasons = looks[1]["restart_reasons"]
    assert len(reasons) == 2 and str(box.mark) in reasons and any("Livepatch" in reason for reason in reasons)
    lines = [json.loads(line) for line in box.log.read_text().splitlines()]
    assert lines == [{key: look[key] for key in ("time", "blockers", "restart_reasons")} for look in looks]
    assert datetime.fromisoformat(lines[0]["time"]) == box.now


Change = Callable[[QuietBox], object]


def the_user_wrote_in_a_session_with_copies(box: QuietBox) -> None:
    """The user wrote in the current session and the one before it. Copies of the transcript lie in folders before and after its own."""
    box.copy_transcript("alpha_manager", "-a", minutes_old=60)
    box.copy_transcript("alpha_manager", "-z", minutes_old=60)
    box.said("alpha_manager", 12, user_record("Go on."))
    box.copy_transcript("alpha_manager", "-b", minutes_old=12)
    box.ended("alpha_manager", 15, user_wrote=29)


# What would be interrupted, the kind of its one blocker, and words that the blocker must have.
BLOCKERS: dict[str, tuple[Change, str, str]] = {
    "a full hour": (lambda box: setattr(box, "now", box.now + timedelta(minutes=50)), "hour_start", ""),
    "9 minutes after it": (lambda box: setattr(box, "now", box.now + timedelta(minutes=59, seconds=59)), "hour_start", ""),
    "a busy agent": (lambda box: box.session("beta_manager", "busy"), "session_busy", "beta_manager"),
    "an agent whose shell runs": (lambda box: box.session("beta_manager", "shell"), "session_shell", "beta_manager"),
    "an agent that waits": (lambda box: box.session("beta_manager", "waiting"), "session_waiting", "beta_manager"),
    "an idle session of no agent": (lambda box: box.session("my-own", "idle"), "session_of_no_agent", ""),
    "an agent starts": (lambda box: box.tmux.append("beta_manager"), "agent_starts", "beta_manager"),
    "an agent's start has no tmux session yet": (
        lambda box: box.run_program(PYTHON, "-m", "nn.agent_systems.named_agents.named_agent_start", "beta_manager"),
        "agent_starts",
        "",
    ),
    "an agent parks": (lambda box: box.tmux.append("beta_manager-park"), "agent_parks", "beta_manager"),
    "the user wrote": (lambda box: box.said("alpha_manager", 29, user_record("Go on.")), "user_writes", "alpha_manager"),
    "the user wrote while it worked": (lambda box: box.said("alpha_manager", 29, queued_record("Go on.")), "user_writes", "alpha_manager"),
    "the user wrote before a hand-off": (lambda box: box.ended("alpha_manager", 5, user_wrote=29), "user_writes", "alpha_manager"),
    "the user wrote before a crash": (
        lambda box: box.crashed("alpha_manager", 5, user_wrote=29, session_id="id-alpha_manager"),
        "user_writes",
        "alpha_manager",
    ),
    "the same, and the new session has no ID": (
        lambda box: box.crashed("alpha_manager", 5, user_wrote=29, session_id=None),
        "user_writes",
        "alpha_manager",
    ),
    "the user wrote before a /clear": (lambda box: box.cleared("alpha_manager", user_wrote=29), "user_writes", "alpha_manager"),
    "the user wrote in two sessions of an agent, one with copies": (the_user_wrote_in_a_session_with_copies, "user_writes", "alpha_manager"),
    "the merge gate": (
        lambda box: (box.run_program("uv", "run", "merge", uid=GATE), box.run_program("codex", "exec", uid=GATE), box.run_program("pytest", uid=GATE)),
        "merge_gate",
        "",
    ),
    "apt": (lambda box: box.run_program("apt", "upgrade", uid=ROOT), "update", ""),
    "apt-get": (lambda box: box.run_program("/usr/bin/apt-get", "install", "x", uid=ROOT), "update", ""),
    "dpkg": (lambda box: box.run_program("/usr/bin/dpkg", "--configure", "-a", uid=ROOT), "update", ""),
    "unattended-upgrade": (lambda box: box.run_program("/usr/bin/python3", "/usr/bin/unattended-upgrade", uid=ROOT), "update", ""),
    "timeshift": (lambda box: box.run_program("timeshift", "--create", uid=ROOT), "snapshot", ""),
    "btrbk": (lambda box: box.run_program("/usr/bin/perl", "/usr/bin/btrbk", "run", uid=ROOT), "snapshot", ""),
    "a fetch by the Mac": (lambda box: box.run_program("tar", "--warning=no-file-ignored", "-cf", "-", "x"), "mac_fetch", ""),
    "pytest": (lambda box: box.run_program(PYTHON, "/home/u/NN/.venv/bin/pytest", "-n", "6"), "test_run", ""),
    "two runs of python -m pytest": (lambda box: [box.run_program(PYTHON, "-m", "pytest", "src") for _ in range(2)], "test_run", "2"),
    "claude -p": (lambda box: box.run_program("/home/u/.local/bin/claude", "--model", "x", "-p"), "model_run", ""),
    "codex exec": (lambda box: box.run_program("/usr/local/lib/codex/bin/codex", "exec", "--disable", "apps"), "model_run", ""),
    "agy -p": (lambda box: box.run_program("/home/u/.local/bin/agy", "--model", "x", "-p", "Review."), "model_run", ""),
    "agy --print": (lambda box: box.run_program("agy", "--print", "Review."), "model_run", ""),
    "a codex server": (lambda box: box.run_program("/usr/local/lib/codex/bin/codex", "app-server"), "codex_server", ""),
    "a codex session": (lambda box: box.run_program("codex"), "user_session", ""),
    "a session of the Claude app": (lambda box: box.run_program("/home/u/.claude/remote/ccd-cli/2.1.300", "--resume", "x"), "user_session", ""),
    "an editor in a terminal": (lambda box: box.over_ssh("pts/4", ["-bash"], ["vim", "notes"]), "user_shell", ""),
    "an editor beside tmux": (lambda box: box.side_by_side(box.over_ssh("pts/4", ["-bash"]), ["vim", "notes"], ["tmux", "attach"]), "user_shell", ""),
    "a command beside tmux": (
        lambda box: box.side_by_side(box.over_ssh("notty", ["bash", "-c", "x"]), ["tmux", "attach"], ["rsync", "--server"]),
        "ssh_command",
        "",
    ),
    "a command over ssh": (lambda box: box.over_ssh("notty", ["bash", "-c", "rsync --server"], ["rsync", "--server"]), "ssh_command", ""),
    "a running job": (lambda box: box.units.append(box.unit("nn-records-upload.service")), "nn_job", "nn-records-upload"),
    "a starting job": (lambda box: box.units.append(box.unit("nn-records-upload.service", "activating")), "nn_job", "nn-records-upload"),
    "a scope": (lambda box: box.units.append(box.unit("nn-trial.scope")), "nn_job", "nn-trial"),
    "a one-time job": (lambda box: box.units.append(box.unit("run-r12.service", description="[systemd-run] /usr/bin/sleep 9")), "one_time_job", ""),
    "a container": (lambda box: box.containers.append("web"), "container", "web"),
    "a hold": (lambda box: box.inhibitors.append(["idle:shutdown", "u", "a long copy", "block", ROOT, 9]), "hold", ""),
}


@pytest.mark.parametrize(("change", "kind", "words"), BLOCKERS.values(), ids=BLOCKERS.keys())
def test_everything_that_a_restart_would_interrupt_is_a_blocker(box: QuietBox, change: Change, kind: str, words: str) -> None:
    change(box)
    [blocker] = box.blockers()
    assert blocker["kind"] == kind and words in blocker["what"]


@pytest.mark.parametrize(
    "fields",
    [{"tmux": "beta_manager:@46.%46"}, {"tmux": "main:@1.%1", "formerNames": [{"name": "my-first"}, {"name": "beta_manager"}]}],
    ids=["by its tmux session", "by a former name"],
)
def test_a_renamed_session_is_still_its_agents(box: QuietBox, fields: dict[str, object]) -> None:
    box.tmux.append("beta_manager")
    box.session("my-topic", "idle", **fields)
    assert box.blockers() == []
    box.list_sessions("beta_manager", 5, {"event": "end", "session_id": "id-before"})
    box.said("before", 29, user_record("One more thing."))
    [blocker] = box.blockers()
    assert blocker["kind"] == "user_writes" and "beta_manager" in blocker["what"]
    box.session("my-topic-2", "busy", **fields)
    [busy] = [blocker for blocker in box.blockers() if blocker["kind"] != "user_writes"]
    assert busy["kind"] == "session_busy" and "beta_manager" in busy["what"]


def test_each_session_and_each_container_is_a_blocker_of_its_own(box: QuietBox) -> None:
    box.session("alpha_manager", "busy")
    box.session("beta_manager", "busy")
    box.containers += ["web", "db"]
    assert sorted(blocker["kind"] for blocker in box.blockers()) == ["container", "container", "session_busy", "session_busy"]


PROGRAMS_THAT_FAIL: list[tuple[str, Exception | tuple[int, str]]] = [
    ("tmux", (1, "")),
    ("tmux", subprocess.TimeoutExpired("tmux", 60)),
    ("systemctl", (1, "")),
    ("systemctl", (0, "{half")),
    ("docker", (1, "")),
    ("docker", FileNotFoundError("docker")),
    ("busctl", (1, "")),
    ("busctl", (0, "{half")),
]


@pytest.mark.parametrize(("program", "failure"), PROGRAMS_THAT_FAIL)
def test_what_cannot_be_looked_at_is_a_blocker_and_the_rest_is_still_looked_at(box: QuietBox, program: str, failure: Exception | tuple[int, str]) -> None:
    box.failures[program] = failure
    box.session("beta_manager", "busy")
    box.run_program("apt", "upgrade", uid=ROOT)
    other = "agent_parks" if program == "docker" else "container"
    box.containers.append("web")
    box.tmux.append("beta_manager-park")
    kinds = [blocker["kind"] for blocker in box.blockers()]
    assert kinds.count("unknown") == 1 and {"session_busy", "update", other} <= set(kinds)


def test_when_the_list_of_agents_cannot_be_read_it_is_no_pause(box: QuietBox) -> None:
    box.write(".config/nn-agents/nn-agents.json", "{half")
    box.run_program("apt", "upgrade", uid=ROOT)
    assert {"unknown", "update"} <= {blocker["kind"] for blocker in box.blockers()}


@pytest.mark.parametrize("failure", [3, FileNotFoundError("gone")], ids=["exit code 3", "missing"])
def test_when_livepatch_fails_the_reason_is_unknown_and_it_is_still_a_pause(box: QuietBox, failure: int | Exception) -> None:
    if isinstance(failure, int):
        box.livepatch_exit_code = failure
    else:
        box.failures["canonical-livepatch"] = failure
    code, output = box.look()
    assert (code, output["output_state"]) == (0, "pause")
    [reason] = output["restart_reasons"]
    assert reason.startswith("unknown")


def test_without_the_processes_or_the_log_it_is_an_error_and_no_pause(box: QuietBox) -> None:
    box.failures["processes"] = OSError("no /proc")
    code, output = box.look()
    assert (code, output["output_state"]) == (2, "error") and output["reasons"]
    box.failures.clear()
    box.log.mkdir(parents=True)
    code, output = box.look()
    assert (code, output["output_state"]) == (2, "error") and output["reasons"]
