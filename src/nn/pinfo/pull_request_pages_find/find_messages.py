"""The messages to the authors of pull requests and to the owners of pages."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.nn_gdocs_run__common import Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.page_owners__common import SIDES_STAY_APART
from nn.pinfo.session_end_page_corrections.corrections__common import TEST_SYSTEMS_MANAGER
from nn.pinfo.session_end_page_corrections.daily import quote

SENDER = "pull_request_pages_find"
AUTHOR_FILE = Path(__file__).with_name("pull_request_pages_author_message__prompt.md")
GOT_IT_BEFORE = " You got this find before, as the author: do nothing about it if you left the page as it is on purpose."
OWNER_FILE = Path(__file__).with_name("pull_request_pages_owner_message__prompt.md")


def send_to_author(searched: dict[str, Any], run: Runner) -> str | None:
    """Why it failed, or None if the message is on its way. searched is the line of the log."""
    finds = "\n\n".join(_describe_find(find) for find in searched["finds"])
    text = read_prompt_file(AUTHOR_FILE, count=len(searched["finds"]), number=searched["number"], title=searched["title"], finds=finds)
    return run_send_named_agent_message(SENDER, searched["author"], text, run, can_wait=True).problem


def send_to_owner(recipient: str, finds: Sequence[tuple[dict[str, Any], dict[str, Any], bool]], run: Runner) -> str | None:
    """finds: each with its line searched, and whether the author's message was sent."""
    described = []
    for searched, find, was_author_told in finds:
        author = f", by {searched['author']}" if searched["author"] else ""
        told = "" if not was_author_told else GOT_IT_BEFORE if searched["author"] == recipient else " The author has been told too."
        described.append(f"{_describe_find(find)}\nSeen at NN PR {searched['number']}, {searched['title']}{author}.{told}")
    side = f"\n\n{SIDES_STAY_APART}" if recipient == TEST_SYSTEMS_MANAGER else ""
    text = read_prompt_file(OWNER_FILE, count=len(finds), finds="\n\n".join(described)) + side
    return run_send_named_agent_message(SENDER, recipient, text, run, can_wait=True).problem


def _describe_find(find: dict[str, Any]) -> str:
    harm = "it would send an agent the wrong way" if find["misleads"] else "it is out of date or incomplete"
    return f"## {find['page']}: {harm}\n{quote(find['sentence'])}\nThe problem, seen in {find['file']}:\n{quote(find['problem'])}"


if __name__ == "__main__":
    sys.stderr.write("find_messages is not a command: run uv run --project ~/NN python -m nn.pinfo.pull_request_pages_find\n")
    sys.exit(2)
