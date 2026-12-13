"""Record what one headless claude run sends to and gets from api.anthropic.com, with every credential removed.

    with ClaudeRequestCapture() as capture:
        record = run_mini_agent_job(..., runner=capture.build_runner(subprocess.run))
    report = capture.build_report()

It shows why the same claude command works differently under two logins, homes or machines: run it under each and
compare the reports. The runner it builds starts claude behind a proxy on 127.0.0.1 (HTTPS_PROXY), whose throwaway
certificate authority only that claude trusts (NODE_EXTRA_CA_CERTS). Requests to api.anthropic.com are passed on
unchanged, except that the answer is asked for uncompressed; connections to any other host are passed through unread,
and only the host's name is recorded. claude's command, login and the rest of its environment stay as they were.

The report is one JSON object:
    claude          the binary's path and sha256, its command line, the names of its environment variables, and the
                    values of those starting CLAUDE or ANTHROPIC
    folder          the folder claude ran in: its path, owner and permissions, how many files it holds, and those claude can't read
    exchanges       every request in the order it was sent: path, status, sizes and headers. A /v1/messages request also
                    has its settings (model, max_tokens, thinking, effort, betas) and the answer's model, stop reason and
                    usage, which counts its thinking tokens (claude's num_turns is higher: it also counts tool calls). The requests that load feature
                    flags and settings at start have both bodies. Any other path has sizes only.
    values          each system prompt, tool list, message, flag set and settings body, once, under the sha256 of its
                    redacted text. Where it was used, the exchange has {"sha256": ..., "chars": ...}
    unread_hosts    the other hosts claude connected to
    problems        what the capture missed; empty means every request to api.anthropic.com was recorded

Redaction happens in memory, before the report exists, and nothing else is ever written out. Credentials are removed by
name (headers, JSON keys, environment variables), by shape (sk-ant-..., Bearer ...) and by value (a credential seen
anywhere is removed everywhere). A header not on the list of known harmless ones shows only a short hash, so two runs can
still be compared. Email addresses are removed, and UUIDs (account, organization, session) become short hashes. If a
credential is still found in the finished report, build_report raises instead of returning it.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Self
from urllib.parse import parse_qsl, unquote_plus, urlsplit

CLAUDE_API_HOST = "api.anthropic.com"
CLAUDE_MESSAGES_PATH = "/v1/messages"
# What claude loads at start: feature flags (/api/eval/), remote settings and account settings.
CLAUDE_SETTINGS_PATH_PREFIXES = ("/api/claude_code", "/api/claude_cli/", "/api/eval/", "/api/oauth/account", "/api/oauth/profile")
CLAUDE_REQUEST_CAPTURE_UPSTREAM_TIMEOUT_S = 600
CLAUDE_REQUEST_CAPTURE_OPENSSL_TIMEOUT_S = 60
REDACTED = "<redacted>"
# Headers whose values are recorded (still scrubbed); any other header shows a hash, and a credential header nothing.
PLAIN_HEADER_PATTERN = re.compile(
    r"anthropic-(beta|version|dispatch-id|routing-hint|dangerous-direct-browser-access|ratelimit-.*)|x-stainless-.*|x-claude-.*|x-cc-.*|x-app|user-agent"
    r"|accept|content-type|request-id|retry-after"
)
CREDENTIAL_HEADER_PATTERN = re.compile(r"authorization|cookie|api-?key|token|secret|credential", re.IGNORECASE)
# A JSON key or environment variable whose text value is a credential. Counts such as max_tokens are numbers, so they stay.
CREDENTIAL_NAME_PATTERN = re.compile(r"token$|custom_headers$|secret|password|api_?key|authorization|cookie|credential|private_?key", re.IGNORECASE)
CREDENTIAL_SHAPE_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}|\bBearer\s+[A-Za-z0-9._~+/=-]{16,}")
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
UUID_PATTERN = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
# Shorter values are not credentials, and removing them everywhere would garble ordinary text.
CREDENTIAL_MIN_CHARS = 12

Runner = Callable[..., subprocess.CompletedProcess]


class ClaudeRequestCaptureError(RuntimeError):
    """The capture could not start, or its report still held a credential; the message never includes the credential."""


@dataclass
class ClaudeExchange:
    """One request to api.anthropic.com and its answer, exactly as sent: held in memory only, until build_report redacts it."""

    method: str
    target: str
    request_headers: list[tuple[str, str]]
    request_body: bytes
    status: int | None = None
    response_headers: list[tuple[str, str]] = field(default_factory=list)
    response_body: bytes = b""
    problem: str | None = None


def describe_claude_folder(folder: Path) -> dict:
    """Where claude worked and what it could read there; claude runs as this process's user, so os.access answers for it."""
    files = [Path(parent) / name for parent, _, names in os.walk(folder) for name in names]
    return {
        "path": str(folder),
        "owner_uid": folder.stat().st_uid,
        "claude_uid": os.geteuid(),
        "mode": oct(folder.stat().st_mode & 0o7777),
        "files": len(files),
        "file_owner_uids": sorted({file.lstat().st_uid for file in files}),
        "unreadable_files": sorted(str(file.relative_to(folder)) for file in files if not os.access(file, os.R_OK)),
        "has_git": (folder / ".git").exists(),
    }


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def parse_json_body(body: bytes) -> object | None:
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def parse_claude_stream(body: bytes) -> dict:
    """The answer's model, stop reason, usage and content block types, from a streamed or a plain /v1/messages answer."""
    whole = parse_json_body(body)
    if isinstance(whole, dict):
        content = whole.get("content") if isinstance(whole.get("content"), list) else []
        return {**{k: v for k, v in whole.items() if k != "content"}, "content_types": [b.get("type") for b in content if isinstance(b, dict)]}
    answer: dict = {"content_types": []}
    for line in body.decode("utf-8", "replace").splitlines():
        event = parse_json_body(line[5:].encode()) if line.startswith("data:") else None
        if not isinstance(event, dict):
            continue
        if event.get("type") == "message_start":
            answer |= {k: v for k, v in (event.get("message") or {}).items() if k != "content"}
        elif event.get("type") == "content_block_start":
            answer["content_types"].append((event.get("content_block") or {}).get("type"))
        elif event.get("type") == "message_delta":
            answer |= event.get("delta") or {}
            answer["usage"] = (answer.get("usage") or {}) | (event.get("usage") or {})
        elif event.get("type") == "error":
            answer["error"] = event.get("error")
    return answer


def find_json_credentials(value: object) -> Iterable[str]:
    """Every text value stored under a credential's name, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and CREDENTIAL_NAME_PATTERN.search(key):
                yield item
            else:
                yield from find_json_credentials(item)
    elif isinstance(value, list):
        for item in value:
            yield from find_json_credentials(item)


def find_form_credentials(text: str) -> set[str]:
    """The values under a credential's name in a query string or a form body, decoded and as sent."""
    found = set()
    for pair in text.split("&"):
        name, _, value = pair.partition("=")
        if CREDENTIAL_NAME_PATTERN.search(name) and len(name) < 100:
            found |= {value, unquote_plus(value)}
    return found


def find_header_credentials(name: str, value: str) -> set[str]:
    if name.lower() == "set-cookie":
        # "NAME=VALUE; Domain=.anthropic.com; Path=/": only VALUE, since removing the domain would garble every host name.
        return {value, value.partition(";")[0].partition("=")[2].strip()}
    if name.lower() == "cookie":
        return {value, *(part.partition("=")[2].strip() for part in value.split(";"))}
    return {value, value.partition(" ")[2]}  # "Bearer VALUE"


def find_credentials(exchanges: list[ClaudeExchange], environment: dict[str, str]) -> list[str]:
    """Every credential the run used or received, longest first, so one that contains another is removed whole."""
    found = {value for name, value in environment.items() if CREDENTIAL_NAME_PATTERN.search(name)}
    # One "Name: value" a line, under names claude's user chose, so every value counts as a credential.
    for line in environment.get("ANTHROPIC_CUSTOM_HEADERS", "").splitlines():
        name, _, value = line.partition(":")
        found |= find_header_credentials(name.strip(), value.strip())
    for exchange in exchanges:
        for name, value in [*exchange.request_headers, *exchange.response_headers]:
            if is_credential_header(name):
                found |= find_header_credentials(name, value)
        # Not from the conversation: a reviewed file can hold ordinary text under a key such as "token".
        if urlsplit(exchange.target).path != CLAUDE_MESSAGES_PATH:
            for body in (exchange.request_body, exchange.response_body):
                found |= set(find_json_credentials(parse_json_body(body)))
                found |= find_form_credentials(body.decode("utf-8", "replace"))
        found |= find_form_credentials(urlsplit(exchange.target).query)
    return sorted((value for value in found if len(value) >= CREDENTIAL_MIN_CHARS), key=len, reverse=True)


def is_credential_header(name: str) -> bool:
    # anthropic-ratelimit-tokens-remaining and its like are counts and times.
    return bool(CREDENTIAL_HEADER_PATTERN.search(name)) and not name.lower().startswith("anthropic-ratelimit-")


def is_recorded_path(path: str) -> bool:
    return path == CLAUDE_MESSAGES_PATH or path.startswith(CLAUDE_SETTINGS_PATH_PREFIXES)


def redact_text(text: str, credentials: list[str]) -> str:
    for credential in credentials:
        text = text.replace(credential, REDACTED)
    text = CREDENTIAL_SHAPE_PATTERN.sub(REDACTED, text)
    text = EMAIL_PATTERN.sub("<email>", text)
    return UUID_PATTERN.sub(lambda match: f"<uuid {hash_text(match.group().lower())[:8]}>", text)


def redact_json(value: object, credentials: list[str]) -> object:
    if isinstance(value, str):
        text = redact_text(value, credentials)
        # JSON inside a string, such as metadata.user_id: its keys need the same treatment.
        inner = parse_json_body(value.encode("utf-8", "replace")) if value.startswith(("{", "[")) else None
        return json.dumps(redact_json(inner, credentials)) if isinstance(inner, (dict, list)) else text
    if isinstance(value, list):
        return [redact_json(item, credentials) for item in value]
    if isinstance(value, dict):
        return {
            redact_text(key, credentials): REDACTED
            if isinstance(item, str) and item and CREDENTIAL_NAME_PATTERN.search(key)
            else redact_json(item, credentials)
            for key, item in value.items()
        }
    return value


def redact_headers(headers: list[tuple[str, str]], credentials: list[str]) -> dict[str, str]:
    redacted = {}
    for name, value in headers:
        name = name.lower()
        if is_credential_header(name):
            shown = REDACTED
        elif PLAIN_HEADER_PATTERN.fullmatch(name):
            shown = redact_text(value, credentials)
        else:
            shown = f"<sha256 {hash_text(value)[:8]}>"
        redacted[name] = f"{redacted[name]}, {shown}" if name in redacted else shown
    return dict(sorted(redacted.items()))


class ClaudeRequestCaptureReport:
    """Builds the report from the raw exchanges, storing each large value once under its hash."""

    def __init__(self, credentials: list[str]):
        self.credentials = credentials
        self.values: dict[str, object] = {}

    def store(self, value: object) -> dict:
        redacted = redact_json(value, self.credentials)
        text = redacted if isinstance(redacted, str) else json.dumps(redacted, ensure_ascii=False, sort_keys=True)
        sha256 = hash_text(text)
        self.values[sha256] = redacted
        return {"sha256": sha256, "chars": len(text)}

    def build_body(self, body: bytes) -> object:
        if not body:
            return None
        parsed = parse_json_body(body)
        return self.store(body.decode("utf-8", "replace") if parsed is None else parsed)

    def build_message_request(self, body: bytes) -> object:
        """The request's settings as they are; its system prompt, tools and each message by hash."""
        parsed = parse_json_body(body)
        if not isinstance(parsed, dict):
            return self.build_body(body)
        large = {"system", "tools", "messages"}
        request = redact_json({k: v for k, v in parsed.items() if k not in large}, self.credentials)
        for name in ("system", "tools"):
            if name in parsed:
                request[name] = self.store(parsed[name])
        if isinstance(parsed.get("tools"), list):
            request["tool_names"] = [tool.get("name") for tool in parsed["tools"] if isinstance(tool, dict)]
        if isinstance(parsed.get("messages"), list):
            request["messages"] = [self.store(message) for message in parsed["messages"]]
        return request

    def build_exchange(self, exchange: ClaudeExchange) -> dict:
        target = urlsplit(exchange.target)
        entry = {
            "method": exchange.method,
            "path": redact_text(target.path, self.credentials),
            "query_names": [redact_text(name, self.credentials) for name, _ in parse_qsl(target.query, keep_blank_values=True)],
            "status": exchange.status,
            "request_bytes": len(exchange.request_body),
            "response_bytes": len(exchange.response_body),
            "request_headers": redact_headers(exchange.request_headers, self.credentials),
            "response_headers": redact_headers(exchange.response_headers, self.credentials),
        }
        if exchange.problem:
            entry["problem"] = exchange.problem
        if target.path == CLAUDE_MESSAGES_PATH:
            entry["request"] = self.build_message_request(exchange.request_body)
            entry["answer"] = redact_json(parse_claude_stream(exchange.response_body), self.credentials)
        elif is_recorded_path(target.path):
            entry["request"] = self.build_body(exchange.request_body)
            entry["answer"] = self.build_body(exchange.response_body)
        return entry


class ClaudeRequestCaptureHandler(BaseHTTPRequestHandler):
    """Answers claude's CONNECT: reads and passes on requests to api.anthropic.com, and tunnels every other host unread."""

    protocol_version = "HTTP/1.1"
    server: ClaudeRequestCaptureServer

    def log_message(self, *args: object) -> None:
        pass  # a request line can hold private values

    def do_CONNECT(self) -> None:
        host, _, port = self.path.rpartition(":")
        self.send_response_only(200, "Connection established")
        self.end_headers()
        self.close_connection = True
        if host != CLAUDE_API_HOST:
            self.server.capture.unread_hosts.add(host)
            self.tunnel(host, int(port))
            return
        try:
            self.connection = self.server.tls.wrap_socket(self.connection, server_side=True)
        except (OSError, ssl.SSLError) as exc:
            self.server.capture.problems.append(f"claude refused the capture's certificate ({type(exc).__name__}), so that connection was not recorded")
            return
        self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb", 0)
        self.close_connection = False
        while not self.close_connection:
            self.handle_one_request()
        self.connection.close()

    def tunnel(self, host: str, port: int) -> None:
        try:
            upstream = socket.create_connection((host, port), timeout=CLAUDE_REQUEST_CAPTURE_UPSTREAM_TIMEOUT_S)
        except OSError:
            return

        def copy(source: socket.socket, target: socket.socket) -> None:
            try:
                while data := source.recv(65536):
                    target.sendall(data)
                target.shutdown(socket.SHUT_WR)
            except OSError:
                pass  # either side hung up

        with upstream:
            sending = threading.Thread(target=copy, args=(self.connection, upstream), daemon=True)
            sending.start()
            copy(upstream, self.connection)

    def forward(self) -> None:
        capture = self.server.capture
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        exchange = ClaudeExchange(self.command, self.path, list(self.headers.items()), body)
        capture.exchanges.append(exchange)
        self.close_connection = True  # one request per connection: the answer's end is then the connection's end
        if self.headers.get("Transfer-Encoding"):
            exchange.problem = "claude sent this request in chunks, which the capture can't read"
            self.send_error(501)
            return
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("accept-encoding", "connection")}
        upstream = capture.connect_upstream()
        started = False
        try:
            upstream.request(self.command, self.path, body or None, headers | {"Accept-Encoding": "identity"})
            answer = upstream.getresponse()
            exchange.status, exchange.response_headers = answer.status, answer.getheaders()
            started = True
            self.send_response_only(answer.status, answer.reason)
            for name, value in answer.getheaders():
                if name.lower() not in ("transfer-encoding", "connection"):
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            while data := answer.read1(65536):
                exchange.response_body += data
                self.wfile.write(data)
        except (OSError, http.client.HTTPException) as exc:
            exchange.problem = f"the request or its answer was cut off ({type(exc).__name__})"
            if not started:
                self.send_error(502)
        finally:
            upstream.close()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = forward


class ClaudeRequestCaptureServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, capture: ClaudeRequestCapture, tls: ssl.SSLContext):
        super().__init__(("127.0.0.1", 0), ClaudeRequestCaptureHandler)
        self.capture, self.tls = capture, tls

    def handle_error(self, request: object, client_address: object) -> None:
        # The default prints a traceback; a connection claude dropped at exit is normal, and anything else shows here.
        self.capture.problems.append(f"a connection failed in the capture ({getattr(sys.exc_info()[0], '__name__', 'unknown')})")


def connect_claude_api() -> http.client.HTTPConnection:
    return http.client.HTTPSConnection(CLAUDE_API_HOST, timeout=CLAUDE_REQUEST_CAPTURE_UPSTREAM_TIMEOUT_S, context=ssl.create_default_context())


def write_claude_request_capture_certificates(folder: Path, runner: Runner = subprocess.run) -> tuple[Path, ssl.SSLContext]:
    """Make a throwaway certificate authority and api.anthropic.com's certificate from it; return the authority's file and the server side."""
    (folder / "host.ext").write_text(f"subjectAltName=DNS:{CLAUDE_API_HOST}\nauthorityKeyIdentifier=keyid\n", encoding="utf-8")
    new_key = ["-newkey", "rsa:2048", "-nodes"]
    for args in (
        [
            "req",
            "-x509",
            *new_key,
            "-keyout",
            "ca.key",
            "-out",
            "ca.pem",
            "-days",
            "2",
            "-subj",
            "/CN=claude-request-capture",
            "-addext",
            "keyUsage=critical,keyCertSign",
        ],
        ["req", *new_key, "-keyout", "host.key", "-out", "host.csr", "-subj", f"/CN={CLAUDE_API_HOST}"],
        ["x509", "-req", "-in", "host.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", "host.pem", "-days", "2", "-extfile", "host.ext"],
    ):
        try:
            done = runner(["openssl", *args], cwd=folder, capture_output=True, text=True, check=False, timeout=CLAUDE_REQUEST_CAPTURE_OPENSSL_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ClaudeRequestCaptureError(f"could not run openssl ({type(exc).__name__}), so claude was not started; install openssl 3") from exc
        if done.returncode != 0:
            raise ClaudeRequestCaptureError(f"openssl {args[0]} failed, so claude was not started: {done.stderr.strip()[-300:]}")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(folder / "host.pem", folder / "host.key")
    return folder / "ca.pem", tls


class ClaudeRequestCapture:
    """Use as a context manager around one claude run; see the module's description."""

    def __init__(self, connect_upstream: Callable[[], http.client.HTTPConnection] = connect_claude_api):
        self.connect_upstream = connect_upstream
        self.exchanges: list[ClaudeExchange] = []
        self.unread_hosts: set[str] = set()
        self.problems: list[str] = []
        self.command: list[str] = []
        self.environment: dict[str, str] = {}
        self.folder: dict | None = None

    def __enter__(self) -> Self:
        self._folder = tempfile.TemporaryDirectory(prefix="nn-claude-capture-")
        try:
            self.ca_file, tls = write_claude_request_capture_certificates(Path(self._folder.name))
            self._server = ClaudeRequestCaptureServer(self, tls)
        except BaseException:
            self._folder.cleanup()
            raise
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._folder.cleanup()

    def build_runner(self, runner: Runner) -> Runner:
        def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
            self.command, self.environment = list(cmd), dict(kwargs["env"])
            self.folder = describe_claude_folder(Path(kwargs["cwd"]))
            proxy = {"HTTPS_PROXY": f"http://127.0.0.1:{self._server.server_port}", "NODE_EXTRA_CA_CERTS": str(self.ca_file)}
            # These would send claude around the capture.
            inherited = {k: v for k, v in kwargs["env"].items() if k.lower() not in ("https_proxy", "no_proxy", "all_proxy")}
            return runner(cmd, **kwargs | {"env": inherited | proxy})

        return run

    def build_report(self) -> dict:
        credentials = find_credentials(self.exchanges, self.environment)
        report = ClaudeRequestCaptureReport(credentials)
        exchanges = [report.build_exchange(exchange) for exchange in list(self.exchanges)]
        problems = [*self.problems, *(f"{e['path']}: {e['problem']}" for e in exchanges if "problem" in e)]
        if not any(e["path"] == CLAUDE_MESSAGES_PATH for e in exchanges):
            problems.append(f"no request to {CLAUDE_MESSAGES_PATH} was seen: claude failed before it, or went around the capture")
        binary = shutil.which(self.command[0], path=self.environment.get("PATH")) if self.command else None
        built = {
            "claude": {
                "path": os.path.realpath(binary) if binary else None,
                "sha256": hashlib.sha256(Path(binary).read_bytes()).hexdigest() if binary else None,
                "command": redact_json(self.command, credentials),
                "environment_names": sorted(self.environment),
                "environment": redact_json({k: v for k, v in sorted(self.environment.items()) if k.startswith(("CLAUDE", "ANTHROPIC"))}, credentials),
            },
            "folder": self.folder,
            "exchanges": exchanges,
            "values": report.values,
            "unread_hosts": sorted(self.unread_hosts),
            "problems": problems,
        }
        text = json.dumps(built, ensure_ascii=False)
        if CREDENTIAL_SHAPE_PATTERN.search(text) or any(json.dumps(credential, ensure_ascii=False)[1:-1] in text for credential in credentials):
            raise ClaudeRequestCaptureError("a credential was still in the capture after redaction, so the capture was thrown away; fix redact_json")
        return built


if __name__ == "__main__":
    print(
        "claude_request_capture: this is a library; capture a review with pull_request_mini_agent_review --replay-head SHA --capture-requests", file=sys.stderr
    )
    sys.exit(2)
