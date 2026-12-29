"""Which Google Docs the NN folder holds, from Drive or from a list that an earlier run of the sweep kept."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically

GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
KEPT_LIST_MAX_AGE = timedelta(hours=1)  # as long as nn-gdocs keeps its own list of the folder's docs


def list_docs_in_folder(folder_id: str, run_gdocs: Callable[[list[str]], Any]) -> dict[str, str]:
    """The title of each Google Doc in the folder and those below it, by doc ID."""
    files = run_gdocs(["list-folder", folder_id])["files"]
    return {file["id"]: file["name"].strip() for file in files if file.get("mimeType") == GOOGLE_DOC_MIME_TYPE}


def load_docs_in_folder(
    folder_id: str, run_gdocs: Callable[[list[str]], Any], needed: set[str], kept_lists: Path, now: datetime, *, dry_run: bool
) -> dict[str, str]:
    """The same from the list that an earlier run kept, if it is at most an hour old and has every needed doc. Otherwise a new list, which is then kept.

    doc_change_watcher runs the sweep on one doc thousands of times a day, and each listing takes nn-gdocs about 5 seconds.
    """
    path = kept_lists / f"{folder_id}.json"
    if path.exists():
        kept = json.loads(path.read_text(encoding="utf-8"))
        if timedelta(0) <= now - datetime.fromisoformat(kept["saved_at"]) <= KEPT_LIST_MAX_AGE and needed <= kept["docs"].keys():
            return kept["docs"]
    titles = list_docs_in_folder(folder_id, run_gdocs)
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_file_atomically(path, json.dumps({"saved_at": now.astimezone(UTC).isoformat(), "docs": titles}) + "\n", 0o600)
    return titles


if __name__ == "__main__":
    sys.stderr.write("docs_in_folder: Run the package instead: uv run python -m nn.pinfo.docs_system.comment_thread_sweep\n")
    sys.exit(2)
