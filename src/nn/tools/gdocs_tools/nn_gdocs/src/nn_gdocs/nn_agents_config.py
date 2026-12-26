"""Read this machine's settings for NN's agents: the NN Drive folder and the scratchpad's ID.

NN's repo is public, so no private doc's or folder's ID goes in the code. They are in ~/.config/nn-agents/nn-agents.json.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

AGENTS_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"


def scratchpad_id() -> str | None:
    """The scratchpad's doc ID, or None on a machine without NN's agents. Raises if the file can't be used."""
    try:
        found: str | None = json.loads(AGENTS_CONFIG.read_text(encoding="utf-8")).get("scratchpad_id")
    except FileNotFoundError:
        return None
    return found


def nn_folder() -> str | None:
    """The NN folder's ID or URL: NN_GDOCS_DEFAULT_FOLDER, or without that variable, folder_id in the agents' config file.

    None if neither gives one. The variable set to nothing means no folder, whatever the file says.
    """
    from_variable = os.environ.get("NN_GDOCS_DEFAULT_FOLDER")
    if from_variable is not None:
        return from_variable.strip() or None
    try:
        folder_id = json.loads(AGENTS_CONFIG.read_text(encoding="utf-8"))["folder_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return folder_id.strip() or None if isinstance(folder_id, str) else None


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
