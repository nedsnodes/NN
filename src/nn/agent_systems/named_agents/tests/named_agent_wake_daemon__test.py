"""The promises in section 4 of agent_systems__contract, tested through the functions that it names."""

import io
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, wake_named_agent
from nn.agent_systems.named_agents.named_agent_start import NamedAgentAlreadyRunningError, NamedAgentStartError
from nn.agent_systems.named_agents.named_agent_wake_daemon import (
    load_named_agent_wake_daemon_config,
    run_named_agent_wake_daemon,
    run_named_agent_wake_daemon_cli,
)

ACCOUNT, OTHER_ACCOUNT = "test-account", "other-account"
AGENTS = ("a", "b")
EPOCH = 1_800_000_000  # the daemon's clock when the test's clock says 0
START_MODULE = "nn.agent_systems.named_agents.named_agent_start"
ALERT_MODULE = "nn.agent_systems.named_agents.send_named_agent_alert"
RUN_HOME = Path.home()  # a temporary folder for the whole test run, and the home that the daemon's module saw when it was imported


class ReplacedError(Exception):
    """Stands for the end of the old copy: the real replace never returns."""


class Daemon:
    """Runs the daemon against the temporary machine until a given moment, as often as a test wants."""

    def __init__(self, box) -> None:
        self.box = box
        self.failing: set[str] = set()  # the agents that can't be started
        self.accounts: dict[str, str] = {}  # with which account an agent has to be started, if it isn't ACCOUNT
        self.starts: list[tuple[float, str]] = []
        self.is_new_code_ready = lambda: False
        self.replaced: list[tuple[float, str, str]] = []  # (when, the daemon's name, what daemon.pid held)
        self.tell_alive = lambda: None
        self.events: list[dict] = []
        self.state_file = box.folder / "daemon" / "state.json"
        self.state_file.parent.mkdir()
        self.requests = Path(f"{self.state_file}.wake-requests")
        self.write_config()

    def write_config(self, **changes) -> None:
        self.box.write_config(**{"agents": {name: {"github_account": ACCOUNT} for name in AGENTS}, **changes})

    def change_config(self, moment, agents) -> None:
        """The config has these agents and accounts from this moment on. A text instead of agents is the whole file, and None deletes it."""

        def change():
            if agents is None:
                return self.box.config.unlink()
            if isinstance(agents, str):
                self.box.config.write_text(agents)
            else:
                self.write_config(agents={name: {"github_account": account} for name, account in agents.items()})
            os.utime(self.box.config, (EPOCH + moment, EPOCH + moment))  # each change has a time of its own

        self.box.at(moment, change)

    def replace(self, name):
        self.replaced.append((self.box.now, name, (self.requests / "daemon.pid").read_text().strip()))
        raise ReplacedError

    def start(self, name, account):
        """A test that sets this to None lets the daemon run named_agent_start through run."""
        assert account == self.accounts.get(name, ACCOUNT)
        if name in self.box.tmux:
            raise NamedAgentAlreadyRunningError(f"{name} is running")
        if name in self.failing:
            raise NamedAgentStartError("tmux failed")
        self.starts.append((self.box.now, name))
        self.box.tmux.add(name)
        return ["tmux", "new-session", "-d", "-s", name]

    def run(self, until) -> None:
        def stop():
            raise KeyboardInterrupt

        self.box.at(until, stop)
        out = io.StringIO()
        try:
            run_named_agent_wake_daemon(
                config=load_named_agent_wake_daemon_config(self.box.config), config_file=self.box.config, start=self.start, run=self.box.run,
                state_file=self.state_file, out=out, err=io.StringIO(), sleep=self.box.sleep, wall_time=lambda: EPOCH + self.box.now,
                tell_alive=self.tell_alive, loaded_code=SimpleNamespace(is_new_code_ready=lambda: self.is_new_code_ready()), replace=self.replace,
            )  # fmt: skip
        except KeyboardInterrupt:
            pass
        finally:
            self.box.events = [event for event in self.box.events if event[1] is not stop]
            self.events += [json.loads(line) for line in out.getvalue().splitlines()]
        assert self.box.now == until  # it ran until the test stopped it
        assert self.box.gdocs_commands() == []

    def park(self, moment, name) -> None:
        self.box.at(moment, lambda: self.box.tmux.discard(name))

    def write_request(self, name, expires_at, request="r1", sender="sender_b") -> None:
        self.requests.mkdir(exist_ok=True)
        (self.requests / f"{request}.request.json").write_text(json.dumps({"name": name, "sender": sender, "expires_at": expires_at}))

    def ask(self, moment, name, request="r1", sender="sender_b") -> None:
        """A message's request to start name."""
        self.box.at(moment, lambda: self.write_request(name, EPOCH + self.box.now + 180, request, sender))

    def withdraw(self, moment, request="r1") -> None:
        self.box.at(moment, lambda: (self.requests / f"{request}.request.json").unlink(missing_ok=True))

    def reason(self, request="r1"):
        file = self.requests / f"{request}.reply.json"
        return json.loads(file.read_text())["reason"] if file.exists() else None

    def names(self) -> list[str]:
        return [name for _, name in self.starts]

    def told(self) -> list[tuple]:
        return [(event["kind"], event["output_state"], event.get("agent")) for event in self.events]


def woke(name):
    return ("woke", "ok", name)


def refused(name):
    return ("wake_refused", "refused", name)


@pytest.fixture
def daemon(box_without_git):
    return Daemon(box_without_git)


# --- requests that start an agent


def test_a_request_starts_its_agent_within_about_a_second(daemon):
    daemon.ask(5, "a")
    daemon.run(50)
    [(moment, name)] = daemon.starts
    assert name == "a" and 5 <= moment <= 7 and daemon.told() == [woke("a")] and daemon.reason() is None


def test_a_request_from_before_the_daemon_started_is_served(daemon):
    daemon.write_request("a", EPOCH + 180)
    daemon.run(50)
    [(moment, name)] = daemon.starts
    assert name == "a" and moment <= 2


def test_two_requests_for_one_agent_start_it_once(daemon):
    daemon.ask(5, "a", "r1")
    daemon.ask(5, "a", "r2", sender="sender_c")
    replies = []
    daemon.box.at(100, lambda: replies.extend([daemon.reason("r1"), daemon.reason("r2")]))
    daemon.run(500)
    assert daemon.names() == ["a"] and replies == [None, None] and daemon.told() == [woke("a")]


def test_a_later_request_starts_an_agent_that_has_ended_again(daemon):
    daemon.ask(5, "a", "r1")
    daemon.withdraw(10, "r1")  # its sender got through
    daemon.park(40, "a")
    daemon.ask(65, "a", "r2")
    daemon.run(100)
    assert daemon.names() == ["a", "a"] and 65 <= daemon.starts[1][0] <= 67 and daemon.reason("r2") is None


def test_a_request_for_an_agent_that_runs_starts_nothing_and_is_not_refused(daemon):
    daemon.box.tmux.add("a")
    daemon.ask(5, "a")
    daemon.box.at(100, lambda: setattr(daemon, "answered", daemon.reason()))
    daemon.run(500)
    assert daemon.starts == [] and daemon.answered is None and daemon.told() == []


def run_the_hook_beside(daemon, name):
    """Asks for name at 5 seconds through the message hook's own function. The hook and the daemon take turns, one second each. Returns the hook's results."""
    hooks_turn, daemons_turn = threading.Semaphore(0), threading.Semaphore(0)
    paths = WakePaths(config=daemon.box.config, requests=daemon.requests, sessions=daemon.box.sessions_folder)
    results = []

    def wait_for_turn(_seconds):
        daemons_turn.release()
        assert hooks_turn.acquire(timeout=30)

    def wake():
        try:
            results.append(wake_named_agent(name, "sender_b", paths, run=daemon.box.run, clock=lambda: EPOCH + daemon.box.now, sleep=wait_for_turn))
        finally:
            daemons_turn.release()

    hook = threading.Thread(target=wake, daemon=True)

    def give_the_hook_a_turn():
        if hook.ident is None:
            hook.start()
        elif hook.is_alive() and not results:
            hooks_turn.release()
        else:
            return
        assert daemons_turn.acquire(timeout=30)

    for moment in range(5, 60):
        daemon.box.at(moment, give_the_hook_a_turn)
    return results


def test_the_hook_gets_the_daemons_refusal(daemon):
    daemon.failing.add("a")
    results = run_the_hook_beside(daemon, "a")
    daemon.run(70)
    [result] = results
    assert "tmux failed" in result.refusal and daemon.told() == [refused("a")]
    assert list(daemon.requests.iterdir()) == []


def test_the_daemon_starts_the_agent_that_the_hook_asks_for(daemon):
    results = run_the_hook_beside(daemon, "a")
    daemon.box.at(20, lambda: daemon.box.start_session("a"))
    daemon.run(70)
    [result] = results
    assert result.refusal is None and result.session["name"] == "a" and daemon.names() == ["a"]
    assert list(daemon.requests.iterdir()) == []


def test_the_daemon_records_its_process_id_while_it_serves_requests(daemon):
    seen = []
    daemon.box.at(10, lambda: seen.append((daemon.requests / "daemon.pid").read_text().strip()))
    daemon.run(20)
    assert seen == [str(os.getpid())] and not (daemon.requests / "daemon.pid").exists()


# --- requests that start no one


BAD_REQUESTS = {
    "past its time": json.dumps({"name": "a", "sender": "sender_b", "expires_at": EPOCH + 4}),
    "empty": "",
    "cut off": '{"name": "a", ',
    "not an object": "[]",
    "no fields": "{}",
    "no expires_at": '{"name": "a", "sender": "sender_b"}',
    "expires_at not a number": '{"name": "a", "sender": "sender_b", "expires_at": "soon"}',
}


@pytest.mark.parametrize("content", BAD_REQUESTS.values(), ids=BAD_REQUESTS)
def test_a_late_or_broken_request_is_deleted_starts_no_one_and_holds_up_no_other(daemon, content):
    daemon.box.at(5, lambda: (daemon.requests / "bad.request.json").write_text(content))
    daemon.ask(5, "b")
    daemon.run(50)
    assert daemon.names() == ["b"] and daemon.starts[0][0] <= 7 and not (daemon.requests / "bad.request.json").exists()


def test_a_request_that_its_sender_withdrew_starts_no_one(daemon):
    """Both senders give up while the daemon is busy with the first start."""
    start = daemon.start

    def slow_start(name, account):
        for file in daemon.requests.glob("*.request.json"):
            file.unlink()
        return start(name, account)

    daemon.start = slow_start
    daemon.ask(5, "a", "r1")
    daemon.ask(5, "b", "r2")
    daemon.run(50)
    assert len(daemon.starts) == 1


@pytest.mark.parametrize(("name", "config"), [("added_later", {}), ("on_the_mac", {"mac_agents": ["on_the_mac"]})])
def test_a_request_for_an_agent_that_is_not_in_the_daemons_config_is_refused_at_once(daemon, name, config):
    daemon.write_config(**config)
    daemon.ask(5, name)
    daemon.box.at(8, lambda: setattr(daemon, "answered", daemon.reason()))
    daemon.run(50)
    assert "agent_systems_manager" in daemon.answered and daemon.starts == [] and daemon.told() == [refused(name)]
    assert not [command for command in daemon.box.commands if {name, f"={name}"} & set(command)]


# --- while an agent parks


@pytest.mark.parametrize("helper_started_it", [False, True])
@pytest.mark.parametrize("ended", [False, True])
def test_a_request_for_a_closing_agent_waits_until_its_helper_is_gone(daemon, ended, helper_started_it):
    daemon.box.tmux |= {"a-park"} if ended else {"a", "a-park"}
    daemon.ask(5, "a")
    daemon.park(20, "a")
    if helper_started_it:
        daemon.box.at(24, lambda: daemon.box.tmux.add("a"))
    daemon.park(25, "a-park")
    daemon.run(100)
    if helper_started_it:
        assert daemon.starts == []
    else:
        [(moment, name)] = daemon.starts
        assert name == "a" and 25 <= moment <= 27
    assert daemon.reason() is None


# --- failed starts


def test_a_request_whose_start_fails_is_refused_with_the_reason_and_the_daemon_goes_on(daemon):
    daemon.failing.add("a")
    daemon.ask(5, "a", "r1")
    daemon.ask(10, "b", "r2")
    daemon.run(50)
    assert "tmux failed" in daemon.reason("r1") and daemon.told() == [refused("a"), woke("b")]


def start_process(output_state, returncode, *reasons):
    answer = {"output_state": output_state, "tmux_command": ["tmux"], "warnings": [], "reasons": reasons}
    return subprocess.CompletedProcess([], returncode, json.dumps(answer), "")


START_FAILURES = {
    "an error": (start_process("error", 2, "no token file"), "no token file"),
    "no JSON": (subprocess.CompletedProcess([], 1, "Traceback ...", "ModuleNotFoundError"), ""),
    "not an object": (subprocess.CompletedProcess([], 2, "[]", ""), ""),
    "can't run": (OSError("no python"), ""),
    "takes too long": (subprocess.TimeoutExpired("python", 180), ""),
}


@pytest.mark.parametrize(("failure", "reason"), START_FAILURES.values(), ids=START_FAILURES)
def test_a_start_process_that_fails_is_a_failed_start(daemon, monkeypatch, failure, reason):
    real_run, processes = daemon.box.run, []

    def run(command, **options):
        if START_MODULE not in command:
            return real_run(command, **options)
        processes.append((command[1:], options.get("timeout")))
        if command[3] == "b":
            daemon.box.tmux.add("b")
            return start_process("started", 0)
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(daemon.box, "run", run)
    daemon.start = None
    daemon.ask(5, "a", "r1")
    daemon.ask(10, "b", "r2")
    daemon.run(50)
    assert processes == [(["-m", START_MODULE, name, ACCOUNT], 180) for name in ("a", "b")]
    assert daemon.reason("r1") and reason in daemon.reason("r1") and daemon.told() == [refused("a"), woke("b")]


@pytest.mark.parametrize("in_a_process", [False, True])
def test_an_agent_that_turns_out_to_run_already_is_no_failure(daemon, in_a_process):
    """Someone else starts it just before the daemon does."""

    def start(name, account):
        daemon.box.tmux.add(name)
        raise NamedAgentAlreadyRunningError(f"{name} is running")

    def respond(command):
        if START_MODULE in command:
            daemon.box.tmux.add(command[3])
            return start_process("already_running", 1, "it runs")

    daemon.box.answers.append(respond)
    daemon.start = None if in_a_process else start
    daemon.ask(5, "a")
    daemon.run(50)
    assert "a" in daemon.box.tmux and daemon.reason() is None and daemon.told() == []


def test_a_request_whose_agent_ends_again_at_once_is_refused_and_starts_it_only_once(daemon):
    daemon.ask(5, "a")
    daemon.park(8, "a")
    daemon.box.at(20, lambda: setattr(daemon, "answered", daemon.reason()))
    daemon.run(100)
    assert daemon.names() == ["a"] and daemon.answered and daemon.told() == [woke("a"), refused("a")]


def test_a_reply_whose_request_is_gone_is_deleted(daemon):
    daemon.failing.add("a")
    daemon.ask(5, "a")
    daemon.withdraw(10)
    daemon.run(500)
    assert daemon.told() == [refused("a")] and daemon.reason() is None


@pytest.mark.parametrize("error", [FileNotFoundError("tmux"), subprocess.TimeoutExpired("tmux", 1)])
def test_a_request_that_meets_a_broken_tmux_is_refused_and_the_daemon_goes_on(daemon, error):
    def respond(command):
        if command[0] == "tmux":
            raise error

    daemon.box.at(4, lambda: daemon.box.answers.append(respond))
    daemon.ask(5, "a", "r1")
    daemon.box.at(10, lambda: setattr(daemon, "answered", daemon.reason("r1")))
    daemon.box.at(11, daemon.box.answers.clear)
    daemon.ask(12, "b", "r2")
    daemon.run(28)
    assert "tmux" in daemon.answered and daemon.names() == ["b"] and daemon.told() == [refused("a"), woke("b")]


# --- the config and the state file


IGNORED_KEYS = {
    "missing": {"scratchpad_id": None, "folder_id": None},
    "of the wrong type": {
        "scratchpad_id": 5,
        "mac_agents": "agy",
        "handoffs_folder_id": [],
        "note": {},
        "agents": {"a": {"github_account": ACCOUNT, "harness": "claude", "github_app": False, "session_note": "x"}},
    },
}


@pytest.mark.parametrize("change", IGNORED_KEYS.values(), ids=IGNORED_KEYS)
def test_keys_that_the_daemon_does_not_use_are_ignored(daemon, change):
    daemon.write_config(**change)
    daemon.ask(5, "a")
    daemon.run(20)
    assert daemon.names() == ["a"]


STATE_FILES = {
    "an older daemon's": '{"scratchpad_id": "ANOTHER", "seen_header_counts": {}, "pending_wakes": {"b": "[2026-12-08 16:01 PST — x → b]"}}',
    "damaged": "{",
    "not an object": "[]",
    "empty": "",
}


@pytest.mark.parametrize("content", STATE_FILES.values(), ids=STATE_FILES)
def test_what_the_state_file_holds_does_not_matter(daemon, content):
    daemon.state_file.write_text(content)
    daemon.ask(5, "a")
    daemon.run(20)
    assert daemon.names() == ["a"]


# --- what changes while the daemon runs


UNUSABLE_CONFIGS = {  # what the file holds, and what becomes of the alert
    "not JSON": ("{", None),
    "no agents": ({}, {"returncode": 2}),
    "gone": (None, {"error": subprocess.TimeoutExpired("python", 30)}),
    "not JSON, and an alert that can't be run": ("{", {"error": FileNotFoundError("python")}),
}


@pytest.mark.parametrize(("unusable", "alert_failure"), UNUSABLE_CONFIGS.values(), ids=UNUSABLE_CONFIGS)
def test_a_changed_config_counts_from_the_next_look_and_one_that_cannot_be_used_only_alerts(daemon, unusable, alert_failure):
    alerts = []  # (sender, the config that the alert names, the agents in it)

    def respond(command):
        if ALERT_MODULE not in command:
            return None
        config = Path(command[command.index("--config") + 1])
        agents = json.loads(config.read_text())["agents"]
        alerts.append((command[command.index("--from") + 1], config, {name: agent["github_account"] for name, agent in agents.items()}))
        if alert_failure and "error" in alert_failure:
            raise alert_failure["error"]
        return subprocess.CompletedProcess(command, alert_failure["returncode"], "", "failed") if alert_failure else None

    daemon.box.answers.append(respond)
    daemon.accounts = {"b": OTHER_ACCOUNT}
    known = {"b": OTHER_ACCOUNT, "c": ACCOUNT}  # b's account is another one, c is new, and a is gone
    daemon.change_config(5, known)
    for request, name in {"r1": "a", "r2": "b", "r3": "c"}.items():
        daemon.ask(6, name, request)
        daemon.withdraw(12, request)
    daemon.park(15, "b")
    daemon.change_config(20, unusable)
    daemon.ask(21, "b", "r4")
    daemon.change_config(40, {**known, "d": ACCOUNT})
    daemon.ask(41, "d", "r5")
    daemon.run(60)
    assert sorted(daemon.told()[:3]) == [refused("a"), woke("b"), woke("c")] and daemon.told()[3:] == [woke("b"), woke("d")]
    assert daemon.starts[2][0] <= 23 and daemon.starts[3][0] <= 43
    assert alerts == [("named_agent_wake_daemon", daemon.state_file.with_name("state_alert_agents.json"), known)]


def wait_for_a_helper(daemon):
    """The request can be served from 20 on, and its sender got through at 30."""
    daemon.box.tmux.add("a-park")
    daemon.park(20, "a-park")
    daemon.ask(1, "a")
    daemon.withdraw(30)


def keep_a_refused_request(daemon):
    daemon.failing.add("a")
    daemon.ask(1, "a")
    daemon.withdraw(30)


def break_the_config(daemon):
    daemon.change_config(1, "{")
    daemon.change_config(30, dict.fromkeys(AGENTS, ACCOUNT))


@pytest.mark.parametrize(
    ("hold_up", "ready_until", "replaced_at"),
    [
        (lambda daemon: None, 60, 5),
        (wait_for_a_helper, 60, 30),
        (wait_for_a_helper, 25, None),
        (keep_a_refused_request, 60, 30),
        (keep_a_refused_request, 25, None),
        (break_the_config, 60, 30),
        (break_the_config, 25, None),
    ],
    ids=[
        "nothing holds it up",
        *("a helper", "a helper, and not ready any more"),
        *("a refused request", "a refused request, and not ready any more"),
        *("the config", "the config, and not ready any more"),
    ],
)
def test_new_code_replaces_the_daemon_only_when_no_request_is_there_and_its_config_can_be_used(daemon, hold_up, ready_until, replaced_at):
    """New code is ready from 5 on. If it isn't any more when nothing holds the daemon up, it isn't remembered."""
    hold_up(daemon)
    daemon.is_new_code_ready = lambda: 5 <= daemon.box.now < ready_until
    if replaced_at is None:
        daemon.run(60)
        assert daemon.replaced == []
    else:
        with pytest.raises(ReplacedError):
            daemon.run(60)
        [(moment, name, process_id)] = daemon.replaced
        assert replaced_at <= moment <= replaced_at + 2 and (name, process_id) == ("named_agent_wake_daemon", str(os.getpid()))
    assert not (daemon.requests / "daemon.pid").exists()
    assert daemon.names() == (["a"] if hold_up is wait_for_a_helper else [])


def test_the_daemon_gives_a_sign_of_life_between_two_sleeps_and_around_each_command(daemon, monkeypatch):
    done = []

    def note(what, function):
        def noted(*arguments, **options):
            done.append(what or " ".join(map(str, arguments[0])))
            return function(*arguments, **options)

        return noted

    def respond(command):
        if START_MODULE in command:
            if command[3] == "b":
                raise subprocess.TimeoutExpired("python", 180)
            daemon.box.tmux.add(command[3])
            return start_process("started", 0)
        return subprocess.CompletedProcess(command, 2, "", "failed") if ALERT_MODULE in command else None

    daemon.box.answers.append(respond)
    daemon.start, daemon.tell_alive = None, note("alive", lambda: None)
    monkeypatch.setattr(daemon.box, "sleep", note("sleep", daemon.box.sleep))
    monkeypatch.setattr(daemon.box, "run", note("", daemon.box.run))
    daemon.ask(5, "a", "r1")
    daemon.ask(10, "b", "r2")
    daemon.change_config(15, "{")
    daemon.run(25)
    commands = [place for place, what in enumerate(done) if what not in ("alive", "sleep")]
    for program in ("tmux ", f"{START_MODULE} a ", f"{START_MODULE} b ", ALERT_MODULE):
        assert any(program in done[place] for place in commands), program
    assert [done[place] for place in commands if (done[place - 1], done[place + 1]) != ("alive", "alive")] == []
    sleeps = [place for place, what in enumerate(done) if what == "sleep"]
    assert len(sleeps) > 10 and all("alive" in done[first:second] for first, second in pairwise(sleeps))


# --- the command


@pytest.fixture
def cli(daemon):
    """Runs the command and returns its exit code, its events and its stderr.

    The command has no fake sleep. So that a daemon that wrongly goes on doesn't hang the test, it is interrupted after 10 seconds, and then exits 130."""

    def interrupt(*_):
        raise KeyboardInterrupt

    def run_cli(*, by_default=False):
        out, err = io.StringIO(), io.StringIO()
        arguments = [] if by_default else ["--config", str(daemon.box.config), "--state-file", str(daemon.state_file)]
        signal.alarm(10)
        try:
            code = run_named_agent_wake_daemon_cli(arguments, run=daemon.box.run, out=out, err=err)
        finally:
            signal.alarm(0)
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

    before = signal.signal(signal.SIGALRM, interrupt)
    yield run_cli
    signal.signal(signal.SIGALRM, before)


def assert_error(result):
    code, events, err = result
    assert code == 2 and [(event["kind"], event["output_state"]) for event in events] == [("error", "error")] and err


BAD_CONFIGS = {
    "no agents": {"agents": None},
    "empty agents": {"agents": {}},
    "agents not an object": {"agents": ["a"]},
    "a bad name": {"agents": {"_a": {"github_account": ACCOUNT}}},
    "an agent that isn't an object": {"agents": {"a": ACCOUNT}},
    "an agent with no account": {"agents": {"a": {}}},
    "a bad account": {"agents": {"a": {"github_account": "../x"}}},
}


@pytest.mark.parametrize("change", BAD_CONFIGS.values(), ids=BAD_CONFIGS)
def test_a_bad_config_is_an_error_without_an_alert(daemon, cli, change):
    daemon.write_config(**change)
    assert_error(cli())
    assert daemon.box.alerts == []


@pytest.mark.parametrize("content", [None, "{", "[]"])
def test_a_config_that_cannot_be_read_is_an_error_without_an_alert(daemon, cli, content):
    daemon.box.config.unlink()
    if content:
        daemon.box.config.write_text(content)
    assert_error(cli())
    assert daemon.box.alerts == []


def assert_one_alert(daemon):
    assert [sender for sender, _ in daemon.box.alerts] == ["named_agent_wake_daemon"]


def test_a_second_daemon_on_one_state_file_is_an_error_and_the_first_goes_on(daemon, cli):
    results = []
    daemon.box.at(10, lambda: results.append(cli()))
    daemon.ask(12, "a")
    daemon.run(20)
    assert_error(results[0])
    assert_one_alert(daemon)
    assert daemon.names() == ["a"]


def block_the_state_folder(daemon):
    daemon.state_file.parent.rmdir()
    daemon.state_file.parent.write_text("a file where the folder should be")


def block_the_requests_folder(daemon):
    daemon.requests.write_text("a file where the folder should be")


@pytest.mark.parametrize("block", [block_the_state_folder, lambda daemon: daemon.state_file.mkdir(), block_the_requests_folder])
def test_a_state_file_or_a_requests_folder_that_cannot_be_written_is_an_error(daemon, cli, block):
    block(daemon)
    assert_error(cli())
    assert_one_alert(daemon)


@pytest.mark.parametrize("failure", [2, FileNotFoundError("python"), subprocess.TimeoutExpired("python", 30)], ids=["exits 2", "can't run", "hangs"])
def test_an_alert_that_fails_changes_neither_the_exit_nor_the_event(daemon, cli, failure):
    tried = []

    def respond(command):
        if ALERT_MODULE in command:
            tried.append(command)
            if isinstance(failure, Exception):
                raise failure
            return subprocess.CompletedProcess(command, failure, "", "failed")

    daemon.box.answers.append(respond)
    block_the_requests_folder(daemon)
    assert_error(cli())
    assert len(tried) == 1


@pytest.mark.parametrize("by_default", [False, True], ids=["paths given", "default paths"])
def test_the_command_starts_agents_in_new_processes_until_ctrl_c(daemon, cli, monkeypatch, request, by_default):
    """Ctrl-C comes during the second start. With the paths given, the second agent comes into the config only while the daemon starts the first one."""
    accounts = {"a": ACCOUNT, "b": ACCOUNT if by_default else OTHER_ACCOUNT}
    if by_default:  # the wake hook's tests check that it uses the same folder for requests by default
        monkeypatch.setenv("HOME", str(RUN_HOME))
        config, state_file = RUN_HOME / ".config/nn-agents/nn-agents.json", RUN_HOME / ".local/state/nn-agents/named_agent_wake_daemon_state.json"
        daemon.requests = Path(f"{state_file}.wake-requests")
        for file in (config, state_file):  # other tests use these folders too
            file.parent.mkdir(parents=True, exist_ok=True)
            request.addfinalizer(lambda file=file: file.unlink(missing_ok=True))
        request.addfinalizer(lambda: shutil.rmtree(daemon.requests))
        config.write_text(daemon.box.config.read_text())
    else:
        daemon.write_config(agents={"a": {"github_account": ACCOUNT}})
    processes = []

    def ask_for(name):
        daemon.write_request(name, time.time() + 180, request=f"for_{name}")

    def add_the_second_agent():
        daemon.write_config(agents={name: {"github_account": account} for name, account in accounts.items()})
        os.utime(daemon.box.config, (EPOCH, EPOCH))  # surely another time than before
        ask_for("b")

    def respond(command):
        if START_MODULE in command:
            processes.append(command[1:])
            if len(processes) == 2:
                raise KeyboardInterrupt
            daemon.box.tmux.add(command[3])
            if not by_default:
                add_the_second_agent()
            return start_process("started", 0)

    daemon.box.answers.append(respond)
    for name in AGENTS if by_default else ["a"]:
        ask_for(name)
    code, events, _ = cli(by_default=by_default)
    assert code == 130 and sorted(processes) == [["-m", START_MODULE, name, account] for name, account in accounts.items()]
    assert [(event["kind"], event["agent"]) for event in events] == [("woke", processes[0][2])]


@pytest.mark.parametrize("arguments", [["--unknown"], ["--config"], ["extra"]])
def test_a_bad_argument_exits_2_with_nothing_on_stdout(daemon, capsys, arguments):
    out = io.StringIO()
    with pytest.raises(SystemExit) as exit_info:
        run_named_agent_wake_daemon_cli(arguments, run=daemon.box.run, out=out, err=io.StringIO())
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out + out.getvalue() == "" and "usage" in printed.err


def test_help_exits_0(daemon):
    with pytest.raises(SystemExit) as exit_info:
        run_named_agent_wake_daemon_cli(["--help"], run=daemon.box.run)
    assert exit_info.value.code == 0
