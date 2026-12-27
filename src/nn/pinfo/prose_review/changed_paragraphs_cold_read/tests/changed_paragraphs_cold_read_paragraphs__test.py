"""Which paragraphs count as changed, and that each of them reaches a reader (prose_review__contract, section 5)."""

import threading
from collections import Counter

import pytest

from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    GAP,
    answered,
    find_paragraphs,
    join,
    paragraph,
)

OLD = """# Zebra guide

The first zebra says hello, and [this page](https://zebra.example/one) says more every day.

Its stripes are **very** dark. They hide it from my_big_lion here.

* Take the red box
* Take the blue box

1. Open the door
2. Close the window

| Lamp name | Lamp size |
| --- | --- |
| Small lamp | 2 * 3 |

## Second zebra part

Files end in `__init__` or *.py here.

#edit means that zebras may change it.

```
# count the lamps
- lamps = 2 * 3
  run(**lamps)
```

The last zebra leaves here.

*Edit it directly (zebra\\_edit\\_\\*). Or suggest a change.*
"""


def edit(old, new):
    assert OLD.count(old) == 1
    return OLD.replace(old, new)


def check_one_place(ran, new, *changed):
    """These lines of NEW, and no others, changed. They stand together, so that one reader gets them in one place, marked."""
    assert ran.counts == (len(changed), 1, 1)
    [brief], [place] = ran.briefs, ran.place_texts
    assert place in brief and ran.marked(new.splitlines()) == list(changed)


@pytest.mark.parametrize(
    ("old", "new", "lines"),
    [
        pytest.param("says hello", "says goodbye", 1, id="a word"),
        pytest.param("hello, and", "hello and", 1, id="a comma"),
        pytest.param("very** dark.", "very** dark", 1, id="a period inside"),
        pytest.param("leaves here.", "leaves here", 1, id="the period at the end"),
        pytest.param("They hide", "they hide", 1, id="a capital letter"),
        pytest.param("zebra.example/one", "zebra.example/two", 1, id="the address of a link"),
        pytest.param("zebra says", "says zebra", 1, id="two words that changed places"),
        pytest.param("every day", "everyday", 1, id="a space taken out of a word pair"),
        pytest.param("dark. They hide", "dark.\n\nThey hide", 2, id="split in two"),
        pytest.param("every day.\n\nIts stripes", "every day. Its stripes", 1, id="two joined into one"),
        pytest.param("red box", "green box", 1, id="a list item"),
        pytest.param("Small lamp", "Tiny lamp", 1, id="a table row"),
        pytest.param("## Second zebra", "## Third zebra", 1, id="a heading"),
        pytest.param("lamps = 2", "lamps = 4", 1, id="a line of a code block"),
        pytest.param("my_big_lion", "mybiglion", 1, id="_ inside a word"),
        pytest.param("`__init__`", "`init`", 1, id="__ in backticks"),
        pytest.param("*.py", ".py", 1, id="a * that marks nothing"),
        pytest.param("#edit", "edit", 1, id="a tag's #"),
        pytest.param("| 2 * 3 |", "| 2 3 |", 1, id="a * between numbers"),
        pytest.param("# count the lamps", "count the lamps", 1, id="# in a code block"),
        pytest.param("  run", "    run", 1, id="the indentation in a code block"),
        pytest.param("blue box", "red box", 2, id="a line that now stands twice"),
        pytest.param("- lamps", "lamps", 1, id="- in a code block"),
        pytest.param("**lamps", "lamps", 1, id="** in a code block"),
    ],
)
def test_a_changed_paragraph_is_read(tool, old, new, lines):
    text = edit(old, new)
    more = Counter(text.splitlines()) - Counter(OLD.splitlines())
    changed = [line for line in text.splitlines() if line.strip() and line in more]
    assert len(changed) == lines
    check_one_place(tool.run(text, OLD), text, *changed)


def move(text, line, after):
    rest = text.replace(f"{line}\n\n", "")
    assert rest != text and f"{after}\n\n" in rest
    return rest.replace(f"{after}\n\n", f"{after}\n\n{line}\n\n")


HIDES = "Its stripes are **very** dark. They hide it from my_big_lion here."


@pytest.mark.parametrize(
    "new",
    [
        pytest.param(OLD, id="nothing"),
        pytest.param(edit("zebra says", "zebra   says"), id="more spaces"),
        pytest.param(edit("zebra says", "zebra\tsays"), id="a tab"),
        pytest.param(edit("Its stripes", "  Its stripes"), id="spaces at the start of a line"),
        pytest.param(edit("lion here.", "lion here.  "), id="spaces at the end of a line"),
        pytest.param(edit("## Second", "#### Second"), id="another heading level"),
        pytest.param(edit("* Take the red", "- Take the red"), id="another list mark"),
        pytest.param(edit("2. Close", "3. Close"), id="another number of a list item"),
        pytest.param(edit("2. Close", "3\\. Close"), id="another number, as an exported page has it"),
        pytest.param(edit("**very**", "very"), id="bold taken away"),
        pytest.param(edit("says hello", "**says** hello"), id="bold added"),
        pytest.param(edit("*Edit it", "Edit it").replace("a change.*", "a change."), id="italics around escaped marks taken away"),
        pytest.param(edit("says hello", "says *hello*"), id="italics added"),
        pytest.param(edit("says hello", "says _hello_"), id="italics with _ added"),
        pytest.param(edit("Take the red box", "**Take the red box**"), id="a bold list item"),
        pytest.param(move(OLD, HIDES, "## Second zebra part"), id="moved to another section"),
        pytest.param(edit(f"{HIDES}\n\n", ""), id="deleted"),
        pytest.param(edit("| --- | --- |", "| :-- | ----- |"), id="a line without words"),
        pytest.param(edit("## Second", "---\n\n## Second"), id="a rule added"),
    ],
)
def test_without_a_changed_paragraph_no_reader_runs(tool, new):
    ran = tool.run(new, OLD)
    assert (ran.code, ran.counts, ran.calls, ran.logs) == (0, (0, 0, 0), [], [])


@pytest.mark.parametrize("old", [None, "", "\n \n"], ids=["no --old_file", "an empty one", "a blank one"])
def test_without_an_old_text_every_paragraph_is_changed(tool, old):
    ran = tool.run(OLD, old)
    lines = [line for line in OLD.splitlines() if any(letter.isalnum() for letter in line)]
    check_one_place(ran, OLD, *lines)


@pytest.mark.parametrize(
    ("in_old", "in_new", "changed"),
    [
        pytest.param(1, 2, 2, id="one more"),
        pytest.param(2, 3, 3, id="one more than two"),
        pytest.param(2, 1, 0, id="one fewer"),
        pytest.param(2, 2, 0, id="as many"),
    ],
)
def test_all_copies_of_a_paragraph_are_changed_if_there_are_more_than_before(tool, in_old, in_new, changed):
    def text(copies):
        made = []
        for number in range(4):
            made += [paragraph(10 * number + step) for step in range(1, GAP + 1)]
            if number < copies:
                made.append("Zebras" + " " * (number + 1) + "come back often.")  # copies differ only in their spaces
        return join(made)

    ran = tool.run(text(in_new), text(in_old))
    assert ran.counts[:2] == (changed, changed)
    assert sum(place.count("come back often.") for place in (ran.place_texts if changed else [])) == changed


# The header

ABOVE_A_RULE = "Parent: walrus__AA · Owner: walrus_manager · Status: #live\nRead to use: walrus_glossary\n\n---\n\n"
WITHOUT_A_RULE = "Owner: walrus_manager · Status: #live\n\n"
BODY = [paragraph(number) for number in range(4)]


@pytest.mark.parametrize("header", [ABOVE_A_RULE, WITHOUT_A_RULE], ids=["above a rule", "without a rule"])
def test_the_header_is_never_read(tool, header):
    changed_header = header.replace("walrus", "walrus_seal")
    ran = tool.run(changed_header + join(BODY), header + join(BODY))
    assert (ran.code, ran.counts, ran.calls) == (0, (0, 0, 0), [])
    ran = tool.run(changed_header + join(BODY), header + join(["It was different.", *BODY[1:]]))
    check_one_place(ran, join(BODY), BODY[0])
    assert find_paragraphs(ran.place_texts[0], BODY) == [0, 1]
    assert [text for text in (*ran.place_texts, *ran.briefs) if "walrus" in text] == []
    ran = tool.run(header)
    assert (ran.code, ran.counts, ran.calls) == (0, (0, 0, 0), [])


@pytest.mark.parametrize(
    "start",
    [
        "Here is what the walrus did today.\n\n---\n\n",
        "This walrus page is #edit\n\n---\n\n",
        "Owner: walrus_manager\n\n---\n\n",
        "Related: walrus_glossary\n\n",
    ],
    ids=["above a rule", "a tag alone", "an entry alone", "only related pages"],
)
def test_a_start_that_is_no_header_is_read(tool, start):
    ran = tool.run(start + join(BODY))
    check_one_place(ran, start + join(BODY), start.splitlines()[0], *BODY)


@pytest.mark.parametrize(("old", "new"), [("#live", "#live · #suggest"), ("Parent: walrus__AA", "Parent: seal__AA · #live")])
def test_a_short_header_is_never_read(tool, old, new):
    ran = tool.run(f"{new}\n\n{join(BODY)}", f"{old}\n\n{join(BODY)}")
    assert (ran.code, ran.counts, ran.calls) == (0, (0, 0, 0), [])


def test_words_that_stood_only_in_the_old_header_are_new(tool):
    line = "Read to use: walrus_glossary"
    ran = tool.run(join([*BODY, line]), ABOVE_A_RULE + join(BODY))
    check_one_place(ran, join([*BODY, line]), line)


# No changed paragraph is left out

TEN = [paragraph(number) for number in range(10)]


def check_places(ran, paragraphs, changed, places):
    """places has the numbers of the paragraphs that each place holds. Nothing else of the text is in the log or in a brief. Only the changed ones,
    given by number, are marked."""
    assert ran.counts[:2] == (len(changed), len(places))
    assert ran.marked(paragraphs) == [paragraphs[number] for number in changed]
    assert [find_paragraphs(text, paragraphs) for text in ran.place_texts] == places
    assert [text for text in ran.place_texts if sum(text in brief for brief in ran.briefs) != 1] == []
    in_briefs = {number for brief in ran.briefs for number in find_paragraphs(brief, paragraphs)}
    assert in_briefs == {number for place in places for number in place}


@pytest.mark.parametrize(
    ("changed", "places"),
    [
        pytest.param([4, 5], [[3, 4, 5, 6]], id="none between"),
        pytest.param([4, 6], [[3, 4, 5, 6, 7]], id="one between"),
        pytest.param([3, 6], [[2, 3, 4], [5, 6, 7]], id="two between"),
        pytest.param([2, 4, 6], [[1, 2, 3, 4, 5, 6, 7]], id="three with one between"),
        pytest.param([0], [[0, 1]], id="the first"),
        pytest.param([9], [[8, 9]], id="the last"),
        pytest.param([1, 8], [[0, 1, 2], [7, 8, 9]], id="far apart"),
    ],
)
def test_each_place_has_its_changed_paragraphs_and_their_neighbours(tool, changed, places):
    check_places(tool.run_changes(TEN, changed), TEN, changed, places)


def test_the_only_paragraph_is_a_place(tool):
    check_places(tool.run_changes(TEN[:1], [0]), TEN[:1], [0], [[0]])


def test_a_line_without_words_is_shown_but_is_no_neighbour(tool):
    row, code = "| Small lamp | 2 |", "run the lamp"
    lines = ["| Lamp name | Lamp size |", "| --- | --- |", row, "", "---", "", "```", code, "```", ""]
    text = join(TEN[:3]) + "\n" + "\n".join(lines) + "\n" + join(TEN[3:])
    ran = tool.run(text, text.replace(row, "| Tiny lamp | 2 |").replace(TEN[3], "It was different."))
    worded = [*TEN[:3], lines[0], row, code, *TEN[3:]]
    check_places(ran, worded, [4, 6], [[3, 4, 5, 6, 7]])
    assert "\n| --- | --- |\n" in ran.place_texts[0] and "\n---\n" in ran.place_texts[0]


def test_a_place_comes_with_the_nearest_heading_above_it(tool):
    headings = ["# Zebra one", "## Zebra two", "# Zebra three"]
    parts = [TEN[:3], TEN[3:6], TEN[6:9], [paragraph(20 + step) for step in range(3)]]
    code = "```\n# Zebra code\n```"
    text = [*parts[0], headings[0], *parts[1], headings[1], code, *parts[2], headings[2], *parts[3]]

    def headings_beside(number):
        ran = tool.run_changes(text, [text.index(paragraph(number))])
        assert ran.counts == (1, 1, 1)
        return [heading for heading in (*headings, "# Zebra code") if heading.lstrip("# ") in ran.briefs[0]]

    assert headings_beside(1) == []
    assert headings_beside(4) == headings[:1]
    assert headings_beside(7) == headings[1:2]
    assert headings_beside(21) == headings[2:]


# Sharing out


def own_paragraphs(brief, paragraphs):
    """The paragraphs of a brief without the one added above and the one below each of its runs of neighbours."""
    found = find_paragraphs(brief, paragraphs)
    assert found == sorted(found)
    own = []
    for number in found:
        starts = number - 1 not in found and number > 0
        ends = number + 1 not in found and number < len(paragraphs) - 1
        if not starts and not ends:
            own.append(number)
    return own


def check_sharing(ran, paragraphs, changed):
    """Each changed paragraph is the own one of exactly one reader, and marked only there, in the text's order. No reader has more than 400 words of its
    own."""
    shares = sorted(own_paragraphs(brief, paragraphs) for brief in ran.briefs)
    assert [number for share in shares for number in share] == changed
    for share in shares:
        assert len(share) == 1 or sum(len(paragraphs[number].split()) for number in share) <= 400
    assert ran["changed_paragraphs"] == len(changed) and ran["readers"] == len(ran.briefs) == len(ran.calls)
    assert ran.marked(paragraphs) == [paragraphs[number] for number in changed]
    in_log = [find_paragraphs(text, paragraphs) for text in ran.place_texts]
    assert in_log == sorted(in_log) and set(changed) <= {number for place in in_log for number in place}
    assert [text for text in ran.place_texts if sum(text in brief for brief in ran.briefs) != 1] == []
    return shares


def spread(*places):
    """A text with these places far enough apart, each given by the word counts of its paragraphs, and the numbers of its changed paragraphs."""
    paragraphs, changed = [], []
    for sizes in places:
        paragraphs += [paragraph(len(paragraphs) + step) for step in range(GAP)]
        for size in sizes:
            changed.append(len(paragraphs))
            paragraphs.append(paragraph(len(paragraphs), size))
    return paragraphs + [paragraph(len(paragraphs) + step) for step in range(GAP)], changed


@pytest.mark.parametrize(
    ("places", "sizes"),
    [
        pytest.param([[200], [200]], [2], id="400 words"),
        pytest.param([[200], [201]], [1, 1], id="401 words"),
        pytest.param([[150]] * 7, [2, 2, 2, 1], id="many small places"),
        pytest.param([[200, 200]], [2], id="a place of 400 words"),
        pytest.param([[200, 201]], [1, 1], id="a place of 401 words"),
        pytest.param([[30], [600], [30]], [1, 1, 1], id="one long paragraph"),
        pytest.param([[300, 600, 300]], [1, 1, 1], id="a long paragraph inside a place"),
    ],
)
def test_places_are_shared_out_by_their_words(tool, places, sizes):
    paragraphs, changed = spread(*places)
    ran = tool.run_changes(paragraphs, changed)
    assert ran.code == 0 and ran["places"] == len(places)
    assert [len(share) for share in check_sharing(ran, paragraphs, changed)] == sizes


@pytest.mark.parametrize("places", [[[100] * 12], [[50], [100] * 12, [50]]], ids=["alone", "between two short ones"])
def test_a_long_place_is_split_and_nothing_of_it_is_lost(tool, places):
    paragraphs, changed = spread(*places)
    ran = tool.run_changes(paragraphs, changed)
    assert ran.code == 0 and ran["places"] == len(places) and ran["readers"] >= 3
    check_sharing(ran, paragraphs, changed)


def test_a_part_of_a_split_place_goes_from_its_first_changed_paragraph_to_its_last(tool):
    """An unchanged paragraph at the cut is the one below in the first part, and the one above in the second."""
    sizes = [8, 8, 86, 6, 373, 8, 8]
    paragraphs = [paragraph(number, size) for number, size in enumerate(sizes)]
    ran = tool.run_changes(paragraphs, [2, 4])
    assert ran.counts == (2, 1, 2)
    assert [find_paragraphs(text, paragraphs) for text in ran.place_texts] == [[1, 2, 3], [3, 4, 5]]
    assert sorted(find_paragraphs(brief, paragraphs) for brief in ran.briefs) == [[1, 2, 3], [3, 4, 5]]
    assert ran.marked(paragraphs) == [paragraphs[2], paragraphs[4]]


def test_each_part_of_a_split_place_comes_with_its_own_heading(tool):
    paragraphs = [paragraph(number, 100) for number in range(10)]
    text = ["# Zebra one", *paragraphs[:5], "## Zebra two", *paragraphs[5:]]
    ran = tool.run_changes(text, [number for number, one in enumerate(text) if one in paragraphs])
    assert ran.code == 0 and ran.counts[:2] == (10, 1) and ran["readers"] >= 3
    for brief in ran.briefs:
        first = find_paragraphs(brief, paragraphs)[0]  # one above the first changed paragraph of its own, or that one below a heading
        assert "Zebra two" in brief if first >= 4 else "Zebra one" in brief
        assert first < 4 or "Zebra one" not in brief


@pytest.mark.parametrize("failing", [False, True], ids=["all answer", "one of the first fails twice"])
def test_at_most_ten_readers_run_at_the_same_time_and_the_others_wait(tool, failing):
    paragraphs, changed = spread(*[[250]] * 25)
    pause = threading.Event()

    def answer(brief, start):
        pause.wait(0.03)
        fails = failing and paragraphs[changed[2]] in brief
        return {"output_state": "error", "reasons": ["claude did not answer"]} if fails else answered()

    tool.answer = answer
    ran = tool.run_changes(paragraphs, changed)
    assert ran.code == (2 if failing else 0) and ran.counts == (25, 25, 25)
    assert len(ran.calls) == 25 + failing and tool.most_running <= 10
    assert sorted(own_paragraphs(brief, paragraphs) for brief in ran.briefs) == [[number] for number in changed]
