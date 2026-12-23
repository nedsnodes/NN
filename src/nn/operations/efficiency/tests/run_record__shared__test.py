import copy
import json

import pytest

from nn.operations.efficiency.run_record__shared import (
    RunRecordError,
    parse_run_record,
    read_run_records,
    write_run_records,
)

GOOD = {
    "harness": "codex",
    "model": "gpt-6.2-sol",
    "effort": "xhigh",
    "variant": "A: onboarded",
    "task_id": "documentation-hld-seeded",
    "run_index": 1,
    "started_at": "2026-12-08T06:30:00-08:00",
    "wall_s": 36.4,
    "turns": 3,
    "status": "ok",
    "error": None,
    "tokens": {"input_uncached": 18000, "cache_write": 0, "cache_read": 15232, "output": 1671, "reasoning": 570},
    "context": {"filled_start": 0, "filled_end": 33368, "filled_peak": 33368, "window": 475000, "compactions": 0},
    "quality": {"measure": "seeded_recall", "value": 0.72},
    "source_log": "~/.codex/sessions/2026/12/08/rollout-example.jsonl",
    "cost_usd": None,
    "prereq_sha256": None,
    "inter_call_elapsed_s": None,
}


def changed(path: str, value):
    data = copy.deepcopy(GOOD)
    *parents, last = path.split(".")
    target = data
    for name in parents:
        target = target[name]
    if value is DELETE:
        del target[last]
    else:
        target[last] = value
    return data


DELETE = object()


def test_good_record_round_trips_through_json():
    record = parse_run_record(GOOD)
    assert record.context.growth == 33368
    assert record.context.fraction_end == pytest.approx(33368 / 475000)
    assert parse_run_record(json.loads(json.dumps(record.to_json()))) == record


def test_reasoning_may_be_null_when_the_log_omits_it():
    assert parse_run_record(changed("tokens.reasoning", None)).tokens.reasoning is None


def test_failed_run_keeps_its_record_with_an_error_and_no_score():
    data = changed("status", "timed_out")
    data["error"] = "no result after 300 s"
    data["quality"]["value"] = None
    record = parse_run_record(data)
    assert record.status == "timed_out"
    assert record.quality.value is None


@pytest.mark.parametrize(
    "path, value, message",
    [
        ("harness", "gemini", "harness must be one of"),
        ("status", "done", "status must be one of"),
        ("model", DELETE, "model is missing"),
        ("tokens.output", DELETE, "tokens.output is missing"),
        ("tokens.output", -1, "tokens.output must not be negative"),
        ("tokens.cache_read", 1.5, "tokens.cache_read must be int"),
        ("run_index", True, "run_index must be int"),
        ("wall_s", "36", "wall_s must be a number"),
        ("context.window", 0, "context.window must be positive"),
        ("context.filled_peak", 10, "filled_peak is below"),
        ("error", "boom", "status is ok but error is set"),
        ("status", "error", "error is empty"),
        ("quality", [], "quality must be dict"),
    ],
)
def test_malformed_record_names_the_bad_field(path, value, message):
    with pytest.raises(RunRecordError, match=message):
        parse_run_record(changed(path, value))


def test_non_object_is_rejected():
    with pytest.raises(RunRecordError, match="must be a JSON object"):
        parse_run_record([GOOD])


def test_jsonl_write_then_read(tmp_path):
    path = tmp_path / "runs.jsonl"
    records = [parse_run_record(GOOD), parse_run_record(changed("run_index", 2))]
    write_run_records(path, records)
    assert list(read_run_records(path)) == records


def test_bad_jsonl_line_reports_file_and_line_number(tmp_path):
    path = tmp_path / "runs.jsonl"
    path.write_text(json.dumps(GOOD) + "\n\n{not json\n", encoding="utf-8")
    with pytest.raises(RunRecordError, match=r"runs\.jsonl:3:"):
        list(read_run_records(path))
