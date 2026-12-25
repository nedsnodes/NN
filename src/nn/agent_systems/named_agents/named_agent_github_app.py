"""Let a named agent act on GitHub as its own App for a whole session, with tokens that last one hour.

Each named agent has a GitHub App, nn-NAME (nn-leader for nn-leader), whose key named_agent_start finds in
~/.config/nedsnodes/github-apps/. An App token lasts one hour and a session runs for many, so named_agent_start
doesn't hand the agent a token. Before the session starts it writes NAME's gh shim and records the App's bot user;
the session's environment then carries everything that mints a token on use (github_token_mint, cached in a mode-600
file until ten minutes before it expires):

  - the gh shim, first on PATH, runs the real gh with a fresh GH_TOKEN. A caller that sets GH_TOKEN itself (the
    merge and review tools, the outside_dependency_tests) gets the real gh untouched, and so does any process without
    NN_GITHUB_APP=ROLE (a fork, which drops it);
  - git config from the environment (GIT_CONFIG_COUNT) replaces every github.com credential helper with
    named_agent_git_credential, in every repository the agent touches, not just its home worktree;
  - GIT_AUTHOR_* and GIT_COMMITTER_* name the App's bot user, ROLE[bot], with GitHub's no-reply address for it.

An agent switches only once nn-agents.json says so (agents[NAME].github_app: true), so the Apps roll out one agent
at a time. Both the shim and the helper run main's code (python -P, so a working folder of src/ can't put branch code into a
token minter). Other agents keep their family account's token, as before.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_worktree_git_author_write import GIT_AUTHOR_COMMAND_TIMEOUT_S, build_github_noreply_email
from nn.identity_and_security.github_token_mint.github_token_mint import GITHUB_APP_FOLDER, GitHubTokenMintError, mint_cached_github_token, mint_github_token
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

NAMED_AGENT_GITHUB_APP_STATE_FOLDER = Path.home() / ".local" / "state" / "nn-agents" / "github-app"
GITHUB_TOKEN_MINT_MODULE = "nn.identity_and_security.github_token_mint"
NAMED_AGENT_GIT_CREDENTIAL_MODULE = "nn.agent_systems.named_agents.named_agent_git_credential"
# The variable that names the App a session acts as; the gh shim mints only when it matches.
NAMED_AGENT_GITHUB_APP_VARIABLE = "NN_GITHUB_APP"
GITHUB_CREDENTIAL_HELPER_KEY = "credential.https://github.com.helper"


class NamedAgentGitHubAppError(Exception):
    """NAME's App can't be set up; the message says why and what to do."""


def named_agent_github_app_role(name: str, agents_config: Path, app_folder: Path = GITHUB_APP_FOLDER) -> str | None:
    """NAME's App slug (nn-NAME, or NAME itself when it already starts with nn-, with every "_" made "-") when agents_config switches NAME to it
    (agents[NAME].github_app is true); else None. Raises NamedAgentGitHubAppError when it does but the key isn't here."""
    if not agents_config.exists():
        return None
    try:
        agent = json.loads(agents_config.read_text(encoding="utf-8")).get("agents", {}).get(name, {})
        switched = agent.get("github_app", False)
    except (OSError, ValueError, AttributeError) as error:
        raise NamedAgentGitHubAppError(f"can't read whether {name} acts as its GitHub App from {agents_config} ({error}); fix the file.") from error
    if not isinstance(switched, bool):
        raise NamedAgentGitHubAppError(f"{agents_config}: agents.{name}.github_app must be true or false, got {switched!r}; fix the file.")
    if not switched:
        return None
    slug = name.replace("_", "-")  # GitHub allows no underscore in an App slug
    role = slug if slug.startswith("nn-") else f"nn-{slug}"
    if not ((app_folder / f"{role}.pem").is_file() and (app_folder / f"{role}.json").is_file()):
        raise NamedAgentGitHubAppError(
            f"{agents_config} switches {name} to the GitHub App {role}, but {app_folder} lacks {role}.pem or {role}.json. "
            f"Add the App's key, or set agents.{name}.github_app to false."
        )
    return role


def named_agent_github_app_folder(name: str, state_folder: Path) -> Path:
    return state_folder / name


def named_agent_github_app_token_cache(name: str, state_folder: Path) -> Path:
    return named_agent_github_app_folder(name, state_folder) / "token-cache.json"


def named_agent_github_app_bin_folder(name: str, state_folder: Path) -> Path:
    return named_agent_github_app_folder(name, state_folder) / "bin"


def named_agent_github_app_identity_file(name: str, state_folder: Path) -> Path:
    return named_agent_github_app_folder(name, state_folder) / "identity.json"


def find_real_gh(environment: Mapping[str, str], state_folder: Path) -> str:
    """The gh on PATH outside state_folder, so one agent's shim never ends up as another's real gh."""
    folders = [folder for folder in environment.get("PATH", "").split(os.pathsep) if folder and not Path(folder).is_relative_to(state_folder)]
    found = shutil.which("gh", path=os.pathsep.join(folders))
    if found is None:
        raise NamedAgentGitHubAppError("gh is not on PATH, so no gh shim was written. Install the GitHub CLI and run this again.")
    return found


def build_named_agent_gh_shim(role: str, python: str, token_cache: Path, real_gh: str) -> str:
    """The shim's text: the real gh under a token minted (or reused from token_cache) for role, only in role's session
    and only when the caller set no token of its own."""
    mint = [python, "-P", "-m", GITHUB_TOKEN_MINT_MODULE, role, "--cache-file", str(token_cache), "--", real_gh]
    tokens = "".join(f"${{{variable}:-}}" for variable in GITHUB_CREDENTIAL_VARIABLES)
    return (
        "#!/bin/sh\n"
        f"# Written by named_agent_start: gh as the GitHub App {role}, with a token minted on use (named_agent_github_app.py).\n"
        f'if [ -z "{tokens}" ] && [ "${{{NAMED_AGENT_GITHUB_APP_VARIABLE}:-}}" = {shlex.quote(role)} ]; then\n'
        f'  exec {shlex.join(mint)} "$@"\n'
        "fi\n"
        f'exec {shlex.quote(real_gh)} "$@"\n'
    )


def write_file_atomically(path: Path, text: str, mode: int) -> None:
    """Write text to path through a temp file in its folder, so a crash never leaves a half-written or wrong-mode file."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False) as temporary:
        temporary.write(text)
    try:
        os.chmod(temporary.name, mode)
        os.replace(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def write_named_agent_gh_shim(name: str, role: str, python: str, environment: Mapping[str, str], state_folder: Path, *, dry_run: bool = False) -> bool:
    """Write NAME's gh shim (mode 700) unless it already says the same; return whether it was (or would be) written."""
    shim = named_agent_github_app_bin_folder(name, state_folder) / "gh"
    text = build_named_agent_gh_shim(role, python, named_agent_github_app_token_cache(name, state_folder), find_real_gh(environment, state_folder))
    try:
        if shim.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    if not dry_run:
        shim.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        named_agent_github_app_folder(name, state_folder).chmod(0o700)
        write_file_atomically(shim, text, 0o700)
    return True


def fetch_github_app_bot_user_id(role: str, token: str, real_gh: str, run: Callable[..., subprocess.CompletedProcess], environment: Mapping[str, str]) -> int:
    """The user ID of role's bot user (ROLE[bot]), whose no-reply address makes commits show as the App."""
    child_environment = {key: value for key, value in environment.items() if key not in GITHUB_CREDENTIAL_VARIABLES} | {"GH_TOKEN": token}
    try:
        done = run([real_gh, "api", f"users/{role}%5Bbot%5D"], capture_output=True, text=True, env=child_environment, timeout=GIT_AUTHOR_COMMAND_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentGitHubAppError(f"gh api users/{role}[bot] failed to run ({error}); check the network and run this again once.") from error
    if done.returncode != 0:
        raise NamedAgentGitHubAppError(f"gh api users/{role}[bot] failed: {done.stderr.strip()}. Check that the App {role} exists on GitHub.")
    try:
        user = json.loads(done.stdout)
        if user.get("login") != f"{role}[bot]":
            raise ValueError(f"login {user.get('login')!r}")
        return int(user["id"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise NamedAgentGitHubAppError(f"gh api users/{role}[bot] gave no {role}[bot] user with an id ({error}); run this again once.") from error


def read_named_agent_github_app_identity(name: str, role: str, state_folder: Path) -> int | None:
    """The bot user ID recorded for role, or None if the identity file is missing, unreadable or for another App."""
    try:
        identity = json.loads(named_agent_github_app_identity_file(name, state_folder).read_text(encoding="utf-8"))
        return identity["bot_user_id"] if identity.get("role") == role and isinstance(identity.get("bot_user_id"), int) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def prepare_named_agent_github_app(
    name: str,
    role: str,
    python: str,
    state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER,
    app_folder: Path = GITHUB_APP_FOLDER,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    environment: Mapping[str, str] = os.environ,
    *,
    dry_run: bool = False,
) -> bool:
    """Mint a token to check the key works, look up role's bot user if it isn't recorded yet, then write NAME's gh shim
    and record the bot user. Every check comes before the first write, so a failure leaves at most a cached token.
    Return whether anything was (or, with dry_run, would be) written."""
    try:  # a dry run mints without the cache, so it writes nothing
        if dry_run:
            token = mint_github_token(role, app_folder=app_folder, run=run)
        else:
            token = mint_cached_github_token(role, named_agent_github_app_token_cache(name, state_folder), app_folder=app_folder, run=run)
    except GitHubTokenMintError as error:
        raise NamedAgentGitHubAppError(f"couldn't mint a token for the GitHub App {role}: {error}") from error
    recorded = read_named_agent_github_app_identity(name, role, state_folder) is not None
    bot_user_id = None if recorded else fetch_github_app_bot_user_id(role, token.token, find_real_gh(environment, state_folder), run, environment)
    written = write_named_agent_gh_shim(name, role, python, environment, state_folder, dry_run=dry_run)
    if recorded:
        return written
    if not dry_run:
        write_file_atomically(named_agent_github_app_identity_file(name, state_folder), json.dumps({"role": role, "bot_user_id": bot_user_id}) + "\n", 0o600)
    return True


def build_named_agent_git_credential_helper(role: str, python: str, token_cache: Path) -> str:
    """The credential helper value: '!' plus a shell command, to which git appends the operation (get, store, erase)."""
    return "!" + shlex.join([python, "-P", "-m", NAMED_AGENT_GIT_CREDENTIAL_MODULE, role, str(token_cache)])


def build_named_agent_github_app_environment(
    name: str, role: str, bot_user_id: int, python: str, environment: Mapping[str, str], state_folder: Path = NAMED_AGENT_GITHUB_APP_STATE_FOLDER
) -> dict[str, str]:
    """environment for a session acting as role: no GitHub token variables, the gh shim first on PATH, git's
    github.com credentials and author from the App, and NN_GITHUB_APP set."""
    child = {key: value for key, value in environment.items() if key not in GITHUB_CREDENTIAL_VARIABLES}
    child["PATH"] = os.pathsep.join([str(named_agent_github_app_bin_folder(name, state_folder)), *filter(None, [environment.get("PATH")])])
    child[NAMED_AGENT_GITHUB_APP_VARIABLE] = role
    helper = build_named_agent_git_credential_helper(role, python, named_agent_github_app_token_cache(name, state_folder))
    # Environment config comes after every config file, and an empty helper drops the ones inherited (such as gh's).
    count = int(child.get("GIT_CONFIG_COUNT") or 0)
    for offset, value in enumerate(("", helper)):
        child[f"GIT_CONFIG_KEY_{count + offset}"] = GITHUB_CREDENTIAL_HELPER_KEY
        child[f"GIT_CONFIG_VALUE_{count + offset}"] = value
    child["GIT_CONFIG_COUNT"] = str(count + 2)
    child["GIT_TERMINAL_PROMPT"] = "0"  # a failed helper fails the push instead of waiting for a password
    author, email = f"{role}[bot]", build_github_noreply_email(bot_user_id, f"{role}[bot]")
    child |= {"GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": email}
    return child


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_github_app: this module is named_agent_start's helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
