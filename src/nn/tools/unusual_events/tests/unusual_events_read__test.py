"""unusual_events_read: which events it finds, who owns them, and what it prints. The promises are in tools__contract, section 18."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta

import pytest

from nn.tools.unusual_events.tests.unusual_events_trial__common import NOW, EventTrial, Json
from nn.tools.unusual_events.unusual_events_read.unusual_events_read import run_unusual_events_read_cli

Read = Callable[..., tuple[int, Json]]


@pytest.fixture
def read(trial: EventTrial, capsys: pytest.CaptureFixture[str]) -> Read:
    """Run the command. Gives the exit code and the JSON that it prints."""

    def run(*arguments: str) -> tuple[int, Json]:
        capsys.readouterr()
        code = run_unusual_events_read_cli(list(arguments), paths=trial.paths, now=NOW)
        return code, json.loads(capsys.readouterr().out)

    return run


def test_the_newest_events_of_both_folders_come_first(trial: EventTrial, read: Read) -> None:
    newest = trial.add(timedelta(hours=1), session="5e55-red", kind="unexpected", values={"car": "red_one"})
    third = trial.add(timedelta(hours=5), checkout=str(trial.home / "NN-worktrees/red_agent"))
    second = trial.add(timedelta(hours=3), gate=True, session="5e55-blue")
    trial.add(timedelta(hours=26), kind="unexpected")
    trial.add(timedelta(hours=50))
    trial.add(timedelta(days=13, hours=23))
    trial.add(timedelta(days=14, hours=1), kind="other")
    trial.write(*trial.damaged_lines())

    command = "uv run --project ~/NN python -m nn.operations.maintenance.transcript_part_read"
    expected = [
        newest | {"transcript": f"{command} 5e55-red --start 2027-03-10T10:58:00Z --end 2027-03-10T11:01:00Z"},
        second | {"transcript": f"{command} 5e55-blue --start 2027-03-10T08:58:00Z --end 2027-03-10T09:01:00Z"},
        third | {"transcript": ""},
    ]
    code, out = read("--limit", "3")
    assert (code, out["output_state"], out["total"], out["kinds"]) == (0, "found", 6, {"unexpected": 2, "warning": 4})
    assert out["events"] == expected
    assert out["unreadable_lines"] == 5
    code, out = read("--days", "15")
    assert (code, out["total"], out["kinds"]) == (0, 7, {"unexpected": 2, "warning": 4, "other": 1})
    assert len(out["events"]) == 7


def test_the_owner_is_named_in_the_event_or_on_the_nearest_page(trial: EventTrial, read: Read) -> None:
    trial.add_page("red/red__AA.md", "Owner: red_manager")
    trial.add_page("blue/blue__AA.md", "Owner: blue\\_manager")
    trial.add_page("blue/silent/silent__AA.md", "Related: blue")
    trial.add_page("green/a_first__AA.md", "Owner: wrong_manager")
    trial.add_page("green/green__AA.md", "Owner: green_manager")
    (trial.checkout / "src/nn/blue/cars/old").mkdir(parents=True)
    owners = {
        "src/nn/red/car.py": "red_manager",
        "src/nn/blue/cars/old/car.py": "blue_manager",
        "src/nn/green/car.py": "green_manager",
        "src/nn/red/gone/car.py": "red_manager",
        "src/nn/blue/silent/car.py": "maintenance_manager",
        "src/nn/common/car.py": "maintenance_manager",
        "/elsewhere/car.py": "maintenance_manager",
    }
    for file in owners:
        trial.add(timedelta(hours=1), owner="", file=file)
    trial.add(timedelta(hours=1), owner="named_manager", file="src/nn/red/named.py")
    _, out = read()
    assert {event["file"]: event["owner"] for event in out["events"]} == owners | {"src/nn/red/named.py": "named_manager"}


@pytest.mark.parametrize(
    ("filters", "found"),
    [
        (["--agent", "red_agent"], "red"),
        (["--agent", "red_a"], ""),
        (["--program", "nn.tools.red"], "red"),
        (["--program", "nn.tools"], ""),
        (["--kind", "old_kind"], "red"),  # it isn't in EVENT_KINDS
        (["--kind", "old"], ""),
        (["--owner", "red_manager"], "red"),
        (["--owner", "red_man"], ""),
        (["--owner", "page_manager"], "page"),
        (["--session", "5e55-red"], "red"),
        (["--session", "55-red"], ""),
        (["--run", "a1b2"], "red"),
        (["--run", "1b2"], ""),
        (["--id", "red"], "red"),
        (["--id", "ed"], ""),
        (["--agent", "red_agent", "--run", "a1b2c3"], "red"),
        (["--agent", "red_agent", "--run", "d4"], ""),
    ],
    ids=" ".join,
)
def test_an_event_is_found_when_it_fits_every_filter(trial: EventTrial, read: Read, filters: list[str], found: str) -> None:
    trial.add_page("page/page__AA.md", "Owner: page_manager")
    red = {"agent": "red_agent", "session": "5e55-red-one", "run": "a1b2c3", "program": "nn.tools.red", "kind": "old_kind"}
    trial.add(timedelta(hours=1), id="red1", **red)
    trial.add(timedelta(hours=2), id="page", owner="", file="src/nn/page/car.py", run="d4e5f6")
    code, out = read(*filters)
    assert [event["id"].rstrip("1") for event in out["events"]] == ([found] if found else [])
    assert (code, out["total"]) == ((0, 1) if found else (1, 0))


@pytest.mark.parametrize("has_events", [True, False], ids=["none_fits", "no_folder"])
def test_nothing_found(trial: EventTrial, read: Read, has_events: bool) -> None:
    if has_events:
        trial.add(timedelta(hours=1))
    code, out = read("--agent", "nobody")
    assert (code, out["output_state"], out["total"], out["events"], out["kinds"]) == (1, "not_found", 0, [], {})


@pytest.mark.parametrize("gate", [False, True], ids=["home", "merge_gate"])
def test_a_file_that_can_not_be_read_is_an_error(trial: EventTrial, read: Read, gate: bool) -> None:
    trial.add(timedelta(hours=1), gate=not gate)
    file = trial.write(ago=timedelta(days=1), gate=gate)
    file.chmod(0)
    code, out = read()
    assert (code, out["output_state"]) == (2, "error")
    assert any(file.name in reason for reason in out["reasons"]), out
