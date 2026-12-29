"""Claude Code UserPromptSubmit hook: tell a named agent to hand off once its context is large, and that its park waits.

Usage (from .claude/settings.json; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python "$CLAUDE_PROJECT_DIR/src/nn/agent_systems/named_agents/named_agent_context_handoff_hook.py" 2>/dev/null || true

On each prompt (a user message or a background-task notification) it:
  1. does nothing unless the session's project folder is ~/NN-worktrees/NAME and NAME is a
     roster name (so mini-agent reviews, agent_session_fork forks and test folders stay silent);
  2. reads the context in use from the last main-thread assistant entry of the transcript
     (input + cache read + cache creation tokens of the last request that the entry covers) over a 1M-token window;
  3. once that passes 33% (30% for a coder or test_coder, 50% for an expert), prints a reminder as additionalContext,
     once per session, and records the session under
     ~/.local/state/nn-agents/context-handoff-hook/ so it isn't repeated;
  4. while a park or hand-off of NAME waits, says so at every prompt, in NAME's own session only: a claude that NAME runs,
     such as a mini-agent, inherits NN_AGENT_NAME but isn't in NAME's session record.

The reminder never forces anything: the agent hands off at its next stopping point. The hook
fires only when a prompt starts a turn, so a long turn can pass the threshold before the reminder.
It is stdlib only, so it runs the worktree's own copy with no install step, and it fails open:
any error is logged to the state folder and it exits 0 with no output. The settings command adds
"|| true", so a missing script or Python can't exit 2, which would block the prompt. It runs the
file by path rather than with uv run -m, so each worktree's settings and code always match and no
uv start-up is paid on every prompt.
"""

import json
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

# Same as named_agent_create.NAMED_AGENT_NAME_PATTERN (a test keeps them equal); copied so the
# hook imports nothing from nn.
NAMED_AGENT_NAME_PATTERN = re.compile(
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|coder)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert)(?:-\d+)?"
)
NAMED_AGENT_EXPERT_PATTERN = re.compile(r".*[-_]expert(?:[-_]\d+)?")
NAMED_AGENT_CODER_PATTERN = re.compile(r".*_coder(?:_\d+)?")  # a test_coder too
CONTEXT_WINDOW_TOKENS = 1_000_000
HANDOFF_THRESHOLD = 0.33
CODER_HANDOFF_THRESHOLD = 0.30
EXPERT_HANDOFF_THRESHOLD = 0.50
TRANSCRIPT_TAIL_BYTES = 2_000_000
# The reminder's text, with {percent}, {threshold}, {name} and {note}, the session's own note file; its master is in NN Agent Instructions.
# Read the same way as nn.common.prompt_file__common.read_prompt_file, without importing it (see above).
REMINDER_FILE = Path(__file__).with_name("named_agent_context_handoff_hook__prompt.md")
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

Runner = Callable[..., subprocess.CompletedProcess]


def named_agent_name_or_none(project_dir: Path, worktrees_folder: Path) -> str | None:
    """NAME when project_dir is worktrees_folder/NAME and NAME is a roster name, else None."""
    if project_dir.parent != worktrees_folder or not NAMED_AGENT_NAME_PATTERN.fullmatch(project_dir.name):
        return None
    return project_dir.name


def is_coder(name: str) -> bool:
    return NAMED_AGENT_CODER_PATTERN.fullmatch(name) is not None


def handoff_threshold(name: str) -> float:
    if is_coder(name):
        return CODER_HANDOFF_THRESHOLD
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


def context_tokens_or_none(transcript: Path) -> int | None:
    """Context in use at the transcript's last main-thread assistant entry, or None if it has none yet."""
    if not transcript.exists():
        return None  # a session's first prompt comes before its transcript file
    with transcript.open("rb") as file:
        file.seek(max(0, transcript.stat().st_size - TRANSCRIPT_TAIL_BYTES))
        lines = file.read().splitlines()
    for line in reversed(lines):
        if b'"assistant"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the first line of the tail is usually cut
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        tokens = count_context_tokens((entry.get("message") or {}).get("usage") or {})
        if tokens:
            return tokens
    return None


def reminder_or_none(hook_input: dict, project_dir: Path, worktrees_folder: Path, state_folder: Path) -> str | None:
    """The reminder to inject for this prompt, or None; records the session when it returns one."""
    name = named_agent_name_or_none(project_dir, worktrees_folder)
    session_id = hook_input.get("session_id")
    transcript_path = hook_input.get("transcript_path")
    if name is None or not session_id or not transcript_path:
        return None
    marker = state_folder / f"{session_id}.reminded"
    if marker.exists():
        return None
    tokens = context_tokens_or_none(Path(transcript_path))
    threshold = handoff_threshold(name)
    if tokens is None or tokens / CONTEXT_WINDOW_TOKENS < threshold:
        return None
    # Read before the marker is written, so a broken prompt file doesn't use up the session's one reminder.
    note = find_session_handoff_note(state_folder.parent, name, session_id)
    reminder = (
        REMINDER_FILE.read_text(encoding="utf-8")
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
    name, session_id = environment.get("NN_AGENT_NAME"), hook_input.get("session_id")
    if not name or not is_own_session(session_id, paths.session_record(name)):
        return None
    for suffix in PARK_HELPER_SESSION_SUFFIXES:
        helper = f"{name}{suffix}"
        try:
            is_waiting = run(["tmux", "has-session", "-t", f"={helper}"], capture_output=True, text=True, timeout=TMUX_TIMEOUT_S).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return None
        if is_waiting:
            note = find_session_handoff_note(paths.state_folder, name, str(session_id))
            prompt_file = AUTOMATIC_PARK_WAITS_FILE if suffix == AUTOMATIC_PARK_SESSION_SUFFIX else PARK_WAITS_FILE
            return prompt_file.read_text(encoding="utf-8").removesuffix("\n").format(helper=helper, note=note)
    return None


def main(stdin=sys.stdin, stdout=sys.stdout, environ=os.environ, home: Path | None = None, run: Runner = subprocess.run) -> int:
    home = home or Path.home()
    nn_agents_state_folder = home / ".local" / "state" / "nn-agents"
    state_folder = nn_agents_state_folder / "context-handoff-hook"
    try:
        hook_input = json.load(stdin)
        project_dir = Path(environ.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "")
        # The reminder comes last, because it is given only once: a failure before it doesn't use it up.
        texts = [
            build_park_waits_reminder(hook_input, environ, ParkStatePaths(nn_agents_state_folder), run),
            reminder_or_none(hook_input, project_dir, home / "NN-worktrees", state_folder),
        ]
        if any(texts):
            context = "\n\n".join(filter(None, texts))
            stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}))
    except Exception:  # noqa: BLE001 - fail open: a broken hook must never block a prompt
        try:
            state_folder.mkdir(parents=True, exist_ok=True)
            with (state_folder / "errors.log").open("a") as log:
                log.write(f"{datetime.now().isoformat(timespec='seconds')} {traceback.format_exc()}\n")
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
