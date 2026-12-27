"""Find old names in a text and say what each becomes.

All names are looked for in one pass over the original text, the longest first, so nothing that was just replaced is
matched again, and prose_info_manager isn't taken for prose_info. A hit is sure if code alone can tell the new text.
Everything else is unsure and waits for a decision: another spelling, the old name inside a longer one, and words in
a sentence, whose grammar may change with them.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass

WORD = "word"  # words in a sentence, such as "prose info"
NAME = "name"  # a name in one piece, such as prose_info: a folder, a doc, a module, a term, an agent
AGENT = "agent"  # matched like a name; a named agent, whose places on the machine change too
GITHUB_APP = "github_app"  # matched like a name; only the user can rename it on GitHub
KINDS = (WORD, NAME, AGENT, GITHUB_APP)

OTHER_SPELLING = "other_spelling"
IN_LONGER_NAME = "in_longer_name"
IN_SENTENCE = "in_sentence"

_JOINT = r"(?:\\?_|-)?"  # exported Markdown writes prose\_info
_WORDS_JOINT = r"(?:\\?_|[ -])?"  # only words may stand apart: in_pia isn't meant by "in PIA"
_NAME_CHARS = re.compile(r"[A-Za-z0-9_]")


@dataclass(frozen=True)
class Rename:
    old: str
    new: str
    kind: str


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    text: str  # as it stands
    new: str  # what it becomes, or for an unsure hit the proposal
    unsure: str | None  # why code alone can't decide, or None
    longer_name: str  # the whole name it stands in
    is_agent: bool = False  # exactly a named agent's old name


def _words(name: str) -> tuple[str, ...]:
    return tuple(word.lower() for word in re.split(r"[_ -]+", name))


class NameMatcher:
    def __init__(self, renames: Sequence[Rename]) -> None:
        self._by_words: dict[tuple[str, ...], list[Rename]] = {}
        for rename in renames:
            self._by_words.setdefault(_words(rename.old), []).append(rename)
        keys = sorted(self._by_words, key=lambda words: -len("_".join(words)))
        # "__" before a subtype is two joints, so each joint may come twice.
        patterns = [self._pattern_of(key) for key in keys]
        self._keys = keys
        self._pattern = re.compile("|".join(f"({pattern})" for pattern in patterns), re.IGNORECASE)

    def _pattern_of(self, words: tuple[str, ...]) -> str:
        joint = _WORDS_JOINT if any(rename.kind == WORD for rename in self._by_words[words]) else _JOINT
        return (joint * 2).join(re.escape(word) for word in words)

    def hits(self, text: str, *, is_code: bool = False) -> list[Hit]:
        """is_code: a whole quoted string such as "PIA" is a name there, and words in a sentence stand only in comments."""
        found = []
        for match in self._pattern.finditer(text):
            assert match.lastindex is not None
            hit = self._hit(text, match, self._by_words[self._keys[match.lastindex - 1]], is_code)
            if hit:
                found.append(hit)
        return found

    def _hit(self, text: str, match: re.Match[str], renames: list[Rename], is_code: bool) -> Hit | None:
        start, end = match.span()
        plain = match[0].replace("\\", "")
        before, after = _name_part_before(text, start), _name_part_after(text, end)
        longer = f"{before}{match[0]}{after}".replace("\\", "")
        names = [rename for rename in renames if rename.kind != WORD]
        words = [rename for rename in renames if rename.kind == WORD]
        inside = (before and not before.endswith("__")) or (after and not after.replace("\\", "").startswith("__"))
        exact = [rename for rename in renames if rename.old == plain]
        if inside and _is_part_of_a_word(plain, before, after, bool(exact)):
            return None
        if inside or not exact:
            new = _in_style_of(match[0], names or words, before, after)
            is_agent = any(rename.kind == AGENT for rename in exact)
            return Hit(start, end, match[0], new, IN_LONGER_NAME if inside else OTHER_SPELLING, longer, is_agent)
        as_name = [rename for rename in exact if rename.kind != WORD]
        if as_name and (len(exact) == 1 or _stands_as_a_name(text, start, end, bool(before or after), is_code)):
            new = as_name[0].new
            return Hit(start, end, match[0], new.replace("_", r"\_") if _escapes_underscores(text, start, end) else new, None, longer)
        return Hit(start, end, match[0], next(rename.new for rename in exact if rename.kind == WORD), IN_SENTENCE, longer)


def _is_part_of_a_word(plain: str, before: str, after: str, is_exact: bool) -> bool:
    """Whether the letters only happen to occur in another word or an ID, as pia does in Olympia; OLD_PIA_x is a longer name."""
    if (before[-1:].isalnum() or after[:1].isalnum()) and not is_exact and len(_words(plain)) == 1 and not re.search(r"[a-z][A-Z]", plain):
        return True
    letter_before = before[-1:].isalnum() and not (plain[0].isupper() and before[-1].islower())
    letter_after = after[:1].isalnum() and not (after[0].isupper() and plain[-1].islower())
    return letter_before or letter_after


def _name_part_before(text: str, start: int) -> str:
    at = start
    while at > 0 and (_NAME_CHARS.match(text[at - 1]) or (text[at - 1] == "\\" and text[at] == "_")):
        at -= 1
    return text[at:start]


def _name_part_after(text: str, end: int) -> str:
    at = end
    while at < len(text) and (_NAME_CHARS.match(text[at]) or text[at : at + 2] == r"\_"):
        at += 1
    return text[end:at]


def _stands_as_a_name(text: str, start: int, end: int, has_subtype: bool, is_code: bool) -> bool:
    """Whether these letters are a name (a folder, a module, an ID) and not a word in a sentence."""
    before, after = text[start - 1 : start], text[end : end + 1]
    if has_subtype or before in ("/", "\\") or after == "/":
        return True
    if re.match(r"\.[A-Za-z_]", text[end : end + 2]) or re.search(r"[A-Za-z0-9_]\.$", text[max(0, start - 2) : start]):
        return True
    return is_code and before in ('"', "'") and before == after


def _escapes_underscores(text: str, start: int, end: int) -> bool:
    """Whether this is prose of exported Markdown, which writes \\_ for _; inside backticks or a link's address it doesn't."""
    line = text[text.rfind("\n", 0, start) + 1 : start]
    piece_start = max(line.rfind(" "), line.rfind("(")) + 1
    piece = line[piece_start:] + text[start : end + 80].split("\n")[0].split(" ")[0].split(")")[0]
    return r"\_" in piece


def _in_style_of(old: str, renames: list[Rename], before: str, after: str) -> str:
    """The new name, spelled like this old one: PIA_PATH gives PINFO_SYSTEM, prose-info gives a hyphen."""
    new_words = re.split(r"[_ ]+", renames[0].new.lower())
    plain = old.replace("\\", "")
    neighbours = f"{before}{after}"
    if plain.isupper() and (not neighbours or neighbours.isupper()):
        return "_".join(new_words).upper()
    if plain[0].isupper() and not plain.isupper():
        return (" " if " " in plain else "").join(word.capitalize() for word in new_words)
    joint = next((char for char in plain if char in "- "), "_")
    return joint.join(new_words)


def with_new_names(text: str, hits: Sequence[Hit]) -> str:
    """The text with each of these hits replaced."""
    parts = []
    at = 0
    for hit in hits:
        parts += [text[at : hit.start], hit.new]
        at = hit.end
    return "".join([*parts, text[at:]])


if __name__ == "__main__":
    sys.stderr.write("Run the tool instead: uv run python -m nn.tools.meta_tools.rename_or_move_everywhere --help\n")
    sys.exit(2)
