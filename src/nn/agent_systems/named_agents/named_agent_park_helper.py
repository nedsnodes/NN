"""What happens after named_agent_park has returned: the helper, in a tmux session of its own, ends NAME's session, and for a hand-off starts it again.

It outlives the agent. It waits up to 30 minutes for the agent's turn to end (a message that arrived just before the
park keeps it working, and killing it then would lose the message; after 30 minutes it leaves the session running and
reports a failed park). Then, if the config switches it on, it starts the check of Pinfo pages in the background (named_agent_page_corrections_start.py).

A park then keeps the session open until it has been quiet for NAMED_AGENT_PARK_QUIET_WAIT_S, because the next message
often comes within minutes and would cost a new start. After a message from the user it waits NAMED_AGENT_PARK_USER_QUIET_WAIT_S:
  - While the usage limit has NAME stopped in the middle of its work, no quiet time counts.
  - While it waits, the helper's session is called NAME-quiet-park, and messages reach NAME as usual. A new turn in NAME
    doesn't cancel the park: the helper waits for it to end, and for a background command that it left running, and then
    starts the quiet wait again. named_agent_context_handoff_hook tells NAME at each prompt that the park goes on.
    A turn that follows the parking turn with no pause that the helper can see counts as part of it.
    Parking or handing off again first ends a helper that is still waiting, even if a check then refuses the new park.
    So does every start of NAME, so that an old helper can't end the new session.
  - After the quiet time, if NAME had a new turn, the helper checks the worktree again. If work in it isn't saved, it
    cancels the park and tells NAME why.
  - Then it renames its session NAME-park, and named_agent_message_wake_hook holds new messages. A message sent just
    before that may still be on its way, so the helper watches for 20 seconds more, and after a new turn it takes the name
    NAME-quiet-park again and goes on waiting.
When named_agent_start reopens a coder's parked session, it starts such a waiting helper itself: an automatic park. That helper is
called NAME-automatic-park while it waits. It waits for the first turn however long it takes, always checks the worktree, and closes
the session only if the next start will reopen it, because NAME has written no note for a new one. Otherwise it leaves the session
open and tells NAME to run named_agent_park. If NAME's session ends by itself meanwhile, that stays a crash for the next start.

A hand-off has no quiet wait: its helper is called NAME-park from the start, and waits at least 20 seconds for the turn to end. The same goes for a park whose config
says "park_quiet_wait_s": 0, as the end_to_end_test's does. At nn-leader's hand-off on a Mac, the helper then plays a chime, so that the user stops
writing in the old chat (named_agent_hand_off_chime.py), and watches for 20 seconds more: a turn that starts meanwhile may still end.

To end NAME, the helper deletes its session record, so that the next start doesn't take this end for a crash (when a coder parks
with its context under its hand-off line or in the middle of a job, the helper marks the record as parked instead, so that the next start
reopens the session), kills tmux session NAME and waits for it to be gone. With
--hand-off, it then starts NAME again as named_agent_start does, passing it the ended session's transcript, so that the new
session can read what the user and NAME said to each other (named_agent_session_dialog.py).
The helper logs to ~/.local/state/nn-agents/NAME/park.log and, if it fails, alerts a manager
(send_named_agent_alert) and, on macOS, shows a notification.

It is a helper of named_agent_park, not a command. What the command and the helper share is here too.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import (
    CONTEXT_WINDOW_TOKENS,
    context_tokens_or_none,
    handoff_threshold,
    is_coder,
)
from nn.agent_systems.named_agents.named_agent_hand_off_chime import play_hand_off_chime
from nn.agent_systems.named_agents.named_agent_long_park_wait_trial import start_long_park_wait
from nn.agent_systems.named_agents.named_agent_message_wake_hook import PARK_SESSION_SUFFIX, find_live_session
from nn.agent_systems.named_agents.named_agent_page_corrections_start import (
    ProgramStarter,
    start_page_corrections_if_due,
)
from nn.agent_systems.named_agents.named_agent_park_helper_start import (
    NAMED_AGENT_PARK_COMMAND,
    NAMED_AGENT_PARK_COMMAND_TIMEOUT_S,
    NamedAgentParkError,
    Runner,
    find_waiting_park_suffix,
    run_named_agent_park_command,
)
from nn.agent_systems.named_agents.named_agent_session_dialog import Turn, read_session_dialog
from nn.agent_systems.named_agents.named_agent_session_handoff_note import add_session_list_line, find_open_pull_requests
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript, find_usage_limit_line, write_parked_session_record
from nn.agent_systems.named_agents.named_agent_start import start_named_agent
from nn.agent_systems.named_agents.named_agent_start_inputs import (
    NamedAgentAlreadyRunningError,
    NamedAgentStartError,
    NamedAgentStartPaths,
)
from nn.agent_systems.named_agents.send_named_agent_alert import ALERTS_LOG_NAME, start_named_agent_alert
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_agents_config__common import nn_agents_config_path

NAMED_AGENT_PARK_TOOL_NAME = "named_agent_park"
NN_LEADER = "nn-leader"
NAMED_AGENT_PARK_HELPER_DELAY_S = 20
# After a message from the user, who may take longer to answer than another agent.
NAMED_AGENT_PARK_USER_QUIET_WAIT_S = 3600
NAMED_AGENT_PARK_BUSY_WAIT_S = 1800
NEEDS_NOTE_REASON = (
    "the next start wouldn't open this session again, for example because its context is past the hand-off limit, "
    "so your next session needs a session handoff note; the output of named_agent_park says where to write it"
)
CANCELLED_PARK_SESSION_SUFFIX = "-cancelled-park"  # the helper's tmux session while it tells NAME that its park is cancelled
SESSION_BUSY_STATUSES = ("busy", "waiting")  # waiting: its turn has stopped at a question
SESSION_BACKGROUND_COMMAND_STATUS = "shell"  # no turn, but a background command runs
NAMED_AGENT_PARK_KILL_WAIT_S = 60
NAMED_AGENT_PARK_FETCH_TIMEOUT_S = 120


@dataclass(frozen=True)
class NamedAgentParkPaths(NamedAgentStartPaths):
    """named_agent_start's paths plus the config and the running-session records; nn_gdocs is for named_agent_create only."""

    config: Path = field(default_factory=lambda: nn_agents_config_path())
    sessions_folder: Path = field(default_factory=lambda: Path.home() / ".claude" / "sessions")  # Claude Code's records of running sessions
    nn_gdocs: Path = field(default_factory=lambda: Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs")
    main_checkout: Path = field(default_factory=lambda: Path.home() / "NN")
    session_end_page_corrections_log: Path = field(  # what the check of Pinfo pages prints
        default_factory=lambda: Path.home() / ".local" / "state" / "NN_logs" / "pinfo" / "session_end_page_corrections" / "program_output.log"
    )

    def log(self, name: str) -> Path:
        return self.state_folder / name / "park.log"


class ParkStoppedError(Exception):
    """The helper ends here on purpose, and leaves NAME's session and its record as they are."""


def find_unpushed_commits(name: str, worktree: Path, run: Runner) -> dict[str, list[str]]:
    """The commits on this worktree's HEAD or a NAME/* branch that are in no branch or pull request on origin, by local branch ("" for none).

    A merge squashes a pull request and deletes its branch, so after a git fetch --prune no remote-tracking branch has
    its commits. GitHub keeps every pull request's head as refs/pull/N/head, so those are fetched before refusing.
    """

    def git(*arguments: str, timeout: float = NAMED_AGENT_PARK_COMMAND_TIMEOUT_S) -> str:
        completed = run_named_agent_park_command(["git", "-C", str(worktree), *arguments], run, timeout=timeout)
        if completed.returncode != 0:
            raise NamedAgentParkError(f"git {arguments[0]} failed in {worktree}: {completed.stderr.strip()}")
        return completed.stdout.strip()

    # Worktrees share one repository's branches, so look only at this worktree's HEAD (even detached) and NAME/* branches.
    own_branches = f"--glob=refs/heads/{name}/*"
    if not git("log", "HEAD", own_branches, "--not", "--remotes", "--oneline"):
        return {}
    pull_request_heads = [line.split()[0] for line in git("ls-remote", "origin", "refs/pull/*/head").splitlines()]
    if pull_request_heads:
        # A head may hold this agent's commits and still be missing here, if another clone pushed it.
        git("fetch", "--quiet", "--no-write-fetch-head", "origin", *pull_request_heads, timeout=NAMED_AGENT_PARK_FETCH_TIMEOUT_S)
    by_branch: dict[str, list[str]] = {}
    for line in git("log", own_branches, "--format=%S%x09%h %s", "--not", "--remotes", *pull_request_heads).splitlines():
        ref, commit = line.split("\t", 1)
        by_branch.setdefault(ref.removeprefix("refs/heads/"), []).append(commit)
    only_on_head = git("log", "HEAD", "--format=%h %s", "--not", own_branches, "--remotes", *pull_request_heads).splitlines()
    if only_on_head:
        by_branch.setdefault(git("branch", "--show-current"), []).extend(only_on_head)
    return by_branch


def find_unsaved_work(name: str, worktree: Path, run: Runner) -> list[str]:
    """A reason for uncommitted changes, and one for each branch, or for none, with commits that aren't on origin."""
    reasons: list[str] = []
    status = run_named_agent_park_command(["git", "-C", str(worktree), "status", "--porcelain"], run)
    if status.returncode != 0:
        raise NamedAgentParkError(f"git status failed in {worktree}: {status.stderr.strip()}")
    if status.stdout.strip():
        reasons.append(f"{worktree} has uncommitted changes; commit and push them to a {name}/TASK branch:\n{status.stdout.strip()[:500]}")
    for branch, commits in find_unpushed_commits(name, worktree, run).items():
        if branch.startswith(f"{name}/"):
            next_step = f"push it: git push -u origin {branch}"
        else:
            next_step = f"make a branch of yours for them and push it: git switch -c {name}/TASK, then git push -u origin HEAD"
        where = f"commits not on origin, in a branch or a pull request; they are on {branch or 'no branch'}, so {next_step}"
        reasons.append(f"{where}\n{'\n'.join(commits)[:500]}")
    return reasons


def run_named_agent_park_helper(
    name: str,
    account: str,
    *,
    hand_off: bool,
    paths: NamedAgentParkPaths,
    quiet_wait_s: int = 0,
    automatic: bool = False,
    run: Runner = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
    wall_time: Callable[[], float] = time.time,
    platform: str = sys.platform,
    start_program: ProgramStarter = subprocess.Popen,
) -> int:
    """Inside the helper session: end NAME's session once it is quiet, and for a hand-off start it again.

    automatic: named_agent_start began this park when it reopened NAME's session, so NAME has written no note. Such a park closes
    the session only if the next start will reopen it.
    """

    def report_failure(message: str, what_to_do: str) -> int:
        return report_named_agent_park_helper_failure(name, message, paths, run, log, platform=platform, what_to_do=what_to_do)

    park_again = f"{NAMED_AGENT_PARK_COMMAND} {name} {account}{' --hand-off' if hand_off else ''}"
    ask_again = f"When its work is done, ask {name} to run this again: {park_again}"
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: helper for {name}, hand_off={hand_off}, automatic={automatic}")
    if not automatic:  # an automatic park waits for the first turn as for any later one
        if not quiet_wait_s:  # with a quiet wait, a turn that starts in these seconds must be seen as a new one
            sleep(NAMED_AGENT_PARK_HELPER_DELAY_S)
        waited_s = wait_for_turn_to_end(name, paths, sleep, log)
        if waited_s >= NAMED_AGENT_PARK_BUSY_WAIT_S:
            return report_failure(f"{name} was still working {waited_s}s after it asked to park, so its session was left running", ask_again)
        start_page_corrections_if_due(
            name, paths, lambda: find_running_session_transcript(name, paths), lambda line: log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {line}"), start_program
        )
    if plays_hand_off_chime(name, hand_off=hand_off, platform=platform):
        play_hand_off_chime(run, lambda line: log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {line}"))
        waited_s = watch_for_new_turn(name, paths, sleep, log)
        if waited_s >= NAMED_AGENT_PARK_BUSY_WAIT_S:
            return report_failure(f"{name} was still working {waited_s}s after it began a new turn at the chime, so its session was left running", ask_again)
    try:
        if quiet_wait_s:
            wait_until_ready_to_close(name, quiet_wait_s, paths, run, sleep, log, wall_time, automatic=automatic)
        ending_transcript = find_ending_session_transcript(name, paths, log)
        reopened_session_id = None if hand_off else find_session_to_reopen(name, ending_transcript, paths, run, log)
        if automatic:
            stop_if_session_is_gone(name, run, log)
            if not reopened_session_id:
                cancel_park(name, f"{name}{PARK_SESSION_SUFFIX}", [], run, log, needs_note=True)
    except ParkStoppedError:
        return 0
    except NamedAgentParkError as error:
        return report_failure(str(error), f"{name} is still running. Ask it to run this again: {park_again}")
    previous_transcript = ending_transcript if hand_off else None
    start_by_hand = build_start_by_hand_advice(name, account, previous_transcript)
    # Before the kill: if this helper dies between them, the next start doesn't take this for a crash.
    if reopened_session_id:
        write_parked_session_record(paths.session_record(name), reopened_session_id)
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
        return report_failure(f"tmux session {name} was still running {NAMED_AGENT_PARK_KILL_WAIT_S}s after kill-session", start_by_hand)
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: session {name} ended")
    if not hand_off:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} parked")
        return 0
    sleep(5)
    try:
        started = start_named_agent(name, account, paths, run=run, previous_transcript=previous_transcript)
    except NamedAgentAlreadyRunningError:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} was already running again (started by someone else); nothing to do")
        return 0
    except NamedAgentStartError as error:
        return report_failure(f"the restart after the hand-off failed: {error}", start_by_hand)
    for warning in started.warnings:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: warning: {warning}")
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} restarted (hand-off); launcher exit 0")
    return 0


def plays_hand_off_chime(name: str, *, hand_off: bool, platform: str) -> bool:
    return hand_off and name == NN_LEADER and platform == "darwin"


def wait_for_turn_to_end(name: str, paths: NamedAgentParkPaths, sleep: Callable[[float], None], log: Callable[[str], None]) -> int:
    """How many seconds NAME stayed busy; at NAMED_AGENT_PARK_BUSY_WAIT_S it gives up."""
    waited_s = 0
    while waited_s < NAMED_AGENT_PARK_BUSY_WAIT_S and is_session_busy(name, paths):
        sleep(1)
        waited_s += 1
    if 0 < waited_s < NAMED_AGENT_PARK_BUSY_WAIT_S:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: waited {waited_s}s more for {name}'s turn to end")
    return waited_s


def watch_for_new_turn(name: str, paths: NamedAgentParkPaths, sleep: Callable[[float], None], log: Callable[[str], None]) -> int:
    """After the chime, let the user finish and send a message: if NAME gets busy in these seconds, wait for that turn as wait_for_turn_to_end does."""
    for _ in range(NAMED_AGENT_PARK_HELPER_DELAY_S):
        if is_session_busy(name, paths):
            break
        sleep(1)
    return wait_for_turn_to_end(name, paths, sleep, log)


def wait_until_ready_to_close(
    name: str,
    quiet_wait_s: int,
    paths: NamedAgentParkPaths,
    run: Runner,
    sleep: Callable[[float], None],
    log: Callable[[str], None],
    wall_time: Callable[[], float],
    *,
    automatic: bool,
) -> None:
    """Wait until NAME has been quiet long enough, and take the name NAME-park; raises ParkStoppedError if the park can't go on.

    For a park that NAME asked for, call it when the turn that ran the park command has ended.
    """
    waiting, closing = f"{name}{find_waiting_park_suffix(automatic=automatic)}", f"{name}{PARK_SESSION_SUFFIX}"
    # A command that ran before the park, such as a watcher, doesn't hold it up; one that a later turn starts does.
    ignores_background_command = not automatic and read_session_status(name, paths) == SESSION_BACKGROUND_COMMAND_STATUS
    transcripts: dict[str, Path] = {}  # by session ID, because finding one takes long for a check in every second
    had_new_turn = automatic  # nothing has checked the worktree since the session was reopened
    quiet_s = 0  # of the present wait

    def is_quiet() -> bool:
        status = read_session_status(name, paths)
        if status in SESSION_BUSY_STATUSES or (status == SESSION_BACKGROUND_COMMAND_STATUS and had_new_turn and not ignores_background_command):
            return False
        return status is None or not is_stopped_by_usage_limit(name, paths, transcripts)  # None: the session is gone, and nothing will tell it to go on

    def stays_quiet(seconds: int) -> bool:
        nonlocal quiet_s
        for _ in range(seconds):
            sleep(1)  # a model's turn takes longer than this, so no turn goes unseen
            quiet_s += 1
            if not is_quiet():
                return False
        return True

    while automatic and find_live_session(name, paths.sessions_folder, paths.worktrees_folder) is None:  # named_agent_start has only just started it
        stop_if_session_is_gone(name, run, log)
        sleep(1)
    while True:
        quiet_s, started_ts, helper = 0, wall_time(), waiting
        wait_s = choose_quiet_wait_s(name, quiet_wait_s, paths, log, started_ts)
        trial_wait = None if automatic else start_long_park_wait(name, wait_s, paths, lambda line: log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {line}"), started_ts)
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: waiting until {name} has been quiet for {wait_s + (trial_wait.extra_s if trial_wait else 0)}s")
        if stays_quiet(wait_s) and (trial_wait is None or trial_wait.stays_quiet_longer(stays_quiet)):
            unsaved = find_unsaved_work(name, paths.worktree(name), run) if had_new_turn else []
            needs_note = automatic and not find_session_to_reopen(name, find_ending_session_transcript(name, paths, log), paths, run, log)
            if automatic:
                stop_if_session_is_gone(name, run, log)
            if is_quiet():  # the checks can take a while
                if unsaved or needs_note:
                    if trial_wait:
                        trial_wait.log_end("cancelled", quiet_s, wall_time())
                    cancel_park(name, waiting, unsaved, run, log, needs_note=needs_note)
                rename_park_helper(name, waiting, closing, run)
                helper = closing
                if stays_quiet(NAMED_AGENT_PARK_HELPER_DELAY_S):
                    if trial_wait:
                        trial_wait.log_close(quiet_s, wall_time())
                    return
        if trial_wait:
            trial_wait.log_end("new_turn", quiet_s, wall_time())
        if helper == closing:
            rename_park_helper(name, closing, waiting, run)
        had_new_turn = True
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name} started a new turn; the park goes on when it has ended")
        while not is_quiet():
            sleep(1)


def rename_park_helper(name: str, old: str, new: str, run: Runner) -> None:
    renamed = run_named_agent_park_command(["tmux", "rename-session", "-t", f"={old}", new], run)
    if renamed.returncode != 0:  # senders go by this name: under the wrong one, a message is lost or held up
        raise NamedAgentParkError(f"tmux couldn't rename {old} to {new}, so {name} was left running: {renamed.stderr.strip()}")


def stop_if_session_is_gone(name: str, run: Runner, log: Callable[[str], None]) -> None:
    """Raise ParkStoppedError if NAME's tmux session has ended by itself: its record stays, so that the next start takes this for the crash that it was."""
    if run_named_agent_park_command(["tmux", "has-session", "-t", f"={name}"], run).returncode != 0:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name}'s session ended before the park; nothing to do")
        raise ParkStoppedError


def cancel_park(name: str, helper: str, unsaved: list[str], run: Runner, log: Callable[[str], None], *, needs_note: bool) -> NoReturn:
    """Leave NAME's session and its record as they are, tell NAME why, and raise ParkStoppedError. helper is the tmux session that this runs in."""
    # Called NAME-park, this session would hold the message back. Called as while it waits, it would have the context hook tell NAME that its park goes on.
    rename_park_helper(name, helper, f"{name}{CANCELLED_PARK_SESSION_SUFFIX}", run)
    reasons = [*unsaved, *([NEEDS_NOTE_REASON] if needs_note else [])]
    next_step = "Fix this, and then run" if unsaved else "When you have no work left, run"
    text = "Your park is cancelled, and your session goes on:\n" + "\n".join(f"- {reason}" for reason in reasons) + f"\n{next_step} named_agent_park again."
    log(f"{NAMED_AGENT_PARK_TOOL_NAME}: {name}'s park is cancelled: {' '.join(text.split())}")
    outcome = run_send_named_agent_message(NAMED_AGENT_PARK_TOOL_NAME, name, text, run)
    if not outcome.reached:
        raise NamedAgentParkError(f"{name}'s park was cancelled, and it couldn't be told so: {outcome.problem}")
    raise ParkStoppedError


def choose_quiet_wait_s(name: str, quiet_wait_s: int, paths: NamedAgentParkPaths, log: Callable[[str], None], now_ts: float) -> int:
    """The length of a quiet wait that begins at now_ts: longer if the user wrote NAME's last message, or wrote one a short while ago."""
    if quiet_wait_s >= NAMED_AGENT_PARK_USER_QUIET_WAIT_S:
        return quiet_wait_s
    try:
        user_wrote = did_user_write_lately(find_running_session_transcript(name, paths), now_ts)
    except (OSError, ValueError, KeyError, TypeError) as error:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: warning: can't tell whether the user wrote to {name}: {type(error).__name__}: {error}")
        return quiet_wait_s
    return NAMED_AGENT_PARK_USER_QUIET_WAIT_S if user_wrote else quiet_wait_s


def did_user_write_lately(transcript: Path, now_ts: float, *, ignore_later: bool = False) -> bool:
    """Whether the user wrote the last message that the agent got, or any in the NAMED_AGENT_PARK_USER_QUIET_WAIT_S before now_ts.

    ignore_later: answer as of now_ts, a time in the past, and so leave out the messages that were sent since.
    Raises OSError or ValueError if the transcript can't be read."""

    def is_to_count(turn: Turn) -> bool:
        return not (ignore_later and was_sent_since(turn, now_ts))

    dialog = read_session_dialog(transcript)
    messages = [turn for turn in dialog.turns if not turn.speaker.startswith("AGENT") and is_to_count(turn)]
    unread = [turn for turn in dialog.unread if is_to_count(turn)]
    earliest = now_ts - NAMED_AGENT_PARK_USER_QUIET_WAIT_S
    return any(turn.speaker == "USER" and (turn is messages[-1] or was_sent_since(turn, earliest)) for turn in messages) or any(
        turn.speaker == "USER" and was_sent_since(turn, earliest) for turn in unread
    )


def is_stopped_by_usage_limit(name: str, paths: NamedAgentParkPaths, transcripts: dict[str, Path]) -> bool:
    """Whether NAME is in the middle of its work, until named_agents_reconnect_and_continue tells it to go on. transcripts: those found before, by session ID."""
    try:
        session_id = find_running_session_id(name, paths)
        if session_id not in transcripts:
            transcripts[session_id] = find_running_session_transcript(name, paths)
        return find_usage_limit_line(transcripts[session_id]) is not None
    except (OSError, ValueError, KeyError, TypeError):  # choose_quiet_wait_s logs a transcript that can't be read
        return False


def was_sent_since(turn: Turn, earliest_ts: float) -> bool:
    try:
        return datetime.fromisoformat(turn.timestamp).timestamp() >= earliest_ts
    except ValueError:  # it has no time
        return False


def find_running_session_id(name: str, paths: NamedAgentParkPaths) -> str:
    """The ID of NAME's running session; raises OSError, ValueError, KeyError or TypeError if nothing names it.

    Claude Code's own record comes first, because a /clear gives the session an ID that named_agent_start never recorded.
    """
    live = find_live_session(name, paths.sessions_folder, paths.worktrees_folder)
    session_id = live.get("sessionId") if live else None
    return str(uuid.UUID(str(session_id or json.loads(paths.session_record(name).read_text(encoding="utf-8"))["session_id"])))


def find_running_session_transcript(name: str, paths: NamedAgentParkPaths) -> Path:
    session_id = find_running_session_id(name, paths)
    transcript = find_session_transcript(session_id, paths.claude_projects_folder)
    if transcript is None:
        raise FileNotFoundError(f"session {session_id} has no transcript")
    return transcript


def find_ending_session_transcript(name: str, paths: NamedAgentParkPaths, log: Callable[[str], None]) -> Path | None:
    """The transcript of NAME's running session, or None with a log line: a hand-off goes on without it."""
    try:
        return find_running_session_transcript(name, paths)
    except (OSError, ValueError, KeyError, TypeError) as error:
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: warning: the new session can't read {name}'s old dialog: {type(error).__name__}: {error}")
        return None


def find_session_to_reopen(name: str, transcript: Path | None, paths: NamedAgentParkPaths, run: Runner, log: Callable[[str], None]) -> str | None:
    """The ID of this parked session if the next start should go on with it: a coder's with room left in its context, or in the middle of a job."""
    if not is_coder(name):
        return None
    tokens = context_tokens_or_none(transcript) if transcript else None
    has_room = tokens is not None and tokens / CONTEXT_WINDOW_TOKENS < handoff_threshold(name)
    if not has_room and not is_in_middle_of_job(name, run, log):
        return None
    try:
        return find_running_session_id(name, paths)
    except (OSError, ValueError, KeyError, TypeError):  # already logged, with the missing transcript
        return None


def is_in_middle_of_job(name: str, run: Runner, log: Callable[[str], None]) -> bool:
    """Whether a pull request from one of NAME's branches is open; also True if that can't be checked."""
    try:
        return bool(find_open_pull_requests(name, run, os.environ).strip())
    except Exception as error:  # noqa: BLE001 - a session kept for nothing costs less than one lost in the middle of a job
        log(f"{NAMED_AGENT_PARK_TOOL_NAME}: warning: can't tell whether {name} has an open pull request, so its session is kept: {error}")
        return True


def read_session_status(name: str, paths: NamedAgentParkPaths) -> object:
    """Claude Code's status of NAME's live session, or None if it isn't live."""
    session = find_live_session(name, paths.sessions_folder, paths.worktrees_folder)
    return session.get("status") if session else None


def is_session_busy(name: str, paths: NamedAgentParkPaths) -> bool:
    return read_session_status(name, paths) in SESSION_BUSY_STATUSES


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


if __name__ == "__main__":
    print(f"{NAMED_AGENT_PARK_TOOL_NAME}: this module is a helper; run the tool instead: {NAMED_AGENT_PARK_COMMAND} NAME GITHUB_ACCOUNT", file=sys.stderr)
    sys.exit(2)
