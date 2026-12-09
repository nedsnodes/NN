from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.canaries.canary__shared import (
    CanaryFailed,
    CanaryNoAnswer,
    canary_github_accounts,
    parse_gh_include_output,
    validate_github_token,
    validate_live_suite_stamp_age,
)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
TOKEN = "github_pat_SECRET123"


def _gh(
    status: int | None, login: str = "mac-claude", expiration: str | None = "2027-08-25 18:44:55 UTC", exit_code: int = 0, stderr: str = "", extra: str = ""
):
    def run(cmd, **kwargs):
        run.calls.append((cmd, kwargs))
        if status is None:
            return subprocess.CompletedProcess(cmd, exit_code, "", stderr)
        headers = f"HTTP/2.0 {status} X\r\nContent-Type: application/json\r\n"
        if expiration:
            headers += f"Github-Authentication-Token-Expiration: {expiration}\r\n"
        headers += extra
        return subprocess.CompletedProcess(cmd, exit_code, f"{headers}\r\n{json.dumps({'login': login})}", "")

    run.calls = []
    return run


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    path = tmp_path / "mac-claude.token"
    path.write_text(TOKEN + "\n", encoding="utf-8")
    return path


def test_a_good_token_passes_and_goes_to_gh_only_by_environment(token_file, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "other")
    run = _gh(200)
    validate_github_token("mac-claude", token_file, run, NOW)
    cmd, kwargs = run.calls[0]
    assert cmd == ["gh", "api", "-i", "user"] and TOKEN not in " ".join(cmd)
    assert kwargs["env"]["GH_TOKEN"] == TOKEN and "GITHUB_TOKEN" not in kwargs["env"]


def test_a_token_without_an_expiration_header_passes(token_file) -> None:
    validate_github_token("mac-claude", token_file, _gh(200, expiration=None), NOW)


@pytest.mark.parametrize(
    ("run", "kind", "needle"),
    [
        (_gh(401, exit_code=1), CanaryFailed, "rejected"),
        (_gh(403, exit_code=1), CanaryFailed, "rejected"),
        (_gh(404, exit_code=1), CanaryFailed, "HTTP 404"),
        (_gh(200, login="someone-else"), CanaryFailed, "not 'mac-claude'"),
        (_gh(200, expiration="2026-12-15 00:00:00 UTC"), CanaryFailed, "expires"),
        (_gh(200, expiration="next tuesday"), CanaryFailed, "expected form"),
        (_gh(502, exit_code=1), CanaryNoAnswer, "HTTP 502"),
        (_gh(429, exit_code=1), CanaryNoAnswer, "HTTP 429"),
        (_gh(403, exit_code=1, extra="X-Ratelimit-Remaining: 0\r\n"), CanaryNoAnswer, "rate-limited"),
        (_gh(403, exit_code=1, extra="Retry-After: 60\r\n"), CanaryNoAnswer, "rate-limited"),
        (_gh(None, exit_code=1, stderr=f"dial tcp: no route; token {TOKEN}"), CanaryNoAnswer, "no HTTP response"),
    ],
)
def test_token_problems_are_failures_and_outages_are_no_answer(token_file, run, kind, needle) -> None:
    with pytest.raises(kind) as caught:
        validate_github_token("mac-claude", token_file, run, NOW)
    assert needle in str(caught.value) and TOKEN not in str(caught.value)


def test_a_200_with_a_body_that_isnt_json_is_no_answer(token_file) -> None:
    run = lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "HTTP/2.0 200 OK\n\n<html>", "")
    with pytest.raises(CanaryNoAnswer):
        validate_github_token("mac-claude", token_file, run, NOW)


@pytest.mark.parametrize("error", [OSError("no gh"), subprocess.TimeoutExpired("gh", 60)])
def test_gh_that_fails_to_run_is_no_answer(token_file, error) -> None:
    def run(cmd, **kwargs):
        raise error

    with pytest.raises(CanaryNoAnswer):
        validate_github_token("mac-claude", token_file, run, NOW)


def test_a_missing_or_empty_token_file_fails(tmp_path) -> None:
    with pytest.raises(CanaryFailed, match="can't read"):
        validate_github_token("mac-claude", tmp_path / "absent.token", _gh(200), NOW)
    (tmp_path / "empty.token").write_text("\n", encoding="utf-8")
    with pytest.raises(CanaryFailed, match="empty"):
        validate_github_token("mac-claude", tmp_path / "empty.token", _gh(200), NOW)


def test_accounts_are_the_agents_accounts_plus_the_merge_account(tmp_path) -> None:
    config = tmp_path / "nn-agents.json"
    config.write_text(json.dumps({"agents": {"a": {"github_account": "mac-claude"}, "b": {"github_account": "mac-claude"}}}), encoding="utf-8")
    assert canary_github_accounts(config) == ["mac-claude", "ned-review-merge"]


@pytest.mark.parametrize("text", [None, "not json", json.dumps({"agents": {"a": {}}}), json.dumps([1])])
def test_an_unreadable_agents_config_fails(tmp_path, text) -> None:
    config = tmp_path / "nn-agents.json"
    if text is not None:
        config.write_text(text, encoding="utf-8")
    with pytest.raises(CanaryFailed, match="can't read the agents' GitHub accounts"):
        canary_github_accounts(config)


def test_parse_gh_include_output_without_a_status_line() -> None:
    assert parse_gh_include_output("gh: oops") == (None, {}, "gh: oops")


def _stamp(tmp_path: Path, when: datetime | str) -> Path:
    path = tmp_path / "suite.last-run"
    path.write_text((when if isinstance(when, str) else when.strftime("%Y-%m-%dT%H:%M:%S%z")) + "\n", encoding="utf-8")
    return path


def test_a_recent_stamp_passes(tmp_path) -> None:
    validate_live_suite_stamp_age("suite", _stamp(tmp_path, NOW - timedelta(days=7, hours=23)), NOW)


@pytest.mark.parametrize(("when", "needle"), [(NOW - timedelta(days=8, hours=1), "8.0 days ago"), ("yesterday", "not a time"), (None, "never recorded a run")])
def test_an_old_missing_or_bad_stamp_fails(tmp_path, when, needle) -> None:
    path = _stamp(tmp_path, when) if when is not None else tmp_path / "absent.last-run"
    with pytest.raises(CanaryFailed, match=needle):
        validate_live_suite_stamp_age("suite", path, NOW)


def test_an_unreadable_stamp_fails(tmp_path) -> None:
    (tmp_path / "folder.last-run").mkdir()
    with pytest.raises(CanaryFailed, match="can't read"):
        validate_live_suite_stamp_age("suite", tmp_path / "folder.last-run", NOW)
