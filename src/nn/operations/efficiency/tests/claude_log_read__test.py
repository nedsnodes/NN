"""Tests of the claude reader in efficiency__contract section 3 (rows L1 to L4 of efficiency__test_plan)."""

import json

import pytest

from nn.operations.efficiency.claude_log_read import read_claude_log
from nn.operations.efficiency.run_record__common import HarnessLogError

USER = {"type": "user", "timestamp": "2026-12-08T10:00:00Z"}
# Characters that some programs treat as line ends. JSON may hold them unescaped, and only a newline ends a line of JSONL.
LINE_SEPARATORS = ["\u2028", "\u2029", "\u0085"]


def usage(uncached=0, write=0, read=0, output=0, thinking=None):
    data = {"input_tokens": uncached, "cache_creation_input_tokens": write, "cache_read_input_tokens": read, "output_tokens": output}
    if thinking is not None:
        data["output_tokens_details"] = {"thinking_tokens": thinking}
    return data


def call(name, ts, tokens, *, sidechain=False, model="claude-opus-5-5"):
    record = {"type": "assistant", "requestId": f"req-{name}", "isSidechain": sidechain}
    record["message"] = {"id": f"msg-{name}", "model": model, "usage": tokens}
    return record | ({"timestamp": f"2026-12-08T{ts}Z"} if ts else {})


@pytest.fixture
def read(tmp_path):
    def read_records(records, files=None, **kwargs):
        """Read a session's log; files holds the records of other files, by their path from the log's folder."""
        path = tmp_path / "session.jsonl"
        for name, file_records in (files or {}).items():
            file = tmp_path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("".join(json.dumps(r) + "\n" for r in file_records), encoding="utf-8")
        path.write_text("\n\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        reading = read_claude_log(path, **kwargs)
        assert (reading.harness, reading.window, reading.source_log) == ("claude-code", None, str(path))
        return reading

    return read_records


def test_start_and_length_come_from_the_first_and_last_records_in_the_file(read):
    reading = read([call("1", "10:00:10", usage(1)), call("2", "10:00:05", usage(1)), call("3", "10:00:30", usage(1))])
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:00:10Z", 20.0)


def test_last_time_before_the_first_is_an_error(read):
    with pytest.raises(HarnessLogError, match=r"session\.jsonl"):
        read([call("1", "10:00:10", usage(1)), call("2", "10:00:05", usage(1))])


def test_start_and_length_skip_records_without_a_time(read):
    reading = read([call("1", None, usage(1)), USER, call("2", "10:00:20", usage(1)), call("3", None, usage(1))])
    assert (reading.started_at, reading.wall_s, reading.calls) == ("2026-12-08T10:00:00Z", 20.0, 3)


@pytest.mark.parametrize("since", ["yesterday", "2026-12-08T10:00:00"])
def test_since_that_is_invalid_or_has_no_time_zone_is_a_plain_valueerror(read, since):
    with pytest.raises(ValueError) as raised:
        read([call("1", "10:00:10", usage(1)), call("3", "10:00:30", usage(1))], since=since)
    assert not isinstance(raised.value, HarnessLogError)


def test_records_of_one_call_count_once_and_the_last_one_wins(read):
    reading = read(
        [
            USER,
            call("1", "10:00:01", usage(10, 1000, 0, 5)),
            call("1", "10:00:02", usage(10, 1000, 0, 50, thinking=20)),
            call("2", "10:00:10", usage(2, 100, 1010, 30, thinking=5)),
            {"type": "user", "timestamp": "2026-12-08T10:00:30Z"},
        ]
    )
    tokens = reading.tokens
    assert reading.calls == 2
    assert (tokens.input_uncached, tokens.cache_write, tokens.cache_read, tokens.output, tokens.reasoning) == (12, 1100, 1010, 80, 25)
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (1010, 1112, 1112)
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:00:00Z", 30.0)


def test_same_message_id_with_another_request_id_is_another_call(read):
    second = call("1", "10:00:02", usage(5, output=1))
    second["requestId"] = "req-other"
    assert read([call("1", "10:00:01", usage(5, output=1)), second]).calls == 2


def test_subagent_calls_count_only_as_tokens(read):
    reading = read(
        [
            call("1", "10:00:00", usage(write=500)),
            call("s", "10:00:05", usage(write=90000), sidechain=True, model="claude-haiku-5-5"),
        ]
    )
    assert (reading.calls, reading.tokens.cache_write, reading.filled_peak) == (1, 90500, 500)
    assert reading.model == "claude-opus-5-5"


def test_calls_in_subagent_files_at_any_depth_count_only_as_tokens(read):
    compaction = {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-08T10:00:06Z"}
    unmarked = call("b", "10:00:07", usage(20, 2000, 20000, 200, thinking=7), model="claude-haiku-5-5")
    del unmarked["isSidechain"]
    files = {
        # Its times are before the session's first record and after its last one.
        "session/subagents/agent-a.jsonl": [
            call("a", "09:00:00", usage(10, 1000, 10000, 100), sidechain=True, model="claude-haiku-5-5"),
            compaction,
            {"type": "user", "timestamp": "2026-12-08T11:00:00Z"},
        ],
        "session/subagents/workflows/run/agent-b.jsonl": [unmarked],
    }
    reading = read([call("1", "10:00:00", usage(1, 2, 3, 4, thinking=3)), call("2", "10:00:09", usage(1))], files)
    tokens = reading.tokens
    assert (tokens.input_uncached, tokens.cache_write, tokens.cache_read, tokens.output, tokens.reasoning) == (32, 3002, 30003, 304, 10)
    assert (reading.calls, reading.model, reading.compactions) == (2, "claude-opus-5-5", 0)
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (6, 1, 6)
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:00:00Z", 9.0)


def test_each_call_in_subagent_files_counts_once(read):
    other_request = call("1", "10:00:03", usage(1000))
    other_request["requestId"] = "req-other"
    files = {
        "session/subagents/agent-a.jsonl": [
            call("1", "10:00:00", usage(1)),
            other_request,
            call("a", "10:00:04", usage(20, output=1)),
            call("a", "10:00:05", usage(20, output=30)),
            call("placeholder", "10:00:06", usage(50000), model="<synthetic>"),
        ],
        "session/subagents/agent-b.jsonl": [call("a", "10:00:05", usage(20, output=30)), call("b", "10:00:07", usage(300))],
    }
    tokens = read([call("1", "10:00:00", usage(1))], files).tokens
    assert (tokens.input_uncached, tokens.output) == (1321, 30)


def test_only_agent_files_in_the_sessions_own_subagents_folder_count(read):
    names = ["session/subagents/notes.jsonl", "session/subagents/agent-a.json", "session/agent-b.jsonl", "subagents/agent-c.jsonl"]
    names += ["other/subagents/agent-d.jsonl", "agent-e.jsonl"]
    files = {name: [call(name, "10:00:01", usage(1000))] for name in names}
    files["session/subagents/agent-f.jsonl"] = [call("f", "10:00:01", usage(20))]
    assert read([call("1", "10:00:00", usage(1))], files).tokens.input_uncached == 21


def test_since_applies_to_subagent_files(read):
    calls = [call("old", "10:04:59", usage(1000)), call("untimed", None, usage(200)), call("at", "10:05:00", usage(30))]
    files = {"session/subagents/agent-a.jsonl": calls}
    session = [call("1", "10:05:00", usage(1))]
    assert read(session, files).tokens.input_uncached == 1231
    assert read(session, files, since="2026-12-08T10:05:00Z").tokens.input_uncached == 31


def test_subagent_files_copy_of_a_call_from_before_since_does_not_count(read):
    files = {"session/subagents/agent-a.jsonl": [call("old", "10:05:01", usage(1000)), call("a", "10:05:02", usage(30))]}
    session = [call("old", "10:04:59", usage(1000)), call("1", "10:05:00", usage(1))]
    assert read(session, files, since="2026-12-08T10:05:00Z").tokens.input_uncached == 31


def test_session_whose_only_calls_are_in_subagent_files_is_an_error(read):
    with pytest.raises(HarnessLogError, match=r"session\.jsonl"):
        read([USER], {"session/subagents/agent-a.jsonl": [call("a", "10:00:01", usage(1))]})


@pytest.mark.parametrize("bad", [None, b"{oops\n", b"[]\n", b"\xff\n"], ids=["no permission", "bad JSON", "not an object", "not UTF-8"])
def test_subagent_file_that_cannot_be_read_is_an_error_naming_it(read, tmp_path, bad):
    path = tmp_path / "session" / "subagents" / "agent-a.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(bad or b"")
    path.chmod(0o600 if bad else 0)
    with pytest.raises(HarnessLogError, match=r"agent-a\.jsonl"):
        read([call("1", "10:00:00", usage(1))])


def test_usage_number_in_a_subagent_file_that_is_not_a_count_is_an_error(read):
    with pytest.raises(HarnessLogError, match=r"agent-a\.jsonl"):
        read([call("1", "10:00:00", usage(1))], {"session/subagents/agent-a.jsonl": [call("a", "10:00:01", usage(-1))]})


def test_model_is_that_of_the_last_call_and_placeholders_are_not_calls(read):
    reading = read(
        [
            call("1", "10:00:00", usage(100)),
            call("2", "10:00:01", usage(200), model="claude-sonnet-5-6"),
            call("3", "10:00:02", usage(), model="<synthetic>"),
        ]
    )
    assert (reading.calls, reading.model, reading.filled_end) == (2, "claude-sonnet-5-6", 200)


def test_compactions_are_counted_and_reasoning_is_none_when_not_reported(read):
    compaction = {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-08T10:01:00Z"}
    reading = read([call("1", "10:00:00", usage(read=9000)), compaction, call("2", "10:02:00", usage(write=2000))])
    assert reading.compactions == 1
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (9000, 2000, 9000)
    assert reading.tokens.reasoning is None


@pytest.mark.parametrize("empty", [{}, {"cache_creation_input_tokens": None, "cache_read_input_tokens": None, "output_tokens": None}])
def test_missing_or_null_usage_number_counts_as_0(read, empty):
    tokens = read([call("1", "10:00:00", {"input_tokens": 7} | empty)]).tokens
    assert (tokens.input_uncached, tokens.cache_write, tokens.cache_read, tokens.output) == (7, 0, 0, 0)
    assert read([call("1", "10:00:00", {"input_tokens": None, "output_tokens": 3})]).tokens.input_uncached == 0


@pytest.mark.parametrize("bad", [-1, 1.5, "1", True])
@pytest.mark.parametrize("name", [*usage(), "thinking_tokens"])
def test_usage_number_that_is_not_a_count_is_an_error(read, name, bad):
    tokens = usage(1, 1, 1, 1) | ({"output_tokens_details": {name: bad}} if name == "thinking_tokens" else {name: bad})
    with pytest.raises(HarnessLogError, match=r"session\.jsonl"):
        read([call("1", "10:00:00", tokens)])


def test_reasoning_adds_up_the_calls_that_report_it(read):
    calls = [call("1", "10:00:00", usage(1, thinking=20)), call("2", "10:00:01", usage(1)), call("3", "10:00:02", usage(1, thinking=5))]
    assert read(calls).tokens.reasoning == 25


def test_call_without_a_model_does_not_change_the_model(read):
    unnamed = call("2", "10:00:01", usage(1))
    del unnamed["message"]["model"]
    assert read([call("1", "10:00:00", usage(1)), unnamed]).model == "claude-opus-5-5"
    assert read([unnamed]).model == ""


def test_records_without_a_time_count_only_without_since(read):
    records = [USER, call("untimed", None, usage(3)), call("1", "10:00:05", usage(5))]
    assert read(records).tokens.input_uncached == 8
    assert read(records, since="2026-12-08T10:00:00Z").tokens.input_uncached == 5


@pytest.mark.parametrize("since", ["2026-12-08T10:05:00Z", "2026-12-08T02:05:00-08:00"])
def test_since_keeps_records_at_or_after_it(read, since):
    records = [call("base", "10:04:59", usage(1000)), call("fork", "10:05:00", usage(30)), call("next", "10:05:09", usage(40))]
    reading = read(records, since=since)
    assert (reading.calls, reading.tokens.input_uncached, reading.filled_start) == (2, 70, 30)
    assert (reading.started_at, reading.wall_s) == ("2026-12-08T10:05:00Z", 9.0)


@pytest.mark.parametrize(
    "records, since",
    [
        ([USER], None),
        ([call("s", "10:00:00", usage(1), sidechain=True)], None),
        ([call("1", None, usage(1))], None),
        ([call("1", "10:00:00", usage(1)) | {"timestamp": "yesterday"}], None),
        ([call("1", "10:00:00", usage(1))], "2026-12-08T11:00:00Z"),
    ],
    ids=["no usage", "only subagents", "no times", "bad time", "nothing since"],
)
def test_unusable_log_is_an_error_naming_the_file(read, records, since):
    with pytest.raises(HarnessLogError, match=r"session\.jsonl"):
        read(records, since=since)


@pytest.mark.parametrize("separator", LINE_SEPARATORS, ids=ascii)
def test_unescaped_line_separator_in_a_text_does_not_end_the_line(tmp_path, separator):
    path = tmp_path / "session.jsonl"
    records = [call("1", "10:00:01", usage(1, output=3)), call("2", "10:00:02", usage(1, output=3))]
    lines = [json.dumps(record | {"text": f"before{separator}after"}, ensure_ascii=False) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    reading = read_claude_log(path)
    assert (reading.calls, reading.tokens.output) == (2, 6)


@pytest.mark.parametrize("bad", ["{oops", "[]"])
def test_line_that_is_not_an_object_is_located(tmp_path, bad):
    path = tmp_path / "session.jsonl"
    path.write_text(json.dumps(call("1", "10:00:00", usage(1))) + f"\n\n{bad}\n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match=r"session\.jsonl\D*3"):
        read_claude_log(path)


def test_missing_file_is_named(tmp_path):
    with pytest.raises(HarnessLogError, match=r"gone\.jsonl"):
        read_claude_log(tmp_path / "gone.jsonl")
