"""Whether a session is in the share of a trial: a new version, such as of a prompt or a check, goes to that share of the sessions first.

trial_percentages in nn-agents.json gives each trial's percentage. The session's ID decides, so every program finds the same share, and a session
that is in at 25% is in at 50% too. agent_systems__contract, section 19, has the promises.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config

TRIAL_PERCENTAGES_CONFIG_KEY = "trial_percentages"


def find_trial_number(trial: str, session_id: str) -> int:
    """From 0 to 99. The session is in the trial if this is below the trial's percentage."""
    return int(hashlib.sha256(f"{trial}:{session_id}".encode()).hexdigest(), 16) % 100


def read_trial_percentages(path: Path | None = None) -> tuple[dict[str, int], list[str]]:
    """(each trial's percentage, a warning for each entry that can't be used or for the whole key or file)."""
    path = path or nn_agents_config_path()
    if not path.exists():
        return {}, []
    try:
        entries = read_nn_agents_config(path).get(TRIAL_PERCENTAGES_CONFIG_KEY, {})
    except NnAgentsConfigError as error:
        return {}, [f"no session is in any trial until this is corrected: {error}"]
    if not isinstance(entries, dict):
        shown = json.dumps(entries)
        return {}, [f"no session is in any trial, because {TRIAL_PERCENTAGES_CONFIG_KEY} in {path} is {shown}. Make it an object from trial to percentage"]
    percentages = {trial: value for trial, value in entries.items() if type(value) is int and 0 <= value <= 100}  # not isinstance: true is an int
    warnings = [
        f"no session is in the trial {trial}, because its percentage in {TRIAL_PERCENTAGES_CONFIG_KEY} in {path} is {json.dumps(value)}. "
        "Make it a whole number from 0 to 100"
        for trial, value in entries.items()
        if trial not in percentages
    ]
    return percentages, warnings


def is_session_in_trial(trial: str, session_id: str | None, path: Path | None = None) -> bool:
    """Whether the session is in, by the percentage of this moment. False without an ID, or for a trial without a usable percentage."""
    return bool(session_id) and find_trial_number(trial, session_id) < read_trial_percentages(path)[0].get(trial, 0)
