"""Park a named NN agent, or hand it off (park, then start a fresh session), as its last act.

Usage (the agent runs it as its last tool call, from any folder):
    uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park NAME GITHUB_ACCOUNT [--hand-off] [--config PATH] [--dry-run]

It checks, in plain code, and refuses unless every check passes:
  - NAME's tmux session is running and no park helper is ending it (NAME-park);
  - NAME's instructions file and GITHUB_ACCOUNT's token file exist, so the session can be started again;
  - the worktree ~/NN-worktrees/NAME has no uncommitted changes, and neither its HEAD nor any NAME/* branch has a
    commit missing from origin's branches and pull requests (other agents' branches in the shared repository don't count);
  - the first line of NAME's handoff doc ("NAME__handoff") says "Status: parked" (park) or
    "Status: active" (hand-off), and names the last scratchpad entry handled ("Last scratchpad entry
    handled: [HEADER]"), so a successor knows where to resume;
  - when parking, that header is on the scratchpad and no entry addressed to NAME follows it, so the live session
    handles (or at least records) every entry it has read, instead of the helper restarting it to reread them;
  - NAME isn't nn-leader, unless --hand-off: nn-leader hands off but never parks.
For an agent with session notes (named_agent_session_note.py), it skips the handoff doc and the scratchpad, here and in the helper.
Then it starts a helper tmux session, which outlives the agent. It waits up to 30 minutes for the
agent's turn to end (a message that arrived just before the
park keeps it working, and killing it then would lose the message; after 30 minutes it leaves the session running and
reports a failed park).

A park then keeps the session open until it has been quiet for NAMED_AGENT_PARK_QUIET_WAIT_S, because the next message
often comes within minutes and would cost a new start:
  - While it waits, the helper's session is called NAME-quiet-park, and messages reach NAME as usual. A new turn in NAME
    cancels the park: the helper sets the handoff doc back to "Status: active" and ends, and NAME parks again later.
    A turn that follows the parking turn with no pause that the helper can see counts as part of it, and doesn't cancel.
    Parking or handing off again first ends a helper that is still waiting, even if a check then refuses the new park.
  - After the quiet time the helper renames its session NAME-park, and named_agent_message_wake_hook then holds new
    messages. A message sent just before that may still be on its way, so the helper watches for 20 seconds more, and a
    new turn still cancels the park.
A hand-off has no quiet wait: its helper is called NAME-park from the start, and waits at least 20 seconds for the turn to end. The same goes for a park whose config
says "park_quiet_wait_s": 0, as the end_to_end_test's does.

To end NAME, the helper deletes its session record, so that the next start doesn't take this end for a crash (when a coder parks
with its context under its hand-off line, the helper marks the record as parked instead, so that the next start reopens the session), kills tmux session NAME, waits for it to be gone, and then
  - with --hand-off, starts NAME again as named_agent_start does, passing it the ended session's transcript, so that the
    new session can read what was said (named_agent_session_dialog.py);
  - without it, rereads the scratchpad (twice if a read fails) and starts NAME again if an entry addressed to it arrived after
    its last handled entry, so a message that raced the park isn't lost.
The helper logs to ~/.local/state/nn-agents/NAME-park.log and, if it fails, alerts a manager
(send_named_agent_alert) and, on macOS, shows a notification.

Drive IDs stay out of Git: the NN folder and scratchpad IDs come from ~/.config/nn-agents/nn-agents.json,
{"folder_id": "...", "scratchpad_id": "..."}, and optionally "park_quiet_wait_s", a whole number, 0 or more. --config PATH reads another file
instead (end_to_end_tests use a test config naming a test folder and scratchpad); the helper session gets the same --config, so its late-entry read uses the same scratchpad and
its failure alert goes only to a manager that this config lists.

Output is one JSON object on stdout: output_state "parking" or "handing_off" (the helper started),
"not_ready_to_park" (a check failed; reasons say what to fix; only a waiting helper was ended), or "error". warnings holds one line when
the handoff doc is longer than NAMED_AGENT_PARK_HANDOFF_DOC_WARNING_BYTES, which never stops a park. Exit 0 for parking or
handing_off, 1 for not_ready_to_park, 2 for error. --dry-run runs every check and starts nothing.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shlex
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import (
    CONTEXT_WINDOW_TOKENS,
    context_tokens_or_none,
    handoff_threshold,
    is_coder,
)
from nn.agent_systems.named_agents.named_agent_message_wake_hook import find_live_session
from nn.agent_systems.named_agents.named_agent_scratchpad_entries import (  # noqa: F401 - re-exported for named_agent_create and the lifecycle end_to_end_test
    HANDOFF_DOC_CURSOR_PATTERN,
    HANDOFF_DOC_STATUS_PATTERN,
    HANDOFF_DOC_TITLE_TEMPLATE,
    HORIZONTAL_RULE_PATTERN,
    NAMED_AGENT_NEVER_PARKS,
    NAMED_AGENT_PARK_HELPER_SUFFIX,
    NAMED_AGENT_RESUME_DAEMON_SENDER,
    SCRATCHPAD_ENTRY_ARROW_PATTERN,
    SCRATCHPAD_ENTRY_HEADER_PATTERN,
    find_handoff_doc_ids,
    find_scratchpad_entries_for,
    handoff_doc_first_body_line,
    is_scratchpad_cursor_usable,
)
from nn.agent_systems.named_agents.named_agent_session_note import add_session_list_line, does_agent_use_session_notes
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript, write_parked_session_record
from nn.agent_systems.named_agents.named_agent_start import (
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    NamedAgentStartPaths,
    build_argparse_type,
    check_named_agent_start_argument,
    check_named_agent_start_inputs,
    start_named_agent,
)
from nn.agent_systems.named_agents.send_named_agent_alert import ALERTS_LOG_NAME, start_named_agent_alert

NAMED_AGENT_PARK_TOOL_NAME = "named_agent_park"
NAMED_AGENT_PARK_MODULE = "nn.agent_systems.named_agents.named_agent_park"
NAMED_AGENT_PARK_COMMAND = f"uv run --project ~/NN python -m {NAMED_AGENT_PARK_MODULE}"
NAMED_AGENT_PARK_HELPER_FLAG = "--inside-helper"
NAMED_AGENT_PARK_EXIT_CODES = {"parking": 0, "handing_off": 0, "not_ready_to_park": 1}
NAMED_AGENT_PARK_HELPER_DELAY_S = 20
# How long a parked agent's session stays open for the next message. nn-agents.json's park_quiet_wait_s overrides it.
NAMED_AGENT_PARK_QUIET_WAIT_S = 600
NAMED_AGENT_PARK_QUIET_WAIT_CONFIG_KEY = "park_quiet_wait_s"
# The helper's tmux session while it waits. It ends in -park, so no agent can have this name.
NAMED_AGENT_QUIET_PARK_HELPER_SUFFIX = "-quiet-park"
NAMED_AGENT_PARK_BUSY_WAIT_S = 1800
NAMED_AGENT_PARK_STATUS_EDIT_ATTEMPTS = 3
SESSION_BUSY_STATUSES = ("busy", "waiting")  # waiting: its turn has stopped at a question
NAMED_AGENT_PARK_KILL_WAIT_S = 60
NAMED_AGENT_PARK_COMMAND_TIMEOUT_S = 30
NAMED_AGENT_PARK_FETCH_TIMEOUT_S = 120
# On 2026-12-26, 11 of 39 handoff docs were longer than this; the median had about 5,400 bytes.
NAMED_AGENT_PARK_HANDOFF_DOC_WARNING_BYTES = 12_000

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class NamedAgentParkPaths(NamedAgentStartPaths):
    """named_agent_start's paths plus the Drive-ID config, the running-session records and the nn-gdocs CLI."""

    config: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents" / "nn-agents.json")
    sessions_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "sessions")  # Claude Code's records of running sessions
    nn_gdocs: Path = field(default_factory=lambda: Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs")

    def log(self, name: str) -> Path:
        return self.state_folder / f"{name}-park.log"


class NamedAgentNotReadyToParkError(Exception):
    """A park check failed; the message says what to fix. Nothing was changed."""


class NamedAgentParkError(Exception):
    """An input or a called program was unusable, so the tool could not check or act."""


@dataclass
class NamedAgentParkChecks:
    status: str
    cursor: str
    reasons: list[str]
    warnings: list[str] = field(default_factory=list)


def read_named_agent_park_config(paths: NamedAgentParkPaths) -> dict[str, str]:
    try:
        config = json.loads(paths.config.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise NamedAgentParkError(
            f'can\'t read {paths.config} ({error}); it must hold {{"folder_id": ..., "scratchpad_id": ...}} from NN Working Docs'
        ) from error
    if not isinstance(config, dict):
        raise NamedAgentParkError(
            f'{paths.config} holds a JSON {type(config).__name__}, not an object; it must hold {{"folder_id": ..., "scratchpad_id": ...}}'
        )
    missing = [key for key in ("folder_id", "scratchpad_id") if not isinstance(config.get(key), str) or not config[key]]
    if missing:
        raise NamedAgentParkError(f"{paths.config} lacks {missing}; copy the IDs from NN Working Docs")
    return config


def read_named_agent_park_quiet_wait_s(paths: NamedAgentParkPaths) -> int:
    quiet_wait_s = read_named_agent_park_config(paths).get(NAMED_AGENT_PARK_QUIET_WAIT_CONFIG_KEY, NAMED_AGENT_PARK_QUIET_WAIT_S)
    if type(quiet_wait_s) is not int or quiet_wait_s < 0:  # not isinstance: true and false are ints in Python
        raise NamedAgentParkError(
            f"{paths.config}: {NAMED_AGENT_PARK_QUIET_WAIT_CONFIG_KEY} is {quiet_wait_s!r}; it must be a whole number of seconds, 0 or more"
        )
    return quiet_wait_s


def run_named_agent_park_command(command: list[str], run: Runner, *, timeout: float = NAMED_AGENT_PARK_COMMAND_TIMEOUT_S) -> subprocess.CompletedProcess:
    """Run tmux or git with a timeout; a missing program or a hang is a NamedAgentParkError, not a crash."""
    try:
        return run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentParkError(f"{command[0]} failed to run: {error}") from error


def run_nn_gdocs_json(paths: NamedAgentParkPaths, docs_account: str, arguments: list[str], run: Runner) -> dict:
    command = [str(paths.nn_gdocs), "--account", docs_account, *arguments]
    try:
        completed = run(command, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NamedAgentParkError(f"nn-gdocs {arguments[0]} failed to run: {error}") from error
    if completed.returncode != 0:
        raise NamedAgentParkError(f"nn-gdocs {arguments[0]} exited {completed.returncode}: {completed.stderr.strip()[-300:]}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise NamedAgentParkError(f"nn-gdocs {arguments[0]} printed no JSON") from error


def find_named_agent_handoff_doc_id(name: str, config: dict[str, str], paths: NamedAgentParkPaths, docs_account: str, run: Runner) -> str:
    listing = run_nn_gdocs_json(paths, docs_account, ["list-folder", config["folder_id"]], run)
    ids = find_handoff_doc_ids(listing.get("files", []), name)
    if len(ids) != 1:
        raise NamedAgentParkError(
            f"found {len(ids)} docs titled {HANDOFF_DOC_TITLE_TEMPLATE.format(name=name)!r} in folder {config['folder_id']} (from {paths.config}); expected exactly one"
        )
    return ids[0]


def read_named_agent_handoff_doc(name: str, config: dict[str, str], paths: NamedAgentParkPaths, docs_account: str, run: Runner) -> str:
    document_id = find_named_agent_handoff_doc_id(name, config, paths, docs_account, run)
    return run_nn_gdocs_json(paths, docs_account, ["read", document_id], run).get("text", "")


def read_named_agent_handoff_doc_first_line(name: str, config: dict[str, str], paths: NamedAgentParkPaths, docs_account: str, run: Runner) -> str:
    return handoff_doc_first_body_line(read_named_agent_handoff_doc(name, config, paths, docs_account, run))


def build_handoff_doc_length_warnings(handoff_doc: str) -> list[str]:
    """One warning if the handoff doc is too long, else none. It never stops a park: the agent can still shorten the doc in this turn."""
    size = len(handoff_doc.encode("utf-8"))
    if size <= NAMED_AGENT_PARK_HANDOFF_DOC_WARNING_BYTES:
        return []
    return [
        (
            f"your handoff doc has {size:,} bytes, more than {NAMED_AGENT_PARK_HANDOFF_DOC_WARNING_BYTES:,}, and every new session reads all of it. "
            "This doesn't stop the park or hand-off. Before you end this turn, delete what is finished, and move what stays true to the page it belongs on."
        )
    ]


def set_named_agent_handoff_doc_active(name: str, paths: NamedAgentParkPaths, docs_account: str, run: Runner) -> None:
    """Change the handoff doc's "Status: parked" to active, unless the agent has already done so."""
    config = read_named_agent_park_config(paths)
    document_id = find_named_agent_handoff_doc_id(name, config, paths, docs_account, run)
    first_line = handoff_doc_first_body_line(run_nn_gdocs_json(paths, docs_account, ["read", document_id], run).get("text", ""))
    status = HANDOFF_DOC_STATUS_PATTERN.search(first_line)
    if status and status.group(1) == "active":
        return
    # The first occurrence is the one in the first line, which the park checked.
    run_nn_gdocs_json(paths, docs_account, ["edit-replace", document_id, "--find", "Status: parked", "--replace", "Status: active"], run)


def append_to_named_agent_park_log(name: str, line: str, paths: NamedAgentParkPaths) -> None:
    paths.state_folder.mkdir(parents=True, exist_ok=True)
    with paths.log(name).open("a", encoding="utf-8") as log_file:
        log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")


def find_unpushed_commits(name: str, worktree: Path, run: Runner) -> str:
    """The commits, one per line, on this worktree's HEAD or a NAME/* branch that are in no branch or pull request on origin.

    A merge squashes a pull request and deletes its branch, so after a git fetch --prune no remote-tracking branch has
    its commits. GitHub keeps every pull request's head as refs/pull/N/head, so those are fetched before refusing.
    """

    def git(*arguments: str, timeout: float = NAMED_AGENT_PARK_COMMAND_TIMEOUT_S) -> str:
        completed = run_named_agent_park_command(["git", "-C", str(worktree), *arguments], run, timeout=timeout)
        if completed.returncode != 0:
            raise NamedAgentParkError(f"git {arguments[0]} failed in {worktree}: {completed.stderr.strip()}")
        return completed.stdout.strip()

    # Worktrees share one repository's branches, so look only at this worktree's HEAD (even detached) and NAME/* branches.
    log = ["log", "HEAD", f"--glob=refs/heads/{name}/*", "--not", "--remotes", "--oneline"]
    unpushed = git(*log)
    if not unpushed:
        return ""
    pull_request_heads = [line.split()[0] for line in git("ls-remote", "origin", "refs/pull/*/head").splitlines()]
    if not pull_request_heads:
        return unpushed
    # A head may hold this agent's commits and still be missing here, if another clone pushed it.
    git("fetch", "--quiet", "--no-write-fetch-head", "origin", *pull_request_heads, timeout=NAMED_AGENT_PARK_FETCH_TIMEOUT_S)
    return git(*log, *pull_request_heads)


def check_named_agent_park(name: str, account: str, *, hand_off: bool, paths: NamedAgentParkPaths, docs_account: str, run: Runner) -> NamedAgentParkChecks:
    """Run every check and collect all failures, so the agent fixes them in one pass."""
    reasons: list[str] = []
    if name in NAMED_AGENT_NEVER_PARKS and not hand_off:
        reasons.append(f"{name} never parks; hand off instead with --hand-off")
    if run_named_agent_park_command(["tmux", "has-session", "-t", f"={name}"], run).returncode != 0:
        reasons.append(f"tmux session {name} isn't running, so there is nothing to park")
    if run_named_agent_park_command(["tmux", "has-session", "-t", f"={name}{NAMED_AGENT_PARK_HELPER_SUFFIX}"], run).returncode == 0:
        reasons.append(f"a park helper for {name} is already running (tmux session {name}-park); wait for it, or read {paths.log(name)}")
    worktree = paths.worktree(name)
    if not worktree.is_dir():
        raise NamedAgentParkError(f"no worktree {worktree}")
    try:
        check_named_agent_start_inputs(name, account, paths)
    except NamedAgentStartError as error:
        reasons.append(f"the session couldn't be started again: {error}")
    status = run_named_agent_park_command(["git", "-C", str(worktree), "status", "--porcelain"], run)
    if status.returncode != 0:
        raise NamedAgentParkError(f"git status failed in {worktree}: {status.stderr.strip()}")
    if status.stdout.strip():
        reasons.append(f"{worktree} has uncommitted changes; commit and push them to a {name}/TASK branch:\n{status.stdout.strip()[:500]}")
    unpushed = find_unpushed_commits(name, worktree, run)
    if unpushed:
        reasons.append(f"commits not on origin, in a branch or a pull request; push them (git push -u origin BRANCH):\n{unpushed[:500]}")
    config = read_named_agent_park_config(paths)
    if does_agent_use_session_notes(name, paths.config):
        return NamedAgentParkChecks(status="", cursor="", reasons=reasons)
    handoff_doc = read_named_agent_handoff_doc(name, config, paths, docs_account, run)
    first_line = handoff_doc_first_body_line(handoff_doc)
    wanted = "active" if hand_off else "parked"
    status_match = HANDOFF_DOC_STATUS_PATTERN.search(first_line)
    if not status_match or status_match.group(1) != wanted:
        reasons.append(f"the first line of {name}'s handoff doc must say 'Status: {wanted}'; rewrite that doc first")
    cursor_match = HANDOFF_DOC_CURSOR_PATTERN.search(first_line)
    if not cursor_match:
        reasons.append("the handoff doc's first line must name 'Last scratchpad entry handled: [HEADER]', so the next session knows where to resume")
    elif not hand_off:
        reasons += check_named_agent_park_cursor(name, cursor_match.group(1), config, paths, docs_account, run)
    return NamedAgentParkChecks(
        status=status_match.group(1) if status_match else "",
        cursor=cursor_match.group(1) if cursor_match else "",
        reasons=reasons,
        warnings=build_handoff_doc_length_warnings(handoff_doc),
    )


def check_named_agent_park_cursor(name: str, cursor: str, config: dict[str, str], paths: NamedAgentParkPaths, docs_account: str, run: Runner) -> list[str]:
    """Reasons to refuse a park: the cursor header isn't on the scratchpad (nor old enough to be archived), or entries addressed to name follow it.

    Without this, a session that read an entry but left its cursor behind parks, and the helper's late-entry check
    restarts it to reread the same entry: a whole wasted session.
    """
    text = run_nn_gdocs_json(paths, docs_account, ["read", config["scratchpad_id"]], run).get("text", "")
    if not is_scratchpad_cursor_usable(text, cursor):
        return [f"the handoff doc's cursor {cursor} isn't an entry header on the scratchpad; copy the exact header of the last entry you handled"]
    pending = find_scratchpad_entries_for(text, name, cursor)
    if not pending:
        return []
    return [
        (
            f"entries addressed to {name} follow your cursor: {', '.join(pending)}. Handle them (an FYI needs no action), then set "
            f"'Last scratchpad entry handled:' to {pending[-1]} in the handoff doc's first line"
        )
    ]


def build_named_agent_park_helper_command(
    name: str, account: str, *, hand_off: bool, cursor: str, quiet_wait_s: int, docs_account: str, paths: NamedAgentParkPaths, python: str
) -> list[str]:
    inner = [python, "-m", NAMED_AGENT_PARK_MODULE, NAMED_AGENT_PARK_HELPER_FLAG, name, account, "--cursor", cursor, "--docs-account", docs_account]
    inner += ["--config", str(paths.config), "--quiet-wait-s", str(quiet_wait_s)]
    if hand_off:
        inner.append("--hand-off")
    suffix = NAMED_AGENT_QUIET_PARK_HELPER_SUFFIX if quiet_wait_s else NAMED_AGENT_PARK_HELPER_SUFFIX
    return ["tmux", "new-session", "-d", "-s", f"{name}{suffix}", "-c", str(Path.home()), *inner]


def run_named_agent_park_helper(
    name: str,
    account: str,
    *,
    hand_off: bool,
    cursor: str,
    docs_account: str,
    paths: NamedAgentParkPaths,
    quiet_wait_s: int = 0,
    run: Runner = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> int:
    """Inside the helper session: end NAME's session once it is quiet, then restart it (hand-off) or check for late entries (park)."""
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: helper for {name}, hand_off={hand_off}, cursor={cursor}")
    if not quiet_wait_s:  # with a quiet wait, a turn that starts in these seconds must be seen as a new one
        sleep(NAMED_AGENT_PARK_HELPER_DELAY_S)
    waited_s = 0
    while waited_s < NAMED_AGENT_PARK_BUSY_WAIT_S and is_session_busy(name, paths):
        sleep(1)
        waited_s += 1
    if waited_s >= NAMED_AGENT_PARK_BUSY_WAIT_S:
        return report_named_agent_park_helper_failure(
            name,
            f"{name} was still working {waited_s}s after it asked to park, so its session was left running",
            paths,
            run,
            log,
            what_to_do=f"When its work is done, ask {name} to update its handoff doc and run named_agent_park again.",
        )
    if waited_s:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: waited {waited_s}s more for {name}'s turn to end")
    if quiet_wait_s:
        try:
            is_quiet = wait_until_quiet(name, quiet_wait_s, paths, run, sleep)
        except NamedAgentParkError as error:
            what_to_do = f"{name} is still running. Ask it to run named_agent_park again."
            return report_named_agent_park_helper_failure(name, str(error), paths, run, log, what_to_do=what_to_do)
        if not is_quiet:
            return cancel_named_agent_park(name, paths, docs_account, run, sleep, log)
    ending_transcript = find_ending_session_transcript(name, paths, log)
    previous_transcript = ending_transcript if hand_off else None
    start_by_hand = build_start_by_hand_advice(name, account, previous_transcript)
    # Before the kill: if this helper dies between them, the next start doesn't take this for a crash.
    if not hand_off and ending_transcript and can_session_be_reopened(name, ending_transcript):
        write_parked_session_record(paths.session_record(name), ending_transcript.stem)
    else:
        paths.session_record(name).unlink(missing_ok=True)
    session_id = ending_transcript.stem if ending_transcript else None
    add_session_list_line(paths.session_list(name), "end", session_id=session_id, reason="handed off" if hand_off else "parked")
    run_named_agent_park_command(["tmux", "kill-session", "-t", f"={name}"], run)
    for _ in range(NAMED_AGENT_PARK_KILL_WAIT_S):
        if run_named_agent_park_command(["tmux", "has-session", "-t", f"={name}"], run).returncode != 0:
            break
        sleep(1)
    else:
        return report_named_agent_park_helper_failure(
            name,
            f"tmux session {name} was still running {NAMED_AGENT_PARK_KILL_WAIT_S}s after kill-session",
            paths,
            run,
            log,
            what_to_do=start_by_hand,
        )
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: session {name} ended")
    restart_reason = "hand-off" if hand_off else ""
    if not hand_off and cursor:  # an agent with session notes has no cursor
        try:
            late = find_late_entries(name, cursor, paths, docs_account, run, sleep, log)
        except NamedAgentParkError as error:
            return report_named_agent_park_helper_failure(name, f"parked, but couldn't check for late entries: {error}", paths, run, log)
        if late:
            restart_reason = f"late entries: {', '.join(late)}"
    if not restart_reason:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} parked")
        return 0
    sleep(5)
    try:
        started = start_named_agent(name, account, paths, run=run, previous_transcript=previous_transcript)
    except NamedAgentAlreadyRunningError:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} was already running again (started by someone else) before the {restart_reason} restart; nothing to do")
        return 0
    except NamedAgentStartError as error:
        return report_named_agent_park_helper_failure(name, f"restart for {restart_reason} failed: {error}", paths, run, log, what_to_do=start_by_hand)
    for warning in started.warnings:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: warning: {warning}")
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} restarted ({restart_reason}); launcher exit 0")
    return 0


def find_late_entries(
    name: str, cursor: str, paths: NamedAgentParkPaths, docs_account: str, run: Runner, sleep: Callable[[float], None], log: Callable[[str], None]
) -> list[str]:
    """The headers of the entries for NAME after its handoff doc's cursor. A failed read is tried once more."""

    def read_once() -> list[str]:
        config = read_named_agent_park_config(paths)
        # Its last turn may have handled a late entry and moved its cursor past it.
        cursor_match = HANDOFF_DOC_CURSOR_PATTERN.search(read_named_agent_handoff_doc_first_line(name, config, paths, docs_account, run))
        text = run_nn_gdocs_json(paths, docs_account, ["read", config["scratchpad_id"]], run).get("text", "")
        return find_scratchpad_entries_for(text, name, cursor_match.group(1) if cursor_match else cursor)

    try:
        return read_once()
    except NamedAgentParkError as error:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: couldn't check for late entries, trying once more: {error}")
    sleep(5)
    return read_once()


def wait_until_quiet(name: str, quiet_wait_s: int, paths: NamedAgentParkPaths, run: Runner, sleep: Callable[[float], None]) -> bool:
    """Wait out the quiet time, then take the name NAME-park and watch a little longer; False as soon as NAME starts a new turn."""

    def stays_quiet(seconds: int) -> bool:
        for _ in range(seconds):
            sleep(1)  # a model's turn takes longer than this, so no turn goes unseen
            if is_session_busy(name, paths):
                return False
        return True

    if not stays_quiet(quiet_wait_s):
        return False
    waiting, closing = f"{name}{NAMED_AGENT_QUIET_PARK_HELPER_SUFFIX}", f"{name}{NAMED_AGENT_PARK_HELPER_SUFFIX}"
    renamed = run_named_agent_park_command(["tmux", "rename-session", "-t", f"={waiting}", closing], run)
    if renamed.returncode != 0:  # without that name, senders would go on writing to a session that is about to end
        raise NamedAgentParkError(f"tmux couldn't rename {waiting} to {closing}, so {name} was left running: {renamed.stderr.strip()}")
    return stays_quiet(NAMED_AGENT_PARK_HELPER_DELAY_S)


def cancel_named_agent_park(
    name: str, paths: NamedAgentParkPaths, docs_account: str, run: Runner, sleep: Callable[[float], None], log: Callable[[str], None]
) -> int:
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} started a new turn, so its park is cancelled")
    if does_agent_use_session_notes(name, paths.config):  # no handoff doc says parked
        return 0
    for attempt in range(1, NAMED_AGENT_PARK_STATUS_EDIT_ATTEMPTS + 1):
        try:
            set_named_agent_handoff_doc_active(name, paths, docs_account, run)
            return 0
        except NamedAgentParkError as error:
            log(f"{NAMED_AGENT_PARK_TOOL_NAME}: attempt {attempt} to set {name}'s handoff doc to active failed: {error}")
            failure = error
            sleep(5)
    return report_named_agent_park_helper_failure(
        name,
        f"a new turn cancelled the park, but the handoff doc still says parked: {failure}",
        paths,
        run,
        log,
        what_to_do=f"{name} is running. Set 'Status: active' in its handoff doc's first line.",
    )


def find_ending_session_transcript(name: str, paths: NamedAgentParkPaths, log: Callable[[str], None]) -> Path | None:
    """The transcript of NAME's running session, or None with a log line: a hand-off goes on without it.

    Claude Code's own record comes first, because a /clear gives the session an ID that named_agent_start never recorded.
    """
    try:
        live = find_live_session(name, paths.sessions_folder)
        session_id = live.get("sessionId") if live else None
        session_id = session_id or json.loads(paths.session_record(name).read_text(encoding="utf-8"))["session_id"]
        transcript = find_session_transcript(str(uuid.UUID(str(session_id))), paths.claude_projects_folder)
        problem = f"session {session_id} has no transcript"
    except (OSError, ValueError, KeyError, TypeError) as error:
        transcript, problem = None, f"{type(error).__name__}: {error}"
    if transcript is None:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: warning: the new session can't read {name}'s old dialog: {problem}")
    return transcript


def can_session_be_reopened(name: str, transcript: Path) -> bool:
    """Whether the next start should go on with this parked session: a coder's, if its context is under its hand-off line."""
    if not is_coder(name):
        return False
    tokens = context_tokens_or_none(transcript)
    return tokens is not None and tokens / CONTEXT_WINDOW_TOKENS < handoff_threshold(name)


def is_session_busy(name: str, paths: NamedAgentParkPaths) -> bool:
    session = find_live_session(name, paths.sessions_folder)
    return session is not None and session.get("status") in SESSION_BUSY_STATUSES


def build_start_by_hand_advice(name: str, account: str, previous_transcript: Path | None = None) -> str:
    """With previous_transcript, the session started by hand reads the old one's dialog, as after a hand-off that worked."""
    command = f"{NAMED_AGENT_PARK_COMMAND.replace('park', 'start')} {name} {account}"
    return f"To start it by hand: {command}" + (f" --previous_transcript {shlex.quote(str(previous_transcript))}" if previous_transcript else "")


def report_named_agent_park_helper_failure(
    name: str,
    message: str,
    paths: NamedAgentParkPaths,
    run: Runner,
    log: Callable[[str], None],
    platform: str = sys.platform,
    what_to_do: str = "",
) -> int:
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: FAILED: {message}")
    what_to_do = what_to_do or build_start_by_hand_advice(name, "GITHUB-ACCOUNT")
    text = f"named_agent_park helper for {name} failed: {message}. Log: {paths.log(name)}. {what_to_do}"
    start_named_agent_alert(
        f"{name}-park",
        text,
        paths.config,
        lambda line: log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {line}"),
        about=name,
        run=run,
        log_file=paths.state_folder / ALERTS_LOG_NAME,
    )
    if platform == "darwin":
        notification = f"{name} park/hand-off failed; see {paths.log(name)}"
        script = "on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv)\nend run"
        try:
            run(["osascript", "-e", script, notification, "NN named_agent_park"], capture_output=True, timeout=NAMED_AGENT_PARK_COMMAND_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            log(f"{NAMED_AGENT_PARK_TOOL_NAME}: also could not show the notification: {error}")
    return 2


def check_named_agent_park_name(argument: str) -> str:
    """Return argument if it is a plain word not ending in -park, which names the park helper's own session."""
    check_named_agent_start_argument(argument)
    if argument.lower().endswith(NAMED_AGENT_PARK_HELPER_SUFFIX):
        raise ValueError(f"{argument!r} ends in '-park', which is reserved for park helper sessions; it can't be a named agent")
    return argument


def build_named_agent_park_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=NAMED_AGENT_PARK_COMMAND,
        allow_abbrev=False,
        description="Exit 0 if parking or handing off started (with --dry-run: if it would), 1 if a check found it not ready to park, 2 if it could not tell. Parks a named agent, or hands it off with --hand-off.",
    )
    parser.add_argument("name", metavar="NAME", type=build_argparse_type(check_named_agent_park_name))
    parser.add_argument("account", metavar="GITHUB_ACCOUNT", type=build_argparse_type(check_named_agent_start_argument))
    parser.add_argument("--hand-off", action="store_true", help="hand off: start a fresh session after this one ends")
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account of the agent's harness (default claude)")
    parser.add_argument(
        "--config",
        type=absolute_path,
        help="the Drive-ID config to read instead of ~/.config/nn-agents/nn-agents.json, e.g. an end_to_end_test's nn-agents__test.json",
    )
    parser.add_argument("--dry-run", action="store_true", help="run every check; start nothing")
    return parser


def build_named_agent_park_helper_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{NAMED_AGENT_PARK_COMMAND} {NAMED_AGENT_PARK_HELPER_FLAG}", allow_abbrev=False)
    parser.add_argument("name")
    parser.add_argument("account")
    parser.add_argument("--cursor", required=True)
    parser.add_argument("--docs-account", required=True)
    parser.add_argument("--config", type=absolute_path)
    parser.add_argument("--quiet-wait-s", type=int, default=0)
    parser.add_argument("--hand-off", action="store_true")
    return parser


def absolute_path(argument: str) -> Path:
    """Expand ~ and make the path absolute, because the helper session runs from the home folder."""
    return Path(argument).expanduser().absolute()


def with_config(paths: NamedAgentParkPaths, config: Path | None) -> NamedAgentParkPaths:
    return paths if config is None else dataclasses.replace(paths, config=config)


def main(arguments: Sequence[str], paths: NamedAgentParkPaths | None = None, run: Runner = subprocess.run, python: str = sys.executable) -> int:
    paths = paths or NamedAgentParkPaths()
    if arguments and arguments[0] == NAMED_AGENT_PARK_HELPER_FLAG:
        helper = build_named_agent_park_helper_parser().parse_args(arguments[1:])
        paths = with_config(paths, helper.config)
        paths.state_folder.mkdir(parents=True, exist_ok=True)
        with paths.log(helper.name).open("a", encoding="utf-8") as log_file:

            def log(line: str) -> None:
                log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
                log_file.flush()

            try:
                return run_named_agent_park_helper(
                    helper.name,
                    helper.account,
                    hand_off=helper.hand_off,
                    cursor=helper.cursor,
                    docs_account=helper.docs_account,
                    paths=paths,
                    quiet_wait_s=helper.quiet_wait_s,
                    run=run,
                    log=log,
                )
            except Exception as error:  # noqa: BLE001 - the helper runs detached, so every failure must reach the log and a manager
                return report_named_agent_park_helper_failure(helper.name, f"unexpected {type(error).__name__}: {error}", paths, run, log)
    args = build_named_agent_park_parser().parse_args(arguments)
    paths = with_config(paths, args.config)
    output: dict = {
        "output_state": "error",
        "name": args.name,
        "hand_off": args.hand_off,
        "dry_run": args.dry_run,
        "changed": False,
        "reasons": [],
        "warnings": [],
    }
    try:
        if not args.dry_run:
            # An earlier park may still be waiting for quiet. End it before the checks, or it could change the handoff doc after they read it.
            # There is usually none, so a failure is fine.
            run_named_agent_park_command(["tmux", "kill-session", "-t", f"={args.name}{NAMED_AGENT_QUIET_PARK_HELPER_SUFFIX}"], run)
        quiet_wait_s = 0 if args.hand_off else read_named_agent_park_quiet_wait_s(paths)
        checks = check_named_agent_park(args.name, args.account, hand_off=args.hand_off, paths=paths, docs_account=args.docs_account, run=run)
        output["warnings"] = checks.warnings
        if checks.reasons:
            output.update(output_state="not_ready_to_park", reasons=checks.reasons)
            return print_named_agent_park_output(output, f"not_ready_to_park: {checks.reasons[0]}")
        command = build_named_agent_park_helper_command(
            args.name,
            args.account,
            hand_off=args.hand_off,
            cursor=checks.cursor,
            quiet_wait_s=quiet_wait_s,
            docs_account=args.docs_account,
            paths=paths,
            python=python,
        )
        state = "handing_off" if args.hand_off else "parking"
        output.update(output_state=state, changed=args.dry_run, helper_command=command, log=str(paths.log(args.name)), cursor=checks.cursor)
        if args.dry_run:
            output["planned_actions"] = [
                f"start a helper tmux session, which ends session {args.name} "
                + (f"once it has been quiet for {quiet_wait_s}s" if quiet_wait_s else f"in {NAMED_AGENT_PARK_HELPER_DELAY_S}s")
                + (" and starts a fresh one" if args.hand_off else "")
            ]
            return print_named_agent_park_output(output)
        started = run_named_agent_park_command(command, run)
        if started.returncode != 0:
            raise NamedAgentParkError(f"tmux could not start {command[4]}: {started.stderr.strip()}")
        output["changed"] = True
        if checks.warnings:  # so that the warnings can be counted later
            append_to_named_agent_park_log(args.name, f"{NAMED_AGENT_PARK_TOOL_NAME}: warned: {checks.warnings[0]}", paths)
        if does_agent_use_session_notes(args.name, paths.config):
            output["next"] = build_session_note_next_step(args.name, hand_off=args.hand_off, quiet_wait_s=quiet_wait_s)
        else:
            output["next"] = build_named_agent_park_next_step(args.name, hand_off=args.hand_off, quiet_wait_s=quiet_wait_s, shorten_first=bool(checks.warnings))
        return print_named_agent_park_output(output)
    except NamedAgentParkError as error:
        output.update(output_state="error", reasons=[str(error)], warnings=[])
        return print_named_agent_park_output(output, f"error: {error}")
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output.update(
            output_state="error",
            changed=None,
            warnings=[],
            reasons=[f"unexpected {type(error).__name__}: {error}; check tmux ls for {args.name}-park and {args.name}-quiet-park before retrying"],
        )
        return print_named_agent_park_output(output, f"error: unexpected {type(error).__name__}: {error}")


def build_named_agent_park_next_step(name: str, *, hand_off: bool, quiet_wait_s: int, shorten_first: bool = False) -> str:
    """What the agent must do once its park or hand-off has started."""
    helper = f"{name}{NAMED_AGENT_QUIET_PARK_HELPER_SUFFIX if quiet_wait_s else NAMED_AGENT_PARK_HELPER_SUFFIX}"
    ends = (
        f"once it has been quiet for {quiet_wait_s} seconds"
        if quiet_wait_s
        else f"once your turn is over, in {NAMED_AGENT_PARK_HELPER_DELAY_S} seconds or more"
    )
    text = (
        f"{'first shorten your handoff doc, as warnings says; then end your turn' if shorten_first else 'end your turn now'} with one line; this session ends {ends}. If a message has just "
        "arrived, act on it, commit and push, and update your handoff doc before you end your turn. If it needs more than that turn, such as background work, first cancel the "
        f"park (tmux kill-session -t ={helper}) and set your handoff doc's Status to active. "
        f"When the work is done, {'hand off' if hand_off else 'park'} again with the same command"
    )
    if quiet_wait_s:
        text += (
            ". A message that arrives in a later turn usually cancels the park for you and sets your handoff doc's Status back to active, but not always: "
            "before you leave background work running, run that tmux command and check the Status yourself. "
            "When nothing is left to do, set Status to parked and park again with the same command"
        )
    return text


def build_session_note_next_step(name: str, *, hand_off: bool, quiet_wait_s: int) -> str:
    helper = f"{name}{NAMED_AGENT_QUIET_PARK_HELPER_SUFFIX if quiet_wait_s else NAMED_AGENT_PARK_HELPER_SUFFIX}"
    return (
        "end your turn now with your session note: your next session gets your last message word for word, with this session's dialog. Write at most about ten lines, "
        "and only what no doc, task row, Git or GitHub holds: what you are in the middle of and the next step; who waits for whom; what you deliberately aren't doing yet. "
        "If there is nothing, say so in one line. Only your last message is passed on, so if you get another turn after this one, end that one with your whole session note again. "
        "If a message has just arrived, act on it first. If it needs more than this turn, such as background work, "
        f"first cancel the {'hand-off' if hand_off else 'park'} (tmux kill-session -t ={helper}). "
        f"{'A later turn usually cancels the park too. ' if quiet_wait_s else ''}"
        "Once it is cancelled, run the same command again when your work is done"
    )


def print_named_agent_park_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{NAMED_AGENT_PARK_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return NAMED_AGENT_PARK_EXIT_CODES.get(output["output_state"], 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
