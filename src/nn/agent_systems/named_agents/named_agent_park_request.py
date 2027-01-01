"""Whether a program may ask a named agent to park, right after it connected the agent's session to Remote Control again.

After a reconnect, the Claude app can show the agent under a wrong title until its next new session starts. The rules are in
agent_systems__contract, section 18, "Ask to park".

It is a helper of named_agents_reconnect_and_continue, not a command.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import is_coder
from nn.agent_systems.named_agents.named_agent_message_wake_hook import NN_LEADER
from nn.agent_systems.named_agents.named_agent_park_helper import did_user_write_lately
from nn.agent_systems.named_agents.named_agent_park_helper_start import (
    AUTOMATIC_PARK_SESSION_SUFFIX,
    PARK_SESSION_SUFFIX,
    QUIET_PARK_SESSION_SUFFIX,
)
from nn.agent_systems.named_agents.named_agent_session_account import may_go_on_with_account
from nn.agent_systems.named_agents.named_agent_session_record import find_session_transcript, find_usage_limit_line

TMUX_TIMEOUT_S = 10

Runner = Callable[..., subprocess.CompletedProcess]


def may_park_early(name: str, session_id: str, claude_projects_folder: Path, claude_json: Path, now_ts: float, run: Runner) -> bool:
    """Whether the agent loses little by a new session, nobody needs this one open, and a line typed into it starts a turn."""
    if name == NN_LEADER or is_coder(name):  # what a coder knows is worth more than its title
        return False
    try:
        transcript = find_session_transcript(session_id, claude_projects_folder)
        if transcript is None or find_usage_limit_line(transcript) is not None:
            return False
        # In a session of another account, the line would only bring up the account question.
        if not may_go_on_with_account(transcript, claude_json) or did_user_write_lately(transcript, now_ts):
            return False
    except (OSError, ValueError, TypeError):  # the run has already warned of a transcript or an account that it can't read
        return False
    return not may_be_parking(name, run)


def may_be_parking(name: str, run: Runner) -> bool:
    """Whether a park of the agent already waits or closes its session; also True if tmux can't tell."""
    return any(may_tmux_session_exist(f"{name}{suffix}", run) for suffix in (PARK_SESSION_SUFFIX, QUIET_PARK_SESSION_SUFFIX, AUTOMATIC_PARK_SESSION_SUFFIX))


def may_tmux_session_exist(tmux_session: str, run: Runner) -> bool:
    """Whether the session of a park helper exists; also True if tmux can't tell."""
    try:
        return run(["tmux", "has-session", "-t", f"={tmux_session}"], capture_output=True, text=True, timeout=TMUX_TIMEOUT_S).returncode != 1
    except (OSError, subprocess.TimeoutExpired) as error:
        log_unusual_event(
            "428f68fa349a488aa73c88d010220f65",
            "program_failed",
            "tmux can't say whether an agent is parking, so it counts as parking",
            error,
            tmux_session=tmux_session,
        )
        return True


if __name__ == "__main__":
    sys.stderr.write(
        "named_agents_reconnect_and_continue: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agents_reconnect_and_continue\n"
    )
    sys.exit(2)
