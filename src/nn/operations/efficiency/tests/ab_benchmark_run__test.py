"""Tests of efficiency__contract section 4. IDs such as B9 are rows of efficiency__test_plan."""

import copy
import json
import subprocess
import sys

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
from nn.operations.efficiency.run_record__shared import (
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
    [(0.5, 0.5), (999_999.5, 999_999.5), (1_000_000, 1_000_000), (1_000_000.5, 1_000_000), (1e308, 1_000_000), (10**400, 1_000_000)],
    ids=["small", "just under", "at the cap", "just over", "huge float", "huge integer"],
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
        *[({"variants": [variant(timeout_s=bad)]}, "timeout_s") for bad in (0, -1, "9", True, float("nan"), float("inf"))],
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
