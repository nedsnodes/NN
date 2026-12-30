"""The promises in section 6 of agent_systems__contract: what is read from the text of agent_tasks__list, and which rows are errors."""

import re

import pytest

from nn.agent_systems.agent_tasks.agent_tasks_table__common import AgentTasksError, parse_agent_tasks_table

COLUMNS = ("ID", "Title", "Owner", "$task_progress", "#blocked_by", "NN_savings", "NN_cost", "Next step")


def line(cells) -> str:
    return f"| {' | '.join(cells)} |\n"


def header(columns=COLUMNS) -> str:
    return line(columns) + line(["---"] * len(columns))


def row(task_id, *, owner="agy", state="$agent_task_priced", blocked_by="none", savings="2", cost="1") -> str:
    return line([task_id, f"Title of {task_id}", owner, state, blocked_by, savings, cost, f"Next for {task_id}"])


def ids(text: str) -> list[str]:
    return [task.task_id for task in parse_agent_tasks_table(text)]


def error(text: str) -> str:
    with pytest.raises(AgentTasksError) as raised:
        parse_agent_tasks_table(text)
    return str(raised.value)


def test_every_row_is_returned_in_the_tables_order_with_all_its_fields():
    """The rows have each of the seven states, and prices that can hold anything."""
    next_step = "Ask **agy**, as [its page](https://example.com/agy) says"
    table = [
        header(),
        line(["waits", "Title of waits", "[tools_manager](https://example.com/tools)", "$agent_task_vetted", "#open, gone", "", "", next_step]),
        row("open", blocked_by="", savings="lots", cost="lots"),
        row("finished", state="$agent_task_done", savings="-1", cost="-1"),
        row("dropped", state="$agent_task_dropped"),
        line(["blank", "", "agy", "$agent_task_proposed", "", "", "", ""]),
        row("researched", state="$agent_task_researched"),
        row("tested", state="$agent_task_tested"),
    ]
    tasks = parse_agent_tasks_table("Before it.\n\n" + "".join(table) + "\nAfter it.\n")
    assert [(task.task_id, task.title, task.owner, task.state, task.blocked_by, task.next_step) for task in tasks] == [
        ("waits", "Title of waits", "tools_manager", "agent_task_vetted", ("open", "gone"), next_step),
        ("open", "Title of open", "agy", "agent_task_priced", (), "Next for open"),
        ("finished", "Title of finished", "agy", "agent_task_done", (), "Next for finished"),
        ("dropped", "Title of dropped", "agy", "agent_task_dropped", (), "Next for dropped"),
        ("blank", "", "agy", "agent_task_proposed", (), ""),
        ("researched", "Title of researched", "agy", "agent_task_researched", (), "Next for researched"),
        ("tested", "Title of tested", "agy", "agent_task_tested", (), "Next for tested"),
    ]


# --- the table


def test_the_first_table_with_the_right_header_counts():
    other = line(["Document", "Purpose"]) + line(["---", "---"]) + line(["x", "y"])
    assert ids(f"Index: x\n\n{other}\nHow to read it.\n\n{header()}{row('a')}\nText after it.\n\n{header()}{row('b')}") == ["a"]


@pytest.mark.parametrize("change", [str.upper, str.lower])
def test_the_header_may_be_in_any_case(change):
    assert ids(header([change(column) for column in COLUMNS]) + row("a")) == ["a"]


@pytest.mark.parametrize(
    "columns",
    [
        [],
        [column.replace("$task_progress", "$state") for column in COLUMNS],
        [column.replace("#blocked_by", "#blocked-by") for column in COLUMNS],
        [column.replace("NN_savings", "Benefit $/day") for column in COLUMNS],
        [column.replace("NN_cost", "Cost $/day") for column in COLUMNS],
        [COLUMNS[1], COLUMNS[0], *COLUMNS[2:]],
        COLUMNS[:-1],
    ],
    ids=["no table", "$state", "#blocked-by", "Benefit $/day", "Cost $/day", "another order", "a column less"],
)
def test_any_other_header_is_no_task_table_and_the_error_names_every_column(columns):
    table = header(columns) + line(["a", "A", "agy", "$agent_task_priced", "none", "2", "1", "x"][: len(columns)]) if columns else ""
    message = error("Some text.\n\n" + table)
    assert all(column.lower() in message.lower() for column in COLUMNS)


@pytest.mark.parametrize("line_break", ["\v", "\u2028"], ids=["vertical tab", "U+2028"])
def test_a_soft_line_break_in_a_cell_does_not_end_the_row(line_break):
    broken = line(["b", "Title of b", "agy", "$agent_task_priced", "none", "2", "1", f"Ask agy.{line_break}Then rest."])
    tasks = parse_agent_tasks_table(header() + row("a") + broken + row("c"))
    assert [task.task_id for task in tasks] == ["a", "b", "c"]
    assert all(words in tasks[1].next_step for words in ("Ask agy.", "Then rest."))


def test_a_typed_vertical_bar_is_part_of_its_cell():
    """In the text it stands as \\|."""
    typed = line(["b", "Read \\| write", "agy", "$agent_task_priced", "none", "4", "2", "Run a \\| b."])
    tasks = parse_agent_tasks_table(header() + row("a") + typed + row("c"))
    assert [task.task_id for task in tasks] == ["a", "b", "c"]
    task = tasks[1]
    assert (task.title, task.owner, task.state, task.blocked_by, task.next_step) == ("Read | write", "agy", "agent_task_priced", (), "Run a | b.")


def test_pending_suggestions_are_ignored():
    inserted = line([f"[+SUGGESTED_INS:{cell}]" for cell in ("c", "C", "agy", "$agent_task_priced", "none", "9", "1", "y")])
    tasks = parse_agent_tasks_table(
        header()
        + row("a", state="[-SUGGESTED_DEL:$agent_task_priced][+SUGGESTED_INS:$agent_task_done]")
        + inserted
        + row("b")
        + f"[+SUGGESTED_INS:{row('d').strip()}]\n"
    )
    assert [(task.task_id, task.state) for task in tasks] == [("a", "agent_task_priced"), ("b", "agent_task_priced")]


def test_links_and_asterisks_are_dropped_but_not_in_the_title_and_the_next_step():
    link = "[{}](https://docs.google.com/document/d/ID/edit)".format
    task, other = parse_agent_tasks_table(
        header()
        + row("**a**", owner=link("agy"), state="**$agent_task_vetted**", blocked_by=f"#c, {link('#d')}, {link('c-2')}")
        + line([link("b"), link("Title"), "agy", "$agent_task_priced", "none", "2", "1", f"Read *{link('this')}*"])
    )
    assert (task.task_id, task.owner, task.state, task.blocked_by) == ("a", "agy", "agent_task_vetted", ("c", "d", "c-2"))
    assert (other.task_id, other.title, other.next_step) == ("b", link("Title"), f"Read *{link('this')}*")


# --- the rules for a row


ABOVE = "Index: x\n\n" + header() + row("fine")  # 5 lines, so that a row added to it is line 6


@pytest.mark.parametrize("task_id", ["Bad", "a_b", "a--b", "-a", "a-", "a b", "á", "", "pr-700", "2027-01-02", "700"])
def test_an_unusable_id_is_an_error_that_names_the_line(task_id):
    assert re.search(r"\bline 6\b", error(ABOVE + row(task_id)), re.IGNORECASE)


@pytest.mark.parametrize("cells", [["2", "1"], ["2", "1", "x", "y"]], ids=["too few", "too many"])
def test_a_row_with_another_number_of_cells_is_an_error_that_names_the_line(cells):
    assert re.search(r"\bline 6\b", error(ABOVE + line(["a", "A", "agy", "$agent_task_priced", "none", *cells])), re.IGNORECASE)


@pytest.mark.parametrize("word", ["user", "event"])
def test_a_task_called_like_a_blocker_that_is_no_task_is_an_error_that_names_blocked_by(word):
    message = error(ABOVE + row(word))
    assert re.search(rf"\b{word}\b", message) and "#blocked_by" in message


def test_an_id_that_is_used_twice_is_an_error_that_names_it():
    message = error(header() + row("twice") + row("fine") + row("twice"))
    assert "twice" in message and "fine" not in message


BAD_BLOCKERS = ("the-task", "fine; user", "pr-700", "PR-0", "PR-0700", "2027-02-30", "2027-01-02T25:00", "700", "#700", "2027-1-2")


@pytest.mark.parametrize(
    ("column", "cells"),
    [
        ("Owner", {"owner": ""}),
        *(("$task_progress", {"state": state}) for state in ("$agent_task_started", "agent_task_priced", "$priced", "")),
        *(("#blocked_by", {"blocked_by": blocked_by}) for blocked_by in BAD_BLOCKERS),
    ],
    ids=str,
)
def test_a_row_that_breaks_a_rule_is_an_error_that_names_the_task_and_the_column(column, cells):
    message = error(header() + row("fine", owner="codex") + row("the-task", **cells))
    assert "the-task" in message and column in message


# --- the entries of #blocked_by


@pytest.mark.parametrize("cell", ["", "none", "-", "—"])
def test_no_blockers(cell):
    [task] = parse_agent_tasks_table(header() + row("a", blocked_by=cell))
    assert task.blocked_by == ()


@pytest.mark.parametrize("mark", ["", "#"])
@pytest.mark.parametrize("entry", ["user", "event", "PR-700", "2027-01-02", "2027-01-02T14:00", "2020-01-02"])
def test_the_user_an_event_a_pull_request_and_a_date_are_blockers(entry, mark):
    [task] = parse_agent_tasks_table(header() + row("waiting", blocked_by=mark + entry))
    assert task.blocked_by == (entry,)


@pytest.mark.parametrize(
    ("cell", "blocked_by"),
    [("gone-3", ("gone-3",)), ("#gone-3", ("gone-3",)), ("closed-7, gone-3", ("closed-7", "gone-3")), ("gone-3, gone-4", ("gone-3", "gone-4"))],
)
def test_an_id_that_is_not_in_the_table_is_no_error(cell, blocked_by):
    tasks = parse_agent_tasks_table(header() + row("freed-5", blocked_by=cell) + row("closed-7", state="$agent_task_done"))
    assert tasks[0].blocked_by == blocked_by
