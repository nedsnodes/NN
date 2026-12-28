"""Tell the font and look of text in a Google doc: the font of code, and the green of a glossary term."""

from __future__ import annotations

import sys
from typing import Any

from nn_gdocs.doc_body_elements__common import TextRange, _iter_paragraph_elements


def styles_not_to_take(body: list[dict[str, Any]], old: TextRange, index: int) -> list[str]:
    """Which of bold and italic new text for ``old`` would take over at ``index``, although not all words of ``old`` have it.

    See ``styles_taken_at``.
    """
    words = _word_styles(body, old)
    return [name for name in styles_taken_at(body, index) if not all(style.get(name) for style in words)]


def has_code_font(body: list[dict[str, Any]], old: TextRange) -> bool:
    """Whether ``old`` has words, all of them in a monospaced font."""
    words = _word_styles(body, old)
    return bool(words) and all(_is_monospace_font((style.get("weightedFontFamily") or {}).get("fontFamily")) for style in words)


def has_words_in_code_font(body: list[dict[str, Any]], old: TextRange) -> bool:
    """Whether some words of ``old`` have a monospaced font."""
    return any(_is_monospace_font((style.get("weightedFontFamily") or {}).get("fontFamily")) for style in _word_styles(body, old))


def code_look_at(body: list[dict[str, Any]], index: int) -> dict[str, Any]:
    """The monospaced font, and the color, of the character at ``index``. Empty if its font isn't monospaced. The color of a link is the link's own."""
    runs = (element for paragraph in _iter_paragraph_elements(body) for element in paragraph["paragraph"].get("elements") or [])
    run: dict[str, Any] = next((r for r in runs if r.get("startIndex", 0) <= index < r.get("endIndex", 0)), {})
    style = (run.get("textRun") or {}).get("textStyle") or {}
    is_code = _is_monospace_font((style.get("weightedFontFamily") or {}).get("fontFamily"))
    fields = ("weightedFontFamily",) if style.get("link") else ("foregroundColor", "weightedFontFamily")
    return {field: style[field] for field in fields if field in style} if is_code else {}


def _word_styles(body: list[dict[str, Any]], old: TextRange) -> list[dict[str, Any]]:
    """The text style of each run of ``old`` that isn't only whitespace or pending deletion."""
    words: list[dict[str, Any]] = []
    for paragraph in _iter_paragraph_elements(body):
        for element in paragraph["paragraph"].get("elements") or []:
            run, start = element.get("textRun"), element.get("startIndex", 0)
            if not run:
                continue
            style = run.get("textStyle") or {}
            units = str(run.get("content") or "").encode("utf-16-le")
            inside = units[2 * max(old.start_index - start, 0) : 2 * max(old.end_index - start, 0)].decode("utf-16-le", "replace")
            if inside.strip() and not run.get("suggestedDeletionIds"):
                words.append(style)
    return words


def styles_taken_at(body: list[dict[str, Any]], index: int) -> list[str]:
    """Which of bold and italic new text at ``index`` takes on: those of the character before it, or at the start of a paragraph of the one after it."""
    for paragraph in _iter_paragraph_elements(body):
        first = paragraph.get("startIndex", 0)
        if not first <= index < paragraph.get("endIndex", 0):
            continue
        beside = index - 1 if index > first else index
        for element in paragraph["paragraph"].get("elements") or []:
            if element.get("textRun") and element.get("startIndex", 0) <= beside < element.get("endIndex", 0):
                return [name for name in ("bold", "italic") if (element["textRun"].get("textStyle") or {}).get(name)]
    return []


_MONOSPACE_FONTS = frozenset(
    {
        "anonymous pro",
        "consolas",
        "courier",
        "courier new",
        "cousine",
        "droid sans mono",
        "fira code",
        "fira mono",
        "ibm plex mono",
        "inconsolata",
        "jetbrains mono",
        "menlo",
        "monaco",
        "overpass mono",
        "pt mono",
        "roboto mono",
        "sf mono",
        "share tech mono",
        "source code pro",
        "space mono",
        "ubuntu mono",
    }
)
# The style that Drive gives Markdown's backticks, so it doesn't tell a glossary term from code: only the text does.
GREEN_TERM_STYLE: dict[str, Any] = {
    "foregroundColor": {"color": {"rgbColor": {"red": 0.09411765, "green": 0.5019608, "blue": 0.21960784}}},
    "weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400},
}


def is_green_term_style(text_style: dict[str, Any]) -> bool:
    """Whether a run has the font and color of a green glossary term; its weight, which bold text changes, doesn't count."""
    rgb = ((text_style.get("foregroundColor") or {}).get("color") or {}).get("rgbColor") or {}
    green = GREEN_TERM_STYLE["foregroundColor"]["color"]["rgbColor"]
    font = (text_style.get("weightedFontFamily") or {}).get("fontFamily")
    return font == "Roboto Mono" and all(abs(rgb.get(part, 0) - value) < 0.002 for part, value in green.items())


def _is_monospace_font(font_family: str | None) -> bool:
    if not font_family:
        return False
    low = font_family.strip().lower()
    return low in _MONOSPACE_FONTS or "mono" in low or "courier" in low or "consolas" in low


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
