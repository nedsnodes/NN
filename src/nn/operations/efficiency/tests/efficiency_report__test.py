import copy
import json

import pytest

from nn.operations.efficiency.efficiency_report import (
    context_weighted_cost,
    render_markdown,
    run_efficiency_report_cli,
    summarize_variants,
)
from nn.operations.efficiency.run_record__shared import parse_run_record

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
    "tokens": {"input_uncached": 100, "cache_write": 1000, "cache_read": 2000, "output": 400, "reasoning": None},
    "context": {"filled_start": 1000, "filled_end": 3000, "filled_peak": 3000, "window": 1000000, "compactions": 0},
    "quality": {"measure": "recall", "value": 0.8},
    "source_log": "session.jsonl",
}


def run(variant="A", quality=0.8, growth_end=3000, status="ok", run_index=1, cache_read=2000):
    data = copy.deepcopy(BASE)
    data.update(variant=variant, status=status, run_index=run_index)
    data["quality"]["value"] = quality
    data["context"]["filled_end"] = growth_end
    data["context"]["filled_peak"] = max(growth_end, 1000)
    data["tokens"]["cache_read"] = cache_read
    if status != "ok":
        data["error"] = "no result after 300 s"
        data["quality"]["value"] = None
    return parse_run_record(data)


def test_context_weighted_cost_charges_the_end_context_for_each_later_call():
    record = run(growth_end=3000)  # spent 100 + 1000 + 2000 + 400 = 3500
    assert context_weighted_cost(record, later_calls=10) == 3500 + 3000 * 10


def test_bigger_always_on_load_costs_more_even_when_growth_is_zero():
    lean, heavy = run("lean", growth_end=1000), run("heavy", growth_end=1000)
    heavy_data = heavy.to_json()
    heavy_data["context"].update(filled_start=8000, filled_end=8000, filled_peak=8000)
    heavy = parse_run_record(heavy_data)
    assert lean.context.growth == heavy.context.growth == 0
    ranked = summarize_variants([heavy, lean], later_calls=10)
    assert [s.variant for s in ranked] == ["lean", "heavy"]
    assert ranked[1].context_start_mean == 8000


def test_quality_wins_before_cost():
    records = [run("cheap-worse", quality=0.6, growth_end=1000), run("costly-better", quality=0.9, growth_end=9000)]
    ranked = summarize_variants(records, later_calls=10)
    assert [s.variant for s in ranked] == ["costly-better", "cheap-worse"]


def test_equal_quality_goes_to_the_lower_context_weighted_cost():
    records = [run("grows", quality=0.8, growth_end=9000), run("lean", quality=0.8, growth_end=1500)]
    ranked = summarize_variants(records, later_calls=10)
    assert [s.variant for s in ranked] == ["lean", "grows"]


def test_failed_runs_are_counted_but_not_averaged():
    records = [run("A", quality=1.0, run_index=1), run("A", status="timed_out", run_index=2)]
    (summary,) = summarize_variants(records, later_calls=0)
    assert (summary.ok_runs, summary.failed_runs) == (1, 1)
    assert summary.quality_mean == 1.0
    assert summary.tokens_spent_mean == 3500


def test_variant_with_only_failures_ranks_last():
    records = [run("broken", status="error"), run("works", quality=0.1)]
    ranked = summarize_variants(records, later_calls=10)
    assert [s.variant for s in ranked] == ["works", "broken"]
    assert ranked[1].ok_runs == 0


def test_unscored_variants_rank_by_cost_and_the_report_says_so():
    records = [run("grows", quality=None, growth_end=9000), run("lean", quality=None, growth_end=1500)]
    ranked = summarize_variants(records, later_calls=10)
    assert [s.variant for s in ranked] == ["lean", "grows"]
    text = render_markdown(ranked, [], later_calls=10)
    assert "unscored" in text
    assert "ranking is by context-weighted cost alone" in text


def test_markdown_lists_failed_runs_with_their_error():
    failed = run("A", status="error", run_index=3)
    text = render_markdown(summarize_variants([run("A"), failed], 10), [failed], later_calls=10)
    assert "A / t1 / run 3: error: no result after 300 s" in text


def write_runs(tmp_path, records):
    path = tmp_path / "runs.jsonl"
    path.write_text("".join(json.dumps(r.to_json()) + "\n" for r in records), encoding="utf-8")
    return path


def test_cli_prints_markdown_and_json(tmp_path, capsys):
    path = write_runs(tmp_path, [run("A"), run("B", quality=0.9)])
    assert run_efficiency_report_cli([str(path)]) == 0
    assert "| 1 | B |" in capsys.readouterr().out
    assert run_efficiency_report_cli([str(path), "--json", "--later-calls", "3"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["later_calls"] == 3
    assert out["failures"] == []
    assert [v["variant"] for v in out["variants"]] == ["B", "A"]


@pytest.mark.parametrize("content, message", [("", "has no runs"), ("{bad\n", "runs.jsonl:1:")])
def test_cli_reports_empty_or_bad_files(tmp_path, capsys, content, message):
    path = tmp_path / "runs.jsonl"
    path.write_text(content, encoding="utf-8")
    assert run_efficiency_report_cli([str(path)]) == 2
    assert message in capsys.readouterr().err


def test_json_keeps_failed_runs(tmp_path, capsys):
    path = write_runs(tmp_path, [run("A"), run("A", status="timed_out", run_index=2)])
    assert run_efficiency_report_cli([str(path), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [f["status"] for f in out["failures"]] == ["timed_out"]


def test_cost_usd_mean_only_when_every_ok_run_reports_it():
    with_cost = run("A").to_json() | {"cost_usd": 0.02}
    records = [parse_run_record(with_cost), run("A", run_index=2)]
    (summary,) = summarize_variants(records, later_calls=0)
    assert summary.cost_usd_mean is None
    (summary,) = summarize_variants([parse_run_record(with_cost)], later_calls=0)
    assert summary.cost_usd_mean == 0.02
