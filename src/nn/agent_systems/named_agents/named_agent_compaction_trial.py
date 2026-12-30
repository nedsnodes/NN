"""The compaction trial: Claude Code compacts half of the named agents' new sessions at about 250,000 tokens, not 500,000.

It runs while compaction_trial_is_on in nn-agents.json is true. A new session's ID decides its half, which named_agent_start writes to the
session's start line in NAME's session list. A resumed session takes its half from there, so that one from before the trial, which can already be
larger than the early half's size, isn't compacted as soon as it is opened again. nn-leader takes no part. After the trial, delete this module and
each use of it.

It is a helper of named_agent_start, not a command.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from nn import log_unusual_event
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths, read_is_trial_on
from nn.agent_systems.named_agents.waiting_messages__common import NN_LEADER

COMPACTION_TRIAL_HALF_KEY = "compaction_trial_half"
EARLY = "early"
LATE = "late"
# The early half's --autocompact: Claude Code compacts at 80% of what is left of this after 20,000, so at about 250,000 tokens.
EARLY_AUTOCOMPACT_WINDOW_TOKENS = 332_500


def read_is_compaction_trial_on(config: Path) -> tuple[bool, str]:
    """(whether the trial is on, a warning if it is off because the config is wrong)."""
    return read_is_trial_on(config, "compaction_trial_is_on", "the compaction trial")


def find_new_session_half(name: str, session_id: str, config: Path) -> str | None:
    """The half of NAME's new session, or None if the trial is off or NAME takes no part in it."""
    if name == NN_LEADER or not read_is_compaction_trial_on(config)[0]:
        return None
    return LATE if hashlib.sha256(f"compaction_trial:{session_id}".encode()).digest()[0] % 2 else EARLY


def is_compacted_early(name: str, session: SessionPlan, paths: NamedAgentStartPaths) -> bool:
    half = find_new_session_half(name, session.session_id, paths.nn_agents_config)
    if half and session.is_resume:
        half = read_recorded_half(session.session_id, paths.session_list(name))
    return half == EARLY


def read_recorded_half(session_id: str, session_list: Path) -> str | None:
    """The half in the line that the session's first start wrote; None if that has none, there is no such line, or the list can't be read."""
    try:
        lines = [json.loads(line) for line in session_list.read_text(encoding="utf-8").splitlines()]
        return next((line.get(COMPACTION_TRIAL_HALF_KEY) for line in lines if line.get("session_id") == session_id and line.get("resumed") is False), None)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError) as error:
        log_unusual_event(
            "a843560dc8a1eba8f9e133274ca02c48",
            "file_unusable",
            "A session list can't be read, so the resumed session counts as late",
            error,
            session_list=session_list,
        )
        return None


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
