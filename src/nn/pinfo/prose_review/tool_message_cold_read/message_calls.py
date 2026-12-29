"""The three steps that a batch takes: one model call lists the whole messages, one call for each message reads it cold, and one compares the steps
(tool_message_cold_read__HLD, section 3).

An answer is usable only if it has the form that its prompt asks for, and leaves out and invents nothing.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Executor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.prose_review.tool_message_cold_read.message_pieces import Batch, Program
from nn.pinfo.prose_review.tool_message_cold_read.message_sightings import (
    Sighting,
    can_be_counted,
    find_longest_part,
    find_piece,
    find_rarest_sighting,
    list_fixed_parts,
    normalize_text,
)

FOLDER = Path(__file__).parent
SETUP_FILES = {
    "list": FOLDER / "tool_message_list__mini_agent_setup.json",
    "read": FOLDER / "tool_message_read__mini_agent_setup.json",
    "compare": FOLDER / "tool_message_compare__mini_agent_setup.json",
}
PROMPT_FILES = {
    "list": FOLDER / "tool_message_list__prompt.md",
    "read": FOLDER / "tool_message_read__prompt.md",
    "compare": FOLDER / "tool_message_compare__prompt.md",
}
MISLED, GUESSED = "misled", "guessed"
VERDICTS = ("ok", MISLED, GUESSED)

AskModel = Callable[[str, str], dict[str, Any]]  # the call's name and its brief -> the record of run_mini_agent_job


class UnusableAnswerError(ValueError):
    """An answer doesn't have the form that its prompt asks for; the message says where."""


@dataclass(frozen=True)
class ListedMessage:
    id: str
    pieces: tuple[int, ...]  # their numbers in the brief, from 1
    text: str
    shown_when: str
    right_step: str


@dataclass(frozen=True)
class ReaderStep:
    next_step: str
    guesses: str | None


@dataclass(frozen=True)
class Judgment:
    verdict: str
    reason: str | None
    better_wording: str | None


@dataclass(frozen=True)
class MessageFinding:
    pieces: tuple[str, ...]  # their texts
    message: ListedMessage
    step: ReaderStep
    judgment: Judgment


@dataclass
class BatchReading:
    """What came of one batch. problem says why it can't count as read, or is None."""

    batch: Batch
    findings: list[MessageFinding] = field(default_factory=list)
    problem: str | None = None
    cost_usd: float = 0.0
    model_answered: bool = False  # whether any call gave an answer, usable or not


def read_batch(batch: Batch, programs: Mapping[str, Program], sightings: Mapping[str, Sighting], ask: AskModel, call_pool: Executor) -> BatchReading:
    """call_pool runs every model call, so its size limits how many go at a time. This function waits for them, so it must not run in that pool itself."""
    reading = BatchReading(batch)

    def ask_and_note(call: str, all_fields: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
        """One call for each entry of all_fields, at the same time. The cost of all of them is noted before any answer is checked."""
        briefs = [read_prompt_file(PROMPT_FILES[call], **fields) for fields in all_fields]
        records = list(call_pool.map(lambda brief: ask(call, brief), briefs))
        for record in records:
            reading.cost_usd += record.get("cost_usd") or 0.0
            reading.model_answered |= record["output_state"] in ("answered", "unparsed_answer")
        return records

    def ask_once(call: str, **fields: str) -> Any:
        return take_answer(ask_and_note(call, [fields])[0], call)

    try:
        code = "\n\n".join(f"===== PROGRAM: {path} =====\n{programs[path].code.rstrip()}\n===== END OF PROGRAM =====" for path in batch.programs)
        messages = check_list_answer(ask_once("list", programs=code, pieces=_show_pieces(batch.pieces)), len(batch.pieces))
        if not messages:
            return reading
        ids = [message.id for message in messages]
        pieces = {message.id: find_message_pieces(message, batch, programs) for message in messages}
        records = ask_and_note("read", [{"messages": _show_for_reader(message, pieces[message.id], sightings)} for message in messages])
        steps = {message.id: check_read_record(record, message.id) for message, record in zip(messages, records, strict=True)}
        judgments = check_compare_answer(ask_once("compare", messages=_show_for_judge(messages, steps)), ids)
    except UnusableAnswerError as error:
        reading.problem = str(error)
        return reading
    reading.findings = [
        MessageFinding(pieces[message.id], message, steps[message.id], judgments[message.id]) for message in messages if judgments[message.id].verdict != "ok"
    ]
    return reading


def find_message_pieces(message: ListedMessage, batch: Batch, programs: Mapping[str, Program]) -> tuple[str, ...]:
    """The message's pieces: those that the list call gave, and then those of the batch's programs that are read in another batch. A piece that
    stands only inside a longer piece of the message is no piece of it."""
    pieces = [batch.pieces[number - 1] for number in message.pieces]
    others = {piece for path in batch.programs for piece in programs[path].pieces if piece not in batch.pieces and can_be_counted(piece)}
    text = normalize_text(message.text)
    for other in sorted(others, key=lambda piece: (len(find_longest_part(piece)), len(piece), piece), reverse=True):
        longest, rest = find_longest_part(other), text
        for piece in pieces:
            # Two pieces can share their longest part and both stand in the message, so an equal part hides this one only if the whole piece does.
            holds_other = find_piece(other, normalize_text(piece)) is not None
            for part in list_fixed_parts(piece):
                if longest in part and (part != longest or holds_other):
                    rest = rest.replace(part, "\n" * len(part))
        if find_piece(other, rest):
            pieces.append(other)
    return tuple(pieces)


# --- The briefs. Each piece and each message is a line of its own, with its text as a JSON string. ---


def _show_text(name: str | int, text: str) -> str:
    return f"{name}: {json.dumps(text, ensure_ascii=False)}"


def _show_line(name: str, text: str) -> str:
    return f"- {name}: {' '.join(text.split())}"


def _show_pieces(pieces: Sequence[str]) -> str:
    return "\n".join(_show_text(number, piece) for number, piece in enumerate(pieces, 1))


def _show_for_reader(message: ListedMessage, pieces: Sequence[str], sightings: Mapping[str, Sighting]) -> str:
    lines = [_show_text(message.id, message.text), _show_line("Situation", message.shown_when)]
    if rarest := find_rarest_sighting(pieces, sightings):
        newest = rarest.newest_case
        lines.append(_show_line("Real case, what the agent had run", newest.command) if newest.command else "- Real case, from a hook")
        lines.append(_show_line("Real case, what it saw", newest.excerpt))
    return "\n".join(lines)


def _show_for_judge(messages: Sequence[ListedMessage], steps: Mapping[str, ReaderStep]) -> str:
    lines = []
    for message in messages:
        step = steps[message.id]
        lines += ["", _show_text(message.id, message.text), _show_line("Right step", message.right_step), _show_line("Reader's step", step.next_step)]
        lines.append(_show_line("Reader's guesses", step.guesses or "none"))
    return "\n".join(lines).strip()


# --- The answers ---


def take_answer(record: Mapping[str, Any], call: str) -> Any:
    if record["output_state"] != "answered":
        raise UnusableAnswerError(f"the {call} call failed: {'; '.join(record.get('reasons') or []) or record['output_state']}")
    return record["answer"]


def check_list_answer(answer: Any, piece_count: int) -> list[ListedMessage]:
    messages = []
    for item in _list_messages(answer, "list"):
        pieces = _read_numbers(item, "pieces", piece_count)
        if not pieces:
            raise UnusableAnswerError(f"the list call's message {item['id']} has no pieces")
        messages.append(ListedMessage(item["id"], tuple(pieces), *(_read_text(item, name, "list") for name in ("text", "shown_when", "right_step"))))
    used = {number for message in messages for number in message.pieces}
    not_for_agents = set(_read_numbers(answer, "not_for_agents", piece_count))
    if both := used & not_for_agents:
        raise UnusableAnswerError(f"the list call put pieces {sorted(both)} both in messages and in not_for_agents")
    if missing := set(range(1, piece_count + 1)) - used - not_for_agents:
        raise UnusableAnswerError(f"the list call left out pieces {sorted(missing)}")
    return messages


def check_read_record(record: Mapping[str, Any], message_id: str) -> ReaderStep:
    call = f"read ({message_id})"
    [item] = _list_expected_messages(take_answer(record, call), call, [message_id])
    return ReaderStep(_read_text(item, "next_step", call), _read_text_or_null(item, "guesses", call))


def check_compare_answer(answer: Any, ids: Sequence[str]) -> dict[str, Judgment]:
    judgments = {}
    for item in _list_expected_messages(answer, "compare", ids):
        verdict = item.get("verdict")
        if verdict not in VERDICTS:
            raise UnusableAnswerError(f"the compare call's verdict on message {item['id']} is {verdict!r}, not one of {', '.join(VERDICTS)}")
        read = _read_text_or_null if verdict == "ok" else _read_text
        judgments[item["id"]] = Judgment(verdict, read(item, "reason", "compare"), read(item, "better_wording", "compare"))
    return judgments


def _list_messages(answer: Any, call: str) -> list[dict[str, Any]]:
    if not isinstance(answer, dict) or answer.get("output_state") != "answered" or not isinstance(answer.get("messages"), list):
        raise UnusableAnswerError(f"the {call} call's answer isn't an object with output_state answered and a list of messages")
    items = answer["messages"]
    if not all(isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip() for item in items):
        raise UnusableAnswerError(f"the {call} call's answer has a message without an id")
    ids = [item["id"] for item in items]
    if len(set(ids)) != len(ids):
        raise UnusableAnswerError(f"the {call} call's answer has an id twice")
    return items


def _list_expected_messages(answer: Any, call: str, ids: Sequence[str]) -> list[dict[str, Any]]:
    items = _list_messages(answer, call)
    if wrong := set(ids) ^ {item["id"] for item in items}:
        raise UnusableAnswerError(f"the {call} call left out or invented the messages {', '.join(sorted(wrong))}")
    return items


def _read_text(item: dict[str, Any], name: str, call: str) -> str:
    if not isinstance(item.get(name), str) or not item[name].strip():
        raise UnusableAnswerError(f"the {call} call's message {item['id']} has no {name}")
    return item[name]


def _read_text_or_null(item: dict[str, Any], name: str, call: str) -> str | None:
    if name not in item or not isinstance(item[name], str | None):
        raise UnusableAnswerError(f"the {call} call's message {item['id']} has no {name}, which must be a text or null")
    return item[name]


def _read_numbers(item: dict[str, Any], name: str, piece_count: int) -> list[int]:
    numbers = item.get(name)
    if not isinstance(numbers, list) or not all(type(number) is int and 1 <= number <= piece_count for number in numbers):
        raise UnusableAnswerError(f"the list call's {name} must be a list of numbers from 1 to {piece_count}, got {numbers!r}")
    return list(dict.fromkeys(numbers))


if __name__ == "__main__":
    print("tool_message_cold_read: Run the package instead: uv run python -m nn.pinfo.prose_review.tool_message_cold_read", file=sys.stderr)
    sys.exit(2)
