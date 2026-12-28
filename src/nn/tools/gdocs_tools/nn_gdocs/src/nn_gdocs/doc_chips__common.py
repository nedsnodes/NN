"""Show a smart chip, such as a date, a person or a file, in text."""

from __future__ import annotations

import sys
from typing import Any

# Each kind of smart chip whose words Google gives: its key in a paragraph's element, the key of its properties, and those that hold words, best first.
CHIP_WORDS = {
    "richLink": ("richLinkProperties", ("title", "uri")),
    "person": ("personProperties", ("name", "email")),
    "dateElement": ("dateElementProperties", ("displayText",)),
    "dropdown": ("dropdownProperties", ("displayValue",)),
}


def _chip(element: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The smart chip in this element of a paragraph, and the words that it shows; both empty if there is none."""
    for kind, (properties, names) in CHIP_WORDS.items():
        if chip := element.get(kind):
            shown = chip.get(properties) or {}
            return chip, next((str(shown[name]) for name in names if shown.get(name)), "")
    return {}, ""


_CHIP_MARK = "<chip: "


def chip_mark(element: dict[str, Any]) -> str:
    """The smart chip in this element of a paragraph as read shows it, or "" if there is none, or Google gives no words for it."""
    words = " ".join(_chip(element)[1].split())
    return f"{_CHIP_MARK}{words}>" if words else ""


def chips_as_text(node: Any, *, as_marks: bool = False) -> Any:
    """This part of a doc with each smart chip replaced by a run of its words, linked if it is a link chip; or, as_marks, by what read shows for it."""
    if isinstance(node, list):
        return [chips_as_text(item, as_marks=as_marks) for item in node]
    if not isinstance(node, dict):
        return node
    chip, words = _chip(node)
    if not words:
        return {key: chips_as_text(value, as_marks=as_marks) for key, value in node.items()}
    uri = None if as_marks else (chip.get("richLinkProperties") or {}).get("uri")
    words = chip_mark(node) if as_marks else words
    run = {"content": words, "textStyle": {"link": {"url": uri}} if uri else {}}
    run |= {key: chip[key] for key in ("suggestedInsertionIds", "suggestedDeletionIds") if key in chip}
    return {"startIndex": node.get("startIndex", 0), "endIndex": node.get("endIndex", 0), "textRun": run}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
