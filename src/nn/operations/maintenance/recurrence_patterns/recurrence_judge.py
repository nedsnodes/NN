"""Ask a cheap model about the hits of the signs that have a question: is each really the problem again?"""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup

REPO_ROOT = Path(__file__).resolve().parents[5]
SETUP_FILE = Path(__file__).with_name("recurrence_judge__mini_agent_setup.json")
HITS_PER_CALL = 100
CHARACTERS_AROUND = 700  # what the model sees on each side of the match

JobRunner = Callable[..., dict]


@dataclass(frozen=True)
class HitToJudge:
    problem: str
    question: str
    agent: str
    kind: str
    text: str


def mark_match(text: str, start: int, end: int) -> str:
    """The match between >>> and <<<, with the text around it."""
    return f"{text[max(0, start - CHARACTERS_AROUND) : start]}>>>{text[start:end]}<<<{text[end : end + CHARACTERS_AROUND]}"


def judge_hits(hits: list[HitToJudge], job_runner: JobRunner, pack_dir: Path) -> tuple[list[bool | None], list[str]]:
    """For each hit, whether the model says that it is the problem, or None if it gave no usable answer; and why it gave none."""
    answers: list[bool | None] = [None] * len(hits)
    reasons = []
    if not hits:
        return answers, reasons
    setup = read_mini_agent_setup(SETUP_FILE)
    pack = build_mini_agent_context_pack(setup, REPO_ROOT)
    for start in range(0, len(hits), HITS_PER_CALL):
        batch = range(start, min(start + HITS_PER_CALL, len(hits)))
        brief = json.dumps([{"number": number, **vars(hits[number])} for number in batch], indent=1, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as empty:
            job = job_runner(setup, pack, brief, cwd=Path(empty), pack_dir=pack_dir)
        answer = job.get("answer")
        given = answer.get("answers") if isinstance(answer, dict) else None
        for item in given if isinstance(given, list) else []:
            if isinstance(item, dict) and item.get("number") in batch and item.get("answer") in ("yes", "no"):
                answers[item["number"]] = item["answer"] == "yes"
        if missing := sum(answers[number] is None for number in batch):
            why = "; ".join(job.get("reasons") or []) or f"output_state {job.get('output_state')}"
            reasons.append(f"The model gave no usable answer for {missing} of {len(batch)} hits ({why[:300]})")
    return answers, reasons


if __name__ == "__main__":
    sys.stderr.write("recurrence_judge: Run the package instead: uv run python -m nn.operations.maintenance.recurrence_patterns\n")
    sys.exit(2)
