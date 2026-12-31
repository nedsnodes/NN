"""Store a new personal token of an agent family's GitHub account on this machine, once GitHub shows that it works.

The user makes the token on GitHub and runs this on the Mac with --also_on, which stores it on ned-box too, by running
this tool there over ssh (identity_and_security_manager__runbook, "When a Family Account's Token Must Be Replaced").
No agent runs it, except with --check, which reads no token aloud: it lists what on this machine still uses another
token of the account, so that the user knows when the old one can be deleted on GitHub.

The token is asked for without showing it, or read from standard input when that isn't a terminal. It never goes into an argument list, a message or a log. Nothing is
written before GitHub has answered that the token acts as ACCOUNT and has the permissions that ACCOUNT needs.
"""

from __future__ import annotations

import argparse
import getpass
import http.client
import json
import os
import re
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.identity_and_security.github_token_mint.github_token_mint import GITHUB_API_TIMEOUT_S, GITHUB_API_URL, GITHUB_ORGANIZATION
from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES

TOOL_NAME = "github_account_token_store"
MODULE = "nn.identity_and_security.github_account_token_store"
COMMAND = f"uv run --project ~/NN python -m {MODULE}"
ACCOUNTS = ("nn-claude", "nn-codex", "nn-agy")
# nn-codex only posts reviews, so its token needs no write access to contents.
ACCOUNTS_THAT_PUSH = ("nn-claude", "nn-agy")
# Only the merge gate holds these accounts' tokens: the launcher's command that stores each.
MERGE_GATE_STORE_COMMANDS = {"nn-codex": "store_codex_token", "nn-agy": "store_agy_token"}
EXIT_CODES = {"stored": 0, "unused": 0, "refused": 1, "still_used": 1, "error": 2}
REPOSITORY = f"{GITHUB_ORGANIZATION}/NN"
TOKEN_FOLDER = Path.home() / ".config" / "nedsnodes"
PROCESS_FOLDER = Path("/proc")
TOKEN_PATTERN = re.compile(r"github_pat_[A-Za-z0-9_]+")
GH_TIMEOUT_S = 60
GH_ADVICE = "Check that gh is on PATH and that gh auth status works, then run this again once; if it fails the same way, tell nn-leader."
GH_NOT_SIGNED_IN = "no oauth token found"
SSH_TIMEOUT_S = 300  # the other machine's uv may have to install packages first

# open_url(request, timeout) -> (HTTP status, headers, body bytes), for error statuses too; raises OSError when there is no answer.
UrlOpener = Callable[[urllib.request.Request, float], tuple[int, Mapping[str, str], bytes]]
Runner = Callable[..., subprocess.CompletedProcess]


class TokenRefusedError(Exception):
    """GitHub or this tool says that the token isn't the right one. Nothing was written."""


class TokenStoreError(Exception):
    """The tool couldn't finish."""


def read_new_token(prompt: str) -> str:
    return getpass.getpass(prompt) if sys.stdin.isatty() else sys.stdin.readline()


def open_github_url(request: urllib.request.Request, timeout: float) -> tuple[int, Mapping[str, str], bytes]:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def call_github(token: str, method: str, path: str, body: dict[str, str] | None, open_url: UrlOpener) -> tuple[int, Mapping[str, str], dict[str, Any]]:
    request = urllib.request.Request(
        GITHUB_API_URL + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "nn-github-account-token-store"},
    )
    try:
        status, headers, answer = open_url(request, GITHUB_API_TIMEOUT_S)
    except (OSError, http.client.HTTPException) as error:
        raise TokenStoreError(
            f"no complete answer from GitHub ({type(error).__name__}). Nothing was changed. Check the network, then run this again."
        ) from None
    # GitHub answers 403 to a rate limit too, with one of these headers.
    if status == 429 or status >= 500 or (status == 403 and (headers.get("x-ratelimit-remaining") == "0" or headers.get("retry-after"))):
        raise TokenStoreError(f"GitHub is busy, down or limiting requests (HTTP {status}). Nothing was changed. Run this again in a few minutes.")
    if status == 401:
        raise TokenRefusedError("GitHub doesn't accept this token (HTTP 401). Copy it again; if that fails too, make a new one.")
    try:
        parsed = json.loads(answer)
    except ValueError:
        parsed = None
    return status, headers, parsed if isinstance(parsed, dict) else {}


def check_token_at_github(token: str, account: str, open_url: UrlOpener) -> str:
    """Raise unless the token acts as account and has the permissions that account needs; return its expiry, in GitHub's words."""
    if not TOKEN_PATTERN.fullmatch(token):
        raise TokenRefusedError("what was pasted isn't a fine-grained GitHub token, which is one word that starts with github_pat_. Copy it again.")
    status, headers, answer = call_github(token, "GET", "/user", None, open_url)
    login = answer.get("login")
    if status != 200 or not isinstance(login, str):
        raise TokenStoreError(
            f"GitHub answered HTTP {status} and named no account when asked whose token this is. Nothing was changed. Run this again once, then tell nn-leader."
        )
    if login != account:
        raise TokenRefusedError(
            f"this token belongs to {login.replace(token, '[token]')}, not {account}. Delete it on GitHub, sign in there as {account}, and make a new one."
        )
    # Neither request can create anything: no commit has this ID, and no branch can have this name (Git forbids two dots in a row). GitHub checks the
    # permission first (403), then the request (422), so 422 means that the token has the permission.
    probes = [("Pull requests: Read and write", "pulls", {"title": "probe", "head": "nn-token-permission-probe..no-such-branch", "base": "main"})]
    if account in ACCOUNTS_THAT_PUSH:
        probes.insert(0, ("Contents: Read and write", "git/refs", {"ref": "refs/heads/nn-token-permission-probe", "sha": "0" * 40}))
    for permission, path, body in probes:
        status, _, _ = call_github(token, "POST", f"/repos/{REPOSITORY}/{path}", body, open_url)
        if status in (403, 404):
            raise TokenRefusedError(
                f"this token lacks a permission that {account} needs on {REPOSITORY}: {permission}. Either the {GITHUB_ORGANIZATION} "
                f"organization still has to approve it (signed in as its owner, open https://github.com/organizations/{GITHUB_ORGANIZATION}/settings/"
                "personal-access-token-requests, approve it, and run this again with the same token), or it was made without that repository or "
                "permission (make a new one)."
            )
        if status != 422:
            raise TokenStoreError(
                f"GitHub answered HTTP {status}, not 422, to the test of {permission} on {REPOSITORY}. Nothing was changed. Tell nn-leader this message."
            )
    return (headers.get("github-authentication-token-expiration") or "never").replace(token, "[token]")


def read_token_file(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise TokenStoreError(f"{path} can't be read ({type(error).__name__}). Nothing was changed. Tell nn-leader.") from None


def write_token_file(path: Path, token: str) -> None:
    """Replace the file whole, readable by its owner only. A link stays a link: the file it points to is replaced."""
    write_file_atomically(path.resolve(), token, 0o600)


def run_gh(arguments: Sequence[str], run: Runner, environment: Mapping[str, str], token: str | None = None) -> subprocess.CompletedProcess:
    # With a token variable set, gh would answer from it and refuse to save a login.
    # Without NN_GITHUB_APP, a named agent's gh shim starts the real gh and mints no App token.
    cleaned = {key: value for key, value in environment.items() if key not in (*GITHUB_CREDENTIAL_VARIABLES, "NN_GITHUB_APP")}
    try:
        return run(["gh", *arguments], input=token or "", env=cleaned, capture_output=True, text=True, timeout=GH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TokenStoreError(f"gh {' '.join(arguments[:2])} didn't run ({type(error).__name__})") from None


def read_gh_login(account: str, run: Runner, environment: Mapping[str, str]) -> str | None:
    """The token gh has saved for account, or None when account isn't signed in to gh."""
    done = run_gh(["auth", "token", "--hostname", "github.com", "--user", account], run, environment)
    if done.returncode == 0:
        return done.stdout.strip()
    # gh exits 1 for a damaged settings file too, and then it may still have a token of account.
    if GH_NOT_SIGNED_IN in done.stderr:
        return None
    reason = TOKEN_PATTERN.sub("[token]", " ".join(done.stderr.split()))[-300:]
    raise TokenStoreError(f"gh auth token failed (exit {done.returncode}: {reason or 'no message'})")


def read_gh_hosts(account: str, environment: Mapping[str, str]) -> tuple[str | None, bool]:
    """gh's active account on github.com, and whether gh keeps account's token in its own file rather than in the system's keychain."""
    folder = Path(environment["GH_CONFIG_DIR"]) if environment.get("GH_CONFIG_DIR") else Path.home() / ".config" / "gh"
    try:
        text = (folder / "hosts.yml").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError) as error:
        raise TokenStoreError(f"gh's file {folder / 'hosts.yml'} can't be read ({type(error).__name__})") from None
    section = re.search(r"^github\.com:\n((?:[ \t]+.*\n?)*)", text, re.MULTILINE)
    active = re.search(r"^    user: *(\S+)$", section[1], re.MULTILINE) if section else None
    in_file = bool(section and re.search(rf"^        {account}:\n            oauth_token:", section[1], re.MULTILINE))
    return active[1] if active else None, in_file


def replace_gh_login(account: str, token: str, run: Runner, environment: Mapping[str, str]) -> None:
    """Save token as account's login in gh, in the same kind of place, and leave the active account as it was."""
    active, in_file = read_gh_hosts(account, environment)
    login = ["auth", "login", "--hostname", "github.com", "--with-token", *(["--insecure-storage"] if in_file else [])]
    done = run_gh(login, run, environment, token)
    if done.returncode != 0:
        raise TokenStoreError(f"gh didn't save the new login: {done.stderr.replace(token, '[token]').strip()[-300:]}")
    if active and active != account:
        switch = ["auth", "switch", "--hostname", "github.com", "--user", active]
        try:
            switched = run_gh(switch, run, environment).returncode == 0
        except TokenStoreError:
            switched = False
        if not switched:  # running this tool again wouldn't switch back, because gh then has the new token already
            raise TokenStoreError(f"gh's active account may now be {account}. Run: gh {' '.join(switch)}")
    if read_gh_login(account, run, environment) != token:
        raise TokenStoreError(f"gh still has another token for {account}")


def warn_of_other_token_files(token_folder: Path, account: str, old_token: str) -> list[str]:
    """A warning for the other files in token_folder that hold the token just replaced, and one for those that can't be read."""
    holding: list[str] = []
    unreadable: list[str] = []
    own = (token_folder / f"{account}.token").resolve()
    for path in sorted(token_folder.glob("*.token*")):
        if path.resolve() == own:
            continue
        try:
            if stat.S_ISREG(path.stat().st_mode) and old_token.encode() in path.read_bytes():
                holding.append(path.name)
        except FileNotFoundError:  # a link to nothing
            continue
        except OSError:
            unreadable.append(path.name)
    warnings = []
    if holding:
        warnings.append(f"these files in {token_folder} still hold the old token, so tell nn-leader: {', '.join(holding)}")
    if unreadable:
        warnings.append(f"these files in {token_folder} can't be read and may still hold the old token, so tell nn-leader: {', '.join(unreadable)}")
    return warnings


def store_token(
    account: str,
    dry_run: bool,
    token: str,
    token_folder: Path,
    open_url: UrlOpener,
    run: Runner,
    environment: Mapping[str, str],
    warnings: list[str],
    token_file: Path | None = None,
) -> dict[str, Any]:
    """With token_file, only that file is written: gh and the token folder are left alone. Warnings are added to warnings, so that they outlast an error."""
    expires_at = check_token_at_github(token, account, open_url)
    only_file = token_file is not None
    token_file = token_file or token_folder / f"{account}.token"
    old_token = read_token_file(token_file)
    try:
        saved_login = None if only_file else read_gh_login(account, run, environment)
    except TokenStoreError as error:
        raise TokenStoreError(f"{error}. Nothing was changed. {GH_ADVICE}") from None
    actions = []
    if old_token != token:
        actions.append(f"replace the token in {token_file}")
    elif stat.S_IMODE(token_file.stat().st_mode) != 0o600:
        actions.append(f"set the mode of {token_file} to 600")
    write_file = bool(actions)
    if saved_login not in (None, token):
        actions.append(f"replace gh's saved login of {account}")
    result = {"expires_at": expires_at, "changed": bool(actions)}
    if dry_run:
        return {**result, "planned_actions": actions}
    if write_file:
        try:
            write_token_file(token_file, token)
        except OSError as error:
            raise TokenStoreError(
                f"{token_file} couldn't be written ({error.strerror or type(error).__name__}). Nothing was changed. Check that folder's permissions and free space, then run this again."
            ) from None
    if old_token and old_token != token and not only_file:
        # Before gh, because after a failure there, a second run no longer knows old_token.
        warnings += warn_of_other_token_files(token_folder, account, old_token)
    if saved_login not in (None, token):
        try:
            replace_gh_login(account, token, run, environment)
        except TokenStoreError as error:
            raise TokenStoreError(f"the token is stored in {token_file}, but gh's saved login isn't finished: {error}. Tell nn-leader this message.") from None
    return result


def store_token_on_other_machine(destination: str, account: str, dry_run: bool, token: str, run: Runner, warnings: list[str]) -> dict[str, Any]:
    """Run this tool on another machine, with the token on ssh's standard input; return its result. If it didn't store the token, its warnings are added to warnings."""
    remote = f"~/.local/bin/uv run --project ~/NN python -m {MODULE} {'--dry-run ' if dry_run else ''}{account}"
    try:
        done = run(["ssh", "--", destination, remote], input=token + "\n", capture_output=True, text=True, timeout=SSH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TokenStoreError(f"ssh to {destination} didn't finish ({type(error).__name__})") from None
    try:
        answer = json.loads(done.stdout.replace(token, "[token]"))
        state, reasons = answer["output_state"], " ".join(map(str, answer["reasons"]))
        other_warnings = [f"{destination}: {warning}" for warning in answer["warnings"]]
    except (ValueError, KeyError, TypeError):
        raise TokenStoreError(f"{destination} gave no result (exit {done.returncode}): {done.stderr.replace(token, '[token]').strip()[-300:]}") from None
    if done.returncode != 0 or state != "stored":
        warnings += other_warnings
        raise TokenStoreError(f"{destination} answered {state}: {reasons}")
    return answer


def list_other_token_users(account: str, token_folder: Path, process_folder: Path, run: Runner, environment: Mapping[str, str]) -> list[str]:
    """What on this machine holds a personal token that is in none of the token files: programs, by their environment, and gh's saved login."""
    token = read_token_file(token_folder / f"{account}.token")
    if not token:
        raise TokenStoreError(f"{token_folder / f'{account}.token'} is missing or empty, so there is nothing to compare with. Tell nn-leader")
    if not (process_folder / "self").exists():
        raise TokenStoreError(f"this machine has no {process_folder}, so --check can't see which programs hold a token. Run it on ned-box")
    known = {token} | {read_token_file(token_folder / f"{other}.token") for other in ACCOUNTS}
    found = []
    try:
        saved_login = read_gh_login(account, run, environment)
    except TokenStoreError as error:
        raise TokenStoreError(f"{error}, so --check can't see which token gh has saved. {GH_ADVICE}") from None
    if saved_login not in (None, token):
        found.append(f"gh's saved login of {account}")
    for process in sorted((path for path in process_folder.iterdir() if path.name.isdigit()), key=lambda path: int(path.name)):
        try:
            variables = dict(item.split("=", 1) for item in (process / "environ").read_text(errors="replace").split("\0") if "=" in item)
            held = {variables.get(name, "") for name in GITHUB_CREDENTIAL_VARIABLES}
            if any(TOKEN_PATTERN.fullmatch(value) and value not in known for value in held):
                found.append(f"process {process.name}, {(process / 'comm').read_text().strip()}, in {(process / 'cwd').readlink()}")
        except OSError:  # it ended meanwhile, or belongs to another Unix user
            continue
    return found


def parse_destination(text: str) -> str:
    if not re.fullmatch(r"[^\s@-][^\s@]*@[^\s@]+", text):
        raise argparse.ArgumentTypeError(f"--also_on takes LOGIN@HOST (got {text!r})")
    return text


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=TOOL_NAME,
        usage=f"{COMMAND} [--dry-run | --check] [--also_on LOGIN@HOST | --token_file PATH] ACCOUNT",
        description=(
            "Ask for ACCOUNT's new GitHub token without showing it, check with GitHub that it works, and store it on this machine: in "
            "~/.config/nedsnodes/ACCOUNT.token and, if ACCOUNT is signed in to gh here, in gh's saved login. Only the user runs this. "
            "nn-codex's and nn-agy's tokens belong only in the merge gate, so storing one needs --token_file, which the gate's launcher gives. "
            "Exit 0 if it is stored, 1 if the token was refused and nothing was changed, 2 if the tool could not finish. "
            "With --check, which agents may run: exit 0 if nothing here still uses another token, 1 if something does, 2 if it could not tell."
        ),
    )
    parser.add_argument("account", metavar="ACCOUNT", choices=ACCOUNTS, help=", ".join(ACCOUNTS))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="ask for the token and check it, but store nothing")
    mode.add_argument("--check", action="store_true", help="list this Unix user's programs, and gh's saved login, that hold a token other than the stored one")
    parser.add_argument("--also_on", type=parse_destination, metavar="LOGIN@HOST", help="then store the same token on this machine too, over ssh")
    parser.add_argument(
        "--token_file",
        type=lambda text: Path(text).expanduser(),
        metavar="PATH",
        help="store the token in this file only, and leave gh's saved login alone (for the merge gate)",
    )
    return parser


def run_github_account_token_store_cli(
    argv: Sequence[str] | None = None,
    *,
    token_folder: Path = TOKEN_FOLDER,
    process_folder: Path = PROCESS_FOLDER,
    read_token: Callable[[str], str] = read_new_token,
    open_url: UrlOpener = open_github_url,
    run: Runner = subprocess.run,
    environment: Mapping[str, str] | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.check and (args.also_on or args.token_file):
        parser.error("--check looks only at the token stored on this machine, so keep --check and leave out --also_on and --token_file")
    if args.also_on and args.account != "nn-claude":  # every PR needs an approval by one of the others
        parser.error(f"--also_on is only for nn-claude: on ned-box, only the merge gate's user may hold {args.account}'s token")
    if args.account in MERGE_GATE_STORE_COMMANDS and not (args.check or args.token_file):  # stored elsewhere, the reviews would go on with the old token
        parser.error(f"only the merge gate may hold {args.account}'s token: store it on ned-box with the launcher's {MERGE_GATE_STORE_COMMANDS[args.account]}")
    if args.token_file and args.also_on:
        parser.error("--token_file stores on this machine only, so leave out --also_on or --token_file")
    environment = os.environ if environment is None else environment
    result: dict[str, Any] = {"output_state": "error", "account": args.account, "reasons": [], "warnings": []}
    if args.dry_run:
        result.update(dry_run=True, planned_actions=[])
    try:
        if args.check:
            found = list_other_token_users(args.account, token_folder, process_folder, run, environment)
            result.update(output_state="still_used" if found else "unused", reasons=[f"{item} holds another token" for item in found])
        else:
            token = read_token(f"Paste {args.account}'s new GitHub token (it won't be shown), then press Return: ").strip()
            result.update(store_token(args.account, args.dry_run, token, token_folder, open_url, run, environment, result["warnings"], args.token_file))
            if args.also_on:
                here = "the token passed the check here, and nothing was stored" if args.dry_run else "this machine is done"
                try:
                    other = store_token_on_other_machine(args.also_on, args.account, args.dry_run, token, run, result["warnings"])
                except TokenStoreError as error:
                    raise TokenStoreError(
                        f"{here}, but {args.also_on} didn't finish: {error}. Run the same command again with the same token, which is safe; "
                        "if it fails the same way, tell nn-leader."
                    ) from None
                result.update(also_on={args.also_on: other}, changed=result["changed"] or bool(other.get("changed")))
            result["output_state"] = "stored"
    except TokenRefusedError as error:
        result.update(output_state="refused", changed=False, reasons=[str(error)])
    except TokenStoreError as error:
        result["reasons"] = [str(error)]
    except Exception as error:  # noqa: BLE001 (the one top-level catch every NN tool has)
        # Not the error's own text, which could quote the token.
        result["reasons"] = [f"unexpected {type(error).__name__}. Run this again once; if it fails the same way, tell nn-leader."]
    return print_tool_output(TOOL_NAME, result, EXIT_CODES)


if __name__ == "__main__":
    print(f"Run it as a module: {COMMAND} --check ACCOUNT. Without --check it stores a token, which only the user does.", file=sys.stderr)
    sys.exit(2)
