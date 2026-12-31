"""Who gets what a program found about a page, and when the day's messages go out."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.nn_gdocs_run__common import NnGdocsError, Runner
from nn.pinfo.session_end_page_corrections.corrections__common import DEFAULT_OWNER, TEST_SYSTEMS_MANAGER, find_owner, is_test_side, read_page

MESSAGES_GO_OUT_AT_HOUR = 8  # Pacific time
SIDES_STAY_APART = (
    "Before you pass this on, take out what tells the code side about tests, or the test side about the code: you get it because it may hold such things."
)


@dataclass
class RecipientFinder:
    """Who gets what is for a page, with None if its owner can't be read now. It asks for each page's owner once in a run."""

    home: Path
    run: Runner
    agents: frozenset[str]
    warnings: list[str]
    _owners: dict[str, str | None] = field(default_factory=dict)

    def find_owner(self, title: str) -> str | None:
        if title not in self._owners:
            self._owners[title] = self._read_owner(title)
        return self._owners[title]

    def _read_owner(self, title: str) -> str | None:
        try:
            page = read_page(title, self.home, self.run)
        except NnGdocsError as error:
            self.warnings.append(f"the owner of {title} couldn't be read, so what is for it waits for the next run: {error}")
            return None
        if page is None or page.title != title:
            return DEFAULT_OWNER
        return TEST_SYSTEMS_MANAGER if is_test_side(page.owner) else find_owner(page, self.agents)


def find_last_morning(now: datetime) -> datetime:
    """The newest time at which the day's messages go out that isn't later than now."""
    local = now.astimezone(PACIFIC)
    today = local.replace(hour=MESSAGES_GO_OUT_AT_HOUR, minute=0, second=0, microsecond=0)
    return today if today <= local else today - timedelta(days=1)


if __name__ == "__main__":
    sys.stderr.write("page_owners__common isn't a command: user_dialog_idea_check and pull_request_pages_find use it\n")
    sys.exit(2)
