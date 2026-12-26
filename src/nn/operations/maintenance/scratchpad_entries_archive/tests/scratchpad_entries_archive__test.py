from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from typing import Any

import pytest

from nn.operations.maintenance.scratchpad_entries_archive.scratchpad_entries_archive import (
    ARCHIVE_TITLE_PREFIX,
    ScratchpadArchivePaths,
    run_scratchpad_entries_archive_cli,
)

NOW = datetime(2026, 12, 13, 11, 0, tzinfo=UTC)
ONE = "[2026-12-09 09:00 PST — nn-leader → alpha, beta]"
TWO = "[2026-12-10 09:00 PST — nn-leader → beta]"
THREE = "[2026-12-11 09:00 PST — nn-leader → alpha]"
SCRATCHPAD = f"Intro\n{ONE} one\n{TWO} two\n{THREE} three\n"
CONFIG = {"folder_id": "folder-1", "scratchpad_id": "pad-1", "scratchpad_archive_folder_id": "archive-1", "agents": {"alpha": {}, "beta": {}}}


def _handoff(cursor: str | None) -> str:
    return "Index: x\nStatus: parked" + (f" · Last scratchpad entry handled: {cursor}\n" if cursor else "\n")


class FakeNnGdocs:
    """Answers nn-gdocs read, list-folder, archive-entries and the send tool, and records every command."""

    def __init__(self, *, alpha: str | None = THREE, beta: str | None = TWO, stopped_at: dict[str, str] | None = None, fail: str = "") -> None:
        self.docs = {"pad-1": SCRATCHPAD, "a": _handoff(alpha), "b": _handoff(beta)}
        self.files = [{"id": "a", "name": "alpha__handoff"}, {"id": "b", "name": "beta__handoff"}]
        self.stopped_at = stopped_at
        self.fail = fail
        self.calls: list[list[str]] = []

    def __call__(self, command: list[str], **options: Any) -> subprocess.CompletedProcess:
        arguments = ["send", *command[3:], options["input"]] if command[2] == "nn.agent_systems.named_agents.send_named_agent_message" else command[3:]
        self.calls.append(arguments)
        if arguments[0] in self.fail.split():
            return subprocess.CompletedProcess(command, 2, "{}", f"nn-gdocs: {arguments[0]} broke")
        answers = {
            "read": lambda: {"text": self.docs[arguments[1]]},
            "list-folder": lambda: {"files": self.files},
            "archive-entries": lambda: {
                "output_state": "ok",
                "dry_run": "--apply" not in arguments,
                "changed": True,
                "moved": 1,
                "stopped_at": self.stopped_at,
            },
            "send": lambda: {"output_state": "sent"},
        }
        return subprocess.CompletedProcess(command, 0, json.dumps(answers[arguments[0]]()), "")

    def call(self, name: str) -> list[str] | None:
        return next((call for call in self.calls if call[0] == name), None)


@pytest.fixture
def paths(tmp_path):
    paths = ScratchpadArchivePaths(home=tmp_path)
    paths.config.parent.mkdir(parents=True)
    paths.config.write_text(json.dumps(CONFIG), encoding="utf-8")
    return paths


def _main(paths, world, capsys, *argv: str) -> tuple[int, dict[str, Any], str]:
    code = run_scratchpad_entries_archive_cli(list(argv), paths=paths, run=world, now=lambda: NOW)
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


def _holds(world: FakeNnGdocs) -> list[str]:
    call = world.call("archive-entries") or []
    return [call[i + 1] for i, word in enumerate(call) if word == "--hold-header"]


def test_passes_the_scratchpad_archive_folder_and_prefix_and_previews_by_default(paths, capsys):
    world = FakeNnGdocs()
    code, out, _ = _main(paths, world, capsys)
    expected = ["archive-entries", "pad-1", "--folder", "archive-1", "--archive-title-prefix", ARCHIVE_TITLE_PREFIX, "--min-age-hours", "24.0"]
    assert code == 0 and out["dry_run"] is True and out["held"] == {}
    assert world.call("archive-entries") == expected and world.call("list-folder") == ["list-folder", "folder-1"]
    code, out, _ = _main(paths, world, capsys, "--apply")
    assert code == 0 and out["dry_run"] is False and world.calls[-1] == [*expected, "--apply"]


@pytest.mark.parametrize(
    ("alpha", "beta", "held"),
    [
        (ONE, TWO, {"alpha": THREE}),
        (ONE, ONE, {"alpha": THREE, "beta": TWO}),
        (THREE, None, {"beta": ONE}),  # no cursor: nothing is known to be handled
        ("[2026-12-01 09:00 PST — agy → alpha]", TWO, {"alpha": ONE}),  # an archived cursor: every live entry is after it
    ],
)
def test_holds_the_first_entry_each_agent_has_not_handled(paths, capsys, alpha, beta, held):
    world = FakeNnGdocs(alpha=alpha, beta=beta)
    _, out, _ = _main(paths, world, capsys)
    assert out["held"] == held
    assert _holds(world) == sorted(set(held.values()))


def test_holds_a_mac_agents_entries_for_three_days_whoever_sent_them(paths, capsys):
    paths.config.write_text(json.dumps({**CONFIG, "mac_agents": ["agy"]}), encoding="utf-8")
    world = FakeNnGdocs()
    old, alert, review = (
        "[2026-12-10 02:00 PST — alpha → agy, nn-leader]",
        "[2026-12-10 04:00 PST — alpha-park → nn-leader]",
        "[2026-12-11 10:00 PST — beta → agy]",
    )
    world.docs["pad-1"] = f"{old} too old\n{alert} park failed\n{review} please review\n{THREE} three\n"
    _, out, _ = _main(paths, world, capsys)
    assert out["held"] == {"nn-leader": alert, "agy": review}
    assert _holds(world) == [alert, review]


@pytest.mark.parametrize("mac_agents", [{}, {"mac_agents": []}, {"mac_agents": ["agy"]}], ids=["no mac_agents", "empty", "agy only"])
@pytest.mark.parametrize("sender", ["alpha", "alpha-park", "named-agent-resume-daemon", "nn-leader"])
def test_holds_nn_leaders_entries_even_when_mac_agents_does_not_name_it(paths, capsys, mac_agents, sender):
    paths.config.write_text(json.dumps({**CONFIG, **mac_agents}), encoding="utf-8")
    world = FakeNnGdocs()
    old, first, later = (  # NOW is 2026-12-13 03:00 PST
        "[2026-12-10 02:59 PST — alpha → nn-leader]",
        f"[2026-12-10 03:01 PST — {sender} → nn-leader]",
        "[2026-12-12 10:00 PST — beta → nn-leader]",
    )
    world.docs["pad-1"] = f"{old} a\n{first} b\n{later} c\n{THREE} three\n"
    code, out, _ = _main(paths, world, capsys)
    assert code == 0 and out["held"] == {"nn-leader": first}
    assert _holds(world) == [first]


@pytest.mark.parametrize(
    ("reason", "expected"),
    [("held", "alpha, beta hasn't handled it"), ("pending_suggestion", "Accept or reject"), ("open_comment", "Get the thread resolved")],
)
def test_posts_an_entry_stuck_for_days(paths, capsys, reason, expected):
    world = FakeNnGdocs(alpha=None, beta=None, stopped_at={"header": ONE, "reason": reason})
    code, out, _ = _main(paths, world, capsys, "--apply", "--post-problems")
    assert code == 0 and expected in out["warnings"][0] and ONE in out["warnings"][0]
    post = world.call("send")
    assert post[:5] == ["send", "--from", "scratchpad-entries-archive", "--to", "agent_systems_manager"] and expected in post[-1]


@pytest.mark.parametrize(
    "stopped_at", [None, {"header": ONE, "reason": "too_young"}, {"header": ONE, "reason": "newest_entry"}, {"header": THREE, "reason": "held"}]
)
def test_a_normal_stop_posts_nothing(paths, capsys, stopped_at):
    world = FakeNnGdocs(stopped_at=stopped_at)
    code, out, _ = _main(paths, world, capsys, "--apply", "--post-problems")
    assert code == 0 and out["warnings"] == [] and world.call("send") is None


@pytest.mark.parametrize("command", ["read", "list-folder", "archive-entries"])
def test_a_failed_nn_gdocs_call_is_posted_and_exits_2(paths, capsys, command):
    world = FakeNnGdocs(fail=command)
    code, out, err = _main(paths, world, capsys, "--apply", "--post-problems")
    assert code == 2 and out["output_state"] == "error" and f"nn-gdocs {command} exited 2: nn-gdocs: {command} broke" in out["reasons"][0]
    assert err.startswith("scratchpad_entries_archive: ")
    assert f"{command} broke" in world.call("send")[-1]


def test_a_failure_is_not_posted_without_the_flag(paths, capsys):
    world = FakeNnGdocs(fail="read")
    assert _main(paths, world, capsys)[0] == 2
    assert world.call("send") is None


def test_a_failed_post_is_reported(paths, capsys):
    code, out, _ = _main(paths, FakeNnGdocs(fail="archive-entries send"), capsys, "--post-problems")
    assert code == 2 and "archive-entries broke" in out["reasons"][0] and "couldn't tell agent_systems_manager" in out["reasons"][1]


@pytest.mark.parametrize("old_titled", [["a"], ["b"], ["a", "b"]], ids=" and ".join)
def test_a_handoff_doc_is_read_under_its_old_title_too(paths, capsys, old_titled):
    world = FakeNnGdocs(alpha=ONE, beta=ONE)
    for file in world.files:
        file["name"] = ("NN " if file["id"] in old_titled else "") + file["name"]
    code, out, _ = _main(paths, world, capsys, "--apply")
    assert (code, out["held"]) == (0, {"alpha": THREE, "beta": TWO})


@pytest.mark.parametrize("order", [1, -1])
def test_a_handoff_doc_under_each_title_moves_nothing(paths, capsys, order):
    world = FakeNnGdocs()
    world.docs["old-b"] = world.docs["b"]
    world.files = [*world.files, {"id": "old-b", "name": "NN beta__handoff"}][::order]
    code, out, _ = _main(paths, world, capsys, "--apply")
    assert (code, out["output_state"]) == (2, "error") and "beta" in out["reasons"][0]
    assert world.call("archive-entries") is None


def test_a_missing_handoff_doc_moves_nothing(paths, capsys):
    world = FakeNnGdocs()
    world.files.pop()
    code, out, _ = _main(paths, world, capsys, "--apply")
    assert code == 2 and "beta" in out["reasons"][0]
    assert world.call("archive-entries") is None


@pytest.mark.parametrize("text", ["not json", "[]", json.dumps({**CONFIG, "agents": {}}), json.dumps({**CONFIG, "scratchpad_archive_folder_id": ""})])
def test_an_unusable_config_exits_2(paths, capsys, text):
    paths.config.write_text(text, encoding="utf-8")
    world = FakeNnGdocs()
    code, out, _ = _main(paths, world, capsys, "--apply", "--post-problems")
    assert code == 2 and "nn-agents.json" in out["reasons"][0] and [call[0] for call in world.calls] == ["send"]


def test_a_missing_program_or_bad_json_exits_2(paths, capsys):
    def missing(*_args, **_options):
        raise FileNotFoundError("no nn-gdocs")

    assert "FileNotFoundError" in _main(paths, missing, capsys)[1]["reasons"][0]
    garbled = lambda command, **_options: subprocess.CompletedProcess(command, 0, "oops", "")
    assert "printed no JSON" in _main(paths, garbled, capsys)[1]["reasons"][0]


# --- promises of the contract that the tests above leave out ---


def _entry(day: str, sender: str, to: str, zone: str = " PST") -> str:
    return f"[2026-12-{day}{zone} — {sender} → {to}]"


def _pad(world: FakeNnGdocs, *headers: str) -> None:
    world.docs["pad-1"] = "Intro\n" + "".join(f"{header}\ntext\n" for header in headers)


def test_entries_from_the_agent_itself_a_park_or_the_resume_daemon_do_not_stay(paths, capsys):
    skipped = [_entry("09 09:00", sender, "alpha") for sender in ("alpha", "beta-park", "named-agent-resume-daemon")]
    waiting = _entry("10 09:00", "beta", "alpha")
    world = FakeNnGdocs(alpha=None, beta=None)
    _pad(world, *skipped, waiting)
    assert _main(paths, world, capsys)[1]["held"] == {"alpha": waiting}


def test_a_name_that_only_starts_like_an_agents_is_someone_else(paths, capsys):
    mine = _entry("11 09:00", "beta", "gamma, alpha")
    world = FakeNnGdocs(alpha=None, beta=None)
    _pad(world, _entry("09 09:00", "beta", "alpha-2"), _entry("10 09:00", "beta", "my-alpha"), mine)
    assert _main(paths, world, capsys)[1]["held"] == {"alpha": mine}


@pytest.mark.parametrize(
    ("entry_day", "expected_index"),
    [("12 09:00", 1), ("09 10:00", 0)],  # the Mac rule finds an entry; or it finds none, and the handoff rule holds
)
def test_a_name_in_both_lists_follows_the_mac_rule_when_it_finds_an_entry(paths, capsys, entry_day, expected_index):
    paths.config.write_text(json.dumps({**CONFIG, "mac_agents": ["alpha"]}), encoding="utf-8")
    headers = [_entry("08 09:00", "beta", "alpha"), _entry(entry_day, "alpha", "alpha")]
    world = FakeNnGdocs(alpha=None, beta=None)
    _pad(world, *headers)
    assert _main(paths, world, capsys)[1]["held"] == {"alpha": headers[expected_index]}


@pytest.mark.parametrize(
    ("header", "held"),
    [  # NOW is 2026-12-13 11:00 UTC, so 3 days ago is 2026-12-10 11:00 UTC, or 03:00 PST
        (_entry("10 03:01", "beta", "agy"), True),
        (_entry("10 02:59", "beta", "agy"), False),
        (_entry("10 11:01", "beta", "agy", " UTC"), True),
        (_entry("10 10:59", "beta", "agy", " GMT"), False),
        (_entry("10 04:01", "beta", "agy", " PDT"), True),
        (_entry("10 03:59", "beta", "agy", " PDT"), False),
        (_entry("10 03:01", "beta", "agy", ""), True),
        (_entry("10 03:01", "beta", "agy", " CET"), True),  # any other zone reads as PST
    ],
)
def test_a_mac_agents_entry_stays_for_3_days_in_the_entrys_own_time_zone(paths, capsys, header, held):
    paths.config.write_text(json.dumps({**CONFIG, "mac_agents": ["agy"]}), encoding="utf-8")
    world = FakeNnGdocs()
    _pad(world, header)
    assert _main(paths, world, capsys)[1]["held"] == ({"agy": header} if held else {})


@pytest.mark.parametrize("reason", ["held", "pending_suggestion", "open_comment"])
@pytest.mark.parametrize(("day", "stuck"), [("10 02:59", True), ("10 03:01", False)])
def test_an_entry_is_stuck_from_3_days_on(paths, capsys, reason, day, stuck):
    header = _entry(day, "beta", "alpha")
    world = FakeNnGdocs(alpha=None, stopped_at={"header": header, "reason": reason})
    _pad(world, header)
    code, out, _ = _main(paths, world, capsys, "--post-problems")
    assert (code, out["output_state"]) == (0, "ok")
    assert [header in warning for warning in out["warnings"]] == ([True] if stuck else [])
    assert (world.call("send") is not None) is stuck  # also without --apply


def test_a_stuck_entry_is_sent_in_every_run_but_only_with_post_problems(paths, capsys):
    world = FakeNnGdocs(alpha=None, beta=None, stopped_at={"header": ONE, "reason": "held"})
    assert _main(paths, world, capsys, "--apply")[1]["warnings"] and world.call("send") is None
    for _ in range(2):
        _main(paths, world, capsys, "--apply", "--post-problems")
    assert [call[0] for call in world.calls].count("send") == 2


def test_a_failed_message_about_a_stuck_entry_keeps_the_normal_output(paths, capsys):
    world = FakeNnGdocs(alpha=None, beta=None, stopped_at={"header": ONE, "reason": "held"}, fail="send")
    code, out, _ = _main(paths, world, capsys, "--apply", "--post-problems")
    assert (code, out["output_state"], out["moved"]) == (2, "error", 1)
    assert out["reasons"] and ONE in out["warnings"][0] and out["held"] == {"alpha": ONE, "beta": ONE}


@pytest.mark.parametrize("change", ["two docs", "unreadable doc", "no scratchpad text"])
def test_nothing_moves_when_a_doc_is_doubled_or_unreadable(paths, capsys, change):
    world = FakeNnGdocs()
    if change == "two docs":
        world.files.append({"id": "b", "name": "beta__handoff"})
    run = world
    if change != "two docs":
        doc = "b" if change == "unreadable doc" else "pad-1"

        def run(command, **options):
            if command[3:5] == ["read", doc]:
                return subprocess.CompletedProcess(command, 0, "{}", "") if doc == "pad-1" else subprocess.CompletedProcess(command, 2, "", "gone")
            return world(command, **options)

    code, out, err = _main(paths, run, capsys, "--apply")
    assert (code, out["output_state"]) == (2, "error") and out["reasons"]
    assert world.call("archive-entries") is None
    assert err.startswith("scratchpad_entries_archive") and "Traceback" not in err


@pytest.mark.parametrize("key", ["folder_id", "scratchpad_id", "scratchpad_archive_folder_id", "agents"])
@pytest.mark.parametrize("value", [None, "", 3, []], ids=repr)
def test_each_required_config_value_is_checked_and_named(paths, capsys, key, value):
    config = {**CONFIG, key: value}
    if value is None:
        del config[key]
    paths.config.write_text(json.dumps(config), encoding="utf-8")
    world = FakeNnGdocs()
    code, out, _ = _main(paths, world, capsys, "--apply")
    assert (code, world.calls) == (2, []) and key in out["reasons"][0].replace(str(paths.config), "")


def test_a_missing_config_exits_2(paths, capsys):
    paths.config.unlink()
    code, out, _ = _main(paths, FakeNnGdocs(), capsys, "--apply")
    assert (code, out["output_state"]) == (2, "error") and out["reasons"]


def test_account_and_age_are_passed_on_and_every_field_comes_back_unchanged(paths, capsys):
    world, commands = FakeNnGdocs(), []
    printed = {"output_state": "ok", "moved": 7, "stopped_at": None, "a_new_field": {"x": [1]}}

    def run(command, **options):
        commands.append(command)
        done = world(command, **options)
        return subprocess.CompletedProcess(command, 0, json.dumps(printed), "") if command[3] == "archive-entries" else done

    code, out, _ = _main(paths, run, capsys, "--docs-account", "agy", "--min-age-hours", "-5")
    assert code == 0 and out == {**printed, "held": {}, "warnings": []}
    assert all(command[1:3] == ["--account", "agy"] for command in commands)
    archive = commands[-1]
    assert float(archive[archive.index("--min-age-hours") + 1]) == -5


def test_a_run_writes_no_local_file(paths, capsys, tmp_path):
    world = FakeNnGdocs(alpha=None, stopped_at={"header": ONE, "reason": "held"})
    before = sorted(tmp_path.rglob("*"))
    _main(paths, world, capsys, "--apply", "--post-problems")
    assert sorted(tmp_path.rglob("*")) == before


@pytest.mark.parametrize(("argv", "code"), [(["--min-age-hours", "soon"], 2), (["--min-age", "3"], 2), (["--nope"], 2), (["--help"], 0)])
def test_usage_errors_and_help(capsys, argv, code):
    with pytest.raises(SystemExit) as exit_info:
        run_scratchpad_entries_archive_cli(argv)
    captured = capsys.readouterr()
    assert exit_info.value.code == code and (captured.out == "") is (code == 2)
