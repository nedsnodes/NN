from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.test_systems.end_to_end_test_timer_run.end_to_end_test_timer_run import END_TO_END_TEST_TIMER_WEEK_S, EndToEndTestTimerPaths, main

NOW = 1_000_000_000.0
MAIN = "c" * 40
SUITE = "named_agent_lifecycle"


class FakeGitAndSuite:
    def __init__(
        self,
        *,
        changed: str = "src/nn/agent_systems/named_agents/named_agent_park.py\n",
        outcome: str = "pass",
        fetch_fails: bool = False,
        suite_output: str | None = None,
    ):
        self.changed, self.outcome, self.fetch_fails, self.suite_output = changed, outcome, fetch_fails, suite_output
        self.suite_runs: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        cmd = list(cmd)
        if cmd[0] == "git":
            if "fetch" in cmd:
                return subprocess.CompletedProcess(cmd, 1 if self.fetch_fails else 0, "", "network down")
            if "rev-parse" in cmd:
                return subprocess.CompletedProcess(cmd, 0, MAIN + "\n", "")
            if "diff" in cmd:
                return subprocess.CompletedProcess(cmd, 0, self.changed, "")
        if cmd[1] == "-m":
            self.suite_runs.append(cmd)
            out = self.suite_output if self.suite_output is not None else json.dumps({"output_state": self.outcome, "reasons": ["why"]})
            return subprocess.CompletedProcess(cmd, 0, out, "")
        raise AssertionError(cmd)


@pytest.fixture
def paths(tmp_path: Path) -> EndToEndTestTimerPaths:
    return EndToEndTestTimerPaths(checkout=tmp_path / "NN-test", state=tmp_path / "state" / "end_to_end_test_timer.json")


def _run(paths, fake, capsys, *args, now=NOW):
    code = main(list(args), paths=paths, run=fake, clock=lambda: now, python="PY")
    return code, json.loads(capsys.readouterr().out)


def _state(paths, **record):
    paths.state.parent.mkdir(parents=True, exist_ok=True)
    paths.state.write_text(json.dumps({SUITE: {"last_attempted_sha": "a" * 40, "last_run_at": NOW - 3600, **record}}), encoding="utf-8")


def test_first_run_runs_the_suite_on_main_and_records_it(paths, capsys) -> None:
    fake = FakeGitAndSuite()
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "passed" and out["suites"][SUITE]["reason"] == "first run"
    assert fake.suite_runs[0][-2:] == ["--sha", MAIN] and "--config" in fake.suite_runs[0]
    record = json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]
    assert record == {"last_attempted_sha": MAIN, "last_run_at": NOW, "last_outcome": "pass", "last_passed_sha": MAIN}


def test_a_new_sha_touching_watched_paths_runs(paths, capsys) -> None:
    _state(paths)
    fake = FakeGitAndSuite(changed="docs/x.md\nsrc/nn/test_systems/end_to_end_test_timer_run/a.py\n")
    code, out = _run(paths, fake, capsys)
    assert code == 0 and len(fake.suite_runs) == 1 and "src/nn/test_systems/end_to_end_test_timer_run/a.py" in out["suites"][SUITE]["reason"]


def test_a_changed_prompt_in_a_watched_folder_runs(paths, capsys) -> None:
    _state(paths)
    fake = FakeGitAndSuite(changed="src/nn/agent_systems/named_agents/x__prompt.md\n")
    code, out = _run(paths, fake, capsys)
    assert code == 0 and len(fake.suite_runs) == 1 and "x__prompt.md" in out["suites"][SUITE]["reason"]


def test_a_new_sha_touching_nothing_watched_doesnt_run_and_keeps_the_diff_base(paths, capsys) -> None:
    _state(paths)
    fake = FakeGitAndSuite(changed="src/nn/agent_systems/named_agents/docs/x.md\nsrc/nn/PIA/prose_info/y.py\n")
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "not_due" and not fake.suite_runs
    assert json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]["last_attempted_sha"] == "a" * 40


def test_an_attempted_sha_is_never_retried_whatever_its_outcome(paths, capsys) -> None:
    _state(paths, last_attempted_sha=MAIN, last_outcome="fail")
    fake = FakeGitAndSuite()
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "not_due" and not fake.suite_runs


def test_a_week_after_the_last_run_it_runs_even_on_the_same_sha(paths, capsys) -> None:
    _state(paths, last_attempted_sha=MAIN, last_run_at=NOW - END_TO_END_TEST_TIMER_WEEK_S)
    fake = FakeGitAndSuite()
    _, out = _run(paths, fake, capsys)
    assert out["suites"][SUITE]["reason"] == "weekly run" and len(fake.suite_runs) == 1


@pytest.mark.parametrize("outcome", ["fail", "no_answer", "error"])
def test_a_suite_that_doesnt_pass_is_recorded_as_attempted_and_exits_1(paths, capsys, outcome) -> None:
    _state(paths, last_passed_sha="a" * 40)
    code, out = _run(paths, FakeGitAndSuite(outcome=outcome), capsys)
    record = json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]
    assert code == 1 and out["output_state"] == "not_passed" and out["suites"][SUITE]["outcome"] == outcome
    assert record["last_attempted_sha"] == MAIN and record["last_outcome"] == outcome and record["last_passed_sha"] == "a" * 40


def test_busy_leaves_the_record_so_the_next_tick_tries_again(paths, capsys) -> None:
    _state(paths)
    code, out = _run(paths, FakeGitAndSuite(outcome="busy"), capsys)
    assert code == 0 and out["output_state"] == "not_due" and out["changed"] is False and out["suites"][SUITE]["outcome"] == "busy"
    assert json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]["last_attempted_sha"] == "a" * 40


def test_dry_run_reports_and_runs_nothing(paths, capsys) -> None:
    fake = FakeGitAndSuite()
    code, out = _run(paths, fake, capsys, "--dry-run")
    assert code == 0 and out["output_state"] == "due" and out["planned_actions"] and not fake.suite_runs and not paths.state.exists()


@pytest.mark.parametrize(
    ("setup", "needle"),
    [
        (lambda p, f: setattr(f, "fetch_fails", True), "git fetch --quiet origin"),
        (lambda p, f: (p.state.parent.mkdir(parents=True), p.state.write_text("{oops", encoding="utf-8")), "isn't overwritten"),
        (lambda p, f: (p.state.parent.mkdir(parents=True), p.state.write_text("[]", encoding="utf-8")), "not an object"),
        (lambda p, f: setattr(f, "suite_output", "Traceback"), "no JSON result"),
    ],
)
def test_errors_exit_2_and_leave_the_state_alone(paths, capsys, setup, needle) -> None:
    fake = FakeGitAndSuite()
    setup(paths, fake)
    before = paths.state.read_text(encoding="utf-8") if paths.state.exists() else None
    code, out = _run(paths, fake, capsys)
    assert code == 2 and out["output_state"] == "error" and needle in out["reasons"][0]
    assert (paths.state.read_text(encoding="utf-8") if paths.state.exists() else None) == before


def test_a_suite_that_hangs_past_the_backstop_is_an_error(paths, capsys) -> None:
    fake = FakeGitAndSuite()
    original = fake.__call__

    def hang(cmd, **kwargs):
        if cmd[1] == "-m":
            raise subprocess.TimeoutExpired(cmd, 2400)
        return original(cmd, **kwargs)

    code, out = main([], paths=paths, run=hang, clock=lambda: NOW, python="PY"), json.loads(capsys.readouterr().out)
    assert code == 2 and "check tmux ls" in out["reasons"][0]


def test_an_unexpected_crash_is_an_error_json_not_exit_1(paths, capsys) -> None:
    def boom(cmd, **kwargs):
        raise RuntimeError("kaboom")

    code = main([], paths=paths, run=boom, clock=lambda: NOW, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["output_state"] == "error" and "unexpected RuntimeError: kaboom" in out["reasons"][0]
