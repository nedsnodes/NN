"""Tests of google_docs_from_files_update against section 15 of docs_system__contract. Git is real, in temporary folders. Google is a fake."""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import stat
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import pytest

from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.docs_system.google_docs_from_files_update import google_docs_from_files_update as program
from nn.pinfo.docs_system.pages_folder_update.page_text import build_server_notice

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


# The text of a fake doc is Markdown, as Google would format it: **bold**, `code`, nested items indented with their mark, [WORDS](ADDRESS).
# Two things are typed characters: a code mark written \\`, and everything in a block between lines of ```.

ADDRESS = "https://docs.google.com/document/d/{}/edit"
LINK = re.compile(r"\[([^][]+)\]\(([^()\s]+)\)")
NESTED = re.compile(r"^ +(?:-|\d+\.) ")
FORMATTED = re.compile(r"(\*\*|\\[`|]|`[^`]*`|\[[^][]+\]\([^()\s]+\)|<br>)")


def with_blocks(text: str) -> list[tuple[str, bool]]:
    """Each line, and whether it belongs to a code block."""
    result, inside = [], False
    for line in text.splitlines():
        fence = line.startswith("```") and "`" not in line[3:]
        result.append((line, inside or fence))
        inside ^= fence
    return result


def as_draft(text: str) -> str:
    """The text as doc_draft_save shows it: without bold, the marks of formatted code and those of nested items, and with the title for a link's address."""

    def link(found: re.Match[str]) -> str:
        words, address = found.groups()
        if address.startswith("mailto:"):
            return words
        return f"[[{words}]]" if address == ADDRESS.format(f"ID_{words}") else found[0]

    def line_of(line: str) -> str:
        line = LINK.sub(link, NESTED.sub("", line)).replace("**", "").replace("<br>", " ")
        return re.sub(r"(?<!\\)`", "", line).replace("\\`", "`")

    return "".join(f"{line if in_block else line_of(line)}\n" for line, in_block in with_blocks(text))


def as_export(text: str, typed_rows: set[str]) -> str:
    """The text as export gives it: with backslashes before marks that were typed, and without the spaces before a typed line."""

    def escaped(words: str) -> str:
        return re.sub(r"([\\`*_~<>|]|\[|\])", r"\\\1", words)

    def formatted(part: str) -> str:
        found = LINK.fullmatch(part)
        return f"[{escaped(found[1])}]({found[2]})" if found else part

    result = ""
    for line, in_block in with_blocks(text):
        if not line.strip():
            continue
        if in_block or line in typed_rows:
            shown = re.sub(r"^(-|\d+(?=\.))", lambda found: "\\-" if found[0] == "-" else f"{found[0]}\\", escaped(line.strip()))
        elif line.startswith("|"):
            shown = "|".join(
                "".join(formatted(part) if at % 2 else escaped(part) for at, part in enumerate(FORMATTED.split(cell))) for cell in re.split(r"(?<!\\)\|", line)
            )
        else:
            shown = "".join(formatted(part) if at % 2 else escaped(part) for at, part in enumerate(FORMATTED.split(line)))
        together = not in_block and line not in typed_rows and re.match(r"\|| *(-|\d+\.) ", line)
        result += shown + ("\n" if together else "\n\n")
    return result


def as_page(text: str) -> list[str]:
    """The lines of a doc or a file in the form of a file (13.2), without what 15.1 leaves aside."""

    def link(found: re.Match[str]) -> str:
        words, address = found.groups()
        title = re.fullmatch(ADDRESS.format("ID_(.*__AA)"), address)
        if not title:
            return found[0]
        return f"[[{words}]]" if words == title[1] else f"{words} ([[{title[1]}]])"

    lines = (
        re.sub(r"^ *(- |\d+\. )?", lambda found: "- " if found[1] else "", LINK.sub(link, line.replace("<br>", " ")))
        for line in text.splitlines()
        if line.strip()
    )
    return ["|---|" if re.fullmatch(r"[|\s:-]+", line) else " ".join(re.sub(r"\\`|[*`]", "", line).split()) for line in lines]


def revision_id(doc: dict[str, Any]) -> str:
    """Which version of the doc this is. Like Google's, the IDs have no order."""
    return hashlib.sha256(f"{doc['title']} {doc['version']}".encode()).hexdigest()[:12]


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
        self.moved = tmp_path / "moved.json"  # the list of pages on the page server
        self.docs: dict[str, dict[str, Any]] = {}
        self.titles: dict[str, str] = {}
        self.drafts: dict[Path, tuple[str, str]] = {}  # each draft's doc and text
        self.messages: list[tuple[str, str]] = []
        self.can_wait: list[bool] = []
        self.undelivered = 0
        self.failing: set[str] = set()  # commands of nn-gdocs, or "a conflict"
        self.unverified = 0  # so many times nn-gdocs deletes a row, but can't confirm it
        self.deleted: list[str] = []  # rows
        self.shown_as: dict[str, str] = {}  # what Google makes of text that is written into a doc
        self.typed_rows: set[str] = set()  # lines of a doc that only look like table rows
        self.linked: dict[str, str] = {}  # the titles of pages that others link, by doc ID
        self.draft_shows = ("\0", "")  # a text of the doc, and what only the draft has in its place
        self.reported: dict[str, datetime] | None = None  # when each doc last changed, as Google reports it if that is out of date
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
        self.docs[doc_id] = {
            "title": title,
            "text": BODY if doc_text is None else doc_text,
            "changed": self.now,
            "version": 1,
            "suggestions": 0,
            "owner": owner,
        }
        self.save(title, COPY.format(title, title) + (f"\n\nOwner: {owner}\n\n" if owner else "\n\n") + BODY)

    def add_linked(self, title: str) -> str:
        """A page that others link. Its home is its doc. Returns the doc's address."""
        self.linked[f"ID_{title}"] = title
        self.save(title, "Rules.\n")
        return ADDRESS.format(f"ID_{title}")

    def give_new_title(self, old: str, new: str) -> None:
        """A page that others link gets a new title."""
        self.linked[f"ID_{old}"] = new
        git(self.folder, "mv", f"{old}.md", f"{new}.md")
        git(self.folder, "commit", "-q", "-m", "A new title")

    def add_moved(self, title: str = PAGE, owner: str | None = "a_manager") -> None:
        self.add(title, owner)
        assert self.run()[0] == 0
        self.calls.clear()

    def edit(self, old: str, new: str, title: str = PAGE) -> None:
        text = self.path(title).read_text(encoding="utf-8")
        assert text.count(old) == 1, old
        self.save(title, text.replace(old, new))

    def doc(self, title: str = PAGE) -> str:
        return self.docs[self.titles[title]]["text"]

    def type(self, old: str, new: str, title: str = PAGE) -> None:
        """Somebody types in the Google Doc."""
        doc = self.docs[self.titles[title]]
        assert old in doc["text"], old
        self.write(doc, doc["text"].replace(old, new))

    def write(self, doc: dict[str, Any], text: str) -> None:
        """Any change of the doc, also a comment, for which the text stays the same."""
        self.now += timedelta(seconds=1)
        doc |= {"text": text, "changed": self.now, "version": doc["version"] + 1}

    def put_back(self) -> None:
        """What pages_folder_update does within seconds with a file that differs from its last commit."""
        for folder in (self.folder, self.closed):
            git(folder, "reset", "-q", "--hard")

    def is_up_to_date(self, title: str = PAGE) -> bool:
        body = self.path(title).read_text(encoding="utf-8").partition("# Rules")[2]
        return as_page(body) == as_page(self.doc(title).partition("# Rules")[2])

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
            text = as_draft(doc["text"]).replace(*self.draft_shows)
            draft.write_text(text, encoding="utf-8")
            self.drafts[draft] = (target, text)
            return {"output_state": "ok", "title": doc["title"], "draft": str(draft), "open_suggestions": doc["suggestions"]}
        if command == "export":
            assert arguments[2:] == ["--pending-suggestions", "exclude"]
            doc = self.docs[target]
            return {"output_state": "ok", "markdown": as_export(doc["text"], self.typed_rows)} | ({"skipped_tabs": doc["tabs"]} if doc.get("tabs") else {})
        if command == "read":
            assert arguments[2:] == ["--outline-only"]
            return {"output_state": "ok", "revision_id": revision_id(self.docs[target])}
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
        assert not any("**" in line for line, in_block in with_blocks(new) if line in added and not in_block), "Google would show the asterisks"
        assert not any("<br>" in line for line in rows("\n".join(added))), "Google would show <br> as text"
        old_lines, new_lines = base.splitlines(), new.splitlines()
        for _, start, end, new_start, new_end in SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_opcodes():
            lost = [line for line in old_lines[start:end] if line not in self.typed_rows]
            if len(rows("\n".join(lost))) > len(rows("\n".join(new_lines[new_start:new_end]))):
                self.refuse(
                    f"can't make {lost}", not_made=[{"line": line, "reason": "a draft can't delete a table row"} for line in old_lines[start:end]], conflicts=[]
                )
        if sum(line.startswith("| ---") for line in new.splitlines()) > sum(line.startswith("| ---") for line in base.splitlines()):
            self.refuse(f"can't make {added}", not_made=[{"line": line, "reason": "a draft can't add a table"} for line in added], conflicts=[])
        for group in re.findall(r"(?:^\|.*\n)+", "".join(f"{line}\n" for line in new_lines if line not in self.typed_rows), re.MULTILINE):
            if not re.search(r"\A.*\n\| ---", group):
                self.refuse(f"can't make {group}", not_made=[{"line": group, "reason": "a new row needs a table row right above it"}], conflicts=[])
        now = as_draft(doc["text"])
        texts = {"now": now, "base": base, "new": new}
        for name, text in texts.items():
            (self.tmp_path / f"{name}.txt").write_text(text, encoding="utf-8")
        merged = subprocess.run(
            ["git", "merge-file", "-p", *(str(self.tmp_path / f"{name}.txt") for name in texts)], capture_output=True, text=True, check=False
        )
        if merged.returncode:
            self.refuse(not_made=[], conflicts=[{"line": "a line that both changed"}])
        text = self.formatted(doc["text"], merged.stdout) if merged.stdout != now else doc["text"]
        for written, shown in self.shown_as.items():
            text = text.replace(written, shown)
        changed, before = text != doc["text"], revision_id(doc)
        if changed:
            self.write(doc, text)
        versions = {"read_revision_id": before if changed else None, "revision_id": revision_id(doc) if changed else None}
        return {"output_state": "applied", "changed": changed, "not_made": [], "conflicts": [], "reasons": [], **versions}

    def formatted(self, old: str, draft: str) -> str:
        """The doc's new text: a line that the draft leaves alone keeps its formatting, and one that it changes keeps its place in a list."""
        old_lines, lines = old.splitlines(), with_blocks(draft)
        result = []
        matcher = SequenceMatcher(None, as_draft(old).splitlines(), [line for line, _ in lines], autojunk=False)
        for what, start, end, new_start, new_end in matcher.get_opcodes():
            if what == "equal":
                result += old_lines[start:end]
                continue
            for at, (line, in_block) in enumerate(lines[new_start:new_end]):
                nested = NESTED.match(old_lines[start + at]) if start + at < end else None
                if not in_block:
                    line = re.sub(r"\[\[(.+?)\]\]", lambda found: f"[{found[1]}]({ADDRESS.format('ID_' + found[1])})", line).replace("`", "\\`")
                result.append(f"{nested[0] if nested and not in_block else ''}{line}")
        return "\n".join(result) + "\n"

    def delete_rows(self, doc_id: str, changes: list[dict[str, Any]]) -> dict[str, Any]:
        doc = self.docs[doc_id]
        lines = doc["text"].splitlines()
        (change,) = changes
        assert change["op"] == "table_row_delete"
        found = [line for line in rows(doc["text"]) if cells(as_draft(line)[:-1]) == change["cells"] and line not in self.typed_rows]
        if len(found) != 1:
            self.refuse(changes=[{"status": "ambiguous" if found else "not_found"}])
        (row,) = found
        lines.remove(row)
        self.deleted.append(as_draft(row)[:-1])
        self.write(doc, "\n".join(lines) + "\n")
        if self.unverified:
            self.unverified -= 1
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
        changed = self.reported or {doc_id: doc["changed"] for doc_id, doc in self.docs.items()}
        pages = {
            doc_id: {"title": doc["title"], "changed_at": changed[doc_id].strftime("%Y-%m-%dT%H:%M:%S.000Z"), "owner": doc["owner"]}
            for doc_id, doc in self.docs.items()
            if doc_id not in self.unknown
        }
        pages |= {doc_id: {"title": title, "changed_at": "2026-12-01T00:00:00.000Z", "owner": "a_manager"} for doc_id, title in self.linked.items()}
        self.pages_state.write_text(json.dumps({"pages": pages}))
        self.steps = 0
        code = self.main(*arguments, **more)
        printed = self.capsys.readouterr()
        output = json.loads(printed.out)
        if all(self.path(title).is_relative_to(self.closed) for title in self.titles):
            assert not words_of_the_page(printed.out + printed.err), "the system's journal would show the page"
        assert (code, output["output_state"]) in ((0, "up_to_date"), (1, "incomplete"), (2, "error"))
        assert bool(output["reasons"]) == (code != 0) and output["changed"] == bool(output.get("updated")), output
        assert code == 2 or arguments or bool(output["not_up_to_date"]) == (code == 1), output
        assert not any(draft.exists() for draft in self.drafts), "a draft of a page was left behind"
        kept = self.state.read_text(encoding="utf-8") if self.state.exists() else ""
        assert not any(words in kept for words in ("rule", "secret", "no_such_page")), "the state has words of a page"
        return code, output

    def main(self, *arguments: str, **more: Any) -> int:
        """Only the program, without the checks of run."""
        paths = {
            "--pages_folder": self.folder,
            "--closed_folder": self.closed,
            "--pages_with_file_as_home": self.list,
            "--pages_state": self.pages_state,
            "--state": self.state,
            "--moved_pages_list": self.moved,
        }
        given: dict[str, Any] = {"run_gdocs": self.run_gdocs, "run_git": self.run_git, "send_message": self.send, "now": lambda: self.now, "lock_wait_s": 0}
        given["state_lock_wait_s"] = 0
        recipients = {"a_manager": "a_manager", "nn-leader": "agent_systems_manager", "a_test_manager": "a_test_manager", "": "pinfo_manager"}
        given["find_owner_recipient"] = recipients.__getitem__
        return program.main([*arguments, *(part for name, path in paths.items() for part in (name, str(path)))], **(given | more))

    def told(self) -> list[str]:
        return [recipient for recipient, _ in self.messages]


@pytest.fixture
def world(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> World:
    return World(tmp_path, capsys)


def words_of_the_page(text: str) -> set[str]:
    return {words for words in ("Middle", "Center", "Second rule", "Rule two", "Last rule", "very last", "worse", "ugly", "good") if words in text}


def says_to_take_the_page_out(message: str) -> bool:
    """Out of the list. If the page has moved before, pages_folder_update would then write the doc's older text over the file."""
    return "out of pages_with_file_as_home" in message


def replacement_id(message: str) -> str:
    (found,) = set(re.findall(r"--replace_typed_text[ =]([\w.:-]*\w)", message))
    return found


# A page moves to its file (15.1), and its doc gets the file's changes (15.2)


def test_a_page_moves_and_then_its_doc_gets_each_change_of_the_file(world: World) -> None:
    world.add()
    before = world.doc()
    code, output = world.run()
    assert (code, output["updated"], world.doc(), set(world.calls)) == (0, [PAGE], before, {"read", "doc_draft_save", "export"})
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
    secret = "Ask for [[some secret words]]."
    world.add(title, doc_text=BODY.replace("Middle.", secret))
    world.edit("Middle.", secret, title)
    for _ in range(2):
        assert world.run()[0] == 0  # which also checks that the state has none of these words
    first = world.path(title).read_text(encoding="utf-8").split("\n")[0]
    assert all(word in first for word in words) and "page_change" in first


@pytest.mark.parametrize("why", ["other text", "other order", "an open suggestion"])
def test_a_page_whose_doc_differs_from_its_file_does_not_move_until_they_agree(world: World, why: str) -> None:
    text = BODY
    texts = {
        "other text": text.replace("Middle.", "Center."),
        "other order": text.replace("Middle.", "X").replace("Last rule.", "Middle.").replace("X", "Last rule."),
    }
    world.add(doc_text=texts.get(why))
    world.add("b__contract")
    doc = world.docs[f"ID_{PAGE}"]
    doc["suggestions"] = int(why == "an open suggestion")
    before = world.path().read_text(encoding="utf-8"), world.doc()
    for _ in range(3):
        code, output = world.run(minutes_later=11)
        assert (code, output["not_up_to_date"]) == (1, [PAGE])
        assert (world.path().read_text(encoding="utf-8"), world.doc()) == before
    ((recipient, message),) = world.messages
    assert recipient == "docs_manager" and (PAGE in message or f"ID_{PAGE}" in message) and says_to_take_the_page_out(message)
    assert "page_change b__contract" in world.path("b__contract").read_text(encoding="utf-8")  # the other page has moved
    doc["suggestions"] = 0
    world.write(doc, text)
    assert world.run()[0] == 0 and "page_change a__contract" in world.path().read_text(encoding="utf-8")


def add_with(world: World, in_file: str, in_doc: str) -> None:
    """A page that has these lines, in the file's form and in the doc's, and has moved."""
    world.add(doc_text=BODY.replace("Middle.", in_doc))
    world.edit("Middle.", in_file)
    before = world.doc()
    assert world.run()[0] == 0 and "page_change a__contract" in world.path().read_text(encoding="utf-8")
    assert world.doc() == before and world.messages == []


def test_lines_that_the_doc_and_the_file_show_in_other_forms_keep_no_page_from_moving_and_stay_as_they_are(world: World) -> None:
    rules, other = world.add_linked("b__AA"), "https://docs.google.com/document/d/SOME_DOC/edit"
    same = f"See [some doc]({other}), a_b [x], or ask [ann@example.com](mailto:ann@example.com).\n\n"
    table = "| Key | Value |\n{}\n| a_b | x<br>y |\n\n"
    in_file = (
        f"{same}Go by the rules ([[b__AA]]), or [[b__AA]].\n\n{table.format('|---|---|')}- Outer.\n  - Nested.\n  - Last.\n\n3. Three.\n3. Four.\n7. Five."
    )
    in_doc = f"{same}Go by [the rules]({rules}), or [b__AA]({rules}).  \n\n{table.format('| --- | --- |')}- Outer.\n  - Nested.\n  - Last.\n\n1. Three.\n2. Four.\n3. Five."
    add_with(world, in_file, in_doc)
    before = world.doc()
    world.edit("  - Nested.", "  - Changed.")
    assert world.run()[0] == 0 and world.messages == [] and world.doc() == before.replace("Nested.", "Changed.")
    world.edit("Go by the rules", "Always go by the rules")
    assert world.run()[0] == 0 and "Always go by" in world.doc() and world.is_up_to_date() and world.messages == []


def test_a_line_with_a_link_gets_its_own_new_words_or_target_into_the_doc(world: World) -> None:
    first, second = world.add_linked("b__AA"), world.add_linked("c__AA")
    world.add_linked("d__AA")
    add_with(world, "Go by the rules ([[b__AA]]).\n\nSee the rules ([[c__AA]]).", f"Go by [the rules]({first}).\n\nSee [the rules]({second}).")
    world.edit("See the rules", "Then see the rules")
    assert world.run()[0] == 0 and world.is_up_to_date() and "Then see" in world.doc()
    world.edit("[[c__AA]]", "[[d__AA]]")
    assert world.run()[0] == 0 and world.is_up_to_date() and "ID_d__AA" in world.doc() and "ID_c__AA" not in world.doc()
    assert f"Go by [the rules]({first})." in world.doc() and world.messages == []


@pytest.mark.parametrize("file_changes_too", [False, True])
def test_the_owner_puts_the_new_title_of_a_linked_page_into_the_file(world: World, file_changes_too: bool) -> None:
    address = world.add_linked("b__AA")
    never_a_page = "Never write [[no_such_page]]."
    add_with(world, f"Go by [[b__AA]].\n\n{never_a_page}", f"Go by [b__AA]({address}).\n\n{never_a_page}")
    world.run()
    world.calls.clear()
    assert world.run()[0] == 0 and world.calls == []
    world.give_new_title("b__AA", "c__AA")
    if file_changes_too:
        world.edit("Last rule.", "The very last rule.")
    before = world.doc()
    assert world.run()[0] == 1 and world.messages == []
    for _ in range(2):
        assert world.run(minutes_later=11)[0] == 1  # Google never reports a change of this doc
    ((recipient, message),) = world.messages
    assert recipient == "a_manager" and "c__AA" in message and world.doc() == before
    world.edit("[[b__AA]]", "b__AA ([[c__AA]])")
    if file_changes_too:
        world.run("--replace_typed_text", replacement_id(message))
    assert world.run()[0] == 0 and address in world.doc() and never_a_page in world.doc()
    assert ("The very last rule." in world.doc()) == file_changes_too
    world.run()
    world.calls.clear()
    assert world.run()[0] == 0 and world.calls == [] and len(world.messages) == 1


TABLE_AT_THE_END = "| Key | Value |\n| --- | --- |\n| x | y |\n"


@pytest.mark.parametrize(
    "above, new",
    [("| ugly | 2 |", "| worst | 3 |"), ("| x | y |", "| z | w |"), ("- Second rule.", "- Third rule.")],
    ids=["a row", "a row at the end", "an item"],
)
def test_a_new_last_row_or_list_item_lands_right_below_the_line_above(world: World, above: str, new: str) -> None:
    world.add(doc_text=BODY.replace("Last rule.\n", TABLE_AT_THE_END))
    world.edit("Last rule.\n", TABLE_AT_THE_END)
    assert world.run()[0] == 0
    world.edit(above, f"{above}\n{new}")
    before = world.doc()
    assert world.run()[0] == 0 and world.messages == []
    assert world.doc() == before.replace(above, f"{above}\n{new}")


def test_a_line_that_starts_with_code_between_three_marks_opens_no_code_block(world: World) -> None:
    add_with(world, "```uv sync``` comes first.", "`uv sync` comes first.")
    world.edit("Last rule.", "The **very** last rule.")
    assert world.run()[0] == 0 and "The very last rule." in world.doc()
    world.edit("comes first.", "comes **before** all.")
    assert world.run()[0] == 0 and "comes before all." in world.doc() and world.is_up_to_date() and world.messages == []


def test_a_code_block_is_written_as_it_stands(world: World) -> None:
    block = "```\n1. one_two\n  - old: **x**\nlast\n```"
    add_with(world, block, block)
    world.edit("  - old: **x**", "  - new: **y**\n  - more: `z`")
    assert world.run()[0] == 0 and world.messages == []
    assert "```\n1. one_two\n  - new: **y**\n  - more: `z`\nlast\n```" in world.doc()


@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize(
    "in_draft",
    [None, ("Middle.\n", ""), ("Middle.\n\nMore.\n", "Middle.\vMore.\n"), ("Middle.\n", "Middle.\n<!-- something that the draft can't show -->\n")],
    ids=["a second tab", "a line less", "a soft line break", "a picture"],
)
def test_a_doc_that_a_draft_cannot_show_whole_neither_moves_nor_is_written(world: World, in_draft: tuple[str, str] | None, moved: bool) -> None:
    world.add(doc_text=BODY.replace("Middle.", "Middle.\n\nMore."))
    world.edit("Middle.", "Middle.\n\nMore.")
    if moved:
        assert world.run()[0] == 0
        world.edit("Last rule.", "The very last rule.")
    before = world.doc(), world.path().read_text(encoding="utf-8")
    doc = world.docs[f"ID_{PAGE}"]
    if in_draft:
        world.draft_shows = in_draft
    else:
        world.write(doc, doc["text"])
        doc["tabs"] = [{"tab_id": "t.1", "title": "Second"}]
    for _ in range(3):
        assert world.run()[0] == 1
    assert (world.doc(), world.path().read_text(encoding="utf-8")) == before and world.told() == ["docs_manager"]


@pytest.mark.parametrize("old, new", [("| z |", "| z, changed |"), ("x<br>y", "x<br>y, changed")])
def test_a_line_break_in_a_changed_row_is_written_as_a_space(world: World, old: str, new: str) -> None:
    table = "| Key | Value |\n| --- | --- |\n| x<br>y | z |"
    add_with(world, table, table)
    world.edit(old, new)
    assert world.run()[0] == 0 and world.is_up_to_date() and "changed" in world.doc()
    world.calls.clear()
    world.run()
    assert world.run()[0] == 0 and world.messages == []


def test_a_reference_that_the_file_gets_after_a_sentence_gets_into_the_doc(world: World) -> None:
    address = world.add_linked("b__AA")
    world.add_moved()
    world.edit("Middle.", "Middle ([[b__AA]]).")
    assert world.run()[0] == 0 and address in world.doc() and world.is_up_to_date() and world.messages == []


@pytest.mark.parametrize("why", ["other text", "an open suggestion", "a second tab", "a picture"])
def test_a_page_that_gets_another_doc_moves_anew(world: World, why: str) -> None:
    world.add_moved()
    old = world.docs[f"ID_{PAGE}"]
    world.type("Middle.", "Middle, typed in the old doc.")
    same = BODY.replace("Middle.", "Center.")
    new = world.docs["NEW"] = {**old, "text": BODY.replace("Last rule.", "Other words.") if why == "other text" else same}
    new |= {"suggestions": int(why == "an open suggestion"), "tabs": [{"tab_id": "t.1", "title": "Second"}] if why == "a second tab" else []}
    if why == "a picture":
        world.draft_shows = ("Center.\n", "Center.\n<!-- something that the draft can't show -->\n")
    world.titles[PAGE] = "NEW"
    world.list.write_text(json.dumps(world.titles))
    world.edit("Middle.", "Center.")
    before = old["text"], new["text"]
    for _ in range(2):
        assert world.run(minutes_later=11)[0] == 1
    assert (old["text"], new["text"]) == before and world.told() == ["docs_manager"]
    assert not says_to_take_the_page_out(world.messages[0][1])
    new |= {"suggestions": 0, "tabs": []}
    world.draft_shows = ("\0", "")
    world.write(new, same)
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
    assert (output["updated"], output["not_up_to_date"]) == (["b__contract"], [PAGE])
    assert "page_change b__contract" in world.path("b__contract").read_text(encoding="utf-8")
    for _ in range(90):
        assert world.run()[0] == 1
    assert world.told() == ["docs_manager"]  # after an hour, and once


def test_a_change_of_nothing_but_marks_stays_in_the_file(world: World) -> None:
    world.add_moved()
    before = world.doc()
    world.edit("- Second rule.", "- **Second** `rule`.")
    assert world.run()[0] == 0 and world.doc() == before and "doc_draft_apply" not in world.calls and world.messages == []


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
    world.add(doc_text=body)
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
    assert world.deleted == [gone] and world.messages == []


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
    world.unverified = 1
    assert world.run()[0] == 0 and world.is_up_to_date() and world.messages == []


def test_after_two_deleted_rows_of_which_one_is_not_confirmed_the_next_run_finishes(world: World) -> None:
    world.add_moved()
    world.edit("| good | 0 |\n", "")
    world.edit("| ugly | 2 |\n", "")
    world.edit("Last rule.", "The very last rule.")
    world.unverified = 1
    world.run()
    assert world.run()[0] == 0 and world.is_up_to_date() and world.messages == []


def test_typed_text_that_only_looks_like_a_row_goes_with_a_real_row(world: World) -> None:
    body = BODY.replace("Middle.", "Middle.\n\n| error | 2 |\n| report | 0 |")
    world.typed_rows = {"| error | 2 |", "| report | 0 |"}
    world.add(doc_text=body)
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
    assert world.run(minutes_later=8)[1]["not_up_to_date"] == [PAGE] and world.messages == []
    for _ in range(3):
        assert world.run(minutes_later=3)[1]["not_up_to_date"] == [PAGE]  # also once the owner has been told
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


@pytest.mark.parametrize("command", ["read", "doc_draft_save", "export", "doc_draft_apply"])
def test_an_id_given_while_nn_gdocs_fails_replaces_the_text_when_it_is_given_again(world: World, command: str) -> None:
    world.add_moved()
    world.type("Middle.", "Center.")
    world.run(minutes_later=11)
    typed, given = world.doc(), ("--replace_typed_text", replacement_id(world.messages[0][1]))
    world.failing = {command}
    code, output = world.run(*given)
    assert code == 1 and world.doc() == typed and "again" in " ".join(output["reasons"])
    world.failing = set()
    assert world.run(*given)[0] == 0 and world.is_up_to_date() and len(world.messages) == 1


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
    assert set(world.calls) <= {"read", "doc_draft_save", "export"} and world.is_up_to_date() and len(world.messages) == 1


def test_the_owner_hears_of_typed_text_that_google_has_not_reported_once_it_has_been_the_same_for_ten_minutes(world: World) -> None:
    world.add_moved()
    world.now += timedelta(hours=1)
    world.reported = {doc_id: doc["changed"] for doc_id, doc in world.docs.items()}
    world.edit("Last rule.", "The very last rule.")
    for old, new in (("Middle.", "Middle, t"), ("Middle, t", "Middle, ty"), ("Middle, ty", "Middle, typed.")):
        world.type(old, new)
        assert world.run(minutes_later=6)[0] == 1 and world.messages == []
    typed = world.doc()
    assert world.run(minutes_later=8)[0] == 1 and world.messages == []
    for _ in range(3):
        assert world.run(minutes_later=3)[0] == 1
    assert world.told() == ["a_manager"] and "Middle, typed." in world.messages[0][1] and world.doc() == typed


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


@pytest.mark.parametrize(
    "typed", ["another line", "another line, beside one in another form", "the same line", "the deleted row's neighbor", "the deleted row"]
)
def test_text_typed_at_any_moment_of_a_run_stays_and_the_owner_hears_of_it(tmp_path: Path, capsys: pytest.CaptureFixture[str], typed: str) -> None:
    old, new = {
        "another line": ("Middle.", "Middle, typed."),
        "another line, beside one in another form": ("Middle.", "Middle, typed."),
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
            if "another form" in typed:
                world.shown_as = {"Rule two.": "Rule 2."}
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
            for minutes in (1, 11, 12):
                world.edit("# Rules\n", f"# Rules\n\nNew line {minutes}.\n")
                world.run(minutes_later=minutes)
                assert "typed" in world.doc() and "New line" not in world.doc(), (number, when)
            world.shown_as = {}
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


@pytest.mark.parametrize("begins_with", ["the move", "a change", "a move to another doc"])
def test_a_change_by_page_change_at_any_moment_of_a_run_reaches_the_doc(tmp_path: Path, capsys: pytest.CaptureFixture[str], begins_with: str) -> None:
    number = changed = 0
    while True:
        number += 1
        assert number < 80, "the program calls Git and Google without end"
        reached = False
        for when in ("before", "after"):
            if begins_with == "a move to another doc" and (number, when) == (1, "before"):
                continue  # the program hasn't read the file yet, so it finds another text in it than in the doc, and the page rightly doesn't move
            world = World(tmp_path / f"{number}_{when}", capsys)
            if begins_with == "the move":
                world.add()
            else:
                world.add_moved()
            if begins_with == "a change":
                full_change(world)
            if begins_with == "a move to another doc":
                world.docs["NEW"] = dict(world.docs[f"ID_{PAGE}"])
                world.titles[PAGE] = "NEW"
                world.list.write_text(json.dumps(world.titles))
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


def change_in_another_form(world: World) -> str:
    """A change of the file, and the form in which Google will show it: a page's bare title becomes a link."""
    shown = f"See [b__AA]({world.add_linked('b__AA')})."
    world.shown_as = {"See b__AA.": shown}
    world.edit("Middle.", "See b__AA.")
    return shown


def test_a_line_that_google_shows_in_another_form_counts_as_the_files_also_after_a_comment(world: World) -> None:
    world.add_moved()
    shown = change_in_another_form(world)
    assert world.run()[0] == 0 and shown in world.doc()
    world.run()
    world.calls.clear()
    assert world.run()[0] == 0 and world.calls == []
    world.edit("- Second rule.", "- Rule two.")
    assert world.run()[0] == 0 and "- Rule two." in world.doc() and shown in world.doc()

    doc = world.docs[f"ID_{PAGE}"]
    world.now += timedelta(days=1)
    world.write(doc, doc["text"])  # a comment
    before = dict(doc)
    for _ in range(3):
        assert world.run(minutes_later=11)[0] == 0
    assert doc == before
    world.edit("Last rule.", "The very last rule.")
    assert world.run()[0] == 0 and "The very last rule." in world.doc() and shown in world.doc() and world.messages == []


def test_the_owner_hears_of_the_new_title_of_a_page_that_the_file_names_without_brackets(world: World) -> None:
    world.add_moved()
    shown = change_in_another_form(world)
    for _ in range(2):
        assert world.run()[0] == 0
    world.calls.clear()
    assert world.run()[0] == 0 and world.calls == []
    world.give_new_title("b__AA", "c__AA")
    assert world.run()[0] == 1 and world.messages == []
    for _ in range(2):
        assert world.run(minutes_later=11)[0] == 1
    ((recipient, message),) = world.messages
    assert recipient == "a_manager" and "c__AA" in message
    world.edit("See b__AA.", "See b__AA ([[c__AA]]).")
    for _ in range(2):
        assert world.run()[0] == 0
    world.calls.clear()
    assert world.run()[0] == 0 and world.calls == [] and shown in world.doc() and len(world.messages) == 1


@pytest.mark.parametrize(
    "why_late, meanwhile",
    [("a new title", "nothing"), ("a new page", "the file changes"), ("a new title", "somebody types")],
)
def test_a_bare_title_that_becomes_known_only_after_the_write_does_not_count_as_typed(world: World, why_late: str, meanwhile: str) -> None:
    address = world.add_linked("b__AA" if why_late == "a new title" else "c__AA")
    doc_id = address.split("/")[-2]
    world.add_moved()
    if why_late == "a new page":
        del world.linked[doc_id]
    shown = f"See [c__AA]({address})."
    world.shown_as = {"See c__AA.": shown}
    world.edit("Middle.", "See c__AA.")
    for _ in range(2):
        assert world.run()[0] == 0 and shown in world.doc()

    world.linked[doc_id] = "c__AA"  # pages_folder_update catches up
    if meanwhile == "somebody types":
        world.type(shown, f"Always {shown}")
        typed = world.doc()
        for _ in range(2):
            assert world.run(minutes_later=11)[0] == 1
        ((recipient, message),) = world.messages
        assert recipient == "a_manager" and "Always" in message and world.doc() == typed
        return
    if meanwhile == "the file changes":
        world.edit("Last rule.", "The very last rule.")
    for _ in range(3):
        assert world.run(minutes_later=11)[0] == 0
    assert shown in world.doc() and ("The very last rule." in world.doc()) == (meanwhile == "the file changes") and world.messages == []
    world.calls.clear()
    assert world.run()[0] == 0 and world.calls == []

    world.linked[doc_id] = "d__AA"  # a title that the file doesn't name
    for _ in range(2):
        assert world.run(minutes_later=11)[0] == 1
    assert world.told() == ["a_manager"] and "d__AA" in world.messages[0][1]


@pytest.mark.parametrize(
    "stopped_by",
    [
        NnGdocsError("timed out", exit_code=2, output={"output_state": "error", "reasons": ["timed out"]}),
        NnGdocsError("not checked", exit_code=1, output={"output_state": "partly_applied", "changed": True, "not_made": [], "reasons": ["not checked"]}),
        Killed(),
    ],
    ids=["nn-gdocs's answer is lost", "nn-gdocs could not check the write", "the program is killed"],
)
def test_docs_manager_hears_of_a_write_that_was_stopped_and_the_owner_does_not(world: World, stopped_by: BaseException) -> None:
    world.add_moved()
    shown = change_in_another_form(world)

    def step(_number: int, when: str) -> None:
        if (world.calls[-1:], when) == (["doc_draft_apply"], "after"):
            world.step = lambda *_: None
            if isinstance(stopped_by, NnGdocsError) and stopped_by.output.get("changed"):  # true versions, which are no proof with exit 1
                doc = world.docs[f"ID_{PAGE}"]
                stopped_by.output |= {"read_revision_id": revision_id(doc | {"version": doc["version"] - 1}), "revision_id": revision_id(doc)}
            raise stopped_by

    world.step = step
    try:
        world.run()
    except Killed:
        world.put_back()
        world.drafts.clear()
    assert shown in world.doc()
    for _ in range(3):
        world.run(minutes_later=11)
    assert world.told() == ["docs_manager"]
    world.shown_as = {}
    world.run("--replace_typed_text", replacement_id(world.messages[0][1]))
    assert world.run()[0] == 0 and world.is_up_to_date() and len(world.messages) == 1


def test_what_somebody_types_after_a_refused_write_goes_to_the_owner(world: World) -> None:
    world.add_moved()
    world.edit("Middle.", "Center.")
    world.failing = {"a conflict"}
    assert world.run()[0] == 1
    world.failing = set()
    world.type("Last rule.", "Last rule, typed.")
    for _ in range(3):
        assert world.run(minutes_later=11)[0] == 1
    assert world.told() == ["a_manager"] and "Last rule, typed." in world.messages[0][1] and "Last rule, typed." in world.doc()


def test_what_somebody_types_after_a_line_in_another_form_goes_to_the_owner(world: World) -> None:
    world.add_moved()
    change_in_another_form(world)
    world.run()
    world.type("Last rule.", "Last rule, typed.")
    world.run(minutes_later=11)
    assert world.told() == ["a_manager"] and "Last rule, typed." in world.messages[0][1] and "Last rule, typed." in world.doc()


@pytest.mark.parametrize(
    "moment, told",
    [
        (("doc_draft_apply", "before"), ["docs_manager"]),
        (("doc_draft_apply", "after"), ["docs_manager"]),
        # docs_manager's message shows a text without what was typed, so the owner gets one that has it
        (("export", "after"), ["docs_manager", "a_manager"]),
        (("read", "before"), ["docs_manager", "a_manager"]),
    ],
    ids=["before the write lands", "after the write", "after the text is read", "before the version is read"],
)
def test_docs_manager_hears_of_what_somebody_types_while_the_program_writes_and_it_stays(world: World, moment: tuple[str, str], told: list[str]) -> None:
    world.add_moved()
    change_in_another_form(world)
    typed: list[bool] = []

    def step(_number: int, when: str) -> None:
        if not typed and "doc_draft_apply" in world.calls and (world.calls[-1], when) == moment:
            typed.append(True)
            world.type("Last rule.", "Last rule, typed.")

    world.step = step
    assert world.run()[0] == 1 and typed
    before = world.doc()
    assert "Last rule, typed." in before
    for number in range(3):
        world.edit("# Rules", f"# Rules\n\nNew line {number}.")
        assert world.run(minutes_later=11)[0] == 1
    assert world.doc() == before and world.told() == told
    assert all("Last rule, typed." in message for recipient, message in world.messages if recipient == "a_manager")
    world.shown_as = {}
    world.run("--replace_typed_text", replacement_id(world.messages[-1][1]))
    assert world.run()[0] == 0 and world.is_up_to_date() and world.told() == told


# What goes wrong (15.4)


@pytest.mark.parametrize("command", ["read", "doc_draft_save", "export", "doc_draft_apply", "doc_change_list_apply", "a conflict"])
def test_a_failed_question_to_google_is_tried_again(world: World, command: str) -> None:
    world.add_moved()
    full_change(world)
    world.failing = {command}
    code, output = world.run()
    assert (code, output["not_up_to_date"]) == (1, [PAGE])
    world.failing = set()
    assert world.run()[0] == 0 and world.is_up_to_date() and world.messages == []


@pytest.mark.parametrize("command", ["read", "doc_draft_save", "export", "doc_draft_apply", "doc_change_list_apply", "a conflict"])
def test_docs_manager_hears_once_of_questions_that_fail_for_an_hour_until_they_work_again(world: World, command: str) -> None:
    body = BODY.replace("Middle.", "".join(f"Line {number}.\n\n" for number in range(4)))
    body = body.replace("| ugly | 2 |\n", "| ugly | 2 |\n" + "".join(f"| row {number} | 0 |\n" for number in range(4)))
    world.add(doc_text=body)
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


@pytest.mark.parametrize("why", ["a damaged list", "a damaged state", "a damaged list of pages on the page server", "the lock is taken"])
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
        {"a damaged list": world.list, "a damaged state": world.state}.get(why, world.moved).write_text("{")
        assert world.run()[0] == 2
    assert {title: (world.doc(title), world.path(title).read_text(encoding="utf-8")) for title in world.titles} == before


def test_a_run_waits_for_the_end_of_another_one_and_then_reads_the_list_of_pages(world: World) -> None:
    leaves = "b__contract"
    for title in (PAGE, leaves):
        world.add_moved(title)
        world.edit("Middle.", "Center.", title)
    before = world.doc(leaves)
    codes: list[int] = []
    seen: list[tuple[int, list[int], int]] = []
    second = threading.Thread(target=lambda: codes.append(world.main(state_lock_wait_s=60)))

    def start_two_more(*_: object) -> None:
        world.step = lambda *_: None
        calls = len(world.calls)
        without_time_to_wait = world.main()
        second.start()
        time.sleep(0.3)
        seen.append((without_time_to_wait, list(codes), len(world.calls) - calls))
        world.list.write_text(json.dumps({PAGE: world.titles[PAGE]}))

    def fail_for_the_page_that_leaves(arguments: list[str], *_more: Any, **_options: Any) -> dict[str, Any]:
        if world.titles[leaves] in arguments:
            raise NnGdocsError("HTTP 503", exit_code=2, output={"output_state": "error", "reasons": ["HTTP 503"]})
        return world.run_gdocs(arguments)

    world.step = start_two_more
    assert world.main(run_gdocs=fail_for_the_page_that_leaves) == 1  # so this page's change is left for the run that waits
    second.join(timeout=60)
    assert seen == [(2, [], 0)]  # neither has asked Google while the first one was at work
    assert codes == [0] and world.is_up_to_date() and world.messages == [] and world.doc(leaves) == before


def test_without_pages_it_does_nothing(world: World) -> None:
    world.list.write_text("{}")
    code, output = world.run()
    assert (code, output["updated"], world.calls, world.messages) == (0, [], [], [])


def put_on_list(world: World, state: str = "moved", google_doc: str = "kept_up_to_date", doc_id: str = f"ID_{PAGE}") -> None:
    """The page is on the page server now."""
    entry = {"doc_id": doc_id, "server_page": "a_page", "state": state, "google_doc": google_doc}
    world.moved.write_text(json.dumps({"server": "http://127.0.0.1:1", "change_command": "change_it TITLE --now", "pages": {PAGE: entry}}))


def copy_from_server(world: World, old: str, new: str) -> str:
    """A commit of moved_pages_update. Returns the whole file."""
    text = world.path().read_text(encoding="utf-8").split("\n", 1)[1].replace(old, new)
    world.save(PAGE, f"{build_server_notice(PAGE, 7, f'change_it {PAGE} --now')}\n{text}")
    return world.path().read_text(encoding="utf-8")


@pytest.mark.parametrize("state", ["moving", "moved"])
def test_the_doc_of_a_page_on_the_page_server_follows_the_file_which_stays_as_it_is(world: World, state: str) -> None:
    world.add_moved()
    put_on_list(world, state)
    text = copy_from_server(world, "Middle.", "Center.")
    world.docs[f"ID_{PAGE}"]["owner"] = "a_test_manager"
    assert world.run()[0] == 0 and "Center." in world.doc()
    world.type("Center.", "Typed by the user.")
    text = copy_from_server(world, "Last rule.", "The very last rule.")
    world.run(minutes_later=3)
    world.run(minutes_later=11)
    ((_, message),) = world.messages
    assert f"change_it {PAGE} --now" in message and "page_change" not in message and "Typed by the user." in world.doc()
    assert "nn-leader" in message  # the way to answer the user, because nn-gdocs refuses a comment in this doc
    assert world.path().read_text(encoding="utf-8") == text == git(world.folder, "show", f"HEAD:{PAGE}.md")


def test_the_frozen_doc_of_a_page_on_the_page_server_is_left_alone(world: World) -> None:
    world.add_moved()
    put_on_list(world, google_doc="frozen")
    before, text = world.doc(), copy_from_server(world, "Middle.", "Center.")
    world.docs[f"ID_{PAGE}"]["owner"] = "a_test_manager"
    code, output = world.run()
    assert (code, output["not_up_to_date"], world.doc(), world.messages) == (0, [], before, [])
    assert git(world.folder, "show", f"HEAD:{PAGE}.md") == text
    world.moved.unlink()
    assert world.run()[0] == 0 and world.is_up_to_date()


def test_a_page_that_moves_to_the_page_server_at_any_moment_of_a_run_keeps_its_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    number = 0
    while True:
        number += 1
        assert number < 80, "the program calls Git and Google without end"
        world = World(tmp_path / str(number), capsys)
        world.add_moved()
        world.docs[f"ID_{PAGE}"]["owner"] = "a_test_manager"
        reached: list[bool] = []
        taken: list[str] = []  # the text that page_home_move sends to the server

        def step(at: int, moment: str, world: World = world, wanted: int = number, reached: list[bool] = reached, taken: list[str] = taken) -> None:
            if (at, moment) != (wanted, "after"):
                return
            reached.append(True)
            put_on_list(world, "moving")
            with (world.folder / ".git/nn_pages_lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return  # page_home_move waits
                taken.append(git(world.folder, "show", f"HEAD:{PAGE}.md"))

        world.step = step
        world.run()
        if not reached:
            break
        assert not taken or taken == [git(world.folder, "show", f"HEAD:{PAGE}.md")], number
    assert number > 3


def test_the_message_on_a_doc_that_the_program_cannot_vouch_for_names_the_command_that_changes_a_page_on_the_page_server(world: World) -> None:
    world.add_moved()
    put_on_list(world)
    shown = f"See [b__AA]({world.add_linked('b__AA')})."
    world.shown_as = {"See b__AA.": shown}
    copy_from_server(world, "Middle.", "See b__AA.")

    def step(_number: int, when: str) -> None:
        if (world.calls[-1:], when) == (["doc_draft_apply"], "after"):
            world.step = lambda *_: None
            raise NnGdocsError("no answer", exit_code=None)

    world.step = step
    world.run()
    for _ in range(3):
        world.run(minutes_later=11)
    ((recipient, message),) = world.messages
    assert recipient == "docs_manager" and shown in world.doc() and replacement_id(message)
    assert f"change_it {PAGE} --now" in message and "page_change" not in message


def test_while_the_two_lists_name_different_docs_for_a_page_neither_is_written(world: World) -> None:
    world.add_moved()
    world.docs["NEW"] = dict(world.docs[f"ID_{PAGE}"])
    put_on_list(world, doc_id="NEW")
    copy_from_server(world, "Middle.", "Center.")
    before = {doc_id: doc["text"] for doc_id, doc in world.docs.items()}
    for _ in range(3):
        code, output = world.run(minutes_later=11)
        assert (code, output["not_up_to_date"]) == (1, [PAGE])
    assert {doc_id: doc["text"] for doc_id, doc in world.docs.items()} == before and world.told() == ["docs_manager"]
    put_on_list(world)
    assert world.run()[0] == 0 and world.is_up_to_date()
