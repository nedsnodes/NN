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
for contradictions between the change and the rest of it. If the page's title ends in __contract, contract_promise_checker also gets the whole
page, and the subsystem's design, and looks for changed promises that would lead a coder or a tester wrong. That takes some minutes.
The page's header is left out. If the page is one of NN's glossaries, glossary_conflict_check compares its changed entries with all
entries of all glossaries.
--doc reads what has changed in a Google Doc since a reader last saw it. If that is more than 100 words since the last read of the whole
page, or if the doc has had none, it runs no reader and gives the command for a read of the whole page. But of a contract that has had a
read, it reads the changed paragraphs also after more than 100 changed words. After its read, it notes in the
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
import math
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any, TextIO

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    JobRunner,
    read_mini_agent_setup,
    run_mini_agent_job,
)
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.prompt_file__common import read_prompt_file
from nn.common.review_results_log__common import ReviewTarget
from nn.pinfo.prose_review.changed_paragraphs_cold_read.changed_entries_compare import (
    ConflictsFound,
    EntriesToCompare,
    build_failure_warning,
    compare_changed_entries,
    find_entries_to_compare,
    list_conflict_findings,
    list_glossary_files,
)
from nn.pinfo.prose_review.changed_paragraphs_cold_read.changed_paragraphs_log import log_review, write_log
from nn.pinfo.prose_review.changed_paragraphs_cold_read.contract_promise_checker import PROMPT_FILE as PROMISES_PROMPT_FILE
from nn.pinfo.prose_review.changed_paragraphs_cold_read.contract_promise_checker import SETUP_FILE as PROMISES_SETUP_FILE
from nn.pinfo.prose_review.changed_paragraphs_cold_read.contract_promise_checker import build_contract_promise_checker, read_design
from nn.pinfo.prose_review.changed_paragraphs_cold_read.doc_changed_paragraphs import NN_GDOCS, DocChange, note_changed_paragraphs_cold_read, read_doc_change
from nn.pinfo.prose_review.changed_paragraphs_cold_read.name_reader import (
    NAMES_PROMPT_FILE,
    NAMES_SETUP_FILE,
    build_name_reader,
    find_new_names_of,
    place_name_findings,
)
from nn.pinfo.prose_review.changed_paragraphs_cold_read.page_reader import PAGE_PROMPT_FILE, PAGE_SETUP_FILE, build_page_reader, needs_page_reader
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_join import (
    CONFLICT_CHECK,
    CONTRACT_CHECKER,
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
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_place import find_message, find_quote, place_findings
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
from nn.pinfo.prose_review.changed_paragraphs_cold_read.text_change_find import (
    find_change,
    find_changed_messages,
    find_first_heading,
    find_shown_lines,
    group_in_places,
    list_marked,
    share_out,
    show_part,
    show_plainly,
    split_into_messages,
    split_place,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_doc import CONTRACT_ENDING
from nn.pinfo.prose_review.cold_read.run_cold_read.finding_repeats__common import read_judge_prompt
from nn.pinfo.prose_review.cold_read.run_cold_read.kept_cases_reminder_build import build_kept_cases_reminder
from nn.pinfo.prose_review.cold_read.run_cold_read.message_sections__common import ONE_MESSAGE_FILE, is_file_of_messages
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
    log_without_fail,
)

TOOL_NAME = "changed_paragraphs_cold_read"
COMMAND = f"uv run python -m nn.pinfo.prose_review.{TOOL_NAME}"
SETUP_FILE = Path(__file__).with_name("changed_paragraphs_cold_read__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_cold_read__prompt.md")
GENERAL_SETUP_FILE = Path(__file__).with_name("changed_paragraphs_general_prompt__mini_agent_setup.json")
GENERAL_PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_general_prompt__prompt.md")
REPO_ROOT = Path(__file__).resolve().parents[5]
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
PROBLEMS_PER_READER = 3
EXIT_CODES = {"clean": 0, "current": 0, "exempt": 0, "findings_listed": 1, "whole_read_due": 1}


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

    def warn(warning: str) -> None:
        print(f"{TOOL_NAME}: {warning}", file=sys.stderr)
        warnings.append(warning)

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
    readers, general_readers, name_reader, page_reader, contract_checker, new_names = [], [], None, None, None, []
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
        if has_page_reader and title.endswith(CONTRACT_ENDING):
            design, warning = read_design(title, text, doc, args.account or "claude", runner=runner, nn_gdocs_bin=home / NN_GDOCS)
            if warning:
                warn(warning)
            contract_checker = build_contract_promise_checker(title, change, design, pack)
        to_compare = find_entries_to_compare(title, text, doc, change, glossaries)
        if shares and (new_names := find_new_names_of(change, old, [glossary.text for glossary in glossaries], repo, runner, warnings)):
            name_reader = build_name_reader(new_names, title, [part for share in shares for part in share], change, REPO_ROOT)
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
        "contract_promise_checker": contract_checker is not None,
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
            # These five first, so that they don't wait for a thread.
            conflicts_job = pool.submit(compare_changed_entries, to_compare, home, run_job) if to_compare else None
            name_job, page_job, contract_job, source_job = (
                pool.submit(ask_reader, reader, run_job, pack_dir) if reader else None
                for reader in (name_reader, page_reader, contract_checker, source_checker)
            )
            place_jobs = [pool.submit(ask_reader, reader, run_job, pack_dir) for reader in readers]
            beside.start(general_readers)
        general_results = beside.collect(is_waiting=args.no_hurry)
    results = [job.result() for job in place_jobs]
    name_result, page_result, contract_result, source_result = (
        job.result() if job else ReaderResult([], "", ()) for job in (name_job, page_job, contract_job, source_job)
    )
    failures = [
        (f"reader {number} of {len(results)}", result.why_failed, "Its places weren't read.")
        for number, result in enumerate(results, 1)
        if result.findings is None
    ]
    if name_result.findings is None:
        failures.append(("the reader for new names", name_result.why_failed, "The new names weren't checked."))
    if page_result.findings is None:
        failures.append(("the page reader", page_result.why_failed, "The change wasn't checked against the rest of the page."))
    if contract_result.findings is None:
        failures.append((CONTRACT_CHECKER, contract_result.why_failed, "The changed promises weren't checked."))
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
    promises = contract_result.findings or []
    placed_promises = label(CONTRACT_CHECKER, place_findings(promises, page_lines, first_heading, change))
    placed += [replace(item, severity=promise["kind"]) for item, promise in zip(placed_promises, promises, strict=True)]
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
    list_order = {name: number for number, name in enumerate((PLACE_READER, PAGE_READER, CONTRACT_CHECKER, GENERAL_READER, NAME_READER, CONFLICT_CHECK))}
    listed = sorted(joined.findings, key=lambda item: (item.where, list_order[item.reader]))
    findings = [{"id": f"f{number}", **item.finding, "found_by": item.found_by} for number, item in enumerate(listed, 1)]
    plain_text = show_plainly(checked_text)
    source_findings = list_source_findings(source_result.findings or [], lambda claim: find_quote(claim, plain_text) is not None, len(findings) + 1)
    ran = {
        PLACE_READER: (setup, [PROMPT_FILE, *([ONE_MESSAGE_FILE] if change.messages else []), SETUP_FILE], results),
        PAGE_READER: (page_reader and page_reader.setup, [PAGE_PROMPT_FILE, PAGE_SETUP_FILE], [page_result]),
        CONTRACT_CHECKER: (contract_checker and contract_checker.setup, [PROMISES_PROMPT_FILE, PROMISES_SETUP_FILE], [contract_result]),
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
        problems.append(build_failure_warning(conflicts_found, to_compare, [] if doc else list_glossary_files(title, args.file, glossaries, REPO_ROOT)))
    if doc and not reasons:
        problems.append(note_changed_paragraphs_cold_read(doc))
    for warning in filter(None, problems):
        warn(warning)
    return output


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
