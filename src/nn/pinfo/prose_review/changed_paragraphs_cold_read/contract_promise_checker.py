"""The reader that looks in the changed promises of a contract for what would lead a coder or a tester wrong. prose_review__contract, section 5, has the rules."""

from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentContextPack, read_mini_agent_setup
from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.changed_paragraphs_cold_read.doc_changed_paragraphs import DocChange
from nn.pinfo.prose_review.changed_paragraphs_cold_read.paragraph_readers_run import Reader
from nn.pinfo.prose_review.changed_paragraphs_cold_read.text_change_find import CHANGED_MARK, Change
from nn.pinfo.prose_review.cold_read.run_cold_read.contract_of_doc import (
    CONTRACT_ENDING,
    DESIGN_ENDING,
    Runner,
    find_title_in_header,
    read_page_of_subsystem,
)
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ColdReadTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.reader_jobs import usable_findings

SETUP_FILE = Path(__file__).with_name("contract_promise_checker__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("contract_promise_checker__prompt.md")
KINDS = ("missing", "wrong", "contradictory", "untestable", "should_go")
FINDINGS_PER_1000_WORDS = 8  # of the changed paragraphs


def read_design(title: str, text: str, doc: DocChange | None, account: str, *, runner: Runner, nn_gdocs_bin: Path) -> tuple[str, str | None]:
    """What the brief says of the subsystem's design, and a warning if there is none or it can't be read. title, text: the contract's."""
    target = ColdReadTarget(
        text=doc.page_text if doc else text, doc=title if doc else None, title=title, revision_id=None, before_rule=doc.header_before_rule if doc else None
    )
    design = find_title_in_header(target, DESIGN_ENDING) or title.removesuffix(CONTRACT_ENDING) + DESIGN_ENDING
    try:
        shown = read_page_of_subsystem(design, account, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    except NnGdocsError as error:
        warning = (
            f"can't read {design}, the design of this contract: {str(error).rstrip('.')}. So contract_promise_checker goes by the contract alone. If the "
            "subsystem's design has another title, link it in the contract's header; if it has none, there is nothing to do."
        )
        return "(The subsystem's design isn't given. Judge by the contract alone.)", warning
    return f"===== THE DESIGN OF THE SAME SUBSYSTEM: {design} =====\n{shown}\n===== END OF THE DESIGN =====", None


def build_contract_promise_checker(title: str, change: Change, design: str, pack: MiniAgentContextPack) -> Reader:
    """design: what read_design gave. pack: the one of the other readers, so that Claude's cache can give the glossary to all of them."""
    changed = {change.paragraphs[number] for number in change.changed}
    words = sum(len(change.lines[number].text.split()) for number in changed)
    brief = read_prompt_file(
        PROMPT_FILE,
        n=FINDINGS_PER_1000_WORDS * max(1, math.ceil(words / 1000)),
        title=title,
        contract="\n".join(f"{CHANGED_MARK if number in changed else ''}{line.text}" for number, line in enumerate(change.lines)),
        design=design,
        gone="\n".join(f"- {paragraph}" for paragraph in change.gone) or "(none)",
    )
    return Reader(read_mini_agent_setup(SETUP_FILE), pack, brief, _read_findings)


def _read_findings(answer: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The findings, each with its kind in front of its problem, or None if one of them isn't usable."""
    findings = usable_findings(answer)
    if findings is None or any(finding.get("kind") not in KINDS for finding in findings):
        return None
    return [{**finding, "problem": f"Promise ({finding['kind']}): {finding['problem'].strip()}"} for finding in findings]


if __name__ == "__main__":
    print("contract_promise_checker: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.changed_paragraphs_cold_read", file=sys.stderr)
    sys.exit(2)
