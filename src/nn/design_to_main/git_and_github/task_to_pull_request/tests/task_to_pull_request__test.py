"""Real git in scratch repos; gh and uv are stand-ins that record their calls."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.task_to_pull_request.task_to_pull_request import AGENT_NAME_VARIABLE, GITHUB_APP_VARIABLE, run_task_to_pull_request_cli

ME = "tools_manager"
URL = "https://github.com/nedsnodes/NN/pull/7"


class Machine:
    def __init__(self, home: Path, monkeypatch, capsys):
        for key in [key for key in os.environ if key.startswith("GIT_")]:
            monkeypatch.delenv(key)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        self.home, self.capsys = home, capsys
        self.nn, self.worktree, self.origin = home / "NN", home / "NN-worktrees" / ME, home / "origin.git"
        self.login, self.open_prs, self.calls, self.failing, self.environment = "nn-claude", [], [], None, {}
        self.git(home, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.git(home, "clone", "-q", str(self.origin), str(self.nn))
        self.git(self.nn, "config", "user.name", "nn-claude")
        self.git(self.nn, "config", "user.email", "t@example.invalid")
        self.git(self.nn, "switch", "-qc", "main")
        self.commit(self.nn, "f", "0")
        self.git(self.nn, "push", "-q", "-u", "origin", "main")
        self.git(self.nn, "worktree", "add", "-q", "--detach", str(self.worktree))
        self.body = home / "body.md"
        self.body.write_text("why\n")

    def git(self, cwd: Path, *arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, cwd: Path, name: str, text: str) -> None:
        (cwd / name).write_text(text + "\n")
        self.git(cwd, "add", name)
        self.git(cwd, "commit", "-qm", text)

    def main_moves(self, name: str, text: str) -> None:
        self.commit(self.nn, name, text)
        self.git(self.nn, "push", "-q")

    def run(self, command, **options):
        if command[0] == "git":
            return subprocess.run(command, **options)  # noqa: PLW1510 - the tool passes check
        self.calls.append(command)
        if self.failing and command[: len(self.failing)] == self.failing:
            return subprocess.CompletedProcess(command, 1, "", "boom")
        out = {("gh", "api"): self.login, ("gh", "pr", "list"): json.dumps(self.open_prs), ("gh", "pr", "create"): f"Creating...\n{URL}"}
        return subprocess.CompletedProcess(command, 0, next((text for key, text in out.items() if tuple(command[: len(key)]) == key), ""), "")

    def tool(self, *argv: str, cwd: Path | None = None, agent: str | None = ME) -> tuple[int, dict]:
        environment = self.environment | ({AGENT_NAME_VARIABLE: agent} if agent else {})
        code = run_task_to_pull_request_cli(list(argv), cwd or self.worktree, self.home, environment, self.run)
        return code, json.loads(self.capsys.readouterr().out)

    def open(self, *more: str) -> tuple[int, dict]:
        return self.tool("open", "--title", "T", "--body-file", str(self.body), *more)

    def called(self, *start: str) -> bool:
        return any(tuple(call[: len(start)]) == start for call in self.calls)

    def branch(self) -> str:
        return self.git(self.worktree, "branch", "--show-current")


@pytest.fixture
def machine(tmp_path, monkeypatch, capsys) -> Machine:
    return Machine(tmp_path, monkeypatch, capsys)


@pytest.fixture
def started(machine) -> Machine:
    assert machine.tool("start", "fix")[0] == 0
    machine.commit(machine.worktree, "mine", "mine")
    return machine


def blocked(outcome: tuple[int, dict], text: str) -> None:
    code, result = outcome
    assert (code, result["output_state"], result["changed"]) == (1, "blocked", False)
    assert text in result["reasons"][0]


# start


def test_start_branches_from_the_newest_main(machine):
    machine.git(machine.home, "clone", "-q", str(machine.origin), "other")
    other = machine.home / "other"
    machine.git(other, "config", "user.name", "t")
    machine.git(other, "config", "user.email", "t@example.invalid")
    machine.commit(other, "new", "new")
    machine.git(other, "push", "-q")
    machine.open_prs = [{"number": 1, "title": "x", "headRefName": "a/b"}]
    code, result = machine.tool("start", "fix")
    assert (code, result["output_state"], result["branch"], result["warnings"]) == (0, "started", f"{ME}/fix", [])
    assert result["open_pull_requests"] == machine.open_prs
    assert machine.branch() == f"{ME}/fix" and (machine.worktree / "new").exists()
    assert machine.called("uv", "sync")


def test_start_brings_uncommitted_changes_from_a_detached_head(machine):
    (machine.worktree / "f").write_text("edited\n")
    assert machine.tool("start", "fix")[0] == 0
    assert (machine.worktree / "f").read_text() == "edited\n"


def test_start_dry_run_makes_no_branch(machine):
    code, result = machine.tool("start", "fix", "--dry-run")
    assert (code, result["dry_run"], result["changed"], machine.branch()) == (0, True, True, "")
    assert result["planned_actions"] == [f"make {ME}/fix from origin/main and switch to it", "run uv sync"]


def test_start_again_only_syncs(started):
    started.calls.clear()
    code, result = started.tool("start", "fix")
    assert (code, result["output_state"], result["changed"]) == (0, "started", False)
    assert started.called("uv", "sync") and (started.worktree / "mine").exists()


def test_a_failed_uv_sync_says_the_branch_is_there(machine):
    machine.failing = ["uv", "sync"]
    code, result = machine.tool("start", "fix")
    assert (code, result["output_state"], machine.branch()) == (2, "error", f"{ME}/fix")
    assert f"You are on {ME}/fix, and only uv sync is left" in result["reasons"][0]


def test_start_is_blocked_when_it_would_lose_or_mix_work(started):
    (started.worktree / "f").write_text("edited\n")
    blocked(started.tool("start", "next"), "uncommitted changes")
    started.git(started.worktree, "restore", "f")
    assert started.tool("start", "next")[0] == 0
    blocked(started.tool("start", "fix"), f"git switch {ME}/fix")
    started.git(started.worktree, "switch", "-q", "--detach", f"{ME}/fix")
    assert started.tool("start", "other")[0] == 0  # the commits stay on ME/fix
    started.git(started.worktree, "switch", "-q", "--detach")
    started.commit(started.worktree, "loose", "loose")
    blocked(started.tool("start", "third"), f"git switch --create {ME}/third")


def test_start_is_blocked_by_a_branch_only_github_has(started):
    started.git(started.worktree, "push", "-q", "origin", f"{ME}/fix")
    started.git(started.worktree, "switch", "-q", "--detach", "origin/main")
    started.git(started.worktree, "branch", "-D", f"{ME}/fix")
    blocked(started.tool("start", "fix"), "already on GitHub")


@pytest.mark.parametrize("task", ["Fix", "a/b", "a b"])
def test_start_refuses_a_bad_task_name(machine, task):
    blocked(machine.tool("start", task), "can't be a task name")


def test_the_tool_runs_only_in_the_agents_own_worktree(machine):
    blocked(machine.tool("start", "fix", cwd=machine.nn), f"cd {machine.worktree}")
    blocked(machine.tool("start", "fix", agent="pia_manager"), "another agent's worktree")
    helper = machine.home / "NN-worktrees" / f"{ME}_2"
    machine.git(machine.nn, "worktree", "add", "-q", "--detach", str(helper))
    blocked(machine.tool("start", "fix", cwd=helper), "another agent's worktree")
    assert machine.tool("start", "fix", agent=None)[1]["branch"] == f"{ME}/fix"


def test_start_warns_about_a_shared_checkout_off_main_or_changed(machine):
    machine.git(machine.nn, "switch", "-qc", "stray")
    (machine.nn / "f").write_text("edited\n")
    warnings = machine.tool("start", "fix")[1]["warnings"]
    assert "is on stray, not main" in warnings[0] and "changed files (f)" in warnings[1]


# open


def test_open_pushes_and_opens(started):
    code, result = started.open("--draft")
    assert (code, result["output_state"], result["pushed"], result["url"]) == (0, "opened", True, URL)
    assert "PR 7" in result["next"]
    assert started.git(started.origin, "rev-parse", f"{ME}/fix") == result["head"]
    create = next(call for call in started.calls if call[:3] == ["gh", "pr", "create"])
    assert create[-1] == "--draft" and str(started.body) in create
    started.commit(started.worktree, "mine", "a fix")
    started.git(started.worktree, "push", "-q")  # as the skill says to push a fix
    assert started.git(started.origin, "rev-parse", f"{ME}/fix") == started.git(started.worktree, "rev-parse", "HEAD")


def test_open_again_pushes_new_commits_to_the_same_pull_request(started):
    started.open()
    started.open_prs = [{"number": 7, "url": URL}]
    started.calls.clear()
    code, result = started.open("--draft")
    assert (code, result["changed"], result["pushed"]) == (0, False, False) and "gh pr ready 7 --undo" in result["warnings"][1]
    started.commit(started.worktree, "mine", "more")
    result = started.open()[1]
    assert result["pushed"] and result["changed"] and result["url"] == URL and "already open" in result["warnings"][0]
    assert not started.called("gh", "pr", "create")


def test_open_dry_run_changes_nothing(started):
    code, result = started.open("--dry-run")
    assert (code, result["changed"], result["pushed"], result["url"]) == (0, True, False, None)
    assert result["planned_actions"] == [f"push {ME}/fix", f"open a pull request from {ME}/fix into main"]
    assert not started.git(started.origin, "branch", "--list", f"{ME}/fix") and not started.called("gh", "pr", "create")


def test_open_is_blocked_off_the_agents_own_branch(machine):
    blocked(machine.open(), "on no branch")
    machine.git(machine.worktree, "switch", "-qc", "pia_manager/x")
    blocked(machine.open(), "on pia_manager/x")


def test_open_is_blocked_by_uncommitted_changes(started):
    (started.worktree / "f").write_text("edited\n")
    blocked(started.open(), "uncommitted changes, which the pull request would lack: f.")


def test_open_stacks_on_another_branch(started):
    started.open()
    started.git(started.worktree, "switch", "-qc", f"{ME}/child")
    started.commit(started.worktree, "more", "more")
    blocked(started.open("--base", "missing"), "GitHub has no branch missing")
    started.calls.clear()
    assert started.open("--base", f"{ME}/fix")[0] == 0
    create = next(call for call in started.calls if call[:3] == ["gh", "pr", "create"])
    assert create[create.index("--base") + 1] == f"{ME}/fix"


def test_open_works_for_an_agent_that_is_a_github_app(started):
    started.environment = {GITHUB_APP_VARIABLE: "nn-tools-manager"}
    started.failing = ["gh", "api", "user"]  # GitHub refuses this call to an App
    assert started.open()[0] == 0
    started.failing = ["gh", "api", "installation/repositories"]
    assert started.open()[0] == 2


def test_open_is_blocked_under_another_account(started):
    started.login = "someone-else"
    blocked(started.open(), "signed in as someone-else")
    assert not started.called("gh", "pr", "create")


def test_open_is_blocked_with_nothing_to_merge(machine):
    machine.tool("start", "fix")
    blocked(machine.open(), "nothing to merge")


def test_open_is_blocked_when_the_branch_is_already_squash_merged(started):
    started.main_moves("other", "other")
    started.main_moves("mine", "mine")
    blocked(started.open(), "main already has everything")
    assert not started.git(started.origin, "branch", "--list", f"{ME}/fix")


def test_open_sets_the_upstream_of_a_branch_pushed_by_hand(started):
    started.git(started.worktree, "push", "-q", "origin", "HEAD")
    assert started.open()[1]["pushed"] is False
    assert started.git(started.worktree, "rev-parse", "--abbrev-ref", "@{upstream}") == f"origin/{ME}/fix"


def test_open_is_blocked_by_a_conflict_and_its_advice_works(started):
    started.main_moves("mine", "theirs")
    blocked(started.open(), "git merge origin/main")
    subprocess.run(["git", "merge", "-q", "origin/main"], cwd=started.worktree, capture_output=True, check=False)
    started.commit(started.worktree, "mine", "both")
    assert started.open()[0] == 0


def test_open_is_blocked_after_an_amend_of_a_pushed_commit(started):
    started.open()
    started.git(started.worktree, "commit", "-q", "--amend", "-m", "again")
    blocked(started.open(), "Never force-push")


def test_a_failed_create_says_the_branch_is_pushed(started):
    started.failing = ["gh", "pr", "create"]
    code, result = started.open()
    assert (code, result["output_state"]) == (2, "error")
    assert "boom" in result["reasons"][0] and "The branch is pushed" in result["reasons"][0]


def test_outside_a_repo_is_an_error(machine):
    code, result = machine.tool("start", "fix", cwd=machine.home)
    assert (code, result["output_state"]) == (2, "error")
