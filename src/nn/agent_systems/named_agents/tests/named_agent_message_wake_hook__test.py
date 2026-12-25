"""Tests of the SendMessage hook, alone and against the resume daemon's side of the request files."""

import io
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
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, WakeResult, decide, main, wake_named_agent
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


# --- The promises in section 5 of agent_systems__contract, through the functions that it names.

NAME = "trial"
EPOCH = 1_800_000_000  # the hook's clock when the test's clock says 0
DEAD_PID = "999999999"


class Sender:
    """Sends messages on the temporary machine, where a fake daemon may run."""

    def __init__(self, box) -> None:
        self.box = box
        self.requests = box.folder / "requests"
        self.paths = WakePaths(config=box.config, requests=self.requests, sessions=box.sessions_folder)

    def run_daemon(self, pid=None) -> None:
        self.requests.mkdir()
        (self.requests / "daemon.pid").write_text(str(pid or os.getpid()))

    def decide(self, to=NAME, message="hi", mode="default", run=None, **options):
        event = {"tool_name": "SendMessage", "tool_input": {"to": to, "message": message, "summary": "s"}, "permission_mode": mode, "cwd": "/w/sender_b"}
        return decide(event, self.paths, run or self.box.run, platform="linux", **options)

    def wake(self, name=NAME, **options):
        return wake_named_agent(name, "sender_b", self.paths, run=self.box.run, clock=lambda: EPOCH + self.box.now, sleep=self.box.sleep, **options)

    def asked(self) -> dict[str, dict]:
        return {file.name.removesuffix(".request.json"): json.loads(file.read_text()) for file in self.requests.glob("*.request.json")}

    def leftovers(self) -> list[str]:
        return [file.name for file in self.requests.iterdir() if file.name != "daemon.pid"]


@pytest.fixture
def sender(box):
    return Sender(box)


def assert_denied(decision):
    assert decision["permissionDecision"] == "deny" and decision["permissionDecisionReason"].startswith("Message not sent.")
    assert len(decision["permissionDecisionReason"]) > len("Message not sent. ")


# --- the message goes ahead


@pytest.mark.parametrize("to", ["main", "a subagent", "stranger", "uds:/tmp/x.sock", "bridge:session_1", "", None, 5])
@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
def test_a_message_to_anything_but_a_named_agent_goes_ahead_unchanged(sender, to, mode):
    assert sender.decide(to, mode=mode) is None


def test_a_running_session_that_is_not_in_agents_keeps_its_name(sender):
    sender.box.start_session("stranger")
    assert sender.decide("stranger", mode="bypassPermissions") is None


@pytest.mark.parametrize("message", ["", None])
def test_a_send_without_a_message_wakes_no_one(sender, message):
    assert sender.decide(message=message) is None


@pytest.mark.parametrize("content", [None, "{", "[]"])
def test_without_a_readable_config_the_send_goes_ahead(sender, content):
    sender.box.config.unlink()
    if content:
        sender.box.config.write_text(content)
    assert sender.decide() is None


@pytest.mark.parametrize("tool_input", [{}, None, {"message": "hi"}])
def test_an_input_without_a_recipient_goes_ahead(sender, tool_input):
    assert decide({"tool_input": tool_input}, sender.paths, sender.box.run, platform="linux") is None


@pytest.mark.parametrize("to", [NAME, f"{NAME} [3fa9c1]"])
@pytest.mark.parametrize("mode", ["default", "auto", "acceptEdits", None])
@pytest.mark.parametrize("status", ["idle", "busy"])
def test_a_message_to_an_agent_that_can_receive_goes_ahead(sender, to, mode, status):
    sender.box.start_session(status=status)
    assert sender.decide(to, mode=mode) is None


@pytest.mark.parametrize("to", [NAME, f"{NAME} [3fa9c1]"])
def test_with_bypass_permissions_the_message_goes_to_the_sessions_socket(sender, to):
    socket_path = sender.box.start_session()
    assert sender.decide(to, mode="bypassPermissions") == {"updatedInput": {"to": f"uds:{socket_path}", "message": "hi", "summary": "s"}}


def test_a_message_goes_through_while_the_agent_waits_to_park(sender):
    sender.box.start_session()
    sender.box.tmux.add(f"{NAME}-quiet-park")
    assert sender.decide() is None


# --- it is denied at once


@pytest.mark.parametrize("pid", [None, "", "not a number", DEAD_PID])
def test_without_a_running_daemon_the_send_is_denied(sender, pid):
    if pid is not None:
        sender.requests.mkdir()
        (sender.requests / "daemon.pid").write_text(pid)
    assert_denied(sender.decide())
    result = sender.wake()
    assert result.refusal and sender.box.now < 1


def test_a_failure_that_nobody_expected_denies_the_send(sender):
    def run(command, **options):
        raise FileNotFoundError("tmux")

    assert_denied(sender.decide(run=run))


# --- it waits


def test_an_agent_that_can_receive_is_not_waited_for(sender):
    sender.box.start_session()
    result = sender.wake()
    assert result.refusal is None and result.session["sessionId"] == f"session-of-{NAME}" and sender.box.now == 0


def test_a_parked_agent_is_asked_for_and_waited_for(sender):
    sender.run_daemon()
    asked = []
    sender.box.at(2, lambda: asked.extend(sender.asked().values()))
    sender.box.at(100, sender.box.start_session)
    result = sender.wake()
    assert result.session["name"] == NAME and 100 <= sender.box.now <= 105
    assert len(asked) == 1 and (asked[0]["name"], asked[0]["sender"]) == (NAME, "sender_b") and EPOCH < asked[0]["expires_at"] <= EPOCH + 185
    assert sender.leftovers() == []


def test_a_closing_agent_is_not_messaged_though_its_session_is_live(sender):
    sender.run_daemon()
    sender.box.start_session()
    sender.box.tmux.add(f"{NAME}-park")
    sender.box.at(20, sender.box.end_session)
    sender.box.at(25, lambda: sender.box.tmux.discard(f"{NAME}-park"))
    sender.box.at(40, sender.box.start_session)
    assert sender.wake().session and 40 <= sender.box.now <= 45


def test_an_agent_that_is_still_starting_is_waited_for(sender):
    sender.run_daemon()
    sender.box.tmux.add(NAME)
    sender.box.at(30, sender.box.start_session)
    assert sender.wake().session and 30 <= sender.box.now <= 35


def test_an_agent_that_never_can_receive_is_refused_after_180_seconds(sender):
    sender.run_daemon()
    result = sender.wake()
    assert result.refusal and 180 <= sender.box.now <= 190 and sender.leftovers() == []


def test_a_dead_socket_or_an_unreadable_file_is_no_session(sender):
    sender.run_daemon()
    sender.box.start_session()
    sender.box.listeners[NAME].close()
    (sender.box.sessions_folder / "damaged.json").write_text('{"name": "trial", ')
    assert sender.wake().refusal and sender.box.now >= 180


def test_the_daemons_refusal_ends_the_wait_with_its_reason(sender):
    sender.run_daemon()

    def refuse():
        [request] = sender.asked()
        (sender.requests / f"{request}.reply.json").write_text(json.dumps({"reason": "The cap. Send again in 7 min."}))

    sender.box.at(5, refuse)
    assert "Send again in 7 min." in sender.wake().refusal and sender.box.now <= 10 and sender.leftovers() == []


def test_two_senders_do_not_disturb_each_others_requests(sender):
    sender.run_daemon()
    other = sender.requests / "other.request.json"
    other.write_text(json.dumps({"name": NAME, "sender": "sender_c", "expires_at": EPOCH + 180}))
    sender.box.at(5, sender.box.start_session)
    assert sender.wake().session and sender.leftovers() == [other.name]


def test_over_remote_control_it_also_waits_for_the_bridge_within_the_same_180_seconds(sender):
    sender.run_daemon()
    sender.box.at(10, sender.box.start_session)
    sender.box.at(50, lambda: sender.box.change_session(bridgeSessionId="session_1"))
    result = sender.wake(over_remote_control=True)
    assert result.session["bridgeSessionId"] == "session_1" and 50 <= sender.box.now <= 55


def test_over_remote_control_an_agent_that_never_joins_is_refused_after_180_seconds(sender):
    sender.run_daemon()
    sender.box.at(100, sender.box.start_session)
    assert sender.wake(over_remote_control=True).refusal and 180 <= sender.box.now <= 190


# --- the commands


@pytest.fixture
def command(sender, capsys, monkeypatch):
    """Runs the command. It has no fake for ~/.claude/sessions, which is empty in tests, or for tmux, which is blocked."""

    def run_main(*arguments, stdin=""):
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        code = main(["--config", str(sender.box.config), "--requests-folder", str(sender.requests), *arguments])
        return code, capsys.readouterr().out

    return run_main


def hook_json(to, **fields):
    return json.dumps({"tool_input": {"to": to, "message": "hi"}, "permission_mode": "default", "cwd": "/w/sender_b", **fields})


@pytest.mark.parametrize("stdin", [hook_json("main"), hook_json("stranger"), "{}", '{"tool_input": {}}'])
def test_the_hook_prints_nothing_when_the_send_may_go_ahead(command, stdin):
    assert command(stdin=stdin) == (0, "")


@pytest.mark.skipif(sys.platform == "darwin", reason="the contract doesn't promise yet what the hook does on a Mac")
def test_the_hook_prints_a_denial_and_still_exits_0(command):
    code, out = command(stdin=hook_json(NAME))
    output = json.loads(out)["hookSpecificOutput"]
    assert code == 0 and output.pop("hookEventName") == "PreToolUse"
    assert_denied(output)


def test_wake_says_that_an_agent_can_receive(sender, command, monkeypatch):
    """HOME is a temporary folder in tests, so the session can be put where Claude Code would write it."""
    programs, sessions = sender.box.folder / "programs", Path.home() / ".claude" / "sessions"
    programs.mkdir()
    (programs / "tmux").write_text("#!/bin/sh\nexit 1\n")  # no session NAME-park
    (programs / "tmux").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    sender.box.start_session()
    sessions.mkdir(parents=True, exist_ok=True)
    record = sessions / f"{NAME}.json"
    record.write_text((sender.box.sessions_folder / f"{NAME}.json").read_text())
    try:
        code, out = command("--wake", NAME)
    finally:
        record.unlink()
    assert (code, json.loads(out)["output_state"]) == (0, "can_receive") and "reasons" in json.loads(out)


def test_wake_says_that_a_name_is_not_an_agents(command):
    code, out = command("--wake", "stranger")
    assert (code, json.loads(out)["output_state"]) == (0, "not_a_named_agent") and "reasons" in json.loads(out)


@pytest.mark.parametrize("content", [None, "{"])
def test_wake_without_a_readable_config_knows_no_agents(sender, command, content):
    sender.box.config.unlink()
    if content:
        sender.box.config.write_text(content)
    code, out = command("--wake", NAME)
    assert (code, json.loads(out)["output_state"]) == (0, "not_a_named_agent")


def test_wake_says_that_it_was_refused_and_why(command):
    code, out = command("--wake", NAME)
    assert (code, json.loads(out)["output_state"]) == (1, "refused") and json.loads(out)["reasons"]


@pytest.mark.parametrize("arguments", [["--unknown"], ["--wake"], ["extra"]])
def test_a_bad_argument_exits_2_with_usage_on_stderr_only(capsys, arguments):
    with pytest.raises(SystemExit) as exit_info:
        main(arguments)
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out == "" and "usage" in printed.err


def test_help_exits_0():
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0


@pytest.mark.parametrize(("options", "name"), [({}, "sender_b"), ({"sender": "a_timer"}, "a_timer")])
def test_the_request_names_the_sender_given_or_the_last_folder_of_cwd(sender, options, name):
    sender.run_daemon()
    names = []

    def run(command, **_options):
        """The daemon answers at the hook's next look, so that the test needs no real wait."""
        for request, content in sender.asked().items():
            names.append(content["sender"])
            (sender.requests / f"{request}.reply.json").write_text(json.dumps({"reason": "no"}))
        return subprocess.CompletedProcess(command, 1, "", "")

    assert_denied(sender.decide(run=run, **options))
    assert set(names) == {name}
