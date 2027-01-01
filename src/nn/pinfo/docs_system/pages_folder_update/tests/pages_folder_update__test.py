"""Tests of pages_folder_update against section 13 of docs_system__contract. Git is real, in a temporary folder. Google is a fake, passed in as run_gdocs."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shlex
import stat
import subprocess
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.docs_system.page_change import page_change
from nn.pinfo.docs_system.pages_folder_update.page_text import build_home_notice
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import run_pages_folder_update_cli

GOOGLE_DOC = "application/vnd.google-apps.document"
START = datetime(2026, 12, 30, 12, tzinfo=UTC)
Step = Callable[[], object]
USER, AGENT = "11", "22"  # permission IDs
ADVICE = " ".join((Path(__file__).parents[1] / "user_typing_message__prompt.md").read_text(encoding="utf-8").split())
REVIEW_ADVICE = " ".join((Path(__file__).parents[1] / "user_rewrite_review_message__prompt.md").read_text(encoding="utf-8").split())


def link(doc_id: str, words: str) -> str:
    return f"[{words}](https://docs.google.com/document/d/{doc_id}/edit)"


class NotNewCode:
    """The code of the program never changes during a test."""

    def is_new_code_ready(self) -> bool:
        return False


class Killed(BaseException):
    """The program is killed at this point."""


class Pages:
    """A fake Google Drive, the two folders of pages, and the program, which runs on a clock that only sleep moves."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys, self.now = capsys, START
        self.folder, self.closed = tmp_path / "pages", tmp_path / "closed"
        self.state, self.log = tmp_path / "state/state.json", tmp_path / "logs/log.jsonl"
        self.docs: dict[str, dict[str, Any]] = {}
        self.changes: list[dict[str, Any]] = []
        self.listed_late: set[str] = set()  # IDs of docs whose changes list-folder shows only once list-changes has named them
        self.failing: set[str] = set()  # commands, and IDs of docs whose export fails
        self.calls: list[list[str]] = []
        self.during_export: Step | None = None  # called once, after an export has taken its text
        self.before_second_look: Step | None = None  # called once, in the 2 seconds before the program looks for a mark again
        self.messages: list[tuple[str, str]] = []
        self.can_wait: list[bool] = []  # one for each of messages
        self.fake_git = False  # whether run_git below stands in for the program's own
        self.git_calls, self.failing_git_call, self.git_failed = 0, 0, False
        self.killed_by_git_call = False  # whether the failing Git command kills the program instead
        self.undelivered = 0  # how many of the next messages don't arrive
        self.statuses: dict[tuple[Path, tuple[str, ...]], tuple[object, str]] = {}  # Git's last answer to each status command, and the folder's look then
        self.around_git: Step | None = None  # called before and after each Git command of the program
        self.home_files = tmp_path / "home_files.json"  # the pages whose home is a file
        self.lock_wait_s = 30.0
        self.other_has_lock = False  # whether another program has the lock of a folder
        self.lock = threading.RLock()
        self.marks, self.people = tmp_path / "marks", tmp_path / "people.json"  # there is no marks folder until the first mark
        tmp_path.mkdir(exist_ok=True)
        self.people.write_text(json.dumps({"human_permission_ids": [USER]}))
        self.home_files.write_text("{}")
        self.moved = tmp_path / "moved.json"  # the list of pages on the page server

    # Google

    def put(self, doc_id: str, title: str | None = None, text: str | None = None, *, named: bool = True, **fields: Any) -> None:
        """Makes or changes a doc. With named=False, list-changes doesn't name the change."""
        doc = self.docs.setdefault(
            doc_id,
            {"title": doc_id, "text": "", "folder": "", "open": False, "owner": None, "mime": GOOGLE_DOC, "excluded": None, "modified": self.now, "by": AGENT},
        )
        doc |= {name: value for name, value in {"title": title, "text": text}.items() if value is not None} | fields
        if text is not None or title is not None:
            doc["modified"] = self.now
        if named:
            self.name_change(doc_id)

    def name_change(self, doc_id: str, **more: Any) -> None:
        doc = self.docs[doc_id]
        doc["named"] = doc["modified"]
        change = {"doc_id": doc_id, "title": doc["title"], "mime_type": doc["mime"], "modified_time": stamp(doc["modified"]), "trashed": False}
        change["last_modifying_user"] = {"permission_id": doc["by"]}
        self.changes.append(change | more)

    def mark(self, doc_id: str, seconds_ago: float = 0) -> None:
        """What nn-gdocs does after a write on this machine."""
        self.marks.mkdir(exist_ok=True)
        (self.marks / doc_id).touch()
        moment = self.now.timestamp() - seconds_ago
        os.utime(self.marks / doc_id, (moment, moment))

    def trash(self, doc_id: str) -> None:
        self.name_change(doc_id, trashed=True)
        del self.docs[doc_id]

    def remove(self, doc_id: str) -> None:
        del self.docs[doc_id]
        self.changes.append({"doc_id": doc_id, "removed": True})

    def run_gdocs(self, arguments: list[str], *_more: Any, **_options: Any) -> dict[str, Any]:
        with self.lock:
            arguments = [str(argument) for argument in arguments]
            self.calls.append(arguments)
            for lock in (self.folder / ".git/nn_pages_lock", self.closed / ".git/nn_pages_lock"):
                if lock.exists() and not self.other_has_lock:
                    with lock.open("a") as file:
                        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)  # fails if the program has the lock while it asks Google
            command = arguments[0]
            if command in self.failing:
                raise NnGdocsError(f"no answer to {command}", exit_code=2)
            if command == "list-changes":
                since = int(arguments[arguments.index("--since") + 1]) if "--since" in arguments else len(self.changes)
                return {"output_state": "ok", "changes": self.changes[since:], "next_token": str(len(self.changes))}
            if command == "list-folder":
                assert {"--drive_values", "--open_to_anyone"} <= set(arguments)
                newest_first = sorted(self.docs, key=lambda doc_id: self.docs[doc_id]["modified"], reverse=True)  # as Drive lists them
                return {"output_state": "ok", "files": [self.list_entry(doc_id) for doc_id in newest_first]}
            if command == "probe-doc":
                doc = self.docs[arguments[1]]
                return {"output_state": "ok", "modified_time": stamp(doc["modified"]), "last_modifying_user": {"permission_id": doc["by"]}}
            assert command == "export", "the program must change nothing in Google"
            return self.export(arguments)

    def list_entry(self, doc_id: str) -> dict[str, Any]:
        doc = self.docs[doc_id]
        values = {
            "owner": doc["owner"],
            "owner_is_chosen": False,
            "last_full_review": doc.get("reviewed") and {"time": doc["reviewed"]},
            "user_approval": None,
            "notified_agent_times": {},
        }
        entry = {
            "id": doc_id,
            "name": doc["title"],
            "mimeType": doc["mime"],
            "folder": doc["folder"],
            "modifiedTime": stamp(doc["named" if doc_id in self.listed_late else "modified"]),
        }
        return entry | {"open_to_anyone": doc["open"], "drive_values": values}

    def export(self, arguments: list[str]) -> dict[str, Any]:
        (doc_id,) = set(arguments) & set(self.docs)
        if doc_id in self.failing:
            raise NnGdocsError("HTTP 429: too many requests", exit_code=2)
        doc, how = self.docs[doc_id], arguments[arguments.index("--pending-suggestions") + 1]
        assert how in ("apply", "exclude")
        text = doc["excluded"] if how == "exclude" and doc["excluded"] is not None else doc["text"]
        answer: dict[str, Any] = {"output_state": "ok", "title": doc["title"], "markdown": text, "applied_suggestion_ids": []}
        if "--tab" in arguments:
            tab_id = arguments[arguments.index("--tab") + 1]
            if tab_id in self.failing:
                raise NnGdocsError("HTTP 429: too many requests", exit_code=2)
            return answer | {"markdown": doc["tabs"][tab_id][how]}
        if doc.get("tabs"):
            answer["skipped_tabs"] = [{"tab_id": tab_id, "title": f"Title of {tab_id}"} for tab_id in doc["tabs"]]
        if self.during_export:
            step, self.during_export = self.during_export, None
            step()
        return answer

    def count(self, command: str) -> int:
        return sum(call[0] == command for call in self.calls)

    # The program

    def run_git(self, arguments: list[str], folder: Path) -> str:
        self.git_calls += 1
        if self.git_calls == self.failing_git_call:
            self.git_failed = True
            if self.killed_by_git_call:
                raise Killed
            raise subprocess.CalledProcessError(128, ["git", *arguments], output="", stderr="fatal: no space left")
        if self.around_git:
            self.around_git()
        question = (folder, tuple(arguments))
        look = folder_look(folder) if arguments[0] == "status" and not self.around_git else None
        if look and self.statuses.get(question, (None, ""))[0] == look:
            return self.statuses[question][1]  # most rounds change nothing, and asking Git again in each takes most of a test's time
        dates = {"GIT_AUTHOR_DATE": self.now.isoformat(), "GIT_COMMITTER_DATE": self.now.isoformat()}  # as if Git had the program's clock
        done = subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *arguments],
            cwd=folder,
            capture_output=True,
            text=True,
            check=True,
            env=os.environ | dates | {"GIT_OPTIONAL_LOCKS": "0"},  # so that a status only reads, and leaves the index as it is
        )
        if look and folder_look(folder) == look:
            self.statuses[question] = (look, done.stdout)
        if self.around_git:
            self.around_git()
        return done.stdout

    def send(self, recipient: str, text: str, can_wait: bool) -> None:
        if self.undelivered:
            self.undelivered -= 1
            raise RuntimeError("not delivered")
        self.messages.append((recipient, text))
        self.can_wait.append(can_wait)

    def run(self, *steps: Step, once: bool = False, interval: int = 20) -> tuple[int, list[dict[str, Any]]]:
        """One round, and then one more after each step. The end is a Ctrl-C."""
        waiting = list(steps)

        def sleep(seconds: float) -> None:
            assert seconds == interval
            if not waiting:
                raise KeyboardInterrupt
            self.now += timedelta(seconds=seconds)
            waiting.pop(0)()

        return self.start(sleep, interval, once)

    def follow(self, events: dict[int, Step], until: int, interval: int = 20) -> tuple[int, list[dict[str, Any]]]:
        """Runs for a time. Each event comes its number of seconds after the start, and until is the end, a Ctrl-C."""
        begin, waiting = self.now, sorted(events.items())
        self.fake_git = True  # there are hundreds of rounds, so run_git answers a repeated status command itself

        def sleep(seconds: float) -> None:
            assert 0 < seconds <= (5 if self.marks.is_dir() else interval)
            self.now += timedelta(seconds=seconds)
            if seconds == 2 and self.before_second_look:
                step, self.before_second_look = self.before_second_look, None
                step()
            passed = (self.now - begin).total_seconds()
            while waiting and waiting[0][0] <= passed:
                waiting.pop(0)[1]()
            if passed >= until:
                raise KeyboardInterrupt

        return self.start(sleep, interval, once=False)

    def start(self, sleep: Callable[[float], None], interval: int, once: bool) -> tuple[int, list[dict[str, Any]]]:
        paths = {
            "--pages_folder": self.folder,
            "--closed_folder": self.closed,
            "--state": self.state,
            "--log": self.log,
            "--marks_folder": self.marks,
            "--people_config": self.people,
            "--pages_with_file_as_home": self.home_files,
            "--moved_pages_list": self.moved,
        }
        arguments = [part for name, path in paths.items() for part in (name, str(path))]
        code = run_pages_folder_update_cli(
            [*arguments, "--interval_s", str(interval), *(["--once"] if once else [])],
            run_gdocs=self.run_gdocs,
            **({"run_git": self.run_git} if self.fake_git else {}),
            now=lambda: self.now,
            sleep=sleep,
            send_message=self.send,
            find_owner_recipient={
                "a_manager": "a_manager",
                "nn-leader": "agent_systems_manager",
                "gone_manager": "pinfo_manager",
                "a_test_manager": "a_test_manager",
                "": "pinfo_manager",
            }.__getitem__,
            tell_alive=lambda: None,
            lock_wait_s=self.lock_wait_s,
            loaded_code=NotNewCode(),
            replace=lambda *_: pytest.fail("no new code is ready"),
        )
        self.errors = self.capsys.readouterr()
        outputs = [json.loads(line) for line in self.errors.out.splitlines()]
        assert all(output["changed"] == bool(output["written"] or output["removed"] or output["restored"]) for output in outputs if "written" in output)
        return code, outputs

    def later(self, **time: float) -> None:
        self.now += timedelta(**time)

    def files(self) -> set[str]:
        """The pages' files, those in the closed folder with closed/ in front."""
        found = {path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*") if path.is_file()}
        found |= {f"closed/{path.relative_to(self.closed).as_posix()}" for path in self.closed.rglob("*") if path.is_file()}
        return {name for name in found if ".git" not in Path(name).parts}

    def read(self, name: str) -> str:
        return (self.folder / name).read_text(encoding="utf-8")

    def versions(self, name: str, folder: Path | None = None) -> list[str]:
        """Every text that the file had in a commit, the newest first."""
        place = folder or self.folder
        commits = git(place, "log", "--format=%H", "--", name).split()
        shown = [subprocess.run(["git", "-C", str(place), "show", f"{commit}:{name}"], capture_output=True, text=True, check=False) for commit in commits]
        return [done.stdout for done in shown if done.returncode == 0]


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def folder_look(folder: Path) -> list[tuple[str, int, int, int, int, int]]:
    """Everything on disk that a status of Git depends on: each file of the folder, and Git's index, branches and settings. Folders don't count, because a status changes the time of .git itself."""
    look, places = [], [str(folder)]
    while places:
        for entry in os.scandir(places.pop()):
            if entry.name in ("objects", "logs", "hooks", "nn_pages_lock"):
                continue  # Git's status reads none of these, and each round touches the lock of 14.3
            if entry.is_dir(follow_symlinks=False):
                places.append(entry.path)
            else:
                found = entry.stat(follow_symlinks=False)
                look.append((entry.path, found.st_ino, found.st_mode, found.st_size, found.st_mtime_ns, found.st_ctime_ns))
    return sorted(look)


def git(folder: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def pages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Pages:
    return Pages(tmp_path, capsys)


def nothing() -> None:
    """A step in which nothing changes."""


def test_one_run_writes_every_page_and_shows_closed_pages_only_in_the_closed_folder(pages: Pages) -> None:
    pages.put("A", "tools__AA", "The tools.\n")
    pages.put("B", "Ned's a/b page", "Deep down.\n", folder="tools/deep")
    pages.put("PLAN", "tools__test_plan", "Secret plan.\n", folder="tools")
    pages.put("RISKY", "tools_risky_cases__list", "Secret cases.\n", folder="tools")
    left_out = [
        {"mime": "application/vnd.google-apps.spreadsheet"},
        {"folder": "archived"},
        {"folder": "temp/deep"},
        {"title": "NN Test — page"},
        {"title": "trial_page"},
    ]
    for number, fields in enumerate(left_out):
        pages.put(f"OUT_{number}", **{"title": f"out_{number}", "text": "Left out.\n", **fields})
    code, (output,) = pages.run(once=True)
    closed = {"closed/test_plans/tools__test_plan.md", "closed/risky_cases/tools_risky_cases__list.md"}
    assert (code, output["output_state"], output["removed"], output["reasons"]) == (0, "up_to_date", [], [])
    assert sorted(output["written"]) == sorted(["tools__AA", "Ned's a/b page", "tools__test_plan", "tools_risky_cases__list"])
    assert pages.files() == {"tools__AA.md", "Ned's a_b page.md"} | closed
    text = pages.read("tools__AA.md").split("\n", 1)[1]
    first = pages.read("Ned's a_b page.md").splitlines()[0]
    assert first.startswith("(") and first.endswith(")")
    assert shlex.split(first.split("nn-gdocs doc_change_list_apply ")[1].split(" --changes ")[0]) == ["Ned's a/b page"]
    assert text.strip() == "The tools."
    history = git(pages.folder, "log", "--all", "--patch", "--format=%B")
    assert "Deep down." in history and "Secret" not in history
    assert "Secret plan." in (pages.closed / "test_plans/tools__test_plan.md").read_text()
    assert stat.S_IMODE((pages.folder / "tools__AA.md").stat().st_mode) == 0o444
    assert "Deep down." in pages.versions("Ned's a_b page.md")[0]
    entries = [json.loads(line) for line in pages.log.read_text().splitlines()]
    assert sorted(entry["title"] for entry in entries) == sorted(output["written"])
    assert {datetime.fromisoformat(entry["changed_at"]) for entry in entries} == {START}


LINKED = f"See {link('B', 'b__AA')}, {link('B', 'the b page')}, {link('GONE', 'x')} and [NN](https://example.com/a_b)."
SHOWN = f"See [[b__AA]], the b page ([[b__AA]]), {link('GONE', 'x')} and [NN](https://example.com/a_b)."
PLACE = "https://docs.google.com/document/d/B/edit?tab=t.0#heading=h.1"
TEXTS = {
    "links to a place in a page": (f"[b__AA]({PLACE}) [part](https://www.google.com/url?q={quote(PLACE, safe='')}&sa=D)", "[[b__AA]] part ([[b__AA]])"),
    "links": (LINKED, SHOWN),
    "escapes": (r"a\_b \~ \` \* `c\_d` e\_f", r"a_b ~ ` * `c\_d` e_f"),
    "a command": (r"read DOC_ID \> FILE \< \[x\] a \| b \\\* \\n `\>`", r"read DOC_ID > FILE < [x] a | b \* \n `\>`"),
    "a table": ("| a | b |\n| --- | --- |\n| `x\\_y` \\| z | \\> |", "| a | b |\n| --- | --- |\n| `x\\_y` \\| z | > |"),
    "code that holds single backticks": (r"``find `pwd` -exec wc {} \;`` \> FILE", r"``find `pwd` -exec wc {} \;`` > FILE"),
    "a fence as an example": (
        "```` ```json ```` opens.\n\njq . \\> FILE\n\n```` ```sh\\_ ```` too \\>",
        "```` ```json ```` opens.\n\njq . > FILE\n\n```` ```sh\\_ ```` too >",
    ),
    "a backslash before code": (r"echo \\`\|`, cat x \| wc in `a\_b`", r"echo \`\|`, cat x | wc in `a\_b`"),
    "an address": (r"[a\_b](https://example.com/s?q=/\.py$/) \> FILE", r"[a_b](https://example.com/s?q=/\.py$/) > FILE"),
    "a link typed as plain text": (r"\[guide\](user\_guide.md) [a](https://example.com/b\_c) \>", r"[guide](user_guide.md) [a](https://example.com/b\_c) >"),
    "a code block": ("x\\_y\n\n```\na\\_b\n```\n\nz\\_z", "x_y\n\n```\na\\_b\n```\n\nz_z"),
}


@pytest.mark.parametrize("exported, shown", TEXTS.values(), ids=TEXTS.keys())
def test_links_to_pages_and_names_can_be_searched_as_agents_write_them(pages: Pages, exported: str, shown: str) -> None:
    pages.put("A", "a__AA", exported + "\n")
    pages.put("B", "b__AA", "B.\n")
    pages.run(once=True)
    assert pages.read("a__AA.md").split("\n", 1)[1].strip() == shown


def test_the_owner_in_drive_stands_in_the_header(pages: Pages) -> None:
    pages.put("A", "a__AA", "Owner: old_manager\n\n#live\n\n---\n\nText.\n", owner="new_manager")
    pages.run(once=True)
    assert "Owner: new_manager" in pages.read("a__AA.md").splitlines()
    assert "old_manager" not in pages.read("a__AA.md")


@pytest.mark.parametrize("is_open, shown", [(False, "Accepted."), (True, "Without."), (None, "Without.")])
def test_a_strangers_suggestion_never_stands_in_a_file(pages: Pages, is_open: bool | None, shown: str) -> None:
    pages.put("A", "a__AA", "Accepted.\n", excluded="Without.\n", open=is_open)
    pages.run(once=True)
    assert pages.read("a__AA.md").split("\n", 1)[1].strip() == shown


def test_a_doc_that_is_opened_to_anyone_loses_its_suggestions_within_an_hour(pages: Pages) -> None:
    pages.put("A", "a__AA", "Accepted.\n", excluded="Without.\n")
    pages.run(lambda: pages.put("A", named=False, open=True), lambda: pages.later(hours=1))
    assert pages.read("a__AA.md").split("\n", 1)[1].strip() == "Without."


CHANGES: dict[str, tuple[Callable[[Pages], object], set[str]]] = {
    "a new page": (lambda p: p.put("C", "c__AA", "C.\n"), {"a__AA.md", "b__AA.md", "c__AA.md"}),
    "a new title": (lambda p: p.put("B", "b2__AA"), {"a__AA.md", "b2__AA.md"}),
    "a title that differs in capitals": (lambda p: p.put("B", "B__AA"), {"a__AA.md", "B__AA.md"}),
    "a page becomes a test plan": (lambda p: p.put("B", "b__test_plan"), {"a__AA.md", "closed/test_plans/b__test_plan.md"}),
    "a page moved to archived, without another change": (lambda p: p.put("B", folder="archived"), {"a__AA.md"}),
    "a page moved out of the NN folder": (lambda p: (p.name_change("B"), p.docs.pop("B")), {"a__AA.md"}),
    "a page in the trash": (lambda p: p.trash("B"), {"a__AA.md"}),
    "a page that is gone": (lambda p: p.remove("B"), {"a__AA.md"}),
}


@pytest.mark.parametrize("change, files", CHANGES.values(), ids=CHANGES.keys())
def test_the_folder_follows_drive_in_the_next_round_or_after_5_minutes_for_a_move(pages: Pages, change: Callable[[Pages], object], files: set[str]) -> None:
    pages.put("A", "a__AA", "A.\n")
    pages.put("B", "b__AA", "B.\n")
    only_moved = change in (CHANGES["a page moved to archived, without another change"][0], CHANGES["a page moved out of the NN folder"][0])
    code, _ = pages.run(lambda: change(pages), *([lambda: pages.later(minutes=5)] if only_moved else []))
    assert (code, pages.files()) == (0, files)
    assert git(pages.folder, "status", "--porcelain") == ""


def test_a_link_follows_the_page_that_it_leads_to(pages: Pages) -> None:
    pages.put("A", "a__AA", link("B", "b__AA") + "\n")
    shown = []

    def look_and(change: Step) -> Step:
        def step() -> None:
            shown.append(pages.read("a__AA.md").split("\n", 1)[1].strip())
            change()

        return step

    pages.run(
        look_and(lambda: pages.put("B", "b__AA", "B.\n")),
        look_and(lambda: pages.put("B", "new__AA")),
        look_and(lambda: pages.trash("B")),
        look_and(nothing),
    )
    assert shown == [link("B", "b__AA"), "[[b__AA]]", "b__AA ([[new__AA]])", link("B", "b__AA")]


def test_a_test_plan_that_becomes_a_page_leaves_the_closed_folder(pages: Pages) -> None:
    pages.put("B", "b__test_plan", "B.\n")
    pages.run(lambda: pages.put("B", "b__AA"))
    assert pages.files() == {"b__AA.md"}


def test_a_changed_page_is_written_in_the_next_round_and_its_older_text_can_be_read_again(pages: Pages) -> None:
    pages.put("A", "a__AA", "Old.\n")
    pages.put("B", "b__AA", "B.\n")
    readers = []

    def change() -> None:
        readers.append((pages.folder / "a__AA.md").open(encoding="utf-8"))
        pages.put("A", text="New.\n")

    code, outputs = pages.run(change, nothing)
    assert code == 0
    assert [output["written"] for output in outputs[1:]] == [["a__AA"]]  # a round that wrote nothing prints nothing
    assert "New." in pages.read("a__AA.md") and pages.count("export") == 3
    assert "Old." in pages.versions("a__AA.md")[1]
    with readers[0] as reader:
        assert "Old." in reader.read()  # an agent that was reading still has the whole old page


def test_a_page_that_changes_again_during_its_export_is_written_again(pages: Pages) -> None:
    pages.put("A", "a__AA", "First.\n")

    def change() -> None:
        pages.put("A", text="Second.\n")
        pages.during_export = change_again

    def change_again() -> None:
        pages.later(seconds=2)
        pages.put("A", text="Third.\n")

    pages.run(change, nothing)
    assert "Third." in pages.read("a__AA.md")


@pytest.mark.parametrize("restarted", [False, True])
def test_what_the_list_of_changes_misses_is_found_within_an_hour_and_at_each_start(pages: Pages, restarted: bool) -> None:
    pages.put("A", "a__AA", "Old.\n")

    def change_unnamed() -> None:
        pages.put("A", text="New.\n", named=False)
        pages.put("B", "b__AA", "B.\n", named=False)

    if restarted:
        pages.run(change_unnamed)
        assert "Old." in pages.read("a__AA.md")  # so only the start that follows can find the change
        pages.run()
    else:
        pages.run(change_unnamed, lambda: pages.later(hours=1))
    assert "New." in pages.read("a__AA.md") and "b__AA.md" in pages.files()


def test_a_failed_export_keeps_the_old_file_and_is_tried_again(pages: Pages) -> None:
    pages.put("A", "a__AA", "Old A.\n")
    pages.put("B", "b__AA", "Old B.\n")
    seen = []

    def change() -> None:
        pages.failing = {"A"}
        pages.put("A", text="New A.\n")
        pages.put("B", text="New B.\n")

    def google_works_again() -> None:
        seen.append((pages.read("a__AA.md"), pages.read("b__AA.md")))
        pages.failing = set()
        pages.later(minutes=1)

    code, outputs = pages.run(change, google_works_again)
    assert "Old A." in seen[0][0] and "New B." in seen[0][1]
    assert outputs[1]["output_state"] == "incomplete" and outputs[1]["reasons"] and outputs[1]["written"] == ["b__AA"]
    assert code == 0 and "New A." in pages.read("a__AA.md")


def test_a_page_with_a_new_title_keeps_its_old_file_until_the_new_one_is_written(pages: Pages) -> None:
    pages.put("A", "a__AA", "Text.\n")
    seen = []

    def rename() -> None:
        pages.failing = {"A"}
        pages.put("A", "new__AA")

    def google_works_again() -> None:
        seen.append(pages.files())
        pages.failing = set()
        pages.later(minutes=1)

    pages.run(rename, google_works_again)
    assert (seen, pages.files()) == ([{"a__AA.md"}], {"new__AA.md"})


def test_a_failed_export_of_one_page_keeps_no_other_old_file(pages: Pages) -> None:
    pages.put("A", "a__AA", "Test cases.\n")
    pages.put("B", "b__AA", "B.\n")
    pages.run(once=True)
    pages.put("A", "a__test_plan")
    pages.trash("B")
    pages.put("C", "c__AA", "C.\n")
    pages.failing = {"C"}
    pages.run(once=True)
    assert pages.files() == {"closed/test_plans/a__test_plan.md"}


@pytest.mark.parametrize("command", ["list-changes", "list-folder"])
def test_no_change_is_lost_and_no_file_goes_when_google_gives_no_list(pages: Pages, command: str) -> None:
    pages.put("A", "a__AA", "Old.\n")
    files = []

    def fail() -> None:
        pages.failing = {command}
        pages.put("A", text="New.\n")
        pages.put("B", "b__AA", "B.\n")

    def work_again() -> None:
        files.append(pages.files())
        pages.failing = set()

    code, outputs = pages.run(fail, work_again)
    assert code == 0 and "a__AA.md" in files[0] and outputs[1]["output_state"] == "incomplete"
    assert "New." in pages.read("a__AA.md") and pages.files() == {"a__AA.md", "b__AA.md"}


@pytest.mark.parametrize("is_open, how", [(False, "apply"), (True, "exclude")])
def test_a_file_has_every_tab_of_its_doc_or_stays_as_it_was(pages: Pages, is_open: bool, how: str) -> None:
    def tabs(words: str) -> dict[str, dict[str, str]]:
        return {tab: {"apply": f"{words} {tab}, apply.\n", "exclude": f"{words} {tab}, exclude.\n"} for tab in ("t.2", "t.3")}

    pages.put("A", "a__AA", "Old first tab.\n", tabs=tabs("Old"), open=is_open)
    seen = []

    def change() -> None:
        pages.put("A", text="New first tab.\n", tabs=tabs("New"))
        pages.failing = {"t.3"}

    def google_works_again() -> None:
        seen.append(pages.read("a__AA.md"))
        pages.failing = set()
        pages.later(minutes=1)

    pages.run(change, google_works_again)
    for words, text in (("Old", seen[0]), ("New", pages.read("a__AA.md"))):
        lines = [line for line in text.splitlines()[1:] if line.strip() and "Title of" not in line]
        assert lines == [f"{words} first tab.", f"{words} t.2, {how}.", f"{words} t.3, {how}."]


@pytest.mark.parametrize("failing, expected", [("A", (1, "incomplete")), ("list-changes", (2, "error")), ("list-folder", (2, "error")), ("git", (2, "error"))])
def test_once_says_in_its_exit_code_what_went_wrong(pages: Pages, failing: str, expected: tuple[int, str]) -> None:
    pages.put("A", "a__AA", "A.\n")
    pages.failing = {failing}
    pages.fake_git, pages.failing_git_call = failing == "git", 1
    code, (output,) = pages.run(once=True)
    assert (code, output["output_state"]) == expected
    assert output["reasons"] and {"written", "removed", "restored"} <= output.keys()


def edit(pages: Pages, words: str) -> None:
    path = pages.folder / "a__AA.md"
    path.unlink()
    path.write_text(words)


def undone(pages: Pages, name: str = "a__AA.md") -> dict[str, str]:
    """The file's text in the commit that each undone/COMMIT branch stands for, by commit."""
    commits = git(pages.folder, "for-each-ref", "--format=%(objectname)", "refs/heads/undone").split()
    texts = {
        commit: subprocess.run(["git", "-C", str(pages.folder), "show", f"{commit}:{name}"], capture_output=True, text=True, check=False) for commit in commits
    }
    return {commit: done.stdout for commit, done in texts.items() if done.returncode == 0}


def test_an_agents_edits_are_undone_and_kept_in_git_and_docs_manager_hears_of_each(pages: Pages) -> None:
    for name in ("a", "b"):
        pages.put(name.upper(), f"{name}__AA", f"Text of {name}.\n")

    def meddle() -> None:
        edit(pages, "An agent's work.\n")
        (pages.folder / "b__AA.md").unlink()
        (pages.folder / "mine.md").write_text("An agent's own file.\n")
        (pages.folder / ".DS_Store").write_text("A Mac's file, which doesn't count.\n")

    def meddle_again() -> None:
        assert pages.files() == {"a__AA.md", "b__AA.md", ".DS_Store"} and len(pages.messages) == 1
        edit(pages, "More work.\n")

    _, outputs = pages.run(meddle, meddle_again, nothing)
    edit(pages, "Work while the program was stopped.\n")
    pages.run(once=True)
    assert "Text of a." in pages.read("a__AA.md") and "Text of b." in pages.read("b__AA.md")
    assert len(outputs[1]["restored"]) == 3
    assert {stat.S_IMODE((pages.folder / name).stat().st_mode) for name in ("a__AA.md", "b__AA.md")} == {0o444}
    kept = undone(pages)
    assert "An agent's own file.\n" in undone(pages, "mine.md").values()
    assert [recipient for recipient, _ in pages.messages] == ["docs_manager"] * 3 and pages.can_wait == [True] * 3
    for words, (_, message) in zip(("An agent's work.\n", "More work.\n", "Work while the program was stopped.\n"), pages.messages, strict=True):
        assert any(text == words and commit[:7] in message for commit, text in kept.items())
        assert words not in pages.versions("a__AA.md")  # the older versions of a page are only the program's own
        assert "a__AA.md" in message and "DS_Store" not in message
    assert "b__AA.md" in pages.messages[0][1] and "mine.md" in pages.messages[0][1]


def edit_while_git_fails(pages: Pages, failing_call: int) -> bool:
    """In one round, an agent edits a page and another page changes in Google, and one Git command fails. False if the round has fewer commands."""
    pages.fake_git = True
    pages.put("A", "a__AA", "Text of a.\n")
    pages.put("B", "b__AA", "Old b.\n")
    calls_in_round = 0

    def change() -> None:
        edit(pages, "An agent's work.\n")
        pages.put("B", text="New b.\n")
        pages.git_calls, pages.failing_git_call = 0, failing_call

    def git_works_again() -> None:
        nonlocal calls_in_round
        calls_in_round, pages.failing_git_call = pages.git_calls, 0

    code, outputs = pages.run(change, git_works_again, nothing)
    assert (code, bool(outputs[1]["reasons"])) == (0, pages.git_failed)
    assert "Text of a." in pages.read("a__AA.md") and "New b." in pages.read("b__AA.md")
    assert "An agent's work.\n" in undone(pages).values()
    assert git(pages.folder, "status", "--porcelain") == ""
    assert "New b." in pages.versions("b__AA.md")[0]
    assert pages.messages and all("a__AA.md" in message and "b__AA.md" not in message for _, message in pages.messages)
    return calls_in_round >= failing_call


def test_when_a_git_command_fails_an_edit_is_still_kept_and_the_programs_own_page_is_no_edit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    failing_call = 1
    while edit_while_git_fails(Pages(tmp_path / str(failing_call), capsys), failing_call):
        failing_call += 1
        assert failing_call < 60, "the program calls Git without end"
    assert failing_call > 1


def kill_while_a_page_is_written(pages: Pages, failing_call: int, page_change_between: bool) -> tuple[bool, bool]:
    """Kills the program at one Git command of a round that writes a page, and starts it again. Returns whether it was killed, and whether the page was then written but in no commit."""
    move_home_to_file(pages)
    pages.fake_git = pages.killed_by_git_call = True

    def change() -> None:
        pages.put("B", text="New b.\n")
        pages.git_calls, pages.failing_git_call = 0, failing_call

    try:
        pages.run(change)
    except Killed:
        pass
    pages.failing_git_call = 0
    uncommitted = "New b." in pages.read("b__AA.md") and "New b." not in pages.versions("b__AA.md")[0]
    if page_change_between:
        assert change_page(pages, "Words between.") == 0
        assert git(pages.folder, "show", "--format=", "--name-only", "HEAD").split() == ["a__AA.md"]
        pages.capsys.readouterr()
    code, _ = pages.run(nothing)
    assert ("Words between." in pages.read("a__AA.md")) == page_change_between
    assert code == 0 and "New b." in pages.read("b__AA.md") and "New b." in pages.versions("b__AA.md")[0]
    assert pages.messages == [] and undone(pages, "b__AA.md") == {}
    assert git(pages.folder, "status", "--porcelain") == ""
    return pages.git_failed, uncommitted


@pytest.mark.parametrize("page_change_between", [False, True])
def test_a_page_written_just_before_the_program_was_killed_stays_and_is_no_edit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], page_change_between: bool
) -> None:
    results: list[tuple[bool, bool]] = []
    while not results or results[-1][0]:
        results.append(kill_while_a_page_is_written(Pages(tmp_path / str(len(results)), capsys), len(results) + 1, page_change_between))
        assert len(results) < 60, "the program calls Git without end"
    assert any(uncommitted for _, uncommitted in results)


@pytest.mark.parametrize("undelivered, expected", [(0, [0, 0, 1, 1, 1]), (1, [0, 0, 0, 0, 1])])
def test_docs_manager_hears_once_a_day_when_nothing_works_for_15_minutes(pages: Pages, undelivered: int, expected: list[int]) -> None:
    """A message that isn't delivered is sent again after an hour, and not by the round half an hour later."""
    pages.put("A", "a__AA", "A.\n")
    pages.undelivered = undelivered
    sent = []

    def fail() -> None:
        pages.failing = {"list-changes", "list-folder"}

    def wait(minutes: float) -> Step:
        def step() -> None:
            sent.append(len(pages.messages))
            pages.later(minutes=minutes)

        return step

    pages.run(fail, wait(13), wait(3), wait(30), wait(31), wait(0))
    assert sent == expected
    ((recipient, message),) = pages.messages
    assert recipient == "docs_manager" and "no answer to list-" in message and pages.can_wait == [False]


def test_the_message_has_the_error_of_a_page_that_its_round_did_not_try(pages: Pages) -> None:
    pages.put("A", "a__AA", "Old.\n")
    seen = []

    def fail() -> None:
        pages.failing = {"A"}
        pages.put("A", text="New.\n")

    def note() -> None:
        seen.append((pages.count("export"), len(pages.messages)))

    def wait() -> None:
        pages.later(minutes=14)

    # The third round tries the page after 14 minutes and 20 seconds. The next two, 20 seconds apart, don't, and the second of them is past the 15 minutes.
    _, outputs = pages.run(fail, wait, note, note, note)
    assert seen == [(3, 0), (3, 0), (3, 1)]
    assert "HTTP 429" in pages.messages[0][1]
    assert len(outputs) == 6 and all("HTTP 429" in " ".join(output["reasons"]) for output in outputs[1:])


@pytest.mark.parametrize(
    "title, other, file, first_changes_last, other_had_file",
    [("Page", "page", "Page.md", False, False), ("a/b", "a_b", "a_b.md", True, False), ("Page", "page", "Page.md", False, True)],
)
def test_of_two_docs_with_one_file_name_the_first_keeps_its_file(
    pages: Pages, title: str, other: str, file: str, first_changes_last: bool, other_had_file: bool
) -> None:
    pages.put("Z", title, "The first.\n")
    if other_had_file:
        pages.put("OTHER_ID", "Old title", "The second.\n")

    def take_the_name() -> None:
        # In the case in which the first doc doesn't change, the newcomer now comes first in Drive's list.
        pages.put("OTHER_ID", other, "The second.\n")
        if first_changes_last:
            pages.later(seconds=2)
            pages.put("Z", text="The first, changed.\n")

    _, outputs = pages.run(take_the_name, lambda: pages.later(minutes=16))
    assert pages.files() == {file} and "The first" in pages.read(file)
    assert len(outputs) == 3 and all("OTHER_ID" in " ".join(output["reasons"]) and other in " ".join(output["reasons"]) for output in outputs[1:])
    assert pages.run(once=True)[0] == 1
    assert pages.messages == []  # a title that is taken is no failure to report after 15 minutes


def test_a_second_program_does_nothing(pages: Pages) -> None:
    pages.put("A", "a__AA", "A.\n")
    second = []

    def start_another() -> None:
        calls = len(pages.calls)
        code, outputs = pages.run(once=True)
        second.append((code, outputs[-1]["output_state"], len(pages.calls) - calls))

    assert pages.run(start_another)[0] == 0
    assert second == [(2, "error", 0)]


def test_a_damaged_state_file_counts_as_none(pages: Pages) -> None:
    pages.put("A", "a__AA", "A.\n")
    pages.run(once=True)
    pages.state.write_text("{not JSON")
    pages.put("A", text="New.\n")
    code, (output,) = pages.run(once=True)
    assert (code, output["written"], bool(pages.errors.err.strip())) == (0, ["a__AA"], True)
    assert "New." in pages.read("a__AA.md")


def test_a_marked_page_is_written_within_seconds_though_google_reports_nothing(pages: Pages) -> None:
    pages.put("A", "a__AA", "Old.\n")
    pages.mark("A")
    seen = []

    def write(text: str) -> Step:
        def step() -> None:
            seen.append(pages.read("a__AA.md").split("\n", 1)[1].strip())
            pages.put("A", text=text, named=False)
            pages.mark("A")

        return step

    def write_during_the_export() -> None:
        pages.later(seconds=1)
        write("Fourth.\n")()

    def write_twice() -> None:
        write("Third.\n")()
        pages.during_export = write_during_the_export

    def make() -> None:
        seen.append(pages.read("a__AA.md").split("\n", 1)[1].strip())  # before the look at the whole folder that B's mark brings
        pages.put("B", "b__AA", "B.\n", named=False)
        pages.mark("B")

    pages.follow({30: write("Second.\n"), 45: write_twice, 60: make}, until=70)
    assert seen == ["Old.", "Second.", "Second.", "Fourth."]
    assert "b__AA.md" in pages.files()


def test_a_mark_of_an_unknown_doc_brings_no_flood_of_questions_while_google_fails(pages: Pages) -> None:
    pages.put("A", "a__AA", "A.\n")
    pages.mark("A")
    asked = []

    def count_questions() -> None:
        asked.append(pages.count("list-changes") + pages.count("list-folder"))

    def make_while_google_fails() -> None:
        count_questions()
        pages.failing = {"list-changes", "list-folder"}
        pages.put("B", "b__AA", "B.\n", named=False)
        pages.mark("B")

    def recover() -> None:
        count_questions()
        pages.failing = set()

    # Google is asked every 100 seconds, so between these two events only the mark brings a question.
    pages.follow({110: make_while_google_fails, 190: recover}, until=500, interval=100)
    assert 1 <= asked[1] - asked[0] <= 2 and "b__AA.md" in pages.files()


PAGE = "# A page\n\n## Rules\n\nWrite short words.\n\nTest each rule.\n\n## Tools\n\nUse a hammer.\n\n## People\n\nAsk Ann.\n"


def page(pages: Pages, title: str = "a__AA", owner: str | None = "a_manager") -> None:
    pages.put("A", title, PAGE, owner=owner)
    pages.mark("A")


def change(pages: Pages, old: str, new: str, by: str | None = USER, *, marked: bool = False) -> Step:
    """Someone changes words of the page, and Google reports it at once."""

    def step() -> None:
        assert old in pages.docs["A"]["text"]
        pages.put("A", text=pages.docs["A"]["text"].replace(old, new), by=by)
        if marked:
            pages.mark("A")

    return step


def shown_versions(message: str) -> str:
    """What the owner sees who runs the message's Git command, with the marks of a word diff taken out."""
    (command,) = [line[line.index("git -C") :].strip().strip("`") for line in message.splitlines() if "git -C" in line]
    shown = subprocess.run(["bash", "-c", command], capture_output=True, text=True, check=True).stdout
    return re.sub(r"\[-.*?-\]|\{\+|\+\}", "", shown)


OWNERS = [
    ("a_manager", None, "a_manager"),
    ("gone_manager", None, "pinfo_manager"),
    ("nn-leader", None, "agent_systems_manager"),
    (None, None, "pinfo_manager"),
    (None, "a_manager", "pinfo_manager"),  # the header can hold an owner that is only suggested
]


@pytest.mark.parametrize("in_drive, in_header, told", OWNERS)
def test_the_owner_hears_once_what_the_user_typed_with_a_warning_of_an_agents_words(
    pages: Pages, in_drive: str | None, in_header: str | None, told: str
) -> None:
    page(pages, owner=in_drive)
    if in_header:
        pages.put("A", text=f"Owner: {in_header}\n\n#live\n\n---\n\n{PAGE}")
    sent_before_the_end = []
    events = {
        30: change(pages, "short words", "plain words"),
        60: change(pages, "a hammer", "a saw", AGENT, marked=True),
        130: change(pages, "each rule", "every rule"),
        240: lambda: sent_before_the_end.extend(pages.messages),
    }
    pages.follow(events, until=400)
    assert sent_before_the_end == []
    ((recipient, message),) = pages.messages
    assert (recipient, pages.can_wait) == (told, [False])
    assert "[a__AA](https://docs.google.com/document/d/A" in message and "Rules" in message
    assert all(words in message for words in ("Write short words.", "Write plain words.", "Test each rule.", "Test every rule."))
    assert "a hammer" in message and "a saw" in message and "can be an agent's" in message
    assert f"Owner: {in_drive or 'none'}" in message and ("pass it on" in message) == (in_drive not in (None, told))
    assert ADVICE and " ".join(message.split()).endswith(ADVICE)


def test_an_owner_named_just_before_the_message_goes_out_gets_it(pages: Pages) -> None:
    page(pages)
    pages.follow({30: change(pages, "short words", "plain words"), 90: lambda: pages.put("A", named=False, owner="a_test_manager")}, until=400)
    ((recipient, message),) = pages.messages
    assert recipient == "a_test_manager" and "Owner: a_test_manager" in message and "Write plain words." in message


@pytest.mark.parametrize("old, new, marked", [("plain words", "plain, short words", True), ("Ask Ann", "Ask Bob", False)], ids=["the same line", "no mark"])
def test_the_message_says_when_some_words_can_be_an_agents(pages: Pages, old: str, new: str, marked: bool) -> None:
    page(pages)
    # In the second case the page's own first mark is less than a minute older than the agent's change, and doesn't cover it.
    pages.follow({30: change(pages, "short words", "plain words"), 50: change(pages, old, new, AGENT, marked=marked)}, until=400)
    ((_, message),) = pages.messages
    assert "can be an agent's" in message


def test_an_agents_words_from_before_the_users_newer_ones_bring_the_warning_too(pages: Pages) -> None:
    page(pages)
    events = {30: change(pages, "short words", "plain words"), 300: change(pages, "Ann", "Bob", AGENT), 330: change(pages, "each rule", "every rule")}
    pages.follow(events, until=600)
    first, second = [message for _, message in pages.messages]
    assert "can be an agent's" not in first
    assert "every rule" in second and "can be an agent's" in second


@pytest.mark.parametrize("by, told", [(USER, 1), (AGENT, 0)], ids=["user", "agent"])
def test_a_change_that_a_look_at_the_whole_folder_finds_first_counts_as_its_authors(pages: Pages, by: str, told: int) -> None:
    page(pages)

    def type_unreported() -> None:
        pages.put("A", text=PAGE.replace("short words", "plain words"), by=by, named=False)
        pages.put("B", "b__AA", "B.\n", named=False)
        pages.mark("B")  # the mark of an unknown doc makes the program look at the whole folder

    pages.follow({90: type_unreported}, until=400)
    assert "plain words" in pages.read("a__AA.md") and "b__AA.md" in pages.files()
    assert [recipient for recipient, _ in pages.messages] == ["a_manager"] * told
    assert all("Write plain words." in message for _, message in pages.messages)


@pytest.mark.parametrize(
    "reported, new_title_of",
    [(True, None), (False, None), (True, "A"), (True, "LINKED")],
    ids=["Google reports it", "the next look finds it", "with a new title", "with a new title of a linked page"],
)
def test_a_change_whose_author_is_not_known_at_first_is_told_once_the_author_is(pages: Pages, reported: bool, new_title_of: str | None) -> None:
    pages.put("LINKED", "linked__AA", "Linked.\n")
    page(pages)
    pages.put("A", text=f"{PAGE}\nSee {link('LINKED', 'the page')}.\n")
    file = "new__AA.md" if new_title_of == "A" else "a__AA.md"
    pages.failing = {"probe-doc"}
    seen = []

    def type_unreported() -> None:
        text = pages.docs["A"]["text"].replace("short words", "plain words")
        pages.put("A", "new__AA" if new_title_of == "A" else None, text, by=USER, named=False)
        if new_title_of == "LINKED":
            pages.put("LINKED", "new__AA")
        pages.put("B", "b__AA", "B.\n", named=False)
        pages.mark("B")  # the mark of an unknown doc makes the program look at the whole folder

    def end_the_wait() -> None:
        seen.append((pages.count("probe-doc") > 0, "b__AA.md" in pages.files(), "short words" in pages.read("a__AA.md")))
        if reported:
            pages.name_change("A")
        else:
            pages.failing = set()

    _, outputs = pages.follow(
        {90: type_unreported, 200: end_the_wait, 260: lambda: seen.append((pages.folder / file).exists() and "plain words" in pages.read(file))}, until=700
    )
    assert seen == [(True, True, True), reported]
    waiting = [output["output_state"] for output in outputs if "a__AA" in " ".join(output["reasons"])]
    assert len(waiting) >= 4 and set(waiting) == {"incomplete"} and outputs[-1]["reasons"] == []  # Google is asked every 20 seconds
    ((recipient, message),) = pages.messages
    assert recipient == "a_manager" and "Write plain words." in message and "plain words" in pages.read(file)
    assert ("a__AA.md" in pages.files()) == (new_title_of != "A")
    assert ("[[new__AA]]" in pages.read(file)) == (new_title_of == "LINKED")


def test_words_that_come_with_a_new_title_are_told_without_the_files_first_line(pages: Pages) -> None:
    page(pages)
    text = PAGE.replace("short words", "plain words")
    pages.follow({30: lambda: pages.put("A", "new__AA", text, by=USER)}, until=400)
    notices = [version.splitlines()[0] for name in ("a__AA.md", "new__AA.md") for version in pages.versions(name)]
    ((_, message),) = pages.messages
    assert len(set(notices)) == 2 and "Write plain words." in message
    assert not any(notice in message for notice in notices)


@pytest.mark.parametrize("owner, told", [("a_manager", []), (None, []), ("a_test_manager", ["a_test_manager"])])
def test_what_the_user_typed_in_a_test_plan_is_told_only_to_an_agent_that_may_read_it(pages: Pages, owner: str | None, told: list[str]) -> None:
    page(pages, "a__test_plan", owner)
    pages.fake_git = True
    pages.follow({}, until=60)
    pages.later(hours=2)  # after this start, the program doesn't know when it read the page
    pages.follow({30: change(pages, "short words", "plain words"), 60: change(pages, "a hammer", "a saw", AGENT, marked=True)}, until=400)
    assert [recipient for recipient, _ in pages.messages] == told
    assert "plain words" in (pages.closed / "test_plans/a__test_plan.md").read_text()
    for _, message in pages.messages:
        versions = shown_versions(message)
        assert 0 < versions.index("Write plain words.") < versions.index("Use a saw.")


def test_words_that_the_user_goes_on_typing_are_the_users_before_google_reports_them(pages: Pages) -> None:
    page(pages)

    def type_unreported() -> None:
        pages.put("A", text=pages.docs["A"]["text"].replace("each rule", "every rule"), by=USER, named=False)

    pages.follow({30: change(pages, "short words", "plain words"), 100: type_unreported, 280: lambda: pages.name_change("A")}, until=500)
    ((_, message),) = pages.messages
    assert "Write plain words." in message and "Test every rule." in message


SILENT: dict[str, dict[int, Callable[[Pages], object]]] = {
    "an agent's change with a mark": {30: lambda p: change(p, "short", "plain", AGENT, marked=True)()},
    "an agent's change without a mark": {30: lambda p: change(p, "short", "plain", AGENT)()},
    "a change by nobody known": {30: lambda p: change(p, "short", "plain", None)()},
    "the user puts everything back": {30: lambda p: change(p, "short", "plain")(), 80: lambda p: change(p, "plain", "short")()},
    "the user accepts a suggestion": {30: lambda p: p.put("A", text=PAGE, by=USER)},
    "a doc that is open to anyone": {10: lambda p: p.put("A", open=True), 340: lambda p: p.name_change("A"), 380: lambda p: change(p, "short", "plain")()},
    "a doc that is opened to anyone before the message goes out": {
        30: lambda p: change(p, "short", "plain")(),
        90: lambda p: p.put("A", named=False, open=True),
    },
    "the user gives the page a new title": {30: lambda p: p.put("A", "new__AA", by=USER)},
    "two pages take over each other's title": {
        10: lambda p: p.put("B", "b__AA", "Other words.\n", owner="a_manager"),
        60: lambda p: (p.put("A", "b__AA", by=USER), p.put("B", "a__AA", by=USER)),
    },
    "a new page of the user's": {30: lambda p: p.put("B", "b__AA", "B.\n", by=USER)},
}


@pytest.mark.parametrize("events", SILENT.values(), ids=SILENT.keys())
def test_nobody_is_told_when_no_known_page_has_new_words_of_the_users(pages: Pages, events: dict[int, Callable[[Pages], object]]) -> None:
    page(pages)
    pages.follow({second: lambda step=step: step(pages) for second, step in events.items()}, until=max(events) + 300)
    assert pages.messages == []


def test_an_agents_change_half_an_hour_after_the_users_is_not_the_users(pages: Pages) -> None:
    pages.put("A", "a__AA", PAGE, owner="a_manager")
    pages.follow({30: change(pages, "short words", "plain words"), 2400: change(pages, "Ann", "Bob", AGENT)}, until=3000, interval=60)
    ((_, message),) = pages.messages
    assert "Bob" in pages.read("a__AA.md") and "Bob" not in message


def test_words_of_both_that_a_look_at_the_whole_folder_finds_first_are_told(pages: Pages) -> None:
    page(pages)

    def both_unreported() -> None:
        text = pages.docs["A"]["text"].replace("a hammer", "a saw").replace("short words", "plain words")
        pages.put("A", text=text, by=USER, named=False)
        pages.mark("A")

    def make_another() -> None:
        pages.put("B", "b__AA", "B.\n", named=False)
        pages.mark("B")  # the mark of an unknown doc makes the program look at the whole folder

    # The page is written because of its mark, and the look comes 10 seconds later.
    events = {30: change(pages, "each rule", "every rule"), 90: both_unreported, 100: make_another, 270: lambda: pages.name_change("A")}
    pages.follow(events, until=700)
    (message,) = [message for _, message in pages.messages if "Write plain words." in message]
    assert "can be an agent's" in message


@pytest.mark.parametrize(
    "failing, file_is_gone",
    [({"A"}, False), ({"list-changes", "list-folder"}, False), ({"list-changes", "list-folder"}, True)],
    ids=["the export", "the question to Google", "the question to Google, without a file"],
)
def test_the_owner_is_not_told_while_something_fails_but_afterwards(pages: Pages, failing: set[str], file_is_gone: bool) -> None:
    page(pages)
    sent = []

    def type_while_it_fails() -> None:
        pages.failing = failing
        if file_is_gone:
            (pages.folder / "a__AA.md").unlink()
        pages.put("A", text=pages.docs["A"]["text"].replace("each rule", "every rule"), by=USER, named=False)

    def recover() -> None:
        sent.extend(to_the_owner())
        pages.failing = set()

    def to_the_owner() -> list[str]:
        return [message for recipient, message in pages.messages if recipient == "a_manager"]  # docs_manager hears of a file that is gone

    code, _ = pages.follow({30: change(pages, "short words", "plain words"), 60: type_while_it_fails, 400: recover}, until=800)
    (message,) = to_the_owner()
    assert code == 0 and sent == [] and "Write plain words." in message and "Test every rule." in message


@pytest.mark.parametrize(
    "seconds, user_was_there, reported_late",
    [(0, True, False), (10, True, False), (10, False, True)],
    ids=["at the same time", "10 seconds later", "the user's first words, reported late"],
)
def test_a_version_with_words_of_both_says_that_some_can_be_an_agents(pages: Pages, seconds: int, user_was_there: bool, reported_late: bool) -> None:
    """The user's words come this many seconds after the agent's mark."""
    page(pages)

    def both() -> None:
        text = pages.docs["A"]["text"].replace("a hammer", "a saw").replace("short words", "plain words")
        pages.put("A", text=text, by=USER, named=not reported_late)  # Google names only the last account
        pages.mark("A", seconds_ago=seconds)

    events: dict[int, Step] = {100: both}
    if user_was_there:
        events[30] = change(pages, "each rule", "every rule")
    if reported_late:
        events[250] = lambda: pages.name_change("A")
    pages.follow(events, until=600)
    ((_, message),) = pages.messages
    assert "plain words" in message and "can be an agent's" in message


@pytest.mark.parametrize("first_export_fails", [False, True])
def test_the_users_first_words_are_told_when_only_an_agents_comment_left_a_mark_before_google_reports_them(pages: Pages, first_export_fails: bool) -> None:
    page(pages)

    def type_unreported(old: str, new: str) -> None:
        pages.put("A", text=pages.docs["A"]["text"].replace(old, new), by=USER, named=False)

    def comment() -> None:
        pages.mark("A")
        pages.failing = {"A"} if first_export_fails else set()

    def recover() -> None:
        assert ("plain words" in pages.read("a__AA.md")) != first_export_fails
        pages.failing = set()

    def report_late() -> None:
        assert "plain words" in pages.read("a__AA.md")  # the program has read them because of the mark
        pages.name_change("A")

    events: dict[int, Step] = {
        30: lambda: type_unreported("short words", "plain words"),
        60: comment,
        67: recover,
        180: report_late,
        220: lambda: type_unreported("each rule", "every rule"),  # in the 30 minutes that the report starts
    }
    pages.follow(events, until=600)
    ((recipient, message),) = pages.messages
    assert recipient == "a_manager" and "can be an agent's" in message
    assert "Write short words." in message and "Write plain words." in message and "Test every rule." in message


@pytest.mark.parametrize("marked", [True, False])
def test_the_users_first_words_are_told_when_the_report_of_an_agents_earlier_change_brought_them(pages: Pages, marked: bool) -> None:
    page(pages)
    pages.listed_late = {"A"}
    late_reports = []

    def write() -> None:
        change(pages, "a hammer", "a saw", AGENT, marked=marked)()
        late_reports.append(pages.changes.pop())

    def type_unreported() -> None:
        assert ("a saw" in pages.read("a__AA.md")) == marked
        pages.put("A", text=pages.docs["A"]["text"].replace("short words", "plain words"), by=USER, named=False)

    def report_the_users() -> None:
        assert "plain words" in pages.read("a__AA.md") and pages.messages == []
        pages.name_change("A")

    pages.follow({30: write, 90: type_unreported, 200: lambda: pages.changes.extend(late_reports), 260: report_the_users}, until=600)
    ((recipient, message),) = pages.messages
    assert recipient == "a_manager" and "Write plain words." in message and "can be an agent's" in message


@pytest.mark.parametrize("second_export_fails", [False, True])
def test_an_agents_text_whose_mark_comes_a_moment_later_is_not_the_users(pages: Pages, second_export_fails: bool) -> None:
    page(pages)

    def mark() -> None:
        pages.mark("A")
        pages.failing = {"A"} if second_export_fails else set()

    def write() -> None:
        assert len(pages.messages) == 1
        pages.put("A", text=pages.docs["A"]["text"].replace("a hammer", "a saw"), by=AGENT, named=False)
        pages.before_second_look = mark

    def recover() -> None:
        assert pages.before_second_look is None
        pages.failing = set()

    def type_unreported() -> None:
        assert "a saw" in pages.read("a__AA.md") and len(pages.messages) == 1  # the agent's text alone brought no message
        pages.put("A", text=pages.docs["A"]["text"].replace("Ask Ann", "Ask Bob"), by=USER, named=False)  # the agent's mark doesn't cover this

    pages.follow({30: change(pages, "short words", "plain words"), 300: write, 307: recover, 600: type_unreported}, until=900)
    first, second = [message for _, message in pages.messages]
    assert "plain words" in first and "can be an agent's" not in first
    assert "Ask Bob" in second and "a saw" in second and "can be an agent's" in second and "plain words" not in second


def test_the_users_text_stays_theirs_when_an_agent_writes_a_moment_later(pages: Pages) -> None:
    page(pages)

    def write() -> None:
        pages.put("A", text=pages.docs["A"]["text"].replace("a hammer", "a saw"), by=AGENT, named=False)
        pages.mark("A")

    def type_unreported() -> None:
        assert len(pages.messages) == 1
        pages.put("A", text=pages.docs["A"]["text"].replace("each rule", "every rule"), by=USER, named=False)
        pages.before_second_look = write

    # Google names only the agent, so nothing but the program's own look shows that the user typed again.
    pages.follow({30: change(pages, "short words", "plain words"), 300: type_unreported, 390: lambda: pages.name_change("A")}, until=800)
    assert pages.before_second_look is None and "a saw" in pages.read("a__AA.md")
    _, second = [message for _, message in pages.messages]
    assert "Test every rule." in second and "a saw" in second and "can be an agent's" in second


def test_a_late_report_on_known_words_of_the_users_does_not_make_an_agents_change_theirs(pages: Pages) -> None:
    page(pages)

    def type_unreported() -> None:
        pages.put("A", text=pages.docs["A"]["text"].replace("Ask Ann", "Ask Bob"), by=USER, named=False)

    def report_late_and_write() -> None:
        assert len(pages.messages) == 1
        pages.name_change("A")
        pages.put("A", text=pages.docs["A"]["text"].replace("a hammer", "a saw"), named=False)
        pages.mark("A")

    pages.follow({30: change(pages, "short words", "plain words"), 60: type_unreported, 200: report_late_and_write}, until=500)
    ((_, message),) = pages.messages
    assert "Ask Bob" in message and "a saw" in pages.read("a__AA.md")


def test_the_users_words_just_after_an_agents_are_told_once_though_google_reports_them_late(pages: Pages) -> None:
    page(pages)

    def type_unreported() -> None:
        assert "a saw" in pages.read("a__AA.md")  # the program has read the agent's version by itself
        pages.put("A", text=pages.docs["A"]["text"].replace("each rule", "every rule"), by=USER, named=False)

    def report_late() -> None:
        assert len(pages.messages) == 1
        pages.name_change("A")

    events = {30: change(pages, "short words", "plain words"), 100: change(pages, "a hammer", "a saw", AGENT, marked=True), 110: type_unreported}
    pages.follow(events | {280: report_late}, until=600)
    ((_, message),) = pages.messages
    assert "Write plain words." in message and "Test every rule." in message
    assert "a saw" in message and "can be an agent's" in message


@pytest.mark.parametrize("types_on", [False, True], ids=["Google reports it later", "the user types on"])
def test_the_users_words_in_an_agents_version_are_told_without_those_that_the_owner_knows(pages: Pages, types_on: bool) -> None:
    page(pages)
    pages.fake_git = True

    def both() -> None:
        assert len(pages.messages) == 1
        text = pages.docs["A"]["text"].replace("a hammer", "a saw").replace("each rule", "every rule")
        pages.put("A", text=text, by=USER, named=False)
        pages.mark("A")

    def go_on() -> None:
        assert "every rule" in pages.read("a__AA.md") and len(pages.messages) == 1  # the program took the version for the agent's
        if types_on:
            pages.put("A", text=pages.docs["A"]["text"].replace("Ask Ann", "Ask Bob"), by=USER, named=False)
        else:
            pages.name_change("A")

    pages.follow({30: change(pages, "short words", "plain words"), 300: both, 460: go_on}, until=800)
    first, second = [message for _, message in pages.messages]
    assert "plain words" in first and "every rule" in second and "a saw" in second and "can be an agent's" in second
    assert ("Ask Bob" in second) == types_on
    assert "plain words" not in second and "short words" not in second
    versions = shown_versions(second)
    assert "Test every rule." in versions and "Use a saw." in versions
    assert not types_on or versions.index("Use a saw.") < versions.index("Ask Bob.")


@pytest.mark.parametrize("user_was_there", [True, False])
def test_an_agents_words_are_not_told_when_the_user_only_comments_after_them(pages: Pages, user_was_there: bool) -> None:
    page(pages)

    def comment() -> None:
        assert "a saw" in pages.read("a__AA.md") and len(pages.messages) == user_was_there
        pages.put("A", text=pages.docs["A"]["text"], by=USER, named=False)  # a comment moves Google's time, and changes no text

    events: dict[int, Step] = {300: change(pages, "a hammer", "a saw", AGENT, marked=True), 340: comment, 460: lambda: pages.name_change("A")}
    if user_was_there:
        events[30] = change(pages, "short words", "plain words")
    pages.follow(events, until=800)
    assert len(pages.messages) == user_was_there
    assert all("plain words" in message and "a saw" not in message for _, message in pages.messages)


def test_a_late_report_of_the_users_words_in_an_agents_version_starts_the_quiet_minutes_again(pages: Pages) -> None:
    page(pages)
    sent_too_soon = []

    def both() -> None:
        text = pages.docs["A"]["text"].replace("a hammer", "a saw").replace("each rule", "every rule")
        pages.put("A", text=text, by=USER, named=False)
        pages.mark("A")

    def report_late() -> None:
        assert "every rule" in pages.read("a__AA.md") and pages.messages == []
        pages.name_change("A")

    # Without the late report, the message would go out about 2 minutes after the user's first change.
    events = {30: change(pages, "short words", "plain words"), 100: both, 140: report_late, 255: lambda: sent_too_soon.extend(pages.messages)}
    pages.follow(events, until=600)
    ((_, message),) = pages.messages
    assert sent_too_soon == []
    assert "Write plain words." in message and "Test every rule." in message and "can be an agent's" in message


@pytest.mark.parametrize("agent_writes_since", [False, True])
def test_a_late_report_on_a_version_that_the_message_had_brings_no_second_message(pages: Pages, agent_writes_since: bool) -> None:
    page(pages)
    pages.listed_late = {"A"}
    late_reports = []

    def both() -> None:
        named_before = pages.docs["A"]["named"]
        text = pages.docs["A"]["text"].replace("a hammer", "a saw").replace("each rule", "every rule")
        pages.put("A", text=text, by=USER)
        pages.mark("A")
        late_reports.append(pages.changes.pop())  # Google shows the change neither here nor in the folder's list
        pages.docs["A"]["named"] = named_before

    def write() -> None:
        assert len(pages.messages) == 1
        if agent_writes_since:
            pages.put("A", text=pages.docs["A"]["text"].replace("Ask Ann", "Ask Bob"), by=AGENT, named=False)
            pages.mark("A")

    events = {30: change(pages, "short words", "plain words"), 100: both, 220: write, 250: lambda: pages.changes.extend(late_reports)}
    pages.follow(events, until=700)
    ((_, message),) = pages.messages
    assert "Write plain words." in message and "Test every rule." in message and "Ask Bob" not in message
    assert ("Ask Bob" in pages.read("a__AA.md")) == agent_writes_since


def test_the_users_first_words_in_an_agents_version_are_told_though_google_reports_the_agents_change_first(pages: Pages) -> None:
    page(pages)
    pages.listed_late = {"A"}
    late_reports = []

    def both() -> None:
        change(pages, "a hammer", "a saw", AGENT, marked=True)()
        late_reports.append(pages.changes.pop())
        pages.later(seconds=1)
        pages.put("A", text=pages.docs["A"]["text"].replace("short words", "plain words"), by=USER, named=False)

    def report_the_agents() -> None:
        text = pages.read("a__AA.md")
        assert "a saw" in text and "plain words" in text
        pages.changes.extend(late_reports)

    def report_the_users() -> None:
        assert pages.messages == []
        pages.name_change("A")

    pages.follow({90: both, 200: report_the_agents, 320: report_the_users}, until=700)
    ((recipient, message),) = pages.messages
    assert recipient == "a_manager" and "Write short words." in message and "Write plain words." in message
    assert "a hammer" in message and "a saw" in message and "can be an agent's" in message


def test_the_users_first_words_in_an_agents_version_are_told_when_google_reports_only_their_later_words(pages: Pages) -> None:
    page(pages)

    def both() -> None:
        text = pages.docs["A"]["text"].replace("a hammer", "a saw").replace("short words", "plain words")
        pages.put("A", text=text, by=USER, named=False)
        pages.mark("A")

    def type_again() -> None:
        assert "plain words" in pages.read("a__AA.md")
        change(pages, "each rule", "every rule")()

    pages.follow({90: both, 150: type_again}, until=600)
    ((_, message),) = pages.messages
    assert "Write short words." in message and "Write plain words." in message and "Test every rule." in message
    assert "a saw" in message and "can be an agent's" in message


def test_the_quiet_minutes_start_again_when_google_reports_the_users_words_in_a_second_agents_version(pages: Pages) -> None:
    page(pages)
    pages.listed_late = {"A"}
    late_reports: list[tuple[dict[str, Any], datetime]] = []
    sent_too_soon = []

    def both(*replacements: tuple[str, str]) -> Step:
        def step() -> None:
            named_before, text = pages.docs["A"]["named"], pages.docs["A"]["text"]
            for old, new in replacements:
                assert old in text
                text = text.replace(old, new)
            pages.put("A", text=text, by=USER)
            pages.mark("A")
            late_reports.append((pages.changes.pop(), pages.docs["A"]["named"]))  # Google shows the change neither here nor in the folder's list
            pages.docs["A"]["named"] = named_before

        return step

    def report_next() -> None:
        assert "every rule" in pages.read("a__AA.md") and pages.messages == []
        report, pages.docs["A"]["named"] = late_reports.pop(0)
        pages.changes.append(report)

    events = {
        90: both(("a hammer", "a saw"), ("short words", "plain words")),
        130: both(("Ask Ann", "Ask Bob"), ("each rule", "every rule")),
        200: report_next,
        260: report_next,
        375: lambda: sent_too_soon.extend(pages.messages),  # 2 minutes after the first report, but not after the second
    }
    pages.follow(events, until=700)
    ((_, message),) = pages.messages
    assert sent_too_soon == []
    assert "Write short words." in message and "Write plain words." in message and "Test every rule." in message
    assert "a saw" in message and "Ask Bob" in message and "can be an agent's" in message


def test_an_agents_change_without_a_mark_that_google_has_reported_brings_no_message_after_the_first(pages: Pages) -> None:
    page(pages)
    events = {30: change(pages, "short words", "plain words"), 300: change(pages, "a hammer", "a saw", AGENT)}
    pages.follow(events, until=700, interval=5)  # each round asks Google, so the report is there before the program reads the page
    ((_, message),) = pages.messages
    assert "Write plain words." in message and "a saw" not in message and "a saw" in pages.read("a__AA.md")


@pytest.mark.parametrize("marked", [True, False])
def test_an_agents_change_that_google_reported_before_the_users_first_words_is_not_in_the_message(pages: Pages, marked: bool) -> None:
    page(pages)
    pages.follow({90: change(pages, "a hammer", "a saw", AGENT, marked=marked), 150: change(pages, "short words", "plain words")}, until=600)
    ((_, message),) = pages.messages
    assert "Write plain words." in message and "a saw" not in message and "can be an agent's" not in message


def test_a_new_title_of_a_linked_page_is_in_the_waiting_message_with_the_warning(pages: Pages) -> None:
    pages.put("B", "b__AA", "B.\n")
    pages.put("A", "a__AA", PAGE + f"\nSee {link('B', 'b__AA')}.\n", owner="a_manager")
    pages.follow({30: change(pages, "short words", "plain words"), 60: lambda: pages.put("B", "new__AA")}, until=400)
    ((_, message),) = pages.messages
    assert "new__AA" in pages.read("a__AA.md") and "plain words" in message
    assert "new__AA" in message and "can be an agent's" in message


def test_the_list_of_the_users_tasks_is_left_out(pages: Pages) -> None:
    page(pages, "user_tasks__list")
    pages.follow({30: change(pages, "short", "plain")}, until=400)
    assert pages.messages == [] and "plain" in pages.read("user_tasks__list.md")


def test_the_next_message_has_only_what_is_new_and_a_new_title_of_a_linked_page_alone_brings_none(pages: Pages) -> None:
    pages.put("B", "b__AA", "B.\n")
    pages.put("A", "a__AA", PAGE + f"\nSee {link('B', 'b__AA')}.\n", owner="a_manager")

    def type_again() -> None:
        assert "new__AA" in pages.read("a__AA.md") and len(pages.messages) == 1
        change(pages, "each rule", "every rule")()

    pages.follow({30: change(pages, "short words", "plain words"), 300: lambda: pages.put("B", "new__AA"), 600: type_again}, until=900)
    first, second = [message for _, message in pages.messages]
    assert "plain words" in first and "can be an agent's" not in first
    assert "every rule" in second and "new__AA" in second and "can be an agent's" in second
    assert "plain words" not in second and "short words" not in second


@pytest.mark.parametrize("accounts_missing", [False, True])
def test_what_the_user_typed_is_told_after_a_restart(pages: Pages, accounts_missing: bool) -> None:
    page(pages)
    pages.follow({30: change(pages, "short words", "plain words")}, until=80)
    if accounts_missing:
        accounts = pages.people.read_text()
        pages.people.unlink()
        pages.follow({}, until=400)
        pages.people.write_text(accounts)
    assert pages.messages == []
    pages.follow({}, until=400)
    ((recipient, message),) = pages.messages
    assert recipient == "a_manager" and "Write short words." in message and "Write plain words." in message


def test_a_message_to_an_owner_that_does_not_arrive_is_sent_after_an_hour_with_the_newer_words(pages: Pages) -> None:
    pages.put("A", "a__AA", PAGE, owner="a_manager")  # no marks folder, so the program sleeps a whole interval at a time
    pages.undelivered = 1
    sent = []
    events = {30: change(pages, "short words", "plain words"), 1200: change(pages, "each rule", "every rule"), 3000: lambda: sent.extend(pages.messages)}
    pages.follow(events, until=5400, interval=120)
    assert sent == [] and pages.undelivered == 0
    assert "a_manager" in pages.errors.err and "not delivered" in pages.errors.err and "plain words" not in pages.errors.err
    ((_, message),) = pages.messages
    assert "Write plain words." in message and "Test every rule." in message


def long_page(pages: Pages, title: str = "a__AA", owner: str | None = "a_manager") -> None:
    words = " ".join(f"old{number}." for number in range(400))
    pages.put("A", title, f"# A page\n\n## Rules\n\n{words}\n", owner=owner)
    pages.mark("A")


def retype(pages: Pages, first: int, count: int, by: str = USER, *, marked: bool = False, named: bool = True) -> Step:
    """Someone replaces this many words of the long page, and Google reports it at once, unless named is False."""

    def step() -> None:
        text = pages.docs["A"]["text"]
        for number in range(first, first + count):
            assert f"old{number}." in text
            text = text.replace(f"old{number}.", f"new{number}.")
        pages.put("A", text=text, by=by, named=named)
        if marked:
            pages.mark("A")

    return step


def review_page(pages: Pages) -> None:
    """The page's owner has reviewed it, which Drive notes without a change of the page."""
    pages.put("A", named=False, reviewed=pages.now.strftime("%Y-%m-%dT%H:%MZ"))


def review_requests(pages: Pages) -> list[tuple[str, str]]:
    return [(recipient, message) for recipient, message in pages.messages if " ".join(message.split()).endswith(REVIEW_ADVICE)]


@pytest.mark.parametrize("in_drive, told", [("a_manager", "a_manager"), ("gone_manager", "pinfo_manager"), (None, "pinfo_manager")])
def test_the_owner_is_asked_once_for_a_review_when_the_user_has_retyped_more_than_100_words(pages: Pages, in_drive: str | None, told: str) -> None:
    long_page(pages, owner=in_drive)
    asked: list[int] = []

    def look() -> None:
        asked.append(len(review_requests(pages)))

    def retype_and_add_a_table_without_words() -> None:
        retype(pages, 60, 40)()
        pages.put("A", text=pages.docs["A"]["text"] + "\n| | |\n| --- | --- |\n" + "| | |\n" * 30, by=USER)

    def replace_5_words_by_11() -> None:
        old = " ".join(f"old{number}." for number in range(191, 196))
        change(pages, old, " ".join(f"more{number}." for number in range(11)))()

    events = {
        30: retype(pages, 0, 60),
        300: retype_and_add_a_table_without_words,
        1200: look,  # exactly 100 words
        1230: retype(pages, 100, 1),
        1800: look,  # 101 words, but not yet 10 quiet minutes
        1900: look,
        2000: retype(pages, 101, 90),
        2900: look,  # the count began again
        3000: replace_5_words_by_11,
    }
    pages.follow(events, until=3700)
    assert asked == [0, 0, 1, 1]
    requests = review_requests(pages)
    assert [recipient for recipient, _ in requests] == [told] * 2 and len(pages.messages) == 7 and not any(pages.can_wait)
    for _, message in requests:
        assert "[a__AA](https://docs.google.com/document/d/A" in message and f"Owner: {in_drive or 'none'}" in message
        assert re.search(r"\b101\b", message)


def test_words_from_before_a_full_review_do_not_count_and_an_owner_named_before_the_request_gets_it(pages: Pages) -> None:
    long_page(pages)
    asked: list[int] = []
    review_page(pages)
    events = {
        90: retype(pages, 0, 150),
        500: lambda: review_page(pages),
        1000: lambda: asked.append(len(review_requests(pages))),
        1100: retype(pages, 150, 90),
        2000: lambda: asked.append(len(review_requests(pages))),
        2100: retype(pages, 240, 20),
        2600: lambda: pages.put("A", named=False, owner="a_test_manager"),
    }
    pages.follow(events, until=3000)
    assert asked == [0, 0]
    ((recipient, message),) = review_requests(pages)
    assert recipient == "a_test_manager" and "Owner: a_test_manager" in message and re.search(r"\b110\b", message)


@pytest.mark.parametrize("start, asked", [(START, 1), (START.replace(hour=23, minute=55), 0)], ids=["on the day of the review", "on the day before"])
def test_words_typed_on_the_day_of_a_full_review_count_when_drive_has_only_the_day(pages: Pages, start: datetime, asked: int) -> None:
    pages.now = start
    long_page(pages)
    events = {
        30: retype(pages, 0, 150),
        500: lambda: pages.put("A", named=False, reviewed=pages.now.strftime("%Y-%m-%d")),
        1500: change(pages, "old300.", "last."),
    }
    code, _ = pages.follow(events, until=1900)
    assert code == 0 and "last." in pages.read("a__AA.md")  # the program goes on
    assert [bool(re.search(r"\b150\b", message)) for _, message in review_requests(pages)] == [True] * asked


@pytest.mark.parametrize("failing, reported", [("A", True), ("probe-doc", False)], ids=["its export fails", "its author is not known"])
def test_a_request_for_a_review_waits_for_a_newer_version_and_goes_to_its_owner_with_its_words(pages: Pages, failing: str, reported: bool) -> None:
    long_page(pages)
    asked: list[int] = []

    def type_on_while_it_fails() -> None:
        pages.failing = {failing}
        pages.put("A", named=False, owner="a_test_manager")
        retype(pages, 150, 20, named=reported)()

    def recover() -> None:
        asked.append(len(review_requests(pages)))
        pages.failing = set()

    # Without the newer version, the request would go out after 630 seconds.
    pages.follow({30: retype(pages, 0, 150), 600: type_on_while_it_fails, 1500: recover}, until=2600)
    assert asked == [0]
    ((recipient, message),) = review_requests(pages)
    # 170 words of the user's. By a known limit, the new name in the page's Owner line may count as one more.
    assert recipient == "a_test_manager" and "Owner: a_test_manager" in message and re.search(r"\b17[01]\b", message)


@pytest.mark.parametrize("failing, reviewed", [("first message", False), ("request", False), ("request", True)])
def test_a_request_for_a_review_that_does_not_arrive_is_sent_after_an_hour_also_after_a_restart(pages: Pages, failing: str, reviewed: bool) -> None:
    long_page(pages)
    pages.undelivered = 1 if failing == "first message" else 0
    pages.follow({30: retype(pages, 0, 60), 60: retype(pages, 60, 50)}, until=400)
    assert len(pages.messages) == (failing == "request")
    pages.undelivered = 1 if failing == "request" else 0
    pages.follow({}, until=900)
    assert pages.undelivered == 0 and review_requests(pages) == []  # and none before the first message has arrived
    pages.follow({1000: lambda: review_page(pages)} if reviewed else {}, until=4500)
    assert "new0." in pages.messages[0][1] and len(pages.messages) == 2 - reviewed
    assert [recipient for recipient, _ in review_requests(pages)] == ["a_manager"] * (not reviewed)


@pytest.mark.parametrize("case", ["test plan", "test plan with a new owner", "opened to anyone"])
def test_nobody_is_asked_to_review_a_page_that_they_may_not_be_told_about(pages: Pages, case: str) -> None:
    is_told_first = case != "test plan"  # the first message goes out, and then its reader may no longer be told
    long_page(pages, "a__AA" if case == "opened to anyone" else "a__test_plan", "a_test_manager" if case == "test plan with a new owner" else "a_manager")
    events = {30: retype(pages, 0, 150)}
    if is_told_first:
        change_of_the_doc = {"open": True} if case == "opened to anyone" else {"owner": "a_manager"}
        events[400] = lambda: pages.put("A", named=False, **change_of_the_doc)
    pages.follow(events, until=1200)
    assert len(pages.messages) == is_told_first and review_requests(pages) == []


@pytest.mark.parametrize("case", ["an agent's words", "words that the user takes back"])
def test_only_words_that_the_user_typed_and_left_there_count(pages: Pages, case: str) -> None:
    long_page(pages)
    text = pages.docs["A"]["text"]
    events: dict[int, Step] = {30: retype(pages, 0, 30), 300: retype(pages, 30, 200, AGENT, marked=True), 600: retype(pages, 230, 30)}
    if case != "an agent's words":
        events = {30: retype(pages, 0, 150), 90: lambda: pages.put("A", text=text, by=USER), 600: retype(pages, 230, 30)}
    pages.follow(events, until=1600)
    assert len(pages.messages) == (2 if case == "an agent's words" else 1) and "new230." in pages.messages[-1][1]
    assert review_requests(pages) == []


@pytest.mark.parametrize("case", ["a paragraph is split", "a list gets a new first item"])
def test_a_new_layout_of_old_words_does_not_count(pages: Pages, case: str) -> None:
    long_page(pages)
    items = [f"item{number}" for number in range(150)]
    before = "".join(f"{number}. {item}\n" for number, item in enumerate(items, 1))
    after = "".join(f"{number}. {item}\n" for number, item in enumerate(["first", *items], 1))
    if case == "a paragraph is split":
        before, after = "".join(f"{item}\n" for item in items), "".join(f"{item}\n\n" for item in items)
    pages.put("A", text=f"# A page\n\n{before}\nThe end.\n")
    pages.follow({30: change(pages, before, after), 300: change(pages, "The end.", "An end.")}, until=1500)
    assert "An end." in pages.messages[-1][1] and review_requests(pages) == []


OLD_ENGLISH = """The manager of a part of the project writes down what the part has to do, and the others work from the page that
the manager has written. When the page is wrong, they tell the manager, who changes it or gives a reason why it should stay as it is. Nobody
else changes the page, because the tests are written from it, and a change that the tester has not seen would make the tests wrong. If the
manager is away, the work waits, or somebody asks the user."""
NEW_ENGLISH = """Before you start on the code, read the page from the top to the end, and note what is not clear to you. Ask about it in one
message, not in five, because the reader of the message has other work to do. While you wait for the answer, go on with a part that the
question does not touch. When the answer has come, look at the page again: it may have changed in the meantime, and the code should follow
the page and not the message."""


@pytest.mark.parametrize("case, most", [("a split and a new word below it", 1), ("a new paragraph in ordinary English", 83)])
def test_words_that_only_look_changed_in_one_version_do_not_count(pages: Pages, case: str, most: int) -> None:
    long_page(pages)
    if most == 1:
        first_half, second_half = (" ".join(f"word{number}" for number in numbers) for numbers in (range(65), range(65, 130)))
        before, after = f"{first_half} {second_half}\n\nUse a hammer.", f"{first_half}\n\n{second_half}\n\nUse a saw."
    else:
        before, after = " ".join(OLD_ENGLISH.split()[:83]), " ".join(NEW_ENGLISH.split()[:76])
        assert (len(before.split()), len(after.split())) == (83, 76)
    pages.put("A", text=f"{pages.docs['A']['text']}\n{before}\n")
    asked: list[int] = []
    events = {
        30: change(pages, before, after),
        300: retype(pages, 0, 100 - most),
        1200: lambda: asked.append(len(review_requests(pages))),  # at most 100 words
        1230: retype(pages, 200, 1 if most == 1 else 100),
    }
    pages.follow(events, until=2200)
    assert asked == [0]
    ((_, message),) = review_requests(pages)
    assert most != 1 or re.search(r"\b101\b", message)


@pytest.mark.parametrize("agent_writes, asked_at_first, words", [(False, 0, 101), (True, 1, 120)], ids=["only the user", "an agent in between"])
def test_half_typed_words_count_only_if_an_agent_wrote_in_between(pages: Pages, agent_writes: bool, asked_at_first: int, words: int) -> None:
    long_page(pages)
    pages.put("A", text=pages.docs["A"]["text"] + "\nThe user's line.\n\nAsk Ann.\n")
    typed = [f"{number}word" for number in range(60)]
    asked: list[int] = []
    # In each step the last half word becomes a whole one, and half of the next word comes: 1 + 59 * 2 + 1 words, counted step by step.
    lines = [
        "The user's line.",
        *(" ".join(["The user's line.", *typed[:number], typed[number][:-2]]) for number in range(60)),
        " ".join(["The user's line.", *typed]),
    ]
    events: dict[int, Step] = {40 * number: change(pages, f"{old}\n", f"{new}\n") for number, (old, new) in enumerate(pairwise(lines), 1)}
    if agent_writes:
        events[1220] = change(pages, "Ask Ann.", "Ask Bob.", AGENT, marked=True)
    events[3500] = lambda: asked.append(len(review_requests(pages)))
    events[3600] = retype(pages, 0, 41)
    pages.follow(events, until=4600)
    assert asked == [asked_at_first]
    ((_, message),) = review_requests(pages)
    assert re.search(rf"\b{words}\b", message)


def test_a_request_for_a_review_waits_for_a_new_look_after_a_late_first_message(pages: Pages) -> None:
    long_page(pages)
    pages.undelivered = 1
    sent_before_the_review: list[tuple[str, str]] = []

    def make_another() -> None:
        pages.put("B", "b__AA", "B.\n", named=False)
        pages.mark("B")  # the mark of an unknown doc makes the program look at the whole folder

    def review() -> None:
        sent_before_the_review.extend(pages.messages)
        review_page(pages)

    pages.follow({30: retype(pages, 0, 150), 3500: make_another, 3600: review}, until=5000)
    assert pages.undelivered == 0 and sent_before_the_review == [] and "b__AA.md" in pages.files()
    ((_, message),) = pages.messages
    assert "new0." in message and review_requests(pages) == []


def test_typing_that_the_user_takes_back_starts_the_quiet_minutes_before_a_request_again(pages: Pages) -> None:
    long_page(pages)
    asked: list[int] = []
    events = {
        30: retype(pages, 0, 150),
        500: change(pages, "old300.", "last."),
        530: change(pages, "last.", "old300."),
        1000: lambda: asked.append(len(review_requests(pages))),
    }
    pages.follow(events, until=1500)
    assert asked == [0] and len(review_requests(pages)) == 1


def test_a_passage_in_a_message_has_its_real_heading_and_keeps_its_blank_lines(pages: Pages) -> None:
    text = "# A page\n\n## Make\n\n```\n# No heading\nls\nrun old\n```\n\n## Options\n\nBox:\n\n- yes\n"
    pages.put("A", "a__AA", text, owner="a_manager")
    pages.mark("A")
    typed = text.replace("run old", "run new").replace("- yes", "- no\n\n- maybe")
    pages.follow({30: lambda: pages.put("A", text=typed, by=USER)}, until=400)
    ((_, message),) = pages.messages
    assert all(words in message for words in ("Make", "run old", "run new", "Options", "- yes", "- no\n\n- maybe"))
    assert "No heading" not in message and "Box:" not in message


def test_a_long_message_says_how_many_passages_it_leaves_out(pages: Pages) -> None:
    old = [f"Old passage {number}. " + "word " * 300 for number in range(10, 30)]
    pages.put("A", "a__AA", "".join(f"## Part {number}\n\n{text.strip()}\n\n" for number, text in enumerate(old, 10)), owner="a_manager")
    pages.mark("A")
    pages.follow({30: lambda: pages.put("A", text=pages.docs["A"]["text"].replace("Old passage", "New passage"), by=USER)}, until=400)
    ((_, message),) = pages.messages
    shown = [number for number in range(10, 30) if f"New passage {number}." in message]
    assert shown[0] == 10 and len(message) < 9000
    assert str(20 - len(shown)) in message.replace("New passage", "").replace("Part", "")
    assert "New passage 29." in shown_versions(message)


@pytest.mark.parametrize("config", [None, "{}", '{"human_permission_ids": []}', "{not JSON"])
def test_without_the_users_accounts_the_program_says_that_nobody_is_told(pages: Pages, config: str | None) -> None:
    page(pages)
    pages.follow({30: change(pages, "each rule", "every rule")}, until=200)  # with the accounts, as before a restart
    assert len(pages.messages) == 1
    pages.people.unlink()
    if config is not None:
        pages.people.write_text(config)
        code, outputs = pages.run(once=True)
        assert (code, outputs[-1]["output_state"]) == (2, "error")
        return
    code, _ = pages.follow({30: change(pages, "short", "plain")}, until=400)
    assert code == 0 and len(pages.messages) == 1 and "plain" in pages.read("a__AA.md")
    assert str(pages.people) in pages.errors.err or "people" in pages.errors.err


def move_first_line(folder: Path) -> None:
    """What google_docs_from_files_update does: a commit in which the page a__AA says that its home is this file."""
    page, first_line = folder / "a__AA.md", build_home_notice("a__AA")
    in_head = git(folder, "show", "HEAD:a__AA.md")
    if in_head.startswith(first_line):
        return
    page.unlink()
    page.write_text("\n".join([first_line, *in_head.split("\n")[1:]]), encoding="utf-8")
    page.chmod(0o444)
    git(folder, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "a__AA moves", "--only", "--", "a__AA.md")


def change_page(pages: Pages, words: str) -> int:
    """Runs page_change, which adds the words to the page a__AA. Returns its exit code. The page has moved to its file by then."""
    move_first_line(pages.folder)
    changes = pages.home_files.with_name("changes.json")
    changes.write_text(json.dumps([{"op": "append", "text": f"{words}\n"}]))
    return page_change.main(
        ["a__AA", "--changes", str(changes)],
        pages_folder=pages.folder,
        closed_folder=pages.closed,
        pages_with_file_as_home=pages.home_files,
        moved_pages_list=pages.moved,
        environment={**os.environ, "NN_AGENT_NAME": "a_manager"},
        machine="ned-box",
        lock_wait_s=0,
        send_message=pages.send,
    )


def move_home_to_file(pages: Pages) -> None:
    """The page a__AA, which links to b__AA, gets its home in its file, and page_change has changed it."""
    pages.put("A", "a__AA", f"See {link('B', 'b__AA')}.\n")
    pages.put("B", "b__AA", "Old b.\n")
    pages.run(once=True)
    pages.home_files.write_text(json.dumps({"a__AA": "A"}))
    assert change_page(pages, "An agent's words.") == 0
    pages.capsys.readouterr()


def test_a_page_whose_home_is_a_file_never_changes_with_google(pages: Pages) -> None:
    move_home_to_file(pages)
    text = pages.read("a__AA.md")
    links: list[str] = []
    steps: list[Step] = [
        lambda: pages.put("A", text="Other words in Google.\n"),
        lambda: pages.put("B", "c__AA"),
        lambda: pages.put("A", "d__AA"),
        lambda: pages.put("B", text=f"See {link('A', 'the page')}.\n"),
        lambda: links.append(pages.read("c__AA.md")),
        lambda: pages.trash("A"),
        lambda: pages.later(minutes=61),
    ]
    pages.run(*steps, nothing)
    assert pages.read("a__AA.md") == text and pages.files() == {"a__AA.md", "c__AA.md"}
    pages.put("A", "d__AA", "Other words in Google.\n")
    pages.state.unlink()
    pages.run(nothing)
    links.append(pages.read("c__AA.md"))
    assert ["the page ([[a__AA]])" in shown for shown in links] == [True, True]
    assert pages.read("a__AA.md") == text == git(pages.folder, "show", "HEAD:a__AA.md")
    assert pages.messages == [] and undone(pages) == {}


def test_nobody_is_told_here_what_the_user_types_in_the_doc_of_a_page_whose_home_is_a_file(pages: Pages) -> None:
    page(pages)
    pages.run(once=True)
    pages.home_files.write_text(json.dumps({"a__AA": "A"}))
    assert change_page(pages, "An agent's words.") == 0
    pages.capsys.readouterr()
    pages.follow({30: change(pages, "short words", "plain words")}, until=400)
    assert pages.messages == [] and "plain words" not in pages.read("a__AA.md")


@pytest.mark.parametrize("deleted", [False, True])
def test_a_page_whose_home_is_a_file_is_put_back_as_page_change_left_it(pages: Pages, deleted: bool) -> None:
    move_home_to_file(pages)
    text = pages.read("a__AA.md")
    if deleted:
        (pages.folder / "a__AA.md").unlink()
    else:
        edit(pages, "Work by hand.\n")
    (pages.folder / ".git/index.lock").touch()  # as a killed Git leaves it
    pages.run(nothing)
    assert pages.read("a__AA.md") == text and stat.S_IMODE((pages.folder / "a__AA.md").stat().st_mode) == 0o444
    assert deleted or "Work by hand.\n" in undone(pages).values()
    ((recipient, message),) = pages.messages
    assert recipient == "docs_manager" and "a__AA.md" in message


def test_a_page_whose_home_is_a_file_that_nobody_has_is_reported_in_each_round(pages: Pages) -> None:
    pages.home_files.write_text(json.dumps({"gone__AA": "G"}))
    pages.put("G", "gone__AA", "Words in Google.\n")
    pages.put("B", "b__AA", "Old b.\n")
    code, outputs = pages.run(lambda: pages.put("B", text="New b.\n"), nothing)
    assert code == 0 and pages.files() == {"b__AA.md"} and "New b." in pages.read("b__AA.md")
    assert len(outputs) == 3
    assert all(any("gone__AA" in reason and "is missing" in reason for reason in output["reasons"]) for output in outputs)


def test_another_doc_with_the_title_of_a_page_whose_home_is_a_file_gets_no_file(pages: Pages) -> None:
    move_home_to_file(pages)
    text, commit = pages.read("a__AA.md"), git(pages.folder, "rev-parse", "HEAD")

    def replace_the_doc() -> None:
        pages.trash("A")
        pages.put("NEW", "a__AA", "Words of the new doc.\n")

    _, outputs = pages.run(replace_the_doc, lambda: pages.put("NEW", text="More words.\n"))
    pages.state.unlink()
    code, after_a_new_start = pages.run(once=True)
    assert code == 1 and len(outputs) == 2
    for output in outputs + after_a_new_start:
        assert any("NEW" in reason for reason in output["reasons"]) and not {"a__AA"} & {*output["written"], *output["removed"]} and not output["restored"]
    assert pages.read("a__AA.md") == text and pages.files() == {"a__AA.md", "b__AA.md"}
    assert pages.versions("a__AA.md")[0] == text and commit in git(pages.folder, "log", "--format=%H", "-1", "--", "a__AA.md")
    assert pages.messages == [] and undone(pages) == {}


@pytest.mark.parametrize("change", [{"text": "New words in Google.\n"}, {"title": "d__AA"}], ids=["text", "title"])
def test_a_page_that_gets_its_home_in_its_file_while_google_is_asked_keeps_what_page_change_wrote(pages: Pages, change: dict[str, str]) -> None:
    pages.put("A", "a__AA", "Old a.\n")
    pages.put("B", "b__AA", "Old b.\n")
    codes: list[int] = []

    def move_home() -> None:
        pages.home_files.write_text(json.dumps({"a__AA": "A"}))
        codes.append(change_page(pages, "An agent's words."))
        pages.capsys.readouterr()

    def change_in_google() -> None:
        pages.put("A", **change)
        pages.during_export = move_home

    pages.run(change_in_google, nothing)
    text = pages.read("a__AA.md")
    assert codes == [0] and "Old a.\n" in text and "An agent's words.\n" in text and "New words" not in text
    assert text == git(pages.folder, "show", "HEAD:a__AA.md") and pages.files() == {"a__AA.md", "b__AA.md"}
    assert pages.messages == [] and undone(pages) == {}


@pytest.mark.parametrize("was_in_list", [True, False])
def test_the_old_doc_of_a_page_whose_list_entry_gets_another_doc_is_never_written(pages: Pages, was_in_list: bool) -> None:
    move_home_to_file(pages)
    if not was_in_list:
        pages.home_files.write_text("{}")
        pages.run(once=True)
    text = pages.read("a__AA.md")
    seen: set[str] = set()

    def give_the_page_another_doc() -> None:
        pages.put("A", text="Late words in the old doc.\n")
        pages.home_files.write_text(json.dumps({"a__AA": "NEW"}))  # NEW isn't among the pages yet
        pages.around_git = lambda: seen.add(pages.read("a__AA.md"))

    pages.fake_git = True
    pages.run(give_the_page_another_doc, lambda: pages.put("B", text="New b.\n"), nothing)
    assert seen == {text} == {pages.read("a__AA.md")} and text == git(pages.folder, "show", "HEAD:a__AA.md")
    assert "New b." in pages.read("b__AA.md") and pages.messages == [] and undone(pages) == {}


@pytest.mark.parametrize("freed_in_time", [True, False])
def test_the_program_waits_for_the_lock_and_otherwise_the_next_round_does_the_work(pages: Pages, freed_in_time: bool) -> None:
    move_home_to_file(pages)
    text = pages.read("a__AA.md")
    pages.lock_wait_s = 30 if freed_in_time else 0.2
    lock = (pages.folder / ".git/nn_pages_lock").open("a")

    def free() -> None:
        fcntl.flock(lock, fcntl.LOCK_UN)

    def work_while_another_program_has_the_lock() -> None:
        edit(pages, "Work by hand.\n")
        pages.put("B", text="New b.\n")
        fcntl.flock(lock, fcntl.LOCK_EX)
        pages.other_has_lock = True
        if freed_in_time:
            threading.Timer(0.5, free).start()

    def look_and_free() -> None:
        assert ("Work by hand." in pages.read("a__AA.md")) == (not freed_in_time)
        free()
        pages.other_has_lock = False

    with lock:
        code, outputs = pages.run(work_while_another_program_has_the_lock, look_and_free, nothing)
    assert code == 0 and bool(outputs[0]["reasons"]) == (not freed_in_time)
    assert pages.read("a__AA.md") == text and "New b." in pages.versions("b__AA.md")[0]
    assert "Work by hand.\n" in undone(pages).values() and len(pages.messages) == 1


def test_page_change_loses_nothing_at_any_moment_of_a_round(pages: Pages) -> None:
    move_home_to_file(pages)
    codes: list[int] = []

    def change_now() -> None:
        codes.append(change_page(pages, f"Change {len(codes)}."))
        pages.capsys.readouterr()

    def work() -> None:
        edit(pages, "Work by hand.\n")
        pages.put("B", text="New b.\n")
        pages.around_git = change_now

    def rest() -> None:
        pages.around_git = None

    pages.fake_git = True
    pages.run(work, rest)
    text = pages.read("a__AA.md")
    assert set(codes) == {0, 2}, "some runs find the lock free, and some find it taken"
    assert [f"Change {number}.\n" in text for number in range(len(codes))] == [code == 0 for code in codes]
    assert text == git(pages.folder, "show", "HEAD:a__AA.md") and "An agent's words." in text and "Work by hand." not in text
    assert "Work by hand.\n" in undone(pages).values() and "New b." in pages.versions("b__AA.md")[0]


def move_to_server(pages: Pages) -> None:
    """The page a__AA is on the page server now. It is in no other list."""
    entry = {"doc_id": "A", "server_page": "a_page", "state": "moved", "google_doc": "kept_up_to_date"}
    pages.moved.write_text(json.dumps({"server": "http://127.0.0.1:1", "change_command": "change_it TITLE", "pages": {"a__AA": entry}}))


def test_a_page_on_the_page_server_never_changes_with_google_and_is_put_back(pages: Pages) -> None:
    pages.put("A", "a__AA", "Old a.\n")
    pages.run(once=True)
    pages.during_export = lambda: move_to_server(pages)
    text = pages.read("a__AA.md")
    pages.later(minutes=1)
    pages.put("A", text="New words in Google.\n")
    pages.run(lambda: pages.put("A", text="More words in Google.\n"), lambda: pages.trash("A"), nothing)
    assert pages.read("a__AA.md") == text and pages.messages == []
    edit(pages, "Work by hand.\n")
    pages.run(nothing)
    assert pages.read("a__AA.md") == text == git(pages.folder, "show", "HEAD:a__AA.md") and "Work by hand.\n" in undone(pages).values()
    assert [recipient for recipient, _ in pages.messages] == ["docs_manager"]


@pytest.mark.parametrize("damaged", ["{", "[]"])
def test_while_the_list_of_pages_on_the_page_server_is_damaged_no_page_is_written(pages: Pages, damaged: str) -> None:
    pages.put("A", "a__AA", "Old a.\n")
    pages.run(once=True)
    text = pages.read("a__AA.md")
    pages.moved.write_text(damaged)
    pages.later(minutes=1)
    pages.put("A", text="New words.\n")
    seen: list[str] = []

    def repair() -> None:
        seen.append(pages.read("a__AA.md"))
        pages.moved.unlink()

    _, outputs = pages.run(nothing, repair, lambda: pages.later(minutes=1), nothing)
    assert seen == [text] and outputs[0]["reasons"] and "New words." in pages.read("a__AA.md")
