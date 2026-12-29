"""Find in a doc's header the links that would send its readers to the wrong pages (docs_system__AA, section 5).

Two things are wrong: a "Related:" line, whose links belong in the two lines for those who use the system and those who change it;
and, on a page for using a system, a link in the line for users to a page that is only for changing one, such as a design.
pinfo__runbook, "Which Kind of Page Is for Whom", says which kinds of page are for what.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.doc_header__common import USE_LINE_START
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import SPECIAL_SUBTYPES, Doc, extract_header_text
from nn.pinfo.docs_system.doc_header_sweep.new_doc_check import find_linked_doc_ids

RELATED_LINE = "related_line"
LINK_FOR_CHANGING = "link_for_changing "  # followed by the title of the page that it leads to
MESSAGE_PROMPT_FILE = Path(__file__).with_name("link_lines_message__prompt.md")
_NEVER_LINKED_ENDS = ("__test_plan", "_risky_cases__list")  # docs_system__AA, section 3
_FOR_CHANGING_ENDS = ("__HLD", "__deferred", "__contract", *_NEVER_LINKED_ENDS)
_RELATED_RE = re.compile(r"(?<!\w)Related:")  # some headers have it on the Parent line
_LINE_FOR_USERS_RE = re.compile(rf"^\W*(?:{USE_LINE_START}):.*", re.IGNORECASE | re.MULTILINE)


def find_link_line_problems(doc: Doc, markdown: str, docs: dict[str, Doc]) -> list[str]:
    """docs: every doc of the tree, by ID."""
    header = extract_header_text(markdown)
    problems = [RELATED_LINE] if _RELATED_RE.search(header) else []
    if doc.name.endswith(_FOR_CHANGING_ENDS) or doc.subtype in SPECIAL_SUBTYPES:
        return problems
    linked = {docs[doc_id].name for line in _LINE_FOR_USERS_RE.findall(header) for doc_id in find_linked_doc_ids(line) if doc_id in docs}
    return problems + [LINK_FOR_CHANGING + name for name in sorted(linked) if name.endswith(_FOR_CHANGING_ENDS)]


def describe_problem(problem: str) -> str:
    if problem == RELATED_LINE:
        return 'it still has "Related:". Sort its links into the two lines described below, leave out those that a reader of this page has no need to open, and delete "Related:".'
    linked = problem.removeprefix(LINK_FOR_CHANGING)
    if linked.endswith(_NEVER_LINKED_ENDS):
        return f"its line for users links to {linked}. Delete that link: no page links to that one, because the instructions of whoever needs it name it."
    return f"its line for users links to {linked}. Move that link to the line for those who change the system."


def build_link_line_message(problems: list[tuple[Doc, str]]) -> str:
    lines = []
    for doc, problem in problems:
        title = re.sub(r"([][])", r"\\\1", doc.name)
        lines.append(f"- [{title}](https://docs.google.com/document/d/{doc.doc_id}/edit): {describe_problem(problem)}")
    return read_prompt_file(MESSAGE_PROMPT_FILE, problems="\n".join(lines))


if __name__ == "__main__":
    sys.stderr.write("link_lines_check: Run the package instead: uv run python -m nn.pinfo.docs_system.doc_header_sweep --apply\n")
    sys.exit(2)
