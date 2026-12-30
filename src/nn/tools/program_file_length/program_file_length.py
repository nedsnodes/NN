"""The rule set of changed_files_check for long program files: it reminds an agent to split one that its branch adds or changes.

The target is in tool_and_meta_tool_writing__AA, section 11. program_file_length__messages.md says it to the agent.
"""

from __future__ import annotations

import re
from collections.abc import Collection

from nn.tools.changed_files_check.rule_set_types import Change, FileLookup, Finding

MAX_LINES = 800
PROGRAM_FILE = re.compile(r"src/.+\.(?:py|sh|mjs)")
TEST_FILE = re.compile(r"(?:.*/)?tests/.*|.*_test\.\w+")


def judge(changes: Collection[Change], file_lookup: FileLookup) -> list[Finding]:
    findings = []
    for change in changes:
        if change.kind == "deleted" or not PROGRAM_FILE.fullmatch(change.path) or TEST_FILE.fullmatch(change.path):
            continue
        text = file_lookup.read(change.path) or ""
        lines = text.count("\n") + (not text.endswith("\n"))
        if lines <= MAX_LINES:
            continue
        # A squash merge leaves a branch's old changes in its diff, although main has them.
        if change.kind == "changed" and file_lookup.read_on_main(change.path) == text:
            continue
        findings.append(Finding(change.path, "program_file_length", values={"lines": str(lines)}, action="remind"))
    return findings
