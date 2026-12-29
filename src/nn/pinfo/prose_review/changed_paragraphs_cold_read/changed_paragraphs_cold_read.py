"""Cold-read a change before it goes into its page, or a short text that belongs to no page, such as a chat reply.

Usage:
    uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --file NEW [--old_file OLD] [--title TITLE] [--dry_run]

Fresh AI readers see each changed paragraph with the one above and the one below, its section heading, the page's title and
NN_glossary (live from its Google Doc if it can be read), and nothing else. They report where a careful reader could take a wrong meaning or do the wrong thing. A
paragraph is a line with a letter or digit. Without --old_file, every paragraph counts as changed. The page's header is left out.
To compare a file with its version on main:
    git show origin/main:PATH | uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --file PATH --old_file -
This doesn't replace run_cold_read, which reads a whole page. prose_review__contract, section 5, says the rest.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import read_mini_agent_setup, run_mini_agent_job
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ANCHOR_TRIM
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import find_header
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import FENCED_BLOCK, HEADING_MARK, usable_findings
from nn.pinfo.prose_review.glossary_read__common import Runner, build_glossary_pack, read_glossary

TOOL_NAME = "changed_paragraphs_cold_read"
COMMAND = f"uv run python -m nn.pinfo.prose_review.{TOOL_NAME}"
SETUP_FILE = Path(__file__).with_name("changed_paragraphs_cold_read__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_cold_read__prompt.md")
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
LOG_FOLDER = Path(".local/state/NN_logs/pinfo/prose_review/changed_paragraphs_cold_read")  # in the home folder
WORDS_PER_READER = 400
PROBLEMS_PER_READER = 3
READERS_AT_ONCE = 10
TRIES_PER_READER = 2
CHANGED_MARK = ">>> "
EXIT_CODES = {"clean": 0, "findings_listed": 1}

CODE_BLOCK = re.compile(FENCED_BLOCK, re.MULTILINE)
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
# Bold and italics with no other inside: taken out again and again, they go from the inside out. An underscore inside a name is no mark.
EMPHASIS = re.compile(
    r"(?<!\\)(\*{1,3})(?=\S)((?:[^*]|(?<=\s)\*(?=\s)|(?<=\\)\*)+)(?<=[^\s\\])\1"
    r"|(?<![\w\\])(_{1,3})(?=\S)((?:[^_]|(?<=\w)_(?=\w)|(?<=\\)_)+)(?<=[^\s\\])\3(?!\w)"
)
LIST_AND_HEADING_MARKS = re.compile(r"^(?:(?:[-*+]|\d+\\?[.)])\s+)*(?:#{1,6}\s+)?")  # an exported doc has 3\. for a list item's number
IN_CODE = "\0"  # stands for a character, or a whole code span, in which no Markdown mark counts

JobRunner = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class Line:
    """A line that isn't blank. It is a paragraph if it has words."""

    text: str
    words: str  # what is compared with the old text; empty if the line holds no letter or digit
    heading: str | None  # the nearest one at or above this line


@dataclass(frozen=True)
class ReaderResult:
    findings: list[dict[str, Any]] | None  # None if the reader failed
    why_failed: str
    cost_usd: float


# --- The text ---


def list_lines(text: str) -> list[Line]:
    """The text's lines that aren't blank, without those of its header."""
    without_code = CODE_BLOCK.sub(lambda block: re.sub(r"\S", IN_CODE, block[0]), text)
    lines, heading = [], None
    for line, marked in zip(text.splitlines(), without_code.splitlines(), strict=True):
        if not line.strip():
            continue
        in_code = IN_CODE in marked
        if not in_code and HEADING_MARK.match(line):
            heading = HEADING_MARK.sub("", line).strip()
        lines.append(Line(line.rstrip(), _words_to_compare(line, in_code), heading))
    header = (find_header(text) or "").splitlines()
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

    def paragraph(self, number: int) -> Line:
        return self.lines[self.paragraphs[number]]


def find_change(new: str, old: str | None) -> Change:
    lines = list_lines(new)
    paragraphs = [number for number, line in enumerate(lines) if line.words]
    copies = Counter(line.words for line in lines)
    old_copies = Counter(line.words for line in list_lines(old or ""))
    changed = [number for number, line in enumerate(paragraphs) if copies[lines[line].words] > old_copies[lines[line].words]]
    return Change(lines, paragraphs, changed)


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


def find_shown_lines(part: range, change: Change) -> range:
    """The numbers of the lines that a reader sees: the part, with the paragraph above and the one below."""
    first, last = max(0, part.start - 1), min(len(change.paragraphs) - 1, part.stop)
    return range(change.paragraphs[first], change.paragraphs[last] + 1)


def find_first_heading(part: range, change: Change) -> str | None:
    return next(change.paragraph(number).heading for number in part if number in change.changed)


def show_part(part: range, change: Change) -> str:
    """The prompt was tested with this layout. Only the part's own changes are marked, so that two readers don't report the same one."""
    marked = {change.paragraphs[number] for number in part if number in change.changed}
    lines = [f"{CHANGED_MARK if number in marked else ''}{change.lines[number].text}" for number in find_shown_lines(part, change)]
    return "\n".join([f"--- Section: {find_first_heading(part, change) or '(top of the page)'} ---", *lines])


# --- The readers ---


def ask_reader(ask: Callable[[], dict[str, Any]]) -> ReaderResult:
    why, cost_usd = "", 0.0
    for _ in range(TRIES_PER_READER):
        record = ask()
        cost_usd += record.get("cost_usd") or 0.0
        if record.get("output_state") == "unparsed_answer":
            why = "its reply held no JSON object with an output_state"
        elif record.get("output_state") != "answered":
            why = "; ".join(record.get("reasons") or []) or f"it ended as {record.get('output_state')}"
        elif record["answer"].get("output_state") != "answered":
            why = f"its answer has output_state {record['answer'].get('output_state')}, not answered"
        elif (findings := usable_findings(record["answer"])) is None:
            why = "its answer has no list of findings that each have a problem"
        else:
            return ReaderResult(findings, "", cost_usd)
    return ReaderResult(None, why, cost_usd)


def _plain(text: str) -> str:
    """In one line and without the marks of changed paragraphs, as a reader may quote it."""
    return " ".join(text.replace(CHANGED_MARK, "").split())


def place_findings(findings: Sequence[dict[str, Any]], share: Sequence[range], change: Change) -> list[tuple[tuple[int, float], dict[str, Any]]]:
    """A reader's findings, each with the line and the place in it where its quote starts, or a place after the reader's last line."""
    shown = [number for part in share for number in find_shown_lines(part, change)]
    text, starts = "", []
    for number in shown:
        starts.append(len(text))
        text += _plain(change.lines[number].text) + " "
    placed = []
    for finding in findings:
        anchor = finding["anchor"] if isinstance(finding.get("anchor"), str) else None
        whole_quote = _plain(anchor or "")  # tried first, because its last dot can tell it from an earlier place
        quote = next((quote for quote in (whole_quote, whole_quote.strip(ANCHOR_TRIM)) if quote and quote in text), None)
        if quote:
            index = bisect.bisect_right(starts, text.index(quote)) - 1
            where, section = (shown[index], text.index(quote) - starts[index]), change.lines[shown[index]].heading
        else:
            where, section = (shown[-1], math.inf), find_first_heading(share[0], change)
        placed.append((where, {"section": section, "anchor": anchor, "problem": finding["problem"].strip(), "anchor_found": quote is not None}))
    return placed


def list_findings(shares: Sequence[Sequence[range]], results: Sequence[ReaderResult], change: Change) -> list[dict[str, Any]]:
    """The findings of the readers that answered, in the order of the text."""
    placed = [item for share, result in zip(shares, results, strict=True) for item in place_findings(result.findings or [], share, change)]
    return [finding for _, finding in sorted(placed, key=lambda item: item[0])]


# --- The command ---


def read_text(source: str, stdin: TextIO) -> str:
    try:
        return stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"can't read {'stdin' if source == '-' else source}: {error}. Give a text file in UTF-8.") from error


def read_change(args: argparse.Namespace, *, stdin: TextIO, home: Path, runner: Runner, job_runner: JobRunner, warnings: list[str]) -> dict[str, Any]:
    started = time.monotonic()
    text = read_text(args.file, stdin)
    if not text.strip():
        raise ValueError(f"{'stdin' if args.file == '-' else args.file} has no text, so there is nothing to read.")
    change = find_change(text, read_text(args.old_file, stdin) if args.old_file else None)
    places = group_in_places(change.changed)
    shares = share_out([part for place in places for part in split_place(place, change)], change)
    shown = [[show_part(part, change) for part in share] for share in shares]
    setup = read_mini_agent_setup(SETUP_FILE)
    title = args.title or ("text from stdin" if args.file == "-" else Path(args.file).name.removesuffix(".md"))
    briefs = [read_prompt_file(PROMPT_FILE, n=PROBLEMS_PER_READER, title=title, places="\n\n".join(parts)) for parts in shown]
    output = {"title": title, "model": setup.model, "changed_paragraphs": len(change.changed), "places": len(places), "readers": len(shares)}
    if shares:
        pack = build_glossary_pack(setup, read_glossary(TOOL_NAME, account="claude", nn_gdocs=home / NN_GDOCS, runner=runner, warnings=warnings))
    if args.dry_run:
        return {"output_state": "clean", "dry_run": True, **output}

    def ask(brief: str) -> dict[str, Any]:
        try:
            with tempfile.TemporaryDirectory(prefix="nn_changed_paragraphs_cold_read_") as empty:
                return job_runner(setup, pack, brief, cwd=Path(empty), pack_dir=home / PACK_FOLDER)
        except OSError as error:  # such as a full /tmp; the other readers' findings must not be lost with this one's
            return {"output_state": "error", "reasons": [f"it couldn't start: {error}"]}

    with ThreadPoolExecutor(max_workers=READERS_AT_ONCE) as pool:
        results = list(pool.map(lambda brief: ask_reader(lambda: ask(brief)), briefs))
    reasons = [
        f"reader {number} of {len(results)} failed {TRIES_PER_READER} times: {result.why_failed}. Its places weren't read. Run the same command again once. "
        "If it fails the same way, tell prose_review_system_manager."
        for number, result in enumerate(results, 1)
        if result.findings is None
    ]
    findings = list_findings(shares, results, change)
    output = {
        "output_state": "error" if reasons else "findings_listed" if findings else "clean",
        **({"reasons": reasons} if reasons else {}),
        **output,
        "findings": findings,
        "cost_usd": round(sum((result.cost_usd for result in results), 0.0), 4),
        "wall_s": round(time.monotonic() - started, 1),
    }
    if shares and (warning := write_log(output, [part for parts in shown for part in parts], home)):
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
        description="Exit 0 if every AI reader of the change answered and found no problem, 1 if one found a problem, 2 if anything failed.\n\n"
        + (__doc__ or ""),
    )
    parser.add_argument("--file", required=True, metavar="NEW", help="a UTF-8 file with the text as it will be, or - for stdin")
    parser.add_argument("--old_file", metavar="OLD", help="a UTF-8 file with the text as it was, or - for stdin (default: all of NEW counts as changed)")
    parser.add_argument("--title", help="the page's title, for the reader (default: NEW's file name without .md)")
    parser.add_argument("--dry_run", action="store_true", help="count what would be read; run no reader and write no log")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    home: Path | None = None,
    runner: Runner = subprocess.run,
    job_runner: JobRunner = run_mini_agent_job,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.file == args.old_file == "-":
        parser.error("--file and --old_file can't both be -, because there is only one stdin")
    warnings: list[str] = []
    try:
        output = read_change(args, stdin=stdin or sys.stdin, home=home or Path.home(), runner=runner, job_runner=job_runner, warnings=warnings)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [str(error) if isinstance(error, ValueError) else f"unexpected {type(error).__name__}: {error}"]}
    if warnings:
        output["warnings"] = warnings
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: {COMMAND}", file=sys.stderr)
    sys.exit(2)
