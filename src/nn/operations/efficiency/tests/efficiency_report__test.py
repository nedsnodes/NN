"""Tests of efficiency__contract section 5. IDs such as E2 are rows of efficiency__test_plan."""

import copy
import json
import subprocess
import sys

import pytest

from nn.operations.efficiency.efficiency_report import run_efficiency_report_cli, summarize_variants
from nn.operations.efficiency.run_record__common import parse_run_record

BASE = {
    "harness": "claude-code",
    "model": "claude-opus-5-5",
    "effort": "high",
    "variant": "A",
    "task_id": "t1",
    "run_index": 1,
    "started_at": "2026-12-08T10:00:00Z",
    "wall_s": 10.0,
    "turns": 2,
    "status": "ok",
    "error": None,
    "tokens": {"input_uncached": 100, "cache_write": 1000, "cache_read": 2000, "output": 400, "reasoning": 50},
    "context": {"filled_start": 1000, "filled_end": 3000, "filled_peak": 3000, "window": 1000000, "compactions": 0},
    "quality": {"measure": "recall", "value": 0.8},
    "source_log": "session.jsonl",
}
FIGURES = ["tokens_spent_mean", "fresh_input_mean", "cache_read_mean", "context_start_mean", "context_end_mean", "context_fraction_mean"]
FIGURES += ["context_growth_mean", "wall_s_mean", "context_weighted_cost_mean", "context_peak_max", "compactions_total"]


def run(variant="A", *, quality=0.8, end=3000, status="ok", tokens=None, context=None, **fields):
    data = copy.deepcopy(BASE)
    data["context"].update(filled_end=end, filled_peak=max(end, 1000))
    data["context"].update(context or {})
    data["tokens"].update(tokens or {})
    data["quality"]["value"] = quality if status == "ok" else None
    data.update(variant=variant, status=status, **fields)
    if status != "ok":
        data.setdefault("error", None)
        data["error"] = data["error"] or "no result after 300 s"
    return parse_run_record(data)


def names(records, later_calls=10):
    return [s.variant for s in summarize_variants(records, later_calls)]


# E1: figures


def test_summary_figures_are_means_over_the_ok_runs():
    records = [
        run(quality=0.5, cost_usd=0.02),
        run(
            quality=1.0,
            cost_usd=0.04,
            wall_s=20.0,
            tokens={"input_uncached": 300, "cache_write": 0, "cache_read": 4000, "output": 200},
            context={"filled_start": 2000, "filled_end": 5000, "filled_peak": 9000, "compactions": 2},
        ),
    ]
    (s,) = summarize_variants(records, 10)
    assert (s.variant, s.harness, s.model, s.ok_runs, s.failed_runs) == ("A", "claude-code", "claude-opus-5-5", 2, 0)
    assert (s.quality_mean, s.quality_min, s.quality_max) == pytest.approx((0.75, 0.5, 1.0))
    assert s.cost_usd_mean == pytest.approx(0.03)
    assert s.tokens_spent_mean == pytest.approx((3500 + 4500) / 2)
    assert s.fresh_input_mean == pytest.approx((1100 + 300) / 2)
    assert s.cache_read_mean == pytest.approx(3000)
    assert (s.context_start_mean, s.context_end_mean) == pytest.approx((1500, 4000))
    assert s.context_fraction_mean == pytest.approx(0.004)
    assert s.context_growth_mean == pytest.approx(2500)
    assert s.wall_s_mean == pytest.approx(15)
    assert s.context_weighted_cost_mean == pytest.approx((33_500 + 54_500) / 2)
    assert (s.context_peak_max, s.compactions_total) == (9000, 2)


def test_later_calls_of_zero_leaves_only_the_tokens_spent():
    (s,) = summarize_variants([run()], 0)
    assert s.context_weighted_cost_mean == s.tokens_spent_mean == 3500


# E2: order


@pytest.mark.parametrize(
    "worse, better",
    [
        (run("worse", status="error"), run("better", quality=None, end=9000)),
        (run("worse", quality=None, end=1000), run("better", quality=0, end=9000)),
        (run("worse", quality=0.6, end=1000), run("better", quality=0.9, end=9000)),
        (run("worse", end=9000), run("better", end=1500)),
        (run("worse", quality=None, end=9000), run("better", quality=None, end=1500)),
    ],
    ids=["has an ok run", "has a score", "higher quality", "lower cost", "lower cost, unscored"],
)
def test_each_ordering_rule(worse, better):
    assert names([worse, better]) == names([better, worse]) == ["better", "worse"]


def test_later_calls_can_change_which_variant_costs_less():
    frugal, small_context = run("frugal", end=9000), run("small context", end=1500, tokens={"output": 5000})
    assert names([small_context, frugal], 0) == ["frugal", "small context"]
    assert names([frugal, small_context], 10) == ["small context", "frugal"]


def test_context_growth_is_negative_when_the_context_shrank():
    (s,) = summarize_variants([run(end=400)], 10)
    assert s.context_growth_mean == -600


def test_ties_keep_the_order_of_first_appearance():
    assert names([run("B"), run("A"), run("B")]) == ["B", "A"]
    assert names([run("A"), run("B")]) == ["A", "B"]


# E3 to E5: failed runs, and values that may be null


def test_failed_runs_are_counted_but_not_averaged():
    failed = run(
        status="timed_out",
        cost_usd=9.0,
        wall_s=300.0,
        tokens={"input_uncached": 7, "cache_write": 7, "cache_read": 7, "output": 7},
        context={"filled_start": 7, "filled_end": 90_000, "filled_peak": 95_000, "window": 100_000, "compactions": 7},
    )
    ok = run(quality=1.0, cost_usd=0.02)
    (alone,) = summarize_variants([ok], 10)
    (mixed,) = summarize_variants([failed, ok], 10)
    assert (mixed.ok_runs, mixed.failed_runs) == (1, 1)
    for name in ("quality_mean", "quality_min", "quality_max", "cost_usd_mean", *FIGURES):
        assert getattr(mixed, name) == getattr(alone, name), name


def test_variant_with_no_ok_run_has_null_quality_and_cost_and_zero_figures():
    (s,) = summarize_variants([run(status="error", cost_usd=0.5), run(status="timed_out")], 10)
    assert (s.ok_runs, s.failed_runs) == (0, 2)
    assert (s.quality_mean, s.quality_min, s.quality_max, s.cost_usd_mean) == (None, None, None, None)
    assert {name: getattr(s, name) for name in FIGURES} == dict.fromkeys(FIGURES, 0)


def test_harness_and_model_come_from_the_first_ok_run_or_else_the_first_run():
    failed = run(status="error", harness="claude-code", model="first")
    (s,) = summarize_variants([failed, run(harness="codex", model="second"), run(model="third")], 10)
    assert (s.harness, s.model) == ("codex", "second")
    (s,) = summarize_variants([failed, run(status="error", harness="codex", model="later")], 10)
    assert (s.harness, s.model) == ("claude-code", "first")


def test_cost_is_null_unless_every_ok_run_has_one():
    (s,) = summarize_variants([run(cost_usd=0.02), run()], 0)
    assert s.cost_usd_mean is None
    (s,) = summarize_variants([run(cost_usd=0.02), run(status="error")], 0)
    assert s.cost_usd_mean == pytest.approx(0.02)


def test_quality_covers_only_the_scored_runs():
    (s,) = summarize_variants([run(quality=0.4), run(quality=None)], 0)
    assert (s.quality_mean, s.quality_min, s.quality_max) == pytest.approx((0.4, 0.4, 0.4))
    (s,) = summarize_variants([run(quality=None)], 0)
    assert (s.quality_mean, s.quality_min, s.quality_max) == (None, None, None)


# E6 to E8: the command


@pytest.fixture
def report(tmp_path, capsys):
    def call(records, *options):
        path = tmp_path / "runs.jsonl"
        path.write_text("".join(json.dumps(r.to_json()) + "\n" for r in records), encoding="utf-8")
        assert run_efficiency_report_cli([str(path), *options]) == 0
        return capsys.readouterr().out

    return call


def test_json_report(report):
    failed = run("B", status="error", run_index=2)
    out = json.loads(report([run("A"), run("B", quality=0.9), failed], "--json", "--later-calls", "3"))
    assert out["later_calls"] == 3
    assert [parse_run_record(f) for f in out["failures"]] == [failed]
    assert [v["variant"] for v in out["variants"]] == ["B", "A"]
    expected = {
        "variant": "A",
        "harness": "claude-code",
        "model": "claude-opus-5-5",
        "ok_runs": 1,
        "failed_runs": 0,
        "quality_mean": 0.8,
        "quality_min": 0.8,
        "quality_max": 0.8,
        "cost_usd_mean": None,
        "tokens_spent_mean": 3500,
        "fresh_input_mean": 1100,
        "cache_read_mean": 2000,
        "context_start_mean": 1000,
        "context_end_mean": 3000,
        "context_fraction_mean": 0.003,
        "context_growth_mean": 2000,
        "wall_s_mean": 10,
        "context_weighted_cost_mean": 12_500,
        "context_peak_max": 3000,
        "compactions_total": 0,
    }
    actual = out["variants"][1]
    assert {name: actual[name] for name in expected} == pytest.approx(expected)


def test_later_calls_defaults_to_10(report):
    assert json.loads(report([run()], "--json"))["later_calls"] == 10


def table_rows(text, variants):
    rows = [[cell.strip() for cell in line.strip("| ").split("|")] for line in text.splitlines() if line.startswith("|")]
    return [name for row in rows for name in variants if name in row]


def test_markdown_has_one_row_per_variant_in_order_then_the_failed_runs(report):
    failed = run("second", status="error", error="the program crashed")
    text = report([run("second"), run("first", quality=0.9), failed])
    assert table_rows(text, ["first", "second"]) == ["first", "second"]
    last_row = next(line for line in text.splitlines() if line.startswith("|") and "second" in line)
    assert text.index("the program crashed") > text.index(last_row)


def test_markdown_says_when_the_order_is_by_cost_alone(report):
    def notes(quality):
        text = report([run("A", quality=quality), run("B", quality=quality)])
        return {line for line in text.splitlines() if not line.startswith("|")}

    assert any("cost" in line for line in notes(None) - notes(0.8))


def test_exit_0_when_every_run_failed(report):
    assert report([run(status="error")])


@pytest.mark.parametrize("content", [None, "", "\n", "{bad\n", '{"harness": "codex"}\n', json.dumps(BASE) + "\n" + json.dumps(BASE)[:-9]])
@pytest.mark.parametrize("options", [[], ["--json"]])
def test_exit_2_for_a_missing_empty_or_bad_file(tmp_path, capsys, content, options):
    path = tmp_path / "runs.jsonl"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert run_efficiency_report_cli([str(path), *options]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip()


@pytest.mark.parametrize("argv", [[], ["runs.jsonl", "--later-calls", "-1"], ["runs.jsonl", "--later-calls", "1.5"]])
def test_bad_arguments(capsys, argv):
    with pytest.raises(SystemExit) as stopped:
        run_efficiency_report_cli(argv)
    assert stopped.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip()


def test_help_exits_0():
    with pytest.raises(SystemExit) as stopped:
        run_efficiency_report_cli(["--help"])
    assert stopped.value.code == 0


def test_real_command_exits_2_without_a_traceback(tmp_path):
    command = [sys.executable, "-m", "nn.operations.efficiency.efficiency_report", str(tmp_path / "gone.jsonl")]
    done = subprocess.run(command, check=False, capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout) == (2, "")
    assert done.stderr.strip() and "Traceback" not in done.stderr
