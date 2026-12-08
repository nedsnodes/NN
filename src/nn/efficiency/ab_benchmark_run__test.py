from __future__ import annotations

import json
from pathlib import Path

import pytest

from nn.efficiency.ab_benchmark_run import (
    ABPlanError,
    ABTask,
    ABVariant,
    ExecutionOutcome,
    compute_prereq_bundle,
    load_ab_plan,
    parse_ab_plan,
    resolve_context_window,
    run_ab_benchmark,
    run_ab_benchmark_cli,
)
from nn.efficiency.run_record__shared import read_run_records


def _write_agy_stream_log(path: Path, *, in_tok: int, cache_tok: int, out_tok: int, think_tok: int) -> Path:
    rows = [
        {"event": "init", "init": {"model": "gemini-4-neon-high"}},
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "DONE",
                "step_type": "agent_response",
                "usage": {
                    "input_tokens": in_tok,
                    "cache_read_tokens": cache_tok,
                    "output_tokens": out_tok,
                    "thinking_tokens": think_tok,
                },
            },
        },
        {
            "event": "result",
            "result": {
                "status": "SUCCESS",
                "duration_seconds": 4.2,
                "num_turns": 1,
                "usage": {
                    "input_tokens": in_tok,
                    "cache_read_tokens": cache_tok,
                    "output_tokens": out_tok,
                    "thinking_tokens": think_tok,
                },
            },
        },
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


def test_parse_ab_plan_loads_prompt_file_and_validates_fields(tmp_path: Path) -> None:
    prompt_file = tmp_path / "task1.md"
    prompt_file.write_text("Review this doc.", encoding="utf-8")
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "name": "cold-read-ab",
                "runs_per_cell": 2,
                "tasks": [{"task_id": "doc1", "prompt_file": "task1.md", "quality_measure": "exact_match", "expected_substring": "OK"}],
                "variants": [
                    {"name": "A:zero", "harness": "agy", "model": "gemini-4-neon-high"},
                    {"name": "B:minimal", "harness": "claude-code", "model": "sonnet", "warm_mode": "system_prompt"},
                ],
            }
        ),
        encoding="utf-8",
    )
    plan = load_ab_plan(plan_file)
    assert plan.name == "cold-read-ab"
    assert plan.runs_per_cell == 2
    assert plan.tasks[0].prompt == "Review this doc."
    assert len(plan.variants) == 2


def test_parse_ab_plan_rejects_bad_inputs() -> None:
    with pytest.raises(ABPlanError, match="runs_per_cell"):
        parse_ab_plan({"name": "x", "runs_per_cell": 0, "tasks": [], "variants": []})
    with pytest.raises(ABPlanError, match="harness"):
        parse_ab_plan(
            {
                "name": "x",
                "runs_per_cell": 1,
                "tasks": [{"task_id": "t1", "prompt": "hi", "quality_measure": "m"}],
                "variants": [{"name": "A", "harness": "unknown", "model": "m"}],
            }
        )
    with pytest.raises(ABPlanError, match="duplicate task_id"):
        parse_ab_plan(
            {
                "name": "x",
                "runs_per_cell": 1,
                "tasks": [
                    {"task_id": "t1", "prompt": "a", "quality_measure": "m"},
                    {"task_id": "t1", "prompt": "b", "quality_measure": "m"},
                ],
                "variants": [{"name": "A", "harness": "agy", "model": "gemini-4-neon-high"}],
            }
        )
    with pytest.raises(ABPlanError, match="only one of prompt or prompt_file"):
        parse_ab_plan(
            {
                "name": "x",
                "runs_per_cell": 1,
                "tasks": [{"task_id": "t1", "prompt": "a", "prompt_file": "f.md", "quality_measure": "m"}],
                "variants": [{"name": "A", "harness": "agy", "model": "gemini-4-neon-high"}],
            }
        )


def test_resolve_context_window_and_prereq_sha_invalidation(tmp_path: Path) -> None:
    assert resolve_context_window("gemini-4-neon-high", None) == 1_000_000
    assert resolve_context_window("gpt-6.2-sol", 475_000) == 475_000
    assert resolve_context_window("custom-model", None, {"custom-model": 128_000}) == 128_000
    with pytest.raises(ABPlanError, match="unknown context window"):
        resolve_context_window("mystery-model", None)

    f1 = tmp_path / "AGENTS.md"
    f1.write_text("Rule 1", encoding="utf-8")
    _, h1 = compute_prereq_bundle(("AGENTS.md",), base_dir=tmp_path)
    f1.write_text("Rule 2", encoding="utf-8")
    _, h2 = compute_prereq_bundle(("AGENTS.md",), base_dir=tmp_path)
    assert h1 != h2


def test_run_ab_benchmark_reads_harness_logs_tracks_inter_call_and_writes_jsonl(tmp_path: Path) -> None:
    prereq = tmp_path / "AGENTS.md"
    prereq.write_text("Always use worktrees.", encoding="utf-8")
    plan = parse_ab_plan(
        {
            "name": "demo-ab",
            "runs_per_cell": 2,
            "tasks": [
                {"task_id": "t1", "prompt": "Check doc 1", "quality_measure": "probe", "expected_substring": "PASS"},
                {"task_id": "t2", "prompt": "Check doc 2", "quality_measure": "probe", "expected_substring": "PASS"},
            ],
            "variants": [
                {"name": "A:zero", "harness": "agy", "model": "gemini-4-neon-high"},
                {"name": "B:warm", "harness": "agy", "model": "gemini-4-neon-high", "prereq_files": ["AGENTS.md"]},
            ],
        },
        base_dir=tmp_path,
    )

    ticks = iter([100.0, 105.0, 107.5, 112.0, 113.0, 118.0, 120.0, 125.0, 200.0, 204.0, 206.0, 210.0, 211.0, 215.0, 216.0, 220.0])

    def fake_exec(variant: ABVariant, task: ABTask, run_index: int, logs_dir: Path, prereq_sha: str | None) -> ExecutionOutcome:
        log = _write_agy_stream_log(
            logs_dir / f"{variant.name}_{task.task_id}_r{run_index}.jsonl",
            in_tok=10000 if variant.name == "A:zero" else 18000,
            cache_tok=0 if variant.name == "A:zero" else 10881,
            out_tok=250,
            think_tok=180,
        )
        return ExecutionOutcome(
            status="ok",
            started_at="2026-12-08T06:00:00Z",
            wall_s=4.2,
            log_path=log,
            response_text="PASS" if task.task_id == "t1" else "FAIL",
        )

    out_jsonl = tmp_path / "out" / "runs.jsonl"
    records = run_ab_benchmark(
        plan,
        output_jsonl=out_jsonl,
        logs_dir=tmp_path / "out" / "logs",
        executor=fake_exec,
        base_dir=tmp_path,
        clock=lambda: next(ticks),
    )
    assert len(records) == 8
    loaded = list(read_run_records(out_jsonl))
    assert len(loaded) == 8

    a_runs = [r for r in loaded if r.variant == "A:zero"]
    b_runs = [r for r in loaded if r.variant == "B:warm"]
    assert a_runs[0].prereq_sha256 is None
    assert a_runs[0].inter_call_elapsed_s is None
    assert a_runs[1].inter_call_elapsed_s == 2.5
    assert a_runs[0].quality.value == 1.0
    assert a_runs[1].quality.value == 0.0
    assert a_runs[0].tokens.reasoning == 180
    assert b_runs[0].prereq_sha256 is not None and len(b_runs[0].prereq_sha256) == 64
    assert b_runs[0].context.filled_end == 18000 + 10881


def test_run_ab_benchmark_handles_timeout_and_missing_log_honestly(tmp_path: Path) -> None:
    plan = parse_ab_plan(
        {
            "name": "failures",
            "runs_per_cell": 1,
            "tasks": [
                {"task_id": "t_timeout", "prompt": "slow", "quality_measure": "probe", "expected_substring": "PASS"},
                {"task_id": "t_nolog", "prompt": "nolog", "quality_measure": "probe", "expected_substring": "PASS"},
            ],
            "variants": [{"name": "A", "harness": "agy", "model": "gemini-4-neon-high"}],
        }
    )

    def fake_exec(variant: ABVariant, task: ABTask, run_index: int, logs_dir: Path, prereq_sha: str | None) -> ExecutionOutcome:
        if task.task_id == "t_timeout":
            return ExecutionOutcome(status="timed_out", started_at="2026-12-08T06:00:00Z", wall_s=180.0, error="agy timed out after 180.0s")
        return ExecutionOutcome(status="ok", started_at="2026-12-08T06:00:00Z", wall_s=1.0, log_path=None, response_text="PASS")

    out_jsonl = tmp_path / "runs.jsonl"
    records = run_ab_benchmark(plan, output_jsonl=out_jsonl, logs_dir=tmp_path / "logs", executor=fake_exec)
    assert records[0].status == "timed_out"
    assert records[0].quality.value is None
    assert "timed out" in (records[0].error or "")
    # An "ok" execution with no readable harness log must fail loudly as status="error"
    assert records[1].status == "error"
    assert records[1].quality.value is None
    assert "no readable harness log" in (records[1].error or "")
    assert len(list(read_run_records(out_jsonl))) == 2


def test_cli_exits_0_when_all_runs_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "name": "cli-test",
                "runs_per_cell": 1,
                "tasks": [{"task_id": "t1", "prompt": "hi", "quality_measure": "m"}],
                "variants": [{"name": "A", "harness": "agy", "model": "gemini-4-neon-high"}],
            }
        ),
        encoding="utf-8",
    )

    def fake_run(plan, *, output_jsonl, logs_dir, base_dir):
        log = _write_agy_stream_log(logs_dir / "r.jsonl", in_tok=100, cache_tok=0, out_tok=20, think_tok=5)
        return run_ab_benchmark(
            plan,
            output_jsonl=output_jsonl,
            logs_dir=logs_dir,
            base_dir=base_dir,
            executor=lambda v, t, r, ld, s: ExecutionOutcome(status="ok", started_at="2026-12-08T06:00:00Z", wall_s=1.0, log_path=log),
        )

    monkeypatch.setattr("nn.efficiency.ab_benchmark_run.run_ab_benchmark", fake_run)
    out = tmp_path / "out.jsonl"
    rc = run_ab_benchmark_cli(["--plan", str(plan_file), "--output", str(out)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok_runs"] == 1


def test_subprocess_executor_rejects_unchanged_fork_session_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from nn.efficiency.ab_benchmark_run import _SubprocessExecutor

    calls = iter([
        subprocess.CompletedProcess(["claude"], 0, json.dumps({"session_id": "base-123"}), ""),
        subprocess.CompletedProcess(["claude"], 0, json.dumps({"session_id": "base-123", "result": "ok", "usage": {}}), ""),
    ])
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: next(calls))
    ex = _SubprocessExecutor(base_dir=tmp_path)
    v = ABVariant(name="B:fork", harness="claude-code", model="sonnet", warm_mode="fork", prefix_text="STATIC", cwd=str(tmp_path))
    t = ABTask(task_id="t1", prompt="hi", quality_measure="m")
    outcome = ex(v, t, 1, tmp_path / "logs", "deadbeef")
    assert outcome.status == "error"
    assert "distinct child session ID" in (outcome.error or "")
