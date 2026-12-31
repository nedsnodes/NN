"""Tests of least_useful_lines_cut (prose_review__contract, section 9): what it takes off a page, what it must leave there, and which pages it leaves alone."""

import json
import re
from datetime import timedelta
from functools import partial

import pytest

from nn.pinfo.prose_review.least_useful_lines_cut.tests.least_useful_lines_cut_fakes__common import (
    ACCOUNTS_UNREAD,
    CHECKER,
    CUTTER,
    FILLER_WORDS,
    HISTORY_UNREAD,
    JOB_WRITER,
    JUDGE,
    NO_CUTS_FIELD,
    NOW,
    READER_FAILS,
    SORTER,
    WORKER,
    Trial,
    cut,
    shape,
    without,
)
from nn.pinfo.prose_review.tests.kept_cases__common import keep_cases

FIRST, SECOND = "red_walrus__runbook", "red_lizard__runbook"
SAID_TWICE = "Feed the herd early and late."
SAID = "They get their meals at dawn and at dusk"  # the quote for it
QUOTED = {"verdict": "said", "quote": SAID}
OF_USER = {"user_changed_at": NOW - timedelta(weeks=3)}  # what makes a page one of the user
GOOD = "Check your work before you report it."
HISTORY = "This rule came about after the spring flood."
HISTORY_TOO = "In those days the pool had no fence."
GATE = ("The gate is closed at night.", "The gate is also closed on Sundays.")
SHORTER_GATE = "The gate is closed at night and on Sundays."
LINES = [
    f"The keeper opens the pool. {SAID_TWICE} The water must be cold.",
    f"{SAID}. They like it.",
    f"Write a report each evening. {GOOD} Give it to the head keeper.",
    f"Nobody swims alone. {HISTORY} Look before you jump. {HISTORY_TOO} Keep your shoes on.",
    f"The fence is high. {' '.join(GATE)} Keep the key with you.",
]
CUTS = [cut(SAID_TWICE, reason="elsewhere", quote=SAID), cut(GOOD), cut(HISTORY, HISTORY_TOO, reason="history"), cut(*GATE, new=SHORTER_GATE, reason="anyway")]
CUT_WORDS = {
    SAID_TWICE: ("", "elsewhere"),
    GOOD: ("", "anyway"),
    HISTORY: ("", "history"),
    HISTORY_TOO: ("", "history"),
    " ".join(GATE): (SHORTER_GATE, "anyway"),
}


def needed(*lists):
    """The lists of cuts that the test kept out, from the output or passes.jsonl: the old words of each cut with its new ones, job, point and harm."""
    for one in lists:
        assert all(set(entry) == {"cut", "now", "job", "point", "harm"} for entry in one)
    first, *others = [[(" ".join(e["cut"].split()), e["now"].strip(), e["job"], e["point"], e["harm"]) for e in one] for one in lists]
    assert all(other == first for other in others)
    return first


def kept_out(trials):
    """What needed gives for deletions that the test kept out, from their old words and their trials."""
    return [(old, "", trial.job, trial.point, None if trial.left_out_by in (JOB_WRITER, SORTER) else trial.harm) for old, trial in trials.items()]


# One ordinary run


def test_an_ordinary_run_and_its_dry_run(world):
    """The dry run comes first and changes nothing. One of the cuts deletes two sentences that stand apart, which count as two. Puffin is a page of the user.
    The page of red_walrus has one more cut, which the test of each cut keeps out."""
    red, puffin = "red_walrus__runbook", "red_puffin__runbook"
    blue, short = "blue_lizard__notes", "short_ferret__notes"
    for title, more in {red: {}, puffin: OF_USER, blue: {"owner": "blue_manager"}, short: {"sentences": 80}}.items():
        world.add_page(title, *LINES, **more)
        world.cuts[title] = CUTS
    world.verdicts = dict.fromkeys(CUT_WORDS, QUOTED)
    world.cuts[red] = [*CUTS, cut("Give it to the head keeper.")]
    world.trials = {red: {"Give it to the head keeper.": Trial(verdict="not_met")}}
    before = {title: page.text for title, page in world.pages.items()}
    assert 800 < len(before[short].split()) < 1000 < len(before[red].split())
    code, planned = world.command("run", "--dry_run")
    assert (code, planned["output_state"]) == (0, "planned") and world.messages == []
    assert {title: page.shown() for title, page in world.pages.items()} == before
    assert not world.passes.exists() and not world.cut_lines.exists() and all("--dry-run" in options for _, options in world.applied)
    assert {page["page"]: needed(page["needed"]) for page in planned["pages"]} == {red: kept_out(world.trials[red]), puffin: [], blue: []}

    code, result = world.command("run")
    assert (code, result["output_state"]) == (0, "cut") and {title for title, _ in world.starts} == {red, puffin, blue}
    after = {title: without(text, *((old, new) for old, (new, _) in CUT_WORDS.items())) for title, text in before.items()} | {short: before[short]}
    assert {title: shape(page.shown()) for title, page in world.pages.items()} == {title: shape(text) for title, text in after.items()}
    assert world.pages[puffin].text == before[puffin] and not any(world.pages[title].suggested for title in (red, blue, short))
    pages = {page["page"]: page for page in result["pages"]}
    assert set(pages) == {red, puffin, blue}
    assert {page["page"]: sorted(one["cut"] for one in page["cuts"]) for page in planned["pages"]} == {
        title: sorted(one["cut"] for one in page["cuts"]) for title, page in pages.items()
    }
    for title, page in pages.items():
        assert (page["words_before"], page["words_after"], page["refused"]) == (len(before[title].split()), len(after[title].split()), 0)
        assert {" ".join(one["cut"].split()): one["now"].strip() for one in page["cuts"]} == {old: new for old, (new, _) in CUT_WORDS.items()}
        [one_pass] = [line for line in world.lines(world.passes) if line["page"] == title]
        assert one_pass["text_after"].strip() == world.pages[title].shown().strip()
        assert needed(page["needed"], one_pass["needed"]) == (kept_out(world.trials[red]) if title == red else [])
        assert (one_pass["words_before"], one_pass["words_after"]) == (page["words_before"], page["words_after"])
        lines = [line for line in world.lines(world.cut_lines) if line["page"] == title]
        assert {" ".join(line["cut"].split()): (line["now"].strip(), line["reason"]) for line in lines} == CUT_WORDS and len(lines) == len(CUT_WORDS)
        assert all(line["words"] == len(line["cut"].split()) - len(line["now"].split()) for line in lines)
        assert {line["status"] for line in lines} == {"suggested" if title == puffin else "applied"}
        for line in lines if title == puffin else []:
            [suggestion] = line["suggestion_ids"]
            assert line["cut"].strip() in world.pages[puffin].suggested[suggestion][0]
    messages = dict(world.messages)
    assert len(world.messages) == 2 and set(messages) == {"red_manager", "blue_manager"}
    assert [[title for title in world.pages if title in messages[owner]] for owner in ("red_manager", "blue_manager")] == [[red, puffin], [blue]]
    for text in messages.values():
        assert "cut_lines.jsonl" in text and re.search(r"(?i)\bwrit", text)
    lines = [line for text in messages.values() for line in text.splitlines()]
    assert {title for title in pages for line in lines if title in line and "suggest" in line} == {puffin}


def test_a_message_that_could_not_be_sent_arrives_once_in_a_later_run(world):
    page = world.add_page(FIRST, *LINES)
    world.cuts[FIRST] = [cut(GOOD)]
    world.send_fails = True
    code, result = world.command("run")
    assert (code, result["output_state"], world.messages) == (2, "error", []) and GOOD not in page.text
    world.send_fails = False
    code, result = world.run_later()
    [(owner, message)] = world.messages
    assert (code, result["output_state"], owner) == (0, "nothing_cut", "red_manager") and FIRST in message and "cut_lines.jsonl" in message
    world.run_later()
    assert world.messages == []


def test_who_gets_the_message_if_the_owner_is_nn_leader_or_no_agent(world):
    owners = {"leaders_walrus__runbook": "nn-leader", "strangers_walrus__runbook": "gone_manager", "nobodys_walrus__runbook": None}
    for title, owner in owners.items():
        world.add_page(title, *LINES, owner=owner)
        world.cuts[title] = [cut(GOOD)]
    assert world.command("run")[1]["output_state"] == "cut"
    messages = dict(world.messages)
    assert len(world.messages) == 2 and set(messages) == {"agent_systems_manager", "pinfo_manager"}
    assert [[title for title in owners if title in messages[agent]] for agent in ("agent_systems_manager", "pinfo_manager")] == [[*owners][:1], [*owners][1:]]


@pytest.mark.parametrize(
    ("answer", "gone"),
    [
        pytest.param({"refuses": GOOD}, [SAID_TWICE, HISTORY], id="one cut is refused"),
        pytest.param({"unclear_write": "written"}, [SAID_TWICE, GOOD, HISTORY], id="exit 2 after it wrote the cuts"),
        pytest.param({"unclear_write": "not written"}, [], id="exit 2 without a change"),
    ],
)
def test_only_the_cuts_that_nn_gdocs_made_count(world, answer, gone):
    page = world.add_page("red_walrus__runbook", *LINES, **answer)
    before = page.text
    world.cuts[page.title] = [cut(SAID_TWICE, reason="elsewhere", quote=SAID), cut(GOOD), cut(HISTORY, reason="history")]
    code, result = world.command("run")
    assert (code, result["output_state"]) == ((0, "cut") if gone else (2, "error")) and shape(page.text) == shape(without(before, *gone))
    assert sorted(world.cut_words(page.title)) == sorted(gone) and len(world.lines(world.passes)) == len(world.messages) == bool(gone)
    assert [(shown["page"], shown["refused"]) for shown in result["pages"]] == ([(page.title, 3 - len(gone))] if gone else [])


# Which cuts are refused

CODE = "```\nwalrus wash all pools today\n```"
GOOGLES_CODE = "walrus feed all pools at noon"  # a line in a code block of Google Docs, which has no marks in the text
ROW = "| north pool | the old keeper |"
FIRST_OF_ITEM = "Count the animals."
ELSEWHERE_FACT, PAIR = "The count is in walrus_count every night.", ("Fish is cold.", "Fish is wet.")
AMOUNT = "The herd once waited 90 minutes for its fish."
MADE_UP = "The moon is made of old green cheese"
BOOTS = "Keepers wear boots in the rain."
HAT, UNDER_COMMENT = "The keeper's hat hangs by the door.", "keeper's hat hangs"
PATH, PATH_TOO = "The list lies in /srv/herd/list.txt these days.", "Put the new names into /srv/herd/list.txt too."
FISH_LIST = "The fish list lies in /srv/herd/fish.txt today."
SPECIAL = [
    f"Write a report each evening. {GOOD} Give it to the head keeper.",
    f"{SAID}. They like it.",
    "### Where the herd sleeps",
    CODE,
    f"| Pool | Keeper |\n| --- | --- |\n{ROW}",
    f"1. Open the gate slowly.\n2. {FIRST_OF_ITEM} Nobody likes this part of the day.",
    "- When to read this: before the herd moves.\n- Who does it: the keeper on duty.\n- Done when: the pool is empty.",
    "The door is locked. The password is with the night keeper. Ask before you go in.",
    f"Buy it fresh. {' '.join(PAIR)} Throw away the rest.",
    "The ice is thick. Nobody walks there. The ice is loud.",
    "Go to bed in time. The day ends early.\nThe day starts late. Bring your own tea.",
    f"Come at dawn. {SAID_TWICE} Leave at dusk.",
    "Wear warm socks. Start the wash with walrus_wash_start each morning. Do not hurry.",
    "Mind the step. Give it the option --cold_water each time. Hold the rail.",
    "Bring a map. The plan is in /srv/herd/plan.txt as always. Fold it well.",
    "Take a seat. Wait 45 minutes before you feed them again. Read a book.",
    f"Take a pen. {ELSEWHERE_FACT} It is a long list.",
    "Do not add it up. The file walrus_count is for the head keeper.",
    f"Sit down first. {AMOUNT} They were not happy.",
    f"Take a hat. {BOOTS} The hat is green.",
    "Walk slowly. Set the wash to `bubbles` at noon. Smile.",
    "Sing a song. The way to feed them is in [[Swimming plan]] for now. Clap.",
    "Look at the screen. The wash ends with exit 3. Turn it off.",
    f"Come in. {HAT} Shut the door.",
    f"Get some paper. {PATH} Sharpen a pencil.",
    f"Close the book. {PATH_TOO} Go home.",
    f"Dry your hands. {FISH_LIST} Hang up the towel.",
    "Bring a basket. Pay $20 for the fish at the market. Say thank you.",
    GOOGLES_CODE,
    "Fill the tub. Start the pump with --water=cold on Mondays. Wait for it.",
    "Take --water=hot in the winter.",
    "Watch the clock. Allow 4 long runs a day. Bring them back.",
    "Keep it short. Send at most 3 messages a day. Sign them all.",
    "Ring the bell. Start the feeder with --food fish on Mondays. Step back.",
    "Take --food corn in the winter.",
    "Open the box. The rules of the herd are in .config/rules.json here. Close it.",
    "Lift the lid. The rules of the pool are in config/rules.json here. Drop it.",
    "Roll the barrel. The songs are in herd/songs.md for now. Stop it.",
    "Tune the harp. Look for herd/songs.md first. Hum along.",
]


def elsewhere(*old, quote=SAID):
    return cut(*old, reason="elsewhere", quote=quote)


@pytest.mark.parametrize(
    ("wanted", "verdict", "goes"),
    [
        pytest.param(cut("### Where the herd sleeps"), {}, False, id="a heading"),
        pytest.param(cut(CODE), {}, False, id="code"),
        pytest.param(cut(GOOGLES_CODE), {}, False, id="code in a code block of Google Docs"),
        pytest.param(cut(ROW), {}, False, id="a table row"),
        pytest.param(cut("Read to change: [[herd__HLD]]"), {}, False, id="the header"),
        pytest.param(cut("Open the gate slowly."), {}, False, id="a whole numbered item"),
        pytest.param(cut("When to read this: before the herd moves."), {}, False, id="When to read this"),
        pytest.param(cut("Who does it: the keeper on duty."), {}, False, id="Who does it"),
        pytest.param(cut("Done when: the pool is empty."), {}, False, id="Done when"),
        pytest.param(cut("The password is with the night keeper."), {}, False, id="password"),
        pytest.param(cut(*PAIR, new="Fish is cold and very wet."), {}, False, id="joined, and as long as before"),
        pytest.param(cut("The ice is thick.", "The ice is loud.", new="The ice is thick and loud."), {}, False, id="joined over a unit between them"),
        pytest.param(cut("The day ends early.", "The day starts late.", new="The day is short."), {}, False, id="joined over two paragraphs"),
        pytest.param(cut(BOOTS, reason="never"), {}, False, id="the reason never"),
        pytest.param(elsewhere(SAID_TWICE, quote=None), {}, False, id="elsewhere without a quote"),
        pytest.param(elsewhere(SAID_TWICE, quote="meals at dawn"), {}, False, id="elsewhere with a quote of 3 words"),
        pytest.param(elsewhere(SAID_TWICE, quote=MADE_UP), {}, False, id="elsewhere with a quote that stands nowhere"),
        pytest.param(elsewhere(SAID_TWICE, quote="your work before you report it"), {}, False, id="elsewhere with a quote from another cut"),
        pytest.param(cut("Start the wash with walrus_wash_start each morning."), {}, False, id="anyway, with a name"),
        pytest.param(elsewhere("Give it the option --cold_water each time."), {}, False, id="elsewhere, with an option"),
        pytest.param(cut("Start the pump with --water=cold on Mondays."), {}, False, id="anyway, with an option that has another value elsewhere"),
        pytest.param(cut("Start the feeder with --food fish on Mondays."), {}, False, id="anyway, with an option whose value stands behind a space"),
        pytest.param(cut("The plan is in /srv/herd/plan.txt as always."), {}, False, id="anyway, with a path"),
        pytest.param(elsewhere("Wait 45 minutes before you feed them again."), {}, False, id="elsewhere, with an amount"),
        pytest.param(cut("Allow 4 long runs a day."), {}, False, id="anyway, with an amount that has a word before its unit"),
        pytest.param(cut("Send at most 3 messages a day."), {}, False, id="anyway, with a limit"),
        pytest.param(cut("Pay $20 for the fish at the market."), {}, False, id="anyway, with an amount of money"),
        pytest.param(cut("Set the wash to `bubbles` at noon."), {}, False, id="anyway, with text in backticks"),
        pytest.param(elsewhere("The way to feed them is in [[Swimming plan]] for now."), {}, False, id="elsewhere, with a doc link"),
        pytest.param(cut("The wash ends with exit 3."), {}, False, id="anyway, with exit and a number"),
        pytest.param(cut(HAT), {}, False, id="words of an open comment"),
        pytest.param([elsewhere(f"{SAID}.", quote=SAID_TWICE), elsewhere(SAID_TWICE)], {}, False, id="two that quote each other"),
        pytest.param([cut(PATH_TOO), cut(PATH)], {}, False, id="two with the same path"),
        pytest.param([cut(*PAIR, new="Read /srv/herd/fish.txt."), cut(FISH_LIST)], {}, False, id="anyway, with a path that another cut joins in"),
        pytest.param(cut("The rules of the herd are in .config/rules.json here."), {}, False, id="anyway, with a path that has another folder elsewhere"),
        pytest.param(cut("The songs are in herd/songs.md for now."), {}, True, id="anyway, with a relative path that stands elsewhere too"),
        pytest.param(cut(ELSEWHERE_FACT), {}, True, id="anyway, with a name that stands elsewhere too"),
        pytest.param(cut(AMOUNT, reason="history"), {}, True, id="history, with an amount"),
        pytest.param(cut(FIRST_OF_ITEM), {}, True, id="the first of the two sentences of a numbered item"),
        pytest.param(cut(BOOTS), {"verdict": "lost", "quote": None}, False, id="lost"),
        pytest.param(cut(BOOTS), {"verdict": "said", "quote": None}, False, id="said without a quote"),
        pytest.param(cut(BOOTS), {"verdict": "said", "quote": "meals at dawn"}, False, id="said with a quote of 3 words"),
        pytest.param(cut(BOOTS), {"verdict": "said", "quote": MADE_UP}, False, id="said with a quote that stands nowhere"),
        pytest.param(cut(BOOTS), {"verdict": "said", "quote": "your work before you report it"}, False, id="said with a quote from another cut"),
        pytest.param(cut(BOOTS), None, False, id="no verdict"),
    ],
)
def test_which_cuts_are_refused(world, wanted, verdict, goes):
    """Beside a good cut, which always goes. If two are wanted, the second depends on the first, which goes too. Where they depend on each other, the first
    in the answer is the lower one on the page.
    The second reader calls every cut needless that has no other verdict here."""
    page = world.add_page("red_walrus__runbook", *SPECIAL, comments=[UNDER_COMMENT], googles_code=[GOOGLES_CODE])
    before = page.text
    *others, wanted = wanted if isinstance(wanted, list) else [wanted]
    world.cuts[page.title] = [cut(GOOD), *others, wanted]
    if verdict != {}:
        world.verdicts = {wanted["old"][0]: verdict}
    code, result = world.command("run")
    [shown] = result["pages"]
    assert world.not_offered == [] and (code, result["output_state"], shown["refused"]) == (0, "cut", 0 if goes else 1)
    gone = {GOOD: ""} | {" ".join(one["old"]): one["joined"] or "" for one in [*others, *([wanted] if goes else [])]}
    assert shape(page.text) == shape(without(before, *gone.items())) and sorted(world.cut_words(page.title)) == sorted(gone)


def test_of_two_copies_of_a_sentence_only_the_one_that_was_cut_goes(world):
    twice = "Sweep the yard every single morning."
    page = world.add_page(FIRST, f"Open the shed. {twice} Close it.", f"Take the rake. {twice} Put it back.")
    before = page.text
    world.cuts[FIRST] = [cut(twice, reason="elsewhere", quote=twice, copy=2)]
    assert world.command("run")[1]["output_state"] == "cut"
    assert shape(page.text) == shape(without(before, (f"rake. {twice} Put", "rake. Put"))) and world.cut_words(FIRST) == [twice]


# When a reader fails, nothing changes

OTHER_CHANGE = "Another agent wrote this meanwhile.\n"


@pytest.mark.parametrize(
    ("kind", "failure"),
    [
        pytest.param(CUTTER, READER_FAILS, id="the first reader fails"),
        pytest.param(CUTTER, NO_CUTS_FIELD, id="the first reader's answer can't be used"),
        pytest.param(CHECKER, READER_FAILS, id="the second reader fails"),
        pytest.param(CHECKER, NO_CUTS_FIELD, id="the second reader's answer can't be used"),
        pytest.param(JOB_WRITER, READER_FAILS, id="the job writer fails"),
        pytest.param(WORKER, lambda answers: answers * 2, id="the worker names a job twice"),
        pytest.param(JUDGE, lambda verdicts: [*verdicts, {"job": 99, "verdict": "met"}], id="the judge names a job that it didn't get"),
        pytest.param(CHECKER, None, id="the page has changed meanwhile"),
    ],
)
def test_a_page_whose_reader_fails_stays_as_it_was_and_is_cut_in_a_later_run(world, kind, failure):
    """A page that failed waits 20 hours, one that only changed doesn't."""
    first, second = (world.add_page(title, *LINES) for title in (FIRST, SECOND))
    world.cuts = {FIRST: [cut(GOOD)], SECOND: [cut(GOOD)]}
    world.trials = {FIRST: {GOOD: Trial()}, SECOND: {GOOD: Trial()}}
    if failure:
        world.failures = {(FIRST, kind): failure}
    else:
        world.while_checking = {FIRST: lambda: first.change(world.now, first.text + OTHER_CHANGE)}
    before = first.text + ("" if failure else OTHER_CHANGE)
    code, result = world.command("run")
    assert (code, result["output_state"]) == (0, "cut") and first.text == before and GOOD not in second.text
    assert [page["page"] for page in result["pages"]] == [SECOND] and FIRST in " ".join(result["warnings"])
    assert [line["page"] for file in (world.passes, world.cut_lines) for line in world.lines(file)] == [SECOND, SECOND]
    [(_, message)] = world.messages
    assert SECOND in message and FIRST not in message
    world.failures, world.while_checking = {}, {}
    code, result = world.run_later(hours=21 if failure else 2)
    assert (code, result["output_state"]) == (0, "cut") and shape(first.text) == shape(without(before, GOOD))
    assert [page["page"] for page in result["pages"]] == [FIRST]


@pytest.mark.parametrize("readers_fail", [True, False], ids=["the readers fail", "somebody changes both pages"])
def test_a_run_in_which_no_page_can_be_cut_changes_nothing(world, readers_fail):
    """It is an error only if something failed."""
    pages = [world.add_page(title, *LINES) for title in (FIRST, SECOND)]
    world.cuts = {FIRST: [cut(GOOD)], SECOND: [cut(GOOD)]}
    before = [page.text + ("" if readers_fail else OTHER_CHANGE) for page in pages]
    if readers_fail:
        world.failures = {(FIRST, CUTTER): READER_FAILS, (SECOND, CHECKER): READER_FAILS}
    else:
        world.while_checking = {page.title: partial(page.change, world.now, page.text + OTHER_CHANGE) for page in pages}
    code, result = world.command("run")
    assert (code, result["output_state"]) == ((2, "error") if readers_fail else (0, "nothing_cut")) and [page.text for page in pages] == before
    assert world.lines(world.passes) == world.lines(world.cut_lines) == world.messages == []


# The test of each cut: a cut is made only if an agent that reads the page without the words still does its job right

SENTENCES = [
    f"Say hello to {name} first." for name in ("Ada", "Ben", "Cleo", "Dan", "Eve", "Finn", "Gus", "Hal", "Ida", "Jon", "Kit", "Lea", "Mia", "Ned", "Oda", "Pia")
]
KINDS = ["calm", "quiet", "gentle", "friendly", "patient", "careful", "honest", "cheerful", "modest", "clever", "humble", "polite"]
KEEPERS = [f"A good {' '.join(KINDS[:count])} keeper waits here." for count in range(1, 13)]  # from 6 to 17 words


def test_only_a_cut_that_passes_its_test_is_made(world):
    """The 17 cuts, in the order of the page, need two calls of the job writer. The first two are neighbors. One more cut is lost by the second reader."""
    lost, joined = "Wave to the last boat.", " ".join(GATE)
    names = iter(SENTENCES)
    trials = {
        next(names): Trial(),
        next(names): Trial(verdict="not_met"),
        next(names): Trial(verdict="not_met", harm="slower"),
        next(names): Trial(left_out_by=JOB_WRITER),
        next(names): Trial(left_out_by=WORKER),
        next(names): Trial(left_out_by=JUDGE),
        next(names): Trial(verdict="perhaps"),
        next(names): Trial(verdict="not_met", left_out_by=SORTER),
        next(names): None,  # no job needs it
        joined: Trial(),
        next(names): Trial(verdict="not_met", ordinary="no", harm=None),
        next(names): Trial(verdict="not_met", harm="none"),
        **{next(names): Trial() for _ in range(5)},
    }
    stays = {old: trials[old] for old in [*trials][1:8]}
    lines = [f"Look up. {' '.join([*trials][:2])} Look down."]
    lines += [f"Look up. {old} Look down." for old in [*trials][2:]]
    page = world.add_page(FIRST, *lines, f"Go home. {lost} Sleep well.")
    before = page.text
    of_joined = {joined: cut(*GATE, new=SHORTER_GATE)}
    world.cuts[FIRST] = [of_joined.get(old) or cut(old) for old in [lost, *reversed(trials)]]
    world.verdicts = {lost: {"verdict": "lost", "quote": None}}
    world.trials[FIRST] = {old: trial for old, trial in trials.items() if trial}
    code, result = world.command("run")

    assert len(trials) == 17 and (code, result["output_state"]) == (0, "cut")
    made = [old for old in trials if old not in stays]
    assert shape(page.text) == shape(without(before, *((old, SHORTER_GATE if old == joined else "") for old in made)))
    assert sorted(world.cut_words(FIRST)) == sorted(made)
    [shown], [one_pass] = result["pages"], world.lines(world.passes)
    assert needed(shown["needed"], one_pass["needed"]) == kept_out(stays) and shown["refused"] == 1 and FIRST in " ".join(result["warnings"])

    given = {kind: [text for one, text in world.given if one == kind] for kind in (JOB_WRITER, WORKER, JUDGE, SORTER)}
    units = [unit for old in trials for unit in (GATE if old == joined else [old])]
    tried = {old: trial for old, trial in trials.items() if trial and trial.job}
    assert len(given[JOB_WRITER]) == 2
    for text in given[JOB_WRITER]:  # the page, and below it all cuts, also those of the other call: two cuts can say the same
        assert text.count(lost) == 1 and [unit for unit in units if text.count(unit) < 2] == [] and SHORTER_GATE in text
    for text in given[WORKER]:
        assert not [unit for unit in units if unit in text] and lost in text and SHORTER_GATE in text and FILLER_WORDS in text
        assert not [trial for trial in tried.values() if trial.point in text] and sum(trial.job in text for trial in tried.values()) <= 5
    judged = [old for old, trial in tried.items() if any(trial.job in text for text in given[JUDGE])]
    assert judged == [old for old, trial in tried.items() if trial.left_out_by != WORKER]
    for text in given[JUDGE]:
        assert not [unit for unit in units if unit in text] and FILLER_WORDS not in text
        assert all(trial.point in text and trial.answer in text for trial in tried.values() if trial.job in text)
    sorted_cuts = [old for old in trials if any(old in text for text in given[SORTER])]
    assert sorted_cuts == [old for old, trial in tried.items() if trial.verdict != "met" or trial.left_out_by]


def test_on_a_page_that_says_why_a_cut_that_fails_its_test_is_never_made(world):
    """The sorter isn't asked there. A later pass offers only the unit again for which there was no job. If the job writer then leaves it out again, its
    list is empty, which is no failure."""
    page = world.add_page("red_walrus__HLD", *LINES)
    before = page.text
    met, no_job, not_met, left_out = GOOD, HISTORY, HISTORY_TOO, SAID_TWICE
    world.cuts[page.title] = [cut(old) for old in (met, no_job, not_met, left_out)]
    trials = {left_out: Trial(left_out_by=JOB_WRITER), not_met: Trial(verdict="not_met")}  # in the order of the page
    world.trials[page.title] = {met: Trial(), **trials}
    code, result = world.command("run")
    assert (code, result["output_state"]) == (0, "cut") and shape(page.text) == shape(without(before, met, no_job))
    assert page.title not in " ".join(result["warnings"])
    [shown] = result["pages"]
    assert needed(shown["needed"]) == [(old, "", trial.job, trial.point, None) for old, trial in trials.items()]
    assert SORTER not in {kind for _, kind in world.starts}

    before, world.now = page.text, world.now + timedelta(hours=2)
    world.cuts[page.title] = [cut(not_met), cut(left_out)]
    world.trials[page.title] = {left_out: Trial(left_out_by=JOB_WRITER)}
    code, result = world.command("run", "--page", page.title)
    assert (code, result["output_state"], page.text, len(world.lines(world.passes))) == (0, "nothing_cut", before, 2)
    assert needed(result["pages"][0]["needed"], world.lines(world.passes)[1]["needed"]) == [(left_out, "", None, None, None)]

    world.add_share(page.title, 12, NEW_TEN)
    before = page.text
    world.trials[page.title] = {not_met: Trial(), left_out: Trial()}
    code, result = world.run_later()
    assert (code, result["output_state"]) == (0, "cut") and shape(page.text) == shape(without(before, left_out))


@pytest.mark.parametrize(
    ("failure", "of_user_too"),
    [(READER_FAILS, True), (lambda cuts: [], True), (READER_FAILS, False)],
    ids=["it fails on both pages", "its answers are empty on both pages", "it fails on one page"],
)
def test_without_the_sorter_no_cut_is_made_that_failed_its_test(world, failure, of_user_too):
    """The other cuts are made. A page is read again only a day later, and once it has new words. So is the page of the user, although a cut was left
    for later there, because its pass made no suggestion."""
    ordinary = world.add_page(FIRST, *LINES)
    of_user = world.add_page("red_puffin__runbook", *LINES, *[f"Look up. {keeper} Look down." for keeper in KEEPERS[:11]], **OF_USER)
    design = world.add_page("red_walrus__HLD", *LINES)
    before = {page.title: page.text for page in (ordinary, of_user, design)}
    chosen = KEEPERS[1:11]  # the ten that save the most words
    world.cuts = {ordinary.title: [cut(GOOD), cut(HISTORY)], of_user.title: [cut(keeper) for keeper in KEEPERS[:11]], design.title: [cut(GOOD)]}
    world.verdicts = {"keeper waits here": QUOTED}
    failing = {ordinary.title: {HISTORY: Trial(verdict="not_met")}, of_user.title: {keeper: Trial(verdict="not_met") for keeper in chosen}}
    world.trials = {ordinary.title: {GOOD: Trial(), **failing[ordinary.title]}, of_user.title: failing[of_user.title], design.title: {GOOD: Trial()}}
    world.failures = {(title, SORTER): failure for title in (ordinary.title, *([of_user.title] if of_user_too else []))}
    code, result = world.command("run")
    assert (code, result["output_state"]) == ((2, "error") if of_user_too else (0, "cut"))
    warned = " ".join(result["warnings"])
    assert ordinary.title in warned and (of_user.title in warned) == of_user_too
    assert shape(ordinary.text) == shape(without(before[ordinary.title], GOOD)) and shape(design.text) == shape(without(before[design.title], GOOD))
    assert of_user.shown() == before[of_user.title]
    passes = {line["page"]: line for line in world.lines(world.passes)}
    assert set(passes) == set(before) and [" ".join(words.split()) for words in passes[of_user.title]["left_over"]] == KEEPERS[:1]
    for title, trials in failing.items():
        harm = None if title == ordinary.title or of_user_too else "wrong"
        assert needed(passes[title]["needed"]) == [(old, "", trial.job, trial.point, harm) for old, trial in trials.items()]
    if not of_user_too:
        return

    world.failures = {}
    world.trials = {title: {old: Trial() for old in trials} for title, trials in world.trials.items()}
    world.add_share(ordinary.title, 12)
    before[ordinary.title] = ordinary.text
    assert world.run_later(hours=4)[0] == 0 and world.starts == []
    code, result = world.run_later(hours=17)
    assert (code, result["output_state"]) == (0, "cut") and {title for title, _ in world.starts} == {ordinary.title}
    assert shape(ordinary.text) == shape(without(before[ordinary.title], HISTORY)) and of_user.shown() == before[of_user.title]
    world.add_share(of_user.title, 12)
    before[of_user.title] = of_user.text
    code, result = world.run_later()
    assert (code, result["output_state"]) == (0, "cut") and {title for title, _ in world.starts} == {of_user.title}
    assert of_user.text == before[of_user.title] and shape(of_user.shown()) == shape(without(before[of_user.title], *chosen))


def test_a_step_of_the_test_that_fails_once_is_done_again(world):
    page = world.add_page(FIRST, *LINES)
    before = page.text
    world.cuts[FIRST] = [cut(GOOD), cut(HISTORY), cut(HISTORY_TOO)]
    stays = {HISTORY: Trial(verdict="not_met")}
    world.trials[FIRST] = {GOOD: Trial(), **stays, HISTORY_TOO: Trial(verdict="not_met", ordinary="no", harm=None)}
    world.failures = {(FIRST, kind): [READER_FAILS] for kind in (JOB_WRITER, WORKER, JUDGE, SORTER)}
    code, result = world.command("run")
    assert (code, result["output_state"]) == (0, "cut") and FIRST not in " ".join(result["warnings"])
    assert shape(page.text) == shape(without(before, GOOD, HISTORY_TOO)) and needed(result["pages"][0]["needed"]) == kept_out(stays)


# A line that was put back stays

NEW_TEN = "New keepers get a warm coat on their first day."  # 10 words


def write_first_pass_by_hand(world, page, before, *cuts):
    """What the scripts of the first pass wrote, before the tool was there."""
    at = "2026-12-30T10:03:03-08:00"
    lines = [{"at": at, "page": page.title, "cut": old, "now": "", "stood_after": "before it.", "words": len(old.split()), "status": "applied"} for old in cuts]
    one_pass = {"at": at, "page": page.title, "doc_id": page.doc_id, "words_before": len(before.split()), "words_after": len(page.text.split())}
    world.cut_lines.write_text("".join(f"{json.dumps(line)}\n" for line in lines), encoding="utf-8")
    world.passes.write_text(f"{json.dumps(one_pass | {'text_after': page.text})}\n", encoding="utf-8")


@pytest.mark.parametrize("way", ["written into the page again", "after the first pass by hand"])
def test_a_line_that_its_owner_put_back_stays(world, way):
    """One of the two cuts holds two neighbors. The owner puts only the second of them back."""
    both, back = " ".join(GATE), GATE[1]
    page = world.add_page(FIRST, *LINES)
    before = page.text
    if way == "after the first pass by hand":
        page.text = without(before, both, HISTORY)
        write_first_pass_by_hand(world, page, before, both, HISTORY)
    else:
        world.cuts[FIRST] = [cut(*GATE), cut(HISTORY, reason="history")]
        assert world.command("run")[0] == 0 and sorted(world.cut_words(FIRST)) == sorted([both, HISTORY])
    earlier = {file: file.read_bytes() for file in (world.passes, world.cut_lines)}
    world.now += timedelta(hours=1)
    page.change(world.now, page.text.replace("The fence is high.", f"The fence is high. {back}"))
    world.add_share(FIRST, 12, NEW_TEN)
    put_back = page.text
    assert back in put_back and GATE[0] not in put_back and HISTORY not in put_back
    world.cuts[FIRST] = [cut(back), cut(NEW_TEN)]
    code, result = world.run_later()
    assert (code, result["output_state"]) == (0, "cut") and shape(page.text) == shape(without(put_back, NEW_TEN))
    assert world.cut_words(FIRST)[2:] == [NEW_TEN]
    assert all(file.read_bytes().startswith(content) and content for file, content in earlier.items())
    code, report = world.command("report")
    [shown] = report["pages"]
    assert code == 0 and (shown["page"], shown["words_before"], shown["words_now"]) == (FIRST, len(before.split()), len(page.text.split()))
    assert [" ".join(words.split()) for words in shown["put_back"]] == [both]


# A later pass cuts only new units


@pytest.mark.parametrize(("percent", "by_hand"), [(12, False), (12, True), (8, False)], ids=["12% new", "12% new after a pass by hand", "8% new"])
def test_a_later_pass_cuts_only_new_units(world, percent, by_hand):
    page = world.add_page(FIRST, *LINES)
    before = page.text
    if by_hand:
        page.text = without(before, GOOD)
        write_first_pass_by_hand(world, page, before, GOOD)
    else:
        world.cuts[FIRST] = [cut(GOOD)]
        assert world.command("run")[1]["output_state"] == "cut"
    world.add_share(FIRST, percent, NEW_TEN)
    before = page.text
    world.cuts[FIRST] = [cut(HISTORY, reason="history"), cut(NEW_TEN)]
    code, result = world.run_later()
    if percent < 10:
        assert (code, result["output_state"], world.starts) == (0, "nothing_cut", []) and page.text == before
    else:
        assert (code, result["output_state"]) == (0, "cut") and shape(page.text) == shape(without(before, NEW_TEN))
        assert world.cut_words(FIRST)[1:] == [NEW_TEN]


# Which pages are left alone

ENDINGS = ["contract", "test_plan", "list", "glossary", "messages", "prompt", "instructions", "skills", "path_scoped_rules", "candidate", "cold_read"]
LEFT_ALONE = {
    **{f"walrus__{ending}": {} for ending in ENDINGS},
    **{title: {} for title in ("NN_glossary", "NN__AA", "agents_roster", "trial_walrus", "left_out_walrus__runbook", "kept_walrus__runbook")},
    "temp_walrus__notes": {"folder": "temp/pinfo"},
    "archived_walrus__notes": {"folder": "archived"},
    "walrus_without_header": {"has_header": False},
    "old_walrus__runbook": {"tag": "#archived"},
    **{title: {} for title in ("What is NedsNodes (NN)", "ned_lerner_biography")},  # written for the public
    "commented_walrus__runbook": {"comments": ["Feed the herd at noon"]},  # the words were changed after somebody commented on them
}


@pytest.mark.parametrize("title", LEFT_ALONE)
def test_a_page_that_is_left_out_is_refused_also_when_it_is_named(world, title):
    page = world.add_page(title, *LINES, **LEFT_ALONE[title])
    keep_cases(world.home, "kept_walrus__runbook")
    world.cuts[title], before = [cut(GOOD)], page.text
    code, result = world.command("run", "--page", title)
    assert (code, result["output_state"], world.starts) == (1, "refused", []) and page.text == before


@pytest.mark.parametrize(
    ("more", "file_is_broken"),
    [
        pytest.param({"unread": HISTORY_UNREAD}, False, id="the page's history can't be read"),
        pytest.param({"unread": ACCOUNTS_UNREAD}, False, id="the list of our agent accounts can't be read"),
        pytest.param({"check_fails": True}, False, id="check_cold_read fails"),
        pytest.param({}, True, id="the file of the pages that the user edited is broken"),
    ],
)
def test_a_page_that_the_user_may_have_edited_is_an_error_when_it_is_named(world, more, file_is_broken):
    page, file = world.add_page(FIRST, *LINES, **more), world.folder / "user_edited_docs.json"
    if file_is_broken:
        file.write_text("{", encoding="utf-8")
    world.cuts[FIRST], before = [cut(GOOD)], page.text
    code, result = world.command("run", "--page", FIRST)
    assert (code, result["output_state"], world.starts) == (2, "error", []) and page.text == before
    assert not file_is_broken or file.read_text(encoding="utf-8") == "{"


def test_a_run_leaves_the_pages_that_are_left_out_and_those_that_somebody_is_changing_alone(world):
    keep_cases(world.home, "kept_walrus__runbook")
    for title, more in LEFT_ALONE.items():
        world.add_page(title, *LINES, **more)
    world.add_page("busy_walrus__runbook", *LINES, minutes_ago=30)
    world.add_page("timeless_walrus__runbook", *LINES, gives_time=False)
    ordinary = world.add_page("quiet_walrus__runbook", *LINES)
    world.cuts = {title: [cut(GOOD)] for title in world.pages}
    before = {title: page.text for title, page in world.pages.items()}
    code, result = world.command("run")
    assert (code, result["output_state"]) == (0, "cut") and [page["page"] for page in result["pages"]] == [ordinary.title]
    assert {title for title, page in world.pages.items() if page.text != before[title]} == {ordinary.title} == {title for title, _ in world.starts}


def test_a_page_of_the_user_gets_no_direct_edit_although_only_one_of_two_runs_sees_the_users_edit(world):
    """Nor any cut in the first run. The quiet page is cut in the first run and the busy one in the second."""
    read = world.add_page("read_walrus__runbook", *LINES)
    world.cuts[read.title] = [cut(HISTORY, reason="history")]
    assert world.command("run", "--page", read.title)[1]["output_state"] == "cut"
    world.now += timedelta(hours=2)
    world.add_words(read.title, 20)
    world.now += timedelta(hours=2)
    read.user_changed_at = OF_USER["user_changed_at"]
    short = world.add_page("short_walrus__runbook", *LINES, sentences=80, **OF_USER)
    edited_later = world.add_page("later_walrus__runbook", *LINES, sentences=80)
    unread = world.add_page("unread_walrus__runbook", *LINES, unread=ACCOUNTS_UNREAD)
    failing = world.add_page("failing_walrus__runbook", *LINES, check_fails=True)
    quiet, busy = world.add_page("quiet_walrus__runbook", *LINES), world.add_page("busy_walrus__runbook", *LINES, minutes_ago=30)
    assert len(short.text.split()) < 1000 and len(edited_later.text.split()) < 1000
    world.cuts = {title: [cut(GOOD), cut(NEW_TEN)] for title in world.pages}
    world.verdicts = {GOOD: QUOTED, NEW_TEN: QUOTED}

    def cut_by(run):
        """The pages that the run edits directly, and those on which it makes suggestions."""
        before = {title: page.text for title, page in world.pages.items()}
        code, result = run()
        assert (code, result["output_state"]) == (0, "cut")
        return {title for title, page in world.pages.items() if page.text != before[title]}, {title for title, page in world.pages.items() if page.open}

    assert cut_by(lambda: world.command("run")) == ({quiet.title}, set())
    short.user_changed_at = read.user_changed_at = None
    edited_later.user_changed_at = unread.user_changed_at = failing.user_changed_at = OF_USER["user_changed_at"]
    unread.unread, failing.check_fails = None, False
    world.add_share(read.title, 12, NEW_TEN, already=20)
    for page in (short, edited_later):
        world.add_words(page.title, 300, NEW_TEN)
    assert cut_by(world.run_later) == ({busy.title}, {page.title for page in (read, short, edited_later, unread, failing)})


# Pages of the user


@pytest.mark.parametrize(
    ("more", "is_noted"),
    [
        pytest.param(OF_USER, False, id="the user edited it"),
        pytest.param({"tag": "#live · #suggest"}, False, id="#suggest in its header"),
        pytest.param({}, True, id="an earlier run saw that the user edited it"),
    ],
)
def test_a_page_of_the_user_gets_only_suggestions(world, more, is_noted):
    page = world.add_page(FIRST, *LINES, **more)
    if is_noted:
        entry = {"modified_time": page.changed_at.isoformat(), "user_changed_at": "2026-12-09T20:00:00Z"}
        (world.folder / "user_edited_docs.json").write_text(json.dumps({page.doc_id: entry}), encoding="utf-8")
    before = page.text
    world.cuts[FIRST], world.verdicts = [cut(GOOD)], {GOOD: QUOTED}
    code, result = world.command("run", "--page", FIRST)
    assert (code, result["output_state"], page.text) == (0, "cut", before) and shape(page.shown()) == shape(without(before, GOOD))


SUGGESTED, BEHIND_IT = ("Mind the gap.", "Mind the wide gap."), "Swing the rope quite slowly."
DELETED, ABOVE_IT, BELOW_IT = ("The whole herd likes music.\n", ""), "Play a song for them.", "Turn off the lamp then."
PLAN = ("The plan is in /srv/herd/plan.txt as always.", "Fold it well.")


@pytest.mark.parametrize(
    ("wanted", "verdict"),
    [
        pytest.param(cut(BOOTS), {"verdict": "needless", "quote": None}, id="needless"),
        pytest.param(cut(*PAIR, new="Fish is cold and wet."), {"verdict": "said", "quote": "Fish is cold and wet"}, id="said in its own new words"),
        pytest.param(cut(AMOUNT, reason="history"), QUOTED, id="history, with an amount"),
        pytest.param(cut(*PLAN, new="Fold the plan in /srv/herd/plan.txt as always."), QUOTED, id="joined, with a path in its old and new words"),
        pytest.param(cut(BEHIND_IT), QUOTED, id="right behind an open suggestion of somebody else"),
        pytest.param(cut(ABOVE_IT), QUOTED, id="right above a paragraph that an open suggestion deletes"),
        pytest.param(cut(BELOW_IT), QUOTED, id="right below a paragraph that an open suggestion deletes"),
    ],
)
def test_which_cuts_are_refused_on_a_page_of_the_user(world, wanted, verdict):
    """Another page would get each of them. Beside a good cut, which always goes."""
    page = world.add_page(
        FIRST, *SPECIAL, f"Hop over. {SUGGESTED[0]} {BEHIND_IT} Jump down.", f"Sit down. {ABOVE_IT}\n{DELETED[0]}{BELOW_IT} Get up.", **OF_USER
    )
    page.suggest(*SUGGESTED)
    page.suggest(*DELETED)
    text, before = page.text, page.shown()
    world.cuts[FIRST], world.verdicts = [cut(GOOD), wanted], {GOOD: QUOTED, wanted["old"][0]: verdict}
    code, result = world.command("run")
    [shown] = result["pages"]
    assert world.not_offered == [] and (code, result["output_state"], shown["refused"], page.text) == (0, "cut", 1, text)
    assert shape(page.shown()) == shape(without(before, GOOD)) and world.cut_words(FIRST) == [GOOD]


def test_a_page_of_the_user_gets_ten_suggestions_at_a_time_and_none_again_that_was_rejected(world):
    """One of the ten that are chosen in the first run fails its test. It isn't suggested, then or later, and doesn't make room for another one."""
    left, rejected, failing = KEEPERS[:2], KEEPERS[11], KEEPERS[5]
    suggested = [keeper for keeper in KEEPERS[2:] if keeper != failing]
    in_page_order = [KEEPERS[1], rejected, KEEPERS[0], *KEEPERS[2:11]]
    page = world.add_page(FIRST, *LINES, *[f"Look up. {keeper} Look down." for keeper in in_page_order], **OF_USER)
    before = page.text
    world.cuts[FIRST] = [cut(keeper) for keeper in in_page_order]
    world.verdicts = {"keeper waits here": QUOTED, GOOD: QUOTED}
    world.trials[FIRST] = {failing: Trial(verdict="not_met")}
    code, result = world.command("run")
    assert (code, result["output_state"], page.text, len(page.open)) == (0, "cut", before, 9)
    assert shape(page.shown()) == shape(without(before, *suggested))
    [one_pass] = world.lines(world.passes)
    assert needed(one_pass["needed"]) == kept_out(world.trials[FIRST])
    assert sorted(" ".join(words.split()) for words in one_pass["left_over"]) == sorted(left)

    code, result = world.run_later()
    assert (code, result["output_state"], world.starts) == (0, "nothing_cut", [])
    code, result = world.command("run", "--page", FIRST)
    assert (code, result["output_state"], world.starts, len(page.open)) == (1, "refused", [], 9)

    page.settle(world.now, rejected)
    settled = page.text
    assert shape(settled) == shape(without(before, *(keeper for keeper in suggested if keeper != rejected)))
    world.cuts[FIRST] = [cut(keeper) for keeper in (rejected, failing, *left)] + [cut(GOOD)]
    world.trials = {}
    code, result = world.run_later(hours=0.5)  # the user may still be at work on the page
    assert (code, result["output_state"], world.starts, page.open) == (0, "nothing_cut", [], [])
    code, result = world.run_later(hours=1.5)
    assert (code, result["output_state"], page.text) == (0, "cut", settled) and shape(page.shown()) == shape(without(settled, *left))
    [shown] = world.command("report")[1]["pages"]
    assert [" ".join(words.split()) for words in shown["put_back"]] == [rejected]
