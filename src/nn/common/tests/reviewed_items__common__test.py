"""reviewed_items__common: which items are due, when the next round may start, and that no review is lost."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from nn.common.reviewed_items__common import ReviewedItems, hash_content

NOON = datetime(2026, 12, 28, 12, tzinfo=UTC)
DAY = timedelta(days=1)
STRANGE_TEXT = "a\nb\u2028c\u0085d \udcff é"  # ends of lines, and a character of a file name that isn't UTF-8
REVIEW_LINE = {"item": "doc", "at": "2026-12-28T12:00:00+00:00", "content_hash": "h", "check_version": 1, "result": None}
ROUND_LINE = {"round": "r1", "at": "2026-12-28T12:00:00+00:00", "result": "empty"}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "record.jsonl"


def test_hash_content_differs_for_every_difference_between_the_texts() -> None:
    different: list[tuple[str, ...]] = [("ab", "c"), ("a", "bc"), ("abc",), ("abc", ""), ("", "abc"), ("c", "ab"), ("ab", "d"), (STRANGE_TEXT,)]
    hashes = [hash_content(*texts) for texts in different]
    assert len(set(hashes)) == len(different)
    assert hashes == [hash_content(*texts) for texts in different]
    assert all(isinstance(one_hash, str) for one_hash in hashes)


def test_an_item_is_due_when_it_is_new_or_its_content_or_check_changed_since_its_last_review(path: Path) -> None:
    items = ReviewedItems(path)
    assert items.reviews == {} and not path.exists()
    assert items.why_due("doc", "old", 2) == "new"
    items.add_review("doc", "old", 2, "fine", NOON)
    items.add_review("other", "x", 1, "fine", NOON)
    for record in (items, ReviewedItems(path)):
        assert record.why_due("doc", "old", 2) is None
        assert record.why_due("doc", "old", 1) is None
        assert record.why_due("doc", "old", 3) == "check_changed"
        assert record.why_due("doc", "new", 3) == "content_changed"
    items.add_review("doc", "new", 2, "fine", NOON - DAY)  # the last one added counts, also with an earlier time
    for record in (items, ReviewedItems(path)):
        assert record.why_due("doc", "new", 2) is None
        assert record.why_due("doc", "old", 2) == "content_changed"  # back to a text that was reviewed before


def test_a_review_is_in_the_file_at_once_and_is_read_back_whole(path: Path) -> None:
    items = ReviewedItems(path)
    opened_before = ReviewedItems(path)
    pacific = NOON.astimezone(timezone(timedelta(hours=-8)))
    items.add_review(STRANGE_TEXT, "h1", 1, {"found": (1, 2), 3: STRANGE_TEXT}, pacific)
    first_line = path.read_bytes()
    items.add_review(STRANGE_TEXT, "h2", 2, None, NOON + DAY)
    assert path.read_bytes().startswith(first_line)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [set(line) for line in lines] == [set(REVIEW_LINE)] * 2
    read_back = {"found": [1, 2], "3": STRANGE_TEXT}
    assert (lines[0]["item"], lines[0]["content_hash"], lines[0]["check_version"], lines[0]["result"]) == (STRANGE_TEXT, "h1", 1, read_back)
    assert datetime.fromisoformat(lines[0]["at"]) == NOON
    for record in (items, ReviewedItems(path)):
        assert list(record.reviews) == [STRANGE_TEXT]
        last = record.reviews[STRANGE_TEXT]
        assert (last.at, last.content_hash, last.check_version, last.result) == (NOON + DAY, "h2", 2, None)
    assert opened_before.reviews == {}


def find_next_day(items: ReviewedItems, **longest: timedelta) -> float | None:
    """The day of the next round, counted from NOON, when the wait is first 4 days, and at least 1."""
    next_round = items.find_next_round_time(shortest_wait=DAY, first_wait=4 * DAY, **longest)
    return None if next_round is None else (next_round - NOON) / DAY


def test_the_wait_doubles_with_each_empty_round_and_halves_after_a_find(path: Path) -> None:
    items = ReviewedItems(path)
    assert items.count_empty_rounds() == 0 and find_next_day(items) is None
    # each step: the round, its result, the day it is written down, then the empty rounds and the day of the next round
    steps = [
        ("r1", "empty", 0, 1, 8),
        ("r2", "empty", 8, 2, 18),  # the longest wait is 10 days
        ("r3", "found", 18, 0, 23),
        ("r4", "cut_off", 23, 0, 28),
        ("r5", "open", 28, 0, 33),
        ("r6", "empty", 33, 1, 43),
        ("r5", "found", 36, 1, 38),  # the owners answer later: r5 keeps its place and its time, and r6 is still the newest
        ("r5", "empty", 37, 2, 43),
        ("r7", "found", 30, 0, 38),  # a time before that of r6, which stays the latest
        ("r8", "found", 38, 0, 40.5),
        ("r9", "found", 41, 0, 42.25),
        ("r10", "found", 43, 0, 44),  # the shortest wait is 1 day
        ("r11", "empty", 44, 1, 46),
    ]
    for round_id, result, day, empty_rounds, next_day in steps:
        items.set_round_result(round_id, result, NOON + day * DAY)
        for record in (items, ReviewedItems(path)):
            assert (record.count_empty_rounds(), find_next_day(record, longest_wait=10 * DAY)) == (empty_rounds, next_day), (round_id, result)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    written = [(line["round"], line["result"], datetime.fromisoformat(line["at"])) for line in lines]
    assert written == [(round_id, result, NOON + day * DAY) for round_id, result, day, _, _ in steps]


def test_after_many_empty_rounds_the_wait_stays_30_days(path: Path) -> None:
    items = ReviewedItems(path)
    for number, wait in enumerate((8, 16, 30, 30, 30, 30, 30)):
        items.set_round_result(f"r{number}", "empty", NOON)
        assert find_next_day(items) == wait


def test_a_wrong_result_or_a_time_without_a_zone_writes_nothing(path: Path) -> None:
    items = ReviewedItems(path)
    naive = NOON.replace(tzinfo=None)
    with pytest.raises(ValueError):
        items.add_review("doc", "h", 1, None, naive)
    with pytest.raises(ValueError):
        items.set_round_result("r1", "empty", naive)
    with pytest.raises(ValueError) as wrong:
        items.set_round_result("r1", "done", NOON)
    assert all(result in str(wrong.value) for result in ("found", "empty", "cut_off", "open"))
    assert not path.exists()
    assert items.reviews == {} and find_next_day(items) is None


def test_what_could_not_be_written_does_not_count(path: Path) -> None:
    items = ReviewedItems(path)
    path.mkdir()
    with pytest.raises(OSError):
        items.add_review("doc", "h", 1, None, NOON)
    with pytest.raises(OSError):
        items.set_round_result("r1", "empty", NOON)
    assert items.why_due("doc", "h", 1) == "new"
    assert items.count_empty_rounds() == 0 and find_next_day(items) is None


def without(line: dict[str, Any], field: str) -> str:
    return json.dumps({name: value for name, value in line.items() if name != field})


UNREADABLE_LINES = {
    "not JSON": '{"item": "do',
    "a review with a bad time": json.dumps(REVIEW_LINE | {"at": "yesterday"}),
    "a round with a bad time": json.dumps(ROUND_LINE | {"at": "yesterday"}),
    **{f"a review without {field}": without(REVIEW_LINE, field) for field in REVIEW_LINE},
    **{f"a round without {field}": without(ROUND_LINE, field) for field in ROUND_LINE},
}


@pytest.mark.parametrize("line", UNREADABLE_LINES.values(), ids=UNREADABLE_LINES.keys())
def test_a_line_that_cannot_be_read_is_named_and_an_empty_one_is_passed_over(path: Path, line: str) -> None:
    good = f"{json.dumps(REVIEW_LINE)}\n\n{json.dumps(ROUND_LINE)}\n"
    path.write_text(good)
    items = ReviewedItems(path)
    assert list(items.reviews) == ["doc"] and items.count_empty_rounds() == 1
    path.write_text(f"{good}{line}\n{json.dumps(REVIEW_LINE)}\n")
    with pytest.raises(ValueError) as unreadable:
        ReviewedItems(path)
    message = str(unreadable.value).replace(str(path), "PATH")
    assert "PATH" in message and "line 4" in message
