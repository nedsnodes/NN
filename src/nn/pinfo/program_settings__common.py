"""The settings in nn-agents.json of a program that has a switch and a price limit for each day."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.pinfo.session_end_page_corrections.corrections__common import SettingsError


@dataclass(frozen=True)
class ProgramSettings:
    agents: frozenset[str]  # the listed ones, without nn-leader
    max_usd_a_day: float


def read_program_settings(home: Path, program: str) -> ProgramSettings | None:
    """None if the program is switched off. Raises SettingsError if the config or the limit can't be used."""
    path = nn_agents_config_path(home)
    try:
        config = read_nn_agents_config(path)
    except NnAgentsConfigError as error:
        raise SettingsError(str(error)) from error
    if config.get(f"{program}_on") is not True:
        return None
    limit = config.get(f"{program}_max_usd_a_day")
    if isinstance(limit, bool) or not isinstance(limit, int | float) or limit <= 0:
        raise SettingsError(f"{program}_max_usd_a_day in {path} is missing or isn't a number above 0; set it there")
    return ProgramSettings(frozenset(config.get("agents") or ()), float(limit))


if __name__ == "__main__":
    sys.stderr.write("program_settings__common isn't a command: user_dialog_idea_check and pull_request_pages_find use it\n")
    sys.exit(2)
