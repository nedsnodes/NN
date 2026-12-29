"""Tell what an error answer of Google's API means, without printing what may be private in it."""

from __future__ import annotations

import sys
from typing import Any
from urllib.parse import urlparse

import httpx

from nn_gdocs import log_unusual_event

_ALLOWLISTED_API_STATUSES: set[str] = {
    "INVALID_ARGUMENT",
    "FAILED_PRECONDITION",
    "UNAUTHENTICATED",
    "PERMISSION_DENIED",
    "NOT_FOUND",
    "ALREADY_EXISTS",
    "RESOURCE_EXHAUSTED",
    "ABORTED",
    "UNAVAILABLE",
    "DEADLINE_EXCEEDED",
    "INTERNAL",
}
_ALLOWLISTED_API_REASONS: set[str] = {
    "SERVICE_DISABLED",
    "ACCESS_TOKEN_EXPIRED",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
    "RATE_LIMIT_EXCEEDED",
    "notFound",
    "forbidden",
    "insufficientFilePermissions",
    "authError",
    "invalid",
    "badRequest",
    "failedPrecondition",
    "exportSizeLimitExceeded",
    "fileNotExportable",
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "dailyLimitExceeded",
    "storageQuotaExceeded",
}
# Drive gives its rate limit as HTTP 403 with one of these reasons. Its limits for a day and for sharing have other reasons.
_RATE_LIMIT_403_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED"})
_IS_LOGGED = "nn_gdocs_is_logged"  # in the extensions of an answer that has its unusual event, because an answer is looked at several times


def _api_error(resp: httpx.Response) -> dict[str, Any]:
    """The error object in Google's answer, or an empty dict if the answer holds none."""
    try:
        body = resp.json()
    except ValueError as error:
        if _IS_LOGGED not in resp.extensions:
            resp.extensions[_IS_LOGGED] = True
            log_unusual_event(
                "7ed1703aa5ffe913c510acc4de942eb4", "outside_service_failed", "Google's answer to a refused request isn't JSON", error, status=resp.status_code
            )
        return {}
    err = body.get("error") if isinstance(body, dict) else None
    return err if isinstance(err, dict) else {}


def _api_error_reasons(resp: httpx.Response) -> list[str]:
    """The reasons in Google's answer, also those that aren't allowlisted: Drive's own (errors) before the general ones (details)."""
    err = _api_error(resp)
    items = [*(err.get("errors") or []), *(err.get("details") or [])]
    return [item["reason"] for item in items if isinstance(item, dict) and isinstance(item.get("reason"), str)]


def _api_error_reason(resp: httpx.Response) -> str | None:
    """The first allowlisted reason in Google's answer."""
    return next((reason for reason in _api_error_reasons(resp) if reason in _ALLOWLISTED_API_REASONS), None)


def _is_rate_limit(resp: httpx.Response) -> bool:
    """True when Google refused the request for its rate limit: HTTP 429, or 403 with a reason that says so."""
    return resp.status_code == 429 or (resp.status_code == 403 and _api_error_reason(resp) in _RATE_LIMIT_403_REASONS)


def _safe_api_error_message(operation: str, resp: httpx.Response) -> str:
    """Build a secret-free API error message using only operation, status code, and allowlisted reason."""
    parts = [f"Google API {operation} failed (HTTP {resp.status_code}"]
    status = _api_error(resp).get("status")
    if isinstance(status, str) and status in _ALLOWLISTED_API_STATUSES:
        parts.append(f", status={status}")
    if reason := _api_error_reason(resp):
        parts.append(f", reason={reason}")
    parts.append(").")
    return "".join(parts)


def _is_unshared_doc(resp: httpx.Response) -> bool:
    """Whether the Docs API refused a read because the doc isn't shared with the account. Its other refusals, such as a missing scope, give details."""
    if resp.status_code != 403:
        return False
    err = _api_error(resp)
    return err.get("status") == "PERMISSION_DENIED" and not err.get("errors") and not err.get("details")


def _not_found_message(operation: str, resp: httpx.Response, url: str, account: str) -> str:
    """The message for HTTP 404, and for a doc that isn't shared with the account.

    The missing ID is in the address, except for a thread in a batchUpdate and for a folder that is listed or created in.
    """
    path = urlparse(url).path
    missing = f"Google found nothing at {path}"
    if path.endswith(":batchUpdate"):
        missing = f"A comment or suggestion that the command names isn't there, or {missing}"
    elif path.endswith("/files"):
        missing = "Google didn't find the folder (the one you gave, or else the configured NN folder)"
    return (
        f"{_safe_api_error_message(operation, resp)} {missing}, or the signed-in account has no access to it. Check each ID you gave "
        f"(a title is not an ID), then the account: nn-gdocs --account {account} auth whoami, or the MCP tool gdocs_whoami, shows it."
    )


def _is_revision_mismatch_response(resp: httpx.Response) -> bool:
    """Return True when Google Docs API returns HTTP 400 for a stale requiredRevisionId.

    Live Docs API v1 returns HTTP 400 with ``status="INVALID_ARGUMENT"`` and message
    ``"The required revision ID '...' does not match the latest revision."``; we also match
    ``status="FAILED_PRECONDITION"`` for backwards compatibility with mocks/older surfaces.
    """
    if resp.status_code != 400:
        return False
    try:
        payload = resp.json()
    except ValueError:
        return False
    err = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(err, dict):
        return False
    status = str(err.get("status") or "")
    msg = str(err.get("message") or "").lower()
    if status == "FAILED_PRECONDITION":
        return "revision" in msg
    return "required revision id" in msg and "does not match" in msg


def _is_precondition_refusal(resp: httpx.Response) -> bool:
    """Return True for HTTP 400 FAILED_PRECONDITION, which is how Google refuses an insert into a full doc."""
    if resp.status_code != 400:
        return False
    try:
        payload = resp.json()
    except ValueError:
        return False
    err = payload.get("error") if isinstance(payload, dict) else None
    return isinstance(err, dict) and err.get("status") == "FAILED_PRECONDITION"


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
