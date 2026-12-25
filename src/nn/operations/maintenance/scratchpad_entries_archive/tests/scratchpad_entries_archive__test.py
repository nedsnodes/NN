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
        self.files = [{"id": "a", "name": "NN alpha__handoff"}, {"id": "b", "name": "NN beta__handoff"}]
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
    paths.config.write_text(json.dumps({**CONFIG, "mac_agents": ["agy", "nn-leader"]}), encoding="utf-8")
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


def test_a_missing_handoff_doc_moves_nothing(paths, capsys):
    world = FakeNnGdocs()
    world.files.pop()
    code, out, _ = _main(paths, world, capsys, "--apply")
    assert code == 2 and "found 0 docs titled 'NN beta__handoff'" in out["reasons"][0]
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
