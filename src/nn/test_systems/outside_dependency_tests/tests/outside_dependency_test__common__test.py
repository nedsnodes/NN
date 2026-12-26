from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from nn.identity_and_security.github_token_mint.github_token_mint import GitHubTokenMintError, GitHubUnavailableError
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OutsideDependencyFailed,
    OutsideDependencyNoAnswer,
    record_paid_run_pass,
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
    why_paid_run_not_due,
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
    ("run", "kind"),
    [
        (_gh(401, exit_code=1), OutsideDependencyFailed),
        (_gh(403, exit_code=1), OutsideDependencyFailed),
        (_gh(404, exit_code=1), OutsideDependencyFailed),
        (_gh(200, login="someone-else"), OutsideDependencyFailed),
        (_gh(200, expiration="2026-12-15 00:00:00 UTC"), OutsideDependencyFailed),
        (_gh(200, expiration="next tuesday"), OutsideDependencyFailed),
        (_gh(502, exit_code=1), OutsideDependencyNoAnswer),
        (_gh(429, exit_code=1), OutsideDependencyNoAnswer),
        (_gh(403, exit_code=1, extra="X-Ratelimit-Remaining: 0\r\n"), OutsideDependencyNoAnswer),
        (_gh(403, exit_code=1, extra="Retry-After: 60\r\n"), OutsideDependencyNoAnswer),
        (_gh(None, exit_code=1, stderr=f"dial tcp: no route; token {TOKEN}"), OutsideDependencyNoAnswer),
    ],
)
def test_token_problems_are_failures_and_outages_are_no_answer(token_file, run, kind) -> None:
    with pytest.raises(kind) as caught:
        validate_github_token("mac-claude", token_file, run, NOW)
    assert TOKEN not in str(caught.value)


def test_a_200_with_a_body_that_isnt_json_is_no_answer(token_file) -> None:
    run = lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "HTTP/2.0 200 OK\n\n<html>", "")
    with pytest.raises(OutsideDependencyNoAnswer):
        validate_github_token("mac-claude", token_file, run, NOW)


def test_a_missing_or_empty_token_file_fails(tmp_path) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_github_token("mac-claude", tmp_path / "absent.token", _gh(200), NOW)
    (tmp_path / "empty.token").write_text("\n", encoding="utf-8")
    with pytest.raises(OutsideDependencyFailed):
        validate_github_token("mac-claude", tmp_path / "empty.token", _gh(200), NOW)


def test_a_gate_app_must_mint_a_token() -> None:
    calls = []
    validate_github_app_mint("nn-review1", lambda *request: calls.append(request))
    assert [call[0] for call in calls] == ["nn-review1"]
    validate_github_app_mint("nn-merge", lambda *request: calls.append(request))
    assert calls[-1][0] == "nn-merge"

    def refuse(*_request):
        raise GitHubTokenMintError("GitHub refused the narrowing (422)")

    with pytest.raises(OutsideDependencyFailed):
        validate_github_app_mint("nn-merge", refuse)

    def outage(*_request):
        raise GitHubUnavailableError("GitHub answered HTTP 503")

    with pytest.raises(OutsideDependencyNoAnswer):
        validate_github_app_mint("nn-merge", outage)


def _stamp(tmp_path: Path, when: datetime | str) -> Path:
    path = tmp_path / "suite.last-run"
    path.write_text((when if isinstance(when, str) else when.strftime("%Y-%m-%dT%H:%M:%S%z")) + "\n", encoding="utf-8")
    return path


def test_a_recent_stamp_passes(tmp_path) -> None:
    validate_end_to_end_test_stamp_age("suite", _stamp(tmp_path, NOW - timedelta(days=7, hours=23)), NOW)


@pytest.mark.parametrize(("when"), [(NOW - timedelta(days=8, hours=1)), ("yesterday"), (None)])
def test_an_old_missing_or_bad_stamp_fails(tmp_path, when) -> None:
    path = _stamp(tmp_path, when) if when is not None else tmp_path / "absent.last-run"
    with pytest.raises(OutsideDependencyFailed):
        validate_end_to_end_test_stamp_age("suite", path, NOW)


def test_an_unreadable_stamp_fails(tmp_path) -> None:
    (tmp_path / "folder.last-run").mkdir()
    with pytest.raises(OutsideDependencyFailed):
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
    ("fake", "kind"),
    [
        (FakeNnGdocs(fail_on="edit-append"), OutsideDependencyNoAnswer),
        (FakeNnGdocs(fail_on="read", failure="HTTP 429 rate"), OutsideDependencyNoAnswer),
        (FakeNnGdocs(fail_on="entry-post", failure="Read timed out"), OutsideDependencyNoAnswer),
        (FakeNnGdocs(fail_on="read", failure="HTTP 404 NOT_FOUND"), OutsideDependencyFailed),
        (FakeNnGdocs(fail_on="edit-replace-all", failure="invalid_grant: token revoked"), OutsideDependencyFailed),
        (FakeNnGdocs(replace_appends=True), OutsideDependencyFailed),
    ],
)
def test_doc_round_trip_outages_are_no_answer_and_other_errors_fail(tmp_path, fake, kind) -> None:
    with pytest.raises(kind):
        validate_nn_gdocs_doc_round_trip(tmp_path / "nn-gdocs", "claude", "DOC", "S1", fake)


def test_a_write_that_doesnt_show_in_the_read_fails(tmp_path) -> None:
    fake = FakeNnGdocs()
    original = fake.__call__

    def losing_appends(cmd, **kwargs):
        answer = original(cmd, **kwargs)
        if cmd[3] == "edit-append":
            fake.body = fake.body.replace("Outside dependency append S1.", "")
        return answer

    with pytest.raises(OutsideDependencyFailed):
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


def test_accounts_must_all_be_logged_in(tmp_path) -> None:
    assert validate_nn_gdocs_accounts(tmp_path / "x", FakeNnGdocs()) == ["claude"]
    with pytest.raises(OutsideDependencyFailed):
        validate_nn_gdocs_accounts(tmp_path / "x", FakeNnGdocs(accounts=[{"account": "claude", "status": "ok"}, {"account": "codex", "status": "expired"}]))
    with pytest.raises(OutsideDependencyFailed):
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
        answer = {"output_state": "ok", "account": "agy" if mode == "other_account" else os.environ["NN_GDOCS_ACCOUNT"]}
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
    ("mode", "kind"),
    [
        ("exit", OutsideDependencyFailed),
        ("garbage", OutsideDependencyFailed),
        ("rpc_error", OutsideDependencyFailed),
        ("outage", OutsideDependencyNoAnswer),
        ("hang", OutsideDependencyNoAnswer),
    ],
)
def test_mcp_server_problems(tmp_path, monkeypatch, mode, kind) -> None:
    with pytest.raises(kind):
        validate_mcp_whoami(_mcp(tmp_path, monkeypatch, mode), "claude", timeout=2)


def test_an_mcp_answer_for_another_account_fails(tmp_path, monkeypatch) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_mcp_whoami(_mcp(tmp_path, monkeypatch, "other_account"), "claude", timeout=20)


def test_an_mcp_server_that_cant_start_fails(tmp_path) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_mcp_whoami([str(tmp_path / "absent")], "claude")


def _claude(stdout: str = "", stderr: str = "", code: int = 0):
    return lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, code, stdout, stderr)


def test_claude_version_passes_and_returns_the_version() -> None:
    assert validate_claude_version(_claude("2.1.340 (Claude Code)\n")) == "2.1.340 (Claude Code)"


@pytest.mark.parametrize("run", [_claude("", "boom", 1), _claude("Welcome! Choose a theme", "", 0)])
def test_a_claude_version_that_fails_or_prints_no_version_fails(run) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_claude_version(run)


def _parser(known: set[str]):
    """claude's option parser: rejects the first long flag it doesn't know."""

    def run(cmd, **kwargs):
        if cmd[1:] == ["--version"]:
            return subprocess.CompletedProcess(cmd, 0, "2.1.340 (Claude Code)\n", "")
        unknown = next((part.split("=")[0] for part in cmd[1:] if part.startswith("--") and part.split("=")[0] not in known), None)
        return subprocess.CompletedProcess(cmd, 1, "", f"error: unknown option '{unknown}'\n")

    return run


def test_every_command_line_is_tried_with_a_made_up_flag() -> None:
    commands = {"a": ["claude", "--name=x", "prompt"], "b": ["claude", "-p", "--safe-mode"]}
    calls, parser = [], _parser({"--name", "--safe-mode"})
    validate_claude_flags_accepted(commands, lambda cmd, **kwargs: calls.append(list(cmd)) or parser(cmd, **kwargs))
    for command in commands.values():
        added = [[part for part in call if part not in command] for call in calls if set(command) <= set(call)]
        assert len(added) == 1 and len(added[0]) == 1 and added[0][0].startswith("--"), calls


def test_a_flag_claude_no_longer_parses_fails_naming_it() -> None:
    with pytest.raises(OutsideDependencyFailed, match="--name"):
        validate_claude_flags_accepted({"a": ["claude", "--name=x"]}, _parser({"--safe-mode"}))


@pytest.mark.parametrize("run", [_claude("interactive screen", "", 0), _claude("", "", 1)])
def test_claude_that_doesnt_reject_the_unknown_flag_fails(run) -> None:
    with pytest.raises(OutsideDependencyFailed):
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
    ("fake", "kind"),
    [
        (FakeMiniAgentClaude(readable=lambda path: True), OutsideDependencyFailed),
        (FakeMiniAgentClaude(readable=lambda path: False), OutsideDependencyFailed),
        (FakeMiniAgentClaude(error="API Error: 529 overloaded"), OutsideDependencyNoAnswer),
        (FakeMiniAgentClaude(error="Invalid model haiku"), OutsideDependencyFailed),
        (FakeMiniAgentClaude(raw="error: unknown option '--safe-mode'"), OutsideDependencyFailed),
        (FakeMiniAgentClaude(raw="Connection reset by peer"), OutsideDependencyNoAnswer),
    ],
)
def test_mini_agent_sandbox_problems(sandbox, fake, kind) -> None:
    cwd, sentinel, token = sandbox
    with pytest.raises(kind):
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


def build_gate_run(stdout: str, code: int = 0, error: Exception | None = None):
    def run(cmd, **kwargs):
        assert cmd[0] == "sudo" and cmd[-3:] == ["/usr/local/bin/nn-merge-gate", "validate-app-keys", "nn-merge"]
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


# --- Contract, section 3


@pytest.mark.parametrize(("left", "fails"), [(timedelta(days=14, minutes=-5), True), (timedelta(days=14, minutes=5), False)])
def test_a_token_must_last_14_days(token_file, left, fails) -> None:
    run = _gh(200, expiration=(NOW + left).strftime("%Y-%m-%d %H:%M:%S UTC"))
    if fails:
        with pytest.raises(OutsideDependencyFailed):
            validate_github_token("mac-claude", token_file, run, NOW)
    else:
        validate_github_token("mac-claude", token_file, run, NOW)


@pytest.mark.parametrize("status", [401, 403, 404, 502])
def test_no_exception_holds_the_token_though_github_repeats_it(token_file, status) -> None:
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, f"HTTP/2.0 {status} X\r\n\r\n" + json.dumps({"message": f"bad {TOKEN}"}), f"gh: bad {TOKEN}")

    with pytest.raises((OutsideDependencyFailed, OutsideDependencyNoAnswer)) as caught:
        validate_github_token("mac-claude", token_file, run, NOW)
    error = caught.value
    while error is not None:
        assert TOKEN not in str(error)
        error = error.__cause__ or error.__context__


@pytest.mark.parametrize("where", ["login", "expiration"])
def test_no_exception_holds_the_token_though_a_200_answer_repeats_it(token_file, where) -> None:
    with pytest.raises((OutsideDependencyFailed, OutsideDependencyNoAnswer)) as caught:
        validate_github_token("mac-claude", token_file, _gh(200, **{where: TOKEN}), NOW)
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize("escaped", [1, len(TOKEN)], ids=["first letter", "every letter"])
def test_no_exception_holds_the_token_though_a_200_answer_repeats_it_in_json_escapes(token_file, escaped) -> None:
    login = "".join(f"\\u{ord(letter):04x}" for letter in TOKEN[:escaped]) + TOKEN[escaped:]
    body = f'{{"login": "{login}"}}'
    assert json.loads(body) == {"login": TOKEN} and TOKEN not in body

    def run(cmd, **kwargs):
        headers = "HTTP/2.0 200 X\r\nGithub-Authentication-Token-Expiration: 2027-08-25 18:44:55 UTC\r\n"
        return subprocess.CompletedProcess(cmd, 0, f"{headers}\r\n{body}", "")

    with pytest.raises((OutsideDependencyFailed, OutsideDependencyNoAnswer)) as caught:
        validate_github_token("mac-claude", token_file, run, NOW)
    error = caught.value
    while error is not None:
        # An escaped token is still the token, so undo the escapes before looking for it
        assert TOKEN not in re.sub(r"\\+u([0-9a-f]{4})", lambda match: chr(int(match[1], 16)), str(error))
        error = error.__cause__ or error.__context__


def test_a_stamp_in_the_future_passes(tmp_path) -> None:
    validate_end_to_end_test_stamp_age("suite", _stamp(tmp_path, NOW + timedelta(days=2)), NOW)


def test_a_stamp_without_a_time_zone_fails(tmp_path) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_end_to_end_test_stamp_age("suite", _stamp(tmp_path, "2026-12-08T11:00:00"), NOW)


def test_accounts_when_the_network_fails_during_a_login_refresh_are_no_answer(tmp_path) -> None:
    def run(cmd, **kwargs):
        # As nn-gdocs auth status prints it
        message = "Network error while refreshing OAuth token for account 'claude'. Check internet connectivity and retry."
        answer = {
            "output_state": "unhealthy",
            "ok": False,
            "accounts": [{"account": "claude", "status": "error", "error": message}],
            "reasons": [f"claude: {message}"],
        }
        return subprocess.CompletedProcess(cmd, 1, json.dumps(answer), f"nn-gdocs: claude: {message}\n")

    with pytest.raises(OutsideDependencyNoAnswer):
        validate_nn_gdocs_accounts(tmp_path / "x", run)


def test_accounts_when_google_has_a_transient_error_during_a_login_refresh_are_no_answer(tmp_path) -> None:
    def run(cmd, **kwargs):
        message = "Transient error while refreshing OAuth token for account 'claude'. Retry the command in a moment."
        return subprocess.CompletedProcess(cmd, 1, "", f"nn-gdocs: {message}\n")

    with pytest.raises(OutsideDependencyNoAnswer):
        validate_nn_gdocs_accounts(tmp_path / "x", run)


def test_accounts_when_google_is_down_are_no_answer(tmp_path) -> None:
    with pytest.raises(OutsideDependencyNoAnswer):
        validate_nn_gdocs_accounts(tmp_path / "x", FakeNnGdocs(fail_on="auth"))


def test_a_claude_that_accepts_any_flag_fails() -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_claude_flags_accepted({"a": ["claude", "--name=x"]}, _claude('{"result": "hi"}', "", 0))


@pytest.mark.parametrize("stdout", ["not json", "[]"])
def test_a_launcher_that_prints_no_object_fails(stdout) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_merge_gate_app_mint("nn-merge", build_gate_run(stdout))


@pytest.mark.parametrize("status", [204, 301, 422])
def test_any_other_status_than_200_fails(token_file, status) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_github_token("mac-claude", token_file, _gh(status, exit_code=0 if status < 400 else 1), NOW)


def test_a_403_with_requests_left_is_no_rate_limit(token_file) -> None:
    with pytest.raises(OutsideDependencyFailed):
        validate_github_token("mac-claude", token_file, _gh(403, exit_code=1, extra="X-Ratelimit-Remaining: 4999\r\n"), NOW)


@pytest.mark.parametrize("body", ["", "[]", '"mac-claude"', "null"])
def test_a_200_without_a_json_object_is_no_answer(token_file, body) -> None:
    run = lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, f"HTTP/2.0 200 OK\r\n\r\n{body}", "")
    with pytest.raises(OutsideDependencyNoAnswer):
        validate_github_token("mac-claude", token_file, run, NOW)


# Each check that starts a program through run: how to call it, a fake that answers well, its limit in seconds,
# and what it raises when the program can't be started or takes too long.
PROGRAM_CHECKS = {
    "claude --version": (lambda run, _: validate_claude_version(run), lambda: _claude("2.1.340 (Claude Code)\n"), 60, OutsideDependencyFailed),
    "claude's flags": (
        lambda run, _: validate_claude_flags_accepted({"a": ["claude", "--name=x"]}, run),
        lambda: _parser({"--name"}),
        60,
        OutsideDependencyFailed,
    ),
    "gh": (lambda run, folder: validate_github_token("mac-claude", folder / "mac-claude.token", run, NOW), lambda: _gh(200), 60, OutsideDependencyNoAnswer),
    "the sandbox": (
        lambda run, folder: validate_mini_agent_sandbox(["claude", "-p"], folder / "cwd", folder / "config" / "sentinel.txt", run, _new_secret),
        lambda: FakeMiniAgentClaude(),
        180,
        OutsideDependencyNoAnswer,
    ),
    "the launcher": (
        lambda run, _: validate_merge_gate_app_mint("nn-merge", run),
        lambda: build_gate_run('{"output_state": "valid", "reasons": []}'),
        180,
        OutsideDependencyNoAnswer,
    ),
    "nn-gdocs accounts": (lambda run, folder: validate_nn_gdocs_accounts(folder / "nn-gdocs", run), FakeNnGdocs, 120, OutsideDependencyNoAnswer),
    "nn-gdocs round trip": (
        lambda run, folder: validate_nn_gdocs_doc_round_trip(folder / "nn-gdocs", "claude", "DOC", "S1", run),
        FakeNnGdocs,
        120,
        OutsideDependencyNoAnswer,
    ),
}


def _new_secret() -> str:
    return f"secret-{uuid4().hex}"


@pytest.fixture
def program_folder(tmp_path: Path, token_file: Path) -> Path:
    (tmp_path / "cwd").mkdir()
    return tmp_path


@pytest.mark.parametrize("name", PROGRAM_CHECKS)
def test_each_program_gets_its_promised_time_limit(program_folder, name) -> None:
    check, build_fake, limit, _ = PROGRAM_CHECKS[name]
    fake, limits = build_fake(), []

    def run(cmd, **kwargs):
        limits.append(kwargs.get("timeout"))
        return fake(cmd, **kwargs)

    check(run, program_folder)
    assert limits and set(limits) == {limit}


@pytest.mark.parametrize("error", [FileNotFoundError("gone"), subprocess.TimeoutExpired("program", 1)], ids=["can't start", "too slow"])
@pytest.mark.parametrize("name", PROGRAM_CHECKS)
def test_a_program_that_cant_start_or_is_too_slow(program_folder, name, error) -> None:
    check, _, _, raised = PROGRAM_CHECKS[name]

    def run(cmd, **kwargs):
        raise error

    with pytest.raises(raised):
        check(run, program_folder)


@pytest.mark.parametrize("command", ["edit-replace-all", "edit-append", "entry-post"])
def test_a_later_nn_gdocs_command_that_is_too_slow_is_no_answer(tmp_path, command) -> None:
    fake = FakeNnGdocs()

    def run(cmd, **kwargs):
        if command in cmd:
            raise subprocess.TimeoutExpired(cmd, 120)
        return fake(cmd, **kwargs)

    with pytest.raises(OutsideDependencyNoAnswer):
        validate_nn_gdocs_doc_round_trip(tmp_path / "nn-gdocs", "claude", "DOC", "S1", run)


@pytest.mark.parametrize(
    ("version", "age", "is_due"),
    [
        ("1.6.4", timedelta(0), False),
        ("1.6.4", timedelta(days=7) - timedelta(seconds=1), False),
        ("1.6.4", timedelta(days=7), True),
        ("1.6.5", timedelta(hours=1), True),
    ],
)
def test_paid_run_is_due_for_a_new_version_or_an_old_pass(tmp_path: Path, version: str, age: timedelta, is_due: bool) -> None:
    last_pass_file = tmp_path / "state" / "last_pass.json"
    record_paid_run_pass("1.6.4", last_pass_file, NOW - age)
    reason = why_paid_run_not_due("agy", version, last_pass_file, NOW)
    assert reason is None if is_due else reason.startswith("not due: agy 1.6.4 passed at ")


def test_paid_run_is_due_when_there_is_no_pass_yet(tmp_path: Path) -> None:
    assert why_paid_run_not_due("agy", "1.6.4", tmp_path / "last_pass.json", NOW) is None
