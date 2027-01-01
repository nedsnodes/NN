"""Do the mechanical Git and GitHub steps of a task: start its branch, and later push it and open its pull request.

Usage, from your own worktree (~/NN-worktrees/AGENT):
    uv run python -m nn.design_to_main.git_and_github.task_to_pull_request start TASK [--dry-run]
    uv run python -m nn.design_to_main.git_and_github.task_to_pull_request open --title TITLE --body-file FILE [--base BRANCH] [--draft] [--dry-run]

In another project, run it from that project's worktree with uv run --project ~/NN python -m ...task_to_pull_request. project_settings.json at
the top of the worktree says what differs between projects: the main branch (main below), the folder of the worktrees, and the setup commands
(uv sync below). There, AGENT is always the name of the worktree's folder, because a project's helpers share one agent's NN_AGENT_NAME.
Without a remote named origin, start branches from the local main branch, and open is blocked. open pushes, so run it there only if the user has said
that the project may be pushed.

start fetches origin, makes AGENT/TASK from origin/main, runs uv sync, and lists the open pull requests, so that you see
whether someone is already on it. On AGENT/TASK already, it only runs uv sync and lists them. Uncommitted changes come along from a detached HEAD, and block the start on a branch.
It also warns if ~/NN is off main or has changed files.
open pushes the branch, never by force, and opens its pull request as the agent's own GitHub account, or reports the
one it already has. --base names the branch a stacked pull request builds on. It refuses if the branch conflicts with main, has nothing to merge (with --draft, an empty
first commit is enough), or gh is signed in as another
account than the worktree's git author, which named_agent_start sets to the agent's account. An agent that acts as its own
GitHub App (NN_GITHUB_APP is set) has no login to compare, so there it checks that the App's token works.
In NN, it refuses a new pull request, unless it is a draft, whose description has no line "Pages: ..." (pages_line__common).

In NN, without NN_AGENT_NAME, which named_agent_start sets, the worktree's folder must be named exactly for the agent.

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
from nn.common.project_settings__common import (
    PROJECT_SETTINGS_FILE_NAME,
    ProjectSettings,
    ProjectSettingsError,
    environment_without_nn_python,
    parse_project_settings,
)
from nn.design_to_main.git_and_github.git_and_github_messages__common import fill_message
from nn.design_to_main.git_and_github.pages_line__common import build_pages_line_step, has_pages_line
from nn.design_to_main.git_and_github.task_to_pull_request.code_writer_rules_trial import draw_and_log
from nn.design_to_main.git_and_github.task_to_pull_request.simplify_new_code_trial import draw_and_log_simplify_new_code

TOOL_NAME = "task_to_pull_request"
GITHUB_APP_VARIABLE = "NN_GITHUB_APP"  # named_agent_github_app sets it
AGENT_NAME_VARIABLE = "NN_AGENT_NAME"  # named_agent_start sets it
TASK_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
COMMAND_TIMEOUT_S = 300

Runner = Callable[..., subprocess.CompletedProcess]


class Blocked(Exception):
    """A rule or the checkout's state is in the way; the message says what to do."""


class CommandFailed(Exception):
    """git, gh or uv failed for a reason this tool doesn't know."""


def first_five(files: list[str]) -> str:
    return ", ".join(files[:5]) + (", ..." if len(files) > 5 else "")


def first_five_uncommitted_files(porcelain: str) -> str:
    """The first five files git status --porcelain lists."""
    return first_five([line.split(maxsplit=1)[1] for line in porcelain.splitlines()])


class Task:
    def __init__(self, cwd: Path, home: Path, environ, run: Runner):
        self.is_github_app = bool(environ.get(GITHUB_APP_VARIABLE))
        self.run = run
        self.environ = environ
        self.worktree = Path(self.output(cwd, "git", "rev-parse", "--show-toplevel"))
        self.main_checkout = Path(self.output(self.worktree, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")).parent
        self.is_nn = self.main_checkout == (home / "NN").resolve()
        self.settings = self.read_settings()
        self.main = self.settings.main_branch
        self.has_origin = "origin" in self.git("remote").split()
        worktrees = (self.main_checkout / self.settings.worktrees).resolve()
        agent_name = (environ.get(AGENT_NAME_VARIABLE) or None) if self.settings.branch_owner_from_session_name else None
        if self.worktree.parent != worktrees and not self.settings.branch_owner_from_session_name:
            raise Blocked(fill_message("not_in_a_projects_worktree", worktree=self.worktree, worktrees=worktrees))
        if self.worktree.parent != worktrees:
            raise Blocked(fill_message("not_in_an_agents_worktree", worktree=self.worktree, own_worktree=worktrees / (agent_name or "AGENT")))
        self.agent = agent_name or self.worktree.name
        before, name, suffix = (self.worktree.name.replace("-", "_") + "_").partition(self.agent.replace("-", "_") + "_")
        if before or not name or re.fullmatch(r"\d+_", suffix):  # AGENT_2 is another agent; AGENT-86-hook is AGENT's
            raise Blocked(fill_message("in_another_agents_worktree", worktree=self.worktree, agent=self.agent, own_worktree=worktrees / self.agent))
        self.branch = self.try_run(self.worktree, "git", "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()

    def read_settings(self) -> ProjectSettings:
        """The settings in the worktree as it is now: start reads them again for the new branch's setup."""
        file = self.worktree / PROJECT_SETTINGS_FILE_NAME
        try:
            return parse_project_settings(file.read_text(encoding="utf-8"))
        except (OSError, ProjectSettingsError) as error:
            raise CommandFailed(fill_message("project_settings_unusable_in_worktree", file=file, error=error)) from error

    def try_run(self, cwd: Path, *command: str, **options) -> subprocess.CompletedProcess:
        return self.run(list(command), cwd=cwd, capture_output=True, text=True, check=False, timeout=COMMAND_TIMEOUT_S, **options)

    def output(self, cwd: Path, *command: str, **options) -> str:
        done = self.try_run(cwd, *command, **options)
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
            raise Blocked(fill_message("unusable_task_name", task=repr(task)))
        if self.has_origin:
            self.git("fetch", "--quiet", "--prune", "origin")
        base = f"origin/{self.main}" if self.has_origin else self.main
        resuming = branch == self.branch
        if not resuming:
            self.check_can_start(branch)
        result = {
            "output_state": "started",
            "changed": not resuming,
            "branch": branch,
            "open_pull_requests": self.open_pull_requests() if self.has_origin else [],
            "warnings": self.shared_checkout_warnings() if self.has_origin else [fill_message("no_remote_to_start_from", branch=self.main)],
        }
        if dry_run:
            return {**result, "planned_actions": ([] if resuming else [f"make {branch} from {base} and switch to it"]) + ["run the setup commands"]}
        if not resuming:
            self.git("switch", "--quiet", "--no-track", "--create", branch, base)
        try:
            for folder, command in self.read_settings().setup:
                self.output(self.worktree / folder, "bash", "-c", command, env=environment_without_nn_python(self.environ))
        except CommandFailed as error:
            raise CommandFailed(fill_message("setup_left_to_do", error=error, branch=branch)) from error
        return result

    def open_pull_requests(self) -> list[dict]:
        return json.loads(self.output(self.worktree, "gh", "pr", "list", "--limit", "100", "--json", "number,title,headRefName"))

    def check_can_start(self, branch: str) -> None:
        if self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
            raise Blocked(fill_message("branch_exists", branch=branch))
        if self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"):
            raise Blocked(fill_message("branch_is_on_github", branch=branch))
        if self.branch and self.git("status", "--porcelain"):
            raise Blocked(fill_message("new_task_with_uncommitted_changes", branch=self.branch))
        if not self.branch and self.git("rev-list", "--count", "HEAD", "--not", "--branches", "--remotes") != "0":
            raise Blocked(fill_message("new_task_would_leave_commits_behind", branch=branch))

    def shared_checkout_warnings(self) -> list[str]:
        if not self.is_nn:  # only ~/NN runs programs that every agent uses
            return []
        on = self.output(self.main_checkout, "git", "rev-parse", "--abbrev-ref", "HEAD")
        changed = self.output(self.main_checkout, "git", "status", "--porcelain")
        warnings = []
        if on != self.main:
            warnings.append(fill_message("shared_checkout_not_on_main", shared=self.main_checkout, branch=on))
        if changed:
            warnings.append(fill_message("shared_checkout_has_changes", shared=self.main_checkout, files=first_five_uncommitted_files(changed)))
        return warnings

    def check_account(self) -> None:
        if self.is_github_app:
            self.output(self.worktree, "gh", "api", "installation/repositories", "--jq", ".total_count")
            return
        login, author = self.output(self.worktree, "gh", "api", "user", "--jq", ".login"), self.git("config", "user.name")
        if login != author:
            raise Blocked(fill_message("wrong_github_account", login=login, author=author))

    def open(self, title: str, body_file: Path, base: str | None, draft: bool, dry_run: bool) -> dict:
        base = base or self.main
        if not self.branch.startswith(f"{self.agent}/"):
            where = f"on {self.branch}" if self.branch else "on no branch"
            raise Blocked(fill_message("pull_request_from_wrong_branch", where=where, agent=self.agent))
        changed = first_five_uncommitted_files(self.git("status", "--porcelain"))
        if changed:
            raise Blocked(fill_message("pull_request_with_uncommitted_changes", files=changed))
        if not self.has_origin:
            raise Blocked(fill_message("no_remote_for_pull_request"))
        self.check_account()
        self.git("fetch", "--quiet", "--prune", "origin")
        if not self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}"):
            raise Blocked(fill_message("base_not_on_github", base=base, main=self.main))
        if self.git("rev-list", "--count", f"origin/{base}..HEAD") == "0":
            raise Blocked(f"{self.branch} has no commit that {base} lacks, so there is nothing to merge")
        merge = self.try_run(self.worktree, "git", "merge-tree", "--write-tree", "--name-only", f"origin/{base}", "HEAD")
        if merge.returncode == 1:
            raise Blocked(fill_message("conflict_with_base", branch=self.branch, base=base))
        if merge.returncode != 0:
            raise CommandFailed(f"git merge-tree failed: {merge.stderr.strip()}")
        if not draft and merge.stdout.split()[0] == self.git("rev-parse", f"origin/{base}^{{tree}}"):  # already squash-merged; a coder's draft starts empty
            raise Blocked(fill_message("changes_already_in_base", base=base, branch=self.branch))
        remote = f"origin/{self.branch}"
        on_github = self.git_says_yes("rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}")
        if on_github and not self.git_says_yes("merge-base", "--is-ancestor", remote, "HEAD"):
            raise Blocked(fill_message("github_has_more_commits", branch=self.branch, remote_branch=remote))
        head = self.git("rev-parse", "HEAD")
        needs_push = not on_github or self.git("rev-parse", remote) != head
        listed = self.output(self.worktree, "gh", "pr", "list", "--head", self.branch, "--state", "open", "--json", "number,url")
        existing = next(iter(json.loads(listed)), None)
        result = {"output_state": "opened", "changed": needs_push or existing is None, "branch": self.branch, "head": head, "pushed": False, "warnings": []}
        if self.settings.pages_line and not existing and not draft and not has_pages_line(body_file.read_text(errors="replace")):
            raise Blocked(fill_message("pages_line_missing", file=body_file, step=build_pages_line_step()))
        if dry_run:
            planned = [f"push {self.branch}"] if needs_push else []
            planned += [] if existing else [f"open a pull request from {self.branch} into {base}"]
            return {**result, "url": existing and existing["url"], "planned_actions": planned}
        self.git("push", "--quiet", "--set-upstream", "origin", f"HEAD:refs/heads/{self.branch}")  # if GitHub has it all, this only sets the upstream
        result["pushed"] = needs_push
        if existing:
            result["warnings"].append(fill_message("pull_request_already_open"))
            url = existing["url"]
            if draft:
                result["warnings"].append(fill_message("draft_option_did_nothing", number=existing["number"]))
        else:
            command = ["gh", "pr", "create", "--head", self.branch, "--base", base, "--title", title, "--body-file", str(body_file.resolve())]
            try:
                url = self.output(self.worktree, *command, *(["--draft"] if draft else [])).splitlines()[-1]
            except CommandFailed as error:
                raise CommandFailed(fill_message("pull_request_not_opened", error=error)) from error
        number = url.rsplit("/", 1)[-1]
        return {
            **result,
            "url": url,
            "next": fill_message("after_pull_request_opened" if self.is_nn else "after_pull_request_opened_in_project", number=number),
        }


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
    start = commands.add_parser("start", help="make the branch AGENT/TASK from the newest main in this worktree")
    start.add_argument("task", help="the TASK in AGENT/TASK, for example rename_commands")
    open_does = "push this branch and open its pull request; in a project other than NN, only if the user has allowed agents to push its branches"
    open_ = commands.add_parser("open", help=open_does, description=open_does)
    open_.add_argument("--title", required=True)
    open_.add_argument("--body-file", type=Path, required=True, help="a file with the description, outside the worktree")
    open_.add_argument("--base", help="the branch a stacked pull request builds on (default: the project's main branch)")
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
        if task.settings.trials and not args.dry_run:
            for draw in (draw_and_log, draw_and_log_simplify_new_code):
                added = draw(args.command, task.agent, result["branch"], home, environ, platform)
                result = {**result, **added, "warnings": result["warnings"] + added.get("warnings", [])}
    except Blocked as error:
        result = {"output_state": "blocked", "changed": False, "reasons": [str(error)]}
    except Exception as error:  # noqa: BLE001 - the tool's one catch-all (tool_writing__runbook §3)
        result = {"output_state": "error", "reasons": [str(error) or repr(error)]}
    return print_tool_output(TOOL_NAME, {**result, "dry_run": args.dry_run}, {"started": 0, "opened": 0, "blocked": 1})


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: run the package instead: uv run python -m nn.design_to_main.git_and_github.task_to_pull_request --help\n")
    sys.exit(2)
