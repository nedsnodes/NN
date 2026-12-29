"""Look terms up in all of NN's glossaries at once. Exit 0 if each has an entry, 1 if one has none, 2 if it could not tell.

Usage:
    uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_term_find TERM [TERM ...]

Use it for a word that may be an NN term and isn't in the glossaries you were given, and before you coin a name.
Upper and lower case, a # or $ or __ or NN_ in front, and a space, - or _ between words make no difference: "cold read" finds cold_read.
The output is one JSON object. For each term, terms has its entries: the glossary, all the names and the meaning. A term without an entry
has two lists instead, each of up to 10 names. similar: the names that have all of its words, or else those that have one of them.
in_meanings: the terms whose meaning has all of its words, so ask with the words that a definition would use to find out whether NN already
has a name for something. The glossaries are read live from their Google Docs, with every pending suggestion accepted.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.pinfo.prose_review.glossary_read__common import Glossary, read_all_glossaries

TOOL_NAME = "glossary_term_find"
NN_GDOCS = Path(".local/share/nn-gdocs-venv/bin/nn-gdocs")  # in the home folder
NAMES_MAX = 10  # in each list
EXIT_CODES = {"found": 0, "not_found": 1}


def split_words(name: str) -> tuple[str, ...]:
    """The words of a name in small letters, without a leading NN."""
    words = tuple(word for word in re.split(r"[^a-z0-9]+", name.lower()) if word)
    return words[1:] if len(words) > 1 and words[0] == "nn" else words


def find_term(term: str, glossaries: Sequence[Glossary]) -> dict[str, Any]:
    asked = split_words(term)
    entries = [
        {"glossary": glossary.name, "names": list(row.names), "meaning": row.meaning.replace("\x0b", " ")}
        for glossary in glossaries
        for row in glossary.rows
        if asked and any(split_words(name) == asked for name in row.names)
    ]
    if entries:
        return {"term": term, "entries": entries}
    names = {row.names[0]: set(split_words(" ".join(row.names))) for glossary in glossaries for row in glossary.rows}
    similar = [name for name, words in names.items() if asked and words.issuperset(asked)] or [name for name, words in names.items() if words & set(asked)]
    in_meanings = [row.names[0] for glossary in glossaries for row in glossary.rows if asked and set(split_words(row.meaning)).issuperset(asked)]
    return {"term": term, "entries": [], "similar": similar[:NAMES_MAX], "in_meanings": in_meanings[:NAMES_MAX]}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(tool_name=TOOL_NAME, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("terms", nargs="+", metavar="TERM", help='a word or name, such as warm_start or "warm start"; quote one that starts with # or $')
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    home: Path | None = None,
    repo: Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    """repo: the checkout with the list of glossaries and their files, by default this one."""
    args = build_parser().parse_args(argv)
    home = home or Path.home()
    warnings: list[str] = []
    try:
        glossaries = read_all_glossaries(TOOL_NAME, account="claude", nn_gdocs=home / NN_GDOCS, home=home, runner=runner, warnings=warnings, repo=repo)
        terms = [find_term(term, glossaries) for term in args.terms]
        output: dict[str, Any] = {"output_state": "found" if all(term["entries"] for term in terms) else "not_found", "terms": terms, "warnings": warnings}
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "reasons": [str(error) or type(error).__name__], "warnings": warnings}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run --project ~/NN python -m nn.pinfo.glossaries.{TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
