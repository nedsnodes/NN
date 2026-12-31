"""The general_prompt_reader of changed_paragraphs_cold_read, and one list without repeats (prose_review__contract, section 10)."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.prose_review.changed_paragraphs_cold_read.tests.changed_paragraphs_cold_read_fakes__common import (
    NO_ANSWER,
    answered,
    finding,
    join,
    paragraph,
)
from nn.pinfo.prose_review.tests.finding_repeats__common import find_ids, find_readers, join_problems, judged
from nn.pinfo.prose_review.tests.live_glossary__common import REPO

# Two places, far apart and so long that each has a place_reader of its own
TWO = [paragraph(number, 300 if number in (1, 6) else 8) for number in range(8)]
SECOND = "p06w1 "  # stands only in the second one's brief
PLACE, GENERAL = "place_reader", "general_prompt_reader"
SAME = ["Nobody can tell which letters these are.", "Which letters these are, nobody can tell."]  # the same by the rule of section 1
OTHER = "This sentence has no verb."


def found_by(ran):
    """The problem of each finding, and the readers that named it."""
    return sorted((found["problem"], sorted(found["found_by"])) for found in ran["findings"])


@pytest.mark.parametrize(
    ("of_place", "of_general", "expected"),
    [
        pytest.param([], [SAME[0]], [(SAME[0], [GENERAL])], id="only general_prompt_reader has one"),
        pytest.param([SAME[0]], [SAME[1]], [(SAME[0], [GENERAL, PLACE])], id="the same problem"),
        pytest.param([SAME[0]], [OTHER], [(SAME[0], [PLACE]), (OTHER, [GENERAL])], id="another problem on the same quote"),
    ],
)
def test_the_findings_of_a_general_prompt_reader_in_a_read_by_hand(tool, of_place, of_general, expected):
    tool.general_first = 1
    tool.answer = lambda brief, start: answered(*(finding("p01w1 p01w2", problem) for problem in of_place))
    tool.general_answer = lambda brief, start: answered(*(finding("p01w1 p01w2", problem) for problem in of_general))
    ran = tool.run_changes(TWO, [1])
    assert (ran.code, ran["output_state"]) == (1, "findings_listed") and found_by(ran) == sorted(expected) and ran.judge_calls == []
    assert ran["readers"] == 1 and ran["general_prompt_readers"] == {"started": 1, "answered": 1}
    if len(expected) == 2:  # nobody compared them, so neither counts as named by one reader alone
        assert [found["repeats_judged"] for found in tool.run_line()["findings"]] == [False, False]


@pytest.mark.parametrize(
    ("options", "judge_fails"),
    [([], False), (["--no_hurry"], False), (["--no_hurry"], True)],
    ids=["by hand", "with the judge", "the judge fails twice"],
)
def test_a_repeat_in_another_message_is_no_repeat(tool, options, judge_fails):
    """An agent gets only one of the messages, so each needs its own fix. The same sentence stands in both, and both readers name it in each. The judge
    calls all findings that it gets the same."""
    sentence = "The heron sleeps on one leg."
    messages = ["## Zebra one", paragraph(1), sentence, "## Zebra two", paragraph(2), sentence]
    tool.general_first = 2
    tool.answer = lambda brief, start: answered(finding(sentence, SAME[0]))
    tool.general_answer = lambda brief, start: answered(finding(sentence, SAME[1]))
    tool.judge_fails = judge_fails
    tool.judge_answer = lambda brief, start: NO_ANSWER if judge_fails else judged([[*find_ids(brief).values()]])
    ran = tool.run(join(messages), None, "--title", "sea__messages", *options)
    assert ran.code == 1 and ran["readers"] == 2
    found = [(one["section"], one["problem"] in SAME, sorted(one["found_by"])) for one in ran["findings"]]
    assert found == [(section, True, [GENERAL, PLACE]) for section in ("Zebra one", "Zebra two")]


CLAUDE = """#!{python} -S
import os, sys, time
given = [*sys.argv[1:], sys.stdin.read()]
given += [open(path, encoding="utf-8").read() for path in sys.argv[1:] if os.path.isfile(path)]
is_general = {mark!r} in "\\n".join(given)
if is_general:
    open({started!r}, "w").write(str(os.getpid()))
    time.sleep(60)
until = time.monotonic() + 10
while not is_general and time.monotonic() < until and not os.path.exists({started!r}):
    time.sleep(0.05)
print({reply!r})
"""


def only_in_the_general_prompt():
    """A line of the general_prompt_reader's prompt that stands in no other prompt, and that the tool doesn't fill in."""
    prompts = {path.name: path.read_text(encoding="utf-8") for path in (REPO / "src/nn/pinfo/prose_review").rglob("*__prompt.md")}
    lines = prompts.pop("changed_paragraphs_general_prompt__prompt.md").splitlines()
    return max((line.strip() for line in lines if "{" not in line and not any(line in other for other in prompts.values())), key=len)


def is_running(pid):
    try:
        return "\nState:\tZ" not in Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False


def test_a_read_by_hand_ends_without_waiting_for_a_general_prompt_reader_and_leaves_no_process(tmp_path):
    """The real command as a process, with a fake claude that answers the place_reader once the general_prompt_reader has started, and that one after 60 seconds."""
    started, home, programs = tmp_path / "started", tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    programs.mkdir()
    reply = claude_output(json.dumps({"output_state": "answered", "findings": [finding("p01w1 p01w2", OTHER)]}), total_cost_usd=0.1)
    claude = CLAUDE.format(python=sys.executable, mark=only_in_the_general_prompt(), started=str(started), reply=reply)
    (programs / "claude").write_text(claude, encoding="utf-8")
    (programs / "claude").chmod(0o755)
    (tmp_path / "new.md").write_text(join(TWO[:2]), encoding="utf-8")
    env = {"PATH": f"{programs}:/usr/bin:/bin", "HOME": str(home), "PYTHONPATH": str(REPO / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", "nn.pinfo.prose_review.changed_paragraphs_cold_read", "--file", str(tmp_path / "new.md")]
    start = time.monotonic()
    done = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=50, check=False)
    took = time.monotonic() - start
    assert done.returncode == 1 and "Traceback" not in done.stderr
    result = json.loads(done.stdout)
    assert [(found["problem"], found["found_by"]) for found in result["findings"]] == [(OTHER, [PLACE])]
    assert result["general_prompt_readers"] == {"started": 1, "answered": 0} and took < 20
    log = home / ".local/state/NN_logs/pinfo/prose_review/review_results/runs.jsonl"
    [in_log] = json.loads(log.read_text(encoding="utf-8"))["findings"]
    assert in_log["repeats_judged"] is False  # the one that was dropped could have named it too
    until = time.monotonic() + 3
    while is_running(started.read_text()) and time.monotonic() < until:
        time.sleep(0.05)
    assert not is_running(started.read_text())


def test_with_no_hurry_it_waits_for_every_general_prompt_reader_and_the_judge_joins_repeats(tool):
    """The judge joins the findings of both place_readers with one of a general_prompt_reader, and leaves two that are the same by the rule of section 1.
    It gets neither the finding on a name nor the one whose quote isn't in the text. The second reader of each kind has a number in its brief."""
    text = [*TWO[:6], f"{TWO[6]} It has a walrus_tusk.", TWO[7]]
    places_read = threading.Barrier(3, timeout=10)  # both place_readers, and the general_prompt_reader of the first place

    def answer(brief, start):
        is_second = SECOND in brief
        places_read.wait()
        return answered(finding("p06w1 p06w2", "the second way"), finding("p06w9", SAME[0])) if is_second else answered(finding("p01w1 p01w2", "the first way"))

    def general_answer(brief, start):
        if SECOND in brief:
            return answered(finding("p06w9", SAME[1]), finding("p99w1", "It stands nowhere."))
        places_read.wait()
        time.sleep(0.3)
        return answered(finding("p01w7 p01w8", "the third way"))

    tool.answer, tool.general_answer = answer, general_answer
    tool.name_answer = lambda brief, start: answered({"name": "walrus_tusk", "problem": "It says nothing of its size.", "better_name": "long_walrus_tooth"})
    tool.judge_answer = lambda brief, start: join_problems(brief, [["the first way", "the second way", "the third way"]])
    ran = tool.run_changes(text, [1, 6], "--no_hurry")
    assert ran.code == 1 and ran["general_prompt_readers"] == {"started": 2, "answered": 2}
    [of_name] = [found for found in ran["findings"] if "nothing of its size" in found["problem"]]
    others = [(SAME[0], [PLACE]), (SAME[1], [GENERAL]), ("the third way", [GENERAL, PLACE]), ("It stands nowhere.", [GENERAL])]
    assert found_by(ran) == sorted([*others, (of_name["problem"], ["name_reader"])])
    in_log = {found["id"]: sorted(found["found_by"]) for found in tool.run_line()["findings"]}
    assert [in_log[one] for one in ran.finding_ids] == [sorted(found["found_by"]) for found in ran["findings"]]
    [brief] = ran.judge_calls
    of_first = {"the first way": PLACE, "the third way": GENERAL}
    assert find_readers(brief) == of_first | {"the second way": f"{PLACE}_2", SAME[0]: f"{PLACE}_2", SAME[1]: f"{GENERAL}_2"}
    assert len(ran.place_texts) == 2
    assert all(sum(place in brief for brief in calls) == 1 for place in ran.place_texts for calls in (ran.calls, ran.general_calls))


@pytest.mark.parametrize(
    ("options", "of_place", "of_general", "stay"),
    [
        pytest.param([], SAME, "Nobody can tell which letters stand here.", SAME, id="by hand, and all are the same by the rule of section 1"),
        pytest.param(["--no_hurry"], ["the first way", "the second way"], OTHER, ["the first way", "the second way", OTHER], id="the judge groups all"),
    ],
)
def test_two_findings_of_one_reader_are_never_joined(tool, options, of_place, of_general, stay):
    """By hand, the general_prompt_reader's finding is joined into one of the two. A group of the judge with two findings of one reader is ignored."""
    tool.general_first = 1
    tool.answer = lambda brief, start: answered(*(finding("p01w1 p01w2", problem) for problem in of_place))
    tool.general_answer = lambda brief, start: answered(finding("p01w1 p01w2", of_general))
    tool.judge_answer = lambda brief, start: judged([[*find_ids(brief).values()]])
    ran = tool.run_changes(TWO, [1], *options)
    assert ran.code == 1 and sorted(found["problem"] for found in ran["findings"]) == sorted(stay)
    assert sum(GENERAL in found["found_by"] for found in ran["findings"]) == 1


def test_a_finding_on_a_name_leaves_the_others_judged(tool):
    """The log of reviews then counts the place_reader's finding as one that no other reader named."""
    tool.general_first = 1
    tool.answer = lambda brief, start: answered(finding("p01w1 p01w2", OTHER))
    tool.name_answer = lambda brief, start: answered({"name": "walrus_tusk", "problem": "It says nothing of its size.", "better_name": "long_walrus_tooth"})
    assert tool.run_changes([TWO[0], f"{TWO[1]} It has a walrus_tusk.", *TWO[2:]], [1]).code == 1
    [found] = [found for found in tool.run_line()["findings"] if found["found_by"] == [PLACE]]
    assert found["repeats_judged"] is True


def test_with_no_hurry_no_finding_is_lost_when_the_judge_fails_twice(tool):
    tool.judge_answer, tool.judge_fails = lambda brief, start: NO_ANSWER, True
    tool.answer = lambda brief, start: answered(finding("p01w1 p01w2", SAME[0]))
    tool.general_answer = lambda brief, start: answered(finding("p01w1 p01w2", OTHER))
    ran = tool.run_changes(TWO, [1], "--no_hurry")
    assert ran.code == 1 and len(ran.judge_calls) == 2 and found_by(ran) == sorted([(SAME[0], [PLACE]), (OTHER, [GENERAL])])
