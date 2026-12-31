"""A trial of a text that asks coders to simplify new code: show it to the sessions in the trial's share, and log each branch and pull request.

maintenance_manager reads the log. When the trial ends, delete this module and its call in task_to_pull_request. What the
agent sees must show neither its half nor that there is a trial, because a coder who knows may work differently.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_standing_text import find_agent_kind
from nn.common.json_file__common import append_json_line
from nn.common.nn_agents_config__common import nn_agents_config_path
from nn.common.trial_share__common import is_session_in_trial
from nn.design_to_main.git_and_github.git_and_github_messages__common import fill_message

TRIAL = "simplify_new_code"  # its percentage is in trial_percentages in nn-agents.json
LOG_FILE = Path(".local/state/NN_logs/design_to_main/git_and_github/simplify_new_code_trial/draws.jsonl")  # below the home folder, on ned-box
SESSION_VARIABLE = "CLAUDE_CODE_SESSION_ID"  # Claude Code sets it, and subagents have their parent's


def draw_and_log_simplify_new_code(command: str, agent: str, branch: str, home: Path, environ: Mapping[str, str], platform: str) -> dict:
    """Log this start or open. Return what to add to its result: simplify_before_review, if this session sees the text, or warnings."""
    session_id = environ.get(SESSION_VARIABLE)
    if not session_id or platform == "darwin" or find_agent_kind(agent.replace("-", "_")) == "test_coder":
        return {}
    in_trial = is_session_in_trial(TRIAL, session_id, nn_agents_config_path(home))
    shown = in_trial and command == "start"
    line = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": command,
        "agent": agent,
        "branch": branch,
        "session_id": session_id,
        "in_trial": in_trial,
        "shown": shown,
    }
    try:
        append_json_line(home / LOG_FILE, line)
    except OSError as error:  # a text that no log line records would spoil the count
        return {"warnings": [fill_message("simplify_new_code_log_failed", command=command, error=type(error).__name__)]}
    return {"simplify_before_review": fill_message("simplify_new_code_before_review")} if shown else {}


if __name__ == "__main__":
    sys.stderr.write("task_to_pull_request: run the package instead: uv run python -m nn.design_to_main.git_and_github.task_to_pull_request --help\n")
    sys.exit(2)
