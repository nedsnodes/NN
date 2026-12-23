from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find.agent_tasks_next_unblocked_find import (
    AgentTasksError,
    find_agent_tasks_next_unblocked,
    parse_agent_tasks_table,
    read_agent_tasks_doc_id,
    read_agent_tasks_doc_text,
    run_agent_tasks_next_unblocked_find_cli,
)

HEADER = "| ID | Title | Owner | $state | #blocked-by | Benefit $/day | Cost $/day | Next step |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"

# Shaped like `nn-gdocs read` text of the real doc, with the Drive IDs replaced.
FIXTURE_TEXT = (
    "Index: [NN Working Docs](https://docs.google.com/document/d/WORKING-DOCS-ID/edit) · Owner: nn-leader · Status: #placeholder · #edit\n\n\n\n"
    "How to read and edit the table.\n\n"
    '#blocked-by: the IDs of the tasks this one waits on, comma-separated, or "none".\n\n'
    + HEADER
    + "| create-test-systems-manager | Create test_systems_manager on ned-box | nn-leader | $agent_task_researched | none | about 8 | about 0.5 | Run it |\n"
    "| named-agent-create-tool | Build create_named_agent | nn-leader | $agent_task_proposed | create-test-systems-manager | about 3 | about 0.4 | List steps |\n"
    "| lifecycle-batch-suite | Run the lifecycle batch suite | test_systems_manager | $agent_task_priced | create-test-systems-manager | about 5 | about 1 | Research |\n"
    "| scratchpad-watch-monitor-fix | Fix the watcher | test_systems_manager | $agent_task_proposed | none | about 4 | about 0.1 | Price it |\n"
    "| resume-daemon-follow-ups | Land [the follow-ups](https://github.com/example/pull/1) | agy | $agent_task_tested | none | 2 | 0.2 | Merge |\n"
    "| meta-tools-gdocs-pilot | Pilot meta-tools | nn-leader | $agent_task_priced | none | about 6 | about 1 | Research |\n"
    "| old-done | Done already | nn-leader | $agent_task_done | none | 1 | 1 | — |\n"
    "\nText after the table.\n"
)


def _doc_payload(text: str) -> str:
    return json.dumps({"output_state": "ok", "text": text})


def _runner(stdout: str = "", returncode: int = 0, stderr: str = "", calls: list[list[str]] | None = None):
    def run(command: list[str]) -> subprocess.CompletedProcess[str]:
        if calls is not None:
            calls.append(command)
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

    return run


def _cli(tmp_path: Path, capsys, argv: list[str], run, config: dict | None = None) -> tuple[int, dict, str]:
    config_path = tmp_path / "nn-agents.json"
    if config is not None:
        config_path.write_text(json.dumps(config), encoding="utf-8")
    code = run_agent_tasks_next_unblocked_find_cli(["--config", str(config_path), "--nn-gdocs-bin", "/bin/nn-gdocs-fake", *argv], run=run)
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


# --- parsing ---


def test_parse_reads_every_row_and_fields():
    tasks = parse_agent_tasks_table(FIXTURE_TEXT)
    assert [t.task_id for t in tasks] == [
        "create-test-systems-manager",
        "named-agent-create-tool",
        "lifecycle-batch-suite",
        "scratchpad-watch-monitor-fix",
        "resume-daemon-follow-ups",
        "meta-tools-gdocs-pilot",
        "old-done",
    ]
    first = tasks[0]
    assert (first.owner, first.state, first.blocked_by, first.benefit_per_day, first.cost_per_day, first.price_is_estimate) == (
        "nn-leader",
        "agent_task_researched",
        (),
        8.0,
        0.5,
        True,
    )
    assert tasks[4].price_is_estimate is False
    assert tasks[4].title == "Land [the follow-ups](https://github.com/example/pull/1)"


def test_parse_reads_the_table_as_it_stands_before_pending_suggestions():
    text = (
        HEADER
        + "| a | A | nn-leader | [-SUGGESTED_DEL:$agent_task_priced][+SUGGESTED_INS:$agent_task_done] | none | 2 | 1 | x |\n[+SUGGESTED_INS:| b | B | agy | $agent_task_priced | none | 9 | 1 | y |]\n"
    )
    tasks = parse_agent_tasks_table(text)
    assert [(t.task_id, t.state) for t in tasks] == [("a", "agent_task_priced")]


def test_parse_skips_a_suggested_row_wrapped_cell_by_cell():
    text = (
        HEADER + "| a | A | agy | $agent_task_priced | none | 2 | 1 | x |\n"
        "| [+SUGGESTED_INS:b] | [+SUGGESTED_INS:B] | [+SUGGESTED_INS:agy] | [+SUGGESTED_INS:$agent_task_priced] | [+SUGGESTED_INS:none] | [+SUGGESTED_INS:9] | [+SUGGESTED_INS:1] | [+SUGGESTED_INS:y] |\n"
        "| c | C | agy | $agent_task_priced | none | 3 | 1 | z |\n"
    )
    assert [t.task_id for t in parse_agent_tasks_table(text)] == ["a", "c"]


def test_parse_accepts_multiple_blockers_linked_ids_and_bare_state():
    text = HEADER + "| a | A | agy | agent_task_done | none | 1 | 1 | x |\n| b | B | agy | priced | none | 1 | 1 | x |\n"
    with pytest.raises(AgentTasksError, match='"priced" is not one of'):
        parse_agent_tasks_table(text)
    text = (
        HEADER
        + "| a | A | agy | agent_task_done | none | 1 | 1 | x |\n| b | B | agy | $agent_task_priced | none | 1 | 1 | x |\n| [c](https://x) | C | agy | $agent_task_priced | a, #b | $2 | $1 | x |\n"
    )
    assert parse_agent_tasks_table(text)[2].blocked_by == ("a", "b")


def test_parse_allows_blank_price_only_while_proposed():
    text = HEADER + "| a | A | agy | $agent_task_proposed | none |  |  | price it |\n"
    assert parse_agent_tasks_table(text)[0].ratio is None
    with pytest.raises(AgentTasksError, match=r"is \$agent_task_priced but has no price"):
        parse_agent_tasks_table(HEADER + "| a | A | agy | $agent_task_priced | none |  |  | x |\n")


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("| a | A | agy | $agent_task_priced | none | 1 | 1 |\n", "has 7 cells, not 8"),
        ("| Bad_ID | A | agy | $agent_task_priced | none | 1 | 1 | x |\n", "is not a kebab-case ID"),
        ("| a | A |  | $agent_task_priced | none | 1 | 1 | x |\n", "Owner is blank"),
        ("| a | A | agy | $agent_task_started | none | 1 | 1 | x |\n", "is not one of"),
        ("| a | A | agy | $agent_task_priced | none | lots | 1 | x |\n", '"lots" is not a price'),
        ("| a | A | agy | $agent_task_priced | none | 1 |  | x |\n", "fill in both"),
        ("| a | A | agy | $agent_task_priced | none | 1 | 0 | x |\n", "Cost \\$/day is 0"),
        ("| a | A | agy | $agent_task_priced | a | 1 | 1 | x |\n", "lists itself"),
        ("| a | A | agy | $agent_task_priced | missing | 1 | 1 | x |\n", '"missing", which is not a task ID'),
        ("| user | A | agy | $agent_task_priced | none | 1 | 1 | x |\n", '"user" is reserved for #blocked-by'),
        ("| a | A | agy | $agent_task_priced | none | 1 | 1 | x |\n| a | A2 | agy | $agent_task_priced | none | 1 | 1 | x |\n", "a appear more than once"),
    ],
)
def test_parse_refuses_malformed_rows(row: str, message: str):
    with pytest.raises(AgentTasksError, match=message):
        parse_agent_tasks_table(HEADER + row)


def test_parse_refuses_doc_without_task_table():
    with pytest.raises(AgentTasksError, match="No task table found"):
        parse_agent_tasks_table("Index: x\n\n| Document | Purpose |\n| --- | --- |\n| a | b |\n")


# --- finding ---


def test_find_any_owner_sorts_by_ratio_and_skips_blocked_and_closed():
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(FIXTURE_TEXT))
    ids = [t["id"] for t in result.tasks]
    assert ids == ["scratchpad-watch-monitor-fix", "create-test-systems-manager", "resume-daemon-follow-ups", "meta-tools-gdocs-pilot"]
    assert result.to_json()["next_task_id"] == "scratchpad-watch-monitor-fix"
    assert result.tasks[1]["blocking"] == ["named-agent-create-tool", "lifecycle-batch-suite"]
    assert result.tasks[0]["ratio"] == 40.0
    assert result.output_state == "found"


def test_find_resolves_blockers_across_owners_before_filtering():
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(FIXTURE_TEXT), owner="test_systems_manager")
    assert [t["id"] for t in result.tasks] == ["scratchpad-watch-monitor-fix"]


def test_find_unblocks_once_blocker_is_done_or_dropped():
    for closed in ("$agent_task_done", "$agent_task_dropped"):
        text = HEADER + f"| a | A | agy | {closed} | none | 1 | 1 | x |\n| b | B | codex | $agent_task_priced | a | 3 | 1 | y |\n"
        assert [t["id"] for t in find_agent_tasks_next_unblocked(parse_agent_tasks_table(text), owner="codex").tasks] == ["b"]


def test_find_breaks_ratio_ties_by_tasks_blocked_then_id():
    text = (
        HEADER + "| z | Z | agy | $agent_task_priced | none | 2 | 1 | x |\n"
        "| y | Y | agy | $agent_task_priced | none | 2 | 1 | x |\n"
        "| x | X | agy | $agent_task_priced | none | 2 | 1 | x |\n"
        "| w | W | agy | $agent_task_proposed | z |  |  | x |\n"
    )
    assert [t["id"] for t in find_agent_tasks_next_unblocked(parse_agent_tasks_table(text)).tasks] == ["z", "x", "y"]


def test_find_treats_ratios_equal_to_two_places_as_ties():
    text = (
        HEADER
        + "| a | A | agy | $agent_task_priced | none | 3 | 1 | x |\n| b | B | agy | $agent_task_priced | none | 0.3 | 0.1 | x |\n| c | C | agy | $agent_task_proposed | b |  |  | x |\n"
    )
    assert [t["id"] for t in find_agent_tasks_next_unblocked(parse_agent_tasks_table(text)).tasks] == ["b", "a"]


def test_find_lists_unpriced_tasks_last_with_warning():
    text = HEADER + "| a | A | agy | $agent_task_proposed | none |  |  | price it |\n| b | B | agy | $agent_task_priced | none | 1 | 1 | x |\n"
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(text))
    assert [t["id"] for t in result.tasks] == ["b", "a"]
    assert result.tasks[1]["ratio"] is None
    assert "Not yet priced, listed last: a" in result.warnings[0]


def test_find_none_says_what_blocks_the_owner():
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(FIXTURE_TEXT), owner="nn-leader")
    assert [t["id"] for t in result.tasks] == ["create-test-systems-manager", "meta-tools-gdocs-pilot"]
    text = HEADER + "| a | A | agy | $agent_task_priced | none | 1 | 1 | x |\n| b | B | codex | $agent_task_priced | a | 1 | 1 | x |\n"
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(text), owner="codex")
    assert result.output_state == "none"
    assert "Blocked: b waits on a." in result.reasons[0]


def test_find_user_blocker_always_blocks_and_is_reported():
    text = HEADER + "| a | A | agy | $agent_task_done | none | 1 | 1 | x |\n| b | B | codex | $agent_task_priced | a, user | 9 | 1 | ask the user |\n"
    tasks = parse_agent_tasks_table(text)
    assert tasks[1].blocked_by == ("a", "user")
    result = find_agent_tasks_next_unblocked(tasks, pickable_by="codex")
    assert result.output_state == "none"
    assert "Blocked: b waits on user." in result.reasons[0]
    assert find_agent_tasks_next_unblocked(tasks).tasks == []


def test_find_none_when_owner_has_no_open_task():
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(FIXTURE_TEXT), owner="nobody")
    assert result.output_state == "none"
    assert "No open task for owner nobody" in result.reasons[0]


PICK_TEXT = HEADER + (
    "| mine | Mine, proposed | agy | $agent_task_proposed | none |  |  | price it |\n"
    "| free-good | Unclaimed and passing | unclaimed | $agent_task_priced | none | 10 | 1 | x |\n"
    "| free-low | Unclaimed below the bar | unclaimed | $agent_task_researched | none | 4 | 1 | x |\n"
    "| free-proposed | Unclaimed, not yet past proposed | unclaimed | $agent_task_proposed | none | 50 | 1 | x |\n"
    "| other | Another agent's | codex | $agent_task_priced | none | 100 | 1 | x |\n"
    "| free-blocked | Unclaimed but blocked | unclaimed | $agent_task_priced | other | 20 | 1 | x |\n"
)


def test_pickable_by_takes_own_rows_and_passing_unclaimed_priced_rows_only():
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(PICK_TEXT), pickable_by="agy")
    assert [t["id"] for t in result.tasks] == ["free-good", "mine"]
    assert result.owner == "agy"


def test_pickable_by_bar_is_inclusive():
    text = HEADER + "| edge | At the bar | unclaimed | $agent_task_priced | none | 5 | 1 | x |\n"
    assert [t["id"] for t in find_agent_tasks_next_unblocked(parse_agent_tasks_table(text), pickable_by="agy").tasks] == ["edge"]


def test_pickable_by_none_says_so():
    text = HEADER + "| other | Another agent's | codex | $agent_task_priced | none | 100 | 1 | x |\n"
    result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(text), pickable_by="agy")
    assert result.output_state == "none" and "agy to take" in result.reasons[0] and "Stop here" in result.reasons[0]


def test_owner_and_pickable_by_together_are_refused():
    with pytest.raises(AgentTasksError, match="not both"):
        find_agent_tasks_next_unblocked(parse_agent_tasks_table(PICK_TEXT), owner="agy", pickable_by="agy")


# --- config and nn-gdocs ---


def test_read_doc_id_from_config(tmp_path: Path):
    path = tmp_path / "nn-agents.json"
    path.write_text(json.dumps({"folder_id": "F", "agent_tasks_id": " DOC "}), encoding="utf-8")
    assert read_agent_tasks_doc_id(path) == "DOC"


@pytest.mark.parametrize(
    ("content", "message"),
    [(None, "does not exist"), ("{not json", "is not valid JSON"), ('{"folder_id": "F"}', 'no "agent_tasks_id" key'), ('["x"]', 'no "agent_tasks_id" key')],
)
def test_read_doc_id_refuses_unusable_config(tmp_path: Path, content: str | None, message: str):
    path = tmp_path / "nn-agents.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(AgentTasksError, match=message):
        read_agent_tasks_doc_id(path)


def test_read_doc_text_passes_account_and_returns_text():
    calls: list[list[str]] = []
    assert read_agent_tasks_doc_text("DOC", "nn-gdocs", "claude", _runner(_doc_payload("hello"), calls=calls)) == "hello"
    assert calls == [["nn-gdocs", "--account", "claude", "read", "DOC"]]


@pytest.mark.parametrize(
    ("run", "message"),
    [
        (_runner(returncode=1, stderr="doc not found"), "exited 1: doc not found"),
        (_runner(returncode=2, stderr=""), "exited 2: no message"),
        (_runner(stdout="not json"), "printed no JSON object"),
        (_runner(stdout=json.dumps({"output_state": "ok"})), 'without a "text" field'),
    ],
)
def test_read_doc_text_refuses_failed_reads(run, message: str):
    with pytest.raises(AgentTasksError, match=message):
        read_agent_tasks_doc_text("DOC", "nn-gdocs", None, run)


def test_read_doc_text_reports_a_program_that_cannot_start():
    def run(command: list[str]) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("no such file: nn-gdocs")

    with pytest.raises(AgentTasksError, match="failed to run: no such file"):
        read_agent_tasks_doc_text("DOC", "nn-gdocs", None, run)


# --- CLI ---


def test_cli_found_exits_0(tmp_path: Path, capsys):
    calls: list[list[str]] = []
    code, out, err = _cli(tmp_path, capsys, ["--owner", "nn-leader"], _runner(_doc_payload(FIXTURE_TEXT), calls=calls), config={"agent_tasks_id": "DOC"})
    assert code == 0 and out["output_state"] == "found" and out["owner"] == "nn-leader"
    assert out["next_task_id"] == "create-test-systems-manager"
    assert calls[0][-2:] == ["read", "DOC"]
    assert err == ""


def test_cli_pickable_by(tmp_path: Path, capsys):
    code, out, _ = _cli(tmp_path, capsys, ["--pickable-by", "agy"], _runner(_doc_payload(PICK_TEXT)), config={"agent_tasks_id": "DOC"})
    assert code == 0 and out["next_task_id"] == "free-good" and out["owner"] == "agy"


def test_cli_none_exits_1(tmp_path: Path, capsys):
    code, out, _ = _cli(tmp_path, capsys, ["--owner", "nobody"], _runner(_doc_payload(FIXTURE_TEXT)), config={"agent_tasks_id": "DOC"})
    assert code == 1 and out["output_state"] == "none" and out["tasks"] == []


def test_cli_doc_id_flag_skips_config(tmp_path: Path, capsys):
    calls: list[list[str]] = []
    code, _, _ = _cli(tmp_path, capsys, ["--doc-id", "OTHER"], _runner(_doc_payload(FIXTURE_TEXT), calls=calls))
    assert code == 0 and calls[0][-1] == "OTHER"


def test_cli_missing_config_exits_2_with_json(tmp_path: Path, capsys):
    code, out, err = _cli(tmp_path, capsys, [], _runner(_doc_payload(FIXTURE_TEXT)))
    assert code == 2 and out["output_state"] == "error"
    assert "pass --doc-id DOC-ID" in out["reasons"][0]
    assert err.startswith("agent_tasks_next_unblocked_find: ")


def test_cli_malformed_table_exits_2(tmp_path: Path, capsys):
    code, out, _ = _cli(tmp_path, capsys, [], _runner(_doc_payload("no table here")), config={"agent_tasks_id": "DOC"})
    assert code == 2 and "No task table found" in out["reasons"][0]


def test_cli_unexpected_exception_exits_2(tmp_path: Path, capsys):
    def run(command: list[str]) -> subprocess.CompletedProcess[str]:
        raise RuntimeError("boom")

    code, out, err = _cli(tmp_path, capsys, [], run, config={"agent_tasks_id": "DOC"})
    assert code == 2 and out["reasons"] == ["boom"] and "boom" in err


def test_cli_bad_argument_exits_2_with_empty_stdout(capsys):
    with pytest.raises(SystemExit) as exit_info:
        run_agent_tasks_next_unblocked_find_cli(["--no-such-flag"])
    assert exit_info.value.code == 2
    assert capsys.readouterr().out == ""
