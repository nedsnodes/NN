"""Tests of the codex reader in efficiency__contract section 3 (rows L1 to L3 and L5 of efficiency__test_plan)."""

import json

import pytest

from nn.operations.efficiency.codex_transcript_usage_read import read_codex_transcript_usage
from nn.operations.efficiency.run_record__common import HarnessLogError

# Characters that some programs treat as line ends. JSON may hold them unescaped, and only a newline ends a line of JSONL.
LINE_SEPARATORS = ["\u2028", "\u2029", "\u0085"]


def record(kind, ts, **payload):
    return {"type": kind, "payload": payload} | ({"timestamp": f"2026-12-08T{ts}Z"} if ts else {})


def usage(inp, cached=0, out=0, reasoning=0, write=0):
    return {
        "input_tokens": inp,
        "cached_input_tokens": cached,
        "cache_write_input_tokens": write,
        "output_tokens": out,
        "reasoning_output_tokens": reasoning,
    }


def count(ts, last, total, window=475000):
    info = {"last_token_usage": last, "total_token_usage": total, "model_context_window": window}
    return record("event_msg", ts, type="token_count", info=info)


def simple(ts="10:00:05"):
    return count(ts, usage(100, out=10), usage(100, out=10))


@pytest.fixture
def read(tmp_path):
    def read_records(records):
        path = tmp_path / "rollout.jsonl"
        path.write_text("\n\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        reading = read_codex_transcript_usage(path)
        assert (reading.harness, reading.source_log) == ("codex", str(path))
        return reading

    return read_records


def test_start_and_length_come_from_the_first_and_last_records_in_the_file(read):
    reading = read([record("session_meta", "10:00:10"), simple("10:00:05"), record("session_meta", "10:00:30")])
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:00:10Z", 20.0)


def test_last_time_before_the_first_is_an_error(read):
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read([record("session_meta", "10:00:10"), simple("10:00:05")])


def test_start_and_length_skip_records_without_a_time(read):
    reading = read([simple(None), record("session_meta", "10:00:10"), record("session_meta", "10:00:30"), simple(None)])
    assert (reading.started_at, reading.wall_s, reading.calls) == ("2026-12-08T10:00:10Z", 20.0, 2)


def test_resumed_session_counts_only_what_it_spent_itself(read):
    # The first total already holds 1,000,000 input tokens from before.
    first = count("10:00:05", usage(30000, 20000, 400, 100, write=3000), usage(1030000, 1020000, 5400, 1100, write=4000))
    last = count("10:00:30", usage(12000, 11000, 600, 50, write=500), usage(1042000, 1031000, 6000, 1150, write=4500))
    reading = read(
        [
            record("session_meta", "10:00:00"),
            record("token_usage_record", "10:00:05", model="gpt-6.2-sol"),
            first,
            first,
            record("compacted", "10:00:20"),
            record("token_usage_record", "10:00:30", model="gpt-6.2-astra"),
            last,
            record("session_meta", "10:00:40"),
        ]
    )
    tokens = reading.tokens
    assert (tokens.cache_read, tokens.cache_write, tokens.output, tokens.reasoning) == (31000, 3500, 1000, 150)
    assert tokens.input_uncached == 42000 - 31000 - 3500
    assert (reading.calls, reading.model) == (2, "gpt-6.2-astra")
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (30000, 12000, 30000)
    assert (reading.compactions, reading.window) == (1, 475000)
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:00:00Z", 40.0)


def test_without_call_records_calls_are_the_token_counts_and_the_first_turn_names_the_model(read):
    turns = [record("turn_context", "10:00:00", model="gpt-6.2-sol"), record("turn_context", "10:00:06", model="gpt-6.2-astra")]
    second = count("10:00:07", usage(50), usage(150, out=10))
    reading = read([turns[0], simple(), turns[1], second])
    assert (reading.calls, reading.model, reading.tokens.input_uncached) == (2, "gpt-6.2-sol", 150)


def test_context_comes_from_the_usage_records_however_many_calls_there_are(read):
    calls = [record("token_usage_record", f"10:00:0{n}", model="gpt-6.2-sol") for n in range(5)]
    usages = [count("10:00:05", usage(20), usage(20)), count("10:00:06", usage(70), usage(90)), count("10:00:07", usage(40), usage(130))]
    reading = read([*calls, *usages])
    assert (reading.calls, reading.filled_start, reading.filled_end, reading.filled_peak) == (5, 20, 40, 70)


def test_without_call_records_a_repeated_usage_record_is_a_call(read):
    assert read([simple(), simple()]).calls == 2


@pytest.mark.parametrize("payload", [{}, {"info": None}, {"info": {}}])
def test_token_count_without_info_is_skipped(read, payload):
    assert read([record("event_msg", "10:00:00", type="token_count", **payload), simple()]).calls == 1


@pytest.mark.parametrize("info", [{"last_token_usage": usage(1)}, {"total_token_usage": usage(1)}])
def test_info_without_both_usages_is_an_error(read, info):
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read([record("event_msg", "10:00:00", type="token_count", info=info), simple()])


@pytest.mark.parametrize("empty", [{}, {"cached_input_tokens": None, "cache_write_input_tokens": None, "output_tokens": None}])
def test_usage_number_that_no_usage_reports_counts_as_0(read, empty):
    numbers = {"input_tokens": 7} | empty
    tokens = read([count("10:00:00", numbers, numbers)]).tokens
    assert (tokens.input_uncached, tokens.cache_write, tokens.cache_read, tokens.output) == (7, 0, 0, 0)


@pytest.mark.parametrize("bad", [-1, 1.5, "1", True])
@pytest.mark.parametrize("name", list(usage(0)))
@pytest.mark.parametrize("where", ["last", "total"])
def test_usage_number_that_is_not_a_count_is_an_error(read, where, name, bad):
    good = usage(9, 1, 1, 1, 1)
    numbers = {"last": good, "total": good} | {where: good | {name: bad}}
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read([count("10:00:00", **numbers)])


def resumed_session():
    """Three records of a session that had spent 100 input tokens and 18 of each other kind before the first."""
    usages = [
        (usage(10, 2, 2, 2, 2), usage(110, 20, 20, 20, 20)),
        (usage(100, 10, 10, 10, 10), usage(210, 30, 30, 30, 30)),
        (usage(100, 10, 10, 10, 10), usage(310, 40, 40, 40, 40)),
    ]
    return [count(f"10:00:0{n}", last, total) for n, (last, total) in enumerate(usages)]


@pytest.mark.parametrize("null", [False, True], ids=["missing", "null"])
@pytest.mark.parametrize("n, reasoning", [(1, 22), (2, None)], ids=["middle", "end"])
def test_reasoning_is_none_only_when_the_last_total_has_none(read, n, reasoning, null):
    records = resumed_session()
    total = records[n]["payload"]["info"]["total_token_usage"]
    del total["reasoning_output_tokens"]
    if null:
        total["reasoning_output_tokens"] = None
    tokens = read(records).tokens
    assert (tokens.reasoning, tokens.output) == (reasoning, 22)


def test_number_that_only_later_usages_report_counts_as_0_before(read):
    first = {"input_tokens": 100}
    tokens = read([count("10:00:00", first, first), count("10:00:05", usage(100, 40, 5, 3, 10), usage(200, 40, 5, 3, 10))]).tokens
    assert (tokens.input_uncached, tokens.cache_read, tokens.cache_write, tokens.output, tokens.reasoning) == (150, 40, 10, 5, 3)


@pytest.mark.parametrize("n", range(3), ids=["first", "middle", "end"])
def test_record_that_repeats_the_previous_usage_adds_no_tokens(read, n):
    records = resumed_session()
    assert read([*records[: n + 1], *records[n:]]).tokens == read(records).tokens


def test_model_is_empty_when_nothing_names_one(read):
    assert read([simple()]).model == ""


def test_window_is_none_when_the_log_does_not_report_it(read):
    assert read([count("10:00:00", usage(7), usage(7), window=None)]).window is None


@pytest.mark.parametrize("last", [{}, {"model_context_window": None}, {"model_context_window": 0}], ids=["missing", "null", "0"])
def test_window_is_the_last_one_reported(read, last):
    end = simple()
    del end["payload"]["info"]["model_context_window"]
    end["payload"]["info"] |= last
    reading = read([count("10:00:00", usage(100, out=10), usage(100, out=10), window=window) for window in (300000, 400000)] + [end])
    assert reading.window == 400000


@pytest.mark.parametrize(
    "records",
    [
        [record("session_meta", "10:00:00")],
        [simple(None)],
        [simple() | {"timestamp": "yesterday"}],
    ],
    ids=["no usage", "no times", "bad time"],
)
def test_unusable_log_is_an_error_naming_the_file(read, records):
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read(records)


@pytest.mark.parametrize("separator", LINE_SEPARATORS, ids=ascii)
def test_unescaped_line_separator_in_a_text_does_not_end_the_line(tmp_path, separator):
    path = tmp_path / "session.jsonl"
    records = [simple("10:00:05"), count("10:00:06", usage(50, out=5), usage(150, out=15))]
    lines = [json.dumps(record | {"text": f"before{separator}after"}, ensure_ascii=False) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    reading = read_codex_transcript_usage(path)
    assert (reading.calls, reading.tokens.output) == (2, 15)


@pytest.mark.parametrize("bad", ["{oops", "[]"])
def test_line_that_is_not_an_object_is_located(tmp_path, bad):
    path = tmp_path / "rollout.jsonl"
    path.write_text(json.dumps(simple()) + f"\n\n{bad}\n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl\D*3"):
        read_codex_transcript_usage(path)


def test_missing_file_is_named(tmp_path):
    with pytest.raises(HarnessLogError, match=r"gone\.jsonl"):
        read_codex_transcript_usage(tmp_path / "gone.jsonl")
