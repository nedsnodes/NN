"""What the first prompt of a named agent's session is made from: the commands that look things up, and the identity checks.

It is a helper of named_agent_start, not a command.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_github_app import NAMED_AGENT_GITHUB_APP_VARIABLE

NAMED_AGENT_START_CONTEXT_COMMAND_TIMEOUT_S = 20
# Agents started by named_agent_start run in Claude Code, whose Google Docs account is claude.
NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT = "claude"

Runner = Callable[..., subprocess.CompletedProcess]


class NamedAgentStartContextError(Exception):
    """One look-up failed; the message says which, and the prompt tells the agent to do it itself."""


def run_named_agent_start_context_command(
    command: list[str], run: Runner, environment: Mapping[str, str], timeout: float = NAMED_AGENT_START_CONTEXT_COMMAND_TIMEOUT_S
) -> str:
    arguments = command[3:] if command[1:2] == ["--account"] else command[1:]
    label = " ".join([Path(command[0]).name, *arguments[:2]])
    try:
        completed = run(command, capture_output=True, text=True, timeout=timeout, env=dict(environment))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentStartContextError(f"{label} failed to run: {error}") from error
    if completed.returncode != 0:
        raise NamedAgentStartContextError(f"{label} exited {completed.returncode}: {completed.stderr.strip()[-200:]}")
    return completed.stdout


def run_named_agent_start_context_nn_gdocs(
    nn_gdocs: Path, arguments: list[str], run: Runner, environment: Mapping[str, str], timeout: float = NAMED_AGENT_START_CONTEXT_COMMAND_TIMEOUT_S
) -> dict:
    stdout = run_named_agent_start_context_command([str(nn_gdocs), "--account", NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT, *arguments], run, environment, timeout)
    try:
        output = json.loads(stdout)
    except json.JSONDecodeError as error:
        raise NamedAgentStartContextError(f"nn-gdocs {arguments[0]} printed no JSON") from error
    if not isinstance(output, dict):
        raise NamedAgentStartContextError(f"nn-gdocs {arguments[0]} printed a JSON {type(output).__name__}, not an object")
    return output


def describe_named_agent_start_identities(
    account: str, nn_gdocs: Path, run: Runner, environment: Mapping[str, str], token_file: Path | None = None
) -> list[str]:
    """One line per identity check, each saying whether it matched.

    token_file: account's, for a session that is already open, whose own sign-in may be the user's; the line then says how to use it.
    """
    lines = []
    role = environment.get(NAMED_AGENT_GITHUB_APP_VARIABLE)
    if role:  # an App token can't read GET /user (403), so check that gh mints one and what it reaches
        check = "gh api installation/repositories"
        try:
            found = json.loads(run_named_agent_start_context_command(["gh", "api", "installation/repositories"], run, environment))
            repositories = ", ".join(repository["full_name"] for repository in found["repositories"])
            lines.append(f"- {check}: ok, as the GitHub App {role}[bot], reaching {repositories or 'no repositories: stop and tell nn-leader'}")
        except (NamedAgentStartContextError, json.JSONDecodeError, KeyError, TypeError) as error:
            lines.append(f"- {check}: not checked ({error}); run it yourself, and tell nn-leader if gh can't act as {role}")
    else:
        try:
            advice = "stop and tell nn-leader"
            if token_file:
                advice = (
                    "without a token, gh and git push in this session act as that account. "
                    f'Give each such command the token of {account}: GH_TOKEN="$(cat {token_file})"'
                )
            login = json.loads(run_named_agent_start_context_command(["gh", "api", "user"], run, environment)).get("login")
            mark = "matches" if login == account else f"DOES NOT match the expected {account}: {advice}"
            lines.append(f"- gh api user --jq .login: {login} ({mark})")
        except (NamedAgentStartContextError, json.JSONDecodeError, AttributeError) as error:
            lines.append(f"- gh api user --jq .login: not checked ({error}); run it yourself")
    try:
        status = run_named_agent_start_context_nn_gdocs(nn_gdocs, ["auth", "status"], run, environment)
        accounts = {a.get("account"): a for a in status.get("accounts", []) if isinstance(a, dict)}
        account_status = accounts.get(NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT, {}).get("status", "missing")
        mark = "ok" if account_status == "ok" else f"{account_status}: stop and tell nn-leader"
        lines.append(f"- nn-gdocs --account {NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT} auth status: {mark}")
    except NamedAgentStartContextError as error:
        lines.append(f"- nn-gdocs --account {NAMED_AGENT_START_CONTEXT_DOCS_ACCOUNT} auth status: not checked ({error}); run it yourself")
    return lines


def cut_to_utf8_bytes(text: str, limit: int) -> tuple[str, bool]:
    """text cut to at most limit UTF-8 bytes without splitting a character, and whether it was cut."""
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text, False
    return encoded[:limit].decode("utf-8", errors="ignore"), True


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
