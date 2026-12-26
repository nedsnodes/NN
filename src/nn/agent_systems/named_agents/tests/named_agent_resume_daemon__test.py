"""Unit tests for ``nn.agent_systems.named_agents.named_agent_resume_daemon``."""

from __future__ import annotations

import io
import json
import os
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
from nn.agent_systems.named_agents.send_named_agent_alert import build_alert_command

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


def _make_config(agents: list[str]) -> ResumeDaemonConfig:
    return ResumeDaemonConfig(
        scratchpad_id="DOC_SCRATCHPAD",
        nn_gdocs_account="claude",
        agents={name: ManagedAgentSpec(name=name, github_account="mac-claude") for name in agents},
    )


def _in_process_start(paths: NamedAgentStartPaths, run: Any) -> Any:
    """The daemon's starter, run in this process against the test's paths and fake tmux."""

    def start(name: str, github_account: str) -> list[str]:
        return start_named_agent(name, github_account, paths, run=run).tmux_command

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
        if cmd[0] == "git":  # its worktree refresh: git fails, so the worktree stays
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: not a git repository")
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
    alert_after_errors: int = 3,
    alerts: list[tuple[str, str]] | None = None,
    wake_mac: Any | None = None,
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
            state_file=state_file or paths.state_folder / "daemon.json",
            out=out_buf,
            err=err_buf,
            sleep=fake_sleep,
            wall_time=lambda: time_seq[clock_idx[0]],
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
    config = Path("/cfg.json")
    darwin_alerter = make_resume_daemon_alerter(config, run=fake_run, platform="darwin", err=err_buf)
    darwin_alerter("Resume daemon failed", "tmux crashed")
    expected = build_alert_command(
        "named-agent-resume-daemon",
        "Resume daemon failed: tmux crashed",
        config,
        about="",
        detach=Path.home() / ".local/state/nn-agents/named-agent-alerts.log",
    )
    assert calls[0] == expected
    assert calls[1][0] == "osascript" and "tmux crashed" in calls[1]

    calls.clear()
    linux_alerter = make_resume_daemon_alerter(config, run=fake_run, platform="linux", err=err_buf)
    linux_alerter("Resume daemon failed", "tmux crashed")
    assert calls == [expected]


def _mac_config(agents: list[str], mac_agents: tuple[str, ...]) -> ResumeDaemonConfig:
    base = _make_config(agents)
    return ResumeDaemonConfig(scratchpad_id=base.scratchpad_id, nn_gdocs_account=base.nn_gdocs_account, agents=base.agents, mac_agents=mac_agents)


MAC_INIT = "[2026-12-10 17:00 PST — nn-leader → agy] Historical entry.\n"

MAC_STEP = MAC_INIT + "[2026-12-10 17:10 PST — agent_systems_manager → agy, nn-leader, tools_manager] Real entry.\n"


def test_mac_agents_load_from_config(tmp_path: Path) -> None:
    cfg_path = tmp_path / "nn-agents.json"
    base = {"scratchpad_id": "DOC", "agents": {"tools_manager": {"github_account": "nn-claude"}}}
    cfg_path.write_text(json.dumps({**base, "mac_agents": ["agy"]}), encoding="utf-8")
    assert load_named_agent_resume_daemon_config(cfg_path).mac_agents == ("agy",)
    cfg_path.write_text(json.dumps(base), encoding="utf-8")
    assert load_named_agent_resume_daemon_config(cfg_path).mac_agents == ()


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


# --- The promises in section 4 of agent_systems__contract, through the functions that it names.

ACCOUNT = "test-account"
AGENTS = ("a", "b", "c", "d")
EPOCH = 1_800_000_000  # the daemon's clock when the test's clock says 0
OLD = "[2026-12-08 15:00 PST — x → a, b, c, d] here before the daemon\n"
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
        self.failing: set[str] = set()  # the agents that can't be started
        self.starts: list[tuple[float, str]] = []
        self.events: list[dict] = []
        self.alerts: list[tuple[str, str]] = []
        self.state_file = box.folder / "daemon" / "state.json"
        self.state_file.parent.mkdir()
        self.requests = Path(f"{self.state_file}.wake-requests")
        box.write_config(agents={name: {"github_account": ACCOUNT} for name in AGENTS})

    def read(self) -> str:
        self.reads += 1
        if self.down:
            raise NamedAgentResumeDaemonError("no network")
        return self.scratchpad

    def start(self, name, account):
        assert account == ACCOUNT
        if name in self.box.tmux:
            raise NamedAgentAlreadyRunningError(f"{name} is running")
        if name in self.failing:
            raise NamedAgentStartError("tmux failed")
        self.starts.append((self.box.now, name))
        self.box.tmux.add(name)
        return ["tmux", "new-session", "-d", "-s", name]

    def run(self, until, **options):
        """Returns the exit code, or None if the daemon ran until the test stopped it."""

        def stop():
            raise KeyboardInterrupt

        self.box.at(until, stop)
        out = io.StringIO()
        try:
            return run_named_agent_resume_daemon(
                config=load_named_agent_resume_daemon_config(self.box.config), read_scratchpad=self.read, start=self.start, run=self.box.run,
                alert=lambda title, message: self.alerts.append((title, message)), state_file=self.state_file, out=out, err=io.StringIO(),
                sleep=self.box.sleep, wall_time=lambda: EPOCH + self.box.now, **options,
            )  # fmt: skip
        except KeyboardInterrupt:
            return None
        finally:
            self.box.events = [event for event in self.box.events if event[1] is not stop]
            self.events += [json.loads(line) for line in out.getvalue().splitlines()]

    def post(self, moment, text) -> None:
        self.box.at(moment, lambda: setattr(self, "scratchpad", self.scratchpad + text))

    def park(self, moment, name) -> None:
        self.box.at(moment, lambda: self.box.tmux.discard(name))

    def ask(self, moment, name, request="r1", lasts=180, sender="sender_b") -> None:
        """A message's request to start name."""

        def write():
            content = {"name": name, "sender": sender, "expires_at": EPOCH + self.box.now + lasts}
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


@pytest.mark.parametrize("error", [OSError("tmux hiccup"), KeyError("nobody expected this")])
def test_a_daemon_that_ends_right_after_a_start_does_not_start_that_agent_again(daemon, error):
    """tmux breaks for every command after the first start, and the daemon is then restarted."""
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
    daemon.failing.add("a")
    daemon.post(10, entry(1, "a, b"))
    daemon.box.at(50, daemon.failing.clear)
    assert daemon.run(1_000) is None
    assert daemon.names() == ["b"] and len(daemon.alerts) == 1
    assert ("wake_failed", "error", "a") in [told[:3] for told in daemon.told()]


def test_an_agent_that_turns_out_to_run_already_is_no_failure(daemon):
    def start(name, account):
        raise NamedAgentAlreadyRunningError(f"{name} is running")

    daemon.start = start
    daemon.post(10, entry(1, "a"))
    assert daemon.run(200) is None
    assert daemon.alerts == [] and "wake_failed" not in daemon.kinds()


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


# --- once


def test_once_reports_what_it_did_or_that_there_was_nothing(daemon):
    assert daemon.run(100, once=True) == 0
    assert daemon.run(100, once=True) == 0
    daemon.scratchpad += entry(1, "a")
    assert daemon.run(100, once=True) == 0
    assert daemon.kinds() == ["seeded", "idle", "woke"] and daemon.names() == ["a"] and daemon.box.now < 1


def test_seeded_and_idle_are_printed_only_with_once(daemon):
    daemon.run(100)
    daemon.run(200)
    assert daemon.kinds() == []


# --- requests from messages


def test_a_request_starts_its_agent_within_about_a_second_even_in_an_outage(daemon):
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


def test_an_entry_and_a_message_that_wait_for_the_same_closing_agent_start_it_once(daemon):
    daemon.box.tmux.add("a-park")
    daemon.post(10, entry(1, "a"))
    daemon.ask(40, "a")
    daemon.park(100, "a-park")
    daemon.box.at(110, lambda: (daemon.requests / "r1.request.json").unlink(missing_ok=True))  # its sender got through
    daemon.park(115, "a")
    daemon.run(500)
    [(moment, name)] = daemon.starts
    assert name == "a" and 100 <= moment <= 102 and daemon.kinds()[0] == "deferred"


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

    def slow_start(name, account):
        for file in daemon.requests.glob("*.request.json"):
            file.unlink()
        return start(name, account)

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


def test_once_serves_no_requests(daemon):
    daemon.requests.mkdir()
    daemon.ask(0, "a")
    daemon.box.sleep(0)
    daemon.run(50, once=True)
    assert daemon.starts == [] and not (daemon.requests / "daemon.pid").exists() and daemon.reason() is None


# --- the config


BAD_CONFIGS = {
    "no scratchpad_id": {"scratchpad_id": None},
    "empty scratchpad_id": {"scratchpad_id": ""},
    "scratchpad_id not text": {"scratchpad_id": 5},
    "no agents": {"agents": None},
    "agents not an object": {"agents": ["a"]},
    "a bad name": {"agents": {"_a": {"github_account": ACCOUNT}}},
    "an agent that isn't an object": {"agents": {"a": ACCOUNT}},
    "an agent with no account": {"agents": {"a": {}}},
    "a bad account": {"agents": {"a": {"github_account": "../x"}}},
}


@pytest.fixture
def cli(daemon):
    """Runs the command once and returns its exit code, its events and its stderr. Starts go through the process it runs."""
    daemon.processes = []

    def start_process(command):
        if command[1:3] == ["-m", START_MODULE]:
            daemon.processes.append(command[3:])
            daemon.box.tmux.add(command[3])
            return subprocess.CompletedProcess(command, 0, json.dumps({"output_state": "started", "tmux_command": ["tmux"], "warnings": [], "reasons": []}), "")

    daemon.box.answers.append(start_process)
    program = daemon.box.folder / "nn-gdocs"
    program.write_text("")
    program.chmod(0o755)

    def run_cli(*options, program=program):
        out, err = io.StringIO(), io.StringIO()
        daemon.box.docs["SCRATCHPAD"] = daemon.scratchpad
        arguments = ["--config", str(daemon.box.config), "--state-file", str(daemon.state_file)]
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


@pytest.mark.parametrize("failure", [2, FileNotFoundError("python"), subprocess.TimeoutExpired("python", 30)], ids=["exits 2", "can't run", "hangs"])
def test_an_alert_that_fails_does_not_stop_the_daemon(daemon, cli, failure):
    tried = []

    def respond(command):
        if START_MODULE in command:
            return subprocess.CompletedProcess(command, 2, "", "failed")
        if "nn.agent_systems.named_agents.send_named_agent_alert" in command:
            tried.append(command)
            if isinstance(failure, Exception):
                raise failure
            return subprocess.CompletedProcess(command, failure, "", "failed")

    cli("--once")
    daemon.scratchpad += entry(1, "a")
    daemon.box.answers.insert(0, respond)
    code, events, err = cli("--once")
    assert code == 0 and [event["kind"] for event in events] == ["wake_failed"] and len(tried) == 1 and err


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


@pytest.mark.parametrize("content", ["{", "[]", "", '{"scratchpad_id": "SCRATCHPAD", "seen_header_counts": []}'])
def test_a_damaged_state_file_is_an_error_and_is_kept(daemon, cli, content):
    daemon.state_file.write_text(content)
    assert_error(cli("--once"))
    assert daemon.state_file.read_text() == content


def test_a_state_file_of_another_scratchpad_is_an_error_that_names_it_and_is_kept(daemon, cli):
    content = '{"scratchpad_id": "ANOTHER", "seen_header_counts": {}, "pending_wakes": {}}'
    daemon.state_file.write_text(content)
    result = cli("--once")
    assert_error(result)
    assert "ANOTHER" in result[2] and daemon.state_file.read_text() == content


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
