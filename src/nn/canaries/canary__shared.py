"""Validations behind NN's canary tests (NN Test Systems__hld §5), kept apart from the *__canary_test.py files so
plain uv run pytest can test them with fakes.

A validation returns when the outside thing behaves as NN expects. It raises CanaryFailed when it doesn't (a
verdict: someone must act) and CanaryNoAnswer when it couldn't tell (the network or a server was unavailable).
canary_tests_run reads the exception's name from pytest's report to tell the two apart.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

CANARY_GITHUB_MERGE_ACCOUNT = "ned-review-merge"  # pull_request_merge's account (the merge skill's --token-file)
CANARY_TOKEN_EXPIRY_WARN_DAYS = 14
CANARY_LIVE_SUITE_MAX_AGE_DAYS = 8  # live suites run at least weekly (live_test_timer_run)
CANARY_GH_TIMEOUT_S = 60

Runner = Callable[..., subprocess.CompletedProcess]


class CanaryFailed(Exception):
    """The outside thing doesn't behave as NN expects."""


class CanaryNoAnswer(Exception):
    """The check couldn't reach a verdict: something outside NN was unavailable."""


def canary_github_accounts(agents_config: Path) -> list[str]:
    """Every GitHub account ned-box uses: each named agent's github_account, plus the merge account."""
    try:
        config = json.loads(agents_config.read_text(encoding="utf-8"))
        agents = config["agents"]
        accounts = {agent["github_account"] for agent in agents.values()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise CanaryFailed(f"can't read the agents' GitHub accounts from {agents_config}: {type(error).__name__}: {error}") from error
    return sorted(accounts | {CANARY_GITHUB_MERGE_ACCOUNT})


def parse_gh_include_output(text: str) -> tuple[int | None, dict[str, str], str]:
    """Split gh api -i output into (HTTP status, lower-cased headers, body)."""
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    lines = head.splitlines()
    if not lines or not lines[0].startswith("HTTP/"):
        return None, {}, text
    parts = lines[0].split()
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return status, headers, body


def validate_github_token(account: str, token_file: Path, run: Runner, now: datetime) -> None:
    """GET /user with the account's token: it must answer as account and not expire within the warning window.

    Read-only. The token goes to gh by environment only and never into a message.
    """
    try:
        token = token_file.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise CanaryFailed(f"can't read {account}'s token file {token_file}: {error.strerror}") from None
    if not token:
        raise CanaryFailed(f"{account}'s token file {token_file} is empty")
    environment = {key: value for key, value in os.environ.items() if key not in ("GH_TOKEN", "GITHUB_TOKEN")}
    environment["GH_TOKEN"] = token
    try:
        completed = run(["gh", "api", "-i", "user"], env=environment, capture_output=True, text=True, timeout=CANARY_GH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CanaryNoAnswer(f"gh api user for {account} failed to run: {type(error).__name__}") from None
    status, headers, body = parse_gh_include_output(completed.stdout)
    if status is None:
        stderr = completed.stderr.replace(token, "[token]").strip()[-200:]
        raise CanaryNoAnswer(f"gh api user for {account} exited {completed.returncode} with no HTTP response: {stderr}")
    if status == 429 or status >= 500 or (status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers)):
        raise CanaryNoAnswer(f"GitHub answered HTTP {status} for {account} (rate-limited or unavailable)")
    if status in (401, 403):
        raise CanaryFailed(f"GitHub rejected {account}'s token (HTTP {status}): it has expired or been revoked; Ned must issue a new one")
    if status != 200:
        raise CanaryFailed(f"GET /user with {account}'s token answered HTTP {status}")
    try:
        login = json.loads(body).get("login")
    except (ValueError, AttributeError):
        raise CanaryNoAnswer(f"GET /user with {account}'s token answered 200 with a body that isn't a JSON object") from None
    if login != account:
        raise CanaryFailed(f"{token_file} holds a token for {login!r}, not {account!r}")
    expiration = headers.get("github-authentication-token-expiration")
    if not expiration:
        return
    try:
        expires = datetime.strptime(expiration.removesuffix(" UTC"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        raise CanaryFailed(f"{account}'s token expiration header {expiration!r} isn't in the expected form; update this canary") from None
    days_left = (expires - now).total_seconds() / 86400
    if days_left < CANARY_TOKEN_EXPIRY_WARN_DAYS:
        raise CanaryFailed(f"{account}'s token expires {expiration} (in {max(days_left, 0):.1f} days); Ned must issue a new one before then")


def validate_live_suite_stamp_age(suite: str, stamp: Path, now: datetime) -> None:
    """The suite's last recorded run must have started within CANARY_LIVE_SUITE_MAX_AGE_DAYS."""
    try:
        text = stamp.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise CanaryFailed(f"live suite {suite} has never recorded a run ({stamp} is missing); is nn-live-tests.timer enabled?") from None
    except OSError as error:
        raise CanaryFailed(f"can't read {stamp}: {error.strerror}") from None
    try:
        last = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        raise CanaryFailed(f"{stamp} holds {text[:40]!r}, not a time like 2026-12-08T18:36:00-0800") from None
    age_days = (now - last).total_seconds() / 86400
    if age_days > CANARY_LIVE_SUITE_MAX_AGE_DAYS:
        raise CanaryFailed(
            f"live suite {suite} last ran {age_days:.1f} days ago ({text}); check systemctl --user status nn-live-tests.timer and "
            f"~/.local/state/nn-tests/live_test_timer.json on ned-box"
        )
