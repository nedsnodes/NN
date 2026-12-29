"""tools__contract, sections 1, 8 and 9: auth status, how a refreshed sign-in is saved, two refreshes at the same time, and what a command with a valid sign-in doesn't load."""

from __future__ import annotations

import json
import os
import re
import resource
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from google.auth.exceptions import TransportError

HOUR = 3600


def _tokens_folder() -> Path:
    return Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens")


def _change_token_file(**fields: str | None) -> Path:
    """Set these fields of the token file, and take out those that are None."""
    (token_file,) = _tokens_folder().iterdir()
    changed = json.loads(token_file.read_text()) | fields
    token_file.write_text(json.dumps({name: value for name, value in changed.items() if value is not None}))
    return token_file


def _add_account(name: str) -> None:
    """Give another account a token file, whose refresh token holds its name."""
    first = _tokens_folder() / "claude.json"
    first.with_name(f"{name}.json").write_text(json.dumps(json.loads(first.read_text()) | {"refresh_token": f"made-up-{name}"}))


@pytest.fixture
def sign_in_server(monkeypatch) -> SimpleNamespace:
    """A fake of Google's sign-in server. It refuses a refresh that holds one of ``refused``, and lists what it is asked in ``asked``.

    The first ``unanswered`` requests get no answer. ``timeouts`` has the limit of each request, in seconds."""
    server = SimpleNamespace(refused=[], asked=[], seconds_left={}, unanswered=0, timeouts=[])

    def send(url, method="GET", body=None, headers=None, timeout=None, **_more):
        server.asked.append(url)
        server.timeouts.append(timeout)
        if len(server.asked) <= server.unanswered:
            raise TransportError("no answer")
        is_refused = any(words in str(body) for words in server.refused)
        answer = (
            {"error": "invalid_grant", "error_description": "made-up-secret"}
            if is_refused
            else {"access_token": "made-up-new", "expires_in": 3600, "token_type": "Bearer"}
        )
        return SimpleNamespace(status=400 if is_refused else 200, headers={}, data=json.dumps(answer).encode())

    monkeypatch.setattr("nn_gdocs.agent_oauth_tokens.make_request_sender", lambda: send)
    monkeypatch.setattr("nn_gdocs.run_auth_status.refresh_token_expires_in", server.seconds_left.get)
    return server


# auth status (section 8).


@pytest.mark.parametrize(("works", "state", "exit_code"), [(True, "ok", 0), (False, "unhealthy", 1)])
def test_auth_status_tests_the_sign_in_with_google_only(google, run_command, sign_in_server, works, state, exit_code) -> None:
    _change_token_file(token_uri="https://example.com/token")
    sign_in_server.refused = [] if works else ["made-up"]
    result = run_command("auth", "status")
    assert (result.state, result.exit_code) == (state, exit_code), result
    # The refresh goes to Google, whatever address the token file names. The later check of when the sign-in expires is replaced here.
    asked = sign_in_server.asked
    assert asked and all(httpx.URL(url).host.endswith(".googleapis.com") for url in asked), asked
    assert "made-up-" not in json.dumps(result.out) + result.stderr


def test_auth_status_tests_every_account_or_only_the_one_that_is_named(google, run_command, sign_in_server) -> None:
    _add_account("codex")
    _add_account("agy")
    sign_in_server.refused = ["made-up-codex"]
    # NN_GDOCS_ACCOUNT, which the fixtures set to a good account, doesn't count.
    for account, state, exit_code in ((None, "unhealthy", 1), ("codex", "unhealthy", 1), ("agy", "ok", 0)):
        result = run_command("auth", "status", account=account)
        assert (result.state, result.exit_code) == (state, exit_code), (account, result)
        statuses = {"claude": "ok", "codex": "error", "agy": "ok"}
        assert {a["account"]: a["status"] for a in result.out["accounts"]} == ({account: statuses[account]} if account else statuses), result
    for path in _tokens_folder().iterdir():
        path.unlink()
    result = run_command("auth", "status", account=None)
    assert (result.state, result.exit_code, result.out["accounts"]) == ("unhealthy", 1, []), result


def _check_of_the_expiry(answer):
    """The real check of when a sign-in expires, for each account, with Google's answer to it."""
    from nn_gdocs import agent_oauth_tokens  # imported here, because the google fixture imports nn_gdocs afresh

    def check(account: str) -> int | None:
        return agent_oauth_tokens.refresh_token_expires_in(account, http_client=httpx.Client(transport=httpx.MockTransport(answer)))

    return check


@pytest.mark.parametrize(("left", "is_warned"), [({"refresh_token_expires_in": 1629}, True), ({}, False)], ids=["soon", "never"])
def test_auth_status_takes_the_time_left_from_googles_answer(google, run_command, sign_in_server, monkeypatch, left, is_warned) -> None:
    check = _check_of_the_expiry(lambda _request: httpx.Response(200, json={"access_token": "made-up-new", "token_type": "Bearer", **left}))
    assert check("claude") == left.get("refresh_token_expires_in")
    monkeypatch.setattr("nn_gdocs.run_auth_status.refresh_token_expires_in", check)
    result = run_command("auth", "status")
    assert result.state == "ok" and bool(result.out.get("warnings")) is is_warned, result


def _is_down(_request) -> httpx.Response:
    raise httpx.ConnectError("made-up-secret")


@pytest.mark.parametrize(
    ("answer", "waits"),
    [(lambda _request: httpx.Response(500, json={"error": "made-up-secret"}), []), (_is_down, [1, 3])],
    ids=["http_500", "no_connection"],
)
def test_a_sign_in_that_works_stays_ok_when_the_time_left_can_not_be_had(google, run_command, sign_in_server, monkeypatch, answer, waits) -> None:
    monkeypatch.setattr("nn_gdocs.run_auth_status.refresh_token_expires_in", _check_of_the_expiry(answer))
    result = run_command("auth", "status")
    assert (result.state, result.exit_code) == ("ok", 0) and "made-up-" not in json.dumps(result.out) + result.stderr, result
    assert google.waits == waits


@pytest.mark.parametrize("failures", [[httpx.ReadTimeout], [httpx.ConnectError, httpx.ReadTimeout]], ids=["once", "twice"])
def test_the_check_of_the_time_left_is_tried_again_without_an_answer(google, run_command, sign_in_server, monkeypatch, failures) -> None:
    """The limits are set in the HTTP client that the tool makes itself, so here only that client's way to the network is replaced."""
    from nn_gdocs.agent_oauth_tokens import refresh_token_expires_in  # imported here, because the google fixture imports nn_gdocs afresh

    def status() -> str:
        """The result without its times, which change when a minute passes."""
        out = run_command("auth", "status").out
        assert out["warnings"], out
        return re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\dZ", "TIME", json.dumps(out))

    sign_in_server.seconds_left["claude"] = HOUR
    expected = status()
    left_to_fail, timeouts = [*failures], []

    def answer(_transport, request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        if left_to_fail:
            raise left_to_fail.pop(0)("no answer", request=request)
        return httpx.Response(200, json={"access_token": "made-up-new", "token_type": "Bearer", "refresh_token_expires_in": HOUR})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", answer)
    monkeypatch.setattr("nn_gdocs.run_auth_status.refresh_token_expires_in", refresh_token_expires_in)
    assert status() == expected and google.waits == [1, 3][: len(failures)], google.waits
    assert {(timeout["connect"], timeout["read"]) for timeout in timeouts} == {(10, 10)}, timeouts


def test_auth_status_warns_of_a_sign_in_with_less_than_48_hours_left(google, run_command, sign_in_server) -> None:
    for name in ("codex", "agy"):
        _add_account(name)
    sign_in_server.seconds_left |= {"claude": 47 * HOUR, "codex": 49 * HOUR, "agy": None}
    result = run_command("auth", "status", account=None)
    warnings = {account["account"]: account.get("warning") for account in result.out["accounts"]}
    assert (result.state, result.exit_code) == ("ok", 0) and warnings["claude"] and not warnings["codex"] and not warnings["agy"], result
    assert result.out["warnings"] == [warnings["claude"]] and warnings["claude"] in result.stderr
    for name in ("codex", "agy"):
        result = run_command("auth", "status", account=name)
        assert (result.state, result.exit_code) == ("ok", 0) and "warnings" not in result.out, result


# A sign-in that is still valid (section 1).

# Runs nn-gdocs with the answers of Google that the file ANSWERS holds, by address, and then says which of the libraries it has loaded.
FRESH_RUN = """
import json, runpy, sys
import httpx
answers = json.load(open(sys.argv.pop(1)))
httpx.HTTPTransport.handle_request = lambda _transport, request: httpx.Response(200, json=answers[str(request.url)])
del sys.argv[0]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    print("loaded:", [name for name in sys.modules if name.split(".")[0] in ("google_auth_oauthlib", "cryptography")], file=sys.stderr)
"""


def test_a_command_with_a_valid_sign_in_does_not_load_the_libraries_for_signing_in(google, run_command, sign_in_server, monkeypatch, tmp_path) -> None:
    google.add(google.text("Some text.\n"))
    _change_token_file(expiry="2020-01-01T00:00:00Z")  # so the first read refreshes it, and the fresh run gets a file as nn-gdocs saves it
    answers, answer = {}, google.answer

    def record(request: httpx.Request) -> httpx.Response:
        response = answer(request)
        answers[str(request.url)] = response.json()
        return response

    monkeypatch.setattr(google, "answer", record)
    assert run_command("read", google.doc_id).state == "ok" and len(sign_in_server.asked) == 1
    script, saved = tmp_path / "fresh_run.py", tmp_path / "answers.json"
    script.write_text(FRESH_RUN)
    saved.write_text(json.dumps(answers))
    program = Path(sys.executable).with_name("nn-gdocs")
    done = subprocess.run([sys.executable, script, saved, program, "read", google.doc_id], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and json.loads(done.stdout)["text"] == "Some text.", done
    assert done.stderr == "loaded: []\n"


@pytest.mark.parametrize(("seconds_left", "is_refreshed"), [(240, False), (210, True), (None, True)], ids=["4_minutes", "3_minutes_30", "no_expiry"])
def test_a_sign_in_is_refreshed_from_3_minutes_45_before_its_expiry(google, run_command, sign_in_server, monkeypatch, seconds_left, is_refreshed) -> None:
    google.add(google.text("Text.\n"))
    expiry = None if seconds_left is None else (datetime.now(UTC) + timedelta(seconds=seconds_left)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _change_token_file(expiry=expiry)
    answer, tokens = google.answer, set()

    def record(request: httpx.Request) -> httpx.Response:
        tokens.add(request.headers["Authorization"])
        return answer(request)

    monkeypatch.setattr(google, "answer", record)
    assert run_command("read", google.doc_id).state == "ok"
    assert (len(sign_in_server.asked), tokens) == ((1, {"Bearer made-up-new"}) if is_refreshed else (0, {"Bearer made-up-token"}))


# Saving a sign-in (section 9).


@pytest.fixture
def expired_token_file(google) -> Path:
    """A token file that has to be refreshed. It and its folders can be read by everyone."""
    google.add(google.text("Text.\n"))
    token_file = _change_token_file(expiry="2020-01-01T00:00:00Z")
    token_file.chmod(0o644)
    for folder in (token_file.parent, token_file.parent.parent):
        folder.chmod(0o755)
    return token_file


def test_a_refreshed_sign_in_is_saved_where_only_its_owner_can_read_it(google, run_command, sign_in_server, expired_token_file) -> None:
    assert run_command("read", google.doc_id).state == "ok"
    assert json.loads(expired_token_file.read_text())["token"] == "made-up-new"
    places = (expired_token_file, expired_token_file.parent, expired_token_file.parent.parent)
    assert [oct(place.stat().st_mode & 0o777) for place in places] == ["0o600", "0o700", "0o700"]
    assert run_command("read", google.doc_id).state == "ok" and len(sign_in_server.asked) == 1  # the saved sign-in counts as valid


@pytest.mark.parametrize("times", [1, 2])
def test_a_refresh_without_an_answer_is_tried_again(google, run_command, sign_in_server, expired_token_file, times) -> None:
    sign_in_server.unanswered = times
    assert run_command("read", google.doc_id).state == "ok"
    assert google.waits == [1, 3][:times] and json.loads(expired_token_file.read_text())["token"] == "made-up-new"
    assert all(timeout in (10, (10, 10)) for timeout in sign_in_server.timeouts), sign_in_server.timeouts


@pytest.mark.parametrize("failure", ["refused_refresh", "no_answer", "no_room_for_the_new_file"])
def test_the_old_sign_in_stays_when_the_new_one_can_not_be_had_or_saved(google, run_command, sign_in_server, expired_token_file, failure) -> None:
    before = expired_token_file.read_bytes()
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    if failure == "refused_refresh":
        sign_in_server.refused = ["made-up"]
    elif failure == "no_answer":
        sign_in_server.unanswered = 3
    else:
        resource.setrlimit(resource.RLIMIT_FSIZE, (10, hard))  # no file can grow past 10 bytes, as on a full disk
    try:
        result = run_command("read", google.doc_id)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    assert (result.state, result.exit_code) == ("error", 2), result
    assert (len(sign_in_server.asked), google.waits) == ((3, [1, 3]) if failure == "no_answer" else (1, [])), sign_in_server.asked
    assert expired_token_file.read_bytes() == before and "made-up-" not in json.dumps(result.out) + result.stderr


# Runs auth status with the answers of Google that the file ANSWERS holds, by address. It adds a line to the file EVENTS when it asks for a
# refresh and when it gets the answer, which comes once the file MAY_ANSWER exists. It prints a line just before it starts.
HELD_REFRESH = """
import json, socket, sys, time
from pathlib import Path
from types import SimpleNamespace
import cryptography, google_auth_oauthlib.flow, httpx
from nn_gdocs import agent_oauth_tokens, nn_gdocs__cli, run_auth_status
name, answers, events, may_answer = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3]), Path(sys.argv[4])

def no_network(*_args, **_more):
    raise OSError("tests may not use the network")

def note(event):
    with events.open("a") as file:
        file.write(f"{name} {event}\\n")

def send(*_args, **_more):
    note("asks")
    end = time.monotonic() + 60
    while not may_answer.exists() and time.monotonic() < end:
        time.sleep(0.02)
    note("is answered")
    answer = {"access_token": f"made-up-{name}", "expires_in": 3600, "token_type": "Bearer"}
    return SimpleNamespace(status=200, headers={}, data=json.dumps(answer).encode())

socket.getaddrinfo = no_network
httpx.HTTPTransport.handle_request = lambda _transport, request: httpx.Response(200, json=answers[str(request.url)])
agent_oauth_tokens.make_request_sender = lambda: send
run_auth_status.refresh_token_expires_in = lambda _account: None
print("starts", flush=True)
sys.exit(nn_gdocs__cli.run_nn_gdocs_cli(["auth", "status"]))
"""


def test_a_run_waits_while_another_refreshes_the_same_sign_in(google, run_command, sign_in_server, monkeypatch, tmp_path) -> None:
    """Both run auth status, which always refreshes. The first gets its answer only after the second has had time to ask too."""
    answers, answer = {}, google.answer

    def record(request: httpx.Request) -> httpx.Response:
        response = answer(request)
        answers[str(request.url)] = response.json()
        return response

    monkeypatch.setattr(google, "answer", record)
    assert run_command("auth", "status").state == "ok"
    script, saved, events, may_answer = (tmp_path / name for name in ("held_refresh.py", "answers.json", "events", "may_answer"))
    script.write_text(HELD_REFRESH)
    saved.write_text(json.dumps(answers))
    events.touch()

    def start(name: str) -> subprocess.Popen:
        command = [sys.executable, script, name, saved, events, may_answer]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert process.stdout.readline() == "starts\n", process.communicate()
        return process

    runs = [start("first")]
    try:
        end = time.monotonic() + 30
        while not events.read_text() and time.monotonic() < end:
            time.sleep(0.02)
        runs.append(start("second"))
        time.sleep(1)  # long enough for a run that doesn't wait to ask
        assert events.read_text() == "first asks\n"
    finally:
        may_answer.touch()
        printed = [run.communicate(timeout=60) for run in runs]
    assert [run.returncode for run in runs] == [0, 0], printed
    assert events.read_text().splitlines() == ["first asks", "first is answered", "second asks", "second is answered"]
    (token_file,) = _tokens_folder().glob("*.json")
    assert json.loads(token_file.read_text())["token"] == "made-up-second"


def test_a_sign_in_whose_account_google_does_not_name_is_unhealthy(google, run_command, sign_in_server) -> None:
    """The refresh works, but the call after it is refused."""
    answer = google.answer

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "made-up-secret"}}) if "userinfo" in request.url.path else answer(request)

    google.answer = refuse
    result = run_command("auth", "status")
    assert (result.state, result.exit_code) == ("unhealthy", 1) and "made-up-" not in json.dumps(result.out) + result.stderr, result
