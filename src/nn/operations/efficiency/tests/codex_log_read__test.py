"""Tests of the codex reader in efficiency__contract section 3 (rows L1 to L3 and L5 of efficiency__test_plan)."""

import json

import pytest

from nn.operations.efficiency.codex_log_read import read_codex_log
from nn.operations.efficiency.run_record__shared import HarnessLogError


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
    def read_records(records, **kwargs):
        path = tmp_path / "rollout.jsonl"
        path.write_text("\n\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        reading = read_codex_log(path, **kwargs)
        assert (reading.harness, reading.source_log) == ("codex", str(path))
        return reading

    return read_records


def test_start_and_length_come_from_the_first_and_last_records_in_the_file(read):
    reading = read([record("session_meta", "10:00:10"), simple("10:00:05"), record("session_meta", "10:00:30")])
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:00:10Z", 20.0)


def test_last_time_before_the_first_is_an_error(read):
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read([record("session_meta", "10:00:10"), simple("10:00:05")])


@pytest.mark.parametrize("since", ["yesterday", "2026-12-08T10:00:00"])
def test_since_that_is_invalid_or_has_no_time_zone_is_a_plain_valueerror(read, since):
    with pytest.raises(ValueError) as raised:
        read([record("session_meta", "10:00:10"), record("session_meta", "10:00:30")], since=since)
    assert not isinstance(raised.value, HarnessLogError)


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


@pytest.mark.parametrize("payload", [{}, {"info": None}, {"info": {}}])
def test_token_count_without_info_is_skipped(read, payload):
    assert read([record("event_msg", "10:00:00", type="token_count", **payload), simple()]).calls == 1


@pytest.mark.parametrize("info", [{"last_token_usage": usage(1)}, {"total_token_usage": usage(1)}])
def test_info_without_both_usages_is_an_error(read, info):
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read([record("event_msg", "10:00:00", type="token_count", info=info), simple()])


@pytest.mark.parametrize("empty", [{}, {"cached_input_tokens": None, "cache_write_input_tokens": None, "output_tokens": None}])
def test_missing_or_null_usage_number_counts_as_0(read, empty):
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


@pytest.mark.parametrize("empty", [{}, {"reasoning_output_tokens": None}])
def test_reasoning_is_none_when_the_last_total_has_none(read, empty):
    total = usage(200, out=20)
    del total["reasoning_output_tokens"]
    assert read([simple(), count("10:00:06", usage(100, out=10), total | empty)]).tokens.reasoning is None


FIELDS = {
    "input_tokens": "input_uncached",
    "cached_input_tokens": "cache_read",
    "cache_write_input_tokens": "cache_write",
    "output_tokens": "output",
    "reasoning_output_tokens": "reasoning",
}


@pytest.mark.parametrize("null", [False, True], ids=["missing", "null"])
@pytest.mark.parametrize("name", [name for name in FIELDS if name != "reasoning_output_tokens"])
def test_spending_before_is_0_when_the_first_total_leaves_out_a_number(read, name, null):
    others = usage(0 if name == "input_tokens" else 100)
    first_total = others | {name: None}
    if not null:
        del first_total[name]
    first = count("10:00:05", others | {name: 4}, first_total)
    last = count("10:00:06", others | {name: 6}, others | {name: 10})
    assert getattr(read([first, last]).tokens, FIELDS[name]) == 10


@pytest.mark.parametrize("null", [False, True], ids=["missing", "null"])
@pytest.mark.parametrize("last_total", [10, 110], ids=["new session", "resumed session"])
def test_reasoning_is_none_when_the_first_total_has_none(read, last_total, null):
    # The resumed session had spent 100 reasoning tokens before, which its first total doesn't show.
    first_total = usage(100, out=10) | {"reasoning_output_tokens": None}
    if not null:
        del first_total["reasoning_output_tokens"]
    first = count("10:00:05", usage(100, out=10, reasoning=4), first_total)
    last = count("10:00:06", usage(100, out=10, reasoning=6), usage(200, out=20, reasoning=last_total))
    tokens = read([first, last]).tokens
    assert (tokens.reasoning, tokens.output) == (None, 20)


# Before its first counted response, this session had spent 100 input tokens and 18 of each other kind.
RESUMED = count("10:00:05", usage(10, 2, 2, 2, 2), usage(110, 20, 20, 20, 20))


@pytest.mark.parametrize("later", [[], [count("10:00:07", usage(10), usage(310, 40, 40, 40, 40))]], ids=["last", "middle"])
@pytest.mark.parametrize("name", list(FIELDS))
def test_total_below_what_was_spent_before_is_an_error(read, name, later):
    total = usage(210, 30, 30, 30, 30) | {name: 5}
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read([RESUMED, count("10:00:06", usage(10), total), *later])


@pytest.mark.parametrize("null", [False, True], ids=["missing", "null"])
def test_reasoning_spent_before_is_no_error_when_a_middle_total_has_none(read, null):
    middle = usage(210, 30, 30, write=30) | {"reasoning_output_tokens": None}
    if not null:
        del middle["reasoning_output_tokens"]
    last = count("10:00:07", usage(100, 10, 10, 10, 10), usage(310, 40, 40, 40, 40))
    tokens = read([RESUMED, count("10:00:06", usage(100, 10, 10, write=10), middle), last]).tokens
    assert (tokens.reasoning, tokens.output) == (22, 22)


def test_total_before_since_is_not_checked(read):
    low = count("10:00:00", usage(10), usage(10))
    assert read([low, RESUMED], since="2026-12-08T10:00:05Z").tokens.output == 2


@pytest.mark.parametrize("null", [False, True], ids=["missing", "null"])
def test_reasoning_spent_before_is_no_error_when_the_last_total_has_none(read, null):
    total = usage(210, 30, 30, write=30) | {"reasoning_output_tokens": None}
    if not null:
        del total["reasoning_output_tokens"]
    tokens = read([RESUMED, count("10:00:06", usage(100, 10, 10, write=10), total)]).tokens
    assert (tokens.reasoning, tokens.output, tokens.cache_read, tokens.cache_write) == (None, 12, 12, 12)
    assert tokens.input_uncached == 110 - 12 - 12


def test_model_is_empty_when_nothing_names_one(read):
    assert read([simple()]).model == ""


def test_window_is_none_when_the_log_does_not_report_it(read):
    assert read([count("10:00:00", usage(7), usage(7), window=None)]).window is None


@pytest.mark.parametrize("since", ["2026-12-08T10:05:00Z", "2026-12-08T02:05:00-08:00"])
def test_since_keeps_records_at_or_after_it(read, since):
    records = [
        count("10:04:59", usage(1000, out=100, reasoning=20), usage(1000, out=100, reasoning=20)),
        record("session_meta", None),
        record("turn_context", "10:05:00", model="gpt-6.2-sol"),
        count("10:05:10", usage(1500, 800, 200, 40), usage(2500, 800, 300, 60)),
    ]
    reading = read(records, since=since)
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:05:00Z", 10.0)
    assert (reading.calls, reading.filled_start) == (1, 1500)
    tokens = reading.tokens
    assert (tokens.input_uncached, tokens.cache_read, tokens.output, tokens.reasoning) == (700, 800, 200, 40)


@pytest.mark.parametrize(
    "records, since",
    [
        ([record("session_meta", "10:00:00")], None),
        ([simple(None)], None),
        ([simple() | {"timestamp": "yesterday"}], None),
        ([simple()], "2026-12-08T11:00:00Z"),
    ],
    ids=["no usage", "no times", "bad time", "nothing since"],
)
def test_unusable_log_is_an_error_naming_the_file(read, records, since):
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read(records, since=since)


@pytest.mark.parametrize("bad", ["{oops", "[]"])
def test_line_that_is_not_an_object_is_located(tmp_path, bad):
    path = tmp_path / "rollout.jsonl"
    path.write_text(json.dumps(simple()) + f"\n\n{bad}\n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl\D*3"):
        read_codex_log(path)


def test_missing_file_is_named(tmp_path):
    with pytest.raises(HarnessLogError, match=r"gone\.jsonl"):
        read_codex_log(tmp_path / "gone.jsonl")
