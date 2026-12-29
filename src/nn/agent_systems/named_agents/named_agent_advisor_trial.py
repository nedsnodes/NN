"""The advisor trial: half of the named agents' sessions get one more paragraph in their standing text, on when to call Claude Code's advisor tool.

It runs while advisor_trial_is_on in nn-agents.json is true. The session's ID alone decides its half, so a start, a reopening and the
hook that runs after a compaction all find the same one. nn-leader takes no part. After the trial, delete this module and each use of it.

It is a helper of named_agent_start and named_agent_standing_text_hook, not a command.
"""

from __future__ import annotations

import sys
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_standing_text import DURABLE_HEADING, find_instructions_part
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config

ADVISOR_TRIAL_IS_ON_KEY = "advisor_trial_is_on"
WITH_LINE = "with_line"
WITHOUT_LINE = "without_line"
EVEN_HEX_DIGITS = tuple("02468ace")


def read_is_advisor_trial_on(config: Path) -> tuple[bool, str]:
    """(whether the trial is on, a warning if it is off because the config is wrong)."""
    if not config.exists():
        return False, ""
    try:
        is_on = read_nn_agents_config(config).get(ADVISOR_TRIAL_IS_ON_KEY, False)
    except NnAgentsConfigError as error:
        return False, f"the advisor trial is off until this is corrected: {error}"
    if isinstance(is_on, bool):
        return is_on, ""
    return False, f"the advisor trial is off, because {ADVISOR_TRIAL_IS_ON_KEY} in {config} is {is_on!r}. Make it true or false"


def find_advisor_trial_half(name: str, session_id: str, config: Path) -> str | None:
    """The half of NAME's session, or None if the trial is off or NAME takes no part in it."""
    if name == "nn-leader" or not read_is_advisor_trial_on(config)[0]:
        return None
    return WITH_LINE if session_id.endswith(EVEN_HEX_DIGITS) else WITHOUT_LINE


def gets_advisor_trial_line(name: str, session_id: str, config: Path) -> bool:
    return find_advisor_trial_half(name, session_id, config) == WITH_LINE


def build_advisor_trial_record(name: str, session_id: str, config: Path, instructions_file: Path) -> dict[str, str]:
    """What the start line of a new session in NAME's session list says about the trial; {} if the session doesn't count in it."""
    half = find_advisor_trial_half(name, session_id, config)
    # Without this part, the instructions file is the whole standing text, so no session of NAME ever gets the paragraph.
    if half is None or find_instructions_part(instructions_file.read_text(encoding="utf-8"), DURABLE_HEADING) is None:
        return {}
    return {"advisor_trial_half": half}


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
