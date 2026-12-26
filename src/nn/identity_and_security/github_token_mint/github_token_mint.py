"""Mint a one-hour GitHub App installation token and hand it to a command as GH_TOKEN.

Each NN GitHub App (nn-merge, nn-review1, nn-tools, and one per named agent such
as nn-tools-manager) has its private key in ~/.config/nedsnodes/github-apps/SLUG.pem
and its App ID in SLUG.json beside it. Minting signs a ten-minute JWT with the key
(openssl, so NN needs no crypto package), asks GitHub for the App's installation on
the nedsnodes organization, and asks that installation for a token, optionally
narrowed to fewer repositories or permissions.

The token is never printed or logged and never goes into an argument list: the
command gets it in its own environment only. Python callers use mint_github_token()
and put GitHubToken.token in their child's env themselves.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

GITHUB_TOKEN_MINT_TOOL_NAME = "github_token_mint"
GITHUB_TOKEN_MINT_COMMAND = "uv run --project ~/NN python -m nn.identity_and_security.github_token_mint"
GITHUB_APP_FOLDER = Path.home() / ".config" / "nedsnodes" / "github-apps"
# The merge gate's Apps: on ned-box only the Unix user nn-merge-gate holds their keys (nn.design_to_main.merge.merge_gate).
MERGE_GATE_APP_ROLES = ("nn-merge", "nn-review1")
GITHUB_API_URL = "https://api.github.com"
# Every NN App is installed on this organization, whichever account owns the App.
GITHUB_ORGANIZATION = "nedsnodes"
GITHUB_API_TIMEOUT_S = 30
OPENSSL_TIMEOUT_S = 30
# GitHub allows a JWT at most 10 minutes long; iat is backdated a minute for clock drift, as GitHub advises.
JWT_BACKDATE_S = 60
JWT_LIFETIME_S = 540
PERMISSION_LEVELS = ("read", "write", "admin")
GITHUB_APP_SLUG_PATTERN = re.compile(r"nn-[a-z0-9]+(-[a-z0-9]+)*")
PERMISSION_NAME_PATTERN = re.compile(r"[a-z][a-z_]*")
REPOSITORY_NAME_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
# A cached token is reused only while it has at least this long left, so a command started with it doesn't outlive it.
TOKEN_CACHE_MIN_REMAINING_S = 600

# open_url(request, timeout) -> (HTTP status, body bytes); raises urllib.error.HTTPError/URLError like urlopen.
UrlOpener = Callable[[urllib.request.Request, float], tuple[int, bytes]]
Runner = Callable[..., subprocess.CompletedProcess]
# exec_command(argv, env) replaces the process and never returns; raises OSError if argv[0] can't run.
CommandExecutor = Callable[[list[str], dict[str, str]], None]


class GitHubTokenMintError(Exception):
    """Minting failed; the message says what happened and what to do, and never holds the key, JWT or token."""


class GitHubUnavailableError(GitHubTokenMintError):
    """GitHub couldn't be reached, timed out, broke off its answer, rate-limited (429) or failed (5xx): nothing is known to be wrong with the App."""


@dataclass(frozen=True)
class GitHubToken:
    role: str
    token: str = field(repr=False)
    expires_at: str
    permissions: dict[str, str]
    repository_selection: str
    repositories: tuple[str, ...] | None

    def to_json(self) -> dict[str, Any]:
        """Everything about the token except the token itself."""
        return {
            "role": self.role,
            "expires_at": self.expires_at,
            "permissions": self.permissions,
            "repository_selection": self.repository_selection,
            "repositories": list(self.repositories) if self.repositories is not None else None,
        }


@dataclass(frozen=True)
class GitHubApp:
    slug: str
    app_id: int
    key_path: Path


def open_github_url(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read()


def read_github_app(role: str, app_folder: Path = GITHUB_APP_FOLDER) -> GitHubApp:
    """Read ROLE's App ID from SLUG.json and check SLUG.pem exists; ROLE is the App's slug."""
    if not GITHUB_APP_SLUG_PATTERN.fullmatch(role):
        raise GitHubTokenMintError(
            f"role {role!r} isn't an NN App slug: ROLE is the App's slug, such as nn-tools, nn-review1, nn-merge or nn-NAMED-AGENT "
            f"(the names of the .json files in {app_folder}). Run it again with the right slug."
        )
    metadata_path = app_folder / f"{role}.json"
    key_path = app_folder / f"{role}.pem"
    if role in MERGE_GATE_APP_ROLES and not (metadata_path.is_file() and key_path.is_file()) and Path.home().name == "nn-merge-gate":
        raise GitHubTokenMintError(
            f"the merge gate has no {role} key in {app_folder}: run sudo python3 -I ~/NN/src/nn/design_to_main/merge/merge_gate/merge_gate_install.py "
            "--copy-keys, or restore it from the gate's key-backup folder or /root/nn-app-keys (NN GitHub Accounts and Tokens__hld, section 5)."
        )
    if role in MERGE_GATE_APP_ROLES and not (metadata_path.is_file() and key_path.is_file()):
        raise GitHubTokenMintError(
            f"no {role} key in {app_folder}: on ned-box only the Unix user nn-merge-gate holds it (NN GitHub Accounts and Tokens__hld, "
            "section 5). Review or merge through its launcher instead: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate review|merge "
            "NUMBER --repo OWNER/REPO. Don't copy the key back."
        )
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        known = sorted(path.stem for path in app_folder.glob("nn-*.json")) if app_folder.is_dir() else []
        raise GitHubTokenMintError(
            f"no App file {metadata_path}, so role {role} has no App on this machine. Known roles here: {', '.join(known) or 'none'}. "
            f"If {role} is right, nn-leader copies its key and JSON to this machine (NN GitHub Accounts and Tokens__hld, section 5)."
        ) from None
    except (OSError, ValueError) as error:
        raise GitHubTokenMintError(f"can't read App file {metadata_path}: {error}. nn-leader restores it from the Mac's copy.") from None
    app_id = metadata.get("id") if isinstance(metadata, dict) else None
    if not isinstance(app_id, int) or isinstance(app_id, bool) or app_id <= 0:
        raise GitHubTokenMintError(f'App file {metadata_path} has no numeric "id" field. nn-leader restores it from the Mac\'s copy.')
    if not key_path.is_file():
        raise GitHubTokenMintError(f"no private key {key_path} for role {role}. nn-leader copies it to this machine over SSH (never through chat or a doc).")
    return GitHubApp(slug=role, app_id=app_id, key_path=key_path)


def encode_base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def sign_github_app_JWT(app: GitHubApp, now: float, run: Runner = subprocess.run) -> str:
    """Build the App's RS256 JWT, signed by openssl with the App's key; the key never leaves the file."""
    header = encode_base64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    issued_at = int(now) - JWT_BACKDATE_S
    payload = encode_base64url(json.dumps({"iat": issued_at, "exp": issued_at + JWT_LIFETIME_S, "iss": app.app_id}, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    try:
        completed = run(["openssl", "dgst", "-sha256", "-sign", str(app.key_path)], input=signing_input, capture_output=True, timeout=OPENSSL_TIMEOUT_S)
    except FileNotFoundError:
        raise GitHubTokenMintError("openssl isn't on PATH, and minting signs the App's JWT with it. Install openssl, then run it again.") from None
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GitHubTokenMintError(
            f"openssl failed to run ({type(error).__name__}) while signing {app.slug}'s JWT. Run it again once; if it fails the same way, tell tools_manager."
        ) from None
    if completed.returncode != 0 or not completed.stdout:
        # openssl's own words are left out: they could quote the key file.
        raise GitHubTokenMintError(
            f"openssl couldn't sign with {app.key_path} (exit {completed.returncode}). "
            f"The key file is unreadable or not a private key; nn-leader copies it again from the Mac."
        )
    return f"{header}.{payload}.{encode_base64url(completed.stdout)}"


def withhold_text_with_JWT(text: str, jwt: str) -> str:
    """Return text that came from outside, unless it shows 16 characters in a row of the JWT's signature, line breaks and spaces aside."""
    signature, shown = jwt.rpartition(".")[2], "".join(text.split())
    repeats_jwt = any(signature[start : start + 16] in shown for start in range(max(1, len(signature) - 15)))
    return "text withheld, because it repeats the JWT" if repeats_jwt else text


def describe_github_error_body(error: urllib.error.HTTPError, jwt: str) -> str:
    try:
        message = json.loads(error.read()).get("message")
    except (ValueError, AttributeError, OSError, http.client.HTTPException):
        message = None
    return withhold_text_with_JWT(message, jwt) if isinstance(message, str) and message else "no message"


def call_github_API(method: str, path: str, jwt: str, open_url: UrlOpener, body: dict[str, Any] | None, slug: str) -> dict[str, Any]:
    """Call GitHub as the App; map every failure to a GitHubTokenMintError whose message never holds the JWT."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {jwt}", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "nn-github-token"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{GITHUB_API_URL}{path}", data=data, headers=headers, method=method)
    what = f"{method} {path} as App {slug}"
    try:
        _status, response_body = open_url(request, GITHUB_API_TIMEOUT_S)
    except urllib.error.HTTPError as error:
        status = error.code
        message = describe_github_error_body(error, jwt)
        if status == 401:
            raise GitHubTokenMintError(
                f"GitHub rejected {slug}'s JWT on {what} (HTTP 401: {message}). Either this machine's clock is off by more than a minute "
                f"(check with: date -u), or {slug}.pem isn't the key of the App whose id is in {slug}.json. If the clock is right, tell nn-leader."
            ) from None
        if status == 404 and path.endswith("/installation"):
            raise GitHubTokenMintError(
                f"App {slug} isn't installed on the {GITHUB_ORGANIZATION} organization ({what}: HTTP 404). Only the user installs Apps; tell nn-leader."
            ) from None
        if status == 422:
            raise GitHubTokenMintError(
                f"GitHub refused to narrow {slug}'s token ({what}: HTTP 422: {message}). Ask only for repositories the App is installed on "
                f"and permissions the App has, at or below its level. To see its permissions, run it with only ROLE; to see its repositories, run it with "
                f"only ROLE and -- gh api installation/repositories --jq '[.repositories[].name]'."
            ) from None
        if status == 429 or status >= 500:
            raise GitHubUnavailableError(
                f"GitHub answered HTTP {status} on {what} ({message}): rate-limited or unavailable. Wait a minute and run it again once; "
                f"if it fails the same way, tell tools_manager."
            ) from None
        if status == 403:
            raise GitHubTokenMintError(
                f"GitHub answered HTTP {status} on {what} ({message}): rate-limited or refused. Wait a minute and run it again once; "
                f"if it fails the same way, tell tools_manager."
            ) from None
        raise GitHubTokenMintError(f"GitHub answered HTTP {status} on {what} ({message}). Tell tools_manager, with this message.") from None
    except (OSError, http.client.HTTPException) as error:  # OSError covers URLError and TimeoutError
        reason = withhold_text_with_JWT(str(getattr(error, "reason", None) or type(error).__name__), jwt)
        raise GitHubUnavailableError(f"didn't get a complete answer from GitHub for {what} ({reason}). Check the network, then run it again once.") from None
    try:
        parsed = json.loads(response_body)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise GitHubTokenMintError(f"GitHub's answer to {what} wasn't a JSON object. Run it again once; if it fails the same way, tell tools_manager.")
    return parsed


def check_token_filters(repositories: Sequence[str] | None, permissions: dict[str, str] | None) -> None:
    """Refuse an empty repositories list or permissions mapping: GitHub reads a missing filter as the App's full scope,
    so an empty one, which a caller meant as "nothing", would otherwise mint the widest token. None means no filter."""
    if repositories is not None and not list(repositories):
        raise GitHubTokenMintError(
            "an empty repositories list would mint a token for every repository the App is installed on; pass None for that, or name the repositories"
        )
    if permissions is not None and not permissions:
        raise GitHubTokenMintError(
            "an empty permissions mapping would mint a token with all of the App's permissions; pass None for that, or name the permissions"
        )


def mint_github_token(
    role: str,
    repositories: Sequence[str] | None = None,
    permissions: dict[str, str] | None = None,
    *,
    app_folder: Path = GITHUB_APP_FOLDER,
    open_url: UrlOpener = open_github_url,
    run: Runner = subprocess.run,
    clock: Callable[[], float] = time.time,
) -> GitHubToken:
    """Mint a one-hour installation token for ROLE's App, narrowed to repositories and permissions when given."""
    check_token_filters(repositories, permissions)
    app = read_github_app(role, app_folder)
    jwt = sign_github_app_JWT(app, clock(), run)
    installation = call_github_API("GET", f"/orgs/{GITHUB_ORGANIZATION}/installation", jwt, open_url, None, role)
    installation_id = installation.get("id")
    if not isinstance(installation_id, int) or isinstance(installation_id, bool):
        raise GitHubTokenMintError(
            f"GitHub's installation answer for App {role} had no numeric id. Run it again once; if it fails the same way, tell tools_manager."
        )
    request_body: dict[str, Any] = {}
    if repositories:
        request_body["repositories"] = list(repositories)
    if permissions:
        request_body["permissions"] = dict(permissions)
    answer = call_github_API("POST", f"/app/installations/{installation_id}/access_tokens", jwt, open_url, request_body or None, role)
    token = answer.get("token")
    if not isinstance(token, str) or not token:
        raise GitHubTokenMintError(
            f"GitHub's access-token answer for App {role} had no token. Run it again once; if it fails the same way, tell tools_manager."
        )
    granted_permissions = answer.get("permissions")
    if granted_permissions is None:
        granted_permissions = {}
    granted_repositories = answer.get("repositories")
    if not isinstance(granted_permissions, dict) or not (
        granted_repositories is None or (isinstance(granted_repositories, list) and all(isinstance(repository, dict) for repository in granted_repositories))
    ):
        raise GitHubTokenMintError(
            f"GitHub's access-token answer for App {role} described its permissions or repositories in an unknown form. "
            "Run it again once; if it fails the same way, tell tools_manager."
        )
    return GitHubToken(
        role=role,
        token=token,
        expires_at=str(answer.get("expires_at", "")),
        permissions={str(key): str(value) for key, value in granted_permissions.items()},
        repository_selection=str(answer.get("repository_selection", "")),
        repositories=tuple(str(repository.get("name", "")) for repository in granted_repositories) if granted_repositories is not None else None,
    )


def describe_token_request(role: str, repositories: Sequence[str] | None, permissions: dict[str, str] | None) -> dict[str, Any]:
    """What a cached token was minted for; a cache entry is reused only for the same request."""
    return {
        "role": role,
        "repositories": sorted(repositories) if repositories else None,
        "permissions": dict(sorted(permissions.items())) if permissions else None,
    }


def read_cached_github_token(cache_path: Path, request: dict[str, Any], now: float) -> GitHubToken | None:
    """The cached token if it was minted for this request and has TOKEN_CACHE_MIN_REMAINING_S left; None otherwise (missing or unreadable is a miss)."""
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(cached, dict) or cached.get("request") != request or not isinstance(cached.get("token"), str) or not cached["token"]:
            return None
        if datetime.fromisoformat(cached["expires_at"]).timestamp() - now < TOKEN_CACHE_MIN_REMAINING_S:
            return None
        repositories = cached.get("repositories")
        return GitHubToken(
            role=request["role"],
            token=cached["token"],
            expires_at=cached["expires_at"],
            permissions=dict(cached.get("permissions") or {}),
            repository_selection=str(cached.get("repository_selection", "")),
            repositories=tuple(repositories) if isinstance(repositories, list) else None,
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def write_cached_github_token(cache_path: Path, request: dict[str, Any], token: GitHubToken) -> None:
    """Replace the cache file atomically; it is created mode 600 and holds the token, so it lives only under ~/.local/state or ~/.config."""
    cache_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{cache_path.name}.", dir=cache_path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"request": request, "token": token.token, **token.to_json()}, handle)
        os.replace(temporary_name, cache_path)
    except BaseException:
        Path(temporary_name).unlink(missing_ok=True)
        raise


def mint_cached_github_token(
    role: str,
    cache_path: Path,
    repositories: Sequence[str] | None = None,
    permissions: dict[str, str] | None = None,
    *,
    app_folder: Path = GITHUB_APP_FOLDER,
    open_url: UrlOpener = open_github_url,
    run: Runner = subprocess.run,
    clock: Callable[[], float] = time.time,
) -> GitHubToken:
    """The token cached at cache_path when it still fits this request and has time left; otherwise mint one and cache it.

    For callers that need a token many times an hour (a git credential helper, a gh shim). Two callers refreshing at
    once both mint and the last write wins, which is harmless. A cache that can't be written is an error, so a caller
    never mints on every call without knowing.
    """
    check_token_filters(repositories, permissions)  # before the cache, so an empty filter never reuses a full-scope token
    request = describe_token_request(role, repositories, permissions)
    cached = read_cached_github_token(cache_path, request, clock())
    if cached is not None:
        return cached
    token = mint_github_token(role, repositories, permissions, app_folder=app_folder, open_url=open_url, run=run, clock=clock)
    try:
        write_cached_github_token(cache_path, request, token)
    except OSError as error:
        raise GitHubTokenMintError(
            f"minted {role}'s token but couldn't write the cache {cache_path} ({error.strerror or type(error).__name__}). Check that folder's permissions and free space."
        ) from None
    return token


def build_github_token_environment(token: GitHubToken, base_environment: dict[str, str]) -> dict[str, str]:
    """base_environment with every other GitHub credential removed and GH_TOKEN set to the minted token."""
    environment = {key: value for key, value in base_environment.items() if key not in GITHUB_CREDENTIAL_VARIABLES}
    environment["GH_TOKEN"] = token.token
    return environment


def parse_repositories(text: str) -> list[str]:
    names = [name.strip() for name in text.split(",") if name.strip()]
    bad = [name for name in names if not REPOSITORY_NAME_PATTERN.fullmatch(name)]
    if not names or bad:
        raise argparse.ArgumentTypeError(f"--repos takes repository names without the owner, comma-separated, such as NN,nn-gdocs (got {text!r})")
    return names


def parse_permissions(text: str) -> dict[str, str]:
    permissions: dict[str, str] = {}
    for item in (part.strip() for part in text.split(",") if part.strip()):
        name, separator, level = item.partition("=")
        if not separator or not PERMISSION_NAME_PATTERN.fullmatch(name) or level not in PERMISSION_LEVELS:
            raise argparse.ArgumentTypeError(
                f"--permissions takes NAME=LEVEL pairs, comma-separated, LEVEL one of {', '.join(PERMISSION_LEVELS)}, "
                f"such as contents=read,pull_requests=write (got {item!r})"
            )
        if name in permissions:
            raise argparse.ArgumentTypeError(f"--permissions names {name} twice (got {text!r}); give it one level")
        permissions[name] = level
    if not permissions:
        raise argparse.ArgumentTypeError("--permissions needs at least one NAME=LEVEL pair, such as contents=read")
    return permissions


class StoreOnce(argparse.Action):
    """Refuse an option given twice: argparse would silently keep only the last one, and the token would have another reach than one of them asked for."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: Any, option_string: str | None = None) -> None:
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} is given twice; give it once, with everything in it")
        setattr(namespace, self.dest, values)


def build_github_token_mint_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=GITHUB_TOKEN_MINT_TOOL_NAME,
        usage=f"{GITHUB_TOKEN_MINT_COMMAND} ROLE [--repos R,...] [--permissions NAME=LEVEL,...] [--cache-file PATH] [-- COMMAND ...]",
        description=(
            "Mint a one-hour GitHub App installation token for ROLE and run COMMAND (everything after --) with it as GH_TOKEN (any other GitHub token "
            "variable removed). The token is never printed. With COMMAND, COMMAND's own output and exit code pass through once it starts; "
            "if minting or starting it fails, the tool prints one JSON object (output_state error) and exits 2. Without COMMAND, it mints "
            "a token to check that ROLE works and prints what the token may do (output_state minted), exit 0; exit 2 if it could not mint."
        ),
    )
    parser.add_argument("role", metavar="ROLE", help="the App's slug: nn-tools, nn-review1, nn-merge, or a named agent's App such as nn-tools-manager")
    parser.add_argument(
        "--repos",
        action=StoreOnce,
        type=parse_repositories,
        help="narrow the token to these repositories of the nedsnodes organization, comma-separated (NN,nn-gdocs)",
    )
    parser.add_argument(
        "--permissions",
        action=StoreOnce,
        type=parse_permissions,
        help="narrow the token to these permissions, NAME=LEVEL comma-separated (contents=read,pull_requests=write)",
    )
    parser.add_argument(
        "--cache-file",
        action=StoreOnce,
        type=Path,
        help="reuse the token cached in this file (mode 600) while it fits the request and has 10 minutes left; otherwise mint one and cache it",
    )
    return parser


def print_github_token_mint_result(result: dict[str, Any]) -> None:
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    sys.stdout.flush()


def execute_command(argv: list[str], environment: dict[str, str]) -> None:
    os.execvpe(argv[0], argv, environment)


def run_github_token_mint_cli(
    argv: Sequence[str] | None = None,
    *,
    app_folder: Path = GITHUB_APP_FOLDER,
    open_url: UrlOpener = open_github_url,
    run: Runner = subprocess.run,
    clock: Callable[[], float] = time.time,
    exec_command: CommandExecutor = execute_command,
    base_environment: dict[str, str] | None = None,
) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    # Everything after the first -- is COMMAND, so COMMAND's own options never reach this parser.
    command = arguments[arguments.index("--") + 1 :] if "--" in arguments else []
    parser = build_github_token_mint_parser()
    args = parser.parse_args(arguments[: arguments.index("--")] if "--" in arguments else arguments)
    if "--" in arguments and not command:
        parser.error("nothing after --: give the command to run, such as -- gh pr list, or leave out -- to only check that ROLE can mint")
    result: dict[str, Any] = {"output_state": "error", "role": args.role, "command": command[:1], "reasons": [], "warnings": []}
    try:
        if args.cache_file is not None:
            token = mint_cached_github_token(
                args.role, args.cache_file, args.repos, args.permissions, app_folder=app_folder, open_url=open_url, run=run, clock=clock
            )
        else:
            token = mint_github_token(args.role, args.repos, args.permissions, app_folder=app_folder, open_url=open_url, run=run, clock=clock)
        if not command:
            print_github_token_mint_result({**result, "output_state": "minted", **token.to_json()})
            return 0
        environment = build_github_token_environment(token, dict(os.environ) if base_environment is None else base_environment)
        try:
            exec_command(command, environment)
        except OSError as error:
            raise GitHubTokenMintError(
                f"couldn't start {command[0]!r} ({error.strerror or type(error).__name__}); the token was minted but nothing ran with it. "
                f"Check the command name and PATH, then run it again."
            ) from None
        raise GitHubTokenMintError(f"{command[0]!r} returned instead of replacing this process; nothing is known to have run. Tell tools_manager.")
    except GitHubTokenMintError as error:
        message = str(error)
    except Exception as error:  # noqa: BLE001 (the one top-level catch every NN tool has)
        message = f"unexpected {type(error).__name__} while minting {args.role}'s token. Tell tools_manager, with this message."
    sys.stderr.write(f"{GITHUB_TOKEN_MINT_TOOL_NAME}: {message}\n")
    result["reasons"].append(message)
    print_github_token_mint_result(result)
    return 2


if __name__ == "__main__":
    sys.stderr.write(f"{GITHUB_TOKEN_MINT_TOOL_NAME}: Run the package instead: {GITHUB_TOKEN_MINT_COMMAND}\n")
    sys.exit(2)
