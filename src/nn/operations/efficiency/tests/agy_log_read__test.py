"""Tests of the agy reader in efficiency__contract section 3 (rows L1 to L3, L6 and L7 of efficiency__test_plan)."""

import json

import pytest

from nn.operations.efficiency.agy_log_read import read_agy_log
from nn.operations.efficiency.run_record__common import HarnessLogError, RunTokens

MODEL = "gemini-4-neon-high"
INIT = {"event": "init", "init": {"model": MODEL}}
DELETE = object()
NUMBERS = ["input_tokens", "cache_read_tokens", "output_tokens"]
BAD_COUNTS = [-1, 1.5, "1", True]
# Characters that some programs treat as line ends. JSON may hold them unescaped, and only a newline ends a line of JSONL.
LINE_SEPARATORS = ["\u2028", "\u2029", "\u0085"]


def usage(inp, cached, out, thinking=None):
    data = {"input_tokens": inp, "cache_read_tokens": cached, "output_tokens": out}
    return data if thinking is None else data | {"thinking_tokens": thinking}


def at(kind, ts, **fields):
    return {"type": kind} | ({"created_at": f"2026-12-08T{ts}Z"} if ts else {}) | fields


def call(ts, inp, cached, out, model=MODEL):
    return at("PLANNER_RESPONSE", ts, model=model, **usage(inp, cached, out))


def step(tokens, step_type="agent_response", state="DONE"):
    return {"event": "step_update", "step_update": {"step_type": step_type, "state": state, "usage": tokens}}


def result(**changes):
    values = {"status": "SUCCESS", "duration_seconds": 14.2567, "num_turns": 3, "usage": usage(8000, 10881, 120)} | changes
    return {"event": "result", "result": {k: v for k, v in values.items() if v is not DELETE}}


@pytest.fixture
def read(tmp_path):
    def read_records(records, **kwargs):
        path = tmp_path / "agy.jsonl"
        path.write_text("\n\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        reading = read_agy_log(path, **kwargs)
        assert (reading.harness, reading.window, reading.source_log) == ("agy", None, str(path))
        assert reading.tokens.cache_write == 0
        return reading

    return read_records


# Transcript


def test_start_and_length_come_from_the_first_and_last_records_in_the_file(read):
    reading = read([call("10:00:10", 1, 1, 1), call("10:00:05", 1, 1, 1), call("10:00:30", 1, 1, 1)])
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:00:10Z", 20.0)


def test_last_time_before_the_first_is_an_error(read):
    with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
        read([call("10:00:10", 1, 1, 1), call("10:00:05", 1, 1, 1)])


@pytest.mark.parametrize("bad", [None, 5, ["2026-12-08T10:00:00Z"]], ids=["null", "number", "list"])
def test_created_at_that_is_not_text_counts_as_missing(read, bad):
    untimed = call(None, 1, 1, 1) | {"created_at": bad}
    records = [untimed, call("10:00:10", 1, 1, 1), call("10:00:30", 1, 1, 1), untimed]
    reading = read(records)
    assert (reading.started_at, reading.wall_s, reading.calls) == ("2026-12-08T10:00:10Z", 20.0, 4)
    assert read(records, since="2026-12-08T10:00:00Z").calls == 2
    with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
        read([untimed])


@pytest.mark.parametrize("since", ["yesterday", "2026-12-08T10:00:00"])
def test_since_that_is_invalid_or_has_no_time_zone_is_a_plain_valueerror(read, since):
    with pytest.raises(ValueError) as raised:
        read([call("10:00:10", 1, 1, 1), call("10:00:30", 1, 1, 1)], since=since)
    assert not isinstance(raised.value, HarnessLogError)


def test_transcript(read):
    reading = read(
        [
            at("USER_INPUT", "01:00:00"),
            call("01:00:05", 14966, 0, 317, model="gemini-4-carbon"),
            call("01:00:25", 4344, 18286, 115),
            at("CHECKPOINT", "01:00:30"),
            call("01:00:40", 5000, 12000, 200),
            at("USER_INPUT", "01:00:50"),
        ]
    )
    assert reading.tokens == RunTokens(input_uncached=24310, cache_write=0, cache_read=30286, output=632, reasoning=None)
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (14966, 17000, 22630)
    assert (reading.calls, reading.compactions, reading.model) == (3, 1, MODEL)
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T01:00:00Z", 50.0)


@pytest.mark.parametrize("since", ["2026-12-08T01:05:00Z", "2026-12-07T17:05:00-08:00"])
def test_since_keeps_transcript_records_at_or_after_it(read, since):
    records = [call("01:00:00", 5000, 0, 50), at("CHECKPOINT", "01:04:59"), at("CHECKPOINT", None), call("01:05:00", 1200, 8000, 90)]
    reading = read(records, since=since)
    assert (reading.calls, reading.compactions, reading.tokens.input_uncached, reading.filled_start) == (1, 0, 1200, 9200)
    assert reading.started_at == "2026-12-08T01:05:00Z"


@pytest.mark.parametrize("name", ["model", *NUMBERS])
def test_transcript_call_needs_every_field(read, name):
    record = call("01:00:00", 1, 1, 1)
    del record[name]
    for unusable in (record, record | {name: None}):
        with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
            read([unusable])


@pytest.mark.parametrize("bad", BAD_COUNTS)
@pytest.mark.parametrize("name", NUMBERS)
def test_transcript_number_that_is_not_a_count_is_an_error(read, name, bad):
    with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
        read([call("01:00:00", 1, 1, 1) | {name: bad}])


# Stream


def test_stream_with_calls(read):
    reading = read(
        [
            INIT,
            step(usage(12000, 10881, 400, 350)),
            step(usage(9, 9, 9, 9), state="RUNNING"),
            step(usage(9, 9, 9, 9), step_type="tool"),
            step(usage(2500, 23000, 300, 220)),
            result(usage=usage(1, 2, 3, 4)),  # not the sum of the calls
        ],
        started_at="2026-12-08T06:00:00Z",
    )
    assert reading.tokens == RunTokens(input_uncached=14500, cache_write=0, cache_read=33881, output=700, reasoning=570)
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (22881, 25500, 25500)
    assert (reading.calls, reading.compactions, reading.model) == (2, 0, MODEL)
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T06:00:00Z", 14.257)


@pytest.mark.parametrize("turns, calls", [(3, 3), (DELETE, 1)])
def test_stream_without_calls_uses_the_result(read, turns, calls):
    reading = read([INIT, result(num_turns=turns)])
    assert reading.tokens == RunTokens(input_uncached=8000, cache_write=0, cache_read=10881, output=120, reasoning=None)
    assert (reading.calls, reading.filled_start, reading.filled_end, reading.filled_peak) == (calls, 18881, 18881, 18881)


@pytest.mark.parametrize("bad", [None, -1, "1", True, float("nan"), float("inf"), 10**400], ids=lambda bad: str(bad)[:5])
def test_stream_duration_that_is_not_a_number_is_an_error(read, bad):
    with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
        read([INIT, result(duration_seconds=bad)])


def test_stream_model_may_come_from_the_result(read):
    assert read([result(model=MODEL)]).model == MODEL


def test_since_does_not_filter_a_stream(read):
    assert read([INIT, step(usage(1, 2, 3)), result()], since="2099-01-01T00:00:00Z").calls == 1


@pytest.mark.parametrize("since", ["yesterday", "2026-12-08T10:00:00"])
def test_bad_since_is_a_plain_valueerror_for_a_stream_too(read, since):
    with pytest.raises(ValueError) as raised:
        read([INIT, result()], since=since)
    assert not isinstance(raised.value, HarnessLogError)


def check_stream_usage_is_refused(read, tokens):
    for records in ([INIT, step(tokens), result()], [INIT, result(usage=tokens)]):
        with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
            read(records)


@pytest.mark.parametrize("name", NUMBERS)
def test_stream_usage_needs_every_number(read, name):
    tokens = usage(1, 1, 1)
    del tokens[name]
    check_stream_usage_is_refused(read, tokens)
    check_stream_usage_is_refused(read, tokens | {name: None})


@pytest.mark.parametrize("bad", BAD_COUNTS)
@pytest.mark.parametrize("name", [*NUMBERS, "thinking_tokens"])
def test_stream_number_that_is_not_a_count_is_an_error(read, name, bad):
    check_stream_usage_is_refused(read, usage(1, 1, 1, 1) | {name: bad})


@pytest.mark.parametrize(
    "calls, in_result, reasoning",
    [([350, 220], 999, 570), ([350, None], 999, 999), ([350, None], None, None), ([], 999, 999)],
    ids=["every call has one", "a call has none", "nor has the result", "no calls"],
)
def test_stream_reasoning_is_the_sum_of_the_calls_or_else_the_results(read, calls, in_result, reasoning):
    reading = read([INIT, *[step(usage(1, 1, 1, thinking)) for thinking in calls], result(usage=usage(2, 2, 2, in_result))])
    assert reading.tokens.reasoning == reasoning


# Both formats


@pytest.mark.parametrize("separator", LINE_SEPARATORS, ids=ascii)
@pytest.mark.parametrize(
    "records",
    [[call("01:00:00", 1, 2, 3), call("01:00:05", 1, 2, 3)], [INIT, step(usage(1, 2, 3)), step(usage(1, 2, 3)), result()]],
    ids=["transcript", "stream"],
)
def test_unescaped_line_separator_in_a_text_does_not_end_the_line(tmp_path, records, separator):
    path = tmp_path / "agy.jsonl"
    lines = [json.dumps(record | {"text": f"before{separator}after"}, ensure_ascii=False) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    reading = read_agy_log(path)
    assert (reading.calls, reading.tokens.output) == (2, 6)


# Errors


@pytest.mark.parametrize(
    "records, since",
    [
        ([at("USER_INPUT", "01:00:00")], None),
        ([call(None, 1, 1, 1)], None),
        ([call("01:00:00", 1, 1, 1) | {"created_at": "yesterday"}], None),
        ([call("01:00:00", 1, 1, 1)], "2026-12-08T02:00:00Z"),
        ([INIT], None),
        ([INIT, result(status="ERROR", error="invalid model")], None),
        ([INIT, result(duration_seconds=DELETE)], None),
        ([INIT, result(usage=DELETE)], None),
        ([result()], None),
        ([call("01:00:00", 1, 1, 1), INIT, result()], None),
    ],
    ids=[
        "no usage",
        "no times",
        "bad time",
        "nothing since",
        "no result",
        "failed status",
        "no duration",
        "no result usage",
        "no model",
        "mixed formats",
    ],
)
def test_unusable_log_is_an_error_naming_the_file(read, records, since):
    with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
        read(records, since=since)


@pytest.mark.parametrize("bad", ["{oops", "[]"])
def test_line_that_is_not_an_object_is_located(tmp_path, bad):
    path = tmp_path / "agy.jsonl"
    path.write_text(json.dumps(call("01:00:00", 1, 1, 1)) + f"\n\n{bad}\n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match=r"agy\.jsonl\D*3"):
        read_agy_log(path)


@pytest.mark.parametrize("content", [None, ""])
def test_missing_or_empty_file_is_named(tmp_path, content):
    path = tmp_path / "agy.jsonl"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(HarnessLogError, match=r"agy\.jsonl"):
        read_agy_log(path)
