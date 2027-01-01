#!/usr/bin/python3 -I
"""The merge gate's launcher: the only command agents may run as the Unix user nn-merge-gate, which alone can read
the private keys of the GitHub Apps nn-review1 (posts the review that lets a PR merge) and nn-merge (merges), and
the tokens of the GitHub users nn-codex and nn-agy (post codex's and agy's reviews, which count as the other model
family's approval).

Usage (from any agent session on ned-box):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate claude_review NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex_review NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy_review NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate run_reviews NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review_replay NUMBER --head SHA [--effort LEVEL] [--repo OWNER/REPO]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate_app_keys [ROLE]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate_agy_sign_in
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate store_codex_token [--dry-run] < TOKEN_FILE    (only the user runs this one)
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate store_agy_token [--dry-run] < TOKEN_FILE    (only the user runs this one)
Old names still work, because running sessions and some programs use them: review for claude_review, needed-reviews for
run_reviews, and the other names with - for _.

merge_gate_install copies this file, root-owned, to /usr/local/bin/nn-merge-gate, and a sudoers rule lets nedlern
run exactly that file as nn-merge-gate. Agents keep passwordless sudo, so this guards against accidents (an agent
minting nn-review1 by hand and approving with no review), not against a determined agent (NN GitHub Accounts and
Tokens__hld). It is stdlib only and imports nothing from the repo, so a PR can't change it until it is reinstalled.

Each run:
  1. Checks it runs as nn-merge-gate, and accepts only the subcommands above, a numeric PR and a repo of
     MERGE_GATE_ORGANIZATION, by default MERGE_GATE_REPO: nothing else reaches the tools (no --repo-dir, --config or --app).
     Whether our Apps may use the repo, and whether it has its project_settings.json, the tools find out themselves.
  2. Takes a lock per subcommand and PR, so the same PR is never reviewed or merged twice at once.
  3. Fetches origin/main into its NN clone and adds a fresh detached worktree at it, so every run uses main's code
     as it is now, and runs never share a checkout; uv sync gives the worktree its own .venv.
     For claude_review and review_replay of another repo, it also prepares an empty clone of that repo in ~/repos, which stays. The tool
     fetches into it with its own token, because the launcher has none and the repo may be private. NN's PRs are fetched into the worktree.
  4. Runs the tool there with python -P, with a clean environment (HOME, PATH, LANG; no GH_TOKEN, GITHUB_TOKEN or
     GH_HOST, whatever sudo passes): pull_request_mini_agent_review,
     pull_request_merge --app nn-merge, pull_request_mini_agent_review --review_past_commit (review_replay: how deeply the gate's own claude and
     login review a commit at a given effort; it posts nothing and adds nothing to the review log), pull_request_second_family_review (codex_review: with
     the token in MERGE_GATE_CODEX_TOKEN_FILE and the gate's own codex login in ~/.codex; agy_review: with the token in
     MERGE_GATE_AGY_TOKEN_FILE and the gate's own agy sign-in, which agy finds and checks itself), pull_request_needed_reviews (which decides which reviews the PR needs now and
     starts each by calling this launcher, so each has a run, lock and login of its own), github_account_token_store (store_codex_token and store_agy_token: it reads the
     account's new token from the launcher's stdin and writes MERGE_GATE_CODEX_TOKEN_FILE or MERGE_GATE_AGY_TOKEN_FILE), or merge_gate_app_keys_validate. The tool's output and exit code pass through.
  5. Removes the worktree, unless the tool ran out of time and may still use it. Each run holds a lock on its worktree
     that lasts until its tool ends, and step 3 deletes every worktree that nobody holds: a stopped or killed run leaves one.
When an agent stops its merge command, sudo passes the SIGTERM on to this launcher, which passes it on to the merge tool:
the merge ends if it hasn't begun to merge, and the launcher waits for it. The other commands' tools go on without the
launcher, and keep the lock until they end. At merge's time limit the launcher stops the merge tool in the same way.
validate_agy_sign_in does only steps 1 and 2. It then asks agy itself whether Google still accepts the gate's sign-in.

claude_review and review_replay need the gate's own claude sign-in, MERGE_GATE_CLAUDE_SIGN_IN_FILE (merge_gate_install says how
it is made). claude reads and refreshes it itself, in place and under its own lock, so runs at the same time share one
refresh; the launcher never reads, copies or passes it on. If the file is missing, or others could read or change it, the
run stops.

Its own errors print one JSON object (output_state error) on stdout and exit 2.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from typing import NoReturn

MERGE_GATE_USER = "nn-merge-gate"
MERGE_GATE_LAUNCHER_PATH = Path("/usr/local/bin/nn-merge-gate")
MERGE_GATE_COMMAND = f"sudo -n -u {MERGE_GATE_USER} {MERGE_GATE_LAUNCHER_PATH}"
MERGE_GATE_ORGANIZATION = "nedsnodes"  # all NN Apps are installed there
MERGE_GATE_REPO = f"{MERGE_GATE_ORGANIZATION}/NN"
MERGE_GATE_ROLES = ("nn-merge", "nn-review1")
MERGE_GATE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
MERGE_GATE_TIMEOUT_S = {
    "claude_review": 3600,
    "review_replay": 3600,
    "merge": 2700,
    "codex_review": 3600,
    "agy_review": 3600,
    "run_reviews": 7500,  # it may run a review twice, each for up to its own limit above
    "validate_app_keys": 300,
    "validate_agy_sign_in": 60,
    "store_codex_token": 300,
    "store_agy_token": 300,
}
MERGE_GATE_SETUP_TIMEOUT_S = 600
# How long a merge tool that was stopped at its time limit may take to end: if it has begun to merge, it finishes that first.
MERGE_GATE_MERGE_END_TIMEOUT_S = 600
# The other names with - instead of _ are old names too.
MERGE_GATE_OLD_NAMES = {"review": "claude_review", "needed-reviews": "run_reviews"}
# The gate's claude sign-in, relative to its home; claude_review needs it, merge doesn't. claude itself owns the file.
MERGE_GATE_CLAUDE_SIGN_IN_FILE = Path(".claude") / ".credentials.json"
# The GitHub user nn-codex's fine-grained token, relative to the gate's home; only codex_review reads it.
MERGE_GATE_CODEX_TOKEN_FILE = Path(".config") / "nn-codex" / "github-token"
# The same for nn-agy's token.
MERGE_GATE_AGY_TOKEN_FILE = Path(".config") / "nn-agy" / "github-token"
# Each command that stores a GitHub user's new token: the user and its token's file.
MERGE_GATE_TOKEN_STORES = {
    "store_codex_token": ("nn-codex", MERGE_GATE_CODEX_TOKEN_FILE),
    "store_agy_token": ("nn-agy", MERGE_GATE_AGY_TOKEN_FILE),
}
# How agy's last line starts when it has no sign-in or Google rejects it (agy 1.6.4). When it can't reach Google, it says "could not verify" instead.
MERGE_GATE_AGY_NOT_SIGNED_IN = "Error: not signed in"
# Each second-family review: its reviewer, the login files it needs (its GitHub token first), and what they are. agy's
# sign-in isn't listed, because agy chooses its file's name: validate_agy_sign_in checks it.
MERGE_GATE_SECOND_FAMILY_REVIEWS = {
    "codex_review": (
        "codex",
        (MERGE_GATE_CODEX_TOKEN_FILE, Path(".codex") / "auth.json"),
        "the nn-codex token and the gate's own codex login",
    ),
    "agy_review": (
        "agy",
        (MERGE_GATE_AGY_TOKEN_FILE,),
        "the nn-agy token",
    ),
}
MERGE_GATE_TOOL_NAME = "merge_gate_launch"

Runner = Callable[..., subprocess.CompletedProcess]


class MergeGateError(Exception):
    """A step of the launcher failed; the message says what to do."""


class MergeGateArgumentParser(argparse.ArgumentParser):
    """argparse, with its usage and error lines on stderr naming the launcher, exiting 2."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{MERGE_GATE_TOOL_NAME}: error: {message}\n")


def print_merge_gate_error(reason: str) -> None:
    json.dump({"output_state": "error", "tool": MERGE_GATE_TOOL_NAME, "reasons": [reason]}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    print(f"{MERGE_GATE_TOOL_NAME}: error: {reason}", file=sys.stderr)


def read_merge_gate_subcommand(name: str) -> str:
    """The subcommand's current name, so that an old name takes the same lock and limits."""
    current = MERGE_GATE_OLD_NAMES.get(name, name.replace("-", "_"))
    return current if current in MERGE_GATE_TIMEOUT_S else name


def pass_merge_stop_on(_signal_number: int, _frame: FrameType | None) -> None:
    """On a SIGTERM, or at merge's time limit, send SIGTERM to the launcher's process group, which holds uv and the merge tool.
    The launcher itself goes on, to wait for them."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.killpg(0, signal.SIGTERM)


def parse_merge_gate_repo(text: str) -> str:
    if not re.fullmatch(rf"{MERGE_GATE_ORGANIZATION}/[\w.-]+", text, re.ASCII):
        raise argparse.ArgumentTypeError(f"the merge gate serves only repos of {MERGE_GATE_ORGANIZATION}, such as {MERGE_GATE_REPO} (got {text!r})")
    return MERGE_GATE_REPO if text.lower() == MERGE_GATE_REPO.lower() else text


def build_merge_gate_parser() -> MergeGateArgumentParser:
    parser = MergeGateArgumentParser(
        prog=MERGE_GATE_COMMAND,
        allow_abbrev=False,
        description="Exit code: the tool's own (claude_review: 0 approve, 1 changes requested or not reviewed; merge: 0 merged, 1 blocked; "
        "codex_review and agy_review: 0 approve, 1 changes requested or not reviewed; run_reviews: 0 all approve or, with --dry-run, planned, 1 changes requested, incomplete, not open or too large; review_replay: 0 answered; validate_app_keys: 0 valid, 1 invalid; "
        "validate_agy_sign_in: 0 signed in, 1 not signed in; store_codex_token and store_agy_token: 0 stored, 1 refused), or 2 on error. "
        + __doc__.split("\n\n")[0],
    )
    sub = parser.add_subparsers(dest="subcommand", required=True, parser_class=MergeGateArgumentParser)
    for name, what in (
        ("claude_review", "review a PR as nn-review1"),
        ("merge", "merge a PR as nn-merge"),
        ("codex_review", "review a PR with codex as nn-codex"),
        ("agy_review", "review a PR with agy as nn-agy"),
        ("run_reviews", "run every review that a PR needs now, at the same time; agy's may still run after the command has ended"),
    ):
        p = sub.add_parser(name, help=what, description=what, allow_abbrev=False)
        p.add_argument("number", type=int, help="PR number")
        p.add_argument("--repo", default=MERGE_GATE_REPO, type=parse_merge_gate_repo, metavar="OWNER/REPO", help=f"the PR's repo (default: {MERGE_GATE_REPO})")
        p.add_argument("--dry-run", action="store_true", help="say what the tool would do; post and merge nothing")
    p = sub.add_parser(
        "review_replay", help="review one commit of a PR to measure the reviewer; posts nothing and adds nothing to the review log", allow_abbrev=False
    )
    p.add_argument("number", type=int, help="PR number, open or merged")
    p.add_argument("--head", required=True, metavar="SHA", help="the commit to review (full SHA)")
    p.add_argument("--effort", choices=MERGE_GATE_EFFORTS, help="claude's effort (default: claude's own default)")
    p.add_argument("--repo", default=MERGE_GATE_REPO, type=parse_merge_gate_repo, metavar="OWNER/REPO", help=f"the PR's repo (default: {MERGE_GATE_REPO})")
    p = sub.add_parser("validate_app_keys", help="mint each gate App's token to show its key works (read-only)", allow_abbrev=False)
    p.add_argument("role", nargs="?", choices=MERGE_GATE_ROLES, help="one App (default: both)")
    sub.add_parser("validate_agy_sign_in", help="ask agy whether the gate's agy sign-in still works (read-only)", allow_abbrev=False)
    for name, (account, _token_file) in MERGE_GATE_TOKEN_STORES.items():
        p = sub.add_parser(name, help=f"store the {account} token given on stdin, once GitHub accepts it; only the user runs this", allow_abbrev=False)
        p.add_argument("--dry-run", action="store_true", help="check the token with GitHub, but store nothing")
    return parser


def find_merge_gate_clone(repo: str, worktree: Path, home: Path) -> Path:
    """Where a review by Claude fetches the PR."""
    return worktree if repo == MERGE_GATE_REPO else home / "repos" / repo.replace("/", "-")


def build_merge_gate_tool_command(args: argparse.Namespace, worktree: Path, home: Path) -> list[str]:
    """The tool command one run executes inside worktree (NN's code at origin/main)."""
    if args.number is not None and args.number <= 0:
        raise MergeGateError(f"PR number {args.number} is not a positive number")
    dry_run = ["--dry-run"] if getattr(args, "dry_run", False) else []
    python = ["uv", "run", "--frozen", "--project", str(worktree), "python", "-P", "-m"]
    if args.subcommand in ("claude_review", "review_replay"):
        replay = []
        if args.subcommand == "review_replay":
            replay = [f"--review_past_commit={args.head}", *([f"--effort={args.effort}"] if args.effort else [])]
        return [
            *python,
            "nn.design_to_main.code_review.pull_request_mini_agent_review",
            str(args.number),
            "--repo",
            args.repo,
            "--repo-dir",
            str(find_merge_gate_clone(args.repo, worktree, home)),
            *replay,
            *dry_run,
        ]
    if args.subcommand in MERGE_GATE_SECOND_FAMILY_REVIEWS:
        reviewer, (token_file, *_logins), _what = MERGE_GATE_SECOND_FAMILY_REVIEWS[args.subcommand]
        return [
            *python,
            "nn.design_to_main.code_review.pull_request_second_family_review",
            "--reviewer",
            reviewer,
            str(args.number),
            "--repo",
            args.repo,
            "--token-file",
            str(home / token_file),
            *dry_run,
        ]
    if args.subcommand == "merge":
        return [*python, "nn.design_to_main.merge.pull_request_merge", args.repo, str(args.number), "--app", "nn-merge", *dry_run]
    if args.subcommand == "run_reviews":
        return [*python, "nn.design_to_main.code_review.pull_request_needed_reviews", str(args.number), "--repo", args.repo, *dry_run]
    if args.subcommand in MERGE_GATE_TOKEN_STORES:
        account, token_file = MERGE_GATE_TOKEN_STORES[args.subcommand]
        return [*python, "nn.identity_and_security.github_account_token_store", *dry_run, "--token_file", str(home / token_file), account]
    return [*python, "nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate", *([args.role] if args.role else [])]


def check_merge_gate_claude_sign_in(home: Path) -> None:
    """Refuse a missing or unsafe claude sign-in. It is judged by the file alone, never its content: claude may be rewriting it."""
    sign_in = home / MERGE_GATE_CLAUDE_SIGN_IN_FILE
    try:
        found = sign_in.lstat()
    except FileNotFoundError:
        raise MergeGateError(
            f"the merge gate isn't signed in to Claude ({sign_in} is missing), so nn-review1 can't review any PR until the user signs it in again: "
            "tell nn-leader now. This is the gate's own sign-in, so signing in as yourself doesn't help; merge_gate_install.py says how it is made"
        ) from None
    if not stat.S_ISREG(found.st_mode) or found.st_uid != os.geteuid() or found.st_mode & 0o077 or sign_in.parent.stat().st_mode & 0o022:
        raise MergeGateError(
            f"others could read or change the gate's claude sign-in {sign_in}: it must be a plain file owned by {MERGE_GATE_USER} with mode 600, "
            "in a folder only its owner can write; tell nn-leader"
        )


def build_merge_gate_environment(home: Path) -> dict[str, str]:
    """A clean environment: nothing from the caller (sudo resets it anyway), so no caller token reaches the tools."""
    return {
        "HOME": str(home),
        "USER": MERGE_GATE_USER,
        "LOGNAME": MERGE_GATE_USER,
        "PATH": f"{home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
    }


def build_merge_gate_lock_name(args: argparse.Namespace) -> str:
    if args.number is None:
        return args.subcommand
    repo = args.repo if args.repo == MERGE_GATE_REPO else args.repo.lower()  # GitHub takes names in any case
    return f"{args.subcommand}-{repo.replace('/', '-')}-{args.number}"


def run_merge_gate_setup_step(runner: Runner, cmd: list[str], env: dict[str, str], what: str) -> subprocess.CompletedProcess:
    try:
        # In the gate's home, because the caller's folder may be deleted meanwhile.
        # The launcher's stdin is for the tool alone: that of store_codex_token and store_agy_token holds a token.
        done = runner(cmd, env=env, cwd=env["HOME"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=MERGE_GATE_SETUP_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MergeGateError(f"couldn't {what}: {type(exc).__name__}: {exc}") from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        raise MergeGateError(f"couldn't {what} (exit {done.returncode}: {detail[-1] if detail else 'no message'})")
    return done


def delete_ended_merge_gate_worktrees(runs: Path) -> None:
    """Delete each worktree whose run has ended without removing it. A run that still goes on holds the lock on its worktree."""
    for worktree in runs.glob("checkout-*"):
        try:
            folder = os.open(worktree, os.O_RDONLY)
        except FileNotFoundError:  # its own run has just removed it
            continue
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            shutil.rmtree(worktree, ignore_errors=True)
        except BlockingIOError:
            pass
        finally:
            os.close(folder)


def add_merge_gate_worktree(runner: Runner, home: Path, env: dict[str, str]) -> tuple[Path, int]:
    """Fetch main into the gate's NN clone and add a fresh detached worktree at origin/main (under a short lock, since
    concurrent fetches into one clone can collide), then give it its own .venv. Returns the worktree and the open folder
    that holds the lock on it."""
    clone = home / "NN"
    runs = home / "runs"
    runs.mkdir(exist_ok=True)
    with (home / ".merge_gate_fetch.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        delete_ended_merge_gate_worktrees(runs)
        # A unique, empty folder (git worktree add accepts one): a killed run leaves its folder behind, and a name
        # built from the PID would collide with it when a later run gets the same PID.
        worktree = Path(tempfile.mkdtemp(prefix="checkout-", dir=runs))
        worktree_lock = os.open(worktree, os.O_RDONLY)
        fcntl.flock(worktree_lock, fcntl.LOCK_EX)
        run_merge_gate_setup_step(runner, ["git", "-C", str(clone), "worktree", "prune"], env, f"prune old worktrees in {clone}")
        run_merge_gate_setup_step(
            runner, ["git", "-C", str(clone), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"], env, "fetch NN's main"
        )
        run_merge_gate_setup_step(
            runner, ["git", "-C", str(clone), "worktree", "add", "--quiet", "--detach", str(worktree), "origin/main"], env, "add a worktree at main"
        )
    try:
        run_merge_gate_setup_step(runner, ["uv", "sync", "--frozen", "--quiet", "--project", str(worktree)], env, f"uv sync {worktree}")
    except MergeGateError:
        remove_merge_gate_worktree(runner, home, worktree, env)
        raise
    return worktree, worktree_lock


def prepare_merge_gate_clone(runner: Runner, clone: Path, repo: str, home: Path, env: dict[str, str]) -> None:
    """Make another repo's clone, still empty, or leave it as it is: both git commands can be repeated."""
    clone.mkdir(parents=True, exist_ok=True)
    with (home / ".merge_gate_fetch.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        run_merge_gate_setup_step(runner, ["git", "init", "--quiet", str(clone)], env, f"make the clone {clone}")
        address = ["config", "remote.origin.url", f"https://github.com/{repo}.git"]
        run_merge_gate_setup_step(runner, ["git", "-C", str(clone), *address], env, f"give {clone} its address")


def remove_merge_gate_worktree(runner: Runner, home: Path, worktree: Path, env: dict[str, str]) -> str | None:
    try:
        run_merge_gate_setup_step(runner, ["git", "-C", str(home / "NN"), "worktree", "remove", "--force", str(worktree)], env, f"remove {worktree}")
    except MergeGateError as exc:
        return str(exc)
    return None


def validate_merge_gate_agy_sign_in(runner: Runner, home: Path, env: dict[str, str]) -> int:
    """Print whether agy says that Google accepts the gate's sign-in. agy also fails when it can't tell, so its last line decides."""
    try:
        done = runner(
            [str(home / ".local" / "bin" / "agy"), "login", "--status"],
            env=env,
            cwd=home,
            capture_output=True,
            text=True,
            timeout=MERGE_GATE_TIMEOUT_S["validate_agy_sign_in"],
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MergeGateError(f"couldn't ask agy about its sign-in: {type(exc).__name__}") from None
    if done.returncode == 0:
        state, exit_code, reasons = "signed_in", 0, []  # agy's own line names the account's email address, which nobody needs here
    else:
        reasons, state, exit_code = (done.stderr or done.stdout).strip().splitlines()[-1:], "step_malfunctioned", 2
        if reasons and reasons[0].startswith(MERGE_GATE_AGY_NOT_SIGNED_IN):
            state, exit_code = "not_signed_in", 1
            reasons.append("this is the merge gate's own agy sign-in, so signing in as yourself doesn't help: tell nn-leader, since only the user can renew it")
    json.dump({"output_state": state, "tool": MERGE_GATE_TOOL_NAME, "reasons": reasons}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    if reasons:
        print(f"{MERGE_GATE_TOOL_NAME}: {state}: {reasons[0]}", file=sys.stderr)
    return exit_code


def run_merge_gate_launch(argv: list[str] | None = None, runner: Runner = subprocess.run, user: str | None = None, home: Path | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = build_merge_gate_parser().parse_args([read_merge_gate_subcommand(name) for name in argv[:1]] + argv[1:])
    if not hasattr(args, "number"):
        args.number = None
    user = user or pwd.getpwuid(os.geteuid()).pw_name
    if user != MERGE_GATE_USER:
        print_merge_gate_error(f"this runs only as {MERGE_GATE_USER}, not {user}: run it as {MERGE_GATE_COMMAND} ...")
        return 2
    home = home or Path(pwd.getpwnam(MERGE_GATE_USER).pw_dir)
    try:
        if args.subcommand in ("claude_review", "review_replay"):
            check_merge_gate_claude_sign_in(home)
    except MergeGateError as exc:
        print_merge_gate_error(str(exc))
        return 2
    except OSError as exc:
        print_merge_gate_error(f"couldn't check the gate's claude sign-in: {exc}")
        return 2
    env = build_merge_gate_environment(home)
    if args.subcommand in MERGE_GATE_SECOND_FAMILY_REVIEWS:
        reviewer, files, what = MERGE_GATE_SECOND_FAMILY_REVIEWS[args.subcommand]
        missing = [str(home / path) for path in files if not (home / path).is_file()]
        if missing:
            print_merge_gate_error(f"the gate can't review as nn-{reviewer} yet: {', '.join(missing)} is missing ({what}); tell nn-leader")
            return 2
    lock_dir = home / ".local" / "state" / "nn-merge-gate"
    worktree: Path | None = None
    worktree_lock: int | None = None
    old_handler = signal.getsignal(signal.SIGTERM)
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
        with (lock_dir / f"{build_merge_gate_lock_name(args)}.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise MergeGateError(
                    f"another {args.subcommand} run{'' if args.number is None else ' for this PR'} is still going; wait for it, then run this again"
                ) from None
            if args.subcommand == "validate_agy_sign_in":
                return validate_merge_gate_agy_sign_in(runner, home, env)
            worktree, worktree_lock = add_merge_gate_worktree(runner, home, env)
            cmd = build_merge_gate_tool_command(args, worktree, home)
            if args.subcommand in ("claude_review", "review_replay") and args.repo != MERGE_GATE_REPO:
                prepare_merge_gate_clone(runner, find_merge_gate_clone(args.repo, worktree, home), args.repo, home, env)
            timeout_s = MERGE_GATE_TIMEOUT_S[args.subcommand]
            if args.subcommand == "merge":
                signal.signal(signal.SIGTERM, pass_merge_stop_on)
                signal.signal(signal.SIGALRM, pass_merge_stop_on)
                signal.setitimer(signal.ITIMER_REAL, timeout_s)
                timeout_s += MERGE_GATE_MERGE_END_TIMEOUT_S
            try:
                # The tool inherits both locks, so they last until the tool ends, even if this launcher is stopped before.
                done = runner(cmd, env=env, cwd=worktree, timeout=timeout_s, check=False, pass_fds=(lock.fileno(), worktree_lock))
            except (OSError, subprocess.TimeoutExpired) as exc:
                if isinstance(exc, subprocess.TimeoutExpired):
                    worktree = None  # the tool may go on in it; a later run deletes it
                raise MergeGateError(f"{args.subcommand} failed to finish: {type(exc).__name__}; check the PR before running it again") from None
            finally:
                if args.subcommand == "merge":
                    signal.setitimer(signal.ITIMER_REAL, 0)
                    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # so that a late stop can't cut off the clean-up
            return done.returncode
    except (MergeGateError, OSError) as exc:
        print_merge_gate_error(str(exc))
        return 2
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        print_merge_gate_error(f"unexpected {type(exc).__name__}: {exc}; check the PR before running this again")
        return 2
    finally:
        if worktree is not None:
            warning = remove_merge_gate_worktree(runner, home, worktree, env)
            if warning:
                print(f"{MERGE_GATE_TOOL_NAME}: warning: {warning}", file=sys.stderr)
        if worktree_lock is not None:
            os.close(worktree_lock)
        if args.subcommand == "merge":
            signal.signal(signal.SIGTERM, old_handler)


if __name__ == "__main__":
    # Only merge: in a new group, store_codex_token and store_agy_token couldn't read the token from the user's terminal.
    if sys.argv[1:2] == ["merge"] and os.getpgrp() != os.getpid():
        os.setpgid(0, 0)  # so that pass_merge_stop_on reaches no other launcher that the same shell started
    sys.exit(run_merge_gate_launch())
