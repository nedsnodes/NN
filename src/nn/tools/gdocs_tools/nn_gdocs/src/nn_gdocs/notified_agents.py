"""Keep the header entry "Notified of user edits: AGENT, AGENT", which names the agents that hear what the user decides and writes in a doc.

comment_thread_sweep sends those messages, to the doc's Owner and to these agents. The command line and the MCP tools add the calling
agent after it made a suggestion or asked something, as a write of its own, so a failure here never changes the result of that command.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
from typing import Any

from nn_gdocs.doc_header_edit import HeaderEntryError, is_calling_agent_settled, notified_agents, plan_notified_agents
from nn_gdocs.doc_text_index import TextRange, select_tab
from nn_gdocs.google_docs_client import NOTIFIED_HOW, GoogleDocsClient, WriteResult, build_insert_after_requests, doc_url, extract_doc_id
from nn_gdocs.nn_agents_config import find_agent
from nn_gdocs.nn_gdocs_errors import RevisionConflictError

_TRIES = 3
_ASKS_RE = re.compile(r"\s*Question\b|.*\?", re.DOTALL)


def asks_something(post: str) -> bool:
    """Whether a comment or a reply has a question mark or starts with the word Question."""
    return _ASKS_RE.match(post) is not None


def build_header_requests(raw: dict[str, Any], edits: list[tuple[int, int, str]]) -> list[dict[str, Any]]:
    """The requests for these edits of the first tab. New text takes the font of the text that it replaces or stands behind."""
    tab = select_tab(raw)[1]
    requests: list[dict[str, Any]] = []
    for start, end, text in sorted(edits, reverse=True):  # the last first, so that each leaves the others' places as they are
        if text:  # ends_in_link: a link on the name in front doesn't spread to it
            place = TextRange(start_index=end, end_index=end, tab_id=tab, ends_in_link=True)
            requests += build_insert_after_requests(place, text, write_mode="EDIT")["requests"]
        if start < end:
            requests.append({"deleteContentRange": {"range": {"startIndex": start, "endIndex": end, **({"tabId": tab} if tab else {})}}})
    return requests


def change_notified_agents(
    client: GoogleDocsClient,
    doc_id_or_url: str,
    *,
    add: str = "",
    remove: str = "",
    remove_all: bool = False,
    if_revision_id: str | None = None,
    dry_run: bool = False,
    raw: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Add or remove an agent, or remove the whole entry, always as a direct edit of the first tab's header.

    With if_revision_id, it writes only if the doc hasn't changed since that read. raw is a read to use for the first try.
    """
    if add:
        if not (agent := find_agent(add)):
            raise ValueError(f"{add!r} isn't one of the agents in nn-agents.json, so no message could reach it")
        add = agent
    doc_id = extract_doc_id(doc_id_or_url)

    def result(state: str, *reasons: str, names: list[str] | None, changed: bool = False, revision_id: str | None = None) -> dict[str, Any]:
        found = {"output_state": state, "changed": changed, "dry_run": dry_run, "document_id": doc_id, "url": doc_url(doc_id), "revision_id": revision_id}
        return {**found, **({} if names is None else {"notified_agents": names}), "reasons": list(reasons), "warnings": []}

    for _ in range(1 if if_revision_id else _TRIES):
        raw = raw or client.get_raw_doc(doc_id, include_comments=False)
        revision = raw.get("revisionId")
        now = notified_agents(raw) or []
        if if_revision_id and revision != if_revision_id:
            return result("conflict", "the doc has changed since the read that --if_revision_id names", names=now, revision_id=revision)
        try:
            edits, after = plan_notified_agents(raw, add=add, remove=remove, remove_all=remove_all)
        except HeaderEntryError as exc:
            return result("refused", str(exc), names=now, revision_id=revision)
        if dry_run or not edits:
            return result("ok", names=after, changed=bool(edits), revision_id=revision)
        payload = {"requests": build_header_requests(raw, edits), "writeControl": {"writeMode": "EDIT", "requiredRevisionId": revision}}
        try:
            written = client.batch_update(doc_id, payload)
        except RevisionConflictError:
            raw = None
            continue
        return result("ok", names=after, changed=True, revision_id=written.revision_id)
    names, revision = None, None
    with contextlib.suppress(Exception):  # the names are only extra information here
        raw = client.get_raw_doc(doc_id, include_comments=False)
        names, revision = notified_agents(raw) or [], raw.get("revisionId")
    return result("conflict", "the doc kept changing under the write", names=names, revision_id=revision)


def _add_calling_agent(client: GoogleDocsClient, doc_id: str, after: str | None) -> tuple[str | None, str | None]:
    """Add the agent that NN_AGENT_NAME names, and return the doc's new revision ID if that was written, and a warning if it couldn't be.

    after is the revision of the caller's own write. If the doc has changed since then, the agent is added all the same, but after is returned:
    the new revision ID would hide that change from the caller.
    """
    name = os.environ.get("NN_AGENT_NAME", "").strip()
    if not name:
        return None, None
    try:
        raw = client.get_raw_doc(doc_id, include_comments=False)
        if is_calling_agent_settled(raw):
            return None, None
        if not find_agent(name):
            return None, f"{name} wasn't added to the doc's header entry Notified of user edits, because it isn't one of the agents in nn-agents.json."
        done = change_notified_agents(client, doc_id, add=name, raw=raw, if_revision_id=after)
        is_behind = after is not None and done["output_state"] == "conflict"
        if is_behind:
            done = change_notified_agents(client, doc_id, add=name)
        if done["output_state"] == "ok":
            return (after if is_behind else done["revision_id"]) if done["changed"] else None, None
        why = "; ".join(done["reasons"])
    except Exception as exc:  # noqa: BLE001 - the command's own write has landed, and its result must reach the caller
        why = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
    return None, (
        f"{name} may not be in the doc's header entry Notified of user edits, and then gets no message when the user decides or answers there ({why}). "
        f"Once that is settled, add it, which changes nothing if it is there already: nn-gdocs --account {client.account} notified_agents_change {doc_id} --add {name}"
    )


def add_calling_agent(client: GoogleDocsClient, result: dict[str, Any], *, is_pinned: bool = False) -> dict[str, Any]:
    """Add the calling agent to the entry after a write that waits for the user, and return the write's result with what that changed.

    With is_pinned, the result's revision ID must not cover a change that somebody else made after the write.
    """
    revision_id, warning = _add_calling_agent(client, str(result["document_id"]), result["revision_id"] if is_pinned else None)
    if warning:
        return {**result, "warnings": [*result["warnings"], warning]}
    if not revision_id:
        return result
    how = result.get("how_to_change")
    return {**result, "revision_id": revision_id, **({"how_to_change": f"{how} {NOTIFIED_HOW}"} if how and NOTIFIED_HOW not in how else {})}


def add_calling_agent_after(client: GoogleDocsClient, result: WriteResult, *, post: str = "") -> WriteResult:
    """As add_calling_agent, after a write that may have made a suggestion or posted post."""
    if result.dry_run or not result.changed or result.is_agent_settled or not (result.write_mode == "SUGGEST" or asks_something(post)):
        return result
    kept = {"document_id": result.document_id, "revision_id": result.revision_id, "warnings": result.warnings, "how_to_change": result.how_to_change}
    return result.model_copy(update=add_calling_agent(client, kept))


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs notified_agents_change --help\n")
    sys.exit(2)
