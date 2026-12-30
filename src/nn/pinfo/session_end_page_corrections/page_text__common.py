"""Find a sentence in a page, and say whether the program may change it there itself.

Agents quote pages from their exports or from nn-gdocs, which show links, names, bold words and list items in different ways, and a Google Doc
holds none of these marks as text. So finding a sentence is tolerant. But the program changes only a plain sentence, for which no mark has to be
translated: a wrong translation would damage the page without anybody noticing. The page's owner makes every other change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from nn.pinfo.session_end_page_corrections.corrections__common import refuse_direct_run

# Single brackets, as in [--dry-run], are text.
_MARKS = re.compile(r"\]?\]\([^()\s]*\)|\[\[|\]\]|\[(?=[^\[\]]*\]\([^()\s]*\))|[\\*`]|\s+")
_LINK_OR_NAME = re.compile(r"\[\[?(?P<words>[^\[\]]*)(?:\]\]|\]\([^()\s]*\))")
# [NN\_glossary](./docs/NN_glossary.md), as an export has it. nn-gdocs links such a name by itself.
_LINK_TO_PAGE = re.compile(r"\[([\w\\]*_[\w\\]*)\]\((?!https?://)(?:[^()\s]*/)?(\w+)\.md\)")
# A ** that isn't a pair around words, as in /swap/**, is text.
_BOLD = re.compile(r"(?<!\S)\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\w)")
_EXPORT_MARKS = re.compile(r"`|\\(?=[\\`*_\[\]<>~|#.()+!-])")
_LINE_START = re.compile(r"(?:#{1,6}|-|\d+\.) ")  # how a heading or a list item is shown
_NOT_PLAIN = re.compile(r"\]\(|[*`\\\n|]|\[\[(?!\w*_\w*\]\])")  # nn-gdocs links only a [[NAME]] with an underscore


@dataclass(frozen=True)
class PlainChange:
    old_text: str  # as the page spells it
    new_text: str  # empty for a deletion


def find_sentence(sentence: str, text: str) -> list[str]:
    """Each place in text where sentence stands, as text spells it: letter for letter, or else apart from the marks."""
    sentence = _without_line_start(sentence)
    if sentence.strip() and sentence in text:
        return [_with_whole_links(text, *found.span()) for found in re.finditer(re.escape(sentence), text)]
    wanted = _plain(sentence)[0].strip()
    if not wanted:
        return []
    plain, places = _plain(text)
    return [_with_whole_links(text, places[found.start()], places[found.end() - 1] + 1) for found in re.finditer(re.escape(wanted), plain)]


def plan_plain_change(sentence: str, new_text: str, text: str) -> PlainChange | None:
    """The change that the program may write itself, or None if the owner has to make it. sentence must be in text once; new_text is empty for a deletion."""
    old_start, new_start = (_LINE_START.match(part) for part in (sentence, new_text))
    if new_text and (old_start and old_start.group()) != (new_start and new_start.group()):  # as when an item gets another number
        return None
    old_text = find_sentence(sentence, text)[0]
    new_text = _EXPORT_MARKS.sub("", _BOLD.sub(r"\1", _LINK_TO_PAGE.sub(_name_only, _without_line_start(new_text))))
    if any(_NOT_PLAIN.search(part) or _LINE_START.match(part) for part in (old_text, new_text)):
        return None
    if _plain(old_text)[0] == _plain(new_text)[0]:  # only a mark would change
        return None
    line = next(line for line in text.split("\n") if old_text in line)
    is_whole_line = not re.search(r"[^\W\d]", line.replace(old_text, "", 1))
    if line.startswith("|"):  # in a table, a change can leave an empty cell or go into the wrong one
        return None
    if not new_text and is_whole_line:  # an empty list item or paragraph would stay
        return None
    if not new_text:  # else the spaces on both sides would stay
        old_text = next((spaced for spaced in (f" {old_text}", f"{old_text} ") if spaced in _without_line_start(line)), old_text)
    return PlainChange(old_text, new_text)


def is_change_in_page(op: str, sentence: str, new_text: str, text: str) -> bool:
    is_old_there = bool(find_sentence(sentence, text))
    if op == "delete":
        return not is_old_there
    is_old_part_of_new = bool(find_sentence(sentence, new_text))
    return bool(find_sentence(new_text, text)) and (not is_old_there or is_old_part_of_new)


def _name_only(link: re.Match[str]) -> str:
    """The page's name, or the link as it is if it has other words, which nn-gdocs wouldn't link."""
    name = link[1].replace("\\", "")
    return name if name == link[2] else link.group()


def _without_line_start(text: str) -> str:
    return _LINE_START.sub("", text, count=1) if _LINE_START.match(text) else text


def _plain(text: str) -> tuple[str, list[int]]:
    """text without marks and with single spaces, and for each character left its place in text."""
    kept: list[str] = []
    places: list[int] = []
    position = 0
    for mark in [*_MARKS.finditer(text), None]:
        end = mark.start() if mark else len(text)
        kept += text[position:end]
        places += range(position, end)
        if mark and mark.group().isspace() and kept and kept[-1] != " ":
            kept.append(" ")
            places.append(mark.start())
        position = mark.end() if mark else end
    return "".join(kept), places


def _with_whole_links(text: str, start: int, end: int) -> str:
    """text from start to end, and the marks of a link whose words begin or end there."""
    for link in _LINK_OR_NAME.finditer(text):
        start = link.start() if start == link.start("words") else start
        end = link.end() if end == link.end("words") else end
    return text[start:end]


if __name__ == "__main__":
    refuse_direct_run()
