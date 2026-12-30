"""Leave a mark on disk after each write to a doc, so that a program on this machine sees at once that the doc changed.

Drive's own list of changes can take minutes. tools__contract, section 2, "The mark of a write", says which writes leave a mark.
The last_write of agent_written_lines__common.py is something else: it is there only for a doc with a watcher, and is also set before a write.
"""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Iterator

from nn_gdocs import log_unusual_event
from nn_gdocs.doc_name_links import state_folder
from nn_gdocs.nn_gdocs_errors import WriteUnconfirmedError


def mark_doc_write(doc_id: str) -> None:
    """Set the time of the doc's mark to now."""
    try:
        folder = state_folder() / "doc_writes"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / doc_id).touch()
    except OSError as error:  # the write has landed, whatever becomes of its mark
        log_unusual_event("3761b17b5c304028b7c8dff84b924dc8", "file_unusable", "The mark of a write to a doc can't be made", error)


@contextlib.contextmanager
def marks_doc_write(doc_id: str) -> Iterator[None]:
    """Mark the write in this block once it has landed, or may have. One that Google turned down, which is any other error, leaves no mark."""
    try:
        yield
    except WriteUnconfirmedError:
        mark_doc_write(doc_id)
        raise
    mark_doc_write(doc_id)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
