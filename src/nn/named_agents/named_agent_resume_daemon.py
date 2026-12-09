"""Machine-local resume daemon that wakes parked named NN agents when scratchpad work arrives.

One plain-code process per machine. Reads the shared machine config
``~/.config/nn-agents/nn-agents.json`` (``scratchpad_id``, ``agents`` map of
agent name to GitHub account/harness, and optional ``resume_daemon`` caps),
polls the scratchpad via ``nn-gdocs``, and whenever a new addressed dated entry
(``[YYYY-MM-DD HH:MM TZ — SENDER → RECIPIENTS]``) names a configured agent whose
tmux session is absent, starts it sequentially via ``named_agent_start``.

Interlocks with ``named_agent_park``:
  - Skips any agent whose ``NAME-park`` helper tmux session currently exists
    (``named_agent_park`` already re-checks the scratchpad after shutdown).
  - Never wakes any agent on entries sent by ``*-park`` (park/hand-off alerts)
    or sent by that agent itself.

Safety guards:
  - Serializes starts one at a time.
  - Enforces ``max_live_sessions`` (defers wakes until a live session parks),
    ``max_starts_per_hour_per_agent``, ``max_starts_per_hour_total``, and
    ``cooldown_seconds`` (wake/park loop guard).
  - Persists seen entry headers, pending wakes, and wake timestamps atomically
    in a local state file (fails loudly with exit 2 if corrupt or mismatched).
  - Supports ``--dry-run`` (writes nothing, starts nothing) and ``--once``.

Run via:
    uv run --project ~/NN python -m nn.named_agents.named_agent_resume_daemon
"""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from nn.named_agents.named_agent_start import (
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    NamedAgentStartPaths,
    check_named_agent_start_argument,
    start_named_agent,
)

NAMED_AGENT_RESUME_DAEMON_TOOL_NAME = "named_agent_resume_daemon"
NAMED_AGENT_RESUME_DAEMON_MODULE = "nn.named_agents.named_agent_resume_daemon"
DEFAULT_NN_AGENTS_CONFIG_PATH = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
DEFAULT_RESUME_DAEMON_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "named-agent-resume-daemon-state.json"

DEFAULT_POLL_INTERVAL_S = 30.0
DEFAULT_MAX_ERRORS = 10
DEFAULT_MAX_LIVE_SESSIONS = 3
DEFAULT_MAX_STARTS_PER_HOUR_PER_AGENT = 4
DEFAULT_MAX_STARTS_PER_HOUR_TOTAL = 12
DEFAULT_COOLDOWN_SECONDS = 300.0
_ONE_HOUR_S = 3600.0
_SUBPROCESS_TIMEOUT_S = 60.0
_SUPPORTED_HARNESSES = frozenset({"claude"})
_ALLOWED_RESUME_DAEMON_KEYS = frozenset(
    {
        "max_live_sessions",
        "max_starts_per_hour_per_agent",
        "max_starts_per_hour_total",
        "cooldown_seconds",
    }
)
_ALLOWED_AGENT_SPEC_KEYS = frozenset({"github_account", "harness"})

# Matches nn-gdocs coordination_doc_entries_watch.py dated entry headers verbatim.
_SCRATCHPAD_HEADER_RE = re.compile(
    r"^(?:#+\s*)?(?:\[\+SUGGESTED_INS:)?\[?(?P<header>\[\d{4}-\d{2}-\d{2}(?: \d{1,2}:\d{2})?(?: [A-Za-z]{2,5})? [—–-] "
    r"(?P<participants>[^\]\n]+?)\])"
)
_RECIPIENT_ARROW_RE = re.compile(r"\s*(?:→|->)\s*")

ResumeDaemonCommandRunner = Callable[..., subprocess.CompletedProcess]
ScratchpadTextReader = Callable[[], str]


class NamedAgentResumeDaemonError(Exception):
    """Configuration, state-file, or runtime error in the resume daemon (exit 2)."""


@dataclass(frozen=True)
class ManagedAgentSpec:
    name: str
    github_account: str
    harness: str = "claude"


@dataclass(frozen=True)
class ResumeDaemonConfig:
    scratchpad_id: str
    nn_gdocs_account: str
    agents: dict[str, ManagedAgentSpec]
    max_live_sessions: int = DEFAULT_MAX_LIVE_SESSIONS
    max_starts_per_hour_per_agent: int = DEFAULT_MAX_STARTS_PER_HOUR_PER_AGENT
    max_starts_per_hour_total: int = DEFAULT_MAX_STARTS_PER_HOUR_TOTAL
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS


@dataclass(frozen=True)
class ScratchpadAddressedEntry:
    header: str
    sender: str
    recipients: tuple[str, ...]


@dataclass
class _ResumeDaemonState:
    seen_header_counts: Counter[str] = field(default_factory=Counter)
    wake_timestamps: dict[str, list[float]] = field(default_factory=dict)
    global_wake_timestamps: list[float] = field(default_factory=list)
    pending_wakes: dict[str, str] = field(default_factory=dict)


def _one_line(message: object) -> str:
    return " ".join(str(message).split())


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_resume_daemon_nn_gdocs_bin(explicit: str | None = None) -> str:
    """Resolve the nn-gdocs executable without hardcoding machine-specific paths."""
    default_venv_bin = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    chosen = explicit or os.environ.get("NN_GDOCS_BIN") or (str(default_venv_bin) if default_venv_bin.is_file() else None) or shutil.which("nn-gdocs")
    if not chosen:
        raise NamedAgentResumeDaemonError("Could not find nn-gdocs executable; pass --nn-gdocs-bin PATH or set NN_GDOCS_BIN.")
    return chosen


def load_named_agent_resume_daemon_config(
    path: Path,
    *,
    account_override: str | None = None,
) -> ResumeDaemonConfig:
    """Load and validate ``~/.config/nn-agents/nn-agents.json`` (fails closed on invalid fields)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise NamedAgentResumeDaemonError(f"Cannot read config file {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise NamedAgentResumeDaemonError(f"Config file {path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise NamedAgentResumeDaemonError(f"Config file {path} must be a JSON object.")

    scratchpad_id = raw.get("scratchpad_id")
    if not isinstance(scratchpad_id, str) or not scratchpad_id.strip():
        raise NamedAgentResumeDaemonError(f"Config file {path} must contain a non-empty string 'scratchpad_id'.")
    scratchpad_id = scratchpad_id.strip()

    raw_account = account_override if account_override is not None else raw.get("nn_gdocs_account", "claude")
    if not isinstance(raw_account, str) or not raw_account.strip():
        raise NamedAgentResumeDaemonError(f"Config file {path}: 'nn_gdocs_account' must be a non-empty string.")
    nn_gdocs_account = raw_account.strip()

    raw_agents = raw.get("agents")
    if not isinstance(raw_agents, dict) or not raw_agents:
        raise NamedAgentResumeDaemonError(f"Config file {path} must define a non-empty 'agents' object mapping agent_name -> {{github_account, harness}}.")
    agents: dict[str, ManagedAgentSpec] = {}
    seen_lower: dict[str, str] = {}
    for raw_name, raw_spec in raw_agents.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise NamedAgentResumeDaemonError(f"Config file {path}: agent names must be non-empty strings.")
        try:
            name = check_named_agent_start_argument(raw_name.strip())
        except ValueError as exc:
            raise NamedAgentResumeDaemonError(f"Config file {path}: invalid agent name {raw_name!r}: {exc}") from exc
        if name.lower().endswith("-park"):
            raise NamedAgentResumeDaemonError(f"Config file {path}: agent name {name!r} cannot end with '-park' (reserved for named_agent_park helpers).")
        if name.lower() in seen_lower:
            raise NamedAgentResumeDaemonError(f"Config file {path}: duplicate agent name ignoring case: {name!r} and {seen_lower[name.lower()]!r}.")
        seen_lower[name.lower()] = name
        if not isinstance(raw_spec, dict):
            raise NamedAgentResumeDaemonError(f"Config file {path}: agents[{name!r}] must be a JSON object.")
        unknown_agent_keys = sorted(set(raw_spec) - _ALLOWED_AGENT_SPEC_KEYS)
        if unknown_agent_keys:
            raise NamedAgentResumeDaemonError(f"Config file {path}: agents[{name!r}] has unknown keys {unknown_agent_keys}.")
        gh_acct = raw_spec.get("github_account")
        if not isinstance(gh_acct, str) or not gh_acct.strip():
            raise NamedAgentResumeDaemonError(f"Config file {path}: agents[{name!r}].github_account must be a non-empty string.")
        try:
            gh_acct = check_named_agent_start_argument(gh_acct.strip())
        except ValueError as exc:
            raise NamedAgentResumeDaemonError(f"Config file {path}: invalid github_account for {name!r}: {exc}") from exc
        harness = raw_spec.get("harness", "claude")
        if not isinstance(harness, str) or harness not in _SUPPORTED_HARNESSES:
            raise NamedAgentResumeDaemonError(f"Config file {path}: agents[{name!r}].harness must be one of {sorted(_SUPPORTED_HARNESSES)}, got {harness!r}.")
        agents[name] = ManagedAgentSpec(name=name, github_account=gh_acct, harness=harness)

    limits = raw.get("resume_daemon")
    if limits is None:
        limits = {}
    if not isinstance(limits, dict):
        raise NamedAgentResumeDaemonError(f"Config file {path}: 'resume_daemon' must be a JSON object.")
    unknown_limit_keys = sorted(set(limits) - _ALLOWED_RESUME_DAEMON_KEYS)
    if unknown_limit_keys:
        raise NamedAgentResumeDaemonError(f"Config file {path}: 'resume_daemon' has unknown keys {unknown_limit_keys}.")

    def _pos_int(key: str, default: int) -> int:
        val = limits.get(key, default)
        if isinstance(val, bool) or not isinstance(val, int) or val < 1:
            raise NamedAgentResumeDaemonError(f"Config file {path}: resume_daemon.{key} must be an integer >= 1.")
        return val

    max_live = _pos_int("max_live_sessions", DEFAULT_MAX_LIVE_SESSIONS)
    max_per_agent = _pos_int("max_starts_per_hour_per_agent", DEFAULT_MAX_STARTS_PER_HOUR_PER_AGENT)
    max_total = _pos_int("max_starts_per_hour_total", DEFAULT_MAX_STARTS_PER_HOUR_TOTAL)

    raw_cooldown = limits.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS)
    if isinstance(raw_cooldown, bool) or not isinstance(raw_cooldown, (int, float)) or not math.isfinite(raw_cooldown) or raw_cooldown < 0:
        raise NamedAgentResumeDaemonError(f"Config file {path}: resume_daemon.cooldown_seconds must be a finite number >= 0.")

    return ResumeDaemonConfig(
        scratchpad_id=scratchpad_id,
        nn_gdocs_account=nn_gdocs_account,
        agents=agents,
        max_live_sessions=max_live,
        max_starts_per_hour_per_agent=max_per_agent,
        max_starts_per_hour_total=max_total,
        cooldown_seconds=float(raw_cooldown),
    )


def parse_scratchpad_addressed_entries(text: str) -> list[ScratchpadAddressedEntry]:
    """Extract all dated addressed entries from scratchpad text, in document order."""
    entries: list[ScratchpadAddressedEntry] = []
    for line in text.splitlines():
        stripped = line.strip()
        match = _SCRATCHPAD_HEADER_RE.match(stripped)
        if match is None:
            continue
        participants = match.group("participants").strip()
        parts = _RECIPIENT_ARROW_RE.split(participants, maxsplit=1)
        if len(parts) < 2:
            continue
        sender = parts[0].strip()
        recipients = tuple(name.strip() for name in parts[1].split(",") if name.strip())
        if sender and recipients:
            entries.append(ScratchpadAddressedEntry(header=match.group("header"), sender=sender, recipients=recipients))
    return entries


def make_scratchpad_reader(
    nn_gdocs_bin: str,
    account: str,
    scratchpad_id: str,
    *,
    run: ResumeDaemonCommandRunner = subprocess.run,
) -> ScratchpadTextReader:
    """Create a callable that reads scratchpad text via a fresh ``nn-gdocs read`` subprocess."""

    def _read() -> str:
        cmd = [nn_gdocs_bin, "--account", account, "read", scratchpad_id]
        try:
            proc = run(cmd, capture_output=True, text=True, check=False, timeout=_SUBPROCESS_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise NamedAgentResumeDaemonError(f"Failed to run nn-gdocs read: {exc}") from exc
        if proc.returncode != 0:
            err = _one_line(proc.stderr or proc.stdout or f"exit {proc.returncode}")
            raise NamedAgentResumeDaemonError(f"nn-gdocs read exited {proc.returncode}: {err[:300]}")
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise NamedAgentResumeDaemonError(f"nn-gdocs read returned invalid JSON: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
            raise NamedAgentResumeDaemonError("nn-gdocs read JSON response missing string 'text'.")
        return payload["text"]

    return _read


def _tmux_session_exists(session_name: str, *, run: ResumeDaemonCommandRunner) -> bool:
    try:
        proc = run(["tmux", "has-session", "-t", f"={session_name}"], capture_output=True, text=True, check=False, timeout=15)
    except FileNotFoundError as exc:
        raise NamedAgentResumeDaemonError("tmux is not on PATH; install tmux (brew install tmux) and retry.") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NamedAgentResumeDaemonError(f"tmux has-session failed for {session_name!r}: {exc}") from exc
    return proc.returncode == 0


def _write_json_atomically(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", delete=False, encoding="utf-8") as tf:
            tmp_path = tf.name
            tf.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _load_resume_daemon_state(state_file: Path, scratchpad_id: str) -> _ResumeDaemonState | None:
    if not state_file.exists():
        return None
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise NamedAgentResumeDaemonError(f"Cannot read state file {state_file}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file} (invalid JSON): {exc}") from exc
    if not isinstance(raw, dict):
        raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: root must be a JSON object.")
    if raw.get("scratchpad_id") != scratchpad_id:
        raise NamedAgentResumeDaemonError(f"State file {state_file} belongs to scratchpad {raw.get('scratchpad_id')!r}, not {scratchpad_id!r}.")

    raw_counts = raw.get("seen_header_counts", {})
    if not isinstance(raw_counts, dict) or not all(
        isinstance(k, str) and not isinstance(v, bool) and isinstance(v, int) and v >= 0 for k, v in raw_counts.items()
    ):
        raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: seen_header_counts must map string -> non-negative int.")

    raw_wakes = raw.get("wake_timestamps", {})
    if not isinstance(raw_wakes, dict):
        raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: wake_timestamps must be a JSON object.")
    wake_timestamps: dict[str, list[float]] = {}
    for agent_name, ts_list in raw_wakes.items():
        if not isinstance(agent_name, str) or not isinstance(ts_list, list):
            raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: wake_timestamps[{agent_name!r}] must be a list of numbers.")
        parsed_ts: list[float] = []
        for ts in ts_list:
            if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
                raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: invalid timestamp in wake_timestamps[{agent_name!r}].")
            parsed_ts.append(float(ts))
        wake_timestamps[agent_name] = parsed_ts

    raw_global = raw.get("global_wake_timestamps", [])
    if not isinstance(raw_global, list):
        raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: global_wake_timestamps must be a list of numbers.")
    global_wake_timestamps: list[float] = []
    for ts in raw_global:
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
            raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: invalid timestamp in global_wake_timestamps.")
        global_wake_timestamps.append(float(ts))

    raw_pending = raw.get("pending_wakes", {})
    if not isinstance(raw_pending, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw_pending.items()):
        raise NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: pending_wakes must map string -> string.")

    return _ResumeDaemonState(
        seen_header_counts=Counter(raw_counts),
        wake_timestamps=wake_timestamps,
        global_wake_timestamps=global_wake_timestamps,
        pending_wakes=dict(raw_pending),
    )


def _save_resume_daemon_state(state_file: Path | None, scratchpad_id: str, state: _ResumeDaemonState) -> None:
    if state_file is None:
        return
    payload = {
        "version": 1,
        "scratchpad_id": scratchpad_id,
        "seen_header_counts": dict(state.seen_header_counts),
        "wake_timestamps": state.wake_timestamps,
        "global_wake_timestamps": state.global_wake_timestamps,
        "pending_wakes": state.pending_wakes,
    }
    _write_json_atomically(state_file, payload)


def _prune_old_timestamps(timestamps: list[float], now_ts: float) -> list[float]:
    cutoff = now_ts - _ONE_HOUR_S
    return [ts for ts in timestamps if ts > cutoff]


def _extract_new_entries(entries: list[ScratchpadAddressedEntry], seen_counts: Counter[str]) -> list[ScratchpadAddressedEntry]:
    """Return entries whose occurrence count exceeds ``seen_counts`` (preserving document order)."""
    running: Counter[str] = Counter()
    fresh: list[ScratchpadAddressedEntry] = []
    for entry in entries:
        running[entry.header] += 1
        if running[entry.header] > seen_counts[entry.header]:
            fresh.append(entry)
    return fresh


def _collect_wake_candidates(
    entries: list[ScratchpadAddressedEntry],
    managed_by_lower: dict[str, ManagedAgentSpec],
) -> dict[str, str]:
    """Return ``{agent_name: latest_trigger_header}`` for eligible managed recipients."""
    candidates: dict[str, str] = {}
    for entry in entries:
        sender_low = entry.sender.lower()
        # Interlock #3: park / hand-off alerts come from NAME-park; never wake on those.
        if sender_low.endswith("-park"):
            continue
        for raw_recipient in entry.recipients:
            rec_low = raw_recipient.lower()
            if rec_low == sender_low:
                continue
            spec = managed_by_lower.get(rec_low)
            if spec is not None:
                candidates[spec.name] = entry.header
    return candidates


def run_named_agent_resume_daemon(
    *,
    config: ResumeDaemonConfig,
    read_scratchpad: ScratchpadTextReader,
    paths: NamedAgentStartPaths | None = None,
    run: ResumeDaemonCommandRunner = subprocess.run,
    python: str = sys.executable,
    interval: float = DEFAULT_POLL_INTERVAL_S,
    max_errors: int = DEFAULT_MAX_ERRORS,
    once: bool = False,
    dry_run: bool = False,
    state_file: Path | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    sleep: Callable[[float], None] = time.sleep,
    wall_time: Callable[[], float] = time.time,
) -> int:
    """Poll the scratchpad and wake parked managed agents sequentially under safety caps.

    Emits one compact JSON line per wake/skip/block/error event to ``out`` (silent when quiet)
    and ``named_agent_resume_daemon: ...`` diagnostic lines to ``err``.
    """
    if not math.isfinite(interval) or interval <= 0:
        raise NamedAgentResumeDaemonError("--interval must be a finite number > 0.")
    if max_errors < 1:
        raise NamedAgentResumeDaemonError("--max-errors must be >= 1.")

    start_paths = paths or NamedAgentStartPaths()
    managed_by_lower = {name.lower(): spec for name, spec in config.agents.items()}

    def _emit(event: dict[str, Any]) -> None:
        print(json.dumps(event, ensure_ascii=False), file=out, flush=True)

    def _log_err(msg: str) -> None:
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: {_one_line(msg)}", file=err, flush=True)

    # Load persisted state (fail loudly with exit 2 on corrupt or mismatched state file).
    state = _load_resume_daemon_state(state_file, config.scratchpad_id) if state_file is not None else None

    # Acquire a non-blocking single-flight lock beside state_file (skipped in dry-run).
    lock_fh = None
    if state_file is not None and not dry_run:
        lock_path = state_file.with_suffix(state_file.suffix + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_fh = lock_path.open("w", encoding="utf-8")
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            lock_fh.close()
            raise NamedAgentResumeDaemonError(f"Another {NAMED_AGENT_RESUME_DAEMON_TOOL_NAME} instance already holds {lock_path}.") from exc

    reported_deferred: set[tuple[str, str, str]] = set()

    try:
        # Initial baseline read: fail immediately on startup error so a broken setup never looks quiet.
        try:
            init_text = read_scratchpad()
        except (NamedAgentResumeDaemonError, OSError, RuntimeError, ValueError) as exc:
            msg = f"first read failed: {_one_line(exc)}"
            _log_err(msg)
            _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
            return 2

        init_entries = parse_scratchpad_addressed_entries(init_text)
        startup_candidates: dict[str, str] = {}
        if state is None:
            # First run without a state file: seed current headers so historical entries never wake agents.
            state = _ResumeDaemonState(seen_header_counts=Counter(e.header for e in init_entries))
            if not dry_run:
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
        else:
            fresh_on_startup = _extract_new_entries(init_entries, state.seen_header_counts)
            startup_candidates = _collect_wake_candidates(fresh_on_startup, managed_by_lower)
            state.seen_header_counts = Counter(e.header for e in init_entries)
            state.pending_wakes.update(startup_candidates)

        def _process_pending_wakes(now_ts: float) -> bool:
            emitted_any = False
            if not state.pending_wakes:
                return False

            # Count currently live managed sessions once, then increment as we start agents sequentially.
            live_sessions: set[str] = set()
            for agent_name in sorted(config.agents):
                if _tmux_session_exists(agent_name, run=run):
                    live_sessions.add(agent_name)

            state.global_wake_timestamps = _prune_old_timestamps(state.global_wake_timestamps, now_ts)

            for agent_name in list(state.pending_wakes):
                trigger_header = state.pending_wakes[agent_name]
                spec = config.agents.get(agent_name)
                if spec is None:
                    state.pending_wakes.pop(agent_name, None)
                    continue

                if agent_name in live_sessions:
                    state.pending_wakes.pop(agent_name, None)
                    continue

                # Interlock #2: skip while NAME-park helper session exists (it closes the park race itself).
                if _tmux_session_exists(f"{agent_name}-park", run=run):
                    state.pending_wakes.pop(agent_name, None)
                    _emit(
                        {
                            "kind": "skipped",
                            "output_state": "ok",
                            "agent": agent_name,
                            "reason": "parking_in_progress",
                            "trigger_header": trigger_header,
                            "dry_run": dry_run,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_any = True
                    continue

                # Check wake/park loop cooldown guard.
                agent_ts = _prune_old_timestamps(state.wake_timestamps.get(agent_name, []), now_ts)
                state.wake_timestamps[agent_name] = agent_ts
                if agent_ts and (now_ts - agent_ts[-1]) < config.cooldown_seconds:
                    remaining = round(config.cooldown_seconds - (now_ts - agent_ts[-1]), 1)
                    state.pending_wakes.pop(agent_name, None)
                    _log_err(f"blocked wake for {agent_name}: cooldown active ({remaining}s remaining)")
                    _emit(
                        {
                            "kind": "blocked",
                            "output_state": "refused",
                            "agent": agent_name,
                            "reason": "cooldown",
                            "cooldown_remaining_s": remaining,
                            "trigger_header": trigger_header,
                            "dry_run": dry_run,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_any = True
                    continue

                # Check per-agent starts-per-hour cap.
                if len(agent_ts) >= config.max_starts_per_hour_per_agent:
                    state.pending_wakes.pop(agent_name, None)
                    _log_err(f"blocked wake for {agent_name}: reached {config.max_starts_per_hour_per_agent} starts/hour")
                    _emit(
                        {
                            "kind": "blocked",
                            "output_state": "refused",
                            "agent": agent_name,
                            "reason": "rate_limited_agent",
                            "starts_in_last_hour": len(agent_ts),
                            "limit": config.max_starts_per_hour_per_agent,
                            "trigger_header": trigger_header,
                            "dry_run": dry_run,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_any = True
                    continue

                # Check global starts-per-hour cap.
                if len(state.global_wake_timestamps) >= config.max_starts_per_hour_total:
                    state.pending_wakes.pop(agent_name, None)
                    _log_err(f"blocked wake for {agent_name}: reached global limit {config.max_starts_per_hour_total} starts/hour")
                    _emit(
                        {
                            "kind": "blocked",
                            "output_state": "refused",
                            "agent": agent_name,
                            "reason": "rate_limited_total",
                            "starts_in_last_hour": len(state.global_wake_timestamps),
                            "limit": config.max_starts_per_hour_total,
                            "trigger_header": trigger_header,
                            "dry_run": dry_run,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_any = True
                    continue

                # Check live-session concurrency cap (keep pending so it wakes once a slot frees!).
                if len(live_sessions) >= config.max_live_sessions:
                    defer_key = (agent_name, trigger_header, "max_live_sessions")
                    if defer_key not in reported_deferred:
                        reported_deferred.add(defer_key)
                        _emit(
                            {
                                "kind": "deferred",
                                "output_state": "ok",
                                "agent": agent_name,
                                "reason": "max_live_sessions",
                                "live_sessions": sorted(live_sessions),
                                "limit": config.max_live_sessions,
                                "trigger_header": trigger_header,
                                "dry_run": dry_run,
                                "timestamp_utc": _utc_now_iso(),
                            }
                        )
                        emitted_any = True
                    continue

                # Start sequentially via named_agent_start (reusing all its validation and tmux launch).
                try:
                    start_res = start_named_agent(
                        spec.name,
                        spec.github_account,
                        start_paths,
                        run=run,
                        python=python,
                        dry_run=dry_run,
                    )
                except NamedAgentAlreadyRunningError:
                    state.pending_wakes.pop(agent_name, None)
                    live_sessions.add(agent_name)
                    continue
                except NamedAgentStartError as exc:
                    state.pending_wakes.pop(agent_name, None)
                    err_msg = _one_line(exc)
                    _log_err(f"failed to wake {agent_name}: {err_msg}")
                    _emit(
                        {
                            "kind": "wake_failed",
                            "output_state": "error",
                            "agent": agent_name,
                            "github_account": spec.github_account,
                            "trigger_header": trigger_header,
                            "reasons": [err_msg],
                            "dry_run": dry_run,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    emitted_any = True
                    continue

                state.pending_wakes.pop(agent_name, None)
                reported_deferred.difference_update({k for k in reported_deferred if k[0] == agent_name})
                live_sessions.add(agent_name)
                if not dry_run:
                    state.wake_timestamps.setdefault(agent_name, []).append(now_ts)
                    state.global_wake_timestamps.append(now_ts)
                _emit(
                    {
                        "kind": "woke",
                        "output_state": "ok",
                        "agent": agent_name,
                        "github_account": spec.github_account,
                        "trigger_header": trigger_header,
                        "dry_run": dry_run,
                        "changed": not dry_run,
                        "planned_actions": [f"start tmux session {agent_name} via named_agent_start"] if dry_run else [],
                        "tmux_command": start_res.tmux_command,
                        "timestamp_utc": _utc_now_iso(),
                    }
                )
                emitted_any = True

            return emitted_any

        # Process any pending wakes discovered from persisted state on startup.
        emitted_startup = False
        if state.pending_wakes:
            try:
                emitted_startup = _process_pending_wakes(wall_time())
            except NamedAgentResumeDaemonError as exc:
                msg = _one_line(exc)
                _log_err(msg)
                _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
                return 2
            if not dry_run:
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
        if once and (emitted_startup or dry_run):
            return 0

        consecutive_errors = 0
        while True:
            sleep(interval)
            now_ts = wall_time()
            try:
                text = read_scratchpad()
                entries = parse_scratchpad_addressed_entries(text)
                fresh = _extract_new_entries(entries, state.seen_header_counts)
                new_candidates = _collect_wake_candidates(fresh, managed_by_lower)
                state.seen_header_counts = Counter(e.header for e in entries)
                state.pending_wakes.update(new_candidates)
                emitted_this_tick = _process_pending_wakes(now_ts)
            except (NamedAgentResumeDaemonError, OSError, RuntimeError, ValueError) as exc:
                consecutive_errors += 1
                err_text = _one_line(exc)
                if consecutive_errors >= max_errors:
                    msg = f"{consecutive_errors} ticks in a row failed; stopping. Last error: {err_text}"
                    _log_err(msg)
                    _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
                    return 2
                _log_err(f"transient error ({consecutive_errors}/{max_errors}): {err_text}")
                continue

            consecutive_errors = 0
            if not dry_run and (fresh or emitted_this_tick):
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)

            if once and (emitted_this_tick or dry_run):
                return 0
    finally:
        if lock_fh is not None:
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            lock_fh.close()


def build_named_agent_resume_daemon_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=NAMED_AGENT_RESUME_DAEMON_TOOL_NAME,
        description=(
            "Watch the NN scratchpad and wake parked named agents on this machine via named_agent_start "
            "under concurrency, cooldown, and starts-per-hour caps. Exit 0 on clean --once/--dry-run, "
            "2 on config/state/runtime errors, 130 on Ctrl-C."
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_NN_AGENTS_CONFIG_PATH,
        help=f"Shared machine-local nn-agents config JSON (default: {DEFAULT_NN_AGENTS_CONFIG_PATH}).",
    )
    parser.add_argument("--account", help="Override nn-gdocs account from config (default: config nn_gdocs_account or 'claude').")
    parser.add_argument("--nn-gdocs-bin", help="Explicit path to nn-gdocs executable.")
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_RESUME_DAEMON_STATE_PATH,
        help=f"JSON state file persisting seen headers and wake history (default: {DEFAULT_RESUME_DAEMON_STATE_PATH}).",
    )
    parser.add_argument("--no-state-file", action="store_true", help="Disable state-file persistence.")
    parser.add_argument("--interval", type=float, default=DEFAULT_POLL_INTERVAL_S, help=f"Seconds between polls (default: {DEFAULT_POLL_INTERVAL_S}).")
    parser.add_argument(
        "--max-errors", type=int, default=DEFAULT_MAX_ERRORS, help=f"Stop after this many consecutive failed ticks (default: {DEFAULT_MAX_ERRORS})."
    )
    parser.add_argument("--once", action="store_true", help="Exit 0 after the first tick that emits event(s) (or immediately with --dry-run).")
    parser.add_argument("--dry-run", action="store_true", help="Check inputs and report planned wakes without starting tmux sessions or writing state.")
    return parser


def run_named_agent_resume_daemon_cli(
    argv: Sequence[str] | None = None,
    *,
    run: ResumeDaemonCommandRunner = subprocess.run,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    parser = build_named_agent_resume_daemon_parser()
    args = parser.parse_args(argv)
    try:
        config = load_named_agent_resume_daemon_config(args.config, account_override=args.account)
        nn_gdocs_bin = resolve_resume_daemon_nn_gdocs_bin(args.nn_gdocs_bin)
        reader = make_scratchpad_reader(nn_gdocs_bin, config.nn_gdocs_account, config.scratchpad_id, run=run)
        effective_state_file = None if args.no_state_file else args.state_file
        return run_named_agent_resume_daemon(
            config=config,
            read_scratchpad=reader,
            run=run,
            interval=args.interval,
            max_errors=args.max_errors,
            once=args.once,
            dry_run=args.dry_run,
            state_file=effective_state_file,
            out=out,
            err=err,
        )
    except KeyboardInterrupt:
        return 130
    except NamedAgentResumeDaemonError as exc:
        msg = _one_line(exc)
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: {msg}", file=err, flush=True)
        print(json.dumps({"kind": "error", "output_state": "error", "reasons": [msg]}, ensure_ascii=False), file=out, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(run_named_agent_resume_daemon_cli())
