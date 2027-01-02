"""Count how many words have changed between two texts. nn_gdocs can't import nn, so it has a link to this file."""

from __future__ import annotations


def count_words_changed(old: str, new: str, *, limit: int) -> int:
    """Count the words added, removed or replaced, up to limit + 1, which means "more than limit".

    Replacing 5 words with 5 others counts as 5, and line breaks count for nothing. This is the word edit distance: for each
    count of changes it keeps, per diagonal (words into old minus words into new), how far into old that many can reach.
    Its cost grows with the limit rather than with the square of the doc's length.
    """
    a, b = old.split(), new.split()

    def slide(i: int, diagonal: int) -> int:
        while i < len(a) and i - diagonal < len(b) and a[i] == b[i - diagonal]:
            i += 1
        return i

    reach = {0: slide(0, 0)}
    for changes in range(limit + 1):
        if reach.get(len(a) - len(b)) == len(a):
            return changes
        further: dict[int, int] = {}
        for diagonal in range(-changes - 1, changes + 2):
            starts = [reach[d] + step for d, step in ((diagonal, 1), (diagonal - 1, 1), (diagonal + 1, 0)) if d in reach]
            i = min(max(starts, default=-1), len(a), len(b) + diagonal)
            if i >= max(0, diagonal):
                further[diagonal] = slide(i, diagonal)
        reach = further
    return limit + 1
