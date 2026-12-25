"""outside_dependency_test: claude, codex and agy still print the fields, and write the logs, that efficiency__contract describes.

One tiny run of each program, about $0.02 for all three. This is row W1 of efficiency__test_plan.
"""

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES
from nn.operations.efficiency.ab_benchmark_run import parse_ab_plan, run_ab_benchmark
from nn.operations.efficiency.agy_log_read import read_agy_log
from nn.operations.efficiency.claude_log_read import read_claude_log
from nn.operations.efficiency.codex_log_read import read_codex_log
from nn.operations.efficiency.run_record__common import HarnessLogError, HarnessLogReading
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed, OutsideDependencyNoAnswer

CLAUDE_MODEL, CODEX_MODEL, AGY_MODEL = "haiku", "gpt-6-luna", "gemini-4-hydrogen-low"
PROMPT = "Reply with the one word PONG and nothing else."
TIMEOUT_S = 120
CLAUDE_USAGE = ["input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"]
CODEX_USAGE = ["input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens"]
AGY_USAGE = ["input_tokens", "cache_read_tokens", "output_tokens"]
# What a program says when its service, its login or the usage limit is the trouble, and not its output.
NO_ANSWER = re.compile(
    r"\b(401|429|50[0-4]|529)\b|(usage|rate|session|weekly|hour) limit|hit your limit|limit reached|out of credits|spend cap|quota|exhausted|overloaded|unavailable"
    r"|log ?in\b|logged (in|out)|sign(ed)? in|unauthori[sz]ed|authenticat|network|connection|disconnected|unable to connect|error sending request|discovery failed|time(d )?out"
    r"|could not resolve|no such host|temporary failure|name or service not known",
    re.IGNORECASE,
)


@pytest.fixture(autouse=True)
def no_real_harness(monkeypatch):
    """Replace the fixture in conftest.py that hides the real programs: this file is meant to run them, without the caller's GitHub tokens."""
    for name in GITHUB_CREDENTIAL_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def stop(program: str, trouble: str) -> None:
    """Raise the exception that fits a run that didn't work."""
    error = OutsideDependencyNoAnswer if NO_ANSWER.search(trouble) else OutsideDependencyFailed
    raise error(f"{program} didn't finish its run: {trouble.strip()[:500]}")


def require(condition: object, problem: str) -> None:
    if not condition:
        raise OutsideDependencyFailed(problem)


def require_fields(where: str, data: object, names: list[str]) -> None:
    require(isinstance(data, dict), f"{where} isn't a JSON object")
    missing = [name for name in names if data.get(name) is None]
    require(not missing, f"{where} has no {', '.join(missing)}")


def run_program(argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
    subprocess.run(["git", "init", "-q", str(cwd)], check=True)  # codex refuses to run outside a git repository
    try:
        return subprocess.run(argv, check=False, input=PROMPT, cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise OutsideDependencyNoAnswer(f"{argv[0]} didn't finish in {TIMEOUT_S} seconds") from None
    except OSError as error:
        raise OutsideDependencyFailed(f"can't start {argv[0]}: {error}") from None


def the_log(program: str, folder: str, pattern: str) -> Path:
    found = list((Path.home() / folder).glob(pattern))
    require(found, f"{program} wrote no ~/{folder}/{pattern}")
    return found[0]


def read_log(program: str, reader: Callable[[Path], HarnessLogReading], path: Path) -> tuple[HarnessLogReading, list[dict]]:
    """What the contract's reader makes of the log, and the log's records."""
    try:
        reading = reader(path)
    except HarnessLogError as error:
        raise OutsideDependencyFailed(f"{program}'s log can't be read: {error}") from None
    require(reading.calls == 1 and reading.model, f"{program}'s log reads as {reading.calls} calls of model {reading.model!r}, not one call of a named model")
    require(reading.tokens.output > 0 and reading.filled_end > 0, f"{program}'s log reads as a run that used no tokens")
    with path.open(encoding="utf-8") as lines:
        return reading, [json.loads(line) for line in lines if line.strip()]


def test_claude_prints_and_logs_the_fields_the_contract_names(tmp_path):
    done = run_program(["claude", "-p", "--output-format", "json", "--model", CLAUDE_MODEL, "--tools", "", "--strict-mcp-config"], tmp_path)
    try:
        printed = json.loads(done.stdout)
    except json.JSONDecodeError:
        printed = None
    if done.returncode or not isinstance(printed, dict) or printed.get("is_error"):
        said = [printed.get("result"), printed.get("errors"), printed.get("api_error_status")] if isinstance(printed, dict) else [done.stdout[-300:]]
        stop("claude", f"exit {done.returncode}: {said} {done.stderr[-300:]}")
    require_fields("claude's printed answer", printed, ["session_id", "result", "num_turns", "total_cost_usd", "usage", "is_error"])
    require_fields("claude's printed usage", printed["usage"], CLAUDE_USAGE)
    require("PONG" in printed["result"], "claude's printed result doesn't hold the model's answer")
    require(printed["num_turns"] == 1, f"claude printed a num_turns of {printed['num_turns']!r} for a run of one turn")

    reading, records = read_log("claude", read_claude_log, the_log("claude", ".claude/projects", f"**/{printed['session_id']}.jsonl"))
    calls = [record for record in records if record.get("type") == "assistant"]
    for call in calls:
        require_fields("a call in claude's log", call, ["requestId", "isSidechain", "timestamp"])
        require_fields("a message in claude's log", call.get("message"), ["id", "model", "usage"])
        require_fields("a usage in claude's log", call["message"]["usage"], CLAUDE_USAGE)
    logged = [reading.tokens.input_uncached, reading.tokens.cache_write, reading.tokens.cache_read, reading.tokens.output]
    require(logged == [printed["usage"][name] for name in CLAUDE_USAGE], "claude's log and its printed usage give different token counts")


def test_codex_prints_and_logs_the_fields_the_contract_names(tmp_path):
    done = run_program(["codex", "exec", "--json", "-m", CODEX_MODEL, "-c", 'model_reasoning_effort="low"'], tmp_path)
    printed = [json.loads(line) for line in done.stdout.split("\n") if line.startswith("{")]
    if done.returncode:
        errors = [line for line in printed if "error" in line or line.get("type") == "error"]
        stop("codex", f"exit {done.returncode}: {json.dumps(errors[-2:]) if errors else done.stderr[-300:]}")
    threads = [line.get("thread_id") for line in printed if line.get("type") == "thread.started"]
    require(len(threads) == 1 and threads[0], "codex printed no thread.started line with a thread_id")
    items = [line.get("item") or {} for line in printed if line.get("type") == "item.completed"]
    answers = [item.get("text") or "" for item in items if item.get("type") == "agent_message"]
    require("PONG" in "\n".join(answers), "codex printed no agent_message that holds the model's answer")

    reading, records = read_log("codex", read_codex_log, the_log("codex", ".codex/sessions", f"**/*{threads[0]}*.jsonl"))
    require(reading.window, "codex's log gives no model_context_window")
    # Without this record the reader still gives a count, but of usage records, and there can be more of those than calls.
    models = [record["payload"].get("model") for record in records if record.get("type") == "token_usage_record"]
    require(len(models) == 1 and models[0], f"codex's log has {len(models)} token_usage_record lines, not one that names its model")
    payloads = [record["payload"] for record in records if record.get("type") == "event_msg"]
    infos = [payload["info"] for payload in payloads if payload.get("type") == "token_count" and payload.get("info")]
    for info in infos:
        for name in ("last_token_usage", "total_token_usage"):
            require_fields(f"a {name} in codex's log", info.get(name), CODEX_USAGE)


def test_agy_prints_the_stream_the_contract_describes(tmp_path):
    # The contract doesn't name every argument agy gets, so the benchmark runs it.
    plan = {
        "name": "log-fields",
        "tasks": [{"task_id": "pong", "prompt": PROMPT, "quality_measure": "pong", "expected_substring": "PONG"}],
        "variants": [{"name": "agy", "harness": "agy", "model": AGY_MODEL, "cwd": str(tmp_path), "timeout_s": TIMEOUT_S}],
    }
    (record,) = run_ab_benchmark(parse_ab_plan(plan), output_jsonl=tmp_path / "out" / "runs.jsonl", logs_dir=tmp_path / "out" / "logs")
    if record.status == "timed_out":
        raise OutsideDependencyNoAnswer(f"agy didn't finish in {TIMEOUT_S} seconds")
    if record.status != "ok":
        stop("agy", record.error.replace(str(tmp_path), ""))  # a folder named pytest-429 is no HTTP status
    require(record.quality.value == 1, "agy's printed response doesn't hold the model's answer")

    _, records = read_log("agy", read_agy_log, Path(record.source_log))
    (result,) = [line["result"] for line in records if line.get("event") == "result"]
    require_fields("agy's result", result, ["status", "response", "duration_seconds", "num_turns", "usage"])
    require_fields("agy's result usage", result["usage"], AGY_USAGE)
    steps = [line["step_update"] for line in records if line.get("event") == "step_update"]
    require(any(step.get("step_type") == "agent_response" and step.get("state") == "DONE" and step.get("usage") for step in steps), "agy's stream has no call")
