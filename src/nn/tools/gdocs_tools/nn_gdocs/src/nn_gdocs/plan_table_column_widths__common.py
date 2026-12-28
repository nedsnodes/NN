"""Plan the widths of the columns of the tables in a Google doc, and build the requests that set them."""

from __future__ import annotations

import math
import sys
from typing import Any

from nn_gdocs.doc_body_elements__common import select_tab
from nn_gdocs.table_column_widths_fit import CellText, fit_column_widths_with_fewest_splits, measure_cell


def _cell_plain_text(cell: dict[str, Any]) -> str:
    parts: list[str] = []
    for el in cell.get("content", []):
        if "paragraph" in el:
            for pe in el["paragraph"].get("elements", []):
                tr = pe.get("textRun")
                if tr:
                    parts.append(str(tr.get("content", "")))
    return "".join(parts).strip()


def _normal_text_style(doc_tab: dict[str, Any]) -> dict[str, Any]:
    """The text style that table text has unless its own runs override it."""
    for style in (doc_tab.get("namedStyles") or {}).get("styles", []):
        if style.get("namedStyleType") == "NORMAL_TEXT":
            return style.get("textStyle") or {}
    return {}


def _table_contains_nested_table(table: dict[str, Any]) -> bool:
    for row in table.get("tableRows", []):
        for cell in row.get("tableCells", []):
            if any("table" in el for el in cell.get("content", [])):
                return True
    return False


# The text width of upright US Letter paper: 8.5 inches less two 1-inch margins, at 72 points an inch.
DEFAULT_MAX_TABLE_WIDTH_PT = 612.0 - 2 * 72.0
# The same paper sideways (11 inches wide): the most a Pageless table may take when it would otherwise split words.
WIDE_MAX_TABLE_WIDTH_PT = 792.0 - 2 * 72.0


def _resolve_paged_width_pt(doc_tab: dict[str, Any]) -> float:
    """Compute printable page width minus margins (fallback: DEFAULT_MAX_TABLE_WIDTH_PT)."""
    style = doc_tab.get("documentStyle") if isinstance(doc_tab.get("documentStyle"), dict) else {}
    page_w = float((style.get("pageSize") or {}).get("width", {}).get("magnitude", 612.0))
    margin_l = float((style.get("marginLeft") or {}).get("magnitude", 72.0))
    margin_r = float((style.get("marginRight") or {}).get("magnitude", 72.0))
    usable = page_w - margin_l - margin_r
    return round(usable, 1) if usable >= 150.0 else DEFAULT_MAX_TABLE_WIDTH_PT


DEFAULT_MIN_COL_PT = 40.0
_WIDTH_TOLERANCE_PT = 0.15


def _validate_positive_pt(name: str, value: float) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number of points, got {value!r}.")


def plan_table_column_widths(
    raw_doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    max_width_pt: float | None = None,
    min_col_pt: float = DEFAULT_MIN_COL_PT,
    pageless: bool = True,
) -> dict[str, Any]:
    """Plan, for every top-level table in a tab, the column widths that need the fewest lines (table_column_widths_fit).

    No table is wider than ``max_width_pt``. Without it, a Pageless table gets at most DEFAULT_MAX_TABLE_WIDTH_PT,
    or up to WIDE_MAX_TABLE_WIDTH_PT if it would otherwise split words, and a paged one the page width minus margins.
    Tables sharing the same column count and normalized header row receive identical widths computed across all
    rows in the group. Empty columns, jagged rows, and
    nested tables produce ``warnings`` (nested tables are skipped; nothing is deleted).
    Unchanged column widths (within 0.15 PT) are omitted from ``requests``.
    """
    if max_width_pt is not None:
        _validate_positive_pt("max_width_pt", max_width_pt)
    _validate_positive_pt("min_col_pt", min_col_pt)

    doc_tab, resolved_tab = select_tab(raw_doc, tab_id=tab_id, id_only=tab_id_only)
    current_mode = ((doc_tab.get("documentStyle") or {}).get("documentFormat") or {}).get("documentMode")
    effective_pageless = pageless or current_mode == "PAGELESS"
    if max_width_pt is not None:
        effective_max_pt = wide_max_pt = max_width_pt
    elif effective_pageless:
        effective_max_pt, wide_max_pt = DEFAULT_MAX_TABLE_WIDTH_PT, WIDE_MAX_TABLE_WIDTH_PT
    else:
        effective_max_pt = wide_max_pt = _resolve_paged_width_pt(doc_tab)
    warnings: list[str] = []
    parsed_tables: list[dict[str, Any]] = []
    groups: dict[tuple[int, tuple[str, ...]], list[list[CellText]]] = {}
    normal_text_style = _normal_text_style(doc_tab)

    table_index = 0
    for el in doc_tab.get("body", {}).get("content", []):
        if "table" not in el:
            continue
        table = el["table"]
        rows = table.get("tableRows", [])
        if not rows:
            continue
        rows_texts = [[_cell_plain_text(cell) for cell in r.get("tableCells", [])] for r in rows]
        ncols = max((len(r) for r in rows_texts), default=0)
        if ncols <= 0:
            continue
        table_index += 1

        if _table_contains_nested_table(table):
            warnings.append(f"Table {table_index} contains a nested table; skipped to avoid squeezing nested content.")
            continue

        cell_rows = [[measure_cell(cell, normal_text_style) for cell in r.get("tableCells", [])] for r in rows]

        for ri, row_cells in enumerate(rows_texts):
            if len(row_cells) != ncols:
                warnings.append(f"Table {table_index} row {ri + 1} has {len(row_cells)} cell(s), expected {ncols} (jagged row).")

        for ci in range(ncols):
            if all(ci >= len(r) or not r[ci] for r in rows_texts):
                warnings.append(f"Table {table_index} column {ci + 1} is completely empty (not deleted; review or remove manually).")

        header_row = rows_texts[0]
        header_norm = tuple(" ".join(cell.lower().split()) for cell in header_row)
        group_key: tuple[int, tuple[str, ...]] | None = (ncols, header_norm) if len(header_row) == ncols and any(header_norm) else None
        if group_key is not None:
            groups.setdefault(group_key, []).extend(cell_rows)

        prev_cols = table.get("tableStyle", {}).get("tableColumnProperties", [])[:ncols]
        prev_widths: list[float | None] = []
        prev_fixed: list[bool] = []
        for ci in range(ncols):
            cp = prev_cols[ci] if ci < len(prev_cols) and isinstance(prev_cols[ci], dict) else {}
            w_obj = cp.get("width") if isinstance(cp.get("width"), dict) else {}
            prev_widths.append(float(w_obj["magnitude"]) if "magnitude" in w_obj else None)
            prev_fixed.append(cp.get("widthType") == "FIXED_WIDTH")

        parsed_tables.append(
            {
                "table_index": table_index,
                "start_index": int(el["startIndex"]),
                "header": header_row,
                "rows": len(rows_texts),
                "ncols": ncols,
                "cell_rows": cell_rows,
                "group_key": group_key,
                "previous_widths_pt": prev_widths,
                "previous_fixed": prev_fixed,
            }
        )

    def fit(cell_rows: list[list[CellText]], ncols: int) -> list[float]:
        return fit_column_widths_with_fewest_splits(cell_rows, ncols, max_total_pt=effective_max_pt, wide_max_total_pt=wide_max_pt, min_col_pt=min_col_pt)

    group_widths = {key: fit(cell_rows, key[0]) for key, cell_rows in groups.items()}

    requests: list[dict[str, Any]] = []
    table_summaries: list[dict[str, Any]] = []
    for item in parsed_tables:
        gkey = item["group_key"]
        widths_pt = group_widths[gkey] if gkey is not None else fit(item["cell_rows"], item["ncols"])
        start_loc: dict[str, Any] = {"index": item["start_index"]}
        if resolved_tab:
            start_loc["tabId"] = resolved_tab
        table_changed = False
        for ci, width_pt in enumerate(widths_pt):
            prev_w = item["previous_widths_pt"][ci]
            is_same = item["previous_fixed"][ci] and prev_w is not None and abs(prev_w - width_pt) <= _WIDTH_TOLERANCE_PT
            if is_same:
                continue
            table_changed = True
            requests.append(
                {
                    "updateTableColumnProperties": {
                        "tableStartLocation": start_loc,
                        "columnIndices": [ci],
                        "tableColumnProperties": {
                            "widthType": "FIXED_WIDTH",
                            "width": {"magnitude": width_pt, "unit": "PT"},
                        },
                        "fields": "width,widthType",
                    }
                }
            )
        table_summaries.append(
            {
                "table_index": item["table_index"],
                "start_index": item["start_index"],
                "header": item["header"],
                "rows": item["rows"],
                "ncols": item["ncols"],
                "previous_widths_pt": item["previous_widths_pt"],
                "widths_pt": widths_pt,
                "changed": table_changed,
            }
        )

    return {
        "tab_id": resolved_tab,
        "max_width_pt": effective_max_pt,
        "wide_max_width_pt": wide_max_pt,
        "tables": table_summaries,
        "warnings": warnings,
        "requests": requests,
    }


def build_pageless_and_table_width_requests(
    raw_doc: dict[str, Any] | None = None,
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    max_width_pt: float | None = None,
    min_col_pt: float = DEFAULT_MIN_COL_PT,
) -> dict[str, Any]:
    """Build a batchUpdate payload enabling Pageless mode and best-fit table columns."""
    doc_style_req: dict[str, Any] = {
        "documentStyle": {"documentFormat": {"documentMode": "PAGELESS"}},
        "fields": "documentFormat",
    }
    if tab_id:
        doc_style_req["tabId"] = tab_id
    requests: list[dict[str, Any]] = [{"updateDocumentStyle": doc_style_req}]

    if raw_doc is None:
        return {"requests": requests}

    plan = plan_table_column_widths(
        raw_doc,
        tab_id=tab_id,
        tab_id_only=tab_id_only,
        max_width_pt=max_width_pt,
        min_col_pt=min_col_pt,
        pageless=True,
    )
    if plan["tab_id"]:
        doc_style_req["tabId"] = plan["tab_id"]
    requests.extend(plan["requests"])
    return {"requests": requests}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
