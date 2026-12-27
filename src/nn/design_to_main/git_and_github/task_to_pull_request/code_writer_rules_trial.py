"""A trial of three rules for whoever writes code: draw which sessions see them, and log each branch and pull request.

code_review_system_manager runs the trial and reads the log. When it ends, delete this module and its calls in
task_to_pull_request. What the agent sees must show neither its half nor that there is a trial, because an author who
knows may work differently.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

TRIAL_FOLDER = Path(".local/state/nn-agents/code-review/code_writer_rules_trial")  # below the home folder, on ned-box
SESSION_VARIABLE = "CLAUDE_CODE_SESSION_ID"  # Claude Code sets it, and subagents have their parent's
RULES = """\
Before you ask for reviews:
- Run it on real input. Run the changed code on the input of its kind that NN already has (docs, transcripts, pull requests), \
not only on examples you made up, and read what comes out. Run it read-only or on a copy. If there is too much input, or each \
run costs money, take a varied sample. Then try the other forms that the input takes in ordinary use, such as empty, several, \
quoted or nested.
- Run it again. If the code saves something or runs repeatedly, run it twice in a row, and once after a run that stopped partway.
- Search for what is now false. Search the whole repo, including the exported docs, for the old name, value or wording of \
everything you changed. Correct each place that is now false: code, tests, --help, docs (in Drive), prompts and skills. If a \
file isn't yours to open or change, only list its name (git grep -l) and tell its owner."""


def draw_half(session_id: str) -> str:
    return "no_rules" if hashlib.sha256(f"code_writer_rules_trial:{session_id}".encode()).digest()[0] % 2 else "rules"


def draw_and_log(command: str, agent: str, branch: str, home: Path, environ: Mapping[str, str], platform: str) -> dict:
    """Log this start or open. Return what to add to its result: before_review, the rules, if this session sees them, and warnings."""
    session_id = environ.get(SESSION_VARIABLE)
    if not session_id or platform == "darwin" or agent.replace("-", "_").endswith("_test_coder"):
        return {}
    folder, half, added, problems = home / TRIAL_FOLDER, draw_half(session_id), {}, []
    try:
        show_rules = json.loads((folder / "trial.json").read_text(encoding="utf-8"))["show_rules"]
        if not isinstance(show_rules, bool):
            raise TypeError("show_rules is neither true nor false")
    except (OSError, ValueError, KeyError, TypeError) as error:
        show_rules = False
        problems.append(f"a settings file can't be used ({type(error).__name__})")
    shown = command == "start" and half == "rules" and show_rules
    line = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": command,
        "agent": agent,
        "branch": branch,
        "session_id": session_id,
        "half": half,
        "shown": shown,
    }
    try:
        with (folder / "draws.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(line) + "\n")
    except OSError as error:
        shown = False  # rules that no log line records would spoil the count
        problems.append(f"its log can't be written ({type(error).__name__})")
    if shown:
        added["before_review"] = RULES
    if problems:
        warning = (
            f"task_to_pull_request {command} did its work, but {' and '.join(problems)}. "
            "Go on with your task, and tell code_review_system_manager once, with this text."
        )
        added["warnings"] = [warning]
    return added


if __name__ == "__main__":
    sys.stderr.write("task_to_pull_request: run the package instead: uv run python -m nn.design_to_main.git_and_github.task_to_pull_request --help\n")
    sys.exit(2)
