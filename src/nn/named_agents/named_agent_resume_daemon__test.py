"""Unit tests for ``nn.named_agents.named_agent_resume_daemon``."""

from __future__ import annotations

import fcntl
import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from nn.named_agents import named_agent_resume_daemon as mod
from nn.named_agents.named_agent_resume_daemon import (
    ManagedAgentSpec,
    NamedAgentResumeDaemonError,
    ResumeDaemonConfig,
    load_named_agent_resume_daemon_config,
    make_scratchpad_reader,
    parse_scratchpad_addressed_entries,
    resolve_resume_daemon_nn_gdocs_bin,
    run_named_agent_resume_daemon,
    run_named_agent_resume_daemon_cli,
)
from nn.named_agents.named_agent_start import NamedAgentStartPaths


def _make_start_paths(tmp_path: Path, agents: list[str], account: str = "mac-claude") -> NamedAgentStartPaths:
    paths = NamedAgentStartPaths(
        worktrees_folder=tmp_path / "worktrees",
        instructions_folder=tmp_path / "instructions",
        github_token_folder=tmp_path / "tokens",
        claude_json=tmp_path / ".claude.json",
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
    cooldown: float = 300.0,
) -> ResumeDaemonConfig:
    return ResumeDaemonConfig(
        scratchpad_id="DOC_SCRATCHPAD",
        nn_gdocs_account="claude",
        agents={name: ManagedAgentSpec(name=name, github_account="mac-claude", harness="claude") for name in agents},
        max_live_sessions=max_live,
        max_starts_per_hour_per_agent=max_per_agent,
        max_starts_per_hour_total=max_total,
        cooldown_seconds=cooldown,
    )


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
    max_errors: int = 3,
) -> tuple[int, list[dict[str, Any]], str]:
    idx = [0]
    clock_idx = [0]
    time_seq = list(times or [1000.0 + 30.0 * i for i in range(len(texts) + 5)])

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
            paths=paths,
            run=tmux,
            interval=1.0,
            max_errors=max_errors,
            once=once,
            dry_run=dry_run,
            state_file=state_file,
            out=out_buf,
            err=err_buf,
            sleep=fake_sleep,
            wall_time=lambda: time_seq[clock_idx[0]],
        )
    except _Done:
        rc = 0
    events = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
    return rc, events, err_buf.getvalue()


def test_parse_scratchpad_addressed_entries_handles_arrows_prefixes_and_ignores_unaddressed() -> None:
    text = (
        "[2026-12-08 15:00 PST — agy] Unaddressed note should be ignored.\n"
        "Per [2026-12-08 15:01 PST — agy → nn-leader], quoted mid-line header ignored.\n"
        "[2026-12-08 15:02 PST — agy → nn-leader, code-review-manager] Please check.\n"
        "## [2026-12-08 15:03 PST — nn-leader -> docs-manager] Heading-prefixed entry.\n"
        "[+SUGGESTED_INS:[2026-12-08 15:04 PST — claude → agy] Suggested entry.\n"
    )
    entries = parse_scratchpad_addressed_entries(text)
    assert [(e.sender, e.recipients) for e in entries] == [
        ("agy", ("nn-leader", "code-review-manager")),
        ("nn-leader", ("docs-manager",)),
        ("claude", ("agy",)),
    ]


def test_wakes_parked_agent_and_respects_all_interlocks(tmp_path: Path) -> None:
    agents = ["nn-leader", "code-review-manager", "docs-manager"]
    cfg = _make_config(agents)
    paths = _make_start_paths(tmp_path, agents)
    # nn-leader is already running; docs-manager is actively parking (docs-manager-park exists).
    tmux = _FakeTmuxRunner(initial_sessions={"nn-leader", "docs-manager-park"})
    state_file = tmp_path / "state.json"

    init = "[2026-12-08 15:00 PST — agy → code-review-manager] Historical entry before daemon started.\n"
    step1 = (
        init
        + "[2026-12-08 16:00 PST — code-review-manager → code-review-manager] Self-addressed must not wake.\n"
        + "[2026-12-08 16:01 PST — code-review-manager-park → nn-leader] Park alert must not wake.\n"
        + "[2026-12-08 16:02 PST — agy → docs-manager] Arrived while docs-manager-park is running.\n"
        + "[2026-12-08 16:03 PST — agy → nn-leader, code-review-manager] Real wake for parked code-review-manager.\n"
    )
    rc, events, _ = _drive_daemon([init, step1], config=cfg, paths=paths, tmux=tmux, state_file=state_file)
    assert rc == 0
    assert tmux.started_order == ["code-review-manager"]
    kinds = [(e["kind"], e["agent"], e.get("reason")) for e in events]
    assert kinds == [
        ("skipped", "docs-manager", "parking_in_progress"),
        ("woke", "code-review-manager", None),
    ]
    assert state_file.exists()


def test_concurrency_cap_defers_and_wakes_when_slot_frees_and_loop_guards_block(tmp_path: Path) -> None:
    agents = ["agent-a", "agent-b", "agent-c"]
    cfg = _make_config(agents, max_live=2, max_per_agent=2, max_total=3, cooldown=120.0)
    paths = _make_start_paths(tmp_path, agents)
    # agent-a is already live -> only 1 free slot (max_live=2).
    tmux = _FakeTmuxRunner(initial_sessions={"agent-a"})

    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    # Tick 1 (t=1000): addresses BOTH agent-b and agent-c -> wakes agent-b, defers agent-c!
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-b, agent-c] Work for both.\n"
    # Tick 2 (t=1030): agent-a parks -> slot frees -> deferred agent-c wakes automatically!
    # Also agent-b parked early and gets another entry within 120s cooldown -> blocked by cooldown!
    t2 = t1 + "[2026-12-08 16:02 PST — agy → agent-b] Too soon after wake.\n"
    # Tick 3 (t=1200, >120s cooldown): agent-b wakes a 2nd time (hitting max_per_agent=2).
    t3 = t2 + "[2026-12-08 16:05 PST — agy → agent-b] Second wake OK.\n"
    # Tick 4 (t=1400, >120s cooldown): agent-b parks again and gets a 3rd entry within 1 hour -> rate_limited_agent!
    t4 = t3 + "[2026-12-08 16:09 PST — agy → agent-b] Third wake within 1h blocked.\n"

    def step_hook(step: int, fake_tmux: _FakeTmuxRunner) -> None:
        if step == 2:
            fake_tmux.sessions.discard("agent-a")
            fake_tmux.sessions.discard("agent-b")
        elif step == 3:
            fake_tmux.sessions.discard("agent-c")
        elif step == 4:
            fake_tmux.sessions.discard("agent-b")

    rc, events, err = _drive_daemon(
        [t0, t1, t2, t3, t4],
        config=cfg,
        paths=paths,
        tmux=tmux,
        times=[970.0, 1000.0, 1030.0, 1200.0, 1400.0],
        on_step=step_hook,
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
    ]
    assert "cooldown active" in err
    assert "reached 2 starts/hour" in err


def test_global_rate_limit_dry_run_and_wake_failure_reporting(tmp_path: Path) -> None:
    agents = ["agent-a", "agent-b"]
    cfg = _make_config(agents, max_live=3, max_per_agent=5, max_total=1, cooldown=0.0)
    paths = _make_start_paths(tmp_path, agents)
    tmux = _FakeTmuxRunner()

    # Dry-run writes no state file and starts no tmux session.
    state_file = tmp_path / "dry-state.json"
    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    t1 = t0 + "[2026-12-08 16:01 PST — agy → agent-a] Dry wake.\n"
    rc_dry, ev_dry, _ = _drive_daemon([t0, t1], config=cfg, paths=paths, tmux=tmux, state_file=state_file, dry_run=True)
    assert rc_dry == 0
    assert tmux.started_order == []
    assert not state_file.exists()
    assert ev_dry[0]["kind"] == "woke" and ev_dry[0]["dry_run"] is True and ev_dry[0]["changed"] is False
    assert ev_dry[0]["planned_actions"]

    # Live run with max_total=1: agent-a wakes, agent-b hits rate_limited_total.
    t2 = t0 + "[2026-12-08 16:01 PST — agy → agent-a, agent-b] Both.\n"
    rc_live, ev_live, _ = _drive_daemon([t0, t2], config=cfg, paths=paths, tmux=tmux)
    assert rc_live == 0
    assert [(e["kind"], e["agent"], e.get("reason")) for e in ev_live] == [
        ("woke", "agent-a", None),
        ("blocked", "agent-b", "rate_limited_total"),
    ]

    # Start failure (e.g. tmux new-session returns 1) emits wake_failed without crashing the daemon.
    tmux_fail = _FakeTmuxRunner(fail_start_for={"agent-a"})
    rc_fail, ev_fail, err_fail = _drive_daemon([t0, t1], config=cfg, paths=paths, tmux=tmux_fail)
    assert rc_fail == 0
    assert ev_fail[0]["kind"] == "wake_failed" and ev_fail[0]["output_state"] == "error"
    assert "failed to wake agent-a" in err_fail


def test_errors_state_corruption_single_flight_lock_and_persistence_across_restart(tmp_path: Path) -> None:
    agents = ["agent-a"]
    cfg = _make_config(agents)
    paths = _make_start_paths(tmp_path, agents)
    tmux = _FakeTmuxRunner()

    # 1. First read fails -> exit 2 immediately with JSON error + stderr.
    rc_first, ev_first, err_first = _drive_daemon([RuntimeError("auth expired")], config=cfg, paths=paths, tmux=tmux)
    assert rc_first == 2
    assert ev_first[0]["kind"] == "error" and "first read failed" in ev_first[0]["reasons"][0]
    assert err_first.startswith("named_agent_resume_daemon: ")

    # 2. Consecutive read failures hit max_errors -> exit 2.
    rc_err, ev_err, err_err = _drive_daemon(
        ["init\n", RuntimeError("blip 1"), RuntimeError("blip 2")],
        config=cfg,
        paths=paths,
        tmux=tmux,
        max_errors=2,
    )
    assert rc_err == 2
    assert "2 ticks in a row failed" in ev_err[0]["reasons"][0]
    assert "transient error (1/2)" in err_err

    # 3. Corrupt or wrong-scratchpad state file raises NamedAgentResumeDaemonError (exit 2 via CLI).
    bad_state = tmp_path / "bad-state.json"
    bad_state.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="Corrupt state file"):
        _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=bad_state)

    bad_state.write_text(json.dumps({"scratchpad_id": "OTHER_DOC"}), encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="belongs to scratchpad"):
        _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=bad_state)

    bad_state.write_text(json.dumps({"scratchpad_id": "DOC_SCRATCHPAD", "seen_header_counts": []}), encoding="utf-8")
    with pytest.raises(NamedAgentResumeDaemonError, match="seen_header_counts"):
        _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=bad_state)

    # 4. Single-flight lock refuses a second concurrent daemon instance.
    locked_state = tmp_path / "locked.json"
    lock_path = locked_state.with_suffix(".json.lock")
    with lock_path.open("w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(NamedAgentResumeDaemonError, match="already holds"):
                _drive_daemon(["init\n"], config=cfg, paths=paths, tmux=tmux, state_file=locked_state)
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    # 5. Restart persistence: entry arriving while daemon was stopped wakes agent on startup with --once!
    persist_state = tmp_path / "persist.json"
    t0 = "[2026-12-08 15:00 PST — agy] init\n"
    rc1, ev1, _ = _drive_daemon([t0], config=cfg, paths=paths, tmux=tmux, state_file=persist_state)
    assert rc1 == 0 and ev1 == []
    t1 = t0 + "[2026-12-08 16:00 PST — agy → agent-a] Arrived while daemon was restarting.\n"
    rc2, ev2, _ = _drive_daemon([t1], config=cfg, paths=paths, tmux=tmux, state_file=persist_state, once=True)
    assert rc2 == 0 and len(ev2) == 1 and ev2[0]["kind"] == "woke" and ev2[0]["agent"] == "agent-a"


def test_config_validation_reader_errors_and_cli_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude", "harness": "unknown"}}}, "harness"),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude"}}, "resume_daemon": {"typo": 1}}, "unknown keys"),
        ({"scratchpad_id": "DOC", "agents": {"a": {"github_account": "mac-claude"}}, "resume_daemon": {"max_live_sessions": 0}}, "max_live_sessions"),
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
    assert err_ok.getvalue() == ""

    # Bad --interval / --max-errors and missing tmux binary exit 2 cleanly.
    for extra in (["--interval", "0"], ["--max-errors", "0"]):
        o_bad, e_bad = io.StringIO(), io.StringIO()
        rc_arg = run_named_agent_resume_daemon_cli(
            ["--config", str(cfg_path), "--nn-gdocs-bin", "/fake/nn-gdocs", "--no-state-file", *extra],
            run=lambda *_a, **_kw: subprocess.CompletedProcess([], 0, json.dumps({"text": ""}), ""),
            out=o_bad,
            err=e_bad,
        )
        assert rc_arg == 2
        assert json.loads(o_bad.getvalue())["output_state"] == "error"
        assert e_bad.getvalue().startswith("named_agent_resume_daemon: ")

    # Missing tmux binary surfaces actionable NamedAgentResumeDaemonError when checking sessions.
    def _no_tmux(*_a: Any, **_kw: Any) -> Any:
        raise FileNotFoundError("tmux")

    with pytest.raises(NamedAgentResumeDaemonError, match="tmux is not on PATH"):
        mod._tmux_session_exists("agent-a", run=_no_tmux)
