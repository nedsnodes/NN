"""Tests of pages_folder_update against section 13 of docs_system__contract. Git is real, in a temporary folder. Google is a fake, passed in as run_gdocs."""

from __future__ import annotations

import json
import stat
import subprocess
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import run_pages_folder_update_cli

GOOGLE_DOC = "application/vnd.google-apps.document"
START = datetime(2026, 12, 30, 12, tzinfo=UTC)
Step = Callable[[], object]


def link(doc_id: str, words: str) -> str:
    return f"[{words}](https://docs.google.com/document/d/{doc_id}/edit)"


class NotNewCode:
    """The code of the program never changes during a test."""

    def is_new_code_ready(self) -> bool:
        return False


class Pages:
    """A fake Google Drive, the two folders of pages, and the program, which runs on a clock that only sleep moves."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys, self.now = capsys, START
        self.folder, self.closed = tmp_path / "pages", tmp_path / "closed"
        self.state, self.log = tmp_path / "state/state.json", tmp_path / "logs/log.jsonl"
        self.docs: dict[str, dict[str, Any]] = {}
        self.changes: list[dict[str, Any]] = []
        self.failing: set[str] = set()  # commands, and IDs of docs whose export fails
        self.calls: list[list[str]] = []
        self.during_export: Step | None = None  # called once, after an export has taken its text
        self.messages: list[tuple[str, str]] = []
        self.undelivered = 0  # how many of the next messages don't arrive
        self.lock = threading.RLock()

    # Google

    def put(self, doc_id: str, title: str | None = None, text: str | None = None, *, named: bool = True, **fields: Any) -> None:
        """Makes or changes a doc. With named=False, list-changes doesn't name the change."""
        doc = self.docs.setdefault(
            doc_id, {"title": doc_id, "text": "", "folder": "", "open": False, "owner": None, "mime": GOOGLE_DOC, "excluded": None, "modified": self.now}
        )
        doc |= {name: value for name, value in {"title": title, "text": text}.items() if value is not None} | fields
        if text is not None or title is not None:
            doc["modified"] = self.now
        if named:
            self.name_change(doc_id)

    def name_change(self, doc_id: str, **more: Any) -> None:
        doc = self.docs[doc_id]
        change = {"doc_id": doc_id, "title": doc["title"], "mime_type": doc["mime"], "modified_time": stamp(doc["modified"]), "trashed": False}
        self.changes.append(change | more)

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
            command = arguments[0]
            if command in self.failing:
                raise NnGdocsError(f"no answer to {command}", exit_code=2)
            if command == "list-changes":
                since = int(arguments[arguments.index("--since") + 1]) if "--since" in arguments else len(self.changes)
                return {"output_state": "ok", "changes": self.changes[since:], "next_token": str(len(self.changes))}
            if command == "list-folder":
                assert {"--drive_values", "--open_to_anyone"} <= set(arguments)
                return {"output_state": "ok", "files": [self.list_entry(doc_id) for doc_id in self.docs]}
            assert command == "export", "the program must change nothing in Google"
            return self.export(arguments)

    def list_entry(self, doc_id: str) -> dict[str, Any]:
        doc = self.docs[doc_id]
        values = {"owner": doc["owner"], "owner_is_chosen": False, "last_full_review": None, "user_approval": None, "notified_agent_times": {}}
        entry = {"id": doc_id, "name": doc["title"], "mimeType": doc["mime"], "folder": doc["folder"], "modifiedTime": stamp(doc["modified"])}
        return entry | {"open_to_anyone": doc["open"], "drive_values": values}

    def export(self, arguments: list[str]) -> dict[str, Any]:
        (doc_id,) = set(arguments) & set(self.docs)
        if doc_id in self.failing:
            raise NnGdocsError("HTTP 429: too many requests", exit_code=2)
        doc, how = self.docs[doc_id], arguments[arguments.index("--pending-suggestions") + 1]
        assert how in ("apply", "exclude")
        text = doc["excluded"] if how == "exclude" and doc["excluded"] is not None else doc["text"]
        answer = {"output_state": "ok", "title": doc["title"], "markdown": text, "applied_suggestion_ids": []}
        if self.during_export:
            step, self.during_export = self.during_export, None
            step()
        return answer

    def count(self, command: str) -> int:
        return sum(call[0] == command for call in self.calls)

    # The program

    def send(self, recipient: str, text: str) -> None:
        if self.undelivered:
            self.undelivered -= 1
            raise RuntimeError("not delivered")
        self.messages.append((recipient, text))

    def run(self, *steps: Step, once: bool = False, interval: int = 20) -> tuple[int, list[dict[str, Any]]]:
        """One round, and then one more after each step. The end is a Ctrl-C."""
        waiting = list(steps)

        def sleep(seconds: float) -> None:
            assert seconds == interval
            if not waiting:
                raise KeyboardInterrupt
            self.now += timedelta(seconds=seconds)
            waiting.pop(0)()

        paths = {"--pages_folder": self.folder, "--closed_folder": self.closed, "--state": self.state, "--log": self.log}
        arguments = [part for name, path in paths.items() for part in (name, str(path))]
        code = run_pages_folder_update_cli(
            [*arguments, "--interval_s", str(interval), *(["--once"] if once else [])],
            run_gdocs=self.run_gdocs,
            now=lambda: self.now,
            sleep=sleep,
            send_message=self.send,
            tell_alive=lambda: None,
            loaded_code=NotNewCode(),
            replace=lambda *_: pytest.fail("no new code is ready"),
        )
        self.errors = self.capsys.readouterr()
        return code, [json.loads(line) for line in self.errors.out.splitlines()]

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


def git(folder: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def pages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Pages:
    return Pages(tmp_path, capsys)


def nothing() -> None:
    """A step in which nothing changes."""


def test_one_run_writes_every_page_and_shows_closed_pages_only_in_the_closed_folder(pages: Pages) -> None:
    pages.put("A", "tools__AA", "The tools.\n")
    pages.put("B", "a/b page", "Deep down.\n", folder="tools/deep")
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
    assert sorted(output["written"]) == sorted(["tools__AA", "a/b page", "tools__test_plan", "tools_risky_cases__list"])
    assert pages.files() == {"tools__AA.md", "a_b page.md"} | closed
    first, text = pages.read("tools__AA.md").split("\n", 1)
    assert first.startswith("(") and first.endswith(")") and "doc_change_list_apply" in first and "tools__AA" in first
    assert text.strip() == "The tools."
    assert not any("Secret" in path.read_text(errors="replace") for path in pages.folder.rglob("*") if path.is_file())
    assert "Secret plan." in (pages.closed / "test_plans/tools__test_plan.md").read_text()
    assert stat.S_IMODE((pages.folder / "tools__AA.md").stat().st_mode) == 0o444
    assert "Deep down." in pages.versions("a_b page.md")[0]
    entries = [json.loads(line) for line in pages.log.read_text().splitlines()]
    assert sorted(entry["title"] for entry in entries) == sorted(output["written"])
    assert {datetime.fromisoformat(entry["changed_at"]) for entry in entries} == {START}


LINKED = f"See {link('B', 'b__AA')}, {link('B', 'the b page')}, {link('GONE', 'x')} and [NN](https://example.com/a_b)."
SHOWN = f"See [[b__AA]], the b page ([[b__AA]]), {link('GONE', 'x')} and [NN](https://example.com/a_b)."
PLACE = "https://docs.google.com/document/d/B/edit?tab=t.0#heading=h.1"
TEXTS = {
    "links to a place in a page": (f"[b__AA]({PLACE}) [part](https://www.google.com/url?q={quote(PLACE, safe='')}&sa=D)", "[[b__AA]] part ([[b__AA]])"),
    "links": (LINKED, SHOWN),
    "escapes": (r"a\_b \~ \` \* `c\_d` e\_f", r"a_b ~ ` \* `c\_d` e_f"),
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
    "a page in the trash": (lambda p: p.trash("B"), {"a__AA.md"}),
    "a page that is gone": (lambda p: p.remove("B"), {"a__AA.md"}),
}


@pytest.mark.parametrize("change, files", CHANGES.values(), ids=CHANGES.keys())
def test_the_folder_follows_drive_in_the_next_round(pages: Pages, change: Callable[[Pages], object], files: set[str]) -> None:
    pages.put("A", "a__AA", "A.\n")
    pages.put("B", "b__AA", "B.\n")
    code, _ = pages.run(lambda: change(pages))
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


def test_what_the_list_of_changes_misses_is_found_within_an_hour(pages: Pages) -> None:
    pages.put("A", "a__AA", "Old.\n")

    def change_unnamed() -> None:
        pages.put("A", text="New.\n", named=False)
        pages.put("B", "b__AA", "B.\n", named=False)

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


def test_once_says_in_its_exit_code_that_a_page_is_missing(pages: Pages) -> None:
    pages.put("A", "a__AA", "A.\n")
    pages.failing = {"A"}
    code, (output,) = pages.run(once=True)
    assert (code, output["output_state"], output["written"]) == (1, "incomplete", [])


def test_an_agents_edits_are_undone_and_kept_in_git_and_docs_manager_hears_of_them(pages: Pages) -> None:
    for name in ("a", "b"):
        pages.put(name.upper(), f"{name}__AA", f"Text of {name}.\n")

    def edit(words: str) -> None:
        path = pages.folder / "a__AA.md"
        path.unlink()
        path.write_text(words)

    def meddle() -> None:
        edit("An agent's work.\n")
        (pages.folder / "b__AA.md").unlink()
        (pages.folder / "mine.md").write_text("An agent's own file.\n")

    def meddle_again() -> None:
        assert pages.files() == {"a__AA.md", "b__AA.md"} and len(pages.messages) == 1
        edit("More work.\n")

    _, outputs = pages.run(meddle, meddle_again, nothing)
    assert "Text of a." in pages.read("a__AA.md") and "Text of b." in pages.read("b__AA.md")
    assert {"An agent's work.\n", "More work.\n"} <= set(pages.versions("a__AA.md"))
    assert "An agent's own file.\n" in pages.versions("mine.md")
    assert len(outputs[1]["restored"]) == 3
    ((recipient, message),) = pages.messages
    kept = next(commit for commit in git(pages.folder, "log", "--format=%H").split() if "An agent's work." in show(pages.folder, commit, "a__AA.md"))
    assert recipient == "docs_manager" and kept[:7] in message
    assert all(name in message for name in ("a__AA.md", "b__AA.md", "mine.md"))
    edit("Work while the program was stopped.\n")
    pages.run(once=True)
    assert "Text of a." in pages.read("a__AA.md") and "Work while the program was stopped.\n" in pages.versions("a__AA.md")


def test_a_message_on_edits_that_did_not_arrive_does_not_silence_the_next_one(pages: Pages) -> None:
    pages.put("A", "a__AA", "A.\n")
    pages.undelivered = 1

    def add_file(name: str) -> Step:
        return lambda: (pages.folder / name).write_text("An agent's own file.\n")

    code, _ = pages.run(add_file("first.md"), add_file("second.md"), add_file("third.md"))
    ((recipient, message),) = pages.messages
    assert (code, recipient) == (0, "docs_manager") and "second.md" in message


def show(folder: Path, commit: str, name: str) -> str:
    return subprocess.run(["git", "-C", str(folder), "show", f"{commit}:{name}"], capture_output=True, text=True, check=False).stdout


@pytest.mark.parametrize("undelivered, expected", [(0, [0, 0, 1, 1]), (1, [0, 0, 0, 1])])
def test_docs_manager_hears_once_a_day_when_nothing_works_for_15_minutes(pages: Pages, undelivered: int, expected: list[int]) -> None:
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

    pages.run(fail, wait(13), wait(3), wait(60), wait(0))
    assert sent == expected
    ((recipient, message),) = pages.messages
    assert recipient == "docs_manager" and "no answer to list-" in message


@pytest.mark.parametrize("title, other, file", [("Page", "page", "Page.md"), ("a/b", "a_b", "a_b.md")])
def test_of_two_docs_with_one_file_name_the_first_keeps_its_file(pages: Pages, title: str, other: str, file: str) -> None:
    pages.put("Z", title, "The first.\n")
    pages.run(lambda: pages.put("OTHER_ID", other, "The second.\n"))
    assert pages.files() == {file} and "The first." in pages.read(file)
    assert "OTHER_ID" in pages.errors.err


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
