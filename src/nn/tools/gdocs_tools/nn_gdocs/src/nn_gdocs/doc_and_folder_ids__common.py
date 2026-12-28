"""Take the ID of a doc, a tab or a folder from a URL, and tell a doc's title from its ID."""

from __future__ import annotations

import re
import sys
from urllib.parse import parse_qs, urlparse

_DOC_URL_RE = re.compile(r"/document/d/([A-Za-z0-9_-]+)")
_FOLDER_URL_RE = re.compile(r"/folders/([A-Za-z0-9_-]+)")
_SAFE_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
DRIVE_ID_MIN_LENGTH = 25  # Drive file IDs seen so far run 28 to 44 characters


def extract_doc_and_tab(doc_id_or_url: str) -> tuple[str, str | None]:
    """Extract and validate ``(doc_id, tab_id_from_url)`` from a bare ID or Google Docs URL."""
    raw = doc_id_or_url.strip()
    m = _DOC_URL_RE.search(raw)
    if not m:
        if not _SAFE_DRIVE_ID_RE.match(raw):
            raise ValueError(f"Invalid Google Doc ID or URL: {doc_id_or_url!r}")
        return raw, None
    doc_id = m.group(1)
    if not _SAFE_DRIVE_ID_RE.match(doc_id):
        raise ValueError(f"Invalid Google Doc ID or URL: {doc_id_or_url!r}")
    parsed = urlparse(raw)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    url_tab: str | None = None
    if "tab" in qs:
        raw_tab = qs["tab"][0]
        if not raw_tab.strip():
            raise ValueError("Tab selector in URL must not be empty.")
        url_tab = raw_tab
    return doc_id, url_tab


def extract_doc_id(doc_id_or_url: str) -> str:
    """Accept either a bare Google Doc ID or a docs.google.com URL."""
    doc_id, _ = extract_doc_and_tab(doc_id_or_url)
    return doc_id


def extract_folder_id(folder_id_or_url: str) -> str:
    """Extract and validate a Google Drive folder ID from a bare ID or folder URL."""
    raw = folder_id_or_url.strip()
    m = _FOLDER_URL_RE.search(raw)
    folder_id = m.group(1) if m else raw
    if not _SAFE_DRIVE_ID_RE.match(folder_id):
        raise ValueError(f"Invalid Google Drive folder ID: {folder_id_or_url!r}")
    return folder_id


def doc_url(doc_id: str) -> str:
    return f"https://docs.google.com/document/d/{doc_id}/edit"


def _looks_like_drive_id(text: str) -> bool:
    """True for a long mix of capitals and digits, which every Drive ID is and no NN doc title is."""
    return len(text) >= DRIVE_ID_MIN_LENGTH and any(c.isupper() for c in text) and any(c.isdigit() for c in text)


def is_doc_title(doc_ref: str, folder_id_or_url: str | None) -> bool:
    """Whether a doc argument is to be looked up as a title in the NN folder; if not, it is a doc's ID or URL. A malformed URL is an error.

    Snake_case titles such as ``merge__hld`` use only characters an ID may hold, so plain text counts as an ID only if it also
    looks like one (_looks_like_drive_id), or if there is no folder to look titles up in.
    """
    try:
        extract_doc_and_tab(doc_ref)
    except ValueError as exc:
        if "://" in doc_ref or "docs.google.com" in doc_ref:
            raise
        if not folder_id_or_url:
            raise ValueError(f"Invalid Google Doc ID or URL: {doc_ref!r}. To name a doc by its exact title, set NN_GDOCS_DEFAULT_FOLDER.") from exc
        return True
    return bool(folder_id_or_url) and "/" not in doc_ref and not _looks_like_drive_id(doc_ref.strip())


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
