"""outside_dependency_test: claude, codex and agy still print the fields, and write the logs, that efficiency__contract describes.

One tiny run of each program, about $0.02 for all three, and one claude run that starts a subagent, under $0.01. That one is
made only for a new claude version, or when its last pass is 7 or more days old. This is row W1 of efficiency__test_plan.
"""

import json
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.identity_and_security.github_tokens__common import GITHUB_CREDENTIAL_VARIABLES
from nn.operations.efficiency.ab_benchmark_run import parse_ab_plan, run_ab_benchmark
from nn.operations.efficiency.agy_log_read import read_agy_log
from nn.operations.efficiency.claude_log_read import read_claude_log
from nn.operations.efficiency.codex_log_read import read_codex_log
from nn.operations.efficiency.run_record__common import HarnessLogError, HarnessLogReading
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OutsideDependencyFailed,
    OutsideDependencyNoAnswer,
    record_paid_run_pass,
    validate_claude_version,
    why_paid_run_not_due,
)

CLAUDE_MODEL, CODEX_MODEL, AGY_MODEL = "haiku", "gpt-6-luna", "gemini-4-hydrogen-low"
PROMPT = "Reply with the one word PONG and nothing else."
SUBAGENT_PROMPT = (
    "Use the Agent tool once to start one general-purpose subagent, in the foreground, with exactly this prompt: "
    f"{PROMPT} When it has answered, reply with its answer and nothing else."
)
SUBAGENT_LAST_PASS_FILE = Path.home() / ".local" / "state" / "nn-tests" / "claude_subagent_files__outside_dependency_test.json"
TIMEOUT_S = 120
CLAUDE_USAGE = ["input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"]
CODEX_USAGE = ["input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens"]
AGY_USAGE = ["input_tokens", "cache_read_tokens", "output_tokens"]
# What a program says when its service, its login or the usage limit is the trouble, and not its output.
NO_ANSWER = re.compile(
    r"\b(401|429|50[0-4]|529)\b|\blimit|\bcredit|\bcapacity|\bspend|quota|too many requests|exhausted|overloaded|unavailable"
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


def run_program(argv: list[str], cwd: Path, prompt: str = PROMPT) -> subprocess.CompletedProcess:
    subprocess.run(["git", "init", "-q", str(cwd)], check=True)  # codex refuses to run outside a git repository
    try:
        return subprocess.run(argv, check=False, input=prompt, cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise OutsideDependencyNoAnswer(f"{argv[0]} didn't finish in {TIMEOUT_S} seconds") from None
    except OSError as error:
        raise OutsideDependencyFailed(f"can't start {argv[0]}: {error}") from None


def the_log(program: str, folder: str, pattern: str) -> Path:
    found = list((Path.home() / folder).glob(pattern))
    require(found, f"{program} wrote no ~/{folder}/{pattern}")
    return found[0]


def read_records(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines if line.strip()]


def subagent_answered(records: list[dict]) -> bool:
    """Whether a tool call in claude's log worked. The run has no other tool than the one that starts a subagent."""
    messages = [record.get("message") for record in records if record.get("type") == "user"]
    contents = [message.get("content") for message in messages if isinstance(message, dict)]
    blocks = [block for content in contents if isinstance(content, list) for block in content]
    return any(block.get("type") == "tool_result" and not block.get("is_error") for block in blocks)


def read_log(program: str, reader: Callable[[Path], HarnessLogReading], path: Path, calls: int = 1) -> tuple[HarnessLogReading, list[dict]]:
    """What the contract's reader makes of the log, and the log's records."""
    try:
        reading = reader(path)
    except HarnessLogError as error:
        raise OutsideDependencyFailed(f"{program}'s log can't be read: {error}") from None
    require(
        reading.calls == calls and reading.model, f"{program}'s log reads as {reading.calls} calls of model {reading.model!r}, not {calls} of a named model"
    )
    require(reading.tokens.output > 0 and reading.filled_end > 0, f"{program}'s log reads as a run that used no tokens")
    return reading, read_records(path)


def run_claude(cwd: Path, prompt: str, tools: str) -> dict:
    """What claude printed for one run that ended well."""
    done = run_program(["claude", "-p", "--output-format", "json", "--model", CLAUDE_MODEL, "--tools", tools, "--strict-mcp-config"], cwd, prompt)
    try:
        printed = json.loads(done.stdout)
    except json.JSONDecodeError:
        printed = None
    if done.returncode or not isinstance(printed, dict) or printed.get("is_error"):
        said = [printed.get("result"), printed.get("errors"), printed.get("api_error_status")] if isinstance(printed, dict) else [done.stdout[-300:]]
        stop("claude", f"exit {done.returncode}: {said} {done.stderr[-300:]}")
    return printed


def claude_calls(where: str, records: list[dict]) -> dict[tuple[str, str], list[int]]:
    """The four token counts of each call in one of claude's logs, by message.id and requestId."""
    calls = {}
    for record in records:
        if record.get("type") == "assistant":
            require_fields(f"a call in {where}", record, ["requestId", "timestamp"])
            require_fields(f"a message in {where}", record.get("message"), ["id", "model", "usage"])
            require_fields(f"a usage in {where}", record["message"]["usage"], CLAUDE_USAGE)
            calls[record["message"]["id"], record["requestId"]] = [record["message"]["usage"][name] for name in CLAUDE_USAGE]
    return calls


def claude_token_counts(reading: HarnessLogReading) -> list[int]:
    return [reading.tokens.input_uncached, reading.tokens.cache_write, reading.tokens.cache_read, reading.tokens.output]


def test_claude_prints_and_logs_the_fields_the_contract_names(tmp_path):
    printed = run_claude(tmp_path, PROMPT, tools="")
    require_fields("claude's printed answer", printed, ["session_id", "result", "num_turns", "total_cost_usd", "usage", "is_error"])
    require_fields("claude's printed usage", printed["usage"], CLAUDE_USAGE)
    require("PONG" in printed["result"], "claude's printed result doesn't hold the model's answer")
    require(printed["num_turns"] == 1, f"claude printed a num_turns of {printed['num_turns']!r} for a run of one turn")

    reading, records = read_log("claude", read_claude_log, the_log("claude", ".claude/projects", f"**/{printed['session_id']}.jsonl"))
    claude_calls("claude's log", records)
    for record in records:
        if record.get("type") == "assistant":
            require_fields("a call in claude's log", record, ["isSidechain"])
    printed_counts = [printed["usage"][name] for name in CLAUDE_USAGE]
    require(claude_token_counts(reading) == printed_counts, "claude's log and its printed usage give different token counts")


def test_claude_keeps_its_subagents_calls_in_the_files_the_contract_names(tmp_path):
    version = validate_claude_version(subprocess.run)
    not_due = why_paid_run_not_due("claude", version, SUBAGENT_LAST_PASS_FILE, datetime.now(UTC))
    if not_due:
        pytest.skip(not_due)
    printed = run_claude(tmp_path, SUBAGENT_PROMPT, tools="Agent")
    require_fields("claude's printed answer", printed, ["session_id", "total_cost_usd"])
    log = the_log("claude", ".claude/projects", f"**/{printed['session_id']}.jsonl")
    records = read_records(log)
    if not subagent_answered(records):
        raise OutsideDependencyNoAnswer(f"claude's model started no subagent that answered, so nothing was checked: {str(printed.get('result'))[:200]!r}")

    calls = claude_calls("claude's log", [record for record in records if not record.get("isSidechain")])
    files = list((log.with_suffix("") / "subagents").glob("**/agent-*.jsonl"))
    subagent_calls = {}
    for file in files:
        subagent_calls |= claude_calls("a subagent's log", read_records(file))
    require(subagent_calls, f"claude started a subagent, but {len(files)} files named ID/subagents/**/agent-*.jsonl hold no call of it")
    require(any(sum(counts) for counts in subagent_calls.values()), "the calls in claude's subagent files used no tokens")
    reading, _ = read_log("claude", read_claude_log, log, calls=len(calls))
    expected = [sum(counts) for counts in zip(*(calls | subagent_calls).values(), strict=True)]
    require(
        claude_token_counts(reading) == expected, f"the reader counts {claude_token_counts(reading)} tokens, but the session and its subagent used {expected}"
    )
    record_paid_run_pass(version, SUBAGENT_LAST_PASS_FILE, datetime.now(UTC))
    print(f"claude {version} passed, for ${printed['total_cost_usd']}")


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
