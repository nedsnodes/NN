"""Run an A/B efficiency benchmark plan and write validated RunRecords to JSONL.

Implements the A/B runner defined in NN Token and Context Efficiency HLD, section 4:
  - Loads a declarative JSON A/B plan (tasks, variants, runs_per_cell).
  - Executes each (variant, run_index, task) cell in a fresh invocation (or a
    warm-started prefix/fork boundary keyed by prereq_sha256 with strict
    fork-parent-ID assertion and inter_call_elapsed_s logging).
  - Reads tokens and context from the harness's own log reader (claude_log_read,
    codex_log_read, or agy_log_read) — never from the agent's self-report.
  - Validates every RunRecord through parse_run_record and appends it to the
    output JSONL immediately so partial runs survive crashes or timeouts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Protocol

from nn.operations.efficiency.agy_log_read import read_agy_log
from nn.operations.efficiency.claude_log_read import read_claude_log
from nn.operations.efficiency.codex_log_read import read_codex_log
from nn.operations.efficiency.run_record__common import (
    RUN_HARNESSES,
    HarnessLogError,
    HarnessLogReading,
    RunContext,
    RunQuality,
    RunRecord,
    RunTokens,
    is_number_from_0,
    log_count,
    parse_run_record,
    read_log_lines,
    write_run_records,
)

WARM_MODES = ("stateless", "system_prompt", "fork")
RUN_ORDERS = ("interleaved", "grouped")
TOOL_MODES = ("none", "read_only_mcp")

# Context window sizes used only when a harness log omits window size (checked 2026-12-08):
# - claude-sonnet-5-5 (1,000,000): verified from `claude -p --output-format json` modelUsage.contextWindow.
# - gpt-6.2-sol (475,000): verified from Codex rollout `model_context_window` (Codex normally emits this directly).
# - claude-haiku-5-5 / haiku / claude-fable-5-2 / fable (1,000,000): Anthropic's model pages, 2026-12-22.
# - claude-opus-5-6 / claude-opus-5-5 / claude-sonnet-5-6 / opus / sonnet (1,000,000), gemini-4-* (1,000,000), gpt-6.2-astra (475,000):
#   documented defaults (unverified from log output because those logs omit window size); override via
#   window_overrides if a provider changes a window.
MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    "claude-opus-5-6": 1_000_000,
    "claude-opus-5-5": 1_000_000,
    "claude-sonnet-5-6": 1_000_000,
    "claude-sonnet-5-5": 1_000_000,
    "claude-haiku-5-5": 1_000_000,
    "claude-fable-5-2": 1_000_000,
    "haiku": 1_000_000,
    "fable": 1_000_000,
    "opus": 1_000_000,
    "sonnet": 1_000_000,
    "gemini-4-neon": 1_000_000,
    "gemini-4-carbon": 1_000_000,
    "gemini-4-hydrogen": 1_000_000,
    "gpt-6.2-sol": 475_000,
    "gpt-6.2-astra": 475_000,
}

# agy silently drops what is past about 192,000 bytes (UTF-8) of one message (measured 2026-12-24).
AGY_PROMPT_MAX_BYTES = 190_000


class ABPlanError(ValueError):
    """An A/B benchmark plan is malformed, or a required model window is unknown."""


_MAX_TIMEOUT_S = 1_000_000  # about 11 days; subprocess raises OverflowError on a wait above about 25 days


@dataclass(frozen=True)
class ABTask:
    task_id: str
    prompt: str
    quality_measure: str
    expected_substring: str | None = None


@dataclass(frozen=True)
class ABVariant:
    name: str
    harness: str
    model: str
    effort: str = ""
    warm_mode: str = "stateless"
    prefix_text: str = ""
    prereq_files: tuple[str, ...] = ()
    cwd: str | None = None
    timeout_s: float = 180.0
    tool_mode: str = "none"
    allowed_mcp_tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class ABPlan:
    name: str
    runs_per_cell: int
    tasks: tuple[ABTask, ...]
    variants: tuple[ABVariant, ...]
    seed: int = 0
    order: str = "interleaved"  # "interleaved" shuffles variants per (run_index, task); "grouped" runs per variant


@dataclass(frozen=True)
class ExecutionOutcome:
    """Raw outcome from invoking a harness once on one (variant, task) cell."""

    status: str  # "ok", "timed_out", or "error"
    started_at: str
    wall_s: float
    log_path: Path | None = None
    response_text: str = ""
    error: str | None = None
    cost_usd: float | None = None
    session_id: str | None = None
    parent_session_id: str | None = None
    fallback_reading: HarnessLogReading | None = None


class LogReader(Protocol):
    def __call__(self, path: Path, since: str | None = None) -> HarnessLogReading: ...


VariantExecutor = Callable[[ABVariant, ABTask, int, Path, str | None], ExecutionOutcome]
QualityScorer = Callable[[ABTask, str], RunQuality]


DEFAULT_LOG_READERS: dict[str, LogReader] = {
    "claude-code": read_claude_log,
    "codex": read_codex_log,
    "agy": read_agy_log,
}


def resolve_context_window(
    model: str,
    log_window: int | None,
    overrides: Mapping[str, int] | None = None,
) -> int:
    """Return the positive context window for `model`, preferring the log's own value."""
    if log_window is not None and log_window > 0:
        return log_window
    if overrides and model in overrides:
        val = overrides[model]
        if val <= 0:
            raise ABPlanError(f"window override for {model!r} must be positive, got {val}")
        return val
    if model in MODEL_CONTEXT_WINDOWS:
        return MODEL_CONTEXT_WINDOWS[model]
    for prefix, window in MODEL_CONTEXT_WINDOWS.items():
        if model.startswith(prefix):
            return window
    raise ABPlanError(f"unknown context window for model {model!r}; add it to MODEL_CONTEXT_WINDOWS or window_overrides")


def compute_prereq_bundle(prereq_files: tuple[str, ...], *, base_dir: Path | None = None) -> tuple[str, str]:
    """Read prerequisite files in deterministic order and return (canonical_text, sha256)."""
    if not prereq_files:
        return "", ""
    parts: list[str] = []
    for raw_path in prereq_files:
        p = Path(raw_path)
        if not p.is_absolute() and base_dir is not None:
            p = base_dir / p
        try:
            content = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ABPlanError(f"could not read prerequisite file {p}: {exc}") from exc
        parts.append(f"===== PREREQUISITE: {p.name} =====\n{content}")
    body = "\n\n".join(parts)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    prefix = f"PREREQ_SHA256={digest}\n\n{body}\n\n===== END PREREQUISITES ({digest}) =====\n"
    return prefix, digest


def parse_ab_plan(data: dict, *, base_dir: Path | None = None) -> ABPlan:
    """Validate and build an ABPlan from a decoded JSON object."""
    if not isinstance(data, dict):
        raise ABPlanError(f"plan must be a JSON object, got {type(data).__name__}")
    name = _req_str(data, "name")
    runs_per_cell = data.get("runs_per_cell", 1)
    if isinstance(runs_per_cell, bool) or not isinstance(runs_per_cell, int) or runs_per_cell <= 0:
        raise ABPlanError(f"runs_per_cell must be a positive int, got {runs_per_cell!r}")
    seed = data.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ABPlanError(f"seed must be an int, got {seed!r}")
    order = data.get("order", "interleaved")
    if order not in RUN_ORDERS:
        raise ABPlanError(f"order must be one of {', '.join(RUN_ORDERS)}, got {order!r}")

    raw_tasks = data.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ABPlanError("tasks must be a non-empty list")
    tasks: list[ABTask] = []
    seen_task_ids: set[str] = set()
    for i, item in enumerate(raw_tasks):
        if not isinstance(item, dict):
            raise ABPlanError(f"tasks[{i}] must be an object")
        tid = _req_str(item, "task_id", f"tasks[{i}].")
        if tid in seen_task_ids:
            raise ABPlanError(f"duplicate task_id {tid!r}")
        seen_task_ids.add(tid)
        prompt = item.get("prompt")
        prompt_file = item.get("prompt_file")
        if prompt is None and prompt_file is None:
            raise ABPlanError(f"tasks[{i}] must set prompt or prompt_file")
        if prompt is not None and prompt_file is not None:
            raise ABPlanError(f"tasks[{i}] must set only one of prompt or prompt_file")
        if prompt_file is not None:
            if not isinstance(prompt_file, str) or not prompt_file.strip():
                raise ABPlanError(f"tasks[{i}].prompt_file must be a non-empty string")
            p = Path(prompt_file)
            if not p.is_absolute() and base_dir is not None:
                p = base_dir / p
            try:
                prompt = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise ABPlanError(f"tasks[{i}].prompt_file {p}: {exc}") from exc
            if not prompt.strip():
                raise ABPlanError(f"tasks[{i}].prompt_file {p} is blank")
        elif not isinstance(prompt, str) or not prompt.strip():
            raise ABPlanError(f"tasks[{i}].prompt must be a non-empty string")
        measure = _req_str(item, "quality_measure", f"tasks[{i}].")
        expected = item.get("expected_substring")
        if expected is not None and not isinstance(expected, str):
            raise ABPlanError(f"tasks[{i}].expected_substring must be str or null")
        tasks.append(ABTask(task_id=tid, prompt=prompt, quality_measure=measure, expected_substring=expected))

    raw_variants = data.get("variants")
    if not isinstance(raw_variants, list) or not raw_variants:
        raise ABPlanError("variants must be a non-empty list")
    variants: list[ABVariant] = []
    seen_variants: set[str] = set()
    for i, item in enumerate(raw_variants):
        if not isinstance(item, dict):
            raise ABPlanError(f"variants[{i}] must be an object")
        vname = _req_str(item, "name", f"variants[{i}].")
        if vname in seen_variants:
            raise ABPlanError(f"duplicate variant name {vname!r}")
        seen_variants.add(vname)
        harness = _req_str(item, "harness", f"variants[{i}].")
        if harness not in RUN_HARNESSES:
            raise ABPlanError(f"variants[{i}].harness must be one of {', '.join(RUN_HARNESSES)}, got {harness!r}")
        model = _req_str(item, "model", f"variants[{i}].")
        effort = item.get("effort", "")
        if not isinstance(effort, str):
            raise ABPlanError(f"variants[{i}].effort must be str")
        warm_mode = item.get("warm_mode", "stateless")
        if warm_mode not in WARM_MODES:
            raise ABPlanError(f"variants[{i}].warm_mode must be one of {', '.join(WARM_MODES)}, got {warm_mode!r}")
        prefix_text = item.get("prefix_text", "")
        if not isinstance(prefix_text, str):
            raise ABPlanError(f"variants[{i}].prefix_text must be str")
        prereqs = item.get("prereq_files", [])
        if not isinstance(prereqs, list) or not all(isinstance(x, str) and x.strip() for x in prereqs):
            raise ABPlanError(f"variants[{i}].prereq_files must be a list of non-empty path strings")
        cwd = item.get("cwd")
        if cwd is not None and (not isinstance(cwd, str) or not Path(cwd).is_absolute()):
            raise ABPlanError(f"variants[{i}].cwd must be an absolute path or null, got {cwd!r}")
        timeout_s = item.get("timeout_s", 180.0)
        if not is_number_from_0(timeout_s) or timeout_s == 0:
            raise ABPlanError(f"variants[{i}].timeout_s must be a positive, finite number")
        tool_mode = item.get("tool_mode", "none")
        if tool_mode not in TOOL_MODES:
            raise ABPlanError(f"variants[{i}].tool_mode must be one of {', '.join(TOOL_MODES)}, got {tool_mode!r}")
        raw_mcp = item.get("allowed_mcp_tools", [])
        if not isinstance(raw_mcp, list) or not all(isinstance(x, str) and x.strip() for x in raw_mcp):
            raise ABPlanError(f"variants[{i}].allowed_mcp_tools must be a list of '<server>/<tool>' strings")
        for spec in raw_mcp:
            parts = spec.split("/")
            if len(parts) != 2 or not parts[0] or not parts[1] or "*" in spec:
                raise ABPlanError(f"variants[{i}].allowed_mcp_tools entry {spec!r} must be '<server>/<tool>' with no wildcards")
        if tool_mode == "read_only_mcp" and not raw_mcp:
            raise ABPlanError(f"variants[{i}].allowed_mcp_tools must be non-empty when tool_mode='read_only_mcp'")
        variants.append(
            ABVariant(
                name=vname,
                harness=harness,
                model=model,
                effort=effort,
                warm_mode=warm_mode,
                prefix_text=prefix_text,
                prereq_files=tuple(prereqs),
                cwd=cwd,
                timeout_s=float(min(timeout_s, _MAX_TIMEOUT_S)),
                tool_mode=tool_mode,
                allowed_mcp_tools=tuple(raw_mcp),
            )
        )

    return ABPlan(
        name=name,
        runs_per_cell=runs_per_cell,
        tasks=tuple(tasks),
        variants=tuple(variants),
        seed=seed,
        order=order,
    )


def load_ab_plan(path: Path) -> ABPlan:
    """Load and validate an ABPlan from a JSON file on disk."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ABPlanError(f"{path}: could not load plan: {exc}") from exc
    return parse_ab_plan(data, base_dir=path.parent)


def default_quality_scorer(task: ABTask, response_text: str) -> RunQuality:
    """Score a run using `expected_substring` if set, otherwise leave value None for external grading."""
    if task.expected_substring is not None:
        return RunQuality(
            measure=task.quality_measure,
            value=1.0 if task.expected_substring in response_text else 0.0,
        )
    return RunQuality(measure=task.quality_measure, value=None)


@dataclass
class _SubprocessExecutor:
    """Default live subprocess executor for claude-code, codex, and agy."""

    base_dir: Path | None = None
    _base_sessions: dict[tuple[str, str], str] = field(default_factory=dict)
    _base_costs: dict[str, float | None] = field(default_factory=dict)  # by claude base session ID

    def __call__(
        self,
        variant: ABVariant,
        task: ABTask,
        run_index: int,
        logs_dir: Path,
        prereq_sha: str | None,
    ) -> ExecutionOutcome:
        started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        combined_prefix = _combined_prefix(variant, self.base_dir)
        cwd = Path(variant.cwd) if variant.cwd else _ensure_empty_git_repo()
        safe_tag = _safe_filename(f"{variant.name}__{task.task_id}__r{run_index}")

        if variant.harness == "agy":
            prompt = _agy_prompt(variant, task, combined_prefix)
            return _run_agy_subprocess(variant, prompt, cwd, logs_dir / f"{safe_tag}__{_safe_filename(started_at)}.stream.jsonl", started_at)
        if variant.harness == "claude-code":
            return self._run_claude_subprocess(variant, combined_prefix, task.prompt, cwd, prereq_sha, started_at)
        if variant.harness == "codex":
            return self._run_codex_subprocess(variant, combined_prefix, task.prompt, cwd, prereq_sha, started_at)
        raise ABPlanError(f"unsupported harness {variant.harness!r}")

    def _run_claude_subprocess(
        self,
        variant: ABVariant,
        prefix: str,
        prompt: str,
        cwd: Path,
        prereq_sha: str | None,
        started_at: str,
    ) -> ExecutionOutcome:
        cmd = [
            "claude",
            "-p",
            "--output-format",
            "json",
            "--model",
            variant.model,
            "--tools",
            "",
            "--exclude-dynamic-system-prompt-sections",
        ]
        if variant.tool_mode == "none":
            cmd.append("--strict-mcp-config")
        elif variant.tool_mode == "read_only_mcp":
            mcp_names = [f"mcp__{spec.split('/')[0]}__{spec.split('/')[1]}" for spec in variant.allowed_mcp_tools]
            cmd.extend(["--allowedTools", *mcp_names, "--permission-mode", "dontAsk"])
        sys_file: str | None = None
        parent_sid: str | None = None
        stdin_text = prompt
        try:
            if variant.warm_mode == "system_prompt" and prefix:
                with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tf:
                    tf.write(prefix)
                    sys_file = tf.name
                cmd.extend(["--system-prompt-file", sys_file])
            elif variant.warm_mode == "fork" and prefix:
                key = (variant.name, prereq_sha or "")
                if key not in self._base_sessions:
                    base_out = self._prime_claude_base(variant, prefix, cwd)
                    if base_out.status != "ok" or not base_out.session_id:
                        return base_out
                    self._base_sessions[key] = base_out.session_id
                    self._base_costs[base_out.session_id] = base_out.cost_usd
                parent_sid = self._base_sessions[key]
                cmd.extend(["--resume", parent_sid, "--fork-session"])
            else:
                if prefix:
                    stdin_text = prefix + "\n\n" + prompt

            # Capture started_at right before launching the actual child run so
            # fork runs have started_at strictly after any base-session priming.
            started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            t0 = time.monotonic()
            try:
                proc, timed_out = _run_claude(cmd, stdin_text, variant.timeout_s, cwd)
            except OSError as exc:
                return ExecutionOutcome(
                    status="error",
                    started_at=started_at,
                    wall_s=round(time.monotonic() - t0, 3),
                    error=f"failed to launch claude: {exc}",
                )
            wall_s = round(time.monotonic() - t0, 3)
        finally:
            if sys_file:
                try:
                    os.unlink(sys_file)
                except OSError:
                    pass

        payload, error = _read_claude_answer(proc)
        status = "error" if error else "ok"
        if timed_out:
            status, error = "timed_out", _timeout_error("claude timed out", variant.timeout_s, payload, error)
        if payload is None:
            return ExecutionOutcome(status=status, started_at=started_at, wall_s=wall_s, error=error)

        sid = payload.get("session_id")
        if parent_sid is not None and sid == parent_sid:
            return ExecutionOutcome(
                status="timed_out" if timed_out else "error",
                started_at=started_at,
                wall_s=wall_s,
                error="claude --fork-session did not create a distinct child session ID",
            )
        log_path = _find_claude_session_log(sid) if isinstance(sid, str) and sid else None
        fallback: HarnessLogReading | None = None
        turns = payload.get("num_turns")
        if log_path is None and turns == 1 and turns is not True and payload.get("usage"):
            # CLI JSON usage is cumulative across turns; only valid as per-turn context when num_turns == 1.
            fallback = _claude_printed_usage(payload["usage"], variant.model, started_at, wall_s)
        cost = _claude_cost(payload)
        if parent_sid is not None and cost is not None:  # claude's cost for a fork includes its base session's
            base_cost = self._base_costs[parent_sid]
            if base_cost is None:
                cost = None
            elif cost >= base_cost:
                cost -= base_cost
        return ExecutionOutcome(
            status=status,
            error=error,
            started_at=started_at,
            wall_s=wall_s,
            log_path=log_path,
            response_text=str(payload.get("result", "")),
            cost_usd=cost,
            session_id=sid if isinstance(sid, str) else None,
            parent_session_id=parent_sid,
            fallback_reading=fallback,
        )

    def _prime_claude_base(self, variant: ABVariant, prefix: str, cwd: Path) -> ExecutionOutcome:
        started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        t0 = time.monotonic()
        try:
            proc, timed_out = _run_claude(
                [
                    "claude",
                    "-p",
                    "--output-format",
                    "json",
                    "--model",
                    variant.model,
                    "--tools",
                    "",
                    "--strict-mcp-config",
                    "--exclude-dynamic-system-prompt-sections",
                ],
                prefix + "\nAcknowledge prerequisites loaded. Reply with: BASE_READY",
                variant.timeout_s,
                cwd,
            )
        except OSError as exc:
            return ExecutionOutcome(
                status="error",
                started_at=started_at,
                wall_s=round(time.monotonic() - t0, 3),
                error=f"claude base prime failed: {exc}",
            )
        wall_s = round(time.monotonic() - t0, 3)
        payload, error = _read_claude_answer(proc)
        if timed_out:
            error = _timeout_error("claude base prime failed: timed out", variant.timeout_s, payload, error)
        sid = payload.get("session_id") if payload else None
        if error or not isinstance(sid, str) or not sid:
            return ExecutionOutcome(
                status="error",
                started_at=started_at,
                wall_s=wall_s,
                error=error or "claude base prime returned no session_id",
                cost_usd=_claude_cost(payload) if payload else None,
            )
        return ExecutionOutcome(status="ok", started_at=started_at, wall_s=wall_s, session_id=sid, cost_usd=_claude_cost(payload))

    def _run_codex_subprocess(
        self,
        variant: ABVariant,
        prefix: str,
        prompt: str,
        cwd: Path,
        prereq_sha: str | None,
        started_at: str,
    ) -> ExecutionOutcome:
        parent_tid: str | None = None
        if variant.warm_mode == "fork" and prefix:
            key = (variant.name, prereq_sha or "")
            if key not in self._base_sessions:
                base_out = self._run_codex_once(
                    variant,
                    prefix + "\nAcknowledge prerequisites loaded. Reply with: BASE_READY",
                    cwd,
                    None,
                    started_at,
                )
                if base_out.status != "ok" or not base_out.session_id:
                    return base_out
                self._base_sessions[key] = base_out.session_id
            parent_tid = self._base_sessions[key]
            fork_started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            return self._run_codex_once(variant, prompt, cwd, parent_tid, fork_started_at)
        full_prompt = (prefix + "\n\n" + prompt) if prefix else prompt
        return self._run_codex_once(variant, full_prompt, cwd, None, started_at)

    def _run_codex_once(
        self,
        variant: ABVariant,
        prompt: str,
        cwd: Path,
        parent_tid: str | None,
        started_at: str,
    ) -> ExecutionOutcome:
        if parent_tid is not None:
            cmd = ["codex", "exec", "fork", parent_tid, "--json", "--skip-git-repo-check", "-m", variant.model]
        else:
            cmd = ["codex", "exec", "--json", "--skip-git-repo-check", "-C", str(cwd), "-m", variant.model]
        if variant.effort:
            cmd.extend(["-c", f'model_reasoning_effort="{variant.effort}"'])
        cmd.append("-")

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                check=False,
                capture_output=True,
                text=True,
                timeout=variant.timeout_s,
                cwd=str(cwd),
            )
        except subprocess.TimeoutExpired:
            return ExecutionOutcome(
                status="timed_out",
                started_at=started_at,
                wall_s=round(time.monotonic() - t0, 3),
                error=f"codex timed out after {variant.timeout_s}s",
            )
        except OSError as exc:
            return ExecutionOutcome(
                status="error",
                started_at=started_at,
                wall_s=round(time.monotonic() - t0, 3),
                error=f"failed to launch codex: {exc}",
            )
        wall_s = round(time.monotonic() - t0, 3)
        if proc.returncode != 0:
            return ExecutionOutcome(
                status="error",
                started_at=started_at,
                wall_s=wall_s,
                error=(proc.stderr or proc.stdout or f"codex exit {proc.returncode}")[:400],
            )
        tid: str | None = None
        texts: list[str] = []
        for line in proc.stdout.split("\n"):  # not splitlines(), which also splits at U+2028, U+2029 and U+0085, valid inside JSON
            if not line.strip().startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "thread.started":
                tid = ev.get("thread_id")
            elif ev.get("type") == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") == "agent_message" and item.get("text"):
                    texts.append(item["text"])
        if parent_tid is not None and tid == parent_tid:
            return ExecutionOutcome(
                status="error",
                started_at=started_at,
                wall_s=wall_s,
                error="codex exec fork did not create a distinct child thread ID",
            )
        log_path = _find_codex_rollout_log(tid) if tid else None
        if parent_tid is not None and log_path is not None:
            forked_from = _read_codex_forked_from_id(log_path)
            if forked_from != parent_tid:
                return ExecutionOutcome(
                    status="error",
                    started_at=started_at,
                    wall_s=wall_s,
                    log_path=log_path,
                    error=f"codex rollout forked_from_id={forked_from!r} does not match expected base {parent_tid!r}",
                )
        return ExecutionOutcome(
            status="ok",
            started_at=started_at,
            wall_s=wall_s,
            log_path=log_path,
            response_text="\n".join(texts),
            session_id=tid,
            parent_session_id=parent_tid,
        )


def _claude_printed_usage(usage: object, model: str, started_at: str, wall_s: float) -> HarnessLogReading | None:
    """A reading of a one-call run from the usage claude printed; None if that usage isn't valid."""
    if not isinstance(usage, dict):
        return None
    details = usage.get("output_tokens_details")
    if details is None:
        details = {}
    if not isinstance(details, dict):
        return None
    try:
        uncached = log_count(usage, "input_tokens", "claude output")
        write = log_count(usage, "cache_creation_input_tokens", "claude output")
        read = log_count(usage, "cache_read_input_tokens", "claude output")
        output = log_count(usage, "output_tokens", "claude output")
        thinking = log_count(details, "thinking_tokens", "claude output") if details.get("thinking_tokens") is not None else None
    except HarnessLogError:
        return None
    filled = uncached + write + read
    return HarnessLogReading(
        harness="claude-code",
        model=model,
        started_at=started_at,
        wall_s=wall_s,
        calls=1,
        tokens=RunTokens(input_uncached=uncached, cache_write=write, cache_read=read, output=output, reasoning=thinking),
        filled_start=filled,
        filled_end=filled,
        filled_peak=filled,
        compactions=0,
        window=None,
        source_log="claude-cli-json",
    )


def _claude_cost(payload: dict) -> float | None:
    cost = payload.get("total_cost_usd")
    return float(cost) if is_number_from_0(cost) else None


def _run_claude(cmd: list[str], stdin_text: str, timeout_s: float, cwd: Path) -> tuple[subprocess.CompletedProcess[str], bool]:
    """Run claude and say whether it was stopped at the time limit. What it printed before that is kept: it can hold the run's cost and session ID."""
    timed_out = False
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(cwd)) as proc:
        try:
            stdout, stderr = proc.communicate(stdin_text.encode(), timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            try:  # not the first exception's output, which is None if claude closed its output before it hung
                stdout, stderr = proc.communicate(timeout=3)
            except subprocess.TimeoutExpired as exc:  # a program that claude started still holds its output open
                stdout, stderr = exc.stdout or b"", exc.stderr or b""
        except BaseException:
            proc.kill()
            raise
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout.decode(errors="replace"), stderr.decode(errors="replace")), timed_out


def _read_claude_answer(proc: subprocess.CompletedProcess[str]) -> tuple[dict | None, str | None]:
    """Return claude's JSON answer and its error; a failed run can have both, and then the answer still holds its cost."""
    exit_error = (proc.stderr or proc.stdout or f"claude exit {proc.returncode}")[:400]
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return None, exit_error if proc.returncode != 0 or not proc.stdout.strip() else f"bad claude JSON: {exc}"
    if not isinstance(payload, dict):
        return None, f"bad claude JSON: expected an object, got {type(payload).__name__}"
    if payload.get("is_error"):
        reason = payload.get("result") or "; ".join(map(str, payload.get("errors") or [])) or proc.stderr.strip() or payload.get("subtype") or "no reason given"
        return payload, f"claude reported an error: {reason}"[:400]
    return payload, exit_error if proc.returncode != 0 else None


def _timeout_error(what: str, timeout_s: float, payload: dict | None, answer_error: str | None) -> str:
    """The error of a run stopped at its time limit, with claude's own error if it reported one first."""
    message = f"{what} after {timeout_s}s"
    return f"{message}; {answer_error}" if payload and payload.get("is_error") else message


def _combined_prefix(variant: ABVariant, base_dir: Path | None) -> str:
    """The text the model gets before the prompt: the prereq files, then prefix_text."""
    prereq_prefix, _ = compute_prereq_bundle(variant.prereq_files, base_dir=base_dir)
    return (prereq_prefix + ("\n" + variant.prefix_text if variant.prefix_text else "")).strip()


def _agy_prompt(variant: ABVariant, task: ABTask, combined_prefix: str) -> str:
    """The one message agy gets. Refuses one agy would cut; splitting it would add model calls and change what is measured."""
    prompt = (combined_prefix + "\n\n" + task.prompt) if combined_prefix else task.prompt
    size = len(prompt.encode("utf-8", errors="surrogatepass"))
    if size > AGY_PROMPT_MAX_BYTES:
        raise ABPlanError(
            f"variant {variant.name!r}, task {task.task_id!r}: the prompt with its prefix is {size} bytes, "
            f"and agy silently cuts a message that long; the limit is {AGY_PROMPT_MAX_BYTES}"
        )
    return prompt


def _run_agy_subprocess(
    variant: ABVariant,
    prompt: str,
    cwd: Path,
    log_path: Path,
    started_at: str,
) -> ExecutionOutcome:
    """Invoke headless agy stream-json, saving events and SIGKILLing its group on result."""
    cmd = [
        "agy",
        "--add-dir",
        str(cwd),
        "--disable-slash-commands",
        "--model",
        variant.model,
        "--settings",
        json.dumps(_agy_permission_settings(variant)),
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--print",
        "",
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
            cwd=str(cwd),
        )
    except OSError as exc:
        return ExecutionOutcome(
            status="error",
            started_at=started_at,
            wall_s=round(time.monotonic() - t0, 3),
            error=f"failed to launch agy: {exc}",
        )

    # Threads do the reading and writing: select() misses a line that is already in Python's read buffer, and a
    # large prompt can block. A None line means the stream ended.
    output: queue.Queue[tuple[IO[str], str | None]] = queue.Queue()

    def read_lines(stream: IO[str]) -> None:
        for line in stream:
            output.put((stream, line))
        output.put((stream, None))

    def write_prompt(stream: IO[str]) -> None:
        try:
            stream.write(json.dumps({"event": "user", "message": {"content": prompt}}) + "\n")
            stream.close()
        except BrokenPipeError:
            pass  # agy exited before reading the prompt; the missing result below reports it with agy's stderr

    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    readers = [threading.Thread(target=read_lines, args=(stream,), daemon=True) for stream in (proc.stdout, proc.stderr)]
    for thread in [*readers, threading.Thread(target=write_prompt, args=(proc.stdin,), daemon=True)]:
        thread.start()

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    result_ev: dict | None = None
    deadline = t0 + variant.timeout_s
    timed_out = False
    try:
        while result_ev is None:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:  # checked here too, because an agy that never stops printing never empties the queue
                    raise queue.Empty
                stream, line = output.get(timeout=remaining)
            except queue.Empty:
                timed_out = True
                break
            if stream is proc.stderr:
                if line is not None:
                    stderr_lines.append(line.rstrip())
                continue
            if line is None:
                break
            stdout_lines.append(line)
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and ev.get("event") == "result":
                result_ev = ev.get("result")
                break
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()

    wall_s = round(time.monotonic() - t0, 3)
    for thread in readers:
        thread.join(timeout=3)
    while not output.empty():  # what agy wrote to stderr just before it stopped, which may explain a failure
        stream, line = output.get()
        if stream is proc.stderr and line is not None:
            stderr_lines.append(line.rstrip())

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("".join(stdout_lines), encoding="utf-8")

    if timed_out:
        return ExecutionOutcome(
            status="timed_out",
            started_at=started_at,
            wall_s=wall_s,
            log_path=log_path if stdout_lines else None,
            error=f"agy timed out after {variant.timeout_s}s",
        )
    if not isinstance(result_ev, dict) or result_ev.get("status") != "SUCCESS":
        err = (result_ev or {}).get("error") if isinstance(result_ev, dict) else None
        msg = str(err or "\n".join(stderr_lines[-5:]) or "agy exited without SUCCESS result")[:400]
        return ExecutionOutcome(status="error", started_at=started_at, wall_s=wall_s, log_path=log_path, error=msg)
    response_text = str(result_ev.get("response", ""))
    denied = result_ev.get("denied_actions")
    if isinstance(denied, list) and denied and not response_text.strip():
        labels = [f"{d.get('action', '?')} ({d.get('display_name', '')})".strip() if isinstance(d, dict) else str(d) for d in denied]
        return ExecutionOutcome(
            status="error",
            started_at=started_at,
            wall_s=wall_s,
            log_path=log_path,
            error=f"agy blocked by denied_actions with empty response: {', '.join(labels)}",
            session_id=result_ev.get("conversation_id"),
        )
    return ExecutionOutcome(
        status="ok",
        started_at=started_at,
        wall_s=wall_s,
        log_path=log_path,
        response_text=response_text,
        session_id=result_ev.get("conversation_id"),
    )


def _agy_permission_settings(variant: ABVariant) -> dict:
    if variant.tool_mode == "read_only_mcp":
        return {
            "permissions": {
                "allow": [f"mcp({spec})" for spec in variant.allowed_mcp_tools],
                "deny": ["write_file(*)", "command(*)", "execute_url(*)", "download_url(*)"],
            }
        }
    return {
        "permissions": {
            "deny": ["mcp(*)", "write_file(*)", "command(*)", "read_url(*)", "execute_url(*)", "download_url(*)"],
        }
    }


def run_ab_benchmark(
    plan: ABPlan,
    *,
    output_jsonl: Path,
    logs_dir: Path,
    executor: VariantExecutor | None = None,
    log_readers: Mapping[str, LogReader] | None = None,
    scorer: QualityScorer = default_quality_scorer,
    window_overrides: Mapping[str, int] | None = None,
    base_dir: Path | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[RunRecord]:
    """Execute every cell in `plan`, validate RunRecords, and append them to `output_jsonl`."""
    run_exec = executor or _SubprocessExecutor(base_dir=base_dir)
    readers = dict(DEFAULT_LOG_READERS)
    if log_readers:
        readers.update(log_readers)

    output_jsonl.parent.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    prereq_hashes: dict[str, str | None] = {}
    for v in plan.variants:
        if v.prereq_files:
            _, digest = compute_prereq_bundle(v.prereq_files, base_dir=base_dir)
            prereq_hashes[v.name] = digest
        else:
            prereq_hashes[v.name] = None
    if executor is None:
        for v in plan.variants:
            if v.harness == "agy":
                combined_prefix = _combined_prefix(v, base_dir)
                for task in plan.tasks:
                    _agy_prompt(v, task, combined_prefix)  # raises here, before any run, if a prompt is too long

    last_end_by_variant: dict[str, float] = {}
    records: list[RunRecord] = []

    schedule: list[tuple[ABVariant, int, ABTask]] = []
    if plan.order == "grouped":
        for variant in plan.variants:
            for run_index in range(1, plan.runs_per_cell + 1):
                for task in plan.tasks:
                    schedule.append((variant, run_index, task))
    else:
        rng = random.Random(plan.seed)
        for run_index in range(1, plan.runs_per_cell + 1):
            for task in plan.tasks:
                cell_variants = list(plan.variants)
                rng.shuffle(cell_variants)
                for variant in cell_variants:
                    schedule.append((variant, run_index, task))

    for variant, run_index, task in schedule:
        prereq_sha = prereq_hashes[variant.name]
        call_start = clock()
        prev_end = last_end_by_variant.get(variant.name)
        inter_call = round(max(0.0, call_start - prev_end), 3) if prev_end is not None else None

        outcome = run_exec(variant, task, run_index, logs_dir, prereq_sha)
        last_end_by_variant[variant.name] = clock()

        record = _build_run_record(
            variant=variant,
            task=task,
            run_index=run_index,
            outcome=outcome,
            reader=readers[variant.harness],
            scorer=scorer,
            window_overrides=window_overrides,
            prereq_sha=prereq_sha,
            inter_call_elapsed_s=inter_call,
        )
        write_run_records(output_jsonl, [record])
        records.append(record)

    return records


def _build_run_record(
    *,
    variant: ABVariant,
    task: ABTask,
    run_index: int,
    outcome: ExecutionOutcome,
    reader: LogReader,
    scorer: QualityScorer,
    window_overrides: Mapping[str, int] | None,
    prereq_sha: str | None,
    inter_call_elapsed_s: float | None,
) -> RunRecord:
    reading: HarnessLogReading | None = None
    read_error: str | None = None
    # Claude --fork-session copies parent transcript records into the child JSONL,
    # so pass `since=outcome.started_at` to exclude the copied base-prime turn.
    since = outcome.started_at if outcome.parent_session_id and variant.harness == "claude-code" else None

    if outcome.log_path is not None:
        if not outcome.log_path.exists():
            read_error = f"harness log path does not exist: {outcome.log_path}"
        else:
            try:
                reading = reader(outcome.log_path, since=since)
            except HarnessLogError as exc:
                read_error = str(exc)
    elif outcome.fallback_reading is not None:
        # Only fall back to CLI JSON usage when no transcript file was written (e.g. --no-session-persistence).
        reading = outcome.fallback_reading

    status = outcome.status
    error = outcome.error
    if status != "ok" and not error:
        error = "the executor gave no reason"
    if read_error is not None:
        if status == "ok":
            status = "error"
        error = f"{error}; {read_error}" if error else read_error
    elif status == "ok" and reading is None:
        status = "error"
        error = f"no readable harness log produced for {variant.harness}"

    model_name = reading.model if reading and reading.model else variant.model
    window = resolve_context_window(model_name, reading.window if reading else None, window_overrides)

    if reading is not None:
        tokens = reading.tokens
        context = RunContext(
            filled_start=reading.filled_start,
            filled_end=reading.filled_end,
            filled_peak=reading.filled_peak,
            window=window,
            compactions=reading.compactions,
        )
        turns = reading.calls
        started_at = reading.started_at or outcome.started_at
        source_log = reading.source_log
    else:
        tokens = RunTokens(input_uncached=0, cache_write=0, cache_read=0, output=0, reasoning=None)
        context = RunContext(filled_start=0, filled_end=0, filled_peak=0, window=window, compactions=0)
        turns = 0
        started_at = outcome.started_at
        source_log = str(outcome.log_path) if outcome.log_path else "none"

    quality = scorer(task, outcome.response_text) if status == "ok" else RunQuality(measure=task.quality_measure, value=None)

    candidate = RunRecord(
        harness=variant.harness,
        model=model_name,
        effort=variant.effort,
        variant=variant.name,
        task_id=task.task_id,
        run_index=run_index,
        started_at=started_at,
        wall_s=round(outcome.wall_s, 3),
        turns=turns,
        status=status,
        tokens=tokens,
        context=context,
        quality=quality,
        source_log=source_log,
        error=error if status != "ok" else None,
        cost_usd=outcome.cost_usd,
        prereq_sha256=prereq_sha,
        inter_call_elapsed_s=inter_call_elapsed_s,
    )
    return parse_run_record(candidate.to_json())


def _req_str(data: dict, key: str, prefix: str = "") -> str:
    val = data.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ABPlanError(f"{prefix}{key} must be a non-empty string")
    return val.strip()


def _safe_filename(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in name)


def _ensure_empty_git_repo() -> Path:
    repo = Path(tempfile.gettempdir()) / "nn-ab-empty-git-repo"
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    return repo


def _find_claude_session_log(session_id: str) -> Path | None:
    root = Path.home() / ".claude" / "projects"
    if not root.exists():
        return None
    matches = list(root.glob(f"**/{session_id}.jsonl"))
    return matches[0] if matches else None


def _find_codex_rollout_log(thread_id: str) -> Path | None:
    root = Path.home() / ".codex" / "sessions"
    if not root.exists():
        return None
    matches = list(root.glob(f"**/*{thread_id}*.jsonl"))
    return matches[0] if matches else None


def _read_codex_forked_from_id(path: Path) -> str | None:
    """Read session_meta.payload.forked_from_id from a Codex rollout JSONL."""
    try:
        for _, record in read_log_lines(path):
            if record.get("type") == "session_meta":
                value = (record.get("payload") or {}).get("forked_from_id")
                return value if isinstance(value, str) else None
    except HarnessLogError:
        return None
    return None


def run_ab_benchmark_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn.operations.efficiency.ab_benchmark_run",
        description="Execute an NN A/B efficiency plan and append RunRecords to JSONL.",
    )
    parser.add_argument("--plan", type=Path, required=True, help="Path to JSON A/B benchmark plan")
    parser.add_argument("--output", type=Path, required=True, help="Path to output runs.jsonl")
    parser.add_argument("--logs-dir", type=Path, help="Directory for raw per-run logs (default: <output dir>/logs)")
    args = parser.parse_args(argv)

    logs_dir = args.logs_dir or (args.output.parent / "logs")
    try:
        plan = load_ab_plan(args.plan)
    except Exception as exc:  # noqa: BLE001 - an uncaught exception would exit 1, which means "some runs failed"
        print(f"ab_benchmark_run: {' '.join(str(exc).split())} (no run was started)", file=sys.stderr)
        return 2
    try:
        records = run_ab_benchmark(plan, output_jsonl=args.output, logs_dir=logs_dir, base_dir=args.plan.parent)
    except Exception as exc:  # noqa: BLE001 - an uncaught exception would exit 1, which means "some runs failed"
        print(
            f"ab_benchmark_run: {' '.join(str(exc).split())} (stopped: any runs already recorded are in {args.output}, but the last one may be missing, so check that file, if it exists, before you run the plan again)",
            file=sys.stderr,
        )
        return 2
    ok_count = sum(1 for r in records if r.status == "ok")
    summary = {"plan": plan.name, "total_runs": len(records), "ok_runs": ok_count, "output": str(args.output)}
    json.dump(summary, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if ok_count == len(records) else 1


if __name__ == "__main__":
    sys.exit(run_ab_benchmark_cli())
