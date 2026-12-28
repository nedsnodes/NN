"""tools__contract, sections 8 and 9: doc_versions_list and doc_version_read, which list and read the old versions that Google keeps of a doc."""

from __future__ import annotations

import pytest

OLDEST, MIDDLE, NEWEST = "2026-12-26T09:00:00.100Z", "2026-12-26T15:30:00.500Z", "2026-12-26T23:00:00.250Z"


def _run(words: str, *, tag: str = "w:t") -> str:
    return f'<w:r><w:rPr><w:rtl w:val="0"/></w:rPr><{tag} xml:space="preserve">{words}</{tag}></w:r>'


def _suggested(kind: str, inside: str = "") -> str:
    """Text, a table row or the line break of a paragraph that a pending suggestion inserts (kind ins) or deletes (del), or a column (cellIns or cellDel)."""
    return f'<w:{kind} w:author="Ann" w:id="1" w:date="2026-12-26T08:00:00Z">{inside}</w:{kind}>'


HEADING = '<w:pStyle w:val="Heading2"/>'


def _paragraph(*runs: str, style: str = "", line_break: str = "", more: str = "") -> str:
    return f"<w:p><w:pPr>{style}<w:rPr>{line_break}</w:rPr>{more}</w:pPr>{''.join(runs)}</w:p>"


def _in_list(list_id: int) -> str:
    return f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{list_id}"/></w:numPr>'


def _item(words: str, list_id: int) -> str:
    return _paragraph(_run(words), style=_in_list(list_id))


def _changed_kind(words: str, *, old: str = "", new: str = "") -> str:
    """A paragraph whose kind a pending suggestion changes. Normal text has an empty style."""
    return _paragraph(_run(words), style=new, more=_suggested("pPrChange", f"<w:pPr>{old}</w:pPr>"))


def _inserted(words: str) -> str:
    return _suggested("ins", _run(words))


def _deleted(words: str) -> str:
    return _suggested("del", _run(words, tag="w:delText"))


def _cell(*paragraphs: str, change: str = "") -> str:
    return f"<w:tc><w:tcPr>{change}</w:tcPr>{''.join(paragraphs)}</w:tc>"


def _table(*rows: str) -> str:
    return f"<w:tbl>{''.join(rows)}</w:tbl>"


def _row(*cells: str, change: str = "") -> str:
    return f"<w:tr><w:trPr>{change}</w:trPr>{''.join(cells)}</w:tr>"


def _suggested_row(kind: str, *words: str) -> str:
    marked = _inserted if kind == "ins" else _deleted
    return _row(*(_cell(_paragraph(marked(cell), line_break=_suggested(kind))) for cell in words), change=_suggested(kind))


def _row_with_suggested_columns(left: str, added: str, gone: str, right: str) -> str:
    added_cell = _cell(_paragraph(_inserted(added), line_break=_suggested("ins")), change=_suggested("cellIns"))
    gone_cell = _cell(_paragraph(_deleted(gone), line_break=_suggested("del")), change=_suggested("cellDel"))
    return _row(_cell(_paragraph(_run(left))), added_cell, gone_cell, _cell(_paragraph(_run(right))))


def _inserted_link(words: str) -> str:
    """A link in the form of a field, as a suggestion can insert it."""
    begin, separate, end = (f'<w:r><w:fldChar w:fldCharType="{part}"/></w:r>' for part in ("begin", "separate", "end"))
    address = _run('HYPERLINK "https://example.com/bob"', tag="w:instrText")
    return _suggested("ins", f"{begin}{address}{separate}{_run(words)}{end}")


# In the form of a real export of Google's.
FULL_BODY = "".join(
    [
        _paragraph(_run("Part one"), style=HEADING),
        _paragraph(
            *(_run("Plain "), '<w:commentRangeStart w:id="0"/>', _run("text"), '<w:commentRangeEnd w:id="0"/>', '<w:r><w:commentReference w:id="0"/></w:r>'),
            *(_run(", see "), f'<w:hyperlink r:id="rId6">{_run("Anna")}</w:hyperlink>', _run(".")),
        ),
        _item("A bullet", 3),
        _item("A number", 2),
        _paragraph('<w:r><w:t xml:space="preserve">One</w:t><w:br w:type="textWrapping"/><w:t xml:space="preserve">two</w:t></w:r>'),
        _paragraph(_run("Keep "), _deleted("old "), _inserted("new "), _run("words.")),
        _paragraph(_inserted("Added paragraph."), line_break=_suggested("ins")),
        _paragraph(_run("After it.")),
        _paragraph(_deleted("Gone paragraph."), line_break=_suggested("del")),
        _paragraph(_run("Semi"), line_break=_suggested("ins")),
        _paragraph(_run("colon")),
        _paragraph(_run("Rain"), line_break=_suggested("del")),
        _paragraph(_run("bow")),
        _paragraph(_run("Ask "), _inserted_link("Bob "), _run("now.")),
        _table(
            _row(_cell(_paragraph(_run("Name"))), _cell(_paragraph(_run("para")), _paragraph(), _item("item", 1))),
            _suggested_row("ins", "Added", "row"),
            _suggested_row("del", "Gone", "row"),
        ),
        _paragraph(_run("Between.")),
        _table(_row_with_suggested_columns("Left", "middle", "center", "right"), _row_with_suggested_columns("Up", "level", "flat", "down")),
        _changed_kind("Text to heading", new=HEADING),
        _changed_kind("Heading to text", old=HEADING),
        _changed_kind("Text to item", new=_in_list(3)),
        _changed_kind("Item to text", old=_in_list(3)),
        _paragraph(_run("Last.")),
    ]
)
START = ["## Part one", "Plain text, see Anna.", "- A bullet", "- A number", "One two"]
WITHOUT_SUGGESTIONS = [
    *(*START, "Keep old words.", "After it.", "Gone paragraph.", "Semicolon", "Rain", "bow", "Ask now."),
    *("Name | para - item", "Gone | row", "Between.", "Left | center | right", "Up | flat | down"),
    *("Text to heading", "## Heading to text", "Text to item", "- Item to text", "Last."),
]
WITH_ALL_ACCEPTED = [
    *(*START, "Keep new words.", "Added paragraph.", "After it.", "Semi", "colon", "Rainbow", "Ask Bob now."),
    *("Name | para - item", "Added | row", "Between.", "Left | middle | right", "Up | level | down"),
    *("## Text to heading", "Heading to text", "- Text to item", "Item to text", "Last."),
]
TWO_TABS = "".join(
    [
        _paragraph(_run("First tab."), more="<w:sectPr/>"),
        _paragraph(_run("Second "), _inserted("new "), _run("tab.")),
        _table(_row(_cell(_paragraph(_run("Old"))), _cell(_paragraph(_run("row")))), _suggested_row("ins", "Added", "row")),
        _paragraph(_run("Last.")),
    ]
)


@pytest.fixture
def doc(google):
    """A doc with three old versions, which Google lists on two pages."""
    doc = google.add(google.text("Owner: x · #edit\nThe text now.\n"))
    doc.old_versions = [(version, time, _paragraph(_run(f"Version {version}."))) for version, time in (("1", OLDEST), ("20", MIDDLE), ("34", NEWEST))]
    google.page_limit = 2
    return doc


def test_the_list_has_the_versions_of_all_pages_with_their_exact_times(google, doc, run_command) -> None:
    result = run_command("doc_versions_list", google.doc_id)
    versions = [(version["version_id"], version["time"]) for version in result.out["versions"]]
    assert result.state == "ok" and versions == [("1", OLDEST), ("20", MIDDLE), ("34", NEWEST)], result
    assert isinstance(result.out["about_the_list"], str) and result.out["about_the_list"], result


# The last three before the end are one moment. With its zone mixed up, each of them would read another version.
@pytest.mark.parametrize(
    ("as_of", "version", "time", "next_time"),
    [
        (MIDDLE, "20", MIDDLE, NEWEST),
        ("2026-12-26T12:00:00Z", "1", OLDEST, MIDDLE),
        ("2026-12-26T08:00", "20", MIDDLE, NEWEST),
        ("2026-12-26T16:00Z", "20", MIDDLE, NEWEST),
        ("2026-12-27T01:00+09:00", "20", MIDDLE, NEWEST),
        ("2027-01-01T00:00Z", "34", NEWEST, None),
    ],
    ids=["time_from_the_list", "between_two", "pacific", "utc", "other_offset", "after_the_newest"],
)
def test_as_of_reads_the_newest_version_that_is_not_after_it(google, doc, run_command, as_of, version, time, next_time) -> None:
    out = run_command("doc_version_read", google.doc_id, "--as_of", as_of).out
    assert (out["output_state"], out["version_id"], out["time"], out["next_version_time"]) == ("ok", version, time, next_time), out
    assert out["text"].splitlines() == [f"Version {version}."] and out["has_pending_suggestions"] is False, out


def test_a_time_before_the_oldest_version_is_not_found(google, doc, run_command) -> None:
    result = run_command("doc_version_read", google.doc_id, "--as_of", "2026-12-26T08:59Z")
    assert (result.state, result.exit_code) == ("not_found", 1) and OLDEST in result.reasons, result


def test_a_date_without_a_time_is_wrong_usage(google, doc, run_command, capsys) -> None:
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("doc_version_read", google.doc_id, "--as_of", "2026-12-26")
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("body", "options", "expected"),
    [
        (FULL_BODY, [], WITHOUT_SUGGESTIONS),
        (FULL_BODY, ["--pending_suggestions", "apply"], WITH_ALL_ACCEPTED),
        (_changed_kind("Text to heading", new=HEADING), [], ["Text to heading"]),
        (TWO_TABS, [], ["First tab.", "Second tab.", "Old | row", "Last."]),
        (TWO_TABS, ["--pending_suggestions", "apply"], ["First tab.", "Second new tab.", "Old | row", "Added | row", "Last."]),
    ],
    ids=["rejected", "accepted", "only_a_suggested_heading", "two_tabs_rejected", "two_tabs_accepted"],
)
def test_the_text_of_a_version(google, doc, run_command, body, options, expected) -> None:
    doc.old_versions = [("1", OLDEST, body)]
    out = run_command("doc_version_read", google.doc_id, "--as_of", OLDEST, *options).out
    assert out["text"].splitlines() == expected and out["has_pending_suggestions"] is True, out


def test_output_writes_the_text_to_a_new_file_only(google, doc, run_command, tmp_path) -> None:
    def save(name: str):
        return run_command("doc_version_read", google.doc_id, "--as_of", MIDDLE, "--output", str(tmp_path / name))

    result = save("new.txt")
    assert result.state == "ok" and result.out["output_path"] == str(tmp_path / "new.txt") and "text" not in result.out, result
    assert (tmp_path / "new.txt").read_text().splitlines() == ["Version 20."]

    (tmp_path / "old.txt").write_text("Mine.")
    result = save("old.txt")
    assert (result.state, result.exit_code) == ("refused", 1) and (tmp_path / "old.txt").read_text() == "Mine.", result

    google.drive_failures[google.doc_id, "old_version"] = 403
    result = save("too_large.txt")
    assert (result.state, result.exit_code) == ("error", 2) and "403" in result.reasons and not (tmp_path / "too_large.txt").exists(), result
