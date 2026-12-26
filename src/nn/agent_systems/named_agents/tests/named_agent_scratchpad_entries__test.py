from datetime import UTC, datetime

import pytest

from nn.agent_systems.named_agents.named_agent_scratchpad_entries import find_handoff_doc_ids, is_scratchpad_cursor_usable, scratchpad_entry_time

TEXT = "Intro\n[2026-12-10 09:00 PST — agy → claude] one\n[2026-12-10 10:00 PST — agy → claude] two\n"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("[2026-12-10 09:00 PST — agy]", datetime(2026, 12, 10, 17, 0, tzinfo=UTC)),
        ("[2026-12-10 09:00 UTC — agy]", datetime(2026, 12, 10, 9, 0, tzinfo=UTC)),
        ("[2026-07-10 09:00 PDT — agy]", datetime(2026, 7, 10, 16, 0, tzinfo=UTC)),
        ("[2026-12-10 09:00 — agy]", datetime(2026, 12, 10, 17, 0, tzinfo=UTC)),
        ("[2026-12-10 — agy]", datetime(2026, 12, 11, 7, 59, tzinfo=UTC)),
    ],
)
def test_scratchpad_entry_time(header, expected):
    assert scratchpad_entry_time(header) == expected


def test_scratchpad_entry_time_refuses_an_undated_header():
    with pytest.raises(ValueError, match="not a dated"):
        scratchpad_entry_time("[HEADER]")


@pytest.mark.parametrize(
    ("cursor", "usable"),
    [
        ("[2026-12-10 10:00 PST — agy → claude]", True),  # there
        ("[2026-12-10 08:59 PST — agy → codex]", True),  # older than every live entry: archived
        ("[2026-12-10 17:00 UTC — agy → codex]", True),  # the oldest entry's own minute, archived just before it
        ("[2026-12-10 09:30 PST — agy → codex]", False),  # between live entries: misspelled
        ("[HEADER]", False),
        ("[2026-13-45 09:30 PST — agy]", False),
    ],
)
def test_is_scratchpad_cursor_usable(cursor, usable):
    assert is_scratchpad_cursor_usable(TEXT, cursor) is usable


def test_no_cursor_is_usable_on_a_scratchpad_without_entries():
    assert is_scratchpad_cursor_usable("Intro only\n", "[2026-12-10 09:00 PST — agy]") is False


def test_find_handoff_doc_ids_gives_every_doc_with_that_agents_new_or_old_title() -> None:
    files = [
        {"id": "a", "name": "trial__handoff"},
        {"id": "b", "name": "NN trial__handoff"},
        {"id": "other", "name": "trial_2__handoff"},
        {"id": "other", "name": "NN trial_2__handoff"},
        {"id": "other", "name": "my_trial__handoff"},
        {"id": "untitled"},
    ]
    assert find_handoff_doc_ids(files, "trial") == ["a", "b"]
    assert find_handoff_doc_ids(files[2:], "trial") == []
