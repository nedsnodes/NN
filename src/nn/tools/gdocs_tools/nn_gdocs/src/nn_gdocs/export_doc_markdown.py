"""Export a doc's accepted text as Markdown."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, _flatten_tabs, select_tab
from nn_gdocs.doc_paragraph_marks__common import _is_numbered, shown_list_marks
from nn_gdocs.doc_text_styles__common import _is_monospace_font
from nn_gdocs.render_markdown_line__common import _escape_line_start, _render_styled_runs, _split_runs_whitespace, encode_markdown_url

_HEADING_PREFIX_MAP = {
    "TITLE": "# ",
    "HEADING_1": "# ",
    "HEADING_2": "## ",
    "HEADING_3": "### ",
    "HEADING_4": "#### ",
    "HEADING_5": "##### ",
    "HEADING_6": "###### ",
}


@dataclass(frozen=True)
class AcceptedMarkdownResult:
    """Rendered accepted Markdown plus tab and dropped-element metadata."""

    markdown: str
    tab_id: str | None
    tab_count: int
    skipped_tabs: list[dict[str, Any]]
    dropped_elements: dict[str, int]


def _render_accepted_paragraph_runs(
    elements: list[dict[str, Any]],
    *,
    dropped: dict[str, int],
    line_break: str,
    in_table: bool,
    escape_line_starts: bool,
) -> str:
    """Render accepted paragraph elements with Markdown escaping, emphasis, code, links, and smart chips."""
    # Group consecutive runs by link URL (None for unlinked text/chips).
    groups: list[tuple[str | None, list[tuple[str, bool, bool, bool]]]] = []

    def _push(txt: str, link_url: str | None, is_code: bool, is_bold: bool, is_italic: bool) -> None:
        if not txt:
            return
        if groups and groups[-1][0] == link_url:
            groups[-1][1].append((txt, is_code, is_bold, is_italic))
        else:
            groups.append((link_url, [(txt, is_code, is_bold, is_italic)]))

    for pe in elements:
        if "textRun" in pe:
            tr = pe["textRun"]
            txt = tr.get("content", "").replace(CODE_BLOCK_EDGE, "")
            if not txt:
                continue
            ts = tr.get("textStyle") or {}
            url = (ts.get("link") or {}).get("url")
            link_url = str(url) if isinstance(url, str) and url else None
            font_family = (ts.get("weightedFontFamily") or {}).get("fontFamily")
            _push(
                txt,
                link_url,
                _is_monospace_font(font_family if isinstance(font_family, str) else None),
                bool(ts.get("bold")),
                bool(ts.get("italic")),
            )
        elif "richLink" in pe:
            rl = pe["richLink"]
            props = rl.get("richLinkProperties") or {}
            title = str(props.get("title") or "")
            uri = str(props.get("uri") or "")
            ts = rl.get("textStyle") or {}
            label = title or uri
            if label:
                _push(label, uri or None, False, bool(ts.get("bold")), bool(ts.get("italic")))
        elif "person" in pe:
            person = pe["person"]
            props = person.get("personProperties") or {}
            name = str(props.get("name") or props.get("email") or "")
            ts = person.get("textStyle") or {}
            if name:
                _push(name, None, False, bool(ts.get("bold")), bool(ts.get("italic")))
        elif "dateElement" in pe:
            de = pe["dateElement"]
            display = str((de.get("dateElementProperties") or {}).get("displayText") or "")
            ts = de.get("textStyle") or {}
            if display:
                _push(display, None, False, bool(ts.get("bold")), bool(ts.get("italic")))
        elif "footnoteReference" in pe:
            dropped["footnotes"] = dropped.get("footnotes", 0) + 1
        elif "inlineObjectElement" in pe:
            dropped["images"] = dropped.get("images", 0) + 1
        elif "equation" in pe:
            dropped["equations"] = dropped.get("equations", 0) + 1

    # Strip the paragraph-terminating newline from the very last run before formatting.
    while groups:
        _, last_runs = groups[-1]
        if not last_runs:
            groups.pop()
            continue
        txt, is_code, is_bold, is_italic = last_runs[-1]
        if txt.endswith("\n"):
            trimmed = txt.rstrip("\n")
            if trimmed:
                last_runs[-1] = (trimmed, is_code, is_bold, is_italic)
            else:
                last_runs.pop()
                if not last_runs:
                    groups.pop()
        break

    parts: list[str] = []
    for link_url, raw_runs in groups:
        if not link_url:
            parts.extend(_render_styled_runs(raw_runs, line_break=line_break, in_table=in_table))
            continue

        lead, core_runs, trail = _split_runs_whitespace(raw_runs)
        if not core_runs:
            parts.append(f"{lead}{trail}".replace("\x0b", line_break))
            continue
        label_parts = _render_styled_runs(core_runs, line_break=line_break, in_table=in_table)
        encoded_url = encode_markdown_url(link_url)
        parts.append(f"{lead.replace(chr(0x0B), line_break)}[{''.join(label_parts)}]({encoded_url}){trail.replace(chr(0x0B), line_break)}")

    rendered = "".join(parts)
    if escape_line_starts and rendered:
        rendered = "\n".join(_escape_line_start(line) for line in rendered.split("\n"))
    return rendered


def _list_item_prefix(
    bullet: dict[str, Any],
    lists_map: dict[str, Any],
    ordered_counters: dict[tuple[str, int], int],
    level_marker_widths: dict[int, int],
    *,
    shown: str = "",
    inline: bool = False,
) -> str:
    """The item's mark in the export; ``shown`` is the one that read gives it, if any."""
    list_id = str(bullet.get("listId") or "")
    level = max(0, int(bullet.get("nestingLevel") or 0))
    # Reset deeper counters and marker widths on BOTH bullet and ordered paths.
    for k in [k for k in ordered_counters if k[0] == list_id and k[1] > level]:
        del ordered_counters[k]
    for lvl in [lvl for lvl in level_marker_widths if lvl > level]:
        del level_marker_widths[lvl]

    if _is_numbered(bullet, lists_map):
        key = (list_id, level)
        ordered_counters[key] = ordered_counters.get(key, 0) + 1
        marker = f"{ordered_counters[key]}. "
    else:
        marker = "- "

    marker = shown or marker
    level_marker_widths[level] = len(marker)
    if inline:
        return marker
    indent_width = sum(level_marker_widths.get(lvl, 2) for lvl in range(level))
    return f"{' ' * indent_width}{marker}"


def _render_accepted_blocks(
    content: list[dict[str, Any]],
    *,
    lists_map: dict[str, Any],
    dropped: dict[str, int],
    marks: Mapping[int, str] | None = None,
    inline: bool = False,
) -> list[tuple[str, str]]:
    """Render accepted structural elements as ``(block_kind, markdown_line)`` tuples."""
    blocks: list[tuple[str, str]] = []
    ordered_counters: dict[tuple[str, int], int] = {}
    level_marker_widths: dict[int, int] = {}

    def _reset_lists() -> None:
        ordered_counters.clear()
        level_marker_widths.clear()

    for structural in content:
        if "paragraph" in structural:
            p = structural["paragraph"]
            elements = p.get("elements", [])
            has_hr = any("horizontalRule" in pe for pe in elements)
            style = (p.get("paragraphStyle") or {}).get("namedStyleType", "NORMAL_TEXT")
            heading_prefix = "" if inline else _HEADING_PREFIX_MAP.get(style, "")
            line_break = "<br>" if inline else (" " if heading_prefix else "  \n")
            bullet = p.get("bullet")
            is_top_level_bullet = not inline and not has_hr and not heading_prefix and isinstance(bullet, dict)
            rendered = _render_accepted_paragraph_runs(
                elements,
                dropped=dropped,
                line_break=line_break,
                in_table=inline,
                escape_line_starts=not bool(heading_prefix) and not inline and not is_top_level_bullet,
            )
            if inline:
                if rendered.strip():
                    if isinstance(bullet, dict):
                        prefix = _list_item_prefix(bullet, lists_map, ordered_counters, level_marker_widths, inline=True)
                        item_body = rendered.strip()
                        if prefix.endswith("- ") and item_body.startswith("- "):
                            item_body = item_body[2:]
                        blocks.append(("inline", f"{prefix}{item_body}"))
                    else:
                        _reset_lists()
                        blocks.append(("inline", rendered.strip()))
                continue
            if has_hr:
                _reset_lists()
                blocks.append(("hr", "---"))
                if rendered.strip():
                    blocks.append(("para", rendered.strip()))
                continue
            if heading_prefix:
                _reset_lists()
                if rendered.strip():
                    blocks.append(("heading", f"{heading_prefix}{rendered.strip()}"))
                continue
            if is_top_level_bullet:
                assert isinstance(bullet, dict)
                if not rendered.strip():
                    continue
                shown = (marks or {}).get(structural.get("startIndex", -1), "")
                prefix = _list_item_prefix(bullet, lists_map, ordered_counters, level_marker_widths, shown=shown)
                item_body = rendered.strip()
                # Strip ONE redundant literal "- " before line-start escaping so "- foo" -> "- foo"
                # and "- - two" -> "- \- two" (never an empty bullet holding a nested bullet).
                if prefix.endswith("- ") and item_body.startswith("- "):
                    item_body = item_body[2:]
                item_body = "\n".join(_escape_line_start(line) for line in item_body.split("\n"))
                blocks.append(("list", f"{prefix}{item_body}"))
                continue
            _reset_lists()
            if rendered.strip():
                blocks.append(("para", rendered.strip()))
        elif "table" in structural:
            _reset_lists()
            table = structural["table"]
            rows = table.get("tableRows", [])
            table_lines: list[str] = []
            for r_idx, row in enumerate(rows):
                cells_txt: list[str] = []
                for cell in row.get("tableCells", []):
                    cell_blocks = _render_accepted_blocks(cell.get("content", []), lists_map=lists_map, dropped=dropped, inline=True)
                    cell_val = "<br>".join(text for _, text in cell_blocks).strip().replace("\n", "<br>")
                    cells_txt.append(cell_val)
                if inline:
                    table_lines.append(" | ".join(cells_txt))
                else:
                    table_lines.append("| " + " | ".join(cells_txt) + " |")
                    if r_idx == 0:
                        table_lines.append("| " + " | ".join("---" for _ in cells_txt) + " |")
            if table_lines:
                if inline:
                    blocks.append(("inline", " ; ".join(table_lines)))
                else:
                    blocks.append(("table", "\n".join(table_lines)))
        elif "tableOfContents" in structural:
            toc = structural["tableOfContents"]
            blocks.extend(_render_accepted_blocks(toc.get("content", []), lists_map=lists_map, dropped=dropped, inline=inline))
    return blocks


def render_accepted_markdown(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> AcceptedMarkdownResult:
    """Render a Docs API preview document tab as clean Git Markdown with tab and dropped-element results."""
    doc_tab, resolved_tab_id = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    flat_tabs = _flatten_tabs(doc.get("tabs") or [])
    tab_count = len(flat_tabs) if flat_tabs else 1
    skipped_tabs = [
        {
            "tab_id": t.get("tabProperties", {}).get("tabId"),
            "title": t.get("tabProperties", {}).get("title"),
        }
        for t in flat_tabs
        if t.get("tabProperties", {}).get("tabId") != resolved_tab_id
    ]

    body_content = doc_tab.get("body", {}).get("content", [])
    lists_map = doc_tab.get("lists") or {}
    dropped: dict[str, int] = {}
    blocks = _render_accepted_blocks(body_content, lists_map=lists_map, dropped=dropped, marks=shown_list_marks(body_content, lists_map))
    if not blocks:
        markdown = ""
    else:
        out_lines: list[str] = []
        prev_kind: str | None = None
        for kind, text in blocks:
            # Keep consecutive list items tight; separate all other blocks with a blank line.
            if prev_kind is not None and not (prev_kind == "list" and kind == "list"):
                out_lines.append("")
            out_lines.append(text)
            prev_kind = kind
        markdown = "\n".join(out_lines) + "\n"

    return AcceptedMarkdownResult(
        markdown=markdown,
        tab_id=resolved_tab_id,
        tab_count=tab_count,
        skipped_tabs=skipped_tabs,
        dropped_elements=dropped,
    )


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
