import json

import pytest

from nn.operations.efficiency.codex_log_read import read_codex_log
from nn.operations.efficiency.run_record__shared import HarnessLogError


def tokens(inp, cached, out, reasoning, write=0):
    return {"input_tokens": inp, "cached_input_tokens": cached, "cache_write_input_tokens": write, "output_tokens": out, "reasoning_output_tokens": reasoning}


def token_count(ts, last, total, window=475000):
    info = {"last_token_usage": last, "total_token_usage": total, "model_context_window": window}
    return {"type": "event_msg", "timestamp": ts, "payload": {"type": "token_count", "info": info}}


def write_log(tmp_path, records):
    path = tmp_path / "rollout.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def test_spent_tokens_are_the_change_in_session_totals_and_context_is_each_input(tmp_path):
    path = write_log(
        tmp_path,
        [
            {"type": "session_meta", "timestamp": "2026-12-08T10:00:00Z", "payload": {}},
            {"type": "turn_context", "timestamp": "2026-12-08T10:00:00Z", "payload": {"model": "gpt-6.2-sol"}},
            {"type": "token_usage_record", "timestamp": "2026-12-08T10:00:05Z", "payload": {"model": "gpt-6.2-sol"}},
            # A resumed session: the first total already holds 1,000,000 earlier input tokens.
            token_count("2026-12-08T10:00:05Z", tokens(30000, 20000, 400, 100), tokens(1030000, 1020000, 5400, 1100)),
            token_count("2026-12-08T10:00:05Z", tokens(30000, 20000, 400, 100), tokens(1030000, 1020000, 5400, 1100)),
            {"type": "compacted", "timestamp": "2026-12-08T10:00:20Z", "payload": {}},
            {"type": "token_usage_record", "timestamp": "2026-12-08T10:00:30Z", "payload": {"model": "gpt-6.2-sol"}},
            token_count("2026-12-08T10:00:30Z", tokens(12000, 11000, 600, 50), tokens(1042000, 1031000, 6000, 1150)),
        ],
    )
    reading = read_codex_log(path)
    assert reading.harness == "codex"
    assert reading.model == "gpt-6.2-sol"
    assert reading.calls == 2
    assert reading.tokens.input_uncached == 42000 - 31000
    assert reading.tokens.cache_read == 31000
    assert reading.tokens.output == 1000
    assert reading.tokens.reasoning == 150
    assert (reading.filled_start, reading.filled_end, reading.filled_peak) == (30000, 12000, 30000)
    assert reading.compactions == 1
    assert reading.window == 475000
    assert reading.wall_s == 30.0


def test_log_without_token_counts_is_an_error(tmp_path):
    path = write_log(tmp_path, [{"type": "session_meta", "timestamp": "2026-12-08T10:00:00Z", "payload": {}}])
    with pytest.raises(HarnessLogError, match="no token_count events"):
        read_codex_log(path)


def test_token_count_with_the_wrong_shape_is_an_error(tmp_path):
    bad = {"type": "event_msg", "timestamp": "2026-12-08T10:00:00Z", "payload": {"type": "token_count", "info": {"last_token_usage": 5}}}
    with pytest.raises(HarnessLogError, match="rollout\\.jsonl:1: token_count without"):
        read_codex_log(write_log(tmp_path, [bad]))


def test_log_without_timestamps_is_an_error(tmp_path):
    record = token_count(None, tokens(1, 0, 1, 0), tokens(1, 0, 1, 0))
    del record["timestamp"]
    with pytest.raises(HarnessLogError, match="no timestamps"):
        read_codex_log(write_log(tmp_path, [record]))


def test_since_skips_earlier_codex_records(tmp_path):
    records = [
        {"type": "turn_context", "timestamp": "2026-12-08T10:00:00Z", "payload": {"model": "gpt-6.2-sol"}},
        token_count("2026-12-08T10:00:05Z", tokens(1000, 0, 100, 20), tokens(1000, 0, 100, 20)),
        {"type": "turn_context", "timestamp": "2026-12-08T10:05:00Z", "payload": {"model": "gpt-6.2-sol"}},
        token_count("2026-12-08T10:05:10Z", tokens(1500, 800, 200, 40), tokens(2500, 800, 300, 60)),
    ]
    reading = read_codex_log(write_log(tmp_path, records), since="2026-12-08T10:04:00Z")
    assert reading.started_at == "2026-12-08T10:05:00Z"
    assert reading.calls == 1
    assert reading.filled_start == 1500
    assert reading.tokens.cache_read == 800
    assert reading.tokens.input_uncached == 700
