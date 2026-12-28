"""Run nn-gdocs auth status: tell whether each account can still sign in to Google."""

from __future__ import annotations

import datetime as dt
import sys
from typing import Any

import httpx

from nn_gdocs.agent_oauth_tokens import client_secret_path, config_dir, list_accounts, read_token_metadata, refresh_token_expires_in, token_path
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.print_cli_result__common import _TOOL_NAME, _one_line, _print_json

# auth status warns when a refresh token has fewer hours left than this (two days' notice).
REFRESH_TOKEN_WARN_HOURS = 48


def _run_auth_status(explicit_account: str | None) -> int:
    """Verify token refreshability and Google userinfo for one or all accounts."""
    try:
        cfg_dir = str(config_dir())
        secret_exists = client_secret_path().exists()
    except (OSError, RuntimeError, ValueError) as exc:
        msg = f"Failed to resolve nn-gdocs configuration directory: {exc}"
        print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
        _print_json(
            {
                "output_state": "error",
                "ok": False,
                "config_dir": None,
                "client_secret_exists": False,
                "accounts": [],
                "error": msg,
                "reasons": [msg],
            }
        )
        return 2

    if explicit_account is not None:
        accounts = [explicit_account]
    else:
        try:
            accounts = list_accounts()
        except OSError as exc:
            msg = f"Failed to list configured accounts: {exc}"
            print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
            _print_json(
                {
                    "output_state": "error",
                    "ok": False,
                    "config_dir": cfg_dir,
                    "client_secret_exists": secret_exists,
                    "accounts": [],
                    "error": msg,
                    "reasons": [msg],
                }
            )
            return 2

    if not accounts:
        msg = "No authenticated accounts found. Run: nn-gdocs auth login <account>"
        print(f"{_TOOL_NAME}: {msg}", file=sys.stderr)
        _print_json(
            {
                "output_state": "unhealthy",
                "ok": False,
                "config_dir": cfg_dir,
                "client_secret_exists": secret_exists,
                "accounts": [],
                "error": msg,
                "reasons": [msg],
            }
        )
        return 1

    results: list[dict[str, Any]] = []
    reasons: list[str] = []
    warnings: list[str] = []
    all_ok = True
    for acct in accounts:
        entry: dict[str, Any] = {"account": acct}
        try:
            entry["token_path"] = str(token_path(acct))
        except ValueError:
            pass

        try:
            meta = read_token_metadata(acct)
            entry["has_refresh_token"] = bool(meta.get("has_refresh_token"))
        except (OSError, ValueError, TypeError):
            entry["has_refresh_token"] = False

        try:
            with GoogleDocsClient(account=acct, force_refresh=True) as client:
                who = client.whoami()
            email = who.get("email")
            if not email:
                raise RuntimeError(f"Google userinfo did not return an email address for account {acct!r}.")
            entry["status"] = "ok"
            entry["email"] = email
            entry["has_refresh_token"] = True
            try:
                expires_in = refresh_token_expires_in(acct)
            except (RuntimeError, OSError, ValueError, TypeError) as exc:
                # The token works; only the optional expiry lookup failed, so warn without failing the account.
                expires_in = None
                entry["refresh_token_expiry_error"] = _one_line(exc)
                warnings.append(f"{acct}: could not check the refresh token expiry: {_one_line(exc)}")
            if expires_in is not None:
                expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=expires_in)
                entry["refresh_token_expires_at"] = expires_at.isoformat(timespec="minutes").replace("+00:00", "Z")
                hours = expires_in / 3600
                warning = (
                    f"{acct}: refresh token expires in {hours:.1f} h ({entry['refresh_token_expires_at']}): a 7-day grant from when "
                    f"the OAuth app was in Testing. Publish the app In production, then run: nn-gdocs auth login {acct}"
                )
                if hours < REFRESH_TOKEN_WARN_HOURS:
                    entry["warning"] = warning
                    warnings.append(warning)
        except (RuntimeError, FileNotFoundError, ValueError, TypeError, OSError, httpx.HTTPError) as exc:
            err_text = _one_line(exc)
            entry["status"] = "error"
            entry["error"] = err_text
            reasons.append(f"{acct}: {err_text}")
            all_ok = False

        results.append(entry)

    payload: dict[str, Any] = {
        "output_state": "ok" if all_ok else "unhealthy",
        "ok": all_ok,
        "config_dir": cfg_dir,
        "client_secret_exists": secret_exists,
        "accounts": results,
    }
    if warnings:
        payload["warnings"] = warnings
    if reasons:
        payload["reasons"] = reasons
    for line in warnings + reasons:
        print(f"{_TOOL_NAME}: {line}", file=sys.stderr)
    _print_json(payload)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
