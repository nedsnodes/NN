"""Tests of what the command run of tool_message_cold_read reads, in what order and in which batches, and of the fields and the owner of a finding
(prose_review__contract, section 3)."""

import json
import re
import subprocess
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_job
from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import (
    CALL_COST,
    COMPARE,
    LIST,
    READ,
    TOOLS_PAGE,
    in_batches,
    source,
    texts,
    tool_path,
)

TOOL_FOLDER = Path(__file__).resolve().parents[1]  # beside the tool's code, where its setup files are
# Each line of code, with the pieces in it
CODE = [
    ('print("There was no task")', ["There was no task"]),
    ('print("Three words only")', []),
    ('print("There were 12 tasks")', []),
    ('print(f"There was no {name}")', []),
    ('print("There was no task " + "in the list")', ["There was no task in the list"]),
    ('print("There was " + f"no owner {name} " + "here")', ["There was no owner {..} here"]),
    ('print(f"There was no folder {name!r:>9} today")', ["There was no folder {..} today"]),
    ('print("There was no file {} in {folder}".format(name, folder=name))', ["There was no file {..} in {..}"]),
    ('print("There was no branch %s after %d tries" % (name, 3))', ["There was no branch {..} after {..} tries"]),
    ('print("There was no {number}")', []),
    ('print("There was no {number} here")', ["There was no {..} here"]),
    ("""print('Send {"op": "replace"} for each of them')""", ['Send {"op": "replace"} for each of them']),
    ('print(f"There was no {{number}} in the text")', ["There was no {number} in the text"]),
    ('print(f"tasks[{name}].prompt_file is missing")', []),
    ('print(f"tasks[{name}].prompt_file is missing there")', ["tasks[{..}].prompt_file is missing there"]),
    ("print(FILLED_IN_HERE.format(number=name))", []),
    ("""print(f"Tell the owner this: {name or 'nothing at all was found'}")""", ["Tell the owner this: {..}", "nothing at all was found"]),
    ('parser = argparse.ArgumentParser(description="What this program is for", epilog="And how it ends then")', []),
    ('parser.add_argument("--name", help="The name of the task")', []),
    ('parser.add_argument("--only", help=ONLY_HELP)', []),
    ('parser.add_argument("--both", help=HELP_AND_MESSAGE)', []),
    ('parser.add_subparsers(help="What it should do now").add_parser("go", help="Go there right away now")', []),
    ('parser.add_argument_group("The options for the list")', []),
    ("print(HELP_AND_MESSAGE)", []),
    ('for helped in ["What the first one does", "What the second one does"]: parser.add_argument("--more", help=helped)', []),
    ('for option, about in [("--first", "What this option is about")]: parser.add_argument(option, help=about)', []),
    ('for said in ["What help and messages say"]: print(said, parser.add_argument("--next", help=said))', ["What help and messages say"]),
    ('re.search("there was (no|a) task", name)', []),
    (r'pattern = r"there were \d tasks in it"', []),
]
CONSTANTS = [
    ('ONLY_HELP = "A constant that only help uses"', []),
    ('HELP_AND_MESSAGE = "A constant that messages use too"', ["A constant that messages use too"]),
    ('FILLED_IN_HERE = "agy requests changes on pull request {number}"', ["agy requests changes on pull request {..}"]),
    ('FILLED_IN_ELSEWHERE = "codex requests changes on pull request {number}"', ["codex requests changes on pull request {..}"]),
]
TEST_FILES = [
    "src/nn/tools/tests/helper.py",
    "src/nn/tools/a__test.py",
    "src/nn/tools/a__outside_dependency_test.py",
    "src/nn/tools/a_end_to_end_test.py",
    "src/nn/tools/conftest.py",
    "src/nn/tools/a_test__common.py",
    "src/nn/tools/tests/test_a__common.py",
]


def read_programs(world):
    """The programs whose made-up pieces the last run read."""
    return {program for programs, _ in world.programs_and_sizes() for program in programs}


# What a piece is


def test_which_texts_are_pieces(world):
    lines = ['"""The docstring of this whole program."""', "import argparse", "import re", *(code for code, _ in CONSTANTS)]
    lines += ["class Report:", '    """The docstring of this class here."""']
    lines += ["def report(name):", '    """The docstring of this function here."""', *(f"    {code}" for code, _ in CODE)]
    world.commit({tool_path("a"): "\n".join(lines) + "\n"})
    assert world.run().code == 0
    [found] = world.batches()
    assert sorted(found) == sorted(piece for _, pieces in CONSTANTS + CODE for piece in pieces)


def test_tests_their_helpers_and_files_outside_the_package_are_not_read(world):
    names = [*TEST_FILES, "scripts/a.py", "src/a.py", "src/nn/tools/a.md"]
    programs = {"src/nn/tools/a__common.py": source(texts("a", 1)), "src/nn/tools/test_b__common.py": source(texts("b", 1))}
    world.commit({name: source(texts(f"x{number}", 1)) for number, name in enumerate(names)} | programs)
    ran = world.run()
    assert ran["pieces_read"] == 2 and world.batches() == [texts("a", 1) + texts("b", 1)]


def test_it_reads_main_as_it_is_on_origin(world):
    world.add(a=1)
    world.run()
    world.add(a=2)
    for name, program in (("a", "changed_here"), ("only_here", "only_here")):
        (world.repo / tool_path(name)).write_text(source(texts(program, 1)))
    assert world.run().code == 0 and world.batches() == [texts("a", 2)[:1]]


def test_the_first_call_gets_the_whole_code_of_each_program_as_it_is_on_origin(world):
    codes = {name: f"{source(texts(name, count))}IN_{name.upper()} = 'on main'" for name, count in {"a": 1, "b": 1, "c": 41}.items()}
    world.commit({tool_path(name): f"{code}\n" for name, code in codes.items()})
    (world.repo / tool_path("a")).write_text("ONLY_IN_THE_CLONE = 1\n")
    assert world.run().code == 0
    briefs = [call.brief for call in world.calls if call.kind == LIST]
    assert sorted("".join(name for name, code in codes.items() if code in brief) for brief in briefs) == ["ab", "c", "c"]
    assert not any("ONLY_IN_THE_CLONE" in brief for brief in briefs)


def test_a_file_that_python_cannot_parse_is_left_out_with_a_warning(world):
    world.add(a=1)
    world.commit({tool_path("broken"): source(texts("broken", 1)) + "def (:\n"})
    ran = world.run()
    assert ran.code == 0 and world.batches() == [texts("a", 1)] and any("broken.py" in warning for warning in ran["warnings"])


def test_a_symbolic_link_is_no_program_of_its_own(world):
    link = world.author / "src/nn/area/link.py"
    link.parent.mkdir(parents=True)
    link.symlink_to("../tools/a.py")  # Git stores this path as the link's text, and Python can't parse it
    world.add(a=1)
    [piece] = texts("a", 1)
    world.verdicts[piece] = "misled"
    ran = world.run()
    assert ran.code == 1 and ran["pieces_read"] == 1 and world.batches() == [[piece]]
    assert "link.py" not in json.dumps([ran["warnings"], ran["findings"]])


def test_each_second_call_gets_one_message_and_when_it_is_sent_but_no_code_no_right_step_and_no_other_message(world):
    world.commit({tool_path("a"): source(texts("a", 3)) + "UNUSED_NAME = 1\n"})
    world.run()
    shown = []
    for brief in (call.brief for call in world.calls if call.kind == READ):
        [(key, quoted)] = re.findall(r'^(m\d+): (".*")$', brief, flags=re.MULTILINE)
        text = json.loads(quoted)
        shown.append((key, text))
        kept_out = ["RIGHT-STEP", "UNUSED_NAME", "def report", *(other for other in texts("a", 3) if other != text)]
        assert f"SHOWN-WHEN {text}" in brief and [part for part in kept_out if part in brief] == []
    assert sorted(shown) == list(zip(("m1", "m2", "m3"), texts("a", 3), strict=True))


def test_the_third_call_gets_each_messages_own_text_steps_and_guesses(world):
    """The second calls end in the reverse order, and the reader guessed nothing for the second message."""
    world.add(a=3)
    for number in (3, 2):  # the first two messages
        world.spoil(READ, "a", lambda answer, wait=number / 20: time.sleep(wait), number=number)
    world.spoil(READ, "a", lambda answer: answer["messages"][0].update(guesses=None), number=2)
    assert world.run().code == 0
    [brief] = [call.brief for call in world.calls if call.kind == COMPARE]
    _, *parts = re.split(r'^(m\d+): (?=")', brief, flags=re.MULTILINE)
    given = {key: re.findall(r'("|RIGHT-STEP |READER-STEP |GUESSES )(Message \d of a)', part) for key, part in zip(parts[::2], parts[1::2], strict=True)}
    expected = {}
    for number, text in enumerate(texts("a", 3), 1):
        fields = ['"', "RIGHT-STEP ", "READER-STEP "] + ["GUESSES "] * (number != 2)
        expected[f"m{number}"] = [(field, text[:14]) for field in fields]
    assert given == expected


def test_each_call_gets_the_context_files_of_main_and_runs_without_tools_in_its_own_empty_directory(world, monkeypatch):
    """The calls go through the real mini-agent job, with a fake claude program."""
    names = ["AGENTS.md", "src/nn/pinfo/glossaries/docs/NN_glossary.md", "src/nn/pinfo/naming__AA.md"]
    world.commit({name: f"NEW-ON-MAIN {name}\n" for name in names})
    for name in names:
        (world.repo / name).write_text("ONLY-IN-THE-CLONE\n")
    world.add(a=2)
    fake, calls = world.job_runner, []

    def job_runner(setup, pack, brief, *, cwd, pack_dir):
        record = fake(setup, pack, brief, cwd=cwd, pack_dir=pack_dir)

        def claude(cmd, **kwargs):
            context = Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
            calls.append((setup.kind, context, cmd[cmd.index("--tools") + 1], kwargs["timeout"], kwargs["cwd"], list(Path(kwargs["cwd"]).iterdir())))
            return subprocess.CompletedProcess(cmd, 0, claude_output(record["result"], total_cost_usd=CALL_COST), "")

        return run_mini_agent_job(setup, pack, brief, cwd=cwd, pack_dir=pack_dir, runner=claude)

    monkeypatch.setattr(world, "job_runner", job_runner)
    ran = world.run()
    assert ran.code == 0 and ran["pieces_read"] == 2 and [kind for kind, *_ in calls] == [LIST, READ, READ, COMPARE]
    for kind, context, tools, timeout, _, in_directory in calls:
        assert all(f"NEW-ON-MAIN {name}" in context for name in names) and "ONLY-IN-THE-CLONE" not in context
        assert tools == "" and in_directory == []
        [setup_file] = TOOL_FOLDER.glob(f"{kind.replace('-', '_')}__*_setup.json")
        assert timeout == json.loads(setup_file.read_text(encoding="utf-8"))["timeout_s"]
    assert len({directory for *_, directory, _ in calls}) == 4


def test_at_most_10_model_calls_of_a_run_are_going_at_any_time(world, monkeypatch):
    """The run has two batches, which have 20 messages each and are too long to share one."""
    world.commit({tool_path(name): source(texts(name, 20), lines) for name, lines in {"a": 1000, "b": 3001}.items()})
    fake, lock, going, counts = world.job_runner, threading.Lock(), set(), []

    def job_runner(setup, pack, brief, *, cwd, pack_dir):
        with lock:
            going.add(threading.get_ident())
            counts.append(len(going))
        time.sleep(0.05)
        try:
            return fake(setup, pack, brief, cwd=cwd, pack_dir=pack_dir)
        finally:
            with lock:
                going.remove(threading.get_ident())

    monkeypatch.setattr(world, "job_runner", job_runner)
    assert world.run().code == 0 and len(world.batches()) == 2
    assert len(counts) == 44 and max(counts) <= 10


# In what order, and in which batches


def test_a_run_reads_8_new_batches_and_2_old_ones(fresh):
    fresh.add(a=200)
    ran = fresh.run()
    assert ran["pieces_read"] == 80 and ran["old_pieces_left"] == 120 and ran["new_pieces_left"] == 0
    fresh.add(b=360)
    ran = fresh.run()
    assert ran["pieces_read"] == 400 and ran["old_pieces_left"] == 40 and ran["new_pieces_left"] == 40
    assert fresh.batches() == sorted(in_batches(texts("a", 200))[2:4] + in_batches(texts("b", 360))[:8])
    ran = fresh.run()
    assert ran["pieces_read"] == 80 and ran["old_pieces_left"] == ran["new_pieces_left"] == 0
    assert fresh.run().code == 0 and fresh.calls == []


def test_new_programs_go_by_how_long_they_waited_and_then_by_path(world):
    world.add(m=320, z=40)
    assert world.run()["new_pieces_left"] == 40 and read_programs(world) == {tool_path("m")}
    world.add(**{f"b{number:02}": 40 for number in range(8)})
    world.now += timedelta(days=1)
    assert world.run()["new_pieces_left"] == 40
    assert read_programs(world) == {tool_path("z"), *(tool_path(f"b{number:02}") for number in range(7))}


@pytest.mark.parametrize(
    ("programs", "batches"),
    [
        pytest.param({"a": (40, 0)}, [("a", 40)], id="40 pieces"),
        pytest.param({"a": (41, 0)}, [("a", 1), ("a", 40)], id="41 pieces"),
        pytest.param({"a": (20, 1000), "b": (20, 3000)}, [("ab", 40)], id="40 pieces and 4,000 lines together"),
        pytest.param({"a": (20, 0), "b": (21, 0)}, [("a", 20), ("b", 21)], id="41 pieces together"),
        pytest.param({"a": (1, 1000), "b": (1, 3001)}, [("a", 1), ("b", 1)], id="4,001 lines together"),
        pytest.param({"a": (2, 0), "b": (2, 4001), "c": (2, 0)}, [("a", 2), ("b", 2), ("c", 2)], id="4,001 lines alone"),
        pytest.param({"a": (30, 0), "b": (20, 0), "c": (5, 0)}, [("a", 30), ("bc", 25)], id="the next program doesn't fit, but a later one would"),
        pytest.param({"a": (41, 0), "b": (3, 0)}, [("a", 1), ("a", 40), ("b", 3)], id="the rest of a large program"),
    ],
)
def test_which_pieces_share_a_batch(world, programs, batches):
    world.commit({tool_path(name): source(texts(name, count), lines) for name, (count, lines) in programs.items()})
    assert world.run().code == 0
    assert world.programs_and_sizes() == [([tool_path(name) for name in names], count) for names, count in batches]


# Owners and the fields of a finding


@pytest.mark.parametrize(
    ("pages", "owner"),
    [
        ({"src/nn/area/part/part__AA.md": "Owner: part_manager · Status: #live\n"}, "part_manager"),
        ({"src/nn/area/area__AA.md": "Parent: NN\\_\\_AA · Owner: area\\_manager, with part\\_manager for its part · Status: #live\n"}, "area_manager"),
        ({"src/nn/area/part/part__AA.md": "# Part\n\nOwner: part\\_manager\n", "src/nn/area/area__AA.md": "Owner: area\\_manager\n"}, "part_manager"),
        ({"src/nn/area/part/a_first__AA.md": "Owner: x\\_manager\n", "src/nn/area/part/part__AA.md": "Owner: part\\_manager\n"}, "part_manager"),
        ({"src/nn/area/part/part__AA.md": "Status: #live\n", "src/nn/area/area__AA.md": "Owner: area\\_manager\n"}, "prose_review_system_manager"),
        ({"NN__AA.md": "Owner: top\\_manager\n", "src/src__AA.md": "Owner: top\\_manager\n"}, "prose_review_system_manager"),
        (
            {"src/nn/area/other/other__AA.md": "Owner: other\\_manager\n", "src/nn/area/part/part__HLD.md": "Owner: x\\_manager\n"},
            "prose_review_system_manager",
        ),
    ],
    ids=["in its folder", "in a folder above", "in both", "two in its folder", "the nearest names none", "above the package", "none"],
)
def test_the_owner_is_on_the_nearest_page(world, pages, owner):
    world.commit({"src/nn/area/part/a.py": source(texts("a", 1))} | {name: f"{text}\n---\n\nText.\n" for name, text in pages.items()})
    world.verdicts = dict.fromkeys(texts("a", 1), "misled")
    assert world.run().code == 1 and [name for name, _ in world.notices] == [owner]


def test_the_page_on_main_counts_and_not_the_one_in_the_clone(world):
    (world.repo / TOOLS_PAGE).write_text("Owner: someone\\_manager\n\n---\n")
    world.add(a=1)
    world.verdicts = dict.fromkeys(texts("a", 1), "misled")
    world.run()
    assert [name for name, _ in world.notices] == ["tools_manager"]


def test_the_fields_of_a_finding_whose_piece_is_in_two_programs_of_the_batch(world):
    other, first, last = texts("a", 3)
    world.commit(
        {"src/nn/area/z.py": source([first]), tool_path("a"): source([other, first, last]), "src/nn/area/area__AA.md": "Owner: area\\_manager\n\n---\n"}
    )
    whole = f"{first} {last}"
    world.messages = [(first, last)]
    world.verdicts[whole] = "misled"
    [finding] = world.run()["findings"]
    assert finding.pop("id")
    assert finding == {
        "program": "src/nn/area/z.py",
        "other_programs": [tool_path("a")],
        "line": 2,
        "message": whole,
        "shown_when": f"SHOWN-WHEN {whole}",
        "right_step": f"RIGHT-STEP {whole}",
        "reader_step": f"READER-STEP {whole}",
        "reader_guesses": f"GUESSES {whole}",
        "verdict": "misled",
        "reason": f"REASON {whole}",
        "better_wording": f"BETTER {whole}",
        "times_seen": 0,
    }
    assert [name for name, _ in world.notices] == ["area_manager"]


def test_the_line_is_the_first_in_the_program_with_a_piece_of_the_message(world):
    """The first call gives the message's pieces in another order than the program."""
    _, second, last = texts("a", 3)
    world.add(a=3)
    world.messages = [(last, second)]
    world.verdicts[f"{last} {second}"] = "misled"
    [finding] = world.run()["findings"]
    assert finding["line"] == 3


def test_the_line_is_not_that_of_a_shorter_piece_with_which_the_messages_piece_starts(world):
    short = "Invalid Google Doc ID or URL: {..}"
    longer = f"{short}. Give the one from the page's address"
    world.commit({tool_path("a"): source([short.replace("{..}", "{doc}")])})
    assert world.run()["pieces_read"] == 1
    world.commit({tool_path("a"): source([text.replace("{..}", "{doc}") for text in (short, longer)])})
    world.verdicts[longer] = "misled"
    [finding] = world.run()["findings"]
    assert finding["line"] == 3


def test_the_line_is_in_the_findings_program_although_another_one_has_the_first_piece(world):
    other, first, last = texts("a", 3)
    world.commit({"src/nn/area/z.py": source([other, last]), tool_path("a"): source([first, last])})
    world.messages = [(first, last)]
    world.verdicts[f"{first} {last}"] = "misled"
    [finding] = world.run()["findings"]
    assert (finding["program"], finding["other_programs"], finding["line"]) == ("src/nn/area/z.py", [tool_path("a")], 3)


def test_a_program_outside_the_batch_is_only_among_the_other_programs(world):
    other, shared = texts("b", 2)
    world.commit({tool_path("a"): source([shared]), tool_path("b"): source([other, shared])})
    world.verdicts[shared] = "misled"
    [finding] = world.run("--program", tool_path("b"))["findings"]
    assert (finding["program"], finding["other_programs"], finding["line"]) == (tool_path("b"), [tool_path("a")], 3)
