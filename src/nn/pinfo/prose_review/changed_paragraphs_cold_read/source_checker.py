"""The reader that compares a text with the files that its writer goes by. prose_review__contract, section 5, Source check, has the rules."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_findings_join import SOURCE_CHECKER
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_readers_run import Reader

SETUP_FILE = Path(__file__).with_name("changed_paragraphs_sources__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_sources__prompt.md")
MAX_CHARACTERS = 400_000  # of all sources together
KINDS = ("contradicted", "not_supported", "more_than_the_source", "limit_left_out")


@dataclass(frozen=True)
class Source:
    path: Path  # absolute
    text: str


def read_sources(files: Sequence[str]) -> list[Source]:
    """ValueError if one can't be read or has no text, or if they are too long together."""
    sources = []
    for file in files:
        path = Path(file).resolve()
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise ValueError(f"can't read the source {path}: {error}. Give a text file in UTF-8.") from error
        if not text.strip():
            raise ValueError(f"the source {path} has no text. Give the file that the text goes by, or leave it out.")
        sources.append(Source(path, text))
    length = sum(len(source.text) for source in sources)
    if length > MAX_CHARACTERS:
        raise ValueError(
            f"the sources have {length:,} characters together, more than the {MAX_CHARACTERS:,} that one reader gets. Give fewer files, or only the parts that the text goes by."
        )
    return sources


def build_source_checker(sources: Sequence[Source], text: str, repo: Path) -> Reader:
    """text: the text to check, without its header."""
    setup = read_mini_agent_setup(SETUP_FILE)
    shown = "\n\n".join(f"===== SOURCE {number}: {source.path} =====\n{source.text.rstrip()}" for number, source in enumerate(sources, 1))
    return Reader(setup, build_mini_agent_context_pack(setup, repo), read_prompt_file(PROMPT_FILE, sources=shown, text=text) + "\n", _read_findings)


def list_source_findings(findings: Sequence[dict[str, Any]], is_in_text: Callable[[str], bool], first_number: int) -> list[dict[str, Any]]:
    """The findings as the command gives them out, in the source checker's own order, with their IDs from f<first_number> on."""
    return [
        {
            "id": f"f{number}",
            **{name: finding[name].strip() for name in ("claim", "kind", "problem", "better")},
            "claim_found": is_in_text(finding["claim"]),
            "found_by": [SOURCE_CHECKER],
        }
        for number, finding in enumerate(findings, first_number)
    ]


def _read_findings(answer: dict[str, Any]) -> list[dict[str, Any]] | None:
    findings = answer.get("findings")
    if not isinstance(findings, list) or not all(isinstance(finding, dict) and _is_usable(finding) for finding in findings):
        return None
    return findings


def _is_usable(finding: dict[str, Any]) -> bool:
    texts = [finding.get(name) for name in ("claim", "problem", "better")]
    return finding.get("kind") in KINDS and all(isinstance(text, str) and text.strip() for text in texts)


if __name__ == "__main__":
    print("source_checker: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
