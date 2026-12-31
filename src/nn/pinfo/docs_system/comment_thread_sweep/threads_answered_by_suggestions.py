"""Which of the user's threads are finished because the user accepted the suggestions that answer them.

nn-gdocs notes in Drive which suggestion answers which comment, so that no agent has to write it in the thread. Its read gives the notes as
answered_by, with suggestion_ids and a state: void, pending or accepted.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Container
from datetime import datetime
from itertools import takewhile
from typing import Any

_KEEPS_THREAD_OPEN_RE = re.compile(r"(?:Question|Deferred)\b|.*\?", re.DOTALL)


def find_acceptance_time(comment: dict[str, Any], suggestion_threads_by_id: dict[str, dict[str, Any]]) -> datetime | None:
    """When the user accepted the last of the suggestions that answer the thread. None if one isn't accepted, or if there are none."""
    answered_by = comment.get("answered_by") or {}
    if answered_by.get("state") != "accepted" or not answered_by["suggestion_ids"]:
        return None
    times = []
    for suggestion_id in answered_by["suggestion_ids"]:
        replies = suggestion_threads_by_id.get(suggestion_id, {}).get("replies") or []
        accepted = [datetime.fromisoformat(reply["createTime"]) for reply in replies if reply.get("suggestionAction") == "ACCEPT"]
        if not accepted:
            return None
        times.append(max(accepted))
    return max(times)


def may_close_after_acceptance(posts: list[dict[str, Any]], agent_user_ids: Container[str]) -> bool:
    """Whether nobody waits for anything else in the thread. An agent's question, or a part that it left for later, keeps it open, unless a person has
    written since. posts: all of the thread's, in the order they were written."""
    if posts[-1].get("deleted") is True:
        return False
    written = [post for post in posts if post.get("deleted") is not True]  # Google shows a deleted post without its author
    by_agents = takewhile(lambda post: str((post.get("author") or {}).get("user") or "").strip() in agent_user_ids, reversed(written))
    return not any(_KEEPS_THREAD_OPEN_RE.match(str(post.get("content") or "").strip()) for post in by_agents)


if __name__ == "__main__":
    sys.stderr.write("threads_answered_by_suggestions: Run the package instead: uv run python -m nn.pinfo.docs_system.comment_thread_sweep\n")
    sys.exit(2)
