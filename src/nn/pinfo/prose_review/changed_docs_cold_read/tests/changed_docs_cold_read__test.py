"""Tests of changed_docs_cold_read. Google Docs, the readers and the messages are fakes; the records and snapshots are real files in a temporary home."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.pinfo.prose_review.changed_docs_cold_read.changed_docs_cold_read import main

NOW = datetime(2026, 12, 20, 13, tzinfo=UTC)
FIRST_READ = "2026-12-01T00:00:00+00:00"
OLD_LINE = "An old line that stays."


class World:
    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.capsys, self.now = home, capsys, NOW
        self.texts: dict[str, str] = {}  # by name; a doc's ID is ID-NAME
        self.owners: dict[str, str] = {}  # tools_manager for every other doc
        self.findings: dict[str, tuple[list[dict], list[dict]]] = {}  # what the readers find: placed and unplaced
        self.failing_docs: set[str] = set()
        self.readers, self.failed_readers, self.cold_read_warnings = ["defect-hunt"], [], []
        self.send_problem: str | None = None
        self.read_docs: list[str] = []
        self.notices: list[tuple[str, str]] = []
        self.snapshots = home / ".local/state/nn-agents/cold_reads"
        self.snapshots.mkdir(parents=True)
        (home / ".config/nn-agents").mkdir(parents=True)
        (home / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"agents": {"tools_manager": {}, "docs_manager": {}}}))

    def add_doc(self, name: str, new_words: int) -> None:
        self.save_snapshot(name, FIRST_READ, OLD_LINE)
        self.texts[name] = "\n".join([OLD_LINE, *(f"New line {name} {number}." for number in range(new_words // 4))])

    def save_snapshot(self, name: str, read_at: str, text: str) -> None:
        (self.snapshots / f"ID-{name}.json").write_text(json.dumps({"doc_id": f"ID-{name}", "read_at": read_at, "text": text}))

    def read_snapshot(self, name: str) -> dict:
        return json.loads((self.snapshots / f"ID-{name}.json").read_text())

    def runner(self, command: list[str], **_: object) -> subprocess.CompletedProcess:
        code, output = self._cold_read(command) if "--doc_change_list_file" in command else self._nn_gdocs(command[3:])
        return subprocess.CompletedProcess(command, code, json.dumps(output), "")

    def _nn_gdocs(self, words: list[str]) -> tuple[int, dict]:
        if words[0] == "list-folder":
            return 0, {
                "files": [{"id": f"ID-{name}", "name": name, "folder": "tools", "mimeType": "application/vnd.google-apps.document"} for name in self.texts]
            }
        if words[0] == "read":
            return 0, {"owner": self.owners.get(words[1].removeprefix("ID-"), "tools_manager")}
        name = words[-1].removeprefix("ID-")
        text = self.texts[name]
        if not (self.snapshots / f"ID-{name}.json").exists():
            return 1, {"output_state": "never", "read_at": None, "text": text, "reasons": []}
        snapshot = self.read_snapshot(name)
        is_due = len(text.split()) - len(snapshot["text"].split()) > 30
        return int(is_due), {"output_state": "changed" if is_due else "current", "read_at": snapshot["read_at"], "text": text, "reasons": []}

    def _cold_read(self, command: list[str]) -> tuple[int, dict]:
        name = command[command.index("--doc") + 1].removeprefix("ID-")
        self.read_docs.append(name)
        if name in self.failing_docs:
            return 2, {}
        changes, unplaced = self.findings.get(name, ([], []))
        Path(command[command.index("--doc_change_list_file") + 1]).write_text(json.dumps([{"op": "comment", "doc": name, **change} for change in changes]))
        self.save_snapshot(name, self.now.isoformat(), self.texts[name])
        return int(bool(changes)), {
            "unplaced": unplaced,
            "header": "Parent: tools__AA · Status: #raw",
            "readers": [{"reader": reader, "output_state": "answered", "cost_usd": 0.2} for reader in self.readers]
            + [{"reader": reader, "output_state": "error", "cost_usd": None} for reader in self.failed_readers],
            "warnings": self.cold_read_warnings,
        }

    def send(self, owner: str, text: str) -> str | None:
        self.notices.append((owner, text))
        return self.send_problem

    def command(self, *argv: str) -> tuple[int, dict]:
        code = main(list(argv), home=self.home, now=lambda: self.now, runner=self.runner, send=self.send)
        return code, json.loads(self.capsys.readouterr().out)

    def run_next_day(self) -> tuple[int, dict]:
        self.now += timedelta(days=1)
        self.read_docs, self.notices = [], []
        return self.command("run")


@pytest.fixture
def world(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setenv("NN_GDOCS_BIN", "nn-gdocs")
    return World(tmp_path, capsys)


def comment(quote: str, *problems: str, start: str = "Cold read: ") -> dict:
    return {"find": quote, "text": "\n\n".join(f"{start}{problem}" for problem in problems)}


def test_a_doc_that_is_due_for_a_day_is_read_and_its_owner_gets_the_findings_worth_a_look(world):
    world.add_doc("a__HLD", 40)
    world.add_doc("b__HLD", 80)
    world.add_doc("current__HLD", 20)
    world.add_doc("tools__AA", 80)  # in changed_docs_cold_read_left_out.json
    world.findings["a__HLD"] = (
        [
            comment("New line a__HLD 1", "Who does this?", 'Bad name: "line".', "Why?"),
            comment(f"3. {OLD_LINE}", "Which line?"),
            comment("Status: #raw", "What is raw?"),
            comment("Parent: tools__AA", "Missing: the owner.", start="Cold read (writing-guide): "),
            comment(OLD_LINE, "Wrong reader: this is for testers.", start="Cold read (writing-guide): "),
            comment("New line a__HLD 2", "b__HLD has no link."),
            comment(f"| {OLD_LINE} | New line a__HLD 0. |", "Which row?"),
        ],
        [
            {"from_writing_guide": False, "anchor": "New line", "problem": "Where is it?", "reason": "occurs 10 times"},
            {"from_writing_guide": False, "anchor": None, "problem": "What is missing?", "reason": "the anchor is empty"},
            {"from_writing_guide": False, "anchor": OLD_LINE, "problem": "Which old line?", "reason": "occurs 2 times"},
            {"from_writing_guide": True, "anchor": OLD_LINE, "problem": "Missing: a heading.", "reason": "occurs 2 times"},
        ],
    )
    assert world.command("run")[0] == 0 and world.read_docs == []

    code, output = world.run_next_day()

    assert code == 1 and output["sent"] == [{"doc": "a__HLD", "owner": "tools_manager", "findings": 8}]
    assert sorted(world.read_docs) == ["a__HLD", "b__HLD"]
    [(owner, notice)] = world.notices
    assert owner == "tools_manager" and "record_taken ID-a__HLD" in notice and "b__HLD" not in notice
    [findings_file] = (world.home / ".local/state/changed_docs_cold_read/findings").iterdir()
    assert str(findings_file) in notice
    assert [finding["text"] for finding in json.loads(findings_file.read_text())] == [
        "Cold read: Who does this?\n\nCold read: Why?",
        "Cold read (writing-guide): Missing: the owner.",
        "Cold read (writing-guide): Wrong reader: this is for testers.",
        "Cold read: Which row?",
        "Where is it?",
        "What is missing?",
        "Missing: a heading.",
    ]


def test_a_run_reads_the_ten_docs_that_changed_most(world):
    for number in range(12):
        world.add_doc(f"doc_{number}__HLD", 40 + 4 * number)
    (world.snapshots / "ID-doc_11__HLD.json").unlink()  # it never had a read
    world.command("run")
    world.run_next_day()
    assert sorted(world.read_docs) == sorted(f"doc_{number}__HLD" for number in range(2, 12))


def test_a_doc_that_its_owner_had_read_in_between_waits_another_day(world):
    world.add_doc("a__HLD", 40)
    world.command("run")
    world.save_snapshot("a__HLD", world.now.isoformat(), OLD_LINE)
    world.run_next_day()
    assert world.read_docs == []
    world.run_next_day()
    assert world.read_docs == ["a__HLD"]


def test_after_record_taken_the_fixes_do_not_make_the_doc_due_again(world):
    world.add_doc("a__HLD", 40)
    world.findings["a__HLD"] = ([comment("New line a__HLD 1", "Who does this?"), comment("New line a__HLD 2", "When?")], [])
    world.command("run")
    world.run_next_day()
    world.texts["a__HLD"] += "\nfix" * 50
    world.run_next_day()
    world.run_next_day()
    assert world.read_docs == []  # its owner hasn't recorded anything yet

    assert world.command("record_taken", "ID-a__HLD", "--taken", "1", "--real_faults", "2")[0] == 1
    assert world.command("record_taken", "ID-a__HLD", "--taken", "2", "--real_faults", "1")[0] == 0

    text_after_fixes = world.texts["a__HLD"]
    assert world.read_snapshot("a__HLD")["text"] == text_after_fixes
    world.texts["a__HLD"] += "\nlater" * 50
    assert world.command("record_taken", "ID-a__HLD", "--taken", "2", "--real_faults", "1")[0] == 0
    assert world.read_snapshot("a__HLD")["text"] == text_after_fixes
    code, report = world.command("taken_report")
    assert code == 0 and [report[key] for key in ("docs_read", "findings_sent", "taken", "real_faults", "not_recorded_yet")] == [1, 2, 2, 1, []]


def test_a_warning_without_a_failed_reader_is_no_failure(world):
    world.add_doc("a__HLD", 40)
    world.cold_read_warnings = ["the live glossary couldn't be read."]
    world.command("run")
    code, output = world.run_next_day()
    assert code == 0 and output["reasons"] == [] and "live glossary" in output["warnings"][0]


def test_when_another_reader_stood_in_the_findings_are_sent_the_run_says_so_and_the_report_keeps_it_apart(world):
    for name in ("a__HLD", "b__HLD"):
        world.add_doc(name, 40)
        world.findings[name] = ([comment(f"New line {name} 1", "Who does this?")], [])
    world.owners["b__HLD"] = "docs_manager"
    world.command("run")
    del world.texts["b__HLD"]
    world.run_next_day()
    world.add_doc("b__HLD", 40)
    world.readers, world.failed_readers, world.cold_read_warnings = ["fast-clarify"], ["defect-hunt"], ["the defect-hunt reader failed (error): no credits."]
    world.run_next_day()
    code, output = world.run_next_day()
    assert code == 2 and [sent["doc"] for sent in output["sent"]] == ["b__HLD"]
    (reason,) = output["reasons"]
    assert "b__HLD" in reason and "no credits" in reason
    world.command("record_taken", "ID-a__HLD", "--taken", "1", "--real_faults", "1")
    world.command("record_taken", "ID-b__HLD", "--taken", "0", "--real_faults", "0")
    teams = world.command("taken_report")[1]["by_readers"]
    assert {team: counts["taken"] for team, counts in teams.items()} == {"defect-hunt": 1, "fast-clarify": 0}


def test_record_taken_leaves_a_newer_read_alone(world):
    world.add_doc("a__HLD", 40)
    world.findings["a__HLD"] = ([comment("New line a__HLD 1", "Who does this?")], [])
    world.command("run")
    world.run_next_day()
    world.save_snapshot("a__HLD", (world.now + timedelta(hours=1)).isoformat(), "What the newer read saw.")
    assert world.command("record_taken", "ID-a__HLD", "--taken", "1", "--real_faults", "0")[0] == 0
    assert world.read_snapshot("a__HLD")["text"] == "What the newer read saw."


def test_a_failed_read_or_notice_is_an_error_and_is_tried_again(world):
    world.add_doc("a__HLD", 40)
    world.add_doc("b__HLD", 40)
    for name in ("a__HLD", "b__HLD"):
        world.findings[name] = ([comment(f"New line {name} 1", "Who does this?")], [])
    world.owners["b__HLD"] = "docs_manager"
    world.failing_docs, world.send_problem = {"a__HLD"}, "no session"
    world.command("run")
    code, output = world.run_next_day()
    assert code == 2 and len(output["reasons"]) == 2

    world.failing_docs, world.send_problem = set(), None
    world.now += timedelta(days=1)
    world.read_docs, world.notices = [], []
    files_before = {path: path.read_bytes() for path in world.home.rglob("*") if path.is_file()}
    code, plan = world.command("run", "--dry_run")
    assert code == 1 and [doc["doc"] for doc in plan["to_read"]] == ["a__HLD"] and plan["to_send"] == ["b__HLD"]
    assert world.notices == [] and {path: path.read_bytes() for path in world.home.rglob("*") if path.is_file()} == files_before

    code, output = world.command("run")
    assert code == 1 and world.read_docs == ["a__HLD"]
    notices = dict(world.notices)
    assert len(world.notices) == 2 and "ID-a__HLD" in notices["tools_manager"] and "ID-b__HLD" in notices["docs_manager"]
    assert "b__HLD" not in notices["tools_manager"] and "a__HLD" not in notices["docs_manager"]
    assert sorted(sent["doc"] for sent in output["sent"]) == ["a__HLD", "b__HLD"]
