"""The standing text of a named agent: what named_agent_start adds to its system prompt.

It is built from the agent's instructions file. If that file has the heading "Durable", the standing text is that part, then the
shared text for the agent's kind, the one for all named agents, in half of the sessions the paragraph of the advisor trial
(named_agent_advisor_trial.py), and a line on the hook that renews all this after a compaction
(named_agent_standing_text_hook.py). The part "At the Start" goes into the first prompt of a new session instead. A file without
the heading "Durable" is the standing text as it is.

It is a helper of named_agent_start and of that hook, not a command.
"""

from __future__ import annotations

import os
import re
import sys
import uuid
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_instructions_export import MARKDOWN_FENCE_PATTERN
from nn.common.prompt_file__common import read_prompt_file

DURABLE_HEADING = "Durable"
AT_THE_START_HEADING = "At the Start"
MARKDOWN_HEADING_PATTERN = re.compile(r"(#{1,6})\s+(.*?)[\s#]*")
SHARED_TEXT_FOR_ALL = "named_agent_standing_text__prompt.md"
ADVISOR_TRIAL_LINE = "advisor_trial_line__prompt.md"
# The first that fits the name counts, so test_manager comes before manager, and test_coder before coder.
AGENT_KIND_PATTERNS = {
    "nn-leader": re.compile("nn-leader"),
    "test_manager": re.compile(r".*_test_manager"),
    "test_coder": re.compile(r".*_test_coder(?:_\d+)?"),
    "coder": re.compile(r".*_coder(?:_\d+)?"),
    "manager": re.compile(r".*_manager"),
}
OTHER_AGENT_KIND = "other"
SHARED_TEXTS_FOR_KINDS = {
    "test_manager": "test_manager_standing_text__prompt.md",
    "test_coder": "test_coder_standing_text__prompt.md",
    "coder": "coder_standing_text__prompt.md",
}
AFTER_COMPACTION_PROMPT_FILE = Path(__file__).with_name("named_agent_standing_text_after_compaction__prompt.md")


def find_instructions_part(instructions: str, title: str) -> str | None:
    """The text from the heading title, without it, to the next heading of the same or a higher level; None if no heading has that title."""
    part: list[str] | None = None
    part_level = 0
    in_fence = False
    for line in instructions.splitlines():
        in_fence ^= bool(MARKDOWN_FENCE_PATTERN.match(line))
        heading = None if in_fence else MARKDOWN_HEADING_PATTERN.fullmatch(line)
        level = len(heading.group(1)) if heading else 0
        if part is None:
            if heading and heading.group(2).strip("* ") == title:  # Google exports a bold heading with asterisks
                part, part_level = [], level
        elif heading and level <= part_level:
            break
        else:
            part.append(line)
    return None if part is None else "\n".join(part).strip()


def read_at_the_start_part(instructions_file: Path) -> str:
    """What only the first prompt of a new session holds; "" if the instructions have no such part, or no part "Durable"."""
    instructions = instructions_file.read_text(encoding="utf-8")
    if find_instructions_part(instructions, DURABLE_HEADING) is None:
        return ""
    return find_instructions_part(instructions, AT_THE_START_HEADING) or ""


def find_agent_kind(name: str) -> str:
    return next((kind for kind, pattern in AGENT_KIND_PATTERNS.items() if pattern.fullmatch(name)), OTHER_AGENT_KIND)


def find_shared_texts(name: str, shared_texts: Path, *, with_advisor_trial_line: bool = False) -> list[Path]:
    """The files that NAME's standing text takes in after its own part "Durable"."""
    kind_text = SHARED_TEXTS_FOR_KINDS.get(find_agent_kind(name))
    trial_line = ADVISOR_TRIAL_LINE if with_advisor_trial_line else None
    return [shared_texts / file for file in (kind_text, SHARED_TEXT_FOR_ALL, trial_line) if file]


def build_standing_text(name: str, instructions_file: Path, shared_texts: Path, *, with_advisor_trial_line: bool = False) -> str:
    """Raises PromptFileError if a shared text is missing or unusable, and OSError or UnicodeDecodeError if the instructions file is."""
    instructions = instructions_file.read_text(encoding="utf-8")
    durable = find_instructions_part(instructions, DURABLE_HEADING)
    if durable is None:
        return instructions
    pieces = [
        durable,
        *(read_prompt_file(file, name=name) for file in find_shared_texts(name, shared_texts, with_advisor_trial_line=with_advisor_trial_line)),
        read_prompt_file(AFTER_COMPACTION_PROMPT_FILE, instructions=instructions_file),
    ]
    return "\n\n".join(filter(None, (piece.strip() for piece in pieces))) + "\n"


def write_standing_text(name: str, instructions_file: Path, shared_texts: Path, target: Path, *, with_advisor_trial_line: bool = False) -> bool:
    """Write the standing text to target in one step; return whether target changed. Raises what build_standing_text does, and OSError.

    If it fails, target is deleted if possible: the session then gets the instructions file, and the hook must not take an old target for it.
    """
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}")
    try:
        text = build_standing_text(name, instructions_file, shared_texts, with_advisor_trial_line=with_advisor_trial_line)
        if target.is_file() and target.read_text(encoding="utf-8") == text:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, target)
    except (OSError, ValueError):
        for file in (temporary, target):
            try:
                file.unlink(missing_ok=True)
            except OSError:
                pass  # the first error is the one to report
        raise
    return True


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
