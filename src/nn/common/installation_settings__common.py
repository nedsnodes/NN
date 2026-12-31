"""Read installation_settings.json, which says what this installation of NN allows for each repo. It is outside every repo, because it names private projects.

merge_gate_install writes the first one. Only root may change it, and only root and the merge gate may read it:
  {"repos": {"OWNER/REPO": {"companies": ["openai", "google"]}}}
companies are those besides Anthropic whose models may read the repo.
"""

from __future__ import annotations

import json
from pathlib import Path

INSTALLATION_SETTINGS_PATH = Path("/etc/nn/installation_settings.json")


def read_allowed_companies(repo: str, path: Path = INSTALLATION_SETTINGS_PATH) -> tuple[str, ...]:
    """The companies besides Anthropic whose models may read this repo; none if the file or the repo's entry is missing."""
    if not path.exists():
        return ()
    return tuple(json.loads(path.read_text(encoding="utf-8"))["repos"].get(repo, {}).get("companies", ()))
