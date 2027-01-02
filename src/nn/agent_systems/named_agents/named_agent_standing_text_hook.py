"""Claude Code SessionStart and PreCompact hook: keep a named agent's instructions current across a compaction, and give it its talk with the user back.

A compaction keeps the system prompt that the session started with. So this hook, in the agent's own session only:
- before a compaction, moves the worktree to origin/main if no branch is checked out and nothing would be lost, so that Claude Code
  loads main's AGENTS.md and skills afterwards;
- after it, exports the agent's instructions doc, builds the standing text from it, and prints it if it differs from the one in the
  system prompt. It never changes NAME/standing_text.md: a second compaction drops what the hook printed after the first, so the
  comparison must stay with the system prompt;
- after it, also writes the session's talk with the user, word for word, to NAME/talk_with_user.md, and tells the agent to read that file,
  because the summary can lack what the user said. nn-leader's newest session in the Claude desktop app gets this too, and nothing else.

.claude/settings.json runs ~/NN's copy, because ~/NN's named_agent_start wrote the text that it compares with. It isn't a command for agents.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_context_handoff_hook import is_newest_nn_leader_session, is_own_session
from nn.agent_systems.named_agents.named_agent_instructions_export import InstructionsExportError, export_named_agent_instructions
from nn.agent_systems.named_agents.named_agent_session_dialog import write_talk_with_user
from nn.agent_systems.named_agents.named_agent_standing_text import build_standing_text, find_shared_texts
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths
from nn.agent_systems.named_agents.named_agent_worktree_refresh import GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S, refresh_named_agent_worktree
from nn.agent_systems.named_agents.waiting_messages__common import NN_LEADER

# Claude Code cuts what a hook prints above this many characters.
HOOK_OUTPUT_MAX_CHARACTERS = 10_000

Runner = Callable[..., subprocess.CompletedProcess]


def run_standing_text_hook(
    hook_input: Mapping[str, object],
    environment: Mapping[str, str],
    paths: NamedAgentStartPaths,
    run: Runner = subprocess.run,
    *,
    home: Path | None = None,
    platform: str = sys.platform,
) -> str | None:
    """Do what the event asks for; return the text to print, or None."""
    name = environment.get("NN_AGENT_NAME")
    event = hook_input.get("hook_event_name")
    is_after_compaction = event == "SessionStart" and hook_input.get("source") == "compact"
    if not name or not is_own_session(hook_input.get("session_id"), paths.session_record(name)):
        if is_after_compaction and is_newest_nn_leader_session(hook_input, environment, home or Path.home(), platform):  # in the desktop app
            return describe_talk_with_user(hook_input, NN_LEADER, paths) or None
        return None
    if is_after_compaction:
        talk = describe_talk_with_user(hook_input, name, paths)
        opening = f"{talk}\n\n" if talk else ""
        try:
            instructions = describe_current_standing_text(name, paths, run, HOOK_OUTPUT_MAX_CHARACTERS - len(opening))
        except Exception as error:  # noqa: BLE001 - whatever it is, the agent still gets its talk with the user
            instructions = f"Your current instructions could not be put together. Read {paths.instructions(name)} before you go on.\n\nThe cause: {error}"
        return (opening + instructions.strip())[:HOOK_OUTPUT_MAX_CHARACTERS]
    if event == "PreCompact" and is_head_detached(paths.worktree(name), run):
        refresh_named_agent_worktree(paths.worktree(name), run)
    return None


def is_head_detached(worktree: Path, run: Runner) -> bool:
    try:
        command = ["git", "-C", str(worktree), "symbolic-ref", "--quiet", "HEAD"]
        return run(command, capture_output=True, text=True, timeout=GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S).returncode == 1
    except (OSError, subprocess.TimeoutExpired):
        return False


def describe_talk_with_user(hook_input: Mapping[str, object], name: str, paths: NamedAgentStartPaths) -> str:
    """Write the session's talk with the user to NAME/talk_with_user.md; return the line that tells the agent of it, or "" if the user typed nothing."""
    transcript, talk_file = Path(str(hook_input.get("transcript_path"))), paths.talk_with_user(name)
    try:
        if not write_talk_with_user(transcript, talk_file, paths.previous_dialog(name)):
            return ""
    except Exception as error:  # noqa: BLE001 - whatever it is, the agent still gets its instructions
        with contextlib.suppress(OSError):  # the line below says what matters
            talk_file.unlink(missing_ok=True)  # one from an earlier compaction lacks what came since
        cause = " ".join(f"{type(error).__name__}: {error}".split())
        return (
            f"Your last talk with the user could not be written to a file for you ({cause}). The summary of your conversation may lack details of it, "
            f"so before you go on, look in the transcript, {transcript}, for what the user said."
        )
    return (
        f"Your last talk with the user, word for word, is in {talk_file}: read that whole file before you go on, "
        "because the summary of your conversation may lack details of it."
    )


def describe_current_standing_text(name: str, paths: NamedAgentStartPaths, run: Runner, max_characters: int) -> str:
    """What the agent must know of its instructions now. Raises what build_standing_text does."""
    instructions_file = paths.instructions(name)
    warning = ""
    try:
        export_named_agent_instructions(name, instructions_file, paths.nn_gdocs_program, run)
    except InstructionsExportError as error:
        warning = f"Your instructions doc could not be exported, so what follows is from {instructions_file} as it was: {error}\n\n"
    text = build_standing_text(name, instructions_file, paths.shared_texts)
    try:
        is_unchanged = paths.standing_text(name).read_text(encoding="utf-8") == text
    except (OSError, UnicodeDecodeError):  # such as a session that started before this file existed
        is_unchanged = False
    if is_unchanged:
        return f"{warning}Your instructions are unchanged: the ones in your system prompt are current."
    output = (
        f"{warning}Your instructions have changed: the text below replaces the instructions in your system prompt, so where they differ, follow this one. "
        f"If your session is reopened later, its system prompt is newer again and counts instead of this text.\n\n{text.strip()}"
    )
    if len(output) <= max_characters:
        return output
    shared = " and ".join(str(file) for file in find_shared_texts(name, paths.shared_texts))
    return (
        f"Your instructions have changed, and are too long to print here. Read {instructions_file} before you go on. "
        f'If it has the heading "Durable", only that part counts now, and with it {shared}: read those too. '
        f"All this replaces the instructions in your system prompt; where they differ, follow the files.\n\n{warning}"
    )


def main() -> int:
    try:
        output = run_standing_text_hook(json.load(sys.stdin), os.environ, NamedAgentStartPaths())
    except Exception as error:  # noqa: BLE001 - a hook must never stop a compaction; if it prints nothing, the standing text tells the agent what to do
        print(f"named_agent_standing_text_hook: {type(error).__name__}: {error}", file=sys.stderr)
        return 0
    if output:
        print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
