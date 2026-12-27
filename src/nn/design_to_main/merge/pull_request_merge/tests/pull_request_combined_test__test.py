import io
import json
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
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
        self.contents, self.runs = {}, 0  # of the files that the last test ran on, and how many tests ran

    def __call__(self, cmd, **options):
        self.envs.append(options["env"])
        if cmd[0] != "sudo":
            del options["check"]
            return subprocess.run([str(self.origin.folder) if part == self.url else part for part in cmd], check=False, **options)
        assert cmd[:5] == ["sudo", "-n", "-H", "-u", "nn-merge-test"]
        self.spec = json.loads(cmd[-1])
        with tarfile.open(fileobj=io.BytesIO(options["input"])) as archive:
            self.files = sorted(archive.getnames())
            self.contents = {member.name: archive.extractfile(member).read().decode() for member in archive if member.isfile()}
        self.runs += 1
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
    assert [command for condition, command in steps if condition != only_on_a_pr] == commands
    # On a pull request, one command runs the tests that the two pytest commands run elsewhere.
    pytests = [command for command in commands if "pytest" in command[1]]
    assert [command for condition, command in steps if condition == never_on_a_pr] == pytests
    first, last = commands.index(pytests[0]), commands.index(pytests[-1])
    affected = ["", "uv run python -m nn.test_systems.affected_tests_run --base HEAD^ --then-others"]
    assert [command for condition, command in steps if condition != never_on_a_pr] == [*commands[:first], affected, *commands[last + 1 :]]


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

# Fails if it isn't started at the top of the combined files, and exits with N for --fake-exit=N.
FAKE_UV = """#!/bin/sh
test -f from_pr.txt && test -f from_main.txt || exit 9
case "$*" in *--fake-exit=*) exit "${*##*--fake-exit=}";; esac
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


PYTEST = "uv run pytest"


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
def test_a_failure_names_the_base_the_command_its_exit_code_the_failed_tests_and_the_end_of_its_output(origin, tmp_path):
    # The names come before the long part, so they must be read from the whole output, not only from its end.
    script = "echo the-start; echo FAILED src/a__test.py::test_b - boom; echo ERROR src/c__test.py; seq 2000; echo the-end; exit 3"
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


def add_pr(origin, number, files, start="main"):
    """Open PR number on a branch cut from start, with these files, and return its head."""
    git(origin.folder, "switch", "--quiet", "-c", f"pr-{number}", start)
    for name, text in files.items():
        (origin.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (origin.folder / name).write_text(text)
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", f"pr {number}")
    head = git(origin.folder, "rev-parse", "HEAD")
    git(origin.folder, "update-ref", f"refs/pull/{number}/head", head)
    git(origin.folder, "switch", "--quiet", "main")
    return head


def run_group(machine, heads, limit_s=200):
    return node.run_pull_request_group_combined_test(REPO, heads, "main", limit_s, runner=machine)


def test_a_group_is_tested_once_with_the_files_of_all_its_prs_and_main(origin):
    """The list of commands comes from the files of all of them together too."""
    own = {"sync": [["", "uv sync"]], "commands": [["", "uv run pytest --a-new-option"]]}
    heads = {7: origin.head, 9: add_pr(origin, 9, {"nine.txt": "9\n"}), 8: add_pr(origin, 8, {COMMANDS_IN_REPO: json.dumps({REPO: own})})}
    machine = FakeMachine(origin)
    result = run_group(machine, heads)
    assert (result.output_state, result.base_sha, result.reasons) == ("passed", origin.main, [])
    assert {"from_main.txt", "from_pr.txt", "nine.txt", "shared.txt", COMMANDS_IN_REPO} <= set(machine.files)
    assert machine.runs == 1 and {key: machine.spec[key] for key in own} == own


def test_two_prs_that_pass_alone_but_conflict_with_each_other_are_a_conflict(origin):
    eight = add_pr(origin, 8, {"from_pr.txt": "another PR's\n"})
    for number, head in ((7, origin.head), (8, eight)):
        assert run_group(FakeMachine(origin), {number: head}).output_state == "passed"
    machine = FakeMachine(origin)
    result = run_group(machine, {7: origin.head, 8: eight})
    assert result.output_state == "conflict" and "from_pr.txt" in " ".join(result.reasons) and machine.runs == 0


@pytest.mark.parametrize("cut_from", ["the other PR", "a commit they share"])
def test_commits_that_two_prs_share_do_not_conflict(origin, cut_from):
    first = origin.head
    if cut_from == "a commit they share":
        first = add_pr(origin, 6, {"six.txt": "6\n"}, start=origin.head)
    second = add_pr(origin, 8, {"eight.txt": "8\n"}, start=origin.head)
    machine = FakeMachine(origin)
    result = run_group(machine, {6: first, 8: second} if cut_from == "a commit they share" else {7: first, 8: second})
    assert result.output_state == "passed", result.reasons
    assert machine.contents["from_pr.txt"] == "pr\n" and machine.contents["eight.txt"] == "8\n" and "from_main.txt" in machine.files


def test_a_group_is_combined_by_squash_merges_and_not_by_history(origin):
    """GitHub would refuse the second PR: after the first one's squash merge, both have added the same file, differently."""
    second = add_pr(origin, 8, {"from_pr.txt": "pr, then changed\n"}, start=origin.head)
    result = run_group(FakeMachine(origin), {7: origin.head, 8: second})
    assert result.output_state == "conflict" and "from_pr.txt" in " ".join(result.reasons)


@needs_timeout
def test_prs_that_pass_alone_but_fail_together_fail_as_a_group(origin, tmp_path):
    together = "if test -f from_pr.txt && test -f eight.txt; then exit 3; fi"
    (origin.folder / COMMANDS_IN_REPO).parent.mkdir(parents=True)
    (origin.folder / COMMANDS_IN_REPO).write_text(entry([["", "true"], ["", PYTEST], ["", together]]))
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "list")
    eight = add_pr(origin, 8, {"eight.txt": "8\n"})
    refs, machine = git(origin.folder, "for-each-ref"), StandInMachine(origin, tmp_path)
    (tmp_path / "fake-uv" / "uv").write_text("#!/bin/sh\n")  # PR 8 alone lacks the file that the usual one looks for
    for heads, expected in (({7: origin.head}, "passed"), ({8: eight}, "passed"), ({7: origin.head, 8: eight}, "failed")):
        assert run_group(machine, heads).output_state == expected
    assert git(origin.folder, "for-each-ref") == refs


def test_a_group_with_a_head_that_github_does_not_serve_yet_does_not_run(origin):
    eight = add_pr(origin, 8, {"eight.txt": "8\n"})
    machine = FakeMachine(origin)
    result = run_group(machine, {7: origin.head, 8: "f" * 40})
    assert result.output_state == "not_run" and "f" * 7 in result.reasons[0] and eight[:7] in result.reasons[0] and machine.runs == 0
