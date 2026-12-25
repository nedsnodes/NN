import io
import json
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test as node
from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test_run as run_node

REPO = "nedsnodes/NN"
COMMANDS = json.loads(node.COMBINED_TEST_COMMANDS_PATH.read_text(encoding="utf-8"))
COMMANDS_IN_REPO = "src/nn/design_to_main/merge/pull_request_merge/pull_request_combined_test__commands.json"


def git(folder, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(["git", "-C", str(folder), *identity, *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A repo whose main moved on after PR 7's branch was cut from it."""
    folder = tmp_path / "origin"
    folder.mkdir()
    git(folder, "init", "--quiet", "-b", "main")
    (folder / "shared.txt").write_text("base\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "base")
    git(folder, "switch", "--quiet", "-c", "topic")
    (folder / "from_pr.txt").write_text("pr\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "pr")
    head = git(folder, "rev-parse", "HEAD")
    git(folder, "update-ref", "refs/pull/7/head", head)
    git(folder, "switch", "--quiet", "main")
    (folder / "from_main.txt").write_text("main\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "main moves")
    return SimpleNamespace(folder=folder, head=head, main=git(folder, "rev-parse", "main"))


class FakeMachine:
    """Runs git for real, against the local origin, and answers for nn-merge-test with a prepared report."""

    def __init__(self, origin, report=None, returncode=0, repo=REPO):
        self.url = f"https://github.com/{repo}.git"
        self.origin, self.report, self.returncode = origin, report, returncode
        self.files, self.spec, self.envs = None, None, []

    def __call__(self, cmd, **options):
        self.envs.append(options["env"])
        if cmd[0] != "sudo":
            del options["check"]
            return subprocess.run([str(self.origin.folder) if part == self.url else part for part in cmd], check=False, **options)
        assert cmd[:5] == ["sudo", "-n", "-H", "-u", "nn-merge-test"]
        self.spec = json.loads(cmd[-1])
        with tarfile.open(fileobj=io.BytesIO(options["input"])) as archive:
            self.files = sorted(archive.getnames())
        report = self.report or {"state": "ran", "results": [passed(command) for _, command in self.spec["commands"]]}
        return subprocess.CompletedProcess(cmd, self.returncode, json.dumps(report).encode(), b"sudo: a password is required")


def passed(command):
    return {"command": command, "returncode": 0, "failed_tests": [], "output_tail": ""}


def run(origin, machine, head=None, repo=REPO):
    return node.run_pull_request_combined_test(repo, 7, head or origin.head, "main", 200, runner=machine)


def test_the_pr_is_tested_together_with_what_main_gained_since(origin, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "merge-token")
    machine = FakeMachine(origin)
    result = run(origin, machine)
    assert (result.output_state, result.base_sha, result.reasons) == ("passed", origin.main, [])
    assert machine.files == ["from_main.txt", "from_pr.txt", "shared.txt"]
    assert {key: machine.spec[key] for key in ("sync", "commands")} == COMMANDS[REPO]
    assert all("GH_TOKEN" not in env for env in machine.envs)
    # The tree is the one the squash merge makes, so pull_request_merge can compare them afterwards.
    git(origin.folder, "merge", "--quiet", "--squash", "topic")
    git(origin.folder, "commit", "--quiet", "-m", "squash")
    assert git(origin.folder, "rev-parse", "HEAD^{tree}") == result.tree_sha


def test_a_failure_names_main_the_command_and_the_tests(origin):
    failed = {"command": "uv run pytest", "returncode": 1, "failed_tests": ["src/a__test.py::test_b"], "output_tail": "1 failed"}
    others = [passed(command) for _, command in COMMANDS[REPO]["commands"][1:]]
    result = run(origin, FakeMachine(origin, {"state": "ran", "results": [failed, *others]}))
    assert result.output_state == "failed" and len(result.reasons) == 1
    assert result.reasons[0].startswith(f"failed when combined with main at {origin.main[:7]}: uv run pytest exited 1; failed tests: src/a__test.py::test_b")


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        ({"report": {"state": "not_run", "reason": "uv sync ran out of time"}}, "uv sync ran out of time"),
        ({"returncode": 1}, "run the tests as nn-merge-test (exit 1: sudo: a password is required)"),
        ({"report": {"state": "ran"}}, "results"),
    ],
)
def test_tests_that_could_not_run_are_not_reported_as_failed(origin, machine, expected):
    result = run(origin, FakeMachine(origin, **machine))
    assert result.output_state == "not_run" and "didn't run" in result.reasons[0] and expected in result.reasons[0]


def test_a_pr_that_changes_the_commands_is_tested_with_its_own(origin):
    git(origin.folder, "switch", "--quiet", "topic")
    own = {"sync": [["", "uv sync"]], "commands": [["", "uv run pytest --a-new-option"]]}
    (origin.folder / COMMANDS_IN_REPO).parent.mkdir(parents=True)
    (origin.folder / COMMANDS_IN_REPO).write_text(json.dumps({REPO: own}))
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "change ci")
    head = git(origin.folder, "rev-parse", "HEAD")
    git(origin.folder, "update-ref", "refs/pull/7/head", head)
    machine = FakeMachine(origin)
    assert run(origin, machine, head=head).output_state == "passed"
    assert {key: machine.spec[key] for key in own} == own


def test_only_the_watched_files_that_main_changed_since_are_newer(origin):
    git(origin.folder, "switch", "--quiet", "--detach", "main~1")
    machine = FakeMachine(origin)
    assert node.find_newer_nn_files(origin.folder, ("from_main", "shared"), runner=machine) == ["from_main.txt"]
    assert node.find_newer_nn_files(origin.folder, ("shared",), runner=machine) == []


def test_a_stale_head_and_an_unknown_repo_do_not_run(origin):
    assert "served head" in run(origin, FakeMachine(origin), head="f" * 40).reasons[0]
    unknown = run(origin, FakeMachine(origin, repo="nedsnodes/other"), repo="nedsnodes/other")
    assert unknown.output_state == "not_run" and "pull_request_combined_test__commands.json" in unknown.reasons[0]


def test_a_conflict_names_the_files_and_tells_the_author_to_merge_main(origin):
    (origin.folder / "from_pr.txt").write_text("not the PR's\n")
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "conflict")
    result = run(origin, FakeMachine(origin))
    assert result.output_state == "conflict" and "in from_pr.txt: merge origin/main into the branch" in result.reasons[0]


def test_nn_is_tested_with_the_commands_ci_runs():
    # A PR that changes CI holds the new ci.yml in the staging folder until pull_request_workflow_push moves it.
    github = Path(__file__).resolve().parents[6] / ".github"
    staged = github / "workflows-staged" / "ci.yml"
    ci = (staged if staged.exists() else github / "workflows" / "ci.yml").read_text(encoding="utf-8")
    steps = re.findall(r"^\s+(?:- )?run: (.+)(?:\n\s+working-directory: (.+))?", ci, re.MULTILINE)
    assert [[folder, command] for command, folder in steps] == [["", "uv sync"], *COMMANDS[REPO]["commands"]]


@pytest.fixture
def run_folder(tmp_path, monkeypatch):
    """The runner's folder, with its commands run by plain bash: CI's machine and the Mac have no bwrap."""

    def build_plain_command(run_folder, folder, command):
        return ["bash", "-c", f"cd '{run_folder / 'tree' / folder}' && exec bash -c '{command}'"]

    monkeypatch.setattr(run_node, "build_jail_command", build_plain_command)
    files = io.BytesIO()
    with tarfile.open(fileobj=files, mode="w") as archive:
        info = tarfile.TarInfo("inner/marker.txt")
        info.size = 5
        archive.addfile(info, io.BytesIO(b"hello"))
    files.seek(0)
    monkeypatch.setattr(run_node.sys, "stdin", SimpleNamespace(buffer=files))
    folder = tmp_path / "run"
    folder.mkdir()
    return folder


def test_the_runner_reports_each_command_and_its_failed_tests(run_folder):
    commands = [["inner", "cat marker.txt"], ["", "echo FAILED src/a__test.py::test_b - boom; exit 1"]]
    report = run_node.run_combined_test({"limit_s": 30, "sync": [["", "true"]], "commands": commands}, run_folder)
    assert report["state"] == "ran"
    good, bad = report["results"]
    assert (good["command"], good["returncode"], good["output_tail"]) == ("cat marker.txt (in inner)", 0, "hello")
    assert (bad["returncode"], bad["failed_tests"]) == (1, ["src/a__test.py::test_b"])


def test_a_failure_is_kept_when_another_command_runs_out_of_time(run_folder):
    spec = {"limit_s": 1, "sync": [["", "true"]], "commands": [["", "exit 1"], ["", "sleep 60"]]}
    report = run_node.run_combined_test(spec, run_folder)
    assert report["state"] == "ran" and [result["returncode"] for result in report["results"]] == [1, None]


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (
            {"limit_s": 30, "sync": [["", "true"], ["", "echo no network; exit 2"]], "commands": [["", "true"]]},
            f"exited 2: no network. {run_node.SYNC_FAILURE_ADVICE}",
        ),
        ({"limit_s": 1, "sync": [["", "true"]], "commands": [["", "sleep 60"], ["", "true"]]}, "time ran out while these were running: sleep 60"),
    ],
)
def test_the_runner_says_when_the_tests_did_not_run(run_folder, spec, expected):
    started = time.monotonic()
    report = run_node.run_combined_test(spec, run_folder)
    assert report["state"] == "not_run" and expected in report["reason"]
    assert time.monotonic() - started < 20


def test_the_jail_hides_every_home_and_the_callers_environment(tmp_path):
    jail = run_node.build_jail_command(tmp_path, "", "true")
    assert ["--tmpfs", "/home"] == jail[jail.index("/home") - 1 : jail.index("/home") + 1]
    assert {"--clearenv", "--unshare-pid", "--die-with-parent"} <= set(jail)
    assert jail.index("/home") < jail.index("--bind")
    assert [jail[i + 1] for i, part in enumerate(jail) if part == "--bind"] == [str(tmp_path / "tree"), str(tmp_path / "home")]


BWRAP_STAND_IN = """#!{python}
import os, sys
args = sys.argv[1:]
os.chdir(args[args.index("--chdir") + 1])
env = {{args[i + 1]: args[i + 2] for i, arg in enumerate(args) if arg == "--setenv"}}
command = args[-3:] if {runs_commands} else ["true"]
os.execvpe(command[0], command, env | {{"PATH": {fake_uv!r} + ":" + env.get("PATH", os.defpath)}})
"""

# Fails if it isn't started at the top of the combined files, and exits with N for --fake-exit=N.
FAKE_UV = """#!/bin/sh
test -f from_pr.txt && test -f from_main.txt || exit 9
case "$*" in *--fake-exit=*) exit "${*##*--fake-exit=}";; esac
"""


class StandInMachine:
    """Runs everything for real but the user and the jail, as section 7.2 of the contract describes.
    With runs_commands=False, each command only pretends to pass."""

    def __init__(self, origin, tmp_path, runs_commands=True):
        self.origin, self.home, self.bin = origin, tmp_path / "test-home", tmp_path / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        bwrap = self.bin / "bwrap"
        bwrap.write_text(BWRAP_STAND_IN.format(python=sys.executable, runs_commands=runs_commands, fake_uv=str(tmp_path / "fake-uv")))
        bwrap.chmod(0o755)
        (tmp_path / "fake-uv").mkdir()
        (tmp_path / "fake-uv" / "uv").write_text(FAKE_UV)
        (tmp_path / "fake-uv" / "uv").chmod(0o755)

    def __call__(self, cmd, **options):
        env, check = dict(options.pop("env", None) or {}), options.pop("check", False)
        if cmd[0] == "sudo":
            cmd = cmd[cmd.index("nn-merge-test") + 1 :]
            env |= {"HOME": str(self.home), "PATH": f"{self.bin}:{env.get('PATH', '/usr/bin:/bin')}"}
        url = f"https://github.com/{REPO}.git"
        return subprocess.run([str(self.origin.folder) if part == url else part for part in cmd], check=check, env=env, **options)


needs_timeout = pytest.mark.skipif(not Path("/usr/bin/timeout").exists(), reason="the combined test needs /usr/bin/timeout, which a Mac lacks")


def run_with_list(origin, machine, text):
    """Test a PR whose own list of commands is text."""
    git(origin.folder, "switch", "--quiet", "topic")
    (origin.folder / COMMANDS_IN_REPO).parent.mkdir(parents=True)
    (origin.folder / COMMANDS_IN_REPO).write_text(text)
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "change the list")
    head = git(origin.folder, "rev-parse", "HEAD")
    git(origin.folder, "update-ref", "refs/pull/7/head", head)
    return run(origin, machine, head=head)


def entry(commands, sync=(("", "true"),)):
    return json.dumps({REPO: {"sync": sync, "commands": commands}})


PYTEST = "uv run pytest"


def assert_blames_the_list(result):
    """Running the merge again can't help, so the reasons must send the author to the list."""
    reasons = " ".join(result.reasons)
    assert result.output_state == "not_run", reasons
    assert "pull_request_combined_test__commands.json" in reasons and re.search(r"\bfix\b", reasons, re.IGNORECASE)
    assert not re.search(r"(?<!not )(?<!n't )(?<!never )\brun the merge again", reasons, re.IGNORECASE)


@needs_timeout
@pytest.mark.parametrize(
    ("commands", "expected"),
    [
        ([["", PYTEST]], "passed"),
        ([["", "true"], ["", f"{PYTEST} -q src"]], "passed"),
        ([["", "uv run --frozen pytest"]], "passed"),
        ([["", "uv run --frozen --no-sync pytest -q"]], "passed"),
        ([["", f"{PYTEST} --fake-exit=1"]], "failed"),
        ([["", PYTEST], ["", "exit 1"]], "failed"),
    ],
)
def test_a_list_that_runs_pytest_at_the_top_of_the_repo_gives_the_commands_result(origin, tmp_path, commands, expected):
    result = run_with_list(origin, StandInMachine(origin, tmp_path), entry(commands))
    assert result.output_state == expected, result.reasons


@needs_timeout
@pytest.mark.parametrize(
    "commands",
    [
        [],
        [["", "true"]],
        [["", "true # pytest"]],
        [["", f"true # {PYTEST}"]],
        [["", f"echo {PYTEST}"]],
        [["", "uv run ruff check . # pytest"]],
        [["", "uv run python -c 'pytest = 1'"]],
        [["src", PYTEST]],
    ],
)
def test_a_list_without_pytest_at_the_top_of_the_repo_does_not_run(origin, tmp_path, commands):
    """Otherwise a PR that empties the list, or only mentions pytest in it, would pass with no tests run."""
    # pytest among the sync commands doesn't count.
    assert_blames_the_list(run_with_list(origin, StandInMachine(origin, tmp_path), entry(commands, sync=[["", PYTEST]])))


GOOD = [["", PYTEST]]


@needs_timeout
@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "null",
        "[]",
        "{}",
        json.dumps({REPO: None}),
        json.dumps({REPO: []}),
        json.dumps({REPO: {"sync": GOOD}}),
        json.dumps({REPO: {"commands": GOOD}}),
        entry(None),
        entry(GOOD, sync=None),
        entry(PYTEST),
        entry(GOOD, sync="true"),
        *(entry([*GOOD, bad]) for bad in (PYTEST, None, [], ["true"], ["", "true", "extra"], [None, "true"], ["", None], ["", 5], {"": "true"})),
        *(entry(GOOD, sync=[["", "true"], bad]) for bad in ("true", None, ["true"], ["", "true", "extra"], [None, "true"], ["", 5])),
    ],
)
def test_a_list_that_cannot_be_read_or_has_the_wrong_shape_does_not_run(origin, tmp_path, text):
    assert_blames_the_list(run_with_list(origin, StandInMachine(origin, tmp_path), text))


@needs_timeout
@pytest.mark.parametrize(
    ("sync", "command", "expected"),
    [
        ("true", f"{PYTEST} --new", "passed"),
        ("true", f"{PYTEST} --fake-exit=1", "failed"),
        ("exit 3", f"{PYTEST} --new", "not_run"),
        ("true", "true", "not_run"),
    ],
)
def test_each_command_that_the_prs_list_drops_is_named_in_a_warning(origin, tmp_path, sync, command, expected):
    result = run_with_list(origin, StandInMachine(origin, tmp_path), entry([["", command]], sync=[["", sync]]))
    assert result.output_state == expected, result.reasons
    warnings = "\n".join(result.warnings)
    dropped = [name for _, name in COMMANDS[REPO]["sync"] + COMMANDS[REPO]["commands"]]
    assert dropped and [name for name in dropped if name not in warnings] == []


@needs_timeout
def test_a_list_that_keeps_every_command_gives_no_warning(origin, tmp_path):
    own = COMMANDS[REPO]
    text = entry([["", "one more check"], *reversed(own["commands"])], sync=own["sync"])
    # The folders that the real commands start in must exist, though the commands only pretend to run.
    git(origin.folder, "switch", "--quiet", "topic")
    for folder in {folder for folder, _ in own["sync"] + own["commands"] if folder}:
        (origin.folder / folder).mkdir(parents=True, exist_ok=True)
        (origin.folder / folder / "kept.txt").write_text("")
    result = run_with_list(origin, StandInMachine(origin, tmp_path, runs_commands=False), text)
    assert (result.output_state, result.warnings) == ("passed", []), result.reasons
