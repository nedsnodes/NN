"""Sections 1 and 4 of git_and_github__contract: real git in scratch repos, and stand-ins for gh and uv that record their calls."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import ClassVar

import pytest

from nn.design_to_main.git_and_github.task_to_pull_request.task_to_pull_request import run_task_to_pull_request_cli
from nn.design_to_main.git_and_github.tests.missing_message__common import assert_no_message_missing
from nn.design_to_main.git_and_github.tests.scratch_repo_copy__common import copy_scratch_repos

ME = "tools_manager"
MODULE = "nn.design_to_main.git_and_github.task_to_pull_request"
SCRIPT = Path(__file__).parents[1] / "task_to_pull_request.py"
SESSION_NAME = "NN_AGENT_NAME"
URL = "https://github.com/nedsnodes/NN/pull/7"

LIST_ALL = ["gh", "pr", "list", "--limit", "100", "--json", "number,title,headRefName"]
LOGIN = ["gh", "api", "user", "--jq", ".login"]
APP = ["gh", "api", "installation/repositories", "--jq", ".total_count"]
LIST_MINE = ["gh", "pr", "list", "--head"]
CREATE = ["gh", "pr", "create"]
SETUP = ["bash", "-c"]


class Machine:
    """GitHub's repo, the shared checkout, ME's worktree on a detached HEAD, and a clone through which others push."""

    main, checkout, worktrees, folder = "main", "NN", "NN-worktrees", ME
    settings: ClassVar = {
        "main_branch": "main",
        "worktrees": "../NN-worktrees",
        "setup": [["", "uv sync"], ["tool", "uv sync --frozen"]],
        "checks": [],
        "tests": [["", "true"]],
        "required_test": "true",
        "test_selection": "all",
        "branch_owner_from_session_name": True,
        "pages_line": True,
        "trials": True,
    }

    def __init__(self, home: Path, monkeypatch, capsys):
        for key in [key for key in os.environ if key.startswith("GIT_") and key != "GIT_CONFIG_SYSTEM"]:
            monkeypatch.delenv(key)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
        (home / "gitconfig").write_text("[user]\n\tname = nn-claude\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = " + self.main + "\n")
        self.home, self.capsys = home, capsys
        self.nn, self.worktree, self.others, self.origin = home / self.checkout, home / self.worktrees / self.folder, home / "others", home / "origin.git"
        self.login, self.open_prs, self.calls, self.setups, self.failures, self.environment = "nn-claude", [], [], [], {}, {}
        self.body = home / "body.md"
        self.body.write_text("why\n\nPages: none, because no page names this command\n")

    def build(self) -> None:
        self.git(self.home, "init", "-q", "--template=", "--bare", str(self.origin))
        self.git(self.home, "clone", "-q", "--template=", str(self.origin), str(self.nn))
        (self.nn / "tool").mkdir()
        (self.nn / "tool/g").write_text("0\n")
        (self.nn / "project_settings.json").write_text(json.dumps(self.settings))
        self.git(self.nn, "add", ".")
        self.commit(self.nn, "f", "0")
        self.git(self.nn, "push", "-q", "-u", "origin", self.main)
        self.git(self.home, "clone", "-q", "--template=", str(self.origin), str(self.others))
        self.add_worktree(self.worktree)

    def git(self, cwd: Path, *arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()

    def add_worktree(self, path: Path) -> Path:
        self.git(self.nn, "worktree", "add", "-q", "--detach", str(path))
        return path

    def commit(self, cwd: Path, name: str, text: str) -> str:
        (cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (cwd / name).write_text(text + "\n")
        self.git(cwd, "add", name)
        self.git(cwd, "commit", "-qm", text)
        return self.git(cwd, "rev-parse", "HEAD")

    def push_to_main(self, name: str, text: str) -> str:
        """Someone else changes main on GitHub. Nothing on this machine has fetched it."""
        self.git(self.others, "switch", "-q", self.main)
        commit = self.commit(self.others, name, text)
        self.git(self.others, "push", "-q", "origin", self.main)
        return commit

    def run(self, command, **options):
        """What the tool calls in place of subprocess.run."""
        failure = next((failure for start, failure in self.failures.items() if tuple(command[: len(start)]) == start), None)
        if command[0] != "git" or failure:
            self.calls.append(list(command))
        if command[0] == "bash":
            self.setups.append((command[-1], Path(options["cwd"]), options["env"]))
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return subprocess.CompletedProcess(command, 1, "", failure)
        if command[0] == "git":
            return subprocess.run(command, **options)  # noqa: PLW1510 - the tool passes check
        answers = {
            tuple(LIST_ALL): json.dumps([{"number": 1, "title": "x", "headRefName": "a/b"}]),
            tuple(LOGIN): self.login,
            tuple(APP): "3",
            tuple(LIST_MINE): json.dumps(self.open_prs),
            tuple(CREATE): f"Creating a pull request\n{URL}",
            tuple(SETUP): "",
        }
        return subprocess.CompletedProcess(command, 0, next(answer for start, answer in answers.items() if tuple(command[: len(start)]) == start), "")

    def fail(self, start: list[str], failure: str | Exception = "boom") -> None:
        self.failures = {tuple(start): failure}

    def tool(self, *arguments: str, cwd: Path | None = None, agent: str | None = ME) -> tuple[int, dict]:
        self.calls.clear()
        self.setups.clear()
        self.capsys.readouterr()
        environment = self.environment | ({SESSION_NAME: agent} if agent is not None else {})
        code = run_task_to_pull_request_cli(list(arguments), cwd or self.worktree, self.home, environment, self.run)
        printed = self.capsys.readouterr()
        assert_no_message_missing(printed.out + printed.err)
        result = json.loads(printed.out)
        assert result["dry_run"] is ("--dry-run" in arguments)
        assert "Traceback" not in printed.err
        if code:
            assert result["reasons"] and all(isinstance(reason, str) for reason in result["reasons"]) and printed.err
        return code, result

    def open(self, *more: str, **options) -> tuple[int, dict]:
        return self.tool("open", "--title", "T", "--body-file", str(self.body), *more, **options)

    def called(self, start: list[str]) -> list[list[str]]:
        return [call for call in self.calls if call[: len(start)] == start]

    def branch(self) -> str:
        return self.git(self.worktree, "branch", "--show-current")

    def state(self) -> tuple:
        """What a blocked or dry run must leave alone: the checkouts and the branches, here and on GitHub."""
        checkouts = [
            [self.git(path, *command) for command in (["rev-parse", "HEAD"], ["branch", "--show-current"], ["status", "--porcelain"])]
            for path in (self.nn, self.worktree)
        ]
        return checkouts, self.git(self.nn, "for-each-ref", "refs/heads"), self.github()

    def github(self) -> dict[str, str]:
        """The branches on GitHub, with their commits."""
        return dict(line.split() for line in self.git(self.origin, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").splitlines())


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """Where the first test that needs a machine builds the one that every test gets a copy of."""
    return tmp_path_factory.mktemp("built")


@pytest.fixture
def machine(tmp_path, built, monkeypatch, capsys) -> Machine:
    if not any(built.iterdir()):
        Machine(built, monkeypatch, capsys).build()
    copy_scratch_repos(built, tmp_path)
    return Machine(tmp_path, monkeypatch, capsys)


@pytest.fixture
def started(machine) -> Machine:
    """ME is on ME/fix, with one commit that isn't pushed."""
    assert machine.tool("start", "fix")[0] == 0
    machine.commit(machine.worktree, "mine", "mine")
    return machine


def assert_blocked(machine: Machine, *arguments: str, **options) -> None:
    """The call is blocked and changes nothing, and a dry run says the same."""
    before = machine.state()
    for more in ((), ("--dry-run",)):
        code, result = machine.tool(*arguments, *more, **options)
        assert (code, result["output_state"], result["changed"]) == (1, "blocked", False)
        assert machine.state() == before and not machine.called(CREATE) and not machine.called(SETUP)


def assert_open_blocked(machine: Machine, *more: str, **options) -> None:
    assert_blocked(machine, "open", "--title", "T", "--body-file", str(machine.body), *more, **options)


def assert_error(outcome: tuple[int, dict]) -> None:
    code, result = outcome
    assert (code, result["output_state"]) == (2, "error") and "changed" not in result


# Where it runs, and as whom


@pytest.mark.parametrize("command", ["start", "open"])
def test_it_runs_only_in_the_agents_own_worktree(started, command):
    def check(cwd: Path, agent: str | None = ME) -> None:
        if command == "start":
            assert_blocked(started, "start", "next", cwd=cwd, agent=agent)
        else:
            assert_open_blocked(started, cwd=cwd, agent=agent)

    check(started.nn)
    check(started.worktree, agent="pinfo_manager")
    check(started.worktree, agent=f"{ME}_2")
    check(started.add_worktree(started.home / "NN-worktrees" / f"{ME}_2"))
    check(started.add_worktree(started.home / "scratch"))
    check(started.add_worktree(started.home / "NN-worktrees/group" / ME))
    code, result = started.tool("start", "next", cwd=started.home) if command == "start" else started.open(cwd=started.home)
    assert (code, result["output_state"]) == (2, "error")


@pytest.mark.parametrize(
    ("folder", "agent", "branch"),
    [
        (ME, ME, f"{ME}/fix"),
        (ME, "tools-manager", "tools-manager/fix"),
        (ME, None, f"{ME}/fix"),
        (ME, "", f"{ME}/fix"),
        (f"{ME}-side", ME, f"{ME}/fix"),
        (f"{ME}-side", None, f"{ME}-side/fix"),
    ],
)
def test_the_branch_is_named_after_the_session_or_else_the_folder(machine, folder, agent, branch):
    worktree = machine.home / "NN-worktrees" / folder
    if folder != ME:
        machine.add_worktree(worktree)
    (worktree / "sub").mkdir()
    code, result = machine.tool("start", "fix", cwd=worktree / "sub", agent=agent)
    assert (code, result["branch"], machine.git(worktree, "branch", "--show-current")) == (0, branch, branch)
    machine.commit(worktree, "mine", "mine")
    assert machine.open(cwd=worktree, agent=agent)[1]["branch"] == branch


def test_open_takes_the_agents_name_exactly_as_it_is_spelled(started):
    assert_open_blocked(started, agent="tools-manager")


# start


def test_start_makes_the_branch_from_the_newest_main_and_sets_it_up_without_nns_python(machine, monkeypatch):
    newest = machine.push_to_main("new", "new")
    machine.environment = {"VIRTUAL_ENV": "/nn/.venv", "PATH": f"/nn/.venv/bin:{os.environ['PATH']}"}
    for name, value in machine.environment.items():
        monkeypatch.setenv(name, value)
    code, result = machine.tool("start", "fix")
    assert (code, result["output_state"], result["changed"], result["branch"], result["warnings"]) == (0, "started", True, f"{ME}/fix", [])
    assert result["open_pull_requests"] == [{"number": 1, "title": "x", "headRefName": "a/b"}]
    assert (machine.branch(), machine.git(machine.worktree, "rev-parse", "HEAD")) == (f"{ME}/fix", newest)
    assert machine.calls.count(LIST_ALL) == 1
    assert [(command, cwd.resolve()) for command, cwd, _ in machine.setups] == [
        ("uv sync", machine.worktree.resolve()),
        ("uv sync --frozen", (machine.worktree / "tool").resolve()),
    ]
    for _, _, environment in machine.setups:
        assert "VIRTUAL_ENV" not in environment and "/nn/.venv/bin" not in environment["PATH"].split(":") and environment["PATH"]


def test_a_plain_push_after_start_cannot_reach_main(machine):
    machine.tool("start", "fix")
    main = machine.github()["main"]
    assert not machine.git(machine.worktree, "for-each-ref", "--format=%(upstream)", f"refs/heads/{ME}/fix")
    machine.commit(machine.worktree, "mine", "mine")
    subprocess.run(["git", "push"], cwd=machine.worktree, capture_output=True, check=False)
    assert machine.github()["main"] == main


def test_start_on_the_tasks_own_branch_only_syncs(started):
    (started.worktree / "f").write_text("edited\n")
    (started.worktree / "untracked").write_text("x\n")
    before = started.state()
    code, result = started.tool("start", "fix")
    assert (code, result["output_state"], result["changed"], result["branch"]) == (0, "started", False, f"{ME}/fix")
    assert started.state() == before and started.called(SETUP) and result["open_pull_requests"]


@pytest.mark.parametrize("task", ["Fix", "a/b", "a b", "_x", "x.y", "é", "", "fix\n"])
def test_start_refuses_a_name_that_is_not_valid(machine, task):
    assert_blocked(machine, "start", task)


@pytest.mark.parametrize("task", ["1", "x", "9-fix_a"])
def test_start_takes_every_valid_name(machine, task):
    assert machine.tool("start", task)[1]["branch"] == f"{ME}/{task}"


def test_start_refuses_a_branch_that_exists_here(started):
    started.git(started.worktree, "switch", "-qc", f"{ME}/other")
    assert_blocked(started, "start", "fix")


def test_start_refuses_a_branch_that_exists_only_on_github_until_it_is_deleted_there(machine):
    machine.git(machine.others, "push", "-q", "origin", f"main:refs/heads/{ME}/fix")
    assert_blocked(machine, "start", "fix")
    machine.git(machine.others, "push", "-q", "origin", "--delete", f"{ME}/fix")
    assert machine.tool("start", "fix")[0] == 0


@pytest.mark.parametrize("file", ["f", "untracked"])
def test_start_refuses_to_leave_a_branch_with_uncommitted_files(started, file):
    (started.worktree / file).write_text("edited\n")
    assert_blocked(started, "start", "next")
    assert (started.worktree / file).read_text() == "edited\n"


def test_start_from_another_branch_with_everything_committed(started):
    assert started.tool("start", "next")[0] == 0
    assert started.branch() == f"{ME}/next" and not (started.worktree / "mine").exists()


def test_start_on_a_detached_head_refuses_only_commits_that_no_branch_has(started):
    started.git(started.worktree, "switch", "-q", "--detach")
    assert started.tool("start", "on-a-branch-here")[0] == 0
    started.git(started.worktree, "switch", "-q", "--detach")
    commit = started.commit(started.worktree, "loose", "loose")
    assert_blocked(started, "start", "next")
    started.git(started.worktree, "push", "-q", "origin", f"{commit}:refs/heads/on-github")
    assert started.tool("start", "next")[0] == 0


def test_start_on_a_detached_head_brings_uncommitted_and_untracked_files_along(machine):
    machine.push_to_main("new", "new")
    (machine.worktree / "f").write_text("edited\n")
    (machine.worktree / "untracked").write_text("x\n")
    assert machine.tool("start", "fix")[0] == 0
    assert (machine.worktree / "f").read_text() == "edited\n" and (machine.worktree / "untracked").exists() and (machine.worktree / "new").exists()


def test_start_is_an_error_when_uncommitted_changes_cannot_come_along(machine):
    machine.push_to_main("f", "theirs")
    (machine.worktree / "f").write_text("mine\n")
    before = machine.state()
    assert_error(machine.tool("start", "fix"))
    assert machine.state() == before and (machine.worktree / "f").read_text() == "mine\n"


def test_the_first_setup_command_that_fails_is_an_error_and_start_again_runs_them_all(machine):
    machine.fail(SETUP)
    outcome = machine.tool("start", "fix")
    assert_error(outcome)
    assert len(machine.called(SETUP)) == 1
    assert machine.branch() == f"{ME}/fix" and "boom" in " ".join(outcome[1]["reasons"])
    machine.failures = {}
    code, result = machine.tool("start", "fix")
    assert (code, result["output_state"], result["changed"]) == (0, "started", False) and len(machine.called(SETUP)) == 2


def test_start_makes_no_branch_when_the_open_pull_requests_cannot_be_read(machine):
    before = machine.state()
    machine.fail(["gh", "pr", "list"])
    assert_error(machine.tool("start", "fix"))
    assert machine.state() == before


def test_a_dry_run_of_start_changes_nothing(machine):
    before = machine.state()
    code, result = machine.tool("start", "fix", "--dry-run")
    assert (code, result["output_state"], result["changed"], result["branch"]) == (0, "started", True, f"{ME}/fix")
    assert result["planned_actions"] and result["open_pull_requests"]
    assert machine.state() == before and not machine.called(SETUP)


def test_a_dry_run_on_the_tasks_own_branch_would_change_nothing(started):
    code, result = started.tool("start", "fix", "--dry-run")
    assert (code, result["output_state"], result["changed"]) == (0, "started", False) and not started.called(SETUP)


@pytest.mark.parametrize("fault", ["off main", "changed file"])
def test_start_warns_about_the_shared_checkout_and_never_repairs_it(machine, fault):
    if fault == "off main":
        machine.git(machine.nn, "switch", "-qc", "stray")
    else:
        (machine.nn / "f").write_text("edited\n")
    before = machine.git(machine.nn, "status", "--porcelain", "--branch")
    code, result = machine.tool("start", "fix")
    assert code == 0 and result["warnings"]
    assert machine.git(machine.nn, "status", "--porcelain", "--branch") == before


# open


def test_open_pushes_the_branch_and_opens_its_pull_request(started):
    before = started.github()
    code, result = started.open()
    head = started.git(started.worktree, "rev-parse", "HEAD")
    assert (code, result["output_state"], result["changed"], result["pushed"]) == (0, "opened", True, True)
    assert (result["branch"], result["head"], result["url"], result["warnings"]) == (f"{ME}/fix", head, URL, []) and "merge skill" in result["next"]
    assert "manager" not in result["next"]
    assert started.github() == before | {f"{ME}/fix": head}
    assert started.called(CREATE) == [[*CREATE, "--head", f"{ME}/fix", "--base", "main", "--title", "T", "--body-file", str(started.body)]]
    assert started.git(started.worktree, "rev-parse", "--abbrev-ref", "@{upstream}") == f"origin/{ME}/fix"


def test_open_as_a_draft_into_another_branch(started):
    started.open()
    started.git(started.worktree, "switch", "-qc", f"{ME}/child/of-fix")
    started.commit(started.worktree, "more", "more")
    assert started.open("--draft", "--base", f"{ME}/fix")[0] == 0
    [create] = started.called(CREATE)
    assert create[create.index("--base") + 1] == f"{ME}/fix" and create[create.index("--head") + 1] == f"{ME}/child/of-fix"
    assert "--draft" in create


@pytest.mark.parametrize("new_commit", [True, False])
def test_open_with_an_open_pull_request_only_pushes_new_commits(started, new_commit):
    started.open()
    started.open_prs = [{"number": 7, "url": URL}]
    if new_commit:
        started.commit(started.worktree, "mine", "more")
    dry = started.open("--draft", "--dry-run")[1]
    assert (dry["changed"], dry["pushed"], dry["url"]) == (new_commit, False, URL)
    code, result = started.open("--draft")
    assert (code, result["output_state"], result["changed"], result["pushed"], result["url"]) == (0, "opened", new_commit, new_commit, URL)
    assert "draft" in " ".join(result["warnings"])
    assert started.github()[f"{ME}/fix"] == started.git(started.worktree, "rev-parse", "HEAD")
    assert all(call == LOGIN or call[:3] == LIST_MINE[:3] for call in started.calls)  # nothing changes the pull request


def test_open_checks_against_base_even_if_the_open_pull_request_has_another(started):
    started.open()
    started.open_prs = [{"number": 7, "url": URL}]
    assert_open_blocked(started, "--base", "missing")


def test_open_sets_the_upstream_of_a_branch_that_is_already_pushed(started):
    started.git(started.worktree, "push", "-q", "origin", "HEAD")
    started.open_prs = [{"number": 7, "url": URL}]
    assert started.open()[1]["changed"] is False
    assert started.git(started.worktree, "rev-parse", "--abbrev-ref", "@{upstream}") == f"origin/{ME}/fix"


def test_a_dry_run_of_open_changes_nothing(started):
    before = started.state()
    code, result = started.open("--dry-run")
    assert (code, result["output_state"], result["changed"], result["pushed"], result["url"]) == (0, "opened", True, False, None)
    assert result["planned_actions"] and result["branch"] == f"{ME}/fix" and result["head"] == started.git(started.worktree, "rev-parse", "HEAD")
    assert started.state() == before and not started.called(CREATE)


@pytest.mark.parametrize("branch", [None, "main-copy", "pinfo_manager/x", f"{ME}_2/x"])
def test_open_is_blocked_off_the_agents_own_branches(started, branch):
    started.git(started.worktree, "switch", "-q", *(["-c", branch] if branch else ["--detach"]))
    assert_open_blocked(started)


@pytest.mark.parametrize("file", ["f", "untracked", "body.md"])
def test_open_is_blocked_by_uncommitted_and_untracked_files(started, file):
    (started.worktree / file).write_text("x\n")
    if file == "body.md":
        started.body = started.worktree / file
    assert_open_blocked(started)


def test_open_is_blocked_under_another_account(started):
    started.login = "someone-else"
    assert_open_blocked(started)


def test_open_as_a_github_app_only_needs_a_gh_that_works(started):
    started.environment = {"NN_GITHUB_APP": "nn-tools-manager"}
    started.fail(APP)
    assert_error(started.open())
    started.fail(LOGIN)  # GitHub refuses this call to an App
    assert started.open()[0] == 0 and APP in started.calls


def test_an_empty_github_app_variable_counts_as_not_set(started):
    started.environment = {"NN_GITHUB_APP": ""}
    started.login = "someone-else"
    assert_open_blocked(started)


def test_open_is_blocked_when_github_has_no_such_base(started):
    started.git(started.nn, "branch", "only-here")
    assert_open_blocked(started, "--base", "only-here")


def test_open_is_blocked_without_a_commit_that_the_base_lacks(machine):
    machine.tool("start", "fix")
    assert_open_blocked(machine)
    assert_open_blocked(machine, "--draft")


def test_open_takes_a_branch_with_only_an_empty_commit_as_a_draft(machine):
    machine.tool("start", "fix")
    machine.git(machine.worktree, "commit", "-q", "--allow-empty", "-m", "start")
    assert_open_blocked(machine)
    assert machine.open("--draft", "--dry-run")[1]["output_state"] == "opened"
    code, result = machine.open("--draft")
    assert (code, result["output_state"], result["pushed"], result["url"]) == (0, "opened", True, URL)
    assert machine.github()[f"{ME}/fix"] == machine.git(machine.worktree, "rev-parse", "HEAD")
    [create] = machine.called(CREATE)
    assert "--draft" in create


def test_open_is_blocked_by_a_conflict_with_githubs_newest_base(started):
    started.push_to_main("mine", "theirs")
    assert_open_blocked(started)


def test_open_is_blocked_when_the_base_already_has_every_change(started):
    started.push_to_main("other", "other")
    started.push_to_main("mine", "mine")  # as a squash merge does
    assert_open_blocked(started)


def test_open_is_blocked_after_an_amend_of_a_pushed_commit(started):
    started.open()
    started.git(started.worktree, "commit", "-q", "--amend", "-m", "again")
    assert_open_blocked(started)


def test_open_is_blocked_when_someone_else_pushed_to_the_branch(started):
    started.open()
    started.git(started.others, "fetch", "-q")
    started.git(started.others, "switch", "-q", f"{ME}/fix")
    started.commit(started.others, "theirs", "theirs")
    started.git(started.others, "push", "-q")
    assert_open_blocked(started)


def test_open_again_after_a_failed_create_opens_one_pull_request_without_a_second_push(started):
    started.fail(CREATE)
    assert_error(started.open())
    head = started.git(started.worktree, "rev-parse", "HEAD")
    assert started.github()[f"{ME}/fix"] == head
    started.failures = {}
    code, result = started.open()
    assert (code, result["output_state"], result["changed"], result["pushed"], result["url"]) == (0, "opened", True, False, URL)
    assert len(started.called(CREATE)) == 1


# The Pages line


@pytest.mark.parametrize(
    "description",
    [
        "Pages: merge__HLD, git-and-github",
        "why\n\nPages: none, because no page names this command\n\nmore",
        "- pages: merge__HLD",
        "  * **Pages:** merge__HLD",
        "## PAGES: none: only a comment moved",
    ],
)
def test_open_takes_each_form_of_the_pages_line(started, description):
    started.body.write_text(description + "\n")
    assert started.open("--dry-run")[1]["output_state"] == "opened"
    code, result = started.open()
    assert (code, result["output_state"], result["changed"], result["warnings"]) == (0, "opened", True, [])


@pytest.mark.parametrize(
    "description",
    [
        "",
        "why",
        "Pages:\nmerge__HLD",
        "**Pages:** ",
        "Pages: none\nbecause no page names this command",
        "- **Pages:** None.",
        "I corrected these Pages: merge__HLD",
        "No Git & GitHub doc changes: only a comment moved.",
    ],
)
def test_open_is_blocked_without_a_pages_line_unless_it_is_a_draft_or_already_open(started, description):
    started.body.write_text(description + "\n")
    assert_open_blocked(started)
    code, result = started.open("--draft")
    assert (code, result["output_state"], result["warnings"]) == (0, "opened", [])
    started.open_prs = [{"number": 7, "url": URL}]
    started.commit(started.worktree, "mine", "more")
    code, result = started.open()
    assert (code, result["output_state"], result["pushed"]) == (0, "opened", True)
    assert "Pages:" not in json.dumps(result)


# Projects other than NN


class Project(Machine):
    """A project whose settings name its own main branch and worktrees folder, and none of the three settings that NN has on."""

    main, checkout, worktrees, folder = "trunk", "project", "project-worktrees", "screen_2"
    settings: ClassVar = {name: value for name, value in Machine.settings.items() if value is not True} | {
        "main_branch": "trunk",
        "worktrees": "../project-worktrees",
    }


@pytest.fixture(scope="module")
def built_project(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("built_project")


@pytest.fixture
def project(tmp_path, built_project, monkeypatch, capsys) -> Project:
    if not any(built_project.iterdir()):
        Project(built_project, monkeypatch, capsys).build()
    copy_scratch_repos(built_project, tmp_path)
    return Project(tmp_path, monkeypatch, capsys)


def test_a_project_has_its_own_main_branch_and_the_folder_as_owner_and_no_pages_line_or_trial(project):
    project.git(project.nn, "switch", "-qc", "stray")  # only NN's shared checkout brings a warning
    project.environment = {"CLAUDE_CODE_SESSION_ID": "s1"}  # in NN, a trial without its settings would bring a warning
    newest = project.push_to_main("new", "new")
    code, started = project.tool("start", "fix")
    assert (code, started["output_state"], started["branch"], started["warnings"]) == (0, "started", "screen_2/fix", [])
    assert project.git(project.worktree, "rev-parse", "HEAD") == newest and len(project.setups) == 2
    project.commit(project.worktree, "mine", "mine")
    project.body.write_text("why\n")
    code, opened = project.open()
    assert (code, opened["output_state"], opened["warnings"]) == (0, "opened", [])
    assert "manager" in opened["next"]  # NN's merge skill works only for NN
    [create] = project.called(CREATE)
    assert create[create.index("--base") + 1] == "trunk" and create[create.index("--head") + 1] == "screen_2/fix"
    assert not {"before_review", "simplify_before_review"} & (started.keys() | opened.keys()) and not (project.home / ".local").exists()


def test_a_project_is_worked_on_only_in_its_own_worktrees_folder(project):
    for cwd in (project.nn, project.add_worktree(project.home / "scratch"), project.add_worktree(project.home / "NN-worktrees" / ME)):
        assert_blocked(project, "start", "fix", cwd=cwd)
        assert_open_blocked(project, cwd=cwd)


def test_start_runs_the_setup_of_the_new_branch(project):
    project.push_to_main("project_settings.json", json.dumps(project.settings | {"setup": [["", "make ready"]]}))
    assert project.tool("start", "fix")[0] == 0
    assert [command for command, _, _ in project.setups] == ["make ready"]


@pytest.mark.parametrize("fault", ["missing", "not JSON", "main_branch", "worktrees"])
def test_without_usable_project_settings_nothing_starts_or_opens(project, fault):
    assert project.tool("start", "fix")[0] == 0
    path = project.worktree / "project_settings.json"
    if fault == "missing":
        path.unlink()
    elif fault == "not JSON":
        path.write_text("{")
    else:
        path.write_text(json.dumps({name: value for name, value in project.settings.items() if name != fault}))
    project.git(project.worktree, "commit", "-qam", "settings")
    before = project.state()
    for outcome in (project.tool("start", "next"), project.open()):
        assert_error(outcome)
        assert "project_settings.json" in " ".join(outcome[1]["reasons"])
    assert project.state() == before and not project.calls


def test_a_project_without_a_remote_can_start_but_not_open(project):
    project.git(project.nn, "remote", "remove", "origin")
    newest = project.commit(project.nn, "new", "new")
    code, result = project.tool("start", "fix")
    assert (code, result["output_state"], result["changed"], result["open_pull_requests"]) == (0, "started", True, [])
    assert result["warnings"] and project.git(project.worktree, "rev-parse", "HEAD") == newest and len(project.setups) == 2
    project.commit(project.worktree, "mine", "mine")
    assert_open_blocked(project)
    assert not project.calls  # blocked before the sign-in check


# The next step that a blocked result names


def next_step(outcome: tuple[int, dict], *texts: str) -> str:
    code, result = outcome
    said = " ".join(result["reasons"])
    assert (code, result["output_state"]) == (1, "blocked") and all(text in said for text in texts), said
    return said


def run_step(machine: Machine, said: str, start: str, **words: str) -> None:
    """Run the one git command that begins with start, with its words to fill in replaced."""
    [command] = re.findall(re.escape(start) + r"[\w/-]+", said)
    for word, value in words.items():
        command = command.replace(word, value)
    subprocess.run(command.split(), cwd=machine.worktree, capture_output=True, check=False)  # a merge may stop at a conflict


def test_the_next_step_in_the_wrong_checkout_is_the_agents_own_worktree(machine):
    next_step(machine.tool("start", "fix", cwd=machine.nn), f"cd {machine.worktree}")
    assert machine.tool("start", "fix")[0] == 0


@pytest.mark.parametrize("where", ["here", "on GitHub"])
def test_the_next_step_for_a_branch_that_exists_switches_to_it(started, where):
    task = "fix" if where == "here" else "there"
    started.git(started.others, "push", "-q", "origin", f"main:refs/heads/{ME}/there")
    started.git(started.worktree, "switch", "-q", "--detach")
    run_step(started, next_step(started.tool("start", task), "another"), "git switch ")
    code, result = started.tool("start", task)
    assert (code, result["changed"], started.branch()) == (0, False, f"{ME}/{task}")


def test_the_next_step_for_uncommitted_files_is_to_commit_them(started):
    started.git(started.worktree, "switch", "-qc", f"{ME}/other")
    (started.worktree / "f").write_text("edited\n")
    next_step(started.tool("start", "next"), "Commit")
    next_step(started.open(), "Commit", "out of the worktree")
    started.git(started.worktree, "commit", "-qam", "edited")
    assert started.open()[0] == 0 and started.tool("start", "next")[0] == 0


def test_the_next_step_for_loose_commits_keeps_them_on_a_branch(started):
    started.git(started.worktree, "switch", "-q", "--detach")
    commit = started.commit(started.worktree, "loose", "loose")
    run_step(started, next_step(started.tool("start", "next")), "git switch --create ", TASK="next")
    assert started.git(started.worktree, "rev-parse", f"{ME}/next") == commit and started.tool("start", "next")[0] == 0


@pytest.mark.parametrize("branch", [None, "fix", "pinfo_manager/x"])
def test_the_next_step_off_the_agents_branches_makes_one_with_the_commits(started, branch):
    started.git(started.worktree, "switch", "-q", *(["-c", branch] if branch else ["--detach"]))
    commit = started.commit(started.worktree, "more", "more")
    run_step(started, next_step(started.open()), "git switch --create ", TASK="next")
    code, result = started.open()
    assert (code, result["branch"], result["head"]) == (0, f"{ME}/next", commit)


def test_the_next_step_for_a_conflict_merges_the_base(started):
    started.push_to_main("mine", "theirs")
    run_step(started, next_step(started.open(), "rebase"), "git merge ")
    started.commit(started.worktree, "mine", "both")
    assert started.open()[0] == 0


def test_the_next_step_after_an_amend_merges_githubs_copy(started):
    started.open()
    pushed = started.github()[f"{ME}/fix"]
    started.git(started.worktree, "commit", "-q", "--amend", "-m", "again")
    run_step(started, next_step(started.open(), "force-push"), "git merge ")
    assert started.open()[0] == 0
    started.git(started.origin, "merge-base", "--is-ancestor", pushed, f"{ME}/fix")


def test_the_other_next_steps_of_open(started):
    next_step(started.open("--base", "missing"), "--base")
    started.login = "someone-else"
    next_step(started.open(), "GH_TOKEN", "nn-claude")
    started.login = "nn-claude"
    description = started.body.read_text()
    started.body.write_text("why\n")
    next_step(started.open(), "Pages:", "Pages: none", str(started.body), "again")
    started.body.write_text(description)
    started.fail(CREATE)
    said = " ".join(started.open()[1]["reasons"])
    assert "pushed" in said and "again" in said and "boom" in said
    started.push_to_main("other", "other")
    started.push_to_main("mine", "mine")
    next_step(started.open(), "start")


# Failures of git, gh and the setup commands


@pytest.mark.parametrize("program", [["git"], ["git", "fetch"], ["gh"], ["bash"]])
@pytest.mark.parametrize("failure", ["boom", FileNotFoundError("no such program"), subprocess.TimeoutExpired("x", 300)])
def test_a_program_that_fails_is_missing_or_takes_too_long_makes_start_an_error(machine, program, failure):
    machine.fail(program, failure)
    assert_error(machine.tool("start", "fix"))


@pytest.mark.parametrize("program", [["git", "fetch"], ["git", "push"], LOGIN, LIST_MINE, CREATE])
@pytest.mark.parametrize("failure", ["boom", FileNotFoundError("no such program"), subprocess.TimeoutExpired("x", 300)])
def test_a_program_that_fails_is_missing_or_takes_too_long_makes_open_an_error(started, program, failure):
    started.fail(program, failure)
    assert_error(started.open())


def test_every_call_is_stopped_after_300_seconds(started):
    limits = []

    def run(command, **options):
        limits.append(options.get("timeout"))
        return Machine.run(started, command, **options)

    started.run = run
    assert started.tool("start", "fix")[0] == 0 and started.open()[0] == 0
    assert set(limits) == {300}


# Arguments


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["start"],
        ["start", "fix", "--unknown"],
        ["open", "--title", "T"],
        ["open", "--body-file", "BODY"],
        ["open", "--title", "T", "--body-file", "/no/such/file"],
        ["open", "--title", "T", "--body-file", "/"],
    ],
)
def test_a_bad_argument_prints_no_json(started, arguments):
    started.capsys.readouterr()
    with pytest.raises(SystemExit) as stopped:
        run_task_to_pull_request_cli(
            [str(started.body) if text == "BODY" else text for text in arguments], started.worktree, started.home, {SESSION_NAME: ME}, started.run
        )
    printed = started.capsys.readouterr()
    assert stopped.value.code == 2 and "usage" in printed.err and printed.out == ""


@pytest.mark.parametrize("arguments", [["--help"], ["start", "--help"], ["open", "--help"]])
def test_help_exits_0(arguments, capsys):
    with pytest.raises(SystemExit) as stopped:
        run_task_to_pull_request_cli(arguments)
    assert stopped.value.code == 0 and capsys.readouterr().out


def test_it_runs_as_a_module_and_not_as_a_file(tmp_path):
    done = subprocess.run(
        [sys.executable, "-m", MODULE, "start", "fix"],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 2 and json.loads(done.stdout)["output_state"] == "error"
    done = subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert done.returncode == 2 and MODULE in done.stdout + done.stderr
