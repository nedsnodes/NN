"""Do the mechanical Git and GitHub steps of a task: start its branch, and later push it and open its pull request.

Usage, from your own worktree (~/NN-worktrees/AGENT):
    uv run python -m nn.design_to_main.git_and_github.task_to_pull_request start TASK [--dry-run]
    uv run python -m nn.design_to_main.git_and_github.task_to_pull_request open --title TITLE --body-file FILE [--base BRANCH] [--draft] [--dry-run]

start fetches origin, makes AGENT/TASK from origin/main, runs uv sync, and lists the open pull requests, so that you see
whether someone is already on it. On AGENT/TASK already, it only runs uv sync and lists them. Uncommitted changes come along from a detached HEAD, and block the start on a branch.
It also warns if ~/NN is off main or has changed files.
open pushes the branch, never by force, and opens its pull request as the agent's own GitHub account, or reports the
one it already has. --base names the branch a stacked pull request builds on. It refuses if the branch conflicts with main, has nothing to merge (with --draft, an empty
first commit is enough), or gh is signed in as another
account than the worktree's git author, which named_agent_start sets to the agent's account. An agent that acts as its own
GitHub App (NN_GITHUB_APP is set) has no login to compare, so there it checks that the App's token works.
It warns, and goes on, if a new pull request seems to change how NN uses Git or GitHub and its description names no Git & GitHub doc.

Without NN_AGENT_NAME, which named_agent_start sets, the worktree's folder must be named exactly for the agent.

Merging is separate: the merge skill.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.design_to_main.git_and_github.task_to_pull_request.code_writer_rules_trial import draw_and_log

TOOL_NAME = "task_to_pull_request"
GITHUB_APP_VARIABLE = "NN_GITHUB_APP"  # named_agent_github_app sets it
AGENT_NAME_VARIABLE = "NN_AGENT_NAME"  # named_agent_start sets it
TASK_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
COMMAND_TIMEOUT_S = 300
GIT_DOCS = ("git_and_github_rules", "merge__HLD", "github_accounts_and_tokens__HLD")  # those that the reviewers accept
NEW_GIT_DOC = "code_review__HLD"  # counts as named, but isn't offered until the review prompts accept it: then move it to GIT_DOCS
MERGE_SKILL = ".agents/skills/merge"  # a pull request that updates it needs to name no doc
GIT_PATHS = (
    ".github",
    ".gitignore",
    ".agents/skills/git-and-github",
    "src/nn/design_to_main",
    "src/nn/identity_and_security/github_*",
    "src/nn/identity_and_security/docs/github_*",
)
NOT_TESTS = ":!*/tests/*"
# A changed line that runs git or gh, as a list of arguments or as text. git diff -G reads it.
GIT_COMMAND = (
    r"""["'](git|gh)["'], ?["']|"""
    r"(git( +(-[Cc] +[^ ]+|--?[a-z-]+(=[^ ]+)?))* +(push|merge|rebase|worktree|switch|checkout|branch|commit|fetch|pull|clone|reset|stash|clean|config)"
    r"|gh (pr|api|run|workflow|auth|repo))([^a-z-]|$)"
)

Runner = Callable[..., subprocess.CompletedProcess]


class Blocked(Exception):
    """A rule or the checkout's state is in the way; the message says what to do."""


class CommandFailed(Exception):
    """git, gh or uv failed for a reason this tool doesn't know."""


def first_five(files: list[str]) -> str:
    return ", ".join(files[:5]) + (", ..." if len(files) > 5 else "")


def changed_files(porcelain: str) -> str:
    """The first five files git status --porcelain lists."""
    return first_five([line.split(maxsplit=1)[1] for line in porcelain.splitlines()])


class Task:
    def __init__(self, cwd: Path, home: Path, environ, run: Runner):
        agent_name = environ.get(AGENT_NAME_VARIABLE) or None
        self.is_github_app = bool(environ.get(GITHUB_APP_VARIABLE))
        self.run = run
        self.shared = home / "NN"
        self.worktree = Path(self.output(cwd, "git", "rev-parse", "--show-toplevel"))
        worktrees = home / "NN-worktrees"
        if self.worktree.parent != worktrees:
            raise Blocked(f"{self.worktree} is not an agent's worktree. Run this again from your own: cd {worktrees / (agent_name or 'AGENT')}")
        self.agent = agent_name or self.worktree.name
        before, name, suffix = (self.worktree.name.replace("-", "_") + "_").partition(self.agent.replace("-", "_") + "_")
        if before or not name or re.fullmatch(r"\d+_", suffix):  # AGENT_2 is another agent; AGENT-86-hook is AGENT's
            raise Blocked(f"{self.worktree} is another agent's worktree; you are {self.agent}. Run this again from your own: cd {worktrees / self.agent}")
        self.branch = self.try_run(self.worktree, "git", "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()

    def try_run(self, cwd: Path, *command: str) -> subprocess.CompletedProcess:
        return self.run(list(command), cwd=cwd, capture_output=True, text=True, check=False, timeout=COMMAND_TIMEOUT_S)

    def output(self, cwd: Path, *command: str) -> str:
        done = self.try_run(cwd, *command)
        if done.returncode != 0:
            raise CommandFailed(f"{' '.join(command[:3])} failed in {cwd}: {(done.stderr or done.stdout).strip()}")
        return done.stdout.strip()

    def git(self, *arguments: str) -> str:
        return self.output(self.worktree, "git", *arguments)

    def git_says_yes(self, *arguments: str) -> bool:
        return self.try_run(self.worktree, "git", *arguments).returncode == 0

    def start(self, task: str, dry_run: bool) -> dict:
        branch = f"{self.agent}/{task}"
        if not TASK_NAME.fullmatch(task):
            raise Blocked(f"{task!r} can't be a task name: use lowercase letters, digits, _ and -, without the agent's name")
        self.git("fetch", "--quiet", "--prune", "origin")
        resuming = branch == self.branch
        if not resuming:
            self.check_can_start(branch)
        result = {
            "output_state": "started",
            "changed": not resuming,
            "branch": branch,
            "open_pull_requests": json.loads(self.output(self.worktree, "gh", "pr", "list", "--limit", "100", "--json", "number,title,headRefName")),
            "warnings": self.shared_checkout_warnings(),
        }
        if dry_run:
            return {**result, "planned_actions": ([] if resuming else [f"make {branch} from origin/main and switch to it"]) + ["run uv sync"]}
        if not resuming:
            self.git("switch", "--quiet", "--no-track", "--create", branch, "origin/main")
        try:
            self.output(self.worktree, "uv", "sync", "--quiet")
        except CommandFailed as error:
            raise CommandFailed(f"{error}. You are on {branch}, and only uv sync is left: run it, or this command, again.") from error
        return result

    def check_can_start(self, branch: str) -> None:
        if self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
            raise Blocked(f"{branch} already exists. To go on with it: git switch {branch}. For a new task, choose another name.")
        if self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"):
            raise Blocked(f"{branch} is already on GitHub. To go on with it: git switch {branch}. For a new task, choose another name.")
        if self.branch and self.git("status", "--porcelain"):
            raise Blocked(f"{self.branch} has uncommitted changes. Commit them there, then run this again.")
        if not self.branch and self.git("rev-list", "--count", "HEAD", "--not", "--branches", "--remotes") != "0":
            raise Blocked(f"your detached HEAD has commits that no branch has, and this would leave them behind. To keep them: git switch --create {branch}")

    def shared_checkout_warnings(self) -> list[str]:
        if not self.shared.is_dir():
            return []
        on = self.output(self.shared, "git", "rev-parse", "--abbrev-ref", "HEAD")
        changed = self.output(self.shared, "git", "status", "--porcelain")
        warnings = []
        if on != "main":
            warnings.append(f"{self.shared} is on {on}, not main. Tell git_and_github_manager; don't fix it yourself, since someone may be using it.")
        if changed:
            warnings.append(
                f"{self.shared} has changed files ({changed_files(changed)}). If you made them, move them to your worktree; if not, tell git_and_github_manager."
            )
        return warnings

    def check_account(self) -> None:
        if self.is_github_app:
            self.output(self.worktree, "gh", "api", "installation/repositories", "--jq", ".total_count")
            return
        login, author = self.output(self.worktree, "gh", "api", "user", "--jq", ".login"), self.git("config", "user.name")
        if login != author:
            raise Blocked(
                f"gh is signed in as {login}, but this worktree's git author is {author}, so the pull request would be under the wrong account. "
                f"Set GH_TOKEN to {author}'s own token for this command, and run it again."
            )

    def git_doc_warnings(self, base: str, description: str) -> list[str]:
        """A reminder if the branch seems to change how NN uses Git or GitHub and the description names no Git & GitHub doc."""
        if any(doc in description for doc in (*GIT_DOCS, NEW_GIT_DOC)):
            return []

        def changed(*arguments: str) -> list[str]:
            return self.git("-c", "core.quotePath=false", "diff", "--name-only", *arguments, NOT_TESTS).splitlines()

        branch_changes = f"origin/{base}...HEAD"
        by_path = changed(branch_changes, "--", *GIT_PATHS)
        by_command = changed("-G", GIT_COMMAND, branch_changes, "--", ":!*.md", ":!*.json", ":!experiments")
        files = list(dict.fromkeys(by_path + by_command))
        if not files or changed(branch_changes, "--", MERGE_SKILL):
            return []
        warning = (
            f"this pull request may change how NN uses Git or GitHub, because it changes {first_five(files)}, "
            "and its description names no Git & GitHub doc. This is only a reminder: it stopped nothing.\n"
            "If it does change that (branches, worktrees, commits, merging, reviews, CI, or GitHub accounts and tokens), do this before you ask for "
            f"reviews, or they send it back: update the Google Doc that it makes out of date ({', '.join(GIT_DOCS[:-1])} or {GIT_DOCS[-1]}), "
            "and name that doc in the description. If the pull request is already open, gh pr edit NUMBER --body-file FILE changes its description.\n"
            "If it doesn't change that, do nothing."
        )
        return [warning]

    def open(self, title: str, body_file: Path, base: str, draft: bool, dry_run: bool) -> dict:
        if not self.branch.startswith(f"{self.agent}/"):
            where = f"on {self.branch}" if self.branch else "on no branch"
            raise Blocked(f"you are {where}, not on a branch named {self.agent}/TASK. To make one from here: git switch --create {self.agent}/TASK")
        changed = changed_files(self.git("status", "--porcelain"))
        if changed:
            raise Blocked(
                f"there are uncommitted changes, which the pull request would lack: {changed}. "
                "Commit them, or move them out of the worktree (the description file too, if it is one of them), then run this again."
            )
        self.check_account()
        self.git("fetch", "--quiet", "--prune", "origin")
        if not self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}"):
            raise Blocked(f"GitHub has no branch {base} to build on. Name one it has with --base, or leave --base out for main.")
        if self.git("rev-list", "--count", f"origin/{base}..HEAD") == "0":
            raise Blocked(f"{self.branch} has no commit that {base} lacks, so there is nothing to merge")
        merge = self.try_run(self.worktree, "git", "merge-tree", "--write-tree", "--name-only", f"origin/{base}", "HEAD")
        if merge.returncode == 1:
            raise Blocked(
                f"{self.branch} conflicts with {base}. Run git merge origin/{base}, resolve and commit, then run this again. Don't rebase pushed commits."
            )
        if merge.returncode != 0:
            raise CommandFailed(f"git merge-tree failed: {merge.stderr.strip()}")
        if not draft and merge.stdout.split()[0] == self.git("rev-parse", f"origin/{base}^{{tree}}"):  # already squash-merged; a coder's draft starts empty
            raise Blocked(f"{base} already has everything {self.branch} changes, so there is nothing to merge. For new work: start TASK.")
        remote = f"origin/{self.branch}"
        on_github = self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}")
        if on_github and not self.git_says_yes("merge-base", "--is-ancestor", remote, "HEAD"):
            raise Blocked(f"GitHub's {self.branch} has commits yours lacks. Run git merge {remote}, then run this again. Never force-push.")
        head = self.git("rev-parse", "HEAD")
        needs_push = not on_github or self.git("rev-parse", remote) != head
        listed = self.output(self.worktree, "gh", "pr", "list", "--head", self.branch, "--state", "open", "--json", "number,url")
        existing = next(iter(json.loads(listed)), None)
        result = {"output_state": "opened", "changed": needs_push or existing is None, "branch": self.branch, "head": head, "pushed": False, "warnings": []}
        if not existing:
            result["warnings"] += self.git_doc_warnings(base, body_file.read_text(errors="replace"))
        if dry_run:
            planned = [f"push {self.branch}"] if needs_push else []
            planned += [] if existing else [f"open a pull request from {self.branch} into {base}"]
            return {**result, "url": existing and existing["url"], "planned_actions": planned}
        self.git("push", "--quiet", "--set-upstream", "origin", f"HEAD:refs/heads/{self.branch}")  # if GitHub has it all, this only sets the upstream
        result["pushed"] = needs_push
        if existing:
            result["warnings"].append("the pull request was already open, so its title, description and base are unchanged; gh pr edit changes them")
            url = existing["url"]
            if draft:
                result["warnings"].append(f"--draft did nothing, for the same reason; to make it a draft: gh pr ready {existing['number']} --undo")
        else:
            command = ["gh", "pr", "create", "--head", self.branch, "--base", base, "--title", title, "--body-file", str(body_file.resolve())]
            try:
                url = self.output(self.worktree, *command, *(["--draft"] if draft else [])).splitlines()[-1]
            except CommandFailed as error:
                raise CommandFailed(f"{error}. The branch is pushed; run this again to open its pull request.") from error
        number = url.rsplit("/", 1)[-1]
        return {**result, "url": url, "next": f"get it reviewed, then merge it, as the merge skill says: PR {number}"}


def run_task_to_pull_request_cli(
    argv: list[str] | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
    environ=os.environ,
    run: Runner = subprocess.run,
    platform: str = sys.platform,
) -> int:
    parser = ToolArgumentParser(
        prog=TOOL_NAME,
        tool_name=TOOL_NAME,
        description="Start a task's branch, or push it and open its pull request. Exit 0 if done, 1 if something is in the way, 2 if it could not tell.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="make the branch AGENT/TASK from origin/main in this worktree")
    start.add_argument("task", help="the TASK in AGENT/TASK, for example rename_commands")
    open_ = commands.add_parser("open", help="push this branch and open its pull request")
    open_.add_argument("--title", required=True)
    open_.add_argument("--body-file", type=Path, required=True, help="a file with the description, outside the worktree")
    open_.add_argument("--base", default="main", help="the branch a stacked pull request builds on (default main)")
    open_.add_argument("--draft", action="store_true", help="for work that waits on the user's decision, or a job that starts with an empty first commit")
    for command in (start, open_):
        command.add_argument("--dry-run", action="store_true", help="check everything and change nothing (it still fetches)")
    args = parser.parse_args(argv)
    if args.command == "open" and not args.body_file.is_file():
        parser.error(f"--body-file {args.body_file} is not a file")
    home = home or Path.home()
    try:
        task = Task(cwd or Path.cwd(), home, environ, run)
        result = task.start(args.task, args.dry_run) if args.command == "start" else task.open(args.title, args.body_file, args.base, args.draft, args.dry_run)
        if not args.dry_run:
            added = draw_and_log(args.command, task.agent, result["branch"], home, environ, platform)
            result = {**result, **added, "warnings": result["warnings"] + added.get("warnings", [])}
    except Blocked as error:
        result = {"output_state": "blocked", "changed": False, "reasons": [str(error)]}
    except Exception as error:  # noqa: BLE001 - the tool's one catch-all (tool_writing__runbook §3)
        result = {"output_state": "error", "reasons": [str(error) or repr(error)]}
    return print_tool_output(TOOL_NAME, {**result, "dry_run": args.dry_run}, {"started": 0, "opened": 0, "blocked": 1})


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: run the package instead: uv run python -m nn.design_to_main.git_and_github.task_to_pull_request --help\n")
    sys.exit(2)
