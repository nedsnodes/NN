"""Note, after an agent made a suggestion or asked something in a doc, that it hears what the user decides and writes there.

comment_thread_sweep sends those messages, to the doc's owner and to the agents noted in Drive's file properties (doc_drive_values). The command line and
the MCP tools note the calling agent as a write of its own, so a failure here never changes the result of that command.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from nn_gdocs.doc_drive_values import NOTIFIED_PREFIX
from nn_gdocs.doc_header_edit import is_calling_agent_settled
from nn_gdocs.google_docs_client import GoogleDocsClient, WriteResult
from nn_gdocs.nn_agents_config import find_agent, is_same_agent

_ASKS_RE = re.compile(r"\s*Question\b|.*\?", re.DOTALL)
_TIME_STAYS_FOR = timedelta(hours=1)  # a write to Drive takes about a second, so not every suggestion renews the time


def asks_something(post: str) -> bool:
    """Whether a comment or a reply has a question mark or starts with the word Question."""
    return _ASKS_RE.match(post) is not None


def _note_calling_agent(client: GoogleDocsClient, doc_id: str) -> str | None:
    """Note the agent that NN_AGENT_NAME names, unless it hears of the user's edits already, and return a warning if that failed."""
    name = os.environ.get("NN_AGENT_NAME", "").strip()
    if not name:
        return None
    try:
        if not (agent := find_agent(name)):
            return f"{name} will get no message when the user decides or answers in this doc, because it isn't one of the agents in nn-agents.json."
        now = datetime.now(UTC)
        drive = client.get_drive_values(doc_id)
        is_recent = drive.notified_agent_times.get(agent, "") > (now - _TIME_STAYS_FOR).strftime("%Y-%m-%dT%H:%MZ")
        if is_recent or is_same_agent(agent, drive.owner or "") or is_calling_agent_settled(client.get_raw_doc(doc_id, include_comments=False)):
            return None
        client.set_drive_properties(doc_id, {NOTIFIED_PREFIX + agent: now.strftime("%Y-%m-%dT%H:%MZ")})
    except Exception as exc:  # noqa: BLE001 - the command's own write has landed, and its result must reach the caller
        why = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
        return (
            f"{name} may get no message when the user decides or answers in this doc, because Drive may not have its name ({why}). "
            f"Once that is settled, add it, which changes nothing if it is there already: nn-gdocs --account {client.account} notified_agents_change {doc_id} --add {name}"
        )
    return None


def note_calling_agent(client: GoogleDocsClient, result: dict[str, Any]) -> dict[str, Any]:
    """Note the calling agent after a write that waits for the user, and return the write's result, with a warning if that failed."""
    warning = _note_calling_agent(client, str(result["document_id"]))
    return {**result, "warnings": [*result["warnings"], warning]} if warning else result


def note_calling_agent_after(client: GoogleDocsClient, result: WriteResult, *, post: str = "") -> WriteResult:
    """As note_calling_agent, after a write that may have made a suggestion or posted post."""
    if result.dry_run or not result.changed or result.is_agent_settled or not (result.write_mode == "SUGGEST" or asks_something(post)):
        return result
    return replace(result, **note_calling_agent(client, {"document_id": result.document_id, "warnings": result.warnings}))


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs notified_agents_change --help\n")
    sys.exit(2)
