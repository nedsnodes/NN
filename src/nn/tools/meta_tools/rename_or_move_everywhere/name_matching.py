"""Find old names in a text and say what each becomes.

All names are looked for in one pass over the original text, the longest first, so nothing that was just replaced is
matched again, and red_car_manager isn't taken for red_car. A hit is sure if code alone can tell the new text.
Everything else is unsure and waits for a decision: another spelling, the old name inside a longer one, and words in
a sentence, whose grammar may change with them.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass

WORD = "word"  # words in a sentence, such as "red car"
NAME = "name"  # a name in one piece, such as red_car: a folder, a doc, a module, a term, an agent
AGENT = "agent"  # matched like a name; a named agent, whose places on the machine change too
GITHUB_APP = "github_app"  # matched like a name; only the user can rename it on GitHub
KINDS = (WORD, NAME, AGENT, GITHUB_APP)

OTHER_SPELLING = "other_spelling"
IN_LONGER_NAME = "in_longer_name"
IN_SENTENCE = "in_sentence"

_JOINT = r"(?:\\?_|-)?"  # exported Markdown writes red\_car
_WORDS_JOINT = r"(?:\\?_|[ \xa0-])?"  # only words may stand apart: in_abc isn't meant by "in ABC"
_HYPHENED_BEFORE = re.compile(r"(?:\w[\w-]*)?\Z", re.ASCII)
_HYPHENED_AFTER = re.compile(r"(?:[\w-]*\w)?", re.ASCII)
_ID_MIN_CHARS = 24  # letters of both kinds and digits in one piece, such as the ID of a Google Doc
_ESCAPE_LETTERS = "abfnrtvABdDsSwWZ"  # of strings and regular expressions, such as \n and \b
_GOES_ON = re.compile(r"[A-Za-z0-9]|\\?_(?!\\?_)")  # two underscores start a subtype
_NAME_CHARS = re.compile(r"[A-Za-z0-9_]")
_PATH = re.compile(r"(?:[\w./~@+%-]|\\_)+")  # exported Markdown writes red\_car; any other backslash starts an escape, such as \n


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


@dataclass(frozen=True)
class CheckoutFiles:
    """The paths of a checkout, and those of them that keep their old names, so that they must stay as they are in every text."""

    paths: frozenset[str] = frozenset()  # of the files that Git tracks, and of their folders
    kept: frozenset[str] = frozenset()

    def kept_path_spans(self, path: str, text: str) -> list[tuple[int, int]]:
        """Where the text of the file at this path names a kept file or folder, without the folders in front of the checkout."""
        spans = []
        for match in _PATH.finditer(text) if self.kept else ():
            start, end = match.start(), match.start() + len(match[0].rstrip("./"))
            # In code, the n of "\n" stands right before a path that starts a line.
            starts = (start, start + 1) if text[start - 1 : start] == "\\" else (start,)
            spans += next(([(at, end)] for first in starts if (at := self._start_of_kept(path, text[first:end], first)) is not None), [])
        return spans

    def _start_of_kept(self, path: str, piece: str, start: int) -> int | None:
        """Where the kept path in this piece begins, seen from the file it stands in, or from the top of the checkout, as in main/old/red_car.txt."""
        named = piece.replace("\\_", "_")
        if "/" not in named and "." not in named:  # a word, not a path
            return None
        seen_from_file = os.path.normpath(os.path.join(os.path.dirname(path), named))
        if seen_from_file in self.paths:
            return start if seen_from_file in self.kept else None
        parts = piece.split("/")
        for at in range(len(parts)):
            if (rest := "/".join(parts[at:]).replace("\\_", "_")) in self.paths:
                return start + sum(len(part) + 1 for part in parts[:at]) if rest in self.kept else None
        return None


def _escaped(name: str) -> str:
    """The name as prose of exported Markdown writes it."""
    return name.replace("_", r"\_")


def _words(name: str) -> tuple[str, ...]:
    return tuple(word.lower() for word in re.split(r"[_ \xa0-]+", name))


class NameMatcher:
    def __init__(self, renames: Sequence[Rename], files: CheckoutFiles = CheckoutFiles()) -> None:
        self.files = files
        self._by_words: dict[tuple[str, ...], list[Rename]] = {}
        for rename in renames:
            self._by_words.setdefault(_words(rename.old), []).append(rename)
        self._exact = {rename.old: [other for other in renames if other.old == rename.old] for rename in renames}
        self.agents = {rename.old: rename.new for rename in renames if rename.kind == AGENT}
        keys = sorted(self._by_words, key=lambda words: -len("".join(words)))  # red_car also finds redcar, so redcars must come first
        # "__" before a subtype is two joints, so each joint may come twice.
        patterns = [self._pattern_of(key) for key in keys]
        self._keys = keys
        self._pattern = re.compile("|".join(f"({pattern})" for pattern in patterns), re.IGNORECASE)

    def _pattern_of(self, words: tuple[str, ...]) -> str:
        joint = _WORDS_JOINT if any(rename.kind == WORD for rename in self._by_words[words]) else _JOINT
        return (joint * 2).join(re.escape(word) for word in words)

    def spellings(self, name: str) -> list[str]:
        """The name with each joint that its pattern allows, in small letters; "__" before a subtype may stay beside another joint."""
        parts = [_words(part) for part in name.split("__")]
        joints = ("_", "-", "", " ") if any(rename.kind == WORD for rename in self._by_words[_words(name)]) else ("_", "-", "")
        return list(dict.fromkeys(between.join(joint.join(part) for part in parts) for joint in joints for between in (joint, "__")))

    def hits(self, text: str, *, is_code: bool = False) -> list[Hit]:
        """is_code: a whole quoted string such as "ABC" is a name there, and words in a sentence stand only in comments."""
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
        before, after = (part.replace("\\", "") for part in (_name_part_before(text, start, is_code), _name_part_after(text, end)))
        names = [rename for rename in renames if rename.kind != WORD]
        words = [rename for rename in renames if rename.kind == WORD]
        renames = self._exact.get(plain, renames)  # RedCar may be listed beside red_car, whose pattern finds it too
        if "-" in plain or len(_words(plain)) == 1:  # nn-red is a part of nn-red-car, and merge of nn-merge-gate
            before = before or _hyphen_part(text[max(0, start - 2) : start])
            after = after or _hyphen_part(text[end : end + 2])
        longer = f"{before}{plain}{after}"
        if "-" in (before[-1:], after[:1]):  # joined by a hyphen, of which only the nearest letter was taken
            longer = _HYPHENED_BEFORE.search(text[max(0, start - 200) : start])[0] + plain + _HYPHENED_AFTER.match(text[end:])[0]
        inside = (before and not before.endswith("__")) or (after and not after.startswith("__"))
        exact = [rename for rename in renames if rename.old == plain]
        # A first run has been here: the new name holds the old one, or only its joints or capitals changed, as from red-car to red_car.
        if any(stands_in_new(text, start, end, match[0], spell(rename.new), is_name=True) for rename in renames for spell in (str, _escaped)):
            return None
        if inside and _is_part_of_a_word(plain, before, after, bool(exact)):
            return None
        if inside or not exact:
            new = _in_style_of(match[0], names or words, before, after)
            if new == plain and not exact and not re.search(r"__|[- ]", plain):  # RED_CAR needs no change when red__car becomes red_car; red-car does
                return None
            is_agent = any(rename.kind == AGENT for rename in exact)
            return Hit(start, end, match[0], new, IN_LONGER_NAME if inside else OTHER_SPELLING, longer, is_agent)
        as_name = [rename for rename in exact if rename.kind != WORD]
        if as_name and (len(exact) == 1 or _stands_as_a_name(text, start, end, bool(before or after), is_code)):
            new = as_name[0].new
            return Hit(start, end, match[0], _escaped(new) if _escapes_underscores(text, start, end) else new, None, longer)
        return Hit(start, end, match[0], next(rename.new for rename in exact if rename.kind == WORD), IN_SENTENCE, longer)


def stands_in_new(text: str, start: int, end: int, old: str, new: str, *, is_name: bool = False) -> bool:
    """Whether this old text stands inside its new text already, as red_car in red_car__common after a first run. A name must also end there."""
    at = new.find(old)
    while at >= 0:
        first = start - at
        last = first + len(new)
        if first >= 0 and text[first:last] == new and last >= end and not (is_name and _GOES_ON.match(text, last)):
            return True
        at = new.find(old, at + 1)
    return False


def _is_part_of_a_word(plain: str, before: str, after: str, is_exact: bool) -> bool:
    """Whether the letters only happen to occur in another word or an ID, as car does in scarf; OLD_ABC_x, CarList and cars are longer names."""
    piece = before.split("_")[-1] + plain + after.split("_")[0]
    if len(piece) >= _ID_MIN_CHARS and "_" not in piece and all(re.search(chars, piece) for chars in ("[a-z]", "[A-Z]", "[0-9]")):
        return True
    if len(_words(plain)) > 1 or re.search(r"[a-z][A-Z]", plain):
        return False
    letter_before = before[-1:].isalpha() and not (plain[0].isupper() and (before[-1].islower() or plain[1:2].islower()))
    is_acronym_before_word = plain.isupper() and len(plain) > 1 and re.match(r"[A-Z][a-z]", after)  # ABCList
    letter_after = after[:1].isalpha() and not (after[0].isupper() and plain[-1].islower()) and not is_acronym_before_word
    is_plural = re.match(r"s(?![A-Za-z0-9])", after)
    return letter_before or (letter_after and not is_plural) or (not is_exact and (before[-1:].isdigit() or after[:1].isdigit()))


def _name_part_before(text: str, start: int, is_code: bool) -> str:
    at = start
    while at > 0 and (_NAME_CHARS.match(text[at - 1]) or (text[at - 1] == "\\" and text[at] == "_")):
        if is_code and text[at - 1] in _ESCAPE_LETTERS and text[at - 2 : at - 1] == "\\":
            break  # the n of a line break, as in "Folders:\nred_car"
        at -= 1
    return text[at:start]


def _hyphen_part(two: str) -> str:
    """These two characters, if they join a name to a longer one with a hyphen."""
    return two if len(two) == 2 and "-" in two and two.strip("-").isalnum() else ""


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
    """The new name, spelled like this old one: ABC_PATH gives NEW_NAME, red-car gives a hyphen."""
    new_words = re.split(r"[_ ]+", renames[0].new.lower())
    plain = old.replace("\\", "")
    neighbours = f"{before}{after}"
    if plain.isupper() and (not neighbours or neighbours.isupper()):
        return "_".join(new_words).upper()
    if plain[0].isupper() and not plain.isupper():
        return (" " if " " in plain else "").join(word.capitalize() for word in new_words)
    joint = next((char for char in plain if char in "- "), "_")
    return joint.join(new_words)


if __name__ == "__main__":
    sys.stderr.write("Run the tool instead: uv run python -m nn.tools.meta_tools.rename_or_move_everywhere --help\n")
    sys.exit(2)
