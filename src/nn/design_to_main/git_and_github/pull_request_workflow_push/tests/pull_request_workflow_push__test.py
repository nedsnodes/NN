"""Sections 1 and 5 of git_and_github__contract: real git on a scratch bare repo, and a gh that gives the contract's answers."""

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from nn.design_to_main.git_and_github.pull_request_workflow_push.pull_request_workflow_push import (
    GitError,
    GitTimeoutError,
    push_pull_request_workflows,
    run_git,
    run_pull_request_workflow_push_cli,
)
from nn.design_to_main.git_and_github.tests.missing_message__common import assert_no_message_missing
from nn.design_to_main.git_and_github.tests.scratch_repo_copy__common import copy_scratch_repos
from nn.design_to_main.merge.pull_request_merge.pull_request_merge_blockers__common import GhError
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError

REPO, BRANCH, TOKEN = "nedsnodes/NN", "nn-claude/ci", "secret-token"
MODULE = "nn.design_to_main.git_and_github.pull_request_workflow_push"
SCRIPT = Path(__file__).parents[1] / "pull_request_workflow_push.py"
STAGED, LIVE = ".github/workflows-staged", ".github/workflows"
SETTINGS = {"main_branch": "main", "reviewers": ["claude", "codex_or_agy"], "github_checks": "required"}
AUTHOR = "nn-claude <1+nn-claude@users.noreply.github.com>"
FIELDS = {"output_state", "repo", "number", "dry_run", "changed", "reviewed_head", "pushed_head", "branch", "moved", "reasons"}


class PullRequest:
    """PR 7 on a bare repo that stands for GitHub. It stages three workflow files and is ready to merge."""

    def __init__(self, folder: Path):
        self.work, self.bare, self.log = folder / "work", folder / "origin.git", folder / "log.jsonl"
        self.repo_of_branch, self.state = REPO, "open"
        self.checks = [{"name": "lint-and-test", "status": "completed", "conclusion": "success"}]
        self.settings: str | None = json.dumps(SETTINGS)
        self.answered_head: str | None = None
        self.gh_failure: Exception | None = None
        self.on_gh = lambda path: None
        self.tokens_seen: set[str | None] = set()
        self.git_arguments: list[list[str]] = []
        self.staged = {f"{STAGED}/ci.yml": "new", f"{STAGED}/sub/more.yml": "more", f"{STAGED}/run.sh": "run"}
        if not self.work.exists():
            self.build()
        self.head = self.remote_head()

    def build(self) -> None:
        self.git("init", "-q", "--template=", "--bare", "-b", "main", str(self.bare), cwd=self.work.parent)
        self.git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=self.bare)
        self.git("init", "-q", "--template=", "-b", "main", str(self.work), cwd=self.work.parent)
        self.git("remote", "add", "origin", str(self.bare))
        self.commit({f"{LIVE}/ci.yml": "old", f"{LIVE}/keep.yml": "keep", "README.md": "one"})
        self.git("push", "-q", "origin", "main")
        self.git("switch", "-qc", BRANCH)
        (self.work / STAGED).mkdir()
        (self.work / f"{STAGED}/run.sh").touch(0o755)
        self.commit(self.staged | {"README.md": "two"})
        self.push()

    def git(self, *arguments: str, cwd: Path | None = None) -> str:
        """Run git as the PR's author, whatever GIT_ variables the test sets for the tool."""
        environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_") or key == "GIT_CONFIG_SYSTEM"}
        environment["GIT_CONFIG_GLOBAL"] = os.devnull
        name, _, email = AUTHOR.partition(" <")
        for role in ("AUTHOR", "COMMITTER"):
            environment |= {f"GIT_{role}_NAME": name, f"GIT_{role}_EMAIL": email.rstrip(">")}
        return subprocess.run(["git", *arguments], cwd=cwd or self.work, env=environment, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str]) -> str:
        for name, text in files.items():
            (self.work / name).parent.mkdir(parents=True, exist_ok=True)
            (self.work / name).write_text(text + "\n")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "a commit")
        return self.git("rev-parse", "HEAD")

    def push(self) -> None:
        self.git("push", "-q", "origin", BRANCH)

    def remote_head(self) -> str:
        return self.git("rev-parse", BRANCH, cwd=self.bare)

    def someone_pushes(self) -> str:
        self.git("pull", "-q", "--ff-only", "origin", BRANCH)
        commit = self.commit({"later.md": "later"})
        self.push()
        return commit

    def files(self, commit: str) -> dict[str, str]:
        """Path to mode and blob, for every file of a commit."""
        lines = (line.split("\t") for line in self.git("ls-tree", "-r", commit, cwd=self.bare).splitlines())
        return {path: details for details, path in lines}

    def gh(self, args, env) -> str:
        self.tokens_seen.add(env.get("GH_TOKEN"))
        path = args[-1]
        self.on_gh(path)
        if self.gh_failure:
            raise self.gh_failure
        if path == f"repos/{REPO}/contents/project_settings.json?ref=main":
            if self.settings is None:
                raise GhError("gh: Not Found (HTTP 404)")
            return self.settings
        head = self.answered_head or self.remote_head()
        pull = f"repos/{REPO}/pulls/7"
        review = {"state": "APPROVED", "commit_id": head, "submitted_at": "2026-01-01T00:00:00Z"}
        marker = f"<!-- pull_request_mini_agent_review sha={head} base=main verdict=approve -->"
        changed = self.git("diff", "--name-only", f"main...{head}", cwd=self.bare).split()
        answers = {
            pull: {
                "number": 7,
                "state": self.state,
                "draft": False,
                "user": {"login": "nn-claude"},
                "changed_files": len(changed),
                "base": {"sha": self.git("rev-parse", "main", cwd=self.bare), "ref": "main", "repo": {"full_name": REPO, "default_branch": "main"}},
                "head": {"sha": head, "ref": BRANCH, "repo": {"full_name": self.repo_of_branch}},
            },
            f"{pull}/reviews": [
                [
                    review | {"user": {"login": "nn-review1[bot]", "type": "Bot"}, "author_association": "NONE", "body": f"Fine.\n{marker}"},
                    review | {"user": {"login": "nn-codex", "type": "User"}, "author_association": "COLLABORATOR", "body": "Fine."},
                ]
            ],
            f"repos/{REPO}/commits/{head}/check-runs": {"check_runs": self.checks},
            f"{pull}/files": [[{"filename": name, "status": "modified"} for name in changed]],
        }
        return json.dumps(answers[path.partition("?")[0]])

    def run_git(self, args, env, cwd) -> str:
        self.git_arguments.append([str(argument) for argument in args])
        return run_git(args, env, cwd)

    def run_git_as_github(self, args, env, cwd) -> str:
        """Send what is meant for GitHub to the scratch repo."""
        return self.run_git([str(self.bare) if "github.com" in str(argument) else argument for argument in args], env, cwd)

    def move(self, **options) -> dict:
        """Run the tool on the PR, and check what is promised of every result."""
        options = {"gh": self.gh, "git": self.run_git, "log_path": self.log, "remote_url": str(self.bare)} | options
        result = push_pull_request_workflows(REPO, 7, TOKEN, **options).to_json()
        result = json.loads(result) if isinstance(result, str) else result
        assert result.keys() == FIELDS and (result["repo"], result["number"]) == (REPO, 7)
        assert result["dry_run"] is options.get("dry_run", False)
        assert bool(result["reasons"]) == (result["output_state"] != "pushed"), result
        assert TOKEN not in json.dumps(result) and TOKEN not in json.dumps(self.git_arguments)
        assert self.tokens_seen <= {TOKEN}
        return result

    def logged(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """The pull request that every test gets a copy of."""
    return PullRequest(tmp_path_factory.mktemp("built")).work.parent


@pytest.fixture
def pr(tmp_path, built) -> PullRequest:
    copy_scratch_repos(built, tmp_path)
    return PullRequest(tmp_path)


def assert_stopped(pr: PullRequest, result: dict, state: str, changed: bool | None = False) -> None:
    assert (result["output_state"], result["changed"]) == (state, changed), result["reasons"]


# The move


def test_the_commit_moves_every_staged_file_and_changes_nothing_else(pr):
    before = pr.files(pr.head)
    result = pr.move()
    assert (result["output_state"], result["changed"], result["branch"], result["reviewed_head"]) == ("pushed", True, BRANCH, pr.head), result["reasons"]
    new = pr.remote_head()
    assert result["pushed_head"] == new and pr.git("rev-parse", f"{new}^@", cwd=pr.bare) == pr.head
    assert sorted(result["moved"]) == sorted(path.replace(STAGED, LIVE) for path in pr.staged)
    kept = {path: details for path, details in before.items() if path not in pr.staged}
    assert pr.files(new) == kept | {path.replace(STAGED, LIVE): before[path] for path in pr.staged}
    assert pr.files(new)[f"{LIVE}/run.sh"].startswith("100755")


def test_the_callers_git_settings_checkout_and_tokens_play_no_part(pr, tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    pr.git("clone", "-q", str(pr.bare), str(checkout), cwd=tmp_path)
    monkeypatch.chdir(checkout)
    for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.setenv(key, "session@example.invalid")
    monkeypatch.setenv("GIT_DIR", str(checkout / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(checkout))
    before = {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()}
    assert pr.move()["changed"] is True
    assert {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()} == before
    assert pr.git("log", "-1", "--format=%an <%ae>|%cn <%ce>", BRANCH, cwd=pr.bare) == f"{AUTHOR}|{AUTHOR}"
    assert pr.tokens_seen == {TOKEN}


def test_a_dry_run_gives_the_result_but_pushes_and_logs_nothing(pr):
    result = pr.move(dry_run=True)
    assert (result["output_state"], result["changed"]) == ("pushed", True), result["reasons"]
    assert len(result["moved"]) == len(pr.staged) and result["reviewed_head"] == pr.head
    assert pr.remote_head() == pr.head and not pr.log.exists()


def test_each_run_that_tries_to_push_adds_one_line_to_the_log(pr):
    result = pr.move()
    [line] = pr.logged()
    assert datetime.fromisoformat(line.pop("at")) and line.pop("tool")
    assert line == result
    assert TOKEN not in pr.log.read_text()


def test_a_link_among_the_staged_files_of_the_commit_before_does_not_matter(pr):
    link = pr.work / STAGED / "link.yml"
    link.symlink_to("ci.yml")
    pr.commit({})
    link.unlink()
    head = pr.commit({})
    pr.push()
    result = pr.move()
    assert (result["output_state"], result["changed"], result["reviewed_head"]) == ("pushed", True, head), result["reasons"]
    assert sorted(result["moved"]) == sorted(path.replace(STAGED, LIVE) for path in pr.staged)


# A move that is already made


@pytest.mark.parametrize("state", ["open", "closed"])
def test_running_it_again_reports_the_move_as_done(pr, state):
    first = pr.move()
    pr.state, pr.checks = state, []
    result = pr.move()
    assert (result["output_state"], result["changed"]) == ("pushed", False)
    assert result["pushed_head"] == first["pushed_head"] == pr.remote_head() and sorted(result["moved"]) == sorted(first["moved"])
    assert len(pr.logged()) == 1


def test_a_later_commit_is_not_taken_for_the_move(pr):
    pr.move()
    later = pr.someone_pushes()
    assert_stopped(pr, pr.move(), "error")  # nothing is staged any more
    assert pr.remote_head() == later


def test_a_commit_that_moves_the_files_and_changes_something_else_is_not_the_move(pr):
    for path in pr.staged:
        moved = pr.work / path.replace(STAGED, LIVE)
        moved.parent.mkdir(parents=True, exist_ok=True)
        (pr.work / path).replace(moved)
    pr.commit({f"{LIVE}/keep.yml": "changed"})
    pr.push()
    assert_stopped(pr, pr.move(), "error")


# Blocked


def test_a_branch_in_another_repo_is_blocked_before_anything_else_is_checked(pr):
    pr.move()
    pr.repo_of_branch, pr.state = "someone/NN", "closed"
    head = pr.remote_head()
    assert_stopped(pr, pr.move(), "blocked")
    assert pr.remote_head() == head


@pytest.mark.parametrize("staged", [True, False])
def test_a_pull_request_that_is_not_ready_is_blocked_before_its_files_are_checked(pr, staged):
    if not staged:
        pr.git("rm", "-rq", STAGED)
        pr.commit({})
        pr.push()
    pr.state = "closed"
    head = pr.remote_head()
    assert_stopped(pr, pr.move(), "blocked")
    assert pr.remote_head() == head and not pr.log.exists()


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_pull_request_closed_by_the_last_look_at_it_is_blocked(pr, dry_run):
    looks = []
    pr.on_gh = lambda path: looks.append(path) if path.endswith("/pulls/7") else None
    assert pr.move(dry_run=True)["output_state"] == "pushed"
    last = len(looks)
    looks.clear()

    def on_gh(path: str) -> None:
        if path.endswith("/pulls/7"):
            looks.append(path)
            if len(looks) == last:
                pr.state = "closed"

    pr.on_gh = on_gh
    assert_stopped(pr, pr.move(dry_run=dry_run), "blocked")
    assert pr.state == "closed" and pr.remote_head() == pr.head


@pytest.mark.parametrize("checks", [[], [{"status": "in_progress", "conclusion": None}], [{"status": "completed", "conclusion": "failure"}]])
def test_a_missing_running_or_failed_check_blocks(pr, checks):
    pr.checks = [{"name": "lint-and-test"} | check for check in checks]
    assert_stopped(pr, pr.move(), "blocked")
    assert pr.remote_head() == pr.head


# Errors


@pytest.mark.parametrize("fault", ["nothing staged", "a symbolic link"])
def test_a_pull_request_whose_staged_files_cannot_be_moved_is_an_error(pr, fault):
    if fault == "nothing staged":
        pr.git("rm", "-rq", STAGED)
    else:
        (pr.work / STAGED / "link.yml").symlink_to("ci.yml")
    head = pr.commit({})
    pr.push()
    assert_stopped(pr, pr.move(), "error")
    assert pr.remote_head() == head


@pytest.mark.parametrize(
    ("settings", "named"),
    [
        (None, ""),
        (SETTINGS | {"github_checks": "sometimes"}, "github_checks"),
        (SETTINGS | {"main_branch": "trunk"}, "main_branch"),
    ],
)
def test_project_settings_that_cannot_be_used_are_an_error_even_if_the_pull_request_is_closed(pr, settings, named):
    pr.settings = settings and json.dumps(settings)
    for pr.state in ("open", "closed"):
        result = pr.move()
        assert_stopped(pr, result, "error")
        reasons = " ".join(result["reasons"])
        assert "project_settings.json" in reasons and named in reasons
    assert pr.remote_head() == pr.head


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_new_commit_during_the_checks_is_an_error_and_is_kept(pr, dry_run):
    later = []

    def on_gh(path: str) -> None:
        if path.endswith("/reviews") and not later:
            pr.answered_head = pr.head  # this answer is still about the old commit
            later.append(pr.someone_pushes())
        elif later and path.endswith("/pulls/7"):
            pr.answered_head = None

    pr.on_gh = on_gh
    assert_stopped(pr, pr.move(dry_run=dry_run), "error")
    assert later == [pr.remote_head()]


def test_a_new_commit_just_before_the_push_is_an_error_and_is_kept(pr):
    later = []

    def git(args, env, cwd) -> str:
        if "push" in args:
            later.append(pr.someone_pushes())
        return pr.run_git(args, env, cwd)

    assert_stopped(pr, pr.move(git=git), "error")
    assert later == [pr.remote_head()]
    assert [line["output_state"] for line in pr.logged()] == ["error"]


def test_a_branch_deleted_just_before_the_push_is_an_error_and_is_not_made_again(pr):
    def git(args, env, cwd) -> str:
        if "push" in args:
            pr.git("update-ref", "-d", f"refs/heads/{BRANCH}", cwd=pr.bare)
        return pr.run_git(args, env, cwd)

    assert_stopped(pr, pr.move(git=git), "error")
    assert pr.git("branch", "--list", BRANCH, cwd=pr.bare) == ""


@pytest.mark.parametrize("failure", [GitError("git broke"), GitTimeoutError("git took too long")])
def test_git_that_fails_or_times_out_before_the_push_is_an_error(pr, failure):
    def git(args, env, cwd) -> str:
        raise failure

    assert_stopped(pr, pr.move(git=git), "error")


@pytest.mark.parametrize(
    ("failure", "arrives", "look_failure", "changed"),
    [
        (GitError("git broke"), False, None, False),
        (GitTimeoutError("git took too long"), False, None, None),
        (GitError("git broke"), True, None, True),
        (GitTimeoutError("git took too long"), True, None, True),
        (GitError("git broke"), False, GitError("no answer"), None),
        (GitError("git broke"), True, GitTimeoutError("no answer in time"), None),
        (GitTimeoutError("git took too long"), True, GitError("no answer"), None),
    ],
)
def test_after_a_push_that_failed_or_timed_out_the_branch_on_github_decides(pr, failure, arrives, look_failure, changed):
    pushed = []

    def git(args, env, cwd) -> str:
        if "push" in args:
            pushed.append(args)
            if arrives:
                pr.run_git(args, env, cwd)
            raise failure
        if pushed and look_failure and "ls-remote" in args:
            raise look_failure
        return pr.run_git(args, env, cwd)

    result = pr.move(git=git)
    assert_stopped(pr, result, "pushed" if changed else "error", changed)
    assert len(pushed) == 1 and (pr.remote_head() != pr.head) is arrives
    if changed:
        assert result["pushed_head"] == pr.remote_head()
    if changed is None:
        assert "git ls-remote" in " ".join(result["reasons"])
    assert [line["changed"] for line in pr.logged()] == [changed]


def test_gh_that_fails_is_an_error(pr):
    pr.gh_failure = GhError("gh broke")
    assert_stopped(pr, pr.move(), "error")


def test_the_default_git_returns_stdout_and_raises_git_error(tmp_path):
    assert run_git(["--version"], dict(os.environ), tmp_path).startswith("git version")
    with pytest.raises(GitError):
        run_git(["rev-parse", "HEAD"], {**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}, tmp_path)


# The command. In this process, only runs that stop before the push, because the log is in the real home folder.


def command(pr: PullRequest, capsys, *arguments: str, mint=None, gh=None) -> tuple[int, dict, list]:
    minted = []

    def mint_token(app, repos, permissions) -> GitHubToken:
        minted.append((app, list(repos), permissions))
        return GitHubToken(app, TOKEN, "2099-01-01T00:00:00Z", permissions, "selected", tuple(repos))

    def git(args, env, cwd) -> str:
        assert "push" not in args
        return pr.run_git_as_github(args, env, cwd)

    code = run_pull_request_workflow_push_cli([REPO, "7", *arguments], gh=gh or pr.gh, git=git, mint_token=mint or mint_token)
    printed = capsys.readouterr()
    assert TOKEN not in printed.out + printed.err and "Traceback" not in printed.err
    assert_no_message_missing(printed.out + printed.err)
    result = json.loads(printed.out)
    assert result.keys() == FIELDS
    assert bool(printed.err) == bool(code)
    return code, result, minted


def test_the_command_asks_for_a_token_for_one_repo_with_only_what_it_needs(pr, capsys):
    code, result, minted = command(pr, capsys, "--dry-run")
    assert (code, result["output_state"], result["dry_run"]) == (0, "pushed", True), result["reasons"]
    [(app, repos, permissions)] = minted
    assert app == "nn-tools" and repos == ["NN"] and pr.tokens_seen == {TOKEN}
    assert permissions == {"contents": "write", "workflows": "write", "pull_requests": "read"}


def test_the_command_exits_1_when_blocked(pr, capsys):
    pr.checks = []
    code, result, _ = command(pr, capsys, "--dry-run")
    assert (code, result["output_state"], result["changed"]) == (1, "blocked", False)


def test_a_token_that_cannot_be_made_is_an_error_before_the_pull_request_is_read(pr, capsys):
    def mint(app, repos, permissions):
        raise GitHubTokenMintError("no key")

    code, result, _ = command(pr, capsys, mint=mint)
    assert (code, result["output_state"], result["changed"]) == (2, "error", False) and not pr.tokens_seen


def test_an_unforeseen_failure_is_an_error_that_may_have_changed_something(pr, capsys):
    def gh(args, env):
        raise RuntimeError("unforeseen")

    code, result, _ = command(pr, capsys, gh=gh)
    assert (code, result["output_state"], result["changed"]) == (2, "error", None)


# Runs the command on a PullRequest, in a process whose home folder is a scratch one.
COMMAND = """
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("tests", sys.argv[1])
tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tests)
pr = tests.PullRequest(Path(sys.argv[2]))
mint = lambda app, repos, permissions: tests.GitHubToken(app, tests.TOKEN, "2099-01-01T00:00:00Z", permissions, "selected", tuple(repos))
sys.exit(tests.run_pull_request_workflow_push_cli([tests.REPO, "7"], gh=pr.gh, git=pr.run_git_as_github, mint_token=mint))
"""


@pytest.mark.parametrize("log_works", [True, False])
def test_the_command_pushes_and_logs_in_the_home_folder(tmp_path, log_works):
    home, folder = tmp_path / "home", tmp_path / "github"
    home.mkdir()
    folder.mkdir()
    log = home / ".local/state/nn-agents/code-review/pull_request_workflow_push.jsonl"
    if not log_works:
        log.mkdir(parents=True)
    done = subprocess.run(
        [sys.executable, "-c", COMMAND, __file__, str(folder)], env={**os.environ, "HOME": str(home)}, capture_output=True, text=True, check=False
    )
    result = json.loads(done.stdout)
    assert "Traceback" not in done.stderr
    if log_works:
        assert (done.returncode, result["output_state"], result["changed"]) == (0, "pushed", True)
        assert json.loads(log.read_text())["pushed_head"] == result["pushed_head"]
    else:
        assert (done.returncode, result["output_state"], result["changed"]) == (2, "error", None)


@pytest.mark.parametrize(("arguments", "code"), [([], 2), ([REPO], 2), ([REPO, "seven"], 2), ([REPO, "7", "--unknown"], 2), (["--help"], 0)])
def test_a_bad_argument_and_help_print_no_json(capsys, arguments, code):
    with pytest.raises(SystemExit) as stopped:
        run_pull_request_workflow_push_cli(arguments)
    printed = capsys.readouterr()
    assert stopped.value.code == code
    if code:
        assert "usage" in printed.err and printed.out == ""


def test_it_runs_as_a_module_and_not_as_a_file():
    done = subprocess.run([sys.executable, "-m", MODULE], capture_output=True, text=True, check=False)
    assert done.returncode == 2 and "usage" in done.stderr and done.stdout == ""
    done = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=False)
    assert done.returncode == 2 and MODULE in done.stdout + done.stderr
