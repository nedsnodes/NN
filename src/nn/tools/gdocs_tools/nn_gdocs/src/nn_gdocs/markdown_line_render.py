"""Render one line's runs of text as Markdown, with their looks and with escapes."""

from __future__ import annotations

import re
import sys
import unicodedata

_MD_ESCAPE_RE = re.compile(r"([\\`*_[\]<>~|])")
_HTML_ENTITY_RE = re.compile(r"&(?=[A-Za-z][A-Za-z0-9]{1,31};|#\d{1,7};|#[xX][0-9A-Fa-f]{1,6};)")
_LINE_START_PUNCT_RE = re.compile(r"^([ \t]*)([#\-+])(?=\s|#|-|$)")
_LINE_START_ORDERED_RE = re.compile(r"^([ \t]*)(\d+)([.)])(?=\s|$)")


def _escape_markdown_text(text: str) -> str:
    escaped = _MD_ESCAPE_RE.sub(r"\\\1", text)
    return _HTML_ENTITY_RE.sub(r"\\&", escaped)


def _is_md_punct(ch: str) -> bool:
    return bool(ch) and unicodedata.category(ch)[0] in ("P", "S")


def _escape_line_start(line: str) -> str:
    line = _LINE_START_PUNCT_RE.sub(r"\1\\\2", line)
    return _LINE_START_ORDERED_RE.sub(r"\1\2\\\3", line)


def _format_code_span(text: str, *, in_table: bool) -> str:
    code = text.replace("|", r"\|") if in_table else text
    max_ticks = max((len(m.group(0)) for m in re.finditer(r"`+", code)), default=0)
    fence = "`" * (max_ticks + 1)
    needs_pad = code.startswith("`") or code.endswith("`") or (len(code) >= 2 and code.startswith(" ") and code.endswith(" ") and code.strip())
    if needs_pad:
        return f"{fence} {code} {fence}"
    return f"{fence}{code}{fence}"


def encode_markdown_url(url: str) -> str:
    return url.replace(" ", "%20").replace("|", "%7C").replace("(", "%28").replace(")", "%29").replace("<", "%3C").replace(">", "%3E")


def _format_inline_code_run(text: str, *, in_table: bool) -> str:
    lead_len = len(text) - len(text.lstrip(" \t\n"))
    trail_len = len(text) - len(text.rstrip(" \t\n"))
    core = text[lead_len : len(text) - trail_len if trail_len else len(text)]
    if not core:
        return text
    lead = text[:lead_len]
    trail = text[len(text) - trail_len :] if trail_len else ""
    return f"{lead}{_format_code_span(core, in_table=in_table)}{trail}"


def _wrap_emphasis(
    inner: str,
    *,
    is_bold: bool,
    is_italic: bool,
    use_html: bool,
) -> str:
    if use_html:
        if is_bold and is_italic:
            return f"<strong><em>{inner}</em></strong>"
        if is_bold:
            return f"<strong>{inner}</strong>"
        return f"<em>{inner}</em>"
    if is_bold and is_italic:
        return f"***{inner}***"
    if is_bold:
        return f"**{inner}**"
    return f"*{inner}*"


def _split_runs_on_soft_breaks(
    runs: list[tuple[str, bool, bool, bool]],
) -> list[list[tuple[str, bool, bool, bool]]]:
    lines: list[list[tuple[str, bool, bool, bool]]] = [[]]
    for txt, is_code, is_bold, is_italic in runs:
        if not txt:
            continue
        pieces = txt.split("\x0b")
        for idx, piece in enumerate(pieces):
            if idx > 0:
                lines.append([])
            if piece:
                lines[-1].append((piece, is_code, is_bold, is_italic))
    return lines


def _render_styled_line_runs(
    line_runs: list[tuple[str, bool, bool, bool]],
    *,
    in_table: bool,
) -> str:
    # Group consecutive runs by outer emphasis (is_bold, is_italic) so code spans inside
    # bold/italic stay under a single outer **...** / *...* wrapper (no split ** or ****).
    emph_groups: list[tuple[bool, bool, list[tuple[str, bool, bool, bool]]]] = []
    for run in line_runs:
        _, _, is_bold, is_italic = run
        if emph_groups and emph_groups[-1][0] == is_bold and emph_groups[-1][1] == is_italic:
            emph_groups[-1][2].append(run)
        else:
            emph_groups.append((is_bold, is_italic, [run]))

    # Pre-split whitespace for emphasized groups so adjacency checks know exact outer chars.
    prepared: list[tuple[bool, bool, str, list[tuple[str, bool, bool, bool]], str]] = []
    for is_bold, is_italic, sub_runs in emph_groups:
        if not is_bold and not is_italic:
            prepared.append((False, False, "", sub_runs, ""))
        else:
            lead, core_runs, trail = _split_runs_whitespace(sub_runs)
            if not core_runs:
                prepared.append((False, False, "", [(f"{lead}{trail}", False, False, False)], ""))
            else:
                prepared.append((is_bold, is_italic, lead, core_runs, trail))

    out: list[str] = []
    count = len(prepared)
    for idx, (is_bold, is_italic, lead, core_runs, trail) in enumerate(prepared):
        merged_code = _merge_styled_runs(core_runs)
        inner = "".join(_format_inline_code_run(txt, in_table=in_table) if is_code else _escape_markdown_text(txt) for txt, is_code, _, _ in merged_code)
        if not is_bold and not is_italic:
            out.append(inner)
            continue

        prev_emph = idx > 0 and (prepared[idx - 1][0] or prepared[idx - 1][1]) and not prepared[idx - 1][4]
        next_emph = idx + 1 < count and (prepared[idx + 1][0] or prepared[idx + 1][1]) and not prepared[idx + 1][2]
        prev_char = (
            lead[-1]
            if lead
            else (
                prepared[idx - 1][4][-1] if idx > 0 and prepared[idx - 1][4] else (prepared[idx - 1][3][-1][0][-1] if idx > 0 and prepared[idx - 1][3] else "")
            )
        )
        next_char = (
            trail[0]
            if trail
            else (
                prepared[idx + 1][2][0]
                if idx + 1 < count and prepared[idx + 1][2]
                else (prepared[idx + 1][3][0][0][0] if idx + 1 < count and prepared[idx + 1][3] else "")
            )
        )

        first_raw = core_runs[0][0][0]
        last_raw = core_runs[-1][0][-1]
        # CommonMark cannot open/close * emphasis when punctuation inside meets an alphanumeric char outside,
        # or when two emphasized spans abut directly with zero separating characters.
        left_blocks = bool(prev_char) and not prev_char.isspace() and not _is_md_punct(prev_char) and _is_md_punct(first_raw)
        right_blocks = bool(next_char) and not next_char.isspace() and not _is_md_punct(next_char) and _is_md_punct(last_raw)
        abuts_emph = (not lead and prev_emph) or (not trail and next_emph)
        wrapped = _wrap_emphasis(inner, is_bold=is_bold, is_italic=is_italic, use_html=left_blocks or right_blocks or abuts_emph)
        out.append(f"{lead}{wrapped}{trail}")
    return "".join(out)


def _render_styled_runs(
    runs: list[tuple[str, bool, bool, bool]],
    *,
    line_break: str,
    in_table: bool,
) -> list[str]:
    lines = _split_runs_on_soft_breaks(runs)
    rendered_lines = [_render_styled_line_runs(line_runs, in_table=in_table) for line_runs in lines]
    return [line_break.join(rendered_lines)]


def _merge_styled_runs(runs: list[tuple[str, bool, bool, bool]]) -> list[tuple[str, bool, bool, bool]]:
    merged: list[tuple[str, bool, bool, bool]] = []
    for txt, is_code, is_bold, is_italic in runs:
        if not txt:
            continue
        if merged and merged[-1][1:] == (is_code, is_bold, is_italic):
            merged[-1] = (merged[-1][0] + txt, is_code, is_bold, is_italic)
        else:
            merged.append((txt, is_code, is_bold, is_italic))
    return merged


def _split_runs_whitespace(
    runs: list[tuple[str, bool, bool, bool]],
) -> tuple[str, list[tuple[str, bool, bool, bool]], str]:
    """Pull leading and trailing whitespace outside a sequence of styled runs."""
    if not runs:
        return "", [], ""
    lead_parts: list[str] = []
    trimmed = list(runs)
    while trimmed:
        txt, is_code, is_bold, is_italic = trimmed[0]
        stripped = txt.lstrip(" \t\n")
        if stripped:
            lead_parts.append(txt[: len(txt) - len(stripped)])
            trimmed[0] = (stripped, is_code, is_bold, is_italic)
            break
        lead_parts.append(txt)
        trimmed.pop(0)
    trail_parts: list[str] = []
    while trimmed:
        txt, is_code, is_bold, is_italic = trimmed[-1]
        stripped = txt.rstrip(" \t\n")
        if stripped:
            trail_parts.append(txt[len(stripped) :])
            trimmed[-1] = (stripped, is_code, is_bold, is_italic)
            break
        trail_parts.append(txt)
        trimmed.pop()
    trail_parts.reverse()
    return "".join(lead_parts), trimmed, "".join(trail_parts)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
