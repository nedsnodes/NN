from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.test_systems.canaries.canary_tests_run.canary_tests_run import CANARY_TEST_FILES, CanaryPaths, main

PASS = '<testcase classname="github_tokens__canary_test" name="test_github_token[mac-claude]" />'
FAIL = '<testcase classname="x.github_tokens__canary_test" name="test_github_token[x]"><failure message="nn.test_systems.canaries.canary__shared.CanaryFailed: token gone">tb</failure></testcase>'
NO_ANSWER = '<testcase classname="live_suite_stamps__canary_test" name="t"><failure message="nn.test_systems.canaries.canary__shared.CanaryNoAnswer: HTTP 502">tb</failure></testcase>'
NAMED_NO_ANSWER = (
    '<testcase classname="c" name="n"><failure message="nn.test_systems.canaries.canary__shared.CanaryFailed: about CanaryNoAnswer">tb</failure></testcase>'
)
SKIPPED = '<testcase classname="c" name="s"><skipped message="no reason" /></testcase>'


class FakePytestAndGdocs:
    def __init__(self, *, exit_code: int = 0, cases: tuple[str, ...] = (PASS,), report: str | None = None, post_exit: int = 0, raises: Exception | None = None):
        self.exit_code, self.cases, self.report, self.post_exit, self.raises = exit_code, cases, report, post_exit, raises
        self.pytest_calls: list[list[str]] = []
        self.posts: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        cmd = list(cmd)
        if "entry-post" in cmd:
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
def paths(tmp_path: Path) -> CanaryPaths:
    folder = tmp_path / "canaries"
    folder.mkdir()
    for name in CANARY_TEST_FILES:
        (folder / name).write_text("", encoding="utf-8")
    config = tmp_path / "nn-agents.json"
    config.write_text(json.dumps({"scratchpad_id": "SCRATCH"}), encoding="utf-8")
    return CanaryPaths(canary_folder=folder, results_folder=tmp_path / "results", alert_config=config, nn_gdocs=tmp_path / "nn-gdocs")


def _run(paths, fake, capsys, *args):
    code = main(list(args), paths=paths, run=fake, python="PY")
    return code, json.loads(capsys.readouterr().out)


def _lines(paths) -> list[dict]:
    return [json.loads(line) for line in (paths.results_folder / "canaries.jsonl").read_text(encoding="utf-8").splitlines()]


def test_every_check_passing_is_pass_recorded_with_no_alert(paths, capsys) -> None:
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys)
    assert code == 0 and out["output_state"] == "pass" and out["dry_run"] is False
    assert out["checks"] == {"github_tokens__canary_test::test_github_token[mac-claude]": "pass"}
    command = fake.pytest_calls[0]
    assert "addopts=--import-mode=importlib" in command and [arg for arg in command if arg.endswith("__canary_test.py")] == [
        str(paths.canary_folder / name) for name in CANARY_TEST_FILES
    ]
    assert _lines(paths)[0]["output_state"] == "pass" and (paths.results_folder / "canaries.last-run").is_file()
    assert not fake.posts and not (paths.results_folder / "alerts").exists()


@pytest.mark.parametrize(
    ("cases", "state", "code"),
    [((PASS, FAIL), "fail", 1), ((PASS, NO_ANSWER), "no_answer", 2), ((FAIL, NO_ANSWER), "fail", 1), ((NAMED_NO_ANSWER,), "fail", 1), ((SKIPPED,), "fail", 1)],
)
def test_failures_and_no_answers_alert_nn_leader(paths, capsys, cases, state, code) -> None:
    fake = FakePytestAndGdocs(exit_code=1, cases=cases)
    exit_code, out = _run(paths, fake, capsys)
    assert exit_code == code and out["output_state"] == state and out["reasons"]
    assert len(list((paths.results_folder / "alerts").iterdir())) == 1
    post = fake.posts[0]
    assert post[post.index("--to") + 1] == "nn-leader" and post[post.index("--from") + 1] == "canary-tests-run" and "SCRATCH" in post


@pytest.mark.parametrize(
    ("fake", "needle"),
    [
        (FakePytestAndGdocs(exit_code=2, cases=()), "pytest exited 2"),
        (FakePytestAndGdocs(exit_code=5, cases=()), "pytest exited 5"),
        (FakePytestAndGdocs(exit_code=1, cases=()), "can't read pytest's report"),
        (FakePytestAndGdocs(report="<not xml"), "can't read pytest's report"),
        (FakePytestAndGdocs(report="<testsuites />"), "lists no canary checks"),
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


def test_a_missing_canary_file_is_an_error(paths, capsys) -> None:
    (paths.canary_folder / CANARY_TEST_FILES[0]).unlink()
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys)
    assert code == 2 and "canary files missing" in out["reasons"][0] and not fake.pytest_calls


def test_an_alert_that_cant_be_posted_is_a_warning_and_the_alert_file_stays(paths, capsys) -> None:
    code, out = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(FAIL,), post_exit=1), capsys)
    assert code == 1 and "couldn't post the alert" in out["warnings"][0] and len(list((paths.results_folder / "alerts").iterdir())) == 1


def test_a_result_that_cant_be_recorded_is_a_warning_not_a_crash(paths, capsys) -> None:
    paths.results_folder.write_text("a file where the folder should be", encoding="utf-8")
    code, out = _run(paths, FakePytestAndGdocs(), capsys)
    assert code == 0 and out["output_state"] == "pass" and "couldn't record" in out["warnings"][0]


@pytest.mark.parametrize(("cases", "exit_code", "code", "planned"), [((PASS,), 0, 0, 1), ((FAIL,), 1, 1, 2)])
def test_dry_run_reports_the_verdict_and_records_nothing(paths, capsys, cases, exit_code, code, planned) -> None:
    fake = FakePytestAndGdocs(exit_code=exit_code, cases=cases)
    result, out = _run(paths, fake, capsys, "--dry-run")
    assert result == code and out["dry_run"] is True and len(out["planned_actions"]) == planned and fake.pytest_calls
    assert not fake.posts and not paths.results_folder.exists()


def test_the_real_canary_files_exist() -> None:
    assert all(path.is_file() for path in CanaryPaths().canary_files())
