import io
import json
import re
import subprocess
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test as node
from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test_run as run_node

REPO = "nedsnodes/NN"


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

    def __init__(self, origin, report=None, returncode=0):
        self.origin, self.report, self.returncode = origin, report, returncode
        self.files, self.spec, self.envs = None, None, []

    def __call__(self, cmd, **options):
        self.envs.append(options["env"])
        if cmd[0] != "sudo":
            del options["check"]
            return subprocess.run([str(self.origin.folder) if part == f"https://github.com/{REPO}.git" else part for part in cmd], check=False, **options)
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
    assert machine.spec["sync"][0] == ["", "uv sync"] and [tuple(command) for command in machine.spec["commands"]] == list(node.COMBINED_TEST_COMMANDS[REPO])
    assert all("GH_TOKEN" not in env for env in machine.envs)
    # The tree is the one the squash merge makes, so pull_request_merge can compare them afterwards.
    git(origin.folder, "merge", "--quiet", "--squash", "topic")
    git(origin.folder, "commit", "--quiet", "-m", "squash")
    assert git(origin.folder, "rev-parse", "HEAD^{tree}") == result.tree_sha


def test_a_failure_names_main_the_command_and_the_tests(origin):
    failed = {"command": "uv run pytest", "returncode": 1, "failed_tests": ["src/a__test.py::test_b"], "output_tail": "1 failed"}
    others = [passed(command) for _, command in node.COMBINED_TEST_COMMANDS[REPO][1:]]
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


def test_a_missing_result_never_passes(origin):
    result = run(origin, FakeMachine(origin, {"state": "ran", "results": []}))
    assert result.output_state == "failed"


def test_a_stale_head_and_an_unknown_repo_do_not_run(origin):
    assert "served head" in run(origin, FakeMachine(origin), head="f" * 40).reasons[0]
    assert "COMBINED_TEST_COMMANDS" in run(origin, FakeMachine(origin), repo="nedsnodes/other").reasons[0]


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
    steps = re.findall(r"- run: (.+)(?:\n\s+working-directory: (.+))?", ci)
    assert [(folder, command) for command, folder in steps] == [("", "uv sync"), *node.COMBINED_TEST_COMMANDS[REPO]]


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


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ({"limit_s": 30, "sync": [["", "true"], ["", "echo no network; exit 2"]], "commands": [["", "true"]]}, "exited 2: no network"),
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
