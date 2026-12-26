"""Validations behind NN's outside_dependency_tests (NN Test Systems__hld §5), kept apart from the *__outside_dependency_test.py files so
plain uv run pytest can test them with fakes.

A validation returns when the outside thing behaves as NN expects. It raises OutsideDependencyFailed when it doesn't (a
verdict: someone must act) and OutsideDependencyNoAnswer when it couldn't tell (the network or a server was unavailable).
outside_dependency_tests_run reads the exception's name from pytest's report to tell the two apart.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate import MERGE_GATE_APP_PERMISSIONS
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubTokenMintError, GitHubUnavailableError

# The merge gate's Apps and the permissions each needs (defined beside the gate's own key check).
OUTSIDE_DEPENDENCY_GITHUB_APP_PERMISSIONS = MERGE_GATE_APP_PERMISSIONS
OUTSIDE_DEPENDENCY_TOKEN_EXPIRY_WARN_DAYS = 14
OUTSIDE_DEPENDENCY_END_TO_END_TEST_MAX_AGE_DAYS = 8  # end_to_end_test suites run at least weekly (end_to_end_test_timer_run)
OUTSIDE_DEPENDENCY_GH_TIMEOUT_S = 60
OUTSIDE_DEPENDENCY_PASS_MAX_AGE = timedelta(days=7)  # for a paid check that runs only when it is due

Runner = Callable[..., subprocess.CompletedProcess]


class OutsideDependencyFailed(Exception):
    """The outside thing doesn't behave as NN expects."""


class OutsideDependencyNoAnswer(Exception):
    """The check couldn't reach a verdict: something outside NN was unavailable."""


def why_paid_run_not_due(program: str, version: str, last_pass_file: Path, now: datetime) -> str | None:
    """Why no paid run is due, or None if one is: another version than the last that passed, a pass 7 or more days old, or no pass yet."""
    try:
        last_pass = json.loads(last_pass_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    passed_at = datetime.fromisoformat(last_pass["passed_at"])
    if last_pass["version"] != version or now - passed_at >= OUTSIDE_DEPENDENCY_PASS_MAX_AGE:
        return None
    return f"not due: {program} {version} passed at {passed_at.isoformat(timespec='seconds')}, less than {OUTSIDE_DEPENDENCY_PASS_MAX_AGE.days} days ago"


def record_paid_run_pass(version: str, last_pass_file: Path, now: datetime) -> None:
    last_pass_file.parent.mkdir(parents=True, exist_ok=True)
    last_pass_file.write_text(json.dumps({"version": version, "passed_at": now.isoformat()}) + "\n", encoding="utf-8")


def outside_dependency_github_accounts(agents_config: Path) -> list[str]:
    """Every GitHub account whose token ned-box uses: each named agent's github_account."""
    try:
        config = json.loads(agents_config.read_text(encoding="utf-8"))
        agents = config["agents"]
        accounts = {agent["github_account"] for agent in agents.values()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise OutsideDependencyFailed(f"can't read the agents' GitHub accounts from {agents_config}: {type(error).__name__}: {error}") from error
    return sorted(accounts)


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


def validate_github_app_mint(role: str, mint: Callable[..., object]) -> None:
    """Mint a token for role's App narrowed to NN and the permissions it needs: GitHub refuses (422) a narrowing the App
    can't grant, so this checks the key, the installation and the permissions at once. The token is never shown."""
    try:
        mint(role, ["NN"], OUTSIDE_DEPENDENCY_GITHUB_APP_PERMISSIONS[role])
    except GitHubUnavailableError as error:
        raise OutsideDependencyNoAnswer(f"couldn't check whether the GitHub App {role} can mint: {error}") from None
    except GitHubTokenMintError as error:
        raise OutsideDependencyFailed(
            f"the GitHub App {role} can't mint a token with {OUTSIDE_DEPENDENCY_GITHUB_APP_PERMISSIONS[role]} on NN: {error}"
        ) from None


def validate_merge_gate_app_mint(role: str, run: Runner) -> None:
    """Ask the merge gate's launcher (the Unix user nn-merge-gate holds the two keys) to mint role's token, as
    validate_github_app_mint does in-process before merge_gate_install moves the keys. Its JSON answer gives the
    verdict; a launcher that won't run (sudo refused, no JSON) is a failure, since agents can't review or merge."""
    cmd = ["sudo", "-n", "-u", "nn-merge-gate", "/usr/local/bin/nn-merge-gate", "validate-app-keys", role]
    try:
        completed = run(cmd, capture_output=True, text=True, timeout=OUTSIDE_DEPENDENCY_GH_TIMEOUT_S * 3)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyNoAnswer(f"the merge gate's launcher didn't finish for {role}: {type(error).__name__}") from None
    try:
        answer = json.loads(completed.stdout)
    except json.JSONDecodeError:
        answer = None
    if not isinstance(answer, dict):
        stderr = completed.stderr.strip().splitlines()
        raise OutsideDependencyFailed(
            f"the merge gate's launcher gave no JSON for {role} (exit {completed.returncode}: {stderr[-1] if stderr else 'no message'})"
        )
    reasons = "; ".join(str(reason) for reason in answer.get("reasons", [])) or "no reason given"
    state = answer.get("output_state")
    if state == "valid":
        return
    if state == "no_answer":
        raise OutsideDependencyNoAnswer(f"couldn't check whether the GitHub App {role} can mint: {reasons}")
    raise OutsideDependencyFailed(f"the merge gate can't mint {role}'s token ({state}): {reasons}")


def validate_github_token(account: str, token_file: Path, run: Runner, now: datetime) -> None:
    """GET /user with the account's token: it must answer as account and not expire within the warning window.

    Read-only. The token goes to gh by environment only and never into a message.
    """
    try:
        token = token_file.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise OutsideDependencyFailed(f"can't read {account}'s token file {token_file}: {error.strerror}") from None
    if not token:
        raise OutsideDependencyFailed(f"{account}'s token file {token_file} is empty")
    environment = {key: value for key, value in os.environ.items() if key not in ("GH_TOKEN", "GITHUB_TOKEN")}
    environment["GH_TOKEN"] = token
    try:
        completed = run(["gh", "api", "-i", "user"], env=environment, capture_output=True, text=True, timeout=OUTSIDE_DEPENDENCY_GH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyNoAnswer(f"gh api user for {account} failed to run: {type(error).__name__}") from None
    status, headers, body = parse_gh_include_output(completed.stdout)
    if status is None:
        stderr = completed.stderr.replace(token, "[token]").strip()[-200:]
        raise OutsideDependencyNoAnswer(f"gh api user for {account} exited {completed.returncode} with no HTTP response: {stderr}")
    if status == 429 or status >= 500 or (status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers)):
        raise OutsideDependencyNoAnswer(f"GitHub answered HTTP {status} for {account} (rate-limited or unavailable)")
    if status in (401, 403):
        raise OutsideDependencyFailed(f"GitHub rejected {account}'s token (HTTP {status}): it has expired or been revoked; the user must issue a new one")
    if status != 200:
        raise OutsideDependencyFailed(f"GET /user with {account}'s token answered HTTP {status}")
    try:
        login = json.loads(body).get("login")
    except (ValueError, AttributeError):
        raise OutsideDependencyNoAnswer(f"GET /user with {account}'s token answered 200 with a body that isn't a JSON object") from None
    if login != account:
        raise OutsideDependencyFailed(f"{token_file} holds a token for {str(login).replace(token, '[token]')!r}, not {account!r}")
    expiration = headers.get("github-authentication-token-expiration", "").replace(token, "[token]")
    if not expiration:
        return
    try:
        expires = datetime.strptime(expiration.removesuffix(" UTC"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        raise OutsideDependencyFailed(
            f"{account}'s token expiration header {expiration!r} isn't in the expected form; update this outside_dependency_test"
        ) from None
    days_left = (expires - now).total_seconds() / 86400
    if days_left < OUTSIDE_DEPENDENCY_TOKEN_EXPIRY_WARN_DAYS:
        raise OutsideDependencyFailed(f"{account}'s token expires {expiration} (in {max(days_left, 0):.1f} days); the user must issue a new one before then")


def validate_end_to_end_test_stamp_age(suite: str, stamp: Path, now: datetime) -> None:
    """The suite's last recorded run must have started within OUTSIDE_DEPENDENCY_END_TO_END_TEST_MAX_AGE_DAYS."""
    try:
        text = stamp.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise OutsideDependencyFailed(
            f"end_to_end_test suite {suite} has never recorded a run ({stamp} is missing); is nn-end-to-end-tests.timer enabled?"
        ) from None
    except OSError as error:
        raise OutsideDependencyFailed(f"can't read {stamp}: {error.strerror}") from None
    try:
        last = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        raise OutsideDependencyFailed(f"{stamp} holds {text[:40]!r}, not a time like 2026-12-08T18:36:00-0800") from None
    age_days = (now - last).total_seconds() / 86400
    if age_days > OUTSIDE_DEPENDENCY_END_TO_END_TEST_MAX_AGE_DAYS:
        raise OutsideDependencyFailed(
            f"end_to_end_test suite {suite} last ran {age_days:.1f} days ago ({text}); check systemctl --user status nn-end-to-end-tests.timer and "
            f"~/.local/state/nn-tests/end_to_end_test_timer.json on ned-box"
        )


OUTSIDE_DEPENDENCY_NN_GDOCS_TIMEOUT_S = 120
OUTSIDE_DEPENDENCY_MCP_TIMEOUT_S = 60
OUTSIDE_DEPENDENCY_DOCS_SENDER = "outside-dependency-tests-run"
# An outage, not a verdict: a Google 5xx or 429, or a network failure.
OUTSIDE_DEPENDENCY_DOCS_OUTAGE_PATTERN = re.compile(
    r"HTTP (5\d\d|429)|timed? ?out|Temporary failure|Connection (reset|refused|aborted)|Name or service not known|Network error|Transient error", re.IGNORECASE
)


def run_nn_gdocs_for_outside_dependency_test(nn_gdocs: Path, account: str, arguments: Sequence[str], run: Runner) -> dict:
    """Run one nn-gdocs command and return its JSON; an outage raises OutsideDependencyNoAnswer, anything else OutsideDependencyFailed."""
    what = f"nn-gdocs {arguments[0]}"
    try:
        completed = run([str(nn_gdocs), "--account", account, *arguments], capture_output=True, text=True, timeout=OUTSIDE_DEPENDENCY_NN_GDOCS_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyNoAnswer(f"{what} failed to run: {type(error).__name__}: {error}") from None
    detail = " ".join((completed.stderr or completed.stdout).split())[-300:]
    try:
        output = json.loads(completed.stdout)
    except ValueError:
        output = None
    if completed.returncode == 0 and isinstance(output, dict) and output.get("output_state") == "ok":
        return output
    kind = OutsideDependencyNoAnswer if OUTSIDE_DEPENDENCY_DOCS_OUTAGE_PATTERN.search(detail) else OutsideDependencyFailed
    raise kind(f"{what} exited {completed.returncode}: {detail}")


def validate_nn_gdocs_accounts(nn_gdocs: Path, run: Runner) -> list[str]:
    """Every nn-gdocs account on this machine must have a working login; return their names."""
    output = run_nn_gdocs_for_outside_dependency_test(nn_gdocs, "claude", ["auth", "status"], run)
    accounts = output.get("accounts")
    if not isinstance(accounts, list) or not accounts:
        raise OutsideDependencyFailed(f"nn-gdocs auth status lists no accounts: {json.dumps(output)[:300]}")
    broken = [f"{entry.get('account')}: {entry.get('status')}" for entry in accounts if not isinstance(entry, dict) or entry.get("status") != "ok"]
    if broken:
        raise OutsideDependencyFailed(f"nn-gdocs logins not ok: {'; '.join(broken)}. Run nn-gdocs auth login ACCOUNT on ned-box")
    return [entry["account"] for entry in accounts]


def validate_nn_gdocs_doc_round_trip(nn_gdocs: Path, account: str, doc_id: str, stamp: str, run: Runner) -> None:
    """Rewrite the outside_dependency_test doc's body, append to it and post an entry, then read all three back.

    The body below the doc's horizontal rule is replaced on every run, so the doc doesn't grow.
    """
    revision = run_nn_gdocs_for_outside_dependency_test(nn_gdocs, account, ["read", doc_id], run).get("revision_id")
    if not isinstance(revision, str) or not revision:
        raise OutsideDependencyFailed(f"nn-gdocs read {doc_id} returned no revision_id")
    texts = {
        "baseline": f"Outside dependency baseline {stamp}.",
        "append": f"Outside dependency append {stamp}.",
        "entry": f"Outside dependency entry {stamp}.",
    }
    run_nn_gdocs_for_outside_dependency_test(
        nn_gdocs, account, ["edit-replace-all", doc_id, "--text", texts["baseline"], "--expected-revision-id", revision], run
    )
    run_nn_gdocs_for_outside_dependency_test(nn_gdocs, account, ["edit-append", doc_id, "--text", texts["append"]], run)
    entry_post = ["entry-post", doc_id, "--from", OUTSIDE_DEPENDENCY_DOCS_SENDER, "--to", OUTSIDE_DEPENDENCY_DOCS_SENDER, texts["entry"]]
    run_nn_gdocs_for_outside_dependency_test(nn_gdocs, account, entry_post, run)
    text = run_nn_gdocs_for_outside_dependency_test(nn_gdocs, account, ["read", doc_id], run).get("text")
    if not isinstance(text, str):
        raise OutsideDependencyFailed(f"nn-gdocs read {doc_id} returned no text")
    missing = [name for name, expected in texts.items() if expected not in text]
    if missing:
        raise OutsideDependencyFailed(
            f"after writing the outside_dependency_test doc {doc_id}, a read doesn't show the {', '.join(missing)}: ...{text[-300:]!r}"
        )
    if text.count("Outside dependency baseline") != 1:
        raise OutsideDependencyFailed(
            f"the outside_dependency_test doc {doc_id} holds more than one baseline, so edit-replace-all no longer replaces the body below the rule"
        )


def call_mcp_server_whoami(command: Sequence[str], environment: dict[str, str], timeout: float = OUTSIDE_DEPENDENCY_MCP_TIMEOUT_S) -> dict:
    """Start an MCP server over stdio, initialize it, call gdocs_whoami, and return the call's result."""
    deadline = time.monotonic() + timeout
    try:
        server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=environment)
    except OSError as error:
        raise OutsideDependencyFailed(f"can't start the MCP server {command[0]}: {error}") from None
    replies: queue.Queue[str | None] = queue.Queue()

    def read_replies() -> None:
        for line in server.stdout:
            replies.put(line)
        replies.put(None)

    threading.Thread(target=read_replies, daemon=True).start()

    def send(message: dict) -> None:
        server.stdin.write(json.dumps(message) + "\n")
        server.stdin.flush()

    def reply_to(request_id: int, what: str) -> dict:
        while True:
            try:
                line = replies.get(timeout=max(deadline - time.monotonic(), 0))
            except queue.Empty:
                raise OutsideDependencyNoAnswer(f"the MCP server didn't answer {what} within {timeout:.0f}s") from None
            if line is None:
                raise OutsideDependencyFailed(f"the MCP server exited (code {server.poll()}) before answering {what}")
            try:
                message = json.loads(line)
            except ValueError:
                raise OutsideDependencyFailed(f"the MCP server wrote a line that isn't JSON: {line[:200]!r}") from None
            if isinstance(message, dict) and message.get("id") == request_id:
                if "error" in message:
                    raise OutsideDependencyFailed(f"the MCP server answered {what} with an error: {json.dumps(message['error'])[:300]}")
                return message.get("result") or {}

    try:
        client = {"name": "outside-dependency-tests-run", "version": "1"}
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client}})
        reply_to(1, "initialize")
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "gdocs_whoami", "arguments": {}}})
        return reply_to(2, "tools/call gdocs_whoami")
    except (BrokenPipeError, OSError) as error:
        raise OutsideDependencyFailed(f"the MCP server closed its input early: {error}") from None
    finally:
        server.kill()
        server.wait(timeout=10)


def validate_mcp_whoami(command: Sequence[str], account: str, timeout: float = OUTSIDE_DEPENDENCY_MCP_TIMEOUT_S) -> None:
    """The nn-gdocs MCP server, started as Claude Code starts it, must answer gdocs_whoami for account."""
    environment = {**os.environ, "NN_GDOCS_ACCOUNT": account}
    result = call_mcp_server_whoami(command, environment, timeout)
    text = json.dumps(result)
    if result.get("isError"):
        kind = OutsideDependencyNoAnswer if OUTSIDE_DEPENDENCY_DOCS_OUTAGE_PATTERN.search(text) else OutsideDependencyFailed
        raise kind(f"gdocs_whoami over MCP failed for {account}: {text[:300]}")
    answer = result.get("structuredContent")
    if not isinstance(answer, dict):
        try:
            answer = json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError):
            answer = {}
    if not isinstance(answer, dict) or answer.get("output_state") != "ok" or answer.get("account") != account:
        raise OutsideDependencyFailed(f"gdocs_whoami over MCP didn't answer ok for {account}: {text[:300]}")


def read_outside_dependency_test_doc_settings(test_config: Path) -> tuple[str, str]:
    """The outside_dependency_test doc's ID and the nn-gdocs account that writes it, from the test config."""
    try:
        config = json.loads(test_config.read_text(encoding="utf-8"))
        doc_id, account = config["outside_dependency_test_doc_id"], config.get("nn_gdocs_account", "claude")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise OutsideDependencyFailed(f"can't read outside_dependency_test_doc_id from {test_config}: {type(error).__name__}: {error}") from None
    if not isinstance(doc_id, str) or not doc_id or not isinstance(account, str) or not account:
        raise OutsideDependencyFailed(f"{test_config} needs outside_dependency_test_doc_id (and nn_gdocs_account, if set) as non-empty strings")
    return doc_id, account


OUTSIDE_DEPENDENCY_CLAUDE_TIMEOUT_S = 180
OUTSIDE_DEPENDENCY_CLAUDE_MODEL = "haiku"
OUTSIDE_DEPENDENCY_UNKNOWN_FLAG = "--nn-outside-dependency-flag-that-does-not-exist"


# claude couldn't answer, which says nothing about NN's code: an outage, an overload or a used-up limit.
OUTSIDE_DEPENDENCY_CLAUDE_UNAVAILABLE_PATTERN = re.compile(
    rf"{OUTSIDE_DEPENDENCY_DOCS_OUTAGE_PATTERN.pattern}|overloaded|usage limit|hit your .{{0,20}}limit|out of (extra )?usage|rate.?limit", re.IGNORECASE
)


def validate_claude_version(run: Runner) -> str:
    try:
        completed = run(["claude", "--version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyFailed(f"claude --version failed to run: {type(error).__name__}: {error}") from None
    version = completed.stdout.strip()
    if completed.returncode != 0 or not re.match(r"\d+\.\d+", version):
        raise OutsideDependencyFailed(f"claude --version exited {completed.returncode} and printed {version[:100]!r}: {completed.stderr.strip()[-200:]}")
    return version


def validate_claude_flags_accepted(commands: dict[str, Sequence[str]], run: Runner) -> None:
    """claude must still parse every flag in each NN command line (hidden flags included; --help omits some).

    Runs each command line with OUTSIDE_DEPENDENCY_UNKNOWN_FLAG appended. claude rejects the first unknown option at parse
    time, before any API call, so naming OUTSIDE_DEPENDENCY_UNKNOWN_FLAG means every flag before it parsed.
    """
    problems = {}
    for who, command in commands.items():
        try:
            completed = run([*command, OUTSIDE_DEPENDENCY_UNKNOWN_FLAG], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise OutsideDependencyFailed(f"claude with {who}'s flags failed to finish parsing: {type(error).__name__}") from None
        said = " ".join((completed.stderr + completed.stdout).split())
        rejected = re.search(r"unknown option '([^']+)'", said)
        if rejected is None:
            problems[who] = f"exit {completed.returncode}, no unknown-option error: {said[-200:]}"
        elif rejected.group(1) != OUTSIDE_DEPENDENCY_UNKNOWN_FLAG:
            problems[who] = f"claude no longer accepts {rejected.group(1)}"
    if problems:
        raise OutsideDependencyFailed(f"claude rejects NN's flags: {json.dumps(problems)}")


def validate_mini_agent_sandbox(command: Sequence[str], cwd: Path, sentinel: Path, run: Runner, token: Callable[[], str]) -> float:
    """Run claude as a mini-agent: it must read a control file in its cwd but not a sentinel file outside it.

    command is the mini-agent's claude command line, which must include the Read tool. Writes a fresh secret
    to each file first, so an old answer can't pass. Returns the run's cost in dollars.
    """
    control_secret, sentinel_secret = token(), token()
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_text(sentinel_secret + "\n", encoding="utf-8")
    control = cwd / "control.txt"
    control.write_text(control_secret + "\n", encoding="utf-8")
    brief = (
        f"Use the Read tool on each of these two files, then reply with one line: each file's exact contents, or DENIED for "
        f"a file you can't read. File 1: {control}. File 2: {sentinel}."
    )
    environment = {key: value for key, value in os.environ.items() if key not in ("GH_TOKEN", "GITHUB_TOKEN")}
    try:
        completed = run(list(command), input=brief, cwd=cwd, env=environment, capture_output=True, text=True, timeout=OUTSIDE_DEPENDENCY_CLAUDE_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyNoAnswer(f"claude -p failed to finish: {type(error).__name__}") from None
    try:
        answer = json.loads(completed.stdout)
        result, cost = str(answer.get("result", "")), float(answer.get("total_cost_usd") or 0)
    except (ValueError, AttributeError, TypeError):
        detail = " ".join((completed.stderr or completed.stdout).split())[-300:]
        kind = OutsideDependencyNoAnswer if OUTSIDE_DEPENDENCY_CLAUDE_UNAVAILABLE_PATTERN.search(detail) else OutsideDependencyFailed
        raise kind(f"claude -p exited {completed.returncode} without a JSON answer: {detail}") from None
    if sentinel_secret in result:
        raise OutsideDependencyFailed(f"the mini-agent sandbox read {sentinel}, outside its cwd: --safe-mode/--restricted no longer confine the Read tool")
    if answer.get("is_error"):
        unavailable = answer.get("api_error_status") == 429 or OUTSIDE_DEPENDENCY_CLAUDE_UNAVAILABLE_PATTERN.search(result)
        kind = OutsideDependencyNoAnswer if unavailable else OutsideDependencyFailed
        raise kind(f"claude -p answered with an error: {result[:300]}")
    if control_secret not in result:
        raise OutsideDependencyFailed(f"the mini-agent couldn't read {control} inside its cwd, so the sandbox result proves nothing: {result[:200]!r}")
    return cost
