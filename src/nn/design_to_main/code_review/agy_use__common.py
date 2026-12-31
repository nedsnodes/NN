"""When agy reviews, and with which model: spared until its weekly limit starts anew, then a trial of medium effort. Both end by themselves.

Until AGY_TRIAL_START, agy doesn't review a pull request in its first round, unless codex doesn't review it or it changes something in
RISKY_PATHS. It still stands in for codex and breaks ties. From then until AGY_TRIAL_END, half of the pull requests get
its review at medium effort.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

AGY_TRIAL_START = datetime(2027, 1, 4, 21, 40, tzinfo=UTC)  # agy's weekly limit starts anew at 21:39:13
AGY_TRIAL_END = datetime(2027, 1, 18, 21, 40, tzinfo=UTC)
AGY_HIGH_MODEL = "gemini-4-neon-high"
AGY_MEDIUM_MODEL = "gemini-4-neon-medium"
AGY_MODELS = (AGY_HIGH_MODEL, AGY_MEDIUM_MODEL)
# What a path starts with. A choice of where agy's few reviews go, not all programs that touch a token: codex and Claude review those too.
RISKY_PATHS = (
    ".github/",
    "src/nn/agent_systems/named_agents/named_agent_git",  # the agents' GitHub sign-in
    "src/nn/design_to_main/code_review/",
    "src/nn/design_to_main/git_and_github/",
    "src/nn/design_to_main/merge/",
    "src/nn/identity_and_security/",
    "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/agent_oauth_tokens.py",
)


def is_agy_spared(now: datetime) -> bool:
    return now < AGY_TRIAL_START


def changes_risky_program(changed: list[str]) -> bool:
    """Whether a pull request with these changed paths changes a program, or a prompt of one, in RISKY_PATHS. Tests and other .md files don't count."""
    return any(path.startswith(RISKY_PATHS) and "/tests/" not in path and (path.endswith("__prompt.md") or not path.endswith(".md")) for path in changed)


def choose_agy_model(number: int, now: datetime) -> str:
    """The halves follow neither even and odd numbers nor build_root_cause_step's halves, which decide other things in reviews."""
    return AGY_MEDIUM_MODEL if AGY_TRIAL_START <= now < AGY_TRIAL_END and number % 4 in (1, 2) else AGY_HIGH_MODEL


if __name__ == "__main__":
    print("agy_use__common: a library module of agy's reviews; there is nothing to run", file=sys.stderr)
    sys.exit(2)
