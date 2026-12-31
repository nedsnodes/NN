"""Cold-read a change in a page, before or after it goes in, or a short text that belongs to no page, such as a chat reply.

Usage:
    uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --doc DOC [--account ACCOUNT] [--no_hurry] [--dry_run]
    uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --file NEW [--old_file OLD] [--title TITLE] [--sources FILE [FILE ...]] [--no_hurry] [--dry_run]

Fresh AI readers see each changed paragraph with the one above and the one below, its section heading, the page's title and
NN_glossary, with the glossary of the subsystem of the page's owner if it has one, and nothing else. The owner is the doc's
own with --doc, else the one in NEW's header, or else the named agent that runs the command. They report where a careful reader could take a wrong meaning or do the wrong thing.
Beside each of them, one more reader with a simpler prompt, general_prompt_reader, sees the same. The read doesn't wait for it: what it hasn't
found when all others have ended is left out, unless you give --no_hurry. found_by says which readers named a finding. A
paragraph is a line with a letter or digit. If the changed paragraphs hold a name that is nowhere on origin/main, one more reader
checks the new names against naming__AA. If there is an old text, one more reader, the page reader, gets the whole page, and looks only
for contradictions between the change and the rest of it. The page's header is left out. If the page is one of NN's glossaries,
glossary_conflict_check compares its changed entries with all entries of all glossaries.
--doc reads what has changed in a Google Doc since a reader last saw it. If that is more than 100 words since the last read of the whole
page, or if the doc has had none, it runs no reader and gives the command for a read of the whole page. After its read, it notes in the
doc's cold_read_snapshot which text was read. It works only on ned-box, which keeps these.
With --file but without --old_file, every paragraph counts as changed.
--sources names the files that the text goes by, such as a file of results: one more reader, the source checker, compares what the text claims
with them, and source_findings lists what they don't carry. It misses more than half of the mistakes that can be seen from the sources, so no
finding doesn't mean that all is right.
To compare a file with its version on main:
    git show origin/main:PATH | uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --file PATH --old_file -
This doesn't replace run_cold_read, which reads a whole page. prose_review__contract, section 5, says the rest.
"""

from __future__ import annotations

import argparse
import bisect
import itertools
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    JobRunner,
    MiniAgentContextPack,
    MiniAgentSetup,
    build_mini_agent_context_pack,
    read_mini_agent_setup,
    run_mini_agent_job,
)
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.prompt_file__common import read_prompt_file
from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.changed_paragraphs_cold_read.changed_entries_compare import (
    ConflictsFound,
    EntriesToCompare,
    build_failure_warning,
    compare_changed_entries,
    find_changed_entries,
    list_conflict_findings,
)
from nn.pinfo.prose_review.changed_paragraphs_cold_read.doc_changed_paragraphs import NN_GDOCS, DocChange, note_changed_paragraphs_cold_read, read_doc_change
from nn.pinfo.prose_review.changed_paragraphs_cold_read.new_names_find import NamesSearchError, find_name_key, find_new_names, list_names
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_join import (
    CONFLICT_CHECK,
    GENERAL_READER,
    NAME_READER,
    PAGE_READER,
    PLACE_READER,
    SOURCE_CHECKER,
    JudgedFindings,
    PlacedFinding,
    join_by_judge,
    join_by_rule,
)
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_readers_run import (
    READERS_AT_ONCE,
    TRIES_PER_READER,
    DroppableReaders,
    Reader,
    ReaderResult,
    ask_reader,
)
from nn.pinfo.prose_review.changed_paragraphs_cold_read.source_checker import PROMPT_FILE as SOURCES_PROMPT_FILE
from nn.pinfo.prose_review.changed_paragraphs_cold_read.source_checker import SETUP_FILE as SOURCES_SETUP_FILE
from nn.pinfo.prose_review.changed_paragraphs_cold_read.source_checker import build_source_checker, list_source_findings, read_sources
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ANCHOR_TRIM
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import find_header
from nn.pinfo.prose_review.cold_read.run_cold_read.finding_repeats__common import read_judge_prompt
from nn.pinfo.prose_review.cold_read.run_cold_read.kept_cases_reminder_build import build_kept_cases_reminder
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import MESSAGE_HEADING, NO_MESSAGES, ONE_MESSAGE_FILE, is_file_of_messages
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import usable_findings
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import FENCED_BLOCK, HEADING_MARK
from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import show_link_words
from nn.pinfo.prose_review.glossary_read__common import (
    Glossary,
    Runner,
    build_glossary_pack,
    choose_reader_glossary,
    find_text_owner,
    read_all_glossaries,
    warn_of_unknown_owner,
)
from nn.pinfo.prose_review.review_results.cold_read_run_line__common import (
    add_up_reader,
    build_finding,
    compare_form,
    log_without_fail,
    write_run_line,
)

TOOL_NAME = "changed_paragraphs_cold_read"
COMMAND = f"uv run python -m nn.pinfo.prose_review.{TOOL_NAME}"
SETUP_FILE = Path(__file__).with_name("changed_paragraphs_cold_read__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_cold_read__prompt.md")
GENERAL_SETUP_FILE = Path(__file__).with_name("changed_paragraphs_general_prompt__mini_agent_setup.json")
GENERAL_PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_general_prompt__prompt.md")
NAMES_SETUP_FILE = Path(__file__).with_name("changed_paragraphs_new_names__mini_agent_setup.json")
NAMES_PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_new_names__prompt.md")
PAGE_SETUP_FILE = Path(__file__).with_name("changed_paragraphs_page__mini_agent_setup.json")
PAGE_PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_page__prompt.md")
REPO_ROOT = Path(__file__).resolve().parents[5]
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
LOG_FOLDER = Path(".local/state/NN_logs/pinfo/prose_review/changed_paragraphs_cold_read")  # in the home folder
WORDS_PER_READER = 400
PROBLEMS_PER_READER = 3
PROBLEMS_OF_PAGE_READER = 5
CHANGED_MARK = ">>> "
EXIT_CODES = {"clean": 0, "current": 0, "exempt": 0, "findings_listed": 1, "whole_read_due": 1}

CODE_BLOCK = re.compile(FENCED_BLOCK, re.MULTILINE)
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
# Bold and italics with no other inside: taken out again and again, they go from the inside out. An underscore inside a name is no mark.
EMPHASIS = re.compile(
    r"(?<!\\)(\*{1,3})(?=\S)((?:[^*]|(?<=\s)\*(?=\s)|(?<=\\)\*)+)(?<=[^\s\\])\1"
    r"|(?<![\w\\])(_{1,3})(?=\S)((?:[^_]|(?<=\w)_(?=\w)|(?<=\\)_)+)(?<=[^\s\\])\3(?!\w)"
)
LIST_AND_HEADING_MARKS = re.compile(r"^(?:(?:[-*+]|\d+\\?[.)])\s+)*(?:#{1,6}\s+)?")  # an exported doc has 3\. for a list item's number
IN_CODE = "\0"  # stands for a character, or a whole code span, in which no Markdown mark counts


@dataclass(frozen=True)
class Line:
    """A line that isn't blank. It is a paragraph if it has words."""

    text: str
    words: str  # what is compared with the old text; empty if the line holds no letter or digit
    heading: str | None  # the nearest one at or above this line
    is_heading: bool


# --- The text ---


def list_lines(text: str, headings: Collection[str] | None = None) -> list[Line]:
    """The text's lines that aren't blank, without those of its header.

    headings: those of a Google Doc, whose text has "## " before each of them, and no header. No other line of it is a heading, whatever it starts with.
    """
    without_code = CODE_BLOCK.sub(lambda block: re.sub(r"\S", IN_CODE, block[0]), text)
    lines, heading = [], None
    for line, marked in zip(text.splitlines(), without_code.splitlines(), strict=True):
        if not line.strip():
            continue
        in_code = IN_CODE in marked
        is_heading = not in_code and bool(HEADING_MARK.match(line)) and (headings is None or line.removeprefix("## ").strip() in headings)
        if is_heading:
            heading = HEADING_MARK.sub("", line).strip()
        lines.append(Line(line.rstrip(), _words_to_compare(line, in_code), heading, is_heading))
    header = ((find_header(text) if headings is None else None) or "").splitlines()
    as_in_header = [line.text.strip().replace("\\_", "_") for line in lines]  # find_header gives its lines so
    start = next((start for start in range(len(lines)) if as_in_header[start : start + len(header)] == header), 0)
    return lines[:start] + lines[start + len(header) :]


def _words_to_compare(line: str, in_code: bool) -> str:
    if not re.search(r"[^\W_]", line):
        return ""
    if in_code:
        return line.rstrip()  # its indentation can be the whole change
    code_spans = [span[0] for span in CODE_SPAN.finditer(line)]
    line = CODE_SPAN.sub(IN_CODE, line).strip()
    while (plain := EMPHASIS.sub(lambda mark: mark[2] or mark[4], line)) != line:
        line = plain
    line = LIST_AND_HEADING_MARKS.sub("", line)
    for span in code_spans:
        line = line.replace(IN_CODE, span, 1)
    return " ".join(line.split())


@dataclass(frozen=True)
class Change:
    """The new text, and which of its paragraphs are changed. A paragraph is known by its number, a place is a range of these numbers."""

    lines: list[Line]
    paragraphs: list[int]  # for each paragraph, the number of its line
    changed: list[int]
    gone: list[str]  # the paragraphs of the old text that the new one has less often: deleted, or the old wording of a changed one
    messages: tuple[range, ...] = ()  # in a file of messages, the numbers of each message's lines
    old_messages: frozenset[tuple[str, ...]] = frozenset()  # the words of each one's paragraphs in the old text

    def paragraph(self, number: int) -> Line:
        return self.lines[self.paragraphs[number]]


def find_change(new: str, old: str | None, headings: Collection[str] | None = None) -> Change:
    lines, old_lines = list_lines(new, headings), list_lines(old or "", headings)
    paragraphs = [number for number, line in enumerate(lines) if line.words]
    copies = Counter(line.words for line in lines)
    old_copies = Counter(line.words for line in old_lines)
    changed = [number for number, line in enumerate(paragraphs) if copies[lines[line].words] > old_copies[lines[line].words]]
    gone = dict.fromkeys(line.text for line in old_lines if line.words and old_copies[line.words] > copies[line.words])
    return Change(lines, paragraphs, changed, list(gone))


def split_into_messages(change: Change, title: str, old: str | None, doc: DocChange | None) -> Change:
    """The change in a file of messages, without what changed above its first message, because no agent gets that."""

    def starts_message(line: Line) -> bool:
        # In a Google Doc's text, every heading has "## " before it.
        return line.is_heading and bool(line.heading) and line.text.startswith(MESSAGE_HEADING) and (doc is None or line.heading in doc.message_headings)

    def find_messages(lines: Sequence[Line]) -> tuple[range, ...]:
        starts = [number for number, line in enumerate(lines) if starts_message(line)]
        return tuple(range(start, end) for start, end in itertools.pairwise([*starts, len(lines)]))

    messages = find_messages(change.lines)
    if not messages:
        raise ValueError(f"{title} {NO_MESSAGES}")
    old_lines = list_lines(old or "", doc.headings if doc else None)
    return replace(
        change,
        messages=messages,
        old_messages=frozenset(_list_words(old_lines, message) for message in find_messages(old_lines)),
        changed=[number for number in change.changed if change.paragraphs[number] >= messages[0].start],
    )


def _list_words(lines: Sequence[Line], message: range) -> tuple[str, ...]:
    return tuple(lines[number].words for number in message if lines[number].words)


# --- Places: from the first changed paragraph to the last, without the one above and the one below ---


def group_in_places(changed: Sequence[int]) -> list[range]:
    places: list[range] = []
    for number in changed:
        if places and number - places[-1].stop <= 1:
            places[-1] = range(places[-1].start, number + 1)
        else:
            places.append(range(number, number + 1))
    return places


def count_words(place: range, change: Change) -> int:
    return sum(len(change.paragraph(number).text.split()) for number in place)


def split_place(place: range, change: Change) -> list[range]:
    """The place in parts that fit into WORDS_PER_READER, though a paragraph is never split. Like a place, each part goes from its first changed paragraph to its last."""
    parts = [range(place.start, place.start + 1)]
    for number in place[1:]:
        longer = range(parts[-1].start, number + 1)
        if count_words(longer, change) <= WORDS_PER_READER:
            parts[-1] = longer
        else:
            parts.append(range(number, number + 1))
    changed_in_parts = [[number for number in part if number in change.changed] for part in parts]
    return [range(numbers[0], numbers[-1] + 1) for numbers in changed_in_parts if numbers]


def share_out(parts: Sequence[range], change: Change) -> list[list[range]]:
    """The parts that each reader gets."""
    shares: list[list[range]] = []
    for part in parts:
        if shares and sum(count_words(given, change) for given in [*shares[-1], part]) <= WORDS_PER_READER:
            shares[-1].append(part)
        else:
            shares.append([part])
    return shares


def find_changed_messages(change: Change) -> list[range]:
    """The places in a file of messages: whole, each message with a changed paragraph, or that the old text has with other paragraphs or in another order."""
    places = []
    for message in change.messages:
        numbers = [number for number, line in enumerate(change.paragraphs) if line in message]
        if numbers and (not set(numbers).isdisjoint(change.changed) or _list_words(change.lines, message) not in change.old_messages):
            places.append(range(numbers[0], numbers[-1] + 1))
    return places


def find_shown_lines(part: range, change: Change) -> range:
    """The numbers of the lines that a reader sees: the part, with the paragraph above and the one below. A message is shown alone."""
    if change.messages:
        return next(message for message in change.messages if change.paragraphs[part.start] in message)
    first, last = max(0, part.start - 1), min(len(change.paragraphs) - 1, part.stop)
    return range(change.paragraphs[first], change.paragraphs[last] + 1)


def list_marked(part: range, change: Change) -> list[int]:
    """The paragraphs that the reader is asked about. A message from which some were only deleted or moved has no changed one, so there it is all of them."""
    return [number for number in part if number in change.changed] or list(part)


def find_message(finding: PlacedFinding, change: Change) -> int | None:
    """The number of the message that the finding is about, or None if the page is no file of messages."""
    return next((number for number, message in enumerate(change.messages) if finding.where[0] in message), None)


def find_first_heading(part: range, change: Change) -> str | None:
    return change.paragraph(list_marked(part, change)[0]).heading


def show_part(part: range, change: Change) -> str:
    """The prompt was tested with this layout. Only the part's own changes are marked, so that two readers don't report the same one."""
    marked = {change.paragraphs[number] for number in list_marked(part, change)}
    lines = [f"{CHANGED_MARK if number in marked else ''}{change.lines[number].text}" for number in find_shown_lines(part, change)]
    return "\n".join([f"--- Section: {find_first_heading(part, change) or '(top of the page)'} ---", *lines])


# --- New names ---


def list_names_of(number: int, change: Change) -> list[str]:
    return list_names(change.paragraph(number).words)


def find_new_names_of(change: Change, old: str | None, glossaries: Sequence[str], repo: Path, runner: Runner, warnings: list[str]) -> list[str]:
    names = [name for number in change.changed for name in list_names_of(number, change)]
    try:
        return find_new_names(names, [old or "", *glossaries], repo, runner)
    except NamesSearchError as error:
        warning = (
            f"can't search origin/main for the names in the changed paragraphs: {error}. So this run checks no name against naming__AA. "
            f"If your change has a new name, check it against naming__AA yourself, or run this command again once git works in {repo}."
        )
        print(f"{TOOL_NAME}: {warning}", file=sys.stderr)
        warnings.append(warning)
        return []


def build_name_reader(new_names: Sequence[str], title: str, parts: Sequence[range], change: Change) -> Reader:
    keys = {find_name_key(name) for name in new_names}

    def holds_new_name(part: range) -> bool:
        return any(find_name_key(name) in keys for number in part if number in change.changed for name in list_names_of(number, change))

    def read_findings(answer: dict[str, Any]) -> list[dict[str, Any]] | None:
        findings = usable_findings(answer)
        if findings is None or not all(_is_text(finding.get("name")) and _is_text(finding.get("better_name")) for finding in findings):
            return None
        return findings if all(find_name_key(finding["name"].strip()) in keys for finding in findings) else None

    setup = read_mini_agent_setup(NAMES_SETUP_FILE)
    places = "\n\n".join(show_part(part, change) for part in parts if holds_new_name(part))
    brief = read_prompt_file(NAMES_PROMPT_FILE, title=title, names=", ".join(new_names), places=places)
    return Reader(setup, build_mini_agent_context_pack(setup, REPO_ROOT), brief, read_findings)


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def place_name_findings(findings: Sequence[dict[str, Any]], new_names: Sequence[str], change: Change) -> list[tuple[tuple[int, float], dict[str, Any]]]:
    """Like place_findings, for the name reader: each finding stands where the first changed paragraph with its name holds it."""
    names = {find_name_key(name): name for name in new_names}
    placed = []
    for finding in findings:
        key = find_name_key(finding["name"].strip())
        paragraph = next(number for number in change.changed if key in map(find_name_key, list_names_of(number, change)))
        line = change.paragraph(paragraph)
        rule = str(finding.get("rule") or "").strip()
        problem = f"The new name {names[key]} breaks naming__AA{f', section {rule}' if rule else ''}: {finding['problem'].strip()} Better: {finding['better_name'].strip()}"
        held = re.search(rf"(?<![\w/.]){re.escape(names[key]).replace('_', r'\\?_')}(?!\w)", _plain(line.text))
        place = (change.paragraphs[paragraph], held.start() if held else 0)
        placed.append((place, {"section": line.heading, "anchor": names[key], "problem": problem, "anchor_found": True}))
    return placed


# --- The page reader ---


def needs_page_reader(change: Change) -> bool:
    return bool(change.changed or change.gone) and len(change.changed) < len(change.paragraphs)


def build_page_reader(title: str, change: Change, pack: MiniAgentContextPack) -> Reader:
    """pack: the one of the other readers, whose first line names their kind. Only if it is the same can Claude's cache give the glossary to both."""

    def list_paragraphs(paragraphs: Sequence[str]) -> str:
        return "\n".join(f"- {paragraph}" for paragraph in paragraphs) or "(none)"

    brief = read_prompt_file(
        PAGE_PROMPT_FILE,
        n=PROBLEMS_OF_PAGE_READER,
        title=title,
        page="\n".join(line.text for line in change.lines),
        changed=list_paragraphs([change.paragraph(number).text for number in change.changed]),
        gone=list_paragraphs(change.gone),
    )
    return Reader(read_mini_agent_setup(PAGE_SETUP_FILE), pack, brief)


# --- Glossary conflicts ---


def find_entries_to_compare(title: str, text: str, doc: DocChange | None, change: Change, glossaries: Sequence[Glossary]) -> EntriesToCompare | None:
    """None if the page is no glossary of NN's, or no entry of it has changed."""
    if title not in [glossary.name for glossary in glossaries]:
        return None
    texts = [(glossary.name, glossary.text if glossary.name != title else doc.page_text if doc else text) for glossary in glossaries]

    def words_of(line: str) -> str:
        return _words_to_compare(show_link_words(line), in_code=False)  # the rows are read without the links' addresses

    to_compare = find_changed_entries(
        title,
        texts,
        [words_of(line.text) for line in change.lines],
        {words_of(change.paragraph(number).text) for number in change.changed},
        words_of=words_of,
        cells_are_lines=doc is not None,
    )
    return to_compare if to_compare.changed else None


def list_glossary_files(title: str, file: str, glossaries: Sequence[Glossary]) -> list[str]:
    """The files that glossary_conflict_check needs to see a change that is only in this file."""
    return [file if glossary.name == title else str(REPO_ROOT / glossary.listed.file) for glossary in glossaries]


# --- The readers ---


def _plain(text: str) -> str:
    """In one line and without the marks of changed paragraphs, as a reader may quote it."""
    return " ".join(text.replace(CHANGED_MARK, "").split())


def find_quote(quote: str, text: str) -> str | None:
    """The quote as it stands in the text, which is in the form that _plain gives, or None if it doesn't."""
    whole_quote = _plain(quote)  # tried first, because its last dot can tell it from an earlier place
    return next((form for form in (whole_quote, whole_quote.strip(ANCHOR_TRIM)) if form and form in text), None)


def place_findings(
    findings: Sequence[dict[str, Any]], shown: Sequence[int], first_heading: str | None, change: Change
) -> list[tuple[tuple[int, float], dict[str, Any]]]:
    """A reader's findings, each with the line and the place in it where its quote starts, or a place after the reader's last line.

    shown: the numbers of the lines that the reader saw. first_heading: the section of a finding whose quote isn't in them.
    """
    text, starts = "", []
    for number in shown:
        starts.append(len(text))
        text += _plain(change.lines[number].text) + " "
    placed = []
    for finding in findings:
        anchor = finding["anchor"] if isinstance(finding.get("anchor"), str) else None
        quote = find_quote(anchor or "", text)
        if quote:
            index = bisect.bisect_right(starts, text.index(quote)) - 1
            where, section = (shown[index], text.index(quote) - starts[index]), change.lines[shown[index]].heading
        else:
            where, section = (shown[-1], math.inf), first_heading
        placed.append((where, {"section": section, "anchor": anchor, "problem": finding["problem"].strip(), "anchor_found": quote is not None}))
    return placed


# --- The log of review results ---


def log_review(
    listed: Sequence[PlacedFinding],
    placed: Sequence[PlacedFinding],
    source_findings: Sequence[dict[str, Any]],
    results: dict[str, tuple[MiniAgentSetup, list[Path], list[ReaderResult]]],
    sections: Sequence[int],
    change: Change,
    target: ReviewTarget,
    *,
    home: Path,
    other_cost_usd: float,
) -> str | None:
    """Write the run line and return its run_id.

    listed: the findings as they are given out. placed: all of them, before any were joined.
    source_findings: those of the source checker. results: of each reader that ran, by its name.
    sections: in a file of messages, the number of the message that each place_reader, and the general_prompt_reader beside it, got.
    """
    text_form = compare_form("\n".join(line.text for line in change.lines))

    def others_found_nothing(reader: str, section: int | None) -> bool:
        names = {name for name in results if name not in (reader, NAME_READER, SOURCE_CHECKER)}  # no finding of these two is ever joined
        others_found = any(other.reader in names and section in (None, find_message(other, change)) for other in placed)
        others = [result for name in names for result in _in_section(results[name][2], sections, section)]
        return not others_found and all(result.findings is not None for result in others)

    def is_judged(finding: PlacedFinding) -> bool:
        return finding.is_judged or others_found_nothing(finding.reader, find_message(finding, change))

    lines = [build_finding(number, item.finding, item.found_by, text_form, repeats_judged=is_judged(item)) for number, item in enumerate(listed, 1)]
    for number, finding in enumerate(source_findings, len(lines) + 1):
        line = build_finding(number, {"anchor": finding["claim"]}, [SOURCE_CHECKER], text_form, repeats_judged=others_found_nothing(SOURCE_CHECKER, None))
        lines.append(replace(line, severity=finding["kind"]))
    readers = [
        add_up_reader(
            name,
            setup,
            files,
            [call for result in given for call in result.calls],
            answered=all(result.findings is not None for result in given),
            is_dropped=any(result.is_dropped for result in given),
        )
        for name, (setup, files, given) in results.items()
    ]
    return write_run_line("changed_paragraphs", target, readers, lines, home=home, other_cost_usd=other_cost_usd)


def _in_section(given: Sequence[ReaderResult], sections: Sequence[int], section: int | None) -> Sequence[ReaderResult]:
    """Those of a reader's results that are about the message, or all if the page is no file of messages, or the reader read all messages."""
    if section is None or len(given) != len(sections):
        return given
    return [result for result, number in zip(given, sections, strict=True) if number == section]


# --- The command ---


def read_text(source: str, stdin: TextIO) -> str:
    try:
        return stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"can't read {'stdin' if source == '-' else source}: {error}. Give a text file in UTF-8.") from error


def read_change(
    args: argparse.Namespace,
    *,
    stdin: TextIO,
    home: Path,
    repo: Path,
    runner: Runner,
    job_runner: JobRunner | None,
    warnings: list[str],
    logged: dict[str, str | None],
) -> dict[str, Any]:
    """logged: gets review_run_id once a reader was started, for the output, also if the read fails after that."""
    started = time.monotonic()
    doc: DocChange | None = None
    if args.doc:
        found = read_doc_change(args.doc, args.account or "claude", home, runner)
        if not isinstance(found, DocChange):
            return found
        doc, title = found, found.title
        text, old = doc.mark_headings(doc.text), doc.mark_headings(doc.old_text)
    else:
        text = read_text(args.file, stdin)
        old = read_text(args.old_file, stdin) if args.old_file else None
        title = args.title or ("text from stdin" if args.file == "-" else Path(args.file).name.removesuffix(".md"))
    if not text.strip():
        raise ValueError(f"{'stdin' if args.file == '-' else args.doc or args.file} has no text, so there is nothing to read.")
    sources = read_sources(args.sources or [])
    change = find_change(text, old, doc.headings if doc else None)
    about_message = ""
    if is_file_of_messages(title):
        change = split_into_messages(change, title, old, doc)
        places = find_changed_messages(change)
        shares = [[place] for place in places]  # an agent gets only one message at a time, so a reader does too
        about_message = read_prompt_file(ONE_MESSAGE_FILE) + "\n\n"
    else:
        places = group_in_places(change.changed)
        shares = share_out([part for place in places for part in split_place(place, change)], change)
    shown = [[show_part(part, change) for part in share] for share in shares]
    setup = read_mini_agent_setup(SETUP_FILE)
    briefs = [read_prompt_file(PROMPT_FILE, n=PROBLEMS_PER_READER, title=title, places=about_message + "\n\n".join(parts)) for parts in shown]
    readers, general_readers, name_reader, page_reader, new_names = [], [], None, None, []
    glossaries: list[Glossary] = []
    to_compare: EntriesToCompare | None = None
    has_page_reader = old is not None and needs_page_reader(change) and not change.messages
    if shares or has_page_reader:
        glossaries = read_all_glossaries(TOOL_NAME, account=args.account or "claude", nn_gdocs=home / NN_GDOCS, home=home, runner=runner, warnings=warnings)
        if doc and doc.owner_problem and not doc.owner and len(glossaries) > 1:
            warn_of_unknown_owner(TOOL_NAME, doc.owner_problem, warnings)
        pack = build_glossary_pack(setup, choose_reader_glossary(glossaries, doc.owner if doc else find_text_owner(text, os.environ)))
        readers = [Reader(setup, pack, brief) for brief in briefs]
        general_setup, general_prompt = read_mini_agent_setup(GENERAL_SETUP_FILE), GENERAL_PROMPT_FILE.read_text(encoding="utf-8").strip()
        general_readers = [Reader(general_setup, pack, f"{general_prompt}\n\nPAGE: {title}\n\n{about_message}" + "\n\n".join(parts) + "\n") for parts in shown]
        page_reader = build_page_reader(title, change, pack) if has_page_reader else None
        to_compare = find_entries_to_compare(title, text, doc, change, glossaries)
        if shares and (new_names := find_new_names_of(change, old, [glossary.text for glossary in glossaries], repo, runner, warnings)):
            name_reader = build_name_reader(new_names, title, [part for share in shares for part in share], change)
    checked_text = "\n".join(line.text for line in change.lines)
    source_checker = build_source_checker(sources, checked_text, REPO_ROOT) if sources and checked_text else None
    output = {
        "title": title,
        "model": setup.model,
        "changed_paragraphs": len(change.changed),
        "places": len(places),
        "readers": len(shares),
        "general_prompt_readers": {"started": len(shares), "answered": 0},
        "page_reader": page_reader is not None,
        "source_checker": source_checker is not None,
        "new_names": new_names,
        "glossary_conflict_check": to_compare is not None,
    }
    if args.no_hurry and shares:
        read_judge_prompt()  # so that a missing file stops the read before a reader costs anything
    if args.dry_run:
        return {"output_state": "clean", "dry_run": True, **output}

    pack_dir, run_job = home / PACK_FOLDER, job_runner or run_mini_agent_job
    has_reader = bool(shares or page_reader or source_checker)
    if has_reader:
        logged["review_run_id"] = None
    with DroppableReaders(job_runner, pack_dir) as beside:
        with ThreadPoolExecutor(max_workers=READERS_AT_ONCE) as pool:
            # These four first, so that they don't wait for a thread.
            conflicts_job = pool.submit(compare_changed_entries, to_compare, home, run_job) if to_compare else None
            name_job, page_job, source_job = (
                pool.submit(ask_reader, reader, run_job, pack_dir) if reader else None for reader in (name_reader, page_reader, source_checker)
            )
            place_jobs = [pool.submit(ask_reader, reader, run_job, pack_dir) for reader in readers]
            beside.start(general_readers)
        general_results = beside.collect(is_waiting=args.no_hurry)
    results = [job.result() for job in place_jobs]
    name_result, page_result, source_result = (job.result() if job else ReaderResult([], "", ()) for job in (name_job, page_job, source_job))
    failures = [
        (f"reader {number} of {len(results)}", result.why_failed, "Its places weren't read.")
        for number, result in enumerate(results, 1)
        if result.findings is None
    ]
    if name_result.findings is None:
        failures.append(("the reader for new names", name_result.why_failed, "The new names weren't checked."))
    if page_result.findings is None:
        failures.append(("the page reader", page_result.why_failed, "The change wasn't checked against the rest of the page."))
    if source_result.findings is None:
        failures.append(("the source checker", source_result.why_failed, "The text wasn't compared with the sources."))
    reasons = [
        f"{who} failed {TRIES_PER_READER} times: {why}. {what_is_missing} Run the same command again once. "
        "If it fails the same way, tell prose_review_system_manager."
        for who, why, what_is_missing in failures
    ]
    conflicts_found = conflicts_job.result() if conflicts_job else ConflictsFound([])

    def label(name: str, found: Sequence[tuple[tuple[int, float], dict[str, Any]]], job: int = 1) -> list[PlacedFinding]:
        return [PlacedFinding(where, name, finding, job) for where, finding in found]

    def place_all(name: str, given: Sequence[ReaderResult]) -> list[PlacedFinding]:
        placed = []
        for job, (share, result) in enumerate(zip(shares, given, strict=True), 1):
            shown_lines = [number for part in share for number in find_shown_lines(part, change)]
            placed += label(name, place_findings(result.findings or [], shown_lines, find_first_heading(share[0], change), change), job)
        return placed

    placed = place_all(PLACE_READER, results)
    # The page reader saw the whole page, but a quote that stands in it twice is meant where the change is.
    page_lines = [*(change.paragraphs[number] for number in change.changed), *range(len(change.lines))]
    first_heading = change.paragraph(change.changed[0]).heading if change.changed else None
    placed += label(PAGE_READER, place_findings(page_result.findings or [], page_lines, first_heading, change))
    placed += place_all(GENERAL_READER, general_results)
    placed += label(NAME_READER, place_name_findings(name_result.findings or [], new_names, change))
    if to_compare:
        for line, finding in list_conflict_findings(conflicts_found, to_compare):
            placed.append(PlacedFinding((line, math.inf), CONFLICT_CHECK, {"section": change.lines[line].heading, **finding}))

    def section_of(finding: PlacedFinding) -> int | None:
        return find_message(finding, change)

    if args.no_hurry:
        joined = join_by_judge(placed, section_of, job_runner=run_job, pack_dir=pack_dir)
    else:
        joined = JudgedFindings(join_by_rule(placed, section_of), 0.0, [])
    warnings += joined.warnings
    list_order = {name: number for number, name in enumerate((PLACE_READER, PAGE_READER, GENERAL_READER, NAME_READER, CONFLICT_CHECK))}
    listed = sorted(joined.findings, key=lambda item: (item.where, list_order[item.reader]))
    findings = [{"id": f"f{number}", **item.finding, "found_by": item.found_by} for number, item in enumerate(listed, 1)]
    plain_text = _plain(checked_text)
    source_findings = list_source_findings(source_result.findings or [], lambda claim: find_quote(claim, plain_text) is not None, len(findings) + 1)
    ran = {
        PLACE_READER: (setup, [PROMPT_FILE, *([ONE_MESSAGE_FILE] if change.messages else []), SETUP_FILE], results),
        PAGE_READER: (page_reader and page_reader.setup, [PAGE_PROMPT_FILE, PAGE_SETUP_FILE], [page_result]),
        NAME_READER: (name_reader and name_reader.setup, [NAMES_PROMPT_FILE, NAMES_SETUP_FILE], [name_result]),
        GENERAL_READER: (
            general_readers and general_readers[0].setup,
            [GENERAL_PROMPT_FILE, *([ONE_MESSAGE_FILE] if change.messages else []), GENERAL_SETUP_FILE],
            general_results,
        ),
        SOURCE_CHECKER: (source_checker and source_checker.setup, [SOURCES_PROMPT_FILE, SOURCES_SETUP_FILE], [source_result]),
    }
    ran = {name: read for name, read in ran.items() if any(result.calls for result in read[2])}
    costs = {name: sum(result.cost_usd for result in given) for name, (_, _, given) in ran.items()}
    if to_compare:
        costs[CONFLICT_CHECK] = conflicts_found.cost_usd
    output["general_prompt_readers"] = {
        "started": sum(bool(result.calls) for result in general_results),
        "answered": sum(result.findings is not None for result in general_results),
    }
    output = {
        "output_state": "error" if reasons else "findings_listed" if findings or source_findings else "clean",
        **({"reasons": reasons} if reasons else {}),
        **output,
        "findings": findings,
        **({"source_findings": source_findings} if source_checker and source_result.findings is not None else {}),
        "cost_usd": round(sum(costs.values()) + joined.cost_usd, 4),
        "cost_usd_by_reader": {name: round(cost, 4) for name, cost in costs.items()},
        **({"repeats_judge_cost_usd": round(joined.cost_usd, 4)} if args.no_hurry else {}),
        "wall_s": round(time.monotonic() - started, 1),
    }
    if has_reader:
        target = ReviewTarget(
            type="google_doc" if doc else "file",
            id=doc.cold_read_snapshot_file.stem if doc else args.file if args.file == "-" else str(Path(args.file).resolve()),
            title=title,
            version=doc.revision_id if doc else None,
            words=sum(len(change.paragraph(number).text.split()) for share in shares for part in share for number in list_marked(part, change)) or None,
        )
        sections = [number for share in shares for number, message in enumerate(change.messages) if change.paragraphs[share[0].start] in message]
        other_cost_usd = conflicts_found.cost_usd + joined.cost_usd
        logged["review_run_id"] = log_without_fail(
            lambda: log_review(listed, placed, source_findings, ran, sections, change, target, home=home, other_cost_usd=other_cost_usd)
        )
    if has_reader and not reasons:
        file = Path(args.file) if args.file and args.file != "-" else None
        if reminder := build_kept_cases_reminder(title, home=home, account=args.account or "claude", doc=args.doc, file=file):
            output["steps_after_the_read"] = reminder
    of_sources = {"sources": [str(source.path) for source in sources], "checked_text": checked_text} if source_checker else {}
    problems = [write_log(output | of_sources, [part for parts in shown for part in parts], home)] if has_reader else []
    if to_compare and conflicts_found.why_failed:
        problems.append(build_failure_warning(conflicts_found, to_compare, [] if doc else list_glossary_files(title, args.file, glossaries)))
    if doc and not reasons:
        problems.append(note_changed_paragraphs_cold_read(doc))
    for warning in filter(None, problems):
        print(f"{TOOL_NAME}: {warning}", file=sys.stderr)
        warnings.append(warning)
    return output


def write_log(output: dict[str, Any], place_texts: list[str], home: Path) -> str | None:
    """Return a warning if the log can't be written."""
    now = datetime.now(UTC)
    log = {"time_utc": now.isoformat(timespec="seconds"), **output, "place_texts": place_texts}
    try:
        write_file_atomically(home / LOG_FOLDER / f"{now:%Y-%m-%dT%H%M%S.%fZ}.json", json.dumps(log, indent=1, ensure_ascii=False) + "\n", 0o600)
    except OSError as error:
        return f"the log of this run couldn't be written: {error}. The result is complete, so there is nothing to do."
    return None


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Exit 0 if every AI reader of the change answered and found no problem, or a doc needs no read, 1 if one found a problem or a doc needs a read of the whole page, 2 if anything failed.\n\n"
        + (__doc__ or ""),
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--doc", metavar="DOC", help="a Google Doc, by ID, URL or title: read what changed in it since a reader last saw it")
    source.add_argument("--file", metavar="NEW", help="a UTF-8 file with the text as it will be, or - for stdin")
    parser.add_argument("--account", metavar="ACCOUNT", help="for --doc: the Google account that reads the doc: claude, codex or agy (default: claude)")
    parser.add_argument("--old_file", metavar="OLD", help="a UTF-8 file with the text as it was, or - for stdin (default: all of NEW counts as changed)")
    parser.add_argument(
        "--title",
        help="the page's title, for the reader (default: NEW's file name without .md). For a draft of a Google Doc, or its export under another name, such as "
        "SKILL.md, give the doc's whole title: the cases kept for a text that once misled an agent are found only by it",
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        metavar="FILE",
        help="with --file: UTF-8 files that the text goes by, such as a file of results. One more reader compares what the text claims with them. It misses more "
        "than half of the mistakes that can be seen from the sources, so no finding doesn't mean that all is right",
    )
    parser.add_argument(
        "--no_hurry",
        action="store_true",
        help="wait for every general_prompt_reader, and have an AI judge join the findings that are the same problem. For a program for which nobody waits",
    )
    parser.add_argument("--dry_run", action="store_true", help="count what would be read; run no reader and write nothing")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    home: Path | None = None,
    repo: Path = REPO_ROOT,
    runner: Runner = subprocess.run,
    job_runner: JobRunner | None = None,
) -> int:
    """job_runner: stands in for run_mini_agent_job."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.doc and (args.old_file or args.title):
        parser.error("--doc takes no --old_file and no --title: the doc has its title, and its cold_read_snapshot has the old text")
    if args.sources and (args.doc or "-" in args.sources):
        parser.error("--sources goes only with --file, and each source is a file, not -")
    if args.account and not args.doc:
        parser.error("--account goes only with --doc")
    if args.file and args.file == args.old_file == "-":
        parser.error("--file and --old_file can't both be -, because there is only one stdin")
    warnings: list[str] = []
    logged: dict[str, str | None] = {}
    try:
        output = read_change(
            args, stdin=stdin or sys.stdin, home=home or Path.home(), repo=repo, runner=runner, job_runner=job_runner, warnings=warnings, logged=logged
        )
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [str(error) if isinstance(error, ValueError) else f"unexpected {type(error).__name__}: {error}"]}
    output |= logged
    if warnings:
        output["warnings"] = warnings
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: {COMMAND}", file=sys.stderr)
    sys.exit(2)
