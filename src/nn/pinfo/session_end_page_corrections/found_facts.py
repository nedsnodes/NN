"""What a session found out that no page says: which answers are usable, and where else the same may stand."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from nn.pinfo.session_end_page_corrections.corrections__common import refuse_direct_run

MAX_FACTS = 2  # for each session
MAX_LINE_LENGTH = 400
PAGES_FOLDER = Path("NN-pages")  # in the home folder


def is_usable_fact(fact: Any) -> bool:
    if not isinstance(fact, dict) or not all(_is_filled_text(fact.get(name)) for name in ("fact", "page", "evidence")):
        return False
    words = fact.get("search_words")
    return isinstance(words, list) and all(isinstance(word, str) for word in words) and any(word.strip() for word in words)


def _is_filled_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def build_fact_id(fact: dict[str, Any]) -> str:
    """The same for the same page and fact, also from another session."""
    return hashlib.sha256(json.dumps(["fact", fact.get("page"), fact.get("fact")]).encode()).hexdigest()[:16]


def list_page_lines(home: Path, left_out: str) -> list[str]:
    """Each line of the pages in ~/NN-pages but one, after its page's title."""
    files = sorted((home / PAGES_FOLDER).glob("*.md"))
    return [f"{file.stem}: {line}" for file in files if file.stem != left_out for line in file.read_text(encoding="utf-8").splitlines()]


def find_lines_with_words(lines: Iterable[str], words: list[str], limit: int) -> str:
    """The lines that hold any of the words, those with the most of them first, or "(none)"."""
    wanted = {word.strip().lower() for word in words if word.strip()}
    counted = [(sum(word in line.lower() for word in wanted), line) for line in lines]
    found = sorted((pair for pair in counted if pair[0]), key=lambda pair: -pair[0])
    return "\n".join(f"- {' '.join(line.split())[:MAX_LINE_LENGTH]}" for _, line in found[:limit]) or "(none)"


if __name__ == "__main__":
    refuse_direct_run()
