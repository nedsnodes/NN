"""The reader that looks for contradictions between a change and the rest of its page. prose_review__contract, section 5, has the rules."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, read_mini_agent_setup
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_readers_run import Reader
from nn.pinfo.prose_review.changed_paragraphs_cold_read.text_change_find import Change

PAGE_SETUP_FILE = Path(__file__).with_name("changed_paragraphs_page__mini_agent_setup.json")
PAGE_PROMPT_FILE = Path(__file__).with_name("changed_paragraphs_page__prompt.md")
PROBLEMS_OF_PAGE_READER = 5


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


if __name__ == "__main__":
    print("page_reader: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
