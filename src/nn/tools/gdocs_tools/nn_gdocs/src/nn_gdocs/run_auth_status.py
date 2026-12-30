"""Run nn-gdocs auth status: tell whether each account can still sign in to Google."""

from __future__ import annotations

import datetime as dt
import sys
from typing import Any

import httpx

from nn_gdocs.agent_oauth_tokens import list_accounts, refresh_token_expires_in
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.print_cli_result__common import _TOOL_NAME, _one_line, _print_json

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


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
