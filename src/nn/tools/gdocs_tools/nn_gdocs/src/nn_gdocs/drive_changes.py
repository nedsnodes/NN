"""List the files that changed in an account's Drive since an earlier call, from Drive's own change feed."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient

_CHANGES_API = "https://www.googleapis.com/drive/v3/changes"
_FIELDS = "nextPageToken,newStartPageToken,changes(fileId,removed,file(name,mimeType,modifiedTime,trashed))"


def _changed_file(change: dict[str, Any]) -> dict[str, Any]:
    file = change.get("file")
    if change.get("removed") or not file:
        return {"doc_id": change["fileId"], "removed": True}
    return {
        "doc_id": change["fileId"],
        "title": file["name"],
        "mime_type": file["mimeType"],
        "modified_time": file["modifiedTime"],
        "trashed": bool(file.get("trashed")),
    }


def list_drive_changes(client: GoogleDocsClient, since: str | None) -> dict[str, Any]:
    """The changes after the token ``since``, and the token for the next call. Without ``since``, only a token that stands for now."""
    if since is None:
        start = client._request("GET", f"{_CHANGES_API}/startPageToken", operation="drive.changes.getStartPageToken", params={"supportsAllDrives": "true"})
        return {"output_state": "ok", "changes": [], "next_token": start["startPageToken"]}
    changes: list[dict[str, Any]] = []
    page: str = since
    while True:
        params: dict[str, Any] = {
            "pageToken": page,
            "fields": _FIELDS,
            "pageSize": 1000,
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        answer = client._request("GET", _CHANGES_API, operation="drive.changes.list", params=params)
        changes += [_changed_file(change) for change in answer.get("changes", []) if change.get("fileId")]
        if "nextPageToken" not in answer:
            return {"output_state": "ok", "changes": changes, "next_token": answer["newStartPageToken"]}
        page = answer["nextPageToken"]


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
