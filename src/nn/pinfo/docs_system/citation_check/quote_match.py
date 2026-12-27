"""Find a quote in a text: the same whole words and punctuation in the same order, however the source marks them up.

Not a tool: run citation_check instead. documentation_expert uses this module too.
"""

from __future__ import annotations

import re
import sys
from functools import lru_cache
from typing import NamedTuple

_LINK_TEXT = r"(?:\\.|[^\[\]\\]|\[[^\[\]]{0,300}\]){1,500}?"
_ADDRESS = r"(?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"\n]*\")?"
# What a reader of the page doesn't see: a link's brackets and address, and Markdown's marks. nn-gdocs read shows a link to an NN doc as [[TITLE]].
_LINK_RE = re.compile(rf"(?<!\\)\[(?P<text>{_LINK_TEXT})\]\({_ADDRESS}\)|\[\[(?! )(?P<title>[^\[\]\n]+)(?<! )\]\]")
_PROSE_TOKEN_RE = re.compile(r"(?P<space>\s+)|(?P<mark>[*`\\]+)|[^\s*`\\]+")
_CODE_TOKEN_RE = re.compile(r"(?P<space>\s+)|\S+")
# "İ" is the one character whose lower case is two characters, which would shift every position after it.
_SAME_IN_PROSE = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "İ": "i"})


def show_links_as_text(source: str) -> str:
    """The text with each [text](address) as its text alone. [[TITLE]] stays."""
    return _LINK_RE.sub(lambda link: link["text"] or link[0], source)


class VisibleText(NamedTuple):
    """The text as it is compared, and where each of its characters stands in the source."""

    text: str
    positions: list[int]


@lru_cache(maxsize=16)
def show_visible_text(source: str, *, is_prose: bool) -> VisibleText:
    """Each run of whitespace becomes one space. In prose, the marks go, a link becomes its text, and case and curly quotes are evened out."""
    parts: list[str] = []
    positions: list[int] = []

    def add(start: int, end: int) -> None:
        for token in (_PROSE_TOKEN_RE if is_prose else _CODE_TOKEN_RE).finditer(source, start, end):
            if token["space"]:
                if parts and parts[-1] != " ":
                    parts.append(" ")
                    positions.append(token.start())
            elif not is_prose:
                parts.append(token[0])
                positions.extend(range(*token.span()))
            elif not token["mark"]:
                parts.append(token[0].translate(_SAME_IN_PROSE).lower())
                positions.extend(range(*token.span()))

    done = 0
    for link in _LINK_RE.finditer(source) if is_prose else ():
        add(done, link.start())
        add(*link.span("text" if link["text"] is not None else "title"))
        done = link.end()
    add(done, len(source))
    if parts and parts[-1] == " ":
        parts.pop()
        positions.pop()
    return VisibleText("".join(parts), positions)


def find_quote(quote: str, source: str, *, is_prose: bool) -> list[tuple[int, int]]:
    """Where source contains the quote, as (start, end) positions in source. A quote without anything to compare is nowhere."""
    wanted = show_visible_text(quote, is_prose=is_prose).text
    if not wanted:
        return []
    visible = show_visible_text(source, is_prose=is_prose)
    # 5, 50 and .50 aren't whole words in 5.50, nor in prose 5 and 000 in 5,000, and "you can" isn't in "you can't".
    separator = "[.,]" if is_prose else r"\."
    start = (r"(?<!\w)" if re.match(r"\w", wanted) else "") + (rf"(?<!\d{separator})" if re.match(r"\d", wanted) else "")
    start += r"(?<!\d)" if re.match(rf"{separator}\d", wanted) else ""
    end = (r"(?!\w)" if re.search(r"\w$", wanted) else "") + (rf"(?!{separator}?\d)" if re.search(rf"\d{separator}?$", wanted) else "")
    if is_prose and wanted[-1].isalpha():
        end += r"(?!'t\b)"
    return [(visible.positions[m.start()], visible.positions[m.end() - 1] + 1) for m in re.finditer(f"{start}{re.escape(wanted)}{end}", visible.text)]


if __name__ == "__main__":
    print("quote_match is not a tool; run uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check instead", file=sys.stderr)
    sys.exit(2)
