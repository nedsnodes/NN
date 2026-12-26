import http.client
import json
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents import claude_request_capture__common as capture_module
from nn.agent_systems.mini_agents.claude_request_capture__common import (
    CLAUDE_API_HOST,
    REDACTED,
    ClaudeExchange,
    ClaudeRequestCapture,
    ClaudeRequestCaptureError,
    parse_claude_stream,
    redact_headers,
    redact_json,
    write_claude_request_capture_certificates,
)

# Made-up credentials, one for each place a real one can turn up. None may appear anywhere in a report.
LOGIN = "sk-ant-oat01-LOGINLOGINLOGINLOGIN"
REFRESH = "opaque-refresh-value-0123456789"
RENEWED = "opaque-renewed-value-0123456789"
SETTINGS_SECRET = "opaque-settings-value-0123456789"  # arrives in a settings body, and is repeated under another name
CUSTOM_HEADER = "opaque-header-value-0123456789"
COOKIE = "cf_session=cookie-value-0123456789"
ENV_SECRET = "messaging-socket-value-0123456789"
PLANTED = (LOGIN, REFRESH, RENEWED, COOKIE, ENV_SECRET, SETTINGS_SECRET, CUSTOM_HEADER)
ACCOUNT = "1b671a64-40d5-491e-99b0-da01ff1f3341"

STREAM_EVENTS = [
    {"type": "message_start", "message": {"model": "claude-sonnet-5-5", "content": [], "usage": {"input_tokens": 9, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": f"the key is {LOGIN}"}},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "name": "Read"}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 70, "output_tokens_details": {"thinking_tokens": 40}}},
]
STREAM = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in STREAM_EVENTS).encode()
MESSAGE_REQUEST = {
    "model": "claude-sonnet-5-5",
    "max_tokens": 32000,
    "thinking": {"type": "adaptive"},
    "output_config": {"effort": "high"},
    "system": [{"type": "text", "text": "You review code."}],
    "tools": [{"name": "Read", "input_schema": {}}],
    "messages": [{"role": "user", "content": f"The caller is someone@example.com with {LOGIN}, {ENV_SECRET} and {SETTINGS_SECRET}"}],
    "metadata": {"user_id": json.dumps({"account_uuid": ACCOUNT, "session_token": REFRESH})},
}


class FakeAnthropic(BaseHTTPRequestHandler):
    """Stands in for api.anthropic.com, and repeats credentials in its answers."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.received.append((self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
        answers = {
            "/v1/messages": ("text/event-stream", STREAM),
            "/v1/oauth/token": ("application/json", json.dumps({"access_token": RENEWED}).encode()),
            "/api/eval/sdk-1": (
                "application/json",
                json.dumps(
                    {"flags": {"deep_review": True, "note": f"for {RENEWED}, {SETTINGS_SECRET}", "session_token": SETTINGS_SECRET, "max_tokens": 5}}
                ).encode(),
            ),
        }
        content_type, body = answers[self.path.partition("?")[0]]
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Set-Cookie", COOKIE)
        self.send_header("X-New-Header", "plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def anthropic():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAnthropic)
    server.received = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def post_like_claude(env, path, body, host=CLAUDE_API_HOST):
    """One HTTPS request through the proxy and certificate authority in env, as claude makes it."""
    proxy_host, _, proxy_port = env["HTTPS_PROXY"].removeprefix("http://").partition(":")
    connection = http.client.HTTPSConnection(proxy_host, int(proxy_port), timeout=10, context=ssl.create_default_context(cafile=env["NODE_EXTRA_CA_CERTS"]))
    connection.set_tunnel(host, 443)
    headers = {
        "Authorization": f"Bearer {LOGIN}",
        "X-Api-Key": LOGIN,
        "anthropic-beta": "effort-1,thinking-2",
        "Accept-Encoding": "gzip",
        "X-Odd": "odd",
        "X-Claude-Auth": CUSTOM_HEADER,
    }
    connection.request("POST", path, json.dumps(body).encode(), headers | {"Content-Type": "application/json"})
    answer = connection.getresponse()
    return answer.status, answer.read()


CLAUDE_ENV = {"HOME": "/home/x", "PATH": "/usr/bin:/bin", "CLAUDE_CODE_OAUTH_TOKEN": LOGIN, "CLAUDE_MESSAGING_TOKEN": ENV_SECRET, "CLAUDE_EFFORT": "high"}
CLAUDE_ENV["ANTHROPIC_CUSTOM_HEADERS"] = f"X-Other: 1\nX-Claude-Auth: {CUSTOM_HEADER}"


def capture_calls(anthropic, calls, env=CLAUDE_ENV, command=("claude", "-p")):
    answers = []

    def fake_claude(cmd, **kwargs):
        answers.extend(post_like_claude(kwargs["env"], path, body) for path, body in calls)
        return subprocess.CompletedProcess(cmd, 0, "{}", "")

    with ClaudeRequestCapture(connect_upstream=lambda: http.client.HTTPConnection("127.0.0.1", anthropic.server_port, timeout=10)) as capture:
        capture.build_runner(fake_claude)(list(command), env=dict(env), cwd=Path(__file__).parent)
    return capture.build_report(), answers


def test_no_credential_survives_wherever_it_was_planted(anthropic):
    calls = [
        ("/v1/oauth/token", {"refresh_token": REFRESH}),
        ("/api/eval/sdk-1", {"attributes": {"accountUUID": ACCOUNT}}),
        (f"/v1/messages?key={LOGIN}", MESSAGE_REQUEST),
    ]
    report, answers = capture_calls(anthropic, calls, command=["claude", "-p", "--settings", LOGIN])
    text = json.dumps(report)
    for credential in (*PLANTED, ACCOUNT, "someone@example.com"):
        assert credential not in text
    # claude itself got every answer whole, and Anthropic got claude's own login.
    assert [status for status, _ in answers] == [200, 200, 200] and answers[2][1] == STREAM
    assert anthropic.received[2][1]["Authorization"] == f"Bearer {LOGIN}" and json.loads(anthropic.received[2][2]) == MESSAGE_REQUEST
    assert report["problems"] == []
    renewal = report["exchanges"][0]
    assert renewal["path"] == "/v1/oauth/token" and "request" not in renewal and "answer" not in renewal


def test_a_message_request_keeps_its_settings_and_the_answers_thinking_tokens(anthropic):
    report, _ = capture_calls(anthropic, [("/v1/messages", MESSAGE_REQUEST)])
    [exchange] = report["exchanges"]
    request, answer = exchange["request"], exchange["answer"]
    assert (request["model"], request["max_tokens"], request["thinking"]) == ("claude-sonnet-5-5", 32000, {"type": "adaptive"})
    assert request["output_config"] == {"effort": "high"} and request["tool_names"] == ["Read"]
    assert exchange["request_headers"]["anthropic-beta"] == "effort-1,thinking-2"
    assert exchange["request_headers"]["authorization"] == exchange["request_headers"]["x-api-key"] == REDACTED
    assert exchange["request_headers"]["x-odd"].startswith("<sha256 ") and exchange["response_headers"]["set-cookie"] == REDACTED
    assert report["values"][request["system"]["sha256"]] == MESSAGE_REQUEST["system"]
    assert report["values"][request["messages"][0]["sha256"]]["role"] == "user"
    assert answer["usage"] == {"input_tokens": 9, "output_tokens": 70, "output_tokens_details": {"thinking_tokens": 40}}
    assert answer["stop_reason"] == "tool_use" and answer["content_types"] == ["thinking", "tool_use"]
    assert report["claude"]["environment"] == {
        "ANTHROPIC_CUSTOM_HEADERS": REDACTED,
        "CLAUDE_CODE_OAUTH_TOKEN": REDACTED,
        "CLAUDE_EFFORT": "high",
        "CLAUDE_MESSAGING_TOKEN": REDACTED,
    }


def test_flags_are_recorded_and_the_same_value_is_stored_once(anthropic):
    report, _ = capture_calls(anthropic, [("/api/eval/sdk-1", {"a": 1}), ("/api/eval/sdk-1", {"a": 1})])
    first, second = report["exchanges"]
    assert first["answer"] == second["answer"] and len(report["values"]) == 2
    assert report["values"][first["answer"]["sha256"]]["flags"]["deep_review"] is True
    assert report["values"][first["answer"]["sha256"]]["flags"]["max_tokens"] == 5


def test_claudes_environment_changes_only_by_the_proxy_and_its_certificate(tmp_path):
    seen = {}
    with ClaudeRequestCapture() as capture:
        capture.build_runner(lambda cmd, **kwargs: seen.update(cmd=cmd, **kwargs))(
            ["claude"], env=CLAUDE_ENV | {"NO_PROXY": "*", "https_proxy": "x"}, cwd=str(tmp_path)
        )
        assert Path(seen["env"]["NODE_EXTRA_CA_CERTS"]).exists()
    assert {k: v for k, v in seen["env"].items() if k not in ("HTTPS_PROXY", "NODE_EXTRA_CA_CERTS")} == CLAUDE_ENV
    assert seen["cmd"] == ["claude"] and seen["cwd"] == str(tmp_path)
    assert not Path(seen["env"]["NODE_EXTRA_CA_CERTS"]).parent.exists()  # the certificate authority's key is gone
    assert "no request to /v1/messages was seen" in capture.build_report()["problems"][0]


def test_another_host_is_tunnelled_unread_and_only_named(anthropic, monkeypatch, tmp_path):
    real_connect = capture_module.socket.create_connection
    monkeypatch.setattr(
        capture_module.socket,
        "create_connection",
        lambda address, *args, **kw: real_connect(("127.0.0.1", anthropic.server_port) if address[0] == "other.example" else address, *args, **kw),
    )

    def fake_claude(cmd, **kwargs):
        proxy_host, _, proxy_port = kwargs["env"]["HTTPS_PROXY"].removeprefix("http://").partition(":")
        connection = http.client.HTTPConnection(proxy_host, int(proxy_port), timeout=10)
        connection.set_tunnel("other.example", 443)
        connection.request("POST", "/v1/messages", b"{}")
        assert connection.getresponse().read() == STREAM

    with ClaudeRequestCapture() as capture:
        capture.build_runner(fake_claude)(["claude"], env=CLAUDE_ENV, cwd=tmp_path)
    report = capture.build_report()
    assert report["unread_hosts"] == ["other.example"] and report["exchanges"] == []


def test_an_unreachable_api_gives_claude_a_502_and_is_reported(tmp_path):
    statuses = []

    def fake_claude(cmd, **kwargs):
        statuses.append(post_like_claude(kwargs["env"], "/v1/messages", MESSAGE_REQUEST)[0])

    with ClaudeRequestCapture(connect_upstream=lambda: http.client.HTTPConnection("127.0.0.1", 1, timeout=2)) as capture:
        capture.build_runner(fake_claude)(["claude"], env=CLAUDE_ENV, cwd=tmp_path)
    report = capture.build_report()
    assert statuses == [502] and report["problems"] == ["/v1/messages: the request or its answer was cut off (ConnectionRefusedError)"]


def test_a_claude_that_refuses_the_certificate_is_reported(tmp_path):
    def fake_claude(cmd, **kwargs):
        proxy_host, _, proxy_port = kwargs["env"]["HTTPS_PROXY"].removeprefix("http://").partition(":")
        connection = http.client.HTTPSConnection(proxy_host, int(proxy_port), timeout=10, context=ssl.create_default_context())
        connection.set_tunnel(CLAUDE_API_HOST, 443)
        with pytest.raises(ssl.SSLError):
            connection.request("POST", "/v1/messages", b"{}")

    with ClaudeRequestCapture() as capture:
        capture.build_runner(fake_claude)(["claude"], env=CLAUDE_ENV, cwd=tmp_path)
    assert "claude refused the capture's certificate" in capture.build_report()["problems"][0]


def test_the_report_is_thrown_away_if_a_credential_survives_redaction(monkeypatch):
    capture = ClaudeRequestCapture()
    capture.exchanges.append(ClaudeExchange("POST", "/v1/messages", [("Authorization", f"Bearer {REFRESH}")], json.dumps({"model": REFRESH}).encode()))
    monkeypatch.setattr(capture_module, "redact_json", lambda value, credentials: value)
    with pytest.raises(ClaudeRequestCaptureError) as raised:
        capture.build_report()
    assert REFRESH not in str(raised.value)


def test_cookie_values_and_form_fields_are_removed_wherever_they_are_repeated():
    first, second, form, query = "first-cookie-0123456789", "second-cookie-0123456789", "form/secret+0123456789", "query-secret-0123456789"
    echo = json.dumps({"model": "m", "note": f"{first} {second} {form} {query}"}).encode()
    capture = ClaudeRequestCapture()
    capture.exchanges = [
        ClaudeExchange(
            "POST",
            f"/v1/oauth/token?client_secret={query}",
            [("Cookie", f"a={first}; b=x")],
            b"grant_type=refresh_token&refresh_token=form%2Fsecret%2B0123456789",
            200,
            [("Set-Cookie", f"b={second}; Domain=.anthropic.com; Path=/; Expires=Sun, 13 Dec 2026 22:00:00 GMT")],
        ),
        ClaudeExchange("POST", "/v1/messages", [], echo),
    ]
    capture.unread_hosts = {"statsig.anthropic.com"}
    report = capture.build_report()
    assert report["unread_hosts"] == ["statsig.anthropic.com"]
    assert report["exchanges"][1]["request"]["note"] == " ".join([REDACTED] * 4)
    assert not any(value in json.dumps(report) for value in (first, second, form, query))


def test_json_inside_a_string_is_redacted_by_name():
    value = {"a": json.dumps([{"session_token": "x"}]), "b": json.dumps({"password": "y"}), "c": "[not json"}
    assert redact_json(value, []) == {"a": json.dumps([{"session_token": REDACTED}]), "b": json.dumps({"password": REDACTED}), "c": "[not json"}


def test_the_report_describes_the_folder_claude_ran_in(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a")
    (tmp_path / "secret.py").write_text("b")
    (tmp_path / "secret.py").chmod(0)
    tmp_path.chmod(0o750)
    with ClaudeRequestCapture() as capture:
        capture.build_runner(lambda cmd, **kwargs: None)(["claude"], env=CLAUDE_ENV, cwd=str(tmp_path))
    folder = capture.build_report()["folder"]
    assert folder["path"] == str(tmp_path) and folder["mode"] == "0o750" and folder["files"] == 2 and folder["has_git"] is False
    assert folder["owner_uid"] == folder["claude_uid"] and folder["file_owner_uids"] == [folder["claude_uid"]]
    assert folder["unreadable_files"] == ["secret.py"]


def test_redact_json_goes_by_name_for_text_only():
    value = {"api_key": "short", "max_tokens": 5, "input_tokens": 7, "nested": [{"clientSecret": "x"}], "empty_token": ""}
    assert redact_json(value, []) == {"api_key": REDACTED, "max_tokens": 5, "input_tokens": 7, "nested": [{"clientSecret": REDACTED}], "empty_token": ""}


def test_ratelimit_token_counts_are_kept_and_repeated_headers_joined():
    headers = [("anthropic-ratelimit-input-tokens-remaining", "900"), ("Accept", "a"), ("accept", "b")]
    assert redact_headers(headers, []) == {"accept": "a, b", "anthropic-ratelimit-input-tokens-remaining": "900"}


def test_parse_claude_stream_reads_a_plain_answer_and_an_error_event():
    plain = {"model": "m", "content": [{"type": "text", "text": "hi"}], "usage": {"output_tokens": 3}}
    assert parse_claude_stream(json.dumps(plain).encode()) == {"model": "m", "usage": {"output_tokens": 3}, "content_types": ["text"]}
    assert parse_claude_stream(b'data: {"type": "error", "error": {"type": "overloaded_error"}}\n\n')["error"] == {"type": "overloaded_error"}


@pytest.mark.parametrize("failure", [FileNotFoundError("openssl"), subprocess.CompletedProcess([], 1, "", "bad option")])
def test_openssl_failing_is_one_clear_error(tmp_path, failure):
    def runner(*args, **kwargs):
        if isinstance(failure, Exception):
            raise failure
        return failure

    with pytest.raises(ClaudeRequestCaptureError, match="claude was not started"):
        write_claude_request_capture_certificates(tmp_path, runner)


def test_running_the_module_directly_exits_2():
    done = subprocess.run([sys.executable, capture_module.__file__], capture_output=True, text=True, check=False)
    assert done.returncode == 2 and "--capture-requests" in done.stderr
