"""Tests of how ab_benchmark_run drives claude, codex and agy (efficiency__contract section 4, the † promises).

Each test puts a fake program on PATH, built from "What it reads from each program" in the contract.
"""

import json
import sys
import time
from pathlib import Path

import pytest

from nn.operations.efficiency.ab_benchmark_run import parse_ab_plan, run_ab_benchmark, run_ab_benchmark_cli
from nn.operations.efficiency.run_record__shared import read_run_records

# Plays the next reply in its replies file, and notes how it was called.
# In a log, NOW becomes the current time and BASE_TIME the time of the first call.
FAKE = """#!{python}
import datetime, json, os, pathlib, sys, time
folder = pathlib.Path({folder!r})
number = len(list(folder.glob("call-*")))
reply = json.loads((folder / "replies").read_text())[number]
argv = sys.argv[1:]
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
stdin = None
if reply["reads"]:
    stdin = sys.stdin.readline() if {name!r} == "agy" else sys.stdin.read()
file = argv[argv.index("--system-prompt-file") + 1] if "--system-prompt-file" in argv else None
call = {{"argv": argv, "stdin": stdin, "cwd": os.getcwd(), "now": now, "file": file, "file_text": file and pathlib.Path(file).read_text()}}
(folder / f"call-{{number}}").write_text(json.dumps(call))
base_time = json.loads((folder / "call-0").read_text())["now"]
for name, text in reply["logs"].items():
    path = pathlib.Path.home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("NOW", now).replace("BASE_TIME", base_time))
print(reply["stderr"], file=sys.stderr, flush=True)
for part in reply["stdout"].splitlines() if reply["gap"] else [reply["stdout"]]:
    print(part, flush=True)
    time.sleep(reply["gap"])
print(reply["partial"], end="", flush=True)
stop = time.monotonic() + reply["sleep"]
while time.monotonic() < stop:
    if reply["repeats"]:
        print(reply["repeats"], flush=True)
    time.sleep(0.01)
sys.exit(reply["exit"])
"""
MODELS = {"claude-code": "claude-opus-5-6", "codex": "gpt-6.2-sol", "agy": "gemini-4-neon"}


def reply(stdout="", *, stderr="", exit=0, logs=None, sleep=0, gap=0, reads=True, partial="", repeats=""):
    """What the fake does: gap is the seconds after each line, partial ends without a newline, repeats is printed while it sleeps."""
    text = stdout if isinstance(stdout, str) else "\n".join(json.dumps(line) for line in stdout)
    return {"stdout": text, "stderr": stderr, "exit": exit, "logs": logs or {}} | {
        "sleep": sleep,
        "gap": gap,
        "reads": reads,
        "partial": partial,
        "repeats": repeats,
    }


@pytest.fixture
def program(tmp_path, monkeypatch):
    """Install a fake program with its replies. Returns a function that lists the calls it got."""

    def install(name, replies):
        folder = tmp_path / f"fake-{name}"
        folder.mkdir()
        (folder / "replies").write_text(json.dumps(replies), encoding="utf-8")
        path = tmp_path / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(FAKE.format(python=sys.executable, folder=str(folder), name=name), encoding="utf-8")
        path.chmod(0o755)
        monkeypatch.setenv("PATH", str(path.parent))
        return lambda: [json.loads((folder / f"call-{n}").read_text()) for n in range(len(list(folder.glob("call-*"))))]

    return install


@pytest.fixture
def benchmark(tmp_path):
    def run(harness, *, runs=1, prompt="THE PROMPT", **variant):
        (tmp_path / "work").mkdir(exist_ok=True)
        data = {
            "name": "demo",
            "runs_per_cell": runs,
            "order": "grouped",
            "tasks": [{"task_id": "t1", "prompt": prompt, "quality_measure": "probe", "expected_substring": "one\ntwo"}],
            "variants": [{"name": "A", "harness": harness, "model": MODELS[harness], "cwd": str(tmp_path / "work"), "timeout_s": 30} | variant],
        }
        return run_ab_benchmark(parse_ab_plan(data, base_dir=tmp_path), output_jsonl=tmp_path / "runs.jsonl", logs_dir=tmp_path / "logs", base_dir=tmp_path)

    return run


# claude


def claude_usage(uncached, output=5):
    return {"input_tokens": uncached, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 30, "output_tokens": output}


def claude_log(session, *calls):
    """A log with one call for each (time, uncached input tokens)."""
    lines = [
        {
            "type": "assistant",
            "timestamp": when,
            "requestId": f"r{n}",
            "isSidechain": False,
            "message": {"id": f"m{n}", "model": MODELS["claude-code"], "usage": claude_usage(uncached)},
        }
        for n, (when, uncached) in enumerate(calls)
    ]
    return {f".claude/projects/some-project/{session}.jsonl": "\n".join(json.dumps(line) for line in lines) + "\n"}


def claude_answer(session, **fields):
    return [{"session_id": session, "result": "one\ntwo", "num_turns": 1, "total_cost_usd": 0.5, "usage": claude_usage(7), "is_error": False} | fields]


def test_claude_run_is_read_from_its_log(program, benchmark, tmp_path):
    calls = program("claude", [reply(claude_answer("s1"), logs=claude_log("s1", ("NOW", 100), ("NOW", 200)))])
    (record,) = benchmark("claude-code")
    assert (record.status, record.error or None, record.cost_usd, record.quality.value) == ("ok", None, 0.5, 1)
    assert (record.tokens.input_uncached, record.turns, record.context.filled_end) == (300, 2, 250)
    assert record.source_log == str(Path.home() / ".claude/projects/some-project/s1.jsonl")
    (call,) = calls()
    assert "-p" in call["argv"] and "THE PROMPT" in call["stdin"]
    assert call["argv"][call["argv"].index("--output-format") + 1] == "json"
    assert call["cwd"] == str(tmp_path / "work")


def test_claude_run_without_a_log_uses_printed_usage_only_for_one_turn(program, benchmark):
    program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2", num_turns=10))])
    one_turn, ten_turns = benchmark("claude-code", runs=2)
    assert (one_turn.status, one_turn.source_log, one_turn.tokens.input_uncached) == ("ok", "claude-cli-json", 7)
    assert (ten_turns.status, ten_turns.tokens.input_uncached, ten_turns.context.filled_end) == ("error", 0, 0)


@pytest.mark.parametrize("cost", [None, -1, "1", True, float("nan"), float("inf"), 10**400], ids=lambda cost: str(cost)[:5])
def test_claude_cost_that_is_not_a_number_is_recorded_as_null(program, benchmark, cost):
    program("claude", [reply(claude_answer("s1", total_cost_usd=cost), logs=claude_log("s1", ("NOW", 100)))])
    (record,) = benchmark("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached, record.quality.value) == ("ok", None, 100, 1)


def test_claude_num_turns_true_is_not_one_turn(program, benchmark):
    program("claude", [reply(claude_answer("s1", num_turns=True))])
    (record,) = benchmark("claude-code")
    assert (record.status, record.tokens.input_uncached) == ("error", 0) and record.error


BAD_USAGES = [claude_usage(7) | {"input_tokens": bad} for bad in (-1, 1.5, "7", True)]
BAD_USAGES += [claude_usage(7) | {"output_tokens_details": {"thinking_tokens": bad}} for bad in (-1, 1.5, "7", True)]
BAD_USAGES += [claude_usage(7) | {"output_tokens_details": bad} for bad in ("text", [1])]
BAD_USAGES += ["text", [1]]


@pytest.mark.parametrize("usage", BAD_USAGES, ids=json.dumps)
def test_claude_run_without_a_log_is_an_error_that_keeps_its_cost_when_printed_usage_is_invalid(program, benchmark, usage):
    program("claude", [reply(claude_answer("s1", usage=usage)), reply(claude_answer("s2"))])
    bad, good = benchmark("claude-code", runs=2)
    assert (bad.status, bad.cost_usd, bad.quality.value) == ("error", 0.5, None) and bad.error
    assert (bad.tokens.input_uncached, bad.tokens.output, bad.turns, bad.context.filled_end) == (0, 0, 0, 0)
    assert (good.status, good.tokens.input_uncached) == ("ok", 7)


@pytest.mark.parametrize("usage", BAD_USAGES, ids=json.dumps)
def test_claude_log_is_used_even_when_printed_usage_is_invalid(program, benchmark, usage):
    program("claude", [reply(claude_answer("s1", usage=usage), logs=claude_log("s1", ("NOW", 100)))])
    (record,) = benchmark("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("ok", 0.5, 100)
    assert record.source_log.endswith("s1.jsonl")


@pytest.mark.parametrize(
    "fields, reason",
    [
        ({"result": "limit reached", "errors": ["other"]}, "limit reached"),
        ({"result": "", "errors": ["bad model"]}, "bad model"),
        ({"result": "", "errors": []}, "from stderr"),
    ],
)
def test_claude_is_error_makes_the_run_an_error_with_its_reason_cost_and_tokens(program, benchmark, fields, reason):
    answer = claude_answer("s1", is_error=True, **fields)
    program("claude", [reply(answer, stderr="from stderr", logs=claude_log("s1", ("NOW", 100)))])
    (record,) = benchmark("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached, record.quality.value) == ("error", 0.5, 100, None)
    assert reason in record.error


def test_claude_run_with_a_failing_exit_code_keeps_its_cost_and_tokens(program, benchmark):
    program("claude", [reply(claude_answer("s1"), exit=1, logs=claude_log("s1", ("NOW", 100)))])
    (record,) = benchmark("claude-code")
    assert (record.status, record.cost_usd, record.tokens.input_uncached, record.quality.value) == ("error", 0.5, 100, None)
    assert record.error


def test_claude_failures_are_errors_and_later_runs_go_on(program, benchmark):
    good = reply(claude_answer("s3"), logs=claude_log("s3", ("NOW", 100)))
    program("claude", [reply(claude_answer("s1"), exit=1), reply("not JSON"), reply("[]"), good])
    assert [r.status for r in benchmark("claude-code", runs=4)] == ["error", "error", "error", "ok"]


def test_missing_cwd_is_an_error_though_the_program_works(program, benchmark, tmp_path):
    program("claude", [reply(claude_answer("s1"))])
    (record,) = benchmark("claude-code", cwd=str(tmp_path / "gone"))
    assert record.status == "error" and record.error


def test_text_before_the_prompt_puts_files_first(program, benchmark, tmp_path):
    (tmp_path / "rules.md").write_text("THE FILE", encoding="utf-8")
    calls = program("claude", [reply(claude_answer("s1"))])
    benchmark("claude-code", prereq_files=["rules.md"], prefix_text="THE PREFIX")
    stdin = calls()[0]["stdin"]
    assert -1 < stdin.find("THE FILE") < stdin.find("THE PREFIX") < stdin.find("THE PROMPT")


def test_system_prompt_mode_gives_the_text_in_a_temporary_file_and_the_prompt_alone(program, benchmark, tmp_path):
    (tmp_path / "one.md").write_text("FILE ONE", encoding="utf-8")
    (tmp_path / "two.md").write_text("FILE TWO", encoding="utf-8")
    calls = program("claude", [reply(claude_answer("s1"))])
    benchmark("claude-code", prereq_files=["one.md", "two.md"], prefix_text="THE PREFIX", warm_mode="system_prompt")
    (call,) = calls()
    assert call["stdin"].strip() == "THE PROMPT"
    text = call["file_text"]
    assert -1 < text.find("FILE ONE") < text.find("THE PREFIX") and -1 < text.find("FILE TWO") < text.find("THE PREFIX")
    assert not Path(call["file"]).exists()


@pytest.mark.parametrize("warm_mode", ["stateless", "fork"])
def test_other_modes_use_no_system_prompt_file(program, benchmark, warm_mode):
    calls = program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2"))])
    benchmark("claude-code", prefix_text="THE PREFIX", warm_mode=warm_mode)
    assert [call["file"] for call in calls()] == [None] * (2 if warm_mode == "fork" else 1)


@pytest.mark.parametrize("warm_mode", ["system_prompt", "fork"])
def test_mode_with_no_text_to_give_acts_as_stateless(program, benchmark, warm_mode):
    calls = program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2"))])
    benchmark("claude-code", warm_mode=warm_mode)
    (call,) = calls()
    assert call["file"] is None and "--resume" not in call["argv"] and "THE PROMPT" in call["stdin"]


def test_claude_forks_share_a_base_session_whose_tokens_and_cost_are_left_out(program, benchmark):
    replies = [reply(claude_answer("base", total_cost_usd=0.25), logs=claude_log("base", ("NOW", 9000)))]
    replies += [reply(claude_answer(s, total_cost_usd=cost), logs=claude_log(s, ("BASE_TIME", 9000), ("NOW", 100))) for s, cost in [("f1", 0.75), ("f2", 1.25)]]
    calls = program("claude", replies)
    records = benchmark("claude-code", runs=2, prefix_text="THE PREFIX", warm_mode="fork")
    assert [(r.status, r.tokens.input_uncached, r.turns) for r in records] == [("ok", 100, 1)] * 2
    assert [r.cost_usd for r in records] == pytest.approx([0.5, 1.0])
    base, *forks = calls()
    assert "--resume" not in base["argv"] and "THE PREFIX" in base["stdin"] + " ".join(base["argv"])
    assert len(forks) == 2
    for fork in forks:
        assert fork["argv"][fork["argv"].index("--resume") + 1] == "base" and "--fork-session" in fork["argv"]
        assert "THE PROMPT" in fork["stdin"]


def option(argv, name):
    """The values that follow an option, or None when it is absent."""
    if name not in argv:
        return None
    values = []
    for word in argv[argv.index(name) + 1 :]:
        if word.startswith("--"):
            break
        values += word.split(",")
    return values


def check_claude_arguments(argv, allowed_tools):
    assert option(argv, "--model") == [MODELS["claude-code"]]
    assert argv[argv.index("--tools") + 1] == ""
    assert "--no-session-persistence" not in argv and "--dangerously-skip-permissions" not in argv
    assert ("--strict-mcp-config" in argv) == (allowed_tools is None)
    if allowed_tools is None:
        assert "--allowedTools" not in argv
    else:
        assert sorted(option(argv, "--allowedTools")) == sorted(allowed_tools)
        assert option(argv, "--permission-mode") == ["dontAsk"]


@pytest.mark.parametrize("warm_mode", ["stateless", "system_prompt", "fork"])
@pytest.mark.parametrize("tool_mode, allowed", [("none", None), ("read_only_mcp", ["mcp__docs__read", "mcp__docs__list"])])
def test_claude_gets_only_the_tools_its_mode_allows_and_keeps_its_log(program, benchmark, warm_mode, tool_mode, allowed):
    calls = program("claude", [reply(claude_answer("s1")), reply(claude_answer("s2"))])
    tools = {"allowed_mcp_tools": ["docs/read", "docs/list"]} if allowed else {}
    benchmark("claude-code", prefix_text="x", warm_mode=warm_mode, tool_mode=tool_mode, **tools)
    *base, run = [call["argv"] for call in calls()]
    assert len(base) == (1 if warm_mode == "fork" else 0)
    for argv in base:
        check_claude_arguments(argv, None)
    check_claude_arguments(run, allowed)


def test_claude_fork_with_the_base_session_id_is_an_error(program, benchmark):
    program("claude", [reply(claude_answer("base")), reply(claude_answer("base"))])
    (record,) = benchmark("claude-code", prefix_text="x", warm_mode="fork")
    assert record.status == "error" and record.error


def test_claude_base_session_over_the_time_limit_makes_the_run_an_error(program, benchmark):
    calls = program("claude", [reply(sleep=25)])
    started = time.monotonic()
    (record,) = benchmark("claude-code", prefix_text="x", warm_mode="fork", timeout_s=1)
    assert time.monotonic() - started < 15
    assert record.status == "error" and record.error
    assert len(calls()) == 1


def test_failed_claude_base_session_makes_the_run_an_error_with_only_its_cost(program, benchmark):
    program("claude", [reply(claude_answer("base", is_error=True, total_cost_usd=0.25), logs=claude_log("base", ("NOW", 100)))])
    (record,) = benchmark("claude-code", prefix_text="x", warm_mode="fork")
    assert (record.status, record.cost_usd, record.tokens.input_uncached) == ("error", 0.25, 0)


# codex


def codex_answer(thread):
    messages = [{"type": "item.completed", "item": {"type": "agent_message", "text": text}} for text in ("one", "two")]
    return [{"type": "thread.started", "thread_id": thread}, messages[0], {"type": "item.completed", "item": {"type": "reasoning", "text": "x"}}, messages[1]]


def codex_log(thread, parent=None):
    usage = {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 5}
    info = {"last_token_usage": usage, "total_token_usage": usage, "model_context_window": 475000}
    lines = [
        {"type": "session_meta", "timestamp": "NOW", "payload": {"forked_from_id": parent} if parent else {}},
        {"type": "event_msg", "timestamp": "NOW", "payload": {"type": "token_count", "info": info}},
    ]
    return {f".codex/sessions/2026/12/22/rollout-{thread}.jsonl": "\n".join(json.dumps(line) for line in lines) + "\n"}


def test_codex_run_joins_its_messages_and_passes_effort(program, benchmark):
    answer = reply(codex_answer("t1"), logs=codex_log("t1"))
    answer["stdout"] = "a warning\n" + answer["stdout"]
    calls = program("codex", [answer])
    (record,) = benchmark("codex", effort="xhigh")
    assert (record.status, record.cost_usd, record.effort, record.quality.value) == ("ok", None, "xhigh", 1)
    assert (record.tokens.input_uncached, record.tokens.cache_read, record.context.window) == (60, 40, 475000)
    (call,) = calls()
    assert "exec" in call["argv"] and "--json" in call["argv"] and "THE PROMPT" in call["stdin"]
    assert any("xhigh" in word for word in call["argv"])


def test_codex_failure_or_missing_log_is_an_error(program, benchmark):
    program("codex", [reply(codex_answer("t1"), exit=1, logs=codex_log("t1")), reply(codex_answer("t2"))])
    assert [r.status for r in benchmark("codex", runs=2)] == ["error", "error"]


@pytest.mark.parametrize("thread, parent, status", [("fork", "base", "ok"), ("fork", "other", "error"), ("fork", None, "error"), ("base", "base", "error")])
def test_codex_fork_must_be_a_new_thread_from_the_base(program, benchmark, thread, parent, status):
    base = reply(codex_answer("base"), logs=codex_log("base"))
    calls = program("codex", [base, reply(codex_answer(thread), logs=codex_log(thread, parent))])
    (record,) = benchmark("codex", prefix_text="x", warm_mode="fork")
    assert record.status == status
    argv = calls()[1]["argv"]
    assert "fork" in argv and "base" in argv


# agy


def agy_answer(**result):
    usage = {"input_tokens": 100, "cache_read_tokens": 40, "output_tokens": 5}
    values = {"status": "SUCCESS", "response": "one\ntwo", "duration_seconds": 1.5, "num_turns": 1, "usage": usage} | result
    return [{"event": "init", "init": {"model": MODELS["agy"]}}, {"event": "result", "result": values}]


def test_agy_run_saves_its_stream_as_its_log(program, benchmark, tmp_path):
    calls = program("agy", [reply(agy_answer())])
    (record,) = benchmark("agy")
    assert (record.status, record.cost_usd, record.quality.value) == ("ok", None, 1)
    assert (record.tokens.input_uncached, record.tokens.cache_read) == (100, 40)
    assert Path(record.source_log).is_relative_to(tmp_path / "logs")
    message = json.loads(calls()[0]["stdin"])
    assert message["event"] == "user" and "THE PROMPT" in message["message"]["content"]


LARGE = "x" * 2_000_000  # more than a pipe holds, so a program that doesn't read it blocks the writer


@pytest.mark.parametrize(
    "behavior, prompt",
    [({"gap": 0.2}, "hi"), ({}, "hi"), ({"reads": False}, LARGE)],
    ids=["result printed alone", "result printed with an earlier line", "large prompt never read"],
)
def test_agy_is_stopped_as_soon_as_it_prints_its_result(program, benchmark, behavior, prompt):
    program("agy", [reply(agy_answer(), sleep=25, **behavior)])
    started = time.monotonic()
    (record,) = benchmark("agy", prompt=prompt)
    assert time.monotonic() - started < 15
    assert (record.status, record.quality.value) == ("ok", 1)


STEP = json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "state": "RUNNING"}})


@pytest.mark.parametrize(
    "behavior, prompt",
    [({}, "hi"), ({"reads": False}, LARGE), ({"partial": STEP[:20]}, "hi"), ({"repeats": STEP}, "hi")],
    ids=["silent", "large prompt never read", "stops partway through a line", "never stops printing"],
)
def test_agy_without_a_result_is_stopped_at_its_time_limit(program, benchmark, behavior, prompt):
    program("agy", [reply(agy_answer()[:1], sleep=25, **behavior)])
    started = time.monotonic()
    (record,) = benchmark("agy", prompt=prompt, timeout_s=1)
    assert 1 <= time.monotonic() - started < 15
    assert record.status == "timed_out" and record.error


def test_agy_denied_actions_are_an_error_only_without_an_answer(program, benchmark):
    denied = [{"action": "mcp_read"}, {"action": "shell_run"}]
    program("agy", [reply(agy_answer(response=" ", denied_actions=denied)), reply(agy_answer(denied_actions=denied))])
    unanswered, answered = benchmark("agy", runs=2)
    assert (unanswered.status, answered.status) == ("error", "ok")
    assert "mcp_read" in unanswered.error and "shell_run" in unanswered.error


def test_agy_failure_gives_the_results_error(program, benchmark):
    program("agy", [reply(agy_answer(status="ERROR", error="bad model"))])
    (record,) = benchmark("agy")
    assert record.status == "error" and "bad model" in record.error


@pytest.mark.parametrize("answer", [agy_answer(status="ERROR"), agy_answer()[:1]], ids=["failed status", "no result"])
def test_agy_failure_without_a_reason_gives_the_last_lines_of_stderr(program, benchmark, answer):
    stderr = "\n".join(f"stderr line {n}" for n in range(1000, 1200))
    program("agy", [reply(answer, stderr=stderr)])
    (record,) = benchmark("agy")
    assert record.status == "error"
    assert "stderr line 1199" in record.error and "stderr line 1000" not in record.error


def test_raw_logs_are_never_overwritten(program, benchmark, tmp_path):
    program("agy", [reply(agy_answer()), reply(agy_answer(duration_seconds=9.5))])
    benchmark("agy")
    before = {path: path.read_bytes() for path in (tmp_path / "logs").rglob("*") if path.is_file()}
    benchmark("agy")
    assert before and {path: path.read_bytes() for path in before} == before


# All three


@pytest.mark.parametrize("harness, name", [("claude-code", "claude"), ("codex", "codex"), ("agy", "agy")])
def test_run_over_its_time_limit_is_stopped(program, benchmark, harness, name):
    program(name, [reply(sleep=25)])
    started = time.monotonic()
    (record,) = benchmark(harness, timeout_s=1)
    assert time.monotonic() - started < 15
    assert record.status == "timed_out" and record.error


@pytest.mark.parametrize("harness, name", [("claude-code", "claude"), ("codex", "codex"), ("agy", "agy")])
def test_very_large_time_limit_works(program, benchmark, harness, name):
    replies = {"claude": reply(claude_answer("s1")), "codex": reply(codex_answer("t1"), logs=codex_log("t1")), "agy": reply(agy_answer())}
    program(name, [replies[name]])
    (record,) = benchmark(harness, timeout_s=1e10)
    assert (record.status, record.error or None, record.quality.value) == ("ok", None, 1)


@pytest.mark.parametrize("harness, name", [("claude-code", "claude"), ("codex", "codex")])
def test_very_large_time_limit_works_for_a_fork_and_its_base_session(program, benchmark, harness, name):
    replies = {
        "claude": [reply(claude_answer(s), logs=claude_log(s, ("NOW", 100))) for s in ("base", "fork")],
        "codex": [reply(codex_answer("base"), logs=codex_log("base")), reply(codex_answer("fork"), logs=codex_log("fork", "base"))],
    }
    calls = program(name, replies[name])
    (record,) = benchmark(harness, prefix_text="x", warm_mode="fork", timeout_s=1e10)
    assert (record.status, record.error or None, len(calls())) == ("ok", None, 2)


def test_command_exits_0_when_every_run_is_ok(program, tmp_path, capsys):
    program("agy", [reply(agy_answer())])
    plan, output = tmp_path / "plan.json", tmp_path / "out" / "runs.jsonl"
    task = {"task_id": "t1", "prompt": "hi", "quality_measure": "probe"}
    variant = {"name": "A", "harness": "agy", "model": MODELS["agy"], "cwd": str(tmp_path)}
    plan.write_text(json.dumps({"name": "demo", "tasks": [task], "variants": [variant]}), encoding="utf-8")
    assert run_ab_benchmark_cli(["--plan", str(plan), "--output", str(output)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["plan"], result["total_runs"], result["ok_runs"], result["output"]) == ("demo", 1, 1, str(output))
    assert len(list(read_run_records(output))) == 1
    assert any((tmp_path / "out" / "logs").iterdir())
