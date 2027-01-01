"""HttpPageServer against a small HTTP server that answers as 16.4 of docs_system__contract says."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from nn.pinfo.docs_system.moved_pages_update.page_server__common import HttpPageServer, PageServerError

PAGE = {"text": "Für 5 € 🙂\r\n", "version": 7, "entry": 9, "lock": None, "suggestions": [], "comments": []}
EDITS = [{"start": 0, "end": 3, "find": "Für", "put": "For"}]


class Answers(HTTPServer):
    """Gives the answers of one page server, and keeps what it was sent."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.to_change: tuple[int, dict[str, Any]] = (200, {"result": "applied", "entry": 10})
        self.posted: list[tuple[str, dict[str, Any]]] = []


class Handler(BaseHTTPRequestHandler):
    server: Answers

    def answer(self, status: int, content: object) -> None:
        body = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        answers: dict[str, object] = {
            "/pages": [{"name": "a_page", "version": 7}, {"name": "b_page", "version": 2}],
            "/pages/a_page": PAGE,
            "/pages/a_page?version=3": {"text": "Old.\n", "version": 3},
            "/pages/no_page": {"text": "", "version": 0, "entry": -1, "lock": None, "suggestions": [], "comments": []},
        }
        self.answer(200 if self.path in answers else 404, answers.get(self.path, {"error": "not found"}))

    def do_POST(self) -> None:
        sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.posted.append((self.path, sent))
        self.answer(*(self.server.to_change if self.path.startswith("/lists/") else (200, {"result": "applied", "entry": 11})))

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def answers() -> Iterator[Answers]:
    with Answers() as server:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        yield server
        server.shutdown()


def client(answers: Answers) -> HttpPageServer:
    return HttpPageServer(f"http://127.0.0.1:{answers.server_port}")


def test_what_the_server_has_and_what_it_does_not(answers: Answers) -> None:
    server = client(answers)
    assert server.list_versions() == {"a_page": 7, "b_page": 2}
    page, old = server.read_page("a_page"), server.read_version("a_page", 3)
    assert page and old and (page["text"], page["version"], old["text"]) == (PAGE["text"], 7, "Old.\n")
    assert server.read_page("no_page") is None and server.read_version("a_page", 4) is None


def test_a_change_that_is_applied(answers: Answers) -> None:
    assert client(answers).change_page("a_page", 7, EDITS, "A title") == 10
    ((path, sent),) = answers.posted
    assert path == "/lists/a_page" and {name: sent[name] for name in ("version", "title", "edits")} == {"version": 7, "title": "A title", "edits": EDITS}
    assert "docs_manager" in json.dumps(sent["by"])


def test_a_change_that_waits_because_a_person_has_the_lock_is_taken_back(answers: Answers) -> None:
    answers.to_change = (202, {"result": "suggested", "entry": 10})
    with pytest.raises(PageServerError):
        client(answers).change_page("a_page", 7, EDITS, "A title")
    assert [path for path, _ in answers.posted] == ["/lists/a_page", "/reject/a_page"] and answers.posted[1][1]["suggestion"] == 10


def test_a_refused_change_and_a_server_that_is_down_raise_an_error(answers: Answers) -> None:
    answers.to_change = (409, {"result": "refused", "entry": 10})
    with pytest.raises(PageServerError):
        client(answers).change_page("a_page", 7, EDITS, "A title")
    server = HttpPageServer("http://127.0.0.1:1")  # nothing listens there
    for ask in (server.list_versions, lambda: server.read_page("a_page"), lambda: server.change_page("a_page", 7, EDITS, "A title")):
        with pytest.raises(PageServerError):
            ask()
