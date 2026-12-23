"""git credential helper that gives git a named agent's GitHub App token for https://github.com.

named_agent_start puts it in the session's environment config (named_agent_github_app.py); git runs it as

    python -P -m nn.agent_systems.named_agents.named_agent_git_credential ROLE TOKEN_CACHE OPERATION

with the request on stdin as key=value lines (git's credential protocol, so no JSON). For `get` on
https github.com it answers username=x-access-token and the token, minted or reused from TOKEN_CACHE. Every other
request, and `store` and `erase`, gets no answer, which git reads as "nothing from this helper". A failed mint prints
one line on stderr and exits 1, so git fails the push rather than prompting (the session sets GIT_TERMINAL_PROMPT=0).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from pathlib import Path

from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError, mint_cached_github_token

NAMED_AGENT_GIT_CREDENTIAL_TOOL_NAME = "named_agent_git_credential"


def parse_git_credential_request(lines: Iterable[str]) -> dict[str, str]:
    """git's key=value request lines, up to the first blank line."""
    request = {}
    for line in lines:
        line = line.rstrip("\n")
        if not line:
            break
        key, _, value = line.partition("=")
        request[key] = value
    return request


def answer_git_credential(role: str, token_cache: Path, operation: str, request: dict[str, str], mint: Callable[[str, Path], GitHubToken] | None = None) -> str:
    """The helper's stdout: the App's credentials for a get on https github.com, else nothing."""
    if operation != "get" or request.get("protocol") != "https" or request.get("host") != "github.com":
        return ""
    return f"username=x-access-token\npassword={(mint or mint_cached_github_token)(role, token_cache).token}\n"


def main(argv: list[str] | None = None, stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        stderr.write(f"{NAMED_AGENT_GIT_CREDENTIAL_TOOL_NAME}: usage: ROLE TOKEN_CACHE OPERATION (git runs this; see named_agent_github_app.py)\n")
        return 2
    role, token_cache, operation = argv
    request = parse_git_credential_request(stdin)
    try:
        stdout.write(answer_git_credential(role, Path(token_cache), operation, request))
    except GitHubTokenMintError as error:
        stderr.write(f"{NAMED_AGENT_GIT_CREDENTIAL_TOOL_NAME}: couldn't mint a token for {role}, so git gets no credentials: {error}\n")
        return 1
    except Exception as error:  # noqa: BLE001 - the required top-level catch: one prefixed line, exit 2
        stderr.write(
            f"{NAMED_AGENT_GIT_CREDENTIAL_TOOL_NAME}: failed ({type(error).__name__}: {error}), so git gets no credentials; tell agent_systems_manager\n"
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
