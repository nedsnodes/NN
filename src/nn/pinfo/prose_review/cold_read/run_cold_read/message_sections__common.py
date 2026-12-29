"""The messages in a file of messages: a doc or file whose title ends in __messages, with one message in each "## " section.

An agent gets only one of the messages at a time, so run_cold_read and changed_paragraphs_cold_read give each to readers of its own.
prose_review__contract, section 1, "Files of messages", has the rules.
"""

from __future__ import annotations

import bisect
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import FENCED_BLOCK_OR_LINE, HEADING_MARK, accepted_visible_text

MESSAGES_SUBTYPE = "__messages"
MESSAGE_HEADING = "## "
NO_MESSAGES = (
    f'has no "{MESSAGE_HEADING}" heading. Its title ends in {MESSAGES_SUBTYPE}, so it holds messages to agents, and each message needs such a heading.'
)
# Tells a reader that an agent gets only the message below it. Both kinds of cold read put it before a message.
ONE_MESSAGE_FILE = Path(__file__).resolve().parents[1] / "cold_read_one_message__prompt.md"
HEADING_PLACE = "\0"  # stands for a heading's mark while the suggestions are accepted. No doc holds this character


@dataclass(frozen=True)
class MessageSection:
    number: int  # its place among the file's sections, from 1
    name: str  # its heading
    start: int  # where it starts in the visible text, with its heading
    end: int


def is_file_of_messages(title: str) -> bool:
    return title.endswith(MESSAGES_SUBTYPE)


def find_message_headings(text: str, code_blocks: Sequence[Sequence[int]] = ()) -> list[int]:
    """Where each "## " line starts that isn't in a code block. code_blocks: Google's own, as nn-gdocs read gives them."""
    lines = [line for line in FENCED_BLOCK_OR_LINE.finditer(text) if not line["fence"] and line[0].startswith(MESSAGE_HEADING)]
    return [line.start() for line in lines if not any(start <= line.start() < end for start, end in code_blocks)]


def split_into_sections(text: str, starts: Sequence[int]) -> tuple[MessageSection, ...]:
    """The sections that start at these headings. A heading without words, such as one whose deletion is suggested, starts none."""
    names = [(start, text[start:].split("\n", 1)[0].removeprefix(MESSAGE_HEADING).strip()) for start in starts]
    headings = [(start, name) for start, name in names if name]
    ends = [*(start for start, _ in headings[1:]), len(text)]
    return tuple(MessageSection(number, name, start, end) for number, ((start, name), end) in enumerate(zip(headings, ends, strict=True), 1))


def split_google_doc(
    text: str, suggestions: list[dict] | None, code_blocks: Sequence[Sequence[int]]
) -> tuple[str, tuple[tuple[int, int], ...], tuple[MessageSection, ...]]:
    """What accepted_visible_text gives for the text of nn-gdocs read, and the sections in it."""
    for start in reversed(find_message_headings(text, code_blocks)):
        text = text[:start] + HEADING_PLACE + text[start + len(MESSAGE_HEADING) :]
    marked, suggested = accepted_visible_text(text, suggestions)
    marks = [place for place, character in enumerate(marked) if character == HEADING_PLACE]

    def without_marks(place: int) -> int:
        return place - bisect.bisect_left(marks, place)

    shown = marked.replace(HEADING_PLACE, "")
    return shown, tuple((without_marks(start), without_marks(end)) for start, end in suggested), split_into_sections(shown, [*map(without_marks, marks)])


def find_held_sections(sections: Sequence[MessageSection], text: str, old_text: str) -> set[MessageSection]:
    """The sections that old_text already holds word for word, each followed by a heading that the doc still has, or by nothing.

    text: the whole doc as it is now. Both texts are as nn-gdocs check_cold_read --with_text gives them: each table cell on its own line, and without heading marks,
    except in a doc of plain text, such as a prompt's master, where "## " is part of the text.
    """
    names = [section.name for section in sections]
    lines, old_lines = ([line.strip() for line in HEADING_MARK.sub("", part).splitlines() if line.strip()] for part in (text, old_text))
    starts: list[int | None] = []
    search_from = 0
    for name in names:
        start = next((number for number in range(search_from, len(lines)) if lines[number] == name), None)
        starts.append(start)
        search_from = search_from if start is None else start + 1
    copies, headings = Counter(lines), Counter(names)
    held = set()
    for index, section in enumerate(sections):
        start = starts[index]
        # A heading that also stands in a message as an ordinary line may have been found there: then nobody can tell where this section or the one before it ends.
        if start is None or any(copies[name] != headings[name] for name in names[index : index + 2]):
            continue
        end = next((later for later in starts[index + 1 :] if later is not None), len(lines))
        own_lines = lines[start:end]
        places = (place + len(own_lines) for place in range(len(old_lines)) if old_lines[place : place + len(own_lines)] == own_lines)
        if any(place == len(old_lines) or old_lines[place] in headings for place in places):
            held.add(section)
    return held


if __name__ == "__main__":
    print("message_sections__common: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
