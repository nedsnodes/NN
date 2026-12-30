"""Remind the agent that has a text cold-read to try the new text on the kept cases, if the text once misled an agent.

run_cold_read and changed_paragraphs_cold_read put it into steps_after_the_read. prose_review__contract, section 1, Kept cases, has the rule.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

KEPT_CASES_FOLDER = Path(".local/state/nn-agents/prose_review_system_manager/misled_text_cases")  # in the home folder
TRIED_TEXT_FILE = "temp/tried_text.md"  # where the kept cases look for the text
_WHAT_TO_DO = (
    "An earlier version of this text misled an agent, and that case is kept. So try the new text on its kept cases: run the commands below once, "
    "after your last fix and before the new text is used, from the top directory of an NN worktree. The last command should end with pass, which means that all "
    "3 runs of every case were right. If a case fails, mend the text, save it again as below, and try it again. "
    'prose_review__AA, section "Try Out a Mended Text", says more.'
)


def find_kept_cases_file(title: str, home: Path) -> Path | None:
    """The file with the cases that are kept for the text with this title, or None if there is none."""
    file = home / KEPT_CASES_FOLDER / f"{title}__agent_eval.json"
    # Unlike Path.is_file, this raises no error for a title that is too long or a folder that it may not look into.
    return file if os.path.isfile(file) else None


def build_kept_cases_reminder(title: str, *, home: Path, account: str, doc: str | None = None, file: Path | None = None) -> str | None:
    """The reminder, which ends in a line with a command, or None if no cases are kept for this title.

    doc: the Google Doc as the caller named it. file: the file that was read. Neither: the text came from stdin.
    """
    cases_file = find_kept_cases_file(title, home)
    if cases_file is None:
        return None
    lines = [f"{_WHAT_TO_DO} First save the whole new text, with your fixes in it, as {TRIED_TEXT_FILE}{':' if doc else '.'}"]
    if doc:
        lines.append(_build_save_command(doc, account))
    else:
        if file:
            lines += [
                "If your fixes go into the file, or the file is a draft that isn't in its Google Doc yet, copy the file:",
                f"mkdir -p temp && cp {shlex.quote(str(file.resolve()))} {TRIED_TEXT_FILE}",
            ]
        lines += [
            f"If {'the file' if file else 'the text that you gave'} is an export of a Google Doc, so that your fixes go into that doc, save the doc's text instead:",
            _build_save_command(title, account),
        ]
    lines += ["Then try that text on the kept cases:", f"uv run python -m nn.test_systems.agent_eval_run {shlex.quote(str(cases_file.absolute()))} --runs 3"]
    return "\n".join(lines)


def _build_save_command(doc: str, account: str) -> str:
    return f"mkdir -p temp && nn-gdocs --account {shlex.quote(account)} read {shlex.quote(doc)} --format text --pending_suggestions apply > {TRIED_TEXT_FILE}"


if __name__ == "__main__":
    print("kept_cases_reminder_build: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
