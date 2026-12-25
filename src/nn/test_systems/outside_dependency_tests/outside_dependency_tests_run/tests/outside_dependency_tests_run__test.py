from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.test_systems.outside_dependency_tests.outside_dependency_tests_run.outside_dependency_tests_run import (
    OutsideDependencyPaths,
    main,
)

OUTSIDE_DEPENDENCY_TEST_FILES = [f"{name}__outside_dependency_test.py" for name in ("claude_cli", "github_tokens", "google_docs", "end_to_end_test_stamps")]
PASS = '<testcase classname="github_tokens__outside_dependency_test" name="test_github_token[mac-claude]" />'
FAIL = '<testcase classname="x.github_tokens__outside_dependency_test" name="test_github_token[x]"><failure message="nn.test_systems.outside_dependency_tests.outside_dependency_test__common.OutsideDependencyFailed: token gone">tb</failure></testcase>'
NO_ANSWER = '<testcase classname="end_to_end_test_stamps__outside_dependency_test" name="t"><failure message="nn.test_systems.outside_dependency_tests.outside_dependency_test__common.OutsideDependencyNoAnswer: HTTP 502">tb</failure></testcase>'
NAMED_NO_ANSWER = '<testcase classname="c" name="n"><failure message="nn.test_systems.outside_dependency_tests.outside_dependency_test__common.OutsideDependencyFailed: about OutsideDependencyNoAnswer">tb</failure></testcase>'
SKIPPED = '<testcase classname="c" name="s"><skipped message="no reason" /></testcase>'


class FakePytestAndGdocs:
    def __init__(self, *, exit_code: int = 0, cases: tuple[str, ...] = (PASS,), report: str | None = None, post_exit: int = 0, raises: Exception | None = None):
        self.exit_code, self.cases, self.report, self.post_exit, self.raises = exit_code, cases, report, post_exit, raises
        self.pytest_calls: list[list[str]] = []
        self.posts: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        cmd = list(cmd)
        if "nn.agent_systems.named_agents.send_named_agent_message" in cmd:
            self.posts.append(cmd)
            return subprocess.CompletedProcess(cmd, self.post_exit, "", "")
        assert cmd[1:3] == ["-m", "pytest"], cmd
        self.pytest_calls.append(cmd)
        if self.raises:
            raise self.raises
        junit = Path(next(arg for arg in cmd if arg.startswith("--junitxml=")).split("=", 1)[1])
        if self.report is not None:
            junit.write_text(self.report, encoding="utf-8")
        elif self.cases:
            junit.write_text(f"<testsuites><testsuite>{''.join(self.cases)}</testsuite></testsuites>", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, self.exit_code, "out", "err")


@pytest.fixture
def paths(tmp_path: Path) -> OutsideDependencyPaths:
    folder = tmp_path / "outside_dependency_tests"
    folder.mkdir()
    for name in OUTSIDE_DEPENDENCY_TEST_FILES:
        (folder / name).write_text("", encoding="utf-8")
    return OutsideDependencyPaths(outside_dependency_folder=folder, results_folder=tmp_path / "results")


def _run(paths, fake, capsys, *args):
    code = main(list(args), paths=paths, run=fake, python="PY")
    return code, json.loads(capsys.readouterr().out)


def _lines(paths) -> list[dict]:
    return [json.loads(line) for line in (paths.results_folder / "outside_dependency_tests.jsonl").read_text(encoding="utf-8").splitlines()]


def test_every_check_passing_is_pass_recorded_with_no_alert(paths, capsys) -> None:
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "pass"
    assert out["checks"] == {"github_tokens__outside_dependency_test::test_github_token[mac-claude]": "pass"}
    command = fake.pytest_calls[0]
    assert sorted(arg for arg in command if arg.endswith("__outside_dependency_test.py")) == sorted(
        str(paths.outside_dependency_folder / name) for name in OUTSIDE_DEPENDENCY_TEST_FILES
    )
    assert _lines(paths)[0]["output_state"] == "pass" and (paths.results_folder / "outside_dependency_tests.last-run").is_file()
    assert not fake.posts and not (paths.results_folder / "alerts").exists()


@pytest.mark.parametrize(
    ("cases", "state", "code"),
    [((PASS, FAIL), "fail", 1), ((PASS, NO_ANSWER), "no_answer", 2), ((FAIL, NO_ANSWER), "fail", 1), ((NAMED_NO_ANSWER,), "fail", 1)],
)
def test_failures_and_no_answers_alert_maintenance_manager(paths, capsys, cases, state, code) -> None:
    fake = FakePytestAndGdocs(exit_code=1, cases=cases)
    exit_code, out = _run(paths, fake, capsys)
    assert exit_code == code and out["output_state"] == state and out["reasons"]
    assert len(list((paths.results_folder / "alerts").iterdir())) == 1
    post = fake.posts[0]
    assert post[post.index("--to") + 1] == "maintenance_manager" and post[post.index("--from") + 1] == "outside-dependency-tests-run"


@pytest.mark.parametrize("cases", [(PASS, SKIPPED), (SKIPPED,)], ids=["beside a passed one", "alone"])
def test_a_skipped_check_is_a_failure_though_pytest_exits_0(paths, capsys, cases) -> None:
    fake = FakePytestAndGdocs(exit_code=0, cases=cases)
    code, out = _run(paths, fake, capsys)
    assert (code, out["output_state"], out["checks"]["c::s"]) == (1, "fail", "fail"), out
    assert len(out["reasons"]) == 1 and "skipped" in out["reasons"][0] and fake.posts


@pytest.mark.parametrize("other", [FAIL, NO_ANSWER], ids=["failed", "no answer"])
def test_a_skipped_check_beside_another_that_didnt_pass_is_a_failure(paths, capsys, other) -> None:
    code, out = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(PASS, SKIPPED, other)), capsys)
    assert (code, out["output_state"]) == (1, "fail") and len(out["reasons"]) == 2, out


@pytest.mark.parametrize(
    ("fake"),
    [
        (FakePytestAndGdocs(exit_code=2, cases=())),
        (FakePytestAndGdocs(exit_code=5, cases=())),
        (FakePytestAndGdocs(exit_code=1, cases=())),
        (FakePytestAndGdocs(report="<not xml")),
        (FakePytestAndGdocs(report="<testsuites />")),
        (FakePytestAndGdocs(exit_code=0, cases=(FAIL,))),
        (FakePytestAndGdocs(exit_code=1, cases=(PASS,))),
        (FakePytestAndGdocs(raises=subprocess.TimeoutExpired("pytest", 600))),
        (FakePytestAndGdocs(raises=RuntimeError("boom"))),
    ],
)
def test_no_verdict_from_pytest_is_an_error_and_alerts(paths, capsys, fake) -> None:
    code, out = _run(paths, fake, capsys)
    assert code == 2 and out["output_state"] == "error" and out["reasons"]
    assert _lines(paths)[0]["output_state"] == "error" and fake.posts


def test_a_missing_outside_dependency_file_is_an_error(paths, capsys) -> None:
    (paths.outside_dependency_folder / OUTSIDE_DEPENDENCY_TEST_FILES[0]).unlink()
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys)
    assert code == 2 and out["reasons"] and not fake.pytest_calls


def test_an_alert_that_cant_be_posted_is_a_warning_and_the_alert_file_stays(paths, capsys) -> None:
    code, out = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(FAIL,), post_exit=1), capsys)
    assert code == 1 and out["warnings"] and len(list((paths.results_folder / "alerts").iterdir())) == 1


def test_a_result_that_cant_be_recorded_is_a_warning_not_a_crash(paths, capsys) -> None:
    paths.results_folder.write_text("a file where the folder should be", encoding="utf-8")
    code, out = _run(paths, FakePytestAndGdocs(), capsys)
    assert code == 0 and out["output_state"] == "pass" and out["warnings"]


def test_dry_run_runs_and_writes_nothing(paths, capsys) -> None:
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys, "--dry-run")
    assert code == 0 and out["output_state"] == "planned"
    assert not fake.pytest_calls and not fake.posts and not paths.results_folder.exists()


@pytest.mark.parametrize(("cases", "exit_code", "state"), [((PASS,), 0, "pass"), ((FAIL,), 1, "fail")])
def test_no_record_reports_the_verdict_and_records_nothing(paths, capsys, cases, exit_code, state) -> None:
    fake = FakePytestAndGdocs(exit_code=exit_code, cases=cases)
    code, out = _run(paths, fake, capsys, "--no_record")
    assert code == exit_code and out["output_state"] == state and fake.pytest_calls
    assert not fake.posts and not paths.results_folder.exists()


def test_the_real_outside_dependency_test_files_exist() -> None:
    assert all(path.is_file() for path in OutsideDependencyPaths().outside_dependency_test_files())


# --- Contract, sections 3 and 4


@pytest.mark.parametrize(("arguments", "code"), [(["--unknown"], 2), (["--dry-run", "--no_record"], 2), (["--help"], 0)])
def test_a_bad_argument_and_help(paths, capsys, arguments, code) -> None:
    fake = FakePytestAndGdocs()
    with pytest.raises(SystemExit) as stop:
        main(arguments, paths=paths, run=fake, python="PY")
    captured = capsys.readouterr()
    assert stop.value.code == code and (captured.out if code == 0 else captured.out == "" and "usage" in captured.err.lower()) and not fake.pytest_calls


BARE_NO_ANSWER = '<testcase classname="c" name="b"><failure message="OutsideDependencyNoAnswer: HTTP 502">tb</failure></testcase>'
ERROR = '<testcase classname="c" name="e"><error message="RuntimeError: fixture broke">tb</error></testcase>'
ERROR_NO_ANSWER = '<testcase classname="c" name="f"><error message="OutsideDependencyNoAnswer: HTTP 502">tb</error></testcase>'


@pytest.mark.parametrize(("case", "state"), [(BARE_NO_ANSWER, "no_answer"), (ERROR, "fail"), (ERROR_NO_ANSWER, "no_answer")])
def test_how_one_check_is_counted(paths, capsys, case, state) -> None:
    fake = FakePytestAndGdocs(exit_code=1, cases=(PASS, case))
    code, out = _run(paths, fake, capsys)
    assert (code, out["output_state"]) == ({"fail": 1, "no_answer": 2}[state], state), out
    assert sorted(out["checks"].values()) == sorted(["pass", state]) and len(out["reasons"]) == 1


def test_the_output_has_the_promised_fields_and_earlier_lines_stay(paths, capsys) -> None:
    _, first = _run(paths, FakePytestAndGdocs(), capsys)
    (paths.results_folder / "outside_dependency_tests.last-run").write_text("2026-01-01T00:00:00-0800\n", encoding="utf-8")
    _, second = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(FAIL,)), capsys)
    assert second["suite"] == "outside_dependency_tests" and second["warnings"] == [] and first["reasons"] == []
    assert [(line["output_state"], line["started_at"]) for line in _lines(paths)] == [("pass", first["started_at"]), ("fail", second["started_at"])]
    assert (paths.results_folder / "outside_dependency_tests.last-run").read_text(encoding="utf-8").strip() == second["started_at"]
    (alert,) = (paths.results_folder / "alerts").iterdir()
    assert "outside_dependency_tests" in alert.name and json.loads(alert.read_text(encoding="utf-8"))["output_state"] == "fail"


@pytest.mark.parametrize("fake", [FakePytestAndGdocs(exit_code=1, cases=(NO_ANSWER,)), FakePytestAndGdocs(exit_code=2, cases=())], ids=["no_answer", "error"])
def test_no_record_writes_no_result_and_sends_no_message(paths, capsys, fake) -> None:
    code, _ = _run(paths, fake, capsys, "--no_record")
    assert code == 2 and not fake.posts
    assert not paths.results_folder.exists() or not [path for path in paths.results_folder.rglob("*") if path.is_file()]


def test_the_message_goes_over_stdin_and_says_what_to_do(paths, capsys) -> None:
    messages = []
    fake = FakePytestAndGdocs(exit_code=1, cases=(FAIL,))

    def run(cmd, **kwargs):
        if "nn.agent_systems.named_agents.send_named_agent_message" in cmd:
            messages.append(kwargs["input"])
        return fake(cmd, **kwargs)

    _run(paths, run, capsys)
    (message,) = messages
    assert "outside_dependency_tests" in message and str(paths.results_folder) in message and "outside_dependency_tests_run" in message


def test_a_run_that_doesnt_pass_says_why_in_one_stderr_line(paths, capsys) -> None:
    main([], paths=paths, run=FakePytestAndGdocs(exit_code=1, cases=(FAIL,)), python="PY")
    captured = capsys.readouterr()
    assert len(captured.err.strip().splitlines()) == 1 and "Traceback" not in captured.err
