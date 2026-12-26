"""Machine-local resume daemon that wakes parked named NN agents when scratchpad work arrives.

One plain-code process per machine. Reads the shared machine config
``~/.config/nn-agents/nn-agents.json`` (``scratchpad_id``, ``agents`` map of
agent name to GitHub account/harness, and optional ``resume_daemon`` caps),
polls the scratchpad via ``nn-gdocs``, and whenever a new addressed dated entry
(``[YYYY-MM-DD HH:MM TZ — SENDER → RECIPIENTS]``) names a configured agent whose
tmux session is absent, starts it sequentially by running ``named_agent_start`` as its own process
(so each wake uses the code on disk now, not the code the daemon started with).

Mac agents: names listed in the config's top-level ``mac_agents`` (only agy: open_nn_leader_on_mac opens nn-leader)
run on the user's Mac, not in tmux here. An entry naming one runs
``python -m nn.identity_and_security.mac_requests.mac_agent_wake NAME`` in a fresh process, which asks
the Mac's ssh forced command to rewrite that agent's wake file. A wake costs no
session, so Mac agents skip the start caps; a Mac that can't be reached keeps the
wake pending and retries after ``MAC_AGENT_WAKE_RETRY_S``, alerting once per outage
(one Mac, so one alert however many of its agents wait). Only a refusal that
mac_agent_wake reports in its JSON drops a wake.

Messages: an agent's SendMessage to a parked agent waits in named_agent_message_wake_hook, which asks for the start
with a request file. The daemon looks for those about every ``WAKE_REQUESTS_INTERVAL_S`` between polls, whether or not
the scratchpad can be read, and starts the agent under the same park interlock and caps, except the cooldown. When a
cap or an error stops the start, it says so in a reply file and keeps nothing pending: the sender decides whether to
send again. ``--once`` serves no requests.

Interlocks with ``named_agent_park``:
  - Keeps any pending wake queued while ``NAME-park`` exists; on a later tick
    after ``NAME-park`` exits, pops it if ``NAME`` is live or starts ``NAME``
    if not (closing the late-entry race without double-starting).
  - Never wakes any agent on entries sent by ``*-park`` (park/hand-off alerts),
    sent by ``named-agent-resume-daemon`` itself (alert entries), or sent by
    that agent itself.

Safety guards:
  - Serializes starts one at a time.
  - Enforces ``max_live_sessions``, ``cooldown_seconds``,
    ``max_starts_per_hour_per_agent``, and ``max_starts_per_hour_total`` —
    keeping blocked wakes pending until the cap clears instead of dropping them.
  - Enforces ``max_starts_per_day_total``, which catches a runaway loop: while
    the last 24 hours hold that many tmux starts, further wakes stay pending,
    and starts resume by themselves once the count falls below the cap. Alerts
    at most once in 24 hours. Mac wakes start no session, so they keep going.
  - Survives transient poll outages, including at its own start once a state file
    exists (a reboot before the network is up), without exiting for good; alerts once after
    ``--alert-after-errors`` consecutive failed polls and logs recovery.
  - Sends alerts to a manager in a background process (send_named_agent_alert; and
    shows a macOS notification on Darwin) for ``wake_failed``, the daily cap, poll outages,
    and fatal errors (self-clearing cooldown/hourly-cap deferrals are logged
    only, not alerted).
  - Persists seen entry headers, pending wakes, and wake timestamps atomically
    in a local state file (fails loudly with exit 2 if corrupt or mismatched).
  - Supports ``--once`` (one pass, then exit 0).

Run via:
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_resume_daemon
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

from nn.agent_systems.named_agents.named_agent_message_wake_hook import DAEMON_PID_FILE_NAME, PARK_SESSION_SUFFIX, wake_requests_folder
from nn.agent_systems.named_agents.named_agent_start import (
    NAMED_AGENT_START_COMMAND,
    NAMED_AGENT_START_MODULE,
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    check_named_agent_start_argument,
)
from nn.agent_systems.named_agents.named_agent_wake_requests import WakeRequest, open_wake_requests_folder, read_wake_requests, refuse_wake_request
from nn.agent_systems.named_agents.send_named_agent_alert import AlertRoute, start_named_agent_alert

NAMED_AGENT_RESUME_DAEMON_TOOL_NAME = "named_agent_resume_daemon"
NAMED_AGENT_RESUME_DAEMON_MODULE = "nn.agent_systems.named_agents.named_agent_resume_daemon"
DAEMON_ALERT_SENDER = "named-agent-resume-daemon"
DEFAULT_NN_AGENTS_CONFIG_PATH = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
DEFAULT_RESUME_DAEMON_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "named-agent-resume-daemon-state.json"

DEFAULT_POLL_INTERVAL_S = 30.0
WAKE_REQUESTS_INTERVAL_S = 1.0
DEFAULT_ALERT_AFTER_ERRORS = 10
DEFAULT_MAX_LIVE_SESSIONS = 3
DEFAULT_MAX_STARTS_PER_HOUR_PER_AGENT = 4
DEFAULT_MAX_STARTS_PER_HOUR_TOTAL = 12
DEFAULT_MAX_STARTS_PER_DAY_TOTAL = 300
DEFAULT_COOLDOWN_SECONDS = 300.0
_ONE_HOUR_S = 3600.0
_ONE_DAY_S = 86400.0
_SUBPROCESS_TIMEOUT_S = 60.0
_NOTIFY_TIMEOUT_S = 10.0
MAC_AGENT_WAKE_MODULE = "nn.identity_and_security.mac_requests.mac_agent_wake"
MAC_AGENT_WAKE_TIMEOUT_S = 120.0
MAC_AGENT_WAKE_RETRY_S = 300.0
_MAC_AGENT_WAKE_REFUSED_EXIT = 1  # mac_agent_wake: 0 woken, 1 refused, 2 not woken (retry)
# Matches nn-gdocs coordination_doc_entries_watch.py dated entry headers verbatim.
_SCRATCHPAD_HEADER_RE = re.compile(
    r"^(?:#+\s*)?(?:\[\+SUGGESTED_INS:)?\[?(?P<header>\[\d{4}-\d{2}-\d{2}(?: \d{1,2}:\d{2})?(?: [A-Za-z]{2,5})? [—–-] "
    r"(?P<participants>[^\]\n]+?)\])"
)
_RECIPIENT_ARROW_RE = re.compile(r"\s*(?:→|->)\s*")

ResumeDaemonCommandRunner = Callable[..., subprocess.CompletedProcess]
# (name, github_account) -> the tmux command it ran; raises NamedAgentAlreadyRunningError or NamedAgentStartError.
NamedAgentStarter = Callable[..., list[str]]
NAMED_AGENT_START_SUBPROCESS_TIMEOUT_S = 180
ScratchpadTextReader = Callable[[], str]
ResumeDaemonAlerter = Callable[[str, str], None]


class NamedAgentResumeDaemonError(Exception):
    """Configuration, state-file, or runtime error in the resume daemon (exit 2)."""


class MacAgentWakeError(Exception):
    """A Mac agent's wake didn't happen; ``retry`` is False when the Mac refused the request, so trying again can't help."""

    def __init__(self, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.retry = retry


# (name) -> None; raises MacAgentWakeError.
MacAgentWaker = Callable[[str], None]


class _StateSaveError(NamedAgentResumeDaemonError):
    """Local state-file write failure that must surface immediately instead of being retried as a poll error."""


@dataclass(frozen=True)
class ManagedAgentSpec:
    name: str
    github_account: str


@dataclass(frozen=True)
class ResumeDaemonConfig:
    scratchpad_id: str
    nn_gdocs_account: str
    agents: dict[str, ManagedAgentSpec]
    mac_agents: tuple[str, ...] = ()
    max_live_sessions: int = DEFAULT_MAX_LIVE_SESSIONS
    max_starts_per_hour_per_agent: int = DEFAULT_MAX_STARTS_PER_HOUR_PER_AGENT
    max_starts_per_hour_total: int = DEFAULT_MAX_STARTS_PER_HOUR_TOTAL
    max_starts_per_day_total: int = DEFAULT_MAX_STARTS_PER_DAY_TOTAL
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


@dataclass(frozen=True)
class _StartCap:
    """A cap that stops a start now: its name in events, their extra fields, and what a sender whose message it stops is told."""

    reason: str
    fields: dict[str, Any]
    explanation: str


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
    """Load ``~/.config/nn-agents/nn-agents.json``; raise NamedAgentResumeDaemonError if it can't be used."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        limits = raw.get("resume_daemon", {})
        return ResumeDaemonConfig(
            scratchpad_id=raw["scratchpad_id"],
            nn_gdocs_account=account_override or raw.get("nn_gdocs_account", "claude"),
            agents={
                name: ManagedAgentSpec(check_named_agent_start_argument(name), check_named_agent_start_argument(spec["github_account"]))
                for name, spec in raw["agents"].items()
            },
            mac_agents=tuple(raw.get("mac_agents", [])),
            max_live_sessions=int(limits.get("max_live_sessions", DEFAULT_MAX_LIVE_SESSIONS)),
            max_starts_per_hour_per_agent=int(limits.get("max_starts_per_hour_per_agent", DEFAULT_MAX_STARTS_PER_HOUR_PER_AGENT)),
            max_starts_per_hour_total=int(limits.get("max_starts_per_hour_total", DEFAULT_MAX_STARTS_PER_HOUR_TOTAL)),
            max_starts_per_day_total=int(limits.get("max_starts_per_day_total", DEFAULT_MAX_STARTS_PER_DAY_TOTAL)),
            cooldown_seconds=float(limits.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS)),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise NamedAgentResumeDaemonError(f"Can't use config file {path}: {type(exc).__name__}: {exc}") from exc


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


def make_resume_daemon_alerter(
    route: AlertRoute,
    *,
    run: ResumeDaemonCommandRunner = subprocess.run,
    platform: str = sys.platform,
    err: TextIO = sys.stderr,
) -> ResumeDaemonAlerter:
    """Create a best-effort alerter that starts an alert to a manager in the background and notifies macOS on Darwin."""

    def _log(line: str) -> None:
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: warning: alert: {_one_line(line)}", file=err, flush=True)

    def _alert(title: str, message: str) -> None:
        clean_title = _one_line(title)
        clean_msg = _one_line(message)
        start_named_agent_alert(DAEMON_ALERT_SENDER, f"{clean_title}: {clean_msg}", route, _log, run=run)

        if platform == "darwin":
            notify_cmd = [
                "osascript",
                "-e",
                "on run argv",
                "-e",
                "display notification (item 1 of argv) with title (item 2 of argv)",
                "-e",
                "end run",
                "--",
                clean_msg[:240],
                clean_title[:80],
            ]
            try:
                run(notify_cmd, capture_output=True, text=True, check=False, timeout=_NOTIFY_TIMEOUT_S)
            except (OSError, subprocess.TimeoutExpired):
                pass

    return _alert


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
    advice = f"Move {state_file} aside to reseed from the current scratchpad."
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        saved_for = raw["scratchpad_id"]
        state = _ResumeDaemonState(
            seen_header_counts=Counter(raw["seen_header_counts"]),
            wake_timestamps={name: list(timestamps) for name, timestamps in raw["wake_timestamps"].items()},
            global_wake_timestamps=list(raw["global_wake_timestamps"]),
            pending_wakes=dict(raw["pending_wakes"]),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise NamedAgentResumeDaemonError(f"Can't use state file {state_file}: {type(exc).__name__}: {exc}. {advice}") from exc
    if saved_for != scratchpad_id:
        raise NamedAgentResumeDaemonError(f"State file {state_file} belongs to scratchpad {saved_for!r}, not {scratchpad_id!r}. {advice}")
    return state


def _save_resume_daemon_state(state_file: Path, scratchpad_id: str, state: _ResumeDaemonState) -> None:
    payload = {
        "version": 1,
        "scratchpad_id": scratchpad_id,
        "seen_header_counts": dict(state.seen_header_counts),
        "wake_timestamps": state.wake_timestamps,
        "global_wake_timestamps": state.global_wake_timestamps,
        "pending_wakes": state.pending_wakes,
    }
    try:
        _write_json_atomically(state_file, payload)
    except OSError as exc:
        raise _StateSaveError(f"Failed to write state file {state_file}: {exc}") from exc


def _prune_old_timestamps(timestamps: list[float], now_ts: float, window_s: float = _ONE_HOUR_S) -> list[float]:
    cutoff = now_ts - window_s
    return [ts for ts in timestamps if ts > cutoff]


def _minutes_until_under_cap(timestamps: list[float], limit: int, window_s: float, now_ts: float) -> int:
    """Whole minutes until fewer than limit of these starts, all inside the window, are still inside it."""
    return max(1, math.ceil((sorted(timestamps)[-limit] + window_s - now_ts) / 60))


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
    wakeable_by_lower: dict[str, str],
) -> dict[str, str]:
    """Return ``{agent_name: latest_trigger_header}`` for eligible managed recipients."""
    candidates: dict[str, str] = {}
    for entry in entries:
        sender_low = entry.sender.lower()
        # Interlock #3: never wake on park/hand-off alerts or the daemon's own alerts.
        if sender_low.endswith("-park") or sender_low == DAEMON_ALERT_SENDER:
            continue
        for raw_recipient in entry.recipients:
            rec_low = raw_recipient.lower()
            if rec_low == sender_low:
                continue
            name = wakeable_by_lower.get(rec_low)
            if name is not None:
                candidates[name] = entry.header
    return candidates


def start_named_agent_in_fresh_process(
    name: str, github_account: str, *, run: ResumeDaemonCommandRunner = subprocess.run, python: str = sys.executable
) -> list[str]:
    """Run named_agent_start as its own process and return its tmux command.

    A fresh process imports the code on disk now, so each wake uses main's current named_agent_start. Importing it
    into the daemon would keep the code from the daemon's own start until the daemon restarts: a merged start-path
    change (such as an agent's GitHub App preparation) would then be skipped without any error.
    """
    command = [python, "-m", NAMED_AGENT_START_MODULE, name, github_account]
    try:
        done = run(command, capture_output=True, text=True, timeout=NAMED_AGENT_START_SUBPROCESS_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NamedAgentStartError(f"couldn't run named_agent_start for {name}: {type(exc).__name__}: {exc}") from exc
    try:
        output = json.loads(done.stdout)
        state = output["output_state"]
    except (json.JSONDecodeError, TypeError, KeyError):
        detail = (done.stderr or "").strip().splitlines()[-1:] or ["no stderr"]
        raise NamedAgentStartError(f"named_agent_start for {name} exited {done.returncode} without its JSON output ({detail[0]})") from None
    reasons = "; ".join(str(reason) for reason in output.get("reasons") or []) or f"named_agent_start exited {done.returncode}"
    if state == "already_running":
        raise NamedAgentAlreadyRunningError(reasons)
    if state != "started":
        raise NamedAgentStartError(reasons)
    for warning in output.get("warnings") or []:
        print(f"named_agent_resume_daemon: named_agent_start warned: {_one_line(warning)}", file=sys.stderr)
    return list(output.get("tmux_command") or [])


def wake_mac_agent_over_ssh(name: str, *, run: ResumeDaemonCommandRunner = subprocess.run, python: str = sys.executable) -> None:
    """Ask the Mac to wake ``name`` through mac_agent_wake, run as its own process like named_agent_start; raises MacAgentWakeError."""
    try:
        done = run([python, "-m", MAC_AGENT_WAKE_MODULE, name], capture_output=True, text=True, timeout=MAC_AGENT_WAKE_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MacAgentWakeError(f"couldn't run {MAC_AGENT_WAKE_MODULE} for {name}: {type(exc).__name__}: {exc}", retry=True) from exc
    if done.returncode == 0:
        return
    # Only a refusal mac_agent_wake itself reports is final; an exit 1 from Python (an import error) sent nothing.
    try:
        result = json.loads(done.stdout or "")
    except ValueError:
        result = None
    result = result if isinstance(result, dict) else {}
    reasons = result.get("reasons")
    if isinstance(reasons, list) and reasons:
        detail = " ".join(" ".join(str(reason).split()) for reason in reasons)
    else:
        detail = " ".join((done.stderr or "").split()) or "no output"
    refused = done.returncode == _MAC_AGENT_WAKE_REFUSED_EXIT and result.get("output_state") == "refused"
    raise MacAgentWakeError(f"{MAC_AGENT_WAKE_MODULE} {name} exited {done.returncode}: {detail}", retry=not refused)


def run_named_agent_resume_daemon(
    *,
    config: ResumeDaemonConfig,
    read_scratchpad: ScratchpadTextReader,
    start: NamedAgentStarter | None = None,
    run: ResumeDaemonCommandRunner = subprocess.run,
    alert: ResumeDaemonAlerter | None = None,
    wake_mac: MacAgentWaker | None = None,
    python: str = sys.executable,
    interval: float = DEFAULT_POLL_INTERVAL_S,
    alert_after_errors: int = DEFAULT_ALERT_AFTER_ERRORS,
    once: bool = False,
    state_file: Path,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    sleep: Callable[[float], None] = time.sleep,
    wall_time: Callable[[], float] = time.time,
) -> int:
    """Poll the scratchpad and wake parked managed agents sequentially under safety caps.

    Emits one compact JSON line per wake/defer/block/halt/outage/error event to ``out``
    (silent when quiet in continuous mode; always prints one JSON line in ``--once``) and ``named_agent_resume_daemon: ...`` diagnostic lines to ``err``.
    """
    if start is None:

        def start(name: str, github_account: str) -> list[str]:
            return start_named_agent_in_fresh_process(name, github_account, run=run, python=python)

    if wake_mac is None:

        def wake_mac(name: str) -> None:
            wake_mac_agent_over_ssh(name, run=run, python=python)

    wakeable_by_lower = {name.lower(): name for name in [*config.agents, *config.mac_agents]}

    def _emit(event: dict[str, Any]) -> None:
        print(json.dumps(event, ensure_ascii=False), file=out, flush=True)

    def _log_err(msg: str) -> None:
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: {_one_line(msg)}", file=err, flush=True)

    def _send_alert(title: str, msg: str) -> None:
        if alert is None:
            return
        try:
            alert(title, msg)
        except Exception as exc:  # noqa: BLE001 - best-effort alerting must never crash the daemon
            _log_err(f"warning: alert callback failed: {exc}")

    # Load persisted state (fail loudly with exit 2 on corrupt or mismatched state file).
    state = _load_resume_daemon_state(state_file, config.scratchpad_id)

    # Acquire a non-blocking single-flight lock beside state_file.
    lock_fh = None
    lock_path = state_file.with_suffix(state_file.suffix + ".lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_fh = lock_path.open("w", encoding="utf-8")
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if lock_fh is not None:
            lock_fh.close()
            lock_fh = None
        raise NamedAgentResumeDaemonError(
            f"Another {NAMED_AGENT_RESUME_DAEMON_TOOL_NAME} instance already holds {lock_path} (or cannot lock it): {exc}"
        ) from exc

    requests_folder = None if once else wake_requests_folder(state_file)
    if requests_folder is not None:
        open_wake_requests_folder(requests_folder)  # after the lock, so its pid is this daemon's
    reported_pending: set[tuple[str, str, str]] = set()
    daily_cap_alerted_at = -math.inf
    mac_retry_at: float | None = None  # when to try the Mac again; None while no Mac outage is open

    def _clear_reported(agent_name: str) -> None:
        reported_pending.difference_update({k for k in reported_pending if k[0] == agent_name})

    try:
        # Initial baseline read: with no saved state, fail at once so a broken setup never looks quiet. With saved state,
        # go on: after a reboot the network may not be up yet, systemd doesn't restart exit 2, and the poll loop retries,
        # alerts on a long outage and handles every entry the saved state hasn't seen.
        init_text: str | None = None
        try:
            init_text = read_scratchpad()
        except (NamedAgentResumeDaemonError, OSError, RuntimeError, ValueError) as exc:
            msg = f"first read failed: {_one_line(exc)}"
            _log_err(msg)
            if state is None or once:
                _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
                _send_alert("Resume daemon startup failed", msg)
                return 2

        init_entries = parse_scratchpad_addressed_entries(init_text or "")
        seeded_fresh = False
        if state is None:
            # First run without a state file: seed current headers so historical entries never wake agents.
            seeded_fresh = True
            state = _ResumeDaemonState(seen_header_counts=Counter(e.header for e in init_entries))
            _save_resume_daemon_state(state_file, config.scratchpad_id, state)
        elif init_text is not None:
            fresh_on_startup = _extract_new_entries(init_entries, state.seen_header_counts)
            startup_candidates = _collect_wake_candidates(fresh_on_startup, wakeable_by_lower)
            state.seen_header_counts = Counter(e.header for e in init_entries)
            state.pending_wakes.update(startup_candidates)

        def _wake_mac_agent(agent_name: str, trigger_header: str, now_ts: float) -> bool:
            """Wake one Mac agent, keeping the wake pending for a retry when the Mac can't be reached; return whether it emitted."""
            nonlocal mac_retry_at
            try:
                wake_mac(agent_name)
            except MacAgentWakeError as exc:
                err_msg = _one_line(exc)
                if exc.retry:
                    outage_already_open = mac_retry_at is not None
                    mac_retry_at = now_ts + MAC_AGENT_WAKE_RETRY_S
                    if outage_already_open:  # one alert per outage, not per entry or agent
                        return False
                else:
                    state.pending_wakes.pop(agent_name, None)  # a refusal drops this wake
                _log_err(f"failed to wake {agent_name} on the Mac: {err_msg}")
                _emit(
                    {
                        "kind": "wake_failed",
                        "output_state": "error",
                        "agent": agent_name,
                        "machine": "mac",
                        "kept_pending": exc.retry,
                        "trigger_header": trigger_header,
                        "reasons": [err_msg],
                        "timestamp_utc": _utc_now_iso(),
                    }
                )
                retry_note = f" Retrying every {MAC_AGENT_WAKE_RETRY_S:g}s while the entry is pending." if exc.retry else ""
                _send_alert(f"Resume daemon failed to wake {agent_name} on the Mac", err_msg + retry_note)
                return True
            state.pending_wakes.pop(agent_name, None)
            mac_retry_at = None  # the Mac answered, so its outage is over
            _emit(
                {
                    "kind": "woke",
                    "output_state": "ok",
                    "agent": agent_name,
                    "machine": "mac",
                    "trigger_header": trigger_header,
                    "changed": True,
                    "timestamp_utc": _utc_now_iso(),
                }
            )
            return True

        def _list_live_sessions() -> set[str]:
            return {agent_name for agent_name in sorted(config.agents) if _tmux_session_exists(agent_name, run=run)}

        def _find_start_cap(agent_name: str, live_sessions: set[str], now_ts: float, *, with_cooldown: bool = True) -> _StartCap | None:
            """The first cap that stops a start of agent_name now."""
            state.global_wake_timestamps = _prune_old_timestamps(state.global_wake_timestamps, now_ts, window_s=_ONE_DAY_S)
            day_starts = state.global_wake_timestamps
            if len(day_starts) >= config.max_starts_per_day_total:  # catches a runaway loop
                minutes = _minutes_until_under_cap(day_starts, config.max_starts_per_day_total, _ONE_DAY_S, now_ts)
                return _StartCap(
                    "daily_cap_reached",
                    {"starts_in_last_day": len(day_starts), "limit": config.max_starts_per_day_total},
                    f"agents were started {len(day_starts)} times in 24 hours, which is the cap, so a loop may be starting them. "
                    f"The next start is possible in {minutes} min. Don't send again before then; tell nn-leader if the message can't wait.",
                )
            agent_starts = _prune_old_timestamps(state.wake_timestamps.get(agent_name, []), now_ts)
            state.wake_timestamps[agent_name] = agent_starts
            if with_cooldown and agent_starts and (now_ts - agent_starts[-1]) < config.cooldown_seconds:
                remaining = round(config.cooldown_seconds - (now_ts - agent_starts[-1]), 1)
                return _StartCap("cooldown", {"cooldown_remaining_s": remaining}, f"it was started less than {config.cooldown_seconds:g} s ago.")
            if len(agent_starts) >= config.max_starts_per_hour_per_agent:
                minutes = _minutes_until_under_cap(agent_starts, config.max_starts_per_hour_per_agent, _ONE_HOUR_S, now_ts)
                return _StartCap(
                    "rate_limited_agent",
                    {"starts_in_last_hour": len(agent_starts), "limit": config.max_starts_per_hour_per_agent},
                    f"it was started {len(agent_starts)} times in the last hour, which is the cap for one agent. Send again in {minutes} min.",
                )
            hour_starts = _prune_old_timestamps(day_starts, now_ts)
            if len(hour_starts) >= config.max_starts_per_hour_total:
                minutes = _minutes_until_under_cap(hour_starts, config.max_starts_per_hour_total, _ONE_HOUR_S, now_ts)
                return _StartCap(
                    "rate_limited_total",
                    {"starts_in_last_hour": len(hour_starts), "limit": config.max_starts_per_hour_total},
                    f"agents were started {len(hour_starts)} times in the last hour, which is the cap for all agents together. Send again in {minutes} min.",
                )
            if len(live_sessions) >= config.max_live_sessions:
                return _StartCap(
                    "max_live_sessions",
                    {"live_sessions": sorted(live_sessions), "limit": config.max_live_sessions},
                    f"{len(live_sessions)} agents are running, which is the most allowed at once. Send again when one of them has parked.",
                )
            return None

        def _alert_daily_cap_once_a_day(agent_name: str, now_ts: float) -> bool:
            """Alert, unless this cap's alert went out in the last 24 hours; return whether it did."""
            nonlocal daily_cap_alerted_at
            if now_ts - daily_cap_alerted_at < _ONE_DAY_S:
                return False
            daily_cap_alerted_at = now_ts
            msg = (
                f"reached the cap of {config.max_starts_per_day_total} tmux starts in 24 hours while waking {agent_name}, so a loop may be "
                "waking agents. Wakes for scratchpad entries stay pending, messages to parked agents are refused, and starts resume by "
                "themselves once the 24-hour count falls below the cap."
            )
            _log_err(msg)
            _send_alert("Resume daemon reached its daily start cap", msg)
            return True

        def _report_capped_wake(agent_name: str, trigger_header: str, cap: _StartCap, now_ts: float) -> bool:
            """Report a pending wake's cap once (the daily cap: once a day, with an alert); return whether it emitted."""
            is_deferral = cap.reason == "max_live_sessions"
            if cap.reason == "daily_cap_reached":
                if not _alert_daily_cap_once_a_day(agent_name, now_ts):
                    return False
            else:
                key = (agent_name, trigger_header, cap.reason)
                if key in reported_pending:
                    return False
                reported_pending.add(key)
                if not is_deferral:
                    _log_err(f"deferred wake for {agent_name} (kept pending): {cap.reason} {cap.fields}")
            _emit(
                {
                    "kind": "deferred" if is_deferral else "blocked",
                    "output_state": "ok" if is_deferral else "refused",
                    "agent": agent_name,
                    "reason": cap.reason,
                    "kept_pending": True,
                    **cap.fields,
                    "trigger_header": trigger_header,
                    "timestamp_utc": _utc_now_iso(),
                }
            )
            return True

        started_for_requests: set[Path] = set()

        def _serve_wake_request(request: WakeRequest) -> None:
            """Start the request's agent, or refuse. Do nothing while the agent is parking or starting: its hook sees that end."""
            name, now_ts = request.name, wall_time()
            trigger = f"message from {request.sender}"

            def refuse(reason: str, explanation: str) -> None:
                refuse_wake_request(request, f"{name} isn't running and couldn't be started: {explanation}")
                _log_err(f"refused to start {name} for a {trigger}: {explanation}")
                _emit({"kind": "wake_refused", "output_state": "refused", "agent": name, "reason": reason, "trigger": trigger, "timestamp_utc": _utc_now_iso()})

            spec = config.agents.get(name)
            if spec is None:
                refuse("unknown_agent", "named_agent_resume_daemon read nn-agents.json before it was added. Tell agent_systems_manager to restart the daemon.")
                return
            # NAME-park first: until its helper ends NAME, NAME's session is still live.
            if _tmux_session_exists(f"{name}{PARK_SESSION_SUFFIX}", run=run) or _tmux_session_exists(name, run=run):
                return
            if request.file in started_for_requests:
                refuse(
                    "session_ended",
                    f"its new session ended at once. Tell agent_systems_manager; to see why, run: {NAMED_AGENT_START_COMMAND} {name} {spec.github_account}",
                )
                return
            cap = _find_start_cap(name, _list_live_sessions(), now_ts, with_cooldown=False)
            if cap is not None:
                refuse(cap.reason, cap.explanation)  # first, since the alert can take longer than the hook still waits
                if cap.reason == "daily_cap_reached":
                    _alert_daily_cap_once_a_day(name, now_ts)
                return
            if not request.file.exists():
                return  # withdrawn, for example while an earlier start ran
            try:
                tmux_command = start(spec.name, spec.github_account)
            except NamedAgentAlreadyRunningError:
                return
            except NamedAgentStartError as exc:
                refuse("start_failed", f"{_one_line(exc).rstrip('.')}. Tell agent_systems_manager.")
                return
            started_for_requests.add(request.file)
            state.pending_wakes.pop(name, None)  # its start-up reads include the entry that was waiting
            _clear_reported(name)
            state.wake_timestamps.setdefault(name, []).append(now_ts)
            state.global_wake_timestamps.append(now_ts)
            _emit(
                {
                    "kind": "woke",
                    "output_state": "ok",
                    "agent": name,
                    "github_account": spec.github_account,
                    "trigger": trigger,
                    "changed": True,
                    "tmux_command": tmux_command,
                    "timestamp_utc": _utc_now_iso(),
                }
            )
            _save_resume_daemon_state(state_file, config.scratchpad_id, state)

        def _serve_wake_requests() -> None:
            requests = read_wake_requests(requests_folder, wall_time())
            started_for_requests.intersection_update({request.file for request in requests})
            for request in requests:
                if request.reply_file.exists():
                    continue  # refused; its hook hasn't read the reply yet
                try:
                    _serve_wake_request(request)
                except _StateSaveError:
                    raise
                except (NamedAgentResumeDaemonError, OSError, ValueError) as exc:
                    _log_err(f"failed to serve a request to start {request.name}: {_one_line(exc)}")
                    refuse_wake_request(request, f"{request.name} couldn't be started: {_one_line(exc).rstrip('.')}. Tell agent_systems_manager.")

        def _sleep_until_next_poll() -> None:
            """Sleep for the interval, serving wake requests about every WAKE_REQUESTS_INTERVAL_S."""
            if requests_folder is None:
                sleep(interval)
                return
            naps = max(1, round(interval / WAKE_REQUESTS_INTERVAL_S))
            for _ in range(naps):
                try:
                    _serve_wake_requests()
                except OSError as exc:  # the folder can't be read; the next nap tries again
                    _log_err(f"can't read {requests_folder}: {_one_line(exc)}")
                sleep(interval / naps)

        def _process_pending_wakes(now_ts: float) -> bool:
            emitted_any = False
            if not state.pending_wakes:
                return False

            # Mac wakes first, and apart from tmux: a tmux failure here must not hold up a wake on the Mac.
            mac_pending = [name for name in state.pending_wakes if name in config.mac_agents]
            mac_is_due = mac_retry_at is None or now_ts >= mac_retry_at
            for agent_name in mac_pending if mac_is_due else []:
                emitted_any = _wake_mac_agent(agent_name, state.pending_wakes[agent_name], now_ts) or emitted_any
            if not any(name not in config.mac_agents for name in state.pending_wakes):
                return emitted_any
            if mac_pending:
                now_ts = wall_time()  # each ssh call can take a minute, so local start times use the clock as it is now

            # Count currently live managed sessions once, then increment as we start agents sequentially.
            live_sessions = _list_live_sessions()
            for agent_name in list(state.pending_wakes):
                trigger_header = state.pending_wakes[agent_name]
                if agent_name in config.mac_agents:
                    continue
                spec = config.agents.get(agent_name)
                if spec is None:
                    state.pending_wakes.pop(agent_name, None)
                    _clear_reported(agent_name)
                    continue

                if agent_name in live_sessions:
                    state.pending_wakes.pop(agent_name, None)
                    _clear_reported(agent_name)
                    continue

                # Interlock #2: keep wake pending while NAME-park runs; on a later tick after NAME-park
                # finishes, we pop if NAME is live or start NAME if not (closing the late-entry race).
                if _tmux_session_exists(f"{agent_name}{PARK_SESSION_SUFFIX}", run=run):
                    defer_key = (agent_name, trigger_header, "parking_in_progress")
                    if defer_key not in reported_pending:
                        reported_pending.add(defer_key)
                        _emit(
                            {
                                "kind": "deferred",
                                "output_state": "ok",
                                "agent": agent_name,
                                "reason": "parking_in_progress",
                                "trigger_header": trigger_header,
                                "timestamp_utc": _utc_now_iso(),
                            }
                        )
                        emitted_any = True
                    continue

                # A cap keeps the wake pending until it clears.
                cap = _find_start_cap(agent_name, live_sessions, now_ts)
                if cap is not None:
                    emitted_any = _report_capped_wake(agent_name, trigger_header, cap, now_ts) or emitted_any
                    continue

                # Start sequentially via named_agent_start in its own process (all its validation and tmux launch).
                try:
                    tmux_command = start(spec.name, spec.github_account)
                except NamedAgentAlreadyRunningError:
                    state.pending_wakes.pop(agent_name, None)
                    _clear_reported(agent_name)
                    live_sessions.add(agent_name)
                    continue
                except NamedAgentStartError as exc:
                    state.pending_wakes.pop(agent_name, None)
                    _clear_reported(agent_name)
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
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    _send_alert(f"Resume daemon failed to wake {agent_name}", err_msg)
                    emitted_any = True
                    continue

                state.pending_wakes.pop(agent_name, None)
                _clear_reported(agent_name)
                live_sessions.add(agent_name)
                state.wake_timestamps.setdefault(agent_name, []).append(now_ts)
                state.global_wake_timestamps.append(now_ts)
                _emit(
                    {
                        "kind": "woke",
                        "output_state": "ok",
                        "agent": agent_name,
                        "github_account": spec.github_account,
                        "trigger_header": trigger_header,
                        "changed": True,
                        "tmux_command": tmux_command,
                        "timestamp_utc": _utc_now_iso(),
                    }
                )
                # Persist immediately after emitting 'woke' so a partial failure reports the started agent
                # and a later mid-tick error can never double-wake.
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
                emitted_any = True

            return emitted_any

        # Process any pending wakes discovered from persisted state on startup. After a failed first read they wait for the
        # loop's first successful one: with the network down a start can fail, and a failed start drops its wake.
        emitted_startup = False
        if init_text is not None and state.pending_wakes:
            try:
                emitted_startup = _process_pending_wakes(wall_time())
            except _StateSaveError:
                raise
            except NamedAgentResumeDaemonError as exc:
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
                msg = _one_line(exc)
                _log_err(msg)
                _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
                _send_alert("Resume daemon startup error", msg)
                return 2
            _save_resume_daemon_state(state_file, config.scratchpad_id, state)

        if once and not emitted_startup:
            if seeded_fresh:
                _emit(
                    {
                        "kind": "seeded",
                        "output_state": "ok",
                        "changed": True,
                        "seen_entries": len(init_entries),
                        "timestamp_utc": _utc_now_iso(),
                    }
                )
            else:
                _emit(
                    {
                        "kind": "idle",
                        "output_state": "ok",
                        "changed": False,
                        "timestamp_utc": _utc_now_iso(),
                    }
                )

        if once:
            return 0

        consecutive_errors = 0 if init_text is not None else 1
        outage_alerted = False
        while True:
            _sleep_until_next_poll()
            now_ts = wall_time()
            try:
                text = read_scratchpad()
                entries = parse_scratchpad_addressed_entries(text)
                fresh = _extract_new_entries(entries, state.seen_header_counts)
                new_candidates = _collect_wake_candidates(fresh, wakeable_by_lower)
                new_counts = Counter(e.header for e in entries)
                counts_changed = new_counts != state.seen_header_counts
                state.seen_header_counts = new_counts
                prev_pending = dict(state.pending_wakes)
                state.pending_wakes.update(new_candidates)
                emitted_this_tick = _process_pending_wakes(now_ts)
            except _StateSaveError:
                raise
            except (NamedAgentResumeDaemonError, OSError, RuntimeError, ValueError) as exc:
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
                consecutive_errors += 1
                err_text = _one_line(exc)
                if consecutive_errors >= alert_after_errors and not outage_alerted:
                    outage_alerted = True
                    msg = f"{consecutive_errors} poll ticks in a row failed (daemon still retrying): {err_text}"
                    _log_err(msg)
                    _emit(
                        {
                            "kind": "poll_outage",
                            "output_state": "error",
                            "consecutive_errors": consecutive_errors,
                            "reasons": [msg],
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    _send_alert("Resume daemon poll outage", msg)
                else:
                    _log_err(f"transient error ({consecutive_errors}): {err_text}")
                continue

            if outage_alerted:
                outage_alerted = False
                _log_err(f"poll recovered after {consecutive_errors} consecutive failed ticks")
                _emit(
                    {
                        "kind": "poll_recovered",
                        "output_state": "ok",
                        "previous_consecutive_errors": consecutive_errors,
                        "timestamp_utc": _utc_now_iso(),
                    }
                )
            consecutive_errors = 0
            if fresh or counts_changed or emitted_this_tick or state.pending_wakes != prev_pending:
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
    finally:
        if requests_folder is not None:
            (requests_folder / DAEMON_PID_FILE_NAME).unlink(missing_ok=True)
        if lock_fh is not None:
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            lock_fh.close()


def build_named_agent_resume_daemon_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=NAMED_AGENT_RESUME_DAEMON_TOOL_NAME,
        allow_abbrev=False,
        description=(
            "Watch the NN scratchpad and wake parked named agents on this machine via named_agent_start "
            "under concurrency, cooldown, hourly, and daily start caps. Exit 0 on clean --once, "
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
    parser.add_argument("--interval", type=float, default=DEFAULT_POLL_INTERVAL_S, help=f"Seconds between polls (default: {DEFAULT_POLL_INTERVAL_S}).")
    parser.add_argument(
        "--alert-after-errors",
        type=int,
        default=DEFAULT_ALERT_AFTER_ERRORS,
        help=f"Alert a manager once after this many consecutive failed poll ticks while continuing to retry (default: {DEFAULT_ALERT_AFTER_ERRORS}).",
    )
    parser.add_argument("--once", action="store_true", help="Run one check pass and exit 0.")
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
    alerter: ResumeDaemonAlerter | None = None
    try:
        config = load_named_agent_resume_daemon_config(args.config, account_override=args.account)
        nn_gdocs_bin = resolve_resume_daemon_nn_gdocs_bin(args.nn_gdocs_bin)
        reader = make_scratchpad_reader(nn_gdocs_bin, config.nn_gdocs_account, config.scratchpad_id, run=run)
        alerter = make_resume_daemon_alerter(AlertRoute(args.config, config.scratchpad_id, nn_gdocs_bin, config.nn_gdocs_account), run=run, err=err)
        return run_named_agent_resume_daemon(
            config=config,
            read_scratchpad=reader,
            run=run,
            alert=alerter,
            interval=args.interval,
            alert_after_errors=args.alert_after_errors,
            once=args.once,
            state_file=args.state_file,
            out=out,
            err=err,
        )
    except KeyboardInterrupt:
        return 130
    except NamedAgentResumeDaemonError as exc:
        msg = _one_line(exc)
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: {msg}", file=err, flush=True)
        print(json.dumps({"kind": "error", "output_state": "error", "reasons": [msg]}, ensure_ascii=False), file=out, flush=True)
        if alerter is not None:
            try:
                alerter("Resume daemon fatal error", msg)
            except Exception as alert_exc:  # noqa: BLE001 - best-effort alert on fatal exit
                print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: warning: fatal alert failed: {_one_line(alert_exc)}", file=err, flush=True)
        return 2
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary (NN How to Write a Tool §3)
        msg = f"unexpected error ({type(exc).__name__}): {_one_line(exc)}"
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: {msg}", file=err, flush=True)
        print(json.dumps({"kind": "error", "output_state": "error", "reasons": [msg]}, ensure_ascii=False), file=out, flush=True)
        if alerter is not None:
            try:
                alerter("Resume daemon unexpected error", msg)
            except Exception as alert_exc:  # noqa: BLE001 - best-effort alert on fatal exit
                print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: warning: fatal alert failed: {_one_line(alert_exc)}", file=err, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(run_named_agent_resume_daemon_cli())
