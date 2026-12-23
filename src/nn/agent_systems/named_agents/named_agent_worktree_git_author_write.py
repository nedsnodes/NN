"""Make a named agent's commits carry its own GitHub account as author and committer.

Every worktree of ~/NN shares one .git/config, so a plain `git config user.name`
run inside any worktree changes the author for all of them. This helper turns on
git's per-worktree config (extensions.worktreeConfig, the one key it writes to
the shared config) and then writes, into this worktree's own config.worktree:
  - user.name = GITHUB_ACCOUNT;
  - user.email = ID+GITHUB_ACCOUNT@users.noreply.github.com, GitHub's no-reply
    address for that account, which links commits to it without anyone's real
    email address.

The account ID comes from `gh api user` run with that account's token, which
also proves the token belongs to the account named. When both values are
already right, it writes nothing and makes no GitHub call.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

GITHUB_NOREPLY_EMAIL_DOMAIN = "users.noreply.github.com"
GIT_AUTHOR_COMMAND_TIMEOUT_S = 30


class NamedAgentWorktreeGitAuthorError(Exception):
    """git or gh failed, or the token belongs to another account; the message says which and what to do."""


def build_github_noreply_email(account_id: int, account: str) -> str:
    return f"{account_id}+{account}@{GITHUB_NOREPLY_EMAIL_DOMAIN}"


def run_git_config(worktree: Path, run: Callable[..., subprocess.CompletedProcess], arguments: tuple[str, ...]) -> subprocess.CompletedProcess:
    try:
        return run(["git", "-C", str(worktree), "config", *arguments], capture_output=True, text=True, timeout=GIT_AUTHOR_COMMAND_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentWorktreeGitAuthorError(f"git config {' '.join(arguments)} in {worktree} failed to run: {error}") from error


def read_worktree_git_config(worktree: Path, run: Callable[..., subprocess.CompletedProcess], *arguments: str) -> str | None:
    """Return the value git config prints for arguments, or None when the key is unset (git exits 1)."""
    done = run_git_config(worktree, run, arguments)
    if done.returncode == 1:
        return None
    if done.returncode != 0:
        raise NamedAgentWorktreeGitAuthorError(f"git config {' '.join(arguments)} in {worktree} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def write_worktree_git_config(worktree: Path, run: Callable[..., subprocess.CompletedProcess], *arguments: str) -> None:
    done = run_git_config(worktree, run, arguments)
    if done.returncode != 0:
        raise NamedAgentWorktreeGitAuthorError(f"git config {' '.join(arguments)} in {worktree} failed: {done.stderr.strip()}")


def fetch_github_account_id(account: str, token: str, run: Callable[..., subprocess.CompletedProcess], environment: Mapping[str, str]) -> int:
    """Return the GitHub user ID that token signs in as, after checking its login is account."""
    child_environment = {**environment, "GH_TOKEN": token}
    try:
        done = run(["gh", "api", "user"], capture_output=True, text=True, env=child_environment, timeout=GIT_AUTHOR_COMMAND_TIMEOUT_S)
    except FileNotFoundError as error:
        raise NamedAgentWorktreeGitAuthorError(
            "gh is not on PATH, so the git author could not be looked up. Install the GitHub CLI and run this again."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise NamedAgentWorktreeGitAuthorError(
            f"gh api user timed out after {GIT_AUTHOR_COMMAND_TIMEOUT_S}s; check the network and run this again once."
        ) from error
    if done.returncode != 0:
        raise NamedAgentWorktreeGitAuthorError(
            f"gh api user with the {account} token failed: {done.stderr.strip()}. "
            f'Check the token: GH_TOKEN="$(cat ~/.config/nedsnodes/{account}.token)" gh api user --jq .login'
        )
    try:
        user = json.loads(done.stdout)
        account_id = int(user["id"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise NamedAgentWorktreeGitAuthorError(
            f"gh api user printed no user with an id ({error!r}); run this again once, and if it repeats, check gh's version"
        ) from error
    if user.get("login") != account:
        raise NamedAgentWorktreeGitAuthorError(
            f"the {account} token signs in as {user.get('login')!r}, not {account}, so no git author was set. "
            f"Put {account}'s own token in ~/.config/nedsnodes/{account}.token (tokens are the user's to change)."
        )
    return account_id


def write_named_agent_worktree_git_author(
    worktree: Path,
    account: str,
    token: str,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    environment: Mapping[str, str] = os.environ,
    *,
    dry_run: bool = False,
) -> bool:
    """Set worktree's own user.name and user.email to account's; return whether anything was (or, with dry_run, would be) written."""
    extension_on = read_worktree_git_config(worktree, run, "--type=bool", "--get", "extensions.worktreeConfig") == "true"
    if extension_on:
        name = read_worktree_git_config(worktree, run, "--worktree", "--get", "user.name")
        email = read_worktree_git_config(worktree, run, "--worktree", "--get", "user.email")
        if name == account and email is not None and email.endswith(f"+{account}@{GITHUB_NOREPLY_EMAIL_DOMAIN}"):
            return False
    account_id = fetch_github_account_id(account, token, run, environment)
    if dry_run:
        return True
    if not extension_on:
        write_worktree_git_config(worktree, run, "extensions.worktreeConfig", "true")
    write_worktree_git_config(worktree, run, "--worktree", "user.name", account)
    write_worktree_git_config(worktree, run, "--worktree", "user.email", build_github_noreply_email(account_id, account))
    return True


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
