"""The turns of an agent's chat in the order in which they were sent.

It is a helper of user_dialog_search and user_dialog_idea_check, not a command.
"""

from __future__ import annotations

import sys
from itertools import accumulate
from operator import itemgetter

from nn.agent_systems.named_agents.named_agent_session_dialog import SessionDialog, Turn


def list_turns_by_time(dialog: SessionDialog) -> list[tuple[str, Turn]]:
    """Every turn with the time when it was sent, also those that the session never read."""
    # A message that the user sends while the agent works stands in the transcript after texts that the agent wrote later, so
    # go by the time. A turn without one gets the time of the turn before it.
    times = accumulate((turn.timestamp for turn in dialog.turns), lambda before, time: time or before)
    timed = [*zip(times, dialog.turns, strict=True), *((turn.timestamp, turn) for turn in dialog.unread)]
    return sorted(timed, key=itemgetter(0))


if __name__ == "__main__":
    print(
        "user_decision_messages is a helper, not a command. To search chats, run: uv run --project ~/NN python -m nn.operations.maintenance.user_dialog_search",
        file=sys.stderr,
    )
    sys.exit(2)
