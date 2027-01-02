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
SHOWN_BEFORE_THE_WORD = 100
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


def list_page_lines(home: Path, left_out: str) -> list[tuple[str, str]]:
    """Each line of the pages in ~/NN-pages but one: its page's title, with a colon, and its text."""
    files = sorted((home / PAGES_FOLDER).glob("*.md"))
    return [(f"{file.stem}: ", line) for file in files if file.stem != left_out for line in remove_copy_notice(file.read_text(encoding="utf-8")).splitlines()]


def find_excerpts(lines: Iterable[tuple[str, str]], words: list[str], limit: int) -> str:
    """An excerpt of each line whose text holds any of the words, those with the most of them first, or "(none)". Each line is its label and its text."""
    patterns = [build_word_pattern(word) for word in {word.strip().lower() for word in words if word.strip()}]
    found = []
    for label, text in lines:
        places = [[match.span() for match in pattern.finditer(text)] for pattern in patterns]
        if count := sum(map(bool, places)):
            found.append((count, label + cut_excerpt(text, places)))
    found.sort(key=lambda pair: -pair[0])
    return "\n".join(f"- {excerpt}" for _, excerpt in found[:limit]) or "(none)"


def build_word_pattern(word: str) -> re.Pattern[str]:
    """Finds a word where a word begins, and a short one only as a whole: gh is no part of right, and CI none of circle."""
    begin = r"(?<![^\W_])" if word[0].isalnum() else ""
    end = r"(?![^\W_])" if len(word) <= SHORT_WORD_LENGTH and word[-1].isalnum() else ""
    return re.compile(begin + re.escape(word) + end, re.IGNORECASE)


def cut_excerpt(text: str, places: list[list[tuple[int, int]]]) -> str:
    """The part of a text that holds the most of the words: a line of a page is a whole paragraph. places has, word by word, where each hit begins and ends."""
    if len(text) <= EXCERPT_LENGTH:
        return text

    def list_ends(first: int) -> list[int]:
        """For each word that fits in an excerpt from first on, where its first hit there ends."""
        fitting = [[end for begin, end in of_word if begin >= first and end <= first + EXCERPT_LENGTH] for of_word in places]
        return [min(ends) for ends in fitting if ends]

    first = max(sorted(begin for of_word in places for begin, _ in of_word), key=lambda first: len(list_ends(first)))
    last = max(list_ends(first), default=first + EXCERPT_LENGTH)
    start = max(0, first - SHOWN_BEFORE_THE_WORD, last - EXCERPT_LENGTH)
    return ("[...] " if start else "") + text[start : start + EXCERPT_LENGTH]


if __name__ == "__main__":
    refuse_direct_run()
