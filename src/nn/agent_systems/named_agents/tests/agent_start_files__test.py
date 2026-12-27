"""The real list of start docs names only docs and sections that are in the repository (section 2 of agent_systems__contract, "Start docs").

affected_tests_run runs a test for a change to a doc only if the test's file holds the doc's file name, so DOC_NAMES has to name each listed doc."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[5]
LIST = "src/nn/agent_systems/agent_instructions/agent_start_files.json"
DOC_NAMES = {"NN__AA.md", "NN_principles.md", "NN_glossary.md", "naming__AA.md"}
AGENTS = {
    "nn-leader": "nn-leader",
    "trial_test_manager": "test_manager",
    "trial_test_coder": "test_coder",
    "trial_coder": "coder",
    "trial_manager": "manager",
    "trial": "other",
}


def first_line_of_a_copy(doc):
    """A doc's first line is its own, and a copy has it whatever sections are listed: without links to .md files and escapes."""
    return re.sub(r"\[([^\]]*)\]\([^)]*\.md\)", r"\1", doc.splitlines()[0]).replace("\\_", "_")


@pytest.mark.parametrize(("agent_name", "kind"), AGENTS.items())
def test_every_listed_doc_and_section_reaches_a_new_session(box, start_and_read_prompt, kind):
    kinds = json.loads((ROOT / LIST).read_text(encoding="utf-8"))["kinds"]
    listed = {entry["file"] for entries in kinds.values() for entry in entries}
    assert {Path(path).name for path in listed} <= DOC_NAMES
    docs = {path: (ROOT / path).read_text(encoding="utf-8") for path in listed}
    box.push_start_docs(docs, kinds)
    text = start_and_read_prompt()[1]
    says_what_is_missing = [
        line for line in text.splitlines() if not line.startswith("@/") and any(name in line for name in ("agent_systems_manager", *listed))
    ]
    assert says_what_is_missing == []
    copies = "".join(box.read_start_docs(text)).splitlines()
    assert kinds[kind] and all(first_line_of_a_copy(docs[entry["file"]]) in copies for entry in kinds[kind])
