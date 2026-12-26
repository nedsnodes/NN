"""A world for the review tool's tests: a PR on a fake GitHub, real git repositories in a temporary folder, and fakes for claude and nn-gdocs."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import run_pull_request_mini_agent_review_cli
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    NUMBER,
    TIMEOUT,
    FakeGitHub,
    Raw,
    answer,
    git,
    make_nn_checkout,
    run_command,
)
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken

APP_TOKEN = "token-of-nn-review1"
CLAUDE_VERSION = "2.1.400 (Claude Code)"
FIELDS = {"output_state", "changed", "repo", "number", "head_sha", "review_url", "summary", "findings", "cost_usd", "wall_s", "reasons", "warnings"}
FIELDS |= {"scratchpad_entry", "replay"}
DRY_RUN_FIELDS = {"dry_run", "planned_actions"}
USAGE = {"input_tokens": 10, "output_tokens": 50, "output_tokens_details": {"thinking_tokens": 30}}


@dataclass
class ClaudeCall:
    argv: list[str]
    request: str
    rules: str  # what --system-prompt-file held
    env: dict[str, str]
    cwd: Path
    timeout_s: float
    files: dict[str, bytes]  # the files in the folder it starts in, and below

    def value(self, option: str) -> str:
        return self.argv[self.argv.index(option) + 1]


@dataclass
class World:
    """The repositories, the fakes, and what they saw. Change a field before run() to change the case."""

    folder: Path
    capsys: object
    setup: dict = field(default_factory=dict)
    base_files: dict[str, str | bytes] = field(default_factory=lambda: {"x.py": "x = 0\n", "docs/a.md": "A.\n"})
    pr_files: dict[str, str | bytes | Path | None] = field(default_factory=lambda: {"x.py": "x = 1\n"})  # None deletes the file, a Path makes a link to it
    claude: object = None  # an answer for both runs, or a list with one for each: an answer, Raw, TIMEOUT, or an exception
    claude_stdout: str | None = None  # instead of an answer: everything claude prints
    claude_exit: int = 0
    claude_fields: dict = field(default_factory=dict)
    during: Callable[[ClaudeCall], None] | None = None
    missing: set[str] = field(default_factory=set)  # programs that aren't installed
    slow: set[str] = field(default_factory=set)  # programs that run over their limit
    failing: set[str] = field(default_factory=set)  # programs that exit 1
    version_fails: bool = False
    mint_problem: Exception | None = None
    template: Path | None = None  # the folder of another World with the same files and setup, whose repositories are copied to save time

    def __post_init__(self) -> None:
        self.origin, self.clone = self.folder / "pr-origin", self.folder / "clone"
        if self.template:
            self.copy_repositories(self.template)
        else:
            self.make_repositories()
        self.config = self.folder / "nn-agents.json"
        self.config.write_text(json.dumps({"scratchpad_id": "SCRATCHPAD"}))
        self.log, self.pack_dir = self.folder / "logs" / "review.jsonl", self.folder / "packs"
        self.github = FakeGitHub(login="nn-review1[bot]", user_type="Bot", head=self.head)
        self.calls: list[tuple[list[str], dict]] = []
        self.reviews: list[ClaudeCall] = []
        self.entries: list[list[str]] = []
        self.minted: list[tuple] = []

    def make_repositories(self) -> None:
        self.origin.mkdir()
        git(self.origin, "init", "--quiet", "--initial-branch=main")
        self.commit(self.base_files, "First")
        git(self.origin, "switch", "--quiet", "--create", "some_agent/a-task")
        self.head = self.commit(self.pr_files, "Set x to 1")
        git(self.origin, "update-ref", f"refs/pull/{NUMBER}/head", self.head)
        git(self.origin, "switch", "--quiet", "main")
        git(self.origin, "branch", "--quiet", "-D", "some_agent/a-task")
        git(self.folder, "clone", "--quiet", str(self.origin), "clone")
        self.nn_dir = make_nn_checkout(self.folder, self.setup)

    def copy_repositories(self, template: Path) -> None:
        self.nn_dir = self.folder / "nn-checkout"
        for name in ("pr-origin", "clone", "nn-origin", "nn-checkout"):
            shutil.copytree(template / name, self.folder / name, symlinks=True)
        for clone in (self.clone, self.nn_dir):
            config = clone / ".git/config"
            config.write_text(config.read_text().replace(f"{template}/", f"{self.folder}/"))  # each clone fetches from the origin beside it
            git(clone, "update-index", "--refresh")  # as after a real clone, git knows that no file has changed
        self.head = (self.origin / f".git/refs/pull/{NUMBER}/head").read_text().strip()

    def commit(self, files: dict[str, str | bytes | Path | None], message: str) -> str:
        """Commit files on origin's current branch and return the commit."""
        for name, content in files.items():
            path = self.origin / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if content is None:
                path.unlink()
            elif isinstance(content, Path):
                path.symlink_to(content)
            else:
                path.write_bytes(content.encode() if isinstance(content, str) else content)
        git(self.origin, "add", "--all")
        git(self.origin, "commit", "--quiet", "--allow-empty", f"--message={message}")
        return git(self.origin, "rev-parse", "HEAD")

    def push_to_pr(self, files: dict[str, str | bytes | Path | None]) -> str:
        """Add a commit to the PR, as its author would, and return the new head."""
        git(self.origin, "switch", "--quiet", "--detach", self.head)
        self.head = self.github.head = self.commit(files, "More")
        git(self.origin, "update-ref", f"refs/pull/{NUMBER}/head", self.head)
        git(self.origin, "switch", "--quiet", "main")
        return self.head

    # The fakes

    def mint(self, app, repos, permissions) -> GitHubToken:
        self.minted.append((app, repos, permissions))
        if self.mint_problem:
            raise self.mint_problem
        return GitHubToken(role=app, token=APP_TOKEN, expires_at="2026-12-25T01:00:00Z", permissions={}, repository_selection="all", repositories=None)

    def __call__(self, cmd, **kwargs) -> subprocess.CompletedProcess:
        """Every outside program, called as subprocess.run is. git is the real one."""
        self.calls.append((list(cmd), kwargs))
        name = Path(cmd[0]).name
        if name in self.missing:
            raise FileNotFoundError(name)
        if name in self.slow:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        if name in self.failing:
            return self.done(cmd, kwargs, 1, b"", b"it failed")
        if name == "git":
            return subprocess.run(cmd, check=kwargs.pop("check", False), **kwargs)
        if name == "gh":
            try:
                return self.done(cmd, kwargs, 0, self.github(cmd[1:]))
            except PullRequestReviewError as problem:
                return self.done(cmd, kwargs, 1, b"", str(problem).encode())
        if name == "claude":
            return self.run_claude(cmd, kwargs)
        assert "entry-post" in cmd, cmd
        self.entries.append(list(cmd))
        return self.done(cmd, kwargs, 0, b"{}")

    @staticmethod
    def done(cmd, kwargs, code: int, out: bytes, err: bytes = b"") -> subprocess.CompletedProcess:
        if code and kwargs.get("check"):
            raise subprocess.CalledProcessError(code, cmd, out, err)
        return subprocess.CompletedProcess(cmd, code, *((out.decode(), err.decode()) if kwargs.get("text") else (out, err)))

    def run_claude(self, cmd, kwargs) -> subprocess.CompletedProcess:
        if "--version" in cmd and self.version_fails:
            return self.done(cmd, kwargs, 1, b"", b"it failed")
        if "--version" in cmd:
            return self.done(cmd, kwargs, 0, f"{CLAUDE_VERSION}\n".encode())
        cwd, request = Path(kwargs["cwd"]), kwargs["input"]
        files = {str(path.relative_to(cwd)): path.read_bytes() for path in cwd.rglob("*") if path.is_file()}
        rules = Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text()
        request = request if isinstance(request, str) else request.decode()
        call = ClaudeCall(list(cmd), request, rules, dict(kwargs["env"]), cwd, kwargs["timeout"], files)
        self.reviews.append(call)
        if self.during:
            self.during(call)
        given = self.claude[len(self.reviews) - 1] if isinstance(self.claude, list) else self.claude
        given = answer() if given is None else given
        if isinstance(given, Exception):
            raise given
        if given == TIMEOUT:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        if self.claude_stdout is not None:
            return self.done(cmd, kwargs, self.claude_exit, self.claude_stdout.encode())
        result = given.text if isinstance(given, Raw) else json.dumps(given)
        record = {"result": result, "is_error": False, "total_cost_usd": 0.18, "num_turns": 4, "usage": USAGE, "permission_denials": []}
        return self.done(cmd, kwargs, self.claude_exit, json.dumps(record | self.claude_fields).encode())

    # Running the command

    def argv(self, *more: str, entry: bool = True) -> list[str]:
        account = ["--gdocs-account", "claude", "--config", str(self.config)] if entry else ["--no-scratchpad-entry"]
        return [str(NUMBER), *account, "--repo-dir", str(self.clone), *more]

    def fakes(self) -> dict:
        now = datetime(2026, 12, 20, tzinfo=UTC)
        return {"runner": self, "mint_token": self.mint, "log_path": self.log, "pack_dir": self.pack_dir, "nn_dir": self.nn_dir, "now": lambda: now}

    def run(self, *more: str, entry: bool = True) -> tuple[int, dict]:
        """Run the command, and check that its output has only promised fields, and none that is null or empty except changed."""
        code, result = run_command(run_pull_request_mini_agent_review_cli, self.argv(*more, entry=entry), self.capsys, **self.fakes())
        assert "changed" in result and set(result) <= FIELDS | (DRY_RUN_FIELDS if "--dry-run" in more else set())
        assert all(value is not None and value != [] for key, value in result.items() if key != "changed")
        return code, result

    def assert_nothing_ran_or_was_posted(self) -> None:
        assert (self.reviews, self.github.posts, self.entries, self.logged()) == ([], [], [], [])

    def logged(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
