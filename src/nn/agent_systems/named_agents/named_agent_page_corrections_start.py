"""Start pinfo_manager's check of Pinfo pages, nn.pinfo.session_end_page_corrections, when a named agent parks or hands off.

named_agent_park's helper calls this once the turn that asked for the park has ended; it is no command. The check asks a copy of the session
which sentences on NN's pages are wrong. A copy costs little only while the session's prompt cache is warm, so the check starts before the
quiet wait. A copy of a coder's or a resumed session can't use that cache, so those are left out. The program runs apart from the helper,
which never waits for it: nothing here may delay or fail a park.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_context_handoff_hook import context_tokens_or_none, is_coder
from nn.agent_systems.named_agents.named_agent_last_agent_messages import read_record
from nn.agent_systems.named_agents.named_agent_park_helper_start import NAMED_AGENT_PARK_COMMAND
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config

if TYPE_CHECKING:  # named_agent_park_helper imports this module
    from nn.agent_systems.named_agents.named_agent_park_helper import NamedAgentParkPaths

PAGE_CORRECTIONS_MODULE = "nn.pinfo.session_end_page_corrections"
PAGE_CORRECTIONS_ON_CONFIG_KEY = "session_end_page_corrections_on"
PAGE_CORRECTIONS_MIN_CONTEXT_CONFIG_KEY = "session_end_page_corrections_min_context_tokens"

ProgramStarter = Callable[..., object]


def start_page_corrections_if_due(
    name: str,
    paths: NamedAgentParkPaths,
    find_transcript: Callable[[], Path],
    log: Callable[[str], None],
    start_program: ProgramStarter,
) -> None:
    """Start the check if it is due for NAME's running session, whose transcript find_transcript finds. Never raises, but logs why it couldn't start."""
    try:
        min_context_tokens = find_smallest_checked_context(name, read_nn_agents_config(paths.config))
        if min_context_tokens is None:
            return
        transcript = find_transcript()
        context_tokens = context_tokens_or_none(transcript)
        if context_tokens is None:
            raise ValueError(f"{transcript} doesn't say how large the context is")
        if context_tokens < min_context_tokens or not was_session_started_new(paths.session_list(name), transcript.stem):
            return
        start_page_corrections(name, transcript, paths, start_program)
        log(f"started the check of Pinfo pages for session {transcript.stem}")
    except Exception as error:  # noqa: BLE001 - the park goes on without the check
        log(f"warning: the check of Pinfo pages didn't start: {' '.join(f'{type(error).__name__}: {error}'.split())}")
        if isinstance(error, OSError | NnAgentsConfigError):
            log_unusual_event(
                "df20602721ec7397fa76672712d5a873",
                "file_unusable",
                "A file that the check of Pinfo pages needs can't be used, so it didn't start",
                error,
                agent=name,
            )
        else:
            log_unusual_event(
                "67df27f447001f428188bc0b353a3ce3", "unexpected", "The check of Pinfo pages at the end of a session didn't start", error, agent=name
            )


def find_smallest_checked_context(name: str, config: dict[str, Any]) -> int | None:
    """How many tokens a session of NAME's must hold to be checked; None if none of its sessions is, or if the config doesn't switch the check on."""
    if is_coder(name):
        return None
    tokens = config.get(PAGE_CORRECTIONS_MIN_CONTEXT_CONFIG_KEY)
    is_on = config.get(PAGE_CORRECTIONS_ON_CONFIG_KEY) is True and type(tokens) is int and tokens >= 0  # not isinstance: true is an int in Python
    return tokens if is_on else None


def was_session_started_new(session_list: Path, session_id: str) -> bool:
    """Whether the session's last start made it. False if the list has no start of it, as for a copy that the user made after a change of account."""
    records = map(read_record, session_list.read_text(encoding="utf-8", errors="replace").split("\n"))
    starts = [record for record in records if record.get("event") == "start" and record.get("session_id") == session_id]
    return bool(starts) and starts[-1].get("resumed") is False


def start_page_corrections(name: str, transcript: Path, paths: NamedAgentParkPaths, start_program: ProgramStarter) -> None:
    """Start the check in a session of its own, so that it outlives the helper's tmux session."""
    paths.session_end_page_corrections_log.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", PAGE_CORRECTIONS_MODULE, "propose", "--agent", name, "--transcript", str(transcript)]
    with paths.session_end_page_corrections_log.open("ab") as output:
        start_program(command, cwd=paths.main_checkout, stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True)


if __name__ == "__main__":
    print(f"named_agent_page_corrections_start: this module is a helper; run the tool instead: {NAMED_AGENT_PARK_COMMAND} NAME GITHUB_ACCOUNT", file=sys.stderr)
    sys.exit(2)
