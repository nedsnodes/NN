"""Write side of the Google Docs Content Bridge (NN Google Docs Content Bridge HLD §2–§3).

Reads an exported working copy (`<slug>.meta.json`, `<slug>.base.md`, `<slug>.md`) and
an optional sidecar actions file (`<slug>.actions.json`), computes minimal word/span-level
diffs inside modified paragraphs, checks all pending-suggestion `protected_spans`, and
applies edits/comments/replies via the `nn-gdocs` CLI.

Key guarantees:
  - Protected-span refusal (`output_state="blocked"`): refuses with a clear error if any
    planned text edit overlaps a pending suggestion (insertion, deletion, or link-style
    change), or if a comment action quotes text inside a pending suggested deletion.
  - Escalation (`output_state="needs_human"`): stops cleanly on Markdown table edits,
    moved paragraphs, heading-level changes, inline link URL changes in `suggest`/`edit`
    modes, ambiguous/unmappable anchors, or live revision drift since export.
  - Bottom-to-top execution: applies replies and comments first (while doc text matches
    the exported base), then applies text operations in reverse document offset order so
    earlier edits never shift occurrence indices of later edits.
  - Fast `replace_all` path: delegates whole-body working-doc rewrites to
    `nn-gdocs edit-replace-all --expected-revision-id`, which enforces sole-editor safety
    and preserves everything up to and including the first horizontal rule.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from nn.gdocs_bridge.gdocs_bridge_read import (
    _SUBPROCESS_TIMEOUT_S,
    GdocsBridgeError,
    ProtectedSpan,
)

WriteMode = Literal["suggest", "edit", "replace_all"]
PlanState = Literal["ready", "no_changes", "blocked", "needs_human"]
ApplyState = Literal["applied", "dry_run", "no_changes", "blocked", "needs_human", "error"]
OpKind = Literal["replace", "insert_after", "append", "replace_all", "comment", "reply"]

CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]

_HEADING_RE = re.compile(r"^(#{1,4}) (.*)$")
_INLINE_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_TABLE_SEP_RE = re.compile(r"^\|(\s*:?-{3,}:?\s*\|)+$")
_HR_LINE_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_NN_HEADER_LINE_RE = re.compile(r"^(?:Index|Related):\s")
_TOKEN_RE = re.compile(r"\S+|\s+")


@dataclass(frozen=True)
class BridgeOperation:
    """One deterministic `nn-gdocs` write operation planned by the Content Bridge."""

    kind: OpKind
    base_char_start: int | None = None
    base_char_end: int | None = None
    find: str | None = None
    replace: str | None = None
    after: str | None = None
    text: str | None = None
    occurrence: int = 1
    quote: str | None = None
    comment_id: str | None = None
    suggestion_id: str | None = None
    resolve: bool = False
    reopen: bool = False
    assignee: str | None = None
    expected_revision_id: str | None = None
    markdown_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None and v is not False}


@dataclass(frozen=True)
class BridgeWritePlan:
    """Planned write operations and refusal/escalation diagnostics before any API call."""

    output_state: PlanState
    document_id: str
    revision_id: str | None
    tab_id: str | None
    write_mode: WriteMode
    operations: tuple[BridgeOperation, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class BridgeWriteResult:
    """Final result of planning and (optionally) executing a Content Bridge write."""

    output_state: ApplyState
    document_id: str
    revision_id: str | None
    write_mode: WriteMode
    planned_operations: int
    applied_operations: int
    operations: tuple[dict[str, Any], ...]
    reasons: tuple[str, ...]
    live_revision_id: str | None = None


@dataclass(frozen=True)
class _ProjectedLine:
    """Plain-text projection of one Markdown line with exact offsets back to base Markdown."""

    line_index: int  # 0-based line index
    base_start: int  # char offset of line start in base_md
    base_end: int  # char offset of line end (excluding '\n') in base_md
    heading_level: int  # 0 for normal text, 1..4 for '#'..'####'
    is_table: bool
    is_table_sep: bool
    plain_text: str
    # For each char i in plain_text (non-table lines), base_md char index.
    plain_to_base: tuple[int, ...]
    # Extracted inline links in order: (label, url)
    links: tuple[tuple[str, str], ...]


def _is_table_line(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 3 and stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _project_line(line: str, *, line_index: int, base_start: int) -> _ProjectedLine:
    """Project one Markdown line to plain Google Docs text and map char offsets to `base_md`."""
    base_end = base_start + len(line)
    if _is_table_line(line):
        stripped = line.strip()
        if _TABLE_SEP_RE.match(stripped):
            return _ProjectedLine(
                line_index=line_index,
                base_start=base_start,
                base_end=base_end,
                heading_level=0,
                is_table=True,
                is_table_sep=True,
                plain_text="",
                plain_to_base=(),
                links=(),
            )
        # Render table cells joined by '\n' to approximate doc_text_index's cell-by-cell text.
        inner = stripped[1:-1]
        raw_cells = re.split(r"(?<!\\)\|", inner)
        plain_cells: list[str] = []
        links: list[tuple[str, str]] = []
        for raw_cell in raw_cells:
            cell = raw_cell.strip().replace(r"\|", "|")
            cell_links = [(m.group(1), m.group(2)) for m in _INLINE_LINK_RE.finditer(cell)]
            links.extend(cell_links)
            plain_cells.append(_INLINE_LINK_RE.sub(r"\1", cell))
        return _ProjectedLine(
            line_index=line_index,
            base_start=base_start,
            base_end=base_end,
            heading_level=0,
            is_table=True,
            is_table_sep=False,
            plain_text="\n".join(plain_cells),
            plain_to_base=(),
            links=tuple(links),
        )

    heading_level = 0
    cursor = 0
    m_head = _HEADING_RE.match(line)
    if m_head:
        heading_level = len(m_head.group(1))
        cursor = heading_level + 1

    plain_chars: list[str] = []
    plain_to_base: list[int] = []
    links_found: list[tuple[str, str]] = []

    pos = cursor
    for match in _INLINE_LINK_RE.finditer(line, cursor):
        if match.start() > pos:
            for idx in range(pos, match.start()):
                plain_chars.append(line[idx])
                plain_to_base.append(base_start + idx)
        label = match.group(1)
        url = match.group(2)
        links_found.append((label, url))
        label_start = match.start(1)
        for offset, ch in enumerate(label):
            plain_chars.append(ch)
            plain_to_base.append(base_start + label_start + offset)
        pos = match.end()

    if pos < len(line):
        for idx in range(pos, len(line)):
            plain_chars.append(line[idx])
            plain_to_base.append(base_start + idx)

    return _ProjectedLine(
        line_index=line_index,
        base_start=base_start,
        base_end=base_end,
        heading_level=heading_level,
        is_table=False,
        is_table_sep=False,
        plain_text="".join(plain_chars),
        plain_to_base=tuple(plain_to_base),
        links=tuple(links_found),
    )


def _project_document_lines(md_text: str) -> list[_ProjectedLine]:
    """Split Markdown into lines and project each line with exact `base_md` character offsets."""
    lines_with_ends = md_text.splitlines(keepends=True)
    projected: list[_ProjectedLine] = []
    offset = 0
    for idx, raw_line in enumerate(lines_with_ends):
        line_body = raw_line.rstrip("\r\n")
        projected.append(_project_line(line_body, line_index=idx, base_start=offset))
        offset += len(raw_line)
    return projected


def _plain_from_insertion_text(raw_text: str) -> str:
    """Convert raw `ProtectedSpan.text` from an insertion marker to visible plain text."""
    return _INLINE_LINK_RE.sub(r"\1", raw_text)


def _build_visible_projection(
    projected_lines: list[_ProjectedLine],
    protected_spans: list[ProtectedSpan],
    *,
    include_suggested_insertions: bool,
) -> tuple[str, dict[int, int]]:
    """Build the visible plain text matching `nn-gdocs`'s `find_text_range`, plus `base_idx -> vis_idx`.

    `nn-gdocs` always skips `deletion` spans (`skip_suggested_deletions=True`), and includes
    `insertion` spans when `write_mode="SUGGEST"` or `comment` (`skip_suggested_insertions=False`),
    while skipping them when `write_mode="EDIT"` (`skip_suggested_insertions=True`).
    """
    deleted_ranges = [
        (s.base_char_start, s.base_char_end)
        for s in protected_spans
        if s.kind == "deletion" and s.base_char_end > s.base_char_start
    ]
    insertions_at: dict[int, list[str]] = {}
    if include_suggested_insertions:
        for s in protected_spans:
            if s.kind == "insertion" and s.text:
                insertions_at.setdefault(s.base_char_start, []).append(_plain_from_insertion_text(s.text))

    def _is_deleted(base_idx: int) -> bool:
        return any(start <= base_idx < end for start, end in deleted_ranges)

    vis_chars: list[str] = []
    base_to_vis: dict[int, int] = {}
    emitted_insertions: set[int] = set()

    def _emit_insertions_at(pos: int) -> None:
        if pos in insertions_at and pos not in emitted_insertions:
            emitted_insertions.add(pos)
            for ins_txt in insertions_at[pos]:
                vis_chars.extend(ins_txt)

    for line_idx, pline in enumerate(projected_lines):
        if pline.is_table:
            if pline.is_table_sep:
                continue
            if pline.plain_text:
                vis_chars.extend(pline.plain_text)
                vis_chars.append("\n")
            continue

        # Emit any zero-width insertion anchored at the start of an empty or heading line.
        _emit_insertions_at(pline.base_start)
        if pline.heading_level:
            _emit_insertions_at(pline.base_start + pline.heading_level + 1)

        prev_base: int | None = None
        for ch, b_idx in zip(pline.plain_text, pline.plain_to_base, strict=True):
            if prev_base is not None:
                for between in range(prev_base + 1, b_idx + 1):
                    _emit_insertions_at(between)
            else:
                _emit_insertions_at(b_idx)
            if not _is_deleted(b_idx):
                base_to_vis[b_idx] = len(vis_chars)
                vis_chars.append(ch)
            prev_base = b_idx

        _emit_insertions_at(pline.base_end)
        if line_idx < len(projected_lines) - 1 or pline.plain_text:
            vis_chars.append("\n")

    return "".join(vis_chars), base_to_vis


def _occurrence_at_visible_pos(visible_text: str, needle: str, target_pos: int) -> int | None:
    """Compute exact 1-based occurrence matching `doc_text_index.find_text_range`."""
    if not needle or target_pos < 0 or visible_text[target_pos : target_pos + len(needle)] != needle:
        return None
    occ = 0
    search_from = 0
    while True:
        found = visible_text.find(needle, search_from)
        if found == -1 or found > target_pos:
            return None
        occ += 1
        if found == target_pos:
            return occ
        search_from = found + 1


def _find_overlapping_protected_spans(
    base_start: int,
    base_end: int,
    protected_spans: list[ProtectedSpan],
    *,
    is_point_insert: bool = False,
) -> list[ProtectedSpan]:
    """Return every `ProtectedSpan` overlapping `[base_start, base_end)` (or insertion point)."""
    hits: list[ProtectedSpan] = []
    for span in protected_spans:
        s_start = span.base_char_start
        s_end = span.base_char_end
        if s_start == s_end:
            # Zero-width insertion point: overlaps if inside or directly touching the edit/anchor.
            if base_start <= s_start <= base_end:
                hits.append(span)
        elif is_point_insert:
            # Anchor range [base_start, base_end) or insertion point at base_end touches span.
            if base_start < s_end and s_start <= base_end:
                hits.append(span)
        else:
            if base_start < s_end and s_start < base_end:
                hits.append(span)
    return hits


def _format_protected_span_reason(span: ProtectedSpan, context: str) -> str:
    preview = span.text if len(span.text) <= 40 else span.text[:37] + "..."
    return (
        f"{context} overlaps pending {span.kind} suggestion on base line {span.base_line} "
        f"(chars {span.base_char_start}..{span.base_char_end}, text={preview!r})."
    )


def _parse_protected_spans(meta: dict[str, Any]) -> list[ProtectedSpan]:
    raw_spans = meta.get("protected_spans") or []
    if not isinstance(raw_spans, list):
        raise GdocsBridgeError("meta.json field 'protected_spans' must be a list.")
    spans: list[ProtectedSpan] = []
    for item in raw_spans:
        if not isinstance(item, dict):
            raise GdocsBridgeError("Each entry in 'protected_spans' must be a JSON object.")
        spans.append(
            ProtectedSpan(
                kind=str(item.get("kind") or ""),
                text=str(item.get("text") or ""),
                base_line=int(item.get("base_line") or 0),
                base_char_start=int(item.get("base_char_start") or 0),
                base_char_end=int(item.get("base_char_end") or 0),
            )
        )
    return spans


def _plan_paragraph_word_ops(
    b_line: _ProjectedLine,
    e_line: _ProjectedLine,
    *,
    protected_spans: list[ProtectedSpan],
    visible_text: str,
    base_to_vis: dict[int, int],
) -> tuple[list[BridgeOperation], list[str], list[str]]:
    """Diff one paired paragraph at word/span granularity.

    Returns `(ops, blocked_reasons, needs_human_reasons)`.
    """
    ops: list[BridgeOperation] = []
    blocked: list[str] = []
    needs_human: list[str] = []

    if b_line.heading_level != e_line.heading_level:
        needs_human.append(
            f"Line {b_line.line_index + 1} changed heading level "
            f"(H{b_line.heading_level} -> H{e_line.heading_level}); heading style changes require "
            "direct formatting or replace_all."
        )
        return ops, blocked, needs_human

    b_urls = [url for _, url in b_line.links]
    e_urls = [url for _, url in e_line.links]
    if b_urls != e_urls:
        needs_human.append(
            f"Line {b_line.line_index + 1} added, removed, or changed inline link URLs; "
            "use edit-link or replace_all for link URL changes."
        )
        return ops, blocked, needs_human

    if b_line.plain_text == e_line.plain_text:
        return ops, blocked, needs_human

    if not b_line.plain_text:
        needs_human.append(
            f"Line {b_line.line_index + 1} replaced an empty line with text; insert after a "
            "non-empty paragraph instead."
        )
        return ops, blocked, needs_human

    if not e_line.plain_text:
        b_start = b_line.plain_to_base[0]
        b_end = b_line.plain_to_base[-1] + 1
        hits = _find_overlapping_protected_spans(b_start, b_end, protected_spans)
        if hits:
            blocked.extend(_format_protected_span_reason(h, f"Deleting line {b_line.line_index + 1}") for h in hits)
            return ops, blocked, needs_human
        vis_pos = base_to_vis.get(b_start)
        occ = _occurrence_at_visible_pos(visible_text, b_line.plain_text, vis_pos) if vis_pos is not None else None
        if occ is None:
            needs_human.append(
                f"Line {b_line.line_index + 1} could not be mapped to a contiguous visible span in the doc."
            )
            return ops, blocked, needs_human
        ops.append(
            BridgeOperation(
                kind="replace",
                base_char_start=b_start,
                base_char_end=b_end,
                find=b_line.plain_text,
                replace="",
                occurrence=occ,
            )
        )
        return ops, blocked, needs_human

    b_tokens = _TOKEN_RE.findall(b_line.plain_text)
    e_tokens = _TOKEN_RE.findall(e_line.plain_text)

    # Precompute start char index in b_line.plain_text for each token.
    tok_starts: list[int] = []
    pos = 0
    for tok in b_tokens:
        tok_starts.append(pos)
        pos += len(tok)
    tok_starts.append(pos)

    matcher = difflib.SequenceMatcher(a=b_tokens, b=e_tokens, autojunk=False)
    for tag, a1, a2, b1, b2 in matcher.get_opcodes():
        if tag == "equal":
            continue

        if tag == "insert":
            ins_text = "".join(e_tokens[b1:b2])
            # Prefer a clean pure `insert_after` anchored to preceding text on the same line.
            if a1 > 0:
                anchor_tok_start = a1 - 1
                while anchor_tok_start > 0 and not b_tokens[anchor_tok_start].strip():
                    anchor_tok_start -= 1
                # Include a second preceding non-whitespace word if the single anchor token is tiny
                # and doesn't cross a protected span, keeping anchors readable.
                if (
                    len("".join(b_tokens[anchor_tok_start:a1]).strip()) < 4
                    and anchor_tok_start >= 2
                ):
                    cand_start = anchor_tok_start - 1
                    while cand_start > 0 and not b_tokens[cand_start].strip():
                        cand_start -= 1
                    cand_base_start = b_line.plain_to_base[tok_starts[cand_start]]
                    cand_base_end = b_line.plain_to_base[tok_starts[a1] - 1] + 1
                    if not _find_overlapping_protected_spans(
                        cand_base_start, cand_base_end, protected_spans, is_point_insert=True
                    ):
                        anchor_tok_start = cand_start

                anchor_text = "".join(b_tokens[anchor_tok_start:a1])
                if anchor_text.strip():
                    rel_start = tok_starts[anchor_tok_start]
                    rel_end = tok_starts[a1]
                    b_start = b_line.plain_to_base[rel_start]
                    b_end = b_line.plain_to_base[rel_end - 1] + 1
                    # Include any immediately following whitespace token in the overlap check
                    # so inserting into the same inter-word gap as a pending suggestion is blocked.
                    gap_end = b_end
                    if a1 < len(b_tokens) and not b_tokens[a1].strip():
                        gap_end = b_line.plain_to_base[tok_starts[a1 + 1] - 1] + 1
                    hits = _find_overlapping_protected_spans(
                        b_start, gap_end, protected_spans, is_point_insert=True
                    )
                    if hits:
                        blocked.extend(
                            _format_protected_span_reason(
                                h, f"Insertion on line {b_line.line_index + 1} ({ins_text!r})"
                            )
                            for h in hits
                        )
                        continue
                    vis_pos = base_to_vis.get(b_start)
                    occ = (
                        _occurrence_at_visible_pos(visible_text, anchor_text, vis_pos)
                        if vis_pos is not None
                        else None
                    )
                    if occ is None:
                        needs_human.append(
                            f"Insertion on line {b_line.line_index + 1} ({ins_text!r}) could not be "
                            "anchored cleanly in visible doc text."
                        )
                        continue
                    ops.append(
                        BridgeOperation(
                            kind="insert_after",
                            base_char_start=b_end,
                            base_char_end=b_end,
                            after=anchor_text,
                            text=ins_text,
                            occurrence=occ,
                        )
                    )
                    continue

            # Insertion at start of paragraph (a1 == 0): anchor by replacing the first token(s).
            r_end = a1 + 1
            while r_end < len(b_tokens) and not "".join(b_tokens[a1:r_end]).strip():
                r_end += 1
            find_text = "".join(b_tokens[a1:r_end])
            rep_text = ins_text + find_text
            rel_start = tok_starts[a1]
            rel_end = tok_starts[r_end]
            b_start = b_line.plain_to_base[rel_start]
            b_end = b_line.plain_to_base[rel_end - 1] + 1
            hits = _find_overlapping_protected_spans(b_start, b_end, protected_spans)
            if hits:
                blocked.extend(
                    _format_protected_span_reason(
                        h, f"Insertion at start of line {b_line.line_index + 1} ({ins_text!r})"
                    )
                    for h in hits
                )
                continue
            vis_pos = base_to_vis.get(b_start)
            occ = _occurrence_at_visible_pos(visible_text, find_text, vis_pos) if vis_pos is not None else None
            if occ is None:
                needs_human.append(
                    f"Insertion at start of line {b_line.line_index + 1} could not be anchored cleanly."
                )
                continue
            ops.append(
                BridgeOperation(
                    kind="replace",
                    base_char_start=b_start,
                    base_char_end=b_end,
                    find=find_text,
                    replace=rep_text,
                    occurrence=occ,
                )
            )
            continue

        # tag in ("replace", "delete"): expand if find span is whitespace-only.
        f_a1, f_a2 = a1, a2
        rep_text = "".join(e_tokens[b1:b2])
        if not "".join(b_tokens[f_a1:f_a2]).strip():
            if f_a1 > 0:
                f_a1 -= 1
                rep_text = b_tokens[f_a1] + rep_text
            elif f_a2 < len(b_tokens):
                rep_text = rep_text + b_tokens[f_a2]
                f_a2 += 1

        find_text = "".join(b_tokens[f_a1:f_a2])
        rel_start = tok_starts[f_a1]
        rel_end = tok_starts[f_a2]
        b_start = b_line.plain_to_base[rel_start]
        b_end = b_line.plain_to_base[rel_end - 1] + 1

        hits = _find_overlapping_protected_spans(b_start, b_end, protected_spans)
        if hits:
            blocked.extend(
                _format_protected_span_reason(
                    h, f"Edit on line {b_line.line_index + 1} ({find_text!r} -> {rep_text!r})"
                )
                for h in hits
            )
            continue

        vis_pos = base_to_vis.get(b_start)
        occ = _occurrence_at_visible_pos(visible_text, find_text, vis_pos) if vis_pos is not None else None
        if occ is None:
            needs_human.append(
                f"Edit on line {b_line.line_index + 1} ({find_text!r}) could not be mapped to a "
                "contiguous visible span in the doc."
            )
            continue

        ops.append(
            BridgeOperation(
                kind="replace",
                base_char_start=b_start,
                base_char_end=b_end,
                find=find_text,
                replace=rep_text,
                occurrence=occ,
            )
        )

    return ops, blocked, needs_human


def _load_actions_list(actions_path: Path) -> list[dict[str, Any]]:
    raw = json.loads(actions_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict) and isinstance(raw.get("actions"), list):
        items = raw["actions"]
    else:
        raise GdocsBridgeError(
            f"Actions file {actions_path} must be a JSON list or an object with an 'actions' list."
        )
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise GdocsBridgeError(f"Actions file entry #{idx + 1} must be a JSON object.")
    return items


def _plan_sidecar_actions(
    actions: list[dict[str, Any]],
    *,
    base_projected: list[_ProjectedLine],
    protected_spans: list[ProtectedSpan],
    comment_visible_text: str,
    comment_base_to_vis: dict[int, int],
) -> tuple[list[BridgeOperation], list[str], list[str]]:
    """Validate and plan `comment` and `reply` sidecar actions."""
    ops: list[BridgeOperation] = []
    blocked: list[str] = []
    needs_human: list[str] = []

    # Build plain base text (with deletions intact) so we can detect comments quoting deleted spans.
    base_plain_chars: list[str] = []
    base_plain_to_base: list[int] = []
    for line_idx, pline in enumerate(base_projected):
        if pline.is_table:
            if pline.is_table_sep:
                continue
            for ch in pline.plain_text:
                base_plain_chars.append(ch)
                base_plain_to_base.append(pline.base_start)
            base_plain_chars.append("\n")
            base_plain_to_base.append(pline.base_end)
            continue
        for ch, b_idx in zip(pline.plain_text, pline.plain_to_base, strict=True):
            base_plain_chars.append(ch)
            base_plain_to_base.append(b_idx)
        if line_idx < len(base_projected) - 1 or pline.plain_text:
            base_plain_chars.append("\n")
            base_plain_to_base.append(pline.base_end)
    base_plain = "".join(base_plain_chars)

    deletion_spans = [s for s in protected_spans if s.kind == "deletion"]

    for idx, entry in enumerate(actions, start=1):
        action = entry.get("action")
        if action == "reply":
            comment_id = entry.get("comment_id")
            suggestion_id = entry.get("suggestion_id")
            text = entry.get("text")
            resolve = bool(entry.get("resolve", False))
            reopen = bool(entry.get("reopen", False))
            assignee = entry.get("assignee")

            has_c = isinstance(comment_id, str) and bool(comment_id.strip())
            has_s = isinstance(suggestion_id, str) and bool(suggestion_id.strip())
            if has_c == has_s:
                blocked.append(
                    f"Action #{idx} (reply) must set exactly one non-empty 'comment_id' or 'suggestion_id'."
                )
                continue
            if not isinstance(text, str) or not text.strip():
                blocked.append(f"Action #{idx} (reply) missing non-empty 'text'.")
                continue
            if resolve and reopen:
                blocked.append(f"Action #{idx} (reply) cannot set both resolve=True and reopen=True.")
                continue
            ops.append(
                BridgeOperation(
                    kind="reply",
                    comment_id=comment_id.strip() if has_c else None,
                    suggestion_id=suggestion_id.strip() if has_s else None,
                    text=text,
                    resolve=resolve,
                    reopen=reopen,
                    assignee=str(assignee) if isinstance(assignee, str) and assignee.strip() else None,
                )
            )
            continue

        if action == "comment":
            quote = entry.get("quote")
            text = entry.get("text")
            occ_req = entry.get("occurrence", 1)
            assignee = entry.get("assignee")

            if not isinstance(quote, str) or not quote.strip():
                blocked.append(f"Action #{idx} (comment) missing non-empty 'quote'.")
                continue
            if not isinstance(text, str) or not text.strip():
                blocked.append(f"Action #{idx} (comment) missing non-empty 'text'.")
                continue
            if isinstance(occ_req, bool) or not isinstance(occ_req, int) or occ_req < 1:
                blocked.append(f"Action #{idx} (comment) 'occurrence' must be an integer >= 1.")
                continue

            # Locate the requested occurrence in base_plain first to catch quotes overlapping deletions.
            search_from = 0
            found_pos = -1
            for _ in range(occ_req):
                found_pos = base_plain.find(quote, search_from)
                if found_pos == -1:
                    break
                search_from = found_pos + 1

            if found_pos == -1:
                needs_human.append(
                    f"Action #{idx} (comment) quote {quote!r} (occurrence {occ_req}) was not found "
                    "in exported base text."
                )
                continue

            q_base_start = base_plain_to_base[found_pos]
            q_base_end = base_plain_to_base[found_pos + len(quote) - 1] + 1
            del_hits = _find_overlapping_protected_spans(q_base_start, q_base_end, deletion_spans)
            if del_hits:
                blocked.extend(
                    _format_protected_span_reason(
                        h, f"Action #{idx} (comment quote {quote!r})"
                    )
                    + " Google Docs rejects comments anchored inside a suggested deletion."
                    for h in del_hits
                )
                continue

            vis_pos = comment_base_to_vis.get(q_base_start)
            vis_occ = (
                _occurrence_at_visible_pos(comment_visible_text, quote, vis_pos)
                if vis_pos is not None
                else None
            )
            if vis_occ is None:
                needs_human.append(
                    f"Action #{idx} (comment) quote {quote!r} crosses a non-contiguous span "
                    "(e.g. pending suggestion or table boundary) and cannot be anchored safely."
                )
                continue

            ops.append(
                BridgeOperation(
                    kind="comment",
                    base_char_start=q_base_start,
                    base_char_end=q_base_end,
                    quote=quote,
                    text=text,
                    occurrence=vis_occ,
                    assignee=str(assignee) if isinstance(assignee, str) and assignee.strip() else None,
                )
            )
            continue

        blocked.append(f"Action #{idx} has unsupported action type {action!r} (expected 'comment' or 'reply').")

    return ops, blocked, needs_human


def _split_leading_header_block(lines: list[str]) -> tuple[list[str], list[str]] | None:
    """Split a leading header block (through `---` or NN `Index:`/`Related:` + blank gap) from body lines."""
    for idx, line in enumerate(lines[:15]):
        if _HR_LINE_RE.match(line):
            header = lines[:idx]
            body_start = idx + 1
            while body_start < len(lines) and not lines[body_start].strip():
                body_start += 1
            return header, lines[body_start:]

    if lines and _NN_HEADER_LINE_RE.match(lines[0]):
        idx = 0
        while idx < len(lines) and lines[idx].strip():
            idx += 1
        if idx < len(lines):
            header = lines[:idx]
            body_start = idx
            while body_start < len(lines) and not lines[body_start].strip():
                body_start += 1
            return header, lines[body_start:]

    return None


def _extract_replace_all_body(base_md: str, edited_md: str) -> tuple[str | None, str | None]:
    """Strip any header block up through the first rule so `edit-replace-all` doesn't duplicate it."""
    base_lines = base_md.splitlines()
    edited_lines = edited_md.splitlines()
    base_split = _split_leading_header_block(base_lines)
    edited_split = _split_leading_header_block(edited_lines)

    if base_split is not None and edited_split is not None:
        base_header, _ = base_split
        edited_header, edited_body = edited_split
        if edited_header != base_header:
            return (
                None,
                (
                    "Header lines above the first horizontal rule were modified; replace_all preserves "
                    "everything up to and including the first horizontal rule and cannot edit the header."
                ),
            )
        body = "\n".join(edited_body)
        if edited_md.endswith("\n") and body:
            body += "\n"
        return body, None

    if edited_split is not None:
        _, edited_body = edited_split
        body = "\n".join(edited_body)
        if edited_md.endswith("\n") and body:
            body += "\n"
        return body, None

    return edited_md, None


def _detect_moved_paragraphs(
    opcodes: list[tuple[str, int, int, int, int]],
    base_lines: list[str],
    edited_lines: list[str],
) -> list[str]:
    """Detect non-empty paragraphs deleted in one place and inserted verbatim in another."""
    deleted_norm: set[str] = set()
    inserted_norm: set[str] = set()
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "delete":
            for line in base_lines[i1:i2]:
                s = line.strip()
                if s:
                    deleted_norm.add(s)
        elif tag == "insert":
            for line in edited_lines[j1:j2]:
                s = line.strip()
                if s:
                    inserted_norm.add(s)
        elif tag == "replace" and (i2 - i1) != (j2 - j1):
            b_set = {line.strip() for line in base_lines[i1:i2] if line.strip()}
            e_set = {line.strip() for line in edited_lines[j1:j2] if line.strip()}
            deleted_norm.update(b_set - e_set)
            inserted_norm.update(e_set - b_set)
    moved = sorted(deleted_norm & inserted_norm)
    return moved


def plan_bridge_write(
    *,
    meta_path: Path,
    markdown_path: Path | None = None,
    base_path: Path | None = None,
    actions_path: Path | None = None,
    write_mode: WriteMode = "suggest",
) -> BridgeWritePlan:
    """Compute a deterministic write plan from an exported working copy without calling Google Docs."""
    if write_mode not in ("suggest", "edit", "replace_all"):
        raise GdocsBridgeError(f"Unsupported write_mode {write_mode!r}; expected suggest, edit, or replace_all.")

    meta_raw = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(meta_raw, dict):
        raise GdocsBridgeError(f"Metadata file {meta_path} must contain a JSON object.")

    doc_id = meta_raw.get("document_id")
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise GdocsBridgeError(f"Metadata file {meta_path} missing non-empty 'document_id'.")
    revision_id = meta_raw.get("revision_id")
    tab_id = meta_raw.get("tab_id")

    parent_dir = meta_path.parent
    md_file = markdown_path or (
        parent_dir / str(meta_raw["markdown_file"])
        if meta_raw.get("markdown_file")
        else parent_dir / f"{meta_path.name.removesuffix('.meta.json')}.md"
    )
    base_file = base_path or (
        parent_dir / str(meta_raw["base_file"])
        if meta_raw.get("base_file")
        else parent_dir / f"{meta_path.name.removesuffix('.meta.json')}.base.md"
    )

    if actions_path is None:
        default_actions = parent_dir / f"{meta_path.name.removesuffix('.meta.json')}.actions.json"
        if default_actions.exists():
            actions_path = default_actions

    base_md = base_file.read_text(encoding="utf-8")
    edited_md = md_file.read_text(encoding="utf-8")

    expected_sha = meta_raw.get("base_markdown_sha256")
    actual_sha = hashlib.sha256(base_md.encode("utf-8")).hexdigest()
    if isinstance(expected_sha, str) and expected_sha and actual_sha != expected_sha:
        raise GdocsBridgeError(
            f"Base snapshot {base_file.name} SHA-256 mismatch (expected {expected_sha[:12]}..., "
            f"got {actual_sha[:12]}...). Do not edit the .base.md file; edit {md_file.name} instead."
        )

    protected_spans = _parse_protected_spans(meta_raw)
    base_projected = _project_document_lines(base_md)

    comment_visible, comment_base_to_vis = _build_visible_projection(
        base_projected,
        protected_spans,
        include_suggested_insertions=True,
    )

    action_ops: list[BridgeOperation] = []
    blocked_reasons: list[str] = []
    needs_human_reasons: list[str] = []

    actions_data: list[dict[str, Any]] | None = (
        _load_actions_list(actions_path) if actions_path is not None else None
    )

    # Fast path for whole-body working-doc rewrites (e.g. NN Agent State docs).
    if write_mode == "replace_all":
        text_changed = edited_md != base_md
        replace_body: str | None = None
        if text_changed:
            if protected_spans:
                blocked_reasons.extend(
                    _format_protected_span_reason(span, "replace_all would overwrite")
                    for span in protected_spans
                )
            replace_body, header_err = _extract_replace_all_body(base_md, edited_md)
            if header_err:
                needs_human_reasons.append(header_err)
            elif replace_body is not None and any(
                _is_table_line(line) for line in replace_body.splitlines()
            ):
                needs_human_reasons.append(
                    "Markdown table detected in replace_all body; edit-replace-all renders tables "
                    "as literal pipe text."
                )

        if actions_data is not None:
            # Comments after replace_all anchor against the rewritten doc (no pending suggestions remain).
            target_projected = _project_document_lines(edited_md) if text_changed else base_projected
            target_spans = [] if text_changed else protected_spans
            target_visible, target_base_to_vis = _build_visible_projection(
                target_projected,
                target_spans,
                include_suggested_insertions=True,
            )
            action_ops, act_blocked, act_human = _plan_sidecar_actions(
                actions_data,
                base_projected=target_projected,
                protected_spans=target_spans,
                comment_visible_text=target_visible,
                comment_base_to_vis=target_base_to_vis,
            )
            blocked_reasons.extend(act_blocked)
            needs_human_reasons.extend(act_human)

        ops: list[BridgeOperation] = []
        if text_changed and replace_body is not None:
            ops.append(
                BridgeOperation(
                    kind="replace_all",
                    text=replace_body,
                    expected_revision_id=str(revision_id) if revision_id else None,
                )
            )
        # Apply replace_all BEFORE replies/comments so a failed rewrite never leaves stray comments
        # and comments anchor to the newly written text.
        ops.extend(op for op in action_ops if op.kind == "reply")
        ops.extend(op for op in action_ops if op.kind == "comment")

        if blocked_reasons:
            return BridgeWritePlan(
                output_state="blocked",
                document_id=doc_id,
                revision_id=revision_id,
                tab_id=tab_id,
                write_mode=write_mode,
                operations=(),
                reasons=tuple(blocked_reasons),
            )
        if needs_human_reasons:
            return BridgeWritePlan(
                output_state="needs_human",
                document_id=doc_id,
                revision_id=revision_id,
                tab_id=tab_id,
                write_mode=write_mode,
                operations=(),
                reasons=tuple(needs_human_reasons),
            )
        if not ops:
            return BridgeWritePlan(
                output_state="no_changes",
                document_id=doc_id,
                revision_id=revision_id,
                tab_id=tab_id,
                write_mode=write_mode,
                operations=(),
                reasons=(),
            )
        return BridgeWritePlan(
            output_state="ready",
            document_id=doc_id,
            revision_id=revision_id,
            tab_id=tab_id,
            write_mode=write_mode,
            operations=tuple(ops),
            reasons=(),
        )

    if actions_data is not None:
        action_ops, act_blocked, act_human = _plan_sidecar_actions(
            actions_data,
            base_projected=base_projected,
            protected_spans=protected_spans,
            comment_visible_text=comment_visible,
            comment_base_to_vis=comment_base_to_vis,
        )
        blocked_reasons.extend(act_blocked)
        needs_human_reasons.extend(act_human)

    # Incremental `suggest` / `edit` path.
    visible_text, base_to_vis = _build_visible_projection(
        base_projected,
        protected_spans,
        include_suggested_insertions=(write_mode == "suggest"),
    )

    base_lines = base_md.splitlines()
    edited_lines = edited_md.splitlines()
    edited_projected = _project_document_lines(edited_md)

    text_ops: list[BridgeOperation] = []

    if base_lines != edited_lines:
        matcher = difflib.SequenceMatcher(a=base_lines, b=edited_lines, autojunk=False)
        opcodes = matcher.get_opcodes()

        # Check for table modifications first.
        for tag, i1, i2, j1, j2 in opcodes:
            if tag == "equal":
                continue
            if any(_is_table_line(line) for line in base_lines[i1:i2]) or any(
                _is_table_line(line) for line in edited_lines[j1:j2]
            ):
                needs_human_reasons.append(
                    f"Markdown table edit detected near base line {i1 + 1}; table edits cannot be "
                    "mapped deterministically via text diff."
                )

        # Check for moved paragraphs.
        moved = _detect_moved_paragraphs(opcodes, base_lines, edited_lines)
        for moved_para in moved:
            preview = moved_para if len(moved_para) <= 50 else moved_para[:47] + "..."
            needs_human_reasons.append(
                f"Moved paragraph detected ({preview!r}); reordering paragraphs requires manual "
                "review or prompt-assisted mapping."
            )

        if not needs_human_reasons:
            for tag, i1, i2, j1, j2 in opcodes:
                if tag == "equal":
                    continue

                if tag == "replace":
                    if (i2 - i1) != (j2 - j1):
                        needs_human_reasons.append(
                            f"Paragraph split/merge across base lines {i1 + 1}..{i2} "
                            f"(replaced {i2 - i1} lines with {j2 - j1} lines) cannot be mapped "
                            "safely without risking paragraph-style drift."
                        )
                        continue
                    for offset in range(i2 - i1):
                        p_ops, p_blocked, p_human = _plan_paragraph_word_ops(
                            base_projected[i1 + offset],
                            edited_projected[j1 + offset],
                            protected_spans=protected_spans,
                            visible_text=visible_text,
                            base_to_vis=base_to_vis,
                        )
                        text_ops.extend(p_ops)
                        blocked_reasons.extend(p_blocked)
                        needs_human_reasons.extend(p_human)
                    continue

                if tag == "delete":
                    non_empty = [idx for idx in range(i1, i2) if base_projected[idx].plain_text]
                    if not non_empty:
                        needs_human_reasons.append(
                            f"Deleting only blank line(s) at base line {i1 + 1} cannot be anchored "
                            "safely without crossing paragraph boundaries."
                        )
                        continue
                    for b_idx in non_empty:
                        pline = base_projected[b_idx]
                        b_start = pline.plain_to_base[0]
                        b_end = pline.plain_to_base[-1] + 1
                        hits = _find_overlapping_protected_spans(b_start, b_end, protected_spans)
                        if hits:
                            blocked_reasons.extend(
                                _format_protected_span_reason(h, f"Deleting line {b_idx + 1}")
                                for h in hits
                            )
                            continue
                        # Delete through the paragraph newline so no empty paragraph/heading remains,
                        # unless doing so would cross a table or protected final body newline.
                        has_safe_trailing_nl = (
                            b_idx + 1 < len(base_projected)
                            and not base_projected[b_idx + 1].is_table
                        )
                        has_safe_leading_nl = (
                            b_idx == len(base_projected) - 1
                            and b_idx > 0
                            and not base_projected[b_idx - 1].is_table
                            and base_projected[b_idx - 1].heading_level == 0
                            and bool(base_projected[b_idx - 1].plain_text)
                        )
                        if has_safe_trailing_nl:
                            find_str = pline.plain_text + "\n"
                            vis_pos = base_to_vis.get(b_start)
                            span_start, span_end = b_start, b_end + 1
                        elif has_safe_leading_nl:
                            find_str = "\n" + pline.plain_text
                            vis_line_start = base_to_vis.get(b_start)
                            vis_pos = (vis_line_start - 1) if vis_line_start is not None else None
                            span_start, span_end = b_start - 1, b_end
                        else:
                            needs_human_reasons.append(
                                f"Deleting line {b_idx + 1} would cross a protected table or "
                                "document-end boundary or leave an empty paragraph."
                            )
                            continue
                        occ = (
                            _occurrence_at_visible_pos(visible_text, find_str, vis_pos)
                            if vis_pos is not None
                            else None
                        )
                        if occ is None:
                            needs_human_reasons.append(
                                f"Deleted line {b_idx + 1} could not be mapped to a contiguous "
                                "visible span in the doc."
                            )
                            continue
                        text_ops.append(
                            BridgeOperation(
                                kind="replace",
                                base_char_start=span_start,
                                base_char_end=span_end,
                                find=find_str,
                                replace="",
                                occurrence=occ,
                            )
                        )
                    continue

                if tag == "insert":
                    inserted_slice = edited_projected[j1:j2]
                    if any(pl.heading_level > 0 for pl in inserted_slice):
                        needs_human_reasons.append(
                            f"Inserted heading near base line {i1 + 1}; creating formatted headings "
                            "requires replace_all or direct Docs formatting."
                        )
                        continue
                    is_end_append = i1 == len(base_lines)
                    if not is_end_append and any(pl.links for pl in inserted_slice):
                        needs_human_reasons.append(
                            f"Inserted paragraph with inline link near base line {i1 + 1}; "
                            "suggest-insert/edit-insert does not create clickable hyperlinks."
                        )
                        continue
                    inserted_joined = "\n".join(edited_lines[j1:j2])
                    inserted_block = "\n" + inserted_joined
                    if is_end_append:
                        last_non_empty = next(
                            (pl for pl in reversed(base_projected) if pl.plain_text),
                            None,
                        )
                        if last_non_empty is not None and last_non_empty.heading_level > 0:
                            needs_human_reasons.append(
                                f"Appending paragraph after trailing heading on base line "
                                f"{last_non_empty.line_index + 1} would inherit heading style in "
                                "Google Docs; use replace_all or add a normal paragraph first."
                            )
                            continue
                        text_ops.append(
                            BridgeOperation(
                                kind="append",
                                base_char_start=len(base_md),
                                base_char_end=len(base_md),
                                text=inserted_block,
                            )
                        )
                        continue

                    if i1 == 0 or not base_projected[i1 - 1].plain_text or base_projected[i1 - 1].is_table:
                        needs_human_reasons.append(
                            f"Inserting lines before base line {i1 + 1} has no non-empty paragraph "
                            "anchor immediately above it."
                        )
                        continue

                    anchor_line = base_projected[i1 - 1]
                    # Inserting immediately after a heading via insert_after inherits the heading's
                    # paragraph style in Google Docs. Prepend inside the following NORMAL_TEXT
                    # paragraph instead so the new paragraph gets NORMAL_TEXT style.
                    if anchor_line.heading_level > 0:
                        next_line = base_projected[i1]
                        if next_line.heading_level > 0 or next_line.is_table or not next_line.plain_text:
                            needs_human_reasons.append(
                                f"Inserting paragraph immediately after heading on base line {i1} "
                                "without a following normal paragraph would inherit heading style "
                                "in Google Docs."
                            )
                            continue
                        next_tokens = _TOKEN_RE.findall(next_line.plain_text)
                        r_end = 1
                        while r_end < len(next_tokens) and not "".join(next_tokens[:r_end]).strip():
                            r_end += 1
                        first_chunk = "".join(next_tokens[:r_end])
                        n_start = next_line.plain_to_base[0]
                        n_end = next_line.plain_to_base[len(first_chunk) - 1] + 1
                        hits = _find_overlapping_protected_spans(n_start, n_end, protected_spans)
                        if hits:
                            blocked_reasons.extend(
                                _format_protected_span_reason(
                                    h, f"Inserting paragraph before base line {i1 + 1}"
                                )
                                for h in hits
                            )
                            continue
                        vis_pos = base_to_vis.get(n_start)
                        occ = (
                            _occurrence_at_visible_pos(visible_text, first_chunk, vis_pos)
                            if vis_pos is not None
                            else None
                        )
                        if occ is None:
                            needs_human_reasons.append(
                                f"Following paragraph on base line {i1 + 1} could not be anchored "
                                "cleanly in visible doc text."
                            )
                            continue
                        text_ops.append(
                            BridgeOperation(
                                kind="replace",
                                base_char_start=n_start,
                                base_char_end=n_end,
                                find=first_chunk,
                                replace=inserted_joined + "\n" + first_chunk,
                                occurrence=occ,
                            )
                        )
                        continue

                    a_start = anchor_line.plain_to_base[0]
                    a_end = anchor_line.plain_to_base[-1] + 1
                    hits = _find_overlapping_protected_spans(
                        a_start, a_end, protected_spans, is_point_insert=True
                    )
                    if hits:
                        blocked_reasons.extend(
                            _format_protected_span_reason(
                                h, f"Inserting paragraph after base line {i1}"
                            )
                            for h in hits
                        )
                        continue
                    vis_pos = base_to_vis.get(a_start)
                    occ = (
                        _occurrence_at_visible_pos(visible_text, anchor_line.plain_text, vis_pos)
                        if vis_pos is not None
                        else None
                    )
                    if occ is None:
                        needs_human_reasons.append(
                            f"Anchor paragraph on base line {i1} could not be mapped to a "
                            "contiguous visible span in the doc."
                        )
                        continue
                    text_ops.append(
                        BridgeOperation(
                            kind="insert_after",
                            base_char_start=a_end,
                            base_char_end=a_end,
                            after=anchor_line.plain_text,
                            text=inserted_block,
                            occurrence=occ,
                        )
                    )

    if blocked_reasons:
        return BridgeWritePlan(
            output_state="blocked",
            document_id=doc_id,
            revision_id=revision_id,
            tab_id=tab_id,
            write_mode=write_mode,
            operations=(),
            reasons=tuple(blocked_reasons),
        )

    if needs_human_reasons:
        return BridgeWritePlan(
            output_state="needs_human",
            document_id=doc_id,
            revision_id=revision_id,
            tab_id=tab_id,
            write_mode=write_mode,
            operations=(),
            reasons=tuple(needs_human_reasons),
        )

    # Order: replies first, then comments (while doc text matches base), then text edits
    # strictly in reverse document offset order (bottom-to-top, right-to-left).
    reply_ops = [op for op in action_ops if op.kind == "reply"]
    comment_ops = [op for op in action_ops if op.kind == "comment"]
    ordered_text_ops = sorted(
        text_ops,
        key=lambda op: (op.base_char_start if op.base_char_start is not None else -1, op.base_char_end or -1),
        reverse=True,
    )
    all_ops = tuple(reply_ops + comment_ops + ordered_text_ops)

    if not all_ops:
        return BridgeWritePlan(
            output_state="no_changes",
            document_id=doc_id,
            revision_id=revision_id,
            tab_id=tab_id,
            write_mode=write_mode,
            operations=(),
            reasons=(),
        )

    return BridgeWritePlan(
        output_state="ready",
        document_id=doc_id,
        revision_id=revision_id,
        tab_id=tab_id,
        write_mode=write_mode,
        operations=all_ops,
        reasons=(),
    )


def resolve_nn_gdocs_bin(explicit: str | None = None) -> str:
    """Resolve the `nn-gdocs` CLI binary without hardcoding machine-specific paths."""
    default_venv_bin = Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    exe = (
        explicit
        or os.environ.get("NN_GDOCS_BIN")
        or (str(default_venv_bin) if default_venv_bin.exists() else None)
        or shutil.which("nn-gdocs")
    )
    if not exe:
        raise GdocsBridgeError("Could not find nn-gdocs executable; pass --nn-gdocs-bin or set NN_GDOCS_BIN.")
    return exe


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        timeout=_SUBPROCESS_TIMEOUT_S,
    )


def _build_nn_gdocs_argv(
    op: BridgeOperation,
    *,
    exe: str,
    document_id: str,
    write_mode: WriteMode,
    account: str | None,
    tab_id: str | None,
) -> list[str]:
    cmd: list[str] = [exe]
    if account:
        cmd.extend(["--account", account])

    if op.kind == "replace":
        sub = "suggest-replace" if write_mode == "suggest" else "edit-replace"
        cmd.extend(
            [
                sub,
                document_id,
                "--find",
                op.find or "",
                "--replace",
                op.replace or "",
                "--occurrence",
                str(op.occurrence),
            ]
        )
        if tab_id:
            cmd.extend(["--tab", tab_id])
        return cmd

    if op.kind == "insert_after":
        sub = "suggest-insert" if write_mode == "suggest" else "edit-insert"
        cmd.extend(
            [
                sub,
                document_id,
                "--after",
                op.after or "",
                "--text",
                op.text or "",
                "--occurrence",
                str(op.occurrence),
            ]
        )
        if tab_id:
            cmd.extend(["--tab", tab_id])
        return cmd

    if op.kind == "append":
        cmd.extend(["edit-append", document_id, "--text", op.text or ""])
        if write_mode == "suggest":
            cmd.append("--suggest")
        if tab_id:
            cmd.extend(["--tab", tab_id])
        return cmd

    if op.kind == "replace_all":
        cmd.extend(["edit-replace-all", document_id])
        if op.text is not None:
            cmd.extend(["--text", op.text])
        else:
            cmd.extend(["--from-md", op.markdown_path or ""])
        if op.expected_revision_id:
            cmd.extend(["--expected-revision-id", op.expected_revision_id])
        if tab_id:
            cmd.extend(["--tab", tab_id])
        return cmd

    if op.kind == "comment":
        cmd.extend(
            [
                "comment",
                document_id,
                "--quote",
                op.quote or "",
                "--text",
                op.text or "",
                "--occurrence",
                str(op.occurrence),
            ]
        )
        if op.assignee:
            cmd.extend(["--assignee", op.assignee])
        if tab_id:
            cmd.extend(["--tab", tab_id])
        return cmd

    if op.kind == "reply":
        cmd.extend(["reply", document_id])
        if op.comment_id:
            cmd.extend(["--comment-id", op.comment_id])
        elif op.suggestion_id:
            cmd.extend(["--suggestion-id", op.suggestion_id])
        cmd.extend(["--text", op.text or ""])
        if op.resolve:
            cmd.append("--resolve")
        if op.reopen:
            cmd.append("--reopen")
        if op.assignee:
            cmd.extend(["--assignee", op.assignee])
        return cmd

    raise GdocsBridgeError(f"Unsupported operation kind: {op.kind!r}")


def apply_bridge_write(
    *,
    meta_path: Path,
    markdown_path: Path | None = None,
    base_path: Path | None = None,
    actions_path: Path | None = None,
    write_mode: WriteMode = "suggest",
    account: str | None = None,
    nn_gdocs_bin: str | None = None,
    dry_run: bool = False,
    skip_revision_check: bool = False,
    runner: CommandRunner | None = None,
) -> BridgeWriteResult:
    """Plan and apply Content Bridge changes back to Google Docs via `nn-gdocs` CLI."""
    plan = plan_bridge_write(
        meta_path=meta_path,
        markdown_path=markdown_path,
        base_path=base_path,
        actions_path=actions_path,
        write_mode=write_mode,
    )
    serialized_ops = tuple(op.to_dict() for op in plan.operations)

    if plan.output_state != "ready":
        return BridgeWriteResult(
            output_state=plan.output_state,
            document_id=plan.document_id,
            revision_id=plan.revision_id,
            write_mode=plan.write_mode,
            planned_operations=len(plan.operations),
            applied_operations=0,
            operations=serialized_ops,
            reasons=plan.reasons,
        )

    if dry_run:
        return BridgeWriteResult(
            output_state="dry_run",
            document_id=plan.document_id,
            revision_id=plan.revision_id,
            write_mode=plan.write_mode,
            planned_operations=len(plan.operations),
            applied_operations=0,
            operations=serialized_ops,
            reasons=(),
        )

    if not skip_revision_check and (not plan.revision_id or not str(plan.revision_id).strip()):
        return BridgeWriteResult(
            output_state="blocked",
            document_id=plan.document_id,
            revision_id=plan.revision_id,
            write_mode=plan.write_mode,
            planned_operations=len(plan.operations),
            applied_operations=0,
            operations=serialized_ops,
            reasons=(
                (
                    "Metadata missing non-empty 'revision_id'; refusing to write without a base "
                    "revision guard (re-export the doc or pass --skip-revision-check explicitly)."
                ),
            ),
        )

    exe = resolve_nn_gdocs_bin(nn_gdocs_bin)
    exec_fn = runner or _default_runner
    live_rev: str | None = None
    expected_rev: str | None = str(plan.revision_id) if plan.revision_id else None

    def _read_live_revision() -> tuple[str | None, BridgeWriteResult | None]:
        read_cmd = [exe]
        if account:
            read_cmd.extend(["--account", account])
        read_cmd.extend(["read", plan.document_id])
        if plan.tab_id:
            read_cmd.extend(["--tab", plan.tab_id])
        try:
            read_proc = exec_fn(read_cmd)
        except subprocess.TimeoutExpired:
            return None, BridgeWriteResult(
                output_state="error",
                document_id=plan.document_id,
                revision_id=plan.revision_id,
                live_revision_id=live_rev,
                write_mode=plan.write_mode,
                planned_operations=len(plan.operations),
                applied_operations=applied,
                operations=serialized_ops,
                reasons=(f"nn-gdocs read timed out after {_SUBPROCESS_TIMEOUT_S}s during revision check.",),
            )
        if read_proc.returncode != 0:
            err = (read_proc.stderr or read_proc.stdout or f"exit {read_proc.returncode}").strip()[:400]
            return None, BridgeWriteResult(
                output_state="error",
                document_id=plan.document_id,
                revision_id=plan.revision_id,
                live_revision_id=live_rev,
                write_mode=plan.write_mode,
                planned_operations=len(plan.operations),
                applied_operations=applied,
                operations=serialized_ops,
                reasons=(f"nn-gdocs read failed during revision check: {err}",),
            )
        try:
            live_payload = json.loads(read_proc.stdout)
        except json.JSONDecodeError as exc:
            return None, BridgeWriteResult(
                output_state="error",
                document_id=plan.document_id,
                revision_id=plan.revision_id,
                live_revision_id=live_rev,
                write_mode=plan.write_mode,
                planned_operations=len(plan.operations),
                applied_operations=applied,
                operations=serialized_ops,
                reasons=(f"nn-gdocs read returned invalid JSON during revision check: {exc}",),
            )
        rev = live_payload.get("revision_id") if isinstance(live_payload, dict) else None
        return (str(rev) if rev is not None else None), None

    applied = 0
    for idx, op in enumerate(plan.operations, start=1):
        # Check live revision before every non-replace_all op so mid-write human edits
        # cannot silently shift occurrence numbers onto the wrong text.
        if not skip_revision_check and op.kind != "replace_all" and expected_rev is not None:
            current_rev, read_err = _read_live_revision()
            if read_err is not None:
                return read_err
            live_rev = current_rev
            if current_rev != expected_rev:
                context = (
                    "Document changed since export"
                    if applied == 0
                    else f"Mid-write revision drift detected before operation {idx}/{len(plan.operations)}"
                )
                return BridgeWriteResult(
                    output_state="needs_human",
                    document_id=plan.document_id,
                    revision_id=plan.revision_id,
                    live_revision_id=current_rev,
                    write_mode=plan.write_mode,
                    planned_operations=len(plan.operations),
                    applied_operations=applied,
                    operations=serialized_ops,
                    reasons=(
                        (
                            f"{context} (expected revision {expected_rev!r}, live revision "
                            f"{current_rev!r}). Re-export and merge your remaining changes."
                        ),
                    ),
                )

        cmd = _build_nn_gdocs_argv(
            op,
            exe=exe,
            document_id=plan.document_id,
            write_mode=plan.write_mode,
            account=account,
            tab_id=plan.tab_id,
        )
        try:
            proc = exec_fn(cmd)
        except subprocess.TimeoutExpired:
            return BridgeWriteResult(
                output_state="error",
                document_id=plan.document_id,
                revision_id=plan.revision_id,
                live_revision_id=live_rev,
                write_mode=plan.write_mode,
                planned_operations=len(plan.operations),
                applied_operations=applied,
                operations=serialized_ops,
                reasons=(
                    (
                        f"Operation {idx}/{len(plan.operations)} ({op.kind}) timed out after "
                        f"{_SUBPROCESS_TIMEOUT_S}s."
                    ),
                ),
            )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:400]
            state: ApplyState = "needs_human" if (op.kind == "replace_all" and "Revision mismatch" in err) else "error"
            return BridgeWriteResult(
                output_state=state,
                document_id=plan.document_id,
                revision_id=plan.revision_id,
                live_revision_id=live_rev,
                write_mode=plan.write_mode,
                planned_operations=len(plan.operations),
                applied_operations=applied,
                operations=serialized_ops,
                reasons=(f"Operation {idx}/{len(plan.operations)} ({op.kind}) failed: {err}",),
            )
        applied += 1
        # Advance expected_rev from WriteResult JSON so the next op detects mid-write drift.
        try:
            op_payload = json.loads(proc.stdout) if proc.stdout.strip() else None
        except json.JSONDecodeError:
            op_payload = None
        if isinstance(op_payload, dict) and isinstance(op_payload.get("revision_id"), str) and op_payload["revision_id"]:
            expected_rev = op_payload["revision_id"]
            live_rev = expected_rev

    return BridgeWriteResult(
        output_state="applied",
        document_id=plan.document_id,
        revision_id=plan.revision_id,
        live_revision_id=live_rev,
        write_mode=plan.write_mode,
        planned_operations=len(plan.operations),
        applied_operations=applied,
        operations=serialized_ops,
        reasons=(),
    )


def run_gdocs_bridge_write_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn.gdocs_bridge.gdocs_bridge_write",
        description=(
            "Diff an exported Google Doc working copy against its base snapshot and apply "
            "word-level edits, comments, and replies via nn-gdocs."
        ),
    )
    parser.add_argument("--meta", type=Path, required=True, help="Path to `<slug>.meta.json`.")
    parser.add_argument("--md", type=Path, help="Optional override path to edited `<slug>.md`.")
    parser.add_argument("--base", type=Path, help="Optional override path to immutable `<slug>.base.md`.")
    parser.add_argument(
        "--actions",
        type=Path,
        help="Optional path to `<slug>.actions.json` (auto-discovered beside meta.json if present).",
    )
    parser.add_argument(
        "--write-mode",
        choices=("suggest", "edit", "replace_all"),
        default="suggest",
        help="How to apply text edits: suggest (default), edit, or replace_all (whole-body working doc).",
    )
    parser.add_argument("--account", help="Agent account name for nn-gdocs CLI (e.g. agy, claude, codex).")
    parser.add_argument("--nn-gdocs-bin", help="Explicit path to nn-gdocs binary.")
    parser.add_argument("--dry-run", action="store_true", help="Plan and print operations without calling nn-gdocs.")
    parser.add_argument(
        "--skip-revision-check",
        action="store_true",
        help="Skip the pre-flight live revision check (for suggest/edit modes).",
    )
    args = parser.parse_args(argv)

    try:
        result = apply_bridge_write(
            meta_path=args.meta,
            markdown_path=args.md,
            base_path=args.base,
            actions_path=args.actions,
            write_mode=args.write_mode,
            account=args.account,
            nn_gdocs_bin=args.nn_gdocs_bin,
            dry_run=args.dry_run,
            skip_revision_check=args.skip_revision_check,
        )
    except (OSError, json.JSONDecodeError, GdocsBridgeError) as exc:
        print(f"gdocs_bridge_write: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(asdict(result), indent=2))
    if result.output_state in ("applied", "dry_run", "no_changes"):
        return 0
    if result.output_state in ("blocked", "needs_human"):
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(run_gdocs_bridge_write_cli())
