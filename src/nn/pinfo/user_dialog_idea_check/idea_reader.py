"""Ask a mini-agent what in one stretch of talk no page holds, what contradicts a page, and where the agent was wrong."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup, run_mini_agent_job
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.nn_gdocs_run__common import Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.common.transcript_read__common import hide_secrets
from nn.pinfo.docs_system.citation_check.quote_match import find_quote
from nn.pinfo.user_dialog_idea_check.dialog_ideas__common import refuse_direct_run
from nn.pinfo.user_dialog_idea_check.user_talk import Stretch, TalkTurn

SETUP_FILE = Path(__file__).with_name("user_dialog_idea_reader__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("user_dialog_idea_reader__prompt.md")
MAX_CHARACTERS_BEFORE = 1500  # of each turn before the stretch
MAX_QUOTE_CHARACTERS = 200  # the talks hold private matters
LEFT_OUT_WORDS = re.compile(r"\[?(?:\.\.\.|…)\]?")
ENDS_OF_PART = re.compile(r"\A(?:[\s,]|\.(?!\d))+|[\s.,]+\Z")  # but not the point of .5
FIELDS = {
    "ideas": ("idea", "user_quote", "page", "sentence", "delete_or_change", "private"),
    "contradictions": ("talk", "user_quote", "page", "page_quote", "who_is_wrong", "sentence", "private"),
    "agent_mistakes": ("user_quote", "what"),
}
NEVER_BLANK = ("idea", "talk", "page", "sentence", "what")


@dataclass(frozen=True)
class ReaderAnswer:
    cost_usd: float | None  # None if it isn't known
    seconds: float | None
    items: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # by the list's name in FIELDS
    unusable: int = 0
    problem: str | None = None  # why there is no usable answer
    claude_failed: bool = False  # claude itself failed, as at a usage limit


def ask_idea_reader(agent: str, stretch: Stretch, found: Sequence[str], home: Path, run: Runner) -> ReaderAnswer:
    """found: what was found lately in any talk, so that it isn't reported again."""
    setup = read_mini_agent_setup(SETUP_FILE)
    before = [_describe_turn(agent, turn, MAX_CHARACTERS_BEFORE) for turn in stretch.before]
    brief = read_prompt_file(
        PROMPT_FILE,
        agent=agent,
        found="\n".join(f"- {text}" for text in found) or "nothing",
        before="\n\n".join(before) or "nothing",
        stretch="\n\n".join(_describe_turn(agent, turn) for turn in stretch.turns),
    )
    record = run_mini_agent_job(
        setup,
        build_mini_agent_context_pack(setup, home),
        brief,
        cwd=home / "NN-pages",
        pack_dir=home / ".local/state/nn-agents/mini-agent-packs",
        runner=run,
    )
    cost, seconds = record.get("cost_usd"), record.get("wall_s")
    if record["output_state"] == "error":
        claude_failed = record["state"] != "timed_out"
        return ReaderAnswer(0 if claude_failed and cost is None else cost, seconds, problem="; ".join(record["reasons"]), claude_failed=claude_failed)
    given = record.get("answer") or read_last_object(record["result"], (*FIELDS, "problem"))  # mini_agent_start finds only one with an output_state
    answer = parse_answer(given)
    if answer is None:
        return ReaderAnswer(cost, seconds, problem=_describe_unusable_answer(given))
    items = {
        name: [_complete_item(item, speaker) for item in answer[name] if _is_usable(name, item) and (speaker := find_speaker(item["user_quote"], stretch))]
        for name in FIELDS
    }
    return ReaderAnswer(cost, seconds, items, sum(len(answer[name]) - len(items[name]) for name in FIELDS))


def read_last_object(text: str, names: Collection[str]) -> dict[str, Any] | None:
    """The last JSON object in the text that has one of these fields: sentences, also with braces, can stand around it."""
    found, start = None, text.find("{")
    while start != -1:
        try:
            value, end = json.JSONDecoder().raw_decode(text, start)
        except ValueError:
            end = start + 1
        else:
            if any(name in value for name in names):
                found = value
        start = text.find("{", end)
    return found


def _describe_unusable_answer(answer: Any) -> str:
    if isinstance(answer, dict) and answer.get("problem"):
        return f"it couldn't do its work: {hide_secrets(str(answer['problem']))}"
    return "its answer isn't the JSON object that was asked for"


def parse_answer(answer: Any) -> dict[str, list[Any]] | None:
    """The three lists of the reader's answer, or None if it isn't usable."""
    if not isinstance(answer, dict) or answer.get("output_state", "read") != "read" or not any(name in answer for name in FIELDS):
        return None  # such as one that says that it couldn't read the pages
    lists = {name: answer.get(name, []) for name in FIELDS}
    return lists if all(isinstance(items, list) for items in lists.values()) else None


def find_speaker(quote: str, stretch: Stretch) -> str | None:
    """Who said it in the stretch, the user first, or None if nobody did."""
    said_by = {turn.is_user for turn in stretch.turns if holds_quote(turn.text, quote)}
    return "user" if True in said_by else "agent" if said_by else None


def holds_quote(text: str, quote: str) -> bool:
    """Dots stand for words left out: the parts between them must be in the text, in their order."""
    parts = [part for piece in LEFT_OUT_WORDS.split(quote) if (part := ENDS_OF_PART.sub("", piece))]
    end = 0
    for part in parts:
        ends = [there[1] for there in find_quote(part, text, is_prose=True) if there[0] >= end]
        if not ends:
            return False
        end = min(ends)
    return bool(parts)


def _complete_item(item: dict[str, Any], speaker: str) -> dict[str, Any]:
    page = {"page": _clean_title(item["page"])} if "page" in item else {}
    return {**item, **page, "user_quote": item["user_quote"][:MAX_QUOTE_CHARACTERS], "quote_speaker": speaker}


def _clean_title(page: str) -> str:
    return page.strip().removesuffix(".md")


def _is_usable(list_name: str, item: Any) -> bool:
    if not isinstance(item, dict) or not all(name in item for name in FIELDS[list_name]):
        return False
    is_agent_wrong = item.get("who_is_wrong") == "agent"
    return all(_is_right_kind(name, item[name], may_be_empty=name == "sentence" and is_agent_wrong) for name in FIELDS[list_name])


def _is_right_kind(name: str, value: Any, *, may_be_empty: bool) -> bool:
    if name == "private":
        return isinstance(value, bool)
    if value is None:
        return name == "delete_or_change" or may_be_empty
    if not isinstance(value, str):
        return False
    if name == "who_is_wrong":
        return value in ("page", "agent")
    return bool((_clean_title(value) if name == "page" else value).strip()) or may_be_empty or name not in NEVER_BLANK


def _describe_turn(agent: str, turn: TalkTurn, max_characters: int | None = None) -> str:
    speaker = "THE USER" if turn.is_user else agent
    return f"### {turn.time.astimezone(PACIFIC):%Y-%m-%d %H:%M %Z} {speaker}\n{turn.text[:max_characters]}"


if __name__ == "__main__":
    refuse_direct_run()
