from __future__ import annotations

import json
from pathlib import Path

import pytest

from nn.operations.efficiency.ab_benchmark_run import (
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
from nn.operations.efficiency.run_record__shared import (
    HarnessLogError,
    HarnessLogReading,
    RunTokens,
    read_run_records,
)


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
    with pytest.raises(ABPlanError, match="order"):
        parse_ab_plan(
            {
                "name": "x",
                "runs_per_cell": 1,
                "order": "random",
                "tasks": [{"task_id": "t1", "prompt": "a", "quality_measure": "m"}],
                "variants": [{"name": "A", "harness": "agy", "model": "gemini-4-neon-high"}],
            }
        )
    with pytest.raises(ABPlanError, match="seed"):
        parse_ab_plan(
            {
                "name": "x",
                "runs_per_cell": 1,
                "seed": True,
                "tasks": [{"task_id": "t1", "prompt": "a", "quality_measure": "m"}],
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
            "order": "grouped",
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

    monkeypatch.setattr("nn.operations.efficiency.ab_benchmark_run.run_ab_benchmark", fake_run)
    out = tmp_path / "out.jsonl"
    rc = run_ab_benchmark_cli(["--plan", str(plan_file), "--output", str(out)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok_runs"] == 1


def test_subprocess_executor_rejects_unchanged_fork_session_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from nn.operations.efficiency.ab_benchmark_run import _SubprocessExecutor

    calls = iter(
        [
            subprocess.CompletedProcess(["claude"], 0, json.dumps({"session_id": "base-123"}), ""),
            subprocess.CompletedProcess(["claude"], 0, json.dumps({"session_id": "base-123", "result": "ok", "usage": {}}), ""),
        ]
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: next(calls))
    ex = _SubprocessExecutor(base_dir=tmp_path)
    v = ABVariant(name="B:fork", harness="claude-code", model="sonnet", warm_mode="fork", prefix_text="STATIC", cwd=str(tmp_path))
    t = ABTask(task_id="t1", prompt="hi", quality_measure="m")
    outcome = ex(v, t, 1, tmp_path / "logs", "deadbeef")
    assert outcome.status == "error"
    assert "distinct child session ID" in (outcome.error or "")


def test_run_ab_benchmark_interleaves_variants_deterministically_by_seed(tmp_path: Path) -> None:
    def run_with_seed(seed: int) -> list[tuple[int, str, str]]:
        plan = parse_ab_plan(
            {
                "name": f"interleaved-{seed}",
                "runs_per_cell": 3,
                "seed": seed,
                "tasks": [
                    {"task_id": "t1", "prompt": "a", "quality_measure": "m"},
                    {"task_id": "t2", "prompt": "b", "quality_measure": "m"},
                    {"task_id": "t3", "prompt": "c", "quality_measure": "m"},
                ],
                "variants": [
                    {"name": "A", "harness": "agy", "model": "gemini-4-neon-high"},
                    {"name": "B", "harness": "agy", "model": "gemini-4-neon-high"},
                ],
            }
        )
        seen: list[tuple[int, str, str]] = []

        def fake_exec(v: ABVariant, t: ABTask, r: int, ld: Path, s: str | None) -> ExecutionOutcome:
            seen.append((r, t.task_id, v.name))
            log = _write_agy_stream_log(ld / f"{v.name}_{t.task_id}_r{r}.jsonl", in_tok=100, cache_tok=0, out_tok=10, think_tok=0)
            return ExecutionOutcome(status="ok", started_at="2026-12-08T06:00:00Z", wall_s=1.0, log_path=log)

        run_ab_benchmark(plan, output_jsonl=tmp_path / f"s{seed}.jsonl", logs_dir=tmp_path / f"l{seed}", executor=fake_exec)
        return seen

    order_seed0_a = run_with_seed(0)
    order_seed0_b = run_with_seed(0)
    order_seed7 = run_with_seed(7)

    assert order_seed0_a == order_seed0_b
    assert order_seed0_a != order_seed7
    # Every adjacent pair belongs to the same (run_index, task_id) cell with both variants A and B
    for idx in range(0, len(order_seed0_a), 2):
        cell = order_seed0_a[idx : idx + 2]
        assert cell[0][:2] == cell[1][:2]
        assert {cell[0][2], cell[1][2]} == {"A", "B"}


def test_read_error_does_not_fall_back_and_timeout_status_is_preserved(tmp_path: Path) -> None:
    corrupt_log = tmp_path / "corrupt.jsonl"
    corrupt_log.write_text("{not json\n", encoding="utf-8")
    fallback = HarnessLogReading(
        harness="claude-code",
        model="sonnet",
        started_at="2026-12-08T06:00:00Z",
        wall_s=1.0,
        calls=1,
        tokens=RunTokens(input_uncached=10, cache_write=0, cache_read=0, output=5),
        filled_start=10,
        filled_end=10,
        filled_peak=10,
        compactions=0,
        window=None,
        source_log="claude-cli-json",
    )
    plan = parse_ab_plan(
        {
            "name": "fallback-rules",
            "runs_per_cell": 1,
            "order": "grouped",
            "tasks": [
                {"task_id": "t_corrupt", "prompt": "a", "quality_measure": "m"},
                {"task_id": "t_no_persist", "prompt": "b", "quality_measure": "m"},
                {"task_id": "t_timeout_partial", "prompt": "c", "quality_measure": "m"},
            ],
            "variants": [{"name": "A", "harness": "claude-code", "model": "sonnet"}],
        }
    )

    def fake_exec(v: ABVariant, t: ABTask, r: int, ld: Path, s: str | None) -> ExecutionOutcome:
        if t.task_id == "t_corrupt":
            return ExecutionOutcome(status="ok", started_at="2026-12-08T06:00:00Z", wall_s=1.0, log_path=corrupt_log, fallback_reading=fallback)
        if t.task_id == "t_no_persist":
            return ExecutionOutcome(status="ok", started_at="2026-12-08T06:00:00Z", wall_s=1.0, log_path=None, fallback_reading=fallback)
        return ExecutionOutcome(
            status="timed_out",
            started_at="2026-12-08T06:00:00Z",
            wall_s=180.0,
            log_path=corrupt_log,
            error="claude timed out after 180.0s",
        )

    def failing_reader(path: Path, since: str | None = None) -> HarnessLogReading:
        raise HarnessLogError(f"corrupt log at {path.name}")

    records = run_ab_benchmark(
        plan,
        output_jsonl=tmp_path / "out.jsonl",
        logs_dir=tmp_path / "logs",
        executor=fake_exec,
        log_readers={"claude-code": failing_reader},
    )
    by_task = {r.task_id: r for r in records}
    # Corrupt on-disk log must fail loudly rather than silently substituting fallback_reading
    assert by_task["t_corrupt"].status == "error"
    assert "corrupt log at corrupt.jsonl" in (by_task["t_corrupt"].error or "")
    assert by_task["t_corrupt"].source_log == str(corrupt_log)
    # Missing log_path (e.g. --no-session-persistence) is allowed to use fallback_reading
    assert by_task["t_no_persist"].status == "ok"
    assert by_task["t_no_persist"].source_log == "claude-cli-json"
    # Timeout with a partial/unparseable log stays timed_out (not downgraded to generic error)
    assert by_task["t_timeout_partial"].status == "timed_out"
    assert "timed out" in (by_task["t_timeout_partial"].error or "")
    assert "corrupt log" in (by_task["t_timeout_partial"].error or "")


def test_claude_fork_forwards_since_to_reader_and_captures_post_prime_timestamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import time

    from nn.operations.efficiency.ab_benchmark_run import _SubprocessExecutor

    child_log = tmp_path / "child-456.jsonl"
    child_log.write_text("{}\n", encoding="utf-8")

    # 1. Verify _build_run_record / run_ab_benchmark forwards since=outcome.started_at ONLY for claude-code forks
    seen_since: list[str | None] = []

    def fake_reader(path: Path, *, since: str | None = None) -> HarnessLogReading:
        seen_since.append(since)
        return HarnessLogReading(
            harness="claude-code",
            model="sonnet",
            started_at=since or "2026-12-08T06:00:00Z",
            wall_s=1.0,
            calls=1,
            tokens=RunTokens(input_uncached=50, cache_write=0, cache_read=1000, output=10),
            filled_start=1050,
            filled_end=1050,
            filled_peak=1050,
            compactions=0,
            window=None,
            source_log=str(path),
        )

    plan = parse_ab_plan(
        {
            "name": "fork-since",
            "runs_per_cell": 1,
            "order": "grouped",
            "tasks": [
                {"task_id": "t_stateless", "prompt": "a", "quality_measure": "m"},
                {"task_id": "t_fork", "prompt": "b", "quality_measure": "m"},
            ],
            "variants": [{"name": "A", "harness": "claude-code", "model": "sonnet"}],
        }
    )

    def fake_exec(v: ABVariant, t: ABTask, r: int, ld: Path, s: str | None) -> ExecutionOutcome:
        return ExecutionOutcome(
            status="ok",
            started_at="2026-12-08T06:36:10Z",
            wall_s=1.0,
            log_path=child_log,
            parent_session_id="base-123" if t.task_id == "t_fork" else None,
        )

    run_ab_benchmark(
        plan,
        output_jsonl=tmp_path / "fork.jsonl",
        logs_dir=tmp_path / "logs",
        executor=fake_exec,
        log_readers={"claude-code": fake_reader},
    )
    assert seen_since == [None, "2026-12-08T06:36:10Z"]

    # 2. Verify _SubprocessExecutor captures fork started_at strictly after _prime_claude_base finishes
    prime_finished_at: list[str] = []

    def fake_subprocess_run(cmd, **kwargs):
        if "--fork-session" not in cmd:
            time.sleep(0.01)
            from datetime import UTC, datetime

            prime_finished_at.append(datetime.now(UTC).isoformat().replace("+00:00", "Z"))
            time.sleep(0.01)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"session_id": "base-123"}), "")
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"session_id": "child-456", "result": "ok", "usage": {}}), "")

    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)
    monkeypatch.setattr("nn.operations.efficiency.ab_benchmark_run._find_claude_session_log", lambda sid: child_log)
    ex = _SubprocessExecutor(base_dir=tmp_path)
    v = ABVariant(name="B:fork", harness="claude-code", model="sonnet", warm_mode="fork", prefix_text="STATIC", cwd=str(tmp_path))
    outcome = ex(v, ABTask(task_id="t1", prompt="hi", quality_measure="m"), 1, tmp_path / "logs", "deadbeef")
    assert outcome.status == "ok"
    assert outcome.parent_session_id == "base-123"
    assert outcome.started_at > prime_finished_at[0]


def test_codex_fork_verifies_rollout_forked_from_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from nn.operations.efficiency.ab_benchmark_run import _SubprocessExecutor

    rollout = tmp_path / "rollout-child.jsonl"
    rollout.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "child-tid", "forked_from_id": "wrong-parent"}}) + "\n",
        encoding="utf-8",
    )
    calls = iter(
        [
            subprocess.CompletedProcess(["codex"], 0, json.dumps({"type": "thread.started", "thread_id": "base-tid"}) + "\n", ""),
            subprocess.CompletedProcess(["codex"], 0, json.dumps({"type": "thread.started", "thread_id": "child-tid"}) + "\n", ""),
        ]
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: next(calls))
    monkeypatch.setattr("nn.operations.efficiency.ab_benchmark_run._find_codex_rollout_log", lambda tid: rollout)
    ex = _SubprocessExecutor(base_dir=tmp_path)
    v = ABVariant(name="C:fork", harness="codex", model="gpt-6.2-sol", warm_mode="fork", prefix_text="STATIC", cwd=str(tmp_path))
    t = ABTask(task_id="t1", prompt="hi", quality_measure="m")
    bad = ex(v, t, 1, tmp_path / "logs", "deadbeef")
    assert bad.status == "error"
    assert "forked_from_id" in (bad.error or "")

    # Now fix forked_from_id to match base-tid and verify second call succeeds
    rollout.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "child-tid", "forked_from_id": "base-tid"}}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(["codex"], 0, json.dumps({"type": "thread.started", "thread_id": "child-tid-2"}) + "\n", ""),
    )
    good = ex(v, t, 2, tmp_path / "logs", "deadbeef")
    assert good.status == "ok"
    assert good.parent_session_id == "base-tid"


def test_parse_ab_plan_validates_tool_mode_and_forbids_mcp_wildcards() -> None:
    with pytest.raises(ABPlanError, match="allowed_mcp_tools must be non-empty"):
        parse_ab_plan(
            {
                "name": "x",
                "runs_per_cell": 1,
                "tasks": [{"task_id": "t1", "prompt": "a", "quality_measure": "m"}],
                "variants": [{"name": "A", "harness": "claude-code", "model": "sonnet", "tool_mode": "read_only_mcp"}],
            }
        )
    with pytest.raises(ABPlanError, match="no wildcards"):
        parse_ab_plan(
            {
                "name": "x",
                "runs_per_cell": 1,
                "tasks": [{"task_id": "t1", "prompt": "a", "quality_measure": "m"}],
                "variants": [
                    {
                        "name": "A",
                        "harness": "agy",
                        "model": "gemini-4-neon-high",
                        "tool_mode": "read_only_mcp",
                        "allowed_mcp_tools": ["nn-gdocs/*"],
                    }
                ],
            }
        )


def test_claude_keeps_session_persistence_and_refuses_multiturn_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from nn.operations.efficiency.ab_benchmark_run import _SubprocessExecutor

    seen_cmds: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        payload = {
            "session_id": "missing-log-sid",
            "num_turns": 10,
            "result": '{"ok": true}',
            "usage": {"input_tokens": 10, "cache_creation_input_tokens": 46387, "cache_read_input_tokens": 155082, "output_tokens": 500},
            "total_cost_usd": 0.824,
        }
        return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("nn.operations.efficiency.ab_benchmark_run._find_claude_session_log", lambda sid: None)
    ex = _SubprocessExecutor(base_dir=tmp_path)

    # 1. tool_mode="none" uses --strict-mcp-config, keeps session persistence, and refuses multi-turn fallback
    v_none = ABVariant(name="A", harness="claude-code", model="sonnet", warm_mode="system_prompt", prefix_text="AGENTS", cwd=str(tmp_path), tool_mode="none")
    out = ex(v_none, ABTask(task_id="t1", prompt="hi", quality_measure="m"), 1, tmp_path / "logs", "sha")
    assert "--no-session-persistence" not in seen_cmds[0]
    assert "--strict-mcp-config" in seen_cmds[0]
    assert out.fallback_reading is None  # Must NOT fabricate filled_end=201479 from 10-turn sum

    # 2. tool_mode="read_only_mcp" passes explicit read-only --allowedTools and --permission-mode dontAsk
    v_mcp = ABVariant(
        name="B",
        harness="claude-code",
        model="sonnet",
        warm_mode="system_prompt",
        prefix_text="AGENTS",
        cwd=str(tmp_path),
        tool_mode="read_only_mcp",
        allowed_mcp_tools=("nn-gdocs/gdocs_read", "nn-gdocs/gdocs_list_folder"),
    )
    ex(v_mcp, ABTask(task_id="t1", prompt="hi", quality_measure="m"), 1, tmp_path / "logs", "sha")
    assert "--strict-mcp-config" not in seen_cmds[1]
    assert "mcp__nn-gdocs__gdocs_read" in seen_cmds[1]
    assert "mcp__nn-gdocs__gdocs_list_folder" in seen_cmds[1]
    assert "--permission-mode" in seen_cmds[1] and "dontAsk" in seen_cmds[1]


def test_agy_denied_actions_with_empty_response_returns_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import os
    import select
    import subprocess

    from nn.operations.efficiency.ab_benchmark_run import _run_agy_subprocess

    real_payload = (
        "\n".join(
            [
                json.dumps({"event": "init", "init": {"model": "gemini-4-neon-high"}}),
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "conversation_id": "6e22ff4a-ff05-4ed3-89c3-054103dc0fb4",
                            "status": "SUCCESS",
                            "response": "",
                            "duration_seconds": 12.62,
                            "num_turns": 1,
                            "usage": {"input_tokens": 16579, "cache_read_tokens": 12913, "output_tokens": 723, "thinking_tokens": 509},
                            "denied_actions": [{"action": "mcp", "display_name": "McpTool"}],
                        },
                    }
                ),
            ]
        )
        + "\n"
    )

    class FakeProc:
        pid = 99999

        def __init__(self) -> None:
            self.stdin = io.StringIO()
            self.stdout = io.StringIO(real_payload)
            self.stderr = io.StringIO("")

        def poll(self) -> int:
            return 0

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def kill(self) -> None:
            pass

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakeProc())
    monkeypatch.setattr(select, "select", lambda r, w, x, t: ([r[0]], [], []))
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: None)

    v = ABVariant(name="agy-A", harness="agy", model="gemini-4-neon-high", tool_mode="none")
    outcome = _run_agy_subprocess(v, "prompt", tmp_path, tmp_path / "agy.stream.jsonl", "2026-12-08T07:00:00Z")
    assert outcome.status == "error"
    assert "denied_actions" in (outcome.error or "")
    assert "mcp (McpTool)" in (outcome.error or "")
