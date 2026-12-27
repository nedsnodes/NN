"""rename_or_move_everywhere on the machine: agents that aren't parked, a parked agent's files, stopped runs, and undo."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import AGENT, AGENTS_DOC, Json, RenameTrial, git, put, snapshot

OLD, NEW = "red_car_manager", "blue_van_manager"
CLAUDE = {"github_account": "nn-claude", "harness": "claude"}
NO_NETWORK = "echo no network >&2; exit 1"


@pytest.fixture
def machine(trial: RenameTrial) -> RenameTrial:
    """Three parked agents, two of them to be renamed, with settings, links and logs that name them."""
    trial.write_names([AGENT, {"old": "old_helper", "new": "new_helper", "kind": "agent"}])
    trial.add_agents(OLD, "old_helper", "green_manager")
    put(trial.home / ".claude/settings.json", {"env": {"HELPER": f"{trial.home}/NN-worktrees/{OLD}/helper"}})
    put(trial.home / ".config/nn-agents/notes.txt", f"Ask {OLD} or green_manager.\n")
    put(trial.home / ".claude/CLAUDE.md", f"Exported: ask {OLD}.\n")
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


def _check_environments(folder: Path) -> None:
    """The .venv of the worktree, and of the project that had one, belong to this folder."""
    assert f"{folder}/src" in (folder / ".venv/bin/python").read_text()
    assert f"{folder}/projects/used/.venv" in (folder / "projects/used/.venv/bin/activate").read_text()
    assert not (folder / "projects/unused/.venv").exists()


def _check_renamed(trial: RenameTrial) -> None:
    agents = json.loads(trial.agents_file.read_text())["agents"]
    assert agents == {
        NEW: {**CLAUDE, "note": "entry 0"},
        "new_helper": {**CLAUDE, "note": "entry 1"},
        "green_manager": {**CLAUDE, "note": "entry 2"},
    }
    names = [path for path in snapshot(trial.home) if OLD in path or "old_helper" in path]
    assert names == []
    assert (trial.state_folder / NEW / "notes.txt").read_text() == "a note\n"
    assert (trial.agents_file.with_name(f"{NEW}__instructions.md")).exists()
    assert (trial.home / ".local/bin/car_notes").read_text() == "a note\n"
    settings = json.loads((trial.home / ".claude/settings.json").read_text())
    assert settings["env"]["HELPER"] == f"{trial.home}/NN-worktrees/{NEW}/helper"
    assert (trial.home / ".config/nn-agents/notes.txt").read_text() == f"Ask {NEW} or green_manager.\n"
    assert (trial.home / ".claude/CLAUDE.md").read_text() == f"Exported: ask {OLD}.\n"
    assert (trial.home / ".local/state/NN_logs/tools/runs.log").read_text() == f"{OLD} ran\n"
    worktrees = git(trial.home / "NN", "worktree", "list")
    assert OLD not in worktrees
    for agent in (NEW, "new_helper", "green_manager"):
        folder = trial.home / "NN-worktrees" / agent
        assert str(folder) in worktrees
        assert git(folder, "status", "--porcelain") == ""
        assert json.loads((folder / ".claude/settings.local.json").read_text()) == {"folder": str(folder)}
        _check_environments(folder)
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


@pytest.mark.parametrize("script", [NO_NETWORK, f'case "$PWD" in */projects/used) {NO_NETWORK};; esac'], ids=["worktree", "project"])
def test_the_next_run_finishes_a_stopped_one(machine: RenameTrial, script: str) -> None:
    machine.uv_does(script)
    assert machine.run("apply_machine", exit_code=2)["output_state"] == "error"
    machine.on_uv.unlink()
    assert machine.run("apply_machine")["output_state"] == "applied"
    _check_renamed(machine)


def test_a_worktree_that_is_no_agents_gets_new_environments_too(machine: RenameTrial) -> None:
    old = machine.add_worktree("old_shed")
    machine.write_names([{"old": "old_shed", "new": "new_shed", "kind": "name"}])
    machine.run("apply_machine")
    new = old.with_name("new_shed")
    assert not old.exists()
    assert str(new) in git(machine.home / "NN", "worktree", "list")
    _check_environments(new)
    machine.run("undo")
    assert not new.exists()
    _check_environments(old)


@pytest.mark.parametrize("stopped", [False, True], ids=["complete", "stopped"])
def test_undo_takes_back_a_run(machine: RenameTrial, *, stopped: bool) -> None:
    before = snapshot(machine.home)
    if stopped:
        machine.uv_does(NO_NETWORK)
    machine.run("apply_machine", exit_code=2 if stopped else 0)
    machine.on_uv.unlink(missing_ok=True)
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
    put(machine.home / ".config/nn-agents/notes.txt", f"Never ask {NEW}.\n")
    link = machine.home / ".local/bin/car_notes"
    link.unlink()
    link.symlink_to("/dev/null")
    result = machine.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    agents = json.loads(machine.agents_file.read_text())["agents"]
    assert agents == {
        OLD: {**CLAUDE, "note": "entry 0"},
        "old_helper": {**CLAUDE, "note": "entry 1"},
        "green_manager": {**CLAUDE, "note": "changed later"},
        "yellow_manager": {"harness": "codex"},
    }
    assert (machine.home / ".config/nn-agents/notes.txt").read_text() == f"Never ask {NEW}.\n"
    assert link.readlink() == Path("/dev/null")
    assert "notes.txt" in str(result["left"])
    assert "car_notes" in str(result["left"])


def test_undo_puts_the_old_name_back_wherever_the_agents_file_has_it(machine: RenameTrial) -> None:
    before = json.loads(machine.agents_file.read_text())
    before["agents"]["green_manager"]["session_note"] = f"Ask {OLD} first."
    before["mac_agents"] = [OLD, "green_manager"]
    put(machine.agents_file, before)
    machine.run("apply_machine")
    config = json.loads(machine.agents_file.read_text())
    assert config["agents"]["green_manager"]["session_note"] == f"Ask {NEW} first."
    assert config["mac_agents"] == [NEW, "green_manager"]
    config["agents"]["yellow_manager"] = before["agents"]["yellow_manager"] = {"harness": "codex"}  # somebody adds an agent
    put(machine.agents_file, config)
    machine.run("undo")
    assert json.loads(machine.agents_file.read_text()) == before


def test_undo_keeps_and_names_a_setting_that_somebody_changed(machine: RenameTrial) -> None:
    config = json.loads(machine.agents_file.read_text())
    config["agents"]["green_manager"]["session_note"] = f"Ask {OLD} first."
    put(machine.agents_file, config)
    machine.run("apply_machine")
    config = json.loads(machine.agents_file.read_text())
    config["agents"]["green_manager"]["session_note"] = "Ask nobody."
    put(machine.agents_file, config)
    result = machine.run("undo", exit_code=None)
    assert "session_note" in str(result["warnings"])
    agents = json.loads(machine.agents_file.read_text())["agents"]
    assert agents["green_manager"]["session_note"] == "Ask nobody."
    assert OLD in agents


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


def _run_to_the_end(trial: RenameTrial, *, stopped: bool) -> Json:
    """The result of apply_machine, or of its second run when uv failed in the first."""
    if stopped:
        trial.uv_does(NO_NETWORK)
        trial.run("apply_machine", exit_code=2)
        trial.on_uv.unlink()
    return trial.run("apply_machine")


@pytest.mark.parametrize("stopped", [False, True], ids=["complete", "stopped"])
def test_a_renamed_agent_loses_its_github_app(machine: RenameTrial, *, stopped: bool) -> None:
    config = json.loads(machine.agents_file.read_text())
    config["agents"][OLD]["github_app"] = True
    config["agents"]["green_manager"]["github_app"] = True
    put(machine.agents_file, config)
    result = _run_to_the_end(machine, stopped=stopped)
    agents = json.loads(machine.agents_file.read_text())["agents"]
    assert (agents[NEW]["github_app"], agents["green_manager"]["github_app"]) == (False, True)
    assert [entry for entry in result["by_hand"] if NEW in entry and "app" in entry.lower()]


@pytest.mark.parametrize("stopped", [False, True], ids=["complete", "stopped"])
def test_the_files_of_a_github_app_are_left_to_a_person(machine: RenameTrial, *, stopped: bool) -> None:
    machine.write_names([AGENT, {"old": "nn-red-car-manager", "new": "nn-blue-van-manager", "kind": "github_app"}])
    key = put(machine.home / ".config/nedsnodes/github-apps/nn-red-car-manager.json", {"app": "nn-red-car-manager"})
    result = _run_to_the_end(machine, stopped=stopped)
    assert "nn-red-car-manager" in str(result["by_hand"])
    assert json.loads(key.read_text()) == {"app": "nn-red-car-manager"}


def test_a_parked_session_does_not_stop_the_rename(machine: RenameTrial) -> None:
    put(machine.state_folder / f"{OLD}-session.json", {"session": 1, "parked": True})
    result = machine.run("apply_machine")
    assert "--fresh" in str(result["by_hand"])
    _check_renamed(machine)


def test_another_agent_whose_name_starts_the_same_keeps_everything(machine: RenameTrial) -> None:
    other = f"{OLD}_2"
    machine.add_agents(other)
    kept = {"find": other, "new": None, "why": "another agent", "path": "*"}
    machine.write_names([AGENT], decisions=[kept])
    before = {path: content for path, content in snapshot(machine.home).items() if other in path}
    machine.run("apply_machine")
    after = snapshot(machine.home)
    assert before
    assert {path: after.get(path) for path in before} == before
    agents = json.loads(machine.agents_file.read_text())["agents"]
    assert set(agents) == {NEW, other, "old_helper", "green_manager"}
    assert str(machine.home / "NN-worktrees" / other) in git(machine.home / "NN", "worktree", "list")


def test_a_kept_file_keeps_its_names(machine: RenameTrial) -> None:
    machine.write_names([AGENT], keep={"~/.claude/settings.json": "stays"})
    before = (machine.home / ".claude/settings.json").read_text()
    machine.run("apply_machine")
    assert (machine.home / ".claude/settings.json").read_text() == before
    assert NEW in json.loads(machine.agents_file.read_text())["agents"]


def test_a_file_that_gets_in_the_way_while_it_runs_stops_it(machine: RenameTrial) -> None:
    in_the_way = machine.agents_file.with_name("new_helper__instructions.md")
    machine.on_systemctl.write_text(f"echo another > {in_the_way}\n")  # the daemon restarts right after nn-agents.json has changed
    result = machine.run("apply_machine", exit_code=1, home_option=False)
    assert (result["output_state"], result["changed"]) == ("partly_applied", True)
    assert in_the_way.name in " ".join(result["reasons"])
    assert in_the_way.read_text() == "another\n"
    machine.on_systemctl.unlink()
    in_the_way.unlink()
    machine.run("apply_machine", home_option=False)
    _check_renamed(machine)


def _undecided_name(trial: RenameTrial) -> str:
    put(trial.home / ".config/nn-agents/notes.txt", f"Take my_{OLD}_2.\n")
    return f"my_{OLD}_2"


def _undecided_file_name(trial: RenameTrial) -> str:
    return put(trial.home / f".local/bin/my_{OLD}_tool", "nothing\n").name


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


@pytest.mark.parametrize("hindrance", [_undecided_name, _undecided_file_name, _similar_agent, _file_in_the_way, _folder_in_the_way, _worktree_in_the_way])
def test_a_hindrance_is_found_before_anything_changes(machine: RenameTrial, hindrance: Callable[[RenameTrial], str]) -> None:
    named = hindrance(machine)
    before = snapshot(machine.home)
    result = machine.run("apply_machine", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert named in " ".join(result["reasons"])
    assert snapshot(machine.home) == before


def test_the_real_home_restarts_the_resume_daemon_and_names_timers(machine: RenameTrial) -> None:
    units = machine.folder / "systemd/transient"  # systemd-run --user makes both files here, below XDG_RUNTIME_DIR
    put(units / f"nn-{OLD}-later.timer", "[Timer]\nOnActiveSec=1h\n")
    put(units / f"nn-{OLD}-later.service", f"[Service]\nExecStart=/bin/echo {OLD}\n")
    result = machine.run("apply_machine", home_option=False)
    assert result["output_state"] == "applied"
    assert f"nn-{OLD}-later" in str(result["by_hand"])
    calls = machine.calls.read_text()
    assert "restart nn-named-agent-resume-daemon.service" in calls


def test_export_paths_change_and_retired_files_stay(trial: RenameTrial) -> None:
    old = {AGENTS_DOC: "AGENTS.md", "design": "src/red_car/docs/red_car__HLD.md"}
    path = trial.write_export_config(old, retired_files=["src/red_car/gone.md"])
    before = path.read_text()
    result = trial.run("apply_export_config")
    assert (result["output_state"], result["changed"]) == ("applied", True)
    config = json.loads(path.read_text())
    assert config["doc_export_map"] == {AGENTS_DOC: "AGENTS.md", "design": "src/blue_van/docs/blue_van__HLD.md"}
    assert "src/red_car/gone.md" in config["retired_files"]
    assert "src/blue_van/gone.md" not in config["retired_files"]
    assert trial.run("apply_export_config")["changed"] is False
    assert trial.run("undo")["output_state"] == "undone"
    assert json.loads(path.read_text()) == json.loads(before)


@pytest.mark.parametrize("why", ["exported_and_deleted", "undecided", "two_docs_on_one_path"])
def test_an_export_config_that_cannot_be_right_is_refused(trial: RenameTrial, why: str) -> None:
    exported = "src/my_red_car/a.md" if why == "undecided" else "src/red_car/a.md"
    retired = ["src/blue_van/a.md"] if why == "exported_and_deleted" else []
    second = {"b": "src/blue_van/a.md"} if why == "two_docs_on_one_path" else {}
    path = trial.write_export_config({AGENTS_DOC: "AGENTS.md", "a": exported} | second, retired_files=retired)
    before = path.read_text()
    result = trial.run("apply_export_config", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert path.read_text() == before
