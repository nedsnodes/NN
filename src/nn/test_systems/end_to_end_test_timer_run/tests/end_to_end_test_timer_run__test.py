from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.test_systems.end_to_end_test_timer_run.end_to_end_test_timer_run import EndToEndTestTimerPaths, main

NOW = 1_000_000_000.0
MAIN = "c" * 40
SUITE = "named_agent_lifecycle"
DAY = 24 * 60 * 60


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
    """A last run that is just old enough for a merge to make the suite due."""
    paths.state.parent.mkdir(parents=True, exist_ok=True)
    paths.state.write_text(json.dumps({SUITE: {"last_attempted_sha": "a" * 40, "last_run_at": NOW - DAY, **record}}), encoding="utf-8")


def test_first_run_runs_the_suite_on_main_and_records_it(paths, capsys) -> None:
    fake = FakeGitAndSuite()
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "passed" and out["suites"][SUITE]["reason"]
    assert fake.suite_runs[0][-2:] == ["--sha", MAIN] and "--config" in fake.suite_runs[0]
    record = json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]
    assert record == {"last_attempted_sha": MAIN, "last_run_at": NOW, "last_outcome": "pass", "last_passed_sha": MAIN}


def test_a_state_file_without_a_run_of_the_suite_makes_it_due(paths, capsys) -> None:
    paths.state.parent.mkdir(parents=True)
    paths.state.write_text("{}", encoding="utf-8")
    fake = FakeGitAndSuite()
    code, out = _run(paths, fake, capsys)
    assert (code, out["output_state"]) == (0, "passed") and len(fake.suite_runs) == 1, out


def test_a_new_sha_touching_watched_paths_runs(paths, capsys) -> None:
    _state(paths)
    fake = FakeGitAndSuite(changed="docs/x.md\nsrc/nn/test_systems/end_to_end_test_timer_run/a.py\n")
    code, out = _run(paths, fake, capsys)
    assert code == 0 and len(fake.suite_runs) == 1 and out["suites"][SUITE]["reason"]


def test_a_watched_change_waits_until_24_hours_after_the_last_run_and_isnt_lost(paths, capsys) -> None:
    _state(paths, last_run_at=NOW)
    before, fake = paths.state.read_bytes(), FakeGitAndSuite()
    code, out = _run(paths, fake, capsys, now=NOW + DAY - 1)
    assert (code, out["output_state"]) == (0, "not_due") and not fake.suite_runs and paths.state.read_bytes() == before, out
    code, out = _run(paths, fake, capsys, now=NOW + DAY)
    assert (code, out["output_state"]) == (0, "passed") and len(fake.suite_runs) == 1, out


def test_a_changed_prompt_in_a_watched_folder_runs(paths, capsys) -> None:
    _state(paths)
    fake = FakeGitAndSuite(changed="src/nn/agent_systems/named_agents/x__prompt.md\n")
    code, out = _run(paths, fake, capsys)
    assert code == 0 and len(fake.suite_runs) == 1 and out["suites"][SUITE]["reason"]


def test_a_new_sha_touching_nothing_watched_doesnt_run_and_keeps_the_diff_base(paths, capsys) -> None:
    _state(paths)
    fake = FakeGitAndSuite(changed="src/nn/agent_systems/named_agents/docs/x.md\nsrc/nn/pinfo/docs_system/y.py\n")
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "not_due" and not fake.suite_runs
    assert json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]["last_attempted_sha"] == "a" * 40


def test_an_attempted_sha_is_never_retried_whatever_its_outcome(paths, capsys) -> None:
    _state(paths, last_attempted_sha=MAIN, last_outcome="fail")
    fake = FakeGitAndSuite()
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "not_due" and not fake.suite_runs


def test_a_week_after_the_last_run_it_runs_even_on_the_same_sha(paths, capsys) -> None:
    _state(paths, last_attempted_sha=MAIN, last_run_at=NOW - 7 * 24 * 60 * 60)
    fake = FakeGitAndSuite()
    _, out = _run(paths, fake, capsys)
    assert out["suites"][SUITE]["reason"] and len(fake.suite_runs) == 1


@pytest.mark.parametrize("outcome", ["fail", "step_malfunctioned", "error"])
def test_a_suite_that_doesnt_pass_is_recorded_as_attempted_and_exits_1(paths, capsys, outcome) -> None:
    _state(paths, last_passed_sha="a" * 40)
    code, out = _run(paths, FakeGitAndSuite(outcome=outcome), capsys)
    record = json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]
    assert code == 1 and out["output_state"] == "not_passed" and out["suites"][SUITE]["outcome"] == outcome
    assert record["last_attempted_sha"] == MAIN and record["last_outcome"] == outcome and record["last_passed_sha"] == "a" * 40


def test_busy_leaves_the_record_so_the_next_tick_tries_again(paths, capsys) -> None:
    _state(paths)
    code, out = _run(paths, FakeGitAndSuite(outcome="busy"), capsys)
    assert code == 0 and out["output_state"] == "not_due" and out["suites"][SUITE]["outcome"] == "busy"
    assert json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]["last_attempted_sha"] == "a" * 40


def test_dry_run_reports_and_runs_nothing(paths, capsys) -> None:
    fake = FakeGitAndSuite()
    code, out = _run(paths, fake, capsys, "--dry-run")
    assert code == 0 and out["output_state"] == "due" and not fake.suite_runs and not paths.state.exists()


@pytest.mark.parametrize(
    ("setup"),
    [
        (lambda p, f: setattr(f, "fetch_fails", True)),
        (lambda p, f: (p.state.parent.mkdir(parents=True), p.state.write_text("{oops", encoding="utf-8"))),
        (lambda p, f: (p.state.parent.mkdir(parents=True), p.state.write_text("[]", encoding="utf-8"))),
        (lambda p, f: setattr(f, "suite_output", "Traceback")),
    ],
)
def test_errors_exit_2_and_leave_the_state_alone(paths, capsys, setup) -> None:
    fake = FakeGitAndSuite()
    setup(paths, fake)
    before = paths.state.read_text(encoding="utf-8") if paths.state.exists() else None
    code, out = _run(paths, fake, capsys)
    assert code == 2 and out["output_state"] == "error" and out["reasons"]
    assert (paths.state.read_text(encoding="utf-8") if paths.state.exists() else None) == before


def test_a_suite_that_hangs_past_the_backstop_is_an_error(paths, capsys) -> None:
    fake = FakeGitAndSuite()
    original = fake.__call__

    def hang(cmd, **kwargs):
        if cmd[1] == "-m":
            raise subprocess.TimeoutExpired(cmd, 2400)
        return original(cmd, **kwargs)

    code, out = main([], paths=paths, run=hang, clock=lambda: NOW, python="PY"), json.loads(capsys.readouterr().out)
    assert code == 2 and "tmux ls" in " ".join(out["reasons"])


def test_an_unexpected_crash_is_an_error_json_not_exit_1(paths, capsys) -> None:
    def boom(cmd, **kwargs):
        raise RuntimeError("kaboom")

    code = main([], paths=paths, run=boom, clock=lambda: NOW, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["output_state"] == "error" and out["reasons"]


# --- Contract, section 1


@pytest.mark.parametrize(("arguments", "code"), [(["--unknown"], 2), (["extra"], 2), (["--help"], 0)])
def test_a_bad_argument_and_help(paths, capsys, arguments, code) -> None:
    with pytest.raises(SystemExit) as stop:
        main(arguments, paths=paths, run=FakeGitAndSuite(), clock=lambda: NOW, python="PY")
    captured = capsys.readouterr()
    assert stop.value.code == code and (captured.out if code == 0 else captured.out == "" and "usage" in captured.err.lower())


@pytest.mark.parametrize("fake", [FakeGitAndSuite(outcome="fail"), FakeGitAndSuite(fetch_fails=True)], ids=["not_passed", "error"])
def test_a_run_that_doesnt_exit_0_says_why_in_one_stderr_line(paths, capsys, fake) -> None:
    assert main([], paths=paths, run=fake, clock=lambda: NOW, python="PY") in (1, 2)
    captured = capsys.readouterr()
    assert len(captured.err.strip().splitlines()) == 1 and "Traceback" not in captured.err and isinstance(json.loads(captured.out)["reasons"], list)


@pytest.mark.parametrize(
    ("path", "due"),
    [
        ("src/nn/agent_systems/named_agents/deep/er/x.py", True),
        ("src/nn/test_systems/named_agent_lifecycle_end_to_end_test/x.json", True),
        ("src/nn/test_systems/end_to_end_test_timer_run/x.py", True),
        ("src/nn/test_systems/test_run_record__common.py", True),
        ("src/nn/agent_systems/named_agents/x__prompt.md", True),
        ("src/nn/agent_systems/named_agents/x.md", False),
        ("src/nn/agent_systems/named_agents_other/x.py", False),
        ("src/nn/test_systems/other.py", False),
    ],
)
def test_only_a_change_of_a_watched_file_makes_the_suite_due(paths, capsys, path, due) -> None:
    _state(paths)
    fake = FakeGitAndSuite(changed=path + "\n")
    _, out = _run(paths, fake, capsys)
    assert len(fake.suite_runs) == int(due) and out["suites"][SUITE]["due"] is due and ("reason" in out["suites"][SUITE]) is due


def test_just_under_a_week_is_not_due(paths, capsys) -> None:
    _state(paths, last_attempted_sha=MAIN, last_run_at=NOW - 7 * 24 * 60 * 60 + 60)
    fake = FakeGitAndSuite()
    _, out = _run(paths, fake, capsys)
    assert out["output_state"] == "not_due" and not fake.suite_runs


def test_the_output_names_the_commit_and_the_suites_outcome_and_reasons(paths, capsys) -> None:
    _, out = _run(paths, FakeGitAndSuite(outcome="fail"), capsys)
    assert out["main_sha"] == MAIN and out["suites"][SUITE]["outcome"] == "fail" and out["suites"][SUITE]["reasons"] == ["why"]


def test_the_suite_is_asked_for_as_promised(paths, capsys) -> None:
    fake = FakeGitAndSuite()
    _run(paths, fake, capsys)
    (command,) = fake.suite_runs
    config = str(Path.home() / ".config" / "nn-agents" / "nn-agents__test.json")
    assert command == ["PY", "-m", "nn.test_systems.named_agent_lifecycle_end_to_end_test", "--config", config, "--sha", MAIN]


def test_the_suites_exit_code_is_ignored(paths, capsys) -> None:
    fake = FakeGitAndSuite()

    def exits_3(cmd, **kwargs):
        answer = fake(cmd, **kwargs)
        return subprocess.CompletedProcess(cmd, 3, answer.stdout, "") if cmd[1] == "-m" else answer

    code, out = _run(paths, exits_3, capsys)
    assert (code, out["output_state"]) == (0, "passed")


def test_a_dry_run_fetches_and_can_be_not_due(paths, capsys) -> None:
    _state(paths, last_attempted_sha=MAIN)
    before, fake, git_calls = paths.state.read_bytes(), FakeGitAndSuite(), []

    def run(cmd, **kwargs):
        git_calls.append(list(cmd))
        return fake(cmd, **kwargs)

    code, out = _run(paths, run, capsys, "--dry-run")
    assert (code, out["output_state"]) == (0, "not_due") and paths.state.read_bytes() == before
    assert all(cmd[:3] == ["git", "-C", str(paths.checkout)] for cmd in git_calls) and any("fetch" in cmd for cmd in git_calls)


@pytest.mark.parametrize("word", ["fetch", "rev-parse", "diff"])
@pytest.mark.parametrize("how", ["exits 1", "times out", "missing"])
def test_git_trouble_is_an_error_and_starts_no_suite(paths, capsys, word, how) -> None:
    _state(paths)
    before, fake = paths.state.read_bytes(), FakeGitAndSuite()

    def run(cmd, **kwargs):
        if word not in cmd:
            return fake(cmd, **kwargs)
        if how == "times out":
            raise subprocess.TimeoutExpired(cmd, 120)
        if how == "missing":
            raise FileNotFoundError("git")
        return subprocess.CompletedProcess(cmd, 1, "", "no")

    code, out = _run(paths, run, capsys)
    assert (code, out["output_state"]) == (2, "error") and not fake.suite_runs and paths.state.read_bytes() == before


def test_an_unreadable_state_file_starts_no_suite(paths, capsys) -> None:
    paths.state.parent.mkdir(parents=True)
    paths.state.write_text('{"named_agent_li', encoding="utf-8")
    fake = FakeGitAndSuite()
    for _ in range(2):
        code, out = _run(paths, fake, capsys)
        assert (code, out["output_state"]) == (2, "error") and not fake.suite_runs
    assert paths.state.read_text(encoding="utf-8") == '{"named_agent_li'


def test_a_state_file_that_cant_be_written_is_an_error(paths, capsys) -> None:
    fake = FakeGitAndSuite()

    def run(cmd, **kwargs):
        answer = fake(cmd, **kwargs)
        if cmd[1] == "-m":
            assert not paths.state.parent.exists() or not any(paths.state.parent.iterdir())
            if paths.state.parent.exists():
                paths.state.parent.rmdir()
            paths.state.parent.write_text("a file where the folder should be", encoding="utf-8")
        return answer

    code, out = _run(paths, run, capsys)
    assert (code, out["output_state"]) == (2, "error") and len(fake.suite_runs) == 1
    assert paths.state.parent.is_file(), "the state was written before the suite had finished"
    paths.state.parent.unlink()
    code, _ = _run(paths, fake, capsys)
    assert code == 0 and len(fake.suite_runs) == 2, "nothing was saved, so the next start tries again"


def test_last_passed_sha_stays_through_a_later_failure_and_an_unwatched_commit(paths, capsys) -> None:
    shas = ["a" * 40, "b" * 40, "d" * 40]
    fakes = [FakeGitAndSuite(), FakeGitAndSuite(outcome="fail"), FakeGitAndSuite(changed="README.md\n")]
    for days, (sha, fake) in enumerate(zip(shas, fakes, strict=True)):

        def run(cmd, sha=sha, fake=fake, **kwargs):
            return subprocess.CompletedProcess(cmd, 0, sha + "\n", "") if "rev-parse" in cmd else fake(cmd, **kwargs)

        _run(paths, run, capsys, now=NOW + days * DAY)
    record = json.loads(paths.state.read_text(encoding="utf-8"))[SUITE]
    assert [len(fake.suite_runs) for fake in fakes] == [1, 1, 0]
    assert record["last_passed_sha"] == shas[0] and record["last_attempted_sha"] == shas[1] and record["last_outcome"] == "fail"


def test_a_watched_file_renamed_to_an_unwatched_folder_makes_the_suite_due(paths, tmp_path, capsys) -> None:
    """With real git on a temporary repository, because git decides how a rename is listed."""

    def git(folder: Path, *arguments: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        return subprocess.run(["git", "-C", str(folder), *identity, *arguments], check=True, capture_output=True, text=True).stdout.strip()

    origin = tmp_path / "origin"
    watched = origin / "src/nn/agent_systems/named_agents/x.py"
    watched.parent.mkdir(parents=True)
    watched.write_text("print('a file long enough to be seen as renamed')\n" * 5, encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    git(origin, "add", ".")
    git(origin, "commit", "-qm", "one")
    git(tmp_path, "clone", "-q", str(origin), str(paths.checkout))
    _state(paths, last_attempted_sha=git(origin, "rev-parse", "HEAD"))
    (origin / "elsewhere").mkdir()
    git(origin, "mv", "src/nn/agent_systems/named_agents/x.py", "elsewhere/x.py")
    git(origin, "commit", "-qm", "two")
    fake = FakeGitAndSuite()
    code, out = _run(paths, lambda cmd, **kwargs: subprocess.run(cmd, check=False, **kwargs) if cmd[0] == "git" else fake(cmd, **kwargs), capsys)
    assert code == 0 and len(fake.suite_runs) == 1 and out["main_sha"] == git(origin, "rev-parse", "HEAD"), out


def test_a_changed_watched_file_with_a_non_ascii_name_makes_the_suite_due(paths, tmp_path, capsys) -> None:
    def git(folder: Path, *arguments: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        return subprocess.run(["git", "-C", str(folder), *identity, *arguments], check=True, capture_output=True, text=True).stdout.strip()

    origin = tmp_path / "origin"
    watched = origin / "src/nn/agent_systems/named_agents/café.py"
    watched.parent.mkdir(parents=True)
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    for text in ("one", "two"):
        watched.write_text(text, encoding="utf-8")
        git(origin, "add", ".")
        git(origin, "commit", "-qm", text)
    git(tmp_path, "clone", "-q", str(origin), str(paths.checkout))
    _state(paths, last_attempted_sha=git(origin, "rev-parse", "HEAD~1"))
    fake = FakeGitAndSuite()
    _run(paths, lambda cmd, **kwargs: subprocess.run(cmd, check=False, **kwargs) if cmd[0] == "git" else fake(cmd, **kwargs), capsys)
    assert len(fake.suite_runs) == 1
