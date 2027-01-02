import contextlib
import inspect
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

import nn
from nn.common.installation_settings__common import PRIVATE_PROJECTS_FOLDERS
from nn.common.project_settings__common import has_required_test, parse_merge_settings, parse_project_settings
from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test as node
from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test_run as run_node
from nn.design_to_main.merge.pull_request_merge.pull_request_merge_blockers__common import ALL_TESTS_CHECK
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_combined_test_fakes__common import (
    PYTEST,
    REPO,
    SETTINGS_FILE,
    TOKEN,
    FakeMachine,
    StandInMachine,
    git,
    needs_timeout,
    settings,
)
from nn.design_to_main.merge.short_way_check.short_way__common import SHORT_WAY_LABEL

AFFECTED = "uv run python -m nn.test_systems.affected_tests_run"
COULD_NOT_TELL = f"{AFFECTED} --fake-exit=2"
NN_REPO = Path(__file__).resolve().parents[6]
RUN_AGAIN = "un the merge again"  # in what most reasons of not_run say
NN_SETTINGS = json.loads((NN_REPO / SETTINGS_FILE).read_text(encoding="utf-8"))


def run(origin, machine, head=None):
    return node.run_pull_request_combined_test(REPO, 7, head or origin.head, "main", 200, TOKEN, runner=machine)


def read_git_login(cmd, options):
    """The password with which this git command would sign in to GitHub. The logins of whoever runs the tests don't count."""
    env = options["env"] | {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    git_options = cmd[: cmd.index("fetch" if "fetch" in cmd else "clone")]
    question = b"protocol=https\nhost=github.com\n\n"
    asked = subprocess.run([*git_options, "credential", "fill"], env=env, cwd=options.get("cwd"), input=question, check=True, capture_output=True)
    return dict(line.split("=", 1) for line in asked.stdout.decode().splitlines())["password"]


@pytest.mark.parametrize("in_group", [False, True])
def test_the_repos_own_commands_run_and_only_the_clone_and_the_fetch_from_github_get_the_token(origin, monkeypatch, in_group):
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        monkeypatch.setenv(name, "inherited")
    logins = []

    class AskedForALogin(FakeMachine):
        """GitHub asks for a login for a private repo, but the local origin doesn't."""

        def __call__(self, cmd, **options):
            if self.url in cmd or "fetch" in cmd:
                logins.append(read_git_login(cmd, options))
            return super().__call__(cmd, **options)

    machine = AskedForALogin(origin)
    if in_group:
        result = node.run_pull_request_group_combined_test(REPO, {7: origin.head}, "main", 200, TOKEN, runner=machine)
    else:
        result = run(origin, machine)
    assert (result.output_state, result.base_sha, result.reasons) == ("passed", origin.main, [])
    assert (machine.spec["sync"], machine.spec["commands"]) == ([["", "true"]], [["", PYTEST]])
    private = machine.spec["private_folders"]
    assert private == [str(folder) for folder in PRIVATE_PROJECTS_FOLDERS] and {"/etc/nn", "/var/lib/nn-merge-gate"} <= set(private)
    with_token = []
    for cmd, options in machine.calls:
        asks_github = machine.url in cmd or "fetch" in cmd
        env = dict(options["env"])
        if asks_github:
            with_token.append(env.pop("GH_TOKEN"))
        elsewhere = [*(str(text).encode() for text in (*cmd, *env.values())), options.get("input") or b""]
        assert not any(secret in text for secret in (TOKEN.encode(), b"inherited") for text in elsewhere), cmd
    assert with_token == logins == [TOKEN] * 2


def test_tests_that_could_not_run_are_not_reported_as_failed(origin):
    result = run(origin, FakeMachine(origin, returncode=1))
    assert result.output_state == "not_run" and "didn't run" in result.reasons[0] and "sudo: a password is required" in result.reasons[0]
    assert all(text in " ".join(result.reasons) for text in (RUN_AGAIN, "design_to_main_manager"))  # whom to tell if it happens again


def test_a_conflict_names_the_files_and_tells_the_author_to_merge_main(origin):
    (origin.folder / "from_pr.txt").write_text("not the PR's\n")
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "conflict")
    result = run(origin, FakeMachine(origin))
    assert result.output_state == "conflict" and "in from_pr.txt: merge origin/main into the branch" in result.reasons[0]


def test_nn_is_tested_with_the_commands_ci_runs():
    """A PR that weakens how NN is tested must change this test too, where its reviewers see it."""
    # A PR that changes CI holds the new ci.yml in the staging folder until pull_request_workflow_push moves it.
    staged = NN_REPO / ".github" / "workflows-staged" / "ci.yml"
    ci = (staged if staged.exists() else NN_REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    in_ci = []
    for text in re.split(r"^\s+- ", ci, flags=re.MULTILINE)[1:]:
        step = dict(re.findall(r"^\s*(if|run|working-directory): (.+)", text, re.MULTILINE))
        assert "if" not in step
        if "run" in step:
            in_ci.append([step.get("working-directory", ""), step["run"]])
    # The gate sets nn_gdocs up as well, and hides the tests' output.
    setup, tests = [["", "uv sync"], ["src/nn/tools/gdocs_tools/nn_gdocs", "uv sync --frozen"]], ["", f"{AFFECTED} --base HEAD^"]
    assert NN_SETTINGS["setup"] == setup
    assert NN_SETTINGS["tests"] == [["", f"{tests[1]} >/dev/null"]]
    assert sorted([setup[0], *NN_SETTINGS["checks"], tests]) == sorted(in_ci)
    assert NN_SETTINGS["required_test"] == AFFECTED
    assert (NN_SETTINGS["main_branch"], NN_SETTINGS["worktrees"]) == ("main", "../NN-worktrees")
    # What only NN has. A setting that is missing counts as false.
    assert all(NN_SETTINGS[name] is True for name in ("branch_owner_from_session_name", "pages_line", "trials"))
    # The gate tests a PR with main's reader. If a PR's new reader refused NN's file, it would block every later merge, its repair too.
    text = (NN_REPO / SETTINGS_FILE).read_text(encoding="utf-8")
    read = parse_project_settings(text)
    assert has_required_test(read.tests, read.required_test)
    # What a merge into NN needs besides claude's approval.
    for_merges = parse_merge_settings(text)
    assert (for_merges.main_branch, for_merges.reviewers, for_merges.github_checks) == ("main", ("claude", "codex_or_agy"), "required")


def test_the_check_for_the_short_way_runs_all_tests():
    """The merge program sees only that this check succeeded, not what it ran. Under another name, its skipped run would block every other PR."""
    # As for ci.yml, a PR that changes the workflow holds it in the staging folder until it is pushed.
    staged = NN_REPO / ".github" / "workflows-staged" / "all_tests.yml"
    workflow = (staged if staged.exists() else NN_REPO / ".github" / "workflows" / "all_tests.yml").read_text(encoding="utf-8")
    workflow = re.sub(r"(^|\s)#.*", "", workflow)
    before_jobs, jobs = re.split(r"^jobs:", workflow, flags=re.MULTILINE)
    [types] = re.findall(r"^  pull_request:\s+types:\s*((?:\[[^]]*\])|(?:\s+- \w+)+)", before_jobs, re.MULTILINE)
    assert {"labeled", "opened", "synchronize", "reopened"} <= set(re.findall(r"\w+", types))
    checks = {}
    for job_id, job in re.findall(r"^  ([\w-]+):[ ]*\n((?:(?:    .*)?\n)+)", jobs + "\n", re.MULTILINE):
        name = re.search(r"^    name: *(.+)", job, re.MULTILINE)
        checks[name[1].strip(" \"'") if name else job_id] = job
    job = checks[ALL_TESTS_CHECK]
    [condition] = re.findall(r"^    if: *(.+(?:\n      .+)*)", job, re.MULTILINE)
    assert f"'{SHORT_WAY_LABEL}'" in condition
    steps = re.split(r"^\s+- ", job, flags=re.MULTILINE)[1:]
    [tests] = [step for step in steps if "affected_tests_run" in step]
    assert re.findall(r"^\s*run: (.+?)\s*$", tests, re.MULTILINE) == [f"{AFFECTED} --base HEAD^ --then-others"]
    # Either of these would let the check succeed although the tests failed or didn't run.
    assert "continue-on-error" not in job and not re.search(r"^\s*if:", tests, re.MULTILINE)


def test_the_jail_hides_every_home_and_the_callers_environment(tmp_path):
    jail = run_node.build_jail_command(tmp_path, "", "true", [])
    assert ["--tmpfs", "/home"] == jail[jail.index("/home") - 1 : jail.index("/home") + 1]
    assert {"--clearenv", "--unshare-pid", "--die-with-parent"} <= set(jail)
    assert jail.index("/home") < jail.index("--bind")
    assert [jail[i + 1] for i, part in enumerate(jail) if part == "--bind"] == [str(tmp_path / "tree"), str(tmp_path / "home")]


def test_the_jail_hides_each_folder_with_private_projects_data_that_exists(tmp_path):
    """Two ordinary folders stand in for them, because most machines have none. bwrap fails on a folder that doesn't exist."""
    jail = run_node.build_jail_command(tmp_path, "", "true", ["/usr/share", "/no/such/folder", "/usr/lib"])
    hidden = [jail[i + 1] for i, part in enumerate(jail) if part == "--tmpfs"]
    assert {"/usr/share", "/usr/lib"} <= set(hidden) and "/no/such/folder" not in jail
    assert jail.index("/") < min(jail.index("/usr/share"), jail.index("/usr/lib"))  # what is mounted later lies on top


@needs_timeout
def test_every_command_runs_in_a_jail_without_the_folders_it_was_given(origin, tmp_path):
    class WithAnotherList(StandInMachine):
        def __call__(self, cmd, **options):
            if cmd[0] == "sudo":
                cmd = [*cmd[:-1], json.dumps(json.loads(cmd[-1]) | {"private_folders": ["/usr/share"]})]
            return super().__call__(cmd, **options)

    machine = WithAnotherList(origin, tmp_path)
    result = run_own(origin, tmp_path, [["", PYTEST]], machine=machine)
    assert result.output_state == "passed", result.reasons
    jails = [json.loads(line) for line in (machine.bin / "bwrap_arguments").read_text().splitlines()]
    assert [jail[-1] for jail in jails] == ["true", PYTEST]
    assert all(["--tmpfs", "/usr/share"] in [jail[i : i + 2] for i in range(len(jail))] for jail in jails)


def commit_settings(origin, text, branch="topic"):
    """Give the PR, or main, its own project_settings.json, or none if text is None, and return the PR's new head."""
    git(origin.folder, "switch", "--quiet", branch)
    if text is None:
        (origin.folder / SETTINGS_FILE).unlink()
    else:
        (origin.folder / SETTINGS_FILE).write_text(text)
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "--allow-empty", "-m", "change the settings")
    git(origin.folder, "switch", "--quiet", "topic")
    if branch == "main":
        # So that a later change of the PR's settings doesn't conflict with main's.
        git(origin.folder, "merge", "--quiet", "-m", "merge main", "main")
    head = git(origin.folder, "rev-parse", "HEAD")
    git(origin.folder, "update-ref", "refs/pull/7/head", head)
    git(origin.folder, "switch", "--quiet", "main")
    return head


def assert_blames_the_settings(result, *named):
    reasons = " ".join(result.reasons)
    assert result.output_state == "not_run", reasons
    assert all(text in reasons for text in (SETTINGS_FILE, *named)), reasons
    assert RUN_AGAIN not in reasons and "design_to_main_manager" not in reasons, reasons  # neither would help


@needs_timeout
@pytest.mark.parametrize(
    ("commands", "checks", "expected"),
    [
        ([["", PYTEST]], [], "passed"),
        ([["", "true"], ["", f"{PYTEST} -q src"]], [["", "true"]], "passed"),
        ([["", f"{PYTEST} --fake-exit=1"]], [], "failed"),
        ([["", f"{PYTEST} --fake-exit=2"]], [], "failed"),
        ([["", PYTEST], ["", f"{AFFECTED} --fake-exit=1"]], [], "failed"),
        ([["", PYTEST], ["", "exit 1"]], [], "failed"),
        ([["", PYTEST], ["", AFFECTED], ["", "exit 2"]], [], "failed"),
        ([["", PYTEST]], [["", "exit 1"]], "failed"),
        ([["", PYTEST], ["no-such-folder", "true"]], [], "failed"),
    ],
)
def test_the_prs_own_settings_decide_what_runs_and_every_command_counts(origin, tmp_path, commands, checks, expected):
    head = commit_settings(origin, settings(commands, checks=checks))
    result = run(origin, StandInMachine(origin, tmp_path), head=head)
    assert result.output_state == expected, result.reasons


@needs_timeout
@pytest.mark.parametrize("command", [f"{AFFECTED} --base HEAD^ --fake-exit=2 >/dev/null", f"{AFFECTED.replace('run', 'run --frozen', 1)} --fake-exit=2"])
@pytest.mark.parametrize(("other", "expected"), [("true", "not_run"), ("echo it broke; exit 1", "failed")])
def test_affected_tests_that_could_not_tell_give_not_run_unless_another_command_failed(origin, tmp_path, command, other, expected):
    result = run_own(origin, tmp_path, [["", PYTEST], ["", command], ["", other]])
    assert result.output_state == expected, result.reasons
    assert ("the-end-of-uv" if expected == "not_run" else "it broke") in " ".join(result.reasons).replace(other, "")


@needs_timeout
@pytest.mark.parametrize(
    ("tests", "expected"),
    [
        ([["", AFFECTED]], "passed"),
        ([["", f"{AFFECTED} --base HEAD^ >/dev/null"]], "passed"),
        ([["", "true"], ["", AFFECTED]], "passed"),
        ([["", "true"]], "not_run"),
        ([["", PYTEST]], "not_run"),
        ([["", f"echo {AFFECTED}"]], "not_run"),
        ([["", f"{AFFECTED}_not"]], "not_run"),
        ([["", AFFECTED.replace("run", "run --frozen", 1)]], "not_run"),
        ([["src", AFFECTED]], "not_run"),
    ],
)
def test_a_pr_cannot_drop_the_test_that_its_base_requires(origin, tmp_path, tests, expected):
    """Otherwise it would pass with no tests run. The PR asks for less in its own required_test, and has the test among its other commands."""
    commit_settings(origin, settings([["", AFFECTED]], required_test=AFFECTED), branch="main")
    elsewhere = [["", AFFECTED]]
    head = commit_settings(origin, settings(tests, setup=elsewhere, checks=elsewhere, required_test=tests[0][1]))
    result = run(origin, StandInMachine(origin, tmp_path), head=head)
    if expected == "passed":
        assert result.output_state == expected, result.reasons
    else:
        assert_blames_the_settings(result, AFFECTED)
        assert re.search(r"\bfix\b", " ".join(result.reasons), re.IGNORECASE)


@needs_timeout
def test_settings_that_are_missing_or_wrong_stop_the_test_and_the_reason_says_whose(origin, tmp_path):
    good, reasons = settings([["", PYTEST]], note="other names are ignored"), {}
    machine = StandInMachine(origin, tmp_path)
    for text, named in ((None, ()), ("{not json", ()), (settings([["", PYTEST]], checks=5), ("checks",))):
        for on_main, in_pr in ((good, text), (text, good)):
            commit_settings(origin, on_main, branch="main")
            result = run(origin, machine, head=commit_settings(origin, in_pr))
            assert_blames_the_settings(result, *named)
            reasons[in_pr == good] = " ".join(result.reasons).replace(origin.main, "")
        assert reasons[True] != reasons[False]
        commit_settings(origin, good, branch="main")
    result = run(origin, machine, head=commit_settings(origin, good))
    assert result.output_state == "passed", result.reasons


RULES, WORDS = "docs/the rules é.md", "docs/words.md"


def leave_out(name):
    return lambda its: its.pop(name)


def change(**settings):
    return lambda its: its.update(settings)


@pytest.mark.parametrize(
    ("change_settings", "deleted", "named"),
    [
        (leave_out("github_checks"), None, ["github_checks"]),
        (change(github_checks="optional"), None, ["github_checks"]),
        (change(reviewers=["codex"]), None, ["reviewers"]),
        (leave_out("manager"), None, ["manager"]),
        (change(main_branch="trunk"), None, ["main_branch"]),
        (change(review_rules=[RULES, "docs/no.md", "docs/neither.md"]), None, ["docs/no.md", "docs/neither.md"]),
        (change(review_brief_parts="docs/no.md"), None, ["docs/no.md"]),
        (change(), RULES, [RULES]),  # the PR deletes a file that the settings still name
        (change(), WORDS, [WORDS]),
        (change(review_rules=[RULES, "from_pr.txt", "from_main.txt"]), None, None),
        (change(review_rules=[]), RULES, None),
    ],
)
def test_a_pr_whose_settings_would_stop_every_later_review_or_merge_does_not_pass(origin, change_settings, deleted, named):
    """Reviews and merges read them on main, so not even the PR that repairs them could merge."""
    good = json.loads(settings([["", PYTEST]], review_rules=[RULES], review_brief_parts=WORDS))
    (origin.folder / "docs").mkdir()
    for name in (RULES, WORDS):
        (origin.folder / name).write_text("text\n")
    commit_settings(origin, json.dumps(good), branch="main")
    git(origin.folder, "switch", "--quiet", "topic")
    if deleted:
        (origin.folder / deleted).unlink()
    change_settings(good)
    result = run(origin, FakeMachine(origin), head=commit_settings(origin, json.dumps(good)))
    if named:
        assert_blames_the_settings(result, *named)
    else:
        assert result.output_state == "passed", result.reasons


def without_command(result, command):
    """The reasons without the command they quote, which may hold the text that a test looks for."""
    reasons = " ".join(result.reasons)
    assert command in reasons
    return reasons.replace(command, "")


def run_own(origin, tmp_path, commands, sync=(("", "true"),), limit_s=200, machine=None):
    """Test a PR whose own list has these commands, which really run."""
    head = commit_settings(origin, settings(commands, setup=sync))
    return node.run_pull_request_combined_test(REPO, 7, head, "main", limit_s, TOKEN, runner=machine or StandInMachine(origin, tmp_path))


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
        "changes": ["A", "from_pr.txt", "M", SETTINGS_FILE, "A", "second.txt", "D", "shared.txt"],
        "files": ["from_main.txt", "from_pr.txt", SETTINGS_FILE, "second.txt"],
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
    [command] = NN_SETTINGS["tests"]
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
        SETTINGS_FILE: settings([command], required_test=NN_SETTINGS["required_test"], test_selection=NN_SETTINGS["test_selection"]),
    }
    for path, text in files.items():
        (origin.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (origin.folder / path).write_text(text)
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "main gets the tests")
    machine = StandInMachine(origin, tmp_path)
    fakes = tmp_path / "fake-uv"
    (fakes / "pytest.py").write_text(FAKE_PYTEST)
    # Called as uv run python ARGUMENTS. With PYTEST_CURRENT_TEST, affected_tests_run doesn't wait for a merge that is testing meanwhile.
    (fakes / "uv").write_text(f'#!/bin/sh\nshift 2\nPYTEST_CURRENT_TEST=1 PYTHONPATH=src:{shlex.quote(str(fakes))} exec {shlex.quote(sys.executable)} "$@"\n')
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
# On a busy machine, even the quick commands can need more than that.
LONGER_LIMIT_S = 30


@needs_timeout
def test_a_sync_command_that_runs_out_of_time_does_not_blame_the_dependencies(origin, tmp_path):
    marker, sync = tmp_path / "the-test-ran", "echo still downloading; exec sleep 60"
    result = run_own(origin, tmp_path, [["", PYTEST], ["", f"touch {shlex.quote(str(marker))}"]], sync=[["", sync]], limit_s=SHORT_LIMIT_S)
    assert result.output_state == "not_run" and not marker.exists()
    said = without_command(result, sync)
    assert "into the PR's branch" not in said and "exited" not in said


@needs_timeout
@pytest.mark.parametrize(
    ("others", "expected", "named"),
    [
        (["true"], "not_run", ["test_systems_manager"]),  # whom to tell that the tests are too slow
        ([COULD_NOT_TELL], "not_run", ["the-end-of-uv"]),
        ([COULD_NOT_TELL, "echo it broke; exit 1"], "failed", [COULD_NOT_TELL, "the-end-of-uv", "echo it broke; exit 1"]),
    ],
)
def test_a_command_that_runs_out_of_time_hides_no_failure_and_is_none_itself(origin, tmp_path, others, expected, named):
    commands = [["", command] for command in (PYTEST, "exec sleep 60", *others)]
    for limit_s in (SHORT_LIMIT_S, LONGER_LIMIT_S):
        folder = tmp_path / str(limit_s)
        folder.mkdir()
        started = time.monotonic()
        result = run_own(origin, folder, commands, limit_s=limit_s)
        assert time.monotonic() - started < limit_s
        reasons = " ".join(result.reasons)
        if is_right := result.output_state == expected and all(text in reasons for text in ("exec sleep 60", *named)):
            break
    assert is_right, (result.output_state, result.reasons)
    if expected == "failed":
        assert "it broke" in without_command(result, "echo it broke; exit 1")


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


MEMORY = Path("/dev/shm")


def find_folders_in_memory(paths, tmp_path):
    """The folders right below /dev/shm that hold these paths, without the one of pytest, which can be there too."""
    return {MEMORY / path.relative_to(MEMORY).parts[0] for path in paths if path.is_relative_to(MEMORY) and path != MEMORY} - set(tmp_path.parents)


@needs_timeout
@pytest.mark.parametrize("has_memory", [True, False])
def test_a_run_leaves_nothing_behind_and_pushes_nothing(origin, tmp_path, monkeypatch, has_memory):
    if not has_memory:
        monkeypatch.setattr(node, "find_test_memory_folder", lambda *_args, **_options: None)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setenv("TMPDIR", str(temporary))
    monkeypatch.setattr(tempfile, "tempdir", None)
    seen = tmp_path / "seen"
    head = commit_settings(origin, settings([["", PYTEST], ["", f'printf "%s\\n" "$PWD" "$HOME" > {shlex.quote(str(seen))}; exit 1']]))
    refs = git(origin.folder, "for-each-ref")
    machine = StandInMachine(origin, tmp_path)
    assert run(origin, machine, head=head).output_state == "failed"
    assert git(origin.folder, "for-each-ref") == refs
    assert list(temporary.iterdir()) == [] and list(machine.home.iterdir()) == []
    its_folders = [Path(line) for line in seen.read_text().splitlines()]
    in_memory = find_folders_in_memory([*its_folders, *machine.paths], tmp_path)
    assert [folder for folder in in_memory if folder.exists()] == []
    if not has_memory:
        assert in_memory == set() and all(folder.is_relative_to(machine.home) for folder in its_folders)


@needs_timeout
@pytest.mark.parametrize("stopped", ["sync", "commands"])
def test_a_stop_ends_the_running_commands_and_deletes_their_folder(origin, tmp_path, stopped):
    machine = StandInMachine(origin, tmp_path)
    machine.stop_once_there = tmp_path / "pid-of-the-command"
    lists = {"sync": [["", "true"]], "commands": [["", PYTEST]]}
    pid_file = shlex.quote(str(machine.stop_once_there))
    seen = tmp_path / "seen"
    lists[stopped].append(["", f"pwd > {shlex.quote(str(seen))}; echo $$ > {pid_file}.new; mv {pid_file}.new {pid_file}; exec sleep 60"])
    run_own(origin, tmp_path, lists["commands"], sync=lists["sync"], machine=machine)
    assert time.monotonic() - machine.stopped_at < 10
    with pytest.raises(ProcessLookupError):
        os.kill(int(machine.stop_once_there.read_text()), 0)
    assert list(machine.home.iterdir()) == []
    assert not any(folder.exists() for folder in find_folders_in_memory([Path(seen.read_text().strip())], tmp_path))


# Stands in for sudo, which needs a moment to pass a SIGTERM on. After a SIGKILL, the commands would go on without it.
SLOW_SUDO = """
import signal, sys, time
from pathlib import Path
folder = Path(sys.argv[1])

def stop(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(1)
    (folder / "stop-passed-on").touch()
    sys.exit(1)

signal.signal(signal.SIGTERM, stop)
(folder / "sudo-started").touch()
time.sleep(60)
"""

# Runs the merge tool with its real combined test and the real runner: FOLDER ORIGIN HEAD MAIN. git runs only on ORIGIN, and sudo never.
STOPPABLE_MERGE = """
import functools, signal, sys
from types import SimpleNamespace
from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test, pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import REPO, GroupGh

folder, slow_sudo, origin, head, main = sys.argv[1:]

def runner(cmd, **options):
    if cmd[0] == "sudo":
        cmd = [sys.executable, "-c", slow_sudo, folder]
    else:
        assert cmd[0] == "git", cmd
        cmd = [origin if part == f"https://github.com/{REPO}.git" else part for part in cmd]
        assert not any("github.com" in part for part in cmd), cmd
    return pull_request_combined_test.run_and_end_gently(cmd, **options)

gh = GroupGh()
gh.put(7, head=head)
gh.responses[f"repos/{REPO}/git/ref/heads/main"] = {"object": {"sha": main}}
node.run_pull_request_combined_test = functools.partial(pull_request_combined_test.run_pull_request_combined_test, runner=runner)
signal.signal(signal.SIGTERM, node.stop_merge_on_sigterm)
sys.exit(node.run_pull_request_merge_cli([REPO, "7", "--app", "nn-merge"], gh=gh, mint_token=lambda *_: SimpleNamespace(token="t")))
"""


def test_a_stop_during_the_combined_test_gives_sudo_the_time_to_pass_it_on(origin, tmp_path):
    command = [sys.executable, "-c", STOPPABLE_MERGE, str(tmp_path), SLOW_SUDO, str(origin.folder), origin.head, origin.main]
    env = os.environ | {"HOME": str(tmp_path)}
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True, env=env) as merge:
        try:
            deadline = time.monotonic() + 15
            while not (tmp_path / "sudo-started").exists() and merge.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            merge.send_signal(signal.SIGTERM)
            stdout, stderr = merge.communicate(timeout=10)
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(merge.pid, signal.SIGKILL)
    assert (tmp_path / "sudo-started").exists(), (stdout, stderr)
    output = json.loads(stdout)
    assert (merge.returncode, output["output_state"], output["changed"]) == (2, "error", False), output
    assert (tmp_path / "stop-passed-on").exists()


def test_the_real_runner_gives_a_program_that_runs_out_of_time_the_time_to_end(tmp_path):
    options = {"env": dict(os.environ), "cwd": tmp_path, "input": b"", "capture_output": True, "check": False}
    with pytest.raises(subprocess.TimeoutExpired):
        node.run_and_end_gently([sys.executable, "-c", SLOW_SUDO, str(tmp_path)], timeout=1, **options)
    assert (tmp_path / "stop-passed-on").exists()
    # A test that used the default runner would start the real sudo, so this looks only at which one it is.
    for function in (node.run_pull_request_combined_test, node.run_pull_request_group_combined_test):
        assert inspect.signature(function).parameters["runner"].default is node.run_and_end_gently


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
