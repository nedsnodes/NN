"""What the parts of citation_check share. Not a tool: run citation_check instead."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.pinfo.docs_system.citation_check.quote_match import show_visible_text

WORDS_AROUND_QUOTE = 100
MAX_SPOTS = 10
READ_TIMEOUT_S = 120

Runner = Callable[..., subprocess.CompletedProcess]
Spot = dict[str, Any]


class CitationCheckError(Exception):
    """The tool can't tell whether the source contains the quote."""


@dataclass
class Findings:
    """What a search of one source found."""

    count: int = 0
    spots: list[Spot] = field(default_factory=list)  # the first MAX_SPOTS, or a few more
    unread: list[str] = field(default_factory=list)  # each part of the source that couldn't be read, and why
    if_accepted: list[Spot] = field(default_factory=list)  # suggestions that would bring the quote in
    is_session: bool = False


def cut_words(text: str) -> str:
    """The first WORDS_AROUND_QUOTE words, with their line breaks, and what is left of a word that the quote ends in."""
    return re.match(rf"\S*(?:\s+\S+){{0,{WORDS_AROUND_QUOTE}}}", text)[0]


def describe_spot(text: str, start: int, end: int) -> Spot:
    return {"words": text[start:end], "before": cut_words(text[:start][::-1])[::-1], "after": cut_words(text[end:])}


def refuse_empty_quote(quote: str, *, is_prose: bool) -> None:
    if not show_visible_text(quote, is_prose=is_prose).text:
        raise CitationCheckError("the quote is empty; give the source's exact words")


def run_reader(command: list[str], run: Runner, **options: Any) -> subprocess.CompletedProcess:
    try:
        return run(command, capture_output=True, timeout=READ_TIMEOUT_S, **options)
    except subprocess.TimeoutExpired as error:
        raise CitationCheckError(f"{Path(command[0]).name} took longer than {READ_TIMEOUT_S} seconds") from error


if __name__ == "__main__":
    print("citation_check__common is not a tool; run uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check instead", file=sys.stderr)
    sys.exit(2)
