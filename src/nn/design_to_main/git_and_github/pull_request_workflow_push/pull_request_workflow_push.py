"""Push a reviewed PR's staged GitHub Actions workflows into .github/workflows/. Plain code, no model.

No agent token may change .github/workflows/: GitHub refuses such a push without the
Workflows permission, which only the GitHub App nn-tools has (the user, 2026-12-10,
for reviewed CI changes). So a PR proposes each workflow at a staging path,
.github/workflows-staged/NAME.yml, and goes through review like any PR.
Once the PR is ready to merge (pull_request_merge's own readiness checks, without its combined test:
nn-review1's marker approval and another model family's approval of the head commit,
passing checks), this tool:
  - fetches that head commit H1 into a temporary repository;
  - builds one commit on H1 that moves every file under .github/workflows-staged/ to
    the same name under .github/workflows/, byte for byte, and changes nothing else;
  - pushes it to the PR's branch, if that is still at H1, as nn-tools, with a token narrowed
    to the PR's repository and to contents, workflows and pull-request reads.
The new head has no approvals, so the PR is reviewed again (a rename-only diff) and
merged with pull_request_merge as usual. Run again after a push, it reports the
move as done (changed false) instead of failing. Any other use of an nn-tools token
on .github/ is misuse; the push log lets transcript_sweep tell this tool's pushes
from any other.

Output is one JSON object on stdout: output_state "pushed", "blocked" (nothing
changed, with the reasons) or "error". Exit 0 pushed (with --dry-run: would push),
1 blocked, 2 error. Every run that reaches the push appends one JSON line to
~/.local/state/nn-agents/code-review/pull_request_workflow_push.jsonl.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.design_to_main.git_and_github.git_and_github_messages__common import fill_message
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import GhError, GhRunner, read_pull_request_blockers, run_gh
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError, mint_github_token
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES
from nn.tools.unusual_events.unusual_events__common import log_unusual_event

PULL_REQUEST_WORKFLOW_PUSH_TOOL_NAME = "pull_request_workflow_push"
PULL_REQUEST_WORKFLOW_PUSH_COMMAND = "uv run python -m nn.design_to_main.git_and_github.pull_request_workflow_push"
WORKFLOW_STAGING_FOLDER = ".github/workflows-staged/"
WORKFLOW_FOLDER = ".github/workflows/"
WORKFLOW_PUSH_APP = "nn-tools"
# No checks: read. The nn-tools App doesn't hold it, so asking for it fails the mint, and the readiness check doesn't need it:
# NN and nn-gdocs are public, so any token reads their check runs.
WORKFLOW_PUSH_TOKEN_PERMISSIONS = {"contents": "write", "workflows": "write", "pull_requests": "read"}
WORKFLOW_PUSH_LOG = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "pull_request_workflow_push.jsonl"
GIT_TIMEOUT_S = 120
EXIT_CODES = {"pushed": 0, "blocked": 1}

# git(args, env, cwd) -> stdout; raises GitError on failure.
GitRunner = Callable[[list[str], dict[str, str], Path], str]


class GitError(Exception):
    """A git command failed."""


class GitTimeoutError(GitError):
    """A git command did not finish in time, so whether it took effect is unknown."""


class NotAPlainFileError(GitError):
    """A commit stages something that isn't a plain file, so it can't be moved."""


@dataclass
class PullRequestWorkflowPushResult:
    output_state: str  # "pushed", "blocked" or "error"
    repo: str
    number: int
    dry_run: bool = False
    changed: bool | None = False
    reviewed_head: str | None = None
    pushed_head: str | None = None
    branch: str | None = None
    moved: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return asdict(self)


def run_git(args: list[str], env: dict[str, str], cwd: Path) -> str:
    """Run git in cwd and return stdout; raise GitError on failure, GitTimeoutError on timeout."""
    subcommand = next((arg for before, arg in zip(["", *args], args, strict=False) if before != "-c" and arg != "-c"), "")
    try:
        done = subprocess.run(["git", *args], cwd=cwd, env=env, check=False, capture_output=True, text=True, timeout=GIT_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        raise GitTimeoutError(f"git {subcommand} timed out") from exc
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        # A refused push ends with hints; its cause is on the "rejected" and "remote:" lines.
        causes = [line.strip() for line in lines if "rejected" in line or line.startswith("remote:")] or lines[-1:]
        raise GitError(f"git {subcommand} failed: {' | '.join(causes) or 'no output'}")
    return done.stdout


def plan_workflow_moves(tree_listing: str) -> list[tuple[str, str, str, str]]:
    """From `git ls-tree -r -z` output, return (mode, blob, staged path, workflow path) for each staged file."""
    moves = []
    for entry in filter(None, tree_listing.split("\0")):
        meta, _, path = entry.partition("\t")
        mode, kind, blob = meta.split()
        if not path.startswith(WORKFLOW_STAGING_FOLDER):
            continue
        if kind != "blob" or mode not in ("100644", "100755"):
            raise NotAPlainFileError(f"{path} is not a plain file (mode {mode}); stage only workflow files")
        moves.append((mode, blob, path, WORKFLOW_FOLDER + path.removeprefix(WORKFLOW_STAGING_FOLDER)))
    return moves


def fetch_head(remote_url: str, head: str, workdir: Path, env: dict[str, str], git: GitRunner) -> None:
    """Fetch head and its parent into a new repository in workdir."""
    git(["init", "-q"], env, workdir)
    git(["fetch", "-q", "--depth=2", remote_url, head], env, workdir)


def build_workflow_tree(commit: str, workdir: Path, env: dict[str, str], git: GitRunner) -> tuple[str, list[str]] | None:
    """Return the tree of commit with its staged workflows moved into place, and their new paths; None if it stages none."""
    moves = plan_workflow_moves(git(["ls-tree", "-r", "-z", commit], env, workdir))
    if not moves:
        return None
    index_env = {**env, "GIT_INDEX_FILE": str(workdir / "workflow_push.index")}
    git(["read-tree", commit], index_env, workdir)
    for mode, blob, staged, target in moves:
        git(["update-index", "--force-remove", staged], index_env, workdir)
        git(["update-index", "--add", "--cacheinfo", f"{mode},{blob},{target}"], index_env, workdir)
    return git(["write-tree"], index_env, workdir).strip(), [target for _, _, _, target in moves]


def find_done_move(head: str, workdir: Path, env: dict[str, str], git: GitRunner) -> tuple[str, list[str]] | None:
    """If head is already the move of its parent's staged workflows, return (parent, moved paths)."""
    try:
        parent = git(["rev-parse", "--verify", "-q", f"{head}^"], env, workdir).strip()
    except GitError:
        return None
    try:
        built = build_workflow_tree(parent, workdir, env, git)
    except NotAPlainFileError:  # nobody can have moved it, so head isn't the move
        return None
    if built is None or built[0] != git(["rev-parse", f"{head}^{{tree}}"], env, workdir).strip():
        return None
    return parent, built[1]


def build_workflow_commit(head: str, workdir: Path, env: dict[str, str], git: GitRunner) -> tuple[str, list[str]]:
    """Commit on the fetched head its staged workflows moved into place; return the commit and the moved paths.

    Nothing but the moves changes: the blobs are the ones reviewed at head.
    """
    built = build_workflow_tree(head, workdir, env, git)
    if built is None:
        raise GitError(f"the PR stages no files under {WORKFLOW_STAGING_FOLDER}")
    tree, targets = built
    name, email = git(["log", "-1", "--format=%an%x00%ae", head], env, workdir).strip().split("\0")
    ident = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
    message = f"Move the reviewed staged workflows into {WORKFLOW_FOLDER}\n\nReviewed at {head}. {PULL_REQUEST_WORKFLOW_PUSH_TOOL_NAME} moved, unchanged: {', '.join(targets)}\n"
    commit = git(["commit-tree", tree, "-p", head, "-m", message], {**env, **ident}, workdir).strip()
    return commit, targets


def push_commit(commit: str, head: str, branch: str, remote_url: str, workdir: Path, env: dict[str, str], git: GitRunner) -> tuple[bool | None, str]:
    """Push commit, a child of head, to branch if branch is still at head.

    Return whether branch now has it (None if that is unknown), and the reason if not.
    """
    ref = f"refs/heads/{branch}"
    # The token reaches git through a credential helper reading the environment, never an argument.
    helper = '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'
    # The lease refuses a branch that moved or was deleted; a plain push would make a deleted one again.
    push = ["push", "-q", f"--force-with-lease={ref}:{head}", remote_url, f"{commit}:{ref}"]
    try:
        git(["-c", "credential.helper=", "-c", f"credential.helper={helper}", *push], env, workdir)
        return True, ""
    except GitError as exc:
        error = exc
    # The push may have worked although git failed, as when the connection broke before GitHub's answer came.
    try:
        found = git(["ls-remote", remote_url, ref], env, workdir).split()[:1]
    except GitError:
        found = None
    if found == [commit]:
        log_unusual_event(
            "2464ad4fbaad4ed3ae212eed9f866067", "outside_service_failed", "Git reported a failed push that had worked", error, branch=branch, commit=commit[:12]
        )
        return True, ""
    if found is None or isinstance(error, GitTimeoutError):
        return None, fill_message("push_may_have_landed", error=error, branch=branch, remote_url=remote_url, commit=commit)
    return False, f"{error} (the push only adds to {branch} while it is at {head[:7]}, so it fails if the branch moved or was deleted)"


def push_pull_request_workflows(
    repo: str,
    number: int,
    token: str,
    *,
    checks_required: bool = True,
    dry_run: bool = False,
    gh: GhRunner = run_gh,
    git: GitRunner = run_git,
    log_path: Path = WORKFLOW_PUSH_LOG,
    remote_url: str | None = None,
) -> PullRequestWorkflowPushResult:
    """Push the PR's staged workflows into place once its head commit would merge; otherwise report why not."""
    # No GIT_* variable of the calling session reaches git: its author and committer identity, config (such as an agent's
    # credential helper) or GIT_DIR would override this tool's own. build_workflow_commit sets the identity explicitly.
    inherited = {key: value for key, value in os.environ.items() if key not in GITHUB_CREDENTIAL_VARIABLES and not key.startswith("GIT_")}
    env = {**inherited, "GH_TOKEN": token, "GIT_TERMINAL_PROMPT": "0"}
    result = PullRequestWorkflowPushResult(output_state="error", repo=repo, number=number, dry_run=dry_run)
    try:
        pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"], env))
        head, branch = pr["head"]["sha"], pr["head"]["ref"]
        result.reviewed_head, result.branch = head, branch
        if (pr["head"].get("repo") or {}).get("full_name") != repo:
            result.output_state = "blocked"
            result.reasons.append(f"the PR's branch is not in {repo}; only a same-repo branch can be pushed")
            return result
        with tempfile.TemporaryDirectory(prefix="pull_request_workflow_push-") as folder:
            workdir = Path(folder)
            remote_url = remote_url or f"https://github.com/{repo}.git"
            fetch_head(remote_url, head, workdir, env, git)
            done = find_done_move(head, workdir, env, git)
            if done is not None:
                result.output_state, result.reviewed_head, result.pushed_head, result.moved = "pushed", done[0], head, done[1]
                return result
            _, blockers = read_pull_request_blockers(repo, number, env, gh, checks_required=checks_required)
            if blockers:
                result.output_state = "blocked"
                result.reasons = [f"the PR would not merge as it stands: {blocker}" for blocker in blockers]
                return result
            latest = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"], env))
            if latest["head"]["sha"] != head:
                raise GhError(f"PR {number}'s head moved while it was checked; run this again")
            if latest["state"] != "open":
                result.output_state = "blocked"
                result.reasons.append(f"PR {number} was closed while it was checked, so nothing was pushed")
                return result
            commit, result.moved = build_workflow_commit(head, workdir, env, git)
            result.pushed_head = commit
            if dry_run:
                result.output_state, result.changed = "pushed", True
                return result
            result.changed, reason = push_commit(commit, head, branch, remote_url, workdir, env, git)
            if result.changed:
                result.output_state = "pushed"
            else:
                result.reasons.append(reason)
            append_workflow_push_log(log_path, result)
    except (GhError, GitError, json.JSONDecodeError, KeyError, ValueError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))
    return result


def append_workflow_push_log(log_path: Path, result: PullRequestWorkflowPushResult) -> None:
    """Record a push attempt, whatever its outcome, so every nn-tools push to .github/workflows/ can be traced to this tool."""
    record = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "tool": PULL_REQUEST_WORKFLOW_PUSH_TOOL_NAME, **result.to_json()}
    append_json_line(log_path, record)


def run_pull_request_workflow_push_cli(
    argv: list[str] | None = None,
    gh: GhRunner = run_gh,
    git: GitRunner = run_git,
    mint_token: Callable[..., GitHubToken] = mint_github_token,
) -> int:
    parser = ToolArgumentParser(
        tool_name=PULL_REQUEST_WORKFLOW_PUSH_TOOL_NAME,
        prog=PULL_REQUEST_WORKFLOW_PUSH_COMMAND,
        description=(
            f"Exit 0 if pushed (with --dry-run: if it would push), 1 if blocked, 2 on error. Once a PR would merge, moves its files "
            f"under {WORKFLOW_STAGING_FOLDER} into {WORKFLOW_FOLDER} in one new commit and pushes it to the PR's branch as {WORKFLOW_PUSH_APP}."
        ),
    )
    parser.add_argument("repo", help="owner/repo, for example nedsnodes/NN")
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--no-checks-required", action="store_true", help="allow a PR with no status checks (repo has no CI yet)")
    parser.add_argument("--dry-run", action="store_true", help="run every check and build the commit; push nothing")
    args = parser.parse_args(argv)
    try:
        try:
            token = mint_token(WORKFLOW_PUSH_APP, [args.repo.rpartition("/")[2]], WORKFLOW_PUSH_TOKEN_PERMISSIONS).token
        except GitHubTokenMintError as exc:
            result = PullRequestWorkflowPushResult("error", args.repo, args.number, args.dry_run, reasons=[f"can't mint a {WORKFLOW_PUSH_APP} token: {exc}"])
        else:
            result = push_pull_request_workflows(
                args.repo, args.number, token, checks_required=not args.no_checks_required, dry_run=args.dry_run, gh=gh, git=git
            )
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result = PullRequestWorkflowPushResult("error", args.repo, args.number, args.dry_run, changed=None, reasons=[f"unexpected {type(exc).__name__}: {exc}"])
    return print_tool_output(PULL_REQUEST_WORKFLOW_PUSH_TOOL_NAME, result.to_json(), EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{PULL_REQUEST_WORKFLOW_PUSH_TOOL_NAME}: Run the package instead: {PULL_REQUEST_WORKFLOW_PUSH_COMMAND}\n")
    sys.exit(2)
