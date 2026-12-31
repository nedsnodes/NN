"""rename_or_move_everywhere on the machine: agents that aren't parked, a parked agent's files, stopped runs, and undo."""

from __future__ import annotations

import json
import os
import shlex
import signal
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import (
    AGENT,
    AGENTS_DOC,
    FOLDER_ID,
    NAME,
    TOOL,
    Json,
    RenameTrial,
    git,
    put,
    snapshot,
)

OLD, NEW = "red_car_manager", "blue_van_manager"
CLAUDE = {"github_account": "nn-claude", "harness": "claude"}
NO_NETWORK = "echo no network >&2; exit 1"
HALF_SYNCED = "mkdir -p .venv/bin; echo \"VIRTUAL_ENV='$PWD/.venv'\" > .venv/bin/activate; exit 1"
RESTART = "restart nn-named-agent-wake-daemon.service"
STOP = "stop nn-named-agent-wake-daemon.service"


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
    put(trial.state_folder / OLD / "session_record.json", {"session": 1})


def _branch(trial: RenameTrial) -> None:
    git(trial.home / "NN-worktrees" / OLD, "switch", "--create", "work")


BUSY: dict[str, Callable[[RenameTrial], object]] = {
    "session": _session,
    "park_session": lambda trial: _session(trial, "-park"),
    "quiet_park_session": lambda trial: _session(trial, "-quiet-park"),
    "automatic_park_session": lambda trial: _session(trial, "-automatic-park"),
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
    assert f"{folder}/projects/used/" in (folder / "projects/used/.venv/bin/python").read_text()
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


STOPS = {
    "worktree": NO_NETWORK,
    "project": f'case "$PWD" in */projects/used) {NO_NETWORK};; esac',
    "project_half_synced": f'case "$PWD" in */projects/used) {HALF_SYNCED};; esac',
}


@pytest.mark.parametrize("stop", STOPS)
def test_the_next_run_finishes_a_stopped_one(machine: RenameTrial, stop: str) -> None:
    machine.uv_does(STOPS[stop])
    machine.calls.write_text("")
    assert machine.run("apply_machine", exit_code=2, home_option=False)["output_state"] == "error"
    assert RESTART not in machine.calls.read_text()
    machine.on_uv.unlink()
    assert machine.run("apply_machine", home_option=False)["output_state"] == "applied"
    assert machine.calls.read_text().count(RESTART) == 1
    _check_renamed(machine)


def test_a_stopped_run_does_not_go_on_while_the_agent_runs_under_its_new_name(machine: RenameTrial) -> None:
    machine.uv_does(NO_NETWORK)
    machine.run("apply_machine", exit_code=2)
    machine.on_uv.unlink()
    _session(machine, agent=NEW)
    before = snapshot(machine.home)
    result = machine.run("apply_machine", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert NEW in " ".join(result["reasons"])
    assert snapshot(machine.home) == before
    machine.sessions.write_text("")
    machine.run("apply_machine")
    _session(machine, agent=NEW)
    assert machine.run("apply_machine")["changed"] is False


@pytest.mark.parametrize("agents_file", [True, False], ids=["with_agents", "without_nn_agents_json"])
def test_a_worktree_that_is_no_agents_gets_new_environments_too(machine: RenameTrial, *, agents_file: bool) -> None:
    old = machine.add_worktree("old_shed")
    if not agents_file:
        machine.agents_file.unlink()
    machine.write_names([{"old": "old_shed", "new": "new_shed", "kind": "name"}])
    machine.run("apply_machine")
    new = old.with_name("new_shed")
    assert not old.exists()
    assert str(new) in git(machine.home / "NN", "worktree", "list")
    _check_environments(new)
    machine.run("undo")
    assert not new.exists()
    _check_environments(old)
    assert machine.run("undo")["changed"] is False


@pytest.mark.parametrize("run", ["complete", "stopped", "killed", "last_line_cut_off"])
def test_undo_takes_back_a_run(machine: RenameTrial, run: str) -> None:
    before = snapshot(machine.home)
    if run in ("stopped", "killed"):
        machine.uv_does(NO_NETWORK if run == "stopped" else "kill -9 $PPID; exit 1")
    exit_code = {"stopped": 2, "killed": -signal.SIGKILL}.get(run, 0)
    assert machine.command("apply_machine").returncode == exit_code
    machine.on_uv.unlink(missing_ok=True)
    if run == "last_line_cut_off":
        written = machine.journal.read_bytes()
        last_line = written.splitlines(keepends=True)[-1]
        machine.journal.write_bytes(written[: -(len(last_line) // 2)])
    assert machine.run("undo")["output_state"] == "undone"
    after = snapshot(machine.home)
    assert {path for path in before if before[path] != after.get(path)} == set()
    assert [path for path in after if NEW in path or "new_helper" in path] == []
    assert OLD in git(machine.home / "NN", "worktree", "list")
    assert machine.run("undo")["changed"] is False
    assert snapshot(machine.home) == after


@pytest.mark.parametrize("other", ["home", "names", "another_new_name"])
def test_undo_is_refused_when_it_does_not_fit_the_rename(machine: RenameTrial, other: str) -> None:
    machine.run("apply_machine")
    home = machine.home
    before = snapshot(home)
    if other == "home":
        machine.home = machine.folder / "other_home"
        machine.home.mkdir()
    else:
        more = [AGENT | {"new": "green_van_manager"}] if other == "another_new_name" else []
        machine.write_names([{"old": "old_helper", "new": "new_helper", "kind": "agent"}, *more])
    result = machine.run("undo", exit_code=1)
    assert isinstance(result["warnings"], list)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert (str(home) if other == "home" else OLD) in " ".join(result["reasons"])
    assert snapshot(home) == before
    assert other != "home" or snapshot(machine.home) == {}


def test_the_journal_is_for_its_owner_only_and_takes_any_text(machine: RenameTrial) -> None:
    put(machine.home / ".config/nn-agents/notes.txt", f"Ask {OLD}.\u2028Then {OLD} again.\n")
    not_utf_8 = os.fsdecode(b"\xff.txt")
    put(machine.state_folder / f"{OLD}_{not_utf_8}", "a file\n")
    put(machine.state_folder / OLD / not_utf_8, "a linked file\n")
    link = machine.home / ".local/bin/odd_notes"
    link.symlink_to(machine.state_folder / OLD / not_utf_8)
    before = snapshot(machine.home / ".config/nn-agents", machine.state_folder, link.parent)
    put(machine.journal, "").chmod(0o644)
    machine.run("apply_machine")
    assert (machine.state_folder / f"{NEW}_{not_utf_8}").read_text() == "a file\n"
    assert link.readlink() == machine.state_folder / NEW / not_utf_8
    assert link.read_text() == "a linked file\n"
    assert machine.journal.stat().st_mode & 0o777 == 0o600
    assert (machine.home / ".config/nn-agents/notes.txt").read_text() == f"Ask {NEW}.\u2028Then {NEW} again.\n"
    assert machine.run("undo")["output_state"] == "undone"
    assert snapshot(machine.home / ".config/nn-agents", machine.state_folder, link.parent) == before


def test_a_second_run_with_a_journal_in_the_same_folder_changes_nothing(machine: RenameTrial) -> None:
    """The other runs start and end while the first one waits for uv."""
    machine.add_doc("design", "red_car_manager__HLD", "Ask red_car_manager.")
    docs = machine.contents()
    before = snapshot(machine.home)
    other_journal = machine.folder / "other_journal"
    texts = ["apply_text", "--docs", "design"]
    calls = {
        "same_action": (["apply_machine"], machine.journal),
        "undo": (["undo"], machine.journal),
        "other_journal": (["apply_titles", "--docs", "design", "--folder", FOLDER_ID], other_journal),
        "dry_run": ([*texts, "--dry-run"], machine.journal),
    }
    lines = [f'[ -e "{machine.folder}/started" ] && return', f'touch "{machine.folder}/started"', f'cp "{machine.journal}" "{machine.folder}/journal_before"']
    for name, ((action, *options), journal) in calls.items():
        used = shlex.join([action, str(machine.names_file), *options, "--repo", str(machine.repo), "--home", str(machine.home), "--journal", str(journal)])
        out = machine.folder / name
        lines.append(f'(cd "{machine.repo}" && "{sys.executable}" -m {TOOL} {used} > "{out}.json" 2> "{out}.err"; echo $? > "{out}.code")')
    lines.append(f'cp "{machine.journal}" "{machine.folder}/journal_after"')
    machine.uv_does("\n".join(lines))
    assert machine.run("apply_machine")["output_state"] == "applied"
    codes = {name: int((machine.folder / f"{name}.code").read_text()) for name in calls}
    assert codes == {"same_action": 2, "undo": 2, "other_journal": 2, "dry_run": 0}
    results = {name: json.loads((machine.folder / f"{name}.json").read_text()) for name in calls}
    states = {name: result["output_state"] for name, result in results.items()}
    assert states == {"same_action": "error", "undo": "error", "other_journal": "error", "dry_run": "would_apply"}
    assert (machine.folder / "journal_after").read_bytes() == (machine.folder / "journal_before").read_bytes()
    assert machine.contents() == docs
    _check_renamed(machine)
    assert machine.run("undo")["output_state"] == "undone"
    after = snapshot(machine.home)
    assert {path for path in before if before[path] != after.get(path)} == set()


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
        put(machine.state_folder / NEW / "session_record.json", {"session": 2})
    before = snapshot(machine.home)
    assert machine.run("undo", exit_code=1)["output_state"] == "refused"
    assert snapshot(machine.home) == before


def test_undo_lists_and_keeps_files_made_under_the_new_name(machine: RenameTrial) -> None:
    machine.run("apply_machine")
    made = [
        put(machine.agents_file.with_name(f"{NEW}__instructions.md.previous"), "made later\n"),
        put(machine.state_folder / f"{NEW}_notes.txt", "made later\n"),
    ]
    result = machine.run("undo")
    assert (result["output_state"], result["left"]) == ("undone", [])
    for path in made:
        assert path.read_text() == "made later\n"
        assert path.name in str(result["warnings"])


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


def test_a_parked_session_is_set_aside(machine: RenameTrial) -> None:
    earlier = "session_record.json.before_rename_2026-01-01_0000"
    put(machine.state_folder / OLD / earlier, "of an earlier rename\n")
    record = put(machine.state_folder / OLD / "session_record.json", {"session": 1, "parked": True})
    text = record.read_text()
    result = machine.run("apply_machine")
    assert "--fresh" not in str(result["by_hand"])
    [aside] = set((machine.state_folder / NEW).glob("session_record.json.before_rename_*")) - {machine.state_folder / NEW / earlier}
    assert aside.read_text() == text
    assert not (machine.state_folder / NEW / "session_record.json").exists()
    _check_renamed(machine)
    machine.run("undo")
    assert record.read_text() == text


def test_undo_keeps_both_records_of_an_agent_that_ran_since(machine: RenameTrial) -> None:
    older = put(machine.state_folder / OLD / "session_record.json", {"session": 1, "parked": True}).read_text()
    before = snapshot(machine.home)
    machine.run("apply_machine")
    newer = put(machine.state_folder / NEW / "session_record.json", {"session": 2, "parked": True}).read_text()
    put(machine.state_folder / NEW / "park.log", "made later\n")
    result = machine.run("undo")
    assert (result["output_state"], result["left"]) == ("undone", [])
    folder = machine.state_folder / OLD
    [aside] = folder.glob("session_record.json.before_rename_*")
    assert ((folder / "session_record.json").read_text(), aside.read_text()) == (newer, older)
    assert (folder / "park.log").read_text() == "made later\n"
    assert aside.name in str(result["warnings"]) and "park.log" not in str(result["warnings"])
    after = snapshot(machine.home)
    assert {path for path in after if path not in before and after[path] != "folder"} == {str(aside), str(folder / "park.log")}
    assert {path for path in before if before[path] != after.get(path)} == {str(folder / "session_record.json")}
    assert machine.run("undo")["changed"] is False
    assert snapshot(machine.home) == after


@pytest.mark.parametrize("kind", ["file", "link"])
def test_what_is_beside_the_tokens_keeps_its_name(machine: RenameTrial, kind: str) -> None:
    path = machine.home / f".config/nedsnodes/{OLD}_token.json"
    if kind == "file":
        put(path, {"token": "made up"})
    else:
        path.symlink_to(machine.state_folder / OLD / "notes.txt")
    result = machine.run("apply_machine")
    assert path.name in str(result["by_hand"])
    assert path.is_symlink() if kind == "link" else json.loads(path.read_text()) == {"token": "made up"}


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


@pytest.mark.parametrize("longer_first", [False, True])
def test_two_agents_of_which_one_name_starts_like_the_other(machine: RenameTrial, *, longer_first: bool) -> None:
    names = [AGENT, AGENT | {"old": f"{OLD}_2", "new": f"{NEW}_2"}]
    machine.write_names(names[::-1] if longer_first else names)
    machine.add_agents(f"{OLD}_2")
    before = snapshot(machine.home)
    machine.run("apply_machine")
    assert set(json.loads(machine.agents_file.read_text())["agents"]) == {NEW, f"{NEW}_2", "old_helper", "green_manager"}
    assert {path.name for path in (machine.home / "NN-worktrees").iterdir()} == {NEW, f"{NEW}_2", "old_helper", "green_manager"}
    for agent in (NEW, f"{NEW}_2"):
        assert machine.agents_file.with_name(f"{agent}__instructions.md").exists()
        assert (machine.state_folder / agent / "notes.txt").read_text() == "a note\n"
    assert machine.run("undo")["output_state"] == "undone"
    after = snapshot(machine.home)
    assert {path for path in before if before[path] != after.get(path)} == set()


def test_a_kept_file_keeps_its_names(machine: RenameTrial) -> None:
    machine.write_names([AGENT], keep={"~/.claude/settings.json": "stays"})
    before = (machine.home / ".claude/settings.json").read_text()
    machine.run("apply_machine")
    assert (machine.home / ".claude/settings.json").read_text() == before
    assert NEW in json.loads(machine.agents_file.read_text())["agents"]


def test_a_folder_that_gets_in_the_way_while_it_runs_stops_it(machine: RenameTrial) -> None:
    in_the_way = machine.home / "NN-worktrees" / NEW
    note = in_the_way / "notes.txt"
    makes_it = f'case "$*" in *"worktree move"*old_helper*) mkdir -p "{in_the_way}"; echo another > "{note}";; esac'
    git_program = put(machine.programs / "git", f'#!/bin/sh\n{makes_it}\nexec /usr/bin/git "$@"\n')
    git_program.chmod(0o755)
    result = machine.run("apply_machine", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("partly_applied", True)
    assert NEW in " ".join(result["reasons"])
    assert [path.name for path in in_the_way.iterdir()] == [note.name]
    git_program.unlink()
    note.unlink()
    in_the_way.rmdir()
    machine.run("apply_machine")
    _check_renamed(machine)


@pytest.mark.parametrize("action", ["apply_machine", "undo"])
@pytest.mark.parametrize("sign", ["tmux", "record"])
def test_an_agent_that_starts_while_it_runs_keeps_its_worktree(machine: RenameTrial, action: str, sign: str) -> None:
    before = snapshot(machine.home)
    if action == "undo":
        machine.run("apply_machine")
    done, stopped = ("applied", "partly_applied") if action == "apply_machine" else ("undone", "partly_undone")
    # The agent whose worktree isn't the first to move starts then. Which names count depends on how far its files are.
    folder = f"{machine.state_folder}/$name"
    makes_the_sign = f'echo $name >> "{machine.sessions}"' if sign == "tmux" else f'[ -d "{folder}" ] && echo "{{}}" > "{folder}/session_record.json"'
    starts = f"""if [ ! -e "{machine.folder}/moved" ]; then
  touch "{machine.folder}/moved"
  case "$*" in *{OLD}*|*{NEW}*) second=helper;; *) second=manager;; esac
  if [ $second = helper ]; then names="old_helper new_helper"; else names="{OLD} {NEW}"; fi
  for name in $names; do {makes_the_sign}; done
  echo $names > "{machine.folder}/moved"
fi"""
    git_program = put(machine.programs / "git", f'#!/bin/sh\ncase "$*" in *"worktree move"*) {starts};; esac\nexec /usr/bin/git "$@"\n')
    git_program.chmod(0o755)
    result = machine.run(action, exit_code=1)
    assert (result["output_state"], result["changed"]) == (stopped, True)
    old, new = (machine.folder / "moved").read_text().split()
    stays, comes = (old, new) if action == "apply_machine" else (new, old)
    assert (machine.home / "NN-worktrees" / stays).is_dir()
    assert not (machine.home / "NN-worktrees" / comes).exists()
    git_program.unlink()
    machine.sessions.write_text("")
    for record in machine.state_folder.glob("*/session_record.json"):
        record.unlink()
    assert machine.run(action)["output_state"] == done
    if action == "apply_machine":
        _check_renamed(machine)
    else:
        after = snapshot(machine.home)
        assert {path for path in before if before[path] != after.get(path)} == set()


@pytest.mark.parametrize("place", ["searched", "below", "moves"])
def test_the_journal_may_not_be_where_the_tool_searches(machine: RenameTrial, place: str) -> None:
    folder = machine.state_folder / {"searched": "", "below": "green_manager/renames", "moves": f"{OLD}/renames"}[place]
    folder.mkdir(exist_ok=True)
    machine.journal = folder / "x.jsonl"
    before = snapshot(machine.home)
    result = machine.run("apply_machine", exit_code=0 if place == "below" else 1)
    if place != "below":
        assert (result["output_state"], result["changed"]) == ("refused", False)
        assert snapshot(machine.home) == before
    else:
        assert machine.run("undo")["output_state"] == "undone"


@pytest.mark.parametrize("action", ["apply_export_config", "apply_machine"])
def test_a_missing_journal_option_is_wrong_usage(machine: RenameTrial, action: str) -> None:
    before = snapshot(machine.home)
    done = machine.raw_command(action, str(machine.names_file), "--home", str(machine.home), home=machine.real_home)
    assert (done.returncode, done.stdout) == (2, "")
    assert "--journal" in done.stderr
    assert snapshot(machine.home) == before


def test_undo_without_its_journal_is_an_error(machine: RenameTrial) -> None:
    before = snapshot(machine.home)
    result = machine.run("undo", exit_code=2)
    assert result["output_state"] == "error"
    assert machine.journal.name in " ".join(result["reasons"])
    assert snapshot(machine.home) == before


@pytest.mark.parametrize("by", ["keep", "decision"])
def test_what_is_kept_restarts_nothing(machine: RenameTrial, by: str) -> None:
    config = json.loads(machine.agents_file.read_text())
    config["agents"]["green_manager"]["note"] = "Once in Old_Shed."
    put(machine.agents_file, config)
    unit = put(machine.home / ".config/systemd/user/car.service", "[Service]\nExecStart=/bin/echo Old_Shed\n")
    names = [{"old": "old_shed", "new": "new_shed", "kind": "name"}]
    if by == "keep":
        machine.write_names(names, keep={"~/.config/nn-agents/nn-agents.json": "stays", "~/.config/systemd/user/car.service": "stays"})
    else:
        machine.write_names(names, decisions=[{"find": "Old_Shed", "new": None, "why": "a title", "path": "*"}])
    before = snapshot(machine.home)
    for _ in range(2):
        assert machine.run("apply_machine", home_option=False)["changed"] is False
    assert "systemctl" not in machine.calls.read_text()
    assert snapshot(machine.home) == before
    assert "Old_Shed" in unit.read_text()


def test_undo_takes_back_the_settings_and_the_machine_in_one_journal(machine: RenameTrial) -> None:
    machine.write_names([AGENT, {"old": "old_shed", "new": "new_shed", "kind": "name"}])
    machine.write_export_config({AGENTS_DOC: "AGENTS.md", "design": "src/old_shed/a.md"})
    before = snapshot(machine.home / ".config")
    machine.run("apply_export_config", home_option=False)
    machine.run("apply_machine", home_option=False)
    assert "new_shed" in machine.export_config.read_text()
    assert machine.run("undo", home_option=False)["output_state"] == "undone"
    assert {path for path, content in before.items() if snapshot(machine.home / ".config").get(path) != content} <= {str(machine.export_config)}
    assert json.loads(machine.export_config.read_text())["doc_export_map"]["design"] == "src/old_shed/a.md"
    machine.calls.write_text("")
    after = snapshot(machine.home)
    assert machine.run("undo", home_option=False)["changed"] is False
    assert "systemctl" not in machine.calls.read_text()
    assert snapshot(machine.home) == after


def test_a_searched_folder_and_a_file_in_it_both_get_new_names(machine: RenameTrial) -> None:
    machine.write_names([{"old": "tools", "new": "helpers", "kind": "name"}])
    logs = machine.home / ".local/state/NN_logs"
    put(logs / "tools/tools.txt", "nothing\n")
    machine.run("apply_machine")
    assert (logs / "helpers/helpers.txt").read_text() == "nothing\n"
    assert not (logs / "tools").exists()
    machine.run("undo")
    assert (logs / "tools/tools.txt").read_text() == "nothing\n"


def test_a_restart_that_failed_is_made_by_the_next_run(machine: RenameTrial) -> None:
    machine.on_systemctl.write_text('case "$*" in *restart*) exit 1;; esac\n')
    assert machine.run("apply_machine", exit_code=2, home_option=False)["output_state"] == "error"
    assert RESTART in machine.calls.read_text()
    machine.on_systemctl.unlink()
    machine.calls.write_text("")
    result = machine.run("apply_machine", home_option=False)
    assert (result["output_state"], result["changed"]) == ("applied", True)
    assert machine.calls.read_text().count(RESTART) == 1
    _check_renamed(machine)


def test_undo_keeps_the_new_name_while_the_old_worktree_path_is_taken(machine: RenameTrial) -> None:
    machine.run("apply_machine")
    taken = put(machine.home / "NN-worktrees" / OLD / "notes.txt", "another\n")
    result = machine.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert OLD in str(result["left"]) + str(result["reasons"])
    assert NEW in json.loads(machine.agents_file.read_text())["agents"]
    assert (machine.home / "NN-worktrees" / NEW).is_dir()
    assert taken.read_text() == "another\n"
    taken.unlink()
    taken.parent.rmdir()
    assert machine.run("undo")["output_state"] == "undone"
    assert OLD in json.loads(machine.agents_file.read_text())["agents"]
    assert (machine.home / "NN-worktrees" / OLD / ".git").exists()


def test_undo_keeps_the_new_name_while_a_new_file_is_at_an_old_place(machine: RenameTrial) -> None:
    machine.run("apply_machine")
    in_the_way = put(machine.state_folder / f"{OLD}_sessions.jsonl", "another\n")
    result = machine.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert in_the_way.name in str(result["left"])
    assert NEW in json.loads(machine.agents_file.read_text())["agents"]
    assert in_the_way.read_text() == "another\n"
    in_the_way.unlink()
    assert machine.run("undo")["output_state"] == "undone"
    assert OLD in json.loads(machine.agents_file.read_text())["agents"]
    assert in_the_way.read_text() == '{"session": 1}\n'


def test_undo_of_an_older_rename_keeps_the_line_of_a_newer_one(machine: RenameTrial) -> None:
    machine.write_names([AGENT])
    machine.run("apply_machine")
    older, machine.journal = machine.journal, machine.folder / "second_journal"
    machine.write_names([{"old": "old_helper", "new": "new_helper", "kind": "agent"}])
    machine.run("apply_machine")
    machine.journal = older
    machine.write_names([AGENT])
    assert machine.run("undo")["output_state"] == "undone"
    assert [line.split()[1:] for line in machine.agent_renames.read_text().splitlines()] == [["old_helper", "new_helper"]]


@pytest.mark.parametrize("action", ["apply_machine", "undo"])
def test_a_second_worktree_stays_when_its_owner_starts_meanwhile(machine: RenameTrial, action: str) -> None:
    """The agent starts, under both names, when the first of its two worktrees moves."""
    machine.write_names([AGENT])
    machine.add_worktree(f"{OLD}-task")
    if action == "undo":
        machine.run("apply_machine")
    start = f'case "$*" in *"worktree move"*) printf "{OLD}\\n{NEW}\\n" > "{machine.sessions}";; esac'
    git_program = put(machine.programs / "git", f'#!/bin/sh\n{start}\nexec /usr/bin/git "$@"\n')
    git_program.chmod(0o755)
    result = machine.run(action, exit_code=1)
    assert (result["output_state"], result["changed"]) == ("partly_applied" if action == "apply_machine" else "partly_undone", True)
    worktrees = {path.name for path in (machine.home / "NN-worktrees").iterdir()} - {"old_helper", "green_manager"}
    assert worktrees in ({OLD, f"{NEW}-task"}, {NEW, f"{OLD}-task"})
    if action == "apply_machine":
        assert isinstance(result["by_hand"], list)
    git_program.unlink()
    machine.sessions.write_text("")
    machine.run(action)
    name = NEW if action == "apply_machine" else OLD
    worktrees = {path.name for path in (machine.home / "NN-worktrees").iterdir()} - {"old_helper", "green_manager"}
    assert worktrees == {name, f"{name}-task"}


@pytest.mark.parametrize("action", ["apply_machine", "undo"])
def test_a_folder_that_leads_out_of_the_home_is_refused(machine: RenameTrial, action: str) -> None:
    if action == "undo":
        machine.run("apply_machine")
    folder, outside = machine.home / ".local/bin", machine.folder / "outside"
    folder.rename(outside)
    put(outside / f"{OLD}_tool", "nothing\n")
    folder.symlink_to(outside)
    before = snapshot(machine.home, outside)
    result = machine.run(action, exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert ".local/bin" in " ".join(result["reasons"])
    assert snapshot(machine.home, outside) == before


def test_what_is_kept_is_left_to_nobody(machine: RenameTrial) -> None:
    machine.write_names([{"old": "old_shed", "new": "new_shed", "kind": "name"}], decisions=[{"find": "Old_Shed", "new": None, "why": "a title", "path": "*"}])
    machine.write_export_config({AGENTS_DOC: "AGENTS.md", "design": "docs/Old_Shed.md"})
    units = machine.folder / "systemd/transient"
    put(units / "nn-Old_Shed.timer", "[Timer]\nOnActiveSec=1h\n")
    put(units / "nn-Old_Shed.service", "[Service]\nExecStart=/bin/echo Old_Shed\n")
    assert machine.run("apply_machine", home_option=False)["by_hand"] == []


def test_a_list_of_renames_without_a_last_line_break_stays_readable(machine: RenameTrial) -> None:
    earlier = "2026-01-01 green_shed green_manager"
    put(machine.agent_renames, earlier)
    machine.run("apply_machine")
    lines = machine.agent_renames.read_text().splitlines()
    assert lines[0] == earlier
    assert sorted(line.split()[1:] for line in lines[1:]) == [["old_helper", "new_helper"], [OLD, NEW]]


def test_export_settings_and_unit_names_are_left_to_a_person(machine: RenameTrial) -> None:
    machine.write_names([AGENT, {"old": "old_shed", "new": "new_shed", "kind": "name"}])
    config = machine.write_export_config({AGENTS_DOC: "AGENTS.md", "design": "src/old_shed/a.md"})
    before = config.read_text()
    unit = put(machine.home / ".config/systemd/user/old_shed.service", "[Service]\nExecStart=/bin/true\n")
    result = machine.run("apply_machine")
    assert "docs-export.json" in str(result["by_hand"])
    assert unit.name in str(result["by_hand"])
    assert config.read_text() == before
    assert unit.exists()


@pytest.mark.parametrize("action", ["apply_export_config", "apply_machine"])
def test_a_name_that_is_both_old_and_new_is_an_error(machine: RenameTrial, action: str) -> None:
    machine.write_names([AGENT, {"old": NEW, "new": OLD, "kind": "agent"}])
    before = snapshot(machine.home)
    result = machine.run(action, exit_code=2)
    assert (result["output_state"], result["changed"]) == ("error", False)
    assert snapshot(machine.home) == before


@pytest.mark.parametrize("path", ["~/.local/bin/tool", "~/.local/bin/tool*"], ids=["plain_path", "pattern"])
@pytest.mark.parametrize("new", ["my_van", None], ids=["change", "keep"])
def test_a_decision_with_the_path_of_a_link_decides_its_target(machine: RenameTrial, path: str, new: str | None) -> None:
    longer_name = f"my_{OLD}_2"
    link = machine.home / ".local/bin/tool"
    link.symlink_to(f"/nonexistent/{longer_name}/tool")
    machine.commit({"notes.txt": "nothing\n", "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json": '{"files": {}}'})
    decision = {"find": longer_name, "new": new, "why": "another tool", "path": path}
    machine.write_names([AGENT, {"old": "old_helper", "new": "new_helper", "kind": "agent"}], decisions=[decision])
    machine.run("plan")
    assert json.loads(machine.plan_file.read_text())["undecided"] == []
    machine.run("apply_machine")
    assert str(link.readlink()) == f"/nonexistent/{new or longer_name}/tool"


def _undecided_name(trial: RenameTrial) -> str:
    put(trial.home / ".config/nn-agents/notes.txt", f"Take my_{OLD}_2.\n")
    return f"my_{OLD}_2"


def _undecided_name_beside_a_secret(trial: RenameTrial) -> str:
    put(trial.home / ".config/nn-agents/notes.txt", f"my_{OLD}_2=hush-hush\n")
    return f"my_{OLD}_2"


def _task_worktree_of_another_agent(trial: RenameTrial) -> str:
    trial.write_names([{"old": "old_shed", "new": "new_shed", "kind": "name"}])
    return trial.add_worktree("green_manager-old_shed").name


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


def _agent_as_a_plain_name(trial: RenameTrial) -> str:
    trial.write_names([AGENT | {"kind": "name"}])
    return OLD


def _agent_by_a_decision(trial: RenameTrial) -> str:
    trial.add_agents(f"{OLD}_2")
    trial.write_names([AGENT], decisions=[{"find": f"{OLD}_2", "new": f"{NEW}_2", "why": "the second one", "path": "*"}])
    return f"{OLD}_2"


def _keep(pattern: str) -> Callable[[RenameTrial], str]:
    def keep(trial: RenameTrial) -> str:
        trial.write_names([AGENT], keep={pattern: "stays"})
        return pattern.removeprefix("~/").removesuffix("/*")

    return keep


def _keep_by_a_decision(trial: RenameTrial) -> str:
    log = f"{OLD}_sessions.jsonl"
    trial.write_names([AGENT], decisions=[{"find": OLD, "new": None, "why": "stays", "path": f"~/.local/state/nn-agents/{log}"}])
    return log


def _session_of_the_new_name(trial: RenameTrial) -> str:
    (trial.state_folder / OLD).rename(trial.state_folder / NEW)  # so that only the record is in the way, not a folder
    put(trial.state_folder / NEW / "session_record.json", {"session": 2})
    return NEW


def _two_files_with_one_new_name(trial: RenameTrial) -> str:
    trial.write_names([AGENT, {"old": "green_shed", "new": "new_shed", "kind": "name"}, {"old": "old_shed", "new": "new_shed", "kind": "name"}])
    for name in ("green_shed", "old_shed"):
        put(trial.home / f".local/bin/{name}", "nothing\n")
    return "new_shed"


def _agents_file_has_both_names(trial: RenameTrial) -> str:
    config = json.loads(trial.agents_file.read_text())
    config["agents"][NEW] = CLAUDE
    put(trial.agents_file, config)
    return NEW


def _agents_file_has_neither_name(trial: RenameTrial) -> str:
    trial.write_names([AGENT | {"old": "lost_manager", "new": "found_manager"}])
    return "lost_manager"


def _name_that_no_agent_can_have(trial: RenameTrial) -> str:
    trial.write_names([AGENT | {"new": "Blue Van/manager"}])
    return "Blue Van/manager"


def _key(new: str | None) -> Callable[[RenameTrial], str]:
    def decide(trial: RenameTrial) -> str:
        find = f'"{OLD}": '  # the agent's key, with what stands beside it
        decision = {"find": find, "new": new and f'"{new}": ', "why": "the key", "path": "~/.config/nn-agents/nn-agents.json"}
        trial.write_names([AGENT], decisions=[decision])
        return "nn-agents.json"

    return decide


def _file_of_an_unlisted_agent(trial: RenameTrial) -> str:
    trial.write_names([AGENT, {"old": "green_manager_sessions", "new": "green_manager_runs", "kind": "name"}])
    return "green_manager"


def _journal_of_another_home(trial: RenameTrial) -> str:
    home, trial.home = trial.home, trial.folder / "other_home"
    trial.home.mkdir()
    put(trial.home / ".config/nn-agents/notes.txt", "In old_shed.\n")
    names = trial.names_file.read_text()
    trial.write_names([{"old": "old_shed", "new": "new_shed", "kind": "name"}])
    trial.run("apply_machine")
    trial.names_file.write_text(names)
    other, trial.home = trial.home, home
    return str(other)


HINDRANCES: dict[str, Callable[[RenameTrial], str]] = {
    "undecided_name": _undecided_name,
    "undecided_name_beside_a_secret": _undecided_name_beside_a_secret,
    "task_worktree_of_another_agent": _task_worktree_of_another_agent,
    "undecided_file_name": _undecided_file_name,
    "similar_agent": _similar_agent,
    "file_in_the_way": _file_in_the_way,
    "folder_in_the_way": _folder_in_the_way,
    "worktree_in_the_way": _worktree_in_the_way,
    "agent_as_a_plain_name": _agent_as_a_plain_name,
    "agent_by_a_decision": _agent_by_a_decision,
    "agents_file_kept": _keep("~/.config/nn-agents/nn-agents.json"),
    "agents_own_file_kept": _keep(f"~/.config/nn-agents/{OLD}__instructions.md"),
    "agents_worktree_kept": _keep(f"~/NN-worktrees/{OLD}"),
    "agents_log_kept": _keep(f"~/.local/state/nn-agents/{OLD}_sessions.jsonl"),
    "agents_settings_kept": _keep(f"~/NN-worktrees/{OLD}/.claude/settings.local.json"),
    "agents_log_kept_by_a_decision": _keep_by_a_decision,
    "session_of_the_new_name": _session_of_the_new_name,
    "two_files_with_one_new_name": _two_files_with_one_new_name,
    "agents_file_has_both_names": _agents_file_has_both_names,
    "agents_file_has_neither_name": _agents_file_has_neither_name,
    "name_that_no_agent_can_have": _name_that_no_agent_can_have,
    "agents_key_kept": _key(None),
    "agents_key_changed": _key("green_van_manager"),
    "file_of_an_unlisted_agent": _file_of_an_unlisted_agent,
    "journal_of_another_home": _journal_of_another_home,
}


@pytest.mark.parametrize("hindrance", HINDRANCES)
def test_a_hindrance_is_found_before_anything_changes(machine: RenameTrial, hindrance: str) -> None:
    named = HINDRANCES[hindrance](machine)
    before = snapshot(machine.home)
    result = machine.run("apply_machine", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert named in " ".join(result["reasons"])
    assert "hush-hush" not in str(result)
    assert snapshot(machine.home) == before


def test_the_real_home_restarts_the_wake_daemon_and_names_timers(machine: RenameTrial) -> None:
    units = machine.folder / "systemd/transient"  # systemd-run --user makes both files here, below XDG_RUNTIME_DIR
    put(units / f"nn-{OLD}-later.timer", "[Timer]\nOnActiveSec=1h\n")
    put(units / f"nn-{OLD}-later.service", f"[Service]\nExecStart=/bin/echo {OLD}\n")
    result = machine.run("apply_machine", home_option=False)
    assert result["output_state"] == "applied"
    assert f"nn-{OLD}-later" in str(result["by_hand"])
    calls = machine.calls.read_text().splitlines()
    [restart] = [number for number, call in enumerate(calls) if RESTART in call]
    assert restart > max(number for number, call in enumerate(calls) if call.startswith("uv "))
    machine.calls.write_text("")
    assert machine.run("apply_machine", home_option=False)["changed"] is False
    assert "systemctl" not in machine.calls.read_text()
    machine.run("undo", home_option=False)
    assert machine.calls.read_text().count(RESTART) == 1
    machine.calls.write_text("")
    assert machine.run("undo", home_option=False)["changed"] is False
    assert "systemctl" not in machine.calls.read_text()


def _service_calls(trial: RenameTrial) -> list[tuple[str, str]]:
    """Each systemctl call since the last look, and whether nn-agents.json had the old or the new name of the agent then."""
    calls = trial.calls.read_text().splitlines()
    trial.calls.write_text("")
    return [
        (call.removeprefix("systemctl --user "), calls[number + 1].removeprefix("names: "))
        for number, call in enumerate(calls)
        if call.startswith("systemctl ")
    ]


def test_the_wake_daemon_is_stopped_while_agents_are_renamed(machine: RenameTrial) -> None:
    """It reads nn-agents.json as soon as that changes, and could then start an agent whose files aren't ready."""
    look = f"if grep -q '\"{OLD}\"' '{machine.agents_file}'; then echo 'names: old'; else echo 'names: new'; fi >> '{machine.calls}'\n"
    machine.on_systemctl.write_text(look)
    machine.uv_does(NO_NETWORK)
    machine.run("apply_machine", exit_code=2, home_option=False)
    assert _service_calls(machine) == [(STOP, "old")]  # it stays stopped until the rename is finished
    machine.on_uv.unlink()
    machine.run("apply_machine", home_option=False)
    assert _service_calls(machine) == [(STOP, "new"), ("daemon-reload", "new"), (RESTART, "new")]
    machine.run("undo", home_option=False)
    assert _service_calls(machine) == [("daemon-reload", "old"), (RESTART, "old")]


def test_undoing_a_rename_that_failed_starts_the_wake_daemon_again(machine: RenameTrial) -> None:
    machine.uv_does(NO_NETWORK)
    machine.run("apply_machine", exit_code=2, home_option=False)
    calls = machine.calls.read_text()
    assert STOP in calls
    assert RESTART not in calls
    machine.on_uv.unlink()
    assert machine.run("undo", home_option=False)["output_state"] == "undone"
    assert machine.calls.read_text().count(RESTART) == 1


def _warns(result: Json) -> bool:
    """Whether the last reason says that the wake daemon may be stopped, not to start it by hand, and that undo starts it too. No other line may."""
    *others, last = result["reasons"] or [""]
    assert "by hand" not in " ".join(others)
    return all(words in last for words in ("nn-named-agent-wake-daemon.service", "by hand", "undo"))


def test_a_run_that_leaves_the_wake_daemon_stopped_says_so(machine: RenameTrial) -> None:
    _session(machine)
    assert not _warns(machine.run("apply_machine", exit_code=1, home_option=False))  # nothing is stopped yet
    machine.sessions.write_text("")
    machine.uv_does(NO_NETWORK)
    assert _warns(machine.run("apply_machine", exit_code=2, home_option=False))
    machine.on_uv.unlink()
    _session(machine, agent=NEW)
    for action in ("apply_machine", "undo"):
        result = machine.run(action, exit_code=1, home_option=False)
        assert (result["output_state"], _warns(result)) == ("refused", True)
    machine.sessions.write_text("")
    taken = put(machine.home / "NN-worktrees" / OLD / "notes.txt", "another\n")
    result = machine.run("undo", exit_code=1, home_option=False)
    assert (result["output_state"], _warns(result)) == ("partly_undone", True)
    assert RESTART not in machine.calls.read_text()
    taken.unlink()
    taken.parent.rmdir()
    assert machine.run("undo", home_option=False)["reasons"] == []
    assert machine.calls.read_text().count(RESTART) == 1
    _session(machine)
    assert not _warns(machine.run("apply_machine", exit_code=1, home_option=False))


@pytest.mark.parametrize("agents", [True, False], ids=["with_agents", "only_a_name"])
def test_only_a_rename_of_agents_warns_of_the_wake_daemon_after_an_error(machine: RenameTrial, *, agents: bool) -> None:
    if not agents:
        machine.write_names([{"old": "old_shed", "new": "new_shed", "kind": "name"}])
        put(machine.home / ".config/systemd/user/car.service", "[Service]\nExecStart=/bin/echo old_shed\n")
    for action in ("apply_machine", "undo"):
        machine.on_systemctl.write_text('case "$*" in *restart*) exit 1;; esac\n')
        assert _warns(machine.run(action, exit_code=2, home_option=False)) is agents
        machine.on_systemctl.unlink()
        machine.run(action, home_option=False)


@pytest.mark.parametrize("agents", [True, False], ids=["with_agents", "only_a_name"])
def test_systemd_reads_a_unit_again_that_a_later_undo_puts_back(machine: RenameTrial, *, agents: bool) -> None:
    if not agents:
        machine.write_names([{"old": "old_shed", "new": "new_shed", "kind": "name"}])
    unit = put(machine.home / ".config/systemd/user/car.service", f"[Service]\nExecStart=/bin/echo {OLD if agents else 'old_shed'}\n")
    before = unit.read_text()
    machine.run("apply_machine", home_option=False)
    renamed = unit.read_text()
    assert renamed != before
    assert (STOP in machine.calls.read_text()) is agents  # without agents, the daemon needs only its restart
    unit.write_text("[Service]\nExecStart=/bin/true\n")
    assert machine.run("undo", exit_code=1, home_option=False)["output_state"] == "partly_undone"
    unit.write_text(renamed)
    machine.calls.write_text("")
    assert machine.run("undo", home_option=False)["output_state"] == "undone"
    assert unit.read_text() == before
    assert "daemon-reload" in machine.calls.read_text()
    assert machine.calls.read_text().count(RESTART) == 1


def test_export_paths_change_and_retired_files_stay(trial: RenameTrial) -> None:
    old = {AGENTS_DOC: "AGENTS.md", "design": "src/red_car/docs/red_car__HLD.md"}
    path = trial.write_export_config(old, retired_files=["src/red_car/gone.md", "src/red_car/j\u00e4ger.md"])
    before = path.read_text()
    result = trial.run("apply_export_config")
    assert (result["output_state"], result["changed"]) == ("applied", True)
    config = json.loads(path.read_text())
    assert config["doc_export_map"] == {AGENTS_DOC: "AGENTS.md", "design": "src/blue_van/docs/blue_van__HLD.md"}
    assert {"src/red_car/gone.md", "src/red_car/j\u00e4ger.md"} <= set(config["retired_files"])
    assert "src/blue_van/gone.md" not in config["retired_files"]
    assert trial.run("apply_export_config")["changed"] is False
    assert trial.run("undo", home_option=False)["output_state"] == "undone"
    assert "systemctl" not in trial.calls.read_text()
    assert json.loads(path.read_text()) == json.loads(before)


def test_the_old_copy_of_an_exported_page_with_a_new_file_name_is_left_to_a_person(trial: RenameTrial) -> None:
    pages = {"renamed": "src/red_car/red_car__HLD.md", "moved": "src/red_car/some_page.md", "neither": "src/other/page.md"}
    trial.write_export_config({AGENTS_DOC: "AGENTS.md"} | pages)
    by_hand = str(trial.run("apply_export_config")["by_hand"])
    assert "src/blue_van/red_car__HLD.md" in by_hand  # the next export writes blue_van__HLD.md beside it
    assert "some_page.md" not in by_hand
    assert "src/other/page.md" not in by_hand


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


def test_kept_export_settings_do_not_change(trial: RenameTrial) -> None:
    path = trial.write_export_config({AGENTS_DOC: "AGENTS.md", "design": "src/red_car/a.md"})
    trial.write_names([NAME], keep={"~/.config/nedsnodes/docs-export.json": "stays"})
    before = path.read_text()
    result = trial.run("apply_export_config")
    assert result["changed"] is False
    assert "docs-export.json" in str(result["by_hand"])
    assert path.read_text() == before


def test_export_settings_outside_the_trial_home_do_not_change(trial: RenameTrial) -> None:
    path = trial.write_export_config({AGENTS_DOC: "AGENTS.md", "design": "src/red_car/a.md"})
    outside = trial.folder / "outside.json"
    path.rename(outside)
    path.symlink_to(outside)
    before = outside.read_text()
    result = trial.run("apply_export_config", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert outside.read_text() == before
    assert path.is_symlink()
