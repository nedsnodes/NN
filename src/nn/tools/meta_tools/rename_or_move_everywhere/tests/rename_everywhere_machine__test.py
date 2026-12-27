"""rename_or_move_everywhere on the machine: agents that aren't parked, a parked agent's files, stopped runs, and undo."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import AGENT, RenameTrial, git, put, snapshot

OLD, NEW = "red_car_manager", "blue_van_manager"


@pytest.fixture
def machine(trial: RenameTrial) -> RenameTrial:
    """Three parked agents, two of them to be renamed, with settings, links and logs that name them."""
    trial.write_names([AGENT, {"old": "old_helper", "new": "new_helper", "kind": "agent"}])
    trial.add_agents(OLD, "old_helper", "green_manager")
    put(trial.home / ".claude/settings.json", {"env": {"HELPER": f"{trial.home}/NN-worktrees/{OLD}/helper"}})
    put(trial.home / ".claude/CLAUDE.md", f"Ask {OLD} or green_manager.\n")
    put(trial.home / ".local/state/NN_logs/tools/runs.log", f"{OLD} ran\n")
    link = trial.home / ".local/bin/car_notes"
    link.parent.mkdir(parents=True)
    link.symlink_to(trial.state_folder / OLD / "notes.txt")
    return trial


def _session(trial: RenameTrial, suffix: str = "", agent: str = OLD) -> None:
    trial.sessions.write_text(f"{agent}{suffix}\n")


def _session_file(trial: RenameTrial) -> None:
    put(trial.state_folder / f"{OLD}-session.json", {"session": 1})


def _branch(trial: RenameTrial) -> None:
    git(trial.home / "NN-worktrees" / OLD, "switch", "--create", "work")


BUSY: dict[str, Callable[[RenameTrial], object]] = {
    "session": _session,
    "park_session": lambda trial: _session(trial, "-park"),
    "quiet_park_session": lambda trial: _session(trial, "-quiet-park"),
    "session_file": _session_file,
    "changed_file": lambda trial: put(trial.home / "NN-worktrees" / OLD / "src/nn/__init__.py", "x = 1\n"),
    "new_file": lambda trial: put(trial.home / "NN-worktrees" / OLD / "new.txt", "new\n"),
    "branch": _branch,
    "only_the_second_agent": lambda trial: _session(trial, agent="old_helper"),
}


@pytest.mark.parametrize("busy", BUSY)
def test_nothing_changes_unless_every_agent_is_parked(machine: RenameTrial, busy: str) -> None:
    BUSY[busy](machine)
    before = snapshot(machine.home)
    result = machine.run("apply_machine", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert ("old_helper" if busy == "only_the_second_agent" else OLD) in " ".join(result["reasons"])
    assert snapshot(machine.home) == before


def _check_renamed(trial: RenameTrial) -> None:
    agents = json.loads(trial.agents_file.read_text())["agents"]
    assert agents == {
        NEW: {"harness": "claude", "note": "entry 0"},
        "new_helper": {"harness": "claude", "note": "entry 1"},
        "green_manager": {"harness": "claude", "note": "entry 2"},
    }
    names = [path for path in snapshot(trial.home) if OLD in path or "old_helper" in path]
    assert names == []
    assert (trial.state_folder / NEW / "notes.txt").read_text() == "a note\n"
    assert (trial.agents_file.with_name(f"{NEW}__instructions.md")).exists()
    assert (trial.home / ".local/bin/car_notes").read_text() == "a note\n"
    settings = json.loads((trial.home / ".claude/settings.json").read_text())
    assert settings["env"]["HELPER"] == f"{trial.home}/NN-worktrees/{NEW}/helper"
    assert (trial.home / ".claude/CLAUDE.md").read_text() == f"Ask {NEW} or green_manager.\n"
    assert (trial.home / ".local/state/NN_logs/tools/runs.log").read_text() == f"{OLD} ran\n"
    worktrees = git(trial.home / "NN", "worktree", "list")
    assert OLD not in worktrees
    for agent in (NEW, "new_helper", "green_manager"):
        folder = trial.home / "NN-worktrees" / agent
        assert str(folder) in worktrees
        assert git(folder, "status", "--porcelain") == ""
        assert json.loads((folder / ".claude/settings.local.json").read_text()) == {"folder": str(folder)}
        assert f"{folder}/src" in (folder / ".venv/bin/python").read_text()
        assert f"{folder}/projects/used/.venv" in (folder / "projects/used/.venv/bin/activate").read_text()
        assert not (folder / "projects/unused/.venv").exists()
    renames = [line.split() for line in trial.agent_renames.read_text().splitlines()]
    assert sorted(line[1:] for line in renames) == [["old_helper", "new_helper"], [OLD, NEW]]


def test_parked_agents_get_their_new_names(machine: RenameTrial) -> None:
    result = machine.run("apply_machine")
    assert (result["output_state"], result["changed"]) == ("applied", True)
    _check_renamed(machine)
    assert "systemctl" not in machine.calls.read_text()
    before = snapshot(machine.home)
    assert machine.run("apply_machine")["changed"] is False
    assert snapshot(machine.home) == before


def test_the_next_run_finishes_a_stopped_one(machine: RenameTrial) -> None:
    machine.uv_fails.write_text("")
    assert machine.run("apply_machine", exit_code=2)["output_state"] == "error"
    machine.uv_fails.unlink()
    assert machine.run("apply_machine")["output_state"] == "applied"
    _check_renamed(machine)


@pytest.mark.parametrize("stopped", [False, True], ids=["complete", "stopped"])
def test_undo_takes_back_a_run(machine: RenameTrial, *, stopped: bool) -> None:
    before = snapshot(machine.home)
    if stopped:
        machine.uv_fails.write_text("")
    machine.run("apply_machine", exit_code=2 if stopped else 0)
    machine.uv_fails.unlink(missing_ok=True)
    assert machine.run("undo")["output_state"] == "undone"
    after = snapshot(machine.home)
    assert {path for path in before if before[path] != after.get(path)} == set()
    assert [path for path in after if NEW in path or "new_helper" in path] == []
    assert OLD in git(machine.home / "NN", "worktree", "list")


def test_undo_keeps_later_changes(machine: RenameTrial) -> None:
    machine.run("apply_machine")
    config = json.loads(machine.agents_file.read_text())
    config["agents"]["green_manager"]["note"] = "changed later"
    config["agents"]["yellow_manager"] = {"harness": "codex"}
    put(machine.agents_file, config)
    put(machine.home / ".claude/CLAUDE.md", f"Never ask {NEW}.\n")
    link = machine.home / ".local/bin/car_notes"
    link.unlink()
    link.symlink_to("/dev/null")
    result = machine.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    agents = json.loads(machine.agents_file.read_text())["agents"]
    assert agents == {
        OLD: {"harness": "claude", "note": "entry 0"},
        "old_helper": {"harness": "claude", "note": "entry 1"},
        "green_manager": {"harness": "claude", "note": "changed later"},
        "yellow_manager": {"harness": "codex"},
    }
    assert (machine.home / ".claude/CLAUDE.md").read_text() == f"Never ask {NEW}.\n"
    assert link.readlink() == Path("/dev/null")
    assert "CLAUDE.md" in str(result["left"])
    assert "car_notes" in str(result["left"])


@pytest.mark.parametrize("kind", ["session", "session_file"])
def test_undo_is_refused_while_a_renamed_agent_runs(machine: RenameTrial, kind: str) -> None:
    machine.run("apply_machine")
    if kind == "session":
        _session(machine, agent=NEW)
    else:
        put(machine.state_folder / f"{NEW}-session.json", {"session": 2})
    before = snapshot(machine.home)
    assert machine.run("undo", exit_code=1)["output_state"] == "refused"
    assert snapshot(machine.home) == before


def test_undo_lists_and_keeps_files_made_under_the_new_name(machine: RenameTrial) -> None:
    machine.run("apply_machine")
    made = [
        put(machine.agents_file.with_name(f"{NEW}__instructions.md.previous"), "made later\n"),
        put(machine.state_folder / f"{NEW}-park.log", "made later\n"),
    ]
    result = machine.run("undo", exit_code=None)
    for path in made:
        assert path.read_text() == "made later\n"
        assert path.name in json.dumps(result)


def test_a_renamed_github_app_is_left_to_a_person(machine: RenameTrial) -> None:
    machine.write_names([AGENT, {"old": "nn-red-car-manager", "new": "nn-blue-van-manager", "kind": "github_app"}])
    config = json.loads(machine.agents_file.read_text())
    config["agents"][OLD]["github_app"] = True
    put(machine.agents_file, config)
    key = put(machine.home / ".config/nedsnodes/github-apps/nn-red-car-manager.json", {"app": "nn-red-car-manager"})
    result = machine.run("apply_machine")
    assert json.loads(machine.agents_file.read_text())["agents"][NEW]["github_app"] is False
    assert "nn-red-car-manager" in str(result["by_hand"])
    assert key.exists()


def _undecided_name(trial: RenameTrial) -> str:
    put(trial.home / ".claude/CLAUDE.md", f"Take my_{OLD}_2.\n")
    return f"my_{OLD}_2"


def _similar_agent(trial: RenameTrial) -> str:
    trial.add_agents(f"{OLD}_two")
    return f"{OLD}_two"


def _file_in_the_way(trial: RenameTrial) -> str:
    return put(trial.agents_file.with_name(f"{NEW}__instructions.md"), "another\n").name


def _folder_in_the_way(trial: RenameTrial) -> str:
    put(trial.state_folder / NEW / "notes.txt", "another\n")
    return NEW


def _worktree_in_the_way(trial: RenameTrial) -> str:
    put(trial.home / "NN-worktrees" / NEW / "notes.txt", "another\n")
    return NEW


@pytest.mark.parametrize("hindrance", [_undecided_name, _similar_agent, _file_in_the_way, _folder_in_the_way, _worktree_in_the_way])
def test_a_hindrance_is_found_before_anything_changes(machine: RenameTrial, hindrance: Callable[[RenameTrial], str]) -> None:
    named = hindrance(machine)
    before = snapshot(machine.home)
    result = machine.run("apply_machine", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert named in " ".join(result["reasons"])
    assert snapshot(machine.home) == before


def test_the_real_home_restarts_the_resume_daemon(machine: RenameTrial) -> None:
    result = machine.run("apply_machine", home_option=False)
    assert result["output_state"] == "applied"
    calls = machine.calls.read_text()
    assert "restart nn-named-agent-resume-daemon.service" in calls
