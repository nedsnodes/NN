"""Read the uses of mini-agents from the logs that have them, because a mini-agent keeps no transcript.

- mini_agent_run_log__common's log has the mini-agents that run_mini_agent_job, run_codex_reader and run_agy_reader ran.
- The merge gate's review logs have the code reviewers of all three companies.
- documentation_expert's asks.jsonl has the questions to it.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_run_log__common import MINI_AGENT_RUNS_FOLDER
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.transcript_uses import Use

GATE_LOGS = Path("/var/lib/nn-merge-gate/code-review")
EXPERT_LOG = ".local/state/nn-agents/documentation-expert/asks.jsonl"
TEST_PROGRAMS = ("agent_eval_run", "pull_request_review_replay")  # their runs try a prompt out
TIMER_KINDS = "tool-message-"  # in ordinary use only a timer runs these; an agent does to try a prompt out
# $ per 1M tokens: input, input from the cache, output. From third-party price lists, 2026-12-28; NN pays a flat rate for both.
# A model without a row of its own has its family's price.
_PRICES = {"gpt": (8, 0.4, 40), "gpt-6.2-sol": (2, 0.1, 10), "gemini": (3, 0.15, 15)}


def read_log(path: Path) -> Iterator[dict[str, Any]]:
    """The log's entries; none if there is no such log yet. A line cut off by a crash is left out."""
    if not path.exists():
        return
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                yield entry


def price_review(review: dict[str, Any]) -> float:
    """The list price of a review by codex or agy. Its usage covers both passes, and find_usage is the first one's share."""
    family, usage, find_usage = str(review["family"]), review.get("usage") or {}, review.get("find_usage") or {}
    check_usage = {key: count - (find_usage.get(key) or 0) for key, count in usage.items() if isinstance(count, int)}
    return _price_tokens(family, str(review.get("find_model")), find_usage) + _price_tokens(family, str(review.get("model")), check_usage)


def _name_review_models(review: dict[str, Any]) -> str:
    """The models that ran, in order. A review whose first pass suspected nothing has no second pass, and then candidates is null."""
    find_model, model = review.get("find_model"), review.get("model") or ""
    if not find_model or find_model == model:
        return model
    return find_model if review.get("candidates") is None else f"{find_model}, {model}"


def _price_tokens(family: str, model: str, usage: dict[str, Any]) -> float:
    price_input, price_cached, price_output = _PRICES.get(model) or _PRICES.get(family, (0, 0, 0))
    fresh, output = usage.get("input_tokens") or 0, usage.get("output_tokens") or 0
    if family == "gpt":  # codex counts the cached tokens in input_tokens too
        cached = usage.get("cached_input_tokens") or 0
        fresh -= cached
    else:
        cached = usage.get("cache_read_tokens") or 0
    return (fresh * price_input + cached * price_cached + output * price_output) / 1e6


def _name_failed_review(review: dict[str, Any]) -> str:
    """A Claude review without a verdict failed, or its answer couldn't be used."""
    state = review.get("mini_agent_output_state") or "error"
    return "unusable answer" if state == "answered" else str(state)


def list_mini_agent_uses(home: Path, gate_logs: Path = GATE_LOGS) -> Iterator[Use]:
    for path in sorted((home / MINI_AGENT_RUNS_FOLDER).glob("*.jsonl")):
        for number, run in enumerate(read_log(path)):
            if str(run.get("program")).rpartition(".")[2] in TEST_PROGRAMS:
                continue
            starter = str(run.get("started_by") or "")
            is_service = starter.endswith((".service", ".scope"))
            if str(run.get("kind")).startswith(TIMER_KINDS) and not is_service:
                continue
            tokens = sum(run.get(key) or 0 for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))
            yield Use(
                kind="mini_agent",
                name=str(run.get("kind")),
                id=f"{path.stem}/{number}",
                at=str(run.get("at")),
                agent="" if is_service else starter,
                turn_started_by=starter if is_service else "",
                session=str(run.get("session") or ""),
                led_by=f"program {run.get('program') or '?'}",
                version=str(run.get("pack_sha256") or "")[:12],
                model=str(run.get("model") or ""),
                effort=str(run.get("effort") or ""),
                tokens=tokens,
                price=run.get("cost_usd") or 0.0,
                seconds=run.get("seconds"),
                state=str(run.get("output_state") or ""),
            )
    for name in ("pull_request_mini_agent_review.jsonl", "pull_request_review.jsonl"):
        for number, review in enumerate(read_log(gate_logs / name)):
            family, usage = review.get("family"), review.get("usage") or {}
            if family == "claude":  # the first log has these with their price
                continue
            at = str(review.get("time") or review.get("at"))
            parts = [usage or review, review.get("text_beside_code") or {}]  # Claude's second review, of agent texts, is in the first one's entry
            yield Use(
                kind="mini_agent",
                name=f"code-review by {family or 'claude'}",
                id=f"{name}/{number}",
                at=at,
                agent="",
                session="",
                branch=f"PR {review.get('number')}",
                led_by=f"program {review['tool']}" if review.get("tool") else "",
                model=_name_review_models(review),
                effort=str(review.get("effort") or ""),
                tokens=sum(value for part in parts for key, value in part.items() if key in _USAGE_FIELDS and isinstance(value, int)),
                price=price_review(review) if family else sum(part.get("cost_usd") or 0.0 for part in parts),
                seconds=max((seconds for part in (review, parts[1]) if (seconds := part.get("wall_s")) is not None), default=None),
                state=str(review.get("verdict") or review.get("output_state") or _name_failed_review(review)),
            )
    for number, ask in enumerate(read_log(home / EXPERT_LOG)):
        yield Use(
            kind="mini_agent",
            name="documentation_expert",
            id=f"ask/{number}",
            at=str(ask.get("time")),
            agent=str(ask.get("asker") or ""),
            session="",
            led_by="program documentation_expert_ask",
            tokens=ask.get("context_tokens") or 0,  # nearly all that it reads; older lines lack it
            price=ask.get("cost_usd") or 0.0,
            seconds=ask.get("seconds"),
            state=str(ask.get("output_state") or ""),
        )


# cached_input_tokens is left out, because codex counts it in input_tokens too
_USAGE_FIELDS = ("input_tokens", "cache_read_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


if __name__ == "__main__":
    sys.stderr.write("mini_agent_uses: Run the package instead: uv run python -m nn.operations.efficiency.skill_mini_agent_doc_use_summary\n")
    sys.exit(2)
