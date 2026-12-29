"""Tests of doc_change_list_words_count (prose_review__contract, section 7), with a fake nn-gdocs that knows a few docs."""

import itertools
import json
import re

import pytest

from nn.pinfo.prose_review.doc_change_list_words_count.doc_change_list_words_count import main
from nn.pinfo.prose_review.tests.live_glossary__common import nn_gdocs_result

COMMENT = {"op": "comment", "find": "word", "text": "Cold read: these are five words"}
NUMBERS = ("words_now", "words_added", "words_limit", "over_limit")
CELL = {"op": "table_cell_set", "row_key": "Name", "column": "Meaning", "text": "four words are here"}


FOUND = ["three old words", "this one takes out six words", "all gone", "an anchor of any length"]  # 16 words, all in Page A


def words(count):
    """A text of this many words, with each kind of white space between them, also several in a row."""
    spaces = itertools.cycle([" ", "\n\n", "\t", "\u00a0", "  \n\t \u00a0"])
    return "".join(f"word{space}" for space, _ in zip(spaces, range(count), strict=False))


def append(count, **doc):
    return {"op": "append", "text": words(count), **doc}


INSERTED, DELETED = " ".join(["new"] * 9), " ".join(["old"] * 20)
SUGGESTIONS = [
    {"type": kind, "ids": [f"suggest.{n}"], "text": text, "start": n} for n, (kind, text) in enumerate([("insertion", INSERTED), ("deletion", DELETED)], 1)
]
MARKED = f"{words(100)}[+SUGGESTED_INS:{INSERTED}] [-SUGGESTED_DEL:{DELETED}] {words(90)}"
QUOTED = f"{words(180)}[+SUGGESTED_INS: ...] [-SUGGESTED_DEL: {' '.join(['quoted'] * 17)}]"  # 200 words, and no suggestion is pending


class Tool:
    """Runs the command. docs has each doc's ID and text, by title. Page D has pending suggestions, which read marks unless it is told to apply them. Page E only quotes such marks."""

    def __init__(self, folder, capsys):
        self.folder, self.capsys = folder, capsys
        self.list_file = folder / "changes.json"
        self.docs = {
            "Page A": ("ID-A", " ".join(FOUND) + "\n" + words(284)),
            "Page B": ("ID-B", words(100)),
            "Page C": ("ID-C", words(199)),
            "Page D": ("ID-D", MARKED),
            "Page E": ("ID-E", QUOTED),
        }
        self.calls = []

    def runner(self, cmd, **kwargs):
        self.calls.append(cmd)
        for title, (doc_id, text) in self.docs.items():
            if {title, doc_id, f"https://docs.google.com/document/d/{doc_id}/edit"} & set(cmd[4:]):
                answer = {"output_state": "ok", "text": text, "title": title, "document_id": doc_id, "suggestions": []}
                if "--pending_suggestions apply" in " ".join(cmd):
                    answer["text"] = text.replace(f"[+SUGGESTED_INS:{INSERTED}]", INSERTED).replace(f"[-SUGGESTED_DEL:{DELETED}]", "")
                elif text == MARKED:
                    answer["suggestions"] = SUGGESTIONS
                return nn_gdocs_result(cmd, answer)
        return nn_gdocs_result(cmd, {"output_state": "not_found", "reasons": ["no Google Doc has that title"]}, 1)

    def run(self, changes, *argv):
        """changes is the list, the bytes of the file, or None for no file."""
        if changes is not None:
            self.list_file.write_bytes(changes if isinstance(changes, bytes) else json.dumps(changes).encode())
        code = main([str(self.list_file), *argv], home=self.folder / "home", runner=self.runner)
        return code, json.loads(self.capsys.readouterr().out)


@pytest.fixture
def tool(tmp_path, capsys):
    (tmp_path / "home").mkdir()
    return Tool(tmp_path, capsys)


@pytest.mark.parametrize(("options", "account"), [((), "claude"), (("--account", "codex"), "codex")])
def test_the_words_of_each_change_that_counts_and_their_sum(tool, options, account):
    changes = [
        COMMENT,
        {"op": "replace", "find": "three old words", "text": "now there\u00a0are\n\tfive  words"},
        {"op": "replace", "find": "this one takes out six words", "text": "two words"},
        {"op": "replace", "find": "all gone", "text": ""},
        {"op": "insert_after", "find": "an anchor of any length", "text": " three more words"},
        {"op": "insert_before", "find": "anchor", "text": "three\n\nmore words\n"},
        append(6),
        {"op": "reply", "comment_id": "C1", "text": "Done: this is a reply"},
        {"op": "paragraph_kind_set", "find": "word", "kind": "h2"},
        {"op": "table_row_insert", "find": "Name", "cells": ["a new", "row of words"]},
        {"op": "table_row_delete", "row_key": "Name"},
        CELL,
        {"op": "replace", "find": "not on the page", "text": "it counts all the same"},
    ]
    code, result = tool.run(changes, "--doc", "Page A", *options)
    assert code == 0 and result["output_state"] == "within_limit" and result["table_changes_not_counted"] == 2
    counted = [(6, 6, None), (4, 3, "an anchor of any length"), (5, 3, "anchor"), (1, 2, "three old words")]
    counted += [(12, 1, "not on the page"), (3, -2, "all gone"), (2, -4, "this one takes out six words")]
    assert result["pages"] == [
        {
            "page": "Page A",
            "words_now": 300,
            "words_added": 9,
            "words_limit": 9,
            "over_limit": False,
            "changes": [{"index": index, "words_added": added, "find": find} for index, added, find in counted],
        }
    ]
    assert tool.calls and all(call[1:4] == ["--account", account, "read"] and "Page A" in call[4:] for call in tool.calls)
    assert json.loads(tool.list_file.read_bytes()) == changes


@pytest.mark.parametrize(
    ("changes", "code", "pages", "not_counted"),
    [
        pytest.param([append(5, doc="Page C")], 0, [(199, 5, 5, False)], 0, id="at the limit"),
        pytest.param([append(6, doc="Page C")], 1, [(199, 6, 5, True)], 0, id="over the limit"),
        pytest.param([append(6, doc="Page D")], 1, [(199, 6, 5, True)], 0, id="over the limit of a page with its suggestions accepted"),
        pytest.param([append(6, doc="Page E")], 0, [(200, 6, 6, False)], 0, id="at the limit of a page that quotes suggestion marks"),
        pytest.param([], 0, [], 0, id="an empty list"),
        pytest.param([COMMENT, CELL], 0, [], 1, id="no change that counts, and none with a doc"),
    ],
)
def test_the_limit_is_3_percent_rounded_down(tool, changes, code, pages, not_counted):
    got, result = tool.run(changes)
    assert got == code and result["output_state"] == ("over_limit" if code else "within_limit")
    assert [tuple(page[field] for field in NUMBERS) for page in result["pages"]] == pages
    assert result["table_changes_not_counted"] == not_counted


def test_which_page_each_change_is_for(tool):
    """A doc that is named by its title and by its ID is one page. The changes without a doc are for the file."""
    file, url = tool.folder / "page.md", "https://docs.google.com/document/d/ID-B/edit"
    file.write_text(words(40), encoding="utf-8")
    changes = [COMMENT | {"doc": "Page C"}, append(4, doc="Page A"), append(4, doc=url), append(5, doc="ID-A"), append(1)]
    code, result = tool.run(changes, "--file", str(file))
    assert code == 1 and result["output_state"] == "over_limit"
    assert [tuple(page[field] for field in ("page", *NUMBERS)) for page in result["pages"]] == [
        ("Page A", 300, 9, 9, False),
        (url, 100, 4, 3, True),
        (str(file), 40, 1, 1, False),
    ]
    assert [[change["index"] for change in page["changes"]] for page in result["pages"]] == [[3, 1], [2], [4]]
    tool.calls.clear()
    with pytest.raises(SystemExit) as stopped:
        tool.run(changes, "--file", str(file), "--doc", "Page A")
    assert stopped.value.code == 2 and tool.calls == []


@pytest.mark.parametrize(
    ("changes", "argv", "named"),
    [
        pytest.param(None, (), "changes.json", id="no list"),
        pytest.param(b'[{"op": "append", "text": "caf\xe9"}]', ("--doc", "Page A"), "changes.json", id="a list that isn't UTF-8"),
        pytest.param(b"[{'op': 'append'}]", ("--doc", "Page A"), "changes.json", id="a list that isn't JSON"),
        pytest.param(append(1), ("--doc", "Page A"), "changes.json", id="an object"),
        pytest.param([append(1)], ("--file", "missing.md"), "missing.md", id="no file"),
        pytest.param([append(1)], ("--file", "latin1.md"), "latin1.md", id="a file that isn't UTF-8"),
        pytest.param([COMMENT, "a text"], ("--doc", "Page A"), 1, id="a text in the list"),
        pytest.param([COMMENT, {"text": "more words"}], ("--doc", "Page A"), 1, id="no op"),
        pytest.param([COMMENT, append(1) | {"op": "add"}], ("--doc", "Page A"), 1, id="an unknown op"),
        pytest.param([COMMENT, {"op": "replace", "text": "more words"}], ("--doc", "Page A"), 1, id="a replace without find"),
        pytest.param([COMMENT, {"op": "insert_after", "find": "", "text": "more words"}], ("--doc", "Page A"), 1, id="an empty find"),
        pytest.param([COMMENT, {"op": "append"}], ("--doc", "Page A"), 1, id="an append without text"),
        pytest.param([COMMENT, {"op": "append", "text": ""}], ("--doc", "Page A"), 1, id="an append with an empty text"),
        pytest.param([COMMENT, append(1)], (), 1, id="a change that counts, and no doc"),
        pytest.param([append(1, doc="Page A"), append(1, doc="No such page")], (), "No such page", id="a doc that nn-gdocs can't read"),
    ],
)
def test_what_is_an_error_and_what_its_reasons_name(tool, monkeypatch, changes, argv, named):
    """named is a text, or the place of the wrong change in the list."""
    monkeypatch.chdir(tool.folder)
    (tool.folder / "latin1.md").write_bytes(b"caf\xe9")
    code, result = tool.run(changes, *argv)
    assert code == 2 and result["output_state"] == "error" and all(isinstance(reason, str) for reason in result["reasons"])
    reasons = " ".join(result["reasons"]).replace(str(tool.folder), "")
    assert named in reasons if isinstance(named, str) else str(named) in re.findall(r"\d+", reasons)
