"""Tests of efficiency__contract section 2. IDs such as R1 are rows of efficiency__test_plan."""

import copy
import json

import pytest

from nn.operations.efficiency.run_record__common import RunRecordError, parse_run_record, read_run_records, write_run_records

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
    "cost_usd": 0.5,
    "prereq_sha256": "abc",
    "inter_call_elapsed_s": 2,
}
STRINGS = ["model", "effort", "variant", "task_id", "started_at", "source_log"]
COUNTS = ["run_index", "turns"]
COUNTS += [f"tokens.{name}" for name in ("input_uncached", "cache_write", "cache_read", "output")]
COUNTS += [f"context.{name}" for name in ("filled_start", "filled_end", "filled_peak", "window", "compactions")]
OBJECTS = ["tokens", "context", "quality"]
REQUIRED = ["harness", "status", "wall_s", "quality.measure", *STRINGS, *COUNTS, *OBJECTS]
OPTIONAL = ["error", "prereq_sha256", "cost_usd", "inter_call_elapsed_s", "tokens.reasoning", "quality.value"]
NUMBERS = ["wall_s", "cost_usd", "inter_call_elapsed_s", "quality.value"]
DELETE = object()


def changed(path, value):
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


def rejects(path, value):
    with pytest.raises(RunRecordError, match=path.split(".")[-1]):
        parse_run_record(changed(path, value))


# R1: required and optional fields


@pytest.mark.parametrize("path", REQUIRED)
def test_required_field_may_not_be_absent_or_null(path):
    rejects(path, DELETE)
    rejects(path, None)


@pytest.mark.parametrize("path", OPTIONAL)
def test_optional_field_may_be_null_or_absent(path):
    for value in (None, DELETE):
        record = parse_run_record(changed(path, value))
        for name in path.split("."):
            record = getattr(record, name)
        assert record is None


# R2: types


@pytest.mark.parametrize("path", STRINGS)
def test_string_may_be_empty_but_not_another_type(path):
    assert getattr(parse_run_record(changed(path, "")), path) == ""
    rejects(path, 5)


@pytest.mark.parametrize("path", [*COUNTS, "tokens.reasoning"])
def test_count_is_an_integer_of_0_or_more(path):
    for bad in (-1, 1.5, "1", True, False):
        rejects(path, bad)


@pytest.mark.parametrize("path", NUMBERS)
def test_number_is_finite_and_0_or_more(path):
    for good in (0, 2, 2.5):
        parse_run_record(changed(path, good))
    for bad in (-0.5, "1", True, False, float("nan"), float("inf"), 10**400):
        rejects(path, bad)


@pytest.mark.parametrize(
    "path, value",
    [("harness", "gemini"), ("status", "done"), ("quality.measure", 1), ("prereq_sha256", 1), ("error", 1)] + [(name, []) for name in OBJECTS],
)
def test_other_wrong_values_name_the_field(path, value):
    rejects(path, value)


# R3: rules between fields


def test_window_and_peak_rules():
    rejects("context.window", 0)
    rejects("context.filled_peak", 33367)
    data = changed("context.filled_start", 40000)
    with pytest.raises(RunRecordError, match="filled_peak"):
        parse_run_record(data)


def test_error_is_empty_exactly_when_the_run_is_ok():
    assert parse_run_record(changed("error", "")).status == "ok"
    rejects("error", "boom")
    for status in ("timed_out", "error"):
        for empty in (None, ""):
            with pytest.raises(RunRecordError, match="error"):
                parse_run_record(changed("status", status) | {"error": empty})
        record = parse_run_record(changed("status", status) | {"error": "no result"})
        assert (record.status, record.error) == (status, "no result")


# R4: attributes, unknown fields and the round trip


def test_record_has_the_fields_as_attributes():
    record = parse_run_record(GOOD)
    for name, value in GOOD.items():
        if name not in OBJECTS:
            assert getattr(record, name) == value
    for name in OBJECTS:
        assert {field: getattr(getattr(record, name), field) for field in GOOD[name]} == GOOD[name]


def test_round_trip_through_json_ignores_unknown_fields():
    record = parse_run_record(GOOD)
    assert parse_run_record(json.loads(json.dumps(record.to_json()))) == record
    data = copy.deepcopy(GOOD) | {"extra": 1}
    data["tokens"]["extra"] = 1
    assert parse_run_record(data) == record


# R5, R6: runs files


def test_write_appends_and_read_keeps_the_order(tmp_path):
    path = tmp_path / "runs.jsonl"
    records = [parse_run_record(changed("run_index", n)) for n in (1, 2, 3)]
    write_run_records(path, records[:2])
    write_run_records(path, records[2:])
    assert list(read_run_records(path)) == records


def test_write_does_not_create_the_directory(tmp_path):
    with pytest.raises(OSError):
        write_run_records(tmp_path / "gone" / "runs.jsonl", [parse_run_record(GOOD)])


@pytest.mark.parametrize("bad", ["{not json", "[]", "{}"])
def test_bad_line_is_located_after_the_records_before_it(tmp_path, bad):
    path = tmp_path / "runs.jsonl"
    path.write_text(f"{json.dumps(GOOD)}\n\n{bad}\n", encoding="utf-8")
    records = iter(read_run_records(path))
    assert next(records) == parse_run_record(GOOD)
    with pytest.raises(RunRecordError) as raised:
        next(records)
    message = str(raised.value)
    assert "runs.jsonl" in message and "3" in message.split("runs.jsonl", 1)[1]


@pytest.mark.parametrize("name", ["gone.jsonl", "."], ids=["missing", "a directory"])
def test_file_that_cannot_be_read_raises_only_while_iterating(tmp_path, name):
    records = read_run_records(tmp_path / name)
    with pytest.raises(OSError):
        next(iter(records))
