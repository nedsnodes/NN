"""Where on a page a sentence stands, and whether the page has been corrected there since."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
MARK_AT_START = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+)")
NOT_COMPARED = re.compile(r"[\s\\*`\[\]]")


@dataclass(frozen=True)
class PagePlace:
    """The whole sentences that hold a quoted one, and the sentence on each side."""

    place: list[str]
    before: str | None
    after: str | None
    count: int  # how often the page has these sentences


def find_place(page_text: str, sentence: str) -> PagePlace | None:
    """The first place, compared by letters and digits only."""
    wanted = "".join(_letters(text) for text in _list_sentences(sentence))
    if not wanted:
        return None
    sentences = _list_sentences(page_text)
    texts = [_letters(text) for text in sentences]
    start = "".join(texts).find(wanted)
    if start == -1:
        return None
    end, position, held = start + len(wanted), 0, []
    for number, text in enumerate(texts):
        if position < end and position + len(text) > start:
            held.append(number)
        position += len(text)
    first, last = held[0], held[-1]
    keys = [_key(text) for text in sentences]
    count = len(_list_starts(keys, keys[first : last + 1]))
    return PagePlace(sentences[first : last + 1], sentences[first - 1] if first else None, sentences[last + 1] if last + 1 < len(sentences) else None, count)


def is_corrected(page_text: str | None, place: PagePlace) -> bool:
    """Whether the page or the sentences are gone, or something was put in directly before or after them."""
    sentences = [_key(text) for text in _list_sentences(page_text or "")]
    held = [_key(text) for text in place.place]
    starts = _list_starts(sentences, held)
    if place.count > 1:  # which of them was meant isn't known
        return len(starts) < place.count

    def is_beside(neighbor: str | None, number: int) -> bool:
        is_on_page = 0 <= number < len(sentences)
        if neighbor is None:  # the page began or ended there
            return not is_on_page
        if _key(neighbor) not in sentences:  # a neighbor that was changed or taken out says nothing about the sentence
            return True
        return is_on_page and sentences[number] == _key(neighbor)

    return not any(is_beside(place.before, start - 1) and is_beside(place.after, start + len(held)) for start in starts)


def _list_starts(sentences: list[str], held: list[str]) -> list[int]:
    return [start for start in range(len(sentences) - len(held) + 1) if sentences[start : start + len(held)] == held]


def _list_sentences(text: str) -> list[str]:
    """Without the mark of a heading or list item at the start of a line."""
    lines = (MARK_AT_START.sub("", line).strip() for line in text.splitlines())
    return [sentence for line in lines if line for sentence in SENTENCE_END.split(line)]


def _letters(text: str) -> str:
    return "".join(character for character in text.casefold() if character.isalnum())


def _key(sentence: str) -> str:
    return NOT_COMPARED.sub("", sentence)


if __name__ == "__main__":
    sys.stderr.write("page_place is not a command: run uv run --project ~/NN python -m nn.pinfo.pull_request_pages_find\n")
    sys.exit(2)
