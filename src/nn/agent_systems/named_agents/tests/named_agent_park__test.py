from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.agent_systems.named_agents.named_agent_park import (
    NamedAgentParkError,
    NamedAgentParkPaths,
    find_scratchpad_entries_for,
    find_unpushed_commits,
    main,
    report_named_agent_park_helper_failure,
    run_named_agent_park_helper,
)

ALERT_MODULE = "nn.agent_systems.named_agents.send_named_agent_alert"
CURSOR = "[2026-12-08 15:50 PST — agy → trial]"
STATE_LINE = f"Last updated: 2026-12-08 16:00 PST · Status: parked · Last scratchpad entry handled: {CURSOR}"
SCRATCHPAD = f"""Intro
{CURSOR} old message
[2026-12-08 15:52 PST — trial → agy] my own entry
[2026-12-08 15:53 PST — agy → nn-leader] not for trial
[2026-12-08 15:54 PST — agy → nn-leader, trial] late one
"""
SCRATCHPAD_CAUGHT_UP = SCRATCHPAD.replace(", trial]", "]")

# named_agent_start reads these to see the worktree's git author is already mac-claude's, so it writes nothing.
GIT_AUTHOR_ALREADY_SET = {"extensions.worktreeConfig": "true", "user.name": "mac-claude", "user.email": "1+mac-claude@users.noreply.github.com"}


class FakeWorld:
    """Answers tmux, git and nn-gdocs calls from a small table of state."""

    def __init__(
        self, *, session=True, helper=False, dirty="", unpushed="", state_line=STATE_LINE, scratchpad=SCRATCHPAD_CAUGHT_UP, start_fails=False, bullet=""
    ) -> None:
        self.session, self.helper, self.dirty, self.unpushed = session, helper, dirty, unpushed
        self.state_line, self.scratchpad, self.start_fails = state_line, scratchpad, start_fails
        self.bullet = bullet  # "- " when nn-gdocs read shows the handoff doc's header lines as Docs bullets
        self.calls: list[list[str]] = []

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
            if cmd[-1].endswith("-park"):  # a helper from an earlier park; there is none
                return fail("can't find session")
            self.session = False
            return ok()
        if cmd[:2] == ["tmux", "rename-session"]:
            return ok()
        if cmd[:2] == ["tmux", "new-session"]:
            if self.start_fails and "-park" not in cmd[4]:
                return fail("duplicate session")
            return ok()
        if cmd[0] == "git" and "config" in cmd:  # named_agent_start's git-author step: already set
            return ok(GIT_AUTHOR_ALREADY_SET[cmd[-1]])
        if cmd[0] == "git" and "symbolic-ref" in cmd:  # its worktree refresh: on a branch, so it stays
            return ok()
        if cmd[0] == "git" and "status" in cmd:
            return ok(self.dirty)
        if cmd[0] == "git" and "log" in cmd:
            return ok(self.unpushed)
        if cmd[0] == "git" and "ls-remote" in cmd:  # no pull requests
            return ok()
        if "list-folder" in cmd:
            return ok(json.dumps({"files": [{"id": "STATE", "name": "NN trial__handoff"}, {"id": "X", "name": "Other"}]}))
        if "read" in cmd:
            text = self.scratchpad if cmd[-1] == "SCRATCH" else f"{self.bullet}Index: header\n\n{self.bullet}{self.state_line}\n## 0. First Actions"
            return ok(json.dumps({"text": text}))
        if "edit-replace" in cmd:
            self.state_line = self.state_line.replace(cmd[cmd.index("--find") + 1], cmd[cmd.index("--replace") + 1], 1)
            return ok("{}")
        if ALERT_MODULE in cmd or cmd[0] == "osascript":
            return ok("{}")
        raise AssertionError(f"unexpected command {cmd}")


@pytest.fixture
def paths(tmp_path: Path) -> NamedAgentParkPaths:
    p = NamedAgentParkPaths(
        worktrees_folder=tmp_path / "wt",
        sessions_folder=tmp_path / "sessions",
        instructions_folder=tmp_path / "cfg",
        github_token_folder=tmp_path / "tok",
        claude_json=tmp_path / "claude.json",
        state_folder=tmp_path / "state",
        claude_projects_folder=tmp_path / "claude-projects",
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
    assert helper[4] == "trial-quiet-park" and helper[helper.index("--cursor") + 1] == CURSOR and "--hand-off" not in helper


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
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"files": [{"id": "S", "name": "NN nn-leader__handoff"}]}), "")
        return world_list(cmd, **kw)

    code = main(["nn-leader", "mac-claude"], paths=paths, run=run, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and "never parks" in out["reasons"][0]


def test_dry_run_starts_nothing(paths, capsys) -> None:
    world = FakeWorld()
    code, out, _ = _main(paths, world, capsys, "--dry-run")
    assert code == 0 and out["dry_run"] and out["planned_actions"] and not any(c[:2] == ["tmux", "new-session"] for c in world.calls)


def test_missing_config_or_handoff_doc_is_an_error(paths, capsys) -> None:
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
    world = FakeWorld(scratchpad=SCRATCHPAD)
    code, lines = _helper(paths, world, hand_off=False)
    assert code == 0 and "restarted (late entries" in lines[-1]
    assert any(c[:2] == ["tmux", "new-session"] and c[4] == "trial" for c in world.calls)


def test_helper_lets_a_busy_session_finish_before_ending_it(paths, monkeypatch) -> None:
    world = FakeWorld()
    states = iter(["busy", "waiting", "shell"])
    killed_while = []

    def find_live_session(name, folder):
        assert (name, folder) == ("trial", paths.sessions_folder)
        killed_while.append(world.session)
        return {"status": next(states)}

    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_park.find_live_session", find_live_session)
    code, lines = _helper(paths, world, hand_off=False)
    assert code == 0 and killed_while == [True, True, True] and not world.session
    assert any("waited 2s more" in line for line in lines)


def test_helper_leaves_a_session_that_stays_busy_past_the_limit_running_and_reports_it(paths, monkeypatch) -> None:
    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_park.find_live_session", lambda name, folder: {"status": "busy"})
    world = FakeWorld()
    code, lines = _helper(paths, world, hand_off=False)
    assert code == 2 and world.session and any("was still working 1800s after it asked to park" in line for line in lines)
    (alert,) = [call[-1] for call in world.calls if ALERT_MODULE in call]
    assert "run named_agent_park again" in alert and "start it by hand" not in alert


@pytest.mark.parametrize("states", [["shell"], ["busy", "shell"]])
def test_helper_does_not_restart_for_an_entry_handled_in_the_last_turn(paths, monkeypatch, states) -> None:
    states = iter(states)
    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_park.find_live_session", lambda name, folder: {"status": next(states)})
    late = "[2026-12-08 15:54 PST — agy → nn-leader, trial]"
    world = FakeWorld(scratchpad=SCRATCHPAD, state_line=STATE_LINE.replace(CURSOR, late))
    code, lines = _helper(paths, world, hand_off=False)
    assert code == 0 and lines[-1].endswith("trial parked")


def test_helper_park_without_late_entry_stays_parked(paths) -> None:
    world = FakeWorld()
    code, lines = _helper(paths, world, hand_off=False)
    assert code == 0 and lines[-1].endswith("trial parked") and not any(c[:2] == ["tmux", "new-session"] for c in world.calls)


def test_helper_hand_off_restarts_and_reports_failure(paths) -> None:
    code, lines = _helper(paths, FakeWorld(), hand_off=True)
    assert code == 0 and "restarted (hand-off)" in lines[-1]
    world = FakeWorld(start_fails=True)
    code, lines = _helper(paths, world, hand_off=True)
    assert code == 2 and any("FAILED: restart for hand-off failed" in line for line in lines)
    alert = next(c for c in world.calls if ALERT_MODULE in c)
    assert "--about=trial" in alert and alert[alert.index("--from") + 1] == "trial-park"
    assert alert[alert.index("--detach") + 1] == str(paths.state_folder / "named-agent-alerts.log")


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
    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_park.run_named_agent_park_helper", lambda *a, **kw: calls.append(kw) or 0)
    assert main(helper_argv, paths=paths, run=world) == 0
    assert calls[0]["cursor"] == CURSOR and calls[0]["hand_off"] is False and paths.log("trial").parent.is_dir()


def test_missing_token_or_instructions_refuses_before_any_kill(paths, capsys) -> None:
    world = FakeWorld(state_line=STATE_LINE.replace("parked", "active"))
    code = main(["trial", "mac-claud", "--hand-off"], paths=paths, run=world, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and "couldn't be started again" in out["reasons"][0] and "mac-claud.token" in out["reasons"][0]
    assert world.session and not any(c[:2] == ["tmux", "new-session"] for c in world.calls)
    paths.instructions("trial").unlink()
    code = main(["trial", "mac-claude", "--hand-off"], paths=paths, run=world, python="PY")
    assert code == 1 and "trial__instructions.md" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_unpushed_check_looks_only_at_this_worktree_head_and_own_branches(paths, capsys) -> None:
    world = FakeWorld()
    _main(paths, world, capsys)
    log = next(c for c in world.calls if c[0] == "git" and "log" in c)
    assert "--branches" not in log and log[log.index("log") + 1 : log.index("--not")] == ["HEAD", "--glob=refs/heads/trial/*"]


def test_commits_in_a_merged_pull_request_count_as_pushed_after_its_branch_is_pruned(tmp_path) -> None:
    origin, clone = tmp_path / "origin.git", tmp_path / "clone"

    def git(folder: Path, *arguments: str) -> None:
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments], check=True, capture_output=True)

    def commit(message: str) -> None:
        git(clone, "commit", "--allow-empty", "-m", message)

    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True)
    git(clone, "switch", "-c", "main")
    commit("first")
    git(clone, "push", "origin", "main")
    git(clone, "switch", "-c", "trial/task")
    commit("task work")
    git(clone, "push", "origin", "trial/task", "trial/task:refs/pull/1/head")
    git(clone, "switch", "main")
    # Another clone pushed one more commit to the pull request, and this clone never fetched it.
    final_head = subprocess.run(
        ["git", "-C", str(origin), "-c", "user.name=o", "-c", "user.email=o@example.com", "commit-tree", "main^{tree}", "-p", "trial/task", "-m", "more"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    git(origin, "update-ref", "refs/pull/1/head", final_head)
    git(origin, "update-ref", "-d", "refs/heads/trial/task")
    git(clone, "fetch", "--prune", "origin")
    assert find_unpushed_commits("trial", clone, subprocess.run) == ""

    git(clone, "switch", "trial/task")
    commit("made after the merge")
    unpushed = find_unpushed_commits("trial", clone, subprocess.run)
    assert "made after the merge" in unpushed and "task work" not in unpushed

    git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    with pytest.raises(NamedAgentParkError, match="git ls-remote failed"):
        find_unpushed_commits("trial", clone, subprocess.run)


@pytest.mark.parametrize(
    "program, error, needle",
    [("git", subprocess.TimeoutExpired(["git"], 30), "timed out"), ("tmux", FileNotFoundError("No such file or directory: 'tmux'"), "No such file")],
)
def test_missing_or_hung_tmux_or_git_is_an_error_not_a_crash(paths, capsys, program, error, needle) -> None:
    world = FakeWorld()
    original = world.__call__

    def run(cmd, **kw):
        assert cmd[0] not in ("git", "tmux") or kw.get("timeout"), f"{cmd[0]} called without a timeout"
        if cmd[0] == program:
            raise error
        return original(cmd, **kw)

    code = main(["trial", "mac-claude"], paths=paths, run=run, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["reasons"][0].startswith(f"{program} failed to run") and needle in out["reasons"][0] and out["changed"] is False


def test_config_that_is_not_an_object_is_an_error(paths, capsys) -> None:
    paths.config.write_text("[]", encoding="utf-8")
    code, out, _ = _main(paths, FakeWorld(), capsys)
    assert code == 2 and "not an object" in out["reasons"][0]


@pytest.mark.parametrize("name", ["trial-park", "Trial-PARK"])
def test_park_helper_names_are_refused(paths, capsys, name) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([name, "mac-claude"], paths=paths, run=FakeWorld(), python="PY")
    assert exit_info.value.code == 2 and "reserved for park helper" in capsys.readouterr().err


def test_abbreviated_options_are_refused(paths, capsys) -> None:
    with pytest.raises(SystemExit):
        main(["trial", "mac-claude", "--hand"], paths=paths, run=FakeWorld(), python="PY")


def test_handoff_doc_rule_before_header_line_is_skipped(paths, capsys) -> None:
    world = FakeWorld(state_line=f"---\n{STATE_LINE}")
    code, out, _ = _main(paths, world, capsys)
    assert code == 0 and out["cursor"] == CURSOR


def test_find_entries_reads_every_header_form_and_skips_alerts() -> None:
    text = f"""{CURSOR} old
[2026-12-08 16:00 PST — agy -> My_Agent] ascii arrow, underscore and capitals
## [2026-12-08 16:01 PST - nn-leader → my_agent] heading, plain dash
[+SUGGESTED_INS:[2026-12-08 16:02 PST – agy → codex, MY_AGENT] suggested
[2026-12-08 16:03 PST — my_agent-park → my_agent, nn-leader] park alert
[2026-12-08 16:04 PST — named-agent-resume-daemon → my_agent] daemon alert
[2026-12-08 16:05 PST — My_Agent → my_agent] its own
"""
    assert find_scratchpad_entries_for(text, "my_agent", CURSOR) == [
        "[2026-12-08 16:00 PST — agy -> My_Agent]",
        "[2026-12-08 16:01 PST - nn-leader → my_agent]",
        "[2026-12-08 16:02 PST – agy → codex, MY_AGENT]",
    ]


@pytest.mark.parametrize("platform, notified", [("linux", False), ("darwin", True)])
def test_failure_report_notifies_only_on_macos(paths, platform, notified) -> None:
    world = FakeWorld()
    lines: list[str] = []
    assert report_named_agent_park_helper_failure("trial", 'it "broke"', paths, "claude", world, lines.append, platform=platform) == 2
    osascript = [c for c in world.calls if c[0] == "osascript"]
    assert bool(osascript) is notified and any(ALERT_MODULE in c for c in world.calls)
    if notified:
        assert osascript[0][3] == f"trial park/hand-off failed; see {paths.log('trial')}"


def test_failure_report_survives_a_missing_osascript(paths) -> None:
    world = FakeWorld()
    original = world.__call__

    def run(cmd, **kw):
        if cmd[0] == "osascript":
            raise FileNotFoundError("osascript")
        return original(cmd, **kw)

    lines: list[str] = []
    assert report_named_agent_park_helper_failure("trial", "x", paths, "claude", run, lines.append, platform="darwin") == 2
    assert "could not show the notification" in lines[-1]


def test_helper_entry_point_reports_unexpected_errors(paths, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("tmux went away")

    monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_park.run_named_agent_park_helper", boom)
    world = FakeWorld()
    code = main(["--inside-helper", "trial", "mac-claude", "--cursor", CURSOR, "--docs-account", "claude"], paths=paths, run=world)
    assert code == 2 and "unexpected RuntimeError: tmux went away" in paths.log("trial").read_text(encoding="utf-8")
    assert any(ALERT_MODULE in c for c in world.calls)


def test_helper_restart_finding_agent_already_running_is_not_a_failure(paths) -> None:
    """Someone else (say the resume daemon) started NAME between the kill and the restart."""
    world = FakeWorld()
    original = world.__call__
    checks_after_kill: list[int] = []

    def run(cmd, **kw):
        if cmd[:2] == ["tmux", "has-session"] and cmd[-1] == "=trial" and not world.session:
            checks_after_kill.append(1)
            if len(checks_after_kill) > 1:
                return subprocess.CompletedProcess(cmd, 0, "", "")
        return original(cmd, **kw)

    code, lines = _helper(paths, run, hand_off=True)
    assert code == 0 and "already running" in lines[-1] and not any(ALERT_MODULE in c for c in world.calls)


def _test_config(tmp_path: Path) -> Path:
    config = tmp_path / "nn-agents__test.json"
    config.write_text(json.dumps({"folder_id": "TEST-FOLDER", "scratchpad_id": "TEST-SCRATCH"}), encoding="utf-8")
    return config


def _world_on_test_drive(world: FakeWorld):
    """Serve the test folder and test scratchpad; any call naming the real Drive IDs fails the test."""

    def run(cmd, **kw):
        cmd = list(cmd)
        assert "FOLDER" not in cmd and "SCRATCH" not in cmd, f"used the default config's Drive IDs: {cmd}"
        translated = ["FOLDER" if a == "TEST-FOLDER" else "SCRATCH" if a == "TEST-SCRATCH" else a for a in cmd]
        world.calls.append(cmd)
        return world(translated, **kw)

    return run


def test_config_option_reaches_the_park_checks_and_the_helper(paths, capsys, tmp_path, monkeypatch) -> None:
    """--config feeds the checks, is passed on to the detached helper, and the helper reads and alerts on its scratchpad."""
    test_config = _test_config(tmp_path)
    world = FakeWorld(start_fails=True)
    run = _world_on_test_drive(world)
    code = main(["trial", "mac-claude", "--config", str(test_config)], paths=paths, run=run, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["output_state"] == "parking"
    assert any("list-folder" in c and "TEST-FOLDER" in c for c in world.calls)
    helper_argv = out["helper_command"][out["helper_command"].index("-m") + 2 :]
    assert helper_argv[helper_argv.index("--config") + 1] == str(test_config)

    real_helper = run_named_agent_park_helper
    monkeypatch.setattr(
        "nn.agent_systems.named_agents.named_agent_park.run_named_agent_park_helper",
        lambda *a, **kw: real_helper(*a, **{**kw, "sleep": lambda s: None}),
    )
    assert any("read" in c and "TEST-SCRATCH" in c for c in world.calls)  # the pre-park cursor check
    world.calls.clear()
    world.scratchpad = SCRATCHPAD  # an entry for trial lands in the 20 s before the helper ends the session
    assert main(helper_argv, paths=paths, run=run) == 2  # the late entry's restart fails, so the helper alerts
    assert any("read" in c and "TEST-SCRATCH" in c for c in world.calls)
    alert = next(c for c in world.calls if ALERT_MODULE in c)
    assert alert[alert.index("--scratchpad") + 1] == "TEST-SCRATCH" and alert[alert.index("--config") + 1] == str(test_config)


def test_without_config_option_the_helper_gets_the_default_config(paths, capsys) -> None:
    _, out, _ = _main(paths, FakeWorld(), capsys)
    helper = out["helper_command"]
    assert helper[helper.index("--config") + 1] == str(paths.config)


def test_config_option_expands_home_and_makes_the_path_absolute(paths, capsys, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _test_config(tmp_path)
    world = FakeWorld()
    code = main(["trial", "mac-claude", "--config", "~/nn-agents__test.json"], paths=paths, run=_world_on_test_drive(world), python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    helper = out["helper_command"]
    assert helper[helper.index("--config") + 1] == str(tmp_path / "nn-agents__test.json")


def test_missing_config_option_file_is_an_error_naming_it(paths, capsys, tmp_path) -> None:
    missing = tmp_path / "nowhere.json"
    code = main(["trial", "mac-claude", "--config", str(missing)], paths=paths, run=FakeWorld(), python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["output_state"] == "error" and str(missing) in out["reasons"][0]


def test_park_refuses_while_an_entry_for_the_agent_follows_the_cursor(paths, capsys) -> None:
    # The 2026-12-08 22:31 churn: the session read the 22:07 entry, left its cursor on 22:05 and parked, so the helper
    # restarted it just to reread that entry. Now the live session is told to record it instead.
    cursor = "[2026-12-08 22:05 PST — nn-leader → trial, agy]"
    late = "[2026-12-08 22:07 PST — agy → trial, nn-leader]"
    scratchpad = f"{cursor} merged\n[2026-12-08 22:06 PST — trial → agy] please re-review\n{late} approved, FYI\n"
    world = FakeWorld(state_line=STATE_LINE.replace(CURSOR, cursor), scratchpad=scratchpad)
    code, out, _ = _main(paths, world, capsys)
    assert code == 1 and out["output_state"] == "not_ready_to_park"
    assert f"follow your cursor: {late}" in out["reasons"][0] and f"to {late} in the handoff doc" in out["reasons"][0]
    assert not any(c[:2] == ["tmux", "new-session"] for c in world.calls)
    world = FakeWorld(state_line=STATE_LINE.replace(CURSOR, late), scratchpad=scratchpad)
    code, out, _ = _main(paths, world, capsys)
    assert code == 0 and out["output_state"] == "parking"


def test_park_refuses_a_cursor_that_is_not_on_the_scratchpad(paths, capsys) -> None:
    scratchpad = "[2026-12-08 08:00 PST — agy → trial] hello\n[2026-12-08 10:00 PST — agy → trial] again\n"
    world = FakeWorld(state_line=STATE_LINE.replace(CURSOR, "[2026-12-08 09:00 PST — agy → trial]"), scratchpad=scratchpad)
    code, out, _ = _main(paths, world, capsys)
    assert code == 1 and "isn't an entry header on the scratchpad" in out["reasons"][0]


def test_parks_on_an_archived_cursor_unless_a_live_entry_is_unhandled(paths, capsys) -> None:
    state_line = STATE_LINE.replace(CURSOR, "[2026-12-01 09:00 PST — agy → trial]")
    world = FakeWorld(state_line=state_line, scratchpad="[2026-12-08 08:00 PST — agy → claude] not for trial\n")
    code, out, _ = _main(paths, world, capsys)
    assert code == 0 and out["output_state"] == "parking"
    late = "[2026-12-08 08:00 PST — agy → trial]"
    code, out, _ = _main(paths, FakeWorld(state_line=state_line, scratchpad=f"{late} for trial\n"), capsys)
    assert code == 1 and f"follow your cursor: {late}" in out["reasons"][0]


def test_hand_off_does_not_check_the_cursor_against_the_scratchpad(paths, capsys) -> None:
    world = FakeWorld(state_line=STATE_LINE.replace("parked", "active"), scratchpad=SCRATCHPAD)
    code, out, _ = _main(paths, world, capsys, "--hand-off")
    assert code == 0 and out["output_state"] == "handing_off"
    assert not any("read" in c and c[-1] == "SCRATCH" for c in world.calls)


def test_park_scratchpad_read_failure_is_an_error(paths, capsys) -> None:
    world = FakeWorld()
    original = world.__call__

    def run(cmd, **kw):
        if "read" in cmd and cmd[-1] == "SCRATCH":
            return subprocess.CompletedProcess(cmd, 1, "", "quota exceeded")
        return original(cmd, **kw)

    code = main(["trial", "mac-claude"], paths=paths, run=run, python="PY")
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["output_state"] == "error" and "quota exceeded" in out["reasons"][0]


def test_bulleted_handoff_doc_lines_still_give_the_cursor(paths, capsys) -> None:
    code, out, _ = _main(paths, FakeWorld(bullet="- "), capsys)
    assert code == 0 and out["output_state"] == "parking" and out["cursor"] == CURSOR


@pytest.mark.parametrize(("arguments", "status", "again"), [([], "parked", "park again"), (["--hand-off"], "active", "hand off again")])
def test_parking_says_how_to_cancel_it_for_a_message_that_needs_more_work(paths, capsys, arguments, status, again) -> None:
    world = FakeWorld(state_line=STATE_LINE.replace("Status: parked", f"Status: {status}"))
    assert main(["trial", "mac-claude", *arguments], paths=paths, run=world, python="PY") == 0
    told = json.loads(capsys.readouterr().out)["next"]
    assert (
        "end your turn now" in told
        and "commit and push, and update your handoff doc before you end your turn" in told
        and f"tmux kill-session -t =trial{'-park' if arguments else '-quiet-park'})" in told
        and "Status to active" in told
    )
    assert f"{again} with the same command" in told


@pytest.mark.parametrize("hand_off", [False, True])
def test_the_helper_deletes_the_session_record_before_it_ends_the_session(paths, hand_off) -> None:
    paths.state_folder.mkdir()
    record = paths.session_record("trial")
    record.write_text('{"session_id": "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8", "resumed_at": null}')
    transcript = paths.claude_projects_folder / "p" / "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}")
    world = FakeWorld()

    def run(cmd, **kwargs):
        if list(cmd[:2]) == ["tmux", "kill-session"]:
            assert not record.exists()
        return world(cmd, **kwargs)

    code = run_named_agent_park_helper(
        "trial", "mac-claude", hand_off=hand_off, cursor=CURSOR, docs_account="claude", paths=paths, run=run, sleep=lambda _: None, log=lambda _: None
    )
    assert code == 0
    assert not any("--resume" in call for call in world.calls)  # a hand-off starts a new session
    assert record.exists() is hand_off


@pytest.mark.parametrize("source", ["running session", "session record", "neither"])
def test_a_hand_off_passes_the_ended_sessions_transcript_to_the_new_one(paths, monkeypatch, source) -> None:
    ended = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
    if source != "neither":
        paths.state_folder.mkdir()
        recorded = "00000000-0000-4000-8000-000000000000" if source == "running session" else ended  # a /clear changes the running session's ID
        paths.session_record("trial").write_text(json.dumps({"session_id": recorded, "resumed_at": None}))
    if source == "running session":
        monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_park.find_live_session", lambda name, folder: {"sessionId": ended})
    transcript = paths.claude_projects_folder / "p" / f"{ended}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}")
    world = FakeWorld()
    code, lines = _helper(paths, world, hand_off=True)
    start = next(call for call in world.calls if call[:2] == ["tmux", "new-session"])
    assert code == 0
    if source == "neither":
        assert "--previous_transcript" not in start and any("can't read trial's old dialog" in line for line in lines)
    else:
        assert start[-2:] == ["--previous_transcript", str(transcript)]


def test_a_restart_after_a_park_passes_no_transcript(paths) -> None:
    ended = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
    paths.state_folder.mkdir()
    paths.session_record("trial").write_text(json.dumps({"session_id": ended, "resumed_at": None}))
    transcript = paths.claude_projects_folder / "p" / f"{ended}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}")
    world = FakeWorld(scratchpad=SCRATCHPAD)
    code, _ = _helper(paths, world, hand_off=False)
    assert code == 0 and "--previous_transcript" not in next(call for call in world.calls if call[:2] == ["tmux", "new-session"])


QUIET_WAIT_S = 30
GRACE_S = 20  # after the helper has taken the name trial-park


PARKING_TURN_ENDS = 3  # the turn that ran named_agent_park


class QuietParkClock:
    """Time in seconds since the helper started, and the session record Claude Code would show at that time."""

    def __init__(self, world, monkeypatch, *, turn=None, unreadable_at=()) -> None:
        self.now, self.world, self.turn, self.unreadable_at = 0, world, turn, unreadable_at  # turn: (start, end) of a new turn
        self.renamed_at = self.killed_at = None
        monkeypatch.setattr("nn.agent_systems.named_agents.named_agent_park.find_live_session", self.find_live_session)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def find_live_session(self, name, folder):
        if self.now in self.unreadable_at or not self.world.session:
            return None
        is_in_turn = self.now < PARKING_TURN_ENDS or (self.turn is not None and self.turn[0] <= self.now < self.turn[1])
        return {"status": "busy" if is_in_turn else "idle"}

    def run(self, cmd, **kwargs):
        if list(cmd[:2]) == ["tmux", "rename-session"]:
            assert cmd[2:] == ["-t", "=trial-quiet-park", "trial-park"]
            self.renamed_at = self.now
        if list(cmd[:2]) == ["tmux", "kill-session"]:
            self.killed_at = self.now
        return self.world(cmd, **kwargs)

    def park(self, paths) -> tuple[int, list[str]]:
        lines: list[str] = []
        code = run_named_agent_park_helper(
            "trial",
            "mac-claude",
            hand_off=False,
            cursor=CURSOR,
            docs_account="claude",
            paths=paths,
            quiet_wait_s=QUIET_WAIT_S,
            run=self.run,
            sleep=self.sleep,
            log=lines.append,
        )
        return code, lines


def test_a_park_ends_the_session_only_after_the_quiet_time_and_a_last_look(paths, monkeypatch) -> None:
    clock = QuietParkClock(FakeWorld(), monkeypatch, unreadable_at=(0, 25, 45))
    code, lines = clock.park(paths)
    assert code == 0 and lines[-1].endswith("trial parked")
    assert clock.renamed_at == PARKING_TURN_ENDS + QUIET_WAIT_S and clock.killed_at == clock.renamed_at + GRACE_S
    assert "Status: parked" in clock.world.state_line


RENAMED = PARKING_TURN_ENDS + QUIET_WAIT_S


@pytest.mark.parametrize(
    "turn",
    [(8, 12), (8, 40), (RENAMED, RENAMED + 2), (RENAMED + 1, RENAMED + 3), (RENAMED + GRACE_S, RENAMED + GRACE_S + 2)],
    ids=["soon after the parking turn", "soon, and long", "last quiet second", "just after the rename", "last second"],
)
def test_a_message_during_the_wait_cancels_the_park_and_sets_the_handoff_doc_to_active(paths, monkeypatch, turn) -> None:
    clock = QuietParkClock(FakeWorld(), monkeypatch, turn=turn)
    paths.state_folder.mkdir()
    paths.session_record("trial").write_text("{}")
    code, lines = clock.park(paths)
    assert code == 0 and clock.killed_at is None and clock.world.session
    assert "Status: active" in clock.world.state_line and "Status: parked" not in clock.world.state_line
    assert paths.session_record("trial").exists()  # a crash after this must still resume the session
    assert "cancelled" in lines[-1]


def test_parking_again_ends_a_waiting_helper_before_it_reads_the_handoff_doc(paths, capsys) -> None:
    world = FakeWorld()
    _main(paths, world, capsys)
    programs = [call[1] if call[0] == "tmux" else "read" if "read" in call else "" for call in world.calls]
    assert programs.index("kill-session") < programs.index("read")
    dry = FakeWorld()
    _main(paths, dry, capsys, "--dry-run")
    assert not any(call[:2] == ["tmux", "kill-session"] for call in dry.calls)


def test_a_cancelled_park_whose_handoff_doc_cant_be_changed_is_reported(paths, monkeypatch) -> None:
    world = FakeWorld()
    clock = QuietParkClock(world, monkeypatch, turn=(25, 27))
    original = clock.run
    edits = []

    def run(cmd, **kwargs):
        if "edit-replace" in cmd:
            edits.append(cmd)
            return subprocess.CompletedProcess(cmd, 2, "", "quota")
        return original(cmd, **kwargs)

    clock.run = run
    code, _ = clock.park(paths)
    (alert,) = [call[-1] for call in world.calls if ALERT_MODULE in call]
    assert code == 2 and len(edits) == 3 and world.session
    assert "Set 'Status: active'" in alert and "start it by hand" not in alert


def test_a_helper_that_cant_take_the_park_name_leaves_the_session_running(paths, monkeypatch) -> None:
    world = FakeWorld()
    clock = QuietParkClock(world, monkeypatch)
    original = clock.run
    clock.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "duplicate") if cmd[1] == "rename-session" else original(cmd, **kw)
    code, lines = clock.park(paths)
    assert code == 2 and world.session and any("couldn't rename" in line for line in lines)


@pytest.mark.parametrize(
    ("setting", "arguments", "session", "wait"),
    [({}, [], "trial-quiet-park", "600"), ({"park_quiet_wait_s": 0}, [], "trial-park", "0"), ({}, ["--hand-off"], "trial-park", "0")],
)
def test_only_a_park_waits_for_quiet_and_the_config_can_change_how_long(paths, capsys, setting, arguments, session, wait) -> None:
    paths.config.write_text(json.dumps({"folder_id": "FOLDER", "scratchpad_id": "SCRATCH", **setting}), encoding="utf-8")
    world = FakeWorld(state_line=STATE_LINE.replace("parked", "active") if arguments else STATE_LINE)
    code, output, _ = _main(paths, world, capsys, *arguments)
    helper = output["helper_command"]
    assert code == 0 and helper[4] == session and helper[helper.index("--quiet-wait-s") + 1] == wait
    replaced, started = [call for call in world.calls if call[:2] in (["tmux", "kill-session"], ["tmux", "new-session"])]
    assert replaced[-1] == "=trial-quiet-park" and started == helper


@pytest.mark.parametrize("seconds", [-1, True, "600", 1.5])
def test_a_bad_quiet_wait_is_an_error_and_nothing_starts(paths, capsys, seconds) -> None:
    paths.config.write_text(json.dumps({"folder_id": "FOLDER", "scratchpad_id": "SCRATCH", "park_quiet_wait_s": seconds}), encoding="utf-8")
    world = FakeWorld()
    code, output, _ = _main(paths, world, capsys)
    assert code == 2 and "park_quiet_wait_s" in output["reasons"][0] and not any(call[:2] == ["tmux", "new-session"] for call in world.calls)
