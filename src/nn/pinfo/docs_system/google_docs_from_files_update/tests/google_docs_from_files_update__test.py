"""Tests of google_docs_from_files_update against section 15 of docs_system__contract. Git is real, in temporary folders. Google is a fake."""

from __future__ import annotations

import fcntl
import json
import re
import stat
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import pytest

from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.docs_system.google_docs_from_files_update import google_docs_from_files_update as program

PAGE, PLAN = "a__contract", "tools__test_plan"
COPY = "(A copy of the Google Doc {}. Never edit this file: change the doc, for example with nn-gdocs doc_change_list_apply {} --changes FILE.)"
BODY = """# Rules

- **First** rule, with `code`.
- Second rule.

| Case | Exit |
| --- | --- |
| good | 0 |
| bad \\| worse | 1 |
| ugly | 2 |

Middle.

## End

Last rule.
"""


class Killed(BaseException):
    """The program is killed at this point."""


def git(folder: Path, *arguments: str) -> str:
    name = ["-c", "user.name=a_manager", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", *name, *arguments], cwd=folder, capture_output=True, text=True, check=True).stdout


def as_draft(text: str) -> str:
    """The text as doc_draft_save shows it: Google has no code marks, and nn-gdocs shows no bold."""
    return text.replace("**", "").replace("`", "")


def cells(row: str) -> list[str]:
    """The text of each cell. In a draft, a bar inside a cell has a backslash."""
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", row)[1:-1]]


def rows(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("|")]


class World:
    """Two folders of pages, their Google Docs, a clock and the program."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        tmp_path.mkdir(exist_ok=True)
        self.tmp_path, self.capsys, self.now = tmp_path, capsys, datetime(2026, 12, 31, 12, tzinfo=UTC)
        self.folder, self.closed = tmp_path / "pages", tmp_path / "closed"
        self.list, self.pages_state, self.state = tmp_path / "home.json", tmp_path / "pages_state.json", tmp_path / "state/state.json"
        self.docs: dict[str, dict[str, Any]] = {}
        self.titles: dict[str, str] = {}
        self.drafts: dict[Path, tuple[str, str]] = {}  # each draft's doc and text
        self.messages: list[tuple[str, str]] = []
        self.can_wait: list[bool] = []
        self.undelivered = 0
        self.failing: set[str] = set()  # commands of nn-gdocs, or "a conflict"
        self.unverified = False  # nn-gdocs deletes a row, but can't confirm it
        self.deleted: list[str] = []  # rows
        self.shown_as: dict[str, str] = {}  # what Google makes of text that is written into a doc
        self.typed_rows: set[str] = set()  # lines of a doc that only look like table rows
        self.unknown: set[str] = set()  # docs that pages_folder_update doesn't know yet
        self.calls: list[str] = []
        self.step: Callable[[int, str], None] = lambda number, when: None  # called before and after each call of nn-gdocs and Git
        self.steps = 0
        for folder in (self.folder, self.closed):
            folder.mkdir()
            git(folder, "init", "-q", "-b", "master")
            git(folder, "commit", "-q", "--allow-empty", "-m", "Empty")

    def path(self, title: str = PAGE) -> Path:
        closed = {"plan": "test_plans", "list": "risky_cases"}.get(title.rpartition("_")[2])
        return self.closed / closed / f"{title}.md" if closed else self.folder / f"{title}.md"

    def save(self, title: str, text: str) -> None:
        """A commit of an agent's, as page_change makes it."""
        path = self.path(title)
        path.parent.mkdir(exist_ok=True)
        path.unlink(missing_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o444)
        root = self.folder if path.parent == self.folder else self.closed
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", f"a_manager: {title}")

    def add(self, title: str = PAGE, owner: str | None = "a_manager", doc_text: str | None = None) -> None:
        """A page that is new in the list. Its doc has the file's text unless doc_text is given."""
        doc_id = f"ID_{title}"
        self.titles[title] = doc_id
        self.list.write_text(json.dumps(self.titles))
        self.docs[doc_id] = {"title": title, "text": as_draft(BODY) if doc_text is None else doc_text, "changed": self.now, "suggestions": 0, "owner": owner}
        self.save(title, COPY.format(title, title) + (f"\n\nOwner: {owner}\n\n" if owner else "\n\n") + BODY)

    def add_moved(self, title: str = PAGE, owner: str | None = "a_manager") -> None:
        self.add(title, owner)
        assert self.run()[0] == 0
        self.calls.clear()

    def edit(self, old: str, new: str, title: str = PAGE) -> None:
        text = self.path(title).read_text(encoding="utf-8")
        assert text.count(old) == 1, old
        self.save(title, text.replace(old, new))

    def doc(self, title: str = PAGE) -> str:
        return self.docs[f"ID_{title}"]["text"]

    def type(self, old: str, new: str, title: str = PAGE) -> None:
        """Somebody types in the Google Doc."""
        doc = self.docs[f"ID_{title}"]
        assert old in doc["text"], old
        self.write(doc, doc["text"].replace(old, new))

    def write(self, doc: dict[str, Any], text: str) -> None:
        self.now += timedelta(seconds=1)
        doc |= {"text": text, "changed": self.now}

    def put_back(self) -> None:
        """What pages_folder_update does within seconds with a file that differs from its last commit."""
        for folder in (self.folder, self.closed):
            git(folder, "reset", "-q", "--hard")

    def is_up_to_date(self, title: str = PAGE) -> bool:
        body = self.path(title).read_text(encoding="utf-8").partition("# Rules")[2]
        return [line for line in as_draft(body).splitlines() if line] == [
            line for line in as_draft(self.doc(title)).partition("# Rules")[2].splitlines() if line
        ]

    # Google

    def run_gdocs(self, arguments: list[str], *_more: Any, **_options: Any) -> dict[str, Any]:
        arguments = [str(argument) for argument in arguments]
        self.calls.append(arguments[0])
        for folder in (self.folder, self.closed):
            with (folder / ".git/nn_pages_lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # fails if the program has the lock while it asks Google
        return self.around(lambda: self.answer(arguments))

    def around(self, call: Callable[[], Any]) -> Any:
        self.steps += 1
        number = self.steps
        self.step(number, "before")
        done = call()
        self.step(number, "after")
        return done

    def answer(self, arguments: list[str]) -> dict[str, Any]:
        command, target = arguments[:2]
        if command in self.failing:
            raise NnGdocsError(f"{command}: HTTP 503", exit_code=2, output={"output_state": "error", "reasons": ["HTTP 503"]})
        if command == "doc_draft_save":
            doc, folder = self.docs[target], Path(arguments[arguments.index("--dir") + 1])
            folder.mkdir(parents=True, exist_ok=True)
            assert any(stat.S_IMODE(place.stat().st_mode) == 0o700 for place in (folder, *folder.parents[:2])), "others can read the draft"
            draft = folder / f"{doc['title']}.md"
            assert not draft.exists(), "nn-gdocs refuses to save over a draft"
            draft.write_text(doc["text"], encoding="utf-8")
            self.drafts[draft] = (target, doc["text"])
            return {"output_state": "ok", "title": doc["title"], "draft": str(draft), "open_suggestions": doc["suggestions"]}
        assert "--from_home_file" in arguments
        if command == "doc_draft_apply":
            return self.apply(Path(target))
        assert command == "doc_change_list_apply", "the program must do nothing else in Google"
        return self.delete_rows(target, json.loads(Path(arguments[arguments.index("--changes") + 1]).read_text(encoding="utf-8")))

    def refuse(self, quoted: str = "", **more: Any) -> dict[str, Any]:
        reason = f"Nothing was written. {quoted}"
        raise NnGdocsError(reason, exit_code=1, output={"output_state": "refused", "changed": False, "reasons": [reason], **more})

    def apply(self, draft: Path) -> dict[str, Any]:
        """Writes the lines that the draft changes and keeps what others have changed since, or nothing if both changed the same line."""
        if "a conflict" in self.failing:
            quoted = "someone changed 'Middle.' to 'Center.'"
            self.refuse(quoted, not_made=[], conflicts=[{"line": "Middle.", "reason": quoted}])
        doc_id, base = self.drafts[draft]
        doc, new = self.docs[doc_id], draft.read_text(encoding="utf-8")
        added = [line for line in new.splitlines() if line not in base.splitlines()]
        assert not any("**" in line for line in added), "Google would show the asterisks"
        old_lines, new_lines = base.splitlines(), new.splitlines()
        for _, start, end, new_start, new_end in SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_opcodes():
            lost = [line for line in old_lines[start:end] if line not in self.typed_rows]
            if len(rows("\n".join(lost))) > len(rows("\n".join(new_lines[new_start:new_end]))):
                self.refuse(
                    f"can't make {lost}", not_made=[{"line": line, "reason": "a draft can't delete a table row"} for line in old_lines[start:end]], conflicts=[]
                )
        if sum(line.startswith("| ---") for line in new.splitlines()) > sum(line.startswith("| ---") for line in base.splitlines()):
            self.refuse(f"can't make {added}", not_made=[{"line": line, "reason": "a draft can't add a table"} for line in added], conflicts=[])
        texts = {"now": doc["text"], "base": base, "new": new}
        for name, text in texts.items():
            (self.tmp_path / f"{name}.txt").write_text(text, encoding="utf-8")
        merged = subprocess.run(
            ["git", "merge-file", "-p", *(str(self.tmp_path / f"{name}.txt") for name in texts)], capture_output=True, text=True, check=False
        )
        if merged.returncode:
            self.refuse(not_made=[], conflicts=[{"line": "a line that both changed"}])
        text = merged.stdout
        for written, shown in self.shown_as.items():
            text = text.replace(written, shown)
        changed = text != doc["text"]
        if changed:
            self.write(doc, text)
        return {"output_state": "applied", "changed": changed, "not_made": [], "conflicts": [], "reasons": []}

    def delete_rows(self, doc_id: str, changes: list[dict[str, Any]]) -> dict[str, Any]:
        doc = self.docs[doc_id]
        lines = doc["text"].splitlines()
        (change,) = changes
        assert change["op"] == "table_row_delete"
        found = [line for line in rows(doc["text"]) if cells(line) == change["cells"] and line not in self.typed_rows]
        if len(found) != 1:
            self.refuse(changes=[{"status": "ambiguous" if found else "not_found"}])
        (row,) = found
        lines.remove(row)
        self.deleted.append(row)
        self.write(doc, "\n".join(lines) + "\n")
        if self.unverified:
            self.refuse(output_state="unverified", changes=[{"status": "unverified"}])
        return {"output_state": "applied", "changed": True, "changes": [{"status": "applied"}], "reasons": []}

    # The program

    def run_git(self, arguments: list[str], folder: Path) -> str:
        return self.around(lambda: git(folder, *arguments))

    def send(self, recipient: str, text: str, can_wait: bool) -> None:
        if self.undelivered:
            self.undelivered -= 1
            raise RuntimeError("not delivered")
        self.messages.append((recipient, text))
        self.can_wait.append(can_wait)

    def run(self, *arguments: str, minutes_later: float = 2, **more: Any) -> tuple[int, dict[str, Any]]:
        """One run, some minutes after the last one. pages_folder_update knows by then what changed in Google."""
        self.now += timedelta(minutes=minutes_later)
        pages = {
            doc_id: {"title": doc["title"], "changed_at": doc["changed"].strftime("%Y-%m-%dT%H:%M:%S.000Z"), "owner": doc["owner"]}
            for doc_id, doc in self.docs.items()
            if doc_id not in self.unknown
        }
        self.pages_state.write_text(json.dumps({"pages": pages}))
        self.steps = 0
        paths = {
            "--pages_folder": self.folder,
            "--closed_folder": self.closed,
            "--pages_with_file_as_home": self.list,
            "--pages_state": self.pages_state,
            "--state": self.state,
        }
        given: dict[str, Any] = {"run_gdocs": self.run_gdocs, "run_git": self.run_git, "send_message": self.send, "now": lambda: self.now, "lock_wait_s": 0}
        recipients = {"a_manager": "a_manager", "nn-leader": "agent_systems_manager", "a_test_manager": "a_test_manager", "": "pinfo_manager"}
        given["find_owner_recipient"] = recipients.__getitem__
        code = program.main([*arguments, *(part for name, path in paths.items() for part in (name, str(path)))], **(given | more))
        printed = self.capsys.readouterr()
        output = json.loads(printed.out)
        if all(self.path(title).is_relative_to(self.closed) for title in self.titles):
            assert not words_of_the_page(printed.out + printed.err), "the system's journal would show the page"
        assert (code, output["output_state"]) in ((0, "up_to_date"), (1, "incomplete"), (2, "error"))
        assert bool(output["reasons"]) == (code != 0) and output["changed"] == bool(output.get("updated")), output
        assert not any(draft.exists() for draft in self.drafts), "a draft of a page was left behind"
        assert not self.state.exists() or "rule" not in self.state.read_text(encoding="utf-8")
        return code, output

    def told(self) -> list[str]:
        return [recipient for recipient, _ in self.messages]


@pytest.fixture
def world(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> World:
    return World(tmp_path, capsys)


def words_of_the_page(text: str) -> set[str]:
    return {words for words in ("Middle", "Center", "Second rule", "Rule two", "Last rule", "very last", "worse", "ugly", "good") if words in text}


def replacement_id(message: str) -> str:
    (found,) = set(re.findall(r"--replace_typed_text[ =]([\w.:-]*\w)", message))
    return found


# A page moves to its file (15.1), and its doc gets the file's changes (15.2)


def test_a_page_moves_and_then_its_doc_gets_each_change_of_the_file(world: World) -> None:
    world.add()
    before = world.doc()
    code, output = world.run()
    assert (code, output["updated"], world.doc(), set(world.calls)) == (0, [PAGE], before, {"doc_draft_save"})
    text = world.path().read_text(encoding="utf-8")
    first, rest = text.split("\n", 1)
    assert "page_change a__contract" in first and "copy of the Google Doc a__contract" not in first
    assert rest == f"\nOwner: a_manager\n\n{BODY}" and stat.S_IMODE(world.path().stat().st_mode) == 0o444
    assert git(world.folder, "log", "-1", "--format=%an").strip() == "google_docs_from_files_update" and git(world.folder, "status", "--porcelain") == ""

    world.edit("- Second rule.", "- Second rule, **now** with `more`.\n- A new rule.")
    world.edit("| ugly | 2 |\n", "| worst | 3 |\n")
    code, output = world.run()
    assert (code, output["updated"], world.is_up_to_date()) == (0, [PAGE], True)
    assert "| worst | 3 |" in world.doc() and "ugly" not in world.doc()
    world.run()
    world.calls.clear()
    assert world.run()[0] == 0
    assert world.calls == world.messages == []  # nothing is new, so nothing is asked of Google


@pytest.mark.parametrize(
    "title, words",
    [(PLAN, ["test_manager", "test_coder"]), ("a_risky_cases__list", ["test_manager"]), ("it's a page__contract", ["'it'\"'\"'s a page__contract'"])],
)
def test_the_first_line_names_the_readers_of_a_test_plan_and_quotes_the_title(world: World, title: str, words: list[str]) -> None:
    world.add_moved(title)
    first = world.path(title).read_text(encoding="utf-8").split("\n")[0]
    assert all(word in first for word in words) and "page_change" in first


@pytest.mark.parametrize("why", ["other text", "other order", "an open suggestion"])
def test_a_page_whose_doc_differs_from_its_file_does_not_move_until_they_agree(world: World, why: str) -> None:
    text = as_draft(BODY)
    texts = {
        "other text": text.replace("Middle.", "Center."),
        "other order": text.replace("Middle.", "X").replace("Last rule.", "Middle.").replace("X", "Last rule."),
    }
    world.add(doc_text=texts.get(why))
    world.add("b__contract")
    doc = world.docs[f"ID_{PAGE}"]
    doc["suggestions"] = int(why == "an open suggestion")
    before = world.path().read_text(encoding="utf-8"), world.doc()
    for _ in range(2):
        assert world.run()[0] == 1
        assert (world.path().read_text(encoding="utf-8"), world.doc()) == before
    ((recipient, message),) = world.messages
    assert recipient == "docs_manager" and (PAGE in message or f"ID_{PAGE}" in message)
    assert "page_change b__contract" in world.path("b__contract").read_text(encoding="utf-8")  # the other page has moved
    doc["suggestions"] = 0
    world.write(doc, text)
    assert world.run()[0] == 0 and "page_change a__contract" in world.path().read_text(encoding="utf-8")


def test_lines_that_a_draft_shows_in_another_form_keep_no_page_from_moving_and_stay_as_they_are(world: World) -> None:
    url = "https://docs.google.com/document/d/SOME_DOC/edit"
    in_file = f"See [some doc]({url}), a \\| b, or ask [ann@example.com](mailto:ann@example.com).\n\nGo by the rules ([[b__AA]]).\n\n| Key | Value |\n| --- | --- |\n| a | x<br>y |\n\n- Outer.\n  - Nested.\n  - Last."
    in_doc = f"See [[some doc]], a | b, or ask ann@example.com.  \nGo by [the rules]({url}).\n\n| Key | Value |\n| --- | --- |\n| a | x y |\n\n- Outer.\nNested.\nLast."
    world.add(doc_text=as_draft(BODY).replace("Middle.", in_doc))
    world.edit("Middle.", in_file)
    before = world.doc()
    assert world.run()[0] == 0 and "page_change a__contract" in world.path().read_text(encoding="utf-8")
    world.edit("  - Nested.", "  - Changed.")
    assert world.run()[0] == 0 and world.messages == []
    assert [line for line in world.doc().splitlines() if line] == [line for line in before.replace("Nested.", "Changed.").splitlines() if line]
    world.edit("Go by the rules", "Always go by the rules")
    assert world.run()[0] == 0 and "Always go by" in world.doc() and world.messages == []


def test_a_reference_that_the_file_gets_after_a_sentence_gets_into_the_doc(world: World) -> None:
    world.add_moved()
    world.edit("Middle.", "Middle ([[b__AA]]).")
    assert world.run()[0] == 0 and "Middle ([[b__AA]])." in world.doc() and world.messages == []


def test_a_page_that_gets_another_doc_moves_anew(world: World) -> None:
    world.add_moved()
    old = world.docs[f"ID_{PAGE}"]
    world.type("Middle.", "Middle, typed in the old doc.")
    new = world.docs["NEW"] = {**old, "text": as_draft(BODY).replace("Last rule.", "Other words.")}
    world.titles[PAGE] = "NEW"
    world.list.write_text(json.dumps(world.titles))
    world.edit("Middle.", "Center.")
    before = old["text"], new["text"]
    for _ in range(2):
        assert world.run(minutes_later=11)[0] == 1
    assert (old["text"], new["text"]) == before and world.told() == ["docs_manager"]
    world.write(new, as_draft(BODY).replace("Middle.", "Center."))
    assert world.run()[0] == 0
    world.edit("Last rule.", "The very last rule.")
    assert world.run()[0] == 0 and "The very last rule." in new["text"] and old["text"] == before[0]
    assert world.told() == ["docs_manager"]


def test_a_page_without_a_file_stops_no_other_page(world: World) -> None:
    world.add()
    world.add("b__contract")
    git(world.folder, "rm", "-q", f"{PAGE}.md")
    git(world.folder, "commit", "-q", "-m", "Gone")
    code, output = world.run()
    assert code == 1 and any(PAGE in reason for reason in output["reasons"]) and world.messages == []
    assert output["updated"] == ["b__contract"] and "page_change b__contract" in world.path("b__contract").read_text(encoding="utf-8")
    for _ in range(90):
        assert world.run()[0] == 1
    assert world.told() == ["docs_manager"]  # after an hour, and once


def test_a_change_of_nothing_but_marks_stays_in_the_file(world: World) -> None:
    world.add_moved()
    before = world.doc()
    world.edit("- Second rule.", "- **Second** `rule`.")
    assert world.run()[0] == 0 and world.doc() == before and set(world.calls) == {"doc_draft_save"} and world.messages == []


def test_a_new_owner_in_drive_stands_in_the_file(world: World) -> None:
    world.add_moved()
    world.docs[f"ID_{PAGE}"]["owner"] = "a_test_manager"
    world.run()
    text = git(world.folder, "show", f"HEAD:{PAGE}.md")
    assert "Owner: a_test_manager\n" in text and "Owner: a_manager" not in text and text == world.path().read_text(encoding="utf-8")
    assert world.is_up_to_date() and world.messages == []


def test_only_what_is_committed_gets_into_the_doc(world: World) -> None:
    world.add_moved()
    world.edit("Middle.", "Center.")
    path = world.path()
    text = path.read_text(encoding="utf-8")
    path.unlink()
    path.write_text(text.replace("Last rule.", "Changed by hand."), encoding="utf-8")
    world.run()
    assert "Center." in world.doc() and "Changed by hand." not in world.doc()


@pytest.mark.parametrize("title", [PAGE, PLAN, "a_risky_cases__list"])
def test_what_nn_gdocs_cannot_make_is_told_once_and_leaves_the_doc_as_it_was(world: World, title: str) -> None:
    world.add_moved(title)
    before = world.doc(title)
    world.edit("Middle.", "Center.\n\n| New | Table |\n| --- | --- |\n| x | y |", title)
    sizes = []
    for _ in range(6):
        assert world.run()[0] == 1
        sizes.append(world.state.stat().st_size)
    assert world.doc(title) == before and world.told() == ["docs_manager"]
    assert sizes[1:] == sizes[1:2] * 5, "the state file grows in each run"
    assert ("Center." in world.messages[0][1]) == (title == PAGE)  # nn-gdocs's reasons quote the page
    world.edit("\n\n| New | Table |\n| --- | --- |\n| x | y |", "", title)
    assert world.run()[0] == 0 and world.is_up_to_date(title) and world.told() == ["docs_manager"]


@pytest.mark.parametrize("title", [PLAN, "a_risky_cases__list"])
def test_a_conflict_that_quotes_a_test_plan_or_risky_cases_shows_nobody_the_words(world: World, title: str) -> None:
    world.add_moved(title)
    world.edit("Middle.", "Center.", title)
    world.failing = {"a conflict"}
    for _ in range(35):
        code, output = world.run()  # which looks at what the program prints
        assert code == 1 and any(title in reason for reason in output["reasons"])
    ((recipient, message),) = world.messages
    assert recipient == "docs_manager" and title in message and not words_of_the_page(message)


def test_a_row_whose_first_cell_stands_twice_never_takes_another_row_with_it(world: World) -> None:
    body = BODY.replace("Middle.", "Middle.\n\n| Other | Exit |\n| --- | --- |\n| good | 7 |\n| fine | 8 |")
    world.add(doc_text=as_draft(body))
    world.edit(BODY, body)
    assert world.run()[0] == 0
    world.edit("| good | 7 |\n", "")
    assert world.run()[0] == 0 and world.is_up_to_date()


@pytest.mark.parametrize(
    "gone, old, new",
    [
        ("| good | 0 |", "| bad \\| worse | 1 |", "| bad \\| worse | 1, as before |"),
        ("| bad \\| worse | 1 |", "| ugly | 2 |", "| ugly | 2, as before |"),
        ("| ugly | 2 |", "| good | 0 |", "| good | 0, as before |"),
        ("| ugly | 2 |", "| bad \\| worse | 1 |", "| bad \\| worse | 1, as before |"),
    ],
)
def test_only_the_row_that_is_gone_is_deleted_when_another_row_changes(world: World, gone: str, old: str, new: str) -> None:
    world.add_moved()
    world.edit(f"{gone}\n", "")
    world.edit(old, new)
    assert world.run()[0] == 0 and world.is_up_to_date()
    assert world.deleted == [as_draft(gone)] and world.messages == []


def test_no_row_is_deleted_when_the_whole_table_is_gone(world: World) -> None:
    world.add_moved()
    before = world.doc()
    table = BODY[BODY.index("| Case") : BODY.index("Middle.")]
    world.edit(table, "")
    for _ in range(2):
        assert world.run()[0] == 1
    assert world.doc() == before and world.deleted == [] and world.told() == ["docs_manager"]


def test_a_deleted_row_that_nn_gdocs_could_not_confirm_stops_nothing(world: World) -> None:
    world.add_moved()
    full_change(world)
    world.unverified = True
    assert world.run()[0] == 0 and world.is_up_to_date() and world.messages == []


def test_typed_text_that_only_looks_like_a_row_goes_with_a_real_row(world: World) -> None:
    body = BODY.replace("Middle.", "Middle.\n\n| error | 2 |\n| report | 0 |")
    world.typed_rows = {"| error | 2 |", "| report | 0 |"}
    world.add(doc_text=as_draft(body))
    world.edit(BODY, body)
    assert world.run()[0] == 0
    world.edit("| ugly | 2 |\n", "")
    world.edit("| error | 2 |\n", "")
    assert world.run()[0] == 0 and world.is_up_to_date() and world.messages == []


def test_a_doc_that_pages_folder_update_does_not_know_yet_stops_no_other_page(world: World) -> None:
    world.add_moved()
    world.add("b__contract")
    world.unknown = {"ID_b__contract"}
    world.edit("Middle.", "Center.")
    assert world.run()[0] != 2 and world.is_up_to_date()


# Somebody typed in the doc (15.3)


def test_the_owner_hears_once_of_typed_text_and_it_stays_until_they_have_replaced_it(world: World) -> None:
    world.add_moved()
    world.type("Middle.", "Middle, as the user typed it.")
    world.edit("Last rule.", "The very last rule.")
    typed = world.doc()
    assert world.run(minutes_later=8)[0] == 1 and world.messages == []
    for _ in range(3):
        assert world.run(minutes_later=3)[0] == 1
    assert world.doc() == typed
    ((recipient, message),) = world.messages
    assert (recipient, world.can_wait) == ("a_manager", [False])
    assert f"[{PAGE}](https://docs.google.com/document/d/ID_{PAGE}" in message and "page_change" in message
    assert all(words in message for words in ("Rules", "Middle.", "Middle, as the user typed it."))

    world.type("Middle, as the user typed it.", "Middle, typed again.")
    world.run("--replace_typed_text", replacement_id(message))
    assert "Middle, typed again." in world.doc()  # the ID stands for the older text
    world.run(minutes_later=11)
    assert world.told() == ["a_manager"] * 2 and "Middle, typed again." in world.messages[1][1]
    world.edit("Middle.", "Middle, typed again, as the owner put it.")
    world.run("--replace_typed_text", replacement_id(world.messages[1][1]))
    world.run()
    assert world.is_up_to_date() and "as the owner put it" in world.doc() and world.run()[0] == 0
    assert len(world.messages) == 2


def test_an_id_that_nobody_was_given_replaces_nothing(world: World) -> None:
    world.add_moved()
    world.type("Middle.", "Center.")
    world.run(minutes_later=11)
    typed = world.doc()
    assert world.run("--replace_typed_text", "0123456789abcdef")[0] == 1
    assert world.doc() == typed


@pytest.mark.parametrize("timer_ran_first", [False, True])
def test_replacing_typed_text_that_the_file_has_by_now_is_a_success(world: World, timer_ran_first: bool) -> None:
    world.add_moved()
    world.type("Middle.", "Center.")
    world.run(minutes_later=11)
    world.edit("Middle.", "Center.")
    if timer_ran_first:
        assert world.run()[0] == 0
    world.calls.clear()
    assert world.run("--replace_typed_text", replacement_id(world.messages[0][1]))[0] == 0
    assert set(world.calls) <= {"doc_draft_save"} and world.is_up_to_date() and len(world.messages) == 1


def test_typed_text_that_is_taken_back_needs_nothing_more(world: World) -> None:
    world.add_moved()
    world.type("Middle.", "Center.")
    assert world.run()[0] == 1
    world.type("Center.", "Middle.")
    assert world.run(minutes_later=20)[0] == 0 and world.messages == []
    world.edit("Last rule.", "The very last rule.")
    assert world.run()[0] == 0 and world.is_up_to_date()


def test_an_open_suggestion_or_a_comment_does_not_count_as_typed(world: World) -> None:
    world.add_moved()
    doc = world.docs[f"ID_{PAGE}"]
    doc["suggestions"] = 1
    world.write(doc, doc["text"])  # Drive's time of the last change moves, and the text without suggestions is the same
    assert world.run()[0] == 0
    world.edit("Middle.", "Center.")
    assert world.run(minutes_later=20)[0] == 0 and world.is_up_to_date() and world.messages == []


@pytest.mark.parametrize(
    "owner, recipient, shown", [("a_manager", "a_manager", False), ("a_test_manager", "a_test_manager", True), (None, "pinfo_manager", False)]
)
def test_the_text_of_a_test_plan_goes_only_to_an_agent_that_may_read_it(world: World, owner: str | None, recipient: str, shown: bool) -> None:
    world.add_moved(PLAN, owner)
    world.type("Middle.", "Middle, as the user typed it.", PLAN)
    world.run(minutes_later=11)
    ((told, message),) = world.messages
    assert told == recipient and PLAN in message and replacement_id(message)
    assert ("as the user typed it" in message) == ("Middle" in message) == shown


def test_a_message_that_does_not_arrive_is_sent_in_the_next_run(world: World) -> None:
    world.add_moved()
    world.type("Middle.", "Center.")
    world.undelivered = 1
    world.run(minutes_later=11)
    assert world.messages == []
    world.run()
    world.run()
    assert world.told() == ["a_manager"]


def full_change(world: World) -> None:
    """A change of the file that deletes a row, which is a write of its own, and changes, adds and deletes lines."""
    world.edit("| good | 0 |\n", "")
    world.edit("- Second rule.", "- Rule two.\n- Rule three.")
    world.edit("Last rule.", "The very last rule.")


@pytest.mark.parametrize("typed", ["another line", "the same line", "the deleted row's neighbor", "the deleted row"])
def test_text_typed_at_any_moment_of_a_run_stays_and_the_owner_hears_of_it(tmp_path: Path, capsys: pytest.CaptureFixture[str], typed: str) -> None:
    old, new = {
        "another line": ("Middle.", "Middle, typed."),
        "the same line": ("rule.\n\n|", "rule, typed.\n\n|"),
        "the deleted row's neighbor": ("| ugly | 2 |", "| ugly | 2, typed |"),
        "the deleted row": ("| good | 0 |", "| good | 0, typed |"),
    }[typed]
    number, seen = 0, 0
    while True:
        number += 1
        assert number < 80, "the program calls Git and Google without end"
        for when in ("before", "after"):
            world = World(tmp_path / f"{number}_{when}", capsys)
            world.add_moved()
            full_change(world)
            has_typed: list[int] = []

            def step(at: int, moment: str, world: World = world, wanted: tuple[int, str] = (number, when), has_typed: list[int] = has_typed) -> None:
                if (at, moment) == wanted and not has_typed:
                    has_typed.append(at)
                    doc = world.docs[f"ID_{PAGE}"]
                    if typed == "the same line" and "Rule three." in doc["text"]:
                        world.type("Rule three.", "Rule three, typed.")
                    elif old in doc["text"]:
                        world.type(old, new)
                    else:
                        has_typed.append(-1)

            world.step = step
            world.run()
            if not has_typed:
                assert seen > 4
                return
            if -1 in has_typed:
                continue
            seen += 1
            world.put_back()
            for minutes in (1, 11, 11):
                world.run(minutes_later=minutes)
                assert "typed" in world.doc(), (number, when)
            # The owner hears of what was typed before the program read the doc, and docs_manager of what was typed while it wrote.
            assert set(world.told()) <= {"a_manager", "docs_manager"}, (number, when, world.messages)
            given = [message for _, message in world.messages if "--replace_typed_text" in message]
            world.run("--replace_typed_text", replacement_id(given[-1]))
            assert world.run()[0] == 0 and world.is_up_to_date(), (number, when)


def test_after_a_stop_at_any_moment_the_next_run_goes_on_and_takes_nothing_for_typed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for begins_with in ("the move", "a change"):
        number = 0
        while True:
            number += 1
            assert number < 80, "the program calls Git and Google without end"
            stopped = 0
            for when in ("before", "after"):
                world = World(tmp_path / f"{begins_with}_{number}_{when}".replace(" ", "_"), capsys)
                if begins_with == "the move":
                    world.add()
                else:
                    world.add_moved()
                    full_change(world)

                def step(at: int, moment: str, wanted: tuple[int, str] = (number, when)) -> None:
                    if (at, moment) == wanted:
                        raise Killed

                world.step = step
                try:
                    world.run()
                except Killed:
                    stopped += 1
                world.step = lambda *_: None
                world.put_back()
                world.drafts.clear()  # a killed program can't delete its draft
                codes = [world.run(minutes_later=minutes)[0] for minutes in (1, 11, 11)]
                assert codes == [0, 0, 0] and world.messages == [], (begins_with, number, when, world.messages)
                assert world.is_up_to_date() and git(world.folder, "status", "--porcelain") == ""
                assert "page_change a__contract" in world.path().read_text(encoding="utf-8")
            if not stopped:
                break
        assert number > 3


@pytest.mark.parametrize("begins_with", ["the move", "a change"])
def test_a_change_by_page_change_at_any_moment_of_a_run_reaches_the_doc(tmp_path: Path, capsys: pytest.CaptureFixture[str], begins_with: str) -> None:
    number = changed = 0
    while True:
        number += 1
        assert number < 80, "the program calls Git and Google without end"
        reached = False
        for when in ("before", "after"):
            world = World(tmp_path / f"{number}_{when}", capsys)
            if begins_with == "the move":
                world.add()
            else:
                world.add_moved()
                full_change(world)
            done: list[int] = []

            def step(at: int, moment: str, world: World = world, wanted: tuple[int, str] = (number, when), done: list[int] = done) -> None:
                if (at, moment) != wanted:
                    return
                done.append(0)
                with (world.folder / ".git/nn_pages_lock").open("a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return  # page_change waits
                    if "page_change a__contract" in world.path().read_text(encoding="utf-8").split("\n")[0]:
                        world.edit("Middle.", "Center.")
                        done.append(1)

            world.step = step
            world.run()
            world.step = lambda *_: None
            reached |= bool(done)
            if 1 not in done:
                world.edit("Middle.", "Center.")
            changed += 1 in done
            world.run()
            assert world.run()[0] == 0 and "Center." in world.doc() and world.is_up_to_date() and world.messages == [], (number, when)
        if not reached:
            break
    assert changed or begins_with == "the move"


def test_docs_manager_hears_of_text_that_google_shows_in_another_form_and_the_owner_does_not(world: World) -> None:
    world.add_moved()
    world.shown_as = {"Center.": "Centre."}
    world.edit("Middle.", "Center.")
    for _ in range(3):
        assert world.run(minutes_later=11)[0] == 1
    world.edit("Last rule.", "The very last rule.")
    world.run()
    assert world.told() == ["docs_manager"] and "Centre." in world.doc() and "The very last rule." not in world.doc()
    world.shown_as = {}
    world.run("--replace_typed_text", replacement_id(world.messages[0][1]))
    assert world.run()[0] == 0 and world.is_up_to_date() and len(world.messages) == 1


def test_what_somebody_types_after_a_line_in_another_form_goes_to_the_owner(world: World) -> None:
    world.add_moved()
    world.shown_as = {"Center.": "Centre."}
    world.edit("Middle.", "Center.")
    world.run()
    world.type("Last rule.", "Last rule, typed.")
    world.run(minutes_later=11)
    assert world.told() == ["docs_manager", "a_manager"] and "Last rule, typed." in world.messages[1][1] and "Last rule, typed." in world.doc()


# What goes wrong (15.4)


@pytest.mark.parametrize("command", ["doc_draft_save", "doc_draft_apply", "doc_change_list_apply", "a conflict"])
def test_a_failed_question_to_google_is_tried_again(world: World, command: str) -> None:
    world.add_moved()
    full_change(world)
    world.failing = {command}
    code, output = world.run()
    assert code == 1 and output["reasons"]
    world.failing = set()
    assert world.run()[0] == 0 and world.is_up_to_date() and world.messages == []


@pytest.mark.parametrize("command", ["doc_draft_save", "doc_draft_apply", "doc_change_list_apply", "a conflict"])
def test_docs_manager_hears_once_of_questions_that_fail_for_an_hour_until_they_work_again(world: World, command: str) -> None:
    body = BODY.replace("Middle.", "".join(f"Line {number}.\n\n" for number in range(4)))
    body = body.replace("| ugly | 2 |\n", "| ugly | 2 |\n" + "".join(f"| row {number} | 0 |\n" for number in range(4)))
    world.add(doc_text=as_draft(body))
    world.edit(BODY, body)
    assert world.run()[0] == 0
    told = []
    for number, minutes in enumerate((50, 50, 180, 180)):  # the first two are too short, and Google works in between
        world.edit(f"| row {number} | 0 |\n", "")
        world.edit(f"Line {number}.", f"Line {number}, changed.")
        world.failing = {command}
        for _ in range(minutes // 2):
            assert world.run()[0] == 1
        told.append(world.told())
        world.failing = set()
        assert world.run()[0] == 0 and world.is_up_to_date()
    assert told == [[], [], ["docs_manager"], ["docs_manager"] * 2]


@pytest.mark.parametrize("why", ["a damaged list", "a damaged state", "the lock is taken"])
def test_when_the_command_cannot_do_its_work_it_writes_nothing(world: World, why: str) -> None:
    world.add_moved()
    world.add("b__contract")
    world.edit("Middle.", "Center.")
    before = {title: (world.doc(title), world.path(title).read_text(encoding="utf-8")) for title in world.titles}
    if why == "the lock is taken":
        world.run_gdocs = lambda *_a, **_b: pytest.fail("Google was asked")  # type: ignore[method-assign]
        with (world.folder / ".git/nn_pages_lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            assert world.run()[0] == 2
    else:
        (world.list if why == "a damaged list" else world.state).write_text("{")
        assert world.run()[0] == 2
    assert {title: (world.doc(title), world.path(title).read_text(encoding="utf-8")) for title in world.titles} == before


def test_without_pages_it_does_nothing(world: World) -> None:
    world.list.write_text("{}")
    code, output = world.run()
    assert (code, output["updated"], world.calls, world.messages) == (0, [], [], [])
