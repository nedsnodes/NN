"""How agy's reviews are kept few until its weekly limit starts anew. At AGY_SPARED_UNTIL this ends by itself.

Until then, agy doesn't review a pull request in its first round, unless codex doesn't review it or it changes something in
RISKY_PATHS. It still stands in for codex and breaks ties.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

AGY_SPARED_UNTIL = datetime(2027, 1, 4, 21, 40, tzinfo=UTC)  # agy's weekly limit starts anew at 21:39:13
# What a path starts with. A choice of where agy's few reviews go, not all programs that touch a token: codex and Claude review those too.
RISKY_PATHS = (
    ".github/",
    "project_settings.json",  # the reviewers' rules and which trials hold
    "src/nn/agent_systems/named_agents/named_agent_git",  # the agents' GitHub sign-in
    "src/nn/design_to_main/code_review/",
    "src/nn/design_to_main/git_and_github/",
    "src/nn/design_to_main/merge/",
    "src/nn/identity_and_security/",
    "src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/agent_oauth_tokens.py",
)
PROMPT_ENDINGS = ("__prompt.md", "_brief_parts__messages.md")  # the second: the words for the slots of the reviewers' prompts


def is_agy_spared(now: datetime) -> bool:
    return now < AGY_SPARED_UNTIL


def is_program(path: str) -> bool:
    """Whether the file is a program, or a prompt or setting of one. Tests and other .md files aren't."""
    return "/tests/" not in path and (path.endswith(PROMPT_ENDINGS) or not path.endswith(".md"))


def changes_risky_program(changed: list[str]) -> bool:
    """Whether a pull request with these changed paths changes a program in RISKY_PATHS."""
    return any(path.startswith(RISKY_PATHS) and is_program(path) for path in changed)


if __name__ == "__main__":
    print("agy_sparing__common: a library module of agy's reviews; there is nothing to run", file=sys.stderr)
    sys.exit(2)
