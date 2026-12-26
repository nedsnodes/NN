"""Tests for check_cold_read: the text it compares, the word count, each state, and the line reads and edits show."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pytest

from nn_gdocs import cold_read_check as crc
from nn_gdocs import nn_agents_config
from nn_gdocs.cold_read_check import check_cold_read, cold_read_line, cold_read_text, count_words_changed

HEADER = "Parent: NN__AA · Owner: a · #edit\n"
Run = tuple[str, dict[str, Any]]


def _content(*paragraphs: str | list[Run]) -> list[dict[str, Any]]:
    content, idx = [], 1
    for para in paragraphs:
        start, elements = idx, []
        for text, extra in [(para, {})] if isinstance(para, str) else para:
            elements.append({"startIndex": idx, "endIndex": idx + len(text), "textRun": {"content": text, **extra}})
            idx += len(text)
        content.append({"startIndex": start, "endIndex": idx, "paragraph": {"elements": elements}})
    return content


def _doc(*paragraphs: str | list[Run], title: str = "thing__HLD", doc_id: str = "DOC1") -> dict[str, Any]:
    tab = {"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": _content(*paragraphs)}}}
    return {"documentId": doc_id, "title": title, "tabs": [tab]}


def _record(folder: Path, text: str, doc_id: str = "DOC1") -> None:
    (folder / f"{doc_id}.json").write_text(json.dumps({"read_at": "2026-12-24T12:00:00-08:00", "text": text, "added_later": 1}), encoding="utf-8")


def _words(n: int, stem: str = "w") -> str:
    return " ".join(f"{stem}{i}" for i in range(n)) + "\n"


def test_text_applies_suggestions_and_leaves_out_the_title_and_header() -> None:
    body: list[Run] = [("Keep ", {}), ("old", {"suggestedDeletionIds": ["s"]}), ("new", {"suggestedInsertionIds": ["s"]}), (" end.\n", {})]
    assert cold_read_text(_doc("Title\n", HEADER, "Related: b\n", body)) == "Keep new end.\n"
    assert cold_read_text(_doc("No header.\n")) == "No header.\n"
    assert cold_read_text({"documentId": "D", "body": {"content": _content(HEADER, "Old API shape.\n")}}) == "Old API shape.\n"


def test_the_header_runs_down_to_its_rule(tmp_path: Path) -> None:
    raw = _doc(HEADER, "Builds: a · b · Status: #placeholder\n", "\n", "Text.\n")
    body = raw["tabs"][0]["documentTab"]["body"]["content"]
    assert cold_read_text(raw).split()[0] == "Builds:"  # no rule, so the header ends at the last line it recognizes
    body[2]["paragraph"]["elements"].insert(0, {"startIndex": body[2]["startIndex"], "endIndex": body[2]["startIndex"], "horizontalRule": {}})
    assert cold_read_text(raw).strip() == "Text."
    assert check_cold_read(raw, in_nn_folder=lambda: True, records=tmp_path)["output_state"] == "exempt"


def test_text_covers_every_tab() -> None:
    raw = _doc(HEADER, "One.\n")
    child = {"tabProperties": {"tabId": "t.2"}, "documentTab": {"body": {"content": _content("Two.\n")}}}
    raw["tabs"][0]["childTabs"] = [child]
    assert cold_read_text(raw).split() == ["One.", "Two."]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("a b c", "a b c", 0),
        ("a b c", "a  b\n\nc", 0),
        ("a b c d e", "a X Y d e", 2),
        ("a b", "a b c d", 2),
        ("a b c d", "a", 3),
        ("one\ntwo\nthree", "one\ntwo two\nthree four", 2),
        ("", "a b", 2),
        ("a b", "", 2),
        ("", "", 0),
        ("a b\n\nc d\n\n", "a b c d\n\n", 0),  # two paragraphs joined
        ("1 2 3 4 5", "5 a b c d", 5),  # a word reused elsewhere saves nothing
    ],
)
def test_count_words_changed(old: str, new: str, expected: int) -> None:
    assert count_words_changed(old, new) == expected


def test_count_words_changed_is_the_edit_distance_and_stops_past_the_limit() -> None:
    def full_table(a: list[str], b: list[str]) -> int:
        row = list(range(len(b) + 1))
        for i, x in enumerate(a, 1):
            before, row = row, [i]
            for j, y in enumerate(b, 1):
                row.append(min(before[j] + 1, row[-1] + 1, before[j - 1] + (x != y)))
        return row[-1]

    rng = random.Random(7)
    for _ in range(400):
        a, b = ([rng.choice("abcd") for _ in range(rng.randrange(12))] for _ in range(2))
        expected = full_table(a, b)
        assert count_words_changed(" ".join(a), " ".join(b)) == expected
        assert count_words_changed(" ".join(a), " ".join(b), limit=3) == min(expected, 4)


def test_states_and_line(tmp_path: Path) -> None:
    raw = _doc(HEADER, _words(100))
    inside = lambda: True
    never = check_cold_read(raw, in_nn_folder=inside, records=tmp_path)
    assert never["output_state"] == "never" and never["line"].startswith("No cold read on record. When you've finished editing")

    _record(tmp_path, _words(100))
    assert check_cold_read(raw, in_nn_folder=inside, records=tmp_path) == {
        "output_state": "current",
        "words_changed": 0,
        "read_at": "2026-12-24T12:00:00-08:00",
        "line": None,
        "reasons": [],
    }
    for changed, state in ((30, "current"), (31, "changed")):
        _record(tmp_path, _words(changed, "x") + " ".join(f"w{i}" for i in range(changed, 100)) + "\n")
        got = check_cold_read(raw, in_nn_folder=inside, records=tmp_path)
        assert (got["output_state"], got["words_changed"], got["read_at"]) == (state, changed, "2026-12-24T12:00:00-08:00")
    assert got["line"].startswith("Changed since its last cold read.")


def test_outside_the_folder_is_exempt_and_an_unknown_folder_is_unknown(tmp_path: Path) -> None:
    raw = _doc(HEADER, "Text\n")
    assert check_cold_read(raw, in_nn_folder=lambda: False, records=tmp_path)["output_state"] == "exempt"
    unknown = check_cold_read(raw, in_nn_folder=lambda: None, records=tmp_path)
    assert unknown["output_state"] == "unknown" and unknown["line"] is None and "NN_GDOCS_DEFAULT_FOLDER" in unknown["reasons"][0]


@pytest.mark.parametrize(
    ("title", "header", "doc_id"),
    [
        ("naming__AA__candidate", HEADER, "DOC1"),
        ("x__cold_read", HEADER, "DOC1"),
        ("x", "Owner: a · #dynamic\n", "DOC1"),
        ("x", "Owner: a · #self_readable\n", "DOC1"),
        ("x", "Owner: a · #self-readable\n", "DOC1"),
        ("x", "Owner: a · Status: #placeholder\n", "DOC1"),
        ("NN scratchpad", "Text\n", "PAD_ID"),
    ],
)
def test_exempt_docs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, title: str, header: str, doc_id: str) -> None:
    config = tmp_path / "nn-agents.json"
    config.write_text('{"scratchpad_id": "PAD_ID"}', encoding="utf-8")
    monkeypatch.setattr(nn_agents_config, "AGENTS_CONFIG", config)
    raw = _doc(header, "Text\n", title=title, doc_id=doc_id)
    assert check_cold_read(raw, in_nn_folder=lambda: True, records=tmp_path)["output_state"] == "exempt"


def test_a_suggested_tag_exempts_nothing_until_it_is_accepted(tmp_path: Path) -> None:
    for run, state in ((("#dynamic", {"suggestedInsertionIds": ["s"]}), "never"), (("#dynamic", {"suggestedDeletionIds": ["s"]}), "exempt")):
        raw = _doc([("Owner: a · #edit · ", {}), run, ("\n", {})], "Text\n")
        assert check_cold_read(raw, in_nn_folder=lambda: True, records=tmp_path)["output_state"] == state


@pytest.mark.parametrize("title", ["x__handoff", "x__prompt", "x__instructions", "candidate", "x__candidate__AA"])
def test_docs_that_need_a_cold_read(tmp_path: Path, title: str) -> None:
    raw = _doc(HEADER, "The #dynamic tag in the text exempts nothing.\n", title=title)
    assert check_cold_read(raw, in_nn_folder=lambda: True, records=tmp_path)["output_state"] == "never"


def test_no_records_folder_is_unknown_never_never(tmp_path: Path) -> None:
    got = check_cold_read(_doc(HEADER, "Text\n"), in_nn_folder=lambda: True, records=tmp_path / "missing")
    assert got["output_state"] == "unknown" and got["line"] is None


@pytest.mark.parametrize("content", ["not json", "[]", '{"text": "a"}', '{"read_at": "x", "text": 5}', '{"read_at": null, "text": "a"}'])
def test_an_unusable_record_is_unknown(tmp_path: Path, content: str) -> None:
    (tmp_path / "DOC1.json").write_text(content, encoding="utf-8")
    got = check_cold_read(_doc(HEADER, "Text\n"), in_nn_folder=lambda: True, records=tmp_path)
    assert got["output_state"] == "unknown" and "can't be used" in got["reasons"][0]


def test_the_line_needs_an_nn_header_and_never_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(crc, "RECORDS_FOLDER", tmp_path)
    assert (cold_read_line(_doc(HEADER, "Text\n")) or "").startswith("No cold read on record.")
    assert cold_read_line(_doc("Text\n")) is None
    assert cold_read_line({"documentId": "D", "tabs": [{}]}) is None
    assert "couldn't check the doc's cold read" in capsys.readouterr().err
