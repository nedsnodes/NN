"""Machine-local resume daemon that wakes parked named NN agents when scratchpad work arrives.

One plain-code process per machine. Reads the shared machine config
``~/.config/nn-agents/nn-agents.json`` (``scratchpad_id``, ``agents`` map of
agent name to GitHub account/harness, and optional ``resume_daemon`` caps),
polls the scratchpad via ``nn-gdocs``, and whenever a new addressed dated entry
(``[YYYY-MM-DD HH:MM TZ — SENDER → RECIPIENTS]``) names a configured agent whose
tmux session is absent, starts it sequentially by running ``named_agent_start`` as its own process
(so each wake uses the code on disk now, not the code the daemon started with).

Mac agents: names listed in the config's top-level ``mac_agents`` (agy, nn-leader)
run on the user's Mac, not in tmux here. An entry naming one runs
``python -m nn.mac_requests.mac_agent_wake NAME`` in a fresh process, which asks
the Mac's ssh forced command to rewrite that agent's wake file. A wake costs no
session, so Mac agents skip the start caps; a Mac that can't be reached keeps the
wake pending and retries after ``MAC_AGENT_WAKE_RETRY_S``, alerting once per outage
(one Mac, so one alert however many of its agents wait). Only a refusal that
mac_agent_wake reports in its JSON drops a wake. mac_agent_wake reads the Mac's ssh
destination from the default config, so ``mac_agents`` is allowed only there.

Messages: an agent's SendMessage to a parked agent waits in named_agent_message_wake_hook, which asks for the start
with a request file. The daemon looks for those about every ``WAKE_REQUESTS_INTERVAL_S`` between polls, whether or not
the scratchpad can be read, and starts the agent under the same park interlock and caps, except the cooldown. When a
cap or an error stops the start, it says so in a reply file and keeps nothing pending: the sender decides whether to
send again. Requests are served only with a state file, never with ``--once`` or ``--dry-run``.

codex: with the config's top-level ``"codex_review": true``, an entry addressed to
codex that names a PR runs codex's review of it through the merge gate's launcher,
one at a time in the background, and posts the outcome to the entry's sender
(named_agent_resume_daemon_codex_reviews).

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
    at most once in 24 hours. Mac wakes and codex reviews start no session, so
    they keep going.
  - Survives transient poll outages, including at its own start once a state file
    exists (a reboot before the network is up), without exiting for good; alerts once after
    ``--alert-after-errors`` consecutive failed polls and logs recovery.
  - Posts alerts to ``nn-leader`` on the scratchpad (and shows a macOS
    notification on Darwin) for ``wake_failed``, the daily cap, poll outages,
    and fatal errors (self-clearing cooldown/hourly-cap deferrals are logged
    only, not alerted).
  - Persists seen entry headers, pending wakes, and wake timestamps atomically
    in a local state file (fails loudly with exit 2 if corrupt or mismatched).
  - Supports ``--dry-run`` (writes nothing, starts nothing) and ``--once`` (one
    pass, then exit 0).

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
from nn.agent_systems.named_agents.named_agent_resume_daemon_codex_reviews import (
    CODEX_REVIEW_RECIPIENT,
    CODEX_REVIEW_SENDER,
    CodexReviewRequest,
    CodexReviews,
    CodexReviewSpawner,
    dump_codex_review_requests,
    find_fresh_scratchpad_entries,
    load_codex_review_requests,
    spawn_codex_review,
)
from nn.agent_systems.named_agents.named_agent_start import (
    NAMED_AGENT_START_COMMAND,
    NAMED_AGENT_START_MODULE,
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    check_named_agent_start_argument,
)
from nn.agent_systems.named_agents.named_agent_wake_requests import WakeRequest, open_wake_requests_folder, read_wake_requests, refuse_wake_request
from nn.mac_requests.mac_request_from_ned_box_forced_command import WAKE_AGENT_NAMES

NAMED_AGENT_RESUME_DAEMON_TOOL_NAME = "named_agent_resume_daemon"
NAMED_AGENT_RESUME_DAEMON_MODULE = "nn.agent_systems.named_agents.named_agent_resume_daemon"
DAEMON_ALERT_SENDER = "named-agent-resume-daemon"
DEFAULT_ALERT_RECIPIENT = "nn-leader"
DEFAULT_NN_AGENTS_CONFIG_PATH = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
DEFAULT_RESUME_DAEMON_STATE_PATH = Path.home() / ".local" / "state" / "nn-agents" / "named-agent-resume-daemon-state.json"

DEFAULT_POLL_INTERVAL_S = 30.0
WAKE_REQUESTS_INTERVAL_S = 1.0
DEFAULT_ALERT_AFTER_ERRORS = 10
DEFAULT_MAX_LIVE_SESSIONS = 3
DEFAULT_MAX_STARTS_PER_HOUR_PER_AGENT = 4
DEFAULT_MAX_STARTS_PER_HOUR_TOTAL = 12
DEFAULT_MAX_STARTS_PER_DAY_TOTAL = 200
DEFAULT_COOLDOWN_SECONDS = 300.0
_ONE_HOUR_S = 3600.0
_ONE_DAY_S = 86400.0
_SUBPROCESS_TIMEOUT_S = 60.0
_ALERT_TIMEOUT_S = 30.0
_NOTIFY_TIMEOUT_S = 10.0
_SUPPORTED_HARNESSES = frozenset({"claude"})
MAC_AGENT_WAKE_MODULE = "nn.mac_requests.mac_agent_wake"
MAC_AGENT_WAKE_TIMEOUT_S = 120.0
MAC_AGENT_WAKE_RETRY_S = 300.0
_MAC_AGENT_WAKE_REFUSED_EXIT = 1  # mac_agent_wake: 0 woken, 1 refused, 2 not woken (retry)
_ALLOWED_RESUME_DAEMON_KEYS = frozenset(
    {
        "max_live_sessions",
        "max_starts_per_hour_per_agent",
        "max_starts_per_hour_total",
        "max_starts_per_day_total",
        "cooldown_seconds",
    }
)
_ALLOWED_AGENT_SPEC_KEYS = frozenset({"github_account", "harness", "github_app"})  # github_app: named_agent_start's

# Matches nn-gdocs coordination_doc_entries_watch.py dated entry headers verbatim.
_SCRATCHPAD_HEADER_RE = re.compile(
    r"^(?:#+\s*)?(?:\[\+SUGGESTED_INS:)?\[?(?P<header>\[\d{4}-\d{2}-\d{2}(?: \d{1,2}:\d{2})?(?: [A-Za-z]{2,5})? [—–-] "
    r"(?P<participants>[^\]\n]+?)\])"
)
_RECIPIENT_ARROW_RE = re.compile(r"\s*(?:→|->)\s*")

ResumeDaemonCommandRunner = Callable[..., subprocess.CompletedProcess]
# (name, github_account, dry_run=...) -> the tmux command it ran; raises NamedAgentAlreadyRunningError or NamedAgentStartError.
NamedAgentStarter = Callable[..., list[str]]
NAMED_AGENT_START_SUBPROCESS_TIMEOUT_S = 180
ScratchpadTextReader = Callable[[], str]
ResumeDaemonAlerter = Callable[[str, str], None]
# (recipient, text) -> None; raises NamedAgentResumeDaemonError when the post fails.
ScratchpadPoster = Callable[[str, str], None]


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
    harness: str = "claude"


@dataclass(frozen=True)
class ResumeDaemonConfig:
    scratchpad_id: str
    nn_gdocs_account: str
    agents: dict[str, ManagedAgentSpec]
    mac_agents: tuple[str, ...] = ()
    codex_review: bool = False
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
    codex_reviews: list[CodexReviewRequest] = field(default_factory=list)
    codex_review_timestamps: list[float] = field(default_factory=list)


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
        if not isinstance(raw_spec.get("github_app", False), bool):
            raise NamedAgentResumeDaemonError(f"Config file {path}: agents[{name!r}].github_app must be true or false.")
        agents[name] = ManagedAgentSpec(name=name, github_account=gh_acct, harness=harness)

    raw_mac_agents = raw.get("mac_agents", [])
    if raw_mac_agents and path.expanduser().resolve() != DEFAULT_NN_AGENTS_CONFIG_PATH.resolve():
        raise NamedAgentResumeDaemonError(
            f"Config file {path}: 'mac_agents' is allowed only in {DEFAULT_NN_AGENTS_CONFIG_PATH}, "
            "since mac_agent_wake reads the Mac's ssh destination from there."
        )
    if not isinstance(raw_mac_agents, list) or not all(isinstance(item, str) for item in raw_mac_agents):
        raise NamedAgentResumeDaemonError(f"Config file {path}: 'mac_agents' must be a list of agent names.")
    mac_agents: list[str] = []
    for raw_name in raw_mac_agents:
        try:
            name = check_named_agent_start_argument(raw_name.strip())
        except ValueError as exc:
            raise NamedAgentResumeDaemonError(f"Config file {path}: invalid mac_agents name {raw_name!r}: {exc}") from exc
        if name not in WAKE_AGENT_NAMES:
            raise NamedAgentResumeDaemonError(
                f"Config file {path}: mac_agents name {name!r} is not one the Mac's forced command wakes ({', '.join(WAKE_AGENT_NAMES)}, spelled exactly)."
            )
        if name.lower() in seen_lower:
            raise NamedAgentResumeDaemonError(f"Config file {path}: mac_agents name {name!r} is already listed, in agents or mac_agents.")
        seen_lower[name.lower()] = name
        mac_agents.append(name)

    codex_review = raw.get("codex_review", False)
    if not isinstance(codex_review, bool):
        raise NamedAgentResumeDaemonError(f"Config file {path}: 'codex_review' must be true or false.")
    if codex_review and CODEX_REVIEW_RECIPIENT in seen_lower:
        raise NamedAgentResumeDaemonError(f"Config file {path}: with codex_review, {CODEX_REVIEW_RECIPIENT!r} can't also be in agents or mac_agents.")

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
    max_daily = _pos_int("max_starts_per_day_total", DEFAULT_MAX_STARTS_PER_DAY_TOTAL)

    raw_cooldown = limits.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS)
    if isinstance(raw_cooldown, bool) or not isinstance(raw_cooldown, (int, float)) or not math.isfinite(raw_cooldown) or raw_cooldown < 0:
        raise NamedAgentResumeDaemonError(f"Config file {path}: resume_daemon.cooldown_seconds must be a finite number >= 0.")

    return ResumeDaemonConfig(
        scratchpad_id=scratchpad_id,
        nn_gdocs_account=nn_gdocs_account,
        agents=agents,
        mac_agents=tuple(mac_agents),
        codex_review=codex_review,
        max_live_sessions=max_live,
        max_starts_per_hour_per_agent=max_per_agent,
        max_starts_per_hour_total=max_total,
        max_starts_per_day_total=max_daily,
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


def make_resume_daemon_alerter(
    nn_gdocs_bin: str,
    account: str,
    scratchpad_id: str,
    *,
    recipient: str = DEFAULT_ALERT_RECIPIENT,
    run: ResumeDaemonCommandRunner = subprocess.run,
    platform: str = sys.platform,
    err: TextIO = sys.stderr,
) -> ResumeDaemonAlerter:
    """Create a best-effort alerter that posts to ``nn-leader`` and notifies macOS on Darwin."""

    def _alert(title: str, message: str) -> None:
        clean_title = _one_line(title)
        clean_msg = _one_line(message)
        post_cmd = [
            nn_gdocs_bin,
            "--account",
            account,
            "entry-post",
            scratchpad_id,
            "--from",
            DAEMON_ALERT_SENDER,
            "--to",
            recipient,
            f"{clean_title}: {clean_msg}",
        ]
        try:
            proc = run(post_cmd, capture_output=True, text=True, check=False, timeout=_ALERT_TIMEOUT_S)
            if proc.returncode != 0:
                detail = _one_line(proc.stderr or proc.stdout or f"exit {proc.returncode}")
                print(
                    f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: warning: scratchpad alert post failed ({proc.returncode}): {detail[:200]}",
                    file=err,
                    flush=True,
                )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: warning: scratchpad alert post error: {_one_line(exc)}", file=err, flush=True)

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


def make_scratchpad_poster(
    nn_gdocs_bin: str, account: str, scratchpad_id: str, *, sender: str, run: ResumeDaemonCommandRunner = subprocess.run
) -> ScratchpadPoster:
    """Create a callable that posts one entry from sender; it raises NamedAgentResumeDaemonError if the post fails."""

    def _post(recipient: str, text: str) -> None:
        cmd = [nn_gdocs_bin, "--account", account, "entry-post", scratchpad_id, "--from", sender, "--to", recipient, _one_line(text)]
        try:
            proc = run(cmd, capture_output=True, text=True, check=False, timeout=_ALERT_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise NamedAgentResumeDaemonError(f"nn-gdocs entry-post failed: {exc}") from exc
        if proc.returncode != 0:
            raise NamedAgentResumeDaemonError(f"nn-gdocs entry-post exited {proc.returncode}: {_one_line(proc.stderr or proc.stdout)[:200]}")

    return _post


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


def _corrupt_state_error(state_file: Path, detail: str) -> NamedAgentResumeDaemonError:
    return NamedAgentResumeDaemonError(f"Corrupt state file {state_file}: {detail} Move {state_file} aside to reseed from the current scratchpad.")


def _load_resume_daemon_state(state_file: Path, scratchpad_id: str) -> _ResumeDaemonState | None:
    if not state_file.exists():
        return None
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise NamedAgentResumeDaemonError(f"Cannot read state file {state_file}: {exc}. Fix permissions or move {state_file} aside to reseed.") from exc
    except json.JSONDecodeError as exc:
        raise _corrupt_state_error(state_file, f"invalid JSON ({exc}).") from exc
    if not isinstance(raw, dict):
        raise _corrupt_state_error(state_file, "root must be a JSON object.")
    if raw.get("scratchpad_id") != scratchpad_id:
        raise NamedAgentResumeDaemonError(
            f"State file {state_file} belongs to scratchpad {raw.get('scratchpad_id')!r}, not {scratchpad_id!r}. "
            f"Move {state_file} aside to reseed from the current scratchpad."
        )

    raw_counts = raw.get("seen_header_counts", {})
    if not isinstance(raw_counts, dict) or not all(
        isinstance(k, str) and not isinstance(v, bool) and isinstance(v, int) and v >= 0 for k, v in raw_counts.items()
    ):
        raise _corrupt_state_error(state_file, "seen_header_counts must map string -> non-negative int.")

    raw_wakes = raw.get("wake_timestamps", {})
    if not isinstance(raw_wakes, dict):
        raise _corrupt_state_error(state_file, "wake_timestamps must be a JSON object.")
    wake_timestamps: dict[str, list[float]] = {}
    for agent_name, ts_list in raw_wakes.items():
        if not isinstance(agent_name, str) or not isinstance(ts_list, list):
            raise _corrupt_state_error(state_file, f"wake_timestamps[{agent_name!r}] must be a list of numbers.")
        parsed_ts: list[float] = []
        for ts in ts_list:
            if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
                raise _corrupt_state_error(state_file, f"invalid timestamp in wake_timestamps[{agent_name!r}].")
            parsed_ts.append(float(ts))
        wake_timestamps[agent_name] = parsed_ts

    raw_global = raw.get("global_wake_timestamps", [])
    if not isinstance(raw_global, list):
        raise _corrupt_state_error(state_file, "global_wake_timestamps must be a list of numbers.")
    global_wake_timestamps: list[float] = []
    for ts in raw_global:
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
            raise _corrupt_state_error(state_file, "invalid timestamp in global_wake_timestamps.")
        global_wake_timestamps.append(float(ts))

    raw_pending = raw.get("pending_wakes", {})
    if not isinstance(raw_pending, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw_pending.items()):
        raise _corrupt_state_error(state_file, "pending_wakes must map string -> string.")

    try:
        codex_reviews = load_codex_review_requests(raw.get("codex_reviews", []))
    except (TypeError, ValueError) as exc:
        raise _corrupt_state_error(state_file, f"{exc}.") from exc
    raw_codex_ts = raw.get("codex_review_timestamps", [])
    if not isinstance(raw_codex_ts, list) or not all(isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts) for ts in raw_codex_ts):
        raise _corrupt_state_error(state_file, "codex_review_timestamps must be a list of numbers.")

    return _ResumeDaemonState(
        seen_header_counts=Counter(raw_counts),
        wake_timestamps=wake_timestamps,
        global_wake_timestamps=global_wake_timestamps,
        pending_wakes=dict(raw_pending),
        codex_reviews=codex_reviews,
        codex_review_timestamps=[float(ts) for ts in raw_codex_ts],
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
        "codex_reviews": dump_codex_review_requests(state.codex_reviews),
        "codex_review_timestamps": state.codex_review_timestamps,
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
    name: str, github_account: str, *, dry_run: bool, run: ResumeDaemonCommandRunner = subprocess.run, python: str = sys.executable
) -> list[str]:
    """Run named_agent_start as its own process and return its tmux command.

    A fresh process imports the code on disk now, so each wake uses main's current named_agent_start. Importing it
    into the daemon would keep the code from the daemon's own start until the daemon restarts: a merged start-path
    change (such as an agent's GitHub App preparation) would then be skipped without any error.
    """
    command = [python, "-m", NAMED_AGENT_START_MODULE, name, github_account, *(["--dry-run"] if dry_run else [])]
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
    post_codex_review: ScratchpadPoster | None = None,
    spawn_codex_review_process: CodexReviewSpawner = spawn_codex_review,
    python: str = sys.executable,
    interval: float = DEFAULT_POLL_INTERVAL_S,
    alert_after_errors: int = DEFAULT_ALERT_AFTER_ERRORS,
    once: bool = False,
    dry_run: bool = False,
    state_file: Path | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    sleep: Callable[[float], None] = time.sleep,
    wall_time: Callable[[], float] = time.time,
) -> int:
    """Poll the scratchpad and wake parked managed agents sequentially under safety caps.

    Emits one compact JSON line per wake/defer/block/halt/outage/error event to ``out``
    (silent when quiet in continuous mode; always prints one JSON line in ``--once`` or
    ``--dry-run``) and ``named_agent_resume_daemon: ...`` diagnostic lines to ``err``.
    """
    if not math.isfinite(interval) or interval <= 0:
        raise NamedAgentResumeDaemonError("--interval must be a finite number > 0.")
    if alert_after_errors < 1:
        raise NamedAgentResumeDaemonError("--alert-after-errors must be >= 1.")

    if start is None:

        def start(name: str, github_account: str, *, dry_run: bool) -> list[str]:
            return start_named_agent_in_fresh_process(name, github_account, dry_run=dry_run, run=run, python=python)

    if wake_mac is None:

        def wake_mac(name: str) -> None:
            wake_mac_agent_over_ssh(name, run=run, python=python)

    wakeable_by_lower = {name.lower(): name for name in [*config.agents, *config.mac_agents]}

    def _emit(event: dict[str, Any]) -> None:
        print(json.dumps(event, ensure_ascii=False), file=out, flush=True)

    def _log_err(msg: str) -> None:
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: {_one_line(msg)}", file=err, flush=True)

    def _send_alert(title: str, msg: str) -> None:
        if dry_run or alert is None:
            return
        try:
            alert(title, msg)
        except Exception as exc:  # noqa: BLE001 - best-effort alerting must never crash the daemon
            _log_err(f"warning: alert callback failed: {exc}")

    # Load persisted state (fail loudly with exit 2 on corrupt or mismatched state file).
    state = _load_resume_daemon_state(state_file, config.scratchpad_id) if state_file is not None else None

    # Acquire a non-blocking single-flight lock beside state_file (skipped in dry-run).
    lock_fh = None
    if state_file is not None and not dry_run:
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

    requests_folder = wake_requests_folder(state_file) if state_file is not None and not (dry_run or once) else None
    if requests_folder is not None:
        open_wake_requests_folder(requests_folder)  # after the lock, so its pid is this daemon's
    reported_pending: set[tuple[str, str, str]] = set()
    daily_cap_alerted_at = -math.inf
    mac_retry_at: float | None = None  # when to try the Mac again; None while no Mac outage is open
    codex: CodexReviews | None = None

    def _make_codex_reviews(daemon_state: _ResumeDaemonState) -> CodexReviews | None:
        if not config.codex_review:
            return None

        def _post(recipient: str, text: str) -> None:
            if post_codex_review is None:
                raise NamedAgentResumeDaemonError("no scratchpad poster for codex review results")
            post_codex_review(recipient, text)

        return CodexReviews(
            queue=daemon_state.codex_reviews,
            start_timestamps=daemon_state.codex_review_timestamps,
            post=_post,
            alert=_send_alert,
            emit=lambda event: _emit({**event, "timestamp_utc": _utc_now_iso()}),
            save=lambda: None if dry_run else _save_resume_daemon_state(state_file, config.scratchpad_id, daemon_state),
            dry_run=dry_run,
            spawn=spawn_codex_review_process,
        )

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
        codex = _make_codex_reviews(state) if state is not None else None
        seeded_fresh = False
        if state is None:
            # First run without a state file: seed current headers so historical entries never wake agents.
            seeded_fresh = True
            state = _ResumeDaemonState(seen_header_counts=Counter(e.header for e in init_entries))
            codex = _make_codex_reviews(state)
            if not dry_run:
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
        elif init_text is not None:
            fresh_on_startup = _extract_new_entries(init_entries, state.seen_header_counts)
            startup_candidates = _collect_wake_candidates(fresh_on_startup, wakeable_by_lower)
            startup_codex_entries = find_fresh_scratchpad_entries(init_text, state.seen_header_counts)
            state.seen_header_counts = Counter(e.header for e in init_entries)
            state.pending_wakes.update(startup_candidates)
            if codex is not None:  # after the counts move on, so its save stores them too
                codex.queue_from_entries(startup_codex_entries)

        def _wake_mac_agent(agent_name: str, trigger_header: str, now_ts: float) -> bool:
            """Wake one Mac agent, keeping the wake pending for a retry when the Mac can't be reached; return whether it emitted."""
            nonlocal mac_retry_at
            if not dry_run:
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
                            "dry_run": dry_run,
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
                    "dry_run": dry_run,
                    "changed": True,
                    "planned_actions": [f"run {MAC_AGENT_WAKE_MODULE} {agent_name}"] if dry_run else [],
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
                    "dry_run": dry_run,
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
                tmux_command = start(spec.name, spec.github_account, dry_run=False)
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
                                "dry_run": dry_run,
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
                    tmux_command = start(spec.name, spec.github_account, dry_run=dry_run)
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
                            "dry_run": dry_run,
                            "timestamp_utc": _utc_now_iso(),
                        }
                    )
                    _send_alert(f"Resume daemon failed to wake {agent_name}", err_msg)
                    emitted_any = True
                    continue

                state.pending_wakes.pop(agent_name, None)
                _clear_reported(agent_name)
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
                        "changed": True,
                        "planned_actions": [f"start tmux session {agent_name} via named_agent_start"] if dry_run else [],
                        "tmux_command": tmux_command,
                        "timestamp_utc": _utc_now_iso(),
                    }
                )
                if not dry_run:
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
                if not dry_run:
                    _save_resume_daemon_state(state_file, config.scratchpad_id, state)
                msg = _one_line(exc)
                _log_err(msg)
                _emit({"kind": "error", "output_state": "error", "reasons": [msg]})
                _send_alert("Resume daemon startup error", msg)
                return 2
            if not dry_run:
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)

        if (once or dry_run) and not emitted_startup:
            if seeded_fresh:
                planned = [f"seed state file {state_file} with {len(init_entries)} existing scratchpad headers"] if (dry_run and state_file is not None) else []
                _emit(
                    {
                        "kind": "seeded",
                        "output_state": "ok",
                        "dry_run": dry_run,
                        "changed": state_file is not None,
                        "planned_actions": planned,
                        "seen_entries": len(init_entries),
                        "timestamp_utc": _utc_now_iso(),
                    }
                )
            elif once:
                _emit(
                    {
                        "kind": "idle",
                        "output_state": "ok",
                        "dry_run": dry_run,
                        "changed": False,
                        "planned_actions": [],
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
                codex_entries = find_fresh_scratchpad_entries(text, state.seen_header_counts) if codex is not None else []
                new_candidates = _collect_wake_candidates(fresh, wakeable_by_lower)
                new_counts = Counter(e.header for e in entries)
                counts_changed = new_counts != state.seen_header_counts
                state.seen_header_counts = new_counts
                prev_pending = dict(state.pending_wakes)
                state.pending_wakes.update(new_candidates)
                if codex is not None:  # after the counts move on, so its save stores them too
                    codex.queue_from_entries(codex_entries)
                emitted_this_tick = _process_pending_wakes(now_ts)
                if codex is not None:
                    codex.tick(wall_time())
            except _StateSaveError:
                raise
            except (NamedAgentResumeDaemonError, OSError, RuntimeError, ValueError) as exc:
                if not dry_run:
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
            if not dry_run and (fresh or counts_changed or emitted_this_tick or state.pending_wakes != prev_pending):
                _save_resume_daemon_state(state_file, config.scratchpad_id, state)
    finally:
        if codex is not None:
            codex.stop()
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
    parser.add_argument("--no-state-file", action="store_true", help="Disable state-file persistence.")
    parser.add_argument("--interval", type=float, default=DEFAULT_POLL_INTERVAL_S, help=f"Seconds between polls (default: {DEFAULT_POLL_INTERVAL_S}).")
    parser.add_argument(
        "--alert-after-errors",
        type=int,
        default=DEFAULT_ALERT_AFTER_ERRORS,
        help=f"Alert nn-leader once after this many consecutive failed poll ticks while continuing to retry (default: {DEFAULT_ALERT_AFTER_ERRORS}).",
    )
    parser.add_argument("--once", action="store_true", help="Run one check pass and exit 0.")
    parser.add_argument(
        "--dry-run", action="store_true", help="Check inputs and report planned wakes without starting tmux sessions, alerting, or writing state."
    )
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
        alerter = make_resume_daemon_alerter(nn_gdocs_bin, config.nn_gdocs_account, config.scratchpad_id, run=run, err=err)
        codex_poster = make_scratchpad_poster(nn_gdocs_bin, config.nn_gdocs_account, config.scratchpad_id, sender=CODEX_REVIEW_SENDER, run=run)
        effective_state_file = None if args.no_state_file else args.state_file
        return run_named_agent_resume_daemon(
            config=config,
            read_scratchpad=reader,
            run=run,
            alert=alerter,
            post_codex_review=codex_poster,
            interval=args.interval,
            alert_after_errors=args.alert_after_errors,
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
        if alerter is not None and not args.dry_run:
            try:
                alerter("Resume daemon fatal error", msg)
            except Exception as alert_exc:  # noqa: BLE001 - best-effort alert on fatal exit
                print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: warning: fatal alert failed: {_one_line(alert_exc)}", file=err, flush=True)
        return 2
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary (NN How to Write a Tool §3)
        msg = f"unexpected error ({type(exc).__name__}): {_one_line(exc)}"
        print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: {msg}", file=err, flush=True)
        print(json.dumps({"kind": "error", "output_state": "error", "reasons": [msg]}, ensure_ascii=False), file=out, flush=True)
        if alerter is not None and not args.dry_run:
            try:
                alerter("Resume daemon unexpected error", msg)
            except Exception as alert_exc:  # noqa: BLE001 - best-effort alert on fatal exit
                print(f"{NAMED_AGENT_RESUME_DAEMON_TOOL_NAME}: warning: fatal alert failed: {_one_line(alert_exc)}", file=err, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(run_named_agent_resume_daemon_cli())
