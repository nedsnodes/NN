"""The page reader, and the changed_paragraphs_cold_read of a Google Doc with --doc (prose_review__contract, section 5)."""

import json
import re
import shlex
import shutil
from datetime import UTC, datetime, timedelta

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    BASE,
    BOTH,
    FIRST,
    NO_ANSWER,
    answered,
    changed_paragraphs_cold_read_fields,
    finding,
    join,
    paragraph,
    save_snapshot,
)
from nn.pinfo.prose_review.tests.kept_cases__common import NEW_TEXT, keep_cases, read_of, saving_lines, trying_line
from nn.pinfo.prose_review.tests.live_glossary__common import UNUSED_MEANING

# The page reader

HEADER = "Parent: walrus__AA · Owner: walrus_manager · Status: #live\n\n---\n\n"
PAGE = [paragraph(number) for number in range(14)]
PAGE[0], PAGE[10] = "# Zebra one", "## Zebra two"
DELETED = "It was here before."


def test_the_page_reader_sees_the_whole_page_and_its_findings_stand_beside_the_others(tool):
    """Its second finding is about the deletion: no other reader gets the paragraph that no longer fits. The quote of its first one is nowhere.
    In a second run, paragraphs were only deleted, so such a finding has no section."""
    old = [*PAGE[:6], DELETED, *PAGE[6:]]
    old[2], old[9] = "It had other words.", "It was different too."  # paragraphs 2 and 8 of PAGE
    tool.answer = lambda brief, start: answered(finding("p08w1 p08w2"))
    tool.page_answer = lambda brief, start: answered(finding("p99w1"), finding("p12w1 p12w2"), finding("p02w1 p02w2"))
    ran = tool.run(HEADER + join(PAGE), HEADER + join(old), "--title", "The sea guide")
    [given] = ran.page_calls
    assert "\n".join(PAGE) in given.replace("\n\n", "\n") and "walrus__AA" not in given
    assert all(text in given for text in (DELETED, old[2], old[9], "The sea guide", UNUSED_MEANING))
    assert all(given.count(PAGE[number]) >= 2 for number in (2, 8))  # in the page, and as what changed
    assert [brief for brief in ran.calls if PAGE[12] in brief or DELETED in brief] == []
    assert ran.code == 1 and ran.counts == (2, 2, 1) and ran["page_reader"] is True
    found = [(one["anchor"], one["anchor_found"], one["section"]) for one in ran["findings"]]
    assert found[:3] == [("p02w1 p02w2", True, "Zebra one"), ("p08w1 p08w2", True, "Zebra one"), ("p12w1 p12w2", True, "Zebra two")]
    assert found[3:] == [("p99w1", False, "Zebra one")]
    tool.page_answer = lambda brief, start: answered(finding("p99w1"))
    ran = tool.run(join(PAGE), join([*PAGE[:6], DELETED, *PAGE[6:]]))
    assert ran.code == 1 and ran.calls == [] and [(one["anchor"], one["anchor_found"], one["section"]) for one in ran["findings"]] == [("p99w1", False, None)]


@pytest.mark.parametrize(
    ("new", "old"),
    [
        pytest.param(join(PAGE), None, id="no OLD"),
        pytest.param(join(PAGE[:2]), "It had other words.\n", id="every paragraph changed"),
        pytest.param(join([PAGE[0], *PAGE[2:], PAGE[1]]), join(PAGE), id="a paragraph only moved"),
    ],
)
def test_when_no_page_reader_runs(tool, new, old):
    ran = tool.run(new, old)
    assert ran.page_calls == [] and ran["page_reader"] is False


# --doc

FIXED = changed_paragraphs_cold_read_fields(FIRST) | {"changed_paragraphs_cold_read_fixes_included": True}
CODE = "lamp --on\n# Zebra code\nlamp --off\n"  # one of Google's own code blocks, which has no ``` around it
# As check_cold_read gives it: a heading without its mark, and each cell of a table as a line of its own
PLAIN = ["Zebra one", BASE[1], CODE.strip(), *BASE[3:7], "Lamp name", "Lamp size", "Small lamp", "Two feet", *BASE[7:]]
PLAIN_NEW = [*PLAIN[:4], "The change is here.", *PLAIN[5:10], "Three feet", *PLAIN[11:]]
SUGGESTED = BASE[1].replace("p01w3", "[+SUGGESTED_INS:p01w3]")  # so the code block stands further down than in the text without the marker
AS_READ = join(["# Zebra one", SUGGESTED, CODE.strip(), *PLAIN_NEW[3:7], "| Lamp name | Lamp size |\n| --- | --- |\n| Small lamp | Three feet |", *BASE[7:]])
FINDS, FAILS = answered(finding("p01w1 p01w2")), NO_ANSWER
NO_GENERAL = {"general_answer": FAILS, "general_first": 1}


@pytest.mark.parametrize(
    ("new", "earlier", "given", "options", "code", "changed", "page_starts", "saved"),
    [
        pytest.param(FIRST, {}, {}, [], 0, FIRST[2:3], 1, True, id="changed since the whole read"),
        pytest.param(
            BOTH,
            FIXED,
            {"doc_argument": "Sea page"},
            [],
            0,
            BOTH[8:9],
            1,
            True,
            id="changed since the last changed_paragraphs_cold_read, and given by its title",
        ),
        pytest.param(
            PLAIN_NEW,
            {"text": join(PLAIN)},
            {"read_text": AS_READ, "code_block": CODE},
            [],
            0,
            ["The change is here.", "Three feet"],
            1,
            True,
            id="below a heading, a suggestion and a code block, and in a table",
        ),
        pytest.param(FIRST, {}, {"answer": FINDS}, [], 1, FIRST[2:3], 1, True, id="a finding"),
        pytest.param(FIRST, {}, NO_GENERAL, [], 0, FIRST[2:3], 1, True, id="the general_prompt_reader fails"),
        pytest.param(FIRST, {}, NO_GENERAL | {"answer": FINDS}, [], 1, FIRST[2:3], 1, True, id="the general_prompt_reader fails, and a finding"),
        pytest.param([*BASE[1:], BASE[0]], {}, {}, [], 0, [], 0, True, id="only moved"),
        pytest.param(BASE[1:], {}, {}, [], 0, [], 1, True, id="only deleted"),
        pytest.param(BASE[1:], {}, {"page_answer": FINDS}, [], 1, [], 1, True, id="only deleted, and a finding"),
        pytest.param(FIRST, {}, {"answer": FAILS}, [], 2, FIRST[2:3], 1, False, id="a reader fails"),
        pytest.param(BASE[1:], {}, {"page_answer": FAILS}, [], 2, [], 2, False, id="the page reader, the only one, fails"),
        pytest.param(FIRST, {}, {}, ["--dry_run"], 0, [], 0, False, id="a dry run"),
    ],
)
def test_what_a_changed_paragraphs_cold_read_of_a_doc_reads_and_saves(tool, monkeypatch, new, earlier, given, options, code, changed, page_starts, saved):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s2")
    tool.doc["text"] = join(new)
    before, bytes_before = save_snapshot(tool, **earlier), tool.snapshot.read_bytes()
    for name, value in given.items():
        setattr(tool, name, (lambda brief, start, record=value: record) if isinstance(value, dict) else value)
    started = datetime.now(UTC)
    ran = tool.run_doc(*options)
    assert ran.code == code and ran["output_state"] == {0: "clean", 1: "findings_listed", 2: "error"}[code] and ran["title"] == "Sea page"
    assert (
        bool(ran.calls) == bool(changed)
        and (ran.marked([line for line in new if line != "Zebra one"]) if ran.calls else []) == changed
        and len(ran.page_calls) == page_starts
    )
    assert ran["page_reader"] == bool(page_starts or options)
    assert "read_text" not in given or ("Zebra one" in ran.calls[0] and "Zebra code" not in ran.calls[0])
    if new == BASE[1:]:
        assert ran["changed_paragraphs"] == 0 and all(BASE[0] in call for call in ran.page_calls)
    if not saved:
        assert tool.snapshot.read_bytes() == bytes_before
        return
    after = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    read_at = datetime.fromisoformat(after["changed_paragraphs_cold_read_at"])
    assert started - timedelta(seconds=1) <= read_at <= datetime.now(UTC)
    others = {field: value for field, value in before.items() if field != "changed_paragraphs_cold_read_fixes_included"}
    assert after == others | changed_paragraphs_cold_read_fields(new, after["changed_paragraphs_cold_read_at"], "s2")


@pytest.mark.parametrize("title", ["Sea page", "sea__messages"])
def test_each_heading_of_a_page_kept_elsewhere_counts_as_one(tool, title):
    """read gives its Markdown, and check_cold_read the words without the marks, except a mark that someone typed, as in the last heading."""
    headings = {
        "## The `lamp` **size**": "The lamp size",
        "## Read [[Walrus page]] first": "Read Walrus page first",
        "## Set `zebra_edit` in *lamps*": "Set `zebra_edit` in lamps",
    }
    sections = [[paragraph(number) for number in range(start, start + 4)] for start in (40, 44, 48)]
    changed = [section[1] for section in sections]
    plain = [text for heading, section in zip(headings.values(), sections, strict=True) for text in (heading, *section)]
    tool.read_text = join([text for heading, section in zip(headings, sections, strict=True) for text in (heading, *section)])
    tool.doc |= {"title": title, "text": join(plain)}
    tool.text_from = f"/home/walrus/NN-pages/{title}.md"
    save_snapshot(tool, text=edited(plain, *changed))
    tool.answer = lambda brief, start: answered(*(finding(text) for text in changed if text in brief))
    ran = tool.run_doc()
    assert ran.code == 1 and ran.counts[:2] == (3, 3) and ran.marked([text for section in sections for text in section]) == changed
    assert [(one["anchor"], one["section"]) for one in ran["findings"]] == list(zip(changed, headings.values(), strict=True))
    assert [[heading for heading in headings.values() if heading in text] for text in ran.place_texts] == [[heading] for heading in headings.values()]


@pytest.mark.parametrize(
    ("state", "code", "output_state", "is_prompt_in_tab"),
    [
        ("never", 1, "whole_read_due", False),
        ("changed", 1, "whole_read_due", False),
        ("changed", 1, "whole_read_due", True),
        ("exempt", 0, "exempt", False),
        ("current", 0, "current", False),
        ("unknown", 2, None, False),
    ],
)
def test_a_doc_that_needs_no_changed_paragraphs_cold_read_reaches_no_reader(tool, state, code, output_state, is_prompt_in_tab):
    """reasons gives the command of the read that is due: of the tab that DOC names, and with --full only for a kind of doc that needs a full read."""
    tool.doc |= {"output_state": state, "text": join(FIRST), "reasons": ["why"]}
    if is_prompt_in_tab:
        tool.doc["title"], tool.doc_argument = "sea__prompt", "https://docs.google.com/document/d/DOC9/edit?tab=t.second"
    save_snapshot(tool)
    before = tool.snapshot.read_bytes()
    if state == "never":
        tool.snapshot.unlink()
    ran = tool.run_doc()
    assert (ran.code, ran.calls, ran.page_calls) == (code, [], []) and output_state in (None, ran["output_state"])
    assert (tool.snapshot.read_bytes() if tool.snapshot.exists() else None) == (None if state == "never" else before)
    if code == 1:
        [options] = re.findall(r"run_cold_read (--.+)", "\n".join(ran["reasons"]))
        words = shlex.split(options)
        doc = words[words.index("--doc") + 1]
        assert "DOC9" in doc and ("t.second" in doc) == ("--full" in words) == is_prompt_in_tab


@pytest.mark.parametrize("meanwhile", ["an edit", "a whole read", "a changed_paragraphs_cold_read"])
def test_what_others_do_during_a_changed_paragraphs_cold_read_is_kept(tool, meanwhile):
    """After an edit, only the text from before it counts as read."""
    tool.doc["text"] = join(FIRST)
    save_snapshot(tool)
    left = []

    def answer(brief, start):
        now = datetime.now(UTC).isoformat()
        if meanwhile == "an edit":
            tool.doc["text"] = join(BOTH)
        elif meanwhile == "a whole read":
            save_snapshot(tool, text=join(BOTH), read_at=now, session_id="s3", revision_id="R3")
        else:
            save_snapshot(tool, **changed_paragraphs_cold_read_fields(BOTH, now, "s3"))
        left.append(tool.snapshot.read_bytes())
        return answered()

    tool.answer = answer
    assert tool.run_doc().code == 0
    if meanwhile == "an edit":
        assert json.loads(tool.snapshot.read_text(encoding="utf-8"))["text_at_changed_paragraphs_cold_read"] == join(FIRST)
    else:
        assert tool.snapshot.read_bytes() == left[0]


# Files of messages

ABOVE = [paragraph(20), paragraph(21)]
MESSAGES = [
    ["## Zebra one", paragraph(22), paragraph(23)],
    ["## Zebra two", paragraph(24), paragraph(25, 500), paragraph(26)],
    ["## Zebra three", paragraph(27), "```\n## No message\n```", paragraph(28)],
    ["## Zebra four", paragraph(29)],
]
MESSAGE_FILE = [*ABOVE, *(text for message in MESSAGES for text in message)]


def edited(paragraphs, *changed):
    """The file as it was: each of these paragraphs had other words."""
    return join([f"Old words {paragraphs.index(text)}." if text in changed else text for text in paragraphs])


def shown_in(brief):
    """The numbers of the paragraphs of MESSAGE_FILE that a brief holds."""
    return [number for number, text in enumerate(MESSAGE_FILE) if text.removeprefix("## ") in brief]


@pytest.mark.parametrize("title", ["by its file name", "by --title"])
def test_each_changed_message_of_a_file_is_read_whole_by_a_reader_of_its_own(tool, title):
    name, options = ("sea__messages.md", []) if title == "by its file name" else ("new.md", ["--title", "sea__messages"])

    def run(new, old):
        return tool.start("--file", tool.write(name, new), "--old_file", tool.write("old.md", old), *options)

    ran = run(join(MESSAGE_FILE), edited(MESSAGE_FILE, ABOVE[1], MESSAGES[1][2], MESSAGES[2][3]))
    assert ran.code == 0 and (ran["places"], ran["readers"], ran["page_reader"]) == (2, 2, False) and ran.page_calls == []
    assert sorted(shown_in(brief) for brief in ran.calls) == [[5, 6, 7, 8], [9, 10, 11, 12]]
    marked = [line for text in ran.place_texts for line in text.splitlines() if line.startswith(">>> ")]
    assert sorted(marked) == [f">>> {MESSAGES[1][2]}", f">>> {MESSAGES[2][3]}"]
    ran = run(join(MESSAGE_FILE), edited(MESSAGE_FILE, ABOVE[1]))
    assert ran.code == 0 and ran.calls == ran.page_calls == []
    without_message = [*ABOVE, "```\n## No message\n```"]
    ran = run(join(without_message), edited(without_message, ABOVE[1]))
    assert ran.code == 2 and ran.calls == ran.page_calls == []


@pytest.mark.parametrize(
    ("old", "read"),
    [
        pytest.param([*MESSAGE_FILE[:4], DELETED, *MESSAGE_FILE[4:]], [0], id="deleted inside a message"),
        pytest.param([*MESSAGE_FILE[:9], DELETED, *MESSAGE_FILE[9:]], [1], id="deleted at the end of a message"),
        pytest.param([*MESSAGE_FILE[:3], MESSAGE_FILE[4], MESSAGE_FILE[3], *MESSAGE_FILE[5:]], [0], id="moved within a message"),
        pytest.param([*MESSAGE_FILE[:4], *MESSAGE_FILE[5:], MESSAGE_FILE[4]], [0, 3], id="moved to another message"),
        pytest.param([*ABOVE, *MESSAGES[3], *MESSAGES[1], *MESSAGES[0], *MESSAGES[2]], [], id="whole messages moved"),
    ],
)
def test_a_message_that_only_lost_or_moved_a_paragraph_is_read_whole(tool, old, read):
    """None of its paragraphs is changed, so all of them are marked for the reader."""
    ran = tool.run(join(MESSAGE_FILE), join(old), "--title", "sea__messages")
    assert ran.code == 0 and ran.counts == (0, len(read), len(read)) and ran.page_calls == []
    places = [[number for number, text in enumerate(MESSAGE_FILE) if text in MESSAGES[message]] for message in read]
    assert sorted(shown_in(brief) for brief in ran.calls) == places
    assert not read or sorted(ran.marked(MESSAGE_FILE)) == sorted(text for message in read for text in MESSAGES[message])


def test_the_result_for_a_message_that_only_lost_a_paragraph_is_what_its_reader_gives(tool, monkeypatch):
    """Although changed_paragraphs is 0. A doc's old text has its headings without marks."""
    old, message = [*MESSAGE_FILE[:4], DELETED, *MESSAGE_FILE[4:]], [2, 3, 4]
    tool.answer = lambda brief, start: answered(finding("p22w1 p22w2"))
    ran = tool.run(join(MESSAGE_FILE), join(old), "--title", "sea__messages")
    assert ran.code == 1 and ran["changed_paragraphs"] == 0 and [one["anchor"] for one in ran["findings"]] == ["p22w1 p22w2"]
    tool.answer = lambda brief, start: NO_ANSWER
    ran = tool.run(join(MESSAGE_FILE), join(old), "--title", "sea__messages")
    assert ran.code == 2 and len(ran.calls) == 2

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s2")
    tool.answer = lambda brief, start: answered()
    new_plain, old_plain = ([text.removeprefix("## ") for text in paragraphs] for paragraphs in (MESSAGE_FILE, old))
    tool.doc |= {"title": "sea__messages", "text": join(new_plain)}
    tool.read_text = join(MESSAGE_FILE)
    before = save_snapshot(tool, text=join(old_plain))
    ran = tool.run_doc()
    assert (ran.code, ran["output_state"], ran.counts) == (0, "clean", (0, 1, 1)) and [shown_in(brief) for brief in ran.calls] == [message]
    after = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    assert after == before | changed_paragraphs_cold_read_fields(new_plain, after["changed_paragraphs_cold_read_at"], "s2")


@pytest.mark.parametrize(
    ("changed", "message"),
    [
        pytest.param(2, [1, 2], id="its heading holds a pending suggestion and a link"),
        pytest.param(6, [3, 4, 5, 6], id="a line in a Google code block above the change starts with ##"),
    ],
)
def test_a_changed_message_of_a_doc_is_read_whole(tool, changed, message):
    code = "lamp --on\n## No message\nlamp --off\n"
    heading = "## Zebra [+SUGGESTED_INS:big ][one](https://example.com/one)"
    marked = [paragraph(30), heading, paragraph(31), "## Zebra two", paragraph(32), code.strip(), paragraph(33), "## Zebra three", paragraph(34)]
    plain = [text.removeprefix("## ") if text != heading else "Zebra big one" for text in marked]
    tool.doc |= {"title": "sea__messages", "text": join(plain)}
    tool.read_text, tool.code_block = join(marked), code
    save_snapshot(tool, text=edited(plain, plain[changed]))
    ran = tool.run_doc()
    assert ran.code == 0 and ran.page_calls == []
    [brief] = ran.calls
    assert [number for number, text in enumerate(plain) if text in brief] == message
    assert json.loads(tool.snapshot.read_text(encoding="utf-8"))["text_at_changed_paragraphs_cold_read"] == join(plain)


# Kept cases


def test_the_reminder_to_try_a_text_on_its_kept_cases(tool):
    """The file is mended after the read. In the doc, a paragraph was only deleted, which can be the one that mended the text."""
    title = "Walrus's skill__instructions"
    of_file, of_doc = keep_cases(tool.home, title, "Sea page")
    tool.answer = lambda brief, start: answered(finding("p01w1"))
    ran = tool.run(join(FIRST), join(BASE), "--title", title)
    mended = join(BOTH)
    tool.write("new.md", mended)
    lines = saving_lines(ran["steps_after_the_read"], tool.folder / "file")
    assert ran.code == 1 and [*lines.values()] == [(mended, None), (NEW_TEXT, read_of(title, "claude"))]
    assert max(lines) < trying_line(ran["steps_after_the_read"], of_file)

    save_snapshot(tool)
    tool.doc["text"], tool.account = join(BASE[1:]), "codex"
    tool.doc_argument = "https://docs.google.com/document/d/DOC9/edit?tab=t.second"
    ran = tool.run_doc("--account", "codex")
    [(place, saved)] = saving_lines(ran["steps_after_the_read"], tool.folder / "doc").items()
    assert ran.code == ran["readers"] == 0 and len(ran.page_calls) == 1 and saved == (NEW_TEXT, read_of(tool.doc_argument, "codex"))
    assert place < trying_line(ran["steps_after_the_read"], of_doc)

    tool.answer, tool.account = lambda brief, start: answered(), "claude"
    ran = tool.start("--file", "-", "--title", title, stdin=join(BASE))
    assert ran.code == 0 and "temp/tried_text.md" in ran["steps_after_the_read"]
    trying_line(ran["steps_after_the_read"], of_file)

    for name, new, options, answer, code in (
        ("Walrus's skill", FIRST, [], answered(), 0),  # the title of the kept cases begins with it
        (title, FIRST, ["--dry_run"], answered(), 0),
        (title, FIRST, [], NO_ANSWER, 2),
        (title, [*BASE[1:], BASE[0]], [], answered(), 0),  # only moved, so no reader runs
    ):
        tool.answer = lambda brief, start, record=answer: record
        ran = tool.run(join(new), join(BASE), "--title", name, *options)
        assert ran.code == code and "steps_after_the_read" not in ran.result


# The line in the log of reviews (section 11)


def test_a_run_writes_one_line_to_the_log_of_reviews(tool, monkeypatch):
    monkeypatch.delenv("NN_REVIEW_SETTLED_BY", raising=False)
    tool.doc["text"], tool.answer = join(FIRST), lambda brief, start: FINDS
    save_snapshot(tool)
    ran = tool.run_doc()
    assert len((tool.review_log / "runs.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    line = tool.run_line()
    assert ran.code == 1 and (line["run_id"], line["kind"], line["settled_by"]) == (ran.review_run_id, "changed_paragraphs", "text")
    assert line["target"]["words"] == len(FIRST[2].split())
    assert ran.finding_ids == [found["id"] for found in line["findings"]] == ["f1"] and line["findings"][0]["quote"] == ran["findings"][0]["anchor"]


def test_a_log_of_reviews_that_can_not_be_written_changes_nothing_else(tool):
    tool.doc["text"], tool.answer = join(FIRST), lambda brief, start: FINDS
    tool.general_first = 1  # so that both reads have its answer

    def read():
        """What a read of the doc gives and saves, without the times."""
        save_snapshot(tool)
        ran = tool.run_doc()
        ran.result.pop("wall_s")
        snapshot = json.loads(tool.snapshot.read_text(encoding="utf-8"))
        assert snapshot.pop("changed_paragraphs_cold_read_at")
        return ran.review_run_id, (ran.code, ran.result, ran.finding_ids, snapshot)

    run_id, with_log = read()
    shutil.rmtree(tool.review_log)
    tool.review_log.write_text("in the way", encoding="utf-8")
    assert run_id and read() == (None, with_log)
