"""What moved_pages_update and page_home_move ask of the page server, over HTTP. docs_system__contract, section 16.4."""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Sequence
from http.client import HTTPException
from typing import Any, Protocol
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

TIMEOUT_S = 30.0
AGENT = {"name": "docs_manager", "kind": "agent"}

Json = dict[str, Any]


class PageServerError(Exception):
    """The server didn't answer, or refused."""


class PageServer(Protocol):
    def list_versions(self) -> dict[str, int]:
        """The version of each page, by the page's name."""

    def read_page(self, name: str) -> Json | None:
        """None if the server has no such page."""

    def read_version(self, name: str, version: int) -> Json | None:
        """None if the page never had this version."""

    def list_entries(self, name: str, after: int, until: int) -> list[Json]:
        """The entries after the one, up to and with the other, in order."""

    def change_page(self, name: str, version: int, edits: Sequence[Json], title: str) -> int:
        """The number of the entry. Raises if the change isn't in the page's text then."""


class HttpPageServer:
    def __init__(self, address: str) -> None:
        self._address = address.rstrip("/")

    def _ask(self, path: str, body: Json | None = None) -> Json | list[Json] | None:
        """None for 404."""
        try:
            with urlopen(self._request(path, body), timeout=TIMEOUT_S) as answer:
                return json.loads(answer.read())
        except HTTPError as error:
            if error.code == 404:
                return None
            raise PageServerError(f"the page server refused {path} with {error.code}: {error.read(500).decode('utf-8', 'replace')}") from error
        except (OSError, HTTPException, ValueError) as error:
            raise PageServerError(f"the page server at {self._address} didn't answer {path}: {type(error).__name__}: {error}") from error

    def _request(self, path: str, body: Json | None = None) -> Request:
        data = None if body is None else json.dumps(body).encode()
        return Request(self._address + path, data, {"Content-Type": "application/json"} if data else {})

    def list_versions(self) -> dict[str, int]:
        return {page["name"]: page["version"] for page in self._ask("/pages") or []}

    def read_page(self, name: str) -> Json | None:
        # A name that no page has can be answered with an empty page, which a first change then makes.
        page = self._ask(f"/pages/{quote(name)}")
        return page if page and page["entry"] >= 0 else None

    def read_version(self, name: str, version: int) -> Json | None:
        return self._ask(f"/pages/{quote(name)}?version={version}")

    def list_entries(self, name: str, after: int, until: int) -> list[Json]:
        entries: list[Json] = []
        if until <= after:
            return entries
        path = f"/events/{quote(name)}?after={after}"
        try:
            with urlopen(self._request(path), timeout=TIMEOUT_S) as stream:
                data: list[str] = []
                for raw in stream:
                    line = raw.decode("utf-8").rstrip("\r\n")
                    if line.startswith("data:"):
                        data.append(line[5:].removeprefix(" "))
                    elif not line and data:
                        entry = json.loads("\n".join(data))
                        data = []
                        if entry["entry"] > until:
                            break
                        entries.append(entry)
                        if entry["entry"] == until:
                            break
        except (OSError, HTTPException, ValueError) as error:  # an HTTPError is an OSError
            raise PageServerError(f"the page server at {self._address} didn't answer {path}: {type(error).__name__}: {error}") from error
        if not entries or entries[-1]["entry"] != until:
            raise PageServerError(f"the page server ended {path} before entry {until}")
        return entries

    def change_page(self, name: str, version: int, edits: Sequence[Json], title: str) -> int:
        body = {"id": str(uuid.uuid4()), "by": AGENT, "version": version, "title": title, "edits": list(edits)}
        answer = self._ask(f"/lists/{quote(name)}", body)
        if answer is not None and answer.get("result") == "suggested":  # a person has the page's lock: taken back, or it would go in by itself later
            self._ask(f"/reject/{quote(name)}", {"id": str(uuid.uuid4()), "by": AGENT, "suggestion": answer["entry"]})
            raise PageServerError(f"a person is editing {name} on the page server, so the change was taken back; try again later")
        if answer is None or answer.get("result") != "applied":
            raise PageServerError(f"the page server didn't put a change into {name}: {json.dumps(answer)[:300]}")
        return answer["entry"]


if __name__ == "__main__":
    sys.stderr.write("page_server__common: Run python -m nn.pinfo.docs_system.moved_pages_update instead.\n")
    sys.exit(2)
