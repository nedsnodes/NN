from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.named_agents.named_agent_park import (
    NamedAgentParkPaths,
    find_scratchpad_entries_for,
    main,
    run_named_agent_park_helper,
)

CURSOR = "[2026-12-08 15:50 PST — agy → trial]"
STATE_LINE = f"Last updated: 2026-12-08 16:00 PST · Status: parked · Last scratchpad entry handled: {CURSOR}"
SCRATCHPAD = f"""Intro
{CURSOR} old message
[2026-12-08 15:52 PST — trial → agy] my own entry
[2026-12-08 15:53 PST — agy → nn-leader] not for trial
[2026-12-08 15:54 PST — agy → nn-leader, trial] late one
"""


class FakeWorld:
    """Answers tmux, git and nn-gdocs calls from a small table of state."""

    def __init__(self, *, session=True, helper=False, dirty="", unpushed="", state_line=STATE_LINE, scratchpad=SCRATCHPAD, start_fails=False) -> None:
        self.session, self.helper, self.dirty, self.unpushed = session, helper, dirty, unpushed
        self.state_line, self.scratchpad, self.start_fails = state_line, scratchpad, start_fails
        self.calls: list[list[str]] = []
        self.has_session_checks = 0

    def __call__(self, cmd, **kwargs):
        cmd = list(cmd)
        self.calls.append(cmd)
        ok = lambda out="": subprocess.CompletedProcess(cmd, 0, out, "")
        fail = lambda err="": subprocess.CompletedProcess(cmd, 1, "", err)
        if cmd[:2] == ["tmux", "has-session"]:
            target = cmd[-1]
            if target.endswith("-park"):
                return ok() if self.helper else fail()
            return ok() if self.session else fail()
        if cmd[:2] == ["tmux", "kill-session"]:
            self.session = False
            return ok()
        if cmd[:2] == ["tmux", "new-session"]:
            if self.start_fails and "-park" not in cmd[4]:
                return fail("duplicate session")
            return ok()
        if cmd[0] == "git" and "status" in cmd:
            return ok(self.dirty)
        if cmd[0] == "git" and "log" in cmd:
            return ok(self.unpushed)
        if "list-folder" in cmd:
            return ok(json.dumps({"files": [{"id": "STATE", "name": "NN Agent State — trial"}, {"id": "X", "name": "Other"}]}))
        if "read" in cmd:
            text = self.scratchpad if cmd[-1] == "SCRATCH" else f"Index: header\n\n{self.state_line}\n## 0. First Actions"
            return ok(json.dumps({"text": text}))
        if "entry-post" in cmd or cmd[0] == "osascript":
            return ok("{}")
        raise AssertionError(f"unexpected command {cmd}")


@pytest.fixture
def paths(tmp_path: Path) -> NamedAgentParkPaths:
    p = NamedAgentParkPaths(
        worktrees_folder=tmp_path / "wt",
        instructions_folder=tmp_path / "cfg",
        github_token_folder=tmp_path / "tok",
        claude_json=tmp_path / "claude.json",
        state_folder=tmp_path / "state",
        config=tmp_path / "cfg" / "nn-agents.json",
        nn_gdocs=tmp_path / "nn-gdocs",
    )
    (tmp_path / "wt" / "trial").mkdir(parents=True)
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "trial__instructions.md").write_text("instructions", encoding="utf-8")
    (tmp_path / "tok").mkdir()
    (tmp_path / "tok" / "mac-claude.token").write_text("tok", encoding="utf-8")
    (tmp_path / "claude.json").write_text("{}", encoding="utf-8")
    p.config.write_text(json.dumps({"folder_id": "FOLDER", "scratchpad_id": "SCRATCH"}), encoding="utf-8")
    return p


def _main(paths, world, capsys, *args) -> tuple[int, dict, str]:
    code = main(["trial", "mac-claude", *args], paths=paths, run=world, python="PY")
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


def test_park_starts_helper_with_cursor(paths, capsys) -> None:
    world = FakeWorld()
    code, out, _ = _main(paths, world, capsys)
    assert code == 0 and out["output_state"] == "parking" and out["cursor"] == CURSOR
    helper = next(c for c in world.calls if c[:2] == ["tmux", "new-session"])
    assert helper[4] == "trial-park" and helper[helper.index("--cursor") + 1] == CURSOR and "--hand-off" not in helper


def test_hand_off_needs_status_active(paths, capsys) -> None:
    code, out, _ = _main(paths, FakeWorld(), capsys, "--hand-off")
    assert code == 1 and "must say 'Status: active'" in out["reasons"][0]
    world = FakeWorld(state_line=STATE_LINE.replace("parked", "active"))
    code, out, _ = _main(paths, world, capsys, "--hand-off")
    assert code == 0 and out["output_state"] == "handing_off" and "--hand-off" in next(c for c in world.calls if c[:2] == ["tmux", "new-session"])


def test_not_ready_reasons_are_collected_and_nothing_starts(paths, capsys) -> None:
    world = FakeWorld(session=False, helper=True, dirty=" M x.py", unpushed="abc123 wip", state_line="Last updated: now")
    code, out, err = _main(paths, world, capsys)
    assert code == 1 and out["output_state"] == "not_ready_to_park" and out["changed"] is False
    joined = "\n".join(out["reasons"])
    for needle in ("isn't running", "already running", "uncommitted changes", "commits not on origin", "Status: parked", "Last scratchpad entry handled"):
        assert needle in joined
    assert not any(c[:2] == ["tmux", "new-session"] for c in world.calls) and err.startswith("named_agent_park: not_ready_to_park")


def test_nn_leader_never_parks(paths, capsys, tmp_path) -> None:
    (tmp_path / "wt" / "nn-leader").mkdir()
    world = FakeWorld(state_line=STATE_LINE.replace("trial", "nn-leader"))
    world_list = world.__call__

    def run(cmd, **kw):
        if "list-folder" in cmd:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"files": [{"id": "S", "name": "NN Agent State — nn-leader"}]}), "")
        return world_list(cmd, **kw)

    code = main(["nn-leader", "mac-claude"], paths=paths, run=run, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and "never parks" in out["reasons"][0]


def test_dry_run_starts_nothing(paths, capsys) -> None:
    world = FakeWorld()
    code, out, _ = _main(paths, world, capsys, "--dry-run")
    assert code == 0 and out["dry_run"] and out["planned_actions"] and not any(c[:2] == ["tmux", "new-session"] for c in world.calls)


def test_missing_config_or_state_doc_is_an_error(paths, capsys) -> None:
    paths.config.unlink()
    code, out, _ = _main(paths, FakeWorld(), capsys)
    assert code == 2 and "nn-agents.json" in out["reasons"][0]


def test_helper_tmux_failure_is_an_error(paths, capsys) -> None:
    world = FakeWorld()
    original = world.__call__

    def run(cmd, **kw):
        if cmd[:2] == ["tmux", "new-session"]:
            return subprocess.CompletedProcess(cmd, 1, "", "duplicate session: trial-park")
        return original(cmd, **kw)

    code = main(["trial", "mac-claude"], paths=paths, run=run, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and "duplicate session" in out["reasons"][0]


def test_find_entries_after_cursor_skips_own_and_others() -> None:
    assert find_scratchpad_entries_for(SCRATCHPAD, "trial", CURSOR) == ["[2026-12-08 15:54 PST — agy → nn-leader, trial]"]
    assert len(find_scratchpad_entries_for(SCRATCHPAD, "trial", "[missing]")) == 2


def _helper(paths, world, *, hand_off, cursor=CURSOR):
    lines: list[str] = []
    code = run_named_agent_park_helper(
        "trial", "mac-claude", hand_off=hand_off, cursor=cursor, docs_account="claude", paths=paths, run=world, sleep=lambda s: None, log=lines.append
    )
    return code, lines


def test_helper_park_restarts_on_late_entry(paths) -> None:
    world = FakeWorld()
    code, lines = _helper(paths, world, hand_off=False)
    assert code == 0 and "restarted (late entries" in lines[-1]
    assert any(c[:2] == ["tmux", "new-session"] and c[4] == "trial" for c in world.calls)


def test_helper_park_without_late_entry_stays_parked(paths) -> None:
    world = FakeWorld(scratchpad=SCRATCHPAD.replace(", trial]", "]"))
    code, lines = _helper(paths, world, hand_off=False)
    assert code == 0 and lines[-1].endswith("trial parked") and not any(c[:2] == ["tmux", "new-session"] for c in world.calls)


def test_helper_hand_off_restarts_and_reports_failure(paths) -> None:
    code, lines = _helper(paths, FakeWorld(), hand_off=True)
    assert code == 0 and "restarted (hand-off)" in lines[-1]
    world = FakeWorld(start_fails=True)
    code, lines = _helper(paths, world, hand_off=True)
    assert code == 2 and any("FAILED: restart for hand-off failed" in line for line in lines)
    post = next(c for c in world.calls if "entry-post" in c)
    assert post[post.index("--to") + 1] == "nn-leader" and post[post.index("--from") + 1] == "trial-park"


def test_helper_reports_session_that_wont_die(paths) -> None:
    world = FakeWorld()
    original = world.__call__

    def run(cmd, **kw):
        if cmd[:2] == ["tmux", "kill-session"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return original(cmd, **kw)

    code, lines = _helper(paths, run, hand_off=True)
    assert code == 2 and any("still running" in line for line in lines)


def test_helper_entry_point_parses_the_command_park_builds(paths, capsys, monkeypatch) -> None:
    """Run main() on the exact argv the helper tmux session gets, so the two can't drift apart."""
    world = FakeWorld()
    _, out, _ = _main(paths, world, capsys)
    helper_argv = out["helper_command"][out["helper_command"].index("-m") + 2 :]
    calls: list[dict] = []
    monkeypatch.setattr("nn.named_agents.named_agent_park.run_named_agent_park_helper", lambda *a, **kw: calls.append(kw) or 0)
    assert main(helper_argv, paths=paths, run=world) == 0
    assert calls[0]["cursor"] == CURSOR and calls[0]["hand_off"] is False and paths.log("trial").parent.is_dir()
