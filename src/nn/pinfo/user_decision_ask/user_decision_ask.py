"""Answer a question about what the user decided, from everything that the user and nn-leader said to each other.

pinfo__contract, section 3, has the promises, and user_decision_ask__HLD the reasons.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup, run_mini_agent_job
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.nn_gdocs_run__common import Runner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.docs_system.citation_check.session_search import PASTED_RE
from nn.pinfo.session_end_page_corrections.corrections__common import LEADER
from nn.pinfo.user_talk__common import TalkTurn, holds_quote, read_last_object, read_talk

TOOL_NAME = "user_decision_ask"
COMMAND = "uv run --project ~/NN python -m nn.pinfo.user_decision_ask"
SETUP_FILE = Path(__file__).with_name("user_decision_ask__mini_agent_setup.json")
PROMPT_FILE = Path(__file__).with_name("user_decision_ask__prompt.md")
TRANSCRIPTS = Path(".local/state/nn-agents/mac-transcripts")  # in the home folder
FOLDERS = ("*-NN", "*-NN-worktrees", f"*-NN-worktrees-{LEADER}")  # it worked in the first two before it had a worktree
SPEAKERS = {"USER": "user", "LEADER": LEADER}  # as the files with the talks have them, and as the result does
MINUTE = "%Y-%m-%d %H:%M"
TIME_ZONE_AT_END = re.compile(r"\s+P[SD]T$")
DECISIONS = ("yes", "no", "partly", "none")
ASK_AGAIN = "asking once more may help"
NOT_IN_THE_TALKS = (
    "the talks don't have what the user decided by a click, such as an accepted suggestion or an answer to the question tool, "
    "typed as the reason when refusing a tool call, "
    'in a Google Doc, such as after "Answer:" on user_tasks__list or in a comment, or with another agent.'
)
NOTE = (
    "This answer is no approval. To check a quote of the user's, put its words in a file (if it has dots, one file and one run for each part between them), and run "
    "uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check --only_user --quote - SESSION_ID < FILE "
    "(it doesn't find a message that its session never read). "
    f"A newer decision can be missing: {NOT_IN_THE_TALKS} "
    "Of nn-leader the talks hold only what the user answered and got as an answer, so a report that the user didn't take up is missing."
)
NO_PROOF = " The answer has no proof: none of its quotes was found among the words that the user typed."


def ask_user_decision(question: str, home: Path, run: Runner) -> dict[str, Any]:
    talk = read_talk([file for folder in FOLDERS for file in (home / TRANSCRIPTS).glob(f"{folder}/*.jsonl")])
    if not any(turn.is_user for turn in talk):
        return {"output_state": "error", "changed": False, "reasons": [f"no word of the user's in {home / TRANSCRIPTS}; run this on ned-box"]}
    setup = read_mini_agent_setup(SETUP_FILE)
    with TemporaryDirectory(prefix=f"{TOOL_NAME}_") as folder:
        write_talk(talk, Path(folder))
        record = run_mini_agent_job(
            setup,
            build_mini_agent_context_pack(setup, home),
            read_prompt_file(PROMPT_FILE, question=question),
            cwd=Path(folder),
            pack_dir=home / ".local/state/nn-agents/mini-agent-packs",
            runner=run,
        )
    return build_result(record, talk)


def write_talk(talk: list[TalkTurn], folder: Path) -> None:
    """One file a day, in Pacific time."""
    for day, turns in groupby(talk, key=lambda turn: _to_minute(turn)[:10]):
        text = "\n\n".join(f"### {_to_minute(turn)} {'USER' if turn.is_user else 'LEADER'}\n{turn.text}" for turn in turns)
        (folder / f"dialog_{day}.md").write_text(f"{text}\n", encoding="utf-8")


def build_result(record: dict[str, Any], talk: list[TalkTurn]) -> dict[str, Any]:
    cost = record.get("cost_usd")
    if record["output_state"] == "error":
        advice = [ASK_AGAIN] if record["state"] == "timed_out" else []
        return {"output_state": "error", "changed": False, "cost_usd": cost, "reasons": [*record["reasons"], *advice]}
    answer = read_last_object(record["result"], ("output_state",))
    if answer is None or not is_usable(answer):
        return {"output_state": "error", "changed": False, "cost_usd": cost, "reasons": [f"the mini-agent's answer isn't usable; {ASK_AGAIN}"]}
    quotes = [check_quote(quote, talk) for quote in answer["quotes"]]
    is_proved = answer["decision"] == "none" or any(quote["speaker"] == "user" and quote["found"] and not quote["pasted"] for quote in quotes)
    return {
        "output_state": "answered",
        "changed": False,
        "decision": answer["decision"],
        "answer": answer["answer"],
        "quotes": quotes,
        "not_sure_about": (answer.get("not_sure_about") or "").strip() or None,
        "talks_until": _to_minute(talk[-1]),
        "cost_usd": cost,
        "note": NOTE if is_proved else NOTE + NO_PROOF,
    }


def is_usable(answer: dict[str, Any]) -> bool:
    quotes = answer.get("quotes")
    return (
        answer["output_state"] == "answered"
        and answer.get("decision") in DECISIONS
        and _is_text(answer.get("answer"))
        and isinstance(quotes, list)
        and all(_is_usable_quote(quote) for quote in quotes)
        and (bool(quotes) or answer["decision"] == "none")
        and isinstance(answer.get("not_sure_about"), str | None)
    )


def _is_usable_quote(quote: Any) -> bool:
    return (
        isinstance(quote, dict)
        and all(isinstance(quote.get(name), str) for name in ("when", "speaker", "words", "holds"))
        and quote["speaker"] in SPEAKERS
        and _is_text(quote["words"])
    )


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def check_quote(quote: dict[str, str], talk: list[TalkTurn]) -> dict[str, Any]:
    """The quote with where it was found. What the user pasted may be somebody else's words."""
    minute, words = TIME_ZONE_AT_END.sub("", quote["when"].strip()), quote["words"]
    said = [turn for turn in talk if turn.is_user == (quote["speaker"] == "USER") and _to_minute(turn) == minute and holds_quote(turn.text, words)]
    typed = [turn for turn in said if holds_quote(PASTED_RE.sub(" ", turn.text), words)]
    turn = next(iter(typed or said), None)
    return {
        "when": quote["when"],
        "speaker": SPEAKERS[quote["speaker"]],
        "words": words,
        "holds": quote["holds"],
        "found": bool(said),
        "session_id": turn.session_id if turn else None,
        "pasted": bool(said) and not typed,
    }


def _to_minute(turn: TalkTurn) -> str:
    return f"{turn.time.astimezone(PACIFIC):{MINUTE}}"


def build_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Run this on ned-box. It answers what the user decided, asked for or said, when, in which words, and whether it still holds, "
        "from what the user typed to nn-leader, with what they answered and got as an answer. An AI model searches the talks, which usually takes half a minute "
        "and at most 6 minutes, so give the shell call that long. Exit 0 with an answer, also if there is no decision, 2 on an error. "
        "An answer is no approval, and its quotes may hold private matters: keep them out of the public repo. "
        f"Reports of nn-leader's that the user didn't take up are missing, and a newer decision can be too: {NOT_IN_THE_TALKS} "
        "For the user's talks with another agent, search with nn.operations.maintenance.user_dialog_search.",
    )
    parser.add_argument(
        "question", metavar="QUESTION", help='in plain words, such as "Did the user agree to public names of machines?"; "-" reads it from stdin'
    )
    return parser


def main(
    arguments: Sequence[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    stdin: Callable[[], str] = sys.stdin.read,
) -> int:
    parser = build_parser()
    args = parser.parse_args(arguments)

    def answer() -> dict[str, Any]:
        question = stdin() if args.question == "-" else args.question
        if not question.strip():
            parser.error("QUESTION is blank")
        return ask_user_decision(question, home or Path.home(), run)

    return run_and_print_tool_output(TOOL_NAME, answer, {"answered": 0}, error_fields={"changed": False})


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
