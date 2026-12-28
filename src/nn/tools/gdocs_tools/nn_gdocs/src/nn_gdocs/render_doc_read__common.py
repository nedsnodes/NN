"""Render a doc's text as read shows it, with marks for its headings, lists, links, chips and pending suggestions."""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from typing import Any

from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, _flatten_tabs, select_tab
from nn_gdocs.doc_chips__common import _chip, chips_as_text
from nn_gdocs.doc_header_lines__common import _first_horizontal_rule_index
from nn_gdocs.doc_paragraph_marks__common import LIST_MARKER, shown_list_marks

# Says whether read may show the link with these words and this address as [[WORDS]].
IsShortLink = Callable[[str, str], bool]


def _no_short_link(_words: str, _url: str) -> bool:
    return False


def _render_paragraph_runs(
    elements: list[dict[str, Any]],
    links: list[dict[str, str]],
    suggestions: list[dict[str, Any]],
    *,
    inherited_deletion_ids: list[str] | None = None,
    is_short_link: IsShortLink = _no_short_link,
) -> str:
    def show_link(words: str, url: str) -> str:
        return f"[[{words}]]" if is_short_link(words, url) else f"[{words}]({url})"

    parts: list[str] = []
    for pe in elements:
        tr = pe.get("textRun") or chips_as_text(pe, as_marks=True).get("textRun")
        if not tr:
            continue
        txt = tr.get("content", "").replace(CODE_BLOCK_EDGE, "")
        if not txt:
            continue
        ins_ids = tr.get("suggestedInsertionIds") or []
        del_ids = tr.get("suggestedDeletionIds") or inherited_deletion_ids or []
        link_url = tr.get("textStyle", {}).get("link", {}).get("url")
        suggested_link_suggested = False
        suggested_link_obj: dict[str, Any] | None = None
        suggested_link_url: str | None = None
        suggested_link_ids: list[str] = []
        if isinstance(tr.get("suggestedTextStyleChanges"), dict):
            # Prefer style changes belonging to this run's own suggested insertion IDs first.
            ordered_items = sorted(
                tr["suggestedTextStyleChanges"].items(),
                key=lambda kv: (0 if kv[0] in ins_ids else 1, kv[0]),
            )
            for sid, change in ordered_items:
                if not isinstance(change, dict):
                    continue
                if change.get("textStyleSuggestionState", {}).get("linkSuggested"):
                    if not suggested_link_suggested:
                        suggested_link_suggested = True
                        raw_s_link = change.get("textStyle", {}).get("link")
                        if isinstance(raw_s_link, dict) and raw_s_link:
                            suggested_link_obj = dict(raw_s_link)
                            s_url = raw_s_link.get("url")
                            suggested_link_url = str(s_url) if s_url else None
                    suggested_link_ids.append(str(sid))
        effective_link_url = suggested_link_url if suggested_link_suggested else link_url
        if effective_link_url and txt.strip() and (del_ids or not is_short_link(txt.removesuffix("\n"), effective_link_url)):
            links.append({"text": txt.strip(), "url": effective_link_url})
        if ins_ids:
            suggestions.append({"type": "insertion", "ids": ins_ids, "text": txt, "start": pe.get("startIndex")})
        if del_ids:
            suggestions.append({"type": "deletion", "ids": del_ids, "text": txt, "start": pe.get("startIndex")})
        if suggested_link_ids and not ins_ids and not del_ids:
            suggestions.append(
                {
                    "type": "style",
                    "ids": suggested_link_ids,
                    "text": txt,
                    "url": suggested_link_url,
                    "start": pe.get("startIndex"),
                }
            )

        has_nl = txt.endswith("\n")
        body = txt[:-1] if has_nl else txt
        nl = "\n" if has_nl else ""

        if del_ids and body:
            parts.append(f"[-SUGGESTED_DEL:{body}]{nl}")
        elif ins_ids and body:
            rendered = show_link(body, effective_link_url) if (effective_link_url and body.strip()) else body
            parts.append(f"[+SUGGESTED_INS:{rendered}]{nl}")
        elif suggested_link_suggested and suggested_link_url and body.strip():
            parts.append(f"[+SUGGESTED_LINK:{show_link(body, suggested_link_url)}]{nl}")
        elif suggested_link_suggested and suggested_link_obj and body.strip():
            parts.append(f"[+SUGGESTED_LINK:{body}]{nl}")
        elif suggested_link_suggested and not suggested_link_obj and body.strip():
            parts.append(f"[-SUGGESTED_LINK:{body}]{nl}")
        elif link_url and body.strip():
            parts.append(f"{show_link(body, link_url)}{nl}")
        else:
            parts.append(txt)
    return "".join(parts).rstrip("\n")


def _render_structural_content(
    content: list[dict[str, Any]],
    links: list[dict[str, str]],
    suggestions: list[dict[str, Any]],
    *,
    inline: bool = False,
    inherited_deletion_ids: list[str] | None = None,
    marks: Mapping[int, str] | None = None,
    is_short_link: IsShortLink = _no_short_link,
) -> list[str]:
    """Recursively render paragraphs and tables (including nested tables inside cells).

    ``marks`` has the list items that read with a mark in front, from shown_list_marks for the whole body. Nested items read as plain text.
    """
    lines: list[str] = []
    for structural in content:
        if "paragraph" in structural:
            p = structural["paragraph"]
            p_del_ids = p.get("suggestedDeletionIds") or inherited_deletion_ids
            prefix = ""
            if not inline:
                style = p.get("paragraphStyle", {}).get("namedStyleType", "NORMAL_TEXT")
                prefix = {
                    "TITLE": "# ",
                    "HEADING_1": "# ",
                    "HEADING_2": "## ",
                    "HEADING_3": "### ",
                    "HEADING_4": "#### ",
                    "HEADING_5": "##### ",
                    "HEADING_6": "###### ",
                }.get(style, "")
            rendered = _render_paragraph_runs(p.get("elements", []), links, suggestions, inherited_deletion_ids=p_del_ids, is_short_link=is_short_link)
            if not inline and not prefix and rendered and (mark := (marks or {}).get(structural.get("startIndex", -1))):
                prefix = mark
                rendered = rendered.removeprefix(LIST_MARKER) if mark == LIST_MARKER else rendered
            if inline:
                if rendered:
                    lines.append(rendered)
            else:
                lines.append(f"{prefix}{rendered}" if rendered else "")
        elif "table" in structural:
            table = structural["table"]
            t_del_ids = table.get("suggestedDeletionIds") or inherited_deletion_ids
            rows = table.get("tableRows", [])
            for r_idx, row in enumerate(rows):
                r_del_ids = row.get("suggestedDeletionIds") or t_del_ids
                cells_txt: list[str] = []
                for cell in row.get("tableCells", []):
                    c_del_ids = cell.get("suggestedDeletionIds") or r_del_ids
                    cell_parts = _render_structural_content(
                        cell.get("content", []),
                        links,
                        suggestions,
                        inline=True,
                        inherited_deletion_ids=c_del_ids,
                        is_short_link=is_short_link,
                    )
                    cells_txt.append(" ".join(cell_parts).strip().replace("\n", " ").replace("|", r"\|"))
                if inline:
                    lines.append(" | ".join(cells_txt))
                else:
                    lines.append("| " + " | ".join(cells_txt) + " |")
                    if r_idx == 0:
                        lines.append("| " + " | ".join("---" for _ in cells_txt) + " |")
        elif "tableOfContents" in structural:
            toc = structural["tableOfContents"]
            toc_del_ids = toc.get("suggestedDeletionIds") or inherited_deletion_ids
            lines.extend(
                _render_structural_content(
                    toc.get("content", []),
                    links,
                    suggestions,
                    inline=inline,
                    inherited_deletion_ids=toc_del_ids,
                    is_short_link=is_short_link,
                )
            )
    return lines


def render_table_cell(cell: dict[str, Any], *, is_short_link: IsShortLink = _no_short_link) -> str:
    """The cell's text, with a chip's words and with the marks that read shows, such as links, so that it can be typed into a new cell.

    Pending suggestions of a link or a format are left out, as if they were rejected.
    """

    def without_suggestions(node: Any) -> Any:
        if isinstance(node, list):
            return [without_suggestions(item) for item in node]
        return {k: without_suggestions(v) for k, v in node.items() if not k.startswith("suggested")} if isinstance(node, dict) else node

    content = without_suggestions(chips_as_text(cell.get("content") or []))
    # One by one, because rendered together the empty lines are left out.
    return "\n".join("\n".join(_render_structural_content([part], [], [], inline=True, is_short_link=is_short_link)) for part in content)


def not_in_rendered_cell(cell: dict[str, Any]) -> str | None:
    """What the cell holds that render_table_cell can't show, such as a picture; None if it shows everything."""
    for part in cell.get("content") or []:
        if "paragraph" not in part:
            return "a table" if "table" in part else "something that isn't text"
        if part["paragraph"].get("positionedObjectIds"):
            return "a picture"
        for element in part["paragraph"].get("elements") or []:
            if "inlineObjectElement" in element:
                return "a picture"
            if "textRun" not in element and not _chip(element)[1]:
                return "something that isn't text"
            link = ((element.get("textRun") or {}).get("textStyle") or {}).get("link")
            if link and not link.get("url"):
                return "a link to a heading, a bookmark or a tab"
    return None


def collect_tab_suggestion_ids(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> list[str]:
    """Return sorted unique suggestion IDs present in rendered structures of the selected tab.

    Walks only ``body``, ``lists``, and ``inlineObjects`` (skipping unrendered ``footnotes``,
    ``headers``, and ``footers``) and accepts list fields (``suggestedInsertionIds``), dict maps
    (``suggestedTextStyleChanges``), and singular string IDs (``suggestedInsertionId``).
    """
    doc_tab, _ = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    found: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key.startswith("suggested"):
                    if isinstance(value, str) and value:
                        found.add(value)
                    elif isinstance(value, list):
                        for item in value:
                            if isinstance(item, str) and item:
                                found.add(item)
                    elif isinstance(value, dict):
                        for sid in value:
                            if isinstance(sid, str) and sid:
                                found.add(sid)
                _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    for rendered_key in ("body", "lists", "inlineObjects"):
        if rendered_key in doc_tab:
            _walk(doc_tab[rendered_key])
    return sorted(found)


def _code_block_spans(body_content: list[dict[str, Any]], marks: Mapping[int, str], is_short_link: IsShortLink) -> list[tuple[int, int]]:
    """Find where Google's own code blocks lie in the body's rendered text: its edge characters, paired in order.

    A closing edge at the start of a paragraph ends the block there: the text behind it, such as a heading, is outside.
    """
    edge_starts: list[int] = []
    edge_ends: list[int] = []
    offset = 0
    for element in body_content:
        lines = _render_structural_content([element], [], [], inline=False, marks=marks, is_short_link=is_short_link)
        end = offset + len("\n".join(lines))
        text = "".join(str((e.get("textRun") or {}).get("content") or "") for e in (element.get("paragraph") or {}).get("elements") or [])
        starts_with_edge = text.count(CODE_BLOCK_EDGE) == 1 and text.startswith(CODE_BLOCK_EDGE)
        for _ in range(text.count(CODE_BLOCK_EDGE)):
            edge_starts.append(offset)
            edge_ends.append(offset if starts_with_edge else end)
        if lines:
            offset = end + 1
    return list(zip(edge_starts[::2], edge_ends[1::2], strict=False))


def render_document_markdown(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    is_short_link: IsShortLink = _no_short_link,
) -> dict[str, Any]:
    """Render a readable view of text, inline suggestions, links, comments, and suggestion threads.

    A link that ``is_short_link`` accepts reads as [[WORDS]] and isn't in ``links``.

    Also computes ``header_before_first_hr``: the exact prefix of ``text`` rendered from
    structural elements up to and including the first ``horizontalRule`` paragraph (matching
    ``GoogleDocsClient.replace_all``'s preserved boundary), or ``""`` when the tab has no
    horizontal rule. ``code_blocks`` holds each Google code block's [start, end] in ``text``.
    """
    doc_tab, resolved_tab_id = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body_content = doc_tab.get("body", {}).get("content", [])
    links: list[dict[str, str]] = []
    suggestions: list[dict[str, Any]] = []
    hr_idx = _first_horizontal_rule_index(body_content)
    marks = shown_list_marks(body_content, doc_tab.get("lists") or {})
    lead_stripped = 0
    if hr_idx is None:
        lines = _render_structural_content(body_content, links, suggestions, inline=False, marks=marks, is_short_link=is_short_link)
        raw_full = "\n".join(lines)
        full_text = raw_full.strip()
        lead_stripped = len(raw_full) - len(raw_full.lstrip())
        header_before_first_hr = ""
    else:
        header_lines = _render_structural_content(body_content[: hr_idx + 1], links, suggestions, inline=False, marks=marks, is_short_link=is_short_link)
        body_lines = _render_structural_content(body_content[hr_idx + 1 :], links, suggestions, inline=False, marks=marks, is_short_link=is_short_link)
        raw_full = "\n".join(header_lines + body_lines)
        full_text = raw_full.strip()
        lead_stripped = len(raw_full) - len(raw_full.lstrip())
        header_end_in_raw = len("\n".join(header_lines)) + (1 if body_lines else 0)
        header_before_first_hr = full_text[: max(0, header_end_in_raw - lead_stripped)]

    available_tabs = [
        {
            "tab_id": t.get("tabProperties", {}).get("tabId"),
            "title": t.get("tabProperties", {}).get("title"),
        }
        for t in _flatten_tabs(doc.get("tabs") or [])
    ]
    code_blocks = [
        (max(0, start - lead_stripped), min(len(full_text), end - lead_stripped)) for start, end in _code_block_spans(body_content, marks, is_short_link)
    ]

    return {
        "document_id": doc.get("documentId"),
        "title": doc.get("title"),
        "revision_id": doc.get("revisionId"),
        "tab_id": resolved_tab_id,
        "tabs": available_tabs,
        "text": full_text,
        "header_before_first_hr": header_before_first_hr,
        "code_blocks": [[start, end] for start, end in code_blocks if start < end],
        "links": links,
        "suggestions": suggestions,
        "suggestion_threads": doc.get("suggestions", []),
        "comments": doc.get("comments", []),
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
