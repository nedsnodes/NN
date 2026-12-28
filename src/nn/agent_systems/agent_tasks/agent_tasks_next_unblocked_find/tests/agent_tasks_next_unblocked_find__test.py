"""The promises in section 6 of agent_systems__contract, through the function that it names, with a fake nn-gdocs."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass

import pytest

from nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find.agent_tasks_next_unblocked_find import (
    AgentTasksError,
    parse_agent_tasks_table,
    run_agent_tasks_next_unblocked_find_cli,
)

COLUMNS = ("ID", "Title", "Owner", "$task_progress", "#blocked_by", "NN_savings", "NN_cost", "Next step")
PRICED_STATES = ("$agent_task_priced", "$agent_task_researched", "$agent_task_tested", "$agent_task_vetted")
CLOSED_STATES = ("$agent_task_done", "$agent_task_dropped")


def line(cells) -> str:
    return f"| {' | '.join(cells)} |\n"


def header(columns=COLUMNS) -> str:
    return line(columns) + line(["---"] * len(columns))


def row(task_id, *, owner="agy", state="$agent_task_priced", blocked_by="none", savings="2", cost="1") -> str:
    return line([task_id, f"Title of {task_id}", owner, state, blocked_by, savings, cost, f"Next for {task_id}"])


def unpriced(task_id, **cells) -> str:
    return row(task_id, **{"state": "$agent_task_proposed", "savings": "", "cost": "", **cells})


@dataclass
class Answer:
    code: int
    output: dict
    stderr: str
    commands: list

    @property
    def ids(self) -> list[str]:
        return [task["id"] for task in self.output["tasks"]]

    @property
    def reason(self) -> str:
        return " ".join(self.output["reasons"])


@pytest.fixture
def find(tmp_path, capsys, monkeypatch):
    """Runs the command on a doc with this text, or with a run of the test's own, and checks what every answer must have."""
    monkeypatch.delenv("NN_GDOCS_ACCOUNT", raising=False)
    config = tmp_path / "nn-agents.json"
    config.write_text(json.dumps({"agent_tasks_id": "DOC", "agents": {"agy": {"github_account": "agy-account"}}}))

    def run_cli(text, *options, run=None) -> Answer:
        commands = []

        def nn_gdocs(command):
            commands.append(command)
            return subprocess.CompletedProcess(command, 0, json.dumps({"text": text}), "")

        code = run_agent_tasks_next_unblocked_find_cli(["--config", str(config), "--nn-gdocs-bin", "/bin/fake", *options], run=run or nn_gdocs)
        printed = capsys.readouterr()
        output = json.loads(printed.out)
        assert output["output_state"] == {0: "found", 1: "none", 2: "error"}[code]
        assert isinstance(output["warnings"], list) and (output["reasons"] or code == 0)
        if code == 2:
            assert "next_task_id" not in output and len(printed.err.strip().splitlines()) == 1 and output["reasons"][0] in printed.err
        else:
            assert output["next_task_id"] == (output["tasks"][0]["id"] if output["tasks"] else None) and bool(output["tasks"]) is (code == 0)
        return Answer(code, output, printed.err, commands)

    run_cli.config = config
    return run_cli


# --- the answer


def test_a_task_is_listed_with_all_its_fields(find):
    answer = find(header() + row("a-1", savings="about 8", cost="3", blocked_by="old") + row("b", blocked_by="a-1") + row("old", state="$agent_task_done"))
    assert answer.code == 0 and answer.output["owner"] is None and answer.output["warnings"] == []
    assert answer.output["tasks"] == [
        {
            "id": "a-1", "title": "Title of a-1", "owner": "agy", "state": "agent_task_priced", "blocked_by": ["old"], "blocking": ["b"],
            "nn_savings": 8, "nn_cost": 3, "ratio": 2.67, "price_is_estimate": True, "next_step": "Next for a-1",
        }
    ]  # fmt: skip


def test_a_task_without_a_price_has_null_numbers_and_a_warning_names_it(find):
    answer = find(header() + unpriced("a"))
    [task] = answer.output["tasks"]
    assert (task["nn_savings"], task["nn_cost"], task["ratio"]) == (None, None, None)
    assert re.search(r"\ba\b", " ".join(answer.output["warnings"]))


@pytest.mark.parametrize(("options", "owner"), [([], None), (["--owner", "agy"], "agy"), (["--pickable-by", "agy"], "agy")])
def test_the_answer_names_the_owner_that_was_asked_for(find, options, owner):
    assert find(header() + row("a"), *options).output["owner"] == owner
    nothing = find(header(), *options)
    assert (nothing.code, nothing.output["owner"], nothing.output["tasks"]) == (1, owner, [])


@pytest.mark.parametrize(("options", "owner"), [([], None), (["--owner", "agy"], "agy"), (["--pickable-by", "agy"], None)])
def test_an_error_names_only_the_owner_given_with_owner(find, options, owner):
    assert find("no table", *options).output.get("owner", "missing") == owner


# --- the table


def test_the_first_table_with_the_right_header_counts(find):
    other = line(["Document", "Purpose"]) + line(["---", "---"]) + line(["x", "y"])
    answer = find(f"Index: x\n\n{other}\nHow to read it.\n\n{header()}{row('a')}\nText after it.\n\n{header()}{row('b')}")
    assert answer.ids == ["a"]


@pytest.mark.parametrize("change", [str.upper, str.lower])
def test_the_header_may_be_in_any_case(find, change):
    assert find(header([change(column) for column in COLUMNS]) + row("a")).ids == ["a"]


@pytest.mark.parametrize(
    "columns",
    [
        [column.replace("$task_progress", "$state") for column in COLUMNS],
        [column.replace("#blocked_by", "#blocked-by") for column in COLUMNS],
        [column.replace("NN_savings", "Benefit $/day") for column in COLUMNS],
        [column.replace("NN_cost", "Cost $/day") for column in COLUMNS],
        [COLUMNS[1], COLUMNS[0], *COLUMNS[2:]],
        COLUMNS[:-1],
    ],
    ids=["$state", "#blocked-by", "Benefit $/day", "Cost $/day", "another order", "a column less"],
)
def test_any_other_header_is_no_task_table_and_the_reason_names_every_column(find, columns):
    answer = find(header(columns) + line(["a", "A", "agy", "$agent_task_priced", "none", "2", "1", "x"][: len(columns)]))
    assert answer.code == 2 and all(column.lower() in answer.reason.lower() for column in COLUMNS)


@pytest.mark.parametrize("line_break", ["\v", "\u2028"], ids=["vertical tab", "U+2028"])
def test_a_soft_line_break_in_a_cell_does_not_end_the_row(find, line_break):
    broken = line(["b", "Title of b", "agy", "$agent_task_priced", "none", "2", "1", f"Ask agy.{line_break}Then rest."])
    answer = find(header() + row("a") + broken + row("c"))
    assert answer.ids == ["a", "b", "c"]
    assert all(words in answer.output["tasks"][1]["next_step"] for words in ("Ask agy.", "Then rest."))


@pytest.mark.parametrize("cells", [[""] * 8, ["---", ":--", "--:", ":-:", "- -", ":", "-", ""]], ids=["blank", "hyphens, colons and spaces"])
def test_a_row_without_content_is_skipped_without_a_warning(find, cells):
    answer = find(header() + row("a") + line(cells) + row("b"))
    assert answer.ids == ["a", "b"] and answer.output["warnings"] == []


def test_a_typed_vertical_bar_is_part_of_its_cell(find):
    """In the text it stands as \\|."""
    typed = line(["b", "Read \\| write", "agy", "$agent_task_priced", "none", "4", "2", "Run a \\| b."])
    answer = find(header() + row("a", savings="3") + typed + row("c", savings="1"))
    assert answer.ids == ["a", "b", "c"]
    task = answer.output["tasks"][1]
    assert (task["title"], task["next_step"]) == ("Read | write", "Run a | b.")
    assert (task["owner"], task["state"], task["blocked_by"], task["nn_savings"], task["nn_cost"]) == ("agy", "agent_task_priced", [], 4, 2)


def test_pending_suggestions_are_ignored(find):
    inserted = line([f"[+SUGGESTED_INS:{cell}]" for cell in ("c", "C", "agy", "$agent_task_priced", "none", "9", "1", "y")])
    answer = find(
        header()
        + row("a", state="[-SUGGESTED_DEL:$agent_task_priced][+SUGGESTED_INS:$agent_task_done]")
        + inserted
        + row("b", savings="1")
        + f"[+SUGGESTED_INS:{row('d').strip()}]\n"
    )
    assert answer.ids == ["a", "b"] and answer.output["tasks"][0]["state"] == "agent_task_priced"


def test_links_asterisks_and_a_hash_before_an_id_are_read_as_nn_gdocs_renders_them(find):
    link = "[{}](https://docs.google.com/document/d/ID/edit)".format
    answer = find(
        header()
        + row("**a**", owner=link("agy"), state="**$agent_task_vetted**", blocked_by=f"#c, {link('#d')}, {link('c-2')}", savings="*about 8*", cost=link("2"))
        + line([link("b"), link("Title"), "agy", "$agent_task_priced", "none", "2", "1", f"Read *{link('this')}*"])
        + row("waiting", blocked_by="#a")
        + "".join(row(closed, state="$agent_task_dropped") for closed in ("c", "d", "c-2"))
    )
    task, other = answer.output["tasks"]
    assert (task["id"], task["owner"], task["state"], task["blocked_by"], task["blocking"]) == ("a", "agy", "agent_task_vetted", ["c", "d", "c-2"], ["waiting"])
    assert (task["nn_savings"], task["nn_cost"], task["price_is_estimate"]) == (8, 2, True)
    assert (other["id"], other["title"], other["next_step"]) == ("b", link("Title"), f"Read *{link('this')}*")  # these two cells stay as they are


# --- the rules for a row


ABOVE = "Index: x\n\n" + header() + row("fine")  # 5 lines, so that a row added to it is line 6


@pytest.mark.parametrize("task_id", ["Bad", "a_b", "a--b", "-a", "a-", "a b", "á", "", "pr-700", "2027-01-02", "700"])
def test_an_unusable_id_is_an_error_that_names_the_line(find, task_id):
    answer = find(ABOVE + row(task_id))
    assert answer.code == 2 and re.search(r"\bline 6\b", answer.reason, re.IGNORECASE)


@pytest.mark.parametrize("cells", [["2", "1"], ["2", "1", "x", "y"]], ids=["too few", "too many"])
def test_a_row_with_another_number_of_cells_is_an_error_that_names_the_line(find, cells):
    answer = find(ABOVE + line(["a", "A", "agy", "$agent_task_priced", "none", *cells]))
    assert answer.code == 2 and re.search(r"\bline 6\b", answer.reason, re.IGNORECASE)


@pytest.mark.parametrize("word", ["user", "event"])
def test_a_task_called_like_a_blocker_that_is_no_task_is_an_error_that_names_blocked_by(find, word):
    answer = find(ABOVE + row(word))
    assert answer.code == 2 and re.search(rf"\b{word}\b", answer.reason) and "#blocked_by" in answer.reason


def test_an_id_that_is_used_twice_is_an_error_that_names_it(find):
    answer = find(header() + row("twice") + row("fine") + row("twice"))
    assert answer.code == 2 and "twice" in answer.reason and "fine" not in answer.reason


PRICE = ("NN_savings", "NN_cost")
BAD_BLOCKERS = ("the-task", "fine; user", "pr-700", "PR-0", "PR-0700", "2027-02-30", "2027-01-02T25:00", "700", "#700", "2027-1-2")


@pytest.mark.parametrize(
    ("columns", "cells"),
    [
        (["Owner"], {"owner": ""}),
        *((["$task_progress"], {"state": state}) for state in ("$agent_task_started", "agent_task_priced", "$priced", "")),
        *((["#blocked_by"], {"blocked_by": blocked_by}) for blocked_by in BAD_BLOCKERS),
        *((["NN_savings"], {"savings": savings}) for savings in ("lots", "1,000", "-1", "$5", "about $5")),
        *((["NN_cost"], {"cost": cost}) for cost in ("0", "-1", "1,000", "roughly 1", "$5", "about $5")),
        *((PRICE, {"savings": "", "cost": "", "state": state}) for state in PRICED_STATES),
        *((PRICE, {blank: "", "state": state}) for blank in ("savings", "cost") for state in ("$agent_task_proposed", "$agent_task_priced", *CLOSED_STATES)),
    ],
    ids=str,
)
def test_a_row_that_breaks_a_rule_is_an_error_that_names_the_task_and_the_column_even_if_it_would_not_be_listed(find, columns, cells):
    text = header() + row("fine", owner="codex") + row("the-task", **cells)
    for options in ([], ["--owner", "codex"]):
        answer = find(text, *options)
        assert answer.code == 2 and "the-task" in answer.reason and any(column in answer.reason for column in columns)
    with pytest.raises(AgentTasksError):
        parse_agent_tasks_table(text)


@pytest.mark.parametrize("price", [("8", 8, False), ("about 8", 8, True), ("about 0.5", 0.5, True), ("1.25", 1.25, False)], ids=str)
@pytest.mark.parametrize(("cell", "field"), [("savings", "nn_savings"), ("cost", "nn_cost")])
def test_a_price_may_have_a_decimal_point_and_about(find, cell, field, price):
    text, number, is_estimate = price
    [task] = find(header() + row("a", **{cell: text})).output["tasks"]
    assert (task[field], task["price_is_estimate"]) == (number, is_estimate)


@pytest.mark.parametrize("blocked_by", ["", "none", "-", "—"])
def test_no_blockers(find, blocked_by):
    assert find(header() + row("a", blocked_by=blocked_by)).output["tasks"][0]["blocked_by"] == []


# --- open and blocked


@pytest.mark.parametrize("entry", ["PR-700", "#PR-700", "2027-01-02", "#2027-01-02", "2027-01-02T14:00", "#2027-01-02T14:00", "2020-01-02"])
def test_a_pull_request_or_a_date_blocks_even_when_it_has_passed_and_gives_no_warning(find, entry):
    text, shown = header() + row("waiting-5", blocked_by=entry), entry.removeprefix("#")
    answer = find(text)
    assert answer.code == 1 and "waiting-5" in answer.reason and shown in answer.reason and answer.output["warnings"] == []
    assert find(text + row("free")).ids == ["free"]
    assert [task.blocked_by for task in parse_agent_tasks_table(text)] == [(shown,)]


@pytest.mark.parametrize("state", ["$agent_task_proposed", *PRICED_STATES])
def test_an_open_task_is_listed_and_blocks_others_whoever_owns_it(find, state):
    text = header() + row("a", state=state) + row("b", owner="codex", blocked_by="a", savings="9")
    answer = find(text)
    assert answer.ids == ["a"] and answer.output["tasks"][0]["blocking"] == ["b"]
    assert find(text, "--owner", "codex").code == 1


@pytest.mark.parametrize("state", CLOSED_STATES)
def test_a_closed_task_is_not_listed_and_neither_blocks_nor_waits(find, state):
    answer = find(header() + row("a", state=state, blocked_by="c") + row("b", blocked_by="a") + row("c", savings="1"))
    assert answer.ids == ["b", "c"] and answer.output["tasks"][1]["blocking"] == []


@pytest.mark.parametrize("state", CLOSED_STATES)
def test_a_closed_task_may_have_no_price_and_no_warning_names_it(find, state):
    answer = find(header() + unpriced("gone", state=state) + row("a"))
    assert answer.ids == ["a"] and "gone" not in " ".join(answer.output["warnings"])


@pytest.mark.parametrize(
    ("blocked_by", "waits_on"),
    [
        ("user", "user"),
        ("closed-7, user", "user"),
        ("event", "event"),
        ("closed-7, event", "event"),
        ("closed-7,open-9", "open-9"),
        ("open-9, closed-7", "open-9"),
    ],
)
def test_one_open_blocker_or_the_user_or_an_event_is_enough_and_the_reason_names_only_those(find, blocked_by, waits_on):
    text = header() + row("closed-7", state="$agent_task_done") + row("open-9") + row("waiting-5", blocked_by=blocked_by, owner="codex")
    answer = find(text, "--owner", "codex")
    assert answer.code == 1 and "waiting-5" in answer.reason and re.search(rf"\b{waits_on}\b", answer.reason)
    assert "closed-7" not in answer.reason


@pytest.mark.parametrize(
    ("blocked_by", "shown"),
    [("gone-3", ["gone-3"]), ("#gone-3", ["gone-3"]), ("closed-7, gone-3", ["closed-7", "gone-3"]), ("gone-3, gone-4", ["gone-3", "gone-4"])],
)
def test_an_id_that_is_not_in_the_table_blocks_nothing_and_gives_no_warning(find, blocked_by, shown):
    answer = find(header() + row("freed-5", blocked_by=blocked_by) + row("closed-7", state="$agent_task_done") + row("gone-30", savings="1"))
    assert answer.code == 0 and answer.ids == ["freed-5", "gone-30"] and answer.output["tasks"][0]["blocked_by"] == shown
    assert answer.output["warnings"] == []


@pytest.mark.parametrize("waits_on", ["user", "event", "open-9"])
def test_beside_an_id_that_is_not_in_the_table_the_other_blockers_still_block(find, waits_on):
    text = header() + row("open-9") + row("waiting-5", blocked_by=f"gone-3, {waits_on}", owner="codex")
    answer = find(text, "--owner", "codex")
    assert answer.code == 1 and re.search(rf"\b{waits_on}\b", answer.reason) and "gone-3" not in answer.reason
    assert answer.output["warnings"] == []


@pytest.mark.parametrize("word", ["user", "event"])
def test_a_small_waiting_job_needs_no_price_and_blocks_others(find, word):
    text = header() + unpriced("job", blocked_by=word) + row("after-it", blocked_by="job") + row("free")
    assert find(text).ids == ["free"]


def test_when_every_open_task_is_blocked_each_one_is_named_with_what_it_waits_on(find):
    text = header() + row("first", owner="codex", blocked_by="blocker-1") + row("second", owner="codex", blocked_by="user") + row("blocker-1")
    answer = find(text, "--owner", "codex")
    assert answer.code == 1 and all(name in answer.reason for name in ("first", "blocker-1", "second", "user"))


# --- whose tasks


def test_with_owner_only_exactly_that_owners_tasks_are_listed(find):
    text = header() + row("a", owner="agy") + row("b", owner="agy2") + row("c", owner="Agy") + row("d", owner="unclaimed")
    assert find(text, "--owner", "agy").ids == ["a"] and find(text, "--owner", "unclaimed").ids == ["d"]
    assert sorted(find(text).ids) == ["a", "b", "c", "d"]


@pytest.mark.parametrize(
    ("name", "rows"),
    [("agy", ""), ("agy", row("mine", blocked_by="user")), ("nn-leader", ""), ("nn-leader", row("mine", owner="nn-leader", blocked_by="user"))],
    ids=["no task", "only a blocked task", "nn-leader without a task", "nn-leader with a blocked task"],
)
def test_an_agent_with_nothing_to_pick_gets_the_park_command_but_not_nn_leader(find, name, rows):
    answer = find(header() + rows, "--pickable-by", name)
    assert answer.code == 1
    if name == "nn-leader":  # it never parks
        assert "named_agent_park" not in answer.reason and re.search(r"\bend\b[^.]*\bturn\b", answer.reason)
    else:
        assert re.search(rf"\bnamed_agent_park {name} agy-account(?![\w-])", answer.reason)


def test_with_pickable_by_the_agents_own_tasks_and_good_unclaimed_ones_are_listed(find):
    answer = find(
        header()
        + unpriced("mine")
        + row("mine-low", savings="1")
        + row("mine-low-estimate", savings="about 1")
        + row("mine-blocked", blocked_by="mine")
        + "".join(row(f"free-{number}", owner="unclaimed", state=state, savings="50") for number, state in enumerate(PRICED_STATES))
        + row("free-proposed", owner="unclaimed", state="$agent_task_proposed", savings="50")
        + row("free-blocked", owner="unclaimed", blocked_by="mine", savings="50")
        + row("other", owner="codex", savings="50"),
        "--pickable-by",
        "agy",
    )
    assert sorted(answer.ids) == sorted(["mine", "mine-low", "mine-low-estimate", "free-0", "free-1", "free-2", "free-3"])


@pytest.mark.parametrize(
    ("savings", "cost", "is_listed"),
    [
        ("about 4.5", "1", True),
        ("about 2002", "500", True),  # its ratio shows as 4.0
        ("about 600", "about 150", False),
        ("about 0.6", "0.15", False),
        ("about 3", "1", False),
        ("3", "about 1", False),
        ("3", "1", True),
        ("3", "2", True),
        ("0.3", "0.2", True),  # as floating-point numbers, this and the next ratio are a little less than 1.5
        ("0.21", "0.14", True),
        ("748", "500", False),  # its ratio would show as 1.5
    ],
)
def test_an_unclaimed_task_is_pickable_if_its_exact_ratio_is_over_4_for_an_estimate_or_at_least_1_5_without_one(find, savings, cost, is_listed):
    assert find(header() + row("a", owner="unclaimed", savings=savings, cost=cost), "--pickable-by", "agy").code == (0 if is_listed else 1)


# --- the order


def test_the_highest_ratio_comes_first(find):
    assert find(header() + row("a", savings="100", cost="100") + row("b", savings="3") + row("c", savings="1", cost="0.1")).ids == ["c", "b", "a"]


def test_of_equal_ratios_the_task_that_more_open_tasks_wait_on_comes_first_and_then_the_id_decides(find):
    text = header() + row("d") + row("c") + row("b") + row("a")
    waiting = unpriced("w", blocked_by="d") + unpriced("x", blocked_by="d, c") + row("y", blocked_by="b", state="$agent_task_done")
    assert find(text + waiting).ids == ["d", "c", "a", "b"]


@pytest.mark.parametrize("nearly", [("0.3", "0.1"), ("3.004", "1"), ("2.996", "1")])
def test_ratios_are_compared_to_two_decimals(find, nearly):
    """b would come second with an exact comparison in one of these cases, and first in another, so the task waiting on it must decide."""
    text = header() + row("a", savings="3") + row("b", savings=nearly[0], cost=nearly[1])
    assert find(text).ids == ["a", "b"] and find(text + unpriced("w", blocked_by="b")).ids == ["b", "a"]


def test_tasks_without_a_price_come_last_by_id_and_are_named_in_a_warning(find):
    answer = find(header() + unpriced("no-price-2") + unpriced("no-price-1") + row("low", savings="0.01") + unpriced("w", blocked_by="no-price-2"))
    assert answer.ids == ["low", "no-price-1", "no-price-2"]
    warnings = " ".join(answer.output["warnings"])
    assert "no-price-1" in warnings and "no-price-2" in warnings


# --- the doc, the config and nn-gdocs


@pytest.mark.parametrize(
    ("options", "in_environment", "account", "doc"),
    [
        ([], None, "claude", "DOC"),
        ([], "", "claude", "DOC"),
        ([], "environment-account", "environment-account", "DOC"),
        (["--account", "given-account"], "environment-account", "given-account", "DOC"),
        (["--doc-id", "OTHER"], None, "claude", "OTHER"),
    ],
)
def test_it_reads_the_doc_once_with_nn_gdocs(find, monkeypatch, options, in_environment, account, doc):
    if in_environment is not None:
        monkeypatch.setenv("NN_GDOCS_ACCOUNT", in_environment)
    assert find(header() + row("a"), *options).commands == [["/bin/fake", "--account", account, "read", doc, "--link_addresses"]]


def test_it_runs_the_first_nn_gdocs_of_the_option_the_environment_the_usual_folder_and_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # so that no run can ever touch the real nn-gdocs
    usual = tmp_path / "home" / ".local/share/nn-gdocs-venv/bin/nn-gdocs"
    given, in_environment, on_path = (tmp_path / place / "nn-gdocs" for place in ("given", "environment", "path"))
    for program in (given, in_environment, usual, on_path):
        program.parent.mkdir(parents=True, exist_ok=True)
        program.write_text("#!/bin/sh\n")
        program.chmod(0o755)
    monkeypatch.setenv("NN_GDOCS_BIN", str(in_environment))
    monkeypatch.setenv("PATH", f"{on_path.parent}{os.pathsep}{os.environ['PATH']}")
    programs = []

    def nn_gdocs(command):
        programs.append(command[0])
        return subprocess.CompletedProcess(command, 0, json.dumps({"text": header() + row("a")}), "")

    def find_one(*options):
        assert run_agent_tasks_next_unblocked_find_cli(["--doc-id", "DOC", *options], run=nn_gdocs) == 0

    find_one("--nn-gdocs-bin", str(given))
    find_one()
    monkeypatch.delenv("NN_GDOCS_BIN")
    find_one()
    usual.unlink()
    find_one()
    assert programs[:3] == [str(given), str(in_environment), str(usual)]
    assert programs[3] in ("nn-gdocs", str(on_path))


@pytest.mark.parametrize("content", [None, "{damaged", "[]", "{}", '{"agent_tasks_id": ""}', '{"agent_tasks_id": 5}'])
def test_without_a_usable_config_only_a_doc_id_helps(find, content):
    find.config.unlink()
    if content:
        find.config.write_text(content)
    answer = find(header() + row("a"))
    assert answer.code == 2 and answer.commands == [] and str(find.config) in answer.reason
    if content in (None, "[]", "{}"):  # the file or its agent_tasks_id is missing
        assert "agent_tasks_id" in answer.reason and "--doc-id" in answer.reason
    assert find(header() + row("a"), "--doc-id", "OTHER").code == 0


@pytest.mark.parametrize(
    "error", [FileNotFoundError("nn-gdocs"), PermissionError("nn-gdocs"), subprocess.TimeoutExpired("nn-gdocs", 120), RuntimeError("boom")], ids=repr
)
def test_an_nn_gdocs_that_cannot_be_run_or_hangs_or_any_other_exception_is_an_error(find, error):
    def run(command):
        raise error

    assert find("", run=run).code == 2


@pytest.mark.parametrize(("exit_code", "stdout"), [(1, "table"), (0, ""), (0, "not JSON"), (0, "[]"), (0, "{}"), (0, '{"text": null}')])
def test_an_nn_gdocs_that_fails_or_prints_no_text_is_an_error(find, exit_code, stdout):
    stdout = json.dumps({"text": header() + row("a")}) if stdout == "table" else stdout
    answer = find("", run=lambda command: subprocess.CompletedProcess(command, exit_code, stdout, f"{'A long traceback. ' * 200}\nno such doc\n"))
    assert answer.code == 2 and (exit_code == 0 or "no such doc" in answer.reason)


def test_an_nn_gdocs_that_fails_without_a_word_still_gives_a_reason(find):
    answer = find("", run=lambda command: subprocess.CompletedProcess(command, 1, "", ""))
    assert answer.code == 2 and answer.reason.strip()


# --- arguments


def test_owner_and_pickable_by_together_are_an_error(find):
    answer = find(header() + row("a"), "--owner", "agy", "--pickable-by", "agy")
    assert answer.code == 2 and "--owner" in answer.reason and "--pickable-by" in answer.reason


@pytest.mark.parametrize("arguments", [["--unknown"], ["extra"], ["--owner"]])
def test_a_bad_argument_exits_2_with_usage_on_stderr_only(capsys, arguments):
    with pytest.raises(SystemExit) as exit_info:
        run_agent_tasks_next_unblocked_find_cli(arguments, run=lambda command: pytest.fail(f"ran {command}"))
    printed = capsys.readouterr()
    assert exit_info.value.code == 2 and printed.out == "" and "usage" in printed.err


def test_it_runs_as_a_module_and_help_exits_0():
    module = "nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find"
    done = subprocess.run([sys.executable, "-m", module, "--help"], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and "--pickable-by" in done.stdout


# --- parse_agent_tasks_table


def test_the_function_returns_every_row_in_the_tables_order():
    next_step = "Ask **agy**, as [its page](https://example.com/agy) says"
    table = [
        header(),
        line(["waits", "Title of waits", "[tools_manager](https://example.com/tools)", "$agent_task_vetted", "#open, gone", "2", "1", next_step]),
        row("open", blocked_by=""),
        row("finished", state="$agent_task_done"),
        row("dropped", state="$agent_task_dropped"),
    ]
    tasks = parse_agent_tasks_table("Before it.\n\n" + "".join(table) + "\nAfter it.\n")
    assert [(task.task_id, task.title, task.owner, task.state, task.blocked_by, task.next_step) for task in tasks] == [
        ("waits", "Title of waits", "tools_manager", "agent_task_vetted", ("open", "gone"), next_step),
        ("open", "Title of open", "agy", "agent_task_priced", (), "Next for open"),
        ("finished", "Title of finished", "agy", "agent_task_done", (), "Next for finished"),
        ("dropped", "Title of dropped", "agy", "agent_task_dropped", (), "Next for dropped"),
    ]


@pytest.mark.parametrize("text", ["No table here.\n", header() + row("a") + row("b", owner="")], ids=["no table", "a bad row"])
def test_the_function_raises_its_own_error(text):
    with pytest.raises(AgentTasksError):
        parse_agent_tasks_table(text)
