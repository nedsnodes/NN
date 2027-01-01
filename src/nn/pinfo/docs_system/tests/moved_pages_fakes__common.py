"""A fake page server and the two folders of pages, for the tests of section 16 of docs_system__contract. Git is real, in temporary folders."""

from __future__ import annotations

import fcntl
import json
import os
import shlex
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.pinfo.docs_system.moved_pages_update.page_server__common import PageServerError
from nn.pinfo.docs_system.pages_folder_update.page_text import build_home_notice, build_server_notice

PAGE, OTHER, PLAN = "a__contract", "b__contract", "tools__test_plan"
CHANGE_COMMAND = "change_it TITLE --now"
TEXT = "Owner: a_manager\n\n# Rules\n\nFirst rule.\n"


class Killed(BaseException):
    """The program is killed at this point."""


def git(folder: Path, *arguments: str) -> str:
    """Real Git. The output keeps each byte, also a carriage return."""
    environment = os.environ | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    command = ["git", "-c", "user.name=set_up", "-c", "user.email=t@example.com", *arguments]
    return subprocess.run(command, cwd=folder, capture_output=True, check=True, env=environment).stdout.decode()


class FakePageServer:
    """The page server of 16.4. Entries have rising numbers, and only some of them change the text."""

    def __init__(self, around: Callable[[str, Callable[[], Any]], Any]) -> None:
        self.around = around
        self.pages: dict[str, dict[str, Any]] = {}
        self.down = False
        self.change_text: Callable[[str], str] = lambda text: text  # what the server makes of a text that it is given
        self.answer_lost = False  # whether change_page lands without an answer

    def page(self, name: str) -> dict[str, Any]:
        return self.pages.setdefault(name, {"entries": [], "texts": {}, "lock": None, "suggestions": [], "comments": []})

    def version(self, name: str) -> int:
        return max(self.page(name)["texts"], default=0)

    def text(self, name: str, version: int | None = None) -> str:
        texts = self.page(name)["texts"]
        return str(texts.get(self.version(name) if version is None else version, ""))

    def write(self, name: str, text: str, by: str | None = "a_writer", how: str = "edits", **more: Any) -> int:
        """Somebody changes the page's text. Without a name, the change came from outside."""
        old = self.text(name)
        what: Any = [{"start": 0, "end": len(old), "find": old, "put": text}] if how == "edits" else {"start": 0, "end": 1, "to": 2}
        number = self.add_entry(name, by, **{how: what}, **more)
        self.page(name)["texts"][number] = text
        return number

    def add_entry(self, name: str, by: str | None = "a_writer", result: str = "applied", **what: Any) -> int:
        """An entry that leaves the text as it is, unless write calls this."""
        entries = self.page(name)["entries"]
        who: dict[str, Any] = {"kind": "change", "by": {"name": by, "kind": "agent"}} if by else {"kind": "outside"}
        entries.append({"entry": len(entries) + 1, **who, "result": result, **what})
        return len(entries)

    def ask(self, what: str, answer: Callable[[], Any]) -> Any:
        def checked() -> Any:
            if self.down:
                raise PageServerError("no answer")
            return json.loads(json.dumps(answer()))

        return self.around(what, checked)

    # The functions of 16.4

    def list_versions(self) -> dict[str, int]:
        answer: dict[str, int] = self.ask("list_versions", lambda: {name: self.version(name) for name in self.pages if self.version(name)})
        return answer

    def read_page(self, name: str) -> dict[str, Any] | None:
        def answer() -> dict[str, Any] | None:
            if not self.version(name):
                return None
            page = self.page(name)
            shown = {part: page[part] for part in ("lock", "suggestions", "comments")}
            return {"text": self.text(name), "version": self.version(name), "entry": len(page["entries"]), **shown}

        found: dict[str, Any] | None = self.ask("read_page", answer)
        return found

    def read_version(self, name: str, version: int) -> dict[str, Any] | None:
        def answer() -> dict[str, Any] | None:
            return {"text": self.text(name, version), "version": version} if version in self.page(name)["texts"] else None

        found: dict[str, Any] | None = self.ask("read_version", answer)
        return found

    def list_entries(self, name: str, after: int, until: int) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = self.ask("list_entries", lambda: [entry for entry in self.page(name)["entries"] if after < entry["entry"] <= until])
        return found

    def change_page(self, name: str, version: int, edits: list[dict[str, Any]], title: str) -> int:
        def answer() -> int:
            assert title
            old, now = self.text(name, version), self.text(name)
            if old not in now:
                raise PageServerError("the words have changed since that version")
            before, after = now.split(old, 1) if old else ("", now)  # what others added at the two ends since then stays
            units = old.encode("utf-16-le")  # places are counted in UTF-16 units of two bytes
            for edit in sorted(edits, key=lambda edit: edit["start"], reverse=True):
                start, end = 2 * edit["start"], 2 * edit["end"]
                if units[start:end].decode("utf-16-le") != edit["find"]:
                    raise PageServerError("find isn't there")
                units = units[:start] + edit["put"].encode("utf-16-le") + units[end:]
            number = self.write(name, self.change_text(before + units.decode("utf-16-le") + after), "docs_manager")
            if self.answer_lost:
                raise PageServerError("no answer")
            return number

        number: int = self.ask("change_page", answer)
        return number


class MovedPages:
    """The two folders, the lists of pages, the page server, a clock, and everything else that the two programs are given."""

    def __init__(self, place: Path) -> None:
        self.place, self.now = place, datetime(2027, 1, 1, 12, tzinfo=UTC)
        self.folder, self.closed, self.state = place / "pages", place / "closed", place / "state/state.json"
        self.list, self.home_files = place / "moved.json", place / "home_files.json"
        self.server = FakePageServer(lambda what, call: self.around(what, call))
        self.messages: list[tuple[str, str]] = []
        self.undelivered = False
        self.tried_at: list[datetime] = []  # when a program sent each message, delivered or not
        self.updated_docs: list[str] = []
        self.doc_trouble = ""  # why the Google Doc isn't up to date
        self.step: Callable[[int, str], None] = lambda number, what: None  # called after each call of an outside program
        self.steps = 0
        self.calls: list[str] = []  # what each step was
        self.failing_git_call = 0  # the number of the step
        self.asks_without_lock = True
        self.has_own_git = False  # whether the programs run Git by themselves, and not through run_git below
        if place.exists():
            return  # a copy of another test's folders
        for folder in (self.folder, self.closed):
            folder.mkdir(parents=True)
            git(folder, "init", "-q", "-b", "master")
            git(folder, "commit", "-q", "--allow-empty", "-m", "Empty")
        self.home_files.write_text(json.dumps({title: f"ID_{title}" for title in (PAGE, OTHER, PLAN)}))

    # Pages

    def root(self, title: str = PAGE) -> Path:
        return self.closed if title == PLAN else self.folder

    def path(self, title: str = PAGE) -> Path:
        return self.closed / f"test_plans/{title}.md" if title == PLAN else self.folder / f"{title}.md"

    def put(self, title: str, text: str) -> None:
        """Writes the whole file by hand."""
        path = self.path(title)
        path.parent.mkdir(exist_ok=True)
        path.unlink(missing_ok=True)
        path.write_bytes(text.encode())
        path.chmod(0o444)

    def save(self, title: str, text: str) -> None:
        self.put(title, text)
        git(self.root(title), "add", "-A")
        git(self.root(title), "commit", "-q", "-m", f"a_manager: {title}")

    def add_file_page(self, title: str = PAGE, text: str = TEXT) -> None:
        """A page whose home is its file."""
        self.save(title, f"{build_home_notice(title)}\n\n{text}")

    def add_moved(self, title: str = PAGE, text: str = TEXT, **entry: str) -> None:
        """A page that is on the server already, with its first version in HEAD."""
        version = self.server.write(title, text, "docs_manager")
        self.save(title, f"{build_server_notice(title, version, CHANGE_COMMAND.replace('TITLE', shlex.quote(title)))}\n\n{text}")
        self.list_page(title, **entry)

    def list_page(self, title: str, **entry: str) -> None:
        pages = self.listed()
        pages[title] = {"doc_id": f"ID_{title}", "server_page": title, "state": "moved", "google_doc": "kept_up_to_date"} | entry
        self.list.write_text(json.dumps({"server": "http://127.0.0.1:1", "change_command": CHANGE_COMMAND, "pages": pages}))

    def listed(self) -> dict[str, dict[str, str]]:
        pages: dict[str, dict[str, str]] = json.loads(self.list.read_text())["pages"] if self.list.exists() else {}
        return pages

    def head(self, title: str = PAGE) -> str:
        return git(self.root(title), "show", f"HEAD:{self.path(title).relative_to(self.root(title))}")

    def head_text(self, title: str = PAGE) -> str:
        """Without the first line and the empty one."""
        first, empty, text = self.head(title).split("\n", 2)
        assert first.startswith("(") and empty == ""
        return text

    def history(self, title: str = PAGE) -> list[tuple[str, str, str]]:
        """Author, first line of the message, and text of each commit of a version, oldest first."""
        name, found = str(self.path(title).relative_to(self.root(title))), []
        for line in git(self.root(title), "log", "--reverse", "--format=%H|%an|%cn|%s", "--", name).splitlines():
            commit, author, committer, subject = line.split("|", 3)
            if ", version " in subject:
                assert author == committer
                assert git(self.root(title), "show", "--format=", "--name-only", commit).strip() == name, "a commit holds only this page"
                found.append((author, subject, git(self.root(title), "show", f"{commit}:{name}").split("\n", 2)[2]))
        return found

    def versions(self, title: str = PAGE, after: int = 1) -> list[tuple[str, str, str]]:
        """What history must be, by the server's entries."""
        page, found = self.server.page(title), []
        for number, text in sorted(page["texts"].items()):
            entry = page["entries"][number - 1]
            whose = page["entries"][entry["of"] - 1] if "of" in entry else entry  # the words of a suggestion are its author's
            name = whose.get("by", {"name": "outside"})["name"]
            editors = [page["entries"][edit - 1]["by"]["name"] for edit in entry.get("edited_by", [])]
            subject = f"{name}: {title}, version {number}" + (f", edited by {' and '.join(editors)}" if editors else "")
            found += [(name, subject, text)] if number > after else []
        return found

    def undone(self, title: str = PAGE) -> list[str]:
        """The page's file on each branch undone/COMMIT."""
        commits = git(self.root(title), "for-each-ref", "--format=%(objectname)", "refs/heads/undone").split()
        return [git(self.root(title), "show", f"{commit}:{self.path(title).relative_to(self.root(title))}") for commit in commits]

    def snapshot(self) -> dict[str, object]:
        """All that a run which changes nothing leaves as it was."""
        files = [path for path in (*self.folder.glob("*.md"), *self.closed.glob("*/*.md"), self.list) if path.exists()]
        found: dict[str, object] = {str(path): path.read_bytes() for path in files}
        found |= {str(folder): git(folder, "for-each-ref") + git(folder, "status", "--porcelain") for folder in (self.folder, self.closed)}
        return found | {"server": json.dumps({name: page for name, page in self.server.pages.items() if page["entries"]})}

    # What the programs are given

    def around(self, what: str, call: Callable[[], Any]) -> Any:
        self.steps += 1
        self.calls.append(what)
        number = self.steps
        if what != "git" and self.asks_without_lock:
            for folder in (self.folder, self.closed):
                with (folder / ".git/nn_pages_lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # fails if the program has the lock while it asks the server
        if what == "git" and number == self.failing_git_call:
            raise subprocess.CalledProcessError(128, ["git"], output="", stderr="fatal: no space left")
        done = call()
        self.step(number, what)
        return done

    def kill_after(self, step: int) -> None:
        """The next run is killed after its call with this number."""

        def kill(number: int, what: str) -> None:
            if number == step:
                raise Killed

        self.steps, self.step = 0, kill

    def let_run(self) -> None:
        self.steps, self.failing_git_call, self.step = 0, 0, lambda number, what: None

    def git_runner(self) -> dict[str, Any]:
        """The argument run_git, or none."""
        return {} if self.has_own_git else {"run_git": self.run_git}

    def run_git(self, arguments: list[str], folder: Path) -> str:
        return str(self.around("git", lambda: git(folder, *arguments)))

    def send(self, recipient: str, text: str, _can_wait: bool) -> None:
        self.tried_at.append(self.now)
        if self.undelivered:
            raise RuntimeError("not delivered")
        self.messages.append((recipient, text))

    def update_docs(self, title: str) -> str:
        self.updated_docs.append(title)
        return str(self.around("update_docs", lambda: self.doc_trouble))

    def pass_time(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
