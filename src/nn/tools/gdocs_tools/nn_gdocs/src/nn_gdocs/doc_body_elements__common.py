"""Choose a tab of a Google doc, and go through its paragraphs and table cells, with the doc index of each character."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

from nn_gdocs.nn_gdocs_errors import TargetNotFoundError

# Google Docs marks both edges of a code block with this private-use character. Reads leave it out, because a command
# copied with it fails, and the text index skips it but keeps every other character's own Google index.
CODE_BLOCK_EDGE = "\ue907"


@dataclass(frozen=True)
class TextRange:
    """A resolved UTF-16 range inside a Google Doc tab."""

    start_index: int
    end_index: int
    tab_id: str | None = None
    segment_end_index: int | None = None
    ends_on_protected_boundary: bool = False
    link: dict[str, Any] | None = None
    link_url: str | None = None
    link_addresses: frozenset[str | None] = frozenset()  # the addresses of its characters, None for text without one; line breaks can't have a link
    link_spans: tuple[tuple[int, int, str | None], ...] = ()  # each link in it: UTF-16 start and end in text, and the address, None for a heading
    ends_in_link: bool = False
    link_starts_before: bool = False  # the first character's link is also on the character before it
    link_goes_on: bool = False  # the last character's link is also on the character after it
    text: str = ""  # the doc's own characters there; a [[TITLE]] in the text to find may have matched TITLE

    def to_api_range(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "startIndex": self.start_index,
            "endIndex": self.end_index,
        }
        if self.tab_id:
            payload["tabId"] = self.tab_id
        return payload


def utf16_len(text: str) -> int:
    """Return the length of ``text`` in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def select_tab(
    doc: dict[str, Any],
    tab_id: str | None = None,
    *,
    id_only: bool = False,
) -> tuple[dict[str, Any], str | None]:
    """Return ``(document_tab_dict, resolved_tab_id)`` from a ``documents.get`` response.

    Exact ``tabId`` matches are always resolved before ``title`` matches.
    When ``id_only=True`` (used for URL ``?tab=`` selectors), title fallback is
    disabled so a stale tab ID never routes edits to a surviving tab with the
    same title. Ambiguous titles raise ``ValueError``.
    """
    if tab_id is not None and not tab_id.strip():
        raise ValueError("Tab selector must not be empty.")
    tabs = doc.get("tabs")
    if tabs:
        flat_tabs = _flatten_tabs(tabs)
        if tab_id is not None:
            for tab in flat_tabs:
                props = tab.get("tabProperties", {})
                if props.get("tabId") == tab_id:
                    return tab["documentTab"], props.get("tabId")

            if not id_only:
                title_matches = [tab for tab in flat_tabs if tab.get("tabProperties", {}).get("title") == tab_id]
                if len(title_matches) == 1:
                    tab = title_matches[0]
                    return tab["documentTab"], tab.get("tabProperties", {}).get("tabId")
                if len(title_matches) > 1:
                    ids = [t.get("tabProperties", {}).get("tabId") for t in title_matches]
                    raise ValueError(f"Ambiguous tab title {tab_id!r}; matches multiple tab IDs: {', '.join(map(str, ids))}. Pass an explicit tab ID instead.")

            available = [f"{t.get('tabProperties', {}).get('tabId')} ({t.get('tabProperties', {}).get('title')})" for t in flat_tabs]
            raise TargetNotFoundError(f"Tab {tab_id!r} not found. Available tabs: {', '.join(available)}")
        first = flat_tabs[0]
        return first["documentTab"], first.get("tabProperties", {}).get("tabId")
    if tab_id is not None:
        raise TargetNotFoundError(f"Tab {tab_id!r} not found; document has no tabs.")
    return doc, None


def _tab_body(raw: dict[str, Any], tab_id: str | None, tab_id_only: bool) -> list[dict[str, Any]]:
    body: list[dict[str, Any]] = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
    return body


def _flatten_tabs(tabs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tab in tabs:
        result.append(tab)
        children = tab.get("childTabs") or []
        if children:
            result.extend(_flatten_tabs(children))
    return result


def _has_deletion_marker(obj: dict[str, Any]) -> bool:
    return bool(obj.get("suggestedDeletionIds"))


def _has_insertion_marker(obj: dict[str, Any]) -> bool:
    return bool(obj.get("suggestedInsertionIds"))


def _segment_end_of(content: list[dict[str, Any]]) -> int | None:
    if not content:
        return None
    end_idx = content[-1].get("endIndex")
    return int(end_idx) if end_idx is not None else None


def _iter_container_elements(
    content: list[dict[str, Any]],
    *,
    container_id: str,
    segment_end: int | None,
    skip_suggested_deletions: bool,
    skip_suggested_insertions: bool = False,
    skip_table_of_contents: bool = True,
) -> list[tuple[dict[str, Any], str, int | None, set[int]]]:
    """Yield ``(paragraph_element, container_id, segment_end, protected_end_indices)``.

    Protected end indices include the segment's final newline as well as the
    newline immediately preceding any table, tableOfContents, or sectionBreak
    (which Google Docs refuses to delete or use as an insertion point).
    """
    protected_ends: set[int] = set()
    if segment_end is not None:
        protected_ends.add(segment_end)
    for i in range(len(content) - 1):
        if "paragraph" in content[i] and any(k in content[i + 1] for k in ("table", "tableOfContents", "sectionBreak")):
            p_end = content[i].get("endIndex")
            if p_end is not None:
                protected_ends.add(int(p_end))

    out: list[tuple[dict[str, Any], str, int | None, set[int]]] = []
    for idx, structural in enumerate(content):
        if "paragraph" in structural:
            p = structural["paragraph"]
            if skip_suggested_deletions and _has_deletion_marker(p):
                continue
            if skip_suggested_insertions and _has_insertion_marker(p):
                continue
            for pe in p.get("elements", []):
                out.append((pe, container_id, segment_end, protected_ends))
        elif "table" in structural:
            table = structural["table"]
            if skip_suggested_deletions and _has_deletion_marker(table):
                continue
            if skip_suggested_insertions and _has_insertion_marker(table):
                continue
            for r_idx, row in enumerate(table.get("tableRows", [])):
                if skip_suggested_deletions and _has_deletion_marker(row):
                    continue
                if skip_suggested_insertions and _has_insertion_marker(row):
                    continue
                for c_idx, cell in enumerate(row.get("tableCells", [])):
                    if skip_suggested_deletions and _has_deletion_marker(cell):
                        continue
                    if skip_suggested_insertions and _has_insertion_marker(cell):
                        continue
                    cell_content = cell.get("content", [])
                    cell_container = f"{container_id}/t{idx}r{r_idx}c{c_idx}"
                    cell_end = _segment_end_of(cell_content)
                    out.extend(
                        _iter_container_elements(
                            cell_content,
                            container_id=cell_container,
                            segment_end=cell_end,
                            skip_suggested_deletions=skip_suggested_deletions,
                            skip_suggested_insertions=skip_suggested_insertions,
                            skip_table_of_contents=skip_table_of_contents,
                        )
                    )
        elif "tableOfContents" in structural:
            if skip_table_of_contents:
                continue
            toc = structural["tableOfContents"]
            if skip_suggested_deletions and _has_deletion_marker(toc):
                continue
            if skip_suggested_insertions and _has_insertion_marker(toc):
                continue
            toc_content = toc.get("content", [])
            out.extend(
                _iter_container_elements(
                    toc_content,
                    container_id=f"{container_id}/toc{idx}",
                    segment_end=_segment_end_of(toc_content),
                    skip_suggested_deletions=skip_suggested_deletions,
                    skip_suggested_insertions=skip_suggested_insertions,
                    skip_table_of_contents=skip_table_of_contents,
                )
            )
    return out


def _iter_paragraph_elements(content: list[dict[str, Any]]) -> Any:
    """Yield every paragraph structural element, tables' cells included."""
    for el in content:
        if "paragraph" in el:
            yield el
        elif "table" in el:
            for row in el["table"].get("tableRows", []):
                for cell in row.get("tableCells", []):
                    yield from _iter_paragraph_elements(cell.get("content", []))


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
