from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.test_systems.outside_dependency_tests.outside_dependency_tests_run.outside_dependency_tests_run import (
    OUTSIDE_DEPENDENCY_TEST_FILES,
    OutsideDependencyPaths,
    main,
)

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
    assert code == 0 and out["output_state"] == "pass" and out["dry_run"] is False
    assert out["checks"] == {"github_tokens__outside_dependency_test::test_github_token[mac-claude]": "pass"}
    command = fake.pytest_calls[0]
    assert "addopts=--import-mode=importlib" in command and [arg for arg in command if arg.endswith("__outside_dependency_test.py")] == [
        str(paths.outside_dependency_folder / name) for name in OUTSIDE_DEPENDENCY_TEST_FILES
    ]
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
    ("fake", "needle"),
    [
        (FakePytestAndGdocs(exit_code=2, cases=()), "pytest exited 2"),
        (FakePytestAndGdocs(exit_code=5, cases=()), "pytest exited 5"),
        (FakePytestAndGdocs(exit_code=1, cases=()), "can't read pytest's report"),
        (FakePytestAndGdocs(report="<not xml"), "can't read pytest's report"),
        (FakePytestAndGdocs(report="<testsuites />"), "lists no outside_dependency_test checks"),
        (FakePytestAndGdocs(exit_code=0, cases=(FAIL,)), "exited 0 but"),
        (FakePytestAndGdocs(exit_code=1, cases=(PASS,)), "exited 1 but"),
        (FakePytestAndGdocs(raises=subprocess.TimeoutExpired("pytest", 600)), "pytest failed to run"),
        (FakePytestAndGdocs(raises=RuntimeError("boom")), "unexpected RuntimeError: boom"),
    ],
)
def test_no_verdict_from_pytest_is_an_error_and_alerts(paths, capsys, fake, needle) -> None:
    code, out = _run(paths, fake, capsys)
    assert code == 2 and out["output_state"] == "error" and needle in out["reasons"][0]
    assert _lines(paths)[0]["output_state"] == "error" and fake.posts


def test_a_missing_outside_dependency_file_is_an_error(paths, capsys) -> None:
    (paths.outside_dependency_folder / OUTSIDE_DEPENDENCY_TEST_FILES[0]).unlink()
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys)
    assert code == 2 and "outside_dependency_test files missing" in out["reasons"][0] and not fake.pytest_calls


def test_an_alert_that_cant_be_posted_is_a_warning_and_the_alert_file_stays(paths, capsys) -> None:
    code, out = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(FAIL,), post_exit=1), capsys)
    assert code == 1 and "couldn't send the alert" in out["warnings"][0] and len(list((paths.results_folder / "alerts").iterdir())) == 1


def test_a_result_that_cant_be_recorded_is_a_warning_not_a_crash(paths, capsys) -> None:
    paths.results_folder.write_text("a file where the folder should be", encoding="utf-8")
    code, out = _run(paths, FakePytestAndGdocs(), capsys)
    assert code == 0 and out["output_state"] == "pass" and "couldn't record" in out["warnings"][0]


def test_dry_run_runs_and_writes_nothing(paths, capsys) -> None:
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys, "--dry-run")
    assert code == 0 and out["output_state"] == "planned" and out["changed"] is True and len(out["planned_actions"]) == 3
    assert "outside_dependency_tests.jsonl" in out["planned_actions"][1] and "outside_dependency_tests.last-run" in out["planned_actions"][1]
    assert not fake.pytest_calls and not fake.posts and not paths.results_folder.exists()


@pytest.mark.parametrize(("cases", "exit_code", "state"), [((PASS,), 0, "pass"), ((FAIL,), 1, "fail")])
def test_no_record_reports_the_verdict_and_records_nothing(paths, capsys, cases, exit_code, state) -> None:
    fake = FakePytestAndGdocs(exit_code=exit_code, cases=cases)
    code, out = _run(paths, fake, capsys, "--no_record")
    assert code == exit_code and out["output_state"] == state and fake.pytest_calls
    assert out["no_record"] is True
    assert not fake.posts and not paths.results_folder.exists()


def test_the_real_outside_dependency_test_files_exist() -> None:
    assert all(path.is_file() for path in OutsideDependencyPaths().outside_dependency_test_files())
