"""Fill in a message for an agent from git_and_github__messages.md, which holds all of this subsystem's.

It is stdlib only and runs on the Mac's own python3 (3.9), because agent_tool_call_check and git_hook_check, which run by their path, use it too.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

MESSAGES_FILE = Path(__file__).resolve().with_name("git_and_github__messages.md")


def read_messages(messages_file: Path) -> dict[str, str]:
    """Each section's text by its name, with its line breaks."""
    sections = (section.partition("\n") for section in f"\n{messages_file.read_text(encoding='utf-8')}".split("\n## ")[1:])
    return {name.strip(): text.strip("\n") for name, _, text in sections}


def fill_message(name: str, messages_file: Path = MESSAGES_FILE, **values: object) -> str:
    """The message with each {word} replaced by its value. Never raises: a check whose message can't be read must still refuse."""
    try:
        return re.sub(r"\{(\w+)\}", lambda word: str(values[word[1]]), read_messages(messages_file)[name])
    except (OSError, ValueError, KeyError) as error:
        shown = ", ".join(f"{word}: {value}" for word, value in values.items())
        return f"{name.replace('_', ' ')} ({shown}). The text that says what to do is missing ({error!r}): tell git_and_github_manager."


if __name__ == "__main__":
    sys.stderr.write("git_and_github_messages__common: import it; it is no command\n")
    sys.exit(2)
