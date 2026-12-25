"""Unit tests for ``nn.agent_systems.named_agents.named_agent_resume_daemon``."""

from __future__ import annotations

import dataclasses
import io
import json
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest

from nn.agent_systems.named_agents import named_agent_resume_daemon as mod
from nn.agent_systems.named_agents.named_agent_message_wake_hook import WakePaths, wake_named_agent
from nn.agent_systems.named_agents.named_agent_resume_daemon import (
    ManagedAgentSpec,
    NamedAgentResumeDaemonError,
    ResumeDaemonConfig,
    load_named_agent_resume_daemon_config,
    make_resume_daemon_alerter,
    run_named_agent_resume_daemon,
    run_named_agent_resume_daemon_cli,
)
from nn.agent_systems.named_agents.named_agent_start import NamedAgentAlreadyRunningError, NamedAgentStartError, NamedAgentStartPaths, start_named_agent
from nn.agent_systems.named_agents.send_named_agent_alert import AlertRoute, build_alert_command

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


def _mac_config(agents: list[str], mac_agents: tuple[str, ...]) -> ResumeDaemonConfig:
    base = _make_config(agents)
    return ResumeDaemonConfig(scratchpad_id=base.scratchpad_id, nn_gdocs_account=base.nn_gdocs_account, agents=base.agents, mac_agents=mac_agents)


MAC_INIT = "[2026-12-10 17:00 PST — nn-leader → agy] Historical entry.\n"

MAC_STEP = MAC_INIT + "[2026-12-10 17:10 PST — agent_systems_manager → agy, nn-leader, tools_manager] Real entry.\n"


def test_mac_agents_load_from_config_and_may_not_repeat_a_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "nn-agents.json"
    monkeypatch.setattr(mod, "DEFAULT_NN_AGENTS_CONFIG_PATH", cfg_path)
    base = {"scratchpad_id": "DOC", "agents": {"tools_manager": {"github_account": "nn-claude"}}}
    cfg_path.write_text(json.dumps({**base, "mac_agents": ["agy"]}), encoding="utf-8")
    assert load_named_agent_resume_daemon_config(cfg_path).mac_agents == ("agy",)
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
        (["nn-leader"], "nn-leader"),
        (["agy", "nn-leader"], "nn-leader"),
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


# --- The promises in section 4 of agent_systems__contract, through the functions that it names.

ACCOUNT = "test-account"
AGENTS = ("a", "b", "c", "d")
EPOCH = 1_800_000_000  # the daemon's clock when the test's clock says 0
OLD = "[2026-12-08 15:00 PST — x → a, b, c, d] here before the daemon\n"
HOUR, DAY = 3_600, 86_400
START_MODULE = "nn.agent_systems.named_agents.named_agent_start"


def entry(minute, recipients, sender="x", text="work"):
    return f"[2026-12-08 {16 + minute // 60}:{minute % 60:02d} PST — {sender} → {recipients}] {text}\n"


class Daemon:
    """Runs the daemon against the temporary machine until a given moment, as often as a test wants."""

    def __init__(self, box) -> None:
        self.box = box
        self.scratchpad = OLD
        self.down = False  # reads of the scratchpad fail
        self.reads = 0
        self.suspended = 0.0  # seconds that the wall clock is ahead of box.now
        self.failing: set[str] = set()  # the agents that can't be started
        self.starts: list[tuple[float, str]] = []
        self.events: list[dict] = []
        self.alerts: list[tuple[str, str]] = []
        self.state_file = box.folder / "daemon" / "state.json"
        self.state_file.parent.mkdir()
        self.requests = Path(f"{self.state_file}.wake-requests")
        self.caps()

    def caps(self, **caps) -> None:
        self.box.write_config(agents={name: {"github_account": ACCOUNT} for name in AGENTS}, resume_daemon=caps)

    def read(self) -> str:
        self.reads += 1
        if self.down:
            raise NamedAgentResumeDaemonError("no network")
        return self.scratchpad

    def start(self, name, account, dry_run):
        assert account == ACCOUNT
        if name in self.box.tmux:
            raise NamedAgentAlreadyRunningError(f"{name} is running")
        if name in self.failing:
            raise NamedAgentStartError("tmux failed")
        if not dry_run:
            self.starts.append((self.box.now + self.suspended, name))
            self.box.tmux.add(name)
        return ["tmux", "new-session", "-d", "-s", name]

    def run(self, until, *, state=True, **options):
        """Returns the exit code, or None if the daemon ran until the test stopped it."""

        def stop():
            raise KeyboardInterrupt

        self.box.at(until, stop)
        out = io.StringIO()
        try:
            return run_named_agent_resume_daemon(
                config=load_named_agent_resume_daemon_config(self.box.config), read_scratchpad=self.read, start=self.start, run=self.box.run,
                alert=lambda title, message: self.alerts.append((title, message)), state_file=self.state_file if state else None, out=out, err=io.StringIO(),
                sleep=self.box.sleep, wall_time=lambda: EPOCH + self.box.now + self.suspended, **options,
            )  # fmt: skip
        except KeyboardInterrupt:
            return None
        finally:
            self.box.events = [event for event in self.box.events if event[1] is not stop]
            self.events += [json.loads(line) for line in out.getvalue().splitlines()]

    def post(self, moment, text) -> None:
        self.box.at(moment, lambda: setattr(self, "scratchpad", self.scratchpad + text))

    def suspend(self, moment, seconds) -> None:
        """The machine sleeps, and the wall clock is that much later when it wakes. It saves a test from running through a long wait."""
        self.box.at(moment, lambda: setattr(self, "suspended", self.suspended + seconds))

    def park(self, moment, name) -> None:
        self.box.at(moment, lambda: self.box.tmux.discard(name))

    def ask(self, moment, name, request="r1", lasts=180, sender="sender_b") -> None:
        """A message's request to start name."""

        def write():
            content = {"name": name, "sender": sender, "expires_at": EPOCH + self.box.now + self.suspended + lasts}
            (self.requests / f"{request}.request.json").write_text(json.dumps(content))

        self.box.at(moment, write)

    def reason(self, request="r1"):
        file = self.requests / f"{request}.reply.json"
        return json.loads(file.read_text())["reason"] if file.exists() else None

    def names(self) -> list[str]:
        return [name for _, name in self.starts]

    def told(self) -> list[tuple]:
        return [(event["kind"], event["output_state"], event.get("agent"), event.get("reason")) for event in self.events]

    def kinds(self) -> list[str]:
        return [event["kind"] for event in self.events]


@pytest.fixture
def daemon(box_without_git):
    return Daemon(box_without_git)


# --- entries


def test_entries_that_were_there_before_never_start_anyone(daemon):
    daemon.run(100)
    assert daemon.starts == []


def test_a_new_entry_starts_its_agents_that_do_not_run(daemon):
    daemon.box.tmux.add("b")
    daemon.post(10, entry(1, "a, b, C, stranger"))
    daemon.run(200)
    assert sorted(daemon.names()) == ["a", "c"]
    assert sorted(daemon.told()) == [("woke", "ok", "a", None), ("woke", "ok", "c", None)]
    assert daemon.starts[0][0] == 30  # the first read after the entry came


def test_several_new_entries_for_one_agent_start_it_once(daemon):
    daemon.post(10, entry(1, "a") + entry(2, "a, b") + entry(3, "a"))
    daemon.run(100)
    assert sorted(daemon.names()) == ["a", "b"]


@pytest.mark.parametrize("sender", ["a", "A", "other-park", "a-park", "named-agent-resume-daemon"])
def test_an_agents_own_entry_and_an_alert_start_no_one(daemon, sender):
    daemon.post(10, entry(1, "a", sender=sender))
    daemon.run(100)
    assert daemon.starts == []


def test_an_entry_that_a_running_agent_got_does_not_start_it_later(daemon):
    daemon.caps(cooldown_seconds=0)
    daemon.box.tmux.add("a")
    daemon.post(10, entry(1, "a"))
    daemon.park(50, "a")
    daemon.run(300)
    assert daemon.starts == []


def test_archiving_or_editing_old_entries_starts_no_one(daemon):
    daemon.scratchpad = OLD + entry(1, "a") + entry(2, "b")
    daemon.box.at(10, lambda: setattr(daemon, "scratchpad", entry(1, "a", text="reworded") + entry(2, "b")))
    daemon.box.at(50, lambda: setattr(daemon, "scratchpad", entry(2, "b")))
    daemon.run(200)
    assert daemon.starts == []


def test_a_second_entry_with_the_same_header_counts_as_new(daemon):
    daemon.caps(cooldown_seconds=0)
    daemon.post(10, entry(1, "a", text="first"))
    daemon.park(50, "a")
    daemon.post(70, entry(1, "a", text="second, in the same minute"))
    daemon.run(200)
    assert daemon.names() == ["a", "a"]


def test_with_a_state_file_entries_that_came_while_the_daemon_was_down_count(daemon):
    daemon.run(100)
    daemon.scratchpad += entry(1, "a")
    daemon.run(200)
    assert daemon.names() == ["a"] and daemon.kinds() == ["woke"]


def test_without_a_state_file_every_run_is_a_first_run(daemon):
    daemon.run(100, state=False)
    daemon.scratchpad += entry(1, "a")
    daemon.run(200, state=False)
    assert daemon.starts == []
    daemon.post(210, entry(2, "a"))
    daemon.run(300, state=False)
    assert daemon.names() == ["a"]


@pytest.mark.parametrize("error", [OSError("tmux hiccup"), KeyError("nobody expected this")])
def test_a_daemon_that_ends_right_after_a_start_does_not_start_that_agent_again(daemon, error):
    """tmux breaks for every command after the first start, and the daemon is then restarted."""
    daemon.caps(cooldown_seconds=0)
    daemon.run(20)
    daemon.scratchpad += entry(1, "a, b")

    def respond(command):
        if command[0] == "tmux" and len(daemon.starts) == 1:
            raise error

    daemon.box.answers.append(respond)
    try:
        daemon.run(40)
    except KeyError:
        pass
    [(_, first)] = daemon.starts
    daemon.box.answers.clear()
    daemon.box.tmux.clear()  # it did its work and parked
    daemon.run(200)
    assert sorted(daemon.names()) == ["a", "b"] and daemon.names()[0] == first


# --- while an agent parks


def test_an_entry_for_a_running_agent_whose_helper_is_closing_it_is_left_to_the_helper(daemon):
    daemon.box.tmux |= {"a", "a-park"}
    daemon.post(10, entry(1, "a"))
    daemon.park(65, "a")
    daemon.park(65, "a-park")
    daemon.run(500)
    assert daemon.starts == []


@pytest.mark.parametrize("helper_started_it", [False, True])
def test_an_entry_for_an_ended_agent_waits_until_its_helper_is_gone(daemon, helper_started_it):
    daemon.box.tmux.add("a-park")
    daemon.post(10, entry(1, "a"))
    if helper_started_it:
        daemon.box.at(140, lambda: daemon.box.tmux.add("a"))
    daemon.park(140, "a-park")
    daemon.run(500)
    assert daemon.starts == ([] if helper_started_it else [(150, "a")])
    assert daemon.told()[0] == ("deferred", "ok", "a", "parking_in_progress") and daemon.kinds().count("deferred") == 1


# --- failed starts


def test_a_start_that_fails_for_an_entry_is_alerted_and_not_tried_again(daemon):
    daemon.caps(cooldown_seconds=0)
    daemon.failing.add("a")
    daemon.post(10, entry(1, "a, b"))
    daemon.box.at(50, daemon.failing.clear)
    assert daemon.run(1_000) is None
    assert daemon.names() == ["b"] and len(daemon.alerts) == 1
    assert ("wake_failed", "error", "a") in [told[:3] for told in daemon.told()]


def test_an_agent_that_turns_out_to_run_already_is_no_failure(daemon):
    def start(name, account, dry_run):
        raise NamedAgentAlreadyRunningError(f"{name} is running")

    daemon.start = start
    daemon.post(10, entry(1, "a"))
    assert daemon.run(200) is None
    assert daemon.alerts == [] and "wake_failed" not in daemon.kinds()


# --- caps


def test_max_live_sessions_counts_every_running_agent_of_the_config(daemon):
    daemon.caps(max_live_sessions=2)
    daemon.box.tmux |= {"a", "not-in-the-config"}
    daemon.post(10, entry(1, "b") + entry(2, "c"))
    daemon.park(100, "a")
    daemon.run(300)
    assert daemon.starts == [(30, "b"), (120, "c")]
    assert daemon.told() == [("woke", "ok", "b", None), ("deferred", "ok", "c", "max_live_sessions"), ("woke", "ok", "c", None)]


def test_the_default_caps_allow_three_agents_at_once_and_300_seconds_between_two_starts_of_one(daemon):
    daemon.post(10, entry(1, "a, b, c, d"))
    daemon.run(80)
    first = daemon.names()
    assert len(first) == len(set(first)) == 3
    again = first[0]
    daemon.box.tmux.clear()
    daemon.scratchpad += entry(2, again)
    daemon.run(1_000)
    [_, second] = [moment for moment, name in daemon.starts if name == again]
    assert 330 <= second <= 390 and sorted(daemon.names()) == sorted([*AGENTS, again])


@pytest.mark.parametrize(("key", "limit"), [("max_starts_per_hour_per_agent", 4), ("max_starts_per_hour_total", 12), ("max_starts_per_day_total", 200)])
def test_the_default_limits_on_starts(daemon, key, limit):
    """Every read finds a new entry, and every agent parks at once."""
    others = {"max_starts_per_hour_per_agent": 1_000, "max_starts_per_hour_total": 1_000, "max_starts_per_day_total": 1_000}
    del others[key]
    daemon.caps(cooldown_seconds=0, **others)

    def next_message():
        daemon.box.tmux.clear()
        daemon.scratchpad += entry(len(daemon.scratchpad) % 400, "a")
        daemon.box.at(daemon.box.now + 10, next_message)

    daemon.box.at(5, next_message)
    daemon.run(HOUR - 100, interval=10, state=False)
    assert len(daemon.starts) == limit


@pytest.mark.parametrize(
    ("caps", "reason", "second_start"),
    [
        ({"cooldown_seconds": 300}, "cooldown", 330),
        ({"cooldown_seconds": 45.5}, "cooldown", 90),
        ({"cooldown_seconds": 0, "max_starts_per_hour_per_agent": 1}, "rate_limited_agent", 30 + HOUR),
        ({"cooldown_seconds": 0, "max_starts_per_hour_total": 1}, "rate_limited_total", 30 + HOUR),
        ({"cooldown_seconds": 0, "max_starts_per_day_total": 1}, "daily_cap_reached", 30 + DAY),
    ],
)
@pytest.mark.parametrize("restart", [False, True], ids=["", "with a restart"])
def test_a_start_over_a_cap_waits_and_happens_when_the_cap_allows_it(daemon, caps, reason, second_start, restart):
    daemon.caps(**caps)
    daemon.post(10, entry(1, "a"))
    daemon.park(35, "a")
    daemon.post(40, entry(2, "a"))
    if restart:
        daemon.run(75)
    asleep = max(0, second_start - 400)
    daemon.suspend(100, asleep)
    daemon.run(second_start + 200 - asleep)
    [(first, _), (second, _)] = daemon.starts
    assert first == 30 and second_start <= second <= second_start + 30
    blocked = [told for told in daemon.told() if told[0] == "blocked"]
    assert set(blocked) == {("blocked", "refused", "a", reason)}
    if not restart:
        assert len(blocked) == 1  # once for each entry and reason
        assert len(daemon.alerts) == (reason == "daily_cap_reached")


def test_starts_by_hand_do_not_count_for_the_limits_on_starts(daemon):
    daemon.caps(max_starts_per_hour_per_agent=1, max_starts_per_hour_total=1, max_starts_per_day_total=1)
    daemon.run(20)
    daemon.box.tmux.add("a")
    daemon.run(80)
    daemon.box.tmux.clear()
    daemon.post(90, entry(1, "a"))
    daemon.run(200)
    assert daemon.names() == ["a"]


ONE_START = [{key: 1} for key in ("max_starts_per_hour_per_agent", "max_starts_per_hour_total", "max_starts_per_day_total")]


@pytest.mark.parametrize("caps", [{"cooldown_seconds": 300}, *ONE_START], ids=str)
def test_a_start_that_failed_does_not_count_for_the_caps(daemon, caps):
    daemon.caps(**{"cooldown_seconds": 0, **caps})
    daemon.failing.add("a")
    daemon.post(10, entry(1, "a"))
    daemon.box.at(40, daemon.failing.clear)
    daemon.post(50, entry(2, "a"))
    daemon.run(200)
    assert daemon.starts == [(60, "a")]


@pytest.mark.parametrize("caps", ONE_START, ids=str)
def test_a_start_for_a_message_counts_for_the_limits_on_starts(daemon, caps):
    daemon.caps(cooldown_seconds=0, **caps)
    daemon.ask(5, "a")
    daemon.box.at(15, lambda: (daemon.requests / "r1.request.json").unlink(missing_ok=True))  # its sender got through
    daemon.park(20, "a")
    daemon.post(40, entry(1, "a"))
    daemon.run(500)
    assert daemon.names() == ["a"] and daemon.kinds() == ["woke", "blocked"]


def test_the_cooldown_counts_from_a_start_for_a_message_too(daemon):
    daemon.ask(5, "a")
    daemon.box.at(15, lambda: (daemon.requests / "r1.request.json").unlink(missing_ok=True))  # its sender got through
    daemon.park(20, "a")
    daemon.post(40, entry(1, "a"))
    daemon.run(500)
    [(first, _), (second, _)] = daemon.starts
    assert first <= 7 and first + 300 <= second <= first + 330
    assert [told[3] for told in daemon.told() if told[0] == "blocked"] == ["cooldown"]


def test_the_daily_cap_is_alerted_and_reported_once_in_24_hours(daemon):
    daemon.caps(max_starts_per_day_total=1, cooldown_seconds=0)
    daemon.post(10, entry(1, "a"))
    daemon.post(100, entry(2, "b"))
    daemon.post(200, entry(3, "c"))
    daemon.suspend(300, DAY - 1_000)
    daemon.run(900)
    assert daemon.names() == ["a"] and len(daemon.alerts) == 1
    assert daemon.kinds().count("blocked") == 1


# --- outages


def outage(daemon, start, end):
    daemon.box.at(start, lambda: setattr(daemon, "down", True))
    daemon.box.at(end, lambda: setattr(daemon, "down", False))


@pytest.mark.parametrize(("options", "limit"), [({}, 10), ({"alert_after_errors": 3}, 3)])
def test_each_outage_is_alerted_once_after_enough_failures_in_a_row(daemon, options, limit):
    outage(daemon, 10, 10 + 30 * (limit - 1))  # one failure too few
    outage(daemon, 1_000, 2_000)
    outage(daemon, 3_000, 4_000)
    daemon.post(1_500, entry(1, "a"))
    alerts = []
    for moment in (900, 1_010 + 30 * (limit - 1) - 20, 1_010 + 30 * limit, 2_900, 5_000):
        daemon.box.at(moment - 1, lambda: alerts.append(len(daemon.alerts)))
    assert daemon.run(5_000, **options) is None
    assert alerts == [0, 0, 1, 1, 2] and daemon.names() == ["a"]
    outages = [told[:2] for told in daemon.told() if told[0].startswith("poll")]
    assert outages == [("poll_outage", "error"), ("poll_recovered", "ok")] * 2


def test_the_interval_is_the_time_between_two_reads(daemon):
    daemon.run(299)
    assert daemon.reads == 10
    daemon.run(299 + 299, interval=100)
    assert daemon.reads == 10 + 3


@pytest.mark.parametrize("error", [NamedAgentResumeDaemonError("no network"), OSError("no nn-gdocs")])
def test_a_first_read_that_fails_ends_a_daemon_without_a_state_file(daemon, error):
    def read():
        raise error

    daemon.read = read
    assert daemon.run(100) == 2


def test_a_first_read_that_fails_is_survived_with_a_state_file_but_not_with_once(daemon):
    daemon.run(50)
    daemon.scratchpad += entry(1, "a")
    daemon.down = True
    assert daemon.run(60, once=True) == 2
    daemon.box.at(200, lambda: setattr(daemon, "down", False))
    assert daemon.run(400) is None and daemon.names() == ["a"]


@pytest.mark.parametrize("error", [FileNotFoundError("tmux"), subprocess.TimeoutExpired("tmux", 1)])
def test_tmux_that_cannot_run_ends_the_daemon_only_in_its_first_pass(daemon, error):
    broken = [False]

    def respond(command):
        if command[0] == "tmux" and broken[0]:
            raise error

    daemon.box.answers.append(respond)
    daemon.run(50)
    daemon.post(60, entry(1, "a"))
    daemon.box.at(60, lambda: broken.__setitem__(0, True))
    daemon.box.at(200, lambda: broken.__setitem__(0, False))
    assert daemon.run(400) is None and daemon.names() == ["a"]
    daemon.scratchpad += entry(2, "b")
    broken[0] = True
    assert daemon.run(500) == 2


# --- once and dry-run


def test_once_reports_what_it_did_or_that_there_was_nothing(daemon):
    assert daemon.run(100, once=True) == 0
    assert daemon.run(100, once=True) == 0
    daemon.scratchpad += entry(1, "a")
    assert daemon.run(100, once=True) == 0
    assert daemon.kinds() == ["seeded", "idle", "woke"] and daemon.names() == ["a"] and daemon.box.now < 1


@pytest.mark.parametrize(
    ("options", "kinds"),
    [({}, []), ({"dry_run": True}, ["seeded"]), ({"once": True}, ["seeded", "idle"]), ({"once": True, "dry_run": True}, ["seeded", "seeded"])],
    ids=["neither", "dry-run", "once", "both"],
)
def test_seeded_is_printed_only_with_once_or_dry_run_and_idle_only_with_once(daemon, options, kinds):
    for until in (100, 200):
        daemon.run(until, **options)
        if options == {"dry_run": True}:
            break
    assert daemon.kinds() == kinds


def test_a_dry_run_starts_no_one_writes_nothing_and_alerts_no_one(daemon):
    daemon.run(50)
    daemon.scratchpad += entry(1, "a") + entry(2, "b")
    daemon.failing.add("b")
    outage(daemon, 100, 1_000)
    before = daemon.box.files_and_contents()
    daemon.run(1_100, dry_run=True)
    assert daemon.starts == [] and daemon.alerts == [] and daemon.box.files_and_contents() == before
    assert ("woke", "ok", "a", None) in daemon.told()


# --- requests from messages


def test_a_request_starts_its_agent_within_about_a_second_even_in_an_outage_and_a_cooldown(daemon):
    daemon.post(10, entry(1, "a"))
    daemon.park(35, "a")
    outage(daemon, 40, 400)
    daemon.box.at(64, lambda: setattr(daemon, "reads_before", daemon.reads))
    daemon.ask(65, "a")
    daemon.run(80)
    assert daemon.reads_before == daemon.reads == 3  # the third read, at 60, failed
    assert daemon.names() == ["a", "a"] and 65 <= daemon.starts[1][0] <= 67 and daemon.reason() is None


def test_two_requests_and_an_entry_for_one_agent_start_it_once(daemon):
    daemon.post(5, entry(1, "a"))
    daemon.ask(5, "a", "r1")
    daemon.ask(5, "a", "r2", sender="sender_c")
    replies = []
    daemon.box.at(100, lambda: replies.extend([daemon.reason("r1"), daemon.reason("r2")]))
    daemon.run(500)
    assert daemon.names() == ["a"] and replies == [None, None] and "wake_refused" not in daemon.kinds()


def test_a_start_for_a_message_also_serves_an_entry_that_waits_for_the_cooldown(daemon):
    daemon.post(10, entry(1, "a"))
    daemon.park(35, "a")
    daemon.post(40, entry(2, "a"))
    daemon.ask(100, "a")
    daemon.box.at(110, lambda: (daemon.requests / "r1.request.json").unlink(missing_ok=True))
    daemon.park(120, "a")
    daemon.run(1_000)
    assert daemon.names() == ["a", "a"] and 100 <= daemon.starts[1][0] <= 102


def test_a_request_whose_agent_ends_again_at_once_is_refused_and_starts_it_only_once(daemon):
    daemon.ask(5, "a")
    daemon.park(8, "a")
    daemon.box.at(20, lambda: setattr(daemon, "answered", daemon.reason()))
    daemon.run(100)
    assert daemon.names() == ["a"] and daemon.answered


def test_a_request_for_an_agent_that_is_not_in_the_daemons_config_is_refused_at_once(daemon):
    daemon.ask(5, "added_later")
    daemon.box.at(8, lambda: setattr(daemon, "answered", daemon.reason()))
    daemon.run(50)
    assert daemon.starts == [] and "restart" in daemon.answered


def test_a_request_that_its_sender_withdrew_starts_no_one(daemon):
    """Both senders give up while the daemon is busy with the first start."""
    start = daemon.start

    def slow_start(name, account, dry_run):
        for file in daemon.requests.glob("*.request.json"):
            file.unlink()
        return start(name, account, dry_run)

    daemon.start = slow_start
    daemon.ask(5, "a", "r1")
    daemon.ask(5, "b", "r2")
    daemon.run(50)
    assert len(daemon.starts) == 1


def test_a_request_that_meets_a_broken_tmux_is_refused_and_the_daemon_goes_on(daemon):
    broken = [False]

    def respond(command):
        if command[0] == "tmux" and broken[0]:
            raise subprocess.TimeoutExpired("tmux", 1)

    daemon.box.answers.append(respond)
    daemon.box.at(4, lambda: broken.__setitem__(0, True))
    daemon.ask(5, "a", "r1")
    daemon.box.at(10, lambda: setattr(daemon, "answered", daemon.reason("r1")))
    daemon.box.at(11, lambda: broken.__setitem__(0, False))
    daemon.ask(12, "b", "r2")
    assert daemon.run(28) is None
    assert daemon.answered and daemon.names() == ["b"]


def test_a_request_past_its_time_starts_no_one_and_is_deleted(daemon):
    daemon.ask(5, "a", lasts=-1)
    daemon.run(50)
    assert daemon.starts == [] and not list(daemon.requests.glob("*.request.json"))


@pytest.mark.parametrize("content", ["", '{"name": "a", ', "[]", "{}", '{"name": "a", "sender": "sender_b"}'])
def test_a_broken_request_is_deleted_starts_no_one_and_holds_up_no_other(daemon, content):
    daemon.box.at(5, lambda: (daemon.requests / "broken.request.json").write_text(content))
    daemon.ask(5, "b")
    daemon.run(50)
    assert daemon.names() == ["b"] and daemon.starts[0][0] <= 7 and not (daemon.requests / "broken.request.json").exists()


def test_a_reply_whose_request_is_gone_is_deleted(daemon):
    daemon.failing.add("a")
    daemon.ask(5, "a")
    daemon.box.at(10, lambda: (daemon.requests / "r1.request.json").unlink(missing_ok=True))
    daemon.run(500)
    assert "wake_refused" in daemon.kinds() and daemon.reason() is None


def test_a_request_for_a_closing_agent_waits_for_its_helper(daemon):
    daemon.box.tmux |= {"a", "a-park"}
    daemon.ask(5, "a")
    daemon.park(20, "a")
    daemon.park(25, "a-park")
    daemon.run(100)
    [(moment, name)] = daemon.starts
    assert name == "a" and 25 <= moment <= 27


def test_a_request_whose_start_fails_is_refused_with_the_reason(daemon):
    daemon.failing.add("a")
    daemon.ask(5, "a")
    daemon.run(50)
    assert "tmux failed" in daemon.reason() and ("wake_refused", "refused", "a") in [told[:3] for told in daemon.told()]


@pytest.mark.parametrize(
    ("caps", "minutes"),
    [({"max_starts_per_hour_per_agent": 1}, 60), ({"max_starts_per_hour_total": 1}, 60), ({"max_starts_per_day_total": 1}, 24 * 60), ({"max_live_sessions": 1}, None)],
)  # fmt: skip
def test_a_request_over_a_cap_is_refused_at_once_and_not_kept(daemon, caps, minutes):
    daemon.caps(**caps)
    daemon.ask(5, "a", "r1")
    daemon.box.at(7.5, lambda: (daemon.requests / "r1.request.json").unlink(missing_ok=True))  # its sender got through
    if minutes:
        daemon.park(8, "a")
    daemon.ask(10, "a" if minutes else "b", "r2")
    daemon.box.at(12, lambda: setattr(daemon, "answered", daemon.reason("r2")))
    daemon.box.at(13, lambda: (daemon.requests / "r2.request.json").unlink(missing_ok=True))
    daemon.park(14, "a")
    daemon.suspend(100, minutes * 60 - 400 if minutes else 0)
    daemon.run(1_000)
    assert daemon.answered and daemon.names() == ["a"]
    if minutes:
        assert re.search(rf"\b({minutes}|{minutes - 1}) min", daemon.answered)
    assert [told[:3] for told in daemon.told() if told[0] == "wake_refused"] == [("wake_refused", "refused", "a" if minutes else "b")]


def run_the_hook_beside(daemon, name):
    """Asks for name at 5 seconds through the message hook's own function. The hook and the daemon take turns, one second each. Returns the hook's results."""
    hooks_turn, daemons_turn = threading.Semaphore(0), threading.Semaphore(0)
    paths = WakePaths(config=daemon.box.config, requests=daemon.requests, sessions=daemon.box.sessions_folder)
    results = []

    def wait_for_turn(_seconds):
        daemons_turn.release()
        assert hooks_turn.acquire(timeout=30)

    def wake():
        try:
            results.append(wake_named_agent(name, "sender_b", paths, run=daemon.box.run, clock=lambda: EPOCH + daemon.box.now, sleep=wait_for_turn))
        finally:
            daemons_turn.release()

    hook = threading.Thread(target=wake, daemon=True)

    def give_the_hook_a_turn():
        if hook.ident is None:
            hook.start()
        elif hook.is_alive() and not results:
            hooks_turn.release()
        else:
            return
        assert daemons_turn.acquire(timeout=30)

    for moment in range(5, 60):
        daemon.box.at(moment, give_the_hook_a_turn)
    return results


def test_the_hook_gets_the_daemons_refusal(daemon):
    daemon.failing.add("a")
    results = run_the_hook_beside(daemon, "a")
    daemon.run(70)
    [result] = results
    assert "tmux failed" in result.refusal and ("wake_refused", "refused", "a") in [told[:3] for told in daemon.told()]
    assert list(daemon.requests.iterdir()) == []


def test_the_daemon_starts_the_agent_that_the_hook_asks_for(daemon):
    results = run_the_hook_beside(daemon, "a")
    daemon.box.at(20, lambda: daemon.box.start_session("a"))
    daemon.run(70)
    [result] = results
    assert result.refusal is None and result.session["name"] == "a" and daemon.names() == ["a"]
    assert list(daemon.requests.iterdir()) == []


def test_the_daemon_records_its_process_id_while_it_serves_requests(daemon):
    seen = []
    daemon.box.at(10, lambda: seen.append((daemon.requests / "daemon.pid").read_text().strip()))
    daemon.run(20)
    assert seen == [str(os.getpid())] and not (daemon.requests / "daemon.pid").exists()


@pytest.mark.parametrize("options", [{"once": True}, {"dry_run": True}, {"state": False}], ids=["once", "dry-run", "no state file"])
def test_these_runs_serve_no_requests(daemon, options):
    daemon.requests.mkdir()
    daemon.ask(0, "a")
    daemon.box.sleep(0)
    daemon.run(50, **options)
    assert daemon.starts == [] and not (daemon.requests / "daemon.pid").exists() and daemon.reason() is None


# --- the config


BAD_CONFIGS = {
    "no scratchpad_id": {"scratchpad_id": None},
    "empty scratchpad_id": {"scratchpad_id": ""},
    "scratchpad_id not text": {"scratchpad_id": 5},
    "no agents": {"agents": None},
    "empty agents": {"agents": {}},
    "agents not an object": {"agents": ["a"]},
    "a bad name": {"agents": {"_a": {"github_account": ACCOUNT}}},
    "a helper's name": {"agents": {"a-park": {"github_account": ACCOUNT}}},
    "a helper's name in capitals": {"agents": {"a-PARK": {"github_account": ACCOUNT}}},
    "an agent that isn't an object": {"agents": {"a": ACCOUNT}},
    "an agent with no account": {"agents": {"a": {}}},
    "a bad account": {"agents": {"a": {"github_account": "../x"}}},
    "an unknown harness": {"agents": {"a": {"github_account": ACCOUNT, "harness": "codex"}}},
    "a github_app that isn't true or false": {"agents": {"a": {"github_account": ACCOUNT, "github_app": "yes"}}},
    "an unknown key of an agent": {"agents": {"a": {"github_account": ACCOUNT, "typo": 1}}},
    "an unknown cap": {"resume_daemon": {"typo": 1}},
    "caps that aren't an object": {"resume_daemon": [1]},
    "a negative cooldown": {"resume_daemon": {"cooldown_seconds": -1}},
    "a cooldown in words": {"resume_daemon": {"cooldown_seconds": "300"}},
    "mac_agents outside the default file": {"mac_agents": ["m"]},
    **{
        f"{key}={value!r}": {"resume_daemon": {key: value}}
        for key in ("max_live_sessions", "max_starts_per_hour_per_agent", "max_starts_per_hour_total", "max_starts_per_day_total")
        for value in (0, -1, 1.5, "3", True)
    },
}


@pytest.fixture
def cli(daemon):
    """Runs the command once and returns its exit code, its events and its stderr. Starts go through the process it runs."""
    daemon.processes = []

    def start_process(command):
        if command[1:3] == ["-m", START_MODULE]:
            daemon.processes.append(command[3:])
            if "--dry-run" not in command:
                daemon.box.tmux.add(command[3])
            return subprocess.CompletedProcess(command, 0, json.dumps({"output_state": "started", "tmux_command": ["tmux"], "warnings": [], "reasons": []}), "")

    daemon.box.answers.append(start_process)
    program = daemon.box.folder / "nn-gdocs"
    program.write_text("")
    program.chmod(0o755)

    def run_cli(*options, state=True, program=program):
        out, err = io.StringIO(), io.StringIO()
        daemon.box.docs["SCRATCHPAD"] = daemon.scratchpad
        arguments = ["--config", str(daemon.box.config), *(["--state-file", str(daemon.state_file)] if state else ["--no-state-file"])]
        arguments += [*(["--nn-gdocs-bin", str(program)] if program else []), *options]
        code = run_named_agent_resume_daemon_cli(arguments, run=daemon.box.run, out=out, err=err)
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

    return run_cli


def assert_error(result):
    code, events, err = result
    assert code == 2 and (events[-1]["kind"], events[-1]["output_state"]) == ("error", "error") and err


@pytest.mark.parametrize("change", BAD_CONFIGS.values(), ids=BAD_CONFIGS)
def test_a_bad_config_is_an_error(daemon, cli, change):
    daemon.box.write_config(**change)
    assert_error(cli("--once"))


@pytest.mark.parametrize("content", [None, "{", "[]"])
def test_a_config_that_cannot_be_read_is_an_error(daemon, cli, content):
    daemon.box.config.unlink()
    if content:
        daemon.box.config.write_text(content)
    assert_error(cli("--once"))


def test_other_unknown_keys_and_a_claude_harness_are_fine(daemon, cli):
    daemon.box.write_config(note="x", agents={"a": {"github_account": ACCOUNT, "harness": "claude", "github_app": False}})
    assert cli("--once")[0] == 0


# --- the command


def test_the_command_starts_an_agent_in_a_new_process(daemon, cli):
    assert cli("--once")[0] == 0
    daemon.scratchpad += entry(1, "a")
    code, events, _ = cli("--once")
    assert code == 0 and [event["kind"] for event in events] == ["woke"] and events[0]["agent"] == "a"
    assert daemon.processes == [["a", ACCOUNT]]


def test_a_dry_run_of_the_command_says_whom_it_would_start_and_starts_no_one(daemon, cli):
    cli("--once")
    daemon.scratchpad += entry(1, "a")
    before = daemon.box.files_and_contents()
    code, events, _ = cli("--once", "--dry-run")
    assert code == 0 and [(event["kind"], event["output_state"], event["agent"]) for event in events] == [("woke", "ok", "a")]
    assert all("--dry-run" in process for process in daemon.processes) and daemon.box.tmux == set()
    assert daemon.box.files_and_contents() == before and daemon.box.alerts == []


def test_a_start_that_takes_over_180_seconds_has_failed(daemon, cli, monkeypatch):
    cli("--once")
    daemon.scratchpad += entry(1, "a")
    limits = []
    real_run = daemon.box.run

    def run(command, **options):
        if START_MODULE in command:
            limits.append(options.get("timeout"))
            raise subprocess.TimeoutExpired(command, options["timeout"])
        return real_run(command, **options)

    monkeypatch.setattr(daemon.box, "run", run)
    _, events, _ = cli("--once")
    assert limits == [180] and [(event["kind"], event["agent"]) for event in events] == [("wake_failed", "a")]
    assert [sender for sender, _ in daemon.box.alerts] == ["named-agent-resume-daemon"]


START_FAILURES = {
    "an error": subprocess.CompletedProcess([], 2, json.dumps({"output_state": "error", "reasons": ["no token file"]}), ""),
    "no JSON": subprocess.CompletedProcess([], 1, "Traceback ...", "ModuleNotFoundError"),
    "not an object": subprocess.CompletedProcess([], 2, "[]", ""),
    "can't run": OSError("no python"),
}


@pytest.mark.parametrize("failure", START_FAILURES.values(), ids=START_FAILURES)
def test_a_start_process_that_fails_is_a_failed_start(daemon, cli, failure):
    def respond(command):
        if START_MODULE in command:
            if isinstance(failure, Exception):
                raise failure
            return failure

    cli("--once")
    daemon.scratchpad += entry(1, "a")
    daemon.box.answers.insert(0, respond)
    code, events, _ = cli("--once")
    assert code == 0 and [(event["kind"], event["agent"]) for event in events] == [("wake_failed", "a")] and len(daemon.box.alerts) == 1


def test_a_start_process_that_finds_the_agent_running_is_no_failure(daemon, cli):
    cli("--once")
    daemon.scratchpad += entry(1, "a")
    running = subprocess.CompletedProcess([], 1, json.dumps({"output_state": "already_running", "reasons": ["it runs"]}), "")
    daemon.box.answers.insert(0, lambda command: running if START_MODULE in command else None)
    code, events, _ = cli("--once")
    assert code == 0 and "wake_failed" not in [event["kind"] for event in events] and daemon.box.alerts == []


def test_an_alert_that_fails_becomes_a_scratchpad_entry(daemon, cli):
    cli("--once")
    daemon.scratchpad += entry(1, "a")
    failing = (START_MODULE, "nn.agent_systems.named_agents.send_named_agent_alert")
    daemon.box.answers.insert(0, lambda command: subprocess.CompletedProcess(command, 2, "", "failed") if len(command) > 2 and command[2] in failing else None)
    cli("--once")
    assert [sender for sender, _ in daemon.box.posts] == ["named-agent-resume-daemon"]


@pytest.mark.parametrize("option", [["--interval", "0"], ["--interval", "-1"], ["--interval", "nan"], ["--alert-after-errors", "0"]])
def test_an_invalid_value_of_an_option_exits_2(cli, option):
    try:
        code = cli("--once", *option)[0]
    except SystemExit as error:
        code = error.code
    assert code == 2


@pytest.mark.parametrize("arguments", [["--unknown"], ["--interval", "soon"], ["--interval"], ["extra"]])
def test_a_bad_argument_exits_2_with_nothing_on_stdout(daemon, capsys, arguments):
    out = io.StringIO()
    with pytest.raises(SystemExit) as exit_info:
        run_named_agent_resume_daemon_cli(arguments, run=daemon.box.run, out=out, err=io.StringIO())
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out + out.getvalue() == "" and "usage" in printed.err


def test_help_exits_0(daemon):
    with pytest.raises(SystemExit) as exit_info:
        run_named_agent_resume_daemon_cli(["--help"], run=daemon.box.run)
    assert exit_info.value.code == 0


@pytest.mark.parametrize("content", ["{", "[]", "", '{"scratchpad_id": "ANOTHER"}', '{"scratchpad_id": "SCRATCHPAD", "seen_header_counts": []}'])
def test_a_damaged_state_file_is_an_error_and_is_kept(daemon, cli, content):
    daemon.state_file.write_text(content)
    assert_error(cli("--once"))
    assert daemon.state_file.read_text() == content


def test_a_state_file_that_cannot_be_written_is_an_error(daemon, cli):
    daemon.state_file.parent.rmdir()
    daemon.state_file.parent.write_text("a file where the folder should be")
    assert_error(cli("--once"))


def test_a_state_file_that_can_no_longer_be_written_after_the_read_is_an_error(daemon, cli):
    def block_the_state_file(command):
        if "read" in command:
            daemon.state_file.mkdir()

    daemon.box.answers.append(block_the_state_file)
    assert_error(cli("--once"))
    assert daemon.state_file.is_dir()


def test_a_state_file_that_can_no_longer_be_written_ends_a_running_daemon(daemon):
    def block_the_state_file():
        daemon.state_file.unlink()
        daemon.state_file.mkdir()

    daemon.box.at(40, block_the_state_file)
    daemon.post(50, entry(1, "a"))
    with pytest.raises(NamedAgentResumeDaemonError):
        daemon.run(500)
    assert daemon.box.now < 100


def test_a_second_daemon_on_one_state_file_is_an_error(daemon, cli):
    results = []
    daemon.box.at(10, lambda: results.append(cli("--once")))
    daemon.run(20)
    assert_error(results[0])


def test_without_nn_gdocs_it_is_an_error(daemon, cli, monkeypatch):
    monkeypatch.setenv("PATH", str(daemon.box.folder / "empty"))
    assert_error(cli("--once", program=None))


@pytest.mark.parametrize(("returncode", "stdout"), [(1, ""), (0, "{bad"), (0, '{"ok": true}')], ids=["exits 1", "no JSON", "no text"])
def test_a_scratchpad_that_cannot_be_read_ends_the_first_pass(daemon, cli, returncode, stdout):
    daemon.box.answers.append(lambda command: subprocess.CompletedProcess(command, returncode, stdout, "no network") if "read" in command else None)
    assert_error(cli())


def test_the_docs_account_can_be_chosen(daemon, cli):
    cli("--once", "--account", "agy")
    assert {command[2] for command in daemon.box.commands if command[0].endswith("nn-gdocs")} == {"agy"}


def test_ctrl_c_exits_130(daemon, cli):
    def interrupt(command):
        if "read" in command:
            raise KeyboardInterrupt

    daemon.box.answers.append(interrupt)
    assert cli()[0] == 130


@pytest.mark.parametrize("options", [["--once"], ["--once", "--dry-run"]])
def test_without_a_state_file_the_command_writes_nothing(daemon, cli, options):
    before = daemon.box.files_and_contents()
    code, events, _ = cli(*options, state=False)
    assert (code, [event["kind"] for event in events]) == (0, ["seeded"]) and daemon.box.files_and_contents() == before
