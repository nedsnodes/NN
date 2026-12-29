"""report_unusual_events: which places are due, who hears of them, and that a place stays due until its owner has the message (tools__contract, section 18)."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.tools.unusual_events.tests.unusual_events_trial__common import NOW, EventTrial, Json
from nn.tools.unusual_events.unusual_events_report import report_unusual_events

RED, BLUE, GREEN = "red_manager", "blue_manager", "green_manager"
ID, OTHER_ID = "0a" * 16, "0b" * 16
LATER = NOW + timedelta(hours=1)


class ReportTrial:
    """The report with a fake of the program that sends messages."""

    def __init__(self, trial: EventTrial) -> None:
        self.trial, self.add = trial, trial.add
        self.record_file = trial.home / ".local/state/nn-agents/tools_manager/unusual_events_reported.json"
        self.agents_file = trial.home / ".config/nn-agents/nn-agents.json"
        self.agents_file.parent.mkdir(parents=True)
        self.agents_file.write_text(json.dumps({"agents": {name: {} for name in (RED, BLUE, GREEN, "maintenance_manager")}}))
        self.sent: list[tuple[str, str]] = []  # the owner and the text of each message
        self.not_reached = ""

    def send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert command[-4:-1] == ["--from", "unusual-events-report", "--to"]
        assert any("send_named_agent_message" in part for part in command[:-4])
        reached = command[-1] != self.not_reached
        if reached:
            self.sent.append((command[-1], options["input"]))
        answer = json.dumps({"output_state": "sent", "sent": [command[-1]]}) if reached else ""
        return subprocess.CompletedProcess(command, 0 if reached else 1, stdout=answer, stderr="")

    def report(self, now: datetime = NOW, *, dry_run: bool = False) -> tuple[list[Json], dict[str, str]]:
        """The places that it returns, in order of file and ID, and the text that each owner got. No owner gets two."""
        self.sent.clear()
        places = report_unusual_events(paths=self.trial.paths, now=now, run=self.send, dry_run=dry_run)
        texts = dict(self.sent)
        assert len(texts) == len(self.sent)
        return sorted(places, key=lambda place: (place["file"], place["id"])), texts

    @property
    def record(self) -> dict[str, str]:
        return json.loads(self.record_file.read_text()) if self.record_file.exists() else {}

    def write_record(self, text: str) -> None:
        self.record_file.parent.mkdir(parents=True, exist_ok=True)
        self.record_file.write_text(text)


@pytest.fixture
def reports(trial: EventTrial) -> ReportTrial:
    return ReportTrial(trial)


def hours(number: float) -> timedelta:
    return timedelta(hours=number)


def place(owner: str, file: str, events: int = 1, place_id: str = ID) -> Json:
    return {"owner": owner, "id": place_id, "file": file, "events": events}


def test_each_owner_hears_once_of_its_new_places(trial: EventTrial, reports: ReportTrial) -> None:
    trial.add_page("red/red__AA.md", f"Owner: {RED}")
    red, blue, gate = "src/nn/red/car.py", "src/nn/blue/car.py", "src/nn/red/gate.py"
    old = {
        "owner": "",
        "file": red,
        "message": "An old message",
        "line": 555,
        "values": {"car": "old_car"},
        "error": "OldError",
        "error_at": "src/nn/red/old.py:556",
    }
    last = {
        "message": "The red car is late",
        "kind": "file_unusable",
        "function": "start_red_car",
        "line": 417,
        "values": {"wheel": "front_left"},
        "error": "KeyError",
        "error_at": "src/nn/red/wheel.py:418",
        "agent": "red_agent",
        "program": "nn.tools.red_car",
    }
    reports.add(hours(20), **old)
    reports.add(hours(2.5), **old | last)
    reports.add(hours(21), **old)
    reports.add(hours(5), owner=RED, file=blue)
    reports.add(hours(4), owner=BLUE, file=blue, message="The blue car is late")
    reports.add(hours(6), owner="", file=gate, id=OTHER_ID, gate=True, checkout="/var/lib/nn-merge-gate/NN", message="The gate is shut")
    worktree = {"checkout": str(trial.home / "NN-worktrees/red_agent"), "message": "Seen in a worktree"}
    reports.add(hours(1), **old | worktree)
    reports.add(hours(1), id="0c" * 16, file="src/nn/red/worktree.py", **worktree)
    for kind in ("unclear_page", "wrong_code"):  # reader_report tells their owners
        reports.add(hours(1), file=f"src/nn/red/{kind}.py", kind=kind)

    unseen = ("Seen in a worktree", "src/nn/red/worktree.py", "0c" * 16)

    places, texts = reports.report()
    assert places == [place(BLUE, blue, 2), place(RED, red, 3), place(RED, gate, place_id=OTHER_ID)]
    assert texts.keys() == {RED, BLUE}
    values_of_the_last = [str(value) for name, value in last.items() if name != "values"]
    command = "uv run --project ~/NN python -m nn.tools.unusual_events.unusual_events_read --id"
    for words in (*values_of_the_last, "wheel", "front_left", red, "09:30", gate, "The gate is shut", f"{command} {ID}", f"{command} {OTHER_ID}"):
        assert words in texts[RED], words
    assert re.search(r"\b3\b", texts[RED])
    assert blue in texts[BLUE] and "The blue car is late" in texts[BLUE] and f"{command} {ID}" in texts[BLUE]
    assert not [words for words in ("An old message", "555", "old_car", "OldError", "old.py", *unseen, blue) if words in texts[RED]]
    assert not [words for words in (red, gate, *unseen) if words in texts[BLUE]]
    for text in texts.values():
        for what_to_do in ("cause", "ordinary", "outside service"):
            assert what_to_do in text, what_to_do
    record = {f"{ID} {red}", f"{ID} {blue}", f"{OTHER_ID} {gate}"}
    assert reports.record == dict.fromkeys(record, "2027-03-10T12:00:00+00:00")

    assert reports.report(LATER) == ([], {})
    assert reports.record == dict.fromkeys(record, "2027-03-10T12:00:00+00:00")

    reports.add(hours(-0.5), file=red, id="0d" * 16)  # another place in a file with a reported one
    places, texts = reports.report(LATER)
    assert (places, list(texts)) == ([place(RED, red, place_id="0d" * 16)], [RED])
    assert reports.record == dict.fromkeys(record, "2027-03-10T12:00:00+00:00") | {f"{'0d' * 16} {red}": "2027-03-10T13:00:00+00:00"}


REPORT = 15 * 24  # hours ago


@pytest.mark.parametrize(
    ("report", "events", "count"),
    [
        (REPORT, [REPORT - 2 * 24], None),
        (REPORT, [REPORT - 13 * 24 - 23], None),
        (REPORT, [REPORT - 14 * 24 - 1], 1),
        (REPORT, [REPORT - 2 * 24, REPORT - 14 * 24 - 1], 2),
        (3 * 24, [4 * 24], None),
        (None, [13 * 24], 1),
        (None, [15 * 24], None),
    ],
    ids=["2_days_after", "almost_14_days_after", "14_days_after", "both", "before", "new", "too_old"],
)
def test_a_place_is_due_14_days_after_its_last_report(reports: ReportTrial, report: int | None, events: list[int], count: int | None) -> None:
    key, before = f"{ID} src/nn/red/car.py", {}
    if report:
        before = {key: (NOW - hours(report)).isoformat()}
        reports.write_record(json.dumps(before))
    for ago in events:
        reports.add(hours(ago))
    places, texts = reports.report()
    assert places == ([place(RED, "src/nn/red/car.py", count)] if count else [])
    assert list(texts) == ([RED] if count else [])
    assert reports.record == ({key: NOW.isoformat()} if count else before)


def test_a_message_has_the_ten_places_with_the_most_events(reports: ReportTrial) -> None:
    files = {number: f"src/nn/red/car_{number:02}.py" for number in range(1, 13)}
    for number, file in files.items():
        for ago in range(number):
            reports.add(hours(ago + 1), file=file)
    places, texts = reports.report()
    assert places == [place(RED, files[number], number) for number in range(3, 13)]
    assert {number for number, file in files.items() if file in texts[RED]} == set(range(3, 13))
    assert re.search(r"\b2\b[^.\n]*\bmore\b|\bmore\b[^.\n]*\b2\b", texts[RED], re.IGNORECASE)
    assert reports.record.keys() == {f"{ID} {files[number]}" for number in range(3, 13)}

    places, texts = reports.report(LATER)
    assert places == [place(RED, files[number], number) for number in (1, 2)]
    assert {number for number, file in files.items() if file in texts[RED]} == {1, 2}


def test_a_place_stays_due_when_its_owner_is_not_reached(reports: ReportTrial) -> None:
    files = {owner: f"src/nn/{owner}/car.py" for owner in (BLUE, GREEN, RED)}
    for owner, file in files.items():
        reports.add(hours(1), owner=owner, file=file)
    reports.not_reached = GREEN
    with pytest.raises(Exception, match=GREEN):
        reports.report()
    assert sorted(owner for owner, _ in reports.sent) == [BLUE, RED]
    assert reports.record.keys() == {f"{ID} {files[owner]}" for owner in (BLUE, RED)}

    reports.not_reached = ""
    places, texts = reports.report(LATER)
    assert (places, list(texts)) == ([place(GREEN, files[GREEN])], [GREEN])


def test_a_place_of_an_owner_who_is_not_listed_goes_to_maintenance_manager(reports: ReportTrial) -> None:
    files = {"wrong_manager": "src/nn/a_lost/car.py", "maintenance_manager": "src/nn/b_own/car.py", "nn-leader": "src/nn/c_leader/car.py"}
    for owner, file in files.items():
        reports.add(hours(1), owner=owner, file=file)
    places, texts = reports.report()
    assert places == [place("maintenance_manager", file) for file in files.values()]
    assert list(texts) == ["maintenance_manager"]
    assert all(words in texts["maintenance_manager"] for words in (*files.values(), "wrong_manager", "nn-leader"))


@pytest.mark.parametrize("agents", [None, "no JSON"], ids=["missing", "no_json"])
def test_without_the_list_of_agents_the_owner_gets_it_as_named(reports: ReportTrial, agents: str | None) -> None:
    reports.agents_file.unlink()
    if agents:
        reports.agents_file.write_text(agents)
    reports.add(hours(1), owner="wrong_manager")
    places, texts = reports.report()
    assert (places, list(texts)) == ([place("wrong_manager", "src/nn/red/car.py")], ["wrong_manager"])


@pytest.mark.parametrize("what", ["home", "merge_gate", "record_is_a_list", "record_is_no_json"])
def test_nothing_is_sent_when_a_file_can_not_be_used(trial: EventTrial, reports: ReportTrial, what: str) -> None:
    for gate in (False, True):
        reports.add(hours(1), gate=gate, file=f"src/nn/red/{gate}.py")
    file: Path = reports.record_file
    if what.startswith("record"):
        reports.write_record("[]" if what == "record_is_a_list" else "{")
    else:
        file = trial.write(ago=timedelta(days=1), gate=what == "merge_gate")
        file.chmod(0)
    with pytest.raises(Exception, match=re.escape(file.name)):
        reports.report()
    assert reports.sent == []
    if what.startswith("record"):
        assert file.read_text() in ("[]", "{")
    else:
        assert reports.record == {}


def test_a_dry_run_only_says_what_is_due(reports: ReportTrial) -> None:
    reports.add(hours(1))
    reports.add(hours(2), owner=BLUE, file="src/nn/blue/car.py")
    planned, texts = reports.report(dry_run=True)
    assert (texts, reports.record_file.exists()) == ({}, False)
    places, texts = reports.report()
    assert places == planned == [place(BLUE, "src/nn/blue/car.py"), place(RED, "src/nn/red/car.py")]
    assert texts.keys() == {BLUE, RED}


def test_damaged_lines_stop_no_report(trial: EventTrial, reports: ReportTrial) -> None:
    reports.add(hours(1))
    trial.write(*trial.damaged_lines())
    assert reports.report()[0] == [place(RED, "src/nn/red/car.py")]


def test_without_any_events_nothing_is_due(reports: ReportTrial) -> None:
    assert reports.report() == ([], {})
