"""Read this machine's settings for NN's agents: the NN Drive folder and the IDs of a few docs.

NN's repo is public, so no private doc's or folder's ID goes in the code. They are in ~/.config/nn-agents/nn-agents.json.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

AGENTS_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"


def scratchpad_id() -> str | None:
    """The scratchpad's doc ID, or None on a machine without NN's agents. Raises if the file can't be used."""
    try:
        found: str | None = json.loads(AGENTS_CONFIG.read_text(encoding="utf-8")).get("scratchpad_id")
    except FileNotFoundError:
        return None
    return found


def _setting(key: str) -> Any:
    """The value in the agents' config file, or None if the file can't be used or has no such key."""
    try:
        return json.loads(AGENTS_CONFIG.read_text(encoding="utf-8"))[key]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def glossary_id() -> str | None:
    """The doc ID of NN_glossary, whose terms new text shows in green, or None if the config file doesn't give one."""
    found = _setting("glossary_id")
    return found.strip() or None if isinstance(found, str) else None


def docs_without_green() -> list[str]:
    """The IDs of the docs that are published on websites, where glossary terms stay as they are."""
    found = _setting("docs_without_green")
    return [doc_id for doc_id in found if isinstance(doc_id, str)] if isinstance(found, list) else []


def nn_folder() -> str | None:
    """The NN folder's ID or URL: NN_GDOCS_DEFAULT_FOLDER, or without that variable, folder_id in the agents' config file.

    None if neither gives one. The variable set to nothing means no folder, whatever the file says.
    """
    from_variable = os.environ.get("NN_GDOCS_DEFAULT_FOLDER")
    if from_variable is not None:
        return from_variable.strip() or None
    folder_id = _setting("folder_id")
    return folder_id.strip() or None if isinstance(folder_id, str) else None


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
