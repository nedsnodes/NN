"""Typed semantic exceptions for nn-gdocs CLI exit-code mapping (NN How to Write a Tool §3).

Each exception subclasses the standard Python exception type it replaces so existing
library and MCP callers catching ``ValueError``, ``RuntimeError``, or ``PermissionError``
keep working unchanged, while ``nn_gdocs__cli`` maps them deterministically to exit 1
(clean refusal / target not found / conflict) vs. exit 2 (usage / config / API / crash).
"""

from __future__ import annotations

import sys


class TargetNotFoundError(ValueError):
    """A requested tab, text span, occurrence, or section heading was not found (exit 1)."""


class AmbiguousTextError(ValueError):
    """The text to find occurs more than once and the caller didn't say which one it means (exit 1)."""


class ApiNotFoundError(RuntimeError):
    """Google Docs or Drive API returned HTTP 404 for the requested resource (exit 1)."""


class ApiPreconditionError(RuntimeError):
    """Google refused a request with FAILED_PRECONDITION for a reason other than a stale revision (exit 2)."""


class ApiServerError(RuntimeError):
    """Google answered a read with HTTP 5xx (exit 2)."""


class WriteUnconfirmedError(RuntimeError):
    """A write got no clear answer from Google, so it may have landed; read the doc before sending it again (exit 2).

    ``what`` says what happened, without the advice on trying again, for a caller that gives advice of its own.
    """

    def __init__(self, what: str, advice: str = "") -> None:
        super().__init__(f"{what}. {advice}" if advice else what)
        self.what = what


class DocFullError(RuntimeError):
    """Google refused an append to a doc that is at its size limit (exit 2)."""


class RevisionConflictError(ValueError):
    """The doc changed after it was read, so a write tied to that read wasn't made (exit 1)."""


class SoleEditorRefusedError(PermissionError):
    """A destructive full-body overwrite was refused because another account edited the doc (exit 1)."""


class SuggestionAcceptRefusedError(PermissionError):
    """An accept was refused: a #suggest doc, a suggestion not pending, or one not made by an agent account (exit 1)."""


class ThreadSettleRefusedError(PermissionError):
    """Resolving a comment thread or rejecting a suggestion was refused: no agent account is known to have started it (exit 1)."""


class ReplyRefusedError(PermissionError):
    """A reply in a person's thread was refused: it names no suggestion, or no place where the work is tracked (exit 1)."""


class PendingSuggestionRefusedError(PermissionError):
    """A replacement was refused because its text to find holds words that a pending suggestion inserts or deletes (exit 1)."""

    def __init__(self, find: str, suggestion_ids: list[str]) -> None:
        several = len(suggestion_ids) > 1
        which = f"the pending suggestion{'s' if several else ''} {', '.join(suggestion_ids)}" if suggestion_ids else "a pending suggestion"
        where = "" if suggestion_ids else " (read DOC --include-suggestions gives the IDs)"
        super().__init__(
            f"find text {find!r} touches {which}{where}. If you made it, withdraw it with delete-suggestion and make one change that holds both; "
            "if not, reply on it with reply --suggestion-id ID, and leave it as it is."
        )


class SuggestTagRefusedError(PermissionError):
    """A write that can only be a direct edit was refused because the doc's header carries #suggest (exit 1)."""


class FileHomeRefusedError(PermissionError):
    """A change of a doc's text was refused, because the page's home is a file or the page is kept elsewhere, and then a comment, a new title or trashing it too (exit 1)."""


class HeaderLossRefusedError(PermissionError):
    """An overwrite of a whole tab was refused because it would delete the page's header lines (exit 1)."""


class RenameRefusedError(PermissionError):
    """A rename was refused: wrong current title, a trashed file, or Drive denies the rename (exit 1)."""


class ExportTargetExistsError(FileExistsError):
    """Export target already exists and overwrite=False was requested (exit 1)."""


# What the command line gives with exit 1 and the MCP server as a result, so that the agent reads why.
_REFUSALS: tuple[tuple[tuple[type[Exception], ...], str], ...] = (
    ((TargetNotFoundError, ApiNotFoundError), "not_found"),
    ((RevisionConflictError,), "conflict"),
    (
        (
            AmbiguousTextError,
            FileHomeRefusedError,
            SoleEditorRefusedError,
            HeaderLossRefusedError,
            RenameRefusedError,
            SuggestionAcceptRefusedError,
            SuggestTagRefusedError,
            PendingSuggestionRefusedError,
            ReplyRefusedError,
            ThreadSettleRefusedError,
            ExportTargetExistsError,
        ),
        "refused",
    ),
)


def refusal_state(exc: Exception) -> str | None:
    """The output_state of a refusal: not_found, conflict or refused. None for any other error."""
    return next((state for kinds, state in _REFUSALS if isinstance(exc, kinds)), None)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
