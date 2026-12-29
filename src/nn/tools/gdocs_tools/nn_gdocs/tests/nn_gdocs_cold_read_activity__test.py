"""tools__contract, section 8: check_cold_read --with_activity, which says when a doc's text last changed, and when a person last changed it or wrote about it.

Each version and each post in a test is from another hour of the same day. Drive's times have milliseconds, and those of the command have none.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

USER, AGENT, OTHER_AGENT = "The user", "Agent", "Second agent"  # Agent is the calling account
NOBODY = None
HEADER, EXEMPT_HEADER = "Owner: x · #edit\n", "Owner: x · #placeholder\n"

EDITS = [(USER, 1), (AGENT, 2), (OTHER_AGENT, 3), (NOBODY, 4)]
AGENTS_EDITS = [(AGENT, 2), (OTHER_AGENT, 3)]
THREADS = [("comment", (USER, 1), (AGENT, 6)), ("comment", (AGENT, 2), (USER, 5), (OTHER_AGENT, 6))]
AGENTS_THREADS = [("comment", (AGENT, 2), (OTHER_AGENT, 6))]
SUGGESTION, NEW_THREAD = ("suggestion", (USER, 7), (AGENT, 9)), ("comment", (USER, 8))
# A reply can also have an action and other words than usual.
WORDLESS_IN_COMMENTS = ("comment", (USER, 2), (USER, 9, "RESOLVE", ""), (USER, 10, "REOPEN", ""))
WORDLESS_IN_SUGGESTIONS = [("suggestion", (AGENT, 2), (USER, hour, None, "")) for hour in (9, 10)]  # accepted or rejected
RESOLVED_WITH_WORDS = ("comment", (AGENT, 2), (USER, 9, "RESOLVE", "Fixed."))
# A first post can also have the hour in which its author edited it.
EDITED_COMMENT, EDITED_SUGGESTION = ((kind, (USER, 2, 9), (AGENT, 6)) for kind in ("comment", "suggestion"))


def _time(hour: int) -> str:
    return f"2026-12-29T{hour:02}:57:45.123Z"


# The edits and threads, what Drive refuses, the header, whether there are records, the state, and the hours of the three times.
CASES = {
    "all": (EDITS, THREADS, None, HEADER, True, "never", (4, 1, 5)),
    "suggestion": (EDITS, [*THREADS, SUGGESTION], None, HEADER, True, "never", (4, 1, 7)),
    "new_thread": (EDITS, [*THREADS, NEW_THREAD], None, HEADER, True, "never", (4, 1, 8)),
    "wordless_in_comments": (EDITS, [*THREADS, WORDLESS_IN_COMMENTS], None, HEADER, True, "never", (4, 1, 5)),
    "wordless_in_suggestions": (EDITS, [*THREADS, *WORDLESS_IN_SUGGESTIONS], None, HEADER, True, "never", (4, 1, 5)),
    "resolved_with_words": (EDITS, [*THREADS, RESOLVED_WITH_WORDS], None, HEADER, True, "never", (4, 1, 9)),
    "edited_comment": (EDITS, [*THREADS, EDITED_COMMENT], None, HEADER, True, "never", (4, 1, 9)),
    "edited_suggestion": (EDITS, [*THREADS, EDITED_SUGGESTION], None, HEADER, True, "never", (4, 1, 9)),
    "only_agents": (AGENTS_EDITS, AGENTS_THREADS, None, HEADER, True, "never", (3, None, None)),
    "history_refused": (EDITS, THREADS, "revisions", HEADER, True, "never", (None, None, 5)),
    "comments_refused": (EDITS, THREADS, "comments", HEADER, True, "never", (4, 1, None)),
    "exempt": (EDITS, THREADS, None, EXEMPT_HEADER, True, "exempt", (4, 1, 5)),
    "unknown": (EDITS, THREADS, None, HEADER, False, "unknown", (4, 1, 5)),
}


@pytest.mark.parametrize(("edits", "threads", "refused", "header", "has_records", "state", "hours"), CASES.values(), ids=CASES)
def test_the_activity_of_a_doc(google, run_command, monkeypatch, edits, threads, refused, header, has_records, state, hours) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    (Path.home() / ".config/nedsnodes/human-edits-watch.json").write_text(json.dumps({"ignore_display_names": [AGENT, OTHER_AGENT]}))
    if has_records:
        (Path.home() / ".local/state/nn-agents/cold_reads").mkdir(parents=True)
    doc = google.add(google.text(header + "Some words.\n"))
    doc.drive = {"parents": [google.nn_folder_id]}
    doc.revisions = []
    for name, hour in edits:
        doc.add_edit(name, _time(hour))
    for kind, *posts in threads:
        thread = doc.add_posts(*((name, _time(hour)) for name, hour, *_ in posts), kind=kind)
        for hour in posts[0][2:]:
            thread["headPost"]["updateTime"] = _time(hour)
        for reply, (_, _, *action_and_words) in zip(thread["replies"], posts[1:], strict=True):
            if action_and_words:
                action, reply["content"] = action_and_words
                reply |= {"commentAction": action} if action else {}
    if refused:
        google.drive_failures[doc.doc_id, refused] = 403

    plain, result = run_command("check_cold_read", doc.doc_id), run_command("check_cold_read", doc.doc_id, "--with_activity")
    assert "activity" not in plain.out and plain.state == state, plain
    assert (result.state, result.exit_code) == (plain.state, plain.exit_code), result
    times = [hour and _time(hour).replace(".123", "") for hour in hours]
    assert result.out["activity"] == dict(zip(("text_changed_at", "user_changed_at", "user_commented_at"), times, strict=True)), result
    assert not refused or result.out["reasons"], result
