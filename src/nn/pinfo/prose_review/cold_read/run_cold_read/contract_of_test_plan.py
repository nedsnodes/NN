"""The contract that a cold reader of a test plan gets with the plan.

A test plan gives each expected result in short and leaves the exact promises to the contract of its subsystem. A reader without that contract asks
for what it says (cold_read__HLD, section 1).
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.cold_read.run_cold_read.visible_text__common import accepted_visible_text

PROMPT_FILE = Path(__file__).resolve().parents[1] / "cold_read_test_plan_contract__prompt.md"
TEST_PLAN_ENDING, CONTRACT_ENDING = "__test_plan", "__contract"  # of the titles of a subsystem's test plan and its contract
CONTRACT_READ_TIMEOUT_S = 60

Runner = Callable[..., subprocess.CompletedProcess]


def is_test_plan(title: str) -> bool:
    return title.endswith(TEST_PLAN_ENDING)


def read_contract_of_test_plan(tool_name: str, title: str, account: str, *, runner: Runner, nn_gdocs_bin: Path, warnings: list[str]) -> str | None:
    """The part of the brief that holds the contract that belongs to this test plan. None if it can't be read; then stderr and warnings say so."""
    contract = title.removesuffix(TEST_PLAN_ENDING) + CONTRACT_ENDING
    try:
        data = run_nn_gdocs(
            ["read", contract, "--link_addresses", "--pending_suggestions", "mark"],
            account=account,
            nn_gdocs=nn_gdocs_bin,
            timeout_s=CONTRACT_READ_TIMEOUT_S,
            run=runner,
        )
        text = data.get("text")
        problem = None if isinstance(text, str) and text.strip() else "nn-gdocs read gave no text"
    except NnGdocsError as error:
        problem = str(error)
    if problem:
        warning = (
            f"can't read {contract}, the contract that belongs to this test plan: {problem.rstrip('.')}. So defect_hunt gets the plan without it, and can report as "
            "missing what the contract says. Before you fix such a finding, look in the contract, if there is one. Don't run the read again only for this."
        )
        print(f"{tool_name}: {warning}", file=sys.stderr)
        warnings.append(warning)
        return None
    shown, _ = accepted_visible_text(text, data.get("suggestions"), keeps_heading_marks=True)
    return read_prompt_file(PROMPT_FILE, title=contract, contract=shown.strip())


if __name__ == "__main__":
    print("contract_of_test_plan: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
