"""Pick the pairs of glossary entries that are worth a model's look: names that are alike, or meanings that share rare words."""

from __future__ import annotations

import math
import re
import sys
from collections import Counter
from collections.abc import Collection, Sequence
from difflib import SequenceMatcher
from itertools import combinations

from nn.pinfo.glossaries.glossary_conflict_check.glossary_entries import GlossaryEntry

NEIGHBOURS = 8  # each entry is compared with at least this many others
SAME_NAME_SCORE = 10.0
SHARED_NAME_WORD_WEIGHT = 0.5
ALIKE_SPELLING = 0.85  # the ratio of difflib from which two names count as spelled alike
_WORD_RE = re.compile(r"[a-z]+")
_ENDINGS = ("ations", "ation", "ings", "ing", "ies", "ied", "es", "ed", "s", "e", "y")
_COMMON_WORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "for",
        "from",
        "with",
        "without",
        "into",
        "and",
        "or",
        "but",
        "not",
        "no",
        "nor",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "which",
        "who",
        "whom",
        "what",
        "when",
        "where",
        "how",
        "why",
        "as",
        "if",
        "than",
        "then",
        "so",
        "such",
        "one",
        "two",
        "any",
        "each",
        "every",
        "all",
        "some",
        "more",
        "most",
        "only",
        "also",
        "can",
        "may",
        "must",
        "has",
        "have",
        "had",
        "do",
        "does",
        "did",
        "there",
        "their",
        "them",
        "they",
        "he",
        "she",
        "nn",
        "see",
        "used",
        "use",
    ]
)


def pick_pairs(entries: Sequence[GlossaryEntry], only: Collection[int] | None = None) -> list[tuple[GlossaryEntry, GlossaryEntry]]:
    """The pairs, those that look most alike first. only: the numbers of the entries whose pairs are wanted; None for all."""
    scores = _score_pairs(entries)
    chosen = {pair for pair, score in scores.items() if score >= SAME_NAME_SCORE}
    for entry in entries:
        near = sorted((pair for pair in scores if entry.number in pair), key=lambda pair: (-scores[pair], pair))
        chosen.update(pair for pair in near[:NEIGHBOURS] if scores[pair] > 0)
    by_number = {entry.number: entry for entry in entries}
    wanted = [pair for pair in chosen if only is None or not {*pair}.isdisjoint(only)]
    return [(by_number[a], by_number[b]) for a, b in sorted(wanted, key=lambda pair: (-scores[pair], pair))]


def _score_pairs(entries: Sequence[GlossaryEntry]) -> dict[tuple[int, int], float]:
    texts = {entry.number: _count_words(" ".join([*entry.names, entry.meaning])) for entry in entries}
    names = {entry.number: set(_count_words(" ".join(entry.names))) for entry in entries}
    text_weights, name_weights = _weigh_words(texts.values()), _weigh_words(names.values())
    vectors = {number: _normalize({word: (1 + math.log(count)) * text_weights[word] for word, count in words.items()}) for number, words in texts.items()}
    name_vectors = {number: _normalize({word: name_weights[word] for word in words}) for number, words in names.items()}
    return {
        (a.number, b.number): _multiply(vectors[a.number], vectors[b.number])
        + SHARED_NAME_WORD_WEIGHT * _multiply(name_vectors[a.number], name_vectors[b.number])
        + _compare_names(a, b)
        for a, b in combinations(entries, 2)
    }


def _compare_names(a: GlossaryEntry, b: GlossaryEntry) -> float:
    pairs = [(_strip_marks(x), _strip_marks(y)) for x in a.names for y in b.names]
    if any(x == y for x, y in pairs):
        return SAME_NAME_SCORE
    return float(any(SequenceMatcher(None, x, y).ratio() >= ALIKE_SPELLING for x, y in pairs))


def _strip_marks(name: str) -> str:
    """The name without what naming__AA lets differ between forms of one term: #, $, __, NN_, capitals and spaces."""
    bare = name.lower().replace("-", "_").replace(" ", "_").lstrip("#$_")
    return bare.removeprefix("nn_")


def _count_words(text: str) -> Counter[str]:
    return Counter(_stem(word) for word in _WORD_RE.findall(text.lower()) if len(word) > 1 and word not in _COMMON_WORDS)


def _stem(word: str) -> str:
    """The word without its ending, so that reads and reading count as one."""
    return next((word.removesuffix(ending) for ending in _ENDINGS if word.endswith(ending) and len(word) - len(ending) >= 3), word)


def _weigh_words(texts: Collection[Collection[str]]) -> dict[str, float]:
    """The rarer a word is among the texts, the more it weighs."""
    counts = Counter(word for words in texts for word in set(words))
    return {word: math.log((1 + len(texts)) / count) for word, count in counts.items()}


def _normalize(vector: dict[str, float]) -> dict[str, float]:
    length = math.sqrt(sum(weight * weight for weight in vector.values()))
    return {word: weight / length for word, weight in vector.items()} if length else {}


def _multiply(a: dict[str, float], b: dict[str, float]) -> float:
    return sum(weight * b[word] for word, weight in a.items() if word in b)


if __name__ == "__main__":
    print("glossary_conflict_check: run it as: uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_conflict_check", file=sys.stderr)
    sys.exit(2)
