"""What the modules of user_dialog_idea_check share: its names and the word that a module isn't the command."""

from __future__ import annotations

import sys
from pathlib import Path

TOOL_NAME = "user_dialog_idea_check"
COMMAND = "uv run --project ~/NN python -m nn.pinfo.user_dialog_idea_check"
SWITCH_KEY = "user_dialog_idea_check_on"
MAX_USD_KEY = "user_dialog_idea_check_max_usd_a_day"
LOG_FOLDER = Path(".local/state/NN_logs/pinfo/user_dialog_idea_check")  # in the home folder


def refuse_direct_run() -> None:
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    refuse_direct_run()
