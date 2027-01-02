"""The contract that a cold reader of a test plan or a design gets with it, how a page's header names such a page of its subsystem, and whether a
contract's changed promises were checked.

A test plan gives each expected result in short, and a design says how something is built and why. Both leave the exact promises to the contract of
their subsystem. A reader without that contract asks for what it says (run_cold_read__HLD, What a reader gets).
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_change_list_build import ColdReadTarget
from nn.pinfo.prose_review.cold_read.run_cold_read.doc_header_find import LINK_TARGET, find_header
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import HEADING_MARK, INLINE_LINK, accepted_visible_text
from nn.pinfo.prose_review.nn_gdocs_check__common import MAX_WORDS_UNREAD
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

COLD_READ_DIR = Path(__file__).resolve().parents[1]
TEST_PLAN_ENDING, DESIGN_ENDING, CONTRACT_ENDING = "__test_plan", "__HLD", "__contract"  # of the titles of a subsystem's docs
PAGE_READ_TIMEOUT_S = 60
PAGE_TITLE = re.compile(r"\[\[([^\[\]\n]+)\]\]")  # how a page kept elsewhere links to another page

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class OwnContract:
    """The contract that belongs to a doc."""

    title: str
    of: str  # what the doc is, for the warning
    prompt_file: Path


def has_unchecked_promises(title: str, check: dict[str, Any]) -> bool:
    """Whether this is a contract with changed paragraphs that contract_promise_checker hasn't seen. check: what check_cold_read gave.

    A read of the whole page would count them as read. The checker sees only what changed_paragraphs_cold_read reads.
    """
    is_changed = check["output_state"] in ("changed", "changed_a_little")
    return title.endswith(CONTRACT_ENDING) and is_changed and (check.get("words_unread") or 0) > MAX_WORDS_UNREAD


def find_own_contract(target: ColdReadTarget) -> OwnContract | None:
    if target.title.endswith(TEST_PLAN_ENDING):
        return OwnContract(
            target.title.removesuffix(TEST_PLAN_ENDING) + CONTRACT_ENDING, "test plan", COLD_READ_DIR / "cold_read_test_plan_contract__prompt.md"
        )
    if target.title.endswith(DESIGN_ENDING) and (title := find_title_in_header(target, CONTRACT_ENDING)):
        return OwnContract(title, "design", COLD_READ_DIR / "cold_read_design_contract__prompt.md")
    return None


def find_title_in_header(target: ColdReadTarget, ending: str) -> str | None:
    """The words of the first link in the header that end so, such as in __contract. In a file, a title there counts without an address too."""
    before_rule = None if target.before_rule is None else HEADING_MARK.sub("", accept_suggestions(target.before_rule))
    header = find_header(HEADING_MARK.sub("", target.text_with_links or target.text), before_rule) or ""
    if target.doc:
        links = sorted([*INLINE_LINK.finditer(header), *PAGE_TITLE.finditer(header)], key=lambda link: link.start())
        titles = [link[1].strip() for link in links]
    else:
        titles = re.findall(rf"(?<![\w/.-])\w[\w-]*{ending}(?![\w-]|\.\w)", LINK_TARGET.sub("]", header))
    return next((title for title in titles if title.endswith(ending)), None)


def read_page_of_subsystem(title: str, account: str, *, runner: Runner, nn_gdocs_bin: Path) -> str:
    """The page's text, with every pending suggestion accepted and each link reduced to its words. NnGdocsError if it can't be read."""
    data = run_nn_gdocs(
        ["read", title, "--link_addresses", "--pending_suggestions", "mark"], account=account, nn_gdocs=nn_gdocs_bin, timeout_s=PAGE_READ_TIMEOUT_S, run=runner
    )
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise NnGdocsError("nn-gdocs read gave no text")
    shown, _ = accepted_visible_text(text, data.get("suggestions"), keeps_heading_marks=True)
    return shown.strip()


def read_own_contract(tool_name: str, contract: OwnContract, account: str, *, runner: Runner, nn_gdocs_bin: Path, warnings: list[str]) -> str | None:
    """The part of the brief that holds the contract. None if it can't be read; then stderr and warnings say so."""
    try:
        text = read_page_of_subsystem(contract.title, account, runner=runner, nn_gdocs_bin=nn_gdocs_bin)
    except NnGdocsError as error:
        warning = (
            f"can't read {contract.title}, the contract that belongs to this {contract.of}: {str(error).rstrip('.')}. So defect_hunt gets the {contract.of.removeprefix('test ')} "
            "without it, and can report as missing what the contract says. Before you fix such a finding, look in the contract, if there is one. "
            "Don't run the read again only for this."
        )
        print(f"{tool_name}: {warning}", file=sys.stderr)
        warnings.append(warning)
        return None
    return read_prompt_file(contract.prompt_file, title=contract.title, contract=text)


if __name__ == "__main__":
    print("contract_of_doc: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
