"""What a session found out that no page says: which answers are usable, and where else the same may stand."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from nn.pinfo.docs_system.pages_folder_update.page_text import remove_copy_notice
from nn.pinfo.session_end_page_corrections.corrections__common import refuse_direct_run

MAX_FACTS = 2  # for each session
EXCERPT_LENGTH = 400
SHOWN_BEFORE_THE_WORD = 150
SHORT_WORD_LENGTH = 3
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
    return [f"{file.stem}: {line}" for file in files if file.stem != left_out for line in remove_copy_notice(file.read_text(encoding="utf-8")).splitlines()]


def find_lines_with_words(lines: Iterable[str], words: list[str], limit: int) -> str:
    """An excerpt of each line that holds any of the words, those with the most of them first, or "(none)"."""
    patterns = [build_word_pattern(word) for word in {word.strip().lower() for word in words if word.strip()}]
    found = []
    for line in lines:
        places = [match.start() for pattern in patterns if (match := pattern.search(line))]
        if places:
            found.append((len(places), cut_excerpt(line, min(places))))
    found.sort(key=lambda pair: -pair[0])
    return "\n".join(f"- {excerpt}" for _, excerpt in found[:limit]) or "(none)"


def build_word_pattern(word: str) -> re.Pattern[str]:
    """Finds a word where a word begins, and a short one only as a whole: gh is no part of right, and CI none of circle."""
    begin = r"(?<![^\W_])" if word[0].isalnum() else ""
    end = r"(?![^\W_])" if len(word) <= SHORT_WORD_LENGTH and word[-1].isalnum() else ""
    return re.compile(begin + re.escape(word) + end, re.IGNORECASE)


def cut_excerpt(line: str, place: int) -> str:
    """The part of a line around a place in it: a line of a page is a whole paragraph."""
    if len(line) <= EXCERPT_LENGTH:
        return line
    title, separator, _ = line.partition(": ")
    start = place - SHOWN_BEFORE_THE_WORD
    if start <= len(title + separator):
        return line[:EXCERPT_LENGTH]
    return f"{title}{separator}[...] {line[start : start + EXCERPT_LENGTH]}"


if __name__ == "__main__":
    refuse_direct_run()
