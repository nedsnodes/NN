"""Claude Code UserPromptSubmit hook: tell a named agent to hand off once its context is large.

Usage (from .claude/settings.json; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python "$CLAUDE_PROJECT_DIR/src/nn/agent_systems/named_agents/named_agent_context_handoff_hook.py" 2>/dev/null || true

On each prompt (a user message or a background-task notification) it:
  1. does nothing unless the session's project folder is ~/NN-worktrees/NAME and NAME is a
     roster name (so mini-agent reviews, agent_session_fork forks and test folders stay silent);
  2. reads the context in use from the last main-thread assistant entry of the transcript
     (input + cache read + cache creation tokens) over a 1M-token window;
  3. once that passes 33% (50% for a coder or test_coder, 90% for an expert), prints a reminder as additionalContext,
     once per session, and records the session under
     ~/.local/state/nn-agents/context-handoff-hook/ so it isn't repeated.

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
import sys
import traceback
from datetime import datetime
from pathlib import Path

# Same as named_agent_create.NAMED_AGENT_NAME_PATTERN (a test keeps them equal); copied so the
# hook imports nothing from nn.
NAMED_AGENT_NAME_PATTERN = re.compile(
    r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*_(?:manager|expert|tester|coder)(?:_\d+)?|[a-z][a-z0-9]*(?:-[a-z0-9]+)*-(?:leader|manager|expert|tester)(?:-\d+)?"
)
NAMED_AGENT_EXPERT_PATTERN = re.compile(r".*[-_]expert(?:[-_]\d+)?")
NAMED_AGENT_CODER_PATTERN = re.compile(r".*_coder(?:_\d+)?")  # a test_coder too
CONTEXT_WINDOW_TOKENS = 1_000_000
HANDOFF_THRESHOLD = 0.33
CODER_HANDOFF_THRESHOLD = 0.50
EXPERT_HANDOFF_THRESHOLD = 0.90
TRANSCRIPT_TAIL_BYTES = 2_000_000
# The reminder's text, with {percent}, {threshold} and {name}; its master is in NN Agent Instructions.
# Read the same way as nn.common.prompt_file__common.read_prompt_file, without importing it (see above).
REMINDER_FILE = Path(__file__).with_name("named_agent_context_handoff_hook__prompt.md")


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
        usage = (entry.get("message") or {}).get("usage") or {}
        tokens = sum(usage.get(key) or 0 for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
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
    reminder = (
        REMINDER_FILE.read_text(encoding="utf-8")
        .removesuffix("\n")
        .format(percent=round(100 * tokens / CONTEXT_WINDOW_TOKENS), threshold=round(100 * threshold), name=name)
    )
    state_folder.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"{name} {tokens}\n")
    return reminder


def main(stdin=sys.stdin, stdout=sys.stdout, environ=os.environ, home: Path | None = None) -> int:
    home = home or Path.home()
    state_folder = home / ".local" / "state" / "nn-agents" / "context-handoff-hook"
    try:
        hook_input = json.load(stdin)
        project_dir = Path(environ.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or "")
        reminder = reminder_or_none(hook_input, project_dir, home / "NN-worktrees", state_folder)
        if reminder:
            stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": reminder}}))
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
