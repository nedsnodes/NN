"""Ask a copy of an ended session which sentences on NN's pages are wrong, and what it found out that no page says. The copy can't use its tools, so it changes nothing."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.agent_systems.agent_session_fork import AgentSessionForkError, AgentSessionForkPaths, build_fork_claude_command, fork_agent_session
from nn.common.nn_gdocs_run__common import Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.session_end_page_corrections.corrections__common import refuse_direct_run

QUESTION_FILE = Path(__file__).with_name("page_corrections_question__prompt.md")
COPIES_FOLDER = Path(".local/state/nn-agents/forks/session_end_page_corrections")  # in the home folder
COPY_TIMEOUT_S = 600
MAX_TURNS = 3  # a refused tool call takes one
# A hook, because --tools or --disallowedTools would change the list of tools, and with it the prompt cache of the session.
REFUSE_EVERY_TOOL = {
    "hooks": {
        "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "echo 'You have no tools here: answer from what you know.' >&2; exit 2"}]}]
    }
}
COPY_ARGUMENTS = ("--max-turns", str(MAX_TURNS), "--settings", json.dumps(REFUSE_EVERY_TOOL))


@dataclass(frozen=True)
class CopyAnswer:
    cost_usd: float | None
    cache_was_warm: bool | None
    proposals: list[Any] = field(default_factory=list)
    found_out: list[Any] = field(default_factory=list)
    not_followed: list[Any] = field(default_factory=list)
    problem: str | None = None  # why there is no usable answer


def build_copy_command(session_id: str) -> list[str]:
    """The claude command of a copy. A test runs it to see that the copy's tools are refused."""
    return build_fork_claude_command(session_id, COPY_ARGUMENTS)


def ask_session_copy(transcript: Path, home: Path, run: Runner) -> CopyAnswer:
    # A folder for this session alone, because Claude Code keeps the transcripts of each working folder in a folder of their own, which then can go as a whole.
    folder = home / COPIES_FOLDER / transcript.stem
    folder.mkdir(parents=True, exist_ok=True)
    paths = AgentSessionForkPaths(home / "NN", home / "NN-worktrees", home / ".claude/projects", home / ".local/state/nn-agents/forks")
    output: dict[str, Any] = {"reasons": [], "warnings": []}
    try:
        state = fork_agent_session(
            transcript,
            read_prompt_file(QUESTION_FILE),
            "",
            paths,
            output,
            claude_arguments=COPY_ARGUMENTS,
            timeout=COPY_TIMEOUT_S,
            cwd=folder,
            run=run,
        )
    except AgentSessionForkError as error:
        return CopyAnswer(None, None, problem=str(error))
    finally:  # each transcript there is as long as the session, and nobody reads it again
        shutil.rmtree(paths.project_dir(folder), ignore_errors=True)
        shutil.rmtree(folder, ignore_errors=True)
    usage = output.get("fork_own_usage") or {}
    has_price = bool(usage.get("requests")) and not output["warnings"]
    cost = usage["cost_usd"] if has_price else None
    is_warm = usage["cache_read_input_tokens"] > usage["cache_creation_input_tokens"] if has_price else None
    if state != "forked":
        return CopyAnswer(cost, is_warm, problem="; ".join(output["reasons"]))
    answer = parse_answer(output.get("result") or "")
    if answer is None:
        return CopyAnswer(cost, is_warm, problem="its answer isn't the JSON object that was asked for")
    return CopyAnswer(cost, is_warm, answer["proposals"], _list_in(answer, "found_out"), _list_in(answer, "not_followed"))


def _list_in(answer: dict[str, Any], key: str) -> list[Any]:
    return answer[key] if isinstance(answer.get(key), list) else []


def parse_answer(text: str) -> dict[str, Any] | None:
    """The first JSON object in text that has a list of proposals."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            value = None
        if isinstance(value, dict) and isinstance(value.get("proposals"), list):
            return value
        start = text.find("{", start + 1)
    return None


if __name__ == "__main__":
    refuse_direct_run()
