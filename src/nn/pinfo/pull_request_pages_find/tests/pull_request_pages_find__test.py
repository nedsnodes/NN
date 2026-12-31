"""The program called through main, with a made-up home, clock and outside programs, and real Git. pinfo__contract, section 4, has the promises."""

import contextlib
import fcntl
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.pull_request_pages_find.tests.pull_request_pages_find_fakes__common import (
    CONFIG,
    MAIN_FILES,
    OTHER_PAGE,
    OTHER_SENTENCE,
    PACIFIC,
    PAGE,
    PAGE_TEXT,
    SENTENCE,
    STATE,
    ProgramStopped,
    World,
    build_repositories,
    find,
    finder_answer,
    git,
    minute,
)

HOUR = 60
DAY = 24 * HOUR
NEXT_08_00 = 20 * HOUR  # minute 0 is noon
CODE = "src/nn/demo/tool.py"
TIME_OUT = subprocess.TimeoutExpired("claude", 900)
USAGE_LIMIT = "You've hit your weekly limit · resets Jan 2, 2027, 3am (America/Los_Angeles)"  # a real message of headless claude
CLAUDE_FAILURES: dict[str, Any] = {
    "not there": FileNotFoundError("claude"),
    "exits 1": subprocess.CompletedProcess(["claude"], 1, "", "broken"),
    "at its limit": subprocess.CompletedProcess(["claude"], 1, claude_output(USAGE_LIMIT, is_error=True, total_cost_usd=0), ""),
}


@pytest.fixture(scope="module")
def built_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("built") / "home"
    home.mkdir()
    build_repositories(home)
    return home


@pytest.fixture
def world(built_home: Path, tmp_path: Path) -> World:
    return World(shutil.copytree(built_home, tmp_path / "home"))


def state(result: tuple[int, dict[str, Any]]) -> tuple[int, str]:
    return result[0], result[1]["output_state"]


def missing(text: str, *parts: str) -> list[str]:
    return [part for part in parts if part not in text]


def test_from_the_pull_request_to_the_owner(world: World) -> None:
    misleading = find(problem="PROBLEM A", file=CODE)
    other = find(OTHER_PAGE, OTHER_SENTENCE, problem="PROBLEM B", file="src/nn/demo/other.py", misleads=False)
    world.open(7, misleading, other, files={CODE: "TOOL OF THE CHANGE\n"})
    world.main_gets({"src/nn/demo/other.py": "ONLY MAIN CHANGED THIS\n"})
    title = "Change 7 of the tool"
    about_a = ("7", title, PAGE, SENTENCE, "PROBLEM A", CODE)
    about_b = ("7", title, OTHER_PAGE, OTHER_SENTENCE, "PROBLEM B", "src/nn/demo/other.py")

    exit_code, output = world.start(0)

    assert (exit_code, output["output_state"], output["searched"], output["sent"], output["changed"]) == (0, "checked", [7], ["demo_manager"], True), output
    assert output["cost_usd"] == 0.5
    [search] = world.searches
    assert missing(search.brief, title, "DESCRIPTION 7", "TOOL OF THE CHANGE") == [] and "ONLY MAIN CHANGED THIS" not in search.brief
    [(recipient, text)] = world.messages
    assert recipient == "demo_manager" and missing(text, *about_a, *about_b) == []
    assert state(world.start(5)) == (0, "nothing_to_check")

    world.merge(7, at=10)
    assert state(world.start(10 + 2 * HOUR - 1)) == (0, "nothing_to_check")
    assert len(world.messages) == 1
    assert state(world.start(10 + 2 * HOUR)) == (0, "checked")
    recipient, text = world.messages[1]
    assert recipient == "other_manager" and missing(text, *about_a, "demo_manager") == [] and "PROBLEM B" not in text
    world.start(NEXT_08_00 - 1)
    assert len(world.messages) == 2
    world.start(NEXT_08_00)
    recipient, text = world.messages[2]
    assert recipient == "other_manager" and missing(text, *about_b, "demo_manager") == [] and "PROBLEM A" not in text

    left_at = 10 + 2 * HOUR + 3 * DAY
    outcomes = []
    for at in (left_at - 1, left_at, NEXT_08_00 + 3 * DAY, NEXT_08_00 + 4 * DAY):
        world.start(at)
        outcomes.append(world.outcomes())
    assert outcomes == [[], ["left"], ["left"] * 2, ["left"] * 2]
    assert len(world.messages) == 3 and world.searched() == [7]


def test_the_first_run_only_begins_the_log(world: World) -> None:
    world.log_path.unlink()
    world.open(1, find())
    world.merge(1, at=-5)
    world.open(2, find())
    world.start(0)
    assert [json.loads(line)["kind"] for line in world.log_path.read_text().splitlines()] == ["started"]
    assert (world.searches, world.messages) == ([], [])
    world.open(3, find(problem="SEEN ONLY AS MERGED"), at=1)
    world.merge(3, at=2)
    world.start(4)
    assert world.searched() == [2, 3]
    assert "SEEN ONLY AS MERGED" in world.told("demo_manager")


def test_a_pull_request_is_searched_once(world: World) -> None:
    world.open(7, find())
    world.after_the_first_list = lambda: world.merge(7, at=0)  # one of the two lists may miss it, or both may have it
    world.start(0)
    world.start(2)
    assert world.searched() == [7] and len(world.messages) == 1

    pull_request = world.open(8, find())
    world.start(4)
    pull_request.head = world.push(8, {CODE: "ONE MORE COMMIT\n"}, pull_request.head)
    world.start(6)
    world.merge(8, at=7)
    world.start(8)
    assert world.searched() == [7, 8] and len(world.messages) == 2


def test_a_draft_waits(world: World) -> None:
    draft = world.open(7, draft=True)
    world.open(8, draft=True)
    world.start(0)
    assert world.searches == []
    draft.is_draft = False
    world.merge(8, at=1)
    world.start(2)
    assert world.searched() == [7, 8]


def test_the_finder_sees_the_code_and_no_tests(world: World) -> None:
    files = {
        CODE: "CODE OF THE CHANGE\n",
        "src/nn/demo/demo__prompt.md": "PROMPT OF THE CHANGE\n",
        "src/nn/demo/tests/tool__test.py": "TEST WORDS CHANGED\n",
        "src/nn/demo/old__test.py": "TEST WORDS CHANGED\n",
        "src/nn/demo/conftest.py": "TEST WORDS CHANGED\n",
        "uv.lock": "LOCK WORDS\n",
        "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json": '{"MANIFEST": "WORDS"}\n',
    }
    world.open(1, files=files | {"src/nn/demo/parent.py": "FROM THE PARENT\n"})
    world.open(2, files={CODE: "CODE OF THE CHANGE\n"})
    world.merge(2, at=-5)
    world.main_gets({"src/nn/demo/other.py": "OTHER, LATER\n", CODE: MAIN_FILES[CODE], "src/nn/demo/parent.py": "FROM THE PARENT\n"})
    world.start(0)

    seen = {search.number: search for search in world.searches}
    assert sorted(seen) == [1, 2]
    for number, other in {1: "OTHER, LATER\n", 2: "OTHER OF MAIN\n"}.items():
        folder, brief = seen[number].files, seen[number].brief
        assert (folder[f"repo/{CODE}"], folder["repo/src/nn/demo/other.py"], folder[f"pages/{PAGE}.md"]) == ("CODE OF THE CHANGE\n", other, PAGE_TEXT)
        for name in ("AGENTS.md", "pyproject.toml", ".github/workflows/check.yml"):
            assert folder[f"repo/{name}"] == MAIN_FILES[name]
        assert "TEST WORDS" not in "".join(folder.values()), number
        assert "CODE OF THE CHANGE" in brief
        assert not any(words in brief for words in ("TEST WORDS", "LOCK WORDS", "MANIFEST", "OTHER, LATER", "FROM THE PARENT")), number
    assert "PROMPT OF THE CHANGE" in seen[1].brief and "PROMPT" not in seen[2].brief


def test_a_strangers_pull_request_is_left_alone(world: World) -> None:
    """The repo is public, and a fork's branch can have the name of one of ours."""
    before = world.log_path.read_text()
    for number in (7, 8):
        world.open(number, find()).is_from_a_fork = True
    world.merge(8, at=-5)
    for at in (0, 2 * HOUR):
        assert state(world.start(at)) == (0, "nothing_to_check")
    assert (world.searches, world.messages, world.log_path.read_text()) == ([], [], before)


def test_a_pull_request_in_conflict_with_main_waits(world: World) -> None:
    pull_request = world.open(7, find(), files={CODE: "OF THE CHANGE\n"})
    main_sha = world.main_gets({CODE: "LATER ON MAIN\n"})
    before = world.log_path.read_text()
    for at in (0, 2, 4):
        assert state(world.start(at)) == (0, "nothing_to_check")
    assert world.searches == [] and world.log_path.read_text() == before
    pull_request.head = world.push(7, {CODE: "BOTH\n"}, main_sha)
    world.start(6)
    assert world.searched() == [7] and len(world.messages) == 1


def test_a_pull_request_with_a_newer_commit_than_gh_gave_waits(world: World) -> None:
    pull_request = world.open(7, find())
    before = world.log_path.read_text()
    newer = world.push(7, {CODE: "THE NEWER COMMIT\n"}, pull_request.head)
    for at in (0, 2, 4):
        assert state(world.start(at)) == (0, "nothing_to_check")
    assert world.searches == [] and world.log_path.read_text() == before
    pull_request.head = newer
    world.start(6)
    assert world.searched() == [7] and len(world.messages) == 1
    assert "THE NEWER COMMIT" in world.searches[0].brief


def test_a_merge_that_gh_doesnt_show_yet_hides_no_pull_request(world: World) -> None:
    pull_request = world.open(7, find())
    before = world.log_path.read_text()
    merge_commit = world.main_gets(pull_request.files)
    assert state(world.start(0)) == (0, "nothing_to_check")
    assert world.searches == [] and world.log_path.read_text() == before
    pull_request.merged, pull_request.merge_commit = minute(0), merge_commit
    world.start(2)
    assert world.searched() == [7] and len(world.messages) == 1


@pytest.mark.parametrize(
    ("branch", "files", "costs", "reason"),
    [
        ("demo_test_manager/task", {CODE: "CODE\n"}, [], "test_side"),
        ("demo_test_coder_2/task", {CODE: "CODE\n"}, [], "test_side"),
        ("demo_manager/task", {"src/nn/demo/demo__prompt.md": "PROMPT\n"}, [], "no_code"),
        ("demo_manager/task", {"src/nn/demo/tests/tool__test.py": "TEST\n", "src/nn/demo/old__test.py": "TEST\n"}, [], "no_code"),
        ("demo_manager/task", {CODE: "CODE\n"}, [2, None], "over_daily_limit"),
    ],
)
def test_left_out(world: World, branch: str, files: dict[str, str], costs: list[float | None], reason: str) -> None:
    world.set_config(max_usd_a_day=3)
    world.open(6, find(problem="FOUND BEFORE"), at=-300)
    world.merge(6, at=-300)
    world.start(-200)
    world.price = 0
    world.log_lines(
        *({"kind": "search_failed", "number": 900, "cost_usd": cost, "claude_failed": False, "problem": "", "skipped": True} for cost in costs), at=world.now
    )
    if costs:
        world.log_path.write_text(world.log_path.read_text().replace('"cost_usd": 0.5', '"cost_usd": 0'))
    world.open(7, find(problem="FOUND LATER"), files=files, branch=branch)
    for at in (0, 2, DAY):
        world.start(at)
    assert world.searched() == [6]
    assert [(line["number"], line["reason"]) for line in world.log("left_out")] == [(7, reason)]
    assert "FOUND BEFORE" in world.told("other_manager")
    assert "FOUND LATER" not in "".join(text for _, text in world.messages)


def test_the_limit_counts_from_midnight_pacific_time(world: World) -> None:
    world.set_config(max_usd_a_day=3)
    midnight = 12 * HOUR
    failed = {"kind": "search_failed", "number": 900, "cost_usd": 9, "claude_failed": False, "problem": "", "skipped": True}
    world.log_lines(failed, at=datetime(2027, 1, 12, 23, 59, tzinfo=PACIFIC))
    world.open(7, at=midnight)
    world.start(midnight + 1)
    assert world.searched() == [7]


def test_the_limit_is_looked_at_before_each_search(world: World) -> None:
    world.set_config(max_usd_a_day=3)
    for number in range(1, 4):
        world.open(number, at=number - 20)
    world.start(0)  # costs 1.5 dollars
    for number in range(4, 11):
        world.open(number, at=number - 10)
    world.start(2)
    assert world.searched() == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert [line["number"] for line in world.log("left_out")] == [10]


def test_a_search_that_breaks_off_each_time_stops_at_the_limit(world: World) -> None:
    world.set_config(max_usd_a_day=3)
    world.open(7)
    world.answers[7] = [ProgramStopped() for _ in range(9)]
    for at in (0, 2, 4, 6, 8):
        with contextlib.suppress(ProgramStopped):
            world.start(at)
    assert world.searched() == [7, 7, 7]
    assert [(line["number"], line["reason"]) for line in world.log("left_out")] == [(7, "over_daily_limit")]


def test_the_shared_repository_stays_as_it_is(world: World) -> None:
    checkout = world.home / "NN"

    def look() -> tuple[str, ...]:
        refs = git(checkout, "for-each-ref", "--format=%(refname) %(objectname)")
        return (
            refs,
            (checkout / ".git/FETCH_HEAD").read_text(),
            git(checkout, "symbolic-ref", "HEAD"),
            git(checkout, "status", "--porcelain"),
            (checkout / CODE).read_text(),
        )

    (checkout / ".git/FETCH_HEAD").write_text("what somebody fetched\n")
    before = look()
    world.main_gets({"src/nn/demo/other.py": "LATER\n"})
    answers: list[Any] = [finder_answer(find()), CLAUDE_FAILURES["exits 1"], ProgramStopped()]
    for number, answer in enumerate(answers, start=1):
        world.open(number)
        world.answers[number] = [answer]
        with contextlib.suppress(ProgramStopped):
            world.start(number)
        assert len(world.searches) >= number
        assert look() == before


@pytest.mark.parametrize(
    ("sentence", "page"),
    [
        (SENTENCE, f"{PAGE}.md"),
        ("in TOOL.py, “--dry-run” reads demo__list.", PAGE),
        ("**The first item** stays.\n\n- Alpha opens the door.", PAGE),
        ("7. The numbered item stays.", PAGE),
    ],
)
def test_a_find_whose_sentence_is_on_the_page_is_sent(world: World, sentence: str, page: str) -> None:
    world.open(7, find(page, sentence, problem="GOOD"))
    world.start(0)
    assert missing(world.told("demo_manager"), PAGE, "GOOD") == []


def test_a_find_that_cant_be_right_is_dropped(world: World) -> None:
    without_file = {key: value for key, value in find().items() if key != "file"}
    bad = [
        find(sentence="The tool paints the moon."),
        find(sentence=OTHER_SENTENCE),
        find("no_such__page"),
        find(sentence="- **"),
        find(misleads="true"),
        find(page="  "),
        without_file,
        find(problem=" "),
    ]
    bad = [each if each["problem"] == " " else each | {"problem": f"BAD {number}"} for number, each in enumerate(bad)]
    world.open(7, *bad, find(problem="GOOD"))
    world.open(8, *bad)
    world.start(0)
    [(recipient, text)] = world.messages
    assert recipient == "demo_manager" and "GOOD" in text and "BAD" not in text and "7 of the tool" in text
    assert {line["number"]: (len(line["finds"]), line["dropped"]) for line in world.log("searched")} == {7: (1, 8), 8: (0, 8)}


def test_words_around_the_answer_do_no_harm(world: World) -> None:
    world.open(7)
    world.answers[7] = [
        f"I read {{both}}.\n{finder_answer(find(problem='FIRST'))}\nNo, this:\n```json\n{finder_answer(find(problem='LAST'))}\n```\nThat's {{all}}."
    ]
    assert state(world.start(0)) == (0, "checked")
    assert "LAST" in world.told("demo_manager") and "FIRST" not in world.told("demo_manager")


def test_a_secret_gets_nowhere(world: World) -> None:
    in_problem, in_title = "ghp_" + "a" * 20, "ghp_" + "b" * 20  # parts of tokens, too short for the pre-push hook
    world.open(7, find(problem=f"It prints {in_problem} at the start"))
    world.pull_requests[7].title += f" with {in_title}"
    world.merge(7, at=-5)
    _, output = world.start(0)
    world.start(2 * HOUR)
    everything = json.dumps(output) + world.log_path.read_text() + "".join(text for _, text in world.messages)
    assert len(world.messages) == 2
    assert in_problem not in everything and in_title not in everything
    assert "at the start" in world.told("other_manager")


UNUSABLE: dict[str, Any] = {
    "out of time": TIME_OUT,
    "no JSON": "I found nothing.",
    "another output_state": json.dumps({"output_state": "done", "finds": [find()]}),
    "finds is no list": json.dumps({"output_state": "searched", "finds": "none"}),
    "git fails": None,
}


@pytest.mark.parametrize("works_later", [True, False])
@pytest.mark.parametrize("answer", UNUSABLE.values(), ids=UNUSABLE)
def test_a_search_that_fails_is_tried_once_more(world: World, answer: Any, works_later: bool) -> None:
    head = world.open(7).head
    ref = "refs/pull/7/head"
    if answer is None:
        git(world.origin, "update-ref", "-d", ref)
    else:
        world.answers[7] = [answer]
    exit_code, output = world.start(0)
    assert (exit_code, output["output_state"], bool(output["warnings"])) == (0, "nothing_to_check", True), output

    if works_later:
        git(world.origin, "update-ref", ref, head)
        world.answers[7] = [finder_answer(find())]
        assert state(world.start(2)) == (0, "checked")
        assert PAGE in world.told("demo_manager")
        return
    world.answers[7] = [answer]
    assert state(world.start(2)) == (2, "error")
    git(world.origin, "update-ref", ref, head)
    tried = len(world.searches)
    assert state(world.start(4)) == (0, "nothing_to_check")
    assert len(world.searches) == tried


@pytest.mark.parametrize("failure", CLAUDE_FAILURES.values(), ids=CLAUDE_FAILURES)
def test_no_pull_request_is_lost_while_claude_fails(world: World, failure: Any) -> None:
    world.set_config(max_usd_a_day=4)  # the failures cost nothing
    for number in range(1, 8):
        world.open(number, at=number - 20)
        world.answers[number] = [failure] * 4
    for at in (0, 2, 4, 6):
        assert state(world.start(at)) == (2, "error")
    assert world.searched() == sorted([1, 2, 3, 4, 5, 6] * 4), "the second group isn't started"
    world.answers = {number: [] for number in world.answers}
    world.searches.clear()
    assert state(world.start(8)) == (0, "checked")
    assert world.searched() == [1, 2, 3, 4, 5, 6, 7]


def test_a_pull_request_that_makes_claude_fail_is_given_up_once_another_was_searched(world: World) -> None:
    broken = CLAUDE_FAILURES["exits 1"]
    world.open(7)
    world.answers[7] = [broken] * 9
    world.start(0)
    assert [line["skipped"] for line in world.log("search_failed")] == [False]
    world.open(8, at=1)
    world.start(2)
    assert world.searched().count(8) == 1
    world.start(4)
    assert world.log("search_failed")[-1]["skipped"] is True
    tried = len(world.searches)
    assert state(world.start(6)) == (0, "nothing_to_check")
    assert len(world.searches) == tried


def test_claudes_usage_limit_gives_up_no_pull_request(world: World) -> None:
    world.open(7, find())
    world.answers[7] = [CLAUDE_FAILURES["at its limit"]] * 3 + [CLAUDE_FAILURES["exits 1"]] + world.answers[7]
    world.start(0)
    world.open(8, at=1)
    for at in (2, 4, 6):
        assert state(world.start(at)) == (2, "error")
    assert world.searched() == [7, 7, 7, 7, 8]
    assert [line["skipped"] for line in world.log("search_failed")] == [False] * 4, "the last is the first that counts"
    assert state(world.start(8)) == (0, "checked")
    assert PAGE in world.told("demo_manager")


def test_a_failure_of_claude_itself_isnt_the_finders_first_try(world: World) -> None:
    world.open(7)
    world.answers[7] = [CLAUDE_FAILURES["at its limit"], TIME_OUT, finder_answer(find())]
    assert [state(world.start(at)) for at in (0, 2, 4)] == [(2, "error"), (0, "nothing_to_check"), (0, "checked")]


def test_main_cant_be_fetched(world: World) -> None:
    world.open(7, find(problem="DUE"))
    world.merge(7, at=0)
    world.start(0)
    world.open(8, at=1)
    away = world.origin.rename(world.home / "away")
    assert state(world.start(2 * HOUR)) == (2, "error")
    assert "DUE" in world.told("other_manager")
    assert (world.searched(), world.log("search_failed")) == ([7], [])
    away.rename(world.origin)
    assert state(world.start(2 * HOUR + 2)) == (0, "checked")
    assert world.searched() == [7, 8]


@pytest.mark.parametrize(("failing", "searched"), [("open", [8]), ("merged", [7])])
def test_one_list_of_gh_fails(world: World, failing: str, searched: list[int]) -> None:
    world.open(7)
    world.open(8)
    world.merge(8, at=-5)
    world.gh_fails = {failing}
    assert state(world.start(0)) == (2, "error")
    assert world.searched() == searched
    world.gh_fails = set()
    world.start(2)
    assert world.searched() == [7, 8]


def two_due_finds(world: World) -> None:
    """At 2 hours, of two pull requests, for two owners."""
    world.owners[OTHER_PAGE] = "third_manager"
    world.open(7, find(problem="FIRST"))
    world.open(8, find(OTHER_PAGE, OTHER_SENTENCE, problem="SECOND"))
    world.start(0)
    for number in (7, 8):
        world.merge(number, at=0)
    world.messages.clear()


def test_gh_fails_for_one_pull_request(world: World) -> None:
    two_due_finds(world)
    world.gh_fails = {7}
    assert state(world.start(2 * HOUR)) == (2, "error")
    assert [name for name, _ in world.messages] == ["third_manager"]
    world.gh_fails = set()
    assert state(world.start(2 * HOUR + 2)) == (0, "checked")
    assert [name for name, _ in world.messages] == ["third_manager", "other_manager"]


def test_a_message_that_fails_is_sent_by_the_next_run(world: World) -> None:
    world.open(6, find(problem="FOR THE AUTHOR"))
    world.refusing = {"demo_manager"}
    exit_code, output = world.start(-5)
    assert (exit_code, output["output_state"], output["sent"]) == (2, "error", [])
    world.refusing = set()
    assert state(world.start(-3)) == (0, "checked")
    assert world.told("demo_manager").count("FOR THE AUTHOR") == 1

    two_due_finds(world)
    world.refusing = {"other_manager"}
    exit_code, output = world.start(2 * HOUR)
    assert (exit_code, output["output_state"], output["sent"]) == (2, "error", ["third_manager"])
    world.refusing = set()
    exit_code, output = world.start(2 * HOUR + 2)
    assert (exit_code, output["output_state"], output["sent"]) == (0, "checked", ["other_manager"])
    world.start(2 * HOUR + 4)
    assert len(world.messages) == 2


def test_a_run_that_is_stopped_between_two_messages_repeats_none(world: World) -> None:
    two_due_finds(world)
    owners = ["other_manager", "third_manager"]
    for stops_at in owners:  # whichever is written to second
        world.stops_at = stops_at
        with contextlib.suppress(ProgramStopped):
            world.start(2 * HOUR)
        if world.messages:
            break
    world.stops_at = None
    world.start(2 * HOUR + 2)
    assert sorted(name for name, _ in world.messages) == owners
    assert world.searched() == [7, 8]


@pytest.mark.parametrize(
    ("owner", "recipient"),
    [
        ("other_manager", "other_manager"),
        ("nn-leader", "nn-leader"),
        ("demo_test_manager", "test_systems_manager"),
        ("demo_test_coder_2", "test_systems_manager"),
        ("somebody", "pinfo_manager"),
        (None, "pinfo_manager"),
        ("no such page", "pinfo_manager"),
    ],
)
def test_who_gets_a_find(world: World, owner: str | None, recipient: str) -> None:
    world.owners = {} if owner == "no such page" else {PAGE: owner}
    world.open(7, find())
    world.merge(7, at=0)
    for at in (0, 2 * HOUR, NEXT_08_00):
        world.start(at)
    assert [name for name, _ in world.messages] == ["demo_manager", recipient]


@pytest.mark.parametrize(("branch", "recipients"), [("somebody/task", ["other_manager"]), ("nn-leader/task", ["nn-leader", "other_manager"])])
def test_the_author_is_the_agent_of_the_branch(world: World, branch: str, recipients: list[str]) -> None:
    world.open(7, find(), branch=branch)
    world.merge(7, at=0)
    world.start(0)
    world.start(2 * HOUR)
    assert [name for name, _ in world.messages] == recipients


def test_an_owner_who_cant_be_read_is_asked_for_again(world: World) -> None:
    two_due_finds(world)
    world.unreadable_pages = {PAGE}
    _, output = world.start(2 * HOUR)
    assert output["warnings"] and [name for name, _ in world.messages] == ["third_manager"]
    world.unreadable_pages = set()
    world.start(2 * HOUR + 2)
    world.start(2 * HOUR + 4)
    assert [name for name, _ in world.messages] == ["third_manager", "other_manager"]


def test_an_owner_gets_one_message_with_all_finds(world: World) -> None:
    world.open(7, find(problem="FIRST"))
    world.open(8, find(OTHER_PAGE, OTHER_SENTENCE, problem="SECOND"), branch="third_manager/task")
    for number in (7, 8):
        world.merge(number, at=0)
    world.start(0)
    assert "SECOND" not in world.told("demo_manager") and "FIRST" not in world.told("third_manager")
    world.messages.clear()
    world.start(2 * HOUR)
    [(recipient, text)] = world.messages
    assert recipient == "other_manager"
    assert missing(text, "FIRST", "SECOND", "Change 7 of the tool", "Change 8 of the tool", "demo_manager", "third_manager") == []


def test_two_hours_count_from_the_end_of_a_late_search(world: World) -> None:
    world.open(7, find())
    world.merge(7, at=0)
    world.start(HOUR)
    world.start(3 * HOUR - 1)
    assert world.told("other_manager") == ""
    world.start(3 * HOUR)
    assert PAGE in world.told("other_manager")


@pytest.mark.parametrize("day", [datetime(2027, 1, 13, tzinfo=PACIFIC), datetime(2027, 3, 13, tzinfo=PACIFIC)], ids=["winter", "summer time begins"])
def test_what_doesnt_mislead_is_sent_at_08_00(world: World, day: datetime) -> None:
    def clock(hour: int, minutes: int, days: int = 0) -> datetime:
        return day.replace(day=day.day + days, hour=hour, minute=minutes)

    world.open(7, find(problem="EARLY", misleads=False), at=clock(5, 0))
    world.merge(7, at=clock(5, 59))
    world.start(clock(5, 59))
    world.open(8, find(problem="LATE", misleads=False), at=clock(6, 0))
    world.merge(8, at=clock(6, 1))
    world.start(clock(6, 1))
    told = []
    for moment in (clock(7, 59), clock(8, 0), clock(8, 1), clock(7, 59, days=1), clock(8, 0, days=1)):
        world.start(moment)
        text = world.told("other_manager")
        told.append((text.count("EARLY"), text.count("LATE")))
    assert told == [(0, 0), (1, 0), (1, 0), (1, 0), (1, 1)]


def test_nobody_hears_of_a_pull_request_that_was_closed(world: World) -> None:
    world.open(7, find(), find(OTHER_PAGE, OTHER_SENTENCE, misleads=False))
    world.refusing = {"demo_manager"}
    world.start(0)
    world.refusing = set()
    world.pull_requests[7].closed = minute(1)
    outcomes = []
    for at in (2, HOUR, HOUR + 1, 3 * HOUR, NEXT_08_00):
        world.start(at)
        outcomes.append(world.outcomes())
    assert world.messages == []
    assert outcomes == [[], []] + [["closed", "closed"]] * 3


def test_a_pull_request_that_is_opened_again_within_an_hour_loses_no_find(world: World) -> None:
    pull_request = world.open(7, find())
    world.refusing = {"demo_manager"}
    world.start(0)
    world.refusing = set()
    pull_request.closed = minute(1)
    world.start(2)
    assert world.messages == []
    pull_request.closed = None
    world.start(4)
    world.merge(7, at=5)
    world.start(5 + 2 * HOUR)
    assert [name for name, _ in world.messages] == ["demo_manager", "other_manager"]


def test_nothing_is_done_while_the_folder_of_pages_is_empty(world: World) -> None:
    leave_a_due_find_and_a_new_pull_request(world)
    pages = {title: world.page_path(title).read_text() for title in (PAGE, OTHER_PAGE)}
    for title in pages:
        world.page_path(title).unlink()
    before = world.log_path.read_text(), list(world.messages), list(world.searches)
    exit_code, output = world.start(2 * HOUR)
    assert (exit_code, output["output_state"], sorted(output)) == (2, "error", ["output_state", "reasons"])
    assert (world.log_path.read_text(), world.messages, world.searches) == before
    for title, text in pages.items():
        world.write_page(title, text)
    world.start(2 * HOUR + 2)
    assert "THE PROBLEM" in world.told("other_manager") and world.searched() == [7, 8, 9]


@pytest.mark.parametrize("record", ['{"pages": {', '{"pages": []}'])
def test_nothing_is_done_while_the_record_of_the_pages_is_unusable(world: World, record: str) -> None:
    leave_a_due_find_and_a_new_pull_request(world)
    world.write_page_record(record)
    before = world.log_path.read_text(), list(world.messages), list(world.searches)
    assert state(world.start(2 * HOUR)) == (2, "error")
    assert (world.log_path.read_text(), world.messages, world.searches) == before


LAST_SENTENCE = "Omega leaves the house."
CORRECTIONS = {
    "reworded": (SENTENCE, "reads [[demo__list]]", "writes [[demo__list]]", True),
    "reworded beside the quoted words": ("reads [[demo__list]]", "In tool.py", "In the tool", True),
    "only a sign": (SENTENCE, "--dry-run", "--dry_run", True),
    "deleted": (SENTENCE, f"{SENTENCE} ", "", True),
    "a sentence put in after it": (SENTENCE, "Delta paints", "It also sings. Delta paints", True),
    "a sentence put in before it": (SENTENCE, "In tool.py", "It also sings. In tool.py", True),
    "a line put in below it": (LAST_SENTENCE, "- The third", "- A new item.\n- The third", True),
    "a line put in at the end of the page": ("The fourth item stays.", "- The fourth item stays.\n", "- The fourth item stays.\n- A fifth one.\n", True),
    "a line put in at the start of the page": ("# Notes", "# Notes", "Read this first.\n\n# Notes", True),
    "a longer sentence further up with the same words": ("The fourth item stays.", "We hope that", "We doubt that", False),
    "the neighbors change places": (
        SENTENCE,
        f"Beta closes the door! {SENTENCE} Delta paints the wall.",
        f"Delta paints the wall. {SENTENCE} Beta closes the door!",
        False,
    ),
    "another sentence of the line": (SENTENCE, "Alpha opens", "Alpha shuts", False),
    "the neighbor reworded": (SENTENCE, "Delta paints", "Delta scrubs", False),
    "the neighbor taken out": (SENTENCE, "Delta paints the wall. ", "", False),
    "another line of the list": (LAST_SENTENCE, "- The fourth item stays.", "- The fourth item goes.\n- A fifth one comes.", False),
    "bold marks": (SENTENCE, "In tool.py", "In **tool.py**", False),
    "white space": (SENTENCE, "In tool.py, ", "In  tool.py,  ", False),
    "no brackets": (SENTENCE, "[[demo__list]]", "demo\\_\\_list", False),
    "a blank line": (LAST_SENTENCE, "- The third", "\n- The third", False),
    "another number for the list item": ("7. The numbered item stays.", "7. The", "8. The", False),
    "numbers for bullets": (LAST_SENTENCE, "- The third", "3. The third", False),
}


@pytest.mark.parametrize(("sentence", "old", "new", "corrected"), CORRECTIONS.values(), ids=CORRECTIONS)
def test_an_owner_hears_only_of_a_page_that_wasnt_corrected(world: World, sentence: str, old: str, new: str, corrected: bool) -> None:
    assert PAGE_TEXT.count(old) == 1
    world.open(7, find(sentence=sentence))
    world.merge(7, at=0)
    world.start(0)
    world.write_page(PAGE, PAGE_TEXT.replace(old, new))
    world.start(2 * HOUR)
    world.start(2 * HOUR + 2)
    assert (world.outcomes(), world.told("other_manager") == "") == ((["corrected_before_owner"], True) if corrected else ([], False))


@pytest.mark.parametrize(
    ("old", "new", "corrected"),
    [
        (f"closes the door! {SENTENCE}", "closes the door! It reads nothing.", True),
        (f"Again. {SENTENCE}", "Again. It reads nothing.", True),
        ("Delta paints", "It also sings. Delta paints", False),
    ],
    ids=["the first is reworded", "the second is reworded", "a sentence put in after the first"],
)
def test_a_sentence_that_stands_on_its_page_twice(world: World, old: str, new: str, corrected: bool) -> None:
    text = f"{PAGE_TEXT}- Again. {SENTENCE}\n"
    assert text.count(old) == 1
    world.write_page(PAGE, text)
    world.open(7, find())
    world.merge(7, at=0)
    world.start(0)
    world.write_page(PAGE, text.replace(old, new))
    world.start(2 * HOUR)
    assert (world.outcomes(), world.told("other_manager") == "") == ((["corrected_before_owner"], True) if corrected else ([], False))


@pytest.mark.parametrize("has_record", [False, True])
def test_a_page_that_is_gone_or_was_reordered(world: World, has_record: bool) -> None:
    if has_record:
        world.write_page_ids({"id-1": PAGE, "id-2": OTHER_PAGE})
    world.open(7, find(), find(OTHER_PAGE, OTHER_SENTENCE))
    world.merge(7, at=0)
    world.start(0)
    world.page_path(OTHER_PAGE).unlink()
    if has_record:
        world.write_page_ids({"id-1": PAGE})
    heading, blank, first, paragraph, *rest = PAGE_TEXT.splitlines()
    world.write_page(PAGE, "\n".join([heading, blank, first, *rest, paragraph]) + "\n")
    world.start(2 * HOUR)
    assert world.outcomes() == ["corrected_before_owner"]
    assert SENTENCE in world.told("other_manager") and OTHER_SENTENCE not in world.told("other_manager")


def test_a_page_with_a_new_title_is_the_same_page(world: World) -> None:
    new_title = "renamed__notes"
    world.write_page_ids({"id-1": PAGE, "id-2": OTHER_PAGE})
    world.open(7, find())
    world.merge(7, at=0)
    world.start(0)
    world.page_path(PAGE).unlink()
    world.write_page_ids({"id-1": new_title, "id-2": OTHER_PAGE})
    world.owners = {new_title: "third_manager"}
    world.start(2 * HOUR)  # the file with the new title is still to be written
    assert world.outcomes() == [] and len(world.messages) == 1
    world.write_page(new_title, PAGE_TEXT)
    world.start(2 * HOUR + 2)
    assert world.outcomes() == [] and len(world.messages) == 2
    assert missing(world.told("third_manager"), new_title, SENTENCE) == []
    world.write_page(new_title, PAGE_TEXT.replace(SENTENCE, "The tool reads nothing."))
    world.start(2 * HOUR + 4)
    assert world.outcomes() == ["corrected_after_owner"]


def test_corrected_after_the_owner_was_told(world: World) -> None:
    corrected = PAGE_TEXT.replace(SENTENCE, "The tool reads nothing.")
    world.open(7, find(), find(OTHER_PAGE, OTHER_SENTENCE))
    world.merge(7, at=0)
    world.start(0)
    world.start(2 * HOUR)
    world.write_page(PAGE, corrected)
    outcomes = []
    for at in (3 * HOUR, 4 * HOUR, 4 * DAY):
        world.start(at)
        outcomes.append(world.outcomes())
    assert outcomes == [["corrected_after_owner"]] * 2 + [["corrected_after_owner", "left"]]
    world.write_page(OTHER_PAGE, "Something else.\n")
    world.start(5 * DAY)
    assert len(world.outcomes()) == 2


def leave_a_due_find_and_a_new_pull_request(world: World) -> None:
    """At 2 hours. The author of the new one has a message to come, too."""
    world.open(7, find())
    world.merge(7, at=0)
    world.start(0)
    world.open(8, find(OTHER_PAGE, OTHER_SENTENCE), at=1)
    world.refusing = {"demo_manager"}
    world.start(2)
    world.refusing = set()
    world.open(9, at=3)
    world.open(10, at=3, branch="demo_test_manager/task")
    world.programs.clear()


@pytest.mark.parametrize(
    ("config", "result"),
    [
        (CONFIG | {"pull_request_pages_find_on": False}, (0, "switched_off")),
        (CONFIG | {"pull_request_pages_find_on": "true"}, (0, "switched_off")),
        ({key: value for key, value in CONFIG.items() if key != "pull_request_pages_find_on"}, (0, "switched_off")),
        (None, (2, "error")),
        ([CONFIG], (2, "error")),
        (CONFIG | {"pull_request_pages_find_max_usd_a_day": 0}, (2, "error")),
        (CONFIG | {"pull_request_pages_find_max_usd_a_day": "80"}, (2, "error")),
        ({key: value for key, value in CONFIG.items() if key != "pull_request_pages_find_max_usd_a_day"}, (2, "error")),
    ],
)
def test_switched_off_and_broken_settings(world: World, config: Any, result: tuple[int, str]) -> None:
    leave_a_due_find_and_a_new_pull_request(world)
    world.write_config(config)
    if config is None:
        (world.home / ".config/nn-agents/nn-agents.json").unlink()
    before = world.files()
    assert state(world.start(2 * HOUR)) == result
    assert (world.programs, world.files()) == ([], before)


def test_the_lock_and_a_dry_run(world: World) -> None:
    leave_a_due_find_and_a_new_pull_request(world)
    with (world.home / STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = world.files()
        assert state(world.start(2 * HOUR)) == (1, "busy")
        assert world.programs == []
        exit_code, output = world.start(2 * HOUR, "--dry_run")
        assert (exit_code, output["output_state"], output["dry_run"], output["changed"], output["to_search"]) == (0, "checked", True, True, [9])
        assert len(output["to_send"]) == 2 and missing(json.dumps(output["to_send"]), PAGE, OTHER_PAGE, "7", "8") == []
        assert set(world.programs) <= {"gh", "git"} and world.files() == before
