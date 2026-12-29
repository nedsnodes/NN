"""Read this machine's settings for NN's agents: the NN Drive folder and the IDs of a few docs.

NN's repo is public, so no private doc's or folder's ID goes in the code. They are in ~/.config/nn-agents/nn-agents.json.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from nn_gdocs import log_unusual_event

AGENTS_CONFIG = Path.home() / ".config" / "nn-agents" / "nn-agents.json"
AGENTS_ROSTER = Path(__file__).resolve().parents[5] / "agent_systems" / "named_agents" / "agents_roster.md"
_LIVE_AGENT_ROW_RE = re.compile(r"^\| `([\w-]+)` \|.*\| yes \|$", re.MULTILINE)


def scratchpad_id() -> str | None:
    """The scratchpad's doc ID, or None on a machine without NN's agents. Raises if the file can't be used."""
    try:
        found: str | None = json.loads(AGENTS_CONFIG.read_text(encoding="utf-8")).get("scratchpad_id")
    except FileNotFoundError:
        return None
    return found


def _setting(key: str, default: Any = None) -> Any:
    """The value in the agents' config file, or the default if the file can't be used or has no such key."""
    try:
        return json.loads(AGENTS_CONFIG.read_text(encoding="utf-8"))[key]
    except (FileNotFoundError, KeyError):
        return default
    except (OSError, ValueError, TypeError) as error:
        log_unusual_event("f70207c0478cef82313f74b8cef00b07", "file_unusable", "nn-agents.json is there but can't be used", error)
        return default


def green_glossary_ids(doc_id: str | None) -> list[str]:
    """The doc IDs of the glossaries whose terms become green in this doc, NN_glossary's first: glossary_id, then more_glossary_ids.

    Docs in website_docs are published on websites, so if that setting can't be used, nothing becomes green anywhere.
    """
    left_out = _setting("website_docs", [])
    if not isinstance(left_out, list) or not all(isinstance(left, str) for left in left_out) or doc_id in left_out:
        return []
    first, more = _setting("glossary_id"), _setting("more_glossary_ids", [])
    if not isinstance(more, list) or not all(isinstance(glossary, str) for glossary in more):
        more = []
    found = [glossary.strip() for glossary in (first, *more) if isinstance(glossary, str)]
    return list(dict.fromkeys(glossary for glossary in found if glossary))


def website_docs() -> list[str]:
    """The IDs of the docs that are published on websites. Raises ValueError if the setting is missing or damaged."""
    found = _setting("website_docs")
    if not isinstance(found, list) or not all(isinstance(doc_id, str) for doc_id in found):
        raise ValueError(f"website_docs in {AGENTS_CONFIG} is missing or isn't a list of doc IDs")
    return found


def is_same_agent(a: str, b: str) -> bool:
    """Whether two names are one agent's: - and _, and upper and lower case, count as the same."""
    return a.replace("-", "_").lower() == b.replace("-", "_").lower()


def find_agent(name: str) -> str | None:
    """The named agent that name means, as nn-agents.json spells it, or None. nn-leader isn't in that list and counts all the same.

    On the Mac, that file has no list of agents, so there the live agents of the exported agents_roster count. Raises ValueError if neither can be used.
    """
    if is_same_agent(name, "nn-leader"):
        return "nn-leader"
    agents = _setting("agents")
    if agents is None and _setting("folder_id") and AGENTS_ROSTER.exists():
        agents = dict.fromkeys(_LIVE_AGENT_ROW_RE.findall(AGENTS_ROSTER.read_text(encoding="utf-8")))
    if not isinstance(agents, dict):
        raise ValueError(f"agents in {AGENTS_CONFIG} can't be read, so nobody can tell whether {name} is an agent")  # noqa: TRY004 - a bad setting, not a bad argument
    return next((agent for agent in agents if is_same_agent(agent, name)), None)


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
