"""The real lists of start docs and of glossaries name only docs and sections that are in the repository (section 2 of agent_systems__contract, "Start docs").

affected_tests_run runs a test for a change to a doc only if the test's file holds the doc's file name, so DOC_NAMES has to name each listed doc and glossary."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[5]
LIST = "src/nn/agent_systems/agent_instructions/agent_start_files.json"
GLOSSARIES_LIST = "src/nn/pinfo/glossaries/glossaries_list.json"
DOC_NAMES = {"NN__AA.md", "agents_roster.md", "NN_glossary.md", "naming__AA.md", "agent_systems__glossary.md", "pinfo__glossary.md", "tools__glossary.md"}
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


def longest_plain_line(glossary):
    """A line that is the glossary's own, and that a copy holds unchanged, because it has no link or escape. The first lines of two glossaries can be the same."""
    return max((line for line in glossary.splitlines() if "[" not in line and "\\" not in line), key=len)


@pytest.mark.parametrize(("agent_name", "kind"), AGENTS.items())
def test_every_listed_doc_and_section_reaches_a_new_session(box, start_and_read_prompt, kind):
    kinds = json.loads((ROOT / LIST).read_text(encoding="utf-8"))["kinds"]
    listed = {entry["file"] for entries in kinds.values() for entry in entries if "file" in entry}
    glossaries = json.loads((ROOT / GLOSSARIES_LIST).read_text(encoding="utf-8"))["glossaries"]
    listed |= {entry["file"] for entry in glossaries}
    assert {Path(path).name for path in listed} <= DOC_NAMES
    docs = {path: (ROOT / path).read_text(encoding="utf-8") for path in listed}
    box.push_start_docs(docs, kinds, glossaries)
    text = start_and_read_prompt()[1]
    signs = ("agent_systems_manager", "glossaries_manager", *listed)
    says_what_is_missing = [line for line in text.splitlines() if not line.startswith("@/") and any(sign in line for sign in signs)]
    assert says_what_is_missing == []
    copies = "".join(box.read_start_docs(text)).splitlines()
    assert kinds[kind] and all(first_line_of_a_copy(docs[entry["file"]]) in copies for entry in kinds[kind] if "file" in entry)
    if {"generated": "own_team"} in kinds[kind]:
        assert any(f"{agent_name.split('_')[0]}_manager" in line for line in copies)
    if kind == "nn-leader":  # it gets every subsystem's glossary
        assert all(longest_plain_line(docs[entry["file"]]) in copies for entry in glossaries if entry["agent_name_starts"])
