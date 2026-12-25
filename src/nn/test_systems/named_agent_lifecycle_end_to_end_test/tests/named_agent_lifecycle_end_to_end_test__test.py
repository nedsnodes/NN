from __future__ import annotations

import fcntl
import json
import subprocess
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_park import build_named_agent_park_parser
from nn.test_systems.named_agent_lifecycle_end_to_end_test.named_agent_lifecycle_end_to_end_test import (
    END_TO_END_TEST_LATE_SENDER,
    END_TO_END_TEST_SENDER,
    Clock,
    EndToEndTestPaths,
    is_finished_model_turn,
    main,
)

NAME = "nn-lifecycle-trial"


def _assistant_line(model: str, stop_reason: str) -> str:
    return json.dumps({"type": "assistant", "message": {"model": model, "stop_reason": stop_reason}}) + "\n"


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


class FakeLifecycle:
    """tmux, the trial agent, its park helper, the resume daemon and Drive, simulated on a fake clock.

    Each switch turns off one behaviour, so a test can show the driver catches that failure.
    """

    def __init__(self, **faults) -> None:
        self.t = 0.0
        self.sessions: dict[str, int] = {}
        self.next_pid = 100
        self.entries: list[tuple[str, str, list[str], str]] = []  # header, sender, recipients, body
        self.minute = 0
        self.state_text = "Index: x\n\nLast updated: then · Status: active · Last scratchpad entry handled: [none]"
        self.events: list[tuple[float, str, dict]] = []
        self.calls: list[list[str]] = []
        self.daemon_seen: list[str] | None = None
        self.crashed = False
        self.faults = faults
        self.presets_needed = faults.get("presets_needed", False)
        self.paths: EndToEndTestPaths | None = None  # set by _run
        self.session_id = ""
        self.typed = ""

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
    def add_entry(self, sender: str, recipients: list[str], body: str = "") -> str:
        self.minute += 1
        header = f"[2026-12-08 10:{self.minute:02d} PST — {sender} → {', '.join(recipients)}]"
        self.entries.append((header, sender, recipients, body))
        return header

    def write_transcript(self, text: str) -> None:
        folder = self.paths.claude_projects_folder / "trial"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{self.session_id}.jsonl").open("a", encoding="utf-8") as transcript:
            transcript.write(text)

    def start(self, *, resumed: bool = False) -> None:
        self.next_pid += 1
        self.sessions[NAME] = self.next_pid
        self.starts = getattr(self, "starts", 0) + 1
        if not resumed:
            self.session_id = f"session-{self.starts}"
        self.write_transcript(SYNTHETIC if resumed else '{"type": "user"}\n')
        record = self.paths.session_record(NAME)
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
            self.at(10, "turn")

    def _on_restart(self) -> None:
        self.start()

    def _on_turn(self) -> None:
        if NAME in self.sessions:
            self.write_transcript(FINISHED_TURN)

    def _on_agent_parks(self, hand_off: bool, cursor_after: int) -> None:
        if NAME in self.sessions:
            if self.faults.get("old_session_replies"):
                self.write_transcript(FINISHED_TURN)
            self.sessions[f"{NAME}-park"] = 1
            self.at(20, "helper_kills", hand_off=hand_off, cursor_after=cursor_after)

    def _on_helper_kills(self, hand_off: bool, cursor_after: int) -> None:
        self.sessions.pop(NAME, None)
        self.paths.session_record(NAME).unlink()
        self.parks = getattr(self, "parks", 0) + 1
        if not (self.faults.get("final_helper_lingers") and self.parks == 4):
            self.sessions.pop(f"{NAME}-park", None)
        late = any(NAME in r for _, s, r, _ in self.entries[cursor_after:] if s != NAME)
        if hand_off:
            restart = not self.faults.get("hand_off_no_restart")
        else:
            restart = late and not self.faults.get("late_entry_ignored") or self.faults.get("restarts_after_clean_park")
        if restart and self.faults.get("restart_delay_s"):
            self.at(self.faults["restart_delay_s"], "restart")
        elif restart:
            self.start()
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
                    status = "active" if self.typed.startswith("Hand off") else "parked"
                    cursor = self.entries[-1][0]
                    assert f"Status: {status} · Last scratchpad entry handled: {cursor}" in self.state_text, "the handoff doc must be ready first"
                    if self.faults.get("api_error_on_request"):
                        self.write_transcript(FINISHED_TURN + API_ERROR + "\n")  # an earlier turn must not hide the error
                        return ok()
                    self.requests = [*getattr(self, "requests", []), self.typed]
                    if not self.faults.get("agent_ignores_requests"):
                        self.at(15, "agent_parks", hand_off=self.typed.startswith("Hand off"), cursor_after=len(self.entries))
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
            if module.endswith("named_agent_resume_daemon"):
                headers = [e[0] for e in self.entries]
                if self.daemon_seen is None:
                    self.daemon_seen = headers
                elif not self.faults.get("daemon_no_wake") and NAME not in self.sessions and any(h not in self.daemon_seen for h in headers):
                    self.start()
                return ok()
        if cmd[2] == "nn.agent_systems.named_agents.send_named_agent_message":
            self.alerts = getattr(self, "alerts", []) + [kwargs["input"]]
            return ok("{}")
        if "nn-gdocs" in cmd[0]:
            return self.nn_gdocs(cmd, ok, fail)
        raise AssertionError(f"unexpected command {cmd}")

    def nn_gdocs(self, cmd, ok, fail):
        if self.faults.get("drive_down"):
            return subprocess.CompletedProcess(cmd, 2, "", "HTTP 503")
        sub = cmd[3]
        if sub == "list-folder":
            return ok(json.dumps({"files": [{"id": "STATE", "name": f"NN {NAME}__handoff"}]}))
        if sub == "read":
            if cmd[4] == "STATE":
                return ok(json.dumps({"text": self.state_text, "revision_id": "R"}))
            return ok(json.dumps({"text": "\n".join(f"{h} {b}" for h, _, _, b in self.entries)}))
        if sub == "edit-replace-all":
            if not self.faults.get("state_write_ignored"):
                self.state_text = cmd[cmd.index("--text") + 1]
            return ok("{}")
        if sub == "entry-post":
            sender, to, body = cmd[cmd.index("--from") + 1], cmd[cmd.index("--to") + 1], cmd[-1]
            header = self.add_entry(sender, to.split(","), body)
            return ok(json.dumps({"header": header}))
        raise AssertionError(f"unexpected nn-gdocs call {cmd}")


@pytest.fixture
def paths(tmp_path: Path) -> EndToEndTestPaths:
    p = EndToEndTestPaths(
        checkout=tmp_path / "NN-test",
        worktrees_folder=tmp_path / "wt",
        results_folder=tmp_path / "results",
        park_log_folder=tmp_path / "agents-state",
        alert_config=tmp_path / "nn-agents.json",
        instructions_folder=tmp_path / "instructions",
        claude_projects_folder=tmp_path / "projects",
        nn_gdocs=tmp_path / "nn-gdocs",
    )
    (p.checkout / ".git").mkdir(parents=True)
    (p.worktree(NAME) / ".claude").mkdir(parents=True)
    (p.worktree(NAME) / ".claude" / "settings.local.json").write_text('{"model": "haiku"}', encoding="utf-8")
    p.instructions_folder.mkdir()
    p.instructions(NAME).write_text("Your scratchpad is TEST-SCRATCH.", encoding="utf-8")
    p.alert_config.write_text(json.dumps({"folder_id": "REAL-FOLDER", "scratchpad_id": "REAL-SCRATCH"}), encoding="utf-8")
    (tmp_path / "test.json").write_text(
        json.dumps({"folder_id": "TEST-FOLDER", "scratchpad_id": "TEST-SCRATCH", "agents": {NAME: {"github_account": "mac-claude"}}}), encoding="utf-8"
    )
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
    for key in ("start_first_turn_s", "crash_first_turn_s", "late_entry_restart_s", "late_entry_first_turn_s", "resume_first_turn_s", "hand_off_first_turn_s"):
        assert key in out["timings"]
    line = json.loads(paths.results().read_text(encoding="utf-8").splitlines()[-1])
    assert line["output_state"] == "pass" and paths.last_run_stamp().is_file()
    assert not getattr(world, "alerts", []) and not paths.alerts_folder().exists()
    assert NAME not in world.sessions and f"{NAME}-park" not in world.sessions


def test_tools_run_from_the_test_checkout_and_park_uses_the_test_config(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys)
    uv_runs = [c for c in world.calls if c[:2] == ["uv", "run"]]
    assert uv_runs and all(c[c.index("--project") + 1] == str(paths.checkout) for c in uv_runs)
    requests = world.requests
    assert len(requests) == 4 and all(f"--config {paths.checkout.parent / 'test.json'}" in b for b in requests)
    assert any("--hand-off" in b for b in requests)
    daemon = next(c for c in uv_runs if c[c.index("-m") + 1].endswith("resume_daemon"))
    assert "--once" in daemon and daemon[daemon.index("--config") + 1] == str(paths.checkout.parent / "test.json")
    assert all("REAL-SCRATCH" not in c and "REAL-FOLDER" not in c for c in world.calls)


def test_late_entry_has_its_own_sender_and_the_cursor_is_the_request(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys)
    late = [i for i, e in enumerate(world.entries) if e[1] == END_TO_END_TEST_LATE_SENDER]
    assert len(late) == 1
    request_header = world.entries[late[0] - 1][0]
    assert world.entries[late[0] - 1][1] == END_TO_END_TEST_SENDER and world.entries[late[0]][0] != request_header


@pytest.mark.parametrize(
    ("fault", "step", "needle"),
    [
        ("agent_ignores_requests", "late_entry", "park helper session"),
        ("late_entry_ignored", "late_entry", "a new nn-lifecycle-trial session after the late entry"),
        ("restarts_after_clean_park", "park", "started again after a clean park"),
        ("daemon_no_wake", "resume", "isn't running"),
        ("hand_off_no_restart", "hand_off", "a new nn-lifecycle-trial session after the hand-off"),
        ("final_helper_lingers", "final_park", "park helper nn-lifecycle-trial-park to finish"),
    ],
)
def test_each_broken_step_fails_names_the_step_and_sends_one_alert(paths, capsys, fault, step, needle) -> None:
    world = FakeLifecycle(**{fault: True})
    code, out = _run(paths, world, capsys)
    assert code == 1 and out["output_state"] == "fail" and out["failed_step"] == step, out
    assert needle in out["reasons"][0]
    assert len(world.alerts) == 1 and "FAILED" in world.alerts[0] and f"at step {step}" in world.alerts[0]
    assert len(list(paths.alerts_folder().iterdir())) == 1
    assert NAME not in world.sessions and f"{NAME}-park" not in world.sessions, "teardown must kill every trial session"


@pytest.mark.parametrize(
    ("start", "step", "needle"),
    [
        (1, "start", "a finished first turn from nn-lifecycle-trial"),
        (2, "crash", "a finished turn from the resumed"),  # the first session's finished turn and the synthetic line don't count
        (3, "late_entry", "a finished first turn from the restarted"),
        (4, "resume", "after the resume daemon's wake"),
        (5, "hand_off", "after the hand-off"),
    ],
)
def test_a_start_whose_model_never_finishes_a_turn_fails_its_step(paths, capsys, start, step, needle) -> None:
    # The old session finishes a turn as it parks, which must not count for the new one.
    code, out = _run(paths, FakeLifecycle(no_turn_at_starts=(start,), old_session_replies=True), capsys)
    assert code == 1 and out["failed_step"] == step and needle in out["reasons"][0], out


@pytest.mark.parametrize(
    ("fault", "step"),
    [
        ({"api_error_at_start": 1}, "start"),
        ({"api_error_at_start": 2}, "crash"),
        ({"api_error_at_start": 4}, "resume"),
        ({"api_error_on_request": True}, "late_entry"),
    ],
)
def test_a_failed_model_call_is_no_answer_not_a_regression(paths, capsys, fault, step) -> None:
    world = FakeLifecycle(**fault)
    code, out = _run(paths, world, capsys)
    assert code == 2 and out["output_state"] == "no_answer" and out["failed_step"] == step and "rate limited" in out["reasons"][0], out
    assert "not a code regression" in world.alerts[0] and NAME not in world.sessions


@pytest.mark.parametrize(
    ("line", "finished"),
    [
        (FINISHED_TURN, True),
        (TOOL_CALL, False),
        (SYNTHETIC, False),
        (_assistant_line("<synthetic>", "end_turn"), False),
        ('{"type": "user", "message": {"content": "hi"}}', False),
        (FINISHED_TURN[:40], False),  # half written
    ],
)
def test_only_a_turn_the_model_finished_counts(line, finished) -> None:
    assert is_finished_model_turn(line.encode()) is finished


def test_a_request_that_cannot_be_typed_fails_the_step(paths, capsys) -> None:
    world = FakeLifecycle(override=_when(lambda c: c[:2] == ["tmux", "send-keys"], _answer(1, err="no pane")))
    code, out = _run(paths, world, capsys)
    assert code == 1 and out["failed_step"] == "late_entry" and "couldn't type" in out["reasons"][0] and "no pane" in out["reasons"][0]


def test_drive_down_is_no_answer_not_a_regression(paths, capsys) -> None:
    world = FakeLifecycle(drive_down=True)
    code, out = _run(paths, world, capsys)
    assert code == 2 and out["output_state"] == "no_answer"
    assert "HTTP 503" in out["reasons"][0] and not world.sessions
    assert json.loads(paths.results().read_text(encoding="utf-8"))["output_state"] == "no_answer"


def test_alert_for_no_answer_says_it_is_not_a_regression(paths, capsys, monkeypatch) -> None:
    world = FakeLifecycle()
    original = world.nn_gdocs

    def flaky(cmd, ok, fail):
        if cmd[3] == "entry-post":
            return subprocess.CompletedProcess(cmd, 2, "", "HTTP 503")
        return original(cmd, ok, fail)

    world.nn_gdocs = flaky
    _, out = _run(paths, world, capsys)
    assert out["output_state"] == "no_answer" and "not a code regression" in world.alerts[0]


def test_a_run_stops_at_its_30_minute_limit_even_inside_a_step(paths, capsys, monkeypatch) -> None:
    monkeypatch.setattr(
        "nn.test_systems.named_agent_lifecycle_end_to_end_test.named_agent_lifecycle_end_to_end_test.END_TO_END_TEST_FIRST_TURN_TIMEOUT_S", 10**6
    )
    world = FakeLifecycle(no_turn_at_starts=(1,))
    _, out = _run(paths, world, capsys)
    assert "1800s limit ran out" in out["reasons"][0] and 30 * 60 <= world.t < 30 * 60 + 10
    assert NAME not in world.sessions


def _input_error(paths, capsys, world=None, *args) -> dict:
    world = world or FakeLifecycle()
    code, out = _run(paths, world, capsys, *args)
    assert code == 2 and out["output_state"] == "error", out
    assert not any(c[:2] == ["uv", "run"] and "--dry-run" not in c for c in world.calls), "nothing may start on an input error"
    return out


def test_a_name_without_trial_suffix_is_refused(paths, capsys) -> None:
    out = _input_error(paths, capsys, None, "--name", "nn-leader")
    assert "doesn't end in '-trial'" in out["reasons"][0]


def test_missing_haiku_setting_is_refused_with_the_fix(paths, capsys) -> None:
    (paths.worktree(NAME) / ".claude" / "settings.local.json").unlink()
    out = _input_error(paths, capsys)
    assert '{"model": "haiku"}' in out["reasons"][0] and "echo" in out["reasons"][0]


def test_presets_needed_is_refused_so_claude_json_is_never_written(paths, capsys) -> None:
    out = _input_error(paths, capsys, FakeLifecycle(presets_needed=True))
    assert "would write ~/.claude.json" in out["reasons"][0]


def test_test_config_naming_the_shared_scratchpad_is_refused(paths, capsys) -> None:
    config = paths.checkout.parent / "test.json"
    config.write_text(json.dumps({"folder_id": "F", "scratchpad_id": "REAL-SCRATCH", "agents": {NAME: {}}}), encoding="utf-8")
    out = _input_error(paths, capsys)
    assert "give the test its own scratchpad" in out["reasons"][0]


def test_test_config_without_the_trial_agent_is_refused(paths, capsys) -> None:
    config = paths.checkout.parent / "test.json"
    config.write_text(json.dumps({"folder_id": "F", "scratchpad_id": "S", "agents": {}}), encoding="utf-8")
    out = _input_error(paths, capsys)
    assert "no agents['nn-lifecycle-trial']" in out["reasons"][0]


def test_leftover_trial_session_is_refused_and_left_alone(paths, capsys) -> None:
    world = FakeLifecycle()
    world.sessions[NAME] = 7
    out = _input_error(paths, capsys, world)
    assert "already running" in out["reasons"][0] and world.sessions[NAME] == 7


def test_dry_run_moves_nothing_starts_nothing_posts_nothing_records_nothing(paths, capsys) -> None:
    world = FakeLifecycle()
    code, out = _run(paths, world, capsys, "--dry-run")
    assert code == 0 and out["output_state"] == "pass" and out["dry_run"] and len(out["planned_actions"]) == 7
    assert not any(c[0] == "git" and ("fetch" in c or "checkout" in c) for c in world.calls)
    assert not any("entry-post" in c or "edit-replace-all" in c for c in world.calls)
    assert not world.sessions and not paths.results().exists()


def test_a_second_run_while_one_holds_the_lock_is_busy(paths, capsys) -> None:
    paths.results_folder.mkdir(parents=True)
    with paths.lock().open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        world = FakeLifecycle()
        code, out = _run(paths, world, capsys)
    assert code == 2 and out["output_state"] == "busy" and not world.calls


def test_unexpected_crash_is_an_error_json_and_is_still_recorded(paths, capsys) -> None:
    def boom(cmd, **kwargs):
        raise RuntimeError("kaboom")

    code = main(["--config", str(paths.checkout.parent / "test.json")], paths=paths, run=boom, clock=Clock(now=lambda: 0.0, sleep=lambda s: None))
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["output_state"] == "error" and "kaboom" in out["reasons"][0]
    assert json.loads(paths.results().read_text(encoding="utf-8"))["output_state"] == "error"
    assert len(list(paths.alerts_folder().iterdir())) == 1
    assert any("couldn't record" in w for w in out["warnings"]), "the alert post also crashed, and that is reported"


@pytest.mark.parametrize("text", ["Scratchpads: TEST-SCRATCH and REAL-SCRATCH.", "You have no scratchpad."])
def test_instructions_must_name_only_the_test_scratchpad(paths, capsys, text) -> None:
    paths.instructions(NAME).write_text(text, encoding="utf-8")
    out = _input_error(paths, capsys)
    assert "must name the test scratchpad TEST-SCRATCH and never the shared one REAL-SCRATCH" in out["reasons"][0]


def test_a_turn_finished_before_the_new_pane_is_seen_still_counts(paths, capsys) -> None:
    world = FakeLifecycle(restart_delay_s=12, instant_turn=True, old_session_replies=True)
    code, out = _run(paths, world, capsys)
    assert code == 0 and out["output_state"] == "pass"


def test_an_nn_gdocs_refusal_is_a_failure_not_no_answer(paths, capsys) -> None:
    world = FakeLifecycle()
    original = world.nn_gdocs

    def refusing(cmd, ok, fail):
        if cmd[3] == "edit-replace-all":
            return subprocess.CompletedProcess(cmd, 1, "", "revision conflict")
        return original(cmd, ok, fail)

    world.nn_gdocs = refusing
    code, out = _run(paths, world, capsys)
    assert code == 1 and out["output_state"] == "fail" and "refused (exit 1)" in out["reasons"][0]


def test_a_failure_in_the_park_log_fails_the_step(paths, capsys) -> None:
    paths.park_log_folder.mkdir(parents=True)
    paths.park_log(NAME).write_text("2026-12-07 09:00:00 named_agent_park: FAILED: an old failure from an earlier run\n", encoding="utf-8")
    world = FakeLifecycle(helper_log_failure=paths.park_log(NAME))
    code, out = _run(paths, world, capsys)
    assert code == 1 and out["failed_step"] == "hand_off" and "restart for hand-off failed: boom" in out["reasons"][0]


def test_each_request_ends_with_a_command_named_agent_park_parses(paths, capsys) -> None:
    """Round trip: the command the agent copies out of the entry must parse in named_agent_park, with nothing stray."""
    world = FakeLifecycle()
    _run(paths, world, capsys)
    requests = world.requests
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


def _is_tool(module: str):
    def matches(cmd) -> bool:
        return cmd[:2] == ["uv", "run"] and cmd[cmd.index("-m") + 1].endswith(module) and "--dry-run" not in cmd

    return matches


@pytest.mark.parametrize(
    ("override", "state", "step", "needle"),
    [
        (_when(lambda c: c[0] == "git" and "fetch" in c, _answer(1)), "no_answer", "preflight", "git fetch"),
        (_when(lambda c: c[0] == "git" and "checkout" in c, _answer(1)), "error", "preflight", "can't check out"),
        (_when(lambda c: c[:2] == ["uv", "sync"], _answer(1)), "no_answer", "preflight", "uv sync"),
        (_when(lambda c: c[0] == "git" and "fetch" in c, _raise(subprocess.TimeoutExpired("git", 120))), "no_answer", "preflight", "git failed to run"),
        (_when(lambda c: c[0] == "tmux" and c[1] == "has-session", _raise(OSError("no tmux"))), "no_answer", "preflight", "tmux failed to run"),
        (_when(_is_tool("named_agent_start"), _answer(2, json.dumps({"output_state": "error", "reasons": ["no token"]}))), "fail", "start", "no token"),
        (_when(_is_tool("named_agent_resume_daemon"), _answer(2)), "fail", "resume", "first pass"),
        (_when(lambda c: "list-folder" in c, _answer(0, json.dumps({"files": []}))), "error", "preflight", "found 0 docs"),
        (
            _when(lambda c: "list-folder" in c, _answer(0, json.dumps({"files": [{"id": i, "name": f"NN {NAME}__handoff"} for i in "AB"]}))),
            "error",
            "preflight",
            "found 2 docs",
        ),
    ],
)
def test_each_outside_failure_gets_the_right_state_and_step(paths, capsys, override, state, step, needle) -> None:
    world = FakeLifecycle(override=override)
    code, out = _run(paths, world, capsys)
    assert out["output_state"] == state and out["failed_step"] == step and needle in out["reasons"][0], out
    assert code == (1 if state == "fail" else 2)


def test_resume_daemon_failing_on_its_second_pass_fails_the_resume_step(paths, capsys) -> None:
    def second_pass_fails(world, cmd):
        if _is_tool("named_agent_resume_daemon")(cmd) and world.daemon_seen is not None:
            return subprocess.CompletedProcess(cmd, 2, "", "daily cap")
        return None

    code, out = _run(paths, FakeLifecycle(override=second_pass_fails), capsys)
    assert code == 1 and out["failed_step"] == "resume" and "daily cap" in out["reasons"][0]


def test_sha_option_reaches_git_checkout(paths, capsys) -> None:
    world = FakeLifecycle()
    _run(paths, world, capsys, "--sha", "feedface")
    checkout = next(c for c in world.calls if c[0] == "git" and "checkout" in c)
    assert checkout[-1] == "feedface" and "--detach" in checkout


@pytest.mark.parametrize("missing", ["instructions", "worktree", "config"])
def test_missing_inputs_are_refused(paths, capsys, missing) -> None:
    import shutil

    if missing == "instructions":
        paths.instructions(NAME).unlink()
    elif missing == "worktree":
        shutil.rmtree(paths.worktree(NAME))
    else:
        (paths.checkout.parent / "test.json").unlink()
    out = _input_error(paths, capsys)
    assert {"instructions": "can't read the trial instructions", "worktree": "no trial worktree", "config": "can't read the test config"}[missing] in out[
        "reasons"
    ][0]


def test_a_session_that_survives_teardown_is_reported(paths, capsys) -> None:
    def unkillable(world, cmd):
        if cmd[:2] == ["tmux", "kill-session"] and cmd[-1] == f"={NAME}" and world.faults.get("armed"):
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return None

    world = FakeLifecycle(override=unkillable, no_turn_at_starts=(1,))
    world.faults["armed"] = True
    _, out = _run(paths, world, capsys)
    assert out["output_state"] == "fail" and any("couldn't kill tmux sessions ['nn-lifecycle-trial']" in w for w in out["warnings"])


@pytest.mark.parametrize(
    ("post", "needle"),
    [
        (_answer(2), "send_named_agent_message exit 2"),
        (_raise(subprocess.TimeoutExpired("claude", 120)), "timed out"),
    ],
)
def test_a_failed_alert_post_is_a_warning_and_the_alert_file_remains(paths, capsys, post, needle) -> None:
    world = FakeLifecycle(no_turn_at_starts=(1,), override=_when(lambda c: "nn.agent_systems.named_agents.send_named_agent_message" in c, post))
    _, out = _run(paths, world, capsys)
    assert out["output_state"] == "fail"
    assert any("couldn't send the alert to maintenance_manager" in w and needle in w and "alerts" in w for w in out["warnings"]), out["warnings"]


@pytest.mark.parametrize("content", [None, "{}"])
def test_a_missing_or_empty_alert_config_is_refused(paths, capsys, content) -> None:
    if content is None:
        paths.alert_config.unlink()
    else:
        paths.alert_config.write_text(content, encoding="utf-8")
    out = _input_error(paths, capsys)
    assert "can't read the alert scratchpad" in out["reasons"][0]


def test_start_that_says_started_but_leaves_no_session_fails(paths, capsys) -> None:
    def started_nothing(world, cmd):
        if _is_tool("named_agent_start")(cmd):
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"output_state": "started"}), "")
        return None

    code, out = _run(paths, FakeLifecycle(override=started_nothing), capsys)
    assert code == 1 and out["failed_step"] == "start" and "doesn't exist" in out["reasons"][0]


def test_a_resume_of_another_session_fails_the_crash_step(paths, capsys) -> None:
    code, out = _run(paths, FakeLifecycle(crash_resumes_another_session=True), capsys)
    assert code == 1 and out["failed_step"] == "crash" and "'other'" in out["reasons"][0]


def test_a_crashed_session_that_is_not_resumed_fails_the_crash_step(paths, capsys) -> None:
    code, out = _run(paths, FakeLifecycle(crash_not_resumed=True), capsys)
    assert code == 1 and out["failed_step"] == "crash" and "resumed False" in out["reasons"][0]
