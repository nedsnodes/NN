"""A made-up home with a real Git repository, and a fake gh, claude, nn-gdocs and message sender, for the tests of pull_request_pages_find."""

import contextlib
import io
import json
import os
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.pull_request_pages_find.pull_request_pages_find import main

PACIFIC = ZoneInfo("America/Los_Angeles")
NOON = datetime(2027, 1, 12, 12, 0, tzinfo=PACIFIC)  # minute 0
AGENTS = ["demo_manager", "demo_test_coder_2", "demo_test_manager", "other_manager", "pinfo_manager", "test_systems_manager", "third_manager"]
CONFIG: dict[str, Any] = {
    "agents": {name: {} for name in AGENTS},
    "pull_request_pages_find_on": True,
    "pull_request_pages_find_max_usd_a_day": 1000,
}
PAGE = "demo__notes"
OTHER_PAGE = "other__notes"
PAGE_TEXT = """# Notes

- The first item stays.
- Alpha opens the door. Beta closes the door! In tool.py, `--dry-run` reads [[demo__list]]. Delta paints the wall. Omega leaves the house.
- The third item stays.
- We hope that the fourth item stays.
7. The numbered item stays.
- The fourth item stays.
"""
SENTENCE = "In tool.py, `--dry-run` reads [[demo__list]]."
OTHER_SENTENCE = "The other page speaks of the tool."
STATE = ".local/state/NN_logs/pinfo/pull_request_pages_find"
MAIN_FILES = {
    "AGENTS.md": "RULES OF MAIN\n",
    "uv.lock": "lock of main\n",
    "pyproject.toml": "[project]\n",
    ".github/workflows/check.yml": "on: push\n",
    "src/nn/demo/tool.py": "TOOL OF MAIN\n",
    "src/nn/demo/other.py": "OTHER OF MAIN\n",
    "src/nn/demo/demo__prompt.md": "PROMPT OF MAIN\n",
    "src/nn/demo/old__test.py": "TEST WORDS OF MAIN\n",
    "src/nn/demo/tests/tool__test.py": "TEST WORDS OF MAIN\n",
    "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json": "{}\n",
}
Record = dict[str, Any]
Files = dict[str, str]
Answer = str | BaseException | subprocess.CompletedProcess[str]


class ProgramStopped(BaseException):
    """Stands for whatever ends the program halfway. Not an Exception, so that it can't pass for a finder that failed."""


def minute(at: float | datetime) -> datetime:
    return at if isinstance(at, datetime) else NOON + timedelta(minutes=at)


def _github_time(moment: datetime | None) -> str | None:
    return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}" if moment else None


def git(repository: Path, *arguments: str, **options: Any) -> str:
    return subprocess.run(["git", "-C", str(repository), *arguments], check=True, capture_output=True, text=True, **options).stdout.strip()


def commit(repository: Path, ref: str, parent: str | None, files: Files) -> str:
    """Puts a commit with these files on top of the parent, makes ref point to it, and gives its ID."""
    stream = f"commit {ref}\ncommitter Somebody <somebody@example.org> 1800000000 +0000\ndata 0\n" + (f"from {parent}\n" if parent else "")
    stream += "".join(f"M 100644 inline {path}\ndata {len(text.encode())}\n{text}\n" for path, text in files.items())
    git(repository, "fast-import", "--quiet", "--force", input=stream)
    return git(repository, "rev-parse", ref)


def build_repositories(home: Path) -> None:
    """GitHub's repository in origin, and in NN a clone in which somebody works on a branch of their own."""
    origin, checkout = home / "origin", home / "NN"
    subprocess.run(["git", "init", "--quiet", "--bare", "--template=", "--initial-branch=main", str(origin)], check=True)
    commit(origin, "refs/heads/main", None, MAIN_FILES)
    subprocess.run(["git", "clone", "--quiet", "--template=", str(origin), str(checkout)], check=True)
    commit(checkout, "refs/heads/somebody/work", git(checkout, "rev-parse", "HEAD"), {"src/nn/demo/work.py": "WORK\n"})
    git(checkout, "switch", "--quiet", "somebody/work")
    (checkout / "src/nn/demo/tool.py").write_text("CHANGED, NOT COMMITTED\n")
    (checkout / "new_file.txt").write_text("NEW\n")


def find(page: str = PAGE, sentence: str = SENTENCE, **fields: Any) -> Record:
    return {"page": page, "sentence": sentence, "problem": "THE PROBLEM", "file": "src/nn/demo/tool.py", "misleads": True} | fields


def finder_answer(*finds: Any) -> str:
    return json.dumps({"output_state": "searched", "finds": finds})


@dataclass
class PullRequest:
    number: int
    title: str
    branch: str
    files: Files
    head: str
    created: datetime
    is_draft: bool = False
    is_from_a_fork: bool = False
    merged: datetime | None = None
    merge_commit: str | None = None
    closed: datetime | None = None  # without a merge

    def for_gh(self) -> Record:
        return {
            "number": self.number,
            "title": self.title,
            "body": f"DESCRIPTION {self.number}\n\nPages: none",
            "headRefName": self.branch,
            "headRefOid": self.head,
            "isDraft": self.is_draft,
            "isCrossRepository": self.is_from_a_fork,
            "createdAt": _github_time(self.created),
            "mergedAt": _github_time(self.merged),
            "closedAt": _github_time(self.merged or self.closed),
            "mergeCommit": {"oid": self.merge_commit} if self.merge_commit else None,
            "state": "MERGED" if self.merged else "CLOSED" if self.closed else "OPEN",
        }


@dataclass
class Search:
    number: int
    brief: str
    folder: Path
    files: Files  # what the finder's folder held


@dataclass
class World:
    home: Path
    now: datetime = NOON
    owners: dict[str, str | None] = field(default_factory=lambda: {PAGE: "other_manager", OTHER_PAGE: "other_manager"})  # the pages in Google Docs
    unreadable_pages: set[str] = field(default_factory=set)
    refusing: set[str] = field(default_factory=set)  # the recipients whose message fails
    stops_at: str | None = None  # the program is stopped when it wants to write to this recipient
    gh_fails: set[str | int] = field(default_factory=set)  # "open", "merged" or the number of a pull request
    after_the_first_list: Callable[[], None] | None = None
    answers: dict[int, list[Answer]] = field(default_factory=dict)  # by pull request, what the finder gives in turn; then no finds
    price: float | None = 0.5
    pull_requests: dict[int, PullRequest] = field(default_factory=dict)
    programs: list[str] = field(default_factory=list)
    searches: list[Search] = field(default_factory=list)
    messages: list[tuple[str, str]] = field(default_factory=list)  # recipient and text
    _one_at_a_time: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        git(self.home / "NN", "remote", "set-url", "origin", str(self.origin))
        self.write_page(PAGE, PAGE_TEXT)
        self.write_page(OTHER_PAGE, f"# Other notes\n\n{OTHER_SENTENCE}\n")
        self.set_config()
        self.log_lines({"kind": "started"}, at=minute(-600))

    @property
    def origin(self) -> Path:
        return self.home / "origin"

    # What is there before a run

    def page_path(self, title: str) -> Path:
        return self.home / "NN-pages" / f"{title}.md"

    def write_page(self, title: str, text: str) -> None:
        self.page_path(title).parent.mkdir(exist_ok=True)
        self.page_path(title).write_text(text)

    def write_page_ids(self, titles: dict[str, str | None]) -> None:
        """The record of the program that writes the pages: the title of each Google Doc's file, by the doc's ID."""
        self.write_page_record(json.dumps({"pages": {doc_id: {"written_title": title} for doc_id, title in titles.items()}}))

    def write_page_record(self, text: str) -> None:
        path = self.home / ".local/state/nn-agents/pages_folder_update/state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def set_config(self, **settings: Any) -> None:
        self.write_config(CONFIG | {f"pull_request_pages_find_{name}": value for name, value in settings.items()})

    def write_config(self, config: Any) -> None:
        path = self.home / ".config/nn-agents/nn-agents.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config))

    @property
    def log_path(self) -> Path:
        return self.home / STATE / "finds.jsonl"

    def log_lines(self, *lines: Record, at: datetime) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a") as log:
            log.writelines(json.dumps({"at": at.isoformat()} | line) + "\n" for line in lines)

    def log(self, kind: str) -> list[Record]:
        lines = [json.loads(line) for line in self.log_path.read_text().splitlines()]
        return [line for line in lines if line["kind"] == kind]

    def outcomes(self) -> list[str]:
        return [line["outcome"] for line in self.log("outcome")]

    def main_gets(self, files: Files) -> str:
        return commit(self.origin, "refs/heads/main", git(self.origin, "rev-parse", "main"), files)

    def push(self, number: int, files: Files, parent: str) -> str:
        return commit(self.origin, f"refs/pull/{number}/head", parent, files)

    def open(
        self, number: int, *finds: Record, at: float | datetime = -10, files: Files | None = None, branch: str = "demo_manager/task", draft: bool = False
    ) -> PullRequest:
        """Opens a pull request, cut from main as it is, in which the finder will find these."""
        files = {f"src/nn/demo/new_{number}.py": f"NEW CODE {number}\n"} if files is None else files
        head = self.push(number, files, git(self.origin, "rev-parse", "main"))
        self.pull_requests[number] = PullRequest(number, f"Change {number} of the tool", branch, files, head, minute(at), draft)
        self.answers[number] = [finder_answer(*finds)]
        return self.pull_requests[number]

    def merge(self, number: int, at: float | datetime) -> None:
        pull_request = self.pull_requests[number]
        pull_request.merge_commit = self.main_gets(pull_request.files)
        pull_request.merged = minute(at)

    # A run, and what it did

    def start(self, at: float | datetime, *options: str) -> tuple[int, Record]:
        """One run at this minute."""
        self.now = minute(at)
        stdout = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout):
                exit_code = main(list(options), home=self.home, run=self.run, now=lambda: self.now)
        finally:
            assert not [search.folder for search in self.searches if search.folder.exists()], "a finder's folder is left"
        return exit_code, json.loads(stdout.getvalue())

    def searched(self) -> list[int]:
        """The pull requests for which the finder was asked, once for each time."""
        return sorted(search.number for search in self.searches)

    def files(self) -> dict[str, bytes]:
        return {str(path.relative_to(self.home)): path.read_bytes() for path in self.home.rglob("*") if path.is_file()}

    def told(self, recipient: str) -> str:
        """All that this recipient was sent."""
        return "\n".join(text for name, text in self.messages if name == recipient)

    # The outside programs

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        """Called like subprocess.run, in text mode, also from several threads."""
        command = [str(part) for part in command]
        if command[0] == "git":
            assert command[1:3] == ["-C", str(self.home / "NN")], command
            self.programs.append("git")
            return subprocess.run(command, check=options.pop("check", False), **options)
        with self._one_at_a_time:
            answer = self._answer(command, options)
        if isinstance(answer, BaseException):
            raise answer
        if options.get("check") and answer.returncode:
            raise subprocess.CalledProcessError(answer.returncode, command, answer.stdout, answer.stderr)
        return answer

    def _answer(self, command: list[str], options: dict[str, Any]) -> Answer:
        if "--system-prompt-file" in command:
            self.programs.append("claude")
            return self._finder(command, options)
        if any("send_named_agent_message" in part for part in command):
            self.programs.append("send_named_agent_message")
            return self._message(command, options)
        if command[0] == "gh":
            self.programs.append("gh")
            return self._gh(command)
        assert "read" in command, f"unknown program: {command}"
        self.programs.append("nn-gdocs")
        return self._page(command)

    def _finder(self, command: list[str], options: dict[str, Any]) -> Answer:
        folder, brief = Path(options["cwd"]), options["input"]
        paths = [Path(parent, name) for parent, _, names in os.walk(folder, followlinks=True) for name in names]
        [number] = [number for number in self.pull_requests if f"Change {number} of the tool" in brief]
        self.searches.append(Search(number, brief, folder, {str(path.relative_to(folder)): path.read_text() for path in paths}))
        answer = self.answers[number].pop(0) if self.answers[number] else finder_answer()
        return subprocess.CompletedProcess(command, 0, claude_output(answer, total_cost_usd=self.price), "") if isinstance(answer, str) else answer

    def _message(self, command: list[str], options: dict[str, Any]) -> Answer:
        assert "--can_wait" in command
        recipient = command[command.index("--to") + 1]
        if recipient == self.stops_at:
            return ProgramStopped()
        if recipient in self.refusing:
            return subprocess.CompletedProcess(command, 2, "", "The message can't be kept.")
        self.messages.append((recipient, options["input"]))
        return subprocess.CompletedProcess(command, 0, json.dumps({"output_state": "kept"}), "")

    def _gh(self, command: list[str]) -> Answer:
        assert command[command.index("--repo") + 1] == "nedsnodes/NN"
        fields = command[command.index("--json") + 1].split(",")
        if command[1:3] == ["pr", "view"]:
            number = int(command[3])
            given: Any = {name: self.pull_requests[number].for_gh()[name] for name in fields}
            failed = number in self.gh_fails
        else:
            assert command[1:3] == ["pr", "list"] and command[command.index("--base") + 1] == "main", command
            assert command[command.index("--search") + 1] == "sort:updated-desc", command
            state = command[command.index("--state") + 1]
            there = [each.for_gh() for each in self.pull_requests.values() if each.created <= self.now]
            newest_first = sorted((each for each in there if each["state"] == state.upper()), key=lambda each: -each["number"])
            given = [{name: each[name] for name in fields} for each in newest_first[: int(command[command.index("--limit") + 1])]]
            failed = state in self.gh_fails
            if self.after_the_first_list:
                self.after_the_first_list()
                self.after_the_first_list = None
        if failed:
            return subprocess.CompletedProcess(command, 1, "", "HTTP 502: Bad Gateway")
        return subprocess.CompletedProcess(command, 0, json.dumps(given), "")

    def _page(self, command: list[str]) -> Answer:
        title = command[command.index("read") + 1]
        if title in self.unreadable_pages:
            return subprocess.CompletedProcess(command, 2, json.dumps({"output_state": "error", "reasons": ["Google gave no answer."]}), "")
        if title not in self.owners:
            return subprocess.CompletedProcess(command, 1, json.dumps({"output_state": "not_found", "reasons": ["No Google Doc has that title."]}), "")
        page = {"output_state": "ok", "title": title, "document_id": f"id-{title}", "revision_id": "r1", "text": "Words.", "owner": self.owners[title]}
        return subprocess.CompletedProcess(command, 0, json.dumps(page), "")
