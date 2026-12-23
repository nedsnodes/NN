import json

import pytest

from nn.operations.efficiency.claude_log_read import read_claude_log
from nn.operations.efficiency.run_record__shared import HarnessLogError


def assistant(msg_id, request, usage, ts, sidechain=False, model="claude-opus-5-5"):
    return {
        "type": "assistant",
        "timestamp": ts,
        "requestId": request,
        "isSidechain": sidechain,
        "message": {"id": msg_id, "model": model, "usage": usage},
    }


def usage(uncached, write, read, output, thinking=None):
    data = {"input_tokens": uncached, "cache_creation_input_tokens": write, "cache_read_input_tokens": read, "output_tokens": output}
    if thinking is not None:
        data["output_tokens_details"] = {"thinking_tokens": thinking}
    return data


def write_log(tmp_path, records):
    path = tmp_path / "session.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def test_one_request_written_as_several_records_counts_once_using_its_last_usage(tmp_path):
    path = write_log(
        tmp_path,
        [
            {"type": "user", "timestamp": "2026-12-08T10:00:00Z"},
            assistant("m1", "r1", usage(10, 1000, 0, 5), "2026-12-08T10:00:01Z"),
            assistant("m1", "r1", usage(10, 1000, 0, 50, thinking=20), "2026-12-08T10:00:02Z"),
            assistant("m2", "r2", usage(2, 100, 1010, 30, thinking=5), "2026-12-08T10:00:10Z"),
        ],
    )
    reading = read_claude_log(path)
    assert reading.calls == 2
    assert reading.tokens.input_uncached == 12
    assert reading.tokens.cache_write == 1100
    assert reading.tokens.cache_read == 1010
    assert reading.tokens.output == 80
    assert reading.tokens.reasoning == 25
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (1010, 1112, 1112)
    assert reading.wall_s == 10.0
    assert reading.started_at == "2026-12-08T10:00:00Z"
    assert reading.window is None


def test_subagent_requests_count_as_spent_but_not_as_context(tmp_path):
    path = write_log(
        tmp_path,
        [
            assistant("m1", "r1", usage(0, 500, 0, 10), "2026-12-08T10:00:00Z"),
            assistant("s1", "rs", usage(0, 90000, 0, 10), "2026-12-08T10:00:05Z", sidechain=True),
            assistant("m2", "r2", usage(0, 0, 600, 10), "2026-12-08T10:00:09Z"),
        ],
    )
    reading = read_claude_log(path)
    assert reading.calls == 2
    assert reading.tokens.cache_write == 90500
    assert reading.filled_peak == 600


def test_compactions_are_counted_and_thinking_may_be_absent(tmp_path):
    path = write_log(
        tmp_path,
        [
            assistant("m1", "r1", usage(0, 0, 9000, 10), "2026-12-08T10:00:00Z"),
            {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-08T10:01:00Z"},
            assistant("m2", "r2", usage(0, 2000, 0, 10), "2026-12-08T10:02:00Z"),
        ],
    )
    reading = read_claude_log(path)
    assert reading.compactions == 1
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (9000, 2000, 9000)
    assert reading.tokens.reasoning is None


@pytest.mark.parametrize(
    "records, message",
    [
        ([{"type": "user", "timestamp": "2026-12-08T10:00:00Z"}], "no assistant records with usage"),
        ([assistant("s1", "rs", usage(0, 1, 0, 1), "2026-12-08T10:00:00Z", sidechain=True)], "only subagent requests"),
    ],
)
def test_log_without_main_session_usage_is_an_error(tmp_path, records, message):
    with pytest.raises(HarnessLogError, match=message):
        read_claude_log(write_log(tmp_path, records))


def test_bad_line_reports_its_line_number(tmp_path):
    path = tmp_path / "session.jsonl"
    path.write_text(json.dumps(assistant("m1", "r1", usage(0, 1, 0, 1), "2026-12-08T10:00:00Z")) + "\n{oops\n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match=r"session\.jsonl:2: not JSON"):
        read_claude_log(path)


def test_log_without_timestamps_is_an_error(tmp_path):
    record = assistant("m1", "r1", usage(0, 1, 0, 1), None)
    del record["timestamp"]
    with pytest.raises(HarnessLogError, match="no timestamps"):
        read_claude_log(write_log(tmp_path, [record]))


def test_since_skips_the_base_session_records_a_fork_copied(tmp_path):
    path = write_log(
        tmp_path,
        [
            assistant("base", "rb", usage(0, 13385, 0, 20), "2026-12-08T06:34:14Z"),
            assistant("fork", "rf", usage(0, 3334, 10498, 50), "2026-12-08T06:36:13Z"),
        ],
    )
    reading = read_claude_log(path, since="2026-12-08T06:36:00Z")
    assert reading.calls == 1
    assert reading.tokens.cache_write == 3334
    assert reading.filled_start == 13832
    assert reading.started_at == "2026-12-08T06:36:13Z"


def test_since_after_every_record_is_an_error(tmp_path):
    path = write_log(tmp_path, [assistant("m1", "r1", usage(0, 1, 0, 1), "2026-12-08T06:34:14Z")])
    with pytest.raises(HarnessLogError, match="no timestamps at or after"):
        read_claude_log(path, since="2026-12-08T07:00:00Z")
