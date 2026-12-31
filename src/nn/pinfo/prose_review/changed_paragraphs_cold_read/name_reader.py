"""The reader that checks the new names in the changed paragraphs against naming__AA. prose_review__contract, section 5, New names, has the rules."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.changed_paragraphs_cold_read.new_names_find import NamesSearchError, find_name_key, find_new_names, list_names
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_readers_run import Reader
from nn.pinfo.prose_review.changed_paragraphs_cold_read.text_change_find import Change, show_part, show_plainly
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import usable_findings
from nn.pinfo.prose_review.glossary_read__common import Runner

NAMES_SETUP_FILE = Path(__file__).with_name("changed_paragraphs_new_names__mini_agent_setup.json")
NAMES_PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_new_names__prompt.md")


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
        print(f"changed_paragraphs_cold_read: {warning}", file=sys.stderr)
        warnings.append(warning)
        return []


def build_name_reader(new_names: Sequence[str], title: str, parts: Sequence[range], change: Change, repo: Path) -> Reader:
    """repo: the checkout with the files of the reader's context."""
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
    return Reader(setup, build_mini_agent_context_pack(setup, repo), brief, read_findings)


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
        held = re.search(rf"(?<![\w/.]){re.escape(names[key]).replace('_', r'\\?_')}(?!\w)", show_plainly(line.text))
        place = (change.paragraphs[paragraph], held.start() if held else 0)
        placed.append((place, {"section": line.heading, "anchor": names[key], "problem": problem, "anchor_found": True}))
    return placed


if __name__ == "__main__":
    print("name_reader: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
