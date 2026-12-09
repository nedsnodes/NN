"""Run the named-agent lifecycle live test: start, park with a late entry, park, resume, hand off, park.

Usage (on ned-box):
    uv run --project ~/NN python -m nn.live_tests.named_agent_lifecycle_live_test --config ~/.config/nn-agents/nn-agents__test.json [--sha SHA] [--dry-run]

Plain code drives a real trial agent (a name ending in -trial) through every lifecycle step and judges each
step only by what it can observe: tmux sessions and their pane PIDs, hello entries on the test scratchpad,
the park helper's log, and the trial agent's state doc. No model runs the steps or reads the results; the
trial agent is only the subject, and its worktree's .claude/settings.local.json must pin it to Haiku.

Isolation (NN Test Systems__hld §4.4): every NN tool runs from the dedicated checkout ~/NN-test, moved to the
SHA under test (default: origin/main); the test config (--config) names a test Drive folder and test
scratchpad, which the trial agent's park, its helper and the resume daemon all use; the resume daemon runs
--once with its own state file; one run at a time (a lock file); teardown kills tmux sessions NAME and
NAME-park whatever happens; the whole run stops after 30 minutes.

The driver plays nn-leader's part on the test scratchpad. Before each park or hand-off it rewrites the first
line of the trial agent's state doc (Status and cursor) itself, then posts an entry asking the agent to run
the exact named_agent_park command, so the agent only runs a command it was given.

Results: one JSON line per run appended to ~/.local/state/nn-tests/named_agent_lifecycle.jsonl, and a
last-run stamp. On fail or no_answer, an alert file in ~/.local/state/nn-tests/alerts/ and one entry addressed
to nn-leader on the shared scratchpad (from ~/.config/nn-agents/nn-agents.json). On pass, nobody is told.

Output is one JSON object on stdout. output_state: "pass" (every step passed), "fail" (a step failed: NN's
code or setup is wrong), "no_answer" (something outside was unavailable, such as Drive or git fetch, so no
verdict), "busy" (another run holds the lock; nothing was done) or "error" (bad inputs, or the driver itself
crashed). Exit 0 for pass, 1 for fail, 2 otherwise. --dry-run runs the preflight checks only, starts nothing
and posts nothing.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from nn.named_agents.named_agent_park import (
    NAMED_AGENT_PARK_COMMAND_TIMEOUT_S,
    NAMED_AGENT_PARK_HELPER_DELAY_S,
    NAMED_AGENT_PARK_HELPER_SUFFIX,
    NAMED_AGENT_PARK_KILL_WAIT_S,
    SCRATCHPAD_ENTRY_ARROW_PATTERN,
    SCRATCHPAD_ENTRY_HEADER_PATTERN,
    STATE_DOC_TITLE_TEMPLATE,
)

LIVE_TEST_TOOL_NAME = "named_agent_lifecycle_live_test"
LIVE_TEST_SUITE = "named_agent_lifecycle"
LIVE_TEST_SENDER = "named-agent-lifecycle-live-test"
# Headers have minute resolution, so the late entry needs its own sender: with the request's sender, a late entry
# posted in the same minute would have the same header as the cursor, and named_agent_park would never see it as late.
LIVE_TEST_LATE_SENDER = "named-agent-lifecycle-live-test-late"
LIVE_TEST_NAME_SUFFIX = "-trial"
LIVE_TEST_EXIT_CODES = {"pass": 0, "fail": 1}
LIVE_TEST_RUN_TIMEOUT_S = 30 * 60
LIVE_TEST_HELLO_TIMEOUT_S = 120
# The park helper's own budget (delay, kill wait) plus one command timeout of slack (HLD §4.2).
LIVE_TEST_SESSION_END_TIMEOUT_S = NAMED_AGENT_PARK_HELPER_DELAY_S + NAMED_AGENT_PARK_KILL_WAIT_S + NAMED_AGENT_PARK_COMMAND_TIMEOUT_S
# How long the agent may take to read a request entry and run named_agent_park: its watcher polls every 60 s.
LIVE_TEST_PARK_REQUEST_TIMEOUT_S = 180
# After a clean park, how long the driver waits to be sure nothing restarts NAME.
LIVE_TEST_STAYS_PARKED_S = 30
LIVE_TEST_POLL_S = 5
LIVE_TEST_ALERT_RECIPIENT = "nn-leader"
LIVE_TEST_TRIAL_MODEL = "haiku"

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class LiveTestPaths:
    """Every path the live test reads or writes; tests point these at a temporary folder."""

    checkout: Path = field(default_factory=lambda: Path.home() / "NN-test")
    worktrees_folder: Path = field(default_factory=lambda: Path.home() / "NN-worktrees")
    results_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-tests")
    park_log_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-agents")
    alert_config: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents" / "nn-agents.json")
    instructions_folder: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents")
    nn_gdocs: Path = field(default_factory=lambda: Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs")

    def worktree(self, name: str) -> Path:
        return self.worktrees_folder / name

    def results(self) -> Path:
        return self.results_folder / f"{LIVE_TEST_SUITE}.jsonl"

    def last_run_stamp(self) -> Path:
        return self.results_folder / f"{LIVE_TEST_SUITE}.last-run"

    def lock(self) -> Path:
        return self.results_folder / f"{LIVE_TEST_SUITE}.lock"

    def alerts_folder(self) -> Path:
        return self.results_folder / "alerts"

    def instructions(self, name: str) -> Path:
        return self.instructions_folder / f"{name}__instructions.md"

    def park_log(self, name: str) -> Path:
        return self.park_log_folder / f"{name}{NAMED_AGENT_PARK_HELPER_SUFFIX}.log"


@dataclass(frozen=True)
class LiveTestSettings:
    name: str
    account: str
    docs_account: str
    config: Path
    sha: str | None


@dataclass(frozen=True)
class Clock:
    """Monotonic time and sleep, injected so tests run instantly."""

    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


class LiveTestStepFailed(Exception):
    """A step's pass condition was not met: NN's code or setup is wrong ($fail)."""


class LiveTestNoAnswer(Exception):
    """Something outside NN was unavailable, so the step could not reach a verdict ($no_answer)."""


class LiveTestInputError(Exception):
    """The driver's own inputs are missing or unusable; nothing was started."""


class LiveTestBusy(Exception):
    """Another run holds the lock."""


@dataclass
class LiveTestRun:
    """One run's progress: what the driver did and saw, for the results line and the report."""

    settings: LiveTestSettings
    paths: LiveTestPaths
    run: Runner
    clock: Clock
    folder_id: str = ""
    scratchpad_id: str = ""
    state_doc_id: str = ""
    deadline: float = 0.0
    timings: dict[str, float] = field(default_factory=dict)
    step: str = "preflight"
    sha: str = ""

    # --- outside programs -------------------------------------------------

    def command(
        self, command: list[str], *, timeout: float = NAMED_AGENT_PARK_COMMAND_TIMEOUT_S, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess:
        try:
            return self.run(command, capture_output=True, text=True, timeout=timeout, env=env)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise LiveTestNoAnswer(f"{command[0]} failed to run: {error}") from error

    def nn_tool(self, module: str, arguments: list[str], *, timeout: float = 120) -> subprocess.CompletedProcess:
        """Run an NN tool from the checkout under test, never from ~/NN."""
        return self.command(["uv", "run", "--project", str(self.paths.checkout), "python", "-m", module, *arguments], timeout=timeout)

    def nn_gdocs(self, arguments: list[str]) -> dict:
        completed = self.command([str(self.paths.nn_gdocs), "--account", self.settings.docs_account, *arguments], timeout=120)
        if completed.returncode == 1:  # not found or refused: the test setup is wrong, not an outage
            raise LiveTestStepFailed(f"nn-gdocs {arguments[0]} found nothing or refused (exit 1): {completed.stderr.strip()[-300:]}")
        if completed.returncode != 0:
            raise LiveTestNoAnswer(f"nn-gdocs {arguments[0]} exited {completed.returncode}: {completed.stderr.strip()[-300:]}")
        try:
            return json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            raise LiveTestNoAnswer(f"nn-gdocs {arguments[0]} printed no JSON") from error

    def session_pane(self, session: str) -> tuple[str, str] | None:
        """(pane PID, current command) of session's first pane, or None if the session doesn't exist."""
        listed = self.command(["tmux", "list-panes", "-t", f"={session}", "-F", "#{pane_pid} #{pane_current_command}"])
        if listed.returncode != 0 or not listed.stdout.strip():
            return None
        pid, _, current = listed.stdout.strip().splitlines()[0].partition(" ")
        return pid, current

    def session_exists(self, session: str) -> bool:
        return self.command(["tmux", "has-session", "-t", f"={session}"]).returncode == 0

    # --- scratchpad and state doc ------------------------------------------

    def scratchpad_entries(self) -> list[tuple[str, str, list[str]]]:
        """(header, sender, recipients) for every dated entry on the test scratchpad."""
        text = self.nn_gdocs(["read", self.scratchpad_id]).get("text", "")
        entries = []
        for line in text.splitlines():
            match = SCRATCHPAD_ENTRY_HEADER_PATTERN.match(line.strip())
            if not match:
                continue
            parts = SCRATCHPAD_ENTRY_ARROW_PATTERN.split(match.group("participants").strip(), maxsplit=1)
            recipients = [r.strip().lower() for r in parts[1].split(",") if r.strip()] if len(parts) == 2 else []
            entries.append((match.group("header"), parts[0].strip().lower(), recipients))
        return entries

    def hellos(self) -> int:
        """How many entries the trial agent has sent; a new one after a start is its hello."""
        me = self.settings.name.lower()
        return sum(1 for _, sender, _ in self.scratchpad_entries() if sender == me)

    def post(self, body: str, sender: str = LIVE_TEST_SENDER) -> str:
        posted = self.nn_gdocs(["entry-post", self.scratchpad_id, "--from", sender, "--to", self.settings.name, body])
        header = posted.get("header")
        if not isinstance(header, str) or not header:
            raise LiveTestNoAnswer("nn-gdocs entry-post printed no header")
        return header

    def write_state_line(self, status: str, cursor: str) -> None:
        """Rewrite the trial agent's state doc so named_agent_park's checks pass for this step."""
        revision = self.nn_gdocs(["read", self.state_doc_id]).get("revision_id", "")
        stamp = time.strftime("%Y-%m-%d %H:%M %Z")
        text = (
            f"Index: test folder · Owner: {LIVE_TEST_SENDER} · Status: #placeholder · #edit\n\n"
            f"Last updated: {stamp} · Status: {status} · Last scratchpad entry handled: {cursor}\n\n"
            f"Written by {LIVE_TEST_TOOL_NAME}; the trial agent never edits it."
        )
        self.nn_gdocs(["edit-replace-all", self.state_doc_id, "--text", text, "--expected-revision-id", revision])

    def state_line(self) -> str:
        text = self.nn_gdocs(["read", self.state_doc_id]).get("text", "")
        return next((line for line in text.splitlines() if line.startswith("Last updated:")), "")

    # --- waiting ----------------------------------------------------------

    def wait_until(self, what: str, check: Callable[[], bool], timeout: float) -> float:
        """Poll check until it holds; return the seconds it took. Past timeout or the run deadline, the step fails."""
        start = self.clock.now()
        while True:
            if check():
                return round(self.clock.now() - start, 1)
            now = self.clock.now()
            if now - start >= timeout:
                raise LiveTestStepFailed(f"{what}: not seen within {timeout}s")
            if now >= self.deadline:
                raise LiveTestStepFailed(f"{what}: the run's {LIVE_TEST_RUN_TIMEOUT_S}s limit ran out")
            self.clock.sleep(LIVE_TEST_POLL_S)

    def park_command(self, *, hand_off: bool) -> str:
        command = (
            f"uv run --project {self.paths.checkout} python -m nn.named_agents.named_agent_park "
            f"{self.settings.name} {self.settings.account} --docs-account {self.settings.docs_account} --config {self.settings.config}"
        )
        return command + (" --hand-off" if hand_off else "")


# --- preflight ---------------------------------------------------------------


def read_live_test_config(path: Path, name: str) -> dict:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LiveTestInputError(f"can't read the test config {path} ({error}); create it per NN Test Systems__hld §4.4") from error
    if not isinstance(config, dict):
        raise LiveTestInputError(f"the test config {path} holds a JSON {type(config).__name__}, not an object")
    missing = [key for key in ("folder_id", "scratchpad_id") if not isinstance(config.get(key), str) or not config[key]]
    if missing:
        raise LiveTestInputError(f"the test config {path} lacks {missing}; they name the test Drive folder and test scratchpad")
    agents = config.get("agents")
    if not isinstance(agents, dict) or name not in agents:
        raise LiveTestInputError(f"the test config {path} has no agents[{name!r}], so the resume daemon would never wake {name}")
    return config


def read_alert_scratchpad_id(path: Path) -> str:
    config = json.loads(path.read_text(encoding="utf-8"))
    scratchpad_id = config.get("scratchpad_id") if isinstance(config, dict) else None
    if not isinstance(scratchpad_id, str) or not scratchpad_id:
        raise ValueError(f"{path} has no scratchpad_id")
    return scratchpad_id


def run_live_test_preflight(live: LiveTestRun, *, dry_run: bool) -> list[str]:
    """Check every input and move the checkout to the SHA under test; return the planned steps."""
    settings, paths = live.settings, live.paths
    if not settings.name.endswith(LIVE_TEST_NAME_SUFFIX):
        raise LiveTestInputError(f"{settings.name!r} doesn't end in {LIVE_TEST_NAME_SUFFIX!r}; live tests only drive trial agents, never real ones")
    config = read_live_test_config(settings.config, settings.name)
    live.folder_id, live.scratchpad_id = config["folder_id"], config["scratchpad_id"]
    try:
        alert_scratchpad = read_alert_scratchpad_id(paths.alert_config)
    except (OSError, ValueError) as error:
        raise LiveTestInputError(f"can't read the alert scratchpad from {paths.alert_config} ({error})") from error
    if alert_scratchpad == live.scratchpad_id:
        raise LiveTestInputError(f"the test config's scratchpad_id is the shared scratchpad from {paths.alert_config}; give the test its own scratchpad")
    try:
        instructions = paths.instructions(settings.name).read_text(encoding="utf-8")
    except OSError as error:
        raise LiveTestInputError(f"can't read the trial instructions {paths.instructions(settings.name)} ({error})") from error
    if live.scratchpad_id not in instructions or alert_scratchpad in instructions:
        raise LiveTestInputError(
            f"{paths.instructions(settings.name)} must name the test scratchpad {live.scratchpad_id} and never the shared one "
            f"{alert_scratchpad}, or the trial agent's watcher and hello land on the shared scratchpad"
        )
    worktree = paths.worktree(settings.name)
    if not worktree.is_dir():
        raise LiveTestInputError(f"no trial worktree {worktree}; create it per NN Named Agent Lifecycle__hld (Create)")
    model_settings = worktree / ".claude" / "settings.local.json"
    try:
        model = json.loads(model_settings.read_text(encoding="utf-8")).get("model")
    except (OSError, ValueError, AttributeError):
        model = None
    if model != LIVE_TEST_TRIAL_MODEL:
        raise LiveTestInputError(
            f'{model_settings} must hold {{"model": "{LIVE_TEST_TRIAL_MODEL}"}}, so every trial session runs on the cheap model; '
            f'write it with: mkdir -p {worktree / ".claude"} && echo \'{{"model": "{LIVE_TEST_TRIAL_MODEL}"}}\' > {model_settings}'
        )
    if not (paths.checkout / ".git").exists():
        raise LiveTestInputError(f"no test checkout {paths.checkout}; create it with: git clone https://github.com/nedsnodes/NN.git {paths.checkout}")
    for session in (settings.name, f"{settings.name}{NAMED_AGENT_PARK_HELPER_SUFFIX}"):
        if live.session_exists(session):
            raise LiveTestInputError(
                f"tmux session {session} is already running; a run left it behind or someone is using it. Kill it: tmux kill-session -t ={session}"
            )
    if not dry_run:  # a dry run writes nothing, so it checks the checkout where it stands
        move_live_test_checkout(live)
    live.sha = live.command(["git", "-C", str(paths.checkout), "rev-parse", "HEAD"]).stdout.strip()
    started = live.nn_tool("nn.named_agents.named_agent_start", [settings.name, settings.account, "--dry-run"])
    try:
        start_check = json.loads(started.stdout)
    except json.JSONDecodeError:
        start_check = {}
    if start_check.get("output_state") != "started":
        raise LiveTestInputError(
            f"named_agent_start --dry-run says {start_check.get('output_state')!r}: {start_check.get('reasons') or started.stderr.strip()[-300:]}"
        )
    if start_check.get("presets_needed"):
        raise LiveTestInputError(
            f"named_agent_start would write ~/.claude.json for {settings.name}; unattended runs must never write it. "
            f"Start {settings.name} once by hand (named_agent_start {settings.name} {settings.account}), then kill it, and run again"
        )
    title = STATE_DOC_TITLE_TEMPLATE.format(name=settings.name)
    ids = [f["id"] for f in live.nn_gdocs(["list-folder", live.folder_id]).get("files", []) if f.get("name") == title]
    if len(ids) != 1:
        raise LiveTestInputError(f"found {len(ids)} docs titled {title!r} in the test folder {live.folder_id}; expected exactly one")
    live.state_doc_id = ids[0]
    return [
        f"start {settings.name} on {live.sha[:12]} and wait for its hello",
        "ask it to park, post a late entry while the park helper waits, and wait for the restart and a new hello",
        "ask it to park; check it stays parked",
        "post an entry and run named_agent_resume_daemon --once; wait for the wake and a new hello",
        "ask it to hand off; wait for a new session and a new hello",
        "ask it to park; check its state doc says parked",
    ]


def move_live_test_checkout(live: LiveTestRun) -> None:
    """Fetch, detach the test checkout at the SHA under test, and sync its venv; never touches ~/NN."""
    checkout_folder = str(live.paths.checkout)
    fetch = live.command(["git", "-C", checkout_folder, "fetch", "--quiet", "origin"], timeout=120)
    if fetch.returncode != 0:
        raise LiveTestNoAnswer(f"git fetch in {checkout_folder} failed: {fetch.stderr.strip()[-300:]}")
    target = live.settings.sha or "origin/main"
    checkout = live.command(["git", "-C", checkout_folder, "checkout", "--quiet", "--detach", target])
    if checkout.returncode != 0:
        raise LiveTestInputError(f"can't check out {target} in {checkout_folder}: {checkout.stderr.strip()[-300:]}")
    sync = live.command(["uv", "sync", "--quiet", "--project", checkout_folder], timeout=300)
    if sync.returncode != 0:
        raise LiveTestNoAnswer(f"uv sync in {checkout_folder} failed: {sync.stderr.strip()[-300:]}")


# --- steps -------------------------------------------------------------------


def run_live_test_start(live: LiveTestRun) -> None:
    live.step = "start"
    before = live.hellos()
    started = live.nn_tool("nn.named_agents.named_agent_start", [live.settings.name, live.settings.account])
    try:
        output = json.loads(started.stdout)
    except json.JSONDecodeError:
        output = {}
    if output.get("output_state") != "started":
        raise LiveTestStepFailed(
            f"named_agent_start printed {output.get('output_state')!r}, expected 'started': {output.get('reasons') or started.stderr.strip()[-300:]}"
        )
    pane = live.session_pane(live.settings.name)
    if pane is None:
        raise LiveTestStepFailed(f"named_agent_start said started, but tmux session {live.settings.name} doesn't exist")
    live.timings["start_hello_s"] = live.wait_until(f"a hello from {live.settings.name}", lambda: live.hellos() > before, LIVE_TEST_HELLO_TIMEOUT_S)
    check_live_test_claude_alive(live)


def check_live_test_claude_alive(live: LiveTestRun) -> str:
    pane = live.session_pane(live.settings.name)
    if pane is None or pane[1] != "claude":
        raise LiveTestStepFailed(f"tmux session {live.settings.name} should be running claude, but its pane runs {pane[1] if pane else 'nothing (no session)'}")
    return pane[0]


def request_live_test_park(live: LiveTestRun, *, hand_off: bool, step: str) -> None:
    """Write the state line for this request, post it, and wait until the agent has started its park helper."""
    status = "active" if hand_off else "parked"
    verb = "Hand off" if hand_off else "Park"
    command = live.park_command(hand_off=hand_off)
    # The request names itself as the cursor, so a park helper treats only entries after it as late.
    header = live.post(
        f"{verb} now. Your state doc is already updated. Run exactly this command, then end your turn; if it prints "
        f"not_ready_to_park, wait 10 seconds and run it once more. Command: `{command}`"
    )
    live.write_state_line(status, header)
    helper = f"{live.settings.name}{NAMED_AGENT_PARK_HELPER_SUFFIX}"
    live.timings[f"{step}_helper_started_s"] = live.wait_until(
        f"park helper session {helper} (the agent didn't run named_agent_park, or it refused; see the trial session)",
        lambda: live.session_exists(helper),
        LIVE_TEST_PARK_REQUEST_TIMEOUT_S,
    )


def check_live_test_park_log(live: LiveTestRun, offset: int) -> None:
    log = live.paths.park_log(live.settings.name)
    try:
        new = log.read_text(encoding="utf-8")[offset:]
    except OSError:
        new = ""
    failed = [line for line in new.splitlines() if "FAILED" in line]
    if failed:
        raise LiveTestStepFailed(f"the park log {log} shows a failure: {failed[0]}")


def park_log_size(live: LiveTestRun) -> int:
    try:
        return len(live.paths.park_log(live.settings.name).read_text(encoding="utf-8"))
    except OSError:
        return 0


def run_live_test_late_entry(live: LiveTestRun) -> None:
    live.step = "late_entry"
    old_pid = check_live_test_claude_alive(live)
    offset = park_log_size(live)
    before = live.hellos()
    request_live_test_park(live, hand_off=False, step="late_entry")
    live.post("Late entry: this arrived after your park request. When you start again, post your hello and wait.", sender=LIVE_TEST_LATE_SENDER)
    name = live.settings.name
    live.timings["late_entry_restart_s"] = live.wait_until(
        f"a new {name} session after the late entry",
        lambda: (pane := live.session_pane(name)) is not None and pane[0] != old_pid,
        LIVE_TEST_SESSION_END_TIMEOUT_S + LIVE_TEST_HELLO_TIMEOUT_S,
    )
    before = live.hellos()  # only the new session's entries count, not a reply from the parked one
    live.timings["late_entry_hello_s"] = live.wait_until(f"a hello from the restarted {name}", lambda: live.hellos() > before, LIVE_TEST_HELLO_TIMEOUT_S)
    check_live_test_claude_alive(live)
    check_live_test_park_log(live, offset)


def run_live_test_park(live: LiveTestRun, step: str) -> None:
    live.step = step
    old_pid = check_live_test_claude_alive(live)
    offset = park_log_size(live)
    request_live_test_park(live, hand_off=False, step=step)
    name = live.settings.name
    # Ended means the parked session's pane is gone; a wrongful restart can replace it between two polls.
    live.timings[f"{step}_session_ended_s"] = live.wait_until(
        f"tmux session {name} to end", lambda: (pane := live.session_pane(name)) is None or pane[0] != old_pid, LIVE_TEST_SESSION_END_TIMEOUT_S
    )
    helper = f"{name}{NAMED_AGENT_PARK_HELPER_SUFFIX}"
    live.wait_until(f"park helper {helper} to finish", lambda: not live.session_exists(helper), LIVE_TEST_SESSION_END_TIMEOUT_S)
    live.clock.sleep(LIVE_TEST_STAYS_PARKED_S)
    if live.session_exists(name):
        raise LiveTestStepFailed(f"{name} started again after a clean park, with no entry addressed to it")
    check_live_test_park_log(live, offset)


def run_live_test_resume(live: LiveTestRun, state_file: Path) -> None:
    live.step = "resume"
    daemon = ["--once", "--config", str(live.settings.config), "--state-file", str(state_file), "--account", live.settings.docs_account]
    # The first pass records every entry already there as seen, so only the wake entry below counts as new.
    seeded = live.nn_tool("nn.named_agents.named_agent_resume_daemon", daemon)
    if seeded.returncode != 0:
        raise LiveTestStepFailed(f"named_agent_resume_daemon --once (first pass) exited {seeded.returncode}: {seeded.stderr.strip()[-300:]}")
    before = live.hellos()
    live.post("Wake up: the resume daemon should start you for this entry. Post your hello and wait.")
    woke = live.nn_tool("nn.named_agents.named_agent_resume_daemon", daemon, timeout=300)
    if woke.returncode != 0:
        raise LiveTestStepFailed(f"named_agent_resume_daemon --once exited {woke.returncode}: {woke.stderr.strip()[-300:]}")
    name = live.settings.name
    if not live.session_exists(name):
        raise LiveTestStepFailed(f"named_agent_resume_daemon --once finished, but tmux session {name} isn't running: {woke.stdout.strip()[-300:]}")
    live.timings["resume_hello_s"] = live.wait_until(
        f"a hello from {name} after the resume daemon's wake", lambda: live.hellos() > before, LIVE_TEST_HELLO_TIMEOUT_S
    )
    check_live_test_claude_alive(live)


def run_live_test_hand_off(live: LiveTestRun) -> None:
    live.step = "hand_off"
    old_pid = check_live_test_claude_alive(live)
    offset = park_log_size(live)
    before = live.hellos()
    request_live_test_park(live, hand_off=True, step="hand_off")
    name = live.settings.name
    live.timings["hand_off_new_session_s"] = live.wait_until(
        f"a new {name} session after the hand-off",
        lambda: (pane := live.session_pane(name)) is not None and pane[0] != old_pid,
        LIVE_TEST_SESSION_END_TIMEOUT_S + LIVE_TEST_HELLO_TIMEOUT_S,
    )
    before = live.hellos()  # only the new session's entries count, not a reply from the old one
    live.timings["hand_off_hello_s"] = live.wait_until(f"a hello from {name} after the hand-off", lambda: live.hellos() > before, LIVE_TEST_HELLO_TIMEOUT_S)
    check_live_test_claude_alive(live)
    check_live_test_park_log(live, offset)


def run_live_test_cleanup_check(live: LiveTestRun) -> None:
    live.step = "cleanup"
    line = live.state_line()
    if "Status: parked" not in line:
        raise LiveTestStepFailed(f"the trial state doc should say 'Status: parked' after the last park, but its line is: {line!r}")


def teardown_live_test(live: LiveTestRun) -> list[str]:
    """Kill NAME and NAME-park whatever happened, so no orphaned claude session keeps spending; return any session that survived."""
    survivors = []
    for session in (f"{live.settings.name}{NAMED_AGENT_PARK_HELPER_SUFFIX}", live.settings.name):
        try:
            live.run(["tmux", "kill-session", "-t", f"={session}"], capture_output=True, text=True, timeout=NAMED_AGENT_PARK_COMMAND_TIMEOUT_S)
            if (
                live.run(["tmux", "has-session", "-t", f"={session}"], capture_output=True, text=True, timeout=NAMED_AGENT_PARK_COMMAND_TIMEOUT_S).returncode
                == 0
            ):
                survivors.append(session)
        except (OSError, subprocess.TimeoutExpired):
            survivors.append(session)
    return survivors


# --- the run -----------------------------------------------------------------


@contextmanager
def hold_live_test_lock(paths: LiveTestPaths) -> Iterator[None]:
    paths.results_folder.mkdir(parents=True, exist_ok=True)
    with paths.lock().open("w", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise LiveTestBusy(f"another {LIVE_TEST_TOOL_NAME} run holds {paths.lock()}; let it finish") from error
        yield


def run_named_agent_lifecycle_live_test(settings: LiveTestSettings, paths: LiveTestPaths, run: Runner, clock: Clock, *, dry_run: bool) -> dict:
    """Run the suite and return the output object (also the results line). Raises LiveTestBusy if locked."""
    live = LiveTestRun(settings=settings, paths=paths, run=run, clock=clock)
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    output: dict = {
        "output_state": "error",
        "suite": LIVE_TEST_SUITE,
        "name": settings.name,
        "config": str(settings.config),
        "dry_run": dry_run,
        "started_at": started_at,
        "reasons": [],
        "warnings": [],
    }
    with hold_live_test_lock(paths):
        live.deadline = clock.now() + LIVE_TEST_RUN_TIMEOUT_S
        sessions_started = False
        try:
            planned = run_live_test_preflight(live, dry_run=dry_run)
            output["sha"] = live.sha
            if dry_run:
                output.update(output_state="pass", changed=True, planned_actions=planned)
                return output
            sessions_started = True
            with tempfile.TemporaryDirectory(prefix="nn-lifecycle-resume-") as folder:
                run_live_test_start(live)
                run_live_test_late_entry(live)
                run_live_test_park(live, "park")
                run_live_test_resume(live, Path(folder) / "resume-daemon-state.json")
                run_live_test_hand_off(live)
                run_live_test_park(live, "final_park")
                run_live_test_cleanup_check(live)
            output.update(output_state="pass")
        except LiveTestStepFailed as error:
            output.update(output_state="fail", failed_step=live.step, reasons=[str(error)])
        except LiveTestNoAnswer as error:
            output.update(output_state="no_answer", failed_step=live.step, reasons=[str(error)])
        except LiveTestInputError as error:
            output.update(output_state="error", failed_step=live.step, reasons=[str(error)])
        finally:
            if sessions_started:
                survivors = teardown_live_test(live)
                if survivors:
                    output["warnings"].append(f"teardown couldn't kill tmux sessions {survivors}; kill them by hand: tmux kill-session -t =SESSION")
            output["timings"] = live.timings
            output["sha"] = live.sha
        return output


def record_live_test_result(output: dict, paths: LiveTestPaths, run: Runner, docs_account: str) -> None:
    """Append the results line and stamp; on fail or no_answer, write an alert file and tell nn-leader."""
    paths.results_folder.mkdir(parents=True, exist_ok=True)
    with paths.results().open("a", encoding="utf-8") as results:
        results.write(json.dumps(output) + "\n")
    paths.last_run_stamp().write_text(output["started_at"] + "\n", encoding="utf-8")
    if output["output_state"] not in ("fail", "no_answer", "error"):
        return
    paths.alerts_folder().mkdir(parents=True, exist_ok=True)
    alert = paths.alerts_folder() / f"{LIVE_TEST_SUITE}-{output['started_at'].replace(':', '')}.json"
    alert.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    kind = {
        "fail": "FAILED",
        "no_answer": "could not reach a verdict (no_answer: something outside NN was unavailable, so this is not a code regression)",
        "error": "could not run (error: its inputs or setup on ned-box are broken)",
    }[output["output_state"]]
    body = (
        f"Live test {LIVE_TEST_SUITE} {kind} on {output.get('sha', '')[:12] or 'an unknown SHA'}, at step {output.get('failed_step')}: "
        f"{'; '.join(output['reasons'])}. Results: {paths.results()}. Alert file: {alert}. Park log: {paths.park_log(output['name'])}. "
        f"Rerun by hand on ned-box: uv run --project ~/NN python -m nn.live_tests.named_agent_lifecycle_live_test --config {output['config']}"
    )
    try:
        scratchpad = read_alert_scratchpad_id(paths.alert_config)
        posted = run(
            [str(paths.nn_gdocs), "--account", docs_account, "entry-post", scratchpad, "--from", LIVE_TEST_SENDER, "--to", LIVE_TEST_ALERT_RECIPIENT, body],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if posted.returncode != 0:
            output["warnings"].append(f"couldn't post the alert to {LIVE_TEST_ALERT_RECIPIENT} (nn-gdocs exit {posted.returncode}); it is in {alert}")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        output["warnings"].append(f"couldn't post the alert to {LIVE_TEST_ALERT_RECIPIENT} ({error}); it is in {alert}")


def build_named_agent_lifecycle_live_test_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"uv run --project ~/NN python -m nn.live_tests.{LIVE_TEST_TOOL_NAME}",
        allow_abbrev=False,
        description=(
            "Exit 0 if every lifecycle step passed (with --dry-run: if the preflight checks passed), 1 if a step failed, "
            "2 if it could not reach a verdict. Runs the named-agent lifecycle live test against a trial agent on ned-box."
        ),
    )
    parser.add_argument(
        "--config", type=lambda a: Path(a).expanduser().absolute(), required=True, help="the test config, e.g. ~/.config/nn-agents/nn-agents__test.json"
    )
    parser.add_argument("--name", default="nn-lifecycle-trial", help="the trial agent's name; must end in -trial (default nn-lifecycle-trial)")
    parser.add_argument("--account", default="mac-claude", help="the trial agent's GitHub account (default mac-claude)")
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account (default claude)")
    parser.add_argument("--sha", help="the commit to test (default: origin/main)")
    parser.add_argument("--dry-run", action="store_true", help="run the preflight checks only; start nothing, post nothing, record nothing")
    return parser


def print_live_test_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{LIVE_TEST_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return LIVE_TEST_EXIT_CODES.get(output["output_state"], 2)


def main(arguments: Sequence[str], paths: LiveTestPaths | None = None, run: Runner = subprocess.run, clock: Clock | None = None) -> int:
    paths = paths or LiveTestPaths()
    args = build_named_agent_lifecycle_live_test_parser().parse_args(arguments)
    settings = LiveTestSettings(name=args.name, account=args.account, docs_account=args.docs_account, config=args.config, sha=args.sha)
    try:
        output = run_named_agent_lifecycle_live_test(settings, paths, run, clock or Clock(), dry_run=args.dry_run)
    except LiveTestBusy as error:
        return print_live_test_output({"output_state": "busy", "suite": LIVE_TEST_SUITE, "changed": False, "reasons": [str(error)]}, f"busy: {error}")
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        reason = f"unexpected {type(error).__name__}: {error}. Check tmux ls for {args.name} and {args.name}-park and kill any left running"
        output = {
            "output_state": "error",
            "suite": LIVE_TEST_SUITE,
            "name": args.name,
            "config": str(args.config),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "changed": None,
            "reasons": [reason],
            "warnings": [],
        }
    if not args.dry_run:  # a crash is recorded too, so a timer run never fails silently
        try:
            record_live_test_result(output, paths, run, args.docs_account)
        except Exception as error:  # noqa: BLE001 - recording must never hide the verdict already reached
            output["warnings"].append(f"couldn't record the result under {paths.results_folder}: {error}")
    summary = None if output["output_state"] == "pass" else f"{output['output_state']}: {'; '.join(output['reasons'])}"
    return print_live_test_output(output, summary)


if __name__ == "__main__":
    sys.stderr.write(f"{LIVE_TEST_TOOL_NAME}: run it as a package: uv run --project ~/NN python -m nn.live_tests.{LIVE_TEST_TOOL_NAME} --config CONFIG\n")
    sys.exit(2)
