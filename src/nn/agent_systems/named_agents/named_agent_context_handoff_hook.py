"""Claude Code UserPromptSubmit hook: tell a named agent to hand off once its context is large, that its park waits, and what messages waited.

Usage (from .claude/settings.json; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python "$CLAUDE_PROJECT_DIR/src/nn/agent_systems/named_agents/named_agent_context_handoff_hook.py" 2>/dev/null || true

On each prompt (a user message or a background-task notification) it:
  1. does nothing unless the session's project folder is ~/NN-worktrees/NAME and NAME is a
     roster name (so mini-agent reviews, agent_session_fork forks and test folders stay silent);
  2. reads the context in use from the last main-thread assistant entry of the transcript
     (input + cache read + cache creation tokens of the last request that the entry covers) over a 1M-token window;
  3. once that passes 45% (50% for an expert), prints a reminder as additionalContext,
     and records the session under ~/.local/state/nn-agents/context-handoff-hook/ so it isn't repeated before
     the next compaction. nn-leader in the desktop app, where the park command can't run, gets a text of its own;
  4. while a park or hand-off of NAME waits, says so at every prompt, in NAME's own session only: a claude that NAME runs,
     such as a mini-agent, inherits NN_AGENT_NAME but isn't in NAME's session record;
  5. adds the messages that waited for a prompt of NAME, also in its own session only (waiting_messages__common.py). They get the room
     that the other texts leave. nn-leader's wait on ned-box, so on the Mac the hook gets them over ssh, for its newest session only: in
     the desktop app, an old chat stays open after a hand-off.

The reminder never forces anything: the agent hands off at its next stopping point. The hook
fires only when a prompt starts a turn, so a long turn can pass the threshold before the reminder.
It is stdlib only, so it runs the worktree's own copy with no install step, and it fails open:
any error is logged to the state folder, the other texts still come, and it exits 0. The settings command adds
"|| true", so a missing script or Python can't exit 2, which would block the prompt. It runs the
file by path rather than with uv run -m, so each worktree's settings and code always match and no
uv start-up is paid on every prompt.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import traceback
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any

if __package__:
    from nn.agent_systems.named_agents import waiting_messages__common as waiting_messages
else:  # run by path, as the settings do: then nn is missing, or is ~/NN's and not this worktree's
    import waiting_messages__common as waiting_messages

# Same as named_agent_create.NAMED_AGENT_NAME_PATTERN (a test keeps them equal); copied so the
# hook imports nothing from nn but waiting_messages__common, which is stdlib only too.
NAMED_AGENT_NAME_PATTERN = re.compile(
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|coder)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert)(?:-\d+)?"
)
NAMED_AGENT_EXPERT_PATTERN = re.compile(r".*[-_]expert(?:[-_]\d+)?")
NAMED_AGENT_CODER_PATTERN = re.compile(r".*_coder(?:_\d+)?")  # a test_coder too
CONTEXT_WINDOW_TOKENS = 1_000_000
HANDOFF_THRESHOLD = 0.45
EXPERT_HANDOFF_THRESHOLD = 0.50
TRANSCRIPT_TAIL_BYTES = 2_000_000
COMPACTION_SUBTYPE = "compact_boundary"  # of the transcript's entry for a compaction
COMPACTION_MARKER = f'"{COMPACTION_SUBTYPE}"'.encode()
# The reminder's text, with {percent}, {threshold} and {name}, or for nn-leader in the desktop app {note}, the session's own note file, in place of {name}.
# Read the same way as nn.common.prompt_file__common.read_prompt_file, without importing it (see above).
REMINDER_FILE = Path(__file__).with_name("named_agent_context_handoff_hook__prompt.md")
DESKTOP_APP_REMINDER_FILE = Path(__file__).with_name("named_agent_context_handoff_hook_desktop_app__prompt.md")
PARK_WAITS_FILE = Path(__file__).with_name("named_agent_context_handoff_hook_park_waits__prompt.md")  # with {helper} and {note}
# With {helper}. An automatic park keeps the session for the next start, so it needs no note, and its helper waits for background work.
AUTOMATIC_PARK_WAITS_FILE = Path(__file__).with_name("named_agent_context_handoff_hook_automatic_park_waits__prompt.md")
# The park helper's tmux session is NAME and one of these: while it waits for quiet, in a park that NAME asked for or in an automatic one,
# and while it ends NAME's session.
QUIET_PARK_SESSION_SUFFIX = "-quiet-park"
AUTOMATIC_PARK_SESSION_SUFFIX = "-automatic-park"
PARK_SESSION_SUFFIX = "-park"  # same as named_agent_message_wake_hook.PARK_SESSION_SUFFIX
PARK_HELPER_SESSION_SUFFIXES = (QUIET_PARK_SESSION_SUFFIX, AUTOMATIC_PARK_SESSION_SUFFIX, PARK_SESSION_SUFFIX)
TMUX_TIMEOUT_S = 2
SESSION_RECORD_FILE_NAME = "session_record.json"
# Claude Code cuts what a hook adds to a short preview above 10,000 characters.
ADDED_TEXTS_MAX_CHARACTERS = 9_000
NN_AGENTS_STATE_FOLDER = Path(".local/state/nn-agents")  # in the home folder
HOOK_STATE_FOLDER = NN_AGENTS_STATE_FOLDER / "context-handoff-hook"
SSH_TIMEOUT_S = 3
HEADLESS_ENTRYPOINT = "sdk-cli"  # CLAUDE_CODE_ENTRYPOINT of claude -p; same as named_agent_session_record.PROGRAM_ENTRYPOINT

Runner = Callable[..., subprocess.CompletedProcess]


def named_agent_name_or_none(project_dir: Path, worktrees_folder: Path) -> str | None:
    """NAME when project_dir is worktrees_folder/NAME and NAME is a roster name, else None."""
    if project_dir.parent == worktrees_folder and NAMED_AGENT_NAME_PATTERN.fullmatch(project_dir.name):
        return project_dir.name
    return None


def is_coder(name: str) -> bool:
    return NAMED_AGENT_CODER_PATTERN.fullmatch(name) is not None


def handoff_threshold(name: str) -> float:
    return EXPERT_HANDOFF_THRESHOLD if NAMED_AGENT_EXPERT_PATTERN.fullmatch(name) else HANDOFF_THRESHOLD


def add_input_tokens(counts: Mapping[str, Any]) -> int:
    return sum(counts.get(key) or 0 for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def count_context_tokens(usage: Mapping[str, Any]) -> int:
    """The context of the last request of the main model that a transcript entry's usage covers, or 0 if the entry says nothing about it.

    One entry can cover several requests, for example when the agent asked Claude Code's advisor tool. The totals in usage are then their
    sum, about twice the context. usage's iterations list each request: "message" is the main model's, "advisor_message" the advisor's.
    An entry whose totals are 0, as after an API error, says nothing: after a compaction, its iterations can still hold the old context.
    """
    if not add_input_tokens(usage):
        return 0
    requests = [request for request in usage.get("iterations") or [] if request.get("type") == "message"]
    return add_input_tokens(requests[-1] if requests else usage)


@dataclass(frozen=True)
class LastRequest:
    """The last request of the session's own agent that a transcript tells the context of."""

    entry: dict[str, Any]  # its assistant entry
    context_tokens: int


def find_last_request(transcript: Path) -> LastRequest | None:
    """From the transcript's last main-thread assistant entry that says how large the context is; None if it has none yet, or none since the last compaction."""
    if not transcript.exists():
        return None  # a session's first prompt comes before its transcript file
    for entry in read_entries_from_end(transcript, TRANSCRIPT_TAIL_BYTES, b'"assistant"', COMPACTION_MARKER):
        if entry.get("subtype") == COMPACTION_SUBTYPE:  # the entries before it tell the old size
            return None
        tokens = count_context_tokens((entry.get("message") or {}).get("usage") or {}) if entry.get("type") == "assistant" else 0
        if tokens:
            return LastRequest(entry, tokens)
    return None


def read_last_compaction_time(transcript: Path) -> datetime | None:
    """When the session was last compacted; None if it never was. Reads the whole transcript, because that can be long ago."""
    content = transcript.read_bytes()
    end = len(content)
    while (found := content.rfind(COMPACTION_MARKER, 0, end)) >= 0:
        end = content.rfind(b"\n", 0, found) + 1
        entry = json.loads(content[end:].split(b"\n", 1)[0])
        if entry.get("subtype") == COMPACTION_SUBTYPE:
            return datetime.fromisoformat(entry["timestamp"])
    return None


def context_tokens_or_none(transcript: Path) -> int | None:
    """Context in use at the transcript's last request, or None if it has none yet."""
    request = find_last_request(transcript)
    return request.context_tokens if request else None


def read_assistant_entries_from_end(transcript: Path, tail_bytes: int) -> Iterator[dict]:
    """The main-thread assistant entries in the last tail_bytes of the transcript, last one first."""
    return (entry for entry in read_entries_from_end(transcript, tail_bytes, b'"assistant"') if entry.get("type") == "assistant")


def read_entries_from_end(transcript: Path, tail_bytes: int, *markers: bytes) -> Iterator[dict]:
    """The main-thread entries in the last tail_bytes of the transcript whose line holds one of markers, last one first."""
    with transcript.open("rb") as file:
        file.seek(max(0, transcript.stat().st_size - tail_bytes))
        lines = file.read().splitlines()
    for line in reversed(lines):
        if not any(marker in line for marker in markers):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the first line of the tail is usually cut
        if isinstance(entry, dict) and not entry.get("isSidechain"):
            yield entry


def was_reminded_since_compaction(marker: Path, transcript: Path) -> bool:
    if not marker.exists():
        return False
    compacted_at = read_last_compaction_time(transcript)
    return compacted_at is None or compacted_at.timestamp() <= marker.stat().st_mtime


def reminder_or_none(
    hook_input: Mapping[str, Any], environment: Mapping[str, str], project_dir: Path, worktrees_folder: Path, state_folder: Path
) -> str | None:
    """The reminder to inject for this prompt, or None; records the session when it returns one."""
    name = named_agent_name_or_none(project_dir, worktrees_folder)
    session_id = hook_input.get("session_id")
    transcript_path = hook_input.get("transcript_path")
    if not name or not session_id or not transcript_path:
        return None
    tokens = context_tokens_or_none(Path(transcript_path)) or 0
    threshold = handoff_threshold(name)
    marker = state_folder / f"{session_id}.reminded"
    if tokens / CONTEXT_WINDOW_TOKENS < threshold or was_reminded_since_compaction(marker, Path(transcript_path)):
        return None
    # Read before the marker is written, so a broken prompt file doesn't use up the reminder.
    note = find_session_handoff_note(state_folder.parent, name, session_id)
    is_in_desktop_app = name == waiting_messages.NN_LEADER and not environment.get("TMUX")
    reminder = (
        (DESKTOP_APP_REMINDER_FILE if is_in_desktop_app else REMINDER_FILE)
        .read_text(encoding="utf-8")
        .removesuffix("\n")
        .format(percent=round(100 * tokens / CONTEXT_WINDOW_TOKENS), threshold=round(100 * threshold), name=name, note=note)
    )
    state_folder.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"{name} {tokens}\n")
    return reminder


def find_session_handoff_note(state_folder: Path, name: str, session_id: str) -> Path:
    """The file for the session handoff note of NAME's session; state_folder is ~/.local/state/nn-agents."""
    return state_folder / name / "session_handoff_notes" / f"{session_id}.md"


def find_session_record(state_folder: Path, name: str) -> Path:
    """The file that names NAME's current session (named_agent_session_record.py)."""
    return state_folder / name / SESSION_RECORD_FILE_NAME


def find_project_folder(hook_input: Mapping[str, Any], environment: Mapping[str, str]) -> Path:
    return Path(environment.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "")


def is_own_session(session_id: object, session_record: Path) -> bool:
    """Whether NAME's session record names this session."""
    try:
        return bool(session_id) and json.loads(session_record.read_text(encoding="utf-8"))["session_id"] == session_id
    except (OSError, ValueError, KeyError, TypeError):
        return False


@dataclass(frozen=True)
class ParkStatePaths:
    """What build_park_waits_reminder uses of named_agent_start_inputs' NamedAgentStartPaths, which this file can't import."""

    state_folder: Path

    def session_record(self, name: str) -> Path:
        return find_session_record(self.state_folder, name)


def build_park_waits_reminder(
    hook_input: Mapping[str, object], environment: Mapping[str, str], paths: ParkStatePaths, run: Runner = subprocess.run
) -> str | None:
    """What NAME must know at this prompt if its park or hand-off waits, or None."""
    name = environment.get("NN_AGENT_NAME")
    session_id = hook_input.get("session_id")
    if not name or not is_own_session(session_id, paths.session_record(name)):
        return None
    for suffix in PARK_HELPER_SESSION_SUFFIXES:
        helper = f"{name}{suffix}"
        try:
            done = run(["tmux", "has-session", "-t", f"={helper}"], capture_output=True, text=True, timeout=TMUX_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode == 0:
            note = find_session_handoff_note(paths.state_folder, name, str(session_id))
            prompt_file = AUTOMATIC_PARK_WAITS_FILE if suffix == AUTOMATIC_PARK_SESSION_SUFFIX else PARK_WAITS_FILE
            return prompt_file.read_text(encoding="utf-8").removesuffix("\n").format(helper=helper, note=note)
    return None


def note_newest_session(session_list: Path, session_id: str) -> bool:
    """Note the session at its first prompt; return whether it is the newest of those noted."""
    noted = session_list.read_text(encoding="utf-8").split() if session_list.exists() else []
    if session_id in noted:
        return noted[-1] == session_id
    session_list.parent.mkdir(parents=True, exist_ok=True)
    with session_list.open("a", encoding="utf-8") as file:
        file.write(f"{session_id}\n")
    return True


def is_newest_nn_leader_session(hook_input: Mapping[str, Any], environment: Mapping[str, str], home: Path, platform: str) -> bool:
    """Whether this is nn-leader's newest session on the Mac, also in the desktop app, where no session record names it; not a claude -p that it runs."""
    nn_leader, session_id = waiting_messages.NN_LEADER, hook_input.get("session_id")
    if platform != "darwin" or find_project_folder(hook_input, environment) != home / "NN-worktrees" / nn_leader:
        return False
    if environment.get("CLAUDE_CODE_ENTRYPOINT") == HEADLESS_ENTRYPOINT or not session_id:
        return False
    return note_newest_session(home / NN_AGENTS_STATE_FOLDER / nn_leader / "prompted_sessions.txt", session_id)


def fetch_nn_leader_messages(home: Path, room: int, run: Runner) -> waiting_messages.PromptDelivery | None:
    """Take nn-leader's waiting messages on ned-box, and save here those that come as a path; None if the config doesn't name ned-box."""
    config = json.loads((home / ".config/nn-agents/nn-agents.json").read_text(encoding="utf-8"))
    destination = config.get("ned_box_ssh_destination")
    if not destination:
        return None
    folder = home / NN_AGENTS_STATE_FOLDER / "messages"
    options = shlex.join([waiting_messages.NN_LEADER, "--room", str(room), "--folder", str(folder)])
    remote = f"python3 {waiting_messages.SCRIPT_ON_NED_BOX} {options}"
    command = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={SSH_TIMEOUT_S}", destination, remote]
    done = run(command, capture_output=True, text=True, timeout=SSH_TIMEOUT_S, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise RuntimeError(f"ssh exited {done.returncode}: {done.stderr.strip()[-500:]}")
    answer = json.loads(done.stdout)
    delivery = waiting_messages.PromptDelivery(answer["text"], answer["files"], answer["warnings"])
    for name, text in delivery.files.items():
        try:
            waiting_messages.write_private_file(folder / name, text)
        except OSError as error:  # the messages are no longer waiting, so give the others all the same
            delivery.problems.append(f"{folder / name} couldn't be written: {type(error).__name__}: {error}")
    return delivery


def log_problem(home: Path, problem: str) -> None:
    folder = home / HOOK_STATE_FOLDER
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "errors.log").open("a") as log:
            log.write(f"{datetime.now().isoformat(timespec='seconds')} {problem}\n")
    except OSError:
        pass


def deliver_waiting_messages(hook_input: Mapping[str, Any], environment: Mapping[str, str], home: Path, room: int, run: Runner, platform: str) -> str | None:
    """The messages that waited for this prompt, in at most room characters, or None. They then wait no longer."""
    state_folder = home / NN_AGENTS_STATE_FOLDER
    if platform == "darwin":
        if not is_newest_nn_leader_session(hook_input, environment, home, platform):
            return None
        delivery = fetch_nn_leader_messages(home, room, run)
    else:
        name = environment.get("NN_AGENT_NAME")
        if not name or not is_own_session(hook_input.get("session_id"), find_session_record(state_folder, name)):
            return None
        delivery = waiting_messages.deliver_at_prompt(state_folder, name, room)
    if delivery is None:
        return None
    for problem in delivery.problems:
        log_problem(home, problem)
    return delivery.text


def build_added_texts(
    hook_input: Mapping[str, Any], environment: Mapping[str, str], project_dir: Path, home: Path, run: Runner, platform: str
) -> Iterator[str]:
    """Each text that this prompt gets. One that fails is logged, and the others still come."""
    room = ADDED_TEXTS_MAX_CHARACTERS
    builders = [
        lambda: build_park_waits_reminder(hook_input, environment, ParkStatePaths(home / NN_AGENTS_STATE_FOLDER), run),
        lambda: reminder_or_none(hook_input, environment, project_dir, home / "NN-worktrees", home / HOOK_STATE_FOLDER),
        # Last, because it gets the room that the others leave.
        lambda: deliver_waiting_messages(hook_input, environment, home, room, run, platform),
    ]
    for build in builders:
        try:
            text = build()
        except Exception:  # noqa: BLE001 - fail open: a broken hook must never block a prompt
            log_problem(home, traceback.format_exc())
            continue
        if text:
            room -= len(text + waiting_messages.SEPARATOR)
            yield text


def main(
    stdin: IO[str] = sys.stdin,
    stdout: IO[str] = sys.stdout,
    environ: Mapping[str, str] = os.environ,
    home: Path | None = None,
    run: Runner = subprocess.run,
    platform: str = sys.platform,
) -> int:
    home = home or Path.home()
    try:
        hook_input = json.load(stdin)
        project_dir = find_project_folder(hook_input, environ)
        context = waiting_messages.SEPARATOR.join(build_added_texts(hook_input, environ, project_dir, home, run, platform))
        if context:
            stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}))
    except Exception:  # noqa: BLE001 - fail open, as above
        log_problem(home, traceback.format_exc())
    return 0


if __name__ == "__main__":
    sys.exit(main())
