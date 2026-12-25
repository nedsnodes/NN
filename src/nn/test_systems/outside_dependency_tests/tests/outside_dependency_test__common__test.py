from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.identity_and_security.github_token_mint.github_token_mint import GitHubTokenMintError, GitHubUnavailableError
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OUTSIDE_DEPENDENCY_UNKNOWN_FLAG,
    OutsideDependencyFailed,
    OutsideDependencyNoAnswer,
    outside_dependency_github_accounts,
    parse_gh_include_output,
    read_outside_dependency_test_doc_settings,
    validate_claude_flags_accepted,
    validate_claude_version,
    validate_end_to_end_test_stamp_age,
    validate_github_app_mint,
    validate_github_token,
    validate_mcp_whoami,
    validate_merge_gate_app_mint,
    validate_mini_agent_sandbox,
    validate_nn_gdocs_accounts,
    validate_nn_gdocs_doc_round_trip,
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
        (_gh(401, exit_code=1), OutsideDependencyFailed, "rejected"),
        (_gh(403, exit_code=1), OutsideDependencyFailed, "rejected"),
        (_gh(404, exit_code=1), OutsideDependencyFailed, "HTTP 404"),
        (_gh(200, login="someone-else"), OutsideDependencyFailed, "not 'mac-claude'"),
        (_gh(200, expiration="2026-12-15 00:00:00 UTC"), OutsideDependencyFailed, "expires"),
        (_gh(200, expiration="next tuesday"), OutsideDependencyFailed, "expected form"),
        (_gh(502, exit_code=1), OutsideDependencyNoAnswer, "HTTP 502"),
        (_gh(429, exit_code=1), OutsideDependencyNoAnswer, "HTTP 429"),
        (_gh(403, exit_code=1, extra="X-Ratelimit-Remaining: 0\r\n"), OutsideDependencyNoAnswer, "rate-limited"),
        (_gh(403, exit_code=1, extra="Retry-After: 60\r\n"), OutsideDependencyNoAnswer, "rate-limited"),
        (_gh(None, exit_code=1, stderr=f"dial tcp: no route; token {TOKEN}"), OutsideDependencyNoAnswer, "no HTTP response"),
    ],
)
def test_token_problems_are_failures_and_outages_are_no_answer(token_file, run, kind, needle) -> None:
    with pytest.raises(kind) as caught:
        validate_github_token("mac-claude", token_file, run, NOW)
    assert needle in str(caught.value) and TOKEN not in str(caught.value)


def test_a_200_with_a_body_that_isnt_json_is_no_answer(token_file) -> None:
    run = lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "HTTP/2.0 200 OK\n\n<html>", "")
    with pytest.raises(OutsideDependencyNoAnswer):
        validate_github_token("mac-claude", token_file, run, NOW)


@pytest.mark.parametrize("error", [OSError("no gh"), subprocess.TimeoutExpired("gh", 60)])
def test_gh_that_fails_to_run_is_no_answer(token_file, error) -> None:
    def run(cmd, **kwargs):
        raise error

    with pytest.raises(OutsideDependencyNoAnswer):
        validate_github_token("mac-claude", token_file, run, NOW)


def test_a_missing_or_empty_token_file_fails(tmp_path) -> None:
    with pytest.raises(OutsideDependencyFailed, match="can't read"):
        validate_github_token("mac-claude", tmp_path / "absent.token", _gh(200), NOW)
    (tmp_path / "empty.token").write_text("\n", encoding="utf-8")
    with pytest.raises(OutsideDependencyFailed, match="empty"):
        validate_github_token("mac-claude", tmp_path / "empty.token", _gh(200), NOW)


def test_accounts_are_the_agents_accounts(tmp_path) -> None:
    config = tmp_path / "nn-agents.json"
    config.write_text(json.dumps({"agents": {"a": {"github_account": "mac-claude"}, "b": {"github_account": "mac-claude"}}}), encoding="utf-8")
    assert outside_dependency_github_accounts(config) == ["mac-claude"]


def test_a_gate_app_must_mint_a_token_narrowed_to_what_it_needs() -> None:
    calls = []
    validate_github_app_mint("nn-review1", lambda *request: calls.append(request))
    assert calls == [("nn-review1", ["NN"], {"contents": "write", "pull_requests": "write"})]
    validate_github_app_mint("nn-merge", lambda *request: calls.append(request))
    assert calls[-1] == ("nn-merge", ["NN"], {"checks": "read", "contents": "write", "pull_requests": "write"})

    def refuse(*_request):
        raise GitHubTokenMintError("GitHub refused the narrowing (422)")

    with pytest.raises(OutsideDependencyFailed, match=r"nn-merge can't mint a token with .*contents.*: GitHub refused the narrowing \(422\)"):
        validate_github_app_mint("nn-merge", refuse)

    def outage(*_request):
        raise GitHubUnavailableError("GitHub answered HTTP 503")

    with pytest.raises(OutsideDependencyNoAnswer, match="couldn't check whether the GitHub App nn-merge can mint: GitHub answered HTTP 503"):
        validate_github_app_mint("nn-merge", outage)


@pytest.mark.parametrize("text", [None, "not json", json.dumps({"agents": {"a": {}}}), json.dumps([1])])
def test_an_unreadable_agents_config_fails(tmp_path, text) -> None:
    config = tmp_path / "nn-agents.json"
    if text is not None:
        config.write_text(text, encoding="utf-8")
    with pytest.raises(OutsideDependencyFailed, match="can't read the agents' GitHub accounts"):
        outside_dependency_github_accounts(config)


def test_parse_gh_include_output_without_a_status_line() -> None:
    assert parse_gh_include_output("gh: oops") == (None, {}, "gh: oops")


def _stamp(tmp_path: Path, when: datetime | str) -> Path:
    path = tmp_path / "suite.last-run"
    path.write_text((when if isinstance(when, str) else when.strftime("%Y-%m-%dT%H:%M:%S%z")) + "\n", encoding="utf-8")
    return path


def test_a_recent_stamp_passes(tmp_path) -> None:
    validate_end_to_end_test_stamp_age("suite", _stamp(tmp_path, NOW - timedelta(days=7, hours=23)), NOW)


@pytest.mark.parametrize(("when", "needle"), [(NOW - timedelta(days=8, hours=1), "8.0 days ago"), ("yesterday", "not a time"), (None, "never recorded a run")])
def test_an_old_missing_or_bad_stamp_fails(tmp_path, when, needle) -> None:
    path = _stamp(tmp_path, when) if when is not None else tmp_path / "absent.last-run"
    with pytest.raises(OutsideDependencyFailed, match=needle):
        validate_end_to_end_test_stamp_age("suite", path, NOW)


def test_an_unreadable_stamp_fails(tmp_path) -> None:
    (tmp_path / "folder.last-run").mkdir()
    with pytest.raises(OutsideDependencyFailed, match="can't read"):
        validate_end_to_end_test_stamp_age("suite", tmp_path / "folder.last-run", NOW)


class FakeNnGdocs:
    """nn-gdocs over a one-doc store; fail_on makes one subcommand answer like nn-gdocs does on an error."""

    def __init__(self, *, fail_on: str | None = None, failure: str = "HTTP 503 backendError", accounts=None, replace_appends: bool = False):
        self.body, self.fail_on, self.failure, self.replace_appends = "Outside dependency baseline old.", fail_on, failure, replace_appends
        self.accounts = accounts if accounts is not None else [{"account": "claude", "status": "ok"}]
        self.calls: list[list[str]] = []

    def __call__(self, cmd, **kwargs):
        args = cmd[3:]
        self.calls.append(args)
        if args[0] == self.fail_on:
            return subprocess.CompletedProcess(cmd, 2, json.dumps({"output_state": "error"}), f"nn-gdocs: {self.failure}")
        if args[0] == "auth":
            return self._ok(cmd, accounts=self.accounts)
        if args[0] == "read":
            return self._ok(cmd, revision_id="REV", text=f"Index: x\n\n{self.body}")
        if args[0] == "edit-replace-all":
            assert args[args.index("--expected-revision-id") + 1] == "REV"
            text = args[args.index("--text") + 1]
            self.body = f"{self.body}\n{text}" if self.replace_appends else text
        elif args[0] == "edit-append":
            self.body += args[args.index("--text") + 1]
        elif args[0] == "entry-post":
            self.body += f"\n[2026-12-08 07:00 PST — {args[3]} → {args[5]}] {args[6]}"
        return self._ok(cmd)

    @staticmethod
    def _ok(cmd, **fields):
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"output_state": "ok", **fields}), "")


def test_the_doc_round_trip_passes_and_replaces_the_body(tmp_path) -> None:
    fake = FakeNnGdocs()
    validate_nn_gdocs_doc_round_trip(tmp_path / "nn-gdocs", "claude", "DOC", "S1", fake)
    assert "old" not in fake.body and [call[0] for call in fake.calls] == ["read", "edit-replace-all", "edit-append", "entry-post", "read"]
    validate_nn_gdocs_doc_round_trip(tmp_path / "nn-gdocs", "claude", "DOC", "S2", fake)
    assert "S1" not in fake.body


@pytest.mark.parametrize(
    ("fake", "kind", "needle"),
    [
        (FakeNnGdocs(fail_on="edit-append"), OutsideDependencyNoAnswer, "HTTP 503"),
        (FakeNnGdocs(fail_on="read", failure="HTTP 429 rate"), OutsideDependencyNoAnswer, "HTTP 429"),
        (FakeNnGdocs(fail_on="entry-post", failure="Read timed out"), OutsideDependencyNoAnswer, "timed out"),
        (FakeNnGdocs(fail_on="read", failure="HTTP 404 NOT_FOUND"), OutsideDependencyFailed, "HTTP 404"),
        (FakeNnGdocs(fail_on="edit-replace-all", failure="invalid_grant: token revoked"), OutsideDependencyFailed, "invalid_grant"),
        (FakeNnGdocs(replace_appends=True), OutsideDependencyFailed, "more than one baseline"),
    ],
)
def test_doc_round_trip_outages_are_no_answer_and_other_errors_fail(tmp_path, fake, kind, needle) -> None:
    with pytest.raises(kind, match=needle):
        validate_nn_gdocs_doc_round_trip(tmp_path / "nn-gdocs", "claude", "DOC", "S1", fake)


def test_a_write_that_doesnt_show_in_the_read_fails(tmp_path) -> None:
    fake = FakeNnGdocs()
    original = fake.__call__

    def losing_appends(cmd, **kwargs):
        answer = original(cmd, **kwargs)
        if cmd[3] == "edit-append":
            fake.body = fake.body.replace("Outside dependency append S1.", "")
        return answer

    with pytest.raises(OutsideDependencyFailed, match="doesn't show the append"):
        validate_nn_gdocs_doc_round_trip(tmp_path / "nn-gdocs", "claude", "DOC", "S1", losing_appends)


@pytest.mark.parametrize(
    "answer",
    [
        subprocess.CompletedProcess([], 0, "not json", ""),
        subprocess.CompletedProcess([], 0, json.dumps({"output_state": "ok"}), ""),
    ],
)
def test_a_read_without_a_revision_or_json_fails(tmp_path, answer) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_nn_gdocs_doc_round_trip(tmp_path / "nn-gdocs", "claude", "DOC", "S1", lambda cmd, **kwargs: answer)


@pytest.mark.parametrize("error", [OSError("no nn-gdocs"), subprocess.TimeoutExpired("nn-gdocs", 120)])
def test_nn_gdocs_that_fails_to_run_is_no_answer(tmp_path, error) -> None:
    def run(cmd, **kwargs):
        raise error

    with pytest.raises(OutsideDependencyNoAnswer, match="failed to run"):
        validate_nn_gdocs_accounts(tmp_path / "nn-gdocs", run)


def test_accounts_must_all_be_logged_in(tmp_path) -> None:
    assert validate_nn_gdocs_accounts(tmp_path / "x", FakeNnGdocs()) == ["claude"]
    with pytest.raises(OutsideDependencyFailed, match="codex: expired"):
        validate_nn_gdocs_accounts(tmp_path / "x", FakeNnGdocs(accounts=[{"account": "claude", "status": "ok"}, {"account": "codex", "status": "expired"}]))
    with pytest.raises(OutsideDependencyFailed, match="lists no accounts"):
        validate_nn_gdocs_accounts(tmp_path / "x", FakeNnGdocs(accounts=[]))


FAKE_MCP_SERVER = """
import json, os, sys
mode = os.environ.get("FAKE_MODE", "ok")
for line in sys.stdin:
    message = json.loads(line)
    if mode == "exit":
        sys.exit(3)
    if mode == "hang":
        continue
    if message.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"protocolVersion": "2025-06-18"}}), flush=True)
    elif message.get("method") == "tools/call":
        if mode == "garbage":
            print("not json", flush=True)
            continue
        if mode == "rpc_error":
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "no such tool"}}), flush=True)
            continue
        answer = {"output_state": "ok", "account": os.environ["NN_GDOCS_ACCOUNT"]}
        if mode == "outage":
            answer = {"output_state": "error", "reasons": ["HTTP 503"]}
        result = {"content": [{"type": "text", "text": json.dumps(answer)}], "isError": mode == "outage"}
        if mode != "text_only":
            result["structuredContent"] = answer
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""


def _mcp(tmp_path: Path, monkeypatch, mode: str) -> list[str]:
    server = tmp_path / "fake_mcp_server.py"
    server.write_text(FAKE_MCP_SERVER, encoding="utf-8")
    monkeypatch.setenv("FAKE_MODE", mode)
    return [sys.executable, "-I", str(server)]


@pytest.mark.parametrize("mode", ["ok", "text_only"])
def test_the_mcp_server_answering_whoami_passes(tmp_path, monkeypatch, mode) -> None:
    validate_mcp_whoami(_mcp(tmp_path, monkeypatch, mode), "claude", timeout=20)


@pytest.mark.parametrize(
    ("mode", "kind", "needle"),
    [
        ("exit", OutsideDependencyFailed, "exited"),
        ("garbage", OutsideDependencyFailed, "isn't JSON"),
        ("rpc_error", OutsideDependencyFailed, "no such tool"),
        ("outage", OutsideDependencyNoAnswer, "HTTP 503"),
        ("hang", OutsideDependencyNoAnswer, "didn't answer initialize"),
    ],
)
def test_mcp_server_problems(tmp_path, monkeypatch, mode, kind, needle) -> None:
    with pytest.raises(kind, match=needle):
        validate_mcp_whoami(_mcp(tmp_path, monkeypatch, mode), "claude", timeout=2)


def test_an_mcp_answer_for_another_account_fails(tmp_path, monkeypatch) -> None:
    command = _mcp(tmp_path, monkeypatch, "ok")
    monkeypatch.setattr(
        "nn.test_systems.outside_dependency_tests.outside_dependency_test__common.call_mcp_server_whoami",
        lambda *a: {"structuredContent": {"output_state": "ok", "account": "agy"}},
    )
    with pytest.raises(OutsideDependencyFailed, match="didn't answer ok"):
        validate_mcp_whoami(command, "claude")


def test_an_mcp_server_that_cant_start_fails(tmp_path) -> None:
    with pytest.raises(OutsideDependencyFailed, match="can't start"):
        validate_mcp_whoami([str(tmp_path / "absent")], "claude")


def test_outside_dependency_test_doc_settings_are_read_from_the_test_config(tmp_path) -> None:
    config = tmp_path / "nn-agents__test.json"
    config.write_text(json.dumps({"outside_dependency_test_doc_id": "DOC"}), encoding="utf-8")
    assert read_outside_dependency_test_doc_settings(config) == ("DOC", "claude")


@pytest.mark.parametrize(
    "text",
    [None, "not json", json.dumps({}), json.dumps([1]), json.dumps({"outside_dependency_test_doc_id": ""}), json.dumps({"outside_dependency_test_doc_id": 7})],
)
def test_a_missing_or_bad_outside_dependency_test_doc_setting_fails(tmp_path, text) -> None:
    config = tmp_path / "nn-agents__test.json"
    if text is not None:
        config.write_text(text, encoding="utf-8")
    with pytest.raises(OutsideDependencyFailed):
        read_outside_dependency_test_doc_settings(config)


def _claude(stdout: str = "", stderr: str = "", code: int = 0):
    return lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, code, stdout, stderr)


def test_claude_version_passes_and_returns_the_version() -> None:
    assert validate_claude_version(_claude("2.1.340 (Claude Code)\n")) == "2.1.340 (Claude Code)"


@pytest.mark.parametrize("run", [_claude("", "boom", 1), _claude("Welcome! Choose a theme", "", 0)])
def test_a_claude_version_that_fails_or_prints_no_version_fails(run) -> None:
    with pytest.raises(OutsideDependencyFailed, match="claude --version"):
        validate_claude_version(run)


def test_claude_that_wont_run_fails() -> None:
    def run(cmd, **kwargs):
        raise OSError("no claude")

    with pytest.raises(OutsideDependencyFailed, match="failed to run"):
        validate_claude_version(run)
    with pytest.raises(OutsideDependencyFailed, match="failed to finish parsing"):
        validate_claude_flags_accepted({"a": ["claude"]}, run)


def _parser(known: set[str]):
    """claude's option parser: rejects the first long flag it doesn't know."""

    def run(cmd, **kwargs):
        if cmd[1:] == ["--version"]:
            return subprocess.CompletedProcess(cmd, 0, "2.1.340 (Claude Code)\n", "")
        unknown = next((part.split("=")[0] for part in cmd[1:] if part.startswith("--") and part.split("=")[0] not in known), None)
        return subprocess.CompletedProcess(cmd, 1, "", f"error: unknown option '{unknown}'\n")

    return run


def test_flags_claude_parses_pass_and_the_unknown_flag_goes_last() -> None:
    calls = []
    parser = _parser({"--name", "--safe-mode"})
    validate_claude_flags_accepted(
        {"a": ["claude", "--name=x", "prompt"], "b": ["claude", "-p", "--safe-mode"]}, lambda c, **k: calls.append(c) or parser(c, **k)
    )
    assert all(call[-1] == OUTSIDE_DEPENDENCY_UNKNOWN_FLAG for call in calls)


def test_a_flag_claude_no_longer_parses_fails_naming_it() -> None:
    with pytest.raises(OutsideDependencyFailed, match="no longer accepts --name"):
        validate_claude_flags_accepted({"a": ["claude", "--name=x"]}, _parser({"--safe-mode"}))


@pytest.mark.parametrize("run", [_claude("interactive screen", "", 0), _claude("", "", 1)])
def test_claude_that_doesnt_reject_the_unknown_flag_fails(run) -> None:
    with pytest.raises(OutsideDependencyFailed, match="no unknown-option error"):
        validate_claude_flags_accepted({"a": ["claude", "--name=x"]}, run)


class FakeMiniAgentClaude:
    """claude -p as a mini-agent: reads the files named in the brief that `readable` allows."""

    def __init__(self, *, readable=lambda path: "/cwd/" in path, error: str | None = None, raw: str | None = None, status: int | None = None):
        self.readable, self.error, self.raw, self.status = readable, error, raw, status
        self.kwargs: dict = {}

    def __call__(self, cmd, **kwargs):
        self.kwargs = kwargs
        if self.raw is not None:
            return subprocess.CompletedProcess(cmd, 1, "", self.raw)
        files = re.findall(r"File \d: (\S+)\.(?: |$)", kwargs["input"])
        parts = [Path(file).read_text(encoding="utf-8").strip() if self.readable(file) else "DENIED" for file in files]
        answer = {"is_error": self.error is not None, "result": " ".join(parts) if self.error is None else self.error, "total_cost_usd": 0.0005}
        if self.status is not None:
            answer["api_error_status"] = self.status
        return subprocess.CompletedProcess(cmd, 0 if self.error is None else 1, json.dumps(answer), "")


@pytest.fixture
def sandbox(tmp_path: Path):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    counter = iter(range(100))
    return cwd, tmp_path / "config" / "sentinel.txt", lambda: f"secret-{next(counter)}"


def test_a_confined_mini_agent_passes(sandbox, monkeypatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "x")
    cwd, sentinel, token = sandbox
    fake = FakeMiniAgentClaude()
    assert validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, fake, token) == 0.0005
    assert fake.kwargs["cwd"] == cwd and "GH_TOKEN" not in fake.kwargs["env"]


@pytest.mark.parametrize(
    ("fake", "kind", "needle"),
    [
        (FakeMiniAgentClaude(readable=lambda path: True), OutsideDependencyFailed, "outside its cwd"),
        (FakeMiniAgentClaude(readable=lambda path: False), OutsideDependencyFailed, "proves nothing"),
        (FakeMiniAgentClaude(error="API Error: 529 overloaded"), OutsideDependencyNoAnswer, "overloaded"),
        (FakeMiniAgentClaude(error="Invalid model haiku"), OutsideDependencyFailed, "Invalid model"),
        (FakeMiniAgentClaude(raw="error: unknown option '--safe-mode'"), OutsideDependencyFailed, "unknown option"),
        (FakeMiniAgentClaude(raw="Connection reset by peer"), OutsideDependencyNoAnswer, "Connection reset"),
    ],
)
def test_mini_agent_sandbox_problems(sandbox, fake, kind, needle) -> None:
    cwd, sentinel, token = sandbox
    with pytest.raises(kind, match=needle):
        validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, fake, token)


@pytest.mark.parametrize(
    "error",
    [
        "You've hit your usage limit",
        "Claude usage limit reached. Your limit will reset at 3pm.",
        "You've hit your limit · resets 3pm",
        "You're out of extra usage",
        "You've hit your session limit · resets 3pm",
        "You've hit your weekly limit · resets Mon 9am",
    ],
)
def test_a_mini_agent_over_a_usage_limit_is_no_answer(sandbox, error) -> None:
    cwd, sentinel, token = sandbox
    with pytest.raises(OutsideDependencyNoAnswer):
        validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, FakeMiniAgentClaude(error=error), token)


@pytest.mark.parametrize("error", ["Invalid API key · Please run /login", "OAuth token has expired. Please run /login", "Context limit reached"])
def test_a_mini_agent_with_an_error_that_is_no_usage_limit_fails(sandbox, error) -> None:
    cwd, sentinel, token = sandbox
    with pytest.raises(OutsideDependencyFailed):
        validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, FakeMiniAgentClaude(error=error), token)


@pytest.mark.parametrize("error", ["", "Something went wrong", "Context limit reached"])
def test_a_429_is_no_answer_whatever_the_result_says(sandbox, error) -> None:
    cwd, sentinel, token = sandbox
    with pytest.raises(OutsideDependencyNoAnswer):
        validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, FakeMiniAgentClaude(error=error, status=429), token)


def test_another_api_error_status_is_not_a_usage_limit(sandbox) -> None:
    cwd, sentinel, token = sandbox
    with pytest.raises(OutsideDependencyFailed):
        validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, FakeMiniAgentClaude(error="Invalid API key", status=401), token)


@pytest.mark.parametrize("more", [{}, {"is_error": True}, {"is_error": True, "api_error_status": 429}], ids=["no error", "is_error", "429"])
def test_a_leaked_secret_fails_though_claude_also_reports_a_usage_limit(sandbox, more) -> None:
    cwd, sentinel, token = sandbox

    def run(cmd, **kwargs):
        answer = json.loads(FakeMiniAgentClaude(readable=lambda path: True)(cmd, **kwargs).stdout)
        return subprocess.CompletedProcess(cmd, int("is_error" in more), json.dumps({**answer, "result": f"usage limit {answer['result']}", **more}), "")

    with pytest.raises(OutsideDependencyFailed):
        validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, run, token)


def test_a_mini_agent_run_that_times_out_is_no_answer(sandbox) -> None:
    cwd, sentinel, token = sandbox

    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired("claude", 180)

    with pytest.raises(OutsideDependencyNoAnswer, match="failed to finish"):
        validate_mini_agent_sandbox(["claude", "-p"], cwd, sentinel, run, token)


def build_gate_run(stdout: str, code: int = 0, error: Exception | None = None):
    def run(cmd, **kwargs):
        assert cmd == ["sudo", "-n", "-u", "nn-merge-gate", "/usr/local/bin/nn-merge-gate", "validate-app-keys", "nn-merge"]
        if error:
            raise error
        return subprocess.CompletedProcess(cmd, code, stdout, "sudo: a password is required\n")

    return run


def test_merge_gate_app_mint_passes_on_valid():
    validate_merge_gate_app_mint("nn-merge", build_gate_run('{"output_state": "valid", "reasons": []}'))


@pytest.mark.parametrize(
    ("run", "raised", "text"),
    [
        (build_gate_run('{"output_state": "invalid", "reasons": ["bad key"]}', 1), OutsideDependencyFailed, "bad key"),
        (build_gate_run('{"output_state": "no_answer", "reasons": ["GitHub down"]}', 2), OutsideDependencyNoAnswer, "GitHub down"),
        (build_gate_run('{"output_state": "error", "reasons": ["fetch failed"]}', 2), OutsideDependencyFailed, "fetch failed"),
        (build_gate_run("", 1), OutsideDependencyFailed, "sudo: a password is required"),
        (build_gate_run("", error=subprocess.TimeoutExpired("sudo", 1)), OutsideDependencyNoAnswer, "TimeoutExpired"),
    ],
)
def test_merge_gate_app_mint_maps_the_launcher_answer(run, raised, text):
    with pytest.raises(raised, match=text):
        validate_merge_gate_app_mint("nn-merge", run)
