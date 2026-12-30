from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import nn.conftest
from nn.test_systems.outside_dependency_tests.outside_dependency_tests_run.outside_dependency_tests_run import (
    OutsideDependencyPaths,
    main,
)

CHECK_FILES = ["a__outside_dependency_test.py", "one/b__outside_dependency_test.py", "one/two/tests/a__outside_dependency_test.py"]
OTHER_FILES = [
    ".venv/lib/c__outside_dependency_test.py",
    "one/.venv/d__outside_dependency_test.py",
    "one/e__test.py",
    "one/outside_dependency_test__common.py",
    "one/f__outside_dependency_test.pyc",
    "one/g__outside_dependency_test.py.txt",
]
PASS = '<testcase classname="github_tokens__outside_dependency_test" name="test_github_token[mac-claude]" />'
FAIL = '<testcase classname="x.github_tokens__outside_dependency_test" name="test_github_token[x]"><failure message="nn.test_systems.outside_dependency_tests.outside_dependency_test__common.OutsideDependencyFailed: token gone">tb</failure></testcase>'
STEP_MALFUNCTIONED = '<testcase classname="nn_gdocs__outside_dependency_test" name="t"><failure message="nn.test_systems.outside_dependency_tests.outside_dependency_test__common.OutsideDependencyStepMalfunctioned: HTTP 502">tb</failure></testcase>'
NAMED_STEP_MALFUNCTIONED = '<testcase classname="c" name="n"><failure message="nn.test_systems.outside_dependency_tests.outside_dependency_test__common.OutsideDependencyFailed: about OutsideDependencyStepMalfunctioned">tb</failure></testcase>'
SKIPPED = '<testcase classname="c" name="s"><skipped message="no reason" /></testcase>'


VERSIONS = {"claude": "2.1.0 (Claude Code)", "codex": "codex-cli 0.80.0", "agy": "1.4.2", "gh": "gh version 2.80.0\nhttps://example.invalid/v2.80.0"}


class FakePytestAndGdocs:
    def __init__(
        self,
        *,
        exit_code: int = 0,
        cases: tuple[str, ...] = (PASS,),
        report: str | None = None,
        post_exit: int = 0,
        raises: Exception | None = None,
        versions: dict | None = None,
    ):
        self.exit_code, self.cases, self.report, self.post_exit, self.raises = exit_code, cases, report, post_exit, raises
        self.versions = VERSIONS | (versions or {})
        self.pytest_calls: list[list[str]] = []
        self.posts: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        cmd = list(cmd)
        if "nn.agent_systems.named_agents.send_named_agent_message" in cmd:
            self.posts.append(cmd)
            return subprocess.CompletedProcess(cmd, self.post_exit, "", "")
        if cmd[1:] == ["--version"]:
            assert kwargs["timeout"] == 60
            printed = self.versions[cmd[0]]
            if isinstance(printed, Exception):
                raise printed
            return subprocess.CompletedProcess(cmd, 0, printed + "\n", "") if isinstance(printed, str) else printed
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
    folder = tmp_path / "checks"
    for name in (*CHECK_FILES, *OTHER_FILES):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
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
    assert _lines(paths)[0]["output_state"] == "pass"
    assert not fake.posts and not (paths.results_folder / "alerts").exists()


@pytest.mark.parametrize(
    ("cases", "state", "code"),
    [
        ((PASS, FAIL), "fail", 1),
        ((PASS, STEP_MALFUNCTIONED), "step_malfunctioned", 2),
        ((FAIL, STEP_MALFUNCTIONED), "fail", 1),
        ((NAMED_STEP_MALFUNCTIONED,), "fail", 1),
    ],
)
def test_failures_and_step_malfunctions_alert_maintenance_manager(paths, capsys, cases, state, code) -> None:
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


@pytest.mark.parametrize("other", [FAIL, STEP_MALFUNCTIONED], ids=["failed", "no answer"])
def test_a_skipped_check_beside_another_that_didnt_pass_is_a_failure(paths, capsys, other) -> None:
    code, out = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(PASS, SKIPPED, other)), capsys)
    assert (code, out["output_state"]) == (1, "fail") and len(out["reasons"]) == 2, out


def _skipped(reason: str, name: str = "s") -> str:
    """One skipped test, as pytest writes it."""
    return (
        f'<testcase classname="c" name="{name}"><skipped type="pytest.skip" message="{reason}">/x__outside_dependency_test.py:2: {reason}</skipped></testcase>'
    )


NOT_DUE = _skipped("not due: it ran 2 days ago", "weekly")


@pytest.mark.parametrize("cases", [(NOT_DUE,), (PASS, NOT_DUE), (NOT_DUE, _skipped("not due: x", "monthly"))], ids=["alone", "beside a passed one", "two"])
def test_a_check_that_isnt_due_is_shown_and_neither_fails_the_run_nor_alerts(paths, capsys, cases) -> None:
    fake = FakePytestAndGdocs(cases=cases)
    code = main([], paths=paths, run=fake, python="PY")
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert (code, out["output_state"], out["reasons"], out["warnings"]) == (0, "pass", [], []), out
    assert len(out["checks"]) == len(cases) and out["checks"]["c::weekly"] == "not_due"
    assert _lines(paths)[0]["checks"] == out["checks"]
    assert not fake.posts and not (paths.results_folder / "alerts").exists()


@pytest.mark.parametrize(
    ("other", "pytest_exit", "expected"),
    [(FAIL, 1, (1, "fail")), (STEP_MALFUNCTIONED, 1, (2, "step_malfunctioned")), (SKIPPED, 0, (1, "fail"))],
    ids=["failed", "no answer", "skipped for another reason"],
)
def test_a_check_that_isnt_due_hides_no_other_result(paths, capsys, other, pytest_exit, expected) -> None:
    fake = FakePytestAndGdocs(exit_code=pytest_exit, cases=(NOT_DUE, other, PASS))
    code, out = _run(paths, fake, capsys)
    assert (code, out["output_state"]) == expected and out["checks"]["c::weekly"] == "not_due", out
    assert len(out["reasons"]) == 1 and "weekly" not in out["reasons"][0] and len(fake.posts) == 1, out


@pytest.mark.parametrize("reason", ["not due today", "no reason"])
def test_a_skip_whose_reason_doesnt_start_with_not_due_is_a_failure(paths, capsys, reason) -> None:
    fake = FakePytestAndGdocs(cases=(PASS, _skipped(reason)))
    code, out = _run(paths, fake, capsys)
    assert (code, out["output_state"], out["checks"]["c::s"]) == (1, "fail", "fail"), out
    assert len(out["reasons"]) == 1 and "skipped" in out["reasons"][0] and len(fake.posts) == 1


@pytest.mark.parametrize(
    ("fake"),
    [
        (FakePytestAndGdocs(exit_code=2, cases=())),
        (FakePytestAndGdocs(exit_code=5, cases=())),
        (FakePytestAndGdocs(exit_code=1, cases=())),
        (FakePytestAndGdocs(report="<not xml")),
        (FakePytestAndGdocs(report="<testsuites />")),
        (FakePytestAndGdocs(raises=subprocess.TimeoutExpired("pytest", 1200))),
    ],
)
def test_no_verdict_from_pytest_is_an_error_and_alerts(paths, capsys, fake) -> None:
    code, out = _run(paths, fake, capsys)
    assert code == 2 and out["output_state"] == "error" and out["reasons"]
    assert _lines(paths)[0]["output_state"] == "error" and fake.posts


def test_it_runs_every_check_file_in_the_folder_and_below_but_not_in_a_venv(paths, capsys) -> None:
    fake = FakePytestAndGdocs()
    _run(paths, fake, capsys)
    (command,) = fake.pytest_calls
    named = [arg for arg in command if str(paths.outside_dependency_folder) in arg]
    assert sorted(named) == sorted(str(paths.outside_dependency_folder / name) for name in CHECK_FILES)


@pytest.mark.parametrize("options", [[], ["--dry-run"], ["--no_record"]])
def test_a_folder_without_a_check_file_is_an_error(paths, capsys, options) -> None:
    for name in CHECK_FILES:
        (paths.outside_dependency_folder / name).unlink()
    fake = FakePytestAndGdocs()
    code, out = _run(paths, fake, capsys, *options)
    assert (code, out["output_state"]) == (2, "error") and out["reasons"] and not fake.pytest_calls, out
    assert not options or not paths.results_folder.exists()


def test_a_dry_run_names_each_file_it_would_run(paths, capsys) -> None:
    _, out = _run(paths, FakePytestAndGdocs(), capsys, "--dry-run")
    planned = "\n".join(out["planned_actions"])
    assert all(name in planned for name in CHECK_FILES), out
    assert planned.count("a__outside_dependency_test.py") == 2, "two files with one name, in different folders"
    assert not any(Path(name).name in planned for name in OTHER_FILES), out


def test_the_default_folder_is_all_of_nn(capsys) -> None:
    nn_folder = Path(nn.conftest.__file__).parent
    expected = [path for path in nn_folder.rglob("*__outside_dependency_test.py") if ".venv" not in path.relative_to(nn_folder).parts]
    fake = FakePytestAndGdocs()
    code = main(["--dry-run"], run=fake, python="PY")
    planned = "\n".join(json.loads(capsys.readouterr().out)["planned_actions"])
    assert code == 0 and not fake.pytest_calls and len(expected) > 4
    assert [path.name for path in expected if str(path.relative_to(nn_folder)) not in planned] == []


def test_a_run_gets_20_minutes(paths, capsys) -> None:
    timeouts, fake = [], FakePytestAndGdocs()

    def run(cmd, **kwargs):
        if "pytest" in cmd:
            timeouts.append(kwargs["timeout"])
        return fake(cmd, **kwargs)

    _run(paths, run, capsys)
    assert timeouts == [20 * 60]


def test_an_alert_that_cant_be_posted_is_a_warning_and_the_alert_file_stays(paths, capsys) -> None:
    code, out = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(FAIL,), post_exit=1), capsys)
    assert code == 1 and out["warnings"] and len(list((paths.results_folder / "alerts").iterdir())) == 1


@pytest.mark.parametrize(
    ("unwritable", "cases", "pytest_exit", "expected"),
    [
        ("folder", (PASS,), 0, (0, "pass")),
        ("folder", (FAIL,), 1, (1, "fail")),
        ("alerts", (STEP_MALFUNCTIONED,), 1, (2, "step_malfunctioned")),
        ("results line", (), 2, (2, "error")),
    ],
    ids=["pass, nothing can be written", "fail, nothing can be written", "step_malfunctioned, no alert file", "error, no results line"],
)
def test_a_result_that_cant_be_written_is_a_warning_and_the_message_still_goes_out(paths, capsys, unwritable, cases, pytest_exit, expected) -> None:
    if unwritable == "folder":
        paths.results_folder.write_text("a file where the folder should be", encoding="utf-8")
    elif unwritable == "alerts":
        paths.results_folder.mkdir()
        (paths.results_folder / "alerts").write_text("a file where the folder should be", encoding="utf-8")
    else:
        (paths.results_folder / "outside_dependency_tests.jsonl").mkdir(parents=True)
    fake = FakePytestAndGdocs(exit_code=pytest_exit, cases=cases)
    code, out = _run(paths, fake, capsys)
    assert (code, out["output_state"]) == expected and out["warnings"], out
    recipients = [post[post.index("--to") + 1] for post in fake.posts]
    assert recipients == ([] if out["output_state"] == "pass" else ["maintenance_manager"]), out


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


# --- Contract, sections 3 and 4


@pytest.mark.parametrize(("arguments", "code"), [(["--unknown"], 2), (["--dry-run", "--no_record"], 2), (["--help"], 0)])
def test_a_bad_argument_and_help(paths, capsys, arguments, code) -> None:
    fake = FakePytestAndGdocs()
    with pytest.raises(SystemExit) as stop:
        main(arguments, paths=paths, run=fake, python="PY")
    captured = capsys.readouterr()
    assert stop.value.code == code and (captured.out if code == 0 else captured.out == "" and "usage" in captured.err.lower()) and not fake.pytest_calls


BARE_STEP_MALFUNCTIONED = '<testcase classname="c" name="b"><failure message="OutsideDependencyStepMalfunctioned: HTTP 502">tb</failure></testcase>'
ERROR = '<testcase classname="c" name="e"><error message="RuntimeError: fixture broke">tb</error></testcase>'
ERROR_STEP_MALFUNCTIONED = '<testcase classname="c" name="f"><error message="OutsideDependencyStepMalfunctioned: HTTP 502">tb</error></testcase>'


@pytest.mark.parametrize(
    ("case", "state"), [(BARE_STEP_MALFUNCTIONED, "step_malfunctioned"), (ERROR, "fail"), (ERROR_STEP_MALFUNCTIONED, "step_malfunctioned")]
)
def test_how_one_check_is_counted(paths, capsys, case, state) -> None:
    fake = FakePytestAndGdocs(exit_code=1, cases=(PASS, case))
    code, out = _run(paths, fake, capsys)
    assert (code, out["output_state"]) == ({"fail": 1, "step_malfunctioned": 2}[state], state), out
    assert sorted(out["checks"].values()) == sorted(["pass", state]) and len(out["reasons"]) == 1


def test_the_output_has_the_promised_fields_and_earlier_lines_stay(paths, capsys) -> None:
    _, first = _run(paths, FakePytestAndGdocs(), capsys)
    _, second = _run(paths, FakePytestAndGdocs(exit_code=1, cases=(FAIL,)), capsys)
    assert second["suite"] == "outside_dependency_tests" and second["warnings"] == [] and first["reasons"] == []
    assert [(line["output_state"], line["started_at"]) for line in _lines(paths)] == [("pass", first["started_at"]), ("fail", second["started_at"])]
    (alert,) = (paths.results_folder / "alerts").iterdir()
    assert "outside_dependency_tests" in alert.name and json.loads(alert.read_text(encoding="utf-8"))["output_state"] == "fail"


@pytest.mark.parametrize(
    "fake", [FakePytestAndGdocs(exit_code=1, cases=(STEP_MALFUNCTIONED,)), FakePytestAndGdocs(exit_code=2, cases=())], ids=["step_malfunctioned", "error"]
)
def test_no_record_writes_no_result_and_sends_no_message(paths, capsys, fake) -> None:
    code, _ = _run(paths, fake, capsys, "--no_record")
    assert code == 2 and not fake.posts
    assert not paths.results_folder.exists() or not [path for path in paths.results_folder.rglob("*") if path.is_file()]


RUNS = {"pass": (PASS, 0), "fail": (FAIL, 1), "step_malfunctioned": (STEP_MALFUNCTIONED, 1), "error": ("", 2)}


@pytest.mark.parametrize(
    ("earlier", "last", "what_happened", "act_now"),
    [
        ([], "fail", "token gone", False),
        ([(13, "step_malfunctioned")], "fail", "token gone", False),
        ([(13, "step_malfunctioned")], "error", "", False),
        ([(13, "fail")], "step_malfunctioned", "HTTP 502", False),
        ([(11, "step_malfunctioned")], "step_malfunctioned", "HTTP 502", False),
        ([(13, "step_malfunctioned"), (1, "pass")], "step_malfunctioned", "HTTP 502", False),
        ([(13, "step_malfunctioned")], "step_malfunctioned", "HTTP 502", True),
        ([(13, "step_malfunctioned"), (1, "step_malfunctioned")], "step_malfunctioned", "HTTP 502", True),
    ],
    ids=lambda value: "+".join(f"{state} {hours}h before" for hours, state in value) or "first run" if isinstance(value, list) else None,
)
def test_the_message_goes_over_stdin_and_says_what_to_do(paths, capsys, earlier, last, what_happened, act_now) -> None:
    messages = []

    def record_run(state: str) -> None:
        case, pytest_exit = RUNS[state]
        fake = FakePytestAndGdocs(exit_code=pytest_exit, cases=(case,) if case else ())

        def run(cmd, **kwargs):
            if "nn.agent_systems.named_agents.send_named_agent_message" in cmd:
                messages.append(kwargs["input"])
            return fake(cmd, **kwargs)

        _, out = _run(paths, run, capsys)
        assert out["output_state"] == state, out

    for _, state in earlier:
        record_run(state)
    lines = _lines(paths) if earlier else []
    for line, (hours, _) in zip(lines, earlier, strict=True):
        started_at = datetime.strptime(line["started_at"], "%Y-%m-%dT%H:%M:%S%z") - timedelta(hours=hours)
        line["started_at"] = started_at.strftime("%Y-%m-%dT%H:%M:%S%z")
    if lines:
        (paths.results_folder / "outside_dependency_tests.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    messages.clear()
    record_run(last)
    (message,) = messages
    assert "outside_dependency_tests" in message and str(paths.results_folder) in message and "outside_dependency_tests_run" in message
    assert what_happened in message
    # Only after step_malfunctioned does it name the timer's next run, and only after an outage of 12 hours does it say to act now.
    assert ("unavailable" in message, "timer" in message) == (last == "step_malfunctioned",) * 2, message
    assert ("act now" in message.lower()) == act_now, message


MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)
CANT_START, TOO_SLOW = FileNotFoundError("claude"), subprocess.TimeoutExpired("claude", 60)
EXITS_1 = subprocess.CompletedProcess(["claude"], 1, "9.9.9", "broken")


@pytest.mark.parametrize(
    ("last", "age", "new_versions", "last_line", "due"),
    [
        ("pass", timedelta(days=7) + HOUR - MINUTE, {}, None, False),
        ("pass", timedelta(days=7) + HOUR, {}, None, True),
        *[(state, timedelta(days=1) - MINUTE, {}, None, False) for state in ("fail", "step_malfunctioned", "error")],
        *[(state, timedelta(days=1), {}, None, True) for state in ("fail", "step_malfunctioned", "error")],
        *[("pass", HOUR, {program: "9.9.9"}, None, True) for program in VERSIONS],
        ("pass", HOUR, {"gh": "gh version 2.80.0\nanother second line"}, None, False),
        *[("pass", HOUR, {"claude": unreadable}, None, False) for unreadable in (CANT_START, TOO_SLOW, EXITS_1)],
        ("pass", HOUR, {"claude": CANT_START, "gh": "9.9.9"}, None, True),
        ("pass", HOUR, {}, "no versions", True),
        ("pass", HOUR, {}, "cut off", True),
    ],
)
def test_if_due_runs_the_checks_when_they_are_due_and_then_not_again(paths, capsys, last, age, new_versions, last_line, due) -> None:
    results = paths.results_folder / "outside_dependency_tests.jsonl"
    case, pytest_exit = RUNS[last]
    code, out = _run(paths, FakePytestAndGdocs(exit_code=pytest_exit, cases=(case,) if case else ()), capsys, "--if_due")
    assert out["output_state"] == last and out["due_reason"], "without a results file they are due"
    (line,) = _lines(paths)
    assert line["versions"] == out["versions"] == {program: printed.splitlines()[0] for program, printed in VERSIONS.items()}
    line["started_at"] = (datetime.strptime(line["started_at"], "%Y-%m-%dT%H:%M:%S%z") - age).strftime("%Y-%m-%dT%H:%M:%S%z")
    if last_line == "no versions":
        del line["versions"]
    text = json.dumps(line)
    results.write_text((text[:40] if last_line == "cut off" else text) + "\n", encoding="utf-8")

    fake = FakePytestAndGdocs(versions=new_versions)
    if due:
        code, out = _run(paths, fake, capsys, "--if_due")
        assert (code, out["output_state"], len(fake.pytest_calls)) == (0, "pass", 1) and out["due_reason"], out
        assert len(results.read_text(encoding="utf-8").splitlines()) == 2
    before = {path: path.read_bytes() for path in paths.results_folder.rglob("*") if path.is_file()}
    fake = FakePytestAndGdocs(versions=new_versions)
    code, out = _run(paths, fake, capsys, "--if_due")
    assert (code, out["output_state"], out["changed"]) == (0, "not_due", False) and not fake.pytest_calls and not fake.posts, out
    assert {path: path.read_bytes() for path in paths.results_folder.rglob("*") if path.is_file()} == before


def test_a_run_that_doesnt_pass_says_why_in_one_stderr_line(paths, capsys) -> None:
    main([], paths=paths, run=FakePytestAndGdocs(exit_code=1, cases=(FAIL,)), python="PY")
    captured = capsys.readouterr()
    assert len(captured.err.strip().splitlines()) == 1 and "Traceback" not in captured.err
