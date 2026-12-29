"""NN's glossaries, as glossaries_list.json lists them: NN_glossary first, then those of single subsystems.

Each has the file of its export in the repository, named after its Google Doc, and agent_name_starts, with which the names of its subsystem's agents begin.
The docs' IDs aren't there, because the repository is public: more_glossary_ids in nn-agents.json has them.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

GLOSSARIES_LIST = "src/nn/pinfo/glossaries/glossaries_list.json"


@dataclass(frozen=True)
class ListedGlossary:
    file: str  # from the top of the repository
    agent_name_starts: tuple[str, ...]  # empty for NN_glossary, which is for every agent

    @property
    def name(self) -> str:
        """The title of its Google Doc."""
        return PurePosixPath(self.file).stem

    def belongs_to(self, agent: str) -> bool:
        return agent.startswith(self.agent_name_starts)


def parse_glossaries_list(text: str) -> list[ListedGlossary]:
    """Raises ValueError if the list is unusable."""
    listed = json.loads(text)
    entries = listed.get("glossaries") if isinstance(listed, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError('it has no list "glossaries" with at least one entry')
    glossaries = []
    for number, entry in enumerate(entries, 1):
        file, starts = (entry.get("file"), entry.get("agent_name_starts")) if isinstance(entry, dict) else (None, None)
        if not isinstance(file, str) or not file or not isinstance(starts, list) or not all(isinstance(start, str) and start for start in starts):
            raise ValueError(f'entry {number} of "glossaries" is no {{"file": PATH, "agent_name_starts": [TEXT, ...]}}')
        glossaries.append(ListedGlossary(file, tuple(starts)))
    return glossaries


def find_agent_glossaries(agent: str, glossaries: Sequence[ListedGlossary]) -> list[ListedGlossary]:
    """The glossaries of the agent's own subsystem."""
    return [glossary for glossary in glossaries if glossary.belongs_to(agent)]


if __name__ == "__main__":
    sys.stderr.write("glossaries_list__common is a module for other programs; it has no command.\n")
    sys.exit(2)
