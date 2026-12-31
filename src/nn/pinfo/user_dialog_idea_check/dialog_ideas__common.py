"""What the modules of user_dialog_idea_check share: its names, its settings and the word that a module isn't the command."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.pinfo.session_end_page_corrections.corrections__common import SettingsError

TOOL_NAME = "user_dialog_idea_check"
COMMAND = "uv run --project ~/NN python -m nn.pinfo.user_dialog_idea_check"
LOG_FOLDER = Path(".local/state/NN_logs/pinfo/user_dialog_idea_check")  # in the home folder
SWITCH_KEY = "user_dialog_idea_check_on"
MAX_USD_KEY = "user_dialog_idea_check_max_usd_a_day"


@dataclass(frozen=True)
class Settings:
    agents: frozenset[str]  # the listed ones, without nn-leader
    max_usd_a_day: float


def read_settings(home: Path) -> Settings | None:
    """None if the program is switched off. Raises SettingsError if the config or the limit can't be used."""
    path = nn_agents_config_path(home)
    try:
        config = read_nn_agents_config(path)
    except NnAgentsConfigError as error:
        raise SettingsError(str(error)) from error
    if config.get(SWITCH_KEY) is not True:
        return None
    limit = config.get(MAX_USD_KEY)
    if isinstance(limit, bool) or not isinstance(limit, int | float) or limit <= 0:
        raise SettingsError(f"{MAX_USD_KEY} in {path} is missing or isn't a number above 0; set it there")
    return Settings(frozenset(config.get("agents") or ()), float(limit))


def refuse_direct_run() -> None:
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    refuse_direct_run()
