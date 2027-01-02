"""Tests of the SendMessage hook, alone and against the wake daemon's side of the request files."""

import io
import itertools
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from nn.agent_systems.named_agents import named_agent_message_wake_hook as hook
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, decide, main, wake_named_agent

SETTINGS = Path(__file__).parents[5] / ".claude" / "settings.json"


def test_settings_json_runs_the_hook_on_sendmessage_with_more_time_than_it_takes():
    entry = next(item for item in json.loads(SETTINGS.read_text())["hooks"]["PreToolUse"] if item["matcher"] == "SendMessage")["hooks"][0]
    script = re.search(r"\$CLAUDE_PROJECT_DIR/(\S+?)\"", entry["command"]).group(1)
    assert (SETTINGS.parents[1] / script).samefile(hook.__file__)
    assert hook.WAKE_DEADLINE_S < hook.SSH_TIMEOUT_S < entry["timeout"]


# --- The promises in section 5 of agent_systems__contract, through the functions that it names.

NAME = "trial"
EPOCH = 1_800_000_000  # the hook's clock when the test's clock says 0
DEAD_PID = "999999999"


class Sender:
    """Sends messages on the temporary machine, where a fake daemon may run."""

    def __init__(self, box) -> None:
        self.box = box
        self.requests = box.folder / "requests"
        self.paths = WakePaths(config=box.config, requests=self.requests, sessions=box.sessions_folder, worktrees=box.start_paths.worktrees_folder)

    def run_daemon(self, pid=None) -> None:
        self.requests.mkdir(parents=True)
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
def sender(box_without_git):
    return Sender(box_without_git)


NOT_AGAIN = re.compile(r"(not|n't|never) (to )?(send|try)", re.IGNORECASE)


def assert_is_the_note(text):
    """An unconfirmed delivery is normal for a session on another machine, it is no sign of failure, and the message isn't to be sent again by any route."""
    assert re.search(r"confirm", text) and re.search(r"\bnormal\b", text) and re.search(r"\banother (machine|computer)\b", text)
    assert re.search(r"\b(no|not|isn't|doesn't)\b[^.]*\bfail", text)
    assert NOT_AGAIN.search(text) and re.search(r"\bagain\b[^.]*\bany\b", text)


def assert_denied(decision):
    assert decision["permissionDecision"] == "deny" and decision["permissionDecisionReason"].startswith("Message not sent.")
    assert len(decision["permissionDecisionReason"]) > len("Message not sent. ")


# --- the message goes ahead


@pytest.mark.parametrize("to", ["main", "a subagent", "stranger", f"{NAME} [xyz]", "uds:/tmp/x.sock", "", None, 5])
@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
def test_a_message_to_anything_but_a_named_agent_goes_ahead_unchanged(sender, to, mode):
    assert sender.decide(to, mode=mode) is None


def test_a_running_session_that_is_not_in_agents_keeps_its_name(sender):
    sender.box.start_session("stranger")
    assert sender.decide("stranger", mode="bypassPermissions") is None


@pytest.mark.parametrize("message", ["", None])
def test_a_send_without_a_message_wakes_no_one(sender, message):
    assert sender.decide(message=message) is None


def test_without_a_config_the_send_goes_ahead_unchanged(sender):
    sender.box.config.unlink()
    assert sender.decide() is None


UNREADABLE_CONFIGS = pytest.mark.parametrize("content", [b"{", b"[]", b"\xff\xfe", None], ids=["damaged", "a list", "no text", "a folder"])


def make_config_unreadable(sender, content):
    """Without content, a folder stands in its place."""
    sender.box.config.unlink()
    if content is None:
        sender.box.config.mkdir()
    else:
        sender.box.config.write_bytes(content)


def assert_says_that_no_agent_was_started(decision, config):
    assert decision.keys() == {"additionalContext"}
    assert str(config) in decision["additionalContext"] and "parked" in decision["additionalContext"]


@UNREADABLE_CONFIGS
def test_with_an_unreadable_config_the_send_goes_ahead_and_the_sender_is_told(sender, content):
    make_config_unreadable(sender, content)
    for to, mode in ((NAME, "default"), ("a subagent", "bypassPermissions")):  # it can't tell which of them is a named agent
        assert_says_that_no_agent_was_started(sender.decide(to, mode=mode), sender.box.config)
    assert sender.decide("main") is None and sender.decide(message="") is None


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


@pytest.mark.parametrize("helper", [f"{NAME}-quiet-park", f"{NAME}-automatic-park"])
def test_a_message_goes_through_while_the_agent_waits_to_park(sender, helper):
    sender.box.start_session()
    sender.box.tmux.add(helper)
    assert sender.decide() is None


# --- it is denied at once


@pytest.mark.parametrize("is_starting", [False, True])
@pytest.mark.parametrize("pid", [None, "", "not a number", DEAD_PID])
def test_without_a_running_daemon_the_send_is_denied(sender, pid, is_starting):
    if is_starting:
        sender.box.tmux.add(NAME)
    if pid is not None:
        sender.requests.mkdir()
        (sender.requests / "daemon.pid").write_text(pid)
    decision = sender.decide()
    assert_denied(decision)
    reason = decision["permissionDecisionReason"]  # it names the daemon, and says whom to tell and when to send again
    assert "named_agent_wake_daemon" in reason and re.search(r"\b[Tt]ell (nn-leader|\w+_manager)\b", reason) and re.search(r"\bagain\b", reason)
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


def test_a_closing_agent_that_gets_a_new_turn_can_receive_again(sender):
    """Its park goes back to waiting for quiet, so the agent needs no start."""
    sender.run_daemon()
    sender.box.start_session()
    sender.box.tmux.add(f"{NAME}-park")
    sender.box.at(20, lambda: (sender.box.tmux.discard(f"{NAME}-park"), sender.box.tmux.add(f"{NAME}-quiet-park")))
    assert sender.wake().session and 20 <= sender.box.now <= 25 and sender.leftovers() == []


def test_an_agent_that_is_still_starting_is_waited_for(sender):
    sender.run_daemon()
    sender.box.tmux.add(NAME)
    sender.box.at(30, sender.box.start_session)
    assert sender.wake().session and 30 <= sender.box.now <= 35


WHOM_TO_TELL = pytest.mark.parametrize(  # never the agent that can't be reached
    ("agent_name", "told"), [(NAME, "agent_systems_manager"), ("agent_systems_manager", "coordination_manager")]
)


@WHOM_TO_TELL
def test_an_agent_that_never_can_receive_is_refused_after_180_seconds(sender, agent_name, told):
    sender.run_daemon()
    result = sender.wake(agent_name)
    assert result.refusal and 180 <= sender.box.now <= 190 and sender.leftovers() == []
    assert re.findall(r"\b[Tt]ell (\w+)\b", result.refusal) == [told], result.refusal


def test_a_dead_socket_or_an_unreadable_file_is_no_session(sender):
    sender.run_daemon()
    sender.box.start_session()
    sender.box.listeners[NAME].close()
    (sender.box.sessions_folder / "damaged.json").write_text('{"name": "trial", ')
    assert sender.wake().refusal and sender.box.now >= 180


def test_a_session_that_was_renamed_still_receives_messages_for_its_agent(sender):
    path = sender.box.start_session("Start up as trial (Branch)", formerNames=[{"name": NAME, "until": 1}])
    assert sender.decide(mode="bypassPermissions")["updatedInput"]["to"] == f"uds:{path}"


def test_a_session_that_has_the_name_now_comes_before_one_that_had_it(sender):
    sender.box.start_session("another", formerNames=[{"name": NAME, "until": 1}])
    path = sender.box.start_session()
    assert sender.wake().session["messagingSocketPath"] == path


def test_which_running_session_counts_as_the_agents(sender):
    """The fake daemon starts nothing, so a send to an agent without a session is refused."""
    box, worktrees = sender.box, sender.paths.worktrees
    box.write_config(agents={name: {"github_account": "test-account"} for name in (NAME, "tri_al", "trial_coder")})
    sender.run_daemon()

    def wake_beside(name, agent=NAME, *, folder="/elsewhere", accepts=True, beside_a_crashed_one=False, **fields):
        """Whether the hook finds this session at once, or else asks for a start of the agent and refuses after 180 seconds."""
        if beside_a_crashed_one:
            box.start_session(agent, cwd=str(worktrees / agent), entrypoint="cli", startedAt=1_795_000_000_000)
            box.listeners[agent].close()
        path = box.start_session(name, **{"cwd": str(worktrees / folder), "entrypoint": "cli", "startedAt": 1_795_000_100_000, **fields})
        if not accepts:
            box.listeners[name].close()
        box.tmux.clear()
        began, asked = box.now, []
        box.at(began + 10, lambda: asked.extend(request["name"] for request in sender.asked().values()))
        woken = sender.wake(agent)
        for each in list(box.listeners):
            box.end_session(each)
        if woken.session:
            assert woken.session["messagingSocketPath"] == path and box.now == began and sender.leftovers() == []
            box.events.clear()
        else:
            assert woken.refusal and box.now - began >= 180 and asked == [agent]
        return bool(woken.session)

    in_tmux, headless = {"tmux": "trial:@1.%1"}, {"entrypoint": "sdk-cli"}
    assert wake_beside(NAME, **in_tmux)
    assert wake_beside("Trial", **in_tmux)
    assert wake_beside("Nice title", folder=NAME)
    assert wake_beside("Nice title", folder=f"{NAME}/src/nn")
    assert wake_beside("Nice title", folder=NAME, beside_a_crashed_one=True)
    assert wake_beside("Nice title", formerNames=[{"name": NAME, "until": 1}], **in_tmux)
    assert wake_beside("tri-al", "tri_al") and wake_beside("tri al", "tri_al")

    assert not wake_beside("trial-3f", folder=NAME, **headless, **in_tmux)
    assert not wake_beside("Nice title", folder="trial_coder")
    assert not wake_beside("Nice title", folder="trial-old")
    assert not wake_beside("Nice title", folder=NAME, accepts=False)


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


@WHOM_TO_TELL
def test_over_remote_control_an_agent_that_never_joins_is_refused_after_180_seconds(sender, agent_name, told):
    sender.run_daemon()
    sender.box.at(100, sender.box.start_session)
    refusal = sender.wake(agent_name, over_remote_control=True).refusal
    assert re.findall(r"\b[Tt]ell (\w+)\b", refusal) == [told], refusal
    assert refusal and 180 <= sender.box.now <= 190
    assert "named_agents_reconnect_and_continue" in refusal and re.search(r"\bagain\b", refusal)


# --- the commands


@pytest.fixture
def command(sender, capsys, monkeypatch):
    """Runs the command. It has no fake for tmux, which is blocked in tests."""

    def run_main(*arguments, stdin=""):
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        code = main(list(arguments), paths=sender.paths)
        return code, capsys.readouterr().out

    return run_main


def write_default_config(sender):
    """Where the command looks without paths. HOME is a temporary folder in tests."""
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True)
    config.write_text(sender.box.config.read_text())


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


@pytest.mark.skipif(sys.platform == "darwin", reason="the contract promises this note only on ned-box")
def test_the_hook_prints_the_note_for_a_send_to_another_machine(command):
    code, out = command(stdin=hook_json("bridge:session_1"))
    output = json.loads(out)["hookSpecificOutput"]
    assert code == 0 and output.keys() == {"hookEventName", "additionalContext"} and output["hookEventName"] == "PreToolUse"
    assert_is_the_note(output["additionalContext"])


@pytest.fixture
def start_real_session(sender, monkeypatch):
    """The command can find this session of NAME. HOME is a temporary folder in tests, so it can be put where Claude Code would write it."""

    def start(**fields):
        programs, sessions = sender.box.folder / "programs", Path.home() / ".claude" / "sessions"
        programs.mkdir()
        (programs / "tmux").write_text("#!/bin/sh\nexit 1\n")  # no session NAME-park
        (programs / "tmux").chmod(0o755)
        monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
        sender.box.start_session(**fields)
        sessions.mkdir(parents=True)
        for file in sender.box.sessions_folder.glob("*.json"):
            (sessions / file.name).write_text(file.read_text())

    return start


def test_wake_says_that_an_agent_can_receive(command, start_real_session):
    start_real_session()
    code, out = command("--wake", NAME)
    assert (code, json.loads(out)["output_state"]) == (0, "can_receive") and "reasons" in json.loads(out)


def test_wake_finds_a_renamed_session_by_its_folder_without_being_told_where(sender, start_real_session, capsys):
    start_real_session(name="Nice title", cwd=str(Path.home() / "NN-worktrees" / NAME), entrypoint="cli")
    write_default_config(sender)
    assert (main(["--wake", NAME]), json.loads(capsys.readouterr().out)["output_state"]) == (0, "can_receive")


def test_wake_over_remote_control_gives_the_agents_id_there(command, start_real_session):
    start_real_session(bridgeSessionId="session_1")
    code, out = command("--wake", NAME, "--over-remote-control")
    output = json.loads(out)
    assert (code, output["output_state"], output["bridge_session_id"]) == (0, "can_receive", "session_1") and "reasons" in output


def test_wake_says_that_a_name_is_not_an_agents(command):
    code, out = command("--wake", "stranger")
    assert (code, json.loads(out)["output_state"]) == (0, "not_a_named_agent") and "reasons" in json.loads(out)


def test_wake_without_a_config_knows_no_agents(sender, command):
    sender.box.config.unlink()
    code, out = command("--wake", NAME)
    assert (code, json.loads(out)["output_state"]) == (0, "not_a_named_agent")


@UNREADABLE_CONFIGS
def test_wake_says_that_the_config_is_unreadable(sender, command, content):
    make_config_unreadable(sender, content)
    code, out = command("--wake", NAME)
    output = json.loads(out)
    assert (code, output["output_state"]) == (2, "config_unreadable") and str(sender.box.config) in " ".join(output["reasons"])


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


@pytest.mark.parametrize(
    ("options", "name", "by_default"),
    [([], "unknown", False), (["--sender", "a_timer"], "a_timer", False), ([], "unknown", True)],
    ids=["no sender", "a sender", "the default config and folder"],
)
def test_wake_puts_a_request_with_the_senders_name_in_the_daemons_folder(sender, command, capsys, monkeypatch, options, name, by_default):
    """The command has no fake for tmux, so a tmux on PATH plays the daemon: it keeps each request and refuses it."""
    if by_default:  # the daemon's tests check that it uses the same folder by default
        sender.requests = Path.home() / ".local/state/nn-agents/named_agent_wake_daemon_state.json.wake-requests"
        write_default_config(sender)
    sender.run_daemon()
    programs, seen = sender.box.folder / "programs", sender.box.folder / "seen.json"
    programs.mkdir()
    (programs / "tmux").write_text(
        f"""#!/bin/sh
for request in {shlex.quote(str(sender.requests))}/*.request.json; do
    [ -e "$request" ] || continue
    cp "$request" {shlex.quote(str(seen))}
    echo '{{"reason": "no"}}' > "${{request%.request.json}}.reply.json"
done
exit 1
"""
    )
    (programs / "tmux").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    code, out = (main(["--wake", NAME]), capsys.readouterr().out) if by_default else command("--wake", NAME, *options)
    assert (code, json.loads(out)["output_state"]) == (1, "refused") and json.loads(seen.read_text())["sender"] == name


def test_wake_reports_an_unexpected_failure_as_an_error(command, monkeypatch):
    def break_down(*arguments, **options):
        raise OSError("disk full")

    monkeypatch.setattr(hook, "wake_named_agent", break_down)
    code, out = command("--wake", NAME)
    assert (code, json.loads(out)["output_state"]) == (2, "error") and json.loads(out)["reasons"]


@pytest.mark.skipif(sys.platform == "darwin", reason="on a Mac the script would run ssh")
def test_the_hook_runs_as_a_script(sender):
    """Claude Code, and the Mac over ssh, run the file by its path."""
    write_default_config(sender)
    script = ["python3", hook.__file__]
    denied = subprocess.run(script, input=hook_json(NAME), capture_output=True, text=True, check=False)
    assert denied.returncode == 0
    assert_denied(json.loads(denied.stdout)["hookSpecificOutput"])
    allowed = subprocess.run(script, input=hook_json("main"), capture_output=True, text=True, check=False)
    assert (allowed.returncode, allowed.stdout) == (0, "")


# --- a send to nn-leader, which runs on the Mac
# Set mac_ssh_destination only here, where decide gets a fake run. The real program would open nn-leader on the user's Mac.

OPEN_NN_LEADER = ["-m", "nn.identity_and_security.mac_requests.open_nn_leader_on_mac"]
EXIT_CODES = {"opened": 0, "already_open": 0, "refused": 1, "not_opened": 2, "error": 2}


class Mac:
    """Stands in for run: answers for open_nn_leader_on_mac, and leaves the other commands to the temporary machine."""

    def __init__(self, sender) -> None:
        self.sender = sender
        self.error: Exception | None = None
        self.opened_with: list[dict] = []  # the keyword arguments of each run of the program
        self.answers_with("opened", "session_01AbC")
        sender.box.write_config(mac_ssh_destination="user@mac")

    def answers_with(self, state, bridge_session_id="", *reasons) -> None:
        self.prints(json.dumps({"output_state": state, "bridge_session_id": bridge_session_id, "reasons": list(reasons)}), EXIT_CODES[state])

    def prints(self, stdout, exit_code=0) -> None:
        self.stdout, self.exit_code = stdout, exit_code

    def run(self, command, **options):
        if list(command[1:]) != OPEN_NN_LEADER:
            return self.sender.box.run(command, **options)
        self.opened_with.append(options)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, self.exit_code, self.stdout, "")

    def decide(self, to="nn-leader", **options):
        return self.sender.decide(to, run=self.run, **options)

    def denial(self, **options) -> str:
        """The reason for a denied send, after one run of the program."""
        decision = self.decide(**options)
        assert decision["permissionDecision"] == "deny" and "updatedInput" not in decision and len(self.opened_with) == 1
        return decision["permissionDecisionReason"]


@pytest.fixture
def mac(sender):
    return Mac(sender)


@pytest.mark.parametrize("to", ["nn-leader", "nn-leader [3fa9c1]"])
@pytest.mark.parametrize("state", ["opened", "already_open"])
def test_with_bypass_permissions_a_message_to_nn_leader_goes_to_its_bridge(mac, to, state):
    mac.answers_with(state, "session_01AbC")
    decision = mac.decide(to, mode="bypassPermissions")
    assert_is_the_note(decision.pop("additionalContext"))
    assert decision == {"updatedInput": {"to": "bridge:session_01AbC", "message": "hi", "summary": "s"}}
    assert [options["timeout"] for options in mac.opened_with] == [150]


@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
def test_a_message_to_a_bridge_address_goes_ahead_with_only_the_note(mac, mode):
    decision = mac.decide("bridge:session_1", mode=mode)
    assert decision.keys() == {"additionalContext"} and mac.opened_with == []
    assert_is_the_note(decision["additionalContext"])
    assert mac.decide("bridge:session_1", message="", mode=mode) is None


@pytest.mark.parametrize("mode", ["default", "auto", None])
@pytest.mark.parametrize("state", ["opened", "already_open"])
def test_in_any_other_mode_the_sender_is_given_nn_leaders_address(mac, mode, state):
    mac.answers_with(state, "session_01AbC")
    assert "bridge:session_01AbC" in mac.denial(mode=mode)


@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
@pytest.mark.parametrize("state", ["opened", "already_open"])
def test_nn_leader_without_remote_control_is_for_coordination_manager(mac, mode, state):
    mac.answers_with(state)
    reason = mac.denial(mode=mode)
    assert "Remote Control" in reason and "coordination_manager" in reason and NOT_AGAIN.search(reason)
    assert all(part in reason for part in ("send_named_agent_message", "--to nn-leader", "--can_wait"))  # how to send it all the same


@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
@pytest.mark.parametrize(("state", "again"), [("not_opened", True), ("refused", False), ("error", False)])
def test_when_nn_leader_was_not_opened_the_sender_is_told_why_and_whether_to_send_again(mac, mode, state, again):
    mac.answers_with(state, "", "The Mac sleeps.", "It is late.")
    reason = mac.denial(mode=mode)
    assert "The Mac sleeps." in reason and "It is late." in reason and "coordination_manager" in reason
    assert "again" in reason and bool(NOT_AGAIN.search(reason)) is not again


@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
@pytest.mark.parametrize("error", [FileNotFoundError("python"), PermissionError("python"), subprocess.TimeoutExpired("python", 150)])
def test_a_program_that_cannot_run_or_hangs_denies_the_send(mac, mode, error):
    mac.error = error
    assert "coordination_manager" in mac.denial(mode=mode)


NOT_THE_AGREED_JSON = [
    "",
    "Traceback",
    "[]",
    "null",
    "{}",
    '{"output_state": "asleep", "bridge_session_id": "session_1", "reasons": []}',
    '{"output_state": "opened", "bridge_session_id": 5, "reasons": []}',
    '{"output_state": "opened", "bridge_session_id": null, "reasons": []}',
]


@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
@pytest.mark.parametrize("stdout", NOT_THE_AGREED_JSON)
@pytest.mark.parametrize("exit_code", [0, 1])
def test_anything_but_the_agreed_json_denies_the_send(mac, mode, stdout, exit_code):
    mac.prints(stdout, exit_code)
    assert "coordination_manager" in mac.denial(mode=mode)


@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
@pytest.mark.parametrize("destination", [None, ""])
def test_without_a_mac_to_ask_a_message_to_nn_leader_goes_ahead_unchanged(mac, mode, destination):
    mac.sender.box.write_config(mac_ssh_destination=destination)
    assert mac.decide(mode=mode) is None and mac.opened_with == []


@pytest.mark.parametrize(
    ("to", "message"), [("nn-leader", ""), ("nn-leader", None), ("nn-leader [xyz]", "hi"), ("nn-leader2", "hi"), ("stranger", "hi"), ("main", "hi")]
)
def test_no_other_send_opens_nn_leader(mac, to, message):
    assert mac.decide(to, message=message, mode="bypassPermissions") is None and mac.opened_with == []


def test_nn_leader_in_agents_is_treated_like_any_other_agent(mac):
    mac.sender.box.write_config(mac_ssh_destination="user@mac", agents={"nn-leader": {"github_account": "test-account"}})
    assert_denied(mac.decide())  # it isn't running, and neither is the daemon
    socket_path = mac.sender.box.start_session("nn-leader")
    assert mac.decide(mode="bypassPermissions")["updatedInput"]["to"] == f"uds:{socket_path}"
    assert mac.opened_with == []


def test_waking_nn_leader_never_opens_it(mac):
    box = mac.sender.box
    result = wake_named_agent("nn-leader", "sender_b", mac.sender.paths, run=mac.run, clock=lambda: EPOCH + box.now, sleep=box.sleep)
    assert result.refusal and mac.opened_with == []


# --- on a Mac, where the hook asks ned-box over ssh


MODES = ["default", "bypassPermissions"]


class NedBox:
    """Stands in for run on the Mac: answers for ssh, and fails the test on any other command."""

    def __init__(self, sender) -> None:
        self.sender = sender
        self.error: Exception | None = None
        self.commands: list[list[str]] = []
        self.answers_with("can_receive", bridge_session_id="session_1")
        sender.box.write_config(ned_box_ssh_destination="user@box", mac_agents=[NAME])  # mac_agents is ignored

    def answers_with(self, state, *reasons, **fields) -> None:
        self.stdout = json.dumps({"output_state": state, "reasons": list(reasons), **fields})
        self.exit_code = {"refused": 1, "error": 2, "config_unreadable": 2}.get(state, 0)

    def run(self, command, **options):
        assert command[0] == "ssh", command
        self.commands.append(list(command))
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, self.exit_code, self.stdout, "")

    def decide(self, to=NAME, message="hi", mode="default"):
        event = {"tool_input": {"to": to, "message": message}, "permission_mode": mode, "cwd": "/w/sender_b"}
        return decide(event, self.sender.paths, self.run, platform="darwin")


@pytest.fixture
def ned_box(sender):
    return NedBox(sender)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("to", [NAME, f"{NAME} [3fa9c1]"])
def test_the_mac_gives_the_sender_the_agents_own_address_beside_its_name(ned_box, mode, to):
    decision = ned_box.decide(to, mode=mode)
    assert decision.keys() == {"additionalContext"}
    note = decision["additionalContext"]
    assert "bridge:session_1" in note and re.search(r"\bif\b[^.]*\brefuse", note, re.IGNORECASE)
    [command] = ned_box.commands
    assert "user@box" in command
    words = shlex.split(" ".join(command))
    assert words[words.index("--wake") + 1] == NAME and "--over-remote-control" in words and "3fa9c1" not in " ".join(command)


def test_the_mac_understands_what_wake_prints_on_ned_box(ned_box, command, start_real_session):
    """The fake ssh runs the command that the hook sends, so that the two halves can't drift apart."""
    start_real_session(bridgeSessionId="session_of_the_real_answer")

    def ssh(sent, **options):
        words = shlex.split(" ".join(sent))
        code, out = command(*words[words.index("--wake") :])
        return subprocess.CompletedProcess(sent, code, out, "")

    ned_box.run = ssh
    assert "bridge:session_of_the_real_answer" in ned_box.decide()["additionalContext"]


@pytest.mark.parametrize(("state", "mode"), [("refused", "default"), ("error", "bypassPermissions")])
def test_the_mac_denies_a_send_that_ned_box_refuses(ned_box, mode, state):
    ned_box.answers_with(state, "The cap.", "No tmux.")
    decision = ned_box.decide(mode=mode)
    assert_denied(decision)
    assert "The cap." in decision["permissionDecisionReason"] and "No tmux." in decision["permissionDecisionReason"]


@pytest.mark.parametrize("mode", MODES)
def test_the_mac_tells_the_sender_when_ned_box_cannot_read_its_config(ned_box, mode):
    ned_box.answers_with("config_unreadable", "/home/someone/nn-agents.json can't be read.")
    assert_says_that_no_agent_was_started(ned_box.decide(mode=mode), "/home/someone/nn-agents.json")


def fails_with(error):
    return lambda ned_box: setattr(ned_box, "error", error)


GOES_AHEAD = {
    "no ID": lambda ned_box: ned_box.answers_with("can_receive"),
    "an empty ID": lambda ned_box: ned_box.answers_with("can_receive", bridge_session_id=""),
    "not a named agent": lambda ned_box: ned_box.answers_with("not_a_named_agent"),
    "not JSON": lambda ned_box: setattr(ned_box, "stdout", "Traceback"),
    "ssh fails": lambda ned_box: (setattr(ned_box, "exit_code", 255), setattr(ned_box, "stdout", "")),
    "no ssh": fails_with(FileNotFoundError("ssh")),
    "ssh hangs": fails_with(subprocess.TimeoutExpired("ssh", 190)),
}


@pytest.mark.parametrize(("answer", "mode"), list(zip(GOES_AHEAD.values(), itertools.cycle(MODES))), ids=GOES_AHEAD)
def test_the_mac_lets_the_send_go_ahead_unchanged_without_a_usable_answer(ned_box, mode, answer):
    answer(ned_box)
    assert ned_box.decide(mode=mode) is None and len(ned_box.commands) == 1


@pytest.mark.parametrize(
    ("to", "message", "mode"),
    [
        ("main", "hi", "default"),
        ("uds:/tmp/x.sock", "hi", "bypassPermissions"),
        ("bridge:session_2", "hi", "default"),
        (NAME, "", "bypassPermissions"),
        (NAME, None, "default"),
    ],
)
def test_the_mac_does_not_ask_ned_box_about_any_other_send(ned_box, to, message, mode):
    assert ned_box.decide(to, message, mode) is None and ned_box.commands == []


def test_a_mac_that_does_not_know_ned_box_lets_the_send_go_ahead_unchanged(ned_box):
    ned_box.sender.box.write_config()
    assert ned_box.decide() is None and ned_box.commands == []
