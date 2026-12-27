"""Test whether definitions in NN_glossary are clear: three fresh AI readers apply each one to examples.

Usage:
    uv run --project ~/NN python -m nn.PIA.prose_review.glossary_definition_check --cases CASES [--dry_run]

CASES is a JSON file, or - for stdin: a list with one object for each term. This one tests a new wording of #live:
    [{"term": "#live", "definition": "The user approved it, and all of it is running. one_of doc_readiness.",
      "examples": [{"example": "The user approved a doc, and all that it describes runs. Is #live right?", "covered": true},
                   {"example": "Nobody has asked the user about a new doc yet. Is #live right?", "covered": false}]}]
Without definition, the wording in NN_glossary is tested, as if every pending suggestion there were accepted. To test a
row's current wording while a suggestion waits, give that wording as definition. A term that isn't in NN_glossary yet also
needs names, a list of all the ways it is written. The output lists each example that a reader got wrong or called unclear.
The cause can be an unclear definition, a mistaken right answer or a slip of the reader: if two or three readers got it
wrong, look first at the definition and the right answer. prose_review__contract, section 4, says the rest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, TextIO

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, read_mini_agent_setup, run_mini_agent_job
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.external_tool_wrapper__common import ExternalToolTypeError, read_external_tool_input
from nn.common.nn_gdocs_run__common import run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.PIA.prose_review.glossary_definition_check.glossary_rows import GlossaryRow, find_needed_rows, read_glossary_rows

TOOL_NAME = "glossary_definition_check"
COMMAND = f"uv run --project ~/NN python -m nn.PIA.prose_review.{TOOL_NAME}"
FOLDER = Path(__file__).parent
SETUP_FILE = FOLDER / "glossary_definition_check__mini_agent_setup.json"
PROMPT_FILE = FOLDER / "glossary_definition_check__prompt.md"
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
GLOSSARY_DOC_ID = "1tG8WskFXqxwjaNfmX0qbEeUDJixIcfXAnY7zp1RS-cA"
MAX_BATCH_TERMS = 8
READERS = 3
READERS_AT_ONCE = 10
EXIT_CODES = {"clean": 0, "planned": 0, "findings_listed": 1}

JobRunner = Callable[..., dict[str, Any]]


class DefinitionCheckError(Exception):
    """No reader can run; the reasons say why, and what to do."""

    def __init__(self, *reasons: str) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = list(reasons)


class UnusableAnswerError(ValueError):
    """A reader's answer doesn't have the form that the prompt asks for; the message says where."""


@dataclass(frozen=True)
class Example:
    example: str
    covered: bool


@dataclass(frozen=True)
class CaseInput:
    """A term's object in CASES, whose examples aren't checked yet."""

    term: str
    examples: tuple[object, ...]
    definition: str | None = None
    names: tuple[str, ...] | None = None


@dataclass(frozen=True)
class TermCase:
    term: str
    examples: tuple[Example, ...]
    definition: str | None
    names: tuple[str, ...] | None


@dataclass(frozen=True)
class Batch:
    brief: str
    examples: dict[str, tuple[str, Example]]  # by id: the term and the example


@dataclass(frozen=True)
class ReaderAnswer:
    covered: bool
    unclear: str | None


# --- The cases ---


def read_cases(source: str, stdin: TextIO) -> list[TermCase]:
    try:
        data = json.loads(stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DefinitionCheckError(f"can't read the cases in {'stdin' if source == '-' else source}: {error}") from error
    if not isinstance(data, list) or not data:
        raise DefinitionCheckError(f"the cases must be a JSON list with at least one object, one for each term; {COMMAND} --help shows one")
    cases, problems = [], []
    for number, item in enumerate(data, 1):
        try:
            cases.append(_read_case(item))
        except ExternalToolTypeError as error:
            term = item.get("term") if isinstance(item, dict) else None
            problems.append(f"case {number}{f' ({term})' if term else ''}: {error}")
    if problems:
        raise DefinitionCheckError(*problems)
    return cases


def _read_case(item: Any) -> TermCase:
    given = read_external_tool_input(CaseInput, item)
    if nulls := [name for name, value in item.items() if value is None]:
        # Else a caller whose new wording got lost would have the old one tested, and not notice.
        raise ExternalToolTypeError(f"{nulls[0]} is null; give it a value, or leave it out")
    case = TermCase(given.term, tuple(read_external_tool_input(Example, example) for example in given.examples), given.definition, given.names)
    texts = [
        ("term", case.term),
        ("definition", case.definition),
        *(("names", name) for name in case.names or ()),
        *(("example", e.example) for e in case.examples),
    ]
    if blank := [name for name, text in texts if text is not None and not text.strip()]:
        raise ExternalToolTypeError(f"{blank[0]} holds an empty text")
    if {example.covered for example in case.examples} != {True, False}:
        raise ExternalToolTypeError("examples needs at least one example that is covered and one that isn't")
    if case.names is not None and case.term not in case.names:
        raise ExternalToolTypeError(f"names must hold the term itself, got {list(case.names)}")
    if case.names is not None and case.definition is None:
        raise ExternalToolTypeError("a term with names needs a definition")
    return case


# --- The glossary ---


def read_glossary(home: Path, runner: Callable[..., subprocess.CompletedProcess]) -> list[GlossaryRow]:
    text = run_nn_gdocs(["read", GLOSSARY_DOC_ID], account="claude", nn_gdocs=home / NN_GDOCS, run=runner).get("text")
    rows = read_glossary_rows(text) if isinstance(text, str) else []
    if not rows:
        raise DefinitionCheckError(f"nn-gdocs read gave no row of a term for NN_glossary (doc {GLOSSARY_DOC_ID}). Look whether its tables have changed.")
    return rows


def put_cases_in_rows(cases: Sequence[TermCase], rows: Sequence[GlossaryRow]) -> tuple[list[GlossaryRow], list[GlossaryRow]]:
    """All rows with the wordings to test in place of the old ones, and new terms at the end; and each case's own row."""
    table, places, problems = list(rows), [], []
    for case in cases:
        names = case.names or (case.term,)
        place = next((place for place, row in enumerate(table) if not set(names).isdisjoint(row.names)), None)
        if place is None and case.names is None:
            problems.append(
                f"{case.term} has no row in NN_glossary. Write the term exactly as its row does, with its #, $ or __. For a new term, give names and definition."
            )
        elif place in places:
            problems.append(f"{case.term} stands in the cases twice, perhaps under another of its names. Put all its examples in one object.")
        elif place is None:
            places.append(len(table))
            table.append(GlossaryRow(case.names, _show_in_one_line(case.definition)))
        elif case.names is not None and case.term in table[place].names:
            problems.append(f"{case.term} has names, but NN_glossary already has the row {', '.join(table[place].names)}. Leave names out.")
        elif case.names is not None:
            known = next(name for name in names if name in table[place].names)
            problems.append(
                f"{case.term} is new, but one of its names, {known}, already has the row {', '.join(table[place].names)} in NN_glossary. Correct {known} in names."
            )
        else:
            places.append(place)
            if case.definition is not None:
                table[place] = replace(table[place], meaning=_show_in_one_line(case.definition))
    if problems:
        raise DefinitionCheckError(*problems)
    return table, [table[place] for place in places]


def _show_in_one_line(text: str) -> str:
    return " ".join(text.split())


# --- The briefs ---


def build_batches(cases: Sequence[TermCase], rows: Sequence[GlossaryRow]) -> list[Batch]:
    table, tested = put_cases_in_rows(cases, rows)
    return [
        _build_batch(cases[start : start + MAX_BATCH_TERMS], tested[start : start + MAX_BATCH_TERMS], table) for start in range(0, len(cases), MAX_BATCH_TERMS)
    ]


def _build_batch(cases: Sequence[TermCase], tested: Sequence[GlossaryRow], table: Sequence[GlossaryRow]) -> Batch:
    needed = {row for own_row in tested for row in find_needed_rows(own_row, table)}
    examples = [(case.term, example) for case in cases for example in _shuffle(case)]
    by_id = {str(number): example for number, example in enumerate(examples, 1)}
    definitions = "\n".join(f"- {', '.join(row.names)}: {row.meaning}" for row in table if row in needed)
    shown = "\n".join(f"{id_}: {json.dumps({'term': term, 'example': example.example}, ensure_ascii=False)}" for id_, (term, example) in by_id.items())
    return Batch(read_prompt_file(PROMPT_FILE, definitions=definitions, examples=shown), by_id)


def _shuffle(case: TermCase) -> list[Example]:
    """In an order that is the same in every run, so that a changed answer comes from a changed wording."""
    return random.Random(case.term).sample(case.examples, len(case.examples))


# --- The readers ---


def read_reader_setup() -> tuple[MiniAgentSetup, MiniAgentContextPack]:
    """The readers' setup, and their whole system prompt: one sentence, because a reader must know nothing of NN but the definitions."""
    setup = read_mini_agent_setup(SETUP_FILE)
    text = read_prompt_file(FOLDER / setup.files[0]) + "\n"
    return setup, MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def ask_readers(batches: Sequence[Batch], setup: MiniAgentSetup, pack: MiniAgentContextPack, home: Path, job_runner: JobRunner) -> list[list[dict[str, Any]]]:
    """For each batch, the records of its readers."""

    def ask(brief: str) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="nn_glossary_definition_check_") as empty:
            return job_runner(setup, pack, brief, cwd=Path(empty), pack_dir=home / PACK_FOLDER)

    with ThreadPoolExecutor(max_workers=READERS_AT_ONCE) as pool:
        records = list(pool.map(ask, [batch.brief for batch in batches for _ in range(READERS)]))
    return [records[start : start + READERS] for start in range(0, len(records), READERS)]


def read_answers(record: dict[str, Any], batch: Batch) -> dict[str, ReaderAnswer]:
    """The reader's answers by the example's id; raise UnusableAnswerError if one is missing or the form is another."""
    if record.get("output_state") == "unparsed_answer":
        raise UnusableAnswerError("its reply held no JSON object with an output_state")
    if record.get("output_state") != "answered":
        raise UnusableAnswerError("; ".join(record.get("reasons") or []) or f"it ended as {record.get('output_state')}")
    answer = record.get("answer")
    if not isinstance(answer, dict) or answer.keys() != {"output_state", "answers"} or answer["output_state"] != "answered":
        raise UnusableAnswerError("its answer isn't an object with only output_state answered and answers")
    items = answer["answers"]
    if not isinstance(items, list) or not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in items):
        raise UnusableAnswerError("its answers aren't a list of objects, each with a text as id")
    counts = Counter(item["id"] for item in items)
    if wrong := [id_ for id_ in [*batch.examples, *(counts.keys() - batch.examples.keys())] if counts[id_] != 1 or id_ not in batch.examples]:
        raise UnusableAnswerError(f"its answer leaves out, repeats or invents the ids {', '.join(wrong)}")
    for item in items:
        if item.keys() != {"id", "covered", "unclear"} or not isinstance(item["covered"], bool) or not isinstance(item["unclear"], str | None):
            raise UnusableAnswerError(f"its answer {item['id']} needs only id, covered, true or false, and unclear, a text or null")
    return {item["id"]: ReaderAnswer(item["covered"], (item["unclear"] or "").strip() or None) for item in items}


def list_findings(batch: Batch, readings: Sequence[dict[str, ReaderAnswer]]) -> list[dict[str, Any]]:
    findings = []
    for id_, (term, example) in batch.examples.items():
        answers = [reading[id_] for reading in readings]
        wrong = sum(answer.covered != example.covered for answer in answers)
        unclear = [answer.unclear for answer in answers if answer.unclear]
        if wrong or unclear:
            findings.append({"term": term, "example": example.example, "covered": example.covered, "wrong": wrong, "answers": len(answers), "unclear": unclear})
    return findings


# --- The command ---


def check_definitions(
    source: str, dry_run: bool, *, stdin: TextIO, home: Path, runner: Callable[..., subprocess.CompletedProcess], job_runner: JobRunner
) -> dict[str, Any]:
    cases = read_cases(source, stdin)
    setup, pack = read_reader_setup()
    batches = build_batches(cases, read_glossary(home, runner))
    counts = {"terms": len(cases), "examples": sum(len(batch.examples) for batch in batches)}
    if dry_run:
        return {"output_state": "planned", "dry_run": True, **counts, "briefs": [batch.brief for batch in batches]}
    findings, reasons, cost_usd = [], [], 0.0
    for number, (batch, records) in enumerate(zip(batches, ask_readers(batches, setup, pack, home, job_runner), strict=True), 1):
        readings = []
        for record in records:
            cost_usd += record.get("cost_usd") or 0.0
            try:
                readings.append(read_answers(record, batch))
            except UnusableAnswerError as error:
                terms = ", ".join(dict.fromkeys(term for term, _ in batch.examples.values()))
                reasons.append(
                    f"a reader of batch {number} ({terms}) failed: {error}. Run this again once, with the same cases. "
                    "If it fails the same way, tell prose_review_system_manager."
                )
        findings += list_findings(batch, readings)
    state = "error" if reasons else "findings_listed" if findings else "clean"
    return {"output_state": state, **({"reasons": reasons} if reasons else {}), "findings": findings, **counts, "cost_usd": round(cost_usd, 4)}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Exit 0 if three AI readers applied every definition rightly to all its examples, 1 if a reader got one wrong or called one unclear, 2 if "
        "anything failed.\n\n" + (__doc__ or ""),
    )
    parser.add_argument("--cases", required=True, metavar="CASES", help="a JSON file with the terms and their examples, or - for stdin")
    parser.add_argument("--dry_run", action="store_true", help="give the briefs that the readers would get; run no model and write nothing")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    home: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    job_runner: JobRunner = run_mini_agent_job,
) -> int:
    args = build_parser().parse_args(argv)
    try:
        output = check_definitions(args.cases, args.dry_run, stdin=stdin or sys.stdin, home=home or Path.home(), runner=runner, job_runner=job_runner)
    except DefinitionCheckError as error:
        output = {"output_state": "error", "reasons": error.reasons}
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: {COMMAND}", file=sys.stderr)
    sys.exit(2)
