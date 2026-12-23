from __future__ import annotations

import json
from pathlib import Path

import pytest

from nn.operations.efficiency.agy_log_read import read_agy_log
from nn.operations.efficiency.run_record__shared import HarnessLogError, RunTokens


def _write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


def test_read_transcript_jsonl_sums_tokens_computes_context_and_counts_compactions(tmp_path: Path) -> None:
    log = _write_jsonl(
        tmp_path / "transcript.jsonl",
        [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-08T01:00:00Z"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:00:05Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 14966,
                "cache_read_tokens": 0,
                "output_tokens": 317,
            },
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:00:25Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 4344,
                "cache_read_tokens": 18286,
                "output_tokens": 115,
            },
            {"step_index": 3, "type": "CHECKPOINT", "created_at": "2026-12-08T01:00:30Z"},
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:00:40Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 5000,
                "cache_read_tokens": 12000,
                "output_tokens": 200,
            },
        ],
    )
    reading = read_agy_log(log)
    assert reading.harness == "agy"
    assert reading.model == "gemini-4-neon-high"
    assert reading.started_at == "2026-12-08T01:00:00Z"
    assert reading.wall_s == 40.0
    assert reading.calls == 3
    assert reading.tokens == RunTokens(
        input_uncached=14966 + 4344 + 5000,
        cache_write=0,
        cache_read=18286 + 12000,
        output=317 + 115 + 200,
        reasoning=None,
    )
    # Critical invariant: filled = input_tokens + cache_read_tokens
    assert reading.filled_start == 14966
    assert reading.filled_peak == 4344 + 18286  # 22630 before compaction
    assert reading.filled_end == 5000 + 12000  # 17000 after compaction
    assert reading.compactions == 1
    assert reading.window is None
    assert reading.source_log == str(log)


def test_read_stream_json_multi_step_captures_thinking_tokens_and_peak_context(tmp_path: Path) -> None:
    log = _write_jsonl(
        tmp_path / "run.stream.jsonl",
        [
            {"event": "init", "conversation_id": "abc", "init": {"model": "gemini-4-neon-high"}},
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 1,
                    "state": "DONE",
                    "step_type": "agent_response",
                    "usage": {
                        "input_tokens": 12000,
                        "cache_read_tokens": 10881,
                        "output_tokens": 400,
                        "thinking_tokens": 350,
                    },
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 2,
                    "state": "DONE",
                    "step_type": "agent_response",
                    "usage": {
                        "input_tokens": 2500,
                        "cache_read_tokens": 23000,
                        "output_tokens": 300,
                        "thinking_tokens": 220,
                    },
                },
            },
            {
                "event": "result",
                "result": {
                    "status": "SUCCESS",
                    "response": "done",
                    "duration_seconds": 14.2567,
                    "num_turns": 2,
                    "usage": {
                        "input_tokens": 14500,
                        "cache_read_tokens": 33881,
                        "output_tokens": 700,
                        "thinking_tokens": 570,
                    },
                },
            },
        ],
    )
    reading = read_agy_log(log, started_at="2026-12-08T06:00:00Z")
    assert reading.harness == "agy"
    assert reading.model == "gemini-4-neon-high"
    assert reading.started_at == "2026-12-08T06:00:00Z"
    assert reading.wall_s == 14.257
    assert reading.calls == 2
    assert reading.tokens == RunTokens(
        input_uncached=14500,
        cache_write=0,
        cache_read=33881,
        output=700,
        reasoning=570,
    )
    assert reading.filled_start == 22881
    assert reading.filled_end == 25500
    assert reading.filled_peak == 25500
    assert reading.compactions == 0
    assert reading.window is None


def test_read_stream_json_result_only_fallback_works(tmp_path: Path) -> None:
    log = _write_jsonl(
        tmp_path / "result_only.jsonl",
        [
            {"event": "init", "init": {"model": "gemini-4-carbon-high"}},
            {
                "event": "result",
                "result": {
                    "status": "SUCCESS",
                    "duration_seconds": 5.5,
                    "num_turns": 1,
                    "usage": {"input_tokens": 8000, "cache_read_tokens": 10881, "output_tokens": 120},
                },
            },
        ],
    )
    reading = read_agy_log(log)
    assert reading.calls == 1
    assert reading.filled_start == 18881
    assert reading.filled_end == 18881
    assert reading.tokens.reasoning is None


def test_error_paths_raise_loud_harness_log_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing.jsonl"
    with pytest.raises(HarnessLogError, match="could not read"):
        read_agy_log(missing)

    empty = tmp_path / "empty.jsonl"
    empty.write_text("\n  \n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match="empty"):
        read_agy_log(empty)

    bad_json = tmp_path / "bad.jsonl"
    bad_json.write_text("{not json\n", encoding="utf-8")
    with pytest.raises(HarnessLogError, match=":1: invalid JSON"):
        read_agy_log(bad_json)

    no_usage = _write_jsonl(tmp_path / "no_usage.jsonl", [{"type": "USER_INPUT", "created_at": "2026-12-08T01:00:00Z"}])
    with pytest.raises(HarnessLogError, match="no PLANNER_RESPONSE"):
        read_agy_log(no_usage)

    stream_err = _write_jsonl(
        tmp_path / "err.jsonl",
        [
            {"event": "init", "init": {"model": "gemini-4-neon-high"}},
            {"event": "result", "result": {"status": "ERROR", "error": "invalid model selection"}},
        ],
    )
    with pytest.raises(HarnessLogError, match="invalid model selection"):
        read_agy_log(stream_err)

    no_result = _write_jsonl(tmp_path / "no_res.jsonl", [{"event": "init", "init": {"model": "gemini-4-neon-high"}}])
    with pytest.raises(HarnessLogError, match="no result event"):
        read_agy_log(no_result)

    neg = _write_jsonl(
        tmp_path / "neg.jsonl",
        [
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:00:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": -5,
                "cache_read_tokens": 0,
                "output_tokens": 10,
            }
        ],
    )
    with pytest.raises(HarnessLogError, match=":1: input_tokens"):
        read_agy_log(neg)

    mixed = _write_jsonl(tmp_path / "mixed.jsonl", [{"type": "USER_INPUT"}, {"event": "init"}])
    with pytest.raises(HarnessLogError, match="mixed"):
        read_agy_log(mixed)

    backward = _write_jsonl(
        tmp_path / "backward.jsonl",
        [
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:05:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 100,
                "cache_read_tokens": 0,
                "output_tokens": 10,
            },
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:01:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 100,
                "cache_read_tokens": 0,
                "output_tokens": 10,
            },
        ],
    )
    with pytest.raises(HarnessLogError, match="backward"):
        read_agy_log(backward)


def test_read_agy_transcript_filters_records_before_since(tmp_path: Path) -> None:
    log = _write_jsonl(
        tmp_path / "transcript.jsonl",
        [
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:00:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 5000,
                "cache_read_tokens": 0,
                "output_tokens": 50,
            },
            {
                "type": "CHECKPOINT",
                "created_at": "2026-12-08T01:01:00Z",
            },
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-08T01:05:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 1200,
                "cache_read_tokens": 8000,
                "output_tokens": 90,
            },
        ],
    )
    reading = read_agy_log(log, since="2026-12-08T01:02:00Z")
    assert reading.calls == 1
    assert reading.compactions == 0
    assert reading.tokens.input_uncached == 1200
    assert reading.tokens.cache_read == 8000
    assert reading.filled_start == 9200
    assert reading.started_at == "2026-12-08T01:05:00Z"
