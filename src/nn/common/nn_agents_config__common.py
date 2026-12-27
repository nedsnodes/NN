"""How NN's programs read ~/.config/nn-agents/nn-agents.json, which lists the named agents and holds the Drive IDs that stay out of the public repo.

Each caller checks the keys that it needs. agent_systems__contract, section 1, describes them.
named_agent_message_wake_hook and nn_gdocs have readers of their own, because they must run without the nn package.
"""

from __future__ import annotations

import json
from collections.abc import Container
from pathlib import Path
from typing import Any

NN_AGENTS_CONFIG_FILE_NAME = "nn-agents.json"


class NnAgentsConfigError(ValueError):
    """nn-agents.json is missing or unusable. The message names the file and the cause."""


def nn_agents_config_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".config" / "nn-agents" / NN_AGENTS_CONFIG_FILE_NAME


def read_nn_agents_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise NnAgentsConfigError(f"can't read {path}: {type(error).__name__}: {error}") from error
    if not isinstance(config, dict):
        raise NnAgentsConfigError(f"{path} holds a JSON {type(config).__name__}, not an object")
    return config


def find_branch_agent(branch: str, agents: Container[str]) -> str | None:
    """The agent that the branch AGENT/TASK is named for, or None if it names none of agents."""
    name, slash, _ = branch.partition("/")
    return name if slash and name in agents else None
