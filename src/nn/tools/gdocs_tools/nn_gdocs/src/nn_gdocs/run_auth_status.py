"""The auth commands of nn-gdocs: sign an account in, list the accounts, and tell whether each can still sign in to Google."""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from typing import Any

import httpx

from nn_gdocs.agent_oauth_tokens import client_secret_path, list_accounts, login, refresh_token_expires_in
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.print_cli_result__common import _TOOL_NAME, CommandList, _one_line, _print_json, _with_output_state

# auth status warns when a refresh token has fewer hours left than this (two days' notice).
REFRESH_TOKEN_WARN_HOURS = 48


def _run_auth_status(explicit_account: str | None) -> int:
    """Verify token refreshability and Google userinfo for one or all accounts."""
    accounts = [explicit_account] if explicit_account is not None else list_accounts()
    results: list[dict[str, Any]] = []
    reasons = [] if accounts else ["No authenticated accounts found. Run: nn-gdocs auth login <account>"]
    warnings: list[str] = []
    for acct in accounts:
        entry: dict[str, Any] = {"account": acct}
        results.append(entry)
        try:
            with GoogleDocsClient(account=acct, force_refresh=True) as client:
                email = client.whoami().get("email")
            if not email:
                raise RuntimeError(f"Google userinfo did not return an email address for account {acct!r}.")
        except (RuntimeError, ValueError, TypeError, OSError, httpx.HTTPError) as exc:
            entry |= {"status": "error", "error": _one_line(exc)}
            reasons.append(f"{acct}: {entry['error']}")
            continue
        entry |= {"status": "ok", "email": email}
        try:
            expires_in = refresh_token_expires_in(acct)
        except (RuntimeError, OSError, ValueError, TypeError) as exc:
            # The token works; only the optional expiry lookup failed, so warn without failing the account.
            entry["refresh_token_expiry_error"] = _one_line(exc)
            warnings.append(f"{acct}: could not check the refresh token expiry: {_one_line(exc)}")
            continue
        if expires_in is not None and (hours := expires_in / 3600) < REFRESH_TOKEN_WARN_HOURS:
            expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=expires_in)
            entry["warning"] = (
                f"{acct}: refresh token expires in {hours:.1f} h ({expires_at:%Y-%m-%dT%H:%MZ}): a 7-day grant from when "
                f"the OAuth app was in Testing. Publish the app In production, then run: nn-gdocs auth login {acct}"
            )
            warnings.append(entry["warning"])

    payload: dict[str, Any] = {"output_state": "unhealthy" if reasons else "ok", "accounts": results}
    if warnings:
        payload["warnings"] = warnings
    if reasons:
        payload["reasons"] = reasons
    for line in warnings + reasons:
        print(f"{_TOOL_NAME}: {line}", file=sys.stderr)
    _print_json(payload)
    return 1 if reasons else 0


def add_auth_commands(sub: CommandList) -> None:
    auth_p = sub.add_parser(
        "auth",
        help="Manage per-agent Google OAuth logins.",
        description="Manage per-agent Google OAuth logins. Exit 0 if healthy/succeeded, 1 if unhealthy, 2 on error.",
    )
    auth_sub = auth_p.add_subparsers(dest="auth_cmd", required=True)
    login_p = auth_sub.add_parser(
        "login",
        help="Sign in a named agent via browser OAuth.",
        description="Sign in a named agent via browser OAuth. Exit 0 if signed in, 2 on error.",
    )
    login_p.add_argument("agent_name", help="Short handle, e.g. agy, claude, codex.")
    login_p.add_argument("--no-browser", action="store_true", help="Print URL instead of opening browser.")
    auth_sub.add_parser(
        "list",
        help="List locally authenticated agent accounts.",
        description="List locally authenticated agent accounts. Exit 0 on success, 2 on error.",
    )
    auth_sub.add_parser(
        "whoami",
        help="Verify active token identity against Google userinfo.",
        description="Verify active token identity. Exit 0 if authenticated, 2 on error.",
    )
    status_p = auth_sub.add_parser(
        "status",
        help="Force-refresh and verify all (or one) configured agent OAuth tokens.",
        description=(
            "Force-refresh and verify configured agent OAuth tokens. "
            "Exit 0 if all checked accounts are healthy, 1 if any account is unhealthy or none exist, 2 on config/OS error."
        ),
    )
    status_p.add_argument(
        "--account",
        "-a",
        dest="account_to_check",
        help="Optional single account handle to check (defaults to all saved accounts).",
    )
    auth_p.set_defaults(run_without_client=_run_auth_command)


def _run_auth_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.auth_cmd == "status":
        if args.account and args.account_to_check:
            parser.error("argument --account/-a: given twice, but it takes one value; run the command once for each value")
        return _run_auth_status(args.account_to_check or args.account)
    if args.auth_cmd == "list":
        secret = client_secret_path()
        _print_json({"output_state": "ok", "client_secret": str(secret), "client_secret_exists": secret.exists(), "accounts": list_accounts()})
        return 0
    saved = {}
    if args.auth_cmd == "login":
        saved = {"saved_token": str(login(args.agent_name, open_browser=not args.no_browser))}
    with GoogleDocsClient(account=args.agent_name if saved else args.account) as client:
        _print_json(_with_output_state({**saved, **client.whoami()}))
    return 0


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
