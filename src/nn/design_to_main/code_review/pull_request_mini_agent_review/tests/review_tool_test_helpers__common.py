"""A world for the review tool's tests: a PR on a fake GitHub, real git repositories in a temporary folder, and a fake claude."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import run_pull_request_mini_agent_review_cli
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    NUMBER,
    FakeGitHub,
    Raw,
    answer,
    files_on_the_default_branch,
    find_reviewer,
    git,
    make_nn_checkout,
    read_run_lines,
    run_command,
)
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken

APP_TOKEN = "token-of-nn-review1"
CLAUDE_VERSION = "2.1.400 (Claude Code)"
FIELDS = {"output_state", "changed", "repo", "number", "head_sha", "review_url", "summary", "findings", "cost_usd", "wall_s", "reasons", "warnings", "replay"}
DRY_RUN_FIELDS = {"dry_run", "planned_actions"}
PROMPTS = Path(__file__).parents[1]
USAGE = {"input_tokens": 10, "output_tokens": 50, "output_tokens_details": {"thinking_tokens": 30}}


def _read_prompt_lines(*names: str) -> set[str]:
    texts = [(PROMPTS / f"pull_request_mini_agent_review_{name}__prompt.md").read_text() for name in names]
    return {line.strip() for text in texts for line in text.splitlines() if len(line.strip()) > 20 and not {"{", "}"} & set(line)}


# Lines that only the second review, of the agent texts beside code, is given: the first set in its first run, the other in its second
TEXT_REVIEW_LINES = [
    _read_prompt_lines(f"text_beside_code_{name}") - _read_prompt_lines("find", "check", "check_role", "agent_text_find", "agent_text_check_role")
    for name in ("find", "check_role")
]
assert all(TEXT_REVIEW_LINES)


@dataclass
class ClaudeError:
    """In place of an answer: claude reports an error with this text, and exits 1, as the real one does."""

    text: str


@dataclass
class ClaudeCall:
    jail: list[str]  # bwrap and its arguments, or nothing
    argv: list[str]  # claude and its own
    request: str
    rules: str  # what --system-prompt-file held
    env: dict[str, str]
    cwd: Path
    timeout_s: float
    files: dict[str, bytes]  # the files in the folder it starts in, and below

    @property
    def is_text_review(self) -> bool:
        """Whether this run belongs to the second review, of the agent texts beside code."""
        given = f"{self.request}\n{self.rules}\n{' '.join(self.argv)}"
        return any(all(line in given for line in lines) for lines in TEXT_REVIEW_LINES)

    def value(self, option: str) -> str:
        return self.argv[self.argv.index(option) + 1]


@dataclass
class World:
    """The repositories, the fakes, and what they saw. Change a field before run() to change the case."""

    folder: Path
    capsys: object
    setup: dict = field(default_factory=dict)
    claude: object = None  # an answer for both runs, or a list with one for each: an answer, Raw or ClaudeError
    text_claude: object = None  # the same for the review of the agent texts beside code, which runs at the same time
    claude_fields: dict = field(default_factory=dict)  # more fields of the JSON object that claude prints
    during: Callable[[ClaudeCall], None] | None = None
    mint_problem: Exception | None = None
    template: Path | None = None  # the folder of another World with the same setup, whose repositories are copied to save time

    def __post_init__(self) -> None:
        self.origin, self.clone = self.folder / "pr-origin", self.folder / "clone"
        if self.template:
            self.copy_repositories(self.template)
        else:
            self.make_repositories()
        self.log, self.pack_dir = self.folder / "logs" / "review.jsonl", self.folder / "packs"
        self.github = FakeGitHub(login="nn-review1[bot]", user_type="Bot", head=self.head)
        self.calls: list[tuple[list[str], dict]] = []
        self.reviews: list[ClaudeCall] = []
        self.text_reviews: list[ClaudeCall] = []  # the runs of the review of the agent texts beside code; the others are in reviews
        self.minted: list[tuple] = []
        self.in_jail = False  # whether claude must run in bwrap
        self.program = self.folder / "bin" / "claude"  # the tool looks for it on PATH, and nothing runs it
        self.program.parent.mkdir(exist_ok=True)
        self.program.write_text("a made-up claude\n")
        self.program.chmod(0o755)
        (Path.home() / ".claude").mkdir(parents=True, exist_ok=True)  # the jail shows it, so it must be there

    def make_repositories(self) -> None:
        self.origin.mkdir()
        git(self.origin, "init", "--quiet", "--initial-branch=main")
        self.commit({"x.py": "x = 0\n", "docs/a.md": "A.\n"}, "First")
        git(self.origin, "switch", "--quiet", "--create", "some_agent/a-task")
        self.head = self.commit({"x.py": "x = 1\n"}, "Set x to 1")
        git(self.origin, "update-ref", f"refs/pull/{NUMBER}/head", self.head)
        git(self.origin, "switch", "--quiet", "main")
        git(self.origin, "branch", "--quiet", "-D", "some_agent/a-task")
        self.commit(files_on_the_default_branch(), "Settings and rules, which the PR's branch doesn't have")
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
        """Commit files on origin's current branch and return the commit. A Path makes a link to it, and None deletes the file."""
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

    def replace_pr(self, files: dict[str, str | bytes | Path | None]) -> str:
        """Make the PR change only these files, no longer x.py."""
        return self.push_to_pr({"x.py": "x = 0\n"} | files)

    def renumber(self, number: int) -> None:
        """Give the PR another number."""
        self.github.number = number
        git(self.origin, "update-ref", f"refs/pull/{number}/head", self.head)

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
        if name == "git":
            return subprocess.run(cmd, check=kwargs.pop("check", False), **kwargs)
        if name == "gh":
            try:
                return self.done(cmd, kwargs, 0, self.github(cmd[1:]))
            except PullRequestReviewError as problem:
                return self.done(cmd, kwargs, 1, b"", str(problem).encode())
        if name == "claude":
            if cmd[1:] == ["--version"]:
                return self.done(cmd, kwargs, 0, f"{CLAUDE_VERSION}\n".encode())
            assert not self.in_jail, "this claude must run in bwrap"
            return self.run_claude(cmd, kwargs)
        if name == "bwrap":
            assert self.in_jail, "only a replay runs claude in bwrap"
            return self.run_claude(cmd, kwargs)
        if name == "pkill":  # after a SIGTERM: stops the children of the review tool's own process
            return subprocess.run(cmd, check=kwargs.pop("check", False), **kwargs)
        raise AssertionError(f"the review tool runs only git, gh, claude, bwrap and pkill, not {cmd}")

    @staticmethod
    def done(cmd, kwargs, code: int, out: bytes, err: bytes = b"") -> subprocess.CompletedProcess:
        if code and kwargs.get("check"):
            raise subprocess.CalledProcessError(code, cmd, out, err)
        return subprocess.CompletedProcess(cmd, code, *((out.decode(), err.decode()) if kwargs.get("text") else (out, err)))

    def run_claude(self, cmd, kwargs) -> subprocess.CompletedProcess:
        family, start = find_reviewer(cmd)
        assert family == "claude"
        cwd, request = Path(kwargs["cwd"]), kwargs["input"]
        files = {str(path.relative_to(cwd)): path.read_bytes() for path in cwd.rglob("*") if path.is_file()}
        rules = Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text()
        request = request if isinstance(request, str) else request.decode()
        call = ClaudeCall(list(cmd[:start]), list(cmd[start:]), request, rules, dict(kwargs["env"]), cwd, kwargs["timeout"], files)
        runs = self.text_reviews if call.is_text_review else self.reviews
        runs.append(call)
        if self.during:
            self.during(call)
        answers = self.text_claude if call.is_text_review else self.claude
        given = answers[len(runs) - 1] if isinstance(answers, list) else answers
        given = answer() if given is None else given
        result = given.text if isinstance(given, Raw | ClaudeError) else json.dumps(given)
        failed = isinstance(given, ClaudeError)
        record = {"subtype": "success", "result": result, "is_error": failed, "total_cost_usd": 0.18, "num_turns": 4, "usage": USAGE, "permission_denials": []}
        return self.done(cmd, kwargs, int(failed), json.dumps(record | self.claude_fields).encode())

    # Running the command

    def argv(self, *more: str) -> list[str]:
        return [str(self.github.number), "--repo-dir", str(self.clone), *more]

    def fakes(self) -> dict:
        now = datetime(2026, 12, 20, tzinfo=UTC)
        return {"runner": self, "mint_token": self.mint, "log_path": self.log, "pack_dir": self.pack_dir, "nn_dir": self.nn_dir, "now": lambda: now}

    @contextmanager
    def claude_on_path(self) -> Iterator[None]:
        with patch.dict(os.environ, {"PATH": f"{self.program.parent}:{os.environ['PATH']}"}):
            yield

    def run(self, *more: str) -> tuple[int, dict]:
        """Run the command, and check that its output has only promised fields, and none that is null or empty except changed."""
        self.in_jail = "--review_past_commit" in more
        with self.claude_on_path():
            code, result = run_command(run_pull_request_mini_agent_review_cli, self.argv(*more), self.capsys, **self.fakes())
        assert "changed" in result and set(result) <= FIELDS | (DRY_RUN_FIELDS if "--dry-run" in more else set())
        assert all(value is not None and value != [] for key, value in result.items() if key != "changed")
        return code, result

    def assert_nothing_ran_or_was_posted(self) -> None:
        assert (self.reviews, self.text_reviews, self.github.posts, self.logged(), read_run_lines(self.log)) == ([], [], [], [], [])

    def logged(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
