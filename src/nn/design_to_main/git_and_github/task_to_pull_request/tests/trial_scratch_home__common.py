"""What the tests of the trials in task_to_pull_request share: a scratch home in which the tool runs, with stand-ins for gh and uv."""

import json
import os
import subprocess
from pathlib import Path

from nn.design_to_main.git_and_github.task_to_pull_request.task_to_pull_request import run_task_to_pull_request_cli
from nn.design_to_main.git_and_github.tests.missing_message__common import assert_no_message_missing
from nn.design_to_main.git_and_github.tests.scratch_repo_copy__common import copy_scratch_repos

ME = "tools_manager"
URL = "https://github.com/nedsnodes/NN/pull/7"
SETTINGS = {
    "main_branch": "main",
    "worktrees": "../NN-worktrees",
    "setup": [["", "uv sync"]],
    "checks": [],
    "tests": [["", "true"]],
    "required_test": "true",
    "test_selection": "all",
    "branch_owner_from_session_name": True,
    "pages_line": True,
    "trials": True,
}


class ScratchHome:
    """A scratch home with GitHub's repo, the shared checkout and ME's worktree. Each trial's tests add its folder and its log."""

    session: str  # the session ID of a run that names none
    log: Path
    hidden_words = ("trial",)  # no output may hold these

    def __init__(self, home: Path, monkeypatch, capsys):
        for key in [key for key in os.environ if key.startswith("GIT_") and key != "GIT_CONFIG_SYSTEM"]:
            monkeypatch.delenv(key)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
        (home / "gitconfig").write_text("[user]\n\tname = nn-claude\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n")
        self.home, self.capsys, self.nn, self.worktree = home, capsys, home / "NN", home / "NN-worktrees" / ME
        self.body = home / "body.md"
        self.body.write_text("why\n\nPages: none, because no page names this command\n")
        self.open_prs, self.failing, self.errors = [], None, ""

    @classmethod
    def copy_of(cls, built: Path, home: Path, monkeypatch, capsys):
        """A home with a copy of the repos in built, which the first test that needs them builds there."""
        if not any(built.iterdir()):
            ScratchHome(built, monkeypatch, capsys).build()
        copy_scratch_repos(built, home)
        return cls(home, monkeypatch, capsys)

    def build(self) -> None:
        self.git(self.home, "init", "-q", "--template=", "--bare", "origin.git")
        self.git(self.home, "clone", "-q", "--template=", str(self.home / "origin.git"), str(self.nn))
        (self.nn / "project_settings.json").write_text(json.dumps(SETTINGS))
        self.git(self.nn, "add", ".")
        self.commit(self.nn, "f")
        self.git(self.nn, "push", "-q", "-u", "origin", "main")
        self.add_worktree(ME)

    def git(self, cwd: Path, *arguments: str) -> None:
        subprocess.run(["git", *arguments], cwd=cwd, capture_output=True, check=True)

    def add_worktree(self, name: str) -> Path:
        path = self.home / "NN-worktrees" / name
        self.git(self.nn, "worktree", "add", "-q", "--detach", str(path))
        return path

    def commit(self, cwd: Path, name: str) -> None:
        (cwd / name).write_text("x\n")
        self.git(cwd, "add", name)
        self.git(cwd, "commit", "-qm", name)

    def run(self, command, **options):
        if command[0] == "git":
            return subprocess.run(command, **options)  # noqa: PLW1510 - the tool passes check
        if self.failing and command[: len(self.failing)] == self.failing:
            return subprocess.CompletedProcess(command, 1, "", "boom")
        if command[:3] == ["gh", "pr", "list"]:
            answer = json.dumps(self.open_prs if "--head" in command else [])
        else:
            answer = {"api": "nn-claude", "pr": URL}.get(command[1], "")
        return subprocess.CompletedProcess(command, 0, answer, "")

    def tool(self, *arguments: str, agent: str | None = ME, cwd: Path | None = None, platform: str = "linux", **options):
        environment = {"NN_AGENT_NAME": agent, "CLAUDE_CODE_SESSION_ID": options.get("session", self.session)}
        environment = {name: value for name, value in environment.items() if value is not None}
        self.capsys.readouterr()
        code = run_task_to_pull_request_cli(list(arguments), cwd or self.worktree, self.home, environment, self.run, platform)
        printed = self.capsys.readouterr()
        self.errors = printed.err
        assert_no_message_missing(printed.out + printed.err)
        for word in self.hidden_words:
            assert word not in printed.out.lower() and word not in printed.err.lower()
        return code, json.loads(printed.out)

    def start(self, *more: str, **options):
        return self.tool("start", "fix", *more, **options)

    def open(self, *more: str, **options):
        return self.tool("open", "--title", "T", "--body-file", str(self.body), *more, **options)

    def lines(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
