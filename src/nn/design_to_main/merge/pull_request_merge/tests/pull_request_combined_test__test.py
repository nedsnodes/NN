import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import nn
from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test as node
from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test_run as run_node

REPO = "nedsnodes/NN"
PYTEST = "uv run pytest"
AFFECTED = "uv run python -m nn.test_systems.affected_tests_run"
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
        self.spec, self.envs = None, []

    def __call__(self, cmd, **options):
        self.envs.append(options["env"])
        if cmd[0] != "sudo":
            del options["check"]
            return subprocess.run([str(self.origin.folder) if part == self.url else part for part in cmd], check=False, **options)
        assert cmd[:5] == ["sudo", "-n", "-H", "-u", "nn-merge-test"]
        self.spec = json.loads(cmd[-1])
        report = self.report or {"state": "ran", "results": [passed(command) for _, command in self.spec["commands"]]}
        return subprocess.CompletedProcess(cmd, self.returncode, json.dumps(report).encode(), b"sudo: a password is required")


def passed(command):
    return {"command": command, "returncode": 0, "failed_tests": [], "output_tail": ""}


def run(origin, machine, head=None, repo=REPO):
    return node.run_pull_request_combined_test(repo, 7, head or origin.head, "main", 200, runner=machine)


def test_the_repos_own_commands_run_without_the_callers_token(origin, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "merge-token")
    machine = FakeMachine(origin)
    result = run(origin, machine)
    assert (result.output_state, result.base_sha, result.reasons) == ("passed", origin.main, [])
    assert {key: machine.spec[key] for key in ("sync", "commands")} == COMMANDS[REPO]
    assert all("GH_TOKEN" not in env for env in machine.envs)


def test_tests_that_could_not_run_are_not_reported_as_failed(origin):
    result = run(origin, FakeMachine(origin, returncode=1))
    assert result.output_state == "not_run" and "didn't run" in result.reasons[0] and "sudo: a password is required" in result.reasons[0]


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


def test_a_repo_without_a_list_does_not_run(origin):
    unknown = run(origin, FakeMachine(origin, repo="nedsnodes/other"), repo="nedsnodes/other")
    assert unknown.output_state == "not_run" and unknown.reasons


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
    steps = []
    for text in re.split(r"^\s+- ", ci, flags=re.MULTILINE)[1:]:
        step = dict(re.findall(r"^\s*(if|run|working-directory): (.+)", text, re.MULTILINE))
        if "run" in step:
            steps.append((step.get("if"), [step.get("working-directory", ""), step["run"]]))
    only_on_a_pr, never_on_a_pr = "github.event_name == 'pull_request'", "github.event_name != 'pull_request'"
    assert {condition for condition, _ in steps} == {None, only_on_a_pr, never_on_a_pr}
    commands = [["", "uv sync"], *COMMANDS[REPO]["commands"]]
    affected = commands.index(["", f"{AFFECTED} --base HEAD^ >/dev/null"])
    before, after = commands[:affected], commands[affected + 1 :]
    on_a_pr = [command for condition, command in steps if condition != never_on_a_pr]
    assert on_a_pr == [*before, ["", f"{AFFECTED} --base HEAD^ --then-others"], *after]
    on_main = [command for condition, command in steps if condition != only_on_a_pr]
    tests = on_main[len(before) : len(on_main) - len(after)]
    assert on_main == [*before, *tests, *after]
    # Main runs both test suites in full: the commands name no tests.
    assert [folder for folder, _ in tests] == ["", "src/nn/tools/gdocs_tools/nn_gdocs"]
    assert all(re.fullmatch(r"uv run (--frozen )?pytest( -n \d+)?", command) for _, command in tests)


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
command = args[-3:]
os.execvpe(command[0], command, env | {{"PATH": {fake_uv!r} + ":" + env.get("PATH", os.defpath)}})
"""

# Fails if it isn't started at the top of the combined files. For --fake-exit=N it says so on stderr and exits with N.
FAKE_UV = """#!/bin/sh
test -f from_pr.txt && test -f from_main.txt || exit 9
case "$*" in *--fake-exit=*) echo the-end-of-uv >&2; exit "${*##*--fake-exit=}";; esac
"""


class StandInMachine:
    """Runs everything for real but the user and the jail, as section 7.2 of the contract describes."""

    def __init__(self, origin, tmp_path):
        self.origin, self.home, self.bin = origin, tmp_path / "test-home", tmp_path / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        bwrap = self.bin / "bwrap"
        bwrap.write_text(BWRAP_STAND_IN.format(python=sys.executable, fake_uv=str(tmp_path / "fake-uv")))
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


def commit_list(origin, text):
    """Give the PR its own list of commands, and return its new head."""
    git(origin.folder, "switch", "--quiet", "topic")
    (origin.folder / COMMANDS_IN_REPO).parent.mkdir(parents=True, exist_ok=True)
    (origin.folder / COMMANDS_IN_REPO).write_text(text)
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "change the list")
    head = git(origin.folder, "rev-parse", "HEAD")
    git(origin.folder, "update-ref", "refs/pull/7/head", head)
    git(origin.folder, "switch", "--quiet", "main")
    return head


def run_with_list(origin, machine, text):
    """Test a PR whose own list of commands is text."""
    return run(origin, machine, head=commit_list(origin, text))


def entry(commands, sync=(("", "true"),)):
    return json.dumps({REPO: {"sync": sync, "commands": commands}})


def assert_blames_the_list(result):
    reasons = " ".join(result.reasons)
    assert result.output_state == "not_run", reasons
    assert "pull_request_combined_test__commands.json" in reasons and re.search(r"\bfix\b", reasons, re.IGNORECASE)


@needs_timeout
@pytest.mark.parametrize(
    ("commands", "expected"),
    [
        ([["", PYTEST]], "passed"),
        ([["", "true"], ["", f"{PYTEST} -q src"]], "passed"),
        ([["", "uv run --frozen pytest"]], "passed"),
        ([["", "uv run --frozen --no-sync pytest -q"]], "passed"),
        ([["", f"{AFFECTED} --base HEAD^ >/dev/null"]], "passed"),
        ([["", AFFECTED.replace("run", "run --frozen", 1)]], "passed"),
        ([["", f"{PYTEST} --fake-exit=1"]], "failed"),
        ([["", f"{AFFECTED} --fake-exit=1"]], "failed"),
        ([["", f"{PYTEST} --fake-exit=2"]], "failed"),
        ([["", PYTEST], ["", "exit 1"]], "failed"),
        ([["", AFFECTED], ["", "exit 2"]], "failed"),
    ],
)
def test_a_list_that_runs_the_tests_at_the_top_of_the_repo_gives_the_commands_result(origin, tmp_path, commands, expected):
    result = run_with_list(origin, StandInMachine(origin, tmp_path), entry(commands))
    assert result.output_state == expected, result.reasons


@needs_timeout
@pytest.mark.parametrize("command", [f"{AFFECTED} --base HEAD^ --fake-exit=2 >/dev/null", f"{AFFECTED.replace('run', 'run --frozen', 1)} --fake-exit=2"])
@pytest.mark.parametrize(("other", "expected"), [("true", "not_run"), ("echo it broke; exit 1", "failed")])
def test_affected_tests_that_could_not_tell_give_not_run_unless_another_command_failed(origin, tmp_path, command, other, expected):
    result = run_own(origin, tmp_path, [["", command], ["", other]])
    assert result.output_state == expected, result.reasons
    assert ("the-end-of-uv" if expected == "not_run" else "it broke") in " ".join(result.reasons).replace(other, "")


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
        [["", f"echo {AFFECTED}"]],
        [["", "uv run python -m nn.test_systems.another_tool"]],
        [["src", AFFECTED]],
    ],
)
def test_a_list_without_tests_at_the_top_of_the_repo_does_not_run(origin, tmp_path, commands):
    """Otherwise a PR that empties the list, or only mentions the tests in it, would pass with no tests run."""
    # Tests among the sync commands don't count.
    assert_blames_the_list(run_with_list(origin, StandInMachine(origin, tmp_path), entry(commands, sync=[["", PYTEST], ["", AFFECTED]])))


@needs_timeout
def test_a_list_that_is_not_json_does_not_run(origin, tmp_path):
    result = run_with_list(origin, StandInMachine(origin, tmp_path), "{not json")
    assert result.output_state == "not_run" and result.reasons


def without_command(result, command):
    """The reasons without the command they quote, which may hold the text that a test looks for."""
    reasons = " ".join(result.reasons)
    assert command in reasons
    return reasons.replace(command, "")


def run_own(origin, tmp_path, commands, sync=(("", "true"),), limit_s=200, machine=None):
    """Test a PR whose own list has these commands, which really run."""
    head = commit_list(origin, entry(commands, sync=sync))
    return node.run_pull_request_combined_test(REPO, 7, head, "main", limit_s, runner=machine or StandInMachine(origin, tmp_path))


@needs_timeout
def test_the_commands_can_ask_git_what_the_pr_changes(origin, tmp_path):
    """The newest commit holds the PR's and main's files, its only parent is main's commit, and nothing older is there."""
    git(origin.folder, "switch", "--quiet", "topic")
    (origin.folder / "second.txt").write_text("a second commit\n")
    git(origin.folder, "rm", "--quiet", "shared.txt")
    questions = {
        "branch": "git symbolic-ref HEAD",
        "commits": "git log --format=%H%n%P HEAD^",
        "parents": "git show --no-patch --format=%P HEAD",
        "count": "git rev-list --all --count",
        "changes": "git diff --name-status HEAD^ HEAD",
        "files": "git ls-tree -r --name-only HEAD",
        "uncommitted": "git status --porcelain",
    }
    script = " && ".join(f"{question} > {shlex.quote(str(tmp_path / name))}" for name, question in questions.items())
    result = run_own(origin, tmp_path, [["", PYTEST], ["", script]])
    assert result.output_state == "passed", result.reasons
    answers = {name: (tmp_path / name).read_text().split() for name in questions}
    assert answers.pop("branch")[0].startswith("refs/heads/")
    assert answers == {
        "commits": [origin.main],
        "parents": [origin.main],
        "count": ["2"],
        "changes": ["A", "from_pr.txt", "A", "second.txt", "D", "shared.txt", "A", COMMANDS_IN_REPO],
        "files": ["from_main.txt", "from_pr.txt", "second.txt", COMMANDS_IN_REPO],
        "uncommitted": [],
    }


# Starts affected_tests_run with --help, and then prints the file of each NN module that it loaded.
LIST_NN_FILES_OF_AFFECTED_TESTS_RUN = """
import importlib.util, json, runpy, sys
name = "nn.test_systems.affected_tests_run"
sys.argv = [name, "--help"]
try:
    runpy.run_module(name, run_name="__main__", alter_sys=True)
except SystemExit:
    pass
files = [module.__file__ for key, module in sys.modules.items() if key.split(".")[0] == "nn" and getattr(module, "__file__", None)]
print(json.dumps([*files, importlib.util.find_spec(name + ".__main__").origin]))
"""


# Fails if one of the tests that it is given, by file or folder, holds "assert False".
FAKE_PYTEST = """
import pathlib, sys
paths = [pathlib.Path(argument) for argument in sys.argv[1:]]
tests = [test for path in paths for test in ([path] if path.is_file() else path.rglob("*__test.py"))]
failed = [test for test in tests if "assert False" in test.read_text()]
for test in failed:
    print(f"FAILED {test}::test_it")
sys.exit(bool(failed))
"""


@needs_timeout
@pytest.mark.parametrize(("prs_test", "expected"), [("assert False", "failed"), ("assert True", "passed")])
def test_nns_list_runs_the_tests_of_what_the_pr_changes_and_not_of_what_only_main_has(origin, tmp_path, prs_test, expected):
    """Runs the real affected_tests_run. Only uv and pytest are fakes."""
    [command] = [command for command in COMMANDS[REPO]["commands"] if AFFECTED in command[1]]
    nn_folder = Path(nn.__file__).parent
    listed = subprocess.run([sys.executable, "-c", LIST_NN_FILES_OF_AFFECTED_TESTS_RUN], capture_output=True, text=True, check=True)
    for file in json.loads(listed.stdout.splitlines()[-1]):
        copy = origin.folder / "src" / "nn" / Path(file).relative_to(nn_folder)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(file, copy)
    files = {
        ".gitignore": "__pycache__/\n",  # as in NN: affected_tests_run counts new files that Git doesn't ignore as changes
        "src/nn/pr__test.py": f'def test_it():\n    {prs_test}, "from_pr.txt"\n',
        "src/nn/main__test.py": 'def test_it():\n    assert False, "from_main.txt"\n',
        COMMANDS_IN_REPO: entry([command]),
    }
    for path, text in files.items():
        (origin.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (origin.folder / path).write_text(text)
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "main gets the tests")
    machine = StandInMachine(origin, tmp_path)
    fakes = tmp_path / "fake-uv"
    (fakes / "pytest.py").write_text(FAKE_PYTEST)
    # Called as uv run python ARGUMENTS.
    (fakes / "uv").write_text(f'#!/bin/sh\nshift 2\nPYTHONPATH=src:{shlex.quote(str(fakes))} exec {shlex.quote(sys.executable)} "$@"\n')
    result = run(origin, machine)
    assert result.output_state == expected, result.reasons
    if expected == "failed":
        reason = without_command(result, command[1])
        assert "src/nn/pr__test.py::test_it" in reason and "main__test.py" not in reason


@needs_timeout
@pytest.mark.parametrize("script", ["{ %s; } 2>&1; exit 3", "{ echo '{}'; { %s; } >&2; exit 3; } >/dev/null"], ids=["stdout", "only stderr"])
def test_a_failure_names_the_base_the_command_its_exit_code_the_failed_tests_and_the_end_of_its_output(origin, tmp_path, script):
    # The names come before the long part, so they must be read from the whole output, not only from its end.
    script %= "echo the-start; echo FAILED src/a__test.py::test_b - boom; echo ERROR src/c__test.py; seq 2000; echo the-end"
    result = run_own(origin, tmp_path, [["", PYTEST], ["", script]])
    assert (result.output_state, result.base_sha, len(result.reasons)) == ("failed", origin.main, 1)
    assert "main" in result.reasons[0] and origin.main[:7] in result.reasons[0]
    said = without_command(result, script)
    assert re.search(r"\b3\b", said) and "src/a__test.py::test_b" in said and "src/c__test.py" in said and "the-end" in said
    assert "the-start" not in said and len(said) < 3500


@needs_timeout
def test_at_most_20_failed_tests_are_named_for_each_command(origin, tmp_path):
    script = "for n in $(seq 100 150); do echo FAILED src/a__test.py::test_$n; done; seq 2000; exit 1"
    result = run_own(origin, tmp_path, [["", PYTEST], ["", script]])
    assert result.output_state == "failed"
    assert re.findall(r"a__test.py::test_(\d+)", result.reasons[0]) == [str(n) for n in range(100, 120)]


@needs_timeout
@pytest.mark.parametrize(
    "printed",
    ["5 passed in 0.1s", '{"state": "ran", "results": []}', '{"command": "uv run pytest", "returncode": 0, "failed_tests": [], "output_tail": ""}'],
)
def test_nothing_that_a_failing_command_prints_makes_it_pass(origin, tmp_path, printed):
    script = f"echo '{printed}'; echo '{printed}' >&2; exit 1"
    assert run_own(origin, tmp_path, [["", PYTEST], ["", script]]).output_state == "failed"


@needs_timeout
def test_output_that_is_not_utf8_is_no_problem(origin, tmp_path):
    script = "printf '\\377\\376 bad bytes'; exit 1"
    result = run_own(origin, tmp_path, [["", PYTEST], ["", script]])
    assert result.output_state == "failed" and "bad bytes" in without_command(result, script)


@needs_timeout
def test_the_sync_commands_all_end_before_the_others_start_and_all_share_files_and_home(origin, tmp_path):
    # Each sync command waits for the other's file, so they pass only if they run at the same time. So do the two others.
    def meet(mine, other):
        return f"touch {mine}; for n in $(seq 100); do test -f {other} && break; sleep 0.05; done; test -f {other} || exit 4"

    sync = [["", f"{meet('one', 'two')}; sleep 0.3; echo hello > ~/from-sync; touch synced"], ["", meet("two", "one")]]
    needs_sync = 'test -f synced && test "$(cat ~/from-sync)" = hello || exit 5; '
    commands = [["", PYTEST], ["", needs_sync + meet("three", "four")], ["inner", "test -f ../synced || exit 6; " + meet("../four", "../three")]]
    git(origin.folder, "switch", "--quiet", "topic")
    (origin.folder / "inner").mkdir()
    (origin.folder / "inner" / "kept.txt").write_text("")
    result = run_own(origin, tmp_path, commands, sync=sync)
    assert result.output_state == "passed", result.reasons


@needs_timeout
def test_a_failed_sync_command_means_that_no_test_ran(origin, tmp_path):
    marker = tmp_path / "the-test-ran"
    result = run_own(origin, tmp_path, [["", PYTEST], ["", f"touch {shlex.quote(str(marker))}"]], sync=[["", "true"], ["", "echo no network; exit 42"]])
    assert result.output_state == "not_run" and not marker.exists()
    said = without_command(result, "echo no network; exit 42")
    assert "no network" in said and "42" in said
    # Running the merge again can't repair dependencies that only clash when combined.
    assert re.search(r"\bmerge\b.*\binto the PR's branch\b.*\bfix\b", said, re.IGNORECASE)
    # A failed download is the exception, and the reader must be told so.
    assert "download" in said.lower()


# The last 15 seconds of the limit are kept for the tool itself, so this leaves the commands almost 2.
SHORT_LIMIT_S = 17


@needs_timeout
def test_a_sync_command_that_runs_out_of_time_does_not_blame_the_dependencies(origin, tmp_path):
    marker, sync = tmp_path / "the-test-ran", "echo still downloading; exec sleep 60"
    result = run_own(origin, tmp_path, [["", PYTEST], ["", f"touch {shlex.quote(str(marker))}"]], sync=[["", sync]], limit_s=SHORT_LIMIT_S)
    assert result.output_state == "not_run" and not marker.exists()
    said = without_command(result, sync)
    assert "into the PR's branch" not in said and "exited" not in said


@needs_timeout
@pytest.mark.parametrize(
    ("other", "expected"),
    [("true", "not_run"), ("echo it broke; exit 1", "failed")],
)
def test_a_command_that_runs_out_of_time_hides_no_failure_and_is_none_itself(origin, tmp_path, other, expected):
    started = time.monotonic()
    result = run_own(origin, tmp_path, [["", PYTEST], ["", "exec sleep 60"], ["", other]], limit_s=SHORT_LIMIT_S)
    assert time.monotonic() - started < SHORT_LIMIT_S
    assert result.output_state == expected, result.reasons
    if expected == "not_run":
        reasons = " ".join(result.reasons)
        assert "exec sleep 60" in reasons and "test_systems_manager" in reasons  # whom to tell that the tests are too slow
    else:
        assert "it broke" in without_command(result, other)


@needs_timeout
@pytest.mark.parametrize(("target", "expected"), [("/etc/passwd", "not_run"), ("../../outside", "not_run"), ("../from_pr.txt", "passed")])
def test_a_link_that_leaves_the_repo_stops_the_test_and_is_named(origin, tmp_path, target, expected):
    git(origin.folder, "switch", "--quiet", "topic")
    (origin.folder / "inner").mkdir()
    (origin.folder / "inner" / "the-link").symlink_to(target)
    result = run_own(origin, tmp_path, [["", PYTEST]])
    assert result.output_state == expected, result.reasons
    assert expected == "passed" or "inner/the-link" in result.reasons[0]


@needs_timeout
def test_the_prs_code_gets_no_variable_of_the_caller(origin, tmp_path, monkeypatch):
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "SOME_VARIABLE"):
        monkeypatch.setenv(name, "of-the-caller")
    for where in ("sync", "commands"):
        lists = {"sync": [["", "true"]], "commands": [["", PYTEST]]}
        lists[where].append(["", "if env | grep of-the-caller; then exit 1; fi"])
        folder = tmp_path / where
        folder.mkdir()
        assert run_own(origin, folder, lists["commands"], sync=lists["sync"]).output_state == "passed"


@needs_timeout
def test_a_run_leaves_nothing_behind_and_pushes_nothing(origin, tmp_path, monkeypatch):
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setenv("TMPDIR", str(temporary))
    monkeypatch.setattr(tempfile, "tempdir", None)
    head = commit_list(origin, entry([["", PYTEST], ["", "exit 1"]]))
    refs = git(origin.folder, "for-each-ref")
    machine = StandInMachine(origin, tmp_path)
    assert run(origin, machine, head=head).output_state == "failed"
    assert git(origin.folder, "for-each-ref") == refs
    assert list(temporary.iterdir()) == [] and list(machine.home.iterdir()) == []


@pytest.mark.parametrize("program", ["git", "sudo"])
@pytest.mark.parametrize("error", [FileNotFoundError("no such program"), subprocess.TimeoutExpired("a program", 5)])
def test_a_program_that_is_missing_or_hangs_means_that_the_test_did_not_run(origin, program, error):
    real = FakeMachine(origin)

    def machine(cmd, **options):
        if cmd[0] == program:
            raise error
        return real(cmd, **options)

    result = run(origin, machine)
    assert result.output_state == "not_run" and result.reasons


def test_a_head_that_github_does_not_serve_yet_is_named_beside_the_one_it_serves(origin):
    result = run(origin, FakeMachine(origin), head="f" * 40)
    assert result.output_state == "not_run" and "f" * 7 in result.reasons[0] and origin.head[:7] in result.reasons[0]
