#!/usr/bin/python3 -I
"""The merge gate's launcher: the only command agents may run as the Unix user nn-merge-gate, which alone can read
the private keys of the GitHub Apps nn-review1 (posts the review that lets a PR merge) and nn-merge (merges), and
the tokens of the GitHub users nn-codex and nn-agy (post codex's and agy's reviews, which count as the other model
family's approval).

Usage (from any agent session on ned-box):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate merge NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate agy-review NUMBER [--repo OWNER/REPO] [--dry-run]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review-replay NUMBER --head SHA [--effort LEVEL] [--empty-home] [--capture-requests] [--repo OWNER/REPO]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate-app-keys [ROLE]
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate validate-agy-sign-in
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate store-agy-token [--dry-run] < TOKEN_FILE    (only the user runs this one)

merge_gate_install copies this file, root-owned, to /usr/local/bin/nn-merge-gate, and a sudoers rule lets nedlern
run exactly that file as nn-merge-gate. Agents keep passwordless sudo, so this guards against accidents (an agent
minting nn-review1 by hand and approving with no review), not against a determined agent (NN GitHub Accounts and
Tokens__hld). It is stdlib only and imports nothing from the repo, so a PR can't change it until it is reinstalled.

Each run:
  1. Checks it runs as nn-merge-gate, and accepts only the subcommands above, a numeric PR and a repo in
     MERGE_GATE_REPOS: nothing else reaches the tools (no --repo-dir, --config, --app or --no-checks-required).
  2. Takes a lock per subcommand and PR, so the same PR is never reviewed or merged twice at once.
  3. Fetches origin/main into its NN clone and adds a fresh detached worktree at it, so every run uses main's code
     as it is now, and runs never share a checkout; uv sync gives the worktree its own .venv.
  4. Runs the tool there with python -P, with a clean environment (HOME, PATH, LANG; no GH_TOKEN, GITHUB_TOKEN or
     GH_HOST, whatever sudo passes): pull_request_mini_agent_review
     (with --no-scratchpad-entry: the gate has no Google login, so its caller tells the author), pull_request_merge
     --app nn-merge, pull_request_mini_agent_review --replay-head (review-replay: how deeply the gate's own claude and
     login review a commit at a given effort, and with --capture-requests what they send to and get from Anthropic's API,
     with credentials removed; it posts and logs nothing), pull_request_codex_review (with the token in MERGE_GATE_CODEX_TOKEN_FILE and the gate's own
     codex login in ~/.codex), pull_request_agy_review (with the token in MERGE_GATE_AGY_TOKEN_FILE and the gate's own agy
     sign-in, MERGE_GATE_AGY_SIGN_IN_FILE), github_account_token_store (which reads nn-agy's new token from the launcher's
     stdin and writes MERGE_GATE_AGY_TOKEN_FILE), or merge_gate_app_keys_validate. The tool's output and exit code pass through.
     A merge adds --no-checks-required only when the repo's origin/main, fetched for this run, has no file under
     .github/workflows/: a repo with no CI can merge, and once its CI lands every merge needs green checks again.
  5. Removes the worktree.
validate-agy-sign-in does only steps 1 and 2. It then asks agy itself whether Google still accepts the gate's sign-in.

review and review-replay need the gate's own claude login (merge_gate_install says how each kind is made), and say on
stderr which one they use:
  - Its normal sign-in, MERGE_GATE_CLAUDE_SIGN_IN_FILE, when that file exists. claude reads and refreshes it itself, in
    place and under its own lock, so runs at the same time share one refresh; the launcher never reads, copies or
    passes it on. If others could read or change the file, the run stops.
  - Otherwise the setup-token in MERGE_GATE_CLAUDE_TOKEN_FILE, passed as CLAUDE_CODE_OAUTH_TOKEN. Anthropic's API
    refuses it some of the settings a normal sign-in gets, and claude then thinks less, so reviews are shallower.
  - review-replay --empty-home always uses the setup-token, since claude can't see the sign-in from an empty home.

Its own errors print one JSON object (output_state error) on stdout and exit 2.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import pwd
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

MERGE_GATE_USER = "nn-merge-gate"
MERGE_GATE_LAUNCHER_PATH = Path("/usr/local/bin/nn-merge-gate")
MERGE_GATE_COMMAND = f"sudo -n -u {MERGE_GATE_USER} {MERGE_GATE_LAUNCHER_PATH}"
# The repos the gate reviews and merges, and the clone in the gate's home each is fetched into.
MERGE_GATE_REPOS = {"nedsnodes/NN": "NN", "nedsnodes/nn-gdocs": "nn-gdocs"}
MERGE_GATE_ROLES = ("nn-merge", "nn-review1")
MERGE_GATE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
MERGE_GATE_TIMEOUT_S = {
    "review": 3600,
    "review-replay": 3600,
    "merge": 2700,
    "codex-review": 3600,
    "agy-review": 3600,
    "validate-app-keys": 300,
    "validate-agy-sign-in": 60,
    "store-agy-token": 300,
}
MERGE_GATE_SETUP_TIMEOUT_S = 600
# The gate's claude logins, relative to its home; review needs one, merge doesn't. claude itself owns the sign-in file.
MERGE_GATE_CLAUDE_SIGN_IN_FILE = Path(".claude") / ".credentials.json"
MERGE_GATE_CLAUDE_TOKEN_FILE = Path(".config") / "nn-merge-gate" / "claude-oauth-token"
# The GitHub user nn-codex's fine-grained token, relative to the gate's home; only codex-review reads it.
MERGE_GATE_CODEX_TOKEN_FILE = Path(".config") / "nn-codex" / "github-token"
# The same for nn-agy's token, and agy's own sign-in.
MERGE_GATE_AGY_TOKEN_FILE = Path(".config") / "nn-agy" / "github-token"
MERGE_GATE_AGY_SIGN_IN_FILE = Path(".gemini") / "antigravity-cli" / "antigravity-oauth-token"
# How agy's last line starts when it has no sign-in or Google rejects it (agy 1.6.4). When it can't reach Google, it says "could not verify" instead.
MERGE_GATE_AGY_NOT_SIGNED_IN = "Error: not signed in"
# Each second-family review: its module, the login files it needs, and what they are.
MERGE_GATE_SECOND_FAMILY_REVIEWS = {
    "codex-review": (
        "nn.design_to_main.code_review.pull_request_codex_review",
        (MERGE_GATE_CODEX_TOKEN_FILE, Path(".codex") / "auth.json"),
        "the nn-codex token and the gate's own codex login",
    ),
    "agy-review": (
        "nn.design_to_main.code_review.pull_request_agy_review",
        (MERGE_GATE_AGY_TOKEN_FILE, MERGE_GATE_AGY_SIGN_IN_FILE),
        "the nn-agy token and the gate's own agy sign-in",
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


def build_merge_gate_parser() -> MergeGateArgumentParser:
    parser = MergeGateArgumentParser(
        prog=MERGE_GATE_COMMAND,
        allow_abbrev=False,
        description="Exit code: the tool's own (review: 0 approve, 1 changes requested or not reviewed; merge: 0 merged, 1 blocked; "
        "codex-review and agy-review: 0 approve, 1 changes requested or not reviewed; review-replay: 0 answered; validate-app-keys: 0 valid, 1 invalid; "
        "validate-agy-sign-in: 0 signed in, 1 not signed in; store-agy-token: 0 stored, 1 refused), or 2 on error. " + __doc__.split("\n\n")[0],
    )
    sub = parser.add_subparsers(dest="subcommand", required=True, parser_class=MergeGateArgumentParser)
    for name, what in (
        ("review", "review a PR as nn-review1"),
        ("merge", "merge a PR as nn-merge"),
        ("codex-review", "review a PR with codex as nn-codex"),
        ("agy-review", "review a PR with agy as nn-agy"),
    ):
        p = sub.add_parser(name, help=what, allow_abbrev=False)
        p.add_argument("number", type=int, help="PR number")
        p.add_argument("--repo", default="nedsnodes/NN", choices=sorted(MERGE_GATE_REPOS), help="owner/repo (default nedsnodes/NN)")
        p.add_argument("--dry-run", action="store_true", help="say what the tool would do; post and merge nothing")
    p = sub.add_parser("review-replay", help="review one commit of a PR to measure the reviewer; posts and logs nothing", allow_abbrev=False)
    p.add_argument("number", type=int, help="PR number, open or merged")
    p.add_argument("--head", required=True, metavar="SHA", help="the commit to review (full SHA)")
    p.add_argument("--effort", choices=MERGE_GATE_EFFORTS, help="claude's effort (default: claude's own default)")
    p.add_argument("--empty-home", action="store_true", help="run claude with an empty HOME, to tell what the gate's home changes")
    p.add_argument("--capture-requests", action="store_true", help="add claude's API requests and answers to the output, credentials removed")
    p.add_argument("--repo", default="nedsnodes/NN", choices=sorted(MERGE_GATE_REPOS), help="owner/repo (default nedsnodes/NN)")
    p = sub.add_parser("validate-app-keys", help="mint each gate App's token to show its key works (read-only)", allow_abbrev=False)
    p.add_argument("role", nargs="?", choices=MERGE_GATE_ROLES, help="one App (default: both)")
    sub.add_parser("validate-agy-sign-in", help="ask agy whether the gate's agy sign-in still works (read-only)", allow_abbrev=False)
    p = sub.add_parser("store-agy-token", help="store the nn-agy token given on stdin, once GitHub accepts it; only the user runs this", allow_abbrev=False)
    p.add_argument("--dry-run", action="store_true", help="check the token with GitHub, but store nothing")
    return parser


def build_merge_gate_tool_command(args: argparse.Namespace, worktree: Path, home: Path, checks_required: bool = True) -> list[str]:
    """The tool command one run executes inside worktree (main's code at origin/main); checks_required False (a repo
    with no CI) adds --no-checks-required to a merge."""
    if args.number is not None and args.number <= 0:
        raise MergeGateError(f"PR number {args.number} is not a positive number")
    dry_run = ["--dry-run"] if getattr(args, "dry_run", False) else []
    python = ["uv", "run", "--frozen", "--project", str(worktree), "python", "-P", "-m"]
    if args.subcommand in ("review", "review-replay"):
        replay = []
        if args.subcommand == "review-replay":
            replay = [f"--replay-head={args.head}", *([f"--effort={args.effort}"] if args.effort else [])]
            replay += [flag for flag, wanted in (("--empty-home", args.empty_home), ("--capture-requests", args.capture_requests)) if wanted]
        repo_dir = worktree if args.repo == "nedsnodes/NN" else home / MERGE_GATE_REPOS[args.repo]
        return [
            *python,
            "nn.design_to_main.code_review.pull_request_mini_agent_review",
            str(args.number),
            "--repo",
            args.repo,
            "--repo-dir",
            str(repo_dir),
            "--no-scratchpad-entry",
            *replay,
            *dry_run,
        ]
    if args.subcommand in MERGE_GATE_SECOND_FAMILY_REVIEWS:
        module, (token_file, _sign_in), _what = MERGE_GATE_SECOND_FAMILY_REVIEWS[args.subcommand]
        return [
            *python,
            module,
            str(args.number),
            "--repo",
            args.repo,
            "--token-file",
            str(home / token_file),
            *dry_run,
        ]
    if args.subcommand == "merge":
        no_checks = [] if checks_required else ["--no-checks-required"]
        return [*python, "nn.design_to_main.merge.pull_request_merge", args.repo, str(args.number), "--app", "nn-merge", *no_checks, *dry_run]
    if args.subcommand == "store-agy-token":
        return [*python, "nn.identity_and_security.github_account_token_store", *dry_run, "--token_file", str(home / MERGE_GATE_AGY_TOKEN_FILE), "nn-agy"]
    return [*python, "nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate", *([args.role] if args.role else [])]


def has_merge_gate_claude_sign_in(home: Path) -> bool:
    """Whether the gate has a normal claude sign-in. It is judged by the file alone, never its content: claude may be
    rewriting it, and a failed read must not turn into a quiet switch to the setup-token."""
    sign_in = home / MERGE_GATE_CLAUDE_SIGN_IN_FILE
    try:
        found = sign_in.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(found.st_mode) or found.st_uid != os.geteuid() or found.st_mode & 0o077 or sign_in.parent.stat().st_mode & 0o022:
        raise MergeGateError(
            f"others could read or change the gate's claude sign-in {sign_in}: it must be a plain file owned by {MERGE_GATE_USER} with mode 600, "
            "in a folder only its owner can write; tell nn-leader"
        )
    return True


def build_merge_gate_environment(home: Path, claude_token: bool = False) -> dict[str, str]:
    """A clean environment: nothing from the caller (sudo resets it anyway), so no caller token reaches the tools.
    claude_token adds the gate's setup-token. claude prefers it to a sign-in, so it must be left out when there is one."""
    environment = {
        "HOME": str(home),
        "USER": MERGE_GATE_USER,
        "LOGNAME": MERGE_GATE_USER,
        "PATH": f"{home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
    }
    token_file = home / MERGE_GATE_CLAUDE_TOKEN_FILE
    if claude_token and token_file.is_file():
        try:
            token = token_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            # A UnicodeDecodeError doesn't say which file it came from. Its reason is safe to print; its bytes are the token's.
            reason = exc.strerror if isinstance(exc, OSError) else "it isn't UTF-8 text"
            raise MergeGateError(f"couldn't read the gate's setup-token {token_file}: {reason}; tell nn-leader, since only the user can replace it") from None
        if not token:
            raise MergeGateError(f"the gate's setup-token {token_file} is empty; tell nn-leader, since only the user can replace it")
        environment["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return environment


def build_merge_gate_lock_name(args: argparse.Namespace) -> str:
    if args.number is None:
        return args.subcommand
    return f"{args.subcommand}-{args.repo.replace('/', '-')}-{args.number}"


def run_merge_gate_setup_step(runner: Runner, cmd: list[str], env: dict[str, str], what: str) -> subprocess.CompletedProcess:
    try:
        # The launcher's stdin is for the tool alone: store-agy-token's holds a token.
        done = runner(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=MERGE_GATE_SETUP_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MergeGateError(f"couldn't {what}: {type(exc).__name__}: {exc}") from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        raise MergeGateError(f"couldn't {what} (exit {done.returncode}: {detail[-1] if detail else 'no message'})")
    return done


def add_merge_gate_worktree(runner: Runner, home: Path, env: dict[str, str]) -> Path:
    """Fetch main into the gate's NN clone and add a fresh detached worktree at origin/main (under a short lock, since
    concurrent fetches into one clone can collide), then give it its own .venv."""
    clone = home / "NN"
    runs = home / "runs"
    runs.mkdir(exist_ok=True)
    # A unique, empty folder (git worktree add accepts one): a killed run leaves its run-* folder behind, and a name
    # built from the PID would collide with it when a later run gets the same PID.
    worktree = Path(tempfile.mkdtemp(prefix="run-", dir=runs))
    with (home / ".merge_gate_fetch.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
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
    return worktree


def find_merge_gate_repo_has_ci(runner: Runner, home: Path, repo: str, env: dict[str, str]) -> bool:
    """Whether repo's origin/main has any file under .github/workflows/. The NN clone was just fetched for the
    worktree; another repo's clone is fetched here, under the same lock."""
    clone = home / MERGE_GATE_REPOS[repo]
    with (home / ".merge_gate_fetch.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if repo != "nedsnodes/NN":
            run_merge_gate_setup_step(
                runner, ["git", "-C", str(clone), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"], env, f"fetch {repo}'s main"
            )
        done = run_merge_gate_setup_step(
            runner, ["git", "-C", str(clone), "ls-tree", "-r", "--name-only", "origin/main", "--", ".github/workflows"], env, f"list {repo}'s workflows"
        )
    return bool((done.stdout or "").strip())


def remove_merge_gate_worktree(runner: Runner, home: Path, worktree: Path, env: dict[str, str]) -> str | None:
    try:
        run_merge_gate_setup_step(runner, ["git", "-C", str(home / "NN"), "worktree", "remove", "--force", str(worktree)], env, f"remove {worktree}")
    except MergeGateError as exc:
        return str(exc)
    return None


def validate_merge_gate_agy_sign_in(runner: Runner, home: Path, env: dict[str, str]) -> int:
    """Print whether agy says that Google accepts the gate's sign-in. agy exits 1 also when it can't tell, so its last line decides."""
    try:
        done = runner(
            [str(home / ".local" / "bin" / "agy"), "login", "--status"],
            env=env,
            cwd=home,
            capture_output=True,
            text=True,
            timeout=MERGE_GATE_TIMEOUT_S["validate-agy-sign-in"],
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MergeGateError(f"couldn't ask agy about its sign-in: {type(exc).__name__}") from None
    if done.returncode not in (0, 1):
        raise MergeGateError(f"agy login --status ended with exit {done.returncode}")
    if done.returncode == 0:
        state, exit_code, reasons = "signed_in", 0, []  # agy's own line names the account's email address, which nobody needs here
    else:
        said = (done.stderr or "").strip() or (done.stdout or "").strip() or "agy login --status exited 1 and printed nothing"
        reasons, state, exit_code = [said.splitlines()[-1]], "no_answer", 2
        if reasons[0].startswith(MERGE_GATE_AGY_NOT_SIGNED_IN):
            state, exit_code = "not_signed_in", 1
            reasons.append("this is the merge gate's own agy sign-in, so signing in as yourself doesn't help: tell nn-leader, since only the user can renew it")
    json.dump({"output_state": state, "tool": MERGE_GATE_TOOL_NAME, "reasons": reasons}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    if reasons:
        print(f"{MERGE_GATE_TOOL_NAME}: {state}: {reasons[0]}", file=sys.stderr)
    return exit_code


def run_merge_gate_launch(argv: list[str] | None = None, runner: Runner = subprocess.run, user: str | None = None, home: Path | None = None) -> int:
    args = build_merge_gate_parser().parse_args(argv)
    if not hasattr(args, "number"):
        args.number = None
    user = user or pwd.getpwuid(os.geteuid()).pw_name
    if user != MERGE_GATE_USER:
        print_merge_gate_error(f"this runs only as {MERGE_GATE_USER}, not {user}: run it as {MERGE_GATE_COMMAND} ...")
        return 2
    home = home or Path(pwd.getpwnam(MERGE_GATE_USER).pw_dir)
    try:
        needs_claude = args.subcommand in ("review", "review-replay")
        signed_in = needs_claude and not getattr(args, "empty_home", False) and has_merge_gate_claude_sign_in(home)
        env = build_merge_gate_environment(home, claude_token=needs_claude and not signed_in)
    except MergeGateError as exc:
        print_merge_gate_error(str(exc))
        return 2
    except (OSError, UnicodeDecodeError) as exc:
        print_merge_gate_error(f"couldn't read the gate's claude login: {exc}")
        return 2
    if needs_claude and not signed_in and "CLAUDE_CODE_OAUTH_TOKEN" not in env:
        print_merge_gate_error(f"the gate has no claude login this run can use ({home / MERGE_GATE_CLAUDE_TOKEN_FILE} is missing too); see merge_gate_install")
        return 2
    if needs_claude:
        print(f"{MERGE_GATE_TOOL_NAME}: claude login: {'normal sign-in' if signed_in else 'setup-token'}", file=sys.stderr)
    if args.subcommand in MERGE_GATE_SECOND_FAMILY_REVIEWS:
        _module, files, what = MERGE_GATE_SECOND_FAMILY_REVIEWS[args.subcommand]
        missing = [str(home / path) for path in files if not (home / path).is_file()]
        if missing:
            reviewer = f"nn-{args.subcommand.removesuffix('-review')}"
            print_merge_gate_error(f"the gate can't review as {reviewer} yet: {', '.join(missing)} is missing ({what}); tell nn-leader")
            return 2
    lock_dir = home / ".local" / "state" / "nn-merge-gate"
    worktree: Path | None = None
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
        with (lock_dir / f"{build_merge_gate_lock_name(args)}.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise MergeGateError(
                    f"another {args.subcommand} run{'' if args.number is None else ' for this PR'} is still going; wait for it, then run this again"
                ) from None
            if args.subcommand == "validate-agy-sign-in":
                return validate_merge_gate_agy_sign_in(runner, home, env)
            worktree = add_merge_gate_worktree(runner, home, env)
            checks_required = args.subcommand != "merge" or find_merge_gate_repo_has_ci(runner, home, args.repo, env)
            cmd = build_merge_gate_tool_command(args, worktree, home, checks_required)
            try:
                done = runner(cmd, env=env, cwd=worktree, timeout=MERGE_GATE_TIMEOUT_S[args.subcommand], check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise MergeGateError(f"{args.subcommand} failed to finish: {type(exc).__name__}; check the PR before running it again") from None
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


if __name__ == "__main__":
    sys.exit(run_merge_gate_launch())
