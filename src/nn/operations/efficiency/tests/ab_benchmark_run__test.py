"""Tests of efficiency__contract section 4. IDs such as B9 are rows of efficiency__test_plan.

The first part replaces the harness with an executor. The second part, "Fake programs", tests the † promises: how
claude, codex and agy are run. Each of its tests puts a fake program on PATH, built from "What it reads from each
program" in the contract.
"""

import contextlib
import copy
import itertools
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from nn.operations.efficiency.ab_benchmark_run import (
    ABPlanError,
    ExecutionOutcome,
    load_ab_plan,
    parse_ab_plan,
    resolve_context_window,
    run_ab_benchmark,
    run_ab_benchmark_cli,
)
from nn.operations.efficiency.run_record__common import (
    HarnessLogError,
    HarnessLogReading,
    RunQuality,
    RunTokens,
    read_run_records,
)

MODEL = "claude-opus-5-6"
STARTED = "2026-12-08T06:00:00Z"
BUILT_IN_MODELS = [
    "claude-opus-5-6",
    "claude-opus-5-5",
    "claude-sonnet-5-6",
    "claude-sonnet-5-5",
    "claude-haiku-5-5",
    "claude-fable-5-2",
    "opus",
    "sonnet",
    "haiku",
    "fable",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
    "gpt-6.2-sol",
    "gpt-6.2-astra",
]


def variant(name="A", **fields):
    return {"name": name, "harness": "claude-code", "model": MODEL} | fields


def task(task_id="t1", **fields):
    return {"task_id": task_id, "prompt": "hi", "quality_measure": "probe"} | fields


def plan_data(tasks=None, variants=None, **fields):
    return {"name": "demo", "order": "grouped", "tasks": tasks or [task()], "variants": variants or [variant()]} | fields


def reading(**fields):
    values = {
        "harness": "claude-code",
        "model": MODEL,
        "started_at": "2026-12-08T06:00:01Z",
        "wall_s": 9.0,
        "calls": 3,
        "tokens": RunTokens(input_uncached=10, cache_write=20, cache_read=30, output=40, reasoning=5),
        "filled_start": 50,
        "filled_end": 60,
        "filled_peak": 70,
        "compactions": 1,
        "window": 500_000,
        "source_log": "session.jsonl",
    }
    return HarnessLogReading(**(values | fields))


def outcome(status="ok", **fields):
    values = {"started_at": STARTED, "wall_s": 2.0, "response_text": "PASS"}
    if status != "ok":
        values["error"] = "it broke"
    return ExecutionOutcome(status=status, **(values | fields))


def benchmark(tmp_path, data, executor, *, reader=None, **kwargs):
    """Run a plan. By default every log reads as reading()."""
    reader = reader or (lambda path, since=None: reading(source_log=str(path)))
    return run_ab_benchmark(
        parse_ab_plan(data, base_dir=tmp_path),
        output_jsonl=tmp_path / "out" / "runs.jsonl",
        logs_dir=tmp_path / "out" / "logs",
        executor=executor,
        log_readers=dict.fromkeys(["claude-code", "codex", "agy"], reader),
        base_dir=tmp_path,
        **kwargs,
    )


def saved(tmp_path):
    return list(read_run_records(tmp_path / "out" / "runs.jsonl"))


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    return path


def unreadable(path, since=None):
    raise HarnessLogError(f"{path}: unreadable")


# B1: plan checks


def test_plan_defaults():
    data = plan_data()
    del data["order"]
    plan = parse_ab_plan(data)
    assert (plan.name, plan.runs_per_cell, plan.seed, plan.order) == ("demo", 1, 0, "interleaved")
    (only,) = plan.variants
    assert (only.effort, only.warm_mode, only.timeout_s, only.tool_mode) == ("", "stateless", 180, "none")


@pytest.mark.parametrize(
    "given, used",
    [(0.5, 0.5), (999_999.5, 999_999.5), (1_000_000, 1_000_000), (1_000_000.5, 1_000_000), (1e308, 1_000_000)],
    ids=["small", "just under", "at the cap", "just over", "huge"],
)
def test_timeout_above_1_000_000_counts_as_1_000_000(given, used):
    assert parse_ab_plan(plan_data(variants=[variant(timeout_s=given)])).variants[0].timeout_s == used


def test_plan_ignores_unknown_fields_and_returns_lists_as_tuples():
    data = plan_data(variants=[variant(prereq_files=["a.md"], tool_mode="read_only_mcp", allowed_mcp_tools=["s/t"], extra=1)], extra=1)
    plan = parse_ab_plan(data)
    assert isinstance(plan.tasks, tuple) and isinstance(plan.variants, tuple)
    assert plan.variants[0].prereq_files == ("a.md",)
    assert plan.variants[0].allowed_mcp_tools == ("s/t",)


@pytest.mark.parametrize(
    "fields, name",
    [
        ({"name": " "}, "name"),
        ({"name": 5}, "name"),
        ({"runs_per_cell": 0}, "runs_per_cell"),
        ({"runs_per_cell": 1.5}, "runs_per_cell"),
        ({"runs_per_cell": True}, "runs_per_cell"),
        ({"seed": "1"}, "seed"),
        ({"seed": True}, "seed"),
        ({"seed": False}, "seed"),
        ({"order": "random"}, "order"),
        ({"tasks": []}, "tasks"),
        ({"tasks": [task(), task()]}, "task_id"),
        ({"tasks": [task(" ")]}, "task_id"),
        ({"tasks": [task(quality_measure="")]}, "quality_measure"),
        ({"tasks": [task(prompt=" ")]}, "prompt"),
        ({"tasks": [task(prompt_file="f.md")]}, "prompt"),
        ({"tasks": [{"task_id": "t1", "prompt_file": "blank.md", "quality_measure": "probe"}]}, r"prompt_file|blank\.md"),
        ({"tasks": [task(expected_substring=1)]}, "expected_substring"),
        ({"variants": []}, "variants"),
        ({"variants": [variant(), variant()]}, "name"),
        ({"variants": [variant(" ")]}, "name"),
        ({"variants": [variant(model="")]}, "model"),
        ({"variants": [variant(harness="gemini")]}, "harness"),
        ({"variants": [variant(effort=1)]}, "effort"),
        ({"variants": [variant(prefix_text=1)]}, "prefix_text"),
        ({"variants": [variant(prereq_files="a.md")]}, "prereq_files"),
        ({"variants": [variant(warm_mode="hot")]}, "warm_mode"),
        *[({"variants": [variant(timeout_s=bad)]}, "timeout_s") for bad in (0, -1, "9", True, float("nan"), float("inf"), 10**400)],
        *[({"variants": [variant(cwd=bad)]}, "cwd") for bad in ("work", "./work", "", 5)],
        ({"variants": [variant(tool_mode="all")]}, "tool_mode"),
        ({"variants": [variant(tool_mode="read_only_mcp")]}, "allowed_mcp_tools"),
        ({"variants": [variant(tool_mode="read_only_mcp", allowed_mcp_tools=["server/*"])]}, "allowed_mcp_tools"),
        ({"variants": [variant(tool_mode="read_only_mcp", allowed_mcp_tools=["no-slash"])]}, "allowed_mcp_tools"),
    ],
)
def test_bad_plan_value_names_the_field(tmp_path, fields, name):
    (tmp_path / "f.md").write_text("hi", encoding="utf-8")
    (tmp_path / "blank.md").write_text(" \n", encoding="utf-8")
    with pytest.raises(ABPlanError, match=name):
        parse_ab_plan(plan_data() | fields, base_dir=tmp_path)


@pytest.mark.parametrize(
    "path, name",
    [
        (["name"], "name"),
        (["tasks"], "tasks"),
        (["variants"], "variants"),
        (["tasks", 0, "task_id"], "task_id"),
        (["tasks", 0, "quality_measure"], "quality_measure"),
        (["tasks", 0, "prompt"], "prompt"),
        (["variants", 0, "name"], "name"),
        (["variants", 0, "model"], "model"),
        (["variants", 0, "harness"], "harness"),
    ],
)
def test_missing_plan_field_is_named(path, name):
    data = copy.deepcopy(plan_data())
    target = data
    for step in path[:-1]:
        target = target[step]
    del target[path[-1]]
    with pytest.raises(ABPlanError, match=name):
        parse_ab_plan(data)


def test_plan_file_reads_prompt_file_from_its_own_directory(tmp_path):
    (tmp_path / "task.md").write_text("Review this doc.", encoding="utf-8")
    data = plan_data(tasks=[{"task_id": "t1", "prompt_file": "task.md", "quality_measure": "probe"}])
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_ab_plan(path).tasks[0].prompt == "Review this doc."


@pytest.mark.parametrize("content", [None, "{bad", "[]"])
def test_unusable_plan_file_is_a_plan_error(tmp_path, content):
    path = tmp_path / "plan.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(ABPlanError):
        load_ab_plan(path)


def test_missing_prompt_file_is_named(tmp_path):
    data = plan_data(tasks=[{"task_id": "t1", "prompt_file": "gone.md", "quality_measure": "probe"}])
    with pytest.raises(ABPlanError, match=r"prompt_file|gone\.md"):
        parse_ab_plan(data, base_dir=tmp_path)


# B2: everything is checked before the first run


def test_missing_prereq_file_stops_before_any_run(tmp_path, log):
    ran = []

    def executor(v, t, run_index, logs_dir, sha):
        ran.append(v.name)
        return outcome(log_path=log)

    data = plan_data(variants=[variant("A"), variant("B", prereq_files=["gone.md"])])
    with pytest.raises(ABPlanError, match=r"prereq_files|gone\.md"):
        benchmark(tmp_path, data, executor)
    assert ran == []


# B3: order


def order_of(tmp_path, log, data):
    seen = []

    def executor(v, t, run_index, logs_dir, sha):
        seen.append((v.name, run_index, t.task_id))
        return outcome(log_path=log)

    benchmark(tmp_path, data, executor)
    return seen


def test_grouped_order_is_variant_then_run_index_then_task(tmp_path, log):
    data = plan_data(tasks=[task("t1"), task("t2")], variants=[variant("B"), variant("A")], runs_per_cell=2)
    assert order_of(tmp_path, log, data) == [(v, r, t) for v in "BA" for r in (1, 2) for t in ("t1", "t2")]


def test_interleaved_order_shuffles_variants_within_each_task_and_repeats_by_seed(tmp_path, log):
    data = plan_data(
        tasks=[task("t1"), task("t2")],
        variants=[variant("A"), variant("B"), variant("C")],
        runs_per_cell=20,
        order="interleaved",
        seed=3,
    )
    seen = order_of(tmp_path, log, data)
    groups = [seen[i : i + 3] for i in range(0, len(seen), 3)]
    assert [{(r, t) for _, r, t in g} for g in groups] == [{(r, t)} for r in range(1, 21) for t in ("t1", "t2")]
    orders = [tuple(v for v, _, _ in g) for g in groups]
    assert all(sorted(o) == ["A", "B", "C"] for o in orders)
    assert len(set(orders)) > 1
    assert order_of(tmp_path, log, data) == seen


# B4: records are written as each run ends


def test_each_record_is_saved_before_the_next_run_and_returned_in_order(tmp_path, log):
    saved_before = []

    def executor(v, t, run_index, logs_dir, sha):
        path = tmp_path / "out" / "runs.jsonl"
        saved_before.append(len(saved(tmp_path)) if path.exists() else 0)
        return outcome("error" if run_index == 1 else "ok", log_path=log)

    records = benchmark(tmp_path, plan_data(runs_per_cell=3), executor)
    assert saved_before == [0, 1, 2]
    assert [r.run_index for r in records] == [1, 2, 3]
    assert [r.status for r in records] == ["error", "ok", "ok"]
    assert saved(tmp_path) == records


def test_existing_output_lines_are_kept(tmp_path, log):
    path = tmp_path / "out" / "runs.jsonl"
    benchmark(tmp_path, plan_data(), lambda *a: outcome(log_path=log))
    before = path.read_bytes()
    benchmark(tmp_path, plan_data(), lambda *a: outcome(log_path=log))
    assert path.read_bytes().startswith(before)
    assert len(saved(tmp_path)) == 2


# B5: exceptions stop the benchmark


@pytest.mark.parametrize("broken", ["executor", "reader", "scorer"])
def test_exception_stops_the_benchmark_and_keeps_finished_runs(tmp_path, log, broken):
    calls = {"executor": 0, "reader": 0, "scorer": 0}

    def step(name, result):
        calls[name] += 1
        if name == broken and calls[name] == 2:
            raise RuntimeError("stop here")
        return result

    with pytest.raises(RuntimeError, match="stop here"):
        benchmark(
            tmp_path,
            plan_data(runs_per_cell=3),
            lambda *a: step("executor", outcome(log_path=log)),
            reader=lambda path, since=None: step("reader", reading()),
            scorer=lambda t, text: step("scorer", RunQuality("probe", 1)),
        )
    assert [r.run_index for r in saved(tmp_path)] == [1]


@pytest.mark.parametrize("broken", ["executor", "reader", "scorer"])
def test_invalid_value_from_the_callers_function_stops_the_benchmark(tmp_path, log, broken):
    def bad(name, run_index):
        return name == broken and run_index == 2

    runs = []

    def executor(v, t, run_index, logs_dir, sha):
        runs.append(run_index)
        return outcome(log_path=log, cost_usd=-1 if bad("executor", run_index) else 1)

    with pytest.raises(Exception):  # noqa: B017  the contract doesn't name the exception
        benchmark(
            tmp_path,
            plan_data(runs_per_cell=3),
            executor,
            reader=lambda path, since=None: reading(calls=-1 if bad("reader", runs[-1]) else 1),
            scorer=lambda t, text: RunQuality("probe", -1 if bad("scorer", runs[-1]) else 1),
        )
    assert runs == [1, 2]
    assert [r.run_index for r in saved(tmp_path)] == [1]


# B6: quality


@pytest.mark.parametrize(
    "expected, answer, value",
    [("PASS", "all PASS here", 1), ("PASS", "pass", 0), (None, "PASS", None)],
)
def test_default_quality(tmp_path, log, expected, answer, value):
    data = plan_data(tasks=[task(expected_substring=expected)])
    (record,) = benchmark(tmp_path, data, lambda *a: outcome(log_path=log, response_text=answer))
    assert (record.quality.measure, record.quality.value) == ("probe", value)


def test_scorer_replaces_the_rule_and_sees_only_ok_runs(tmp_path, log):
    seen = []

    def scorer(t, text):
        seen.append((t.task_id, text))
        return RunQuality("mine", 0.5)

    def executor(v, t, run_index, logs_dir, sha):
        return outcome(["ok", "error", "timed_out"][run_index - 1], log_path=log)

    data = plan_data(tasks=[task(expected_substring="PASS")], runs_per_cell=3)
    records = benchmark(tmp_path, data, executor, scorer=scorer)
    assert seen == [("t1", "PASS")]
    assert [r.quality.value for r in records] == [0.5, None, None]
    assert records[0].quality.measure == "mine"


# B7: what comes from the reading, and what from the outcome


def test_record_takes_usage_from_the_log_and_time_and_cost_from_the_outcome(tmp_path, log):
    data = plan_data(variants=[variant(effort="high")])
    logged = reading(model="claude-sonnet-5-6")
    (record,) = benchmark(tmp_path, data, lambda *a: outcome(log_path=log, cost_usd=0.25), reader=lambda path, since=None: logged)
    assert record.tokens == logged.tokens
    context = record.context
    assert (context.filled_start, context.filled_end, context.filled_peak) == (50, 60, 70)
    assert (context.compactions, context.window) == (1, 500_000)
    assert (record.turns, record.model, record.started_at) == (3, "claude-sonnet-5-6", "2026-12-08T06:00:01Z")
    assert (record.wall_s, record.cost_usd) == (2.0, 0.25)
    assert (record.harness, record.effort, record.variant, record.task_id) == ("claude-code", "high", "A", "t1")


def test_log_without_model_or_start_uses_the_plan_and_the_outcome(tmp_path, log):
    empty = reading(model="", started_at="")
    (record,) = benchmark(tmp_path, plan_data(), lambda *a: outcome(log_path=log), reader=lambda path, since=None: empty)
    assert (record.model, record.started_at) == (MODEL, STARTED)


# B8: missing and unreadable logs


@pytest.mark.parametrize("harness", ["claude-code", "codex", "agy"])
def test_ok_run_without_a_reading_is_an_error_with_zero_usage(tmp_path, harness):
    (record,) = benchmark(tmp_path, plan_data(variants=[variant(harness=harness)]), lambda *a: outcome())
    assert record.status == "error" and record.error
    tokens, context = record.tokens, record.context
    assert (tokens.input_uncached, tokens.cache_write, tokens.cache_read, tokens.output, record.turns) == (0, 0, 0, 0, 0)
    assert (context.filled_start, context.filled_end, context.filled_peak, context.compactions) == (0, 0, 0, 0)
    assert context.window > 0


def test_unreadable_log_makes_an_ok_run_an_error_even_with_a_fallback_reading(tmp_path, log):
    executor = lambda *a: outcome(log_path=log, fallback_reading=reading())
    (record,) = benchmark(tmp_path, plan_data(), executor, reader=unreadable)
    assert record.status == "error" and record.error
    assert record.tokens.output == 0


def test_fallback_reading_is_used_when_there_is_no_log_path(tmp_path):
    (record,) = benchmark(tmp_path, plan_data(), lambda *a: outcome(fallback_reading=reading()))
    assert record.status == "ok"
    assert (record.tokens.output, record.turns) == (40, 3)


@pytest.mark.parametrize("readable", [True, False])
def test_timed_out_run_stays_timed_out(tmp_path, log, readable):
    reader = None if readable else unreadable
    (record,) = benchmark(tmp_path, plan_data(), lambda *a: outcome("timed_out", log_path=log), reader=reader)
    assert record.status == "timed_out" and record.error
    assert record.tokens.output == (40 if readable else 0)


@pytest.mark.parametrize("status", ["error", "timed_out"])
@pytest.mark.parametrize("error", [None, ""])
def test_failed_outcome_without_a_reason_is_recorded_with_an_error_text(tmp_path, log, status, error):
    (record,) = benchmark(tmp_path, plan_data(), lambda *a: outcome(status, log_path=log, error=error))
    assert record.status == status and record.error.strip()
    assert saved(tmp_path) == [record]


# B9: a failed run keeps its cost, and its tokens when the log can be read


@pytest.mark.parametrize("readable", [True, False])
def test_failed_run_keeps_its_cost_and_the_tokens_it_can_read(tmp_path, log, readable):
    reader = None if readable else unreadable
    (record,) = benchmark(tmp_path, plan_data(), lambda *a: outcome("error", log_path=log, cost_usd=0.75), reader=reader)
    assert (record.status, record.cost_usd) == ("error", 0.75)
    assert record.error
    assert record.tokens.output == (40 if readable else 0)


def test_failed_run_without_a_log_keeps_only_its_cost(tmp_path):
    (record,) = benchmark(tmp_path, plan_data(), lambda *a: outcome("error", cost_usd=0.75))
    assert (record.status, record.cost_usd, record.tokens.output, record.turns) == ("error", 0.75, 0, 0)


# B10: since


@pytest.mark.parametrize(
    "harness, parent, since",
    [("claude-code", "base-1", STARTED), ("claude-code", None, None), ("codex", "base-1", None), ("agy", None, None)],
)
def test_since_is_passed_only_for_a_claude_code_fork(tmp_path, log, harness, parent, since):
    seen = []

    def reader(path, since=None):
        seen.append((path, since))
        return reading()

    data = plan_data(variants=[variant(harness=harness)])
    benchmark(tmp_path, data, lambda *a: outcome(log_path=log, parent_session_id=parent), reader=reader)
    assert seen == [(log, since)]


# B11: context window


def test_window_comes_from_the_log_then_the_override_then_the_built_in():
    assert resolve_context_window(MODEL, 5, {MODEL: 7}) == 5
    assert resolve_context_window(MODEL, None, {MODEL: 7}) == 7
    assert resolve_context_window(MODEL, 0, {MODEL: 7}) == 7
    assert resolve_context_window(MODEL, None, {"other": 7}) == resolve_context_window(MODEL, None)


@pytest.mark.parametrize("model", BUILT_IN_MODELS)
def test_built_in_window_covers_the_model_and_longer_names(model):
    window = resolve_context_window(model, None)
    assert window > 0
    assert resolve_context_window(f"{model}-high", None) > 0


def test_unknown_window_and_bad_override_are_plan_errors():
    with pytest.raises(ABPlanError):
        resolve_context_window("mystery-model", None)
    for bad in (0, -1):
        with pytest.raises(ABPlanError):
            resolve_context_window(MODEL, None, {MODEL: bad})


def test_unknown_window_stops_the_benchmark_without_recording_that_run(tmp_path, log):
    windows = iter([500_000, None])
    data = plan_data(variants=[variant(model="mystery-model")], runs_per_cell=3)
    with pytest.raises(ABPlanError):
        benchmark(
            tmp_path,
            data,
            lambda *a: outcome(log_path=log),
            reader=lambda path, since=None: reading(model="mystery-model", window=next(windows)),
        )
    assert [r.run_index for r in saved(tmp_path)] == [1]


@pytest.mark.parametrize("planned, logged, known", [("mystery-model", MODEL, True), (MODEL, "mystery-model", False), (MODEL, "", True)])
def test_window_is_that_of_the_model_in_the_log_or_else_the_plans(tmp_path, log, planned, logged, known):
    def run():
        return benchmark(
            tmp_path,
            plan_data(variants=[variant(model=planned)]),
            lambda *a: outcome(log_path=log),
            reader=lambda path, since=None: reading(model=logged, window=None),
        )

    if known:
        assert run()[0].context.window == resolve_context_window(MODEL, None)
    else:
        with pytest.raises(ABPlanError):
            run()


def test_window_overrides_reach_the_record(tmp_path, log):
    data = plan_data(variants=[variant(model="mystery-model")])
    no_window = reading(model="mystery-model", window=None)
    (record,) = benchmark(
        tmp_path,
        data,
        lambda *a: outcome(log_path=log),
        reader=lambda path, since=None: no_window,
        window_overrides={"mystery-model": 1234},
    )
    assert record.context.window == 1234


# B12: prereq_sha256


def test_prereq_hash_repeats_and_changes_with_content(tmp_path, log):
    first, second = tmp_path / "a.md", tmp_path / "b.md"
    first.write_text("one", encoding="utf-8")
    second.write_text("two", encoding="utf-8")
    passed = []

    def executor(v, t, run_index, logs_dir, sha):
        passed.append(sha)
        return outcome(log_path=log)

    def hash_of(files):
        (record,) = benchmark(tmp_path, plan_data(variants=[variant(prereq_files=files)]), executor)
        assert passed[-1] == record.prereq_sha256
        return record.prereq_sha256

    assert hash_of([]) is None
    before = hash_of(["a.md", "b.md"])
    assert before and hash_of(["a.md", "b.md"]) == before
    second.write_text("changed", encoding="utf-8")
    assert hash_of(["a.md", "b.md"]) != before


# B13: time between runs of one variant


def test_inter_call_elapsed_is_the_gap_since_the_same_variant_ended(tmp_path, log):
    now = [100.0]

    def executor(v, t, run_index, logs_dir, sha):
        now[0] += {"A": 5.0, "B": 3.0}[v.name]
        return outcome(log_path=log)

    data = plan_data(tasks=[task("t1"), task("t2")], variants=[variant("A"), variant("B")], order="interleaved", runs_per_cell=2)
    records = benchmark(tmp_path, data, executor, clock=lambda: now[0])
    seconds = {"A": 5.0, "B": 3.0}
    ended, start = {}, 100.0
    for record in records:
        gap = record.inter_call_elapsed_s
        assert gap == (pytest.approx(start - ended[record.variant]) if record.variant in ended else None)
        start += seconds[record.variant]
        ended[record.variant] = start


# B14, B15: the command, with no harness on PATH


def write_plan(tmp_path, **fields):
    path = tmp_path / "plan.json"
    data = plan_data(variants=[variant(name, cwd=str(tmp_path), harness=h) for name, h in [("A", "claude-code"), ("B", "codex"), ("C", "agy")]])
    path.write_text(json.dumps(data | fields), encoding="utf-8")
    return path


def test_missing_programs_make_every_run_an_error_and_the_command_exits_1(tmp_path, capsys):
    output = tmp_path / "out" / "runs.jsonl"
    assert run_ab_benchmark_cli(["--plan", str(write_plan(tmp_path)), "--output", str(output)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert (result["plan"], result["total_runs"], result["ok_runs"]) == ("demo", 3, 0)
    assert result["output"] == str(output)
    assert [(r.variant, r.status) for r in read_run_records(output)] == [("A", "error"), ("B", "error"), ("C", "error")]


def exits_2_with_a_reason_and_no_stdout(capsys, argv):
    assert run_ab_benchmark_cli(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip()


@pytest.mark.parametrize("content", [None, "{bad", "[]", '{"name": "x"}'])
def test_command_exits_2_for_an_unusable_plan(tmp_path, capsys, content):
    path = tmp_path / "plan.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    exits_2_with_a_reason_and_no_stdout(capsys, ["--plan", str(path), "--output", str(tmp_path / "runs.jsonl")])
    assert not (tmp_path / "runs.jsonl").exists()


@pytest.mark.parametrize(
    "fields",
    [
        {"tasks": [{"task_id": "t1", "prompt_file": "gone.md", "quality_measure": "probe"}]},
        {"variants": [variant(prereq_files=["gone.md"])]},
    ],
)
def test_command_exits_2_for_a_missing_file_named_by_the_plan(tmp_path, capsys, fields):
    plan = write_plan(tmp_path, **fields)
    exits_2_with_a_reason_and_no_stdout(capsys, ["--plan", str(plan), "--output", str(tmp_path / "runs.jsonl")])


def test_command_exits_2_for_a_relative_cwd_before_any_run(tmp_path, capsys):
    plan = write_plan(tmp_path, variants=[variant("A", cwd=str(tmp_path)), variant("B", cwd="work")])
    exits_2_with_a_reason_and_no_stdout(capsys, ["--plan", str(plan), "--output", str(tmp_path / "runs.jsonl")])
    assert not (tmp_path / "runs.jsonl").exists()


@pytest.mark.parametrize("blocked", ["output", "output_parent", "logs"])
def test_command_exits_2_when_output_or_logs_cannot_be_written(tmp_path, capsys, blocked):
    (tmp_path / "a_file").write_text("", encoding="utf-8")
    (tmp_path / "a_dir").mkdir()
    output = {"output": tmp_path / "a_dir", "output_parent": tmp_path / "a_file" / "runs.jsonl", "logs": tmp_path / "runs.jsonl"}[blocked]
    argv = ["--plan", str(write_plan(tmp_path)), "--output", str(output)]
    if blocked == "logs":
        argv += ["--logs-dir", str(tmp_path / "a_file")]
    exits_2_with_a_reason_and_no_stdout(capsys, argv)


def test_command_exits_2_for_an_unknown_context_window(tmp_path, capsys):
    plan = write_plan(tmp_path, variants=[variant(model="mystery-model", cwd=str(tmp_path))])
    exits_2_with_a_reason_and_no_stdout(capsys, ["--plan", str(plan), "--output", str(tmp_path / "runs.jsonl")])


@pytest.mark.parametrize("argv", [[], ["--plan", "p.json"], ["--output", "o.jsonl"], ["--plan", "p.json", "--output", "o.jsonl", "--nope"]])
def test_command_rejects_bad_arguments(capsys, argv):
    with pytest.raises(SystemExit) as stopped:
        run_ab_benchmark_cli(argv)
    assert stopped.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip()


def test_help_exits_0():
    with pytest.raises(SystemExit) as stopped:
        run_ab_benchmark_cli(["--help"])
    assert stopped.value.code == 0


def test_real_command_exits_2_without_a_traceback(tmp_path):
    command = [sys.executable, "-m", "nn.operations.efficiency.ab_benchmark_run", "--plan", str(tmp_path / "gone.json"), "--output", str(tmp_path / "o.jsonl")]
    done = subprocess.run(command, check=False, capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout) == (2, "")
    assert done.stderr.strip() and "Traceback" not in done.stderr


# Fake programs

# Plays the next reply in its replies file, and notes how it was called.
# In a log, NOW becomes the current time and BASE_TIME the time of the first call.
FAKE = """#!{python}
import datetime, json, os, pathlib, subprocess, sys, time
folder = pathlib.Path({folder!r})
number = len(list(folder.glob("call-*")))
reply = json.loads((folder / "replies").read_text())[number]
argv = sys.argv[1:]
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
stdin = None
if reply["reads"]:
    stdin = sys.stdin.readline() if {name!r} == "agy" else sys.stdin.read()
file = argv[argv.index("--system-prompt-file") + 1] if "--system-prompt-file" in argv else None
call = {{"argv": argv, "stdin": stdin, "cwd": os.getcwd(), "now": now, "file": file, "file_text": file and pathlib.Path(file).read_text()}}
(folder / f"call-{{number}}").write_text(json.dumps(call))
base_time = json.loads((folder / "call-0").read_text())["now"]
for name, text in reply["logs"].items():
    path = pathlib.Path.home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("NOW", now).replace("BASE_TIME", base_time))
print(reply["stderr"], file=sys.stderr, flush=True)
for part in reply["stdout"].splitlines() if reply["gap"] else [reply["stdout"]]:
    print(part, flush=True)
    time.sleep(reply["gap"])
print(reply["partial"], end="", flush=True)
if reply["leaves_child"]:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(25)"], start_new_session=True)
    (folder / "child").write_text(str(child.pid))
if reply["closes"]:
    os.close(1)
    os.close(2)
(folder / "sleeping").touch()
stop = time.monotonic() + reply["sleep"]
while time.monotonic() < stop:
    if reply["repeats"]:
        print(reply["repeats"], flush=True)
    time.sleep(0.01)
sys.exit(reply["exit"])
"""
TIME_LIMIT = 0.5  # seconds: short, but several times what a fake needs to start and reach its sleep
MODELS = {"claude-code": "claude-opus-5-6", "codex": "gpt-6.2-sol", "agy": "gemini-4-neon"}


def reply(stdout="", *, stderr="", exit=0, logs=None, sleep=0, gap=0, reads=True, partial="", repeats="", closes=False, leaves_child=False):
    """What the fake does: gap is the seconds after each line, partial ends without a newline, repeats is printed while it sleeps.

    Before it sleeps, closes shuts stdout and stderr, and leaves_child starts a program that holds them open for 25 seconds.
    """
    text = stdout if isinstance(stdout, str) else "\n".join(json.dumps(line) for line in stdout)
    return {"stdout": text, "stderr": stderr, "exit": exit, "logs": logs or {}} | {
        "sleep": sleep,
        "gap": gap,
        "reads": reads,
        "partial": partial,
        "repeats": repeats,
        "closes": closes,
        "leaves_child": leaves_child,
    }


@pytest.fixture
def program(tmp_path, monkeypatch):
    """Install a fake program with its replies. Returns a function that lists the calls it got."""

    def install(name, replies):
        folder = tmp_path / f"fake-{name}"
        folder.mkdir()
        (folder / "replies").write_text(json.dumps(replies), encoding="utf-8")
        path = tmp_path / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(FAKE.format(python=sys.executable, folder=str(folder), name=name), encoding="utf-8")
        path.chmod(0o755)
        monkeypatch.setenv("PATH", str(path.parent))
        return lambda: [json.loads((folder / f"call-{n}").read_text()) for n in range(len(list(folder.glob("call-*"))))]

    return install


@pytest.fixture
def run_variant(tmp_path):
    def run(harness, *, runs=1, prompt="THE PROMPT", expected="one\ntwo", names=("A",), **variant):
        (tmp_path / "work").mkdir(exist_ok=True)
        data = {
            "name": "demo",
            "runs_per_cell": runs,
            "order": "grouped",
            "tasks": [{"task_id": "t1", "prompt": prompt, "quality_measure": "probe", "expected_substring": expected}],
            "variants": [
                {"name": name, "harness": harness, "model": MODELS[harness], "cwd": str(tmp_path / "work"), "timeout_s": 30} | variant for name in names
            ],
        }
        return run_ab_benchmark(parse_ab_plan(data, base_dir=tmp_path), output_jsonl=tmp_path / "runs.jsonl", logs_dir=tmp_path / "logs", base_dir=tmp_path)

    return run


# claude


def claude_usage(uncached, output=5):
    return {"input_tokens": uncached, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 30, "output_tokens": output}


def claude_log(session, *calls):
    """A log with one call for each (time, uncached input tokens)."""
    lines = [
        {
            "type": "assistant",
            "timestamp": when,
            "requestId": f"r{n}",
            "isSidechain": False,
            "message": {"id": f"m{n}", "model": MODELS["claude-code"], "usage": claude_usage(uncached)},
        }
        for n, (when, uncached) in enumerate(calls)
    ]
    return {f".claude/projects/some-project/{session}.jsonl": "\n".join(json.dumps(line) for line in lines) + "\n"}


MISSING = "leave this field out"


def claude_answer(session, **fields):
    answer = {"session_id": session, "result": "one\ntwo", "num_turns": 1, "total_cost_usd": 0.5, "usage": claude_usage(7), "is_error": False} | fields
    return [{name: value for name, value in answer.items() if value != MISSING}]


def test_claude_run_is_read_from_its_log(program, run_variant, tmp_path):
    calls = program("claude", [reply(claude_answer("s1"), logs=claude_log("s1", ("NOW", 100), ("NOW", 200)))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.error or None, record.cost_usd, record.quality.value) == ("ok", None, 0.5, 1)
    assert (record.tokens.input_uncached, record.turns, record.context.filled_end) == (300, 2, 250)
    assert record.source_log == str(Path.home() / ".claude/projects/some-project/s1.jsonl")
    (call,) = calls()
    assert "-p" in call["argv"] and "THE PROMPT" in call["stdin"]
    assert call["argv"][call["argv"].index("--output-format") + 1] == "json"
    assert call["cwd"] == str(tmp_path / "work")


def test_claude_run_without_a_log_uses_printed_usage_only_for_one_turn(program, run_variant):
    program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2", num_turns=10))])
    one_turn, ten_turns = run_variant("claude-code", runs=2)
    assert (one_turn.status, one_turn.source_log, one_turn.tokens.input_uncached) == ("ok", "claude-cli-json", 7)
    assert (ten_turns.status, ten_turns.tokens.input_uncached, ten_turns.context.filled_end) == ("error", 0, 0)


@pytest.mark.parametrize("session", [MISSING, None], ids=str)
@pytest.mark.parametrize("turns, status, source, tokens", [(1, "ok", "claude-cli-json", 7), (2, "error", "", 0)])
def test_claude_run_that_prints_no_id_has_no_log(program, run_variant, session, turns, status, source, tokens):
    answer = claude_answer(session, num_turns=turns)
    program("claude", [reply(answer, logs=claude_log("None", ("NOW", 100)) | claude_log("s1", ("NOW", 100)))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.tokens.input_uncached) == (status, tokens)
    assert source in record.source_log and "jsonl" not in record.source_log


NOT_COSTS = [MISSING, None, -1, "1", True, float("nan"), float("inf"), 10**400]


@pytest.mark.parametrize("cost", NOT_COSTS, ids=lambda cost: str(cost)[:5])
def test_claude_cost_that_is_not_a_number_is_recorded_as_null(program, run_variant, cost):
    program("claude", [reply(claude_answer("s1", total_cost_usd=cost), logs=claude_log("s1", ("NOW", 100)))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached, record.quality.value) == ("ok", None, 100, 1)


@pytest.mark.parametrize("turns", [MISSING, None, True, "1", 0], ids=str)
def test_claude_run_without_a_log_is_an_error_unless_num_turns_is_1(program, run_variant, turns):
    program("claude", [reply(claude_answer("s1", num_turns=turns))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("error", 0.5, 0) and record.error


@pytest.mark.parametrize("turns", [MISSING, None], ids=str)
def test_claude_log_is_used_even_without_num_turns(program, run_variant, turns):
    program("claude", [reply(claude_answer("s1", num_turns=turns), logs=claude_log("s1", ("NOW", 100)))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.turns, record.tokens.input_uncached) == ("ok", 1, 100)


@pytest.mark.parametrize("details", [{}, {"output_tokens_details": None}, {"output_tokens_details": {}}], ids=["missing", "null", "empty"])
def test_claude_printed_usage_is_valid_without_reasoning(program, run_variant, details):
    program("claude", [reply(claude_answer("s1", usage=claude_usage(7) | details))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.tokens.input_uncached, record.tokens.reasoning) == ("ok", 7, None)


BAD_USAGES = [claude_usage(7) | {"input_tokens": bad} for bad in (-1, 1.5, "7", True)]
BAD_USAGES += [claude_usage(7) | {"output_tokens_details": {"thinking_tokens": bad}} for bad in (-1, 1.5, "7", True)]
BAD_USAGES += [claude_usage(7) | {"output_tokens_details": bad} for bad in ("text", [1], False, 0, "", [])]
BAD_USAGES += ["text", [1]]


@pytest.mark.parametrize("usage", BAD_USAGES, ids=json.dumps)
def test_claude_run_without_a_log_is_an_error_that_keeps_its_cost_when_printed_usage_is_invalid(program, run_variant, usage):
    program("claude", [reply(claude_answer("s1", usage=usage)), reply(claude_answer("s2"))])
    bad, good = run_variant("claude-code", runs=2)
    assert (bad.status, bad.cost_usd, bad.quality.value) == ("error", 0.5, None) and bad.error
    assert (bad.tokens.input_uncached, bad.tokens.output, bad.turns, bad.context.filled_end) == (0, 0, 0, 0)
    assert (good.status, good.tokens.input_uncached) == ("ok", 7)


@pytest.mark.parametrize("usage", BAD_USAGES, ids=json.dumps)
def test_claude_log_is_used_even_when_printed_usage_is_invalid(program, run_variant, usage):
    program("claude", [reply(claude_answer("s1", usage=usage), logs=claude_log("s1", ("NOW", 100)))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("ok", 0.5, 100)
    assert record.source_log.endswith("s1.jsonl")


@pytest.mark.parametrize(
    "fields, reason",
    [
        ({"result": "limit reached", "errors": ["other"]}, "limit reached"),
        ({"result": "", "errors": ["bad model"]}, "bad model"),
        ({"result": "", "errors": []}, "from stderr"),
    ],
)
def test_claude_is_error_makes_the_run_an_error_with_its_reason_cost_and_tokens(program, run_variant, fields, reason):
    answer = claude_answer("s1", is_error=True, **fields)
    program("claude", [reply(answer, stderr="from stderr", logs=claude_log("s1", ("NOW", 100)))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached, record.quality.value) == ("error", 0.5, 100, None)
    assert reason in record.error


def test_claude_run_with_a_failing_exit_code_keeps_its_cost_and_tokens(program, run_variant):
    program("claude", [reply(claude_answer("s1"), exit=1, logs=claude_log("s1", ("NOW", 100)))])
    (record,) = run_variant("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached, record.quality.value) == ("error", 0.5, 100, None)
    assert record.error


def test_claude_failures_are_errors_and_later_runs_go_on(program, run_variant):
    good = reply(claude_answer("s3"), logs=claude_log("s3", ("NOW", 100)))
    program("claude", [reply(claude_answer("s1"), exit=1), reply("not JSON"), reply("[]"), good])
    assert [r.status for r in run_variant("claude-code", runs=4)] == ["error", "error", "error", "ok"]


def test_missing_cwd_is_an_error_though_the_program_works(program, run_variant, tmp_path):
    program("claude", [reply(claude_answer("s1"))])
    (record,) = run_variant("claude-code", cwd=str(tmp_path / "gone"))
    assert record.status == "error" and record.error


def test_text_before_the_prompt_puts_files_first(program, run_variant, tmp_path):
    (tmp_path / "rules.md").write_text("THE FILE", encoding="utf-8")
    calls = program("claude", [reply(claude_answer("s1"))])
    run_variant("claude-code", prereq_files=["rules.md"], prefix_text="THE PREFIX")
    stdin = calls()[0]["stdin"]
    assert -1 < stdin.find("THE FILE") < stdin.find("THE PREFIX") < stdin.find("THE PROMPT")


def test_system_prompt_mode_gives_the_text_in_a_temporary_file_and_the_prompt_alone(program, run_variant, tmp_path):
    (tmp_path / "one.md").write_text("FILE ONE", encoding="utf-8")
    (tmp_path / "two.md").write_text("FILE TWO", encoding="utf-8")
    calls = program("claude", [reply(claude_answer("s1"))])
    run_variant("claude-code", prereq_files=["one.md", "two.md"], prefix_text="THE PREFIX", warm_mode="system_prompt")
    (call,) = calls()
    assert call["stdin"].strip() == "THE PROMPT"
    text = call["file_text"]
    assert -1 < text.find("FILE ONE") < text.find("THE PREFIX") and -1 < text.find("FILE TWO") < text.find("THE PREFIX")
    assert not Path(call["file"]).exists()


@pytest.mark.parametrize("warm_mode", ["stateless", "fork"])
def test_other_modes_use_no_system_prompt_file(program, run_variant, warm_mode):
    calls = program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2"))])
    run_variant("claude-code", prefix_text="THE PREFIX", warm_mode=warm_mode)
    assert [call["file"] for call in calls()] == [None] * (2 if warm_mode == "fork" else 1)


@pytest.mark.parametrize("warm_mode", ["system_prompt", "fork"])
def test_mode_with_no_text_to_give_acts_as_stateless(program, run_variant, warm_mode):
    calls = program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2"))])
    run_variant("claude-code", warm_mode=warm_mode)
    (call,) = calls()
    assert call["file"] is None and "--resume" not in call["argv"] and "THE PROMPT" in call["stdin"]


def test_claude_forks_share_a_base_session_whose_tokens_and_cost_are_left_out(program, run_variant):
    replies = [reply(claude_answer("base", total_cost_usd=0.25), logs=claude_log("base", ("NOW", 9000)))]
    replies += [reply(claude_answer(s, total_cost_usd=cost), logs=claude_log(s, ("BASE_TIME", 9000), ("NOW", 100))) for s, cost in [("f1", 0.75), ("f2", 1.25)]]
    calls = program("claude", replies)
    records = run_variant("claude-code", runs=2, prefix_text="THE PREFIX", warm_mode="fork")
    assert [(r.status, r.tokens.input_uncached, r.turns) for r in records] == [("ok", 100, 1)] * 2
    assert [r.cost_usd for r in records] == pytest.approx([0.5, 1.0])
    base, *forks = calls()
    assert "--resume" not in base["argv"] and "THE PREFIX" in base["stdin"] + " ".join(base["argv"])
    assert len(forks) == 2
    for fork in forks:
        assert fork["argv"][fork["argv"].index("--resume") + 1] == "base" and "--fork-session" in fork["argv"]
        assert "THE PROMPT" in fork["stdin"]


@pytest.mark.parametrize("cost", NOT_COSTS, ids=lambda cost: str(cost)[:5])
@pytest.mark.parametrize("unknown", ["base", "fork"])
def test_claude_fork_has_no_cost_when_its_own_or_its_base_cost_is_not_a_number(program, run_variant, unknown, cost):
    costs = {"base": 0.25, "fork": 0.75} | {unknown: cost}
    program("claude", [reply(claude_answer(s, total_cost_usd=costs[s]), logs=claude_log(s, ("NOW", 100))) for s in ("base", "fork")])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork")
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("ok", None, 100)


@pytest.mark.parametrize("fork_cost, recorded", [(0.1, 0.1), (0.25, 0)], ids=["less than the base", "same as the base"])
def test_claude_fork_that_cost_less_than_its_base_is_recorded_as_it_is(program, run_variant, fork_cost, recorded):
    costs = {"base": 0.25, "fork": fork_cost}
    program("claude", [reply(claude_answer(s, total_cost_usd=cost), logs=claude_log(s, ("NOW", 100))) for s, cost in costs.items()])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork")
    assert (record.status, record.cost_usd) == ("ok", recorded)


def test_claude_base_session_that_fails_is_made_again_at_the_next_run_and_then_kept(program, run_variant):
    replies = [reply(claude_answer("bad", is_error=True, total_cost_usd=0.25))]
    replies += [reply(claude_answer(s, total_cost_usd=cost), logs=claude_log(s, ("NOW", 100))) for s, cost in [("base", 0.5), ("f1", 0.75), ("f2", 1.5)]]
    calls = program("claude", replies)
    records = run_variant("claude-code", runs=3, prefix_text="x", warm_mode="fork")
    assert [(r.status, r.cost_usd) for r in records] == [("error", 0.25), ("ok", 0.25), ("ok", 1.0)]
    assert [option(call["argv"], "--resume") for call in calls()] == [None, None, ["base"], ["base"]]


def test_each_claude_variant_has_its_own_base_session(program, run_variant):
    calls = program("claude", [reply(claude_answer(s), logs=claude_log(s, ("NOW", 100))) for s in ("base-a", "fork-a", "base-b", "fork-b")])
    records = run_variant("claude-code", names=("A", "B"), prefix_text="x", warm_mode="fork")
    assert [(r.variant, r.status) for r in records] == [("A", "ok"), ("B", "ok")]
    assert [option(call["argv"], "--resume") for call in calls()] == [None, ["base-a"], None, ["base-b"]]


def option(argv, name):
    """The values that follow an option, or None when it is absent."""
    if name not in argv:
        return None
    values = []
    for word in argv[argv.index(name) + 1 :]:
        if word.startswith("--"):
            break
        values += word.split(",")
    return values


def check_claude_arguments(argv, allowed_tools):
    assert option(argv, "--model") == [MODELS["claude-code"]]
    assert argv[argv.index("--tools") + 1] == ""
    assert "--no-session-persistence" not in argv and "--dangerously-skip-permissions" not in argv
    assert ("--strict-mcp-config" in argv) == (allowed_tools is None)
    if allowed_tools is None:
        assert "--allowedTools" not in argv
    else:
        assert sorted(option(argv, "--allowedTools")) == sorted(allowed_tools)
        assert option(argv, "--permission-mode") == ["dontAsk"]


@pytest.mark.parametrize("warm_mode", ["stateless", "system_prompt", "fork"])
@pytest.mark.parametrize("tool_mode, allowed", [("none", None), ("read_only_mcp", ["mcp__docs__read", "mcp__docs__list"])])
def test_claude_gets_only_the_tools_its_mode_allows_and_keeps_its_log(program, run_variant, warm_mode, tool_mode, allowed):
    calls = program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2"))])
    tools = {"allowed_mcp_tools": ["docs/read", "docs/list"]} if allowed else {}
    run_variant("claude-code", prefix_text="x", warm_mode=warm_mode, tool_mode=tool_mode, **tools)
    *base, run = [call["argv"] for call in calls()]
    assert len(base) == (1 if warm_mode == "fork" else 0)
    for argv in base:
        check_claude_arguments(argv, None)
    check_claude_arguments(run, allowed)


def test_claude_fork_with_the_base_session_id_is_an_error_without_a_cost(program, run_variant):
    program("claude", [reply(claude_answer("base", total_cost_usd=0.25)), reply(claude_answer("base", total_cost_usd=0.75))])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork")
    assert (record.status, record.cost_usd) == ("error", None) and record.error


def test_claude_base_session_that_prints_no_id_fails_and_keeps_its_cost(program, run_variant):
    calls = program("claude", [reply(claude_answer(MISSING, total_cost_usd=0.25)), reply(claude_answer("fork"))])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork")
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("error", 0.25, 0) and record.error
    assert len(calls()) == 1


def test_claude_base_session_over_the_time_limit_makes_the_run_an_error(program, run_variant, tmp_path):
    calls = program("claude", [reply(sleep=25)])
    started = time.monotonic()
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork", timeout_s=TIME_LIMIT)
    assert time.monotonic() - started < 15
    assert record.status == "error" and record.error
    assert len(calls()) == 1 and (tmp_path / "fake-claude" / "sleeping").exists()


ANSWER_TIME_LIMIT = 2  # seconds: enough for a fake to start and print its answer before it hangs


@pytest.mark.parametrize(
    "behavior", [{}, {"closes": True}, {"leaves_child": True}], ids=["hangs", "closes its output", "leaves a program that holds its output"]
)
def test_claude_run_that_times_out_after_its_answer_keeps_its_cost_and_tokens(program, run_variant, tmp_path, behavior):
    program("claude", [reply(claude_answer("s1"), logs=claude_log("s1", ("NOW", 100)), sleep=25, **behavior)])
    started = time.monotonic()
    try:
        (record,) = run_variant("claude-code", timeout_s=ANSWER_TIME_LIMIT)
        assert time.monotonic() - started < 15
    finally:
        child = tmp_path / "fake-claude" / "child"
        if child.exists():
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(child.read_text()), signal.SIGKILL)
    assert (tmp_path / "fake-claude" / "sleeping").exists() and child.exists() == ("leaves_child" in behavior)
    assert (record.status, record.cost_usd, record.tokens.input_uncached, record.turns) == ("timed_out", 0.5, 100, 1)
    assert record.error and record.quality.value is None


def test_claude_error_printed_before_a_timeout_is_in_the_record(program, run_variant):
    answer = claude_answer("s1", is_error=True, result="the model refused")
    program("claude", [reply(answer, logs=claude_log("s1", ("NOW", 100)), sleep=25)])
    (record,) = run_variant("claude-code", timeout_s=ANSWER_TIME_LIMIT)
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("timed_out", 0.5, 100)
    assert "the model refused" in record.error


def test_claude_fork_that_times_out_after_its_answer_keeps_only_its_own_cost_and_tokens(program, run_variant):
    base = reply(claude_answer("base", total_cost_usd=0.25), logs=claude_log("base", ("NOW", 9000)))
    program("claude", [base, reply(claude_answer("fork", total_cost_usd=0.75), logs=claude_log("fork", ("BASE_TIME", 9000), ("NOW", 100)), sleep=25)])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork", timeout_s=ANSWER_TIME_LIMIT)
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("timed_out", 0.5, 100)


def test_claude_fork_that_times_out_after_printing_its_bases_id_has_no_cost(program, run_variant):
    program("claude", [reply(claude_answer("base", total_cost_usd=0.25)), reply(claude_answer("base", total_cost_usd=0.75), sleep=25)])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork", timeout_s=ANSWER_TIME_LIMIT)
    assert record.status != "ok" and record.cost_usd is None


def test_claude_base_session_that_times_out_after_its_answer_makes_the_run_an_error_with_only_its_cost(program, run_variant):
    calls = program("claude", [reply(claude_answer("base", total_cost_usd=0.25), logs=claude_log("base", ("NOW", 100)), sleep=25)])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork", timeout_s=ANSWER_TIME_LIMIT)
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("error", 0.25, 0) and record.error
    assert len(calls()) == 1


def test_failed_claude_base_session_makes_the_run_an_error_with_only_its_cost(program, run_variant):
    program("claude", [reply(claude_answer("base", is_error=True, total_cost_usd=0.25), logs=claude_log("base", ("NOW", 100)))])
    (record,) = run_variant("claude-code", prefix_text="x", warm_mode="fork")
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("error", 0.25, 0)


# Characters that some programs treat as line ends. JSON may hold them unescaped, and only a newline ends a line of JSONL.
LINE_SEPARATORS = ["\u2028", "\u2029", "\u0085"]


def unescaped(lines):
    """The lines as a program prints them when it doesn't escape characters outside ASCII."""
    return "\n".join(json.dumps(line, ensure_ascii=False) for line in lines)


# codex


def codex_answer(thread, texts=("one", "two")):
    messages = [{"type": "item.completed", "item": {"type": "agent_message", "text": text}} for text in texts]
    return [{"type": "thread.started", "thread_id": thread}, messages[0], {"type": "item.completed", "item": {"type": "reasoning", "text": "x"}}, messages[1]]


def codex_log(thread, parent=None):
    usage = {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 5}
    info = {"last_token_usage": usage, "total_token_usage": usage, "model_context_window": 475000}
    lines = [
        {"type": "session_meta", "timestamp": "NOW", "payload": {"forked_from_id": parent} if parent else {}},
        {"type": "event_msg", "timestamp": "NOW", "payload": {"type": "token_count", "info": info}},
    ]
    return {f".codex/sessions/2026/12/22/rollout-{thread}.jsonl": "\n".join(json.dumps(line) for line in lines) + "\n"}


def test_codex_run_joins_its_messages_and_passes_effort(program, run_variant):
    answer = reply(codex_answer("t1"), logs=codex_log("t1"))
    answer["stdout"] = "a warning\n" + answer["stdout"]
    calls = program("codex", [answer])
    (record,) = run_variant("codex", effort="xhigh")
    assert (record.status, record.cost_usd, record.effort, record.quality.value) == ("ok", None, "xhigh", 1)
    assert (record.tokens.input_uncached, record.tokens.cache_read, record.context.window) == (60, 40, 475000)
    (call,) = calls()
    assert "exec" in call["argv"] and "--json" in call["argv"] and "THE PROMPT" in call["stdin"]
    assert any("xhigh" in word for word in call["argv"])


@pytest.mark.parametrize("separator", LINE_SEPARATORS, ids=ascii)
def test_codex_message_with_a_line_separator_is_in_the_answer_whole(program, run_variant, separator):
    texts = (f"one{separator}more", "two")
    program("codex", [reply(unescaped(codex_answer("t1", texts)), logs=codex_log("t1"))])
    (record,) = run_variant("codex", expected="\n".join(texts))
    assert (record.status, record.quality.value) == ("ok", 1)


def check_codex_arguments(argv, effort):
    assert argv[0] == "exec" and "--json" in argv
    assert argv[argv.index("-m") + 1] == MODELS["codex"]
    settings = [value for name, value in itertools.pairwise(argv) if name == "-c" and value.startswith("model_reasoning_effort")]
    assert settings == ([f'model_reasoning_effort="{effort}"'] if effort else [])


@pytest.mark.parametrize("warm_mode", ["stateless", "fork"])
@pytest.mark.parametrize("effort", ["", "xhigh"])
def test_codex_gets_its_model_and_its_effort_unless_empty(program, run_variant, warm_mode, effort):
    replies = [reply(codex_answer("base"), logs=codex_log("base")), reply(codex_answer("fork"), logs=codex_log("fork", "base"))]
    calls = program("codex", replies)
    run_variant("codex", prefix_text="x", warm_mode=warm_mode, effort=effort)
    arguments = [call["argv"] for call in calls()]
    assert len(arguments) == (2 if warm_mode == "fork" else 1)
    for argv in arguments:
        check_codex_arguments(argv, effort)


def test_codex_run_that_prints_no_id_has_no_log(program, run_variant):
    program("codex", [reply(codex_answer("t1")[1:], logs=codex_log("t1") | codex_log("None"))])
    (record,) = run_variant("codex")
    assert (record.status, record.tokens.input_uncached) == ("error", 0) and record.error


def test_codex_base_session_over_the_time_limit_makes_the_run_timed_out(program, run_variant, tmp_path):
    calls = program("codex", [reply(sleep=25)])
    started = time.monotonic()
    (record,) = run_variant("codex", prefix_text="x", warm_mode="fork", timeout_s=TIME_LIMIT)
    assert time.monotonic() - started < 15
    assert record.status == "timed_out" and record.error
    assert len(calls()) == 1 and (tmp_path / "fake-codex" / "sleeping").exists()


def test_codex_base_session_that_prints_no_id_fails(program, run_variant):
    calls = program("codex", [reply(codex_answer("base")[1:], logs=codex_log("base")), reply(codex_answer("fork"), logs=codex_log("fork", "base"))])
    (record,) = run_variant("codex", prefix_text="x", warm_mode="fork")
    assert record.status == "error" and record.error
    assert len(calls()) == 1


def test_codex_base_session_that_fails_is_made_again_at_the_next_run_and_then_kept(program, run_variant):
    replies = [reply(codex_answer("bad"), exit=1), reply(codex_answer("base"), logs=codex_log("base"))]
    replies += [reply(codex_answer(thread), logs=codex_log(thread, "base")) for thread in ("f1", "f2")]
    calls = program("codex", replies)
    records = run_variant("codex", runs=3, prefix_text="x", warm_mode="fork")
    assert [(r.status, r.cost_usd) for r in records] == [("error", None), ("ok", None), ("ok", None)]
    assert ["fork" in call["argv"] for call in calls()] == [False, False, True, True]


def test_codex_failure_or_missing_log_is_an_error(program, run_variant):
    program("codex", [reply(codex_answer("t1"), exit=1, logs=codex_log("t1")), reply(codex_answer("t2"))])
    assert [r.status for r in run_variant("codex", runs=2)] == ["error", "error"]


@pytest.mark.parametrize("thread, parent, status", [("fork", "base", "ok"), ("fork", "other", "error"), ("fork", None, "error"), ("base", "base", "error")])
def test_codex_fork_must_be_a_new_thread_from_the_base(program, run_variant, thread, parent, status):
    base = reply(codex_answer("base"), logs=codex_log("base"))
    calls = program("codex", [base, reply(codex_answer(thread), logs=codex_log(thread, parent))])
    (record,) = run_variant("codex", prefix_text="x", warm_mode="fork")
    assert record.status == status
    argv = calls()[1]["argv"]
    assert "fork" in argv and "base" in argv


def test_each_codex_variant_has_its_own_base_session(program, run_variant):
    sessions = [("base-a", None), ("fork-a", "base-a"), ("base-b", None), ("fork-b", "base-b")]
    calls = program("codex", [reply(codex_answer(thread), logs=codex_log(thread, parent)) for thread, parent in sessions])
    records = run_variant("codex", names=("A", "B"), prefix_text="x", warm_mode="fork")
    assert [(r.variant, r.status) for r in records] == [("A", "ok"), ("B", "ok")]
    first_base, first_fork, second_base, second_fork = (call["argv"] for call in calls())
    assert "fork" not in first_base and "fork" not in second_base
    assert "base-a" in first_fork and "base-b" in second_fork


# agy


def agy_answer(**result):
    usage = {"input_tokens": 100, "cache_read_tokens": 40, "output_tokens": 5}
    values = {"status": "SUCCESS", "response": "one\ntwo", "duration_seconds": 1.5, "num_turns": 1, "usage": usage} | result
    return [{"event": "init", "init": {"model": MODELS["agy"]}}, {"event": "result", "result": values}]


def test_agy_run_saves_its_stream_as_its_log(program, run_variant, tmp_path):
    calls = program("agy", [reply(agy_answer())])
    (record,) = run_variant("agy")
    assert (record.status, record.cost_usd, record.quality.value) == ("ok", None, 1)
    assert (record.tokens.input_uncached, record.tokens.cache_read) == (100, 40)
    assert Path(record.source_log).is_relative_to(tmp_path / "logs")
    message = json.loads(calls()[0]["stdin"])
    assert message["event"] == "user" and "THE PROMPT" in message["message"]["content"]


@pytest.mark.parametrize("separator", LINE_SEPARATORS, ids=ascii)
def test_agy_answer_with_a_line_separator_is_whole_and_its_log_is_read(program, run_variant, separator):
    text = f"one{separator}more"
    program("agy", [reply(unescaped(agy_answer(response=text)))])
    (record,) = run_variant("agy", expected=text)
    assert (record.status, record.quality.value, record.tokens.input_uncached) == ("ok", 1, 100)


def test_agy_gets_its_model_and_only_the_mcp_tools_its_mode_allows(program, run_variant):
    calls = program("agy", [reply(agy_answer()), reply(agy_answer())])
    run_variant("agy")
    run_variant("agy", tool_mode="read_only_mcp", allowed_mcp_tools=["docs/read", "docs/list"])
    argvs = [call["argv"] for call in calls()]
    for argv in argvs:
        assert argv[argv.index("--model") + 1] == MODELS["agy"]
    no_tools, some_tools = (json.loads(argv[argv.index("--settings") + 1])["permissions"] for argv in argvs)
    assert "mcp(*)" in no_tools["deny"]
    assert sorted(some_tools["allow"]) == ["mcp(docs/list)", "mcp(docs/read)"]


LARGE = "x" * 180_000  # more than a pipe holds, so a program that doesn't read it blocks the writer, but within agy's limit


@pytest.mark.parametrize(
    "behavior, prompt",
    [({"gap": 0.2}, "hi"), ({}, "hi"), ({"reads": False}, LARGE)],
    ids=["result printed alone", "result printed with an earlier line", "large prompt never read"],
)
def test_agy_is_stopped_as_soon_as_it_prints_its_result(program, run_variant, behavior, prompt):
    program("agy", [reply(agy_answer(), sleep=25, **behavior)])
    started = time.monotonic()
    (record,) = run_variant("agy", prompt=prompt)
    assert time.monotonic() - started < 15
    assert (record.status, record.quality.value) == ("ok", 1)


STEP = json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "RUNNING"}})


@pytest.mark.parametrize(
    "behavior, prompt",
    [({}, "hi"), ({"reads": False}, LARGE), ({"partial": STEP[:20]}, "hi"), ({"repeats": STEP}, "hi")],
    ids=["silent", "large prompt never read", "stops partway through a line", "never stops printing"],
)
def test_agy_without_a_result_is_stopped_at_its_time_limit(program, run_variant, tmp_path, behavior, prompt):
    program("agy", [reply(agy_answer()[:1], sleep=25, **behavior)])
    started = time.monotonic()
    (record,) = run_variant("agy", prompt=prompt, timeout_s=TIME_LIMIT)
    assert TIME_LIMIT <= time.monotonic() - started < 15
    assert record.status == "timed_out" and record.error
    assert (tmp_path / "fake-agy" / "sleeping").exists()


AGY_LIMIT = 190_000  # bytes of UTF-8


@pytest.mark.parametrize("prompt", ["x" * AGY_LIMIT, "é" * (AGY_LIMIT // 2)], ids=["one-byte characters", "two-byte characters"])
def test_agy_prompt_at_the_limit_is_sent_whole(program, run_variant, prompt):
    calls = program("agy", [reply(agy_answer())])
    (record,) = run_variant("agy", prompt=prompt)
    assert record.status == "ok"
    assert prompt in json.loads(calls()[0]["stdin"])["message"]["content"]


HALF = "x" * (AGY_LIMIT // 2 + 1)


@pytest.mark.parametrize(
    "prompt, file_text, fields",
    [
        ("x" * (AGY_LIMIT + 1), None, {}),
        ("é" * (AGY_LIMIT // 2) + "x", None, {}),
        (HALF, HALF, {}),
        (HALF, None, {"prefix_text": HALF}),
        (HALF, None, {"prefix_text": HALF, "warm_mode": "system_prompt"}),
        (HALF, None, {"prefix_text": HALF, "warm_mode": "fork"}),
    ],
    ids=["prompt", "two-byte characters", "prereq file", "prefix_text", "system_prompt acts as stateless", "fork acts as stateless"],
)
def test_agy_prompt_over_the_limit_is_a_plan_error_before_any_run(program, tmp_path, capsys, prompt, file_text, fields):
    calls = program("agy", [reply(agy_answer())] * 4)
    if file_text:
        (tmp_path / "rules.md").write_text(file_text, encoding="utf-8")
        fields = fields | {"prereq_files": ["rules.md"]}
    agy = {"harness": "agy", "model": MODELS["agy"], "cwd": str(tmp_path)}
    # Runs that are within the limit come first, so a check made just before each run would start agy.
    tasks = [task("small-task"), task("big-task", prompt=prompt)]
    variants = [variant("wordy-variant", **agy, **fields)]
    if fields:
        variants.insert(0, variant("plain-variant", **agy))
    path = write_plan(tmp_path, tasks=tasks, variants=variants)
    output = tmp_path / "out" / "runs.jsonl"
    with pytest.raises(ABPlanError) as raised:
        run_ab_benchmark(load_ab_plan(path), output_jsonl=output, logs_dir=tmp_path / "logs", base_dir=tmp_path)
    assert "wordy-variant" in str(raised.value) and "big-task" in str(raised.value)
    exits_2_with_a_reason_and_no_stdout(capsys, ["--plan", str(path), "--output", str(output)])
    assert calls() == []


def test_prompt_limit_is_only_for_agy(program, run_variant):
    prompt = "x" * (AGY_LIMIT + 1)
    calls = program("claude", [reply(claude_answer("s1"))])
    (record,) = run_variant("claude-code", prompt=prompt)
    assert record.status == "ok" and prompt in calls()[0]["stdin"]


def test_prompt_limit_does_not_apply_to_a_callers_own_executor(tmp_path, log):
    data = plan_data(tasks=[task(prompt="x" * (AGY_LIMIT + 1))], variants=[variant(harness="agy", model=MODELS["agy"])])
    (record,) = benchmark(tmp_path, data, lambda *args: outcome(log_path=log))
    assert record.status == "ok"


def test_agy_denied_actions_are_an_error_only_without_an_answer(program, run_variant):
    denied = [{"action": "mcp_read"}, {"action": "shell_run"}]
    program("agy", [reply(agy_answer(response=" ", denied_actions=denied)), reply(agy_answer(denied_actions=denied))])
    unanswered, answered = run_variant("agy", runs=2)
    assert (unanswered.status, answered.status) == ("error", "ok")
    assert "mcp_read" in unanswered.error and "shell_run" in unanswered.error


def test_agy_failure_gives_the_results_error(program, run_variant):
    program("agy", [reply(agy_answer(status="ERROR", error="bad model"))])
    (record,) = run_variant("agy")
    assert record.status == "error" and "bad model" in record.error


@pytest.mark.parametrize("answer", [agy_answer(status="ERROR"), agy_answer()[:1]], ids=["failed status", "no result"])
def test_agy_failure_without_a_reason_gives_the_last_lines_of_stderr(program, run_variant, answer):
    stderr = "\n".join(f"stderr line {n}" for n in range(1000, 1200))
    program("agy", [reply(answer, stderr=stderr)])
    (record,) = run_variant("agy")
    assert record.status == "error"
    assert "stderr line 1199" in record.error and "stderr line 1000" not in record.error


def test_raw_logs_are_never_overwritten(program, run_variant, tmp_path):
    program("agy", [reply(agy_answer()), reply(agy_answer(duration_seconds=9.5))])
    run_variant("agy")
    before = {path: path.read_bytes() for path in (tmp_path / "logs").rglob("*") if path.is_file()}
    run_variant("agy")
    assert before and {path: path.read_bytes() for path in before} == before


# All three


@pytest.mark.parametrize("harness, name", [("claude-code", "claude"), ("codex", "codex"), ("agy", "agy")])
def test_run_over_its_time_limit_is_stopped(program, run_variant, tmp_path, harness, name):
    program(name, [reply(sleep=25)])
    started = time.monotonic()
    (record,) = run_variant(harness, timeout_s=TIME_LIMIT)
    assert time.monotonic() - started < 15
    assert record.status == "timed_out" and record.error
    assert (tmp_path / f"fake-{name}" / "sleeping").exists()


@pytest.mark.parametrize("harness, name", [("claude-code", "claude"), ("codex", "codex")])
def test_program_that_answers_but_never_exits_is_timed_out_and_the_next_run_starts(program, run_variant, harness, name):
    answers = {"claude": (claude_answer("s1"), claude_log("s1", ("NOW", 100))), "codex": (codex_answer("t1"), codex_log("t1"))}
    stdout, logs = answers[name]
    calls = program(name, [reply(stdout, logs=logs, sleep=25), reply(stdout, logs=logs)])
    started = time.monotonic()
    records = run_variant(harness, runs=2, timeout_s=2)
    assert time.monotonic() - started < 15
    assert ([record.status for record in records], len(calls())) == (["timed_out", "ok"], 2)


@pytest.mark.parametrize("harness, name", [("claude-code", "claude"), ("codex", "codex"), ("agy", "agy")])
def test_very_large_time_limit_works(program, run_variant, harness, name):
    replies = {"claude": reply(claude_answer("s1")), "codex": reply(codex_answer("t1"), logs=codex_log("t1")), "agy": reply(agy_answer())}
    program(name, [replies[name]])
    (record,) = run_variant(harness, timeout_s=1e10)
    assert (record.status, record.error or None, record.quality.value) == ("ok", None, 1)


@pytest.mark.parametrize("harness, name", [("claude-code", "claude"), ("codex", "codex")])
def test_very_large_time_limit_works_for_a_fork_and_its_base_session(program, run_variant, harness, name):
    replies = {
        "claude": [reply(claude_answer(s), logs=claude_log(s, ("NOW", 100))) for s in ("base", "fork")],
        "codex": [reply(codex_answer("base"), logs=codex_log("base")), reply(codex_answer("fork"), logs=codex_log("fork", "base"))],
    }
    calls = program(name, replies[name])
    (record,) = run_variant(harness, prefix_text="x", warm_mode="fork", timeout_s=1e10)
    assert (record.status, record.error or None, len(calls())) == ("ok", None, 2)


def test_command_exits_1_when_only_some_runs_fail(program, tmp_path, capsys):
    program("agy", [reply(agy_answer())])  # claude and codex are missing
    output = tmp_path / "out" / "runs.jsonl"
    assert run_ab_benchmark_cli(["--plan", str(write_plan(tmp_path)), "--output", str(output)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert (result["plan"], result["total_runs"], result["ok_runs"], result["output"]) == ("demo", 3, 1, str(output))
    assert [(r.variant, r.status) for r in read_run_records(output)] == [("A", "error"), ("B", "error"), ("C", "ok")]


def test_command_exits_0_when_every_run_is_ok(program, tmp_path, capsys):
    program("agy", [reply(agy_answer())])
    plan, output = tmp_path / "plan.json", tmp_path / "out" / "runs.jsonl"
    task = {"task_id": "t1", "prompt": "hi", "quality_measure": "probe"}
    variant = {"name": "A", "harness": "agy", "model": MODELS["agy"], "cwd": str(tmp_path)}
    plan.write_text(json.dumps({"name": "demo", "tasks": [task], "variants": [variant]}), encoding="utf-8")
    assert run_ab_benchmark_cli(["--plan", str(plan), "--output", str(output)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["plan"], result["total_runs"], result["ok_runs"], result["output"]) == ("demo", 1, 1, str(output))
    assert len(list(read_run_records(output))) == 1
    assert any((tmp_path / "out" / "logs").iterdir())
