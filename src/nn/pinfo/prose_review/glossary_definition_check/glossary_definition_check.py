"""Test whether definitions in NN's glossaries are clear: one fresh AI reader each from Claude, OpenAI and Google explains them and applies them to examples.

Usage:
    uv run --project ~/NN python -m nn.pinfo.prose_review.glossary_definition_check --cases CASES [--dry_run]

CASES is a JSON file, or - for stdin: a list with one object for each term. This one tests a new wording of #live:
    [{"term": "#live", "definition": "The user approved it, and all of it is running. one_of doc_readiness.",
      "examples": [{"example": "The user approved a doc, and all that it describes runs. Is #live right?", "covered": true},
                   {"example": "Nobody has asked the user about a new doc yet. Is #live right?", "covered": false}]}]
To choose between two to five wordings of one term, give wordings instead of definition, and no second term. Each wording
gets readers of its own, who don't know of the others:
    [{"term": "#live", "wordings": ["The user approved it, and all of it is running.", "Approved by the user, and in use."],
      "examples": [the same as above]}]
Without both, the wording in the glossary is tested, as if every pending suggestion there were accepted. To test a row's
current wording while a suggestion waits, give that wording as definition. A term that isn't in any glossary yet, or that a
suggestion there deletes or renames, also needs names, a list of all the ways it is written, and glossary, the name of the
glossary that it goes in, unless that is NN_glossary. Readers see all glossaries that glossaries_list.json lists.

names_not_well_formed lists the new terms of which no name follows naming__AA, section 5, each with a likely better name. A term is
new if it has no row, or only a suggested one. The readers test such a term all the same, because a standard term of software
development can be a rightful exception. For each wording, the output lists the examples that a reader got wrong or called unclear, and by reader what the entry
means to it (explained), the words that can be taken in two ways, and the entries that it could be confused with. Nothing
judges the explanations: read whether they say what you mean. Words that all three readers name deserve the most attention.
A wrong answer can come from an unclear definition, a mistaken right answer or a slip of the reader. If one reader alone
got an example wrong, test that wording once more. A run takes about a minute, and one wording costs about $0.30 at list
prices. prose_review__contract, section 4, says the rest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, TextIO

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, MiniAgentSetup, read_mini_agent_setup, run_mini_agent_job
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.external_tool_wrapper__common import ExternalToolTypeError, read_external_tool_input
from nn.common.nn_gdocs_run__common import NN_GDOCS_TIMEOUT_S, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.cold_read.codex_reader_run import CODEX_MODEL_START, run_codex_reader
from nn.pinfo.prose_review.glossary_definition_check.agy_reader_run import AGY_MODEL_START, run_agy_reader
from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import GlossaryRow, list_lines_with_rows, parse_glossary_rows
from nn.pinfo.prose_review.glossary_read__common import (
    GLOSSARY_DOC_ID,
    find_live_read,
    read_glossaries_list,
    read_live_glossary_doc,
    read_more_glossary_ids,
)
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions
from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers

TOOL_NAME = "glossary_definition_check"
NN_GLOSSARY = "NN_glossary"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
FOLDER = Path(__file__).parent
SETUP_FILES = {
    "claude": FOLDER / "glossary_definition_check_claude__mini_agent_setup.json",
    "codex": FOLDER / "glossary_definition_check_codex__mini_agent_setup.json",
    "agy": FOLDER / "glossary_definition_check_agy__mini_agent_setup.json",
}
PROMPT_FILE = FOLDER / "glossary_definition_check__prompt.md"
SYSTEM_PROMPT_FILE = FOLDER / "glossary_definition_check_reader__prompt.md"
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
MAX_BATCH_TERMS = 8
MIN_WORDINGS, MAX_WORDINGS = 2, 5
READERS_AT_ONCE = 10
# As naming__AA, section 5, asks: a marker in front, or two or more words joined by underscores, of which NN_ can be the first.
WELL_FORMED_NAME = re.compile(r"(?:#|\$|__)[^\W_]+(?:_[^\W_]+)*|[^\W_]+(?:_[^\W_]+)+")
EXIT_CODES = {"clean": 0, "planned": 0, "findings_listed": 1}

JobRunner = Callable[..., dict[str, Any]]
GlossaryPage = list[str | GlossaryRow]  # the lines of all glossaries, NN_glossary's first, with each term's row read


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
    wordings: tuple[str, ...] | None = None
    names: tuple[str, ...] | None = None
    glossary: str | None = None


@dataclass(frozen=True)
class TermCase:
    term: str
    examples: tuple[Example, ...]
    definition: str | None
    wordings: tuple[str, ...] | None
    names: tuple[str, ...] | None
    glossary: str | None  # where a new term goes; None is NN_glossary


@dataclass(frozen=True)
class TestedEntry:
    case: TermCase
    definition: str  # as the readers see it


@dataclass(frozen=True)
class Batch:
    """What one reader of each company gets."""

    label: str  # for messages: the terms, or which wording of the term it is
    brief: str
    entries: tuple[TestedEntry, ...]
    examples: dict[str, tuple[str, int]]  # by the id in the brief: the term, and the example's place in its case
    is_wording: bool


@dataclass(frozen=True)
class ExampleAnswer:
    covered: bool
    unclear: str | None


@dataclass(frozen=True)
class Explanation:
    explained: str
    two_meanings: list[dict[str, Any]]
    confused_with: list[dict[str, Any]]


@dataclass(frozen=True)
class ReaderAnswer:
    explanations: dict[str, Explanation]  # by term
    answers: dict[tuple[str, int], ExampleAnswer]  # by the term and the example's place in its case
    warnings: list[str]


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
            problems.append(f"case {number}{f' ({term})' if isinstance(term, str) and term.strip() else ''}: {error}")
    problems += [
        f"{case.term} has wordings, so it must be the only term in the cases. Test the other terms in a run of their own."
        for case in cases
        if case.wordings and len(data) > 1
    ]
    if problems:
        raise DefinitionCheckError(*problems)
    return cases


def _read_case(item: Any) -> TermCase:
    given = read_external_tool_input(CaseInput, item)
    if nulls := [name for name, value in item.items() if value is None]:
        # Else a caller whose new wording got lost would have the old one tested, and not notice.
        raise ExternalToolTypeError(f"{nulls[0]} is null; give it a value, or leave it out")
    examples = tuple(read_external_tool_input(Example, example) for example in given.examples)
    case = TermCase(given.term, examples, given.definition, given.wordings, given.names, given.glossary)
    texts = [
        ("term", case.term),
        ("definition", case.definition),
        ("glossary", case.glossary),
        *(("wordings", wording) for wording in case.wordings or ()),
        *(("names", name) for name in case.names or ()),
        *(("example", e.example) for e in case.examples),
    ]
    if blank := [name for name, text in texts if text is not None and not text.strip()]:
        raise ExternalToolTypeError(f"{blank[0]} holds an empty text")
    if {example.covered for example in case.examples} != {True, False}:
        raise ExternalToolTypeError("examples needs at least one example that is covered and one that isn't")
    _check_wordings(case)
    _check_names(case)
    return case


def _check_wordings(case: TermCase) -> None:
    given = case.wordings or (() if case.definition is None else (case.definition,))
    if case.wordings is not None and case.definition is not None:
        raise ExternalToolTypeError("give definition or wordings, not both")
    if case.wordings is not None and not MIN_WORDINGS <= len(case.wordings) <= MAX_WORDINGS:
        raise ExternalToolTypeError(f"wordings needs {MIN_WORDINGS} to {MAX_WORDINGS} wordings, got {len(case.wordings)}; give a single one as definition")
    if any("|" in wording for wording in given):
        raise ExternalToolTypeError("a wording holds a |, which would break its row in the glossary's table")
    if len({"".join(wording.split()) for wording in given}) < len(given):
        raise ExternalToolTypeError("two of the wordings are the same, apart from spaces and line breaks; leave one out")


def _check_names(case: TermCase) -> None:
    if case.names is None:
        if case.glossary is not None:
            raise ExternalToolTypeError("glossary is only for a new term, which also needs names")
        return
    if case.term not in case.names:
        raise ExternalToolTypeError(f"names must hold the term itself, got {list(case.names)}")
    if case.definition is None and case.wordings is None:
        raise ExternalToolTypeError("a term with names needs definition or wordings")
    if broken := [name for name in case.names if any(sign in name for sign in "|,\n\r\x0b")]:
        raise ExternalToolTypeError(f"the name {broken[0]!r} holds a |, a comma or a line break; give each name as a text of its own in names")
    if twice := [name for name, count in Counter(case.names).items() if count > 1]:
        raise ExternalToolTypeError(f"{twice[0]} stands twice in names")


# --- The glossary ---


def read_glossary(home: Path, runner: Callable[..., subprocess.CompletedProcess]) -> tuple[GlossaryPage, set[str]]:
    """(all glossaries as one page, in which a line "# NAME" stands above each but NN_glossary; the names in their rows as they are without the pending suggestions)."""
    text = run_nn_gdocs(["read", GLOSSARY_DOC_ID], account="claude", nn_gdocs=home / NN_GDOCS, run=runner).get("text")
    page = parse_glossary_page(accept_suggestions(text)) if isinstance(text, str) else []
    if not any(isinstance(line, GlossaryRow) for line in page):
        raise DefinitionCheckError(f"nn-gdocs read gave no row of a term for NN_glossary (doc {GLOSSARY_DOC_ID}). Look whether its tables have changed.")
    names = _list_names_without_suggestions(text)
    others = read_glossaries_list()[1:]
    ids, problem = read_more_glossary_ids(home) if others else ([], None)
    with ThreadPoolExecutor(max_workers=READERS_AT_ONCE) as pool:
        reads = list(pool.map(lambda doc_id: read_live_glossary_doc(doc_id, "claude", home / NN_GDOCS, runner, NN_GDOCS_TIMEOUT_S), ids))
    for other in others:
        read = find_live_read(other.name, reads, problem)
        if read.problem:
            raise DefinitionCheckError(f"can't read {other.name} from its Google Doc: {read.problem}")
        page += [_glossary_heading(other.name), *parse_glossary_page(read.text)]
        names |= _list_names_without_suggestions(read.text_with_markers)
    return page, names


def _list_names_without_suggestions(text: str) -> set[str]:
    return {name for row in parse_glossary_rows(remove_suggestion_markers(text)) for name in row.names}


def _glossary_heading(name: str) -> str:
    return f"# {name}"


def parse_glossary_page(text: str) -> GlossaryPage:
    """The text's lines, with only the words of each link. A row without names is left out: its term is deleted by a suggestion."""
    page: GlossaryPage = []
    for line, row in list_lines_with_rows(text):
        if row is None:
            page.append(line)
        elif row.names:
            page.append(replace(row, meaning=row.meaning.replace("\x0b", " ")))  # a line break in the cell
    return page


def show_glossary_page(page: GlossaryPage) -> str:
    return "\n".join(line if isinstance(line, str) else f"| {', '.join(line.names)} | {line.meaning} |" for line in page)


def find_row(term: str, page: GlossaryPage) -> GlossaryRow | None:
    return next((line for line in page if isinstance(line, GlossaryRow) and term in line.names), None)


def check_terms(cases: Sequence[TermCase], page: GlossaryPage) -> None:
    """Raise DefinitionCheckError unless each case is about another term, which has a row, or names that no other term has."""
    problems = []
    tested: dict[str, str] = {}  # each name of the terms so far, with the term as its case writes it
    for case in cases:
        row = find_row(case.term, page)
        names = row.names if row else case.names or ()
        if case.term in tested:
            problems.append(f"{case.term} stands in the cases twice, perhaps under another of its names. Put all its examples in one object.")
        elif row and case.names:
            problems.append(f"{case.term} has names, but there already is the row {', '.join(row.names)}. Leave names out.")
        elif not names:
            problems.append(
                f"{case.term} has no row in a glossary. Write the term exactly as its row does, with its #, $ or __. "
                "For a new term, give names, and definition or wordings."
            )
        elif row is None:
            for name in names:
                if other := find_row(name, page):
                    problems.append(f"{case.term} is new, but one of its names, {name}, already belongs to {', '.join(other.names)}. Correct {name} in names.")
                elif name in tested:
                    problems.append(f"the name {name} is given to two terms, {tested[name]} and {case.term}. Correct names.")
        if case.glossary and case.glossary != NN_GLOSSARY and _glossary_heading(case.glossary) not in page:
            problems.append(f"{case.term} has the glossary {case.glossary}, which glossaries_list.json doesn't list. Correct glossary.")
        tested |= {name: case.term for name in names if name not in tested}
    if problems:
        raise DefinitionCheckError(*problems)


def find_names_not_well_formed(cases: Sequence[TermCase], page: GlossaryPage, names_without_suggestions: Collection[str]) -> list[dict[str, Any]]:
    """The new terms of which no name is well formed. A term is new if none of its names has a row without the pending suggestions."""
    found = []
    for case in cases:
        row = find_row(case.term, page)
        names = row.names if row else case.names or ()
        if any(name in names_without_suggestions or WELL_FORMED_NAME.fullmatch(name) for name in names):
            continue
        problem = (
            "No name of this new term is well formed, so a search for it also finds other things. naming__AA, section 5: put #, $, __ or NN_ in front of "
            "one ordinary word, and join two or more words with single underscores. Correct the name, unless it is a standard term of software development "
            "that means exactly this."
        )
        found.append({"term": case.term, "names": list(names), "problem": problem, "likely_name": _suggest_name(names[0])})
    return found


def _suggest_name(name: str) -> str | None:
    marker = next((marker for marker in ("#", "$", "__") if name.startswith(marker)), "")
    words = re.findall(r"[^\W_]+", name)
    return marker + "_".join(words if marker or len(words) > 1 else ["NN", *words]) if words else None


def put_in_definitions(cases: Sequence[TermCase], definitions: Mapping[str, str], page: GlossaryPage) -> GlossaryPage:
    """The page with these definitions, by term, in place of the old ones, and each new term's row right below the last row of its glossary's first table."""
    changed = list(page)
    new_rows: dict[str, list[GlossaryRow]] = {}  # by the glossary's name
    for case in cases:
        if case.term not in definitions:
            continue
        meaning = " ".join(definitions[case.term].split())  # a line break would end the row
        row = find_row(case.term, page)
        if row is None:
            new_rows.setdefault(case.glossary or NN_GLOSSARY, []).append(GlossaryRow(case.names or (), meaning))
        else:
            changed[page.index(row)] = replace(row, meaning=meaning)
    for glossary, rows in new_rows.items():
        end = _find_first_table_end(changed, 0 if glossary == NN_GLOSSARY else changed.index(_glossary_heading(glossary)))
        changed[end:end] = rows
    return changed


def _find_first_table_end(page: GlossaryPage, start: int) -> int:
    """The place after its last row. A row whose deletion is suggested is an empty line, so an empty line doesn't end the table."""
    end = next(place for place, line in enumerate(page[start:], start) if isinstance(line, GlossaryRow))
    for place, line in enumerate(page[end:], end + 1):
        if isinstance(line, GlossaryRow):
            end = place
        elif line.strip():
            break
    return end


# --- The briefs ---


def build_batches(cases: Sequence[TermCase], page: GlossaryPage) -> list[Batch]:
    check_terms(cases, page)
    if wordings := cases[0].wordings:
        term = cases[0].term
        return [
            _build_batch(cases, put_in_definitions(cases, {term: wording}, page), f"wording {number} of {term}", is_wording=True)
            for number, wording in enumerate(wordings, 1)
        ]
    page = put_in_definitions(cases, {case.term: case.definition for case in cases if case.definition is not None}, page)
    parts = [cases[start : start + MAX_BATCH_TERMS] for start in range(0, len(cases), MAX_BATCH_TERMS)]
    return [_build_batch(part, page, ", ".join(case.term for case in part), is_wording=False) for part in parts]


def _build_batch(cases: Sequence[TermCase], page: GlossaryPage, label: str, *, is_wording: bool) -> Batch:
    entries = tuple(TestedEntry(case, row.meaning) for case in cases if (row := find_row(case.term, page)))
    places = {str(number): place for number, place in enumerate((place for case in cases for place in _shuffle_examples(case)), 1)}
    texts = {(case.term, number): example.example for case in cases for number, example in enumerate(case.examples)}
    shown = [f"{id_}: {json.dumps({'term': place[0], 'example': texts[place]}, ensure_ascii=False)}" for id_, place in places.items()]
    brief = read_prompt_file(PROMPT_FILE, terms=", ".join(case.term for case in cases), glossary=show_glossary_page(page), examples="\n".join(shown))
    return Batch(label, brief, entries, places, is_wording)


def _shuffle_examples(case: TermCase) -> list[tuple[str, int]]:
    """In an order that is the same in every run, so that a changed answer comes from a changed wording."""
    places = [(case.term, number) for number in range(len(case.examples))]
    return random.Random(case.term).sample(places, len(places))


# --- The readers ---


def read_system_prompt() -> MiniAgentContextPack:
    """The readers' whole system prompt: one sentence, because a reader must know nothing of NN but the glossary."""
    text = read_prompt_file(SYSTEM_PROMPT_FILE) + "\n"
    return MiniAgentContextPack(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())


def run_reader(setup: MiniAgentSetup, pack: MiniAgentContextPack, brief: str, *, cwd: Path, pack_dir: Path) -> dict[str, Any]:
    """Run one reader with the program of its model's company. Its whole reply is in the record's result."""
    if setup.model.startswith(CODEX_MODEL_START):
        return run_codex_reader(setup, pack, brief, cwd=cwd)
    if setup.model.startswith(AGY_MODEL_START):
        return run_agy_reader(setup, pack, brief, cwd=cwd)
    return run_mini_agent_job(setup, pack, brief, cwd=cwd, pack_dir=pack_dir)


def ask_readers(
    batches: Sequence[Batch], setups: Mapping[str, MiniAgentSetup], pack: MiniAgentContextPack, home: Path, job_runner: JobRunner
) -> list[dict[str, dict[str, Any]]]:
    """For each batch, the record of each reader."""

    def ask(brief: str, setup: MiniAgentSetup) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="nn_glossary_definition_check_") as empty:
            return job_runner(setup, pack, brief, cwd=Path(empty), pack_dir=home / PACK_FOLDER)

    with ThreadPoolExecutor(max_workers=READERS_AT_ONCE) as pool:
        asked = [{reader: pool.submit(ask, batch.brief, setup) for reader, setup in setups.items()} for batch in batches]
        return [{reader: record.result() for reader, record in records.items()} for records in asked]


# --- The answers ---


def read_answer(record: dict[str, Any], batch: Batch) -> ReaderAnswer:
    """The reader's answer; raise UnusableAnswerError if an example or a term is missing or the form is another."""
    if record.get("output_state") == "unparsed_answer":
        raise UnusableAnswerError("its reply held no JSON object with an output_state")
    if record.get("output_state") != "answered":
        raise UnusableAnswerError("; ".join(record.get("reasons") or []) or f"it ended as {record.get('output_state')}")
    answer = record.get("answer")
    if not isinstance(answer, dict) or answer.get("output_state") != "answered":
        raise UnusableAnswerError("its answer isn't an object with output_state answered")
    items = _index_items(answer, "entries", "term", [entry.case.term for entry in batch.entries])
    warnings: list[str] = []
    explanations = {}
    for term, item in items.items():
        if not _is_text(item.get("explained")):
            raise UnusableAnswerError(f"its entry {term} has no text in explained")
        two_meanings = _read_list(item, "two_meanings", _read_two_meanings, warnings)
        confused_with = _read_list(item, "confused_with", _read_confused_with, warnings)
        explanations[term] = Explanation(item["explained"], two_meanings, confused_with)
    answers = {}
    for id_, item in _index_items(answer, "answers", "id", list(batch.examples)).items():
        if item.keys() != {"id", "covered", "unclear"} or not isinstance(item["covered"], bool) or not isinstance(item["unclear"], str | None):
            raise UnusableAnswerError(f"its answer {id_} needs only id, covered, true or false, and unclear, a text or null")
        answers[batch.examples[id_]] = ExampleAnswer(item["covered"], (item["unclear"] or "").strip() or None)
    return ReaderAnswer(explanations, answers, warnings)


def _index_items(answer: dict[str, Any], field: str, key: str, asked: Sequence[str]) -> dict[str, dict[str, Any]]:
    """The objects in this list by their key, of which there must be exactly those asked for."""
    items = answer.get(field)
    if not isinstance(items, list) or not all(isinstance(item, dict) and isinstance(item.get(key), str) for item in items):
        raise UnusableAnswerError(f"its {field} aren't a list of objects, each with a text as {key}")
    counts = Counter(item[key] for item in items)
    if wrong := [name for name in dict.fromkeys([*asked, *counts]) if counts[name] != 1 or name not in asked]:
        raise UnusableAnswerError(f"its {field} leave out, repeat or invent the {key} {', '.join(wrong)}")
    return {item[key]: item for item in items}


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _read_list(entry: dict[str, Any], field: str, read_item: Callable[[Any], dict[str, Any] | None], warnings: list[str]) -> list[dict[str, Any]]:
    """The usable items of a list that nobody's answers depend on. What is left out gets a warning."""
    items = entry.get(field)
    if not isinstance(items, list):
        warnings.append(f"{field} of {entry['term']} is missing or isn't a list, so it counts as empty")
        return []
    usable = [read for item in items if (read := read_item(item)) is not None]
    if len(usable) < len(items):
        warnings.append(f"{len(items) - len(usable)} of the {len(items)} items in {field} of {entry['term']} had another form and were left out")
    return usable


def _read_two_meanings(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not _is_text(item.get("words")) or not isinstance(item.get("meanings"), list):
        return None
    meanings = [meaning for meaning in item["meanings"] if _is_text(meaning)]
    return {"words": item["words"], "meanings": meanings} if len(meanings) > 1 else None


def _read_confused_with(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not _is_text(item.get("entry")) or not _is_text(item.get("why")):
        return None
    return {"entry": item["entry"], "why": item["why"]}


def report_entry(entry: TestedEntry, answers: Mapping[str, ReaderAnswer]) -> dict[str, Any]:
    """What the readers said of one wording. answers: by reader, of those that answered."""
    term = entry.case.term
    examples = []
    for number, example in enumerate(entry.case.examples):
        given = {reader: answer.answers[term, number] for reader, answer in answers.items()}
        wrong = [reader for reader, one in given.items() if one.covered != example.covered]
        unclear = [{"reader": reader, "text": one.unclear} for reader, one in given.items() if one.unclear]
        if wrong or unclear:
            examples.append({"example": example.example, "covered": example.covered, "wrong_readers": wrong, "unclear": unclear})
    explanations = {reader: answer.explanations[term] for reader, answer in answers.items()}
    return {
        "term": term,
        "definition": entry.definition,
        "answered_by": list(answers),
        "wrong_answers": sum(len(example["wrong_readers"]) for example in examples),
        "examples": examples,
        "explained": {reader: one.explained for reader, one in explanations.items()},
        "two_meanings": {reader: one.two_meanings for reader, one in explanations.items()},
        "confused_with": {reader: one.confused_with for reader, one in explanations.items()},
    }


def _say_reader_failed(reader: str, batch: Batch, cause: str) -> str:
    again = (
        "the same term, names and examples, with this one wording in definition instead of wordings"
        if batch.is_wording
        else "the objects of these terms, in cases of their own"
    )
    return (
        f"{reader} failed on {batch.label}: {cause.rstrip('.')}. Run only this again, once: {again}. "
        f"If {reader} fails again, go on with the other readers' answers, and tell prose_review_system_manager."
    )


# --- The command ---


def check_definitions(
    source: str, dry_run: bool, *, stdin: TextIO, home: Path, runner: Callable[..., subprocess.CompletedProcess], job_runner: JobRunner
) -> dict[str, Any]:
    cases = read_cases(source, stdin)
    setups, pack = {reader: read_mini_agent_setup(file) for reader, file in SETUP_FILES.items()}, read_system_prompt()
    page, names_without_suggestions = read_glossary(home, runner)
    batches = build_batches(cases, page)
    badly_named = find_names_not_well_formed(cases, page, names_without_suggestions)
    counts = {"terms": len(cases), "examples": sum(len(case.examples) for case in cases), "names_not_well_formed": badly_named}
    if dry_run:
        return {"output_state": "planned", "dry_run": True, **counts, "briefs": [batch.brief for batch in batches]}
    reasons, warnings, definitions, costs = [], [], [], []
    for batch, records in zip(batches, ask_readers(batches, setups, pack, home, job_runner), strict=True):
        answers = {}
        for reader, record in records.items():
            costs.append((reader, record.get("cost_usd")))
            try:
                answers[reader] = read_answer(record, batch)
            except UnusableAnswerError as error:
                reasons.append(_say_reader_failed(reader, batch, str(error)))
                continue
            warnings += [f"{reader}, {batch.label}: {warning}" for warning in answers[reader].warnings]
        definitions += [report_entry(entry, answers) for entry in batch.entries]
    state = "error" if reasons else "findings_listed" if badly_named or any(definition["examples"] for definition in definitions) else "clean"
    return {
        "output_state": state,
        **({"reasons": reasons} if reasons else {}),
        "warnings": warnings,
        "definitions": definitions,
        **counts,
        "cost_usd": round(sum(cost for _, cost in costs if cost is not None), 4),
        "cost_unknown": list(dict.fromkeys(reader for reader, cost in costs if cost is None)),
    }


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Exit 0 if three AI readers applied every wording rightly to all its examples, 1 if a reader got one wrong or called one unclear, or a new "
        "term's name breaks naming__AA, 2 if anything failed.\n\n" + (__doc__ or ""),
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
    job_runner: JobRunner = run_reader,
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
