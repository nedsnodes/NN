"""Compare the entries of NN's glossaries with each other. Exit 0 if no pair conflicts, 1 if conflicts are listed, 2 if it could not tell.

Usage:
    uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_conflict_check [--file FILE ...] [--term TERM ...] [--dry_run]

Code picks the pairs of entries whose names or words are alike, and a mini-agent judges each pair:
    two_meanings     one word stands for two things
    same_thing       two words stand for one thing
    contradiction    both entries can't be true, or a case fits both although only one may apply
    easily_confused  an agent would take one for the other and do something wrong
Without --file it reads NN_glossary from its Google Doc, as if every pending suggestion were accepted. With --file it reads
the files instead, all together, one glossary in each. --term compares only that term, with all others: use it for a term
that you add or change. The findings are advice: read both entries before you change one.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, read_mini_agent_setup, run_mini_agent_job
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.glossaries.glossary_conflict_check.entry_pairs_pick import pick_pairs
from nn.pinfo.glossaries.glossary_conflict_check.glossary_entries import GlossaryEntry, read_entries
from nn.pinfo.prose_review.glossary_read__common import read_glossary

TOOL_NAME = "glossary_conflict_check"
FOLDER = Path(__file__).parent
SETUP_FILE = FOLDER / "glossary_conflict_check__mini_agent_setup.json"
PROMPT_FILE = FOLDER / "glossary_conflict_check__prompt.md"
SYSTEM_PROMPT_FILE = FOLDER / "glossary_conflict_check_judge__prompt.md"
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
PAIRS_FOR_ONE_JUDGE = 35
JUDGES_AT_ONCE = 10
TRIES = 2
VERDICTS = ("two_meanings", "same_thing", "contradiction", "easily_confused")
EXIT_CODES = {"clean": 0, "planned": 0, "conflicts_listed": 1}

JobRunner = Callable[..., dict[str, Any]]
Pair = tuple[GlossaryEntry, GlossaryEntry]


class ConflictCheckError(Exception):
    """The check can't run; the message says why, and what to do."""


class UnusableAnswerError(ValueError):
    """A judge's answer doesn't have the form that the prompt asks for; the message says where."""


@dataclass(frozen=True)
class Conflict:
    pair: Pair
    verdict: str
    what_goes_wrong: str
    fix: str


@dataclass(frozen=True)
class JudgedPart:
    conflicts: list[Conflict]
    cost_usd: float
    failure: str | None = None


def find_entries(terms: Sequence[str], entries: Sequence[GlossaryEntry]) -> set[int]:
    """The numbers of all entries with one of these names."""
    if unknown := [term for term in terms if not any(term in entry.names for entry in entries)]:
        raise ConflictCheckError(f"no entry is named {', '.join(unknown)}. Write each term exactly as its row does, with its #, $ or __.")
    return {entry.number for entry in entries if any(term in entry.names for term in terms)}


def split_pairs(pairs: Sequence[Pair]) -> list[list[Pair]]:
    """Parts for one judge each. Pairs with the same entry stay together, so that a judge gets few entries and sees each one's neighbours."""
    ordered = sorted(pairs, key=lambda pair: (pair[0].number, pair[1].number))
    return [ordered[start : start + PAIRS_FOR_ONE_JUDGE] for start in range(0, len(ordered), PAIRS_FOR_ONE_JUDGE)]


def build_brief(pairs: Sequence[Pair]) -> str:
    entries = sorted({entry for pair in pairs for entry in pair}, key=lambda entry: entry.number)
    shown = [f"e{e.number}: {json.dumps({'names': e.names, 'glossary': e.place, 'meaning': e.meaning}, ensure_ascii=False)}" for e in entries]
    asked = [f"p{number}: e{a.number} ({a.names[0]}) and e{b.number} ({b.names[0]})" for number, (a, b) in enumerate(pairs, 1)]
    return read_prompt_file(PROMPT_FILE, entries="\n".join(shown), pairs="\n".join(asked))


def read_answer(record: dict[str, Any], pairs: Sequence[Pair]) -> list[Conflict]:
    """The conflicts that a judge lists; raise UnusableAnswerError unless it gave each pair one verdict."""
    answer = record.get("answer")
    if record.get("output_state") != "answered" or not isinstance(answer, dict):
        raise UnusableAnswerError("; ".join(record.get("reasons") or []) or f"it ended as {record.get('output_state')}")
    fine, conflicts = answer.get("fine"), answer.get("conflicts")
    if not isinstance(fine, list) or not isinstance(conflicts, list) or not all(isinstance(item, dict) for item in conflicts):
        raise UnusableAnswerError("its answer has no lists fine and conflicts")
    by_id = {f"p{number}": pair for number, pair in enumerate(pairs, 1)}
    counts = Counter(str(id_) for id_ in [*fine, *(item.get("pair") for item in conflicts)])
    if wrong := [id_ for id_ in dict.fromkeys([*by_id, *counts]) if counts[id_] != 1 or id_ not in by_id]:
        raise UnusableAnswerError(f"its answer leaves out, repeats or invents {', '.join(wrong)}")
    for item in conflicts:
        if item.get("verdict") not in VERDICTS or not all(isinstance(item.get(field), str) and item[field].strip() for field in ("what_goes_wrong", "fix")):
            raise UnusableAnswerError(f"its conflict {item['pair']} needs a verdict from {', '.join(VERDICTS)}, and a text in what_goes_wrong and fix")
    return [Conflict(by_id[item["pair"]], item["verdict"], item["what_goes_wrong"], item["fix"]) for item in conflicts]


def judge_pairs(pairs: Sequence[Pair], setup: MiniAgentSetup, home: Path, job_runner: JobRunner) -> list[JudgedPart]:
    text = read_prompt_file(SYSTEM_PROMPT_FILE) + "\n"
    pack = MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())

    def judge(part: list[Pair]) -> JudgedPart:
        brief, cost, failure = build_brief(part), 0.0, ""
        for _ in range(TRIES):
            with tempfile.TemporaryDirectory(prefix="nn_glossary_conflict_check_") as empty:
                record = job_runner(setup, pack, brief, cwd=Path(empty), pack_dir=home / PACK_FOLDER)
            cost += record.get("cost_usd") or 0.0
            try:
                return JudgedPart(read_answer(record, part), cost)
            except UnusableAnswerError as error:
                failure = str(error)
        return JudgedPart([], cost, failure)

    with ThreadPoolExecutor(max_workers=JUDGES_AT_ONCE) as pool:
        return list(pool.map(judge, split_pairs(pairs)))


def show_conflict(conflict: Conflict) -> dict[str, Any]:
    entries = [{"names": list(entry.names), "place": entry.place, "meaning": entry.meaning} for entry in conflict.pair]
    return {"verdict": conflict.verdict, "entries": entries, "what_goes_wrong": conflict.what_goes_wrong, "fix": conflict.fix}


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(tool_name=TOOL_NAME, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", type=Path, action="append", default=[], help="a glossary to read instead of NN_glossary; repeat for several")
    parser.add_argument("--term", action="append", default=[], help="compare only this term, as its row writes it; repeat for several")
    parser.add_argument("--dry_run", action="store_true", help="only count the pairs that the judges would get")
    return parser


def _run(args: argparse.Namespace, *, home: Path, runner: Callable[..., subprocess.CompletedProcess], job_runner: JobRunner) -> dict[str, Any]:
    warnings: list[str] = []
    if args.file:
        glossaries = [(file.stem, file.read_text(encoding="utf-8")) for file in args.file]
    else:
        glossary = read_glossary(TOOL_NAME, account="claude", nn_gdocs=home / NN_GDOCS, runner=runner, warnings=warnings)
        glossaries = [("NN_glossary", glossary.text)]
    entries = read_entries(glossaries)
    if empty := [name for name, _ in glossaries if not any(entry.glossary == name for entry in entries)]:
        raise ConflictCheckError(f"no row of a term in {', '.join(empty)}. A row is a line such as | TERM | MEANING |.")
    pairs = pick_pairs(entries, find_entries(args.term, entries) if args.term else None)
    base = {"entries": len(entries), "pairs": len(pairs)}
    if args.dry_run:
        return {"output_state": "planned", **base, "dry_run": True, "judges": len(split_pairs(pairs)), "warnings": warnings}
    parts = judge_pairs(pairs, read_mini_agent_setup(SETUP_FILE), home, job_runner)
    conflicts = sorted((c for part in parts for c in part.conflicts), key=lambda c: VERDICTS.index(c.verdict))
    failures = [part.failure for part in parts if part.failure]
    result = {**base, "cost_usd": round(sum(part.cost_usd for part in parts), 4), "conflicts": [show_conflict(c) for c in conflicts], "warnings": warnings}
    if failures:
        reasons = [f"{len(failures)} of {len(parts)} judges gave no usable answer in {TRIES} tries, so their pairs weren't judged: {'; '.join(failures)}"]
        reasons.append("conflicts holds what the others found. Run the same command again once. If it fails the same way, tell glossaries_manager.")
        return {"output_state": "error", **result, "reasons": reasons}
    return {"output_state": "conflicts_listed" if conflicts else "clean", **result}


def main(
    argv: Sequence[str] | None = None,
    *,
    home: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    job_runner: JobRunner = run_mini_agent_job,
) -> int:
    args = build_parser().parse_args(argv)
    try:
        output = _run(args, home=home or Path.home(), runner=runner, job_runner=job_runner)
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "reasons": [str(error) or type(error).__name__]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run --project ~/NN python -m nn.pinfo.glossaries.{TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
