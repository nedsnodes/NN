"""Tests of the codex reader in efficiency__contract section 3 (rows L1 to L3 and L5 of efficiency__test_plan)."""

import json

import pytest

from nn.operations.efficiency.codex_log_read import read_codex_log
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


def test_start_and_length_skip_records_without_a_time(read):
    reading = read([simple(None), record("session_meta", "10:00:10"), record("session_meta", "10:00:30"), simple(None)])
    assert (reading.started_at, reading.wall_s, reading.calls) == ("2026-12-08T10:00:10Z", 20.0, 2)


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


NAMES = list(usage(0))
REASONING = "reasoning_output_tokens"


def without(numbers, name, null):
    """The usage without one number, which is null or missing."""
    rest = {key: value for key, value in numbers.items() if key != name}
    return rest | {name: None} if null else rest


def resumed_session(change=None, place=None):
    """Three records of a session that had spent 100 input tokens and 18 of each other kind before the first.

    place is the index of the one usage that change is applied to: the last and total usage of each record, in order.
    """
    usages = [usage(10, 2, 2, 2, 2), usage(110, 20, 20, 20, 20)]
    usages += [usage(100, 10, 10, 10, 10), usage(210, 30, 30, 30, 30)]
    usages += [usage(100, 10, 10, 10, 10), usage(310, 40, 40, 40, 40)]
    if change:
        usages[place] = change(usages[place])
    return [count(f"10:00:0{n}", usages[2 * n], usages[2 * n + 1]) for n in range(3)]


PLACES = pytest.mark.parametrize("place", range(6), ids=["first last", "first total", "middle last", "middle total", "end last", "end total"])
NULL = pytest.mark.parametrize("null", [False, True], ids=["missing", "null"])


@NULL
@PLACES
@pytest.mark.parametrize("name", [name for name in NAMES if name != REASONING])
def test_number_that_only_some_usages_report_is_an_error(read, name, place, null):
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read(resumed_session(lambda numbers: without(numbers, name, null), place))


@NULL
@PLACES
def test_reasoning_is_none_unless_every_usage_reports_it(read, place, null):
    tokens = read(resumed_session(lambda numbers: without(numbers, REASONING, null), place)).tokens
    assert (tokens.reasoning, tokens.output, tokens.cache_read, tokens.cache_write) == (None, 22, 22, 22)
    assert tokens.input_uncached == 210 - 22 - 22


LATER = pytest.mark.parametrize("n", [1, 2], ids=["middle", "end"])


@LATER
@pytest.mark.parametrize("name", NAMES)
def test_total_below_the_previous_total_is_an_error(read, name, n):
    # One less than the previous total, but not below what was spent before plus its own last_token_usage.
    records = resumed_session()
    previous, info = (records[i]["payload"]["info"] for i in (n - 1, n))
    info["last_token_usage"] = usage(1)
    info["total_token_usage"][name] = previous["total_token_usage"][name] - 1
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read(records)


@LATER
@pytest.mark.parametrize("name", NAMES)
def test_total_must_hold_what_was_spent_before_plus_its_own_last_usage(read, name, n):
    # The total is never below the previous one or its own last_token_usage.
    records = resumed_session()
    info = records[n]["payload"]["info"]
    spent_before = 100 if name == "input_tokens" else 18
    most = info["total_token_usage"][name] - spent_before
    info["last_token_usage"] = usage(100) | {name: most}
    assert read(records).tokens.output == 22
    info["last_token_usage"][name] = most + 1
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read(records)


@pytest.mark.parametrize("n", range(3), ids=["first", "middle", "end"])
def test_record_that_repeats_the_previous_usage_adds_no_tokens(read, n):
    records = resumed_session()
    assert read([*records[: n + 1], *records[n:]]).tokens == read(records).tokens


@pytest.mark.parametrize("place", [0, 2, 4], ids=["first", "middle", "end"])
@pytest.mark.parametrize("name", NAMES)
def test_total_below_its_own_last_usage_is_an_error(read, name, place):
    records = resumed_session(lambda numbers: usage(100, 10, 10, 10, 10) | {name: 400 if name == "input_tokens" else 50}, place)
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read(records)


# Usages for the middle record. Each reasoning total breaks one rule. The session had spent 18 before, and the previous total is 20.
LOW_REASONING = {
    "below its own last usage": (usage(100, reasoning=50), usage(210, 30, 30, 30, 30)),
    "below the previous total": (usage(100), usage(210, 30, 30, 19, 30)),
    "below before plus its own": (usage(100, reasoning=13), usage(210, 30, 30, 30, 30)),
}


@pytest.mark.parametrize("last, total", LOW_REASONING.values(), ids=LOW_REASONING.keys())
def test_low_reasoning_total_is_an_error_only_if_every_usage_so_far_reports_reasoning(read, last, total):
    first, _, end = resumed_session()
    low = count("10:00:01", last, total)
    no_reasoning = [without(numbers, REASONING, False) for numbers in (usage(100, 10, 10, 10, 10), usage(310, 40, 40, 40, 40))]
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl"):
        read([first, low, count("10:00:02", *no_reasoning)])
    for place in (0, 1):
        first = resumed_session(lambda numbers: without(numbers, REASONING, False), place)[0]
        assert read([first, low, end]).tokens.reasoning is None


@pytest.mark.parametrize("place", [2, 3], ids=["last", "total"])
def test_reasoning_total_may_fall_after_a_usage_without_reasoning(read, place):
    first, middle, _ = resumed_session(lambda numbers: without(numbers, REASONING, False), place)
    low = count("10:00:02", usage(100, 10, 10, 10, 10), usage(310, 40, 40, 5, 40))
    assert read([first, middle, low]).tokens.reasoning is None


def test_usage_before_since_is_not_checked(read):
    # Its total is below its own last_token_usage, and the next total is below it.
    uncounted = count("09:00:00", {"input_tokens": 5000}, {"input_tokens": 1000})
    tokens = read([uncounted, *resumed_session()], since="2026-12-08T10:00:00Z").tokens
    assert (tokens.output, tokens.reasoning) == (22, 22)


def test_first_counted_record_adds_its_own_usage_even_if_it_repeats_one_before_since(read):
    last, total = usage(100, 10, 10, 10, 10), usage(210, 30, 30, 30, 30)
    reading = read([count("09:59:59", last, total), count("10:00:00", last, total)], since="2026-12-08T10:00:00Z")
    tokens = reading.tokens
    assert (tokens.input_uncached, tokens.cache_read, tokens.cache_write, tokens.output, tokens.reasoning) == (80, 10, 10, 10, 10)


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


@pytest.mark.parametrize("separator", LINE_SEPARATORS, ids=ascii)
def test_unescaped_line_separator_in_a_text_does_not_end_the_line(tmp_path, separator):
    path = tmp_path / "session.jsonl"
    records = [simple("10:00:05"), count("10:00:06", usage(50, out=5), usage(150, out=15))]
    lines = [json.dumps(record | {"text": f"before{separator}after"}, ensure_ascii=False) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    reading = read_codex_log(path)
    assert (reading.calls, reading.tokens.output) == (2, 15)


@pytest.mark.parametrize("bad", ["{oops", "[]"])
def test_line_that_is_not_an_object_is_located(tmp_path, bad):
    path = tmp_path / "rollout.jsonl"
    path.write_text(json.dumps(simple()) + f"\n\n{bad}\n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match=r"rollout\.jsonl\D*3"):
        read_codex_log(path)


def test_missing_file_is_named(tmp_path):
    with pytest.raises(HarnessLogError, match=r"gone\.jsonl"):
        read_codex_log(tmp_path / "gone.jsonl")
