"""Unit tests for ``nn.agent_systems.named_agents.named_agent_resume_daemon``."""

from __future__ import annotations

import dataclasses
import fcntl
import io
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from nn.agent_systems.named_agents import named_agent_resume_daemon as mod
from nn.agent_systems.named_agents.named_agent_message_wake_hook import (
    DAEMON_PID_FILE_NAME,
    REPLY_SUFFIX,
    REQUEST_SUFFIX,
    wake_requests_folder,
    write_json_atomically,
)
from nn.agent_systems.named_agents.named_agent_resume_daemon import (
    ManagedAgentSpec,
    NamedAgentResumeDaemonError,
    ResumeDaemonConfig,
    load_named_agent_resume_daemon_config,
    make_resume_daemon_alerter,
    make_scratchpad_reader,
    parse_scratchpad_addressed_entries,
    resolve_resume_daemon_nn_gdocs_bin,
    run_named_agent_resume_daemon,
    run_named_agent_resume_daemon_cli,
)
from nn.agent_systems.named_agents.named_agent_start import NamedAgentStartPaths, start_named_agent
from nn.agent_systems.named_agents.send_named_agent_alert import AlertRoute, build_alert_command

# named_agent_start reads these to see the worktree's git author is already mac-claude's, so it writes nothing.
GIT_AUTHOR_ALREADY_SET = {"extensions.worktreeConfig": "true", "user.name": "mac-claude", "user.email": "1+mac-claude@users.noreply.github.com"}


def _make_start_paths(tmp_path: Path, agents: list[str], account: str = "mac-claude") -> NamedAgentStartPaths:
    paths = NamedAgentStartPaths(
        worktrees_folder=tmp_path / "worktrees",
        instructions_folder=tmp_path / "instructions",
        github_token_folder=tmp_path / "tokens",
        claude_json=tmp_path / ".claude.json",
        github_app_folder=tmp_path / "github-apps",
        github_app_state_folder=tmp_path / "github-app-state",
        state_folder=tmp_path / "state",
        claude_projects_folder=tmp_path / "claude-projects",
    )
    paths.claude_json.write_text(json.dumps({"projects": {}}), encoding="utf-8")
    paths.github_token_folder.mkdir(parents=True, exist_ok=True)
    paths.github_token(account).write_text("ghp_fake_token\n", encoding="utf-8")
    paths.instructions_folder.mkdir(parents=True, exist_ok=True)
    for name in agents:
        paths.worktree(name).mkdir(parents=True, exist_ok=True)
        paths.instructions(name).write_text(f"# Instructions for {name}\n", encoding="utf-8")
    return paths


def _make_config(
    agents: list[str],
    *,
    max_live: int = 3,
    max_per_agent: int = 4,
    max_total: int = 12,
    max_daily: int = 40,
    cooldown: float = 300.0,
) -> ResumeDaemonConfig:
    return ResumeDaemonConfig(
        scratchpad_id="DOC_SCRATCHPAD",
        nn_gdocs_account="claude",
        agents={name: ManagedAgentSpec(name=name, github_account="mac-claude", harness="claude") for name in agents},
        max_live_sessions=max_live,
        max_starts_per_hour_per_agent=max_per_agent,
        max_starts_per_hour_total=max_total,
        max_starts_per_day_total=max_daily,
        cooldown_seconds=cooldown,
    )


def _in_process_start(paths: NamedAgentStartPaths, run: Any) -> Any:
    """The daemon's starter, run in this process against the test's paths and fake tmux."""

    def start(name: str, github_account: str, *, dry_run: bool) -> list[str]:
        return start_named_agent(name, github_account, paths, run=run, dry_run=dry_run).tmux_command

    return start


class _FakeTmuxRunner:
    def __init__(self, initial_sessions: set[str] | None = None, *, fail_start_for: set[str] | None = None) -> None:
        self.sessions: set[str] = set(initial_sessions or set())
        self.fail_start_for: set[str] = set(fail_start_for or set())
        self.started_order: list[str] = []

    def __call__(self, cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            target = cmd[3].lstrip("=")
            return subprocess.CompletedProcess(cmd, 0 if target in self.sessions else 1, "", "")
        if cmd[:4] == ["tmux", "new-session", "-d", "-s"]:
            name = cmd[4]
            if name in self.fail_start_for:
                return subprocess.CompletedProcess(cmd, 1, "", "tmux failed")
            self.sessions.add(name)
            self.started_order.append(name)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[0] == "git" and "config" in cmd:  # named_agent_start's git-author step: already set
            return subprocess.CompletedProcess(cmd, 0, GIT_AUTHOR_ALREADY_SET[cmd[-1]], "")
        if cmd[0] == "git" and "symbolic-ref" in cmd:  # its worktree refresh: on a branch, so it stays
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"Unexpected command: {cmd}")


def _drive_daemon(
    texts: list[str | Exception],
    *,
    config: ResumeDaemonConfig,
    paths: NamedAgentStartPaths,
    tmux: _FakeTmuxRunner,
    times: list[float] | None = None,
    on_step: Any | None = None,
    state_file: Path | None = None,
    once: bool = False,
    dry_run: bool = False,
    alert_after_errors: int = 3,
    alerts: list[tuple[str, str]] | None = None,
    wake_mac: Any | None = None,
    **extra: Any,
) -> tuple[int, list[dict[str, Any]], str]:
    idx = [0]
    clock_idx = [0]
    time_seq = list(times or [1000.0 + 30.0 * i for i in range(len(texts) + 5)])
    recorded_alerts = alerts if alerts is not None else []

    class _Done(BaseException):
        pass

    def fake_read() -> str:
        item = texts[idx[0]]
        if isinstance(item, Exception):
            raise item
        return item

    def fake_sleep(_dt: float) -> None:
        idx[0] += 1
        clock_idx[0] = min(clock_idx[0] + 1, len(time_seq) - 1)
        if on_step is not None:
            on_step(idx[0], tmux)
        if idx[0] >= len(texts):
            raise _Done

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    try:
        rc = run_named_agent_resume_daemon(
            config=config,
            read_scratchpad=fake_read,
            start=_in_process_start(paths, tmux),
            run=tmux,
            alert=lambda title, msg: recorded_alerts.append((title, msg)),
            wake_mac=wake_mac,
            interval=1.0,
            alert_after_errors=alert_after_errors,
            once=once,
            dry_run=dry_run,
            state_file=state_file,
            out=out_buf,
            err=err_buf,
            sleep=fake_sleep,
            wall_time=lambda: time_seq[clock_idx[0]],
            **extra,
        )
    except _Done:
        rc = 0
    events = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
    return rc, events, err_buf.getvalue()


def test_parse_scratchpad_addressed_entries_handles_arrows_prefixes_and_ignores_unaddressed() -> None:
    text = (
        "[2026-12-08 15:00 PST — agy] Unaddressed note should be ignored.\n"
        "Per [2026-12-08 15:01 PST — agy → nn-leader], quoted mid-line header ignored.\n"
        "[2026-12-08 15:02 PST — agy → nn-leader, code_review_manager] Please check.\n"
        "## [2026-12-08 15:03 PST — nn-leader -> docs-manager] Heading-prefixed entry.\n"
        "[+SUGGESTED_INS:[2026-12-08 15:04 PST — claude → agy] Suggested entry.\n"
    )
    entries = parse_scratchpad_addressed_entries(text)
    assert [(e.sender, e.recipients) for e in entries] == [
        ("agy", ("nn-leader", "code_review_manager")),
        ("nn-leader", ("docs-manager",)),
        ("claude", ("agy",)),
    ]


def test_park_race_keeps_pending_and_wakes_if_absent_or_pops_if_live(tmp_path: Path) -> None:
    agents = ["nn-leader", "code_review_manager", "docs-manager", "tools_manager"]
    cfg = _make_config(agents, max_live=5)
    paths = _make_start_paths(tmp_path, agents)
    # docs-manager-park & tools_manager-park are actively parking; nn-leader is live.
    tmux = _FakeTmuxRunner(initial_sessions={"nn-leader", "docs-manager-park", "tools_manager-park"})
    state_file = tmp_path / "state.json"

    init = "[2026-12-08 15:00 PST — agy → code_review_manager] Historical entry before daemon started.\n"
    step1 = (
        init
        + "[2026-12-08 16:00 PST — code_review_manager → code_review_manager] Self-addressed must not wake.\n"
        + "[2026-12-08 16:01 PST — code_review_manager-park → nn-leader] Park alert must not wake.\n"
        + "[2026-12-08 16:01 PST — named-agent-resume-daemon → code_review_manager] Daemon alert must not wake.\n"
        + "[2026-12-08 16:02 PST — agy → docs-manager, tools_manager] Late entries during park.\n"
        + "[2026-12-08 16:03 PST — agy → nn-leader, code_review_manager] Real wake for parked code_review_manager.\n"
    )

    def on_step(step: int, fake_tmux: _FakeTmuxRunner) -> None:
        if step == 2:
            # Both -park helpers finish:
            # - docs-manager missed the late entry and is NOT running -> daemon must wake it!
            # - tools_manager's park helper caught the entry and started tools_manager -> daemon must NOT double-start!
            fake_tmux.sessions.discard("docs-manager-park")
            fake_tmux.sessions.discard("tools_manager-park")
            fake_tmux.sessions.add("tools_manager")

    rc, events, _ = _drive_daemon([init, step1, step1], config=cfg, paths=paths, tmux=tmux, on_step=on_step, state_file=state_file)
    assert rc == 0
    assert tmux.started_order == ["code_review_manager", "docs-manager"]
    kinds = [(e["kind"], e["agent"], e.get("reason")) for e in events]
    assert kinds == [
        ("deferred", "docs-manager", "parking_in_progress"),
        ("deferred", "tools_manager", "parking_in_progress"),
        ("woke", "code_review_manager", None),
        ("woke", "docs-manager", None),
    ]
    # Persisted state cleared tools_manager pending wake when it came up live.
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["pending_wakes"] == {}


def test_cooldown_and_hourly_caps_keep_wakes_pending_and_deliver_when_window_clears(tmp_path: Path) -> None:
    agents = ["agent-a", "agent-b", "agent-c"]
    cfg = _make_config(agents, max_live=2, max_per_agent=2, max_total=3, max_daily=10, cooldown=120.0)
    paths = _make_start_paths(tmp_path, agents)
    tmux = _FakeTmuxRunner(initial_sessions={"agent-a"})
    alerts: list[tuple[str, str]] = []

    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    # Tick 1 (t=1000): addresses agent-b and agent-c -> wakes agent-b, defers agent-c (max_live=2).
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-b, agent-c] Work for both.\n"
    # Tick 2 (t=1030): agent-a and agent-b park -> deferred agent-c wakes; new msg for agent-b hits cooldown (kept pending!).
    t2 = t1 + "[2026-12-08 16:02 PST — agy → agent-b] Too soon after wake.\n"
    # Tick 3 (t=1060): still in cooldown -> silent (deduped), still pending.
    # Tick 4 (t=1200): NO new entry, cooldown expired -> pending agent-b wakes automatically! (2nd start for agent-b, 3rd total = max_total!)
    # Tick 5 (t=1400): agent-b parks, new msg for agent-b -> hits per-agent hourly cap (kept pending!).
    t5 = t2 + "[2026-12-08 16:09 PST — agy → agent-b] Third wake within 1h deferred.\n"
    # Tick 6 (t=5000): > 1 hour after t=1000 & t=1200 -> hourly cap clears -> pending agent-b wakes automatically!

    def step_hook(step: int, fake_tmux: _FakeTmuxRunner) -> None:
        if step == 2:
            fake_tmux.sessions.discard("agent-a")
            fake_tmux.sessions.discard("agent-b")
        elif step == 4:
            fake_tmux.sessions.discard("agent-c")
        elif step == 5:
            fake_tmux.sessions.discard("agent-b")

    rc, events, err = _drive_daemon(
        [t0, t1, t2, t2, t2, t5, t5],
        config=cfg,
        paths=paths,
        tmux=tmux,
        times=[970.0, 1000.0, 1030.0, 1060.0, 1200.0, 1400.0, 5000.0],
        on_step=step_hook,
        alerts=alerts,
    )
    assert rc == 0
    summary = [(e["kind"], e["agent"], e.get("reason")) for e in events]
    assert summary == [
        ("woke", "agent-b", None),
        ("deferred", "agent-c", "max_live_sessions"),
        ("woke", "agent-c", None),
        ("blocked", "agent-b", "cooldown"),
        ("woke", "agent-b", None),
        ("blocked", "agent-b", "rate_limited_agent"),
        ("woke", "agent-b", None),
    ]
    # Cooldown and hourly caps are self-clearing deferrals: logged only, never alerted to nn-leader.
    assert alerts == []
    assert "(kept pending): cooldown {'cooldown_remaining_s': 90.0}" in err
    assert "(kept pending): rate_limited_agent {'starts_in_last_hour': 2, 'limit': 2}" in err


def test_global_hourly_cap_defers_and_daily_cap_holds_starts_until_the_24_hour_count_falls(tmp_path: Path) -> None:
    agents = ["agent-a", "agent-b", "agent-c"]
    cfg = _make_config(agents, max_live=5, max_per_agent=5, max_total=1, max_daily=2, cooldown=0.0)
    paths = _make_start_paths(tmp_path, agents)
    tmux = _FakeTmuxRunner()
    alerts: list[tuple[str, str]] = []
    state_file = tmp_path / "cap-state.json"

    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    # Tick 1 (t=1000): agent-a wakes (1/1 hour, 1/2 day), agent-b hits rate_limited_total (kept pending!).
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-a, agent-b] Both.\n"
    # Tick 2 (t=5000, >1h later): global hourly cap clears -> pending agent-b wakes (2/2 day!).
    # Tick 3 (t=9000, >1h later, still <24h): new msg for agent-c -> hits daily cap (2/2) -> kept pending, alerts once.
    t3 = t1 + "[2026-12-08 18:30 PST — agy → agent-c] Third wake in 24h.\n"
    # Tick 4 (t=9100): agent-a parked again and gets a new msg -> no start and no second alert.
    # Tick 5 (t=87401, 24h after the first start): one slot frees -> agent-c starts; agent-a hits the cap again, a day's alert already sent.
    # Tick 6 (t=91401, 24h after the second start): the next slot frees -> agent-a starts.
    t4 = t3 + "[2026-12-08 18:32 PST — agy → agent-a] Again.\n"

    def park_agent_a(step: int, fake_tmux: _FakeTmuxRunner) -> None:
        if step == 4:
            fake_tmux.sessions.discard("agent-a")

    rc, events, err = _drive_daemon(
        [t0, t1, t1, t3, t4, t4, t4],
        config=cfg,
        paths=paths,
        tmux=tmux,
        times=[970.0, 1000.0, 5000.0, 9000.0, 9100.0, 87401.0, 91401.0],
        on_step=park_agent_a,
        state_file=state_file,
        alerts=alerts,
    )
    assert rc == 0 and tmux.started_order == ["agent-a", "agent-b", "agent-c", "agent-a"]
    assert [(e["kind"], e["agent"], e.get("reason")) for e in events] == [
        ("woke", "agent-a", None),
        ("blocked", "agent-b", "rate_limited_total"),
        ("woke", "agent-b", None),
        ("blocked", "agent-c", "daily_cap_reached"),
        ("woke", "agent-c", None),
        ("woke", "agent-a", None),
    ]
    # The hourly cap never alerts; the daily cap alerts at most once in 24 hours.
    assert len(alerts) == 1 and "daily start cap" in alerts[0][0] and "resume by themselves" in alerts[0][1]
    assert "reached the cap of 2 tmux starts" in err
    assert json.loads(state_file.read_text(encoding="utf-8"))["pending_wakes"] == {}


def test_mid_tick_error_after_start_saves_state_and_prevents_double_wake_on_restart(tmp_path: Path) -> None:
    """If tmux errors mid-tick right after waking agent-a, state is already saved so a restart never wakes agent-a twice."""
    agents = ["agent-a", "agent-b"]
    cfg = _make_config(agents, max_live=5, cooldown=0.0)
    paths = _make_start_paths(tmp_path, agents)
    state_file = tmp_path / "mid-tick-state.json"

    base_tmux = _FakeTmuxRunner()
    fail_on_b_park = [True]

    def flaky_tmux(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess:
        if fail_on_b_park[0] and cmd[:3] == ["tmux", "has-session", "-t"] and cmd[3] == "=agent-b-park":
            raise OSError("tmux socket hiccup")
        return base_tmux(cmd, **kw)

    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-a, agent-b] Wake both.\n"
    rc1, ev1, err1 = _drive_daemon(
        [t0, t1],
        config=cfg,
        paths=paths,
        tmux=flaky_tmux,  # type: ignore[arg-type]
        times=[970.0, 1000.0],
        state_file=state_file,
    )
    assert rc1 == 0
    assert [(e["kind"], e["agent"]) for e in ev1] == [("woke", "agent-a")]
    assert "tmux socket hiccup" in err1
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert "agent-a" in saved["wake_timestamps"] and len(saved["global_wake_timestamps"]) == 1
    assert "agent-a" not in saved["pending_wakes"] and "agent-b" in saved["pending_wakes"]

    # Simulate daemon restart while agent-a already parked again: agent-a MUST NOT double-wake for t1, while agent-b wakes!
    base_tmux.sessions.discard("agent-a")
    fail_on_b_park[0] = False
    rc2, ev2, _ = _drive_daemon(
        [t1],
        config=cfg,
        paths=paths,
        tmux=flaky_tmux,  # type: ignore[arg-type]
        times=[1100.0],
        state_file=state_file,
        once=True,
    )
    assert rc2 == 0
    assert [(e["kind"], e["agent"]) for e in ev2] == [("woke", "agent-b")]
    assert base_tmux.started_order == ["agent-a", "agent-b"]


def test_immediate_post_start_save_survives_uncaught_mid_tick_crash_with_no_new_entries(tmp_path: Path) -> None:
    """When a previously deferred wake starts on a tick with NO new entries and an uncaught crash follows,
    ONLY the immediate post-start save persists agent-a's wake (proving the post-start save is necessary)."""
    agents = ["agent-a", "agent-b"]
    cfg = _make_config(agents, max_live=5, cooldown=0.0)
    paths = _make_start_paths(tmp_path, agents)
    state_file = tmp_path / "deferred-crash-state.json"

    # Tick 1: both agent-a and agent-b are parking -> both kept pending in state_file.
    base_tmux = _FakeTmuxRunner(initial_sessions={"agent-a-park", "agent-b-park"})
    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-a, agent-b] Deferred while parking.\n"

    crash_on_b_park = [False]

    def crashing_tmux(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess:
        if crash_on_b_park[0] and cmd[:3] == ["tmux", "has-session", "-t"] and cmd[3] == "=agent-b-park":
            # KeyError bypasses the poll loop's caught-error handler, so ONLY the immediate post-start save can persist agent-a!
            raise KeyError("unexpected mid-tick crash")
        return base_tmux(cmd, **kw)

    def on_step(step: int, _tmux: Any) -> None:
        if step == 2:
            base_tmux.sessions.discard("agent-a-park")
            base_tmux.sessions.discard("agent-b-park")
            crash_on_b_park[0] = True

    with pytest.raises(KeyError, match="unexpected mid-tick crash"):
        _drive_daemon(
            [t0, t1, t1],
            config=cfg,
            paths=paths,
            tmux=crashing_tmux,  # type: ignore[arg-type]
            times=[970.0, 1000.0, 1030.0],
            on_step=on_step,
            state_file=state_file,
        )

    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert "agent-a" in saved["wake_timestamps"] and len(saved["global_wake_timestamps"]) == 1
    assert "agent-a" not in saved["pending_wakes"] and "agent-b" in saved["pending_wakes"]


def test_state_save_error_inside_poll_loop_exits_immediately_and_startup_error_saves_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """_StateSaveError inside the poll loop propagates immediately (never retried as a transient poll error),
    and a mid-startup tmux error after a wake_failed removal still persists state before exiting 2."""
    agents = ["agent-a", "agent-b"]
    cfg = _make_config(agents, max_live=5, cooldown=0.0)
    paths = _make_start_paths(tmp_path, agents)
    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-a, agent-b] Wake both.\n"

    # 1. Fail ONLY the 2nd write (writes[0] == 2) so removing `except _StateSaveError: raise` would let the
    #    caught-error handler's save succeed and swallow it as a transient error; also verify 'woke' was emitted first.
    state_disk_full = tmp_path / "disk-full.json"
    real_write = mod._write_json_atomically
    writes = [0]

    def fail_only_second_write(path: Path, payload: dict[str, Any]) -> None:
        writes[0] += 1
        if writes[0] == 2:
            raise OSError("no space left on device")
        real_write(path, payload)

    monkeypatch.setattr(mod, "_write_json_atomically", fail_only_second_write)
    out_buf, err_buf = io.StringIO(), io.StringIO()
    idx = [0]
    texts = [t0, t1, t1]

    def _sleep(_dt: float) -> None:
        idx[0] += 1

    disk_full_tmux = _FakeTmuxRunner()
    with pytest.raises(mod._StateSaveError, match="no space left on device"):
        run_named_agent_resume_daemon(
            config=cfg,
            read_scratchpad=lambda: texts[idx[0]],
            start=_in_process_start(paths, disk_full_tmux),
            run=disk_full_tmux,
            interval=1.0,
            state_file=state_disk_full,
            out=out_buf,
            err=err_buf,
            sleep=_sleep,
        )
    monkeypatch.setattr(mod, "_write_json_atomically", real_write)
    emitted_before_save_err = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
    assert [e["kind"] for e in emitted_before_save_err] == ["woke"]
    assert "transient error" not in err_buf.getvalue() and "poll_outage" not in out_buf.getvalue()

    # 2. Startup pass: agent-a hits wake_failed (removed from pending_wakes, NOT saved by post-start save),
    #    then agent-b's park check raises OSError. Only the startup error handler's save persists agent-a's removal!
    startup_state = tmp_path / "startup-err.json"
    _drive_daemon([t0], config=cfg, paths=paths, tmux=_FakeTmuxRunner(), state_file=startup_state, once=True)
    base_tmux = _FakeTmuxRunner(fail_start_for={"agent-a"})

    def startup_flaky_tmux(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess:
        if cmd[:3] == ["tmux", "has-session", "-t"] and cmd[3] == "=agent-b-park":
            raise OSError("tmux died on startup")
        return base_tmux(cmd, **kw)

    rc_start, ev_start, _ = _drive_daemon([t1], config=cfg, paths=paths, tmux=startup_flaky_tmux, state_file=startup_state, once=True)  # type: ignore[arg-type]
    assert rc_start == 2
    assert [e["kind"] for e in ev_start] == ["wake_failed", "error"]
    saved_start = json.loads(startup_state.read_text(encoding="utf-8"))
    assert "agent-a" not in saved_start["pending_wakes"] and "agent-b" in saved_start["pending_wakes"]


def test_dry_run_changed_semantics_first_run_output_and_once_exits_when_idle(tmp_path: Path) -> None:
    agents = ["agent-a"]
    cfg = _make_config(agents, cooldown=0.0)
    paths = _make_start_paths(tmp_path, agents)
    tmux = _FakeTmuxRunner()
    alerts: list[tuple[str, str]] = []
    state_file = tmp_path / "dry-state.json"

    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-a] Dry wake.\n"

    # First-run --dry-run --once prints seeded event with changed=True (real run would write state_file) and writes nothing.
    rc_seed, ev_seed, _ = _drive_daemon([t0], config=cfg, paths=paths, tmux=tmux, state_file=state_file, once=True, dry_run=True, alerts=alerts)
    assert rc_seed == 0
    assert not state_file.exists()
    assert ev_seed[0]["kind"] == "seeded" and ev_seed[0]["dry_run"] is True and ev_seed[0]["changed"] is True
    assert ev_seed[0]["planned_actions"]

    # Dry-run wake reports changed=True (real run would start tmux session), writes nothing, and fires no alerts.
    rc_dry, ev_dry, _ = _drive_daemon([t0, t1], config=cfg, paths=paths, tmux=tmux, state_file=state_file, dry_run=True, alerts=alerts)
    assert rc_dry == 0
    assert tmux.started_order == []
    assert not state_file.exists()
    assert ev_dry[1]["kind"] == "woke" and ev_dry[1]["dry_run"] is True and ev_dry[1]["changed"] is True
    assert ev_dry[1]["planned_actions"]
    assert alerts == []

    # --once without --dry-run exits 0 immediately even when nothing happens!
    rc_once_seed, ev_once_seed, _ = _drive_daemon([t0], config=cfg, paths=paths, tmux=tmux, state_file=state_file, once=True)
    assert rc_once_seed == 0 and state_file.exists() and ev_once_seed[0]["kind"] == "seeded"
    rc_once_idle, ev_once_idle, _ = _drive_daemon([t0], config=cfg, paths=paths, tmux=tmux, state_file=state_file, once=True)
    assert rc_once_idle == 0 and ev_once_idle[0]["kind"] == "idle" and ev_once_idle[0]["changed"] is False


def test_outage_resilience_alerts_once_and_recovers_plus_wake_failure_alerts(tmp_path: Path) -> None:
    agents = ["agent-a"]
    cfg = _make_config(agents, cooldown=0.0)
    paths = _make_start_paths(tmp_path, agents)
    tmux = _FakeTmuxRunner()
    alerts: list[tuple[str, str]] = []

    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    t_after = t0 + "[2026-12-08 16:05 PST — agy → agent-a] Work after outage.\n"

    # 3 consecutive poll failures (alert_after_errors=2) must NOT kill the daemon; alerts once, then recovers and wakes agent-a!
    rc, events, err = _drive_daemon(
        [t0, RuntimeError("net down 1"), RuntimeError("net down 2"), RuntimeError("net down 3"), t_after],
        config=cfg,
        paths=paths,
        tmux=tmux,
        alert_after_errors=2,
        alerts=alerts,
    )
    assert rc == 0
    assert [e["kind"] for e in events] == ["poll_outage", "woke", "poll_recovered"]
    assert len([t for t, _ in alerts if "poll outage" in t]) == 1
    assert "poll recovered" in err

    # Wake failure alerts nn-leader without crashing the daemon.
    alerts_fail: list[tuple[str, str]] = []
    tmux_fail = _FakeTmuxRunner(fail_start_for={"agent-a"})
    rc_fail, ev_fail, err_fail = _drive_daemon([t0, t_after], config=cfg, paths=paths, tmux=tmux_fail, alerts=alerts_fail)
    assert rc_fail == 0
    assert ev_fail[0]["kind"] == "wake_failed" and ev_fail[0]["output_state"] == "error"
    assert len(alerts_fail) == 1 and "failed to wake agent-a" in alerts_fail[0][0]
    assert "failed to wake agent-a" in err_fail


def test_errors_state_corruption_single_flight_lock_and_persistence_across_restart(tmp_path: Path) -> None:
    agents = ["agent-a"]
    cfg = _make_config(agents)
    paths = _make_start_paths(tmp_path, agents)
    tmux = _FakeTmuxRunner()
    alerts: list[tuple[str, str]] = []

    # 1. First read fails -> exit 2 immediately with JSON error, stderr, and alert.
    rc_first, ev_first, err_first = _drive_daemon([RuntimeError("auth expired")], config=cfg, paths=paths, tmux=tmux, alerts=alerts)
    assert rc_first == 2
    assert ev_first[0]["kind"] == "error" and "first read failed" in ev_first[0]["reasons"][0]
    assert err_first.startswith("named_agent_resume_daemon: ")
    assert len(alerts) == 1 and "startup failed" in alerts[0][0]

    # 2. Corrupt or wrong-scratchpad state file gives actionable recovery instruction ("Move ... aside to reseed").
    bad_state = tmp_path / "bad-state.json"
    bad_state.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="Move .* aside to reseed"):
        _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=bad_state)

    bad_state.write_text(json.dumps({"scratchpad_id": "OTHER_DOC"}), encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="Move .* aside to reseed"):
        _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=bad_state)

    bad_state.write_text(json.dumps({"scratchpad_id": "DOC_SCRATCHPAD", "seen_header_counts": []}), encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="Move .* aside to reseed"):
        _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=bad_state)

    # 3. Single-flight lock refuses a second concurrent daemon instance.
    locked_state = tmp_path / "locked.json"
    lock_path = locked_state.with_suffix(".json.lock")
    with lock_path.open("w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(NamedAgentResumeDaemonError, match="already holds"):
                _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=locked_state)
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    # 4. Restart persistence: entry arriving while daemon was stopped wakes agent on startup with --once!
    persist_state = tmp_path / "persist.json"
    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    rc1, ev1, _ = _drive_daemon([t0], config=cfg, paths=paths, tmux=tmux, state_file=persist_state, once=True)
    assert rc1 == 0 and ev1[0]["kind"] == "seeded"
    t1 = t0 + "[2026-12-08 16:00 PST — agy → agent-a] Arrived while daemon was restarting.\n"
    rc2, ev2, _ = _drive_daemon([t1], config=cfg, paths=paths, tmux=tmux, state_file=persist_state, once=True)
    assert rc2 == 0 and len(ev2) == 1 and ev2[0]["kind"] == "woke" and ev2[0]["agent"] == "agent-a"


def test_alerter_starts_the_alert_in_the_background_and_notifies_macos_only_on_darwin() -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess:
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    err_buf = io.StringIO()
    route = AlertRoute(Path("/cfg.json"), "DOC_1", "/bin/nn-gdocs", "claude")
    darwin_alerter = make_resume_daemon_alerter(route, run=fake_run, platform="darwin", err=err_buf)
    darwin_alerter("Resume daemon failed", "tmux crashed")
    expected = build_alert_command(
        "named-agent-resume-daemon", "Resume daemon failed: tmux crashed", route, about="", detach=Path.home() / ".local/state/nn-agents/named-agent-alerts.log"
    )
    assert calls[0] == expected
    assert calls[1][0] == "osascript" and "tmux crashed" in calls[1]

    calls.clear()
    linux_alerter = make_resume_daemon_alerter(route, run=fake_run, platform="linux", err=err_buf)
    linux_alerter("Resume daemon failed", "tmux crashed")
    assert calls == [expected]


def test_config_validation_reader_errors_top_level_exception_and_cli_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(NamedAgentResumeDaemonError, match="Cannot read config"):
        load_named_agent_resume_daemon_config(tmp_path / "missing.json")

    cfg_path = tmp_path / "nn-agents.json"
    cfg_path.write_text("{bad", encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="not valid JSON"):
        load_named_agent_resume_daemon_config(cfg_path)

    for payload, match in [
        (["not", "dict"], "JSON object"),
        ({"scratchpad_id": ""}, "scratchpad_id"),
        ({"scratchpad_id": "DOC", "agents": {}}, "non-empty 'agents'"),
        ({"scratchpad_id": "DOC", "agents": {"bad name!": {"github_account": "mac-claude"}}}, "invalid agent name"),
        ({"scratchpad_id": "DOC", "agents": {"foo-park": {"github_account": "mac-claude"}}}, "cannot end with '-park'"),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude", "extra": 1}}}, "unknown keys"),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude", "github_app": "yes"}}}, "github_app must be true or false"),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude", "harness": "unknown"}}}, "harness"),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude"}}, "resume_daemon": {"typo": 1}}, "unknown keys"),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude"}}, "resume_daemon": {"max_live_sessions": 0}}, "max_live_sessions"),
        (
            {"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude"}}, "resume_daemon": {"max_starts_per_day_total": 0}},
            "max_starts_per_day_total",
        ),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude"}}, "resume_daemon": {"cooldown_seconds": -1}}, "cooldown_seconds"),
    ]:
        cfg_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(NamedAgentResumeDaemonError, match=match):
            load_named_agent_resume_daemon_config(cfg_path)

    # resolve_resume_daemon_nn_gdocs_bin failure
    monkeypatch.delenv("NN_GDOCS_BIN", raising=False)
    monkeypatch.setattr(mod.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(mod.shutil, "which", lambda _name: None)
    with pytest.raises(NamedAgentResumeDaemonError, match="Could not find nn-gdocs"):
        resolve_resume_daemon_nn_gdocs_bin()

    # make_scratchpad_reader error paths
    reader_err = make_scratchpad_reader(
        "/fake/nn-gdocs",
        "claude",
        "DOC",
        run=lambda *_a, **_kw: subprocess.CompletedProcess([], 2, "", "auth fail"),
    )
    with pytest.raises(NamedAgentResumeDaemonError, match="exited 2"):
        reader_err()

    reader_bad_json = make_scratchpad_reader(
        "/fake/nn-gdocs",
        "claude",
        "DOC",
        run=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, "{bad", ""),
    )
    with pytest.raises(NamedAgentResumeDaemonError, match="invalid JSON"):
        reader_bad_json()

    reader_no_text = make_scratchpad_reader(
        "/fake/nn-gdocs",
        "claude",
        "DOC",
        run=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, '{"ok": true}', ""),
    )
    with pytest.raises(NamedAgentResumeDaemonError, match="missing string 'text'"):
        reader_no_text()

    # CLI returns exit 2 with single-line JSON + prefixed stderr on bad config, and exit 0 on --dry-run --once!
    out_buf, err_buf = io.StringIO(), io.StringIO()
    rc_bad = run_named_agent_resume_daemon_cli(["--config", str(tmp_path / "missing.json")], out=out_buf, err=err_buf)
    assert rc_bad == 2
    assert json.loads(out_buf.getvalue())["output_state"] == "error"
    assert err_buf.getvalue().startswith("named_agent_resume_daemon: ")

    cfg_path.write_text(
        json.dumps(
            {
                "folder_id": "FOLDER_1",
                "scratchpad_id": "DOC_SCRATCHPAD",
                "agents": {"agent-a": {"github_account": "mac-claude", "harness": "claude"}},
            }
        ),
        encoding="utf-8",
    )
    out_ok, err_ok = io.StringIO(), io.StringIO()
    rc_ok = run_named_agent_resume_daemon_cli(
        ["--config", str(cfg_path), "--nn-gdocs-bin", "/fake/nn-gdocs", "--no-state-file", "--once", "--dry-run"],
        run=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, json.dumps({"text": "[2026-12-08 15:00 PST — agy] init\n"}), ""),
        out=out_ok,
        err=err_ok,
    )
    assert rc_ok == 0
    assert json.loads(out_ok.getvalue())["kind"] == "seeded"
    assert err_ok.getvalue() == ""

    # State-save OSError is wrapped as NamedAgentResumeDaemonError (no raw traceback).
    def _fail_write(_path: Path, _payload: dict[str, Any]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(mod, "_write_json_atomically", _fail_write)
    with pytest.raises(NamedAgentResumeDaemonError, match="Failed to write state file"):
        mod._save_resume_daemon_state(tmp_path / "s.json", "DOC", mod._ResumeDaemonState())

    # Top-level unexpected exception is caught (no raw traceback), emits JSON error + stderr, and returns 2!
    def _boom(**_kw: Any) -> int:
        raise ZeroDivisionError("surprise")

    monkeypatch.setattr(mod, "run_named_agent_resume_daemon", _boom)
    out_boom, err_boom = io.StringIO(), io.StringIO()
    rc_boom = run_named_agent_resume_daemon_cli(
        ["--config", str(cfg_path), "--nn-gdocs-bin", "/fake/nn-gdocs", "--no-state-file", "--once", "--dry-run"],
        run=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, "", ""),
        out=out_boom,
        err=err_boom,
    )
    assert rc_boom == 2
    assert "unexpected error (ZeroDivisionError): surprise" in json.loads(out_boom.getvalue())["reasons"][0]
    assert err_boom.getvalue().startswith("named_agent_resume_daemon: ")

    # Missing tmux binary surfaces actionable NamedAgentResumeDaemonError when checking sessions.
    def _no_tmux(*_a: Any, **_kw: Any) -> Any:
        raise FileNotFoundError("tmux")

    with pytest.raises(NamedAgentResumeDaemonError, match="tmux is not on PATH"):
        mod._tmux_session_exists("agent-a", run=_no_tmux)


def _start_output_runner(stdout: str, returncode: int = 0, stderr: str = "", calls: list | None = None) -> Any:
    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        if calls is not None:
            calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

    return run


def test_fresh_process_start_runs_named_agent_start_as_its_own_process_and_returns_its_tmux_command():
    calls: list = []
    started = json.dumps({"output_state": "started", "tmux_command": ["tmux", "new-session", "-s", "trial-manager"]})
    run = _start_output_runner(started, calls=calls)
    assert mod.start_named_agent_in_fresh_process("trial-manager", "nn-claude", dry_run=True, run=run, python="/py") == [
        "tmux",
        "new-session",
        "-s",
        "trial-manager",
    ]
    assert calls[0][0] == ["/py", "-m", "nn.agent_systems.named_agents.named_agent_start", "trial-manager", "nn-claude", "--dry-run"]
    assert calls[0][1]["timeout"] == mod.NAMED_AGENT_START_SUBPROCESS_TIMEOUT_S


@pytest.mark.parametrize(
    ("stdout", "returncode", "stderr", "error", "needle"),
    [
        (
            json.dumps({"output_state": "already_running", "reasons": ["tmux session x is already running"]}),
            1,
            "",
            mod.NamedAgentAlreadyRunningError,
            "already running",
        ),
        (json.dumps({"output_state": "error", "reasons": ["no token file"]}), 2, "", mod.NamedAgentStartError, "no token file"),
        (json.dumps({"output_state": "error"}), 2, "", mod.NamedAgentStartError, "exited 2"),
        ("Traceback ...", 1, "ModuleNotFoundError: No module named nn\n", mod.NamedAgentStartError, "without its JSON output .ModuleNotFoundError"),
        ("[]", 2, "", mod.NamedAgentStartError, "without its JSON output .no stderr"),
    ],
)
def test_fresh_process_start_turns_each_outcome_into_the_daemons_errors(stdout, returncode, stderr, error, needle):
    with pytest.raises(error, match=needle):
        mod.start_named_agent_in_fresh_process("x", "nn-claude", dry_run=False, run=_start_output_runner(stdout, returncode, stderr))


def test_fresh_process_start_logs_the_starts_warnings(capsys):
    started = json.dumps({"output_state": "started", "tmux_command": ["tmux"], "warnings": ["Delete x-session.json"]})
    assert mod.start_named_agent_in_fresh_process("x", "nn-claude", dry_run=False, run=_start_output_runner(started)) == ["tmux"]
    assert "Delete x-session.json" in capsys.readouterr().err


@pytest.mark.parametrize("failure", [OSError("no python"), subprocess.TimeoutExpired(["py"], 180)])
def test_fresh_process_start_that_cannot_run_is_a_start_error(failure):
    def run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        raise failure

    with pytest.raises(mod.NamedAgentStartError, match="couldn't run named_agent_start for x"):
        mod.start_named_agent_in_fresh_process("x", "nn-claude", dry_run=False, run=run)


def test_daemon_wakes_through_a_fresh_named_agent_start_process_by_default(tmp_path: Path):
    """Without an injected starter, a wake runs python -m nn.agent_systems.named_agents.named_agent_start, never the imported code."""
    tmux = _FakeTmuxRunner()
    starts: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        if cmd[1:3] == ["-m", "nn.agent_systems.named_agents.named_agent_start"]:
            starts.append(cmd)
            tmux.sessions.add(cmd[3])
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"output_state": "started", "tmux_command": ["tmux", "new-session"]}), "")
        return tmux(cmd, **kwargs)

    cfg = ResumeDaemonConfig(
        scratchpad_id="SCRATCH", nn_gdocs_account="claude", agents={"trial-manager": ManagedAgentSpec(name="trial-manager", github_account="nn-claude")}
    )
    seed = "[2026-12-10 10:00 PST — nn-leader → trial-manager] old"
    wake = seed + "\n[2026-12-10 10:05 PST — nn-leader → trial-manager] new work"
    out_buf = io.StringIO()
    texts = iter([seed, wake])
    state_file = tmp_path / "state.json"
    run_named_agent_resume_daemon(
        config=cfg, read_scratchpad=lambda: next(texts), run=run, once=True, state_file=state_file, out=out_buf, err=io.StringIO(), python="/py"
    )
    run_named_agent_resume_daemon(
        config=cfg, read_scratchpad=lambda: next(texts), run=run, once=True, state_file=state_file, out=out_buf, err=io.StringIO(), python="/py"
    )
    assert starts == [["/py", "-m", "nn.agent_systems.named_agents.named_agent_start", "trial-manager", "nn-claude"]]
    assert '"kind": "woke"' in out_buf.getvalue()


def _mac_config(agents: list[str], mac_agents: tuple[str, ...]) -> ResumeDaemonConfig:
    base = _make_config(agents)
    return ResumeDaemonConfig(scratchpad_id=base.scratchpad_id, nn_gdocs_account=base.nn_gdocs_account, agents=base.agents, mac_agents=mac_agents)


MAC_INIT = "[2026-12-10 17:00 PST — nn-leader → agy] Historical entry.\n"
MAC_STEP = MAC_INIT + "[2026-12-10 17:10 PST — agent_systems_manager → agy, nn-leader, tools_manager] Real entry.\n"


def test_mac_agents_load_from_config_and_may_not_repeat_a_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "nn-agents.json"
    monkeypatch.setattr(mod, "DEFAULT_NN_AGENTS_CONFIG_PATH", cfg_path)
    base = {"scratchpad_id": "DOC", "agents": {"tools_manager": {"github_account": "nn-claude"}}}
    cfg_path.write_text(json.dumps({**base, "mac_agents": ["agy", "nn-leader"]}), encoding="utf-8")
    assert load_named_agent_resume_daemon_config(cfg_path).mac_agents == ("agy", "nn-leader")
    cfg_path.write_text(json.dumps(base), encoding="utf-8")
    assert load_named_agent_resume_daemon_config(cfg_path).mac_agents == ()
    for mac_agents, match in [
        ("agy", "must be a list"),
        ([1], "must be a list"),
        (["bad name!"], "invalid mac_agents name"),
        (["Tools-Manager"], "not one the Mac.s forced command wakes"),
        (["agy", "agy"], "already listed"),
        (["AGY"], "not one the Mac's forced command wakes"),
        (["codex"], "not one the Mac's forced command wakes"),
    ]:
        cfg_path.write_text(json.dumps({**base, "mac_agents": mac_agents}), encoding="utf-8")
        with pytest.raises(NamedAgentResumeDaemonError, match=match):
            load_named_agent_resume_daemon_config(cfg_path)


def test_an_agent_in_both_agents_and_mac_agents_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "nn-agents.json"
    monkeypatch.setattr(mod, "DEFAULT_NN_AGENTS_CONFIG_PATH", cfg_path)
    payload = {"scratchpad_id": "DOC", "agents": {"AGY": {"github_account": "nn-claude"}}, "mac_agents": ["agy"]}
    cfg_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="already listed"):
        load_named_agent_resume_daemon_config(cfg_path)


def test_mac_agents_are_refused_in_any_config_but_the_default_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "DEFAULT_NN_AGENTS_CONFIG_PATH", tmp_path / "nn-agents.json")
    other = tmp_path / "nn-agents__test.json"
    base = {"scratchpad_id": "DOC", "agents": {"tools_manager": {"github_account": "nn-claude"}}}
    other.write_text(json.dumps({**base, "mac_agents": ["agy"]}), encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="allowed only in"):
        load_named_agent_resume_daemon_config(other)
    other.write_text(json.dumps({**base, "mac_agents": []}), encoding="utf-8")
    assert load_named_agent_resume_daemon_config(other).mac_agents == ()


def test_an_entry_naming_mac_agents_wakes_each_over_ssh_and_starts_no_tmux_session_for_them(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy", "nn-leader"))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    tmux = _FakeTmuxRunner()
    woken: list[str] = []
    rc, events, _ = _drive_daemon([MAC_INIT, MAC_STEP], config=cfg, paths=paths, tmux=tmux, wake_mac=woken.append, state_file=tmp_path / "s.json")
    assert rc == 0
    assert sorted(woken) == ["agy", "nn-leader"]
    assert tmux.started_order == ["tools_manager"]
    assert sorted((e["agent"], e.get("machine")) for e in events if e["kind"] == "woke") == [("agy", "mac"), ("nn-leader", "mac"), ("tools_manager", None)]
    assert json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))["pending_wakes"] == {}


def test_an_unreachable_mac_keeps_the_wake_pending_alerts_once_and_retries_after_the_wait(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy",))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    calls: list[str] = []

    def wake_mac(name: str) -> None:
        calls.append(name)
        if len(calls) == 1:
            raise mod.MacAgentWakeError("could not reach the Mac", retry=True)

    later = MAC_STEP + "[2026-12-10 17:11 PST — nn-leader → agy] Second entry while the Mac is away.\n"
    times = [1000.0, 1030.0, 1060.0, 1090.0, 1030.0 + mod.MAC_AGENT_WAKE_RETRY_S, 2000.0, 2000.0]
    alerts: list[tuple[str, str]] = []
    rc, events, _ = _drive_daemon(
        [MAC_INIT, MAC_STEP, later, later, later], config=cfg, paths=paths, tmux=_FakeTmuxRunner(), wake_mac=wake_mac, times=times, alerts=alerts
    )
    assert rc == 0
    assert calls == ["agy", "agy"]
    assert [(e["kind"], e.get("kept_pending")) for e in events if e["agent"] == "agy"] == [("wake_failed", True), ("woke", None)]
    assert len(alerts) == 1 and "could not reach the Mac" in alerts[0][1]


def test_each_wake_the_mac_refuses_is_dropped_and_alerted(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy",))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    calls: list[str] = []

    def wake_mac(name: str) -> None:
        calls.append(name)
        raise mod.MacAgentWakeError("refused", retry=False)

    later = MAC_STEP + "[2026-12-10 17:11 PST — nn-leader → agy] Second entry.\n"
    alerts: list[tuple[str, str]] = []
    state_file = tmp_path / "s.json"
    rc, events, _ = _drive_daemon(
        [MAC_INIT, MAC_STEP, MAC_STEP, later], config=cfg, paths=paths, tmux=_FakeTmuxRunner(), wake_mac=wake_mac, alerts=alerts, state_file=state_file
    )
    assert rc == 0
    assert calls == ["agy", "agy"]
    assert [(e["kind"], e.get("kept_pending")) for e in events if e["agent"] == "agy"] == [("wake_failed", False), ("wake_failed", False)]
    assert len(alerts) == 2
    assert json.loads(state_file.read_text(encoding="utf-8"))["pending_wakes"] == {}


def test_a_dry_run_plans_the_mac_wake_without_running_it(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy",))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    calls: list[str] = []
    rc, events, _ = _drive_daemon([MAC_INIT, MAC_STEP], config=cfg, paths=paths, tmux=_FakeTmuxRunner(), wake_mac=calls.append, dry_run=True)
    assert rc == 0
    assert calls == []
    assert [e["planned_actions"] for e in events if e["kind"] == "woke" and e["agent"] == "agy"] == [
        ["run nn.identity_and_security.mac_requests.mac_agent_wake agy"]
    ]


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "retry"),
    [
        (2, '{"output_state": "not_woken"}', "could not reach the Mac", True),
        (1, '{"output_state": "refused"}', "no request was sent", False),
        (1, "", "ModuleNotFoundError: No module named 'nn.identity_and_security.mac_requests'", True),
        (1, '{"output_state": "woken"}', "odd", True),
        (1, "[]", "odd", True),
    ],
)
def test_wake_mac_agent_over_ssh_turns_each_exit_into_an_error_that_says_whether_to_retry(returncode: int, stdout: str, stderr: str, retry: bool) -> None:
    def run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

    with pytest.raises(mod.MacAgentWakeError, match=f"exited {returncode}") as caught:
        mod.wake_mac_agent_over_ssh("agy", run=run, python="py")
    assert caught.value.retry is retry


def test_wake_mac_agent_over_ssh_runs_the_script_isolated_and_returns_on_success() -> None:
    seen: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        seen.append(cmd)
        assert kwargs["timeout"] == mod.MAC_AGENT_WAKE_TIMEOUT_S
        return subprocess.CompletedProcess(cmd, 0, "woke agy", "")

    mod.wake_mac_agent_over_ssh("agy", run=run, python="py")
    assert seen == [["py", "-m", "nn.identity_and_security.mac_requests.mac_agent_wake", "agy"]]


@pytest.mark.parametrize("failure", [OSError("no python"), subprocess.TimeoutExpired(["py"], 120)])
def test_wake_mac_agent_over_ssh_that_cannot_run_is_a_retryable_error(failure: Exception) -> None:
    def run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        raise failure

    with pytest.raises(mod.MacAgentWakeError, match="couldn't run") as caught:
        mod.wake_mac_agent_over_ssh("agy", run=run, python="py")
    assert caught.value.retry is True


def test_a_pending_mac_wake_saved_by_one_daemon_is_retried_by_the_next(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy",))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    state_file = tmp_path / "s.json"

    def unreachable(name: str) -> None:
        raise mod.MacAgentWakeError("could not reach the Mac", retry=True)

    rc, _, _ = _drive_daemon([MAC_INIT, MAC_STEP], config=cfg, paths=paths, tmux=_FakeTmuxRunner(), wake_mac=unreachable, state_file=state_file)
    assert rc == 0
    saved = json.loads(state_file.read_text(encoding="utf-8"))["pending_wakes"]
    assert list(saved) == ["agy"] and "17:10" in saved["agy"]

    woken: list[str] = []
    rc, events, _ = _drive_daemon([MAC_STEP], config=cfg, paths=paths, tmux=_FakeTmuxRunner(), wake_mac=woken.append, state_file=state_file, once=True)
    assert rc == 0
    assert woken == ["agy"]
    assert [(e["kind"], e.get("machine")) for e in events if e.get("agent") == "agy"] == [("woke", "mac")]
    assert json.loads(state_file.read_text(encoding="utf-8"))["pending_wakes"] == {}


def test_an_outage_alerts_once_for_all_mac_agents_and_retries_only_after_the_wait(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy", "nn-leader"))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    wait = mod.MAC_AGENT_WAKE_RETRY_S
    # One tick per time: seed, first try (both fail), too soon, second try (both fail again), Mac back.
    times = [1000.0, 1030.0, 1100.0, 1030.0 + wait, 1030.0 + 2 * wait]
    tick = [0]
    attempts: list[tuple[str, float]] = []

    def wake_mac(name: str) -> None:
        attempts.append((name, times[tick[0]]))
        if tick[0] < 4:
            raise mod.MacAgentWakeError("could not reach the Mac", retry=True)

    def on_step(step: int, _tmux: Any) -> None:
        tick[0] = step

    alerts: list[tuple[str, str]] = []
    rc, events, _ = _drive_daemon(
        [MAC_INIT, MAC_STEP, MAC_STEP, MAC_STEP, MAC_STEP, MAC_STEP],
        config=cfg,
        paths=paths,
        tmux=_FakeTmuxRunner(),
        wake_mac=wake_mac,
        times=times,
        alerts=alerts,
        on_step=on_step,
    )
    assert rc == 0
    assert sorted(attempts) == sorted((name, t) for name in ("agy", "nn-leader") for t in (1030.0, 1030.0 + wait, 1030.0 + 2 * wait))
    assert len(alerts) == 1 and "could not reach the Mac" in alerts[0][1]
    assert sorted(e["agent"] for e in events if e["kind"] == "woke" and e.get("machine") == "mac") == ["agy", "nn-leader"]


def test_a_second_outage_after_the_mac_recovers_alerts_again(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy",))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    wait = mod.MAC_AGENT_WAKE_RETRY_S
    second = MAC_STEP + "[2026-12-10 17:20 PST — nn-leader → agy] After the Mac came back.\n"
    # Ticks: seed, fail (alert), retry fails silently, retry wakes, a new entry fails (alert again).
    texts = [MAC_INIT, MAC_STEP, MAC_STEP, MAC_STEP, second, second]
    times = [1000.0, 1030.0, 1030.0 + wait, 1030.0 + 2 * wait, 1030.0 + 3 * wait, 1030.0 + 3 * wait]
    calls: list[int] = []

    def wake_mac(name: str) -> None:
        calls.append(len(calls) + 1)
        if calls[-1] in (1, 2, 4):
            raise mod.MacAgentWakeError("could not reach the Mac", retry=True)

    alerts: list[tuple[str, str]] = []
    rc, events, _ = _drive_daemon(texts, config=cfg, paths=paths, tmux=_FakeTmuxRunner(), wake_mac=wake_mac, times=times, alerts=alerts)
    assert rc == 0
    assert calls == [1, 2, 3, 4]
    assert [e["kind"] for e in events if e.get("agent") == "agy"] == ["wake_failed", "woke", "wake_failed"]
    assert len(alerts) == 2


def test_park_and_daemon_alerts_naming_a_mac_agent_wake_no_one(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy", "nn-leader"))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    alerts_only = (
        MAC_INIT
        + "[2026-12-10 17:12 PST — tools_manager-park → nn-leader, agy] Hand-off failed.\n"
        + f"[2026-12-10 17:13 PST — {mod.DAEMON_ALERT_SENDER} → nn-leader] Resume daemon failed to wake agy on the Mac.\n"
    )
    woken: list[str] = []
    rc, events, _ = _drive_daemon([MAC_INIT, alerts_only], config=cfg, paths=paths, tmux=_FakeTmuxRunner(), wake_mac=woken.append)
    assert rc == 0 and woken == [] and not [e for e in events if e["kind"] in ("woke", "wake_failed")]


class _BrokenTmux(_FakeTmuxRunner):
    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        if cmd[:2] == ["tmux", "has-session"]:
            raise subprocess.TimeoutExpired(cmd, 60)
        return super().__call__(cmd, **kwargs)


def test_a_broken_tmux_does_not_hold_up_a_wake_on_the_mac(tmp_path: Path) -> None:
    cfg = _mac_config(["tools_manager"], ("agy",))
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    both = MAC_INIT + "[2026-12-10 17:10 PST — nn-leader → agy, tools_manager] For both.\n"
    state_file = tmp_path / "s.json"
    woken: list[str] = []
    _rc, events, _ = _drive_daemon([MAC_INIT, both], config=cfg, paths=paths, tmux=_BrokenTmux(), wake_mac=woken.append, state_file=state_file)
    assert woken == ["agy"]
    assert [(e["kind"], e["agent"]) for e in events if e.get("machine") == "mac"] == [("woke", "agy")]
    assert not [e for e in events if e.get("kind") == "woke" and e.get("agent") == "tools_manager"]
    assert list(json.loads(state_file.read_text(encoding="utf-8"))["pending_wakes"]) == ["tools_manager"]


def test_the_alert_carries_mac_agent_wakes_json_reasons_over_its_stderr() -> None:
    def run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 1, json.dumps({"output_state": "refused", "reasons": ["The Mac refused:  wake  agy"]}), "")

    with pytest.raises(mod.MacAgentWakeError, match="The Mac refused: wake agy") as caught:
        mod.wake_mac_agent_over_ssh("agy", run=run, python="py")
    assert caught.value.retry is False


@pytest.mark.parametrize(
    ("ssh_body", "retry"),
    [
        ("echo 'mac-request-from-ned-box-forced-command: nothing was done, because x.' >&2; exit 2", False),
        ("echo 'ssh: connect to host: No route to host' >&2; exit 255", True),
    ],
)
def test_the_real_mac_agent_wake_cli_drives_the_daemons_drop_or_retry(tmp_path: Path, ssh_body: str, retry: bool) -> None:
    """A round trip through the real CLI, with only ssh stubbed: its refusal must drop the wake, its outage keep it."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519_mac_side_action").write_text("a private key\n")
    (home / ".config" / "nn-agents").mkdir(parents=True)
    (home / ".config" / "nn-agents" / "nn-agents.json").write_text(json.dumps({"mac_ssh_destination": "login@mac.example"}))
    stub = tmp_path / "ssh-stub"
    stub.write_text(f"#!/bin/sh\n{ssh_body}\n")
    stub.chmod(0o755)
    env = {**os.environ, "HOME": str(home), "NN_MAC_SSH_PROGRAM": str(stub)}

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, env=env, **kwargs)  # noqa: PLW1510 - the daemon passes check=False

    with pytest.raises(mod.MacAgentWakeError) as caught:
        mod.wake_mac_agent_over_ssh("agy", run=run)
    assert caught.value.retry is retry


class _FakeCodexReviewProcess:
    def __init__(self, stdout: Any, output: str) -> None:
        self.stdout, self.output, self.done, self.killed = stdout, output, False, False

    def poll(self) -> int | None:
        if self.done:
            self.stdout.write(self.output)
            self.output = ""
            return 0
        self.done = True  # finishes by the next tick
        return None

    def terminate(self) -> None:
        self.killed = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        return -15


def _codex_config(agents: list[str]) -> ResumeDaemonConfig:
    return dataclasses.replace(_make_config(agents), codex_review=True)


def test_an_entry_to_codex_runs_its_review_and_posts_the_result_to_the_sender(tmp_path: Path) -> None:
    paths = _make_start_paths(tmp_path, ["agent_systems_manager"])
    tmux = _FakeTmuxRunner({"agent_systems_manager"})
    base = "[2026-12-11 12:00 PST — nn-leader → agent_systems_manager] hello"
    asked = base + "\n[2026-12-11 12:01 PST — agent_systems_manager → codex] please review PR 151"
    commands: list[list[str]] = []
    processes: list[_FakeCodexReviewProcess] = []
    posts: list[tuple[str, str]] = []

    def spawn(command: list[str], stdout: Any, stderr: Any) -> _FakeCodexReviewProcess:
        commands.append(command)
        processes.append(_FakeCodexReviewProcess(stdout, json.dumps({"output_state": "approve", "review_url": "https://github.com/r/1"})))
        return processes[-1]

    state_file = tmp_path / "state.json"
    rc, events, _ = _drive_daemon(
        [base, asked, asked, asked],
        config=_codex_config(["agent_systems_manager"]),
        paths=paths,
        tmux=tmux,
        state_file=state_file,
        post_codex_review=lambda to, text: posts.append((to, text)),
        spawn_codex_review_process=spawn,
    )
    assert rc == 0
    assert commands == [["sudo", "-n", "-u", "nn-merge-gate", "/usr/local/bin/nn-merge-gate", "codex-review", "151", "--repo", "nedsnodes/NN"]]
    assert [to for to, _ in posts] == ["agent_systems_manager"] and "approve. codex APPROVED the head. https://github.com/r/1" in posts[0][1]
    assert [e["kind"] for e in events if e["kind"].startswith("codex")] == ["codex_review_queued", "codex_review_started", "codex_review_done"]
    assert json.loads(state_file.read_text())["codex_reviews"] == []


def test_a_queued_codex_review_survives_a_restart_and_a_running_one_is_stopped_at_exit(tmp_path: Path) -> None:
    paths = _make_start_paths(tmp_path, ["agent_systems_manager"])
    tmux = _FakeTmuxRunner({"agent_systems_manager"})
    base = "[2026-12-11 12:00 PST — nn-leader → agent_systems_manager] hello"
    asked = base + "\n[2026-12-11 12:01 PST — agy → codex] PR 7"
    processes: list[_FakeCodexReviewProcess] = []

    def spawn(command: list[str], stdout: Any, stderr: Any) -> _FakeCodexReviewProcess:
        processes.append(_FakeCodexReviewProcess(stdout, json.dumps({"output_state": "approve"})))
        processes[-1].poll = lambda: None  # never finishes
        return processes[-1]

    state_file = tmp_path / "state.json"
    common = {"config": _codex_config(["agent_systems_manager"]), "paths": paths, "tmux": tmux, "state_file": state_file}
    _drive_daemon([base, asked, asked], post_codex_review=lambda *_: None, spawn_codex_review_process=spawn, **common)
    assert processes[0].killed
    saved = json.loads(state_file.read_text())["codex_reviews"]
    assert [(item["number"], item["requester"], item["attempts"]) for item in saved] == [(7, "agy", 1)]

    reruns: list[list[str]] = []
    posts: list[tuple[str, str]] = []

    def spawn_done(command: list[str], stdout: Any, stderr: Any) -> _FakeCodexReviewProcess:
        reruns.append(command)
        return _FakeCodexReviewProcess(stdout, json.dumps({"output_state": "already_reviewed", "reasons": ["nn-codex already reviewed it"]}))

    _drive_daemon([asked, asked, asked, asked], post_codex_review=lambda to, text: posts.append((to, text)), spawn_codex_review_process=spawn_done, **common)
    assert len(reruns) == 1 and posts[0][0] == "agy" and "already_reviewed. nn-codex already reviewed it" in posts[0][1]


def test_without_codex_review_an_entry_to_codex_does_nothing(tmp_path: Path) -> None:
    paths = _make_start_paths(tmp_path, ["agent_systems_manager"])
    base = "[2026-12-11 12:00 PST — nn-leader → agent_systems_manager] hello"

    def spawn(*_args: Any) -> Any:
        raise AssertionError("no review should start")

    rc, events, _ = _drive_daemon(
        [base, base + "\n[2026-12-11 12:01 PST — agy → codex] PR 7"],
        config=_make_config(["agent_systems_manager"]),
        paths=paths,
        tmux=_FakeTmuxRunner({"agent_systems_manager"}),
        spawn_codex_review_process=spawn,
    )
    assert rc == 0 and not [e for e in events if e["kind"].startswith("codex")]


def test_codex_review_config_and_state_are_checked(tmp_path: Path) -> None:
    config_path = tmp_path / "nn-agents.json"
    base = {"scratchpad_id": "DOC", "agents": {"agy": {"github_account": "nn-agy"}}}
    config_path.write_text(json.dumps({**base, "codex_review": True}))
    assert mod.load_named_agent_resume_daemon_config(config_path).codex_review is True
    for bad, message in (
        ({**base, "codex_review": "yes"}, "'codex_review' must be true or false"),
        ({**base, "codex_review": True, "agents": {"codex": {"github_account": "nn-codex"}}}, "can't also be in agents"),
    ):
        config_path.write_text(json.dumps(bad))
        with pytest.raises(NamedAgentResumeDaemonError, match=message):
            mod.load_named_agent_resume_daemon_config(config_path)

    state_file = tmp_path / "state.json"
    good = {"version": 1, "scratchpad_id": "DOC", "codex_reviews": [], "codex_review_timestamps": [1.0]}
    state_file.write_text(json.dumps(good))
    assert mod._load_resume_daemon_state(state_file, "DOC").codex_review_timestamps == [1.0]
    for bad in (
        {**good, "codex_reviews": [{"repo": "evil/x"}]},
        {**good, "codex_review_timestamps": ["x"]},
        {**good, "codex_review_timestamps": [float("nan")]},
    ):
        state_file.write_text(json.dumps(bad))
        with pytest.raises(NamedAgentResumeDaemonError, match="Corrupt state file"):
            mod._load_resume_daemon_state(state_file, "DOC")


def test_the_scratchpad_poster_posts_as_its_sender_and_raises_on_failure() -> None:
    calls: list[list[str]] = []

    def run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0 if len(calls) == 1 else 1, "", "quota")

    post = mod.make_scratchpad_poster("nn-gdocs", "claude", "DOC", sender="codex-review", run=run)
    post("agy", "line one\nline two")
    assert calls[0] == ["nn-gdocs", "--account", "claude", "entry-post", "DOC", "--from", "codex-review", "--to", "agy", "line one line two"]
    with pytest.raises(NamedAgentResumeDaemonError, match="quota"):
        post("agy", "again")


def test_an_entry_to_codex_posted_while_the_daemon_was_down_is_reviewed_at_startup(tmp_path: Path) -> None:
    paths = _make_start_paths(tmp_path, ["agent_systems_manager"])
    base = "[2026-12-11 12:00 PST — nn-leader → agent_systems_manager] hello"
    asked = base + "\n[2026-12-11 12:01 PST — agy → codex] review PR 9"
    state_file = tmp_path / "state.json"
    state_file.write_text(
        json.dumps({"version": 1, "scratchpad_id": "DOC_SCRATCHPAD", "seen_header_counts": {"[2026-12-11 12:00 PST — nn-leader → agent_systems_manager]": 1}})
    )
    commands: list[list[str]] = []
    posts: list[tuple[str, str]] = []

    def spawn(command: list[str], stdout: Any, stderr: Any) -> _FakeCodexReviewProcess:
        commands.append(command)
        return _FakeCodexReviewProcess(stdout, json.dumps({"output_state": "approve", "review_url": "https://github.com/r/9"}))

    _drive_daemon(
        [asked, asked, asked, asked],
        config=_codex_config(["agent_systems_manager"]),
        paths=paths,
        tmux=_FakeTmuxRunner({"agent_systems_manager"}),
        state_file=state_file,
        post_codex_review=lambda to, text: posts.append((to, text)),
        spawn_codex_review_process=spawn,
    )
    assert [c[6] for c in commands] == ["9"] and posts[0][0] == "agy"
    saved = json.loads(state_file.read_text())
    assert saved["codex_reviews"] == [] and saved["seen_header_counts"]["[2026-12-11 12:01 PST — agy → codex]"] == 1


def test_mac_wakes_go_on_while_the_daily_cap_holds_tmux_starts(tmp_path: Path) -> None:
    cfg = dataclasses.replace(_mac_config(["tools_manager"], ("agy",)), max_starts_per_day_total=1)
    paths = _make_start_paths(tmp_path, ["tools_manager"])
    tmux = _FakeTmuxRunner()
    woken: list[str] = []
    alerts: list[tuple[str, str]] = []
    t1 = MAC_INIT + "[2026-12-10 17:10 PST — nn-leader → tools_manager] First.\n"
    t2 = t1 + "[2026-12-10 17:11 PST — nn-leader → tools_manager] Second.\n"
    t3 = t2 + "[2026-12-10 17:12 PST — nn-leader → agy] For the Mac.\n"

    def park(step: int, fake_tmux: _FakeTmuxRunner) -> None:
        fake_tmux.sessions.discard("tools_manager")

    rc, events, _ = _drive_daemon(
        [MAC_INIT, t1, t2, t3, t3],
        config=cfg,
        paths=paths,
        tmux=tmux,
        on_step=park,
        wake_mac=woken.append,
        alerts=alerts,
    )
    assert rc == 0 and tmux.started_order == ["tools_manager"] and woken == ["agy"]
    assert [e["agent"] for e in events if e.get("reason") == "daily_cap_reached"] == ["tools_manager"] and len(alerts) == 1


class _Requests:
    """Hooks' request files for a daemon driven with _drive_daemon, and the reasons it refused them with."""

    def __init__(self, tmp_path: Path) -> None:
        self.state_file = tmp_path / "state.json"
        self.folder = wake_requests_folder(self.state_file)
        self.folder.mkdir()

    def add(self, name: str, request_id: str = "r1", expires_at: float = 1e9) -> None:
        write_json_atomically(self.folder / f"{request_id}{REQUEST_SUFFIX}", {"name": name, "sender": "sender_b", "expires_at": expires_at})

    def reason(self, request_id: str = "r1") -> str | None:
        file = self.folder / f"{request_id}{REPLY_SUFFIX}"
        return json.loads(file.read_text(encoding="utf-8"))["reason"] if file.exists() else None


def _drive_with_requests(tmp_path: Path, requests: _Requests, config: ResumeDaemonConfig, texts: list, **options: Any) -> tuple[Any, list, list]:
    tmux = options.pop("tmux", None) or _FakeTmuxRunner()
    alerts: list[tuple[str, str]] = []
    paths = _make_start_paths(tmp_path, list(config.agents))
    _, events, _ = _drive_daemon(texts, config=config, paths=paths, tmux=tmux, state_file=requests.state_file, alerts=alerts, **options)
    return tmux, events, alerts


def test_a_message_request_starts_a_parked_agent_even_while_the_scratchpad_is_down_and_within_the_cooldown(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a")

    def on_step(step: int, tmux: _FakeTmuxRunner) -> None:
        if step == 2:  # it handled the message and parked; its first hook is done, and another message comes
            tmux.sessions.clear()
            requests.add("agent-a", "r2")
            (requests.folder / f"r1{REQUEST_SUFFIX}").unlink()

    down = NamedAgentResumeDaemonError("no network")
    tmux, events, _ = _drive_with_requests(tmp_path, requests, _make_config(["agent-a"]), ["", down, down, down], on_step=on_step)
    assert tmux.started_order == ["agent-a", "agent-a"] and requests.reason("r2") is None
    assert [event["trigger"] for event in events if event["kind"] == "woke"] == ["message from sender_b"] * 2
    assert len(json.loads(requests.state_file.read_text(encoding="utf-8"))["global_wake_timestamps"]) == 2


def test_a_message_start_also_settles_a_scratchpad_wake_held_back_by_the_cooldown(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a", "r1")
    entry = "[2026-12-22 16:00 PST — agy → agent-a] Work.\n"

    def on_step(step: int, tmux: _FakeTmuxRunner) -> None:
        if step == 1:
            tmux.sessions.clear()  # parked again; the entry that arrives now is held back by the cooldown
        if step == 2:
            requests.add("agent-a", "r2")
        if step == 3:
            tmux.sessions.clear()  # it handled both and parked

    tmux, _, _ = _drive_with_requests(tmp_path, requests, _make_config(["agent-a"]), ["", entry, entry, entry, entry], on_step=on_step)
    assert tmux.started_order == ["agent-a", "agent-a"]
    assert json.loads(requests.state_file.read_text(encoding="utf-8"))["pending_wakes"] == {}


def test_two_requests_for_one_agent_start_it_once(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a", "r1")
    requests.add("agent-a", "r2")
    tmux, _, _ = _drive_with_requests(tmp_path, requests, _make_config(["agent-a"]), ["", "", ""])
    assert tmux.started_order == ["agent-a"] and requests.reason("r1") is None and requests.reason("r2") is None


def test_a_request_withdrawn_while_an_earlier_one_is_served_starts_no_one(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a", "r1")
    requests.add("agent-b", "r2")

    class SlowStart(_FakeTmuxRunner):
        def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
            if cmd[:2] == ["tmux", "new-session"]:
                for file in requests.folder.glob(f"*{REQUEST_SUFFIX}"):
                    file.unlink()  # both hooks gave up
            return super().__call__(cmd, **kwargs)

    tmux, _, _ = _drive_with_requests(tmp_path, requests, _make_config(["agent-a", "agent-b"]), ["", ""], tmux=SlowStart())
    assert len(tmux.started_order) == 1


def test_a_request_for_a_parking_agent_waits_until_its_helper_ends_and_then_starts_it(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a")
    started_while_parking: list[str] = []

    def on_step(step: int, tmux: _FakeTmuxRunner) -> None:
        if step == 3:
            started_while_parking.extend(tmux.started_order)
            tmux.sessions.clear()

    tmux = _FakeTmuxRunner({"agent-a", "agent-a-park"})
    _drive_with_requests(tmp_path, requests, _make_config(["agent-a"]), [""] * 5, tmux=tmux, on_step=on_step)
    assert started_while_parking == [] and tmux.started_order == ["agent-a"]


@pytest.mark.parametrize(
    ("caps", "expected", "alerted"),
    [
        ({"max_per_agent": 1}, "started 1 times in the last hour, which is the cap for one agent. Send again in 60 min.", 0),
        ({"max_total": 1}, "which is the cap for all agents together. Send again in 60 min.", 0),
        ({"max_daily": 1}, "Don't send again before then; tell nn-leader", 1),
        ({"max_live": 1}, "1 agents are running, which is the most allowed at once. Send again when one of them has parked.", 0),
    ],
)
def test_each_cap_refuses_a_request_with_what_to_do_and_keeps_nothing_pending(tmp_path: Path, caps: dict, expected: str, alerted: int) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a", "r1")

    def on_step(step: int, tmux: _FakeTmuxRunner) -> None:
        if step == 1:
            (requests.folder / f"r1{REQUEST_SUFFIX}").unlink()
            tmux.sessions.clear()
            if "max_live" in caps:
                tmux.sessions.add("agent-b")
            requests.add("agent-a", "r2")

    config = _make_config(["agent-a", "agent-b"], **caps)
    tmux, events, alerts = _drive_with_requests(tmp_path, requests, config, ["", "", ""], on_step=on_step)
    assert tmux.started_order == ["agent-a"] and expected in requests.reason("r2") and len(alerts) == alerted
    assert [event["kind"] for event in events] == ["woke", "wake_refused"]  # once, though the request stays for two rounds
    assert json.loads(requests.state_file.read_text(encoding="utf-8"))["pending_wakes"] == {}


def test_a_failed_start_an_ended_session_and_an_unknown_agent_are_each_refused_with_the_reason(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a", "r1")
    requests.add("agent-b", "r2")
    requests.add("agent-new", "r3")
    tmux = _FakeTmuxRunner(fail_start_for={"agent-a"})
    _drive_with_requests(
        tmp_path, requests, _make_config(["agent-a", "agent-b"]), ["", "", ""], tmux=tmux, on_step=lambda _step, tmux: tmux.sessions.discard("agent-b")
    )
    assert "tmux could not start session agent-a: tmux failed. Tell agent_systems_manager." in requests.reason("r1")
    assert "its new session ended at once" in requests.reason("r2") and tmux.started_order == ["agent-b"]
    assert "restart the daemon" in requests.reason("r3")


def test_a_tmux_failure_while_serving_a_request_is_answered_and_the_daemon_goes_on(tmp_path: Path) -> None:
    class BrokenOnce(_FakeTmuxRunner):
        broken = True

        def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
            if self.broken and cmd[0] == "tmux":
                raise subprocess.TimeoutExpired("tmux", 15)
            return super().__call__(cmd, **kwargs)

    requests = _Requests(tmp_path)
    requests.add("agent-a", "r1")

    def on_step(step: int, tmux: Any) -> None:
        if step == 1:
            tmux.broken = False
            requests.add("agent-a", "r2")

    tmux, _, _ = _drive_with_requests(tmp_path, requests, _make_config(["agent-a"]), ["", "", ""], tmux=BrokenOnce(), on_step=on_step)
    assert "tmux has-session failed" in requests.reason("r1") and tmux.started_order == ["agent-a"]


def test_an_expired_request_starts_no_one_and_the_daemon_records_its_pid_while_it_runs(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a", expires_at=999.0)
    pid_file = requests.folder / DAEMON_PID_FILE_NAME
    pids: list[int] = []
    tmux, events, _ = _drive_with_requests(
        tmp_path, requests, _make_config(["agent-a"]), ["", ""], on_step=lambda _step, _tmux: pids.append(int(pid_file.read_text()))
    )
    assert tmux.started_order == [] and events == []
    assert set(pids) == {os.getpid()} and list(requests.folder.iterdir()) == []


def test_once_and_dry_run_serve_no_requests(tmp_path: Path) -> None:
    requests = _Requests(tmp_path)
    requests.add("agent-a")
    for options in ({"once": True}, {"dry_run": True}):
        tmux, _, _ = _drive_with_requests(tmp_path, requests, _make_config(["agent-a"]), ["", ""], **options)
        assert tmux.started_order == [] and not (requests.folder / DAEMON_PID_FILE_NAME).exists()


def test_a_poll_interval_is_split_into_naps_that_add_up_to_it(tmp_path: Path) -> None:
    naps: list[float] = []

    class _Stop(BaseException):
        pass

    def sleep(seconds: float) -> None:
        naps.append(seconds)
        if len(naps) == 31:
            raise _Stop

    reads = []
    with pytest.raises(_Stop):
        run_named_agent_resume_daemon(
            config=_make_config(["agent-a"]),
            read_scratchpad=lambda: reads.append(len(naps)) or "",
            run=_FakeTmuxRunner(),
            interval=30.0,
            state_file=tmp_path / "state.json",
            out=io.StringIO(),
            sleep=sleep,
        )
    assert reads == [0, 30] and sum(naps[:30]) == pytest.approx(30)


def _save_state_after_one_handled_entry(tmp_path: Path, config: ResumeDaemonConfig, paths: NamedAgentStartPaths) -> tuple[Path, str]:
    state_file = tmp_path / "state.json"
    handled = "[2026-12-22 15:00 PST — agy → agent-a] Handled before the reboot.\n"
    _drive_daemon([handled], config=config, paths=paths, tmux=_FakeTmuxRunner(), state_file=state_file)
    return state_file, handled


def test_a_scratchpad_outage_at_startup_is_survived_and_only_new_entries_wake_agents(tmp_path: Path) -> None:
    config, paths = _make_config(["agent-a", "agent-b"]), _make_start_paths(tmp_path, ["agent-a", "agent-b"])
    state_file, handled = _save_state_after_one_handled_entry(tmp_path, config, paths)
    down = NamedAgentResumeDaemonError("no network")
    new = handled + "[2026-12-22 16:00 PST — agy → agent-b] Arrived while down.\n"
    alerts: list[tuple[str, str]] = []
    tmux = _FakeTmuxRunner()
    rc, events, err = _drive_daemon([down, down, new], config=config, paths=paths, tmux=tmux, state_file=state_file, alert_after_errors=2, alerts=alerts)
    assert rc == 0 and "first read failed" in err
    assert tmux.started_order == ["agent-b"]
    assert [event["kind"] for event in events] == ["poll_outage", "woke", "poll_recovered"]
    assert len(alerts) == 1  # the failed first read counts towards the outage


def test_a_wake_saved_before_a_reboot_waits_for_the_first_successful_read(tmp_path: Path) -> None:
    config, paths = _make_config(["agent-a"]), _make_start_paths(tmp_path, ["agent-a"])
    state_file, handled = _save_state_after_one_handled_entry(tmp_path, config, paths)
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    saved["pending_wakes"] = {"agent-a": handled.split("] ")[0] + "]"}
    state_file.write_text(json.dumps(saved), encoding="utf-8")
    tmux = _FakeTmuxRunner(fail_start_for={"agent-a"})  # no start can work until the network is back
    seen_while_down: list[tuple[list[str], dict[str, str]]] = []

    def on_step(step: int, fake_tmux: _FakeTmuxRunner) -> None:
        if step == 2:
            seen_while_down.append((list(fake_tmux.started_order), json.loads(state_file.read_text(encoding="utf-8"))["pending_wakes"]))
            fake_tmux.fail_start_for.clear()

    down = NamedAgentResumeDaemonError("no network")
    _, events, _ = _drive_daemon([down, down, handled], config=config, paths=paths, tmux=tmux, state_file=state_file, on_step=on_step)
    assert seen_while_down == [([], saved["pending_wakes"])]
    assert tmux.started_order == ["agent-a"] and [event["kind"] for event in events] == ["woke"]


def test_a_failed_first_read_alerts_on_the_next_failure_when_one_is_enough(tmp_path: Path) -> None:
    config, paths = _make_config(["agent-a"]), _make_start_paths(tmp_path, ["agent-a"])
    state_file, _ = _save_state_after_one_handled_entry(tmp_path, config, paths)
    down = NamedAgentResumeDaemonError("no network")
    alerts: list[tuple[str, str]] = []
    _drive_daemon([down, down, down], config=config, paths=paths, tmux=_FakeTmuxRunner(), state_file=state_file, alert_after_errors=1, alerts=alerts)
    assert len(alerts) == 1


@pytest.mark.parametrize(("has_state", "once"), [(False, False), (True, True)])
def test_a_failed_first_read_still_fails_without_saved_state_or_with_once(tmp_path: Path, has_state: bool, once: bool) -> None:
    config, paths = _make_config(["agent-a"]), _make_start_paths(tmp_path, ["agent-a"])
    state_file = _save_state_after_one_handled_entry(tmp_path, config, paths)[0] if has_state else tmp_path / "none.json"
    alerts: list[tuple[str, str]] = []
    rc, events, _ = _drive_daemon(
        [NamedAgentResumeDaemonError("no network")], config=config, paths=paths, tmux=_FakeTmuxRunner(), state_file=state_file, once=once, alerts=alerts
    )
    assert rc == 2 and [event["kind"] for event in events] == ["error"] and len(alerts) == 1
