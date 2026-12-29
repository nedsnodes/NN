"""Compare the entries of NN's glossaries with each other. Exit 0 if it found no conflict, 1 if conflicts are listed, 2 if it could not tell.

Usage:
    uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_conflict_check [--file FILE ...] [--term TERM ...] [--dry_run]

A mini-agent reads all entries at once and lists the pairs that conflict:
    two_meanings     one word stands for two things
    same_thing       two words stand for one thing
    contradiction    both entries can't be true, or a case fits both although only one may apply
    easily_confused  an agent would take one for the other and do something wrong
Without --file it reads all of NN's glossaries from their Google Docs, as if every pending suggestion were accepted. With --file it reads
the files instead, all together, one glossary in each. --term compares only that term, with all others: use it for a term
that you add or change. A mini-agent that fails or gives no usable answer is started once more. The findings are advice:
read both entries before you change one. In a test, a run missed about a third of the known conflicts, so clean is no proof. A run takes about a minute and costs about $0.20 at list prices.
The output is one JSON object. Its conflicts have a verdict, the two entries with their names, place (glossary and
section) and meaning, what_goes_wrong and fix, which call each entry by its first name, with its place if several entries have that name. own_terms counts the terms of each section, without #tags, $states and
file subtypes. cost_usd is null if the cost of a try isn't known, as after a timeout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, read_mini_agent_setup, run_mini_agent_job
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.glossaries.glossary_conflict_check.glossary_entries import GlossaryEntry, read_entries
from nn.pinfo.prose_review.glossary_read__common import read_all_glossaries

TOOL_NAME = "glossary_conflict_check"
FOLDER = Path(__file__).parent
SETUP_FILE = FOLDER / "glossary_conflict_check__mini_agent_setup.json"
PROMPT_FILE = FOLDER / "glossary_conflict_check__prompt.md"
SYSTEM_PROMPT_FILE = FOLDER / "glossary_conflict_check_judge__prompt.md"
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
TRIES = 2
VERDICTS = ("two_meanings", "same_thing", "contradiction", "easily_confused")
ENTRY_ID = re.compile(r"\be\d+\b")  # as build_brief writes it
EXIT_CODES = {"clean": 0, "planned": 0, "conflicts_listed": 1}

JobRunner = Callable[..., dict[str, Any]]
Pair = tuple[GlossaryEntry, GlossaryEntry]


class ConflictCheckError(Exception):
    """The check can't run; the message says why, and what to do."""


class UnusableAnswerError(ValueError):
    """The mini-agent's answer doesn't have the form that the prompt asks for; the message says where."""


@dataclass(frozen=True)
class Conflict:
    pair: Pair
    verdict: str
    what_goes_wrong: str
    fix: str


def find_entries(terms: Sequence[str], entries: Sequence[GlossaryEntry]) -> set[int]:
    """The numbers of all entries with one of these names."""
    if unknown := [term for term in terms if not any(term in entry.names for entry in entries)]:
        raise ConflictCheckError(f"no entry is named {', '.join(unknown)}. Write each term exactly as its row does, with its #, $ or __.")
    return {entry.number for entry in entries if any(term in entry.names for term in terms)}


def build_brief(entries: Sequence[GlossaryEntry], only: Collection[int] | None) -> str:
    """only: the numbers of the entries whose conflicts are wanted; None for all."""
    shown = [f"e{e.number}: {json.dumps({'names': e.names, 'glossary': e.place, 'meaning': e.meaning}, ensure_ascii=False)}" for e in entries]
    scope = "Compare each entry with all others."
    if only is not None:
        scope = f"Compare {', '.join(f'e{number}' for number in sorted(only))} with every other entry, and report only pairs that hold one of these."
    return read_prompt_file(PROMPT_FILE, scope=scope, entries="\n".join(shown))


def replace_IDs(text: str, entries: Sequence[GlossaryEntry]) -> str:
    """The text with the first name of an entry in place of its ID, which only the brief explains. If several entries have that name, its place follows."""
    count = Counter(name for entry in entries for name in set(entry.names))
    shown = {f"e{e.number}": e.names[0] if count[e.names[0]] == 1 else f"{e.names[0]} ({e.place})" for e in entries}
    for entry in entries:  # the mini-agent may write the name beside the ID: e5 (NAME) or NAME (e5)
        id_, name = f"e{entry.number}", entry.names[0]
        text = text.replace(f"{name} ({id_})", id_).replace(f"{id_} ({name})", id_)
    return ENTRY_ID.sub(lambda match: shown.get(match[0], match[0]), text)


def read_answer(record: dict[str, Any], entries: Sequence[GlossaryEntry], only: Collection[int] | None) -> list[Conflict]:
    """The conflicts that the mini-agent lists; raise UnusableAnswerError if one of them hasn't the form that the prompt asks for."""
    answer = record.get("answer")
    if record.get("output_state") != "answered" or not isinstance(answer, dict):
        if record.get("output_state") == "unparsed_answer":  # its reasons tell the caller to change the brief, which only this tool writes
            raise UnusableAnswerError("its reply held no JSON object with an output_state")
        raise UnusableAnswerError("; ".join(record.get("reasons") or []) or f"it ended as {record.get('output_state')}")
    if answer.get("output_state") != "answered":
        raise UnusableAnswerError(f"its answer has the output_state {answer.get('output_state')}, not answered")
    items = answer.get("conflicts")
    if not isinstance(items, list):
        raise UnusableAnswerError("its answer has no list conflicts")
    by_id = {f"e{entry.number}": entry for entry in entries}
    conflicts = []
    for item in items:
        ids = item.get("pair") if isinstance(item, dict) else None
        if not isinstance(ids, list) or len(ids) != 2 or ids[0] == ids[1] or not all(isinstance(id_, str) and id_ in by_id for id_ in ids):
            raise UnusableAnswerError(f"a conflict needs the IDs of two entries in pair, got {ids}")
        if item.get("verdict") not in VERDICTS or not all(isinstance(item.get(field), str) and item[field].strip() for field in ("what_goes_wrong", "fix")):
            raise UnusableAnswerError(f"its conflict {ids} needs a verdict from {', '.join(VERDICTS)}, and a text in what_goes_wrong and fix")
        a, b = by_id[ids[0]], by_id[ids[1]]
        if only is None or not {a.number, b.number}.isdisjoint(only):
            conflicts.append(Conflict((a, b), item["verdict"], replace_IDs(item["what_goes_wrong"], entries), replace_IDs(item["fix"], entries)))
    return conflicts


def find_conflicts(
    entries: Sequence[GlossaryEntry], only: Collection[int] | None, setup: MiniAgentSetup, home: Path, job_runner: JobRunner
) -> tuple[list[Conflict] | None, float | None, str]:
    """(the conflicts, or None if no try gave a usable answer; what the tries cost, or None if that isn't known of each; why the last one failed)."""
    text = read_prompt_file(SYSTEM_PROMPT_FILE) + "\n"
    pack = MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
    brief, failure = build_brief(entries, only), ""
    cost: float | None = 0.0
    for _ in range(TRIES):
        with tempfile.TemporaryDirectory(prefix="nn_glossary_conflict_check_") as empty:
            record = job_runner(setup, pack, brief, cwd=Path(empty), pack_dir=home / PACK_FOLDER)
        price = record.get("cost_usd")  # a run that timed out has none
        cost = None if cost is None or price is None else cost + price
        try:
            return read_answer(record, entries, only), cost, ""
        except UnusableAnswerError as error:
            failure = str(error)
    return None, cost, failure


def count_own_terms(entries: Sequence[GlossaryEntry]) -> dict[str, int]:
    """For each section, how many terms it has that are no #tag, $state or file subtype: from five, a subsystem gets a glossary of its own (glossaries__AA)."""
    return dict(Counter(entry.place for entry in entries if not entry.names[0].startswith(("#", "$", "__"))))


def show_conflict(conflict: Conflict) -> dict[str, Any]:
    entries = [{"names": list(entry.names), "place": entry.place, "meaning": entry.meaning} for entry in conflict.pair]
    return {"verdict": conflict.verdict, "entries": entries, "what_goes_wrong": conflict.what_goes_wrong, "fix": conflict.fix}


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(tool_name=TOOL_NAME, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", action="append", default=[], help="a glossary to read instead of NN's, or - for stdin; repeat for several")
    parser.add_argument("--term", action="append", default=[], help="compare only this term, as its row writes it; repeat for several")
    parser.add_argument("--dry_run", action="store_true", help="only count the entries, and run no mini-agent")
    return parser


def _run(
    args: argparse.Namespace,
    *,
    stdin: TextIO,
    home: Path,
    repo: Path | None,
    runner: Callable[..., subprocess.CompletedProcess],
    job_runner: JobRunner,
    warnings: list[str],
) -> dict[str, Any]:
    if args.file:
        glossaries = [("stdin", stdin.read()) if file == "-" else (Path(file).stem, Path(file).read_text(encoding="utf-8")) for file in args.file]
    else:
        read = read_all_glossaries(TOOL_NAME, account="claude", nn_gdocs=home / NN_GDOCS, home=home, runner=runner, warnings=warnings, repo=repo)
        glossaries = [(glossary.name, glossary.text) for glossary in read]
    entries = read_entries(glossaries)
    if empty := [name for name, _ in glossaries if not any(entry.glossary == name for entry in entries)]:
        raise ConflictCheckError(f"no row of a term in {', '.join(empty)}. A row is a line such as | TERM | MEANING |.")
    only = find_entries(args.term, entries) if args.term else None
    if args.dry_run:
        return {"output_state": "planned", "entries": len(entries), "own_terms": count_own_terms(entries), "dry_run": True, "warnings": warnings}
    conflicts, cost, failure = find_conflicts(entries, only, read_mini_agent_setup(SETUP_FILE), home, job_runner)
    result = {"entries": len(entries), "own_terms": count_own_terms(entries), "cost_usd": None if cost is None else round(cost, 4), "warnings": warnings}
    if conflicts is None:
        reason = f"the mini-agent gave no usable answer in {TRIES} tries: {failure}. Run the same command again once. If it fails the same way, tell glossaries_manager."
        return {"output_state": "error", **result, "reasons": [reason]}
    shown = [show_conflict(conflict) for conflict in sorted(conflicts, key=lambda conflict: VERDICTS.index(conflict.verdict))]
    return {"output_state": "conflicts_listed" if shown else "clean", **result, "conflicts": shown}


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    home: Path | None = None,
    repo: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    job_runner: JobRunner = run_mini_agent_job,
) -> int:
    """repo: the checkout with the list of glossaries and their files, by default this one."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.file.count("-") > 1:
        parser.error("--file - can be given only once, because there is only one stdin")
    warnings: list[str] = []
    try:
        output = _run(args, stdin=stdin or sys.stdin, home=home or Path.home(), repo=repo, runner=runner, job_runner=job_runner, warnings=warnings)
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "reasons": [str(error) or type(error).__name__], "warnings": warnings}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run --project ~/NN python -m nn.pinfo.glossaries.{TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
