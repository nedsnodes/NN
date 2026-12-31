"""Ask a mini-agent which sentences on NN's pages a pull request makes wrong."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup, run_mini_agent_job
from nn.common.nn_gdocs_run__common import Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.pull_request_pages_find.page_place import find_place
from nn.pinfo.pull_request_pages_find.pull_request_change import Change, PullRequest
from nn.pinfo.user_talk__common import read_last_object

SETUP_FILE = Path(__file__).with_name("pages_finder__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("pull_request_pages_finder__prompt.md")
MAX_DIFF_CHARACTERS = 150_000
WORKED_FROM_S = 60  # a claude that ends sooner without a price has done no work worth counting
TEXT_FIELDS = ("page", "sentence", "problem", "file")


@dataclass(frozen=True)
class FinderAnswer:
    cost_usd: float | None  # None if it isn't known
    seconds: float | None
    finds: list[dict[str, Any]] = field(default_factory=list)
    dropped: int = 0
    problem: str | None = None  # why there is no usable answer
    claude_failed: bool = False  # claude itself failed, as at a usage limit


def ask_pages_finder(pull_request: PullRequest, change: Change, folder: Path, pages: Mapping[str, str], home: Path, run: Runner) -> FinderAnswer:
    """folder has the code in repo/ and the pages in pages/."""
    setup = read_mini_agent_setup(SETUP_FILE)
    brief = read_prompt_file(PROMPT_FILE, title=pull_request.title, description=pull_request.body, change=change.diff[:MAX_DIFF_CHARACTERS])
    pack_folder = home / ".local/state/nn-agents/mini-agent-packs"
    record = run_mini_agent_job(setup, build_mini_agent_context_pack(setup, home), brief, cwd=folder, pack_dir=pack_folder, runner=run)
    cost, seconds = record.get("cost_usd"), record.get("wall_s")
    if record["output_state"] == "error":
        claude_failed = record["state"] != "timed_out"
        if claude_failed and cost is None and (seconds is None or seconds < WORKED_FROM_S):
            cost = 0
        return FinderAnswer(cost, seconds, problem="; ".join(record["reasons"]), claude_failed=claude_failed)
    answer = read_last_object(record["result"], ("output_state",))
    if answer is None or answer["output_state"] != "searched" or not isinstance(answer.get("finds"), list):
        return FinderAnswer(cost, seconds, problem="its answer isn't the JSON object that was asked for")
    finds = [find for given in answer["finds"] if (find := _complete_find(given, pages, pull_request.named_pages))]
    return FinderAnswer(cost, seconds, finds, len(answer["finds"]) - len(finds))


def _complete_find(given: Any, pages: Mapping[str, str], named_pages: list[str]) -> dict[str, Any] | None:
    if not isinstance(given, dict) or not isinstance(given.get("misleads"), bool):
        return None
    texts = {name: given.get(name) for name in TEXT_FIELDS}
    if not all(isinstance(text, str) and text.strip() for text in texts.values()):
        return None
    page = texts["page"].strip().removesuffix(".md")
    place = find_place(pages.get(page, ""), texts["sentence"])
    if place is None:
        return None
    return {"id": uuid.uuid4().hex, **texts, "page": page, "misleads": given["misleads"], "was_named": page in named_pages, **asdict(place)}


if __name__ == "__main__":
    sys.stderr.write("pages_finder is not a command: run uv run --project ~/NN python -m nn.pinfo.pull_request_pages_find\n")
    sys.exit(2)
