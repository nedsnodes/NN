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
    assert calls[0]["cursor"] == CURSOR and calls[0]["hand_off"] is False and calls[0]["quiet_wait_s"] == 600 and paths.log("trial").parent.is_dir()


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
    later_turn = ("before you leave background work running, run that tmux command and check the Status yourself", "set Status to parked and park again")
    assert all(line in told for line in later_turn) is (not arguments)  # only a park waits, so only it can meet a later turn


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
    clock = QuietParkClock(FakeWorld(), monkeypatch, unreadable_at=(25, 45))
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


# --- The promises in section 3 of agent_systems__contract, through the functions that it names.

NAME, ACCOUNT = "trial", "test-account"
SCRATCHPAD_ID, HANDOFF_ID, FOLDER_ID = "SCRATCHPAD", "HANDOFF", "FOLDER"
LATE = "[2026-12-08 15:54 PST — agy → other, trial]"
OLD_ID = "6fb3c1a2-27f7-4af4-bb26-d7a6bdc4d5d8"
QUIET, PARK = f"{NAME}-quiet-park", f"{NAME}-park"


@pytest.fixture
def ready(box):
    """trial is in the turn that runs named_agent_park, and is ready for it."""
    box.start_session(status="busy", sessionId=OLD_ID)
    box.record.write_text(json.dumps({"session_id": OLD_ID, "resumed_at": None}))
    box.transcript = box.write_transcript(OLD_ID)
    return box


@pytest.fixture
def park(ready, capsys):
    """Runs the command and returns its exit code and its JSON object."""

    def run_main(*options, name=NAME):
        code = main([name, ACCOUNT, *options], paths=ready.park_paths, run=ready.run, python="PY")
        output = json.loads(capsys.readouterr().out)
        assert {"output_state", "name", "hand_off", "dry_run", "changed", "reasons"} <= output.keys()
        assert (output["name"], output["hand_off"], output["dry_run"]) == (name, "--hand-off" in options, "--dry-run" in options)
        return code, output

    return run_main


def set_status(box, status):
    box.docs[HANDOFF_ID] = box.docs[HANDOFF_ID].replace("Status: parked", f"Status: {status}")


def fail(match, returncode=1, stdout="", error=None):
    def respond(command):
        if not match(command):
            return None
        if error:
            raise error
        return subprocess.CompletedProcess(command, returncode, stdout, "it failed")

    return respond


def helpers(box):
    return [command[command.index("-s") + 1] for command in box.started()]


def state(box):
    """What a park may not change, leaving out what git fetched."""
    files = {path: content for path, content in box.files_and_contents().items() if "/.git/" not in path and "origin.git" not in path}
    return files, box.git("rev-parse", "HEAD"), box.git("status", "--porcelain", "--branch"), box.git("branch", "--list"), dict(box.docs)


# --- the results


@pytest.mark.parametrize(
    ("options", "status", "setting", "output_state", "helper"),
    [
        ([], "parked", {}, "parking", QUIET),
        ([], "parked", {"park_quiet_wait_s": 30}, "parking", QUIET),
        ([], "parked", {"park_quiet_wait_s": 0}, "parking", PARK),
        (["--hand-off"], "active", {}, "handing_off", PARK),
    ],
)
def test_a_ready_agent_gets_a_helper_and_goes_on_running(ready, park, options, status, setting, output_state, helper):
    set_status(ready, status)
    ready.write_config(**setting)
    before = state(ready)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"]) == (0, output_state, True) and output["next"]
    assert helpers(ready) == [helper] and NAME in ready.tmux
    assert state(ready) == before


@pytest.mark.parametrize(("options", "status", "output_state"), [([], "parked", "parking"), (["--hand-off"], "active", "handing_off")])
def test_a_dry_run_changes_nothing_and_leaves_an_earlier_helper(ready, park, options, status, output_state):
    set_status(ready, status)
    ready.tmux.add(QUIET)
    before = state(ready)
    code, output = park(*options, "--dry-run")
    assert (code, output["output_state"], output["changed"]) == (0, output_state, True)
    assert ready.started() == [] and ready.tmux == {NAME, QUIET} and state(ready) == before


@pytest.mark.parametrize(
    "arguments",
    [
        [], [NAME], [NAME, ACCOUNT, "extra"], [NAME, ACCOUNT, "--unknown"], ["_trial", ACCOUNT], ["tri.al", ACCOUNT], ["", ACCOUNT], [NAME, "../account"],
        ["trial-park", ACCOUNT], ["trial-PARK", ACCOUNT], ["trial-quiet-park", ACCOUNT],
    ],
)  # fmt: skip
def test_a_bad_argument_exits_2_with_usage_on_stderr_only(ready, capsys, arguments):
    with pytest.raises(SystemExit) as exit_info:
        main(arguments, paths=ready.park_paths, run=ready.run)
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out == "" and "usage" in printed.err
    assert ready.commands == []


def test_help_exits_0(ready):
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"], paths=ready.park_paths, run=ready.run)
    assert exit_info.value.code == 0


# --- ready to park


def push(box, *refs):
    box.git("push", "-q", "origin", *refs)


def merge_and_delete_a_pull_request(box):
    box.git("switch", "-q", "-c", "trial/task")
    box.commit("task")
    push(box, "trial/task", "trial/task:refs/pull/7/head")
    push(box, "--delete", "trial/task")
    box.git("fetch", "-q", "--prune", "origin")


def commit_on_a_branch(box, branch):
    box.git("switch", "-q", "-c", branch)
    box.commit("work")
    box.git("switch", "-q", "--detach", "origin/main")


NOT_READY = {
    "NAME isn't running": lambda box: box.end_session(),
    "a helper is closing NAME": lambda box: box.tmux.add(PARK),
    "no instructions": lambda box: box.instructions.unlink(),
    "blank instructions": lambda box: box.instructions.write_text("\n"),
    "no token": lambda box: box.token.unlink(),
    "blank token": lambda box: box.token.write_text(" "),
    "an edited file": lambda box: (box.worktree / "first").write_text("edited"),
    "an untracked file": lambda box: (box.worktree / "new").write_text("new"),
    "an unpushed commit at HEAD": lambda box: box.commit("work"),
    "an unpushed commit on NAME's branch": lambda box: commit_on_a_branch(box, "trial/task"),
    "a commit made after the pull request": lambda box: (merge_and_delete_a_pull_request(box), box.commit("later")),
    "no cursor": lambda box: box.docs.update({HANDOFF_ID: box.docs[HANDOFF_ID].replace(CURSOR, "")}),
    "no Status": lambda box: box.docs.update({HANDOFF_ID: box.docs[HANDOFF_ID].replace("Status", "State")}),
    "a cursor below the first body line": lambda box: box.docs.update({HANDOFF_ID: box.docs[HANDOFF_ID].replace(" · Last scratchpad", "\nLast scratchpad")}),
}
ONLY_FOR_A_PARK = {
    "a cursor that isn't there": lambda box: box.docs.update(
        {SCRATCHPAD_ID: "[2026-12-08 15:00 PST — agy → other] a\n[2026-12-08 16:00 PST — agy → other] b\n"}
    ),
    "a scratchpad with no entries": lambda box: box.docs.update({SCRATCHPAD_ID: "Intro\n"}),
    "a new entry": lambda box: box.docs.update({SCRATCHPAD_ID: f"{CURSOR} a\n{LATE} b\n"}),
    "a new entry after an archived cursor": lambda box: box.docs.update({SCRATCHPAD_ID: f"{LATE} b\n"}),
}


@pytest.mark.parametrize("change", (NOT_READY | ONLY_FOR_A_PARK).values(), ids=NOT_READY | ONLY_FOR_A_PARK)
def test_an_agent_that_is_not_ready_is_not_parked(ready, park, change):
    change(ready)
    before = state(ready)
    code, output = park()
    assert (code, output["output_state"], output["changed"], len(output["reasons"])) == (1, "not_ready_to_park", False, 1)
    assert ready.started() == [] and state(ready) == before


@pytest.mark.parametrize("change", NOT_READY.values(), ids=NOT_READY)
def test_an_agent_that_is_not_ready_is_not_handed_off(ready, park, change):
    set_status(ready, "active")
    change(ready)
    code, output = park("--hand-off")
    assert (code, output["output_state"], len(output["reasons"])) == (1, "not_ready_to_park", 1) and ready.started() == []


@pytest.mark.parametrize("change", ONLY_FOR_A_PARK.values(), ids=ONLY_FOR_A_PARK)
def test_a_hand_off_does_not_need_the_scratchpad_to_be_handled(ready, park, change):
    set_status(ready, "active")
    change(ready)
    assert park("--hand-off")[0] == 0


@pytest.mark.parametrize(("options", "status"), [([], "active"), (["--hand-off"], "parked")])
def test_the_handoff_docs_status_must_fit(ready, park, options, status):
    set_status(ready, status)
    assert park(*options)[0] == 1


def test_every_failed_check_is_listed_together(ready, park):
    set_status(ready, "active")
    ready.token.unlink()
    (ready.worktree / "new").write_text("new")
    ready.docs[SCRATCHPAD_ID] = f"{CURSOR} a\n{LATE} b\n"
    code, output = park()
    assert code == 1 and len(output["reasons"]) == 4


READY = {
    "a pushed branch": lambda box: (box.git("switch", "-q", "-c", "trial/task"), box.commit("work"), push(box, "trial/task")),
    "a merged pull request whose branch is gone": merge_and_delete_a_pull_request,
    "another agent's unpushed branch": lambda box: commit_on_a_branch(box, "other/task"),
    "an unpushed branch of a longer name": lambda box: commit_on_a_branch(box, "trial2/task"),
    "a new entry for someone else": lambda box: box.docs.update({SCRATCHPAD_ID: f"{CURSOR} a\n[2026-12-08 15:51 PST — agy → other] b\n"}),
    "new entries from itself, helpers and the daemon": lambda box: box.docs.update(
        {SCRATCHPAD_ID: f"{CURSOR} a\n" + "".join(f"[2026-12-08 15:5{n} PST — {sender} → trial] b\n" for n, sender in enumerate(["Trial", "other-park", "named-agent-resume-daemon"], 1))}
    ),
    "an archived cursor": lambda box: box.docs.update({SCRATCHPAD_ID: "[2026-12-08 15:51 PST — agy → other] b\n"}),
    "a repeated cursor header": lambda box: box.docs.update({SCRATCHPAD_ID: f"{CURSOR} a\n[2026-12-08 15:50 PST — other → trial] b\n{CURSOR} c\n"}),
}  # fmt: skip


@pytest.mark.parametrize("change", READY.values(), ids=READY)
def test_an_agent_is_ready_with(ready, park, change):
    change(ready)
    code, output = park()
    assert (code, output["output_state"]) == (0, "parking")


def test_nn_leader_can_hand_off_but_not_park(box, capsys):
    box.start_session("nn-leader")
    box.git("worktree", "add", "-q", "--detach", str(box.park_paths.worktrees_folder / "nn-leader"), folder=box.repository)
    (box.park_paths.instructions_folder / "nn-leader__instructions.md").write_text("Lead.")
    box.files.append({"id": "LEADER", "name": "NN nn-leader__handoff"})
    box.docs["LEADER"] = box.docs[HANDOFF_ID]
    assert main(["nn-leader", ACCOUNT], paths=box.park_paths, run=box.run) == 1
    assert len(json.loads(capsys.readouterr().out)["reasons"]) == 1
    box.docs["LEADER"] = box.docs["LEADER"].replace("parked", "active")
    assert main(["nn-leader", ACCOUNT, "--hand-off"], paths=box.park_paths, run=box.run) == 0


# --- it can't check


def is_program(name):
    return lambda command: command[0].endswith(name)


CANNOT_CHECK = {
    "no config": lambda box: box.config.unlink(),
    "config not JSON": lambda box: box.config.write_text("{"),
    "config not an object": lambda box: box.config.write_text("[]"),
    "config without folder_id": lambda box: box.write_config(folder_id=None),
    "config without scratchpad_id": lambda box: box.write_config(scratchpad_id=None),
    "no worktree": lambda box: box.git("worktree", "remove", "--force", str(box.worktree), folder=box.repository),
    "no handoff doc": lambda box: box.files.pop(0),
    "two handoff docs": lambda box: box.files.append({"id": "SECOND", "name": f"NN {NAME}__handoff"}),
    **{f"no {name}": lambda box, name=name: box.answers.append(fail(is_program(name), error=FileNotFoundError(name))) for name in ("git", "tmux", "nn-gdocs")},
    **{
        f"{name} hangs": lambda box, name=name: box.answers.append(fail(is_program(name), error=subprocess.TimeoutExpired(name, 1)))
        for name in ("git", "tmux", "nn-gdocs")
    },
    "nn-gdocs fails": lambda box: box.answers.append(fail(is_program("nn-gdocs"))),
}


@pytest.mark.parametrize("change", CANNOT_CHECK.values(), ids=CANNOT_CHECK)
def test_a_park_that_cannot_check_is_an_error(ready, park, change):
    change(ready)
    code, output = park()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and output["reasons"]
    assert ready.tmux == {NAME}


def test_a_git_fetch_that_a_check_needs_and_that_fails_is_an_error(ready, park):
    merge_and_delete_a_pull_request(ready)
    ready.answers.append(fail(lambda command: command[0] == "git" and "fetch" in command))
    code, output = park()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and ready.started() == []


def test_a_check_that_cannot_be_made_outweighs_one_that_failed(ready, park):
    ready.token.unlink()
    (ready.worktree / "new").write_text("new")
    ready.answers.append(fail(is_program("nn-gdocs")))
    code, output = park()
    assert (code, output["output_state"]) == (2, "error") and ready.started() == []


def test_the_config_and_docs_account_can_be_chosen(ready, park):
    other = ready.folder / "other.json"
    other.write_text(ready.config.read_text())
    ready.config.unlink()
    assert park("--config", str(other), "--docs-account", "agy")[0] == 0
    accounts = {command[2] for command in ready.commands if command[0].endswith("nn-gdocs")}
    assert accounts == {"agy"}


# --- park_quiet_wait_s, and a helper that can't start


def write_quiet_wait(box, value):
    """value is JSON text, because null and 600.0 matter."""
    text = json.dumps({**json.loads(box.config.read_text()), "park_quiet_wait_s": "VALUE"})
    box.config.write_text(text.replace('"VALUE"', value))


@pytest.mark.parametrize(("value", "options"), [("-1", []), ("600.0", []), ("true", []), ("600.0", ["--dry-run"])])
def test_a_quiet_wait_that_is_not_a_json_integer_of_0_or_more_is_an_error(ready, park, value, options):
    write_quiet_wait(ready, value)
    code, output = park(*options)
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and output["reasons"]
    assert ready.started() == [] and ready.tmux == {NAME}


def test_a_bad_quiet_wait_is_an_error_even_if_a_check_would_also_have_failed(ready, park):
    write_quiet_wait(ready, "600.0")
    (ready.worktree / "new").write_text("new")
    ready.docs[HANDOFF_ID] = ready.docs[HANDOFF_ID].replace("parked", "active")
    code, output = park()
    assert (code, output["output_state"]) == (2, "error") and ready.started() == []


def test_a_park_with_a_bad_quiet_wait_still_ends_a_helper_that_waits(ready, park):
    write_quiet_wait(ready, "null")
    ready.tmux.add(QUIET)
    assert park()[0] == 2 and ready.tmux == {NAME}


def test_a_hand_off_does_not_check_the_quiet_wait(ready, park):
    write_quiet_wait(ready, "600.0")
    ready.docs[HANDOFF_ID] = ready.docs[HANDOFF_ID].replace("parked", "active")
    code, output = park("--hand-off")
    assert (code, output["output_state"]) == (0, "handing_off") and ready.tmux == {NAME, PARK}


@pytest.mark.parametrize(("value", "helper"), [("0", PARK), ("1", QUIET), ("600", QUIET), ("86400", QUIET)])
def test_a_good_quiet_wait_parks(ready, park, value, helper):
    write_quiet_wait(ready, value)
    assert park()[0] == 0 and ready.tmux == {NAME, helper}


@pytest.mark.parametrize("earlier_helper", [False, True])
@pytest.mark.parametrize(
    "failure",
    [subprocess.CompletedProcess([], 1, "", "duplicate session"), FileNotFoundError("tmux"), subprocess.TimeoutExpired("tmux", 1)],
    ids=["exits 1", "can't run", "hangs"],
)
def test_a_helper_that_cannot_start_is_an_error_that_changed_nothing(ready, park, failure, earlier_helper):
    if earlier_helper:
        ready.tmux.add(QUIET)

    def respond(command):
        if command[:2] == ["tmux", "new-session"]:
            if isinstance(failure, Exception):
                raise failure
            return failure

    ready.answers.append(respond)
    code, output = park()
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and output["reasons"]
    assert ready.tmux == {NAME} and ready.record.exists()


# --- parking again


@pytest.mark.parametrize(("options", "status", "helper"), [([], "parked", QUIET), (["--hand-off"], "active", PARK)])
def test_parking_again_replaces_a_helper_that_still_waits(ready, park, options, status, helper):
    set_status(ready, status)
    ready.tmux.add(QUIET)
    assert park(*options)[0] == 0
    assert ready.tmux == {NAME, helper} and helpers(ready) == [helper]


@pytest.mark.parametrize(("change", "code"), [(lambda box: box.token.unlink(), 1), (lambda box: box.files.pop(0), 2)])
def test_a_refused_second_park_ends_the_first_one_too(ready, park, change, code):
    ready.tmux.add(QUIET)
    change(ready)
    result, output = park()
    assert (result, output["changed"]) == (code, False) and ready.tmux == {NAME}


# --- the helper


@pytest.fixture
def helper(ready):
    """Runs the helper to its end. Returns its exit code and its log lines."""

    def run_helper(*, hand_off=False, quiet_wait_s=0):
        ready.tmux.add(QUIET if quiet_wait_s else PARK)
        ready.renamed_at = ready.killed_at = None

        def watch(command):
            if command[:2] == ["tmux", "rename-session"]:
                assert command[2:] == ["-t", f"={QUIET}", PARK]
                ready.renamed_at = ready.now
            if command[:2] == ["tmux", "kill-session"] and command[-1] == f"={NAME}" and ready.killed_at is None:
                ready.killed_at = ready.now
                assert not ready.record.exists()  # deleted before the session ends

        ready.answers.append(watch)
        lines = []
        code = run_named_agent_park_helper(
            NAME, ACCOUNT, hand_off=hand_off, cursor=CURSOR, docs_account="claude", paths=ready.park_paths, quiet_wait_s=quiet_wait_s, run=ready.run,
            sleep=ready.sleep, log=lines.append,
        )  # fmt: skip
        return code, lines

    return run_helper


def busy(box, start, end, status="busy"):
    box.at(start, lambda: box.change_session(status=status))
    box.at(end, lambda: box.change_session(status="idle"))


def assert_parked(box, result):
    assert result[0] == 0 and NAME not in box.tmux and not box.record.exists() and box.alerts == []
    assert "Status: parked" in box.docs[HANDOFF_ID]


def assert_cancelled(box, result):
    assert result[0] == 0 and box.killed_at is None and NAME in box.tmux and box.record.exists() and box.alerts == []
    assert "Status: active" in box.docs[HANDOFF_ID] and "Status: parked" not in box.docs[HANDOFF_ID]


@pytest.mark.parametrize("status", ["busy", "waiting"])
@pytest.mark.parametrize(("ends", "earliest"), [(3, 20), (100, 100), (1_700, 1_700)])
def test_without_a_quiet_wait_the_session_ends_when_its_turn_is_over_but_not_within_20_seconds(ready, helper, status, ends, earliest):
    busy(ready, 0, ends, status)
    ready.change_session(status=status)
    assert_parked(ready, helper())
    assert earliest <= ready.killed_at <= earliest + 25


@pytest.mark.parametrize("quiet_wait_s", [0, 600])
def test_a_turn_that_lasts_over_1800_seconds_leaves_the_agent_running_and_alerts(ready, helper, quiet_wait_s):
    code, _ = helper(quiet_wait_s=quiet_wait_s)
    assert code == 2 and 1_800 <= ready.now < 1_900
    assert NAME in ready.tmux and ready.record.exists() and "Status: parked" in ready.docs[HANDOFF_ID]
    assert [sender for sender, _ in ready.alerts] == [PARK]


@pytest.mark.parametrize("quiet_wait_s", [30, 600])
def test_a_park_waits_for_quiet_then_20_seconds_more(ready, helper, quiet_wait_s):
    busy(ready, 0, 50)
    assert_parked(ready, helper(quiet_wait_s=quiet_wait_s))
    assert 50 + quiet_wait_s <= ready.renamed_at <= 50 + quiet_wait_s + 5
    assert 20 <= ready.killed_at - ready.renamed_at <= 25


@pytest.mark.parametrize("status", ["busy", "waiting"])
@pytest.mark.parametrize(
    ("start", "end"), [(8, 12), (8, 300), (30, 32), (64, 67)], ids=["soon and short", "soon and long", "in the middle", "in the last quiet second"]
)
def test_a_turn_during_the_quiet_wait_cancels_the_park(ready, helper, status, start, end):
    busy(ready, 0, 5)
    busy(ready, start, end, status)
    assert_cancelled(ready, helper(quiet_wait_s=60))


@pytest.mark.parametrize("after", [0.5, 10, 18.5], ids=["just after the rename", "in the middle", "in the last second"])
def test_a_turn_after_the_rename_cancels_the_park_too(ready, helper, after):
    def on_rename(command):
        if command[:2] == ["tmux", "rename-session"]:
            busy(ready, ready.now + after, ready.now + after + 3)

    busy(ready, 0, 5)
    ready.answers.append(on_rename)
    assert_cancelled(ready, helper(quiet_wait_s=60))
    assert ready.renamed_at is not None


def test_a_cancelled_park_leaves_a_status_that_the_agent_changed_itself(ready, helper):
    busy(ready, 0, 5)
    busy(ready, 30, 40)
    changed = ready.docs[HANDOFF_ID].replace("Status: parked", "Status: active") + "An old note said Status: parked.\n"
    ready.at(20, lambda: ready.docs.update({HANDOFF_ID: changed}))
    code, _ = helper(quiet_wait_s=60)
    assert code == 0 and NAME in ready.tmux and ready.docs[HANDOFF_ID] == changed and ready.alerts == []


def is_edit(command):
    return "edit-replace" in command


@pytest.mark.parametrize(("failures", "code"), [(1, 0), (2, 0), (3, 2)])
def test_a_cancelled_park_tries_the_handoff_doc_three_times_before_it_alerts(ready, helper, failures, code):
    tries = []

    def fail_first(command):
        if is_edit(command):
            tries.append(command)
            if len(tries) <= failures:
                return subprocess.CompletedProcess(command, 2, "", "quota")

    busy(ready, 0, 5)
    busy(ready, 30, 40)
    ready.answers.append(fail_first)
    assert helper(quiet_wait_s=60)[0] == code
    assert len(ready.alerts) == (failures == 3) and NAME in ready.tmux and ready.record.exists()
    assert len(tries) == min(failures + 1, 3)


def test_a_helper_that_cannot_be_renamed_leaves_the_agent_running_and_alerts(ready, helper):
    busy(ready, 0, 5)
    ready.answers.append(fail(lambda command: command[:2] == ["tmux", "rename-session"]))
    assert helper(quiet_wait_s=60)[0] == 2
    assert NAME in ready.tmux and ready.record.exists() and len(ready.alerts) == 1


@pytest.mark.parametrize("quiet_wait_s", [0, 60])
def test_a_session_that_ended_by_itself_is_no_failure(ready, helper, quiet_wait_s):
    ready.at(5, ready.end_session)
    assert_parked(ready, helper(quiet_wait_s=quiet_wait_s))


@pytest.mark.parametrize("hand_off", [False, True])
def test_a_session_that_will_not_end_is_alerted_after_60_seconds_and_nothing_more_is_done(ready, helper, hand_off):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    ready.answers.insert(0, lambda command: subprocess.CompletedProcess(command, 0, "", "") if command == ["tmux", "kill-session", "-t", f"={NAME}"] else None)
    started = ready.now
    code, _ = helper(hand_off=hand_off)
    assert code == 2 and NAME in ready.tmux and ready.started() == [] and len(ready.alerts) == 1
    assert ready.now - started >= 20 + 60


# --- after the session has ended


def test_a_hand_off_starts_a_new_session_that_gets_the_old_transcript(ready, helper):
    busy(ready, 0, 5)
    set_status(ready, "active")
    code, lines = helper(hand_off=True)
    assert code == 0 and lines[-1].endswith("launcher exit 0") and ready.alerts == []
    [command] = ready.started()
    assert command[command.index("-s") + 1] == NAME and str(ready.transcript) in " ".join(command)
    record = json.loads(ready.record.read_text())
    assert record["session_id"] != OLD_ID and record["resumed_at"] is None
    assert "Status: active" in ready.docs[HANDOFF_ID]


@pytest.mark.parametrize("hand_off", [False, True])
def test_a_restart_that_fails_leaves_the_agent_ended_and_its_handoff_doc_as_it_is_and_alerts(ready, helper, hand_off):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    ready.answers.append(fail(lambda command: command[:2] == ["tmux", "new-session"]))
    before = ready.docs[HANDOFF_ID]
    assert helper(hand_off=hand_off)[0] == 2 and ready.docs[HANDOFF_ID] == before
    assert NAME not in ready.tmux and [sender for sender, _ in ready.alerts] == [PARK]


@pytest.mark.parametrize("arrives", [10, 70])
def test_an_entry_that_arrives_before_the_agent_has_closed_starts_it_again_once(ready, helper, arrives):
    busy(ready, 0, 5)
    ready.at(arrives, lambda: ready.docs.update({SCRATCHPAD_ID: ready.docs[SCRATCHPAD_ID] + f"{LATE} b\n"}))
    code, _ = helper(quiet_wait_s=60)
    assert code == 0 and helpers(ready) == [NAME] and NAME in ready.tmux and ready.alerts == []


@pytest.mark.parametrize(
    "entry", [None, "[2026-12-08 15:54 PST — agy → other] b\n", "[2026-12-08 15:54 PST — other-park → trial] b\n", "[2026-12-08 15:54 PST — trial → trial] b\n"]
)
def test_without_an_entry_for_it_the_agent_stays_parked(ready, helper, entry):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += entry or ""
    assert_parked(ready, helper())
    assert ready.started() == []


def test_an_entry_that_the_last_turn_handled_does_not_start_the_agent(ready, helper):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    ready.at(4, lambda: ready.docs.update({HANDOFF_ID: ready.docs[HANDOFF_ID].replace(CURSOR, LATE)}))
    assert_parked(ready, helper())
    assert ready.started() == []


@pytest.mark.parametrize("entry_waits", [False, True])
def test_a_handoff_doc_that_has_lost_its_cursor_means_the_cursor_it_held_at_the_park(ready, helper, entry_waits):
    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n" if entry_waits else ""
    ready.at(4, lambda: ready.docs.update({HANDOFF_ID: ready.docs[HANDOFF_ID].replace(CURSOR, "")}))
    code, _ = helper()
    assert (code, ready.alerts) == (0, []) and helpers(ready) == ([NAME] if entry_waits else [])


# --- a scratchpad that can't be read after a park


FAILURES = {
    "exits 1": subprocess.CompletedProcess([], 1, "", "quota"),
    "prints no JSON": subprocess.CompletedProcess([], 0, "oops", ""),
    "hangs": subprocess.TimeoutExpired("nn-gdocs", 1),
}


@pytest.fixture
def close(ready):
    """Runs the helper of a park, whose first reads of the scratchpad fail. Returns its exit code and the number of those reads."""

    def run_helper(failure, failures):
        reads = []

        def respond(command):
            if command[-2:] == ["read", SCRATCHPAD_ID]:
                reads.append(command)
                if len(reads) <= failures:
                    if isinstance(failure, Exception):
                        raise failure
                    return failure

        busy(ready, 0, 5)
        ready.tmux.add(PARK)
        ready.answers.append(respond)
        code = run_named_agent_park_helper(
            NAME, ACCOUNT, hand_off=False, cursor=CURSOR, docs_account="claude", paths=ready.park_paths, run=ready.run, sleep=ready.sleep, log=lambda line: None
        )
        return code, len(reads)

    return run_helper


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
@pytest.mark.parametrize("entry_waits", [False, True])
def test_after_a_park_one_failed_read_of_the_scratchpad_is_tried_again(ready, close, failure, entry_waits):
    if entry_waits:
        ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    code, reads = close(failure, failures=1)
    assert (code, reads, ready.alerts) == (0, 2, [])
    assert (NAME in ready.tmux) is entry_waits and len(ready.started()) == entry_waits


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
def test_after_a_park_two_failed_reads_are_alerted_once(ready, close, failure):
    code, reads = close(failure, failures=99)
    assert (code, reads) == (2, 2) and [sender for sender, _ in ready.alerts] == [PARK]
    assert NAME not in ready.tmux and ready.started() == []


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
@pytest.mark.parametrize("handled", [False, True], ids=["the entry waits", "the last turn handled the entry"])
def test_after_a_park_one_failed_read_of_the_handoff_doc_is_tried_again(ready, helper, failure, handled):
    failed = []

    def fail_once(command):
        if command[-2:] == ["read", HANDOFF_ID] and NAME not in ready.tmux and not failed:
            failed.append(command)
            if isinstance(failure, Exception):
                raise failure
            return failure

    busy(ready, 0, 5)
    ready.docs[SCRATCHPAD_ID] += f"{LATE} b\n"
    if handled:
        ready.at(4, lambda: ready.docs.update({HANDOFF_ID: ready.docs[HANDOFF_ID].replace(CURSOR, LATE)}))
    ready.answers.append(fail_once)
    code, _ = helper()
    assert failed and (code, ready.alerts) == (0, [])
    assert helpers(ready) == ([] if handled else [NAME]) and (NAME in ready.tmux) is not handled


# --- when the alert itself fails


def is_alert(command):
    return ALERT_MODULE in command


@pytest.mark.parametrize(
    "failure", [{}, {"error": FileNotFoundError("PY")}, {"error": subprocess.TimeoutExpired("PY", 1)}], ids=["exits 1", "can't run", "hangs"]
)
def test_an_alert_that_fails_becomes_a_scratchpad_entry(ready, helper, failure):
    ready.answers.append(fail(is_alert, **failure))
    assert helper()[0] == 2  # the turn never ends
    assert [sender for sender, _ in ready.posts] == [PARK]


def test_when_the_entry_fails_too_it_is_only_logged(ready, helper):
    ready.answers.append(fail(lambda command: is_alert(command) or "entry-post" in command))
    code, lines = helper()
    assert code == 2 and lines and NAME in ready.tmux
