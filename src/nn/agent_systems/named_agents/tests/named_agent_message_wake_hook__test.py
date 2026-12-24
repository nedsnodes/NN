"""Tests of the SendMessage hook, alone and against the resume daemon's side of the request files."""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from nn.agent_systems.named_agents import check_named_agents_remote_control
from nn.agent_systems.named_agents import named_agent_message_wake_hook as hook
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, WakeResult, decide, wake_named_agent
from nn.agent_systems.named_agents.named_agent_wake_requests import open_wake_requests_folder, read_wake_requests, refuse_wake_request

SETTINGS = Path(__file__).parents[5] / ".claude" / "settings.json"


class Machine:
    """A temporary machine: its sessions, NAME-park helpers and clock. on_sleep runs at each of the hook's waits."""

    def __init__(self, folder: Path, sockets: Path) -> None:
        self.paths = WakePaths(config=folder / "nn-agents.json", requests=folder / "requests", sessions=folder / "sessions")
        self.paths.config.write_text(json.dumps({"agents": {"agent_a": {}}, "mac_agents": ["agy"], "ned_box_ssh_destination": "user@box"}))
        self.paths.sessions.mkdir()
        self.sockets = sockets
        self.listeners: list[socket.socket] = []
        self.parking: set[str] = set()
        self.now = 1000.0
        self.on_sleep = lambda: None

    def start_session(self, name: str, **fields: str | None) -> None:
        listener = socket.socket(socket.AF_UNIX)
        path = self.sockets / f"{len(self.listeners)}.sock"
        listener.bind(str(path))
        listener.listen()
        self.listeners.append(listener)
        record = {"name": name, "messagingSocketPath": str(path), **fields}
        (self.paths.sessions / f"{len(self.listeners)}.json").write_text(json.dumps(record))

    def run(self, command, **options):
        assert command[:3] == ["tmux", "has-session", "-t"], command
        return subprocess.CompletedProcess(command, 0 if command[3].removeprefix("=").removesuffix("-park") in self.parking else 1)

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.on_sleep()

    def wake(self, name: str = "agent_a", **options) -> str | None:
        return wake_named_agent(name, "sender_b", self.paths, run=self.run, clock=lambda: self.now, sleep=self.sleep, **options).refusal

    def requests(self):
        return read_wake_requests(self.paths.requests, self.now)


@pytest.fixture
def machine(tmp_path):
    with tempfile.TemporaryDirectory() as sockets:  # a socket path must be short, and tmp_path may not be
        machine = Machine(tmp_path, Path(sockets))
        yield machine
        for listener in machine.listeners:
            listener.close()


def event(to, message="hi", permission_mode=None, **fields):
    tool_input = {"to": to, "message": message, **fields}
    return {"tool_name": "SendMessage", "tool_input": tool_input, "cwd": "/home/u/NN-worktrees/sender_b", "permission_mode": permission_mode}


def denial(*arguments, **options) -> str | None:
    """Why decide denies the send, or None if it lets it go."""
    decision = decide(*arguments, **options)
    if not decision or "updatedInput" in decision:
        return None
    assert decision["permissionDecision"] == "deny"
    return decision["permissionDecisionReason"].removeprefix("Message not sent. ")


def test_a_running_agent_gets_its_message_at_once_with_no_request(machine):
    machine.start_session("agent_a")
    machine.on_sleep = lambda: pytest.fail("it waited")
    assert machine.wake() is None
    assert not machine.paths.requests.exists()


def test_a_parked_agent_is_requested_and_the_send_waits_until_it_can_receive(machine):
    open_wake_requests_folder(machine.paths.requests)
    seen = []

    def daemon():
        seen.extend(machine.requests())
        if machine.now >= 1005 and not machine.listeners:
            machine.start_session("agent_a")

    machine.on_sleep = daemon
    assert machine.wake() is None
    assert machine.now == 1005
    assert {(request.name, request.sender) for request in seen} == {("agent_a", "sender_b")}
    assert machine.requests() == []


def test_a_parking_agent_is_not_messaged_though_its_old_session_is_live(machine):
    open_wake_requests_folder(machine.paths.requests)
    machine.start_session("agent_a")
    machine.parking.add("agent_a")

    def daemon():
        if machine.now >= 1025:
            machine.parking.clear()

    machine.on_sleep = daemon
    assert machine.wake() is None
    assert machine.now == 1025


def test_the_daemons_refusal_reaches_the_sender_and_the_request_is_withdrawn(machine):
    open_wake_requests_folder(machine.paths.requests)
    machine.on_sleep = lambda: refuse_wake_request(machine.requests()[0], "the cap. Send again in 5 min.")
    assert machine.wake() == "the cap. Send again in 5 min."
    assert [file.name for file in machine.paths.requests.iterdir()] == [hook.DAEMON_PID_FILE_NAME]


def test_two_senders_withdraw_only_their_own_requests(machine):
    open_wake_requests_folder(machine.paths.requests)
    other = machine.paths.requests / f"other{hook.REQUEST_SUFFIX}"
    hook.write_json_atomically(other, {"name": "agent_a", "sender": "sender_c", "expires_at": 9999})
    machine.on_sleep = lambda: machine.start_session("agent_a")
    assert machine.wake() is None
    assert [request.sender for request in machine.requests()] == ["sender_c"]


def test_an_agent_that_never_gets_ready_is_refused_before_the_settings_timeout(machine):
    open_wake_requests_folder(machine.paths.requests)
    reason = machine.wake()
    assert "couldn't receive a message within 180 s" in reason and "tmux capture-pane -p -t =agent_a:" in reason
    assert "of being asked to start" in reason
    assert machine.now - 1000 <= hook.WAKE_DEADLINE_S + hook.CHECK_EVERY_S
    assert machine.requests() == []


def test_an_agent_still_finishing_its_last_turn_at_the_deadline_is_said_to_be_parking(machine):
    open_wake_requests_folder(machine.paths.requests)
    machine.start_session("agent_a")
    machine.parking.add("agent_a")
    assert "finishing its last turn before it parks" in machine.wake()


@pytest.mark.parametrize("pid", [None, "", "999999999"])
def test_without_a_running_daemon_it_refuses_at_once(machine, pid):
    if pid is not None:
        machine.paths.requests.mkdir()
        (machine.paths.requests / hook.DAEMON_PID_FILE_NAME).write_text(pid)
    machine.on_sleep = lambda: pytest.fail("it waited")
    assert "systemctl --user status nn-named-agent-resume-daemon" in machine.wake()


def test_a_session_that_ended_or_whose_record_is_unreadable_cannot_receive(machine):
    machine.start_session("agent_a")
    machine.listeners[0].close()
    (machine.paths.sessions / "half.json").write_text('{"name": "agent_a", ')
    assert hook.find_live_session("agent_a", machine.paths.sessions) is None


def test_over_remote_control_it_waits_for_the_session_to_join(machine):
    open_wake_requests_folder(machine.paths.requests)
    machine.start_session("agent_a")
    record = machine.paths.sessions / "1.json"

    def join():
        if machine.now >= 1005:
            record.write_text(json.dumps({**json.loads(record.read_text()), "bridgeSessionId": "session_1"}))

    machine.on_sleep = join
    assert machine.wake(over_remote_control=True) is None
    assert machine.now == 1005


def test_a_running_agent_that_never_joins_remote_control_is_said_to_be_off_it(machine, monkeypatch):
    monkeypatch.setattr(hook, "CHECK_EVERY_S", 10)  # the test's session accepts no connection, so each check fills its queue
    open_wake_requests_folder(machine.paths.requests)
    machine.start_session("agent_a", bridgeSessionId=None)
    reason = machine.wake(over_remote_control=True)
    assert "agent_a is running on ned-box but isn't on Remote Control" in reason
    assert f"Run on ned-box: {check_named_agents_remote_control.COMMAND}\n" in reason
    assert "under not_connected, do what its reasons say" in reason and "under connected, send again once." in reason
    assert "If the check fails, or that send is refused too, tell agent_systems_manager." in reason
    assert machine.now >= 1000 + hook.WAKE_DEADLINE_S


def test_a_parked_agent_that_never_starts_is_not_said_to_be_off_remote_control(machine):
    open_wake_requests_folder(machine.paths.requests)
    assert "couldn't receive a message within 180 s" in machine.wake(over_remote_control=True)


@pytest.mark.parametrize("to", ["main", "agy", "some subagent", "bridge:session_01", "uds:/tmp/cc-socks/1.sock", "agent_a [xyz]", "", None])
def test_other_recipients_go_ahead_untouched(machine, to):
    def no_command(command, **options):
        pytest.fail(f"ran {command}")

    assert decide(event(to), machine.paths, no_command, platform="linux") is None


@pytest.mark.parametrize("to", ["agent_a", "agent_a [0ffba2]"])
def test_a_named_agent_is_woken_by_name_or_by_name_and_ref(machine, to):
    assert "agent_a isn't running" in denial(event(to), machine.paths, machine.run, platform="linux")


@pytest.mark.parametrize(("options", "sender"), [({}, "sender_b"), ({"sender": "a_timer"}, "a_timer")])
def test_the_request_names_the_sender_given_or_the_sessions_folder(machine, monkeypatch, options, sender):
    asked = []
    monkeypatch.setattr(hook, "wake_named_agent", lambda name, sender, *a, **k: asked.append(sender) or WakeResult({}))
    assert decide(event("agent_a"), machine.paths, machine.run, platform="linux", **options) is None
    assert asked == [sender]


def test_subscribing_to_an_idle_notice_wakes_no_one(machine):
    assert decide(event("agent_a", message=""), machine.paths, machine.run, platform="linux") is None


def test_an_unexpected_failure_denies_and_says_why(machine):
    machine.start_session("agent_a")

    def no_tmux(command, **options):
        raise FileNotFoundError("tmux")

    assert "FileNotFoundError: tmux" in denial(event("agent_a"), machine.paths, no_tmux, platform="linux")


def test_a_machine_without_a_config_does_nothing(tmp_path):
    assert decide(event("agent_a"), WakePaths(config=tmp_path / "none.json"), platform="linux") is None


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ('{"output_state": "can_receive", "reasons": []}', None),
        ('{"output_state": "not_a_named_agent", "reasons": []}', None),
        ('{"output_state": "refused", "reasons": ["the cap."]}', "the cap."),
        ('{"output_state": "error", "reasons": ["no tmux."]}', "no tmux."),
        ("", None),
    ],
)
def test_the_mac_asks_ned_box(machine, stdout, expected):
    commands = []

    def ssh(command, **options):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout, "")

    assert denial(event("agent_a"), machine.paths, ssh, platform="darwin") == expected
    assert commands[0][0] == "ssh" and commands[0][-2] == "user@box"
    assert commands[0][-1].endswith("--wake agent_a --sender sender_b --over-remote-control")


@pytest.mark.parametrize("to", ["main", "agy"])
def test_the_mac_does_not_ask_ned_box_about_recipients_of_its_own(machine, to):
    assert decide(event(to), machine.paths, lambda *a, **k: pytest.fail("ran ssh"), platform="darwin") is None


def test_the_mac_lets_the_send_go_when_ssh_fails_or_is_not_set_up(machine):
    def ssh(command, **options):
        raise subprocess.TimeoutExpired("ssh", 190)

    assert decide(event("agent_a"), machine.paths, ssh, platform="darwin") is None
    machine.paths.config.write_text("{}")
    assert decide(event("agent_a"), machine.paths, lambda *a, **k: pytest.fail("ran ssh"), platform="darwin") is None


@pytest.mark.parametrize("to", ["agent_a", "agent_a [0ffba2]"])
def test_the_send_goes_to_the_live_sessions_socket_with_every_other_field_kept(machine, to):
    machine.start_session("agent_a", bridgeSessionId="session_1")
    socket_path = json.loads((machine.paths.sessions / "1.json").read_text())["messagingSocketPath"]
    sent = event(to, permission_mode="bypassPermissions", summary="s", notify_when_idle=True)
    expected = {"to": f"uds:{socket_path}", "message": "hi", "summary": "s", "notify_when_idle": True}
    assert decide(sent, machine.paths, machine.run, platform="linux") == {"updatedInput": expected}


def test_the_address_is_the_checked_sessions_even_if_its_record_is_then_being_rewritten(machine, monkeypatch):
    machine.start_session("agent_a")
    find_live_session = hook.find_live_session

    def find_then_rewrite(name, sessions):
        session = find_live_session(name, sessions)
        (sessions / "1.json").write_text('{"name": ')
        return session

    monkeypatch.setattr(hook, "find_live_session", find_then_rewrite)
    decision = decide(event("agent_a", permission_mode="bypassPermissions"), machine.paths, machine.run, platform="linux")
    assert decision["updatedInput"]["to"].startswith("uds:/")


@pytest.mark.parametrize("permission_mode", ["auto", None])
def test_a_sender_in_another_permission_mode_keeps_the_name(machine, permission_mode):
    machine.start_session("agent_a")
    assert decide(event("agent_a", permission_mode=permission_mode), machine.paths, machine.run, platform="linux") is None


def test_a_live_session_that_is_not_a_named_agent_keeps_its_name(machine):
    machine.start_session("some_session")
    assert decide(event("some_session", permission_mode="bypassPermissions"), machine.paths, machine.run, platform="linux") is None


def run_script(machine, *arguments, stdin=""):
    home = machine.paths.config.parent  # with no .claude/sessions, so no real session is found
    command = ["python3", hook.__file__, "--config", str(machine.paths.config), "--requests-folder", str(machine.paths.requests), *arguments]
    return subprocess.run(command, input=stdin, capture_output=True, text=True, env={**os.environ, "HOME": str(home)}, check=False)


@pytest.mark.skipif(sys.platform == "darwin", reason="on a Mac the script would run ssh")
def test_the_script_denies_in_claude_codes_format_and_is_silent_otherwise(machine):
    denied = json.loads(run_script(machine, stdin=json.dumps(event("agent_a"))).stdout)["hookSpecificOutput"]
    assert (denied["hookEventName"], denied["permissionDecision"]) == ("PreToolUse", "deny")
    assert denied["permissionDecisionReason"].startswith("Message not sent. agent_a isn't running")
    allowed = run_script(machine, stdin=json.dumps(event("main")))
    assert (allowed.returncode, allowed.stdout) == (0, "")


def test_wake_mode_prints_its_result(machine):
    refused = run_script(machine, "--wake", "agent_a")
    assert (refused.returncode, json.loads(refused.stdout)["output_state"]) == (1, "refused")
    unknown = run_script(machine, "--wake", "someone")
    assert (unknown.returncode, json.loads(unknown.stdout)["output_state"]) == (0, "not_a_named_agent")


def test_wake_mode_reports_an_unexpected_failure_as_an_error(machine, monkeypatch, capsys):
    monkeypatch.setattr(hook, "wake_named_agent", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert hook.main(["--wake", "agent_a", "--config", str(machine.paths.config)]) == 2
    printed = capsys.readouterr()
    assert json.loads(printed.out)["output_state"] == "error" and "disk full" in printed.out
    assert printed.err.startswith("named_agent_message_wake_hook: ")


def test_expired_and_broken_requests_and_orphan_replies_are_deleted(machine):
    folder = machine.paths.requests
    open_wake_requests_folder(folder)
    hook.write_json_atomically(folder / f"old{hook.REQUEST_SUFFIX}", {"name": "agent_a", "sender": "s", "expires_at": 999})
    (folder / f"broken{hook.REQUEST_SUFFIX}").write_text("{")
    hook.write_json_atomically(folder / f"orphan{hook.REPLY_SUFFIX}", {"reason": "late"})
    assert machine.requests() == []
    assert [file.name for file in folder.iterdir()] == [hook.DAEMON_PID_FILE_NAME]


def test_settings_json_runs_the_hook_on_sendmessage_with_more_time_than_it_takes():
    entry = next(item for item in json.loads(SETTINGS.read_text())["hooks"]["PreToolUse"] if item["matcher"] == "SendMessage")["hooks"][0]
    script = re.search(r"\$CLAUDE_PROJECT_DIR/(\S+?)\"", entry["command"]).group(1)
    assert (SETTINGS.parents[1] / script).samefile(hook.__file__)
    assert hook.WAKE_DEADLINE_S < hook.SSH_TIMEOUT_S < hook.HOOK_TIMEOUT_S == entry["timeout"]
