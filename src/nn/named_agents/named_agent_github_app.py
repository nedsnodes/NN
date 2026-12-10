"""Let a named agent act on GitHub as its own App for a whole session, with tokens that last one hour.

Each named agent has a GitHub App, nn-NAME (nn-leader for nn-leader), whose key named_agent_start finds in
~/.config/nedsnodes/github-apps/. An App token lasts one hour and a session runs for many, so named_agent_start
doesn't hand the agent a token. It writes three things that mint one on use (github_token_mint, cached in a mode-600
file until ten minutes before it expires):

  - a gh shim, first on the agent's PATH, that runs the real gh with a fresh GH_TOKEN;
  - a git credential helper in the worktree's own git config, so pushes to github.com use the App;
  - the worktree's git author: the App's bot user, nn-NAME[bot], with GitHub's no-reply address for it.

An agent whose App has no key on this machine keeps its family account's token (GITHUB_ACCOUNT), as before.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from nn.github_tokens.github_token_mint.github_token_mint import (
    GITHUB_APP_FOLDER,
    GitHubTokenMintError,
    mint_cached_github_token,
)
from nn.named_agents.named_agent_worktree_git_author_write import (
    GIT_AUTHOR_COMMAND_TIMEOUT_S,
    NamedAgentWorktreeGitAuthorError,
    build_github_noreply_email,
    read_worktree_git_config,
    write_worktree_git_config,
)

NAMED_AGENT_GITHUB_APP_STATE_FOLDER = Path.home() / ".local" / "state" / "nn-agents" / "github-app"
GITHUB_TOKEN_MINT_MODULE = "nn.github_tokens.github_token_mint"
NAMED_AGENT_GIT_CREDENTIAL_MODULE = "nn.named_agents.named_agent_git_credential"
# The worktree-level key that overrides every inherited github.com helper (an empty value resets the list).
GITHUB_CREDENTIAL_HELPER_KEY = "credential.https://github.com.helper"
# The variable named_agent_start sets in the agent's environment, so tools can tell which App the session acts as.
NAMED_AGENT_GITHUB_APP_VARIABLE = "NN_GITHUB_APP"


def named_agent_github_app_role(name: str, app_folder: Path = GITHUB_APP_FOLDER) -> str | None:
    """NAME's App slug (nn-NAME, or NAME itself when it already starts with nn-) when its key and ID file are here; else None."""
    role = name if name.startswith("nn-") else f"nn-{name}"
    if (app_folder / f"{role}.pem").is_file() and (app_folder / f"{role}.json").is_file():
        return role
    return None


def named_agent_github_app_folder(name: str, state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER) -> Path:
    return state_folder / name


def named_agent_github_app_token_cache(name: str, state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER) -> Path:
    return named_agent_github_app_folder(name, state_folder) / "token-cache.json"


def named_agent_github_app_bin_folder(name: str, state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER) -> Path:
    return named_agent_github_app_folder(name, state_folder) / "bin"


def find_real_gh(environment: Mapping[str, str], skip_folder: Path) -> str:
    """The gh on PATH that isn't a shim in skip_folder; raises NamedAgentWorktreeGitAuthorError if there is none."""
    folders = [folder for folder in environment.get("PATH", "").split(os.pathsep) if folder and Path(folder) != skip_folder]
    found = shutil.which("gh", path=os.pathsep.join(folders))
    if found is None:
        raise NamedAgentWorktreeGitAuthorError("gh is not on PATH, so no gh shim was written. Install the GitHub CLI and run this again.")
    return found


def build_named_agent_gh_shim(role: str, python: str, token_cache: Path, real_gh: str) -> str:
    """The shim's text: run the real gh under a token minted (or reused from token_cache) for role."""
    command = [python, "-m", GITHUB_TOKEN_MINT_MODULE, role, "--cache-file", str(token_cache), "--", real_gh]
    return (
        "#!/bin/sh\n"
        f"# Written by named_agent_start: gh as the GitHub App {role}, with a token minted on use (named_agent_github_app.py).\n"
        f'exec {shlex.join(command)} "$@"\n'
    )


def build_named_agent_git_credential_helper(role: str, python: str, token_cache: Path) -> str:
    """The credential.helper value: '!' plus a shell command, to which git appends the operation (get, store, erase)."""
    return "!" + shlex.join([python, "-m", NAMED_AGENT_GIT_CREDENTIAL_MODULE, role, str(token_cache)])


def write_named_agent_gh_shim(
    name: str, role: str, python: str, environment: Mapping[str, str], state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER, *, dry_run: bool = False
) -> bool:
    """Write NAME's gh shim (mode 700) unless it already says the same; return whether it was (or would be) written."""
    bin_folder = named_agent_github_app_bin_folder(name, state_folder)
    shim = bin_folder / "gh"
    text = build_named_agent_gh_shim(role, python, named_agent_github_app_token_cache(name, state_folder), find_real_gh(environment, bin_folder))
    try:
        if shim.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    if not dry_run:
        bin_folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        named_agent_github_app_folder(name, state_folder).chmod(0o700)
        shim.write_text(text, encoding="utf-8")
        shim.chmod(0o700)
    return True


def fetch_github_app_bot_user_id(role: str, token: str, run: Callable[..., subprocess.CompletedProcess], environment: Mapping[str, str], real_gh: str) -> int:
    """The user ID of role's bot user (ROLE[bot]), whose no-reply address makes commits show as the App."""
    child_environment = {**environment, "GH_TOKEN": token}
    try:
        done = run([real_gh, "api", f"users/{role}%5Bbot%5D"], capture_output=True, text=True, env=child_environment, timeout=GIT_AUTHOR_COMMAND_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentWorktreeGitAuthorError(f"gh api users/{role}[bot] failed to run ({error}); check the network and run this again once.") from error
    if done.returncode != 0:
        raise NamedAgentWorktreeGitAuthorError(f"gh api users/{role}[bot] failed: {done.stderr.strip()}. Check that the App {role} exists on GitHub.")
    try:
        user = json.loads(done.stdout)
        if user.get("login") != f"{role}[bot]":
            raise ValueError(f"login {user.get('login')!r}")
        return int(user["id"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise NamedAgentWorktreeGitAuthorError(f"gh api users/{role}[bot] gave no {role}[bot] user with an id ({error}); run this again once.") from error


def write_named_agent_worktree_github_app(
    name: str,
    role: str,
    worktree: Path,
    python: str,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    environment: Mapping[str, str] = os.environ,
    state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER,
    app_folder: Path = GITHUB_APP_FOLDER,
    *,
    dry_run: bool = False,
) -> bool:
    """Point worktree's git at role: credential helper and bot author in its own config.worktree. Return whether
    anything was (or, with dry_run, would be) written; when both are already right it makes no GitHub call."""
    token_cache = named_agent_github_app_token_cache(name, state_folder)
    helper = build_named_agent_git_credential_helper(role, python, token_cache)
    author = f"{role}[bot]"
    extension_on = read_worktree_git_config(worktree, run, "--type=bool", "--get", "extensions.worktreeConfig") == "true"
    if extension_on:
        helpers = read_worktree_git_config(worktree, run, "--worktree", "--get-all", GITHUB_CREDENTIAL_HELPER_KEY)
        user_name = read_worktree_git_config(worktree, run, "--worktree", "--get", "user.name")
        email = read_worktree_git_config(worktree, run, "--worktree", "--get", "user.email")
        if helpers == f"\n{helper}" and user_name == author and email is not None and email.endswith(f"+{author}@users.noreply.github.com"):
            return False
    try:
        token = mint_cached_github_token(role, token_cache, app_folder=app_folder, run=run)
    except GitHubTokenMintError as error:
        raise NamedAgentWorktreeGitAuthorError(f"couldn't mint a token for the GitHub App {role}: {error}") from error
    bot_id = fetch_github_app_bot_user_id(role, token.token, run, environment, find_real_gh(environment, named_agent_github_app_bin_folder(name, state_folder)))
    if dry_run:
        return True
    if not extension_on:
        write_worktree_git_config(worktree, run, "extensions.worktreeConfig", "true")
    if read_worktree_git_config(worktree, run, "--worktree", "--get-all", GITHUB_CREDENTIAL_HELPER_KEY) is not None:
        write_worktree_git_config(worktree, run, "--worktree", "--unset-all", GITHUB_CREDENTIAL_HELPER_KEY)
    # The empty value drops every helper inherited from the global config (such as gh's own), so pushes use only the App.
    write_worktree_git_config(worktree, run, "--worktree", "--add", GITHUB_CREDENTIAL_HELPER_KEY, "")
    write_worktree_git_config(worktree, run, "--worktree", "--add", GITHUB_CREDENTIAL_HELPER_KEY, helper)
    write_worktree_git_config(worktree, run, "--worktree", "user.name", author)
    write_worktree_git_config(worktree, run, "--worktree", "user.email", build_github_noreply_email(bot_id, author))
    return True


def build_named_agent_github_app_environment(name: str, role: str, environment: Mapping[str, str], state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER) -> dict[str, str]:
    """environment for an agent acting as role: no GitHub token variables, the gh shim first on PATH, NN_GITHUB_APP set."""
    from nn.github_tokens.github_tokens__shared import GITHUB_CREDENTIAL_VARIABLES

    child_environment = {key: value for key, value in environment.items() if key not in GITHUB_CREDENTIAL_VARIABLES}
    child_environment["PATH"] = os.pathsep.join([str(named_agent_github_app_bin_folder(name, state_folder)), *filter(None, [environment.get("PATH")])])
    child_environment[NAMED_AGENT_GITHUB_APP_VARIABLE] = role
    return child_environment


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
