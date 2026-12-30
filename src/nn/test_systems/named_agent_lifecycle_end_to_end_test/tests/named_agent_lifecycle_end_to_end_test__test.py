from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_park import build_named_agent_park_parser
from nn.agent_systems.named_agents.named_agent_wake_daemon import build_named_agent_wake_daemon_parser
from nn.test_systems.named_agent_lifecycle_end_to_end_test.named_agent_lifecycle_end_to_end_test import (
    Clock,
    EndToEndTestPaths,
    main,
)

NAME = "nn-lifecycle-trial"
DAEMON = f"{NAME}-wake-daemon"
DEFAULT_AGENTS = {NAME: {"github_account": "mac-claude"}}


def _assistant_line(model: str, stop_reason: str) -> str:
    return json.dumps({"type": "assistant", "message": {"model": model, "stop_reason": stop_reason}}) + "\n"


OPENING_PROMPT = json.dumps({"type": "user", "message": {"content": "Start up."}}) + "\n"
FINISHED_TURN = _assistant_line("claude-haiku-5-5", "end_turn")
TOOL_CALL = _assistant_line("claude-haiku-5-5", "tool_use")
SYNTHETIC = _assistant_line("<synthetic>", "stop_sequence")  # Claude Code's own note, written as it resumes a session
API_ERROR = json.dumps(
    {
        "type": "assistant",
        "isApiErrorMessage": True,
        "message": {"model": "<synthetic>", "stop_reason": "stop_sequence", "content": [{"type": "text", "text": "rate limited"}]},
    }
)


def _between_turns(message_file: str) -> str:
    return json.dumps({"type": "user", "message": {"content": f"A message for you: {message_file}"}}) + "\n"


def _during_a_turn(message_file: str) -> str:
    return json.dumps({"type": "attachment", "attachment": {"type": "queued_command", "prompt": f"A message for you: {message_file}"}}) + "\n"


def _queue_operation(message_file: str) -> str:
    return json.dumps({"type": "queue-operation", "operation": "enqueue", "content": f"A message for you: {message_file}"}) + "\n"


def _agent_reads_the_file(message_file: str) -> str:
    """The agent's own tool call and its result, which both name the message file."""
    call = {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": message_file}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": f"{message_file}: hello"}
    lines = [
        {"type": "assistant", "message": {"model": "claude-haiku-5-5", "stop_reason": "tool_use", "content": [call]}},
        {"type": "user", "message": {"content": [result]}},
    ]
    return "".join(json.dumps(line) + "\n" for line in lines)


def _another_message(message_file: str) -> str:
    return _between_turns("/messages/another.md")


class FakeLifecycle:
    """tmux, the trial agent, its park helper and the wake daemon, simulated on a fake clock.

    Each fault changes one behaviour, so a test can show the driver catches that failure. A run parks four times
    (late_message, park, hand_off, final_park) and sends two messages (late_message, resume). A fault read with
    fault_at can be a dict, which gives its value for some of these only: {2: value} is the second park or message.
    """

    def __init__(self, **faults) -> None:
        self.t = 0.0
        self.sessions: dict[str, int] = {}
        self.next_pid = 100
        self.events: list[tuple[float, str, dict]] = []
        self.calls: list[list[str]] = []
        self.daemon_ready_file: Path | None = None
        self.unread: list[str] = []  # the message files that the daemon hasn't delivered yet
        self.sent: list[dict] = []
        self.requests: list[dict] = []  # each request to park or hand off that was typed
        self.parks = 0
        self.wakes = 0
        self.crashed = False
        self.faults = faults
        self.presets_needed = faults.get("presets_needed", False)
        self.paths: EndToEndTestPaths | None = None  # set by _run
        self.session_id = ""
        self.typed = ""

    def fault_at(self, name: str, number: int, default=None):
        value = self.faults.get(name, default)
        return value.get(number, default) if isinstance(value, dict) else value

    # --- clock ---
    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds
        due = sorted((e for e in self.events if e[0] <= self.t), key=lambda e: e[0])
        self.events = [e for e in self.events if e[0] > self.t]
        for _, kind, data in due:
            getattr(self, f"_on_{kind}")(**data)

    def at(self, delay: float, kind: str, **data) -> None:
        self.events.append((self.t + delay, kind, data))

    # --- simulated agent and helper ---
    def write_transcript(self, text: str) -> None:
        folder = self.paths.claude_projects_folder / "trial"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{self.session_id}.jsonl").open("a", encoding="utf-8") as transcript:
            transcript.write(text)

    def make_socket(self, pid: int) -> None:
        folder = self.paths.park_log_folder / "claude_tmp" / NAME / "cc-socks"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{pid}.sock").unlink(missing_ok=True)
        # The full path can be longer than the 107 bytes that bind accepts, so bind the bare name from inside the folder.
        with contextlib.chdir(folder), socket.socket(socket.AF_UNIX) as messages:
            messages.bind(f"{pid}.sock")

    def start(self, *, resumed: bool = False) -> None:
        self.next_pid += 1
        self.sessions[NAME] = self.next_pid
        if not self.faults.get("no_socket"):
            self.make_socket(self.next_pid + self.faults.get("socket_pid_offset", 0))
        self.starts = getattr(self, "starts", 0) + 1
        if not resumed:
            self.session_id = f"session-{self.starts}"
        self.write_transcript(SYNTHETIC if resumed else OPENING_PROMPT)
        record = self.paths.park_log_folder / NAME / "session_record.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({"session_id": self.session_id}), encoding="utf-8")
        self.write_transcript(TOOL_CALL)
        if self.starts == self.faults.get("api_error_at_start"):
            self.write_transcript(API_ERROR + "\n")
            return
        if self.starts in self.faults.get("no_turn_at_starts", ()):
            return
        if self.faults.get("instant_turn"):  # finished before the driver's next poll can see the new pane
            self._on_turn()
        else:
            self.at(self.faults.get("turn_s", 10), "turn")

    def _on_restart(self) -> None:
        self.start()

    def _on_daemon_ready(self) -> None:
        if self.faults.get("daemon_ends_early"):
            self.sessions.pop(DAEMON, None)
        if DAEMON in self.sessions:
            self.daemon_ready_file.parent.mkdir(parents=True, exist_ok=True)
            self.daemon_ready_file.write_text("1", encoding="utf-8")
            self.at(self.faults.get("daemon_wakes_s", 5), "daemon_looks")

    def _on_daemon_looks(self) -> None:
        if DAEMON not in self.sessions:
            return
        parking = f"{NAME}-park" in self.sessions
        if self.unread and NAME not in self.sessions and not parking and not self.fault_at("daemon_no_wake", self.wakes + 1):
            self.wakes += 1
            message_file = self.unread.pop()
            self.start(resumed=bool(self.fault_at("wake_resumes_the_old_session", self.wakes)))
            for delay, line in self.fault_at("received", self.wakes, ((0, _between_turns),)):
                self.at(delay, "received", text=line(message_file))
        self.at(self.faults.get("daemon_wakes_s", 5), "daemon_looks")

    def _on_received(self, text: str) -> None:
        self.write_transcript(text)

    def _on_turn(self) -> None:
        if NAME in self.sessions and self.faults.get("half_written_turn"):  # claude is still writing the line when the command reads it
            self.write_transcript(FINISHED_TURN[:40])
            self.at(20, "rest_of_turn")
        elif NAME in self.sessions:
            self.write_transcript(FINISHED_TURN)

    def _on_rest_of_turn(self) -> None:
        if self.faults["half_written_turn"] != "forever":
            self.write_transcript(FINISHED_TURN[40:])

    def _on_agent_parks(self, hand_off: bool) -> None:
        if NAME in self.sessions:
            if self.faults.get("old_session_replies"):
                self.write_transcript(FINISHED_TURN)
            self.sessions[f"{NAME}-park"] = 1
            self.at(self.fault_at("helper_kills_s", self.parks + 1, 20), "helper_kills", hand_off=hand_off)

    def _on_helper_kills(self, hand_off: bool) -> None:
        self.sessions.pop(NAME, None)
        (self.paths.park_log_folder / NAME / "session_record.json").unlink()
        self.parks += 1
        if not (self.faults.get("final_helper_lingers") and self.parks == 4):
            self.sessions.pop(f"{NAME}-park", None)
        if hand_off:
            delay = None if self.faults.get("hand_off_no_restart") else self.faults.get("restart_delay_s", 0)
        else:
            delay = self.fault_at("restarts_after_clean_park_s", self.parks)
        if delay == 0:
            self.start()
        elif delay is not None:
            self.at(delay, "restart")
        if hand_off and self.faults.get("helper_log_failure"):
            with self.faults["helper_log_failure"].open("a", encoding="utf-8") as log:
                log.write("2026-12-08 10:00:00 named_agent_park: FAILED: restart for hand-off failed: boom\n")

    # --- the fake runner ---
    def __call__(self, cmd, **kwargs):
        cmd = list(cmd)
        self.calls.append(cmd)
        override = self.faults.get("override")
        if override is not None and (answer := override(self, cmd)) is not None:
            return answer
        ok = lambda out="": subprocess.CompletedProcess(cmd, 0, out, "")
        fail = lambda err="": subprocess.CompletedProcess(cmd, 1, "", err)
        if cmd[:2] == ["tmux", "new-session"]:
            assert cmd[cmd.index("-s") + 1] == DAEMON and DAEMON not in self.sessions, cmd
            words = shlex.split(cmd[-1])
            self.daemon_ready_file = Path(words[words.index("--state-file") + 1] + ".wake-requests") / "daemon.pid"
            self.sessions[DAEMON] = 2
            self.at(self.faults.get("daemon_ready_s", 3), "daemon_ready")
            return ok()
        if cmd[0] == "tmux":
            target = cmd[cmd.index("-t") + 1].lstrip("=")
            if cmd[1] == "has-session":
                return ok() if target in self.sessions else fail()
            if cmd[1] == "list-panes":
                return ok(f"{self.sessions[target]} claude\n") if target in self.sessions else fail("no session")
            if cmd[1] == "send-keys":
                assert target == f"{NAME}:" and NAME in self.sessions
                if cmd[-2] == "-l":
                    self.typed += cmd[-1]
                elif cmd[-1] == "Enter":
                    if self.faults.get("api_error_on_request"):
                        self.write_transcript(FINISHED_TURN + API_ERROR + "\n")  # an earlier turn must not hide the error
                        return ok()
                    self.requests.append({"text": self.typed, "daemon_runs": DAEMON in self.sessions})
                    if not self.faults.get("agent_ignores_requests"):
                        self.at(self.faults.get("agent_parks_s", 15), "agent_parks", hand_off=self.typed.startswith("Hand off"))
                    self.typed = ""
                return ok()
            if cmd[1] == "kill-session":
                self.sessions.pop(target, None)
                return ok()
        if cmd[:2] == ["kill", "-KILL"]:
            assert cmd[2] == str(self.sessions[NAME])
            del self.sessions[NAME]
            self.crashed = True
            return ok()
        if cmd[0] == "git":
            return ok("abc123def456\n") if "rev-parse" in cmd else ok()
        if cmd[:2] == ["uv", "sync"]:
            return ok()
        if _is_send(cmd):
            message_file = f"/messages/{len(self.sent) + 1}.md"
            parking = f"{NAME}-park" in self.sessions
            self.sent.append({"to": cmd[-2], "text": cmd[-1], "agent_runs": NAME in self.sessions, "parking": parking, "daemon_runs": DAEMON in self.sessions})
            if NAME in self.sessions and not parking:  # the real one gives it to a running agent at once
                self.write_transcript(_between_turns(message_file))
                return ok(json.dumps({"output_state": "sent", "message_file": message_file}))
            if self.daemon_ready_file is None or str(self.daemon_ready_file.parent) not in cmd:
                return self.refusal(cmd, "no daemon watches this requests folder")
            if self.faults.get("old_session_gets_the_late_message") and len(self.sent) == 1:
                self.write_transcript(_between_turns(message_file))
            # Like the real one, it answers once the daemon has started the agent, and refuses after 180 seconds.
            self.unread.append(message_file)
            began = self.t
            deadline = began + 180
            while self.unread and self.t < deadline:
                self.sleep(1)
            if self.unread:
                self.unread.clear()
                return self.refusal(cmd, "the daemon didn't start it")
            self.sent[-1]["took_s"] = self.t - began
            return ok(json.dumps({"output_state": "sent", "message_file": message_file}))
        if cmd[:2] == ["uv", "run"]:
            module, args = cmd[cmd.index("-m") + 1], cmd[cmd.index("-m") + 2 :]
            if module.endswith("named_agent_start"):
                if "--dry-run" in args:
                    return ok(json.dumps({"output_state": "started", "presets_needed": self.presets_needed}))
                resumed = self.crashed and "--fresh" not in args and not self.faults.get("crash_not_resumed")
                self.crashed = False
                self.start(resumed=resumed)
                return ok(
                    json.dumps(
                        {
                            "output_state": "started",
                            "resumed": resumed,
                            "session_id": "other" if self.faults.get("crash_resumes_another_session") and resumed else self.session_id,
                        }
                    )
                )
        if cmd[2] == "nn.agent_systems.named_agents.send_named_agent_message":
            self.alerts = getattr(self, "alerts", []) + [kwargs["input"]]
            return ok("{}")
        raise AssertionError(f"unexpected command {cmd}")

    def refusal(self, cmd, why: str) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 1, json.dumps({"output_state": "not_sent", "refused": {NAME: why}, "unknown": {}}), "")


def _is_send(cmd: list[str]) -> bool:
    return cmd[:2] == ["uv", "run"] and "-c" in cmd and (cmd[-5], cmd[-3]) == ("--from", "--to")


def _write_config(paths, agents=DEFAULT_AGENTS) -> None:
    config = {} if agents is None else {"agents": agents}
    (paths.checkout.parent / "test.json").write_text(json.dumps(config), encoding="utf-8")


@pytest.fixture
def paths(tmp_path: Path) -> EndToEndTestPaths:
    p = EndToEndTestPaths(
        checkout=tmp_path / "NN-test",
        worktrees_folder=tmp_path / "wt",
        results_folder=tmp_path / "results",
        park_log_folder=tmp_path / "agents-state",
        claude_projects_folder=tmp_path / "projects",
    )
    (p.checkout / ".git").mkdir(parents=True)
    ((p.worktrees_folder / NAME) / ".claude").mkdir(parents=True)
    ((p.worktrees_folder / NAME) / ".claude" / "settings.local.json").write_text('{"model": "haiku"}', encoding="utf-8")
    _write_config(p)
    return p


def _run(paths, world, capsys, *args) -> tuple[int, dict]:
    world.paths = paths
    config = str(paths.checkout.parent / "test.json")
    code = main(["--config", config, *args], paths=paths, run=world, clock=Clock(now=world.now, sleep=world.sleep))
    return code, json.loads(capsys.readouterr().out)


def test_every_step_passes_and_nobody_is_told(paths, capsys) -> None:
    world = FakeLifecycle()
    code, out = _run(paths, world, capsys)
    assert code == 0 and out["output_state"] == "pass", out
    assert out["sha"] == "abc123def456"
    timings = out["timings"]
    assert all(isinstance(seconds, int | float) for seconds in timings.values()), timings
    for step in ("start", "crash", "late_message", "resume", "hand_off"):
        assert 0 < timings[f"{step}_first_turn_s"] <= 120, (step, timings)
    for step, sent in zip(("late_message", "resume"), world.sent, strict=True):
        assert timings[f"{step}_message_sent_s"] == pytest.approx(sent["took_s"], abs=0.1), (step, timings)
    line = json.loads((paths.results_folder / "named_agent_lifecycle.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert line["output_state"] == "pass"
    assert not getattr(world, "alerts", []) and not (paths.results_folder / "alerts").exists()
    assert not world.sessions


def test_tools_run_from_the_test_checkout_and_park_uses_the_test_config(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys)
    uv_runs = [c for c in world.calls if c[:2] == ["uv", "run"]]
    assert uv_runs and all(c[c.index("--project") + 1] == str(paths.checkout) for c in uv_runs)
    requests = [request["text"] for request in world.requests]
    assert len(requests) == 4 and all(f"--config {paths.checkout.parent / 'test.json'}" in b for b in requests)
    assert ["--hand-off" in b for b in requests] == [False, False, True, False]
    (daemon,) = [c for c in world.calls if c[:2] == ["tmux", "new-session"]]
    words = shlex.split(daemon[-1])
    assert str(paths.checkout) in words and words[words.index("--config") + 1] == str(paths.checkout.parent / "test.json")
    sends = [c for c in world.calls if _is_send(c)]
    assert len(sends) == 2
    for send in sends:
        assert words[words.index("--state-file") + 1] + ".wake-requests" in send, "the message must go to the test's own daemon"
        assert str(paths.results_folder / "named_agent_lifecycle_messages") in send
        assert "--never_keep" in send, "a kept trial message would later go to a real agent"


@pytest.mark.parametrize(
    ("fault", "step"),
    [
        ({"agent_ignores_requests": True}, "late_message"),
        ({"daemon_no_wake": {1: True}}, "late_message"),
        ({"restarts_after_clean_park_s": {2: 0}}, "park"),
        ({"restarts_after_clean_park_s": {2: 25}}, "park"),
        ({"daemon_no_wake": {2: True}}, "resume"),
        ({"hand_off_no_restart": True}, "hand_off"),
        ({"final_helper_lingers": True}, "final_park"),
        ({"restarts_after_clean_park_s": {4: 0}}, "final_park"),
    ],
)
def test_each_broken_step_fails_names_the_step_and_sends_one_alert(paths, capsys, fault, step) -> None:
    world = FakeLifecycle(**fault)
    code, out = _run(paths, world, capsys)
    assert code == 1 and out["output_state"] == "fail" and out["failed_step"] == step, out
    assert out["reasons"]
    assert len(world.alerts) == 1
    assert len(list((paths.results_folder / "alerts").iterdir())) == 1
    assert not world.sessions, "teardown must kill every trial session"


@pytest.mark.parametrize(
    ("start", "step"),
    [
        (1, "start"),
        (2, "crash"),  # the first session's finished turn and the synthetic line don't count
        (3, "late_message"),
        (4, "resume"),
        (5, "hand_off"),
    ],
)
def test_a_start_whose_model_never_finishes_a_turn_fails_its_step(paths, capsys, start, step) -> None:
    # The old session finishes a turn as it parks, which must not count for the new one.
    code, out = _run(paths, FakeLifecycle(no_turn_at_starts=(start,), old_session_replies=True), capsys)
    assert code == 1 and out["failed_step"] == step and out["reasons"], out


@pytest.mark.parametrize(
    ("fault", "step"),
    [
        ({"api_error_at_start": 1}, "start"),
        ({"api_error_at_start": 2}, "crash"),
        ({"api_error_at_start": 3}, "late_message"),
        ({"api_error_at_start": 4}, "resume"),
        ({"api_error_on_request": True}, "late_message"),
    ],
)
def test_a_failed_model_call_is_step_malfunctioned_not_a_regression(paths, capsys, fault, step) -> None:
    world = FakeLifecycle(**fault)
    code, out = _run(paths, world, capsys)
    assert code == 2 and out["output_state"] == "step_malfunctioned" and out["failed_step"] == step and out["reasons"], out
    assert "unavailable" in world.alerts[0] and "timer" in world.alerts[0] and NAME not in world.sessions


def test_a_request_that_cannot_be_typed_fails_the_step(paths, capsys) -> None:
    world = FakeLifecycle(override=_when(lambda c: c[:2] == ["tmux", "send-keys"], _answer(1, err="no pane")))
    code, out = _run(paths, world, capsys)
    assert code == 1 and out["failed_step"] == "late_message" and out["reasons"]


def test_a_run_stops_at_its_30_minute_limit_even_inside_a_step(paths, capsys) -> None:
    # Each wait stays within its own limit, and together they pass 30 minutes in the last step.
    world = FakeLifecycle(turn_s=105, agent_parks_s=165, helper_kills_s={1: 165, 2: 215, 3: 215, 4: 215})
    code, out = _run(paths, world, capsys)
    assert (code, out["output_state"], out["failed_step"]) == (1, "fail", "final_park"), out
    assert 30 * 60 <= world.t < 30 * 60 + 10 and NAME not in world.sessions


@pytest.mark.parametrize(
    ("faults", "step"),
    [
        ({"turn_s": 105}, None),
        ({"turn_s": 135}, "start"),
        ({"agent_parks_s": 165}, None),
        ({"agent_parks_s": 195}, "late_message"),
        # In the first park a message waits, and the send tool refuses it 180 seconds after the send began.
        ({"helper_kills_s": {1: 165}}, None),
        ({"helper_kills_s": {1: 195}}, "late_message"),
        ({"helper_kills_s": {2: 215, 3: 215, 4: 215}}, None),
        ({"helper_kills_s": {2: 250}}, "park"),
        ({"daemon_ready_s": 50}, None),
        ({"daemon_ready_s": 70}, "late_message"),
    ],
)
def test_each_wait_has_the_promised_limit(paths, capsys, faults, step) -> None:
    code, out = _run(paths, FakeLifecycle(**faults), capsys)
    assert (code, out["output_state"], out.get("failed_step")) == ((0, "pass", None) if step is None else (1, "fail", step)), out


def _input_error(paths, capsys, world=None, *args) -> dict:
    world = world or FakeLifecycle()
    code, out = _run(paths, world, capsys, *args)
    assert code == 2 and out["output_state"] == "error", out
    assert not any(c[:2] == ["uv", "run"] and "--dry-run" not in c for c in world.calls), "nothing may start on an input error"
    return out


def test_a_name_without_trial_suffix_is_refused(paths, capsys) -> None:
    # Everything else that nn-leader needs is right, so only its name can be refused.
    (paths.worktrees_folder / NAME).rename(paths.worktrees_folder / "nn-leader")
    _write_config(paths, agents={"nn-leader": {"github_account": "mac-claude"}})
    world = FakeLifecycle()
    out = _input_error(paths, capsys, world, "--name", "nn-leader")
    assert out["reasons"] and out["failed_step"] == "preflight"


def test_another_name_that_ends_in_trial_is_accepted(paths, capsys) -> None:
    """The same setup as in the test above, so that test fails only because of the name."""
    (paths.worktrees_folder / NAME).rename(paths.worktrees_folder / "other-trial")
    _write_config(paths, agents={"other-trial": {"github_account": "mac-claude"}})
    world = FakeLifecycle()
    code, out = _run(paths, world, capsys, "--name", "other-trial", "--dry-run")
    assert (code, out["output_state"]) == (0, "pass"), out


def test_a_missing_worktree_is_refused_with_the_command_that_makes_it(paths, capsys) -> None:
    # Neither the name nor the account is a default, so the command must take both from this run.
    _write_config(paths, agents={"other-trial": {"github_account": "mac-claude"}})
    out = _input_error(paths, capsys, None, "--name", "other-trial", "--account", "other-account")
    _, *after = " ".join(out["reasons"]).split("named_agent_create")
    assert len(after) == 1, out
    words = {word.strip("`'\".,;:()") for word in after[0].split()}
    assert {"other-trial", "other-account", "--trial", "--no-start"} <= words, out


def test_missing_haiku_setting_is_refused_with_the_fix(paths, capsys) -> None:
    ((paths.worktrees_folder / NAME) / ".claude" / "settings.local.json").unlink()
    out = _input_error(paths, capsys)
    assert '{"model": "haiku"}' in " ".join(out["reasons"])


def test_presets_needed_is_refused_so_claude_json_is_never_written(paths, capsys) -> None:
    out = _input_error(paths, capsys, FakeLifecycle(presets_needed=True))
    assert ".claude.json" in " ".join(out["reasons"])


def test_test_config_without_the_trial_agent_is_refused(paths, capsys) -> None:
    _write_config(paths, agents={})
    out = _input_error(paths, capsys)
    assert out["reasons"]


def test_leftover_trial_session_is_refused_and_left_alone(paths, capsys) -> None:
    world = FakeLifecycle()
    world.sessions[NAME] = 7
    out = _input_error(paths, capsys, world)
    assert out["reasons"] and world.sessions[NAME] == 7


def test_dry_run_moves_nothing_starts_nothing_posts_nothing_records_nothing(paths, capsys) -> None:
    world = FakeLifecycle()
    code, out = _run(paths, world, capsys, "--dry-run")
    assert code == 0 and out["output_state"] == "pass"
    assert not any(c[0] == "git" and ("fetch" in c or "checkout" in c) for c in world.calls)
    assert not world.sent and not world.requests
    assert not world.sessions and not (paths.results_folder / "named_agent_lifecycle.jsonl").exists()


def test_a_second_run_while_one_holds_the_lock_is_busy(paths, capsys) -> None:
    paths.results_folder.mkdir(parents=True)
    with (paths.results_folder / "named_agent_lifecycle.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        world = FakeLifecycle()
        code, out = _run(paths, world, capsys)
    assert code == 2 and out["output_state"] == "busy" and not world.calls


def test_unexpected_crash_is_an_error_json_and_is_still_recorded(paths, capsys) -> None:
    def boom(cmd, **kwargs):
        raise RuntimeError("kaboom")

    code = main(["--config", str(paths.checkout.parent / "test.json")], paths=paths, run=boom, clock=Clock(now=lambda: 0.0, sleep=lambda s: None))
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["output_state"] == "error" and out["reasons"]
    assert json.loads((paths.results_folder / "named_agent_lifecycle.jsonl").read_text(encoding="utf-8"))["output_state"] == "error"
    assert len(list((paths.results_folder / "alerts").iterdir())) == 1
    assert out["warnings"], "the alert post also crashed, and that is reported"


def test_a_turn_finished_before_the_new_pane_is_seen_still_counts(paths, capsys) -> None:
    world = FakeLifecycle(restart_delay_s=12, instant_turn=True, old_session_replies=True)
    code, out = _run(paths, world, capsys)
    assert code == 0 and out["output_state"] == "pass"


def test_a_failure_in_the_park_log_fails_the_step(paths, capsys) -> None:
    (paths.park_log_folder / NAME).mkdir(parents=True)
    (paths.park_log_folder / NAME / "park.log").write_text(
        "2026-12-07 09:00:00 named_agent_park: FAILED: an old failure from an earlier run\n", encoding="utf-8"
    )
    world = FakeLifecycle(helper_log_failure=(paths.park_log_folder / NAME / "park.log"))
    code, out = _run(paths, world, capsys)
    assert code == 1 and out["failed_step"] == "hand_off" and out["reasons"]


def test_each_request_ends_with_a_command_named_agent_park_parses(paths, capsys) -> None:
    """Round trip: the command the agent copies out of the entry must parse in named_agent_park, with nothing stray."""
    world = FakeLifecycle()
    _run(paths, world, capsys)
    requests = [request["text"] for request in world.requests]
    assert len(requests) == 4
    for body in requests:
        assert body.endswith("`")
        command = body.rsplit("Command: `", 1)[1][:-1]
        argv = command.split()
        args = build_named_agent_park_parser().parse_args(argv[argv.index("nn.agent_systems.named_agents.named_agent_park") + 1 :])
        assert args.name == NAME and args.account == "nn-claude" and args.config == paths.checkout.parent / "test.json"
        assert args.hand_off == body.startswith("Hand off")


def _answer(code: int, out: str = "", err: str = "boom"):
    return lambda world, cmd: subprocess.CompletedProcess(cmd, code, out, err)


def _raise(error: Exception):
    def answer(world, cmd):
        raise error

    return answer


def _when(predicate, answer):
    return lambda world, cmd: answer(world, cmd) if predicate(cmd) else None


def _at_message(number: int, answer):
    """Answer for the send command, for the first message (late_message) or the second (resume) only."""

    def override(world, cmd):
        return answer(world, cmd) if _is_send(cmd) and sum(map(_is_send, world.calls)) == number else None

    return override


def _is_tool(module: str):
    def matches(cmd) -> bool:
        return cmd[:2] == ["uv", "run"] and "-m" in cmd and cmd[cmd.index("-m") + 1].endswith(module) and "--dry-run" not in cmd

    return matches


@pytest.mark.parametrize(
    ("override", "state", "step"),
    [
        (_when(lambda c: c[0] == "git" and "fetch" in c, _answer(1)), "step_malfunctioned", "preflight"),
        (_when(lambda c: c[0] == "git" and "checkout" in c, _answer(1)), "error", "preflight"),
        (_when(lambda c: c[:2] == ["uv", "sync"], _answer(1)), "step_malfunctioned", "preflight"),
        (_when(lambda c: c[0] == "git" and "fetch" in c, _raise(subprocess.TimeoutExpired("git", 120))), "step_malfunctioned", "preflight"),
        (_when(lambda c: c[0] == "tmux" and c[1] == "has-session", _raise(OSError("no tmux"))), "step_malfunctioned", "preflight"),
        (_when(_is_tool("named_agent_start"), _answer(2, json.dumps({"output_state": "error", "reasons": ["no token"]}))), "fail", "start"),
        (_at_message(1, _raise(subprocess.TimeoutExpired("uv", 60))), "step_malfunctioned", "late_message"),
        (_at_message(2, _raise(FileNotFoundError("uv"))), "step_malfunctioned", "resume"),
        (_at_message(1, _answer(1)), "fail", "late_message"),
        (_at_message(2, _answer(0, "not json")), "fail", "resume"),
        (_when(lambda c: c[:2] == ["tmux", "new-session"], _answer(1)), "fail", "late_message"),
        (_when(lambda c: c[:2] == ["tmux", "new-session"], _raise(OSError("no tmux"))), "step_malfunctioned", "late_message"),
    ],
)
def test_each_outside_failure_gets_the_right_state_and_step(paths, capsys, override, state, step) -> None:
    world = FakeLifecycle(override=override)
    code, out = _run(paths, world, capsys)
    assert out["output_state"] == state and out["failed_step"] == step and out["reasons"], out
    assert code == (1 if state == "fail" else 2)


def test_the_first_message_goes_out_while_the_agent_parks_and_the_second_once_it_is_parked(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys)
    late, resume = world.sent
    assert late["to"] == resume["to"] == NAME and late["text"] and resume["text"]
    assert late["parking"] and late["daemon_runs"]
    assert not resume["agent_runs"] and not resume["parking"] and resume["daemon_runs"]


def test_a_daemon_that_ends_before_it_is_ready_fails_the_late_message_step(paths, capsys) -> None:
    world = FakeLifecycle(daemon_ends_early=True)
    code, out = _run(paths, world, capsys)
    assert (code, out["output_state"], out.get("failed_step")) == (1, "fail", "late_message") and out["reasons"], out


def test_one_daemon_runs_through_the_park_step_and_none_during_the_hand_off(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys)
    _, park, hand_off, final_park = (request["daemon_runs"] for request in world.requests)
    assert park and world.sent[1]["daemon_runs"] and not hand_off and not final_park
    assert len([c for c in world.calls if c[:2] == ["tmux", "new-session"]]) == 1, "the same daemon, so it also ran while the agent stayed parked"


@pytest.mark.parametrize("faults", [{}, {"restarts_after_clean_park_s": {2: 0}}], ids=["a pass", "a failure"])
def test_the_run_itself_uses_no_google_doc(paths, capsys, faults) -> None:
    world = FakeLifecycle(**faults)
    _run(paths, world, capsys)
    assert world.calls and not [c for c in world.calls if any("nn-gdocs" in word or "nn_gdocs" in word for word in c)]


RECEIVED = {
    "between turns": (((0, _between_turns),), True),
    "during a turn": (((5, _during_a_turn),), True),
    "once, beside lines that don't count": (((0, _queue_operation), (1, _between_turns), (2, _queue_operation), (3, _another_message)), True),
    "once, and the agent then reads the file": (((0, _between_turns), (1, _agent_reads_the_file)), True),
    "never": ((), False),
    "never, though the agent finds the file and reads it": (((0, _agent_reads_the_file),), False),
    "only a queue-operation": (((0, _queue_operation),), False),
    "only another message": (((0, _another_message),), False),
    "twice at once": (((0, _between_turns), (0, _between_turns)), False),
    "twice, in both forms": (((0, _between_turns), (5, _during_a_turn)), False),
    "again 25 seconds after the turn": (((0, _between_turns), (35, _between_turns)), False),
}


@pytest.mark.parametrize(("received", "passes"), RECEIVED.values(), ids=RECEIVED.keys())
def test_the_message_must_arrive_exactly_once(paths, capsys, received, passes) -> None:
    world = FakeLifecycle(received={2: received})
    code, out = _run(paths, world, capsys)
    assert (code, out["output_state"], out.get("failed_step")) == ((0, "pass", None) if passes else (1, "fail", "resume")), out
    assert not world.sessions


@pytest.mark.parametrize("case", ["during a turn", "never", "twice at once", "again 25 seconds after the turn"])
def test_the_message_sent_during_the_park_must_arrive_exactly_once(paths, capsys, case) -> None:
    received, passes = RECEIVED[case]
    code, out = _run(paths, FakeLifecycle(received={1: received}), capsys)
    assert (code, out["output_state"], out.get("failed_step")) == ((0, "pass", None) if passes else (1, "fail", "late_message")), out


def test_a_message_that_only_the_ending_session_receives_fails_the_late_message_step(paths, capsys) -> None:
    code, out = _run(paths, FakeLifecycle(old_session_gets_the_late_message=True, received={1: ()}), capsys)
    assert (code, out["output_state"], out.get("failed_step")) == (1, "fail", "late_message") and out["reasons"], out


@pytest.mark.parametrize(("message", "step"), [(1, "late_message"), (2, "resume")])
def test_a_message_that_wakes_the_old_session_fails_its_step(paths, capsys, message, step) -> None:
    code, out = _run(paths, FakeLifecycle(wake_resumes_the_old_session={message: True}), capsys)
    assert (code, out.get("failed_step")) == (1, step) and out["reasons"], out


def _requests_folder(send: list[str]) -> str:
    (folder,) = [argument for argument in send if argument.endswith(".wake-requests")]
    return folder


@pytest.mark.parametrize(
    ("message", "daemon_runs"), [(1, True), (2, True), (2, False)], ids=["late_message, a running daemon", "resume, a running daemon", "resume, no daemon"]
)
def test_the_real_program_accepts_the_send_command(paths, capsys, tmp_path, message, daemon_runs) -> None:
    """The real send program, as a dry run. Tests block tmux, so the trial agent looks parked."""
    world = FakeLifecycle()
    _run(paths, world, capsys)
    send = [c for c in world.calls if _is_send(c)][message - 1]
    requests = tmp_path / "test.wake-requests"  # the run has removed the daemon's own folder
    requests.mkdir()
    if daemon_runs:
        (requests / "daemon.pid").write_text(str(os.getpid()), encoding="utf-8")
    program = [str(requests) if argument == _requests_folder(send) else argument for argument in send[send.index("-c") :]]
    done = subprocess.run([sys.executable, *program, "--dry-run"], cwd=tmp_path, check=False, capture_output=True, text=True, timeout=60)
    assert done.stdout, done.stderr[-300:]
    answer = json.loads(done.stdout)
    assert (answer["output_state"] == "would_start") is daemon_runs, answer
    if daemon_runs:
        assert str(paths.results_folder / "named_agent_lifecycle_messages") in "\n".join(answer["planned_actions"]), answer


def test_the_real_daemon_accepts_its_command(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys)
    (daemon,) = [c for c in world.calls if c[:2] == ["tmux", "new-session"]]
    sends = [c for c in world.calls if _is_send(c)]
    words = shlex.split(daemon[-1])
    arguments = words[words.index("nn.agent_systems.named_agents.named_agent_wake_daemon") + 1 :]
    arguments = arguments[: next((i for i, word in enumerate(arguments) if ">" in word), None)]  # the shell takes the redirections
    options = build_named_agent_wake_daemon_parser().parse_args(arguments)
    assert str(options.config) == str(paths.checkout.parent / "test.json")
    assert sends and {f"{options.state_file}.wake-requests"} == {_requests_folder(send) for send in sends}


# What the send command prints when claude itself failed, as at a usage limit.
CLAUDE_FAILED = {"output_state": "not_sent", "sent": [], "kept": [], "refused": {NAME: "WHY"}, "unknown": {}, "claude_failed": [NAME], "reasons": ["WHY"]}


@pytest.mark.parametrize(
    ("message", "answer", "state"),
    [
        (1, {"output_state": "error", "refused": {}, "unknown": {NAME: "WHY"}}, "step_malfunctioned"),
        (2, {"output_state": "error", "refused": {}, "unknown": {NAME: "WHY"}}, "step_malfunctioned"),
        (1, {"output_state": "error", "refused": {NAME: "WHY"}, "unknown": {}}, "fail"),
        (2, {"output_state": "error", "refused": {NAME: "WHY"}}, "fail"),
        (1, {"output_state": "not_sent", "refused": {NAME: "WHY"}, "unknown": {}}, "fail"),
        (2, {"output_state": "not_sent", "refused": {NAME: "WHY"}, "unknown": {}, "claude_failed": []}, "fail"),
        (1, CLAUDE_FAILED, "step_malfunctioned"),
        (2, CLAUDE_FAILED, "step_malfunctioned"),
    ],
    ids=[
        "1, error, unknown",
        "2, error, unknown",
        "1, error, nothing unknown",
        "2, error, no unknown",
        "1, not_sent",
        "2, not_sent",
        "1, claude failed",
        "2, claude failed",
    ],
)
def test_a_message_that_isnt_sent_has_the_right_result_and_says_why(paths, capsys, message, answer, state) -> None:
    step = {1: "late_message", 2: "resume"}[message]
    world = FakeLifecycle(override=_at_message(message, _answer(2 if answer["output_state"] == "error" else 1, json.dumps(answer))))
    code, out = _run(paths, world, capsys)
    assert (code, out["output_state"], out["failed_step"]) == ({"fail": 1, "step_malfunctioned": 2}[state], state, step), out
    assert "WHY" in " ".join(out["reasons"]) and not world.sessions, out


def test_an_error_that_names_nobody_fails_the_resume_step(paths, capsys) -> None:
    broken = _answer(2, json.dumps({"output_state": "error", "reasons": ["x"], "refused": {}, "unknown": {}}))
    code, out = _run(paths, FakeLifecycle(override=_at_message(2, broken)), capsys)
    assert (code, out["output_state"], out["failed_step"]) == (1, "fail", "resume") and out["reasons"], out


def test_a_refusal_after_a_long_wait_leaves_no_session(paths, capsys) -> None:
    world = FakeLifecycle(daemon_wakes_s=400)
    code, out = _run(paths, world, capsys)
    assert (code, out["output_state"], out["failed_step"]) == (1, "fail", "late_message") and world.starts == 2, out
    assert "the daemon didn't start it" in " ".join(out["reasons"]), out
    assert not world.sessions


def test_sha_option_reaches_git_checkout(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys, "--sha", "feedface")
    checkout = next(c for c in world.calls if c[0] == "git" and "checkout" in c)
    assert checkout[-1] == "feedface"


@pytest.mark.parametrize(
    ("session", "faults"),
    [(NAME, {"no_turn_at_starts": (4,)}), (DAEMON, {"no_turn_at_starts": (4,)}), (f"{NAME}-park", {"final_helper_lingers": True})],
)
def test_a_session_that_survives_teardown_is_reported(paths, capsys, session, faults) -> None:
    def unkillable(world, cmd):
        if cmd[:2] == ["tmux", "kill-session"] and cmd[-1] == f"={session}":
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return None

    world = FakeLifecycle(override=unkillable, **faults)
    code, out = _run(paths, world, capsys)
    assert (code, out["output_state"]) == (1, "fail") and set(world.sessions) == {session}, out
    assert any(session in w for w in out["warnings"]), out


@pytest.mark.parametrize(
    ("post"),
    [
        (_answer(2)),
        (_raise(subprocess.TimeoutExpired("claude", 120))),
    ],
)
def test_a_failed_alert_post_is_a_warning_and_the_alert_file_remains(paths, capsys, post) -> None:
    world = FakeLifecycle(no_turn_at_starts=(1,), override=_when(lambda c: "nn.agent_systems.named_agents.send_named_agent_message" in c, post))
    _, out = _run(paths, world, capsys)
    assert out["output_state"] == "fail"
    assert out["warnings"] and len(list((paths.results_folder / "alerts").iterdir())) == 1


def test_start_that_says_started_but_leaves_no_session_fails(paths, capsys) -> None:
    def started_nothing(world, cmd):
        if _is_tool("named_agent_start")(cmd):
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"output_state": "started"}), "")
        return None

    code, out = _run(paths, FakeLifecycle(override=started_nothing), capsys)
    assert code == 1 and out["failed_step"] == "start" and out["reasons"]


@pytest.mark.parametrize("faults", [{"no_socket": True}, {"socket_pid_offset": 50}], ids=["no socket", "only another process's socket"])
def test_an_agent_without_its_socket_in_the_promised_place_fails_the_start_step(paths, capsys, faults) -> None:
    code, out = _run(paths, FakeLifecycle(**faults), capsys)
    assert (code, out["output_state"], out["failed_step"]) == (1, "fail", "start") and out["reasons"], out


def test_a_resume_of_another_session_fails_the_crash_step(paths, capsys) -> None:
    code, out = _run(paths, FakeLifecycle(crash_resumes_another_session=True), capsys)
    assert code == 1 and out["failed_step"] == "crash" and out["reasons"]


def test_a_crashed_session_that_is_not_resumed_fails_the_crash_step(paths, capsys) -> None:
    code, out = _run(paths, FakeLifecycle(crash_not_resumed=True), capsys)
    assert code == 1 and out["failed_step"] == "crash" and out["reasons"]


# --- Contract, sections 2 and 4


@pytest.mark.parametrize(
    ("arguments", "code"),
    [([], 2), (["--config"], 2), (["--config", "x", "--unknown"], 2), (["--config", "x", "--docs-account", "claude"], 2), (["--help"], 0)],
)
def test_a_bad_argument_and_help(paths, capsys, arguments, code) -> None:
    world = FakeLifecycle()
    with pytest.raises(SystemExit) as stop:
        main(arguments, paths=paths, run=world, clock=Clock(now=world.now, sleep=world.sleep))
    captured = capsys.readouterr()
    assert stop.value.code == code and (captured.out if code == 0 else captured.out == "" and "usage" in captured.err.lower()) and not world.calls


def test_the_output_has_the_promised_fields(paths, capsys) -> None:
    _, out = _run(paths, FakeLifecycle(), capsys, "--sha", "feedface")
    assert (
        out["suite"] == "named_agent_lifecycle" and out["name"] == NAME and out["sha"] and out["started_at"] and out["warnings"] == [] and out["reasons"] == []
    )
    assert out["config"] == str(paths.checkout.parent / "test.json") and "failed_step" not in out


def _kills(world) -> list[list[str]]:
    return [call for call in world.calls if "kill-session" in call or call[0] == "kill"]


WRONG_INPUTS = {
    "the config isn't JSON": lambda p, w: (p.checkout.parent / "test.json").write_text("{", encoding="utf-8"),
    "the config isn't an object": lambda p, w: (p.checkout.parent / "test.json").write_text("[]", encoding="utf-8"),
    "no config": lambda p, w: (p.checkout.parent / "test.json").unlink(),
    "no worktree": lambda p, w: shutil.rmtree(p.worktrees_folder / NAME),
    "no agents": lambda p, w: _write_config(p, agents=None),
    "another model": lambda p, w: ((p.worktrees_folder / NAME) / ".claude" / "settings.local.json").write_text('{"model": "opus"}', encoding="utf-8"),
    "NN-test isn't a checkout": lambda p, w: (p.checkout / ".git").rmdir(),
    "the park helper's session exists": lambda p, w: w.sessions.update({f"{NAME}-park": 5}),
    "the wake daemon's session exists": lambda p, w: w.sessions.update({DAEMON: 5}),
    "named_agent_start can't start it": lambda p, w: w.faults.update(
        override=lambda _w, c: subprocess.CompletedProcess(c, 2, '{"output_state": "error", "reasons": ["x"]}', "") if "--dry-run" in c else None
    ),
}


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["real run", "dry run"])
@pytest.mark.parametrize("change", WRONG_INPUTS.values(), ids=WRONG_INPUTS.keys())
def test_a_wrong_input_stops_before_the_first_step_and_kills_nothing(paths, capsys, change, options) -> None:
    world = FakeLifecycle()
    change(paths, world)
    out = _input_error(paths, capsys, world, *options)
    assert out["failed_step"] == "preflight" and not _kills(world), out
    assert (paths.results_folder / "named_agent_lifecycle.jsonl").exists() is not bool(options)


def test_a_dry_run_leaves_only_the_results_folder_and_an_empty_lock_file(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys, "--dry-run")
    assert [path.name for path in paths.results_folder.iterdir()] == ["named_agent_lifecycle.lock"]
    assert (paths.results_folder / "named_agent_lifecycle.lock").read_bytes() == b"" and not _kills(world)


def test_a_busy_run_kills_and_records_nothing(paths, capsys) -> None:
    paths.results_folder.mkdir(parents=True)
    world = FakeLifecycle()
    with (paths.results_folder / "named_agent_lifecycle.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        _, out = _run(paths, world, capsys)
    assert out["suite"] == "named_agent_lifecycle" and out["reasons"] and not world.calls
    assert [path.name for path in paths.results_folder.iterdir()] == ["named_agent_lifecycle.lock"]


@pytest.mark.parametrize("error", [FileNotFoundError("uv"), subprocess.TimeoutExpired("uv", 60)])
def test_an_nn_tool_that_cant_run_is_step_malfunctioned(paths, capsys, error) -> None:
    code, out = _run(paths, FakeLifecycle(override=_when(_is_tool("named_agent_start"), _raise(error))), capsys)
    assert (code, out["output_state"], out["failed_step"]) == (2, "step_malfunctioned", "start"), out


def test_each_run_adds_a_line(paths, capsys) -> None:
    lines = []
    for faults in ({}, {"api_error_at_start": 1}):
        code, out = _run(paths, FakeLifecycle(**faults), capsys)
        text = (paths.results_folder / "named_agent_lifecycle.jsonl").read_text(encoding="utf-8")
        assert text.splitlines()[:-1] == lines
        lines = text.splitlines()
        recorded = json.loads(lines[-1])
        assert recorded["output_state"] == out["output_state"] and recorded["started_at"] == out["started_at"]
    (alert,) = (paths.results_folder / "alerts").iterdir()
    assert "named_agent_lifecycle" in alert.name and json.loads(alert.read_text(encoding="utf-8"))["output_state"] == "step_malfunctioned" and code == 2


def test_the_message_names_the_suite_what_happened_the_results_and_how_to_run_it_again(paths, capsys) -> None:
    world = FakeLifecycle(no_turn_at_starts=(1,))
    _, out = _run(paths, world, capsys)
    (message,) = world.alerts
    assert "named_agent_lifecycle" in message and str(paths.results_folder) in message and "nn.test_systems.named_agent_lifecycle_end_to_end_test" in message
    assert out["failed_step"] in message and out["reasons"][0] in message, "it says what happened"
    assert "timer" not in message, "only after step_malfunctioned may it say when the timer runs the suite again"


def test_a_run_that_doesnt_pass_says_why_in_one_stderr_line(paths, capsys) -> None:
    world = FakeLifecycle(no_turn_at_starts=(1,))
    world.paths = paths
    main(["--config", str(paths.checkout.parent / "test.json")], paths=paths, run=world, clock=Clock(now=world.now, sleep=world.sleep))
    captured = capsys.readouterr()
    assert len(captured.err.strip().splitlines()) == 1 and "Traceback" not in captured.err


@pytest.mark.parametrize(("half", "expected"), [("for 20 seconds", (0, None)), ("forever", (1, "start"))])
def test_a_half_written_line_counts_only_once_it_is_whole(paths, capsys, half, expected) -> None:
    code, out = _run(paths, FakeLifecycle(half_written_turn=half), capsys)
    assert (code, out.get("failed_step")) == expected, out
