"""Pick whether a write is a direct edit or a suggestion, and say what an agent may do to a doc."""

from __future__ import annotations

import sys
from typing import Any, Literal

from nn_gdocs.doc_header_edit import notified_agents
from nn_gdocs.doc_header_lines__common import resolve_write_mode
from nn_gdocs.nn_gdocs_errors import SuggestTagRefusedError
from nn_gdocs.pages_kept_elsewhere import is_kept_elsewhere
from nn_gdocs.pages_with_file_as_home import why_home_is_file_if_listed

WriteMode = Literal["EDIT", "SUGGEST"]
# "AUTO" reads the doc's header tag on the write's own read: #suggest gives SUGGEST, anything else EDIT.
RequestedWriteMode = Literal["EDIT", "SUGGEST", "AUTO"]
DirectWriteMode = Literal["EDIT", "AUTO"]  # for a write that can't be a suggestion: AUTO refuses it on a #suggest doc


def _pick_write_mode(raw: dict[str, Any], requested: RequestedWriteMode, tab_id: str | None, tab_id_only: bool) -> tuple[WriteMode, str | None]:
    """Return the write mode to use and, for AUTO, why: AUTO follows the doc's #edit/#suggest header tag."""
    if requested != "AUTO":
        return requested, None
    mode, reason = resolve_write_mode(raw, "auto", tab_id, tab_id_only)
    return ("SUGGEST" if mode == "SUGGEST" else "EDIT"), reason


def _refuse_direct_on_suggest(raw: dict[str, Any], requested: DirectWriteMode, action: str, *, tab_id: str | None, tab_id_only: bool) -> None:
    """Raise SuggestTagRefusedError if AUTO is asked for a write that can't be a suggestion, on a #suggest doc."""
    if _pick_write_mode(raw, requested, tab_id, tab_id_only)[0] == "SUGGEST":
        raise SuggestTagRefusedError(
            f"Refusing to {action}: the doc's header carries #suggest, and this can't be made as a suggestion. Suggest targeted changes "
            'or comment instead; pass mode "edit" only if all of it is PAC (NN_glossary).'
        )


NOTIFIED_HOW = 'nn-gdocs keeps the header entry "Notified of user edits", and a program sends its agents the messages: don\'t edit it by hand, or message them because of it.'


def how_to_change(raw: dict[str, Any], tab_id: str | None, tab_id_only: bool) -> str:
    """What an agent may do to the doc in ``raw``, by the tag that holds for this tab, whatever mode a write was asked for.

    The command prints it with a read, and with each write that places a change in a doc's text, for agents that haven't
    read the doc. The MCP tools leave it out, because their server's instructions say the same.
    """
    before_other_changes = (
        "Before you create, trash or export a doc, change tables, links or layout, or make a change that these lines don't cover, read gdocs_tools__runbook."
    )
    if why := why_home_is_file_if_listed(doc_id := str(raw.get("documentId"))):
        if is_kept_elsewhere(doc_id):
            return f"Kept elsewhere: {why}\nOpen threads here can still be answered and settled, but never resolve the user's threads."
        return (
            f"Written from a file: {why}\nComment and reply here as in any doc. In every thread you act on, reply, starting with Done, Question, Deferred or Answered. "
            f"Never resolve the user's threads. {before_other_changes}"
        )
    is_suggest = resolve_write_mode(raw, "auto", tab_id, tab_id_only)[0] == "SUGGEST"
    tag = (
        "#suggest doc: first sort your changes. PAC (NN_glossary), such as a new name, a link, a typo or another one-line change that alters no rule, "
        "needs no approval: make it directly, with --mode edit, in a call apart from the others. With the edit commands and doc_change_list_apply, "
        "nn-gdocs turns every other change into a suggestion, except one inside a header line. A change that alters a rule is PAC there only if the user approved it. In the doc AGENTS, only suggest, "
        "even PAC and header changes, with doc_change_list_apply --mode suggest; a suggestion there needs no yes first. edit-replace-all and format-tables can't make suggestions, so they are refused without --mode edit, which is only for PAC."
        if is_suggest
        else "#edit doc: edit it directly, but use edit-replace-all only if no one else edits or comments on it."
    )
    return (
        f"{tag} Only the user changes the #edit or #suggest tag. Send several changes as one doc_change_list_apply (its --help gives the format). "
        "If a suggestion of yours answers a comment, don't reply there: put answers_comment on that change, or send note_answer afterwards (same --help). In every other thread you act on, reply, starting with Done, Question, Deferred or Answered. Never resolve the user's threads. "
        f"{before_other_changes}"
        f"{'' if notified_agents(raw) is None else f' {NOTIFIED_HOW}'}"
    )


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
