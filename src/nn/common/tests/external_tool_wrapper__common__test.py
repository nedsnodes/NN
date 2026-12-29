"""The common parts of wrappers of outside tools: reading typed input and output from JSON, and the exit codes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import pytest

from nn.common.external_tool_wrapper__common import (
    EXTERNAL_TOOL_EXIT_CODES,
    ExternalToolTypeError,
    read_external_tool_input,
    read_external_tool_output,
)


@dataclass(frozen=True)
class Job:
    prompt: str
    effort: Literal["low", "high"]
    files: tuple[str, ...] = ()
    max_cost: float = 1.5
    tries: int = 1
    dry_run: bool = False
    model: str | None = None
    extra: object = None


@dataclass(frozen=True)
class Usage:
    tokens: int = 0
    cost: float = 0.0


@dataclass(frozen=True)
class Answer:
    text: str = ""
    state: Literal["done", "failed", "unknown"] = "unknown"
    turns: int = 0
    notes: tuple[str, ...] = ()
    session: str | None = None
    usage: Usage = Usage()


JOB = {"prompt": "Go.", "effort": "low"}


def test_an_input_becomes_the_dataclass() -> None:
    assert read_external_tool_input(Job, JOB) == Job(prompt="Go.", effort="low")
    full = JOB | {"files": ["a", "b"], "max_cost": 2, "tries": 3, "dry_run": True, "model": "m", "extra": {"any": [1]}}
    assert read_external_tool_input(Job, full) == Job("Go.", "low", ("a", "b"), 2.0, 3, True, "m", {"any": [1]})
    assert read_external_tool_input(Job, JOB | {"model": None}).model is None


@pytest.mark.parametrize(
    ("data", "key"),
    [
        (JOB | {"modle": "m"}, "modle"),
        ({"prompt": "Go."}, "effort"),
        (JOB | {"effort": "medium"}, "effort"),
        (JOB | {"tries": "3"}, "tries"),
        (JOB | {"files": "a"}, "files"),
        (JOB | {"files": ["a", 1]}, "files"),
    ],
    ids=["unknown", "missing", "not_in_literal", "text_for_int", "text_for_list", "wrong_item"],
)
def test_a_wrong_input_is_refused_and_the_message_names_the_key(data: dict[str, Any], key: str) -> None:
    with pytest.raises(ExternalToolTypeError, match=rf"\b{key}\b"):
        read_external_tool_input(Job, data)


def test_an_output_keeps_what_fits_and_gives_defaults_for_the_rest() -> None:
    printed = {"text": "Hi.", "state": "done", "turns": 2, "notes": ["n"], "session": "s", "usage": {"tokens": 5, "cost": 1}}
    assert read_external_tool_output(Answer, printed) == Answer("Hi.", "done", 2, ("n",), "s", Usage(5, 1.0))
    changed = {"text": None, "state": "paused", "turns": "2", "notes": "n", "new_key": 1, "usage": {"tokens": "5", "cost": 0.5, "new_key": 1}}
    assert read_external_tool_output(Answer, changed) == Answer(usage=Usage(cost=0.5))
    assert read_external_tool_output(Answer, {"text": "Hi.", "usage": None}) == Answer(text="Hi.")


def test_the_exit_codes() -> None:
    assert {state: EXTERNAL_TOOL_EXIT_CODES[state] for state in ("pass", "fail", "blocked", "needs_human", "step_malfunctioned", "timed_out")} == {
        "pass": 0,
        "fail": 1,
        "blocked": 1,
        "needs_human": 1,
        "step_malfunctioned": 2,
        "timed_out": 2,
    }
