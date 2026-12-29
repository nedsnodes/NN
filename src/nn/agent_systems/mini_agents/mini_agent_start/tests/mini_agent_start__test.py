from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.agent_systems.mini_agents.mini_agent_start import mini_agent_start as mas
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MiniAgentStartError,
    build_claude_command,
    build_mini_agent_context_pack,
    build_mini_agent_inner_argv,
    build_mini_agent_start_parser,
    parse_mini_agent_answer,
    read_mini_agent_setup,
    run_mini_agent_job,
    run_mini_agent_start_cli,
)
from nn.common.tests.claude_output__common import claude_output


def _setup(tmp_path: Path, **over) -> Path:
    """over replaces values. None leaves the key out."""
    (tmp_path / "AGENTS.md").write_text("Always use worktrees.\n", encoding="utf-8")
    data = {"kind": "code-review", "model": "claude-sonnet-5-5", "files": ["AGENTS.md"], "tools": ["Read", "Grep"], "timeout_s": 60} | over
    path = tmp_path / "x__mini_agent_setup.json"
    path.write_text(json.dumps({key: value for key, value in data.items() if value is not None}), encoding="utf-8")
    return path


def _brief(tmp_path: Path, text: str = "Review this. Answer as JSON with output_state.") -> Path:
    path = tmp_path / "brief.md"
    path.write_text(text, encoding="utf-8")
    return path


class FakeRunner:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "", raises: Exception | None = None) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.stdout, self.returncode, self.stderr, self.raises = stdout, returncode, stderr, raises

    def __call__(self, cmd, **kwargs):
        self.calls.append((list(cmd), kwargs))
        if self.raises and cmd[0] in ("claude", "tmux"):
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, self.stderr)


def _run(
    tmp_path: Path, runner: FakeRunner, capsys, *extra: str, setup: Path | None = None, brief: Path | None = None, cwd: Path | None = None
) -> tuple[int, dict]:
    setup = setup or _setup(tmp_path)
    brief = brief or _brief(tmp_path)
    argv = [
        str(setup),
        "--brief-file",
        str(brief),
        "--answer-file",
        str(tmp_path / "answer.json"),
        "--base-dir",
        str(tmp_path),
        "--cwd",
        str(cwd or tmp_path),
        *extra,
    ]
    code = run_mini_agent_start_cli(
        argv,
        runner=runner,
        pack_dir=tmp_path / "packs",
        now=lambda: datetime(2026, 12, 8, 16, 0, 0),
        nonce=lambda: "a1b2c3",
    )
    captured = capsys.readouterr()
    return code, json.loads(captured.out) | {"_stderr": captured.err}


def test_pack_is_byte_stable_and_changes_with_its_files(tmp_path: Path) -> None:
    setup = read_mini_agent_setup(_setup(tmp_path))
    a, b = build_mini_agent_context_pack(setup, tmp_path), build_mini_agent_context_pack(setup, tmp_path)
    assert a == b and len(a.sha256) == 64 and "===== FILE: AGENTS.md =====" in a.text
    (tmp_path / "AGENTS.md").write_text("Changed.\n", encoding="utf-8")
    assert build_mini_agent_context_pack(setup, tmp_path).sha256 != a.sha256


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        *(({"kind": kind}, rf"(?<![\w-]){kind}(?![\w-])") for kind in ("page__test", "page_", "_page", "Code Review")),
        ({"model": ""}, "model must be"),
        ({"files": ["AGENTS.md", " "]}, "files"),
        ({"model": "--dangerously-skip-permissions"}, "must not start with '-'"),
        ({"tools": ["mcp__x__y"]}, "only reads"),
        ({"tools": ["Read", "Bash"]}, r"tools \['Bash'\] are refused"),
        ({"tools": ["Write"]}, "are refused"),
        ({"timeout_s": 0}, "timeout_s must be"),
        ({"effort": "hard"}, "effort must be one of"),
        ({"effort": ["high"]}, "effort must be one of"),
        ({"file": ["AGENTS.md"]}, r"unknown keys \['file'\]"),
        ({"files": ["/etc/passwd"]}, "must be a relative path inside --base-dir"),
        ({"files": ["../secrets.md"]}, "with no '..'"),
        ({"files": ["docs/../../x.md"]}, "with no '..'"),
    ],
)
def test_setup_rejects_bad_fields(tmp_path: Path, capsys, over: dict, needle: str) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, setup=_setup(tmp_path, **over))
    assert code == 2 and re.search(needle, out["reasons"][0]) and runner.calls == []


def test_setup_rejects_bad_json_and_missing_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(MiniAgentStartError, match="not valid JSON"):
        read_mini_agent_setup(bad)
    with pytest.raises(MiniAgentStartError, match="can't read setup"):
        read_mini_agent_setup(tmp_path / "missing.json")


def test_claude_command_passes_the_setups_effort_only_when_it_sets_one(tmp_path: Path) -> None:
    cmd = build_claude_command(read_mini_agent_setup(_setup(tmp_path, effort="high")), tmp_path / "p.txt")
    assert cmd[cmd.index("--effort") + 1] == "high"
    assert "--effort" not in build_claude_command(read_mini_agent_setup(_setup(tmp_path)), tmp_path / "p.txt")


def test_claude_command_is_isolated_and_preapproves_only_setup_tools(tmp_path: Path) -> None:
    cmd = build_claude_command(read_mini_agent_setup(_setup(tmp_path)), tmp_path / "p.txt")
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep" and cmd[cmd.index("--allowedTools") + 1] == "Read,Grep"
    assert {"--safe-mode", "--restricted", "--strict-mcp-config", "--no-session-persistence"} <= set(cmd)
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    # Keys and credentials stay unreadable even if --restricted's cwd fence changes: a reviewer reads PR text.
    denied = cmd[cmd.index("--disallowedTools") + 1].split(",")
    assert {
        "Read(~/.config/**)",
        "Grep(~/.config/**)",
        "Read(//root/**)",
        "Grep(//etc/**)",
        "Read(~/.ssh/**)",
        "Read(//proc/**)",
        "Grep(//proc/**)",
        "Read(//mnt/**)",
        "Grep(//mnt/**)",
        "Read(//media/**)",
        "Grep(//media/**)",
        "Read(//var/tmp/**)",
        "Grep(//var/tmp/**)",
        "Read(~/.claude/**)",
        "Read(~/.claude.json)",
    } <= set(denied)
    no_tools = build_claude_command(read_mini_agent_setup(_setup(tmp_path, tools=[])), tmp_path / "p.txt")
    assert no_tools[no_tools.index("--tools") + 1] == "" and "--allowedTools" not in no_tools
    assert no_tools[no_tools.index("--permission-mode") + 1] == "dontAsk" and "--safe-mode" in no_tools


def test_parse_answer_accepts_whole_json_or_last_fenced_block() -> None:
    assert parse_mini_agent_answer('{"output_state": "approve"}') == {"output_state": "approve"}
    text = 'Notes.\n```json\n{"output_state": "x"}\n```\nMore.\n```json\n{"output_state": "request_changes", "findings": []}\n```'
    assert parse_mini_agent_answer(text) == {"output_state": "request_changes", "findings": []}
    assert parse_mini_agent_answer('{"verdict": "ok"}') is None
    assert parse_mini_agent_answer("plain prose") is None


def test_parse_answer_skips_trailing_non_json_blocks_and_blank_states() -> None:
    text = 'Answer:\n```JSON\n{"output_state": "approve"}\n```\nExample fix:\n```python\nx = 1\n```'
    assert parse_mini_agent_answer(text) == {"output_state": "approve"}
    assert parse_mini_agent_answer('{"output_state": "  "}') is None
    assert parse_mini_agent_answer('```json\n{"output_state": ""}\n```') is None


@pytest.mark.parametrize(
    ("files", "cache_ttl", "callers_cache_ttl"),
    [(["AGENTS.md"], None, None), ([], None, None), (None, None, None), (["AGENTS.md"], None, "1h"), (["AGENTS.md"], "1h", "5m")],
    ids=["a file", "an empty list", "no files key", "the default cache_ttl", "a cache_ttl of 1h"],
)
def test_answered_writes_answer_file_and_feeds_brief_on_stdin(
    tmp_path: Path, capsys, monkeypatch, files: list[str] | None, cache_ttl: str | None, callers_cache_ttl: str | None
) -> None:
    monkeypatch.delenv("CLAUDE_CODE_PROMPT_CACHE_TTL", raising=False)
    if callers_cache_ttl:
        monkeypatch.setenv("CLAUDE_CODE_PROMPT_CACHE_TTL", callers_cache_ttl)
    runner = FakeRunner(stdout=claude_output('{"output_state": "approve", "findings": []}'))
    code, out = _run(tmp_path, runner, capsys, setup=_setup(tmp_path, kind="cold-read_2", files=files, cache_ttl=cache_ttl))
    assert (code, out["state"], out["output_state"]) == (0, "pass", "answered") and out["answer"]["output_state"] == "approve"
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))
    assert (saved["state"], saved["output_state"]) == ("pass", "answered")
    assert saved["pack_sha256"] == out["pack_sha256"] and saved["cache_read_input_tokens"] == 900
    [(cmd, kwargs)] = runner.calls  # it runs nothing beside claude, so it posts nothing
    assert cmd[0] == "claude" and kwargs["input"].startswith("Review this.")
    assert kwargs["env"]["CLAUDE_CODE_PROMPT_CACHE_TTL"] == (cache_ttl or "5m")
    pack_file = Path(cmd[cmd.index("--system-prompt-file") + 1])
    pack = pack_file.read_text(encoding="utf-8")
    assert ("Always use worktrees." in pack) is bool(files)


def test_answered_keeps_the_reply_text_before_the_json_block(tmp_path: Path, capsys) -> None:
    reply = '## Question 1\n[s1]\n- says hello\n\n```json\n{"output_state": "answered", "findings": []}\n```'
    code, out = _run(tmp_path, FakeRunner(stdout=claude_output(reply)), capsys)
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))
    assert code == 0 and out["answer"] == {"output_state": "answered", "findings": []}
    assert out["result"] == reply and saved["result"] == reply


def test_unparsed_answer_exits_2_and_keeps_raw_text(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, FakeRunner(stdout=claude_output("Looks fine to me.")), capsys)
    assert (code, out["state"], out["output_state"]) == (2, "no_answer", "unparsed_answer") and out["result"] == "Looks fine to me."
    assert "tighten the brief" in out["reasons"][0]
    assert out["_stderr"].startswith("mini_agent_start: unparsed_answer: ")


@pytest.mark.parametrize(
    ("runner", "state", "needle"),
    [
        (FakeRunner(raises=subprocess.TimeoutExpired("claude", 60)), "timed_out", "timed out after 60s"),
        (FakeRunner(raises=FileNotFoundError("claude")), "no_answer", "could not start claude"),
        (FakeRunner(stdout="not json", returncode=1, stderr="boom\nlast line"), "no_answer", "without JSON output: last line"),
        (FakeRunner(stdout=claude_output("API down", is_error=True, subtype="error_during_execution"), returncode=1), "no_answer", "claude reported an error"),
        (FakeRunner(stdout="[1, 2]", stderr="odd"), "no_answer", "JSON that is not an object (list): odd"),
        (FakeRunner(stdout='"just a string"'), "no_answer", "JSON that is not an object (str)"),
    ],
)
def test_claude_failures_exit_2_and_still_write_answer_file(tmp_path: Path, capsys, runner: FakeRunner, state: str, needle: str) -> None:
    code, out = _run(tmp_path, runner, capsys)
    assert (code, out["state"], out["output_state"]) == (2, state, "error") and needle in out["reasons"][0]
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))
    assert (saved["state"], saved["output_state"]) == (state, "error")
    assert out["_stderr"].startswith("mini_agent_start: ")


def test_bad_inputs_exit_2_without_running_claude(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, brief=_brief(tmp_path, "   \n"))
    assert (code, out["state"], out["output_state"]) == (2, "no_answer", "error") and "is empty" in out["reasons"][0] and runner.calls == []
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))  # with --detach, a caller learns the result only from this file
    assert (saved["state"], saved["output_state"]) == ("no_answer", "error")
    code, out = _run(tmp_path, runner, capsys, setup=_setup(tmp_path, files=["missing.md"]))
    assert code == 2 and "can't read context-pack file" in out["reasons"][0] and runner.calls == []
    (tmp_path / "empty.md").write_text(" \n", encoding="utf-8")
    code, out = _run(tmp_path, runner, capsys, setup=_setup(tmp_path, files=["empty.md"]))
    assert code == 2 and "empty.md is empty; fill it or remove it from the setup" in out["reasons"][0] and runner.calls == []


def test_claude_json_with_bad_usage_and_result_types_does_not_crash(tmp_path: Path, capsys) -> None:
    out_text = json.dumps({"result": 5, "usage": "n/a", "is_error": False})
    code, out = _run(tmp_path, FakeRunner(stdout=out_text), capsys)
    assert (code, out["state"], out["output_state"]) == (2, "no_answer", "unparsed_answer") and out["input_tokens"] is None


def test_symlink_out_of_base_dir_is_refused(tmp_path: Path, capsys) -> None:
    base = tmp_path / "base"
    base.mkdir()
    (tmp_path / "secret.token").write_text("s3cret\n", encoding="utf-8")
    (base / "link.md").symlink_to(tmp_path / "secret.token")
    setup = read_mini_agent_setup(_setup(tmp_path, files=["link.md"]))
    with pytest.raises(MiniAgentStartError, match="outside --base-dir"):
        build_mini_agent_context_pack(setup, base)


def test_bad_cwd_is_reported_as_cwd_not_as_missing_claude(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    for extra in ((), ("--dry-run",), ("--detach",)):
        code, out = _run(tmp_path, runner, capsys, *extra, cwd=tmp_path / "nope")
        assert code == 2 and "--cwd" in out["reasons"][0] and "is not a folder" in out["reasons"][0] and runner.calls == []


@pytest.mark.parametrize("model", ["", "  ", "-x"])
def test_bad_model_override_is_a_usage_error(tmp_path: Path, capsys, model: str) -> None:
    runner = FakeRunner()
    with pytest.raises(SystemExit) as exc:
        _run(tmp_path, runner, capsys, f"--model={model}")
    assert exc.value.code == 2 and runner.calls == []
    assert "mini_agent_start: error: --model" in capsys.readouterr().err


def test_post_to_is_a_bad_argument_that_runs_nothing(tmp_path: Path, capsys) -> None:
    runner = FakeRunner(stdout=claude_output('{"output_state": "approve"}'))
    with pytest.raises(SystemExit) as exc:
        _run(tmp_path, runner, capsys, "--post-to", "DOC", "--post-account", "agy")
    assert exc.value.code == 2 and runner.calls == [] and capsys.readouterr().out == ""


def test_dry_run_writes_nothing_and_lists_planned_actions(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, "--dry-run")
    assert code == 0 and out["dry_run"] is True and out["changed"] is True and out["command"][0] == "claude"
    actions = out["planned_actions"]
    assert actions[0].startswith("write the context pack") and actions[2] == f"write the answer file {(tmp_path / 'answer.json').resolve()}"
    assert len(actions) == 3
    assert runner.calls == [] and not (tmp_path / "answer.json").exists() and not (tmp_path / "packs").exists()


def test_detach_starts_tmux_with_argv_tokens_and_a_random_session_suffix(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, "--detach")
    assert code == 0 and out["output_state"] == "started" and out["tmux_session"] == "mini-code-review-160000-a1b2c3"
    cmd, kwargs = runner.calls[0]
    assert cmd[:7] == ["tmux", "new-session", "-d", "-s", "mini-code-review-160000-a1b2c3", "-c", str(tmp_path.resolve())]
    assert cmd[8:10] == ["-m", "nn.agent_systems.mini_agents.mini_agent_start"] and "timeout" in kwargs
    inner = cmd[10:]
    assert "--detach" not in inner and f"--answer-file={(tmp_path / 'answer.json').resolve()}" in inner


def test_detach_dry_run_lists_the_tmux_start(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, "--detach", "--dry-run")
    assert code == 0 and out["changed"] is True and out["planned_actions"][0].startswith("start tmux session mini-code-review-160000-a1b2c3")
    assert runner.calls == [] and "--dry-run" not in out["command"]


def test_detach_inner_argv_round_trips_through_the_parser(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    _setup(tmp_path)
    _brief(tmp_path)
    parser = build_mini_agent_start_parser()
    outer = parser.parse_args(
        ["./x__mini_agent_setup.json", "--brief-file", "./brief.md", "--answer-file", "out/a.json", "--detach", "--model", "claude-haiku-5-5"]
    )
    inner = parser.parse_args(build_mini_agent_inner_argv(outer))
    expected = vars(outer) | {
        "setup": (tmp_path / "x__mini_agent_setup.json").resolve(),
        "brief_file": (tmp_path / "brief.md").resolve(),
        "answer_file": (tmp_path / "out" / "a.json").resolve(),
        "base_dir": outer.base_dir.resolve(),
        "cwd": outer.cwd.resolve(),
        "detach": False,
        "dry_run": False,
    }
    assert vars(inner) == expected


def test_parser_refuses_abbreviated_flags(capsys) -> None:
    with pytest.raises(SystemExit):
        build_mini_agent_start_parser().parse_args(["r.json", "--brief", "b", "--answer-file", "a", "--det"])


@pytest.mark.parametrize(
    ("runner", "needle"),
    [
        (FakeRunner(returncode=1, stderr="duplicate session"), "tmux new-session failed, so no job started: duplicate session"),
        (FakeRunner(raises=FileNotFoundError("tmux")), "install tmux (brew install tmux) or run this again without --detach"),
        (FakeRunner(raises=subprocess.TimeoutExpired("tmux", 30)), "tmux has-session -t =mini-code-review-160000-a1b2c3"),
    ],
)
def test_detach_reports_tmux_failures(tmp_path: Path, capsys, runner: FakeRunner, needle: str) -> None:
    code, out = _run(tmp_path, runner, capsys, "--detach")
    assert code == 2 and needle in out["reasons"][0]


def test_answer_file_write_failure_keeps_the_answer(tmp_path: Path, capsys, monkeypatch) -> None:
    def fail(path: Path, text: str) -> None:
        if path.name == "answer.json":
            raise PermissionError("read-only folder")
        return real(path, text)

    real = mas._write_mini_agent_file_atomically
    monkeypatch.setattr(mas, "_write_mini_agent_file_atomically", fail)
    runner = FakeRunner(stdout=claude_output('{"output_state": "approve"}'))
    code, out = _run(tmp_path, runner, capsys)
    assert (code, out["state"], out["output_state"]) == (2, "no_answer", "error") and out["job_output_state"] == "answered"
    assert out["answer"] == {"output_state": "approve"} and out["cost_usd"] == 0.02 and "answer_file" not in out
    assert "could not write answer file" in out["reasons"][0] and "save it from here" in out["reasons"][0]


def test_atomic_write_removes_its_temp_file_on_failure(tmp_path: Path, monkeypatch) -> None:
    def boom(src, dst) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(mas.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        mas._write_mini_agent_file_atomically(tmp_path / "a.json", "{}")
    assert list(tmp_path.iterdir()) == []


def test_every_stderr_line_starts_with_the_tool_name(tmp_path: Path, capsys) -> None:
    runner = FakeRunner(stdout="not json", returncode=1, stderr="first\nsecond")
    code, out = _run(tmp_path, runner, capsys, brief=_brief(tmp_path, "x"), setup=_setup(tmp_path, kind="multi"))
    assert code == 2
    for line in out["_stderr"].splitlines():
        assert line.startswith("mini_agent_start: ")
    code, out = _run(tmp_path, FakeRunner(), capsys, setup=_setup(tmp_path, files=["no\nsuch.md"]))
    assert code == 2 and out["_stderr"].count("\n") == 1 and out["_stderr"].startswith("mini_agent_start: error: ")


def test_model_override_and_github_tokens_scrubbed(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("KEEP_ME", "1")
    runner = FakeRunner(stdout=claude_output('{"output_state": "approve"}'))
    code, out = _run(tmp_path, runner, capsys, "--model", "claude-haiku-5-5")
    cmd, kwargs = runner.calls[0]
    assert code == 0 and cmd[cmd.index("--model") + 1] == "claude-haiku-5-5" and out["model"] == "claude-haiku-5-5"
    assert "GH_TOKEN" not in kwargs["env"] and kwargs["env"]["KEEP_ME"] == "1"


def test_a_broken_pack_prompt_file_is_a_start_error_naming_it(tmp_path: Path, monkeypatch) -> None:
    setup = read_mini_agent_setup(_setup(tmp_path))
    monkeypatch.setattr(mas, "MINI_AGENT_START_PROMPT_FILE", tmp_path / "missing__prompt.md")
    with pytest.raises(MiniAgentStartError, match="missing__prompt.md"):
        build_mini_agent_context_pack(setup, tmp_path)


RUN_LOG_FOLDER = Path(".local/state/NN_logs/agent_systems/mini_agent_runs")
RUN_LOG_USAGE = {"input_tokens": 5, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 70, "output_tokens": 40}
RUN_LOG_RESULT_FIELDS = {"kind", "model", "pack_sha256", "cost_usd", *RUN_LOG_USAGE, "output_state"}
RUN_LOG_FIELDS = RUN_LOG_RESULT_FIELDS | {"at", "effort", "seconds", "program", "run", "session", "started_by", "checkout"}


@pytest.fixture
def run_log_home(tmp_path: Path, monkeypatch) -> Path:
    """An empty HOME, with the log of the runs turned on."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    return home


def _run_job(tmp_path: Path, runner: FakeRunner) -> dict:
    setup = read_mini_agent_setup(_setup(tmp_path, effort="high"))
    pack = build_mini_agent_context_pack(setup, tmp_path)
    return run_mini_agent_job(setup, pack, "Review this.", cwd=tmp_path, pack_dir=tmp_path / "packs", runner=runner)


def test_each_run_appends_a_line_to_the_log_of_its_UTC_day(tmp_path: Path, run_log_home: Path, monkeypatch) -> None:
    monkeypatch.setenv("NN_PROGRAM_RUN", "run-1 trial_program")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-1")
    monkeypatch.setenv("NN_AGENT_NAME", "trial_manager")
    runners = [
        FakeRunner(stdout=claude_output('{"output_state": "approve"}', total_cost_usd=0.37, usage=RUN_LOG_USAGE)),
        FakeRunner(stdout="not json", returncode=1, stderr="boom"),
        FakeRunner(raises=subprocess.TimeoutExpired("claude", 60)),
    ]
    started = datetime.now(UTC).replace(microsecond=0)  # the log has whole seconds
    results = [_run_job(tmp_path, runner) for runner in runners]
    ended = datetime.now(UTC)

    files = sorted((run_log_home / RUN_LOG_FOLDER).iterdir())  # two files only if midnight passes
    logged = [(file.name, json.loads(line)) for file in files for line in file.read_text(encoding="utf-8").splitlines()]
    lines = [line for _, line in logged]
    assert [line["output_state"] for line in lines] == ["answered", "error", "error"]
    for (file_name, line), result in zip(logged, results, strict=True):
        assert set(line) == RUN_LOG_FIELDS
        assert {name: line[name] for name in RUN_LOG_RESULT_FIELDS} == {name: result.get(name) for name in RUN_LOG_RESULT_FIELDS}
        at = datetime.strptime(line["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        assert started <= at <= ended and file_name == f"{at.date()}.jsonl"
        assert line["seconds"] >= 0 and line["seconds"] == round(line["seconds"], 1)
        assert (line["run"], line["session"], line["started_by"]) == ("run-1", "session-1", "trial_manager")
        assert line["checkout"] == str(Path(__file__).resolve().parents[6])
    pack = build_mini_agent_context_pack(read_mini_agent_setup(_setup(tmp_path)), tmp_path)
    expected = RUN_LOG_USAGE | {"cost_usd": 0.37, "effort": "high", "pack_sha256": hashlib.sha256(pack.text.encode()).hexdigest()}
    assert {name: lines[0][name] for name in expected} == expected


@pytest.mark.parametrize("log", ["a file is in the folder's place", "PYTEST_VERSION is set"])
def test_a_run_without_a_log_line_returns_the_same_result(tmp_path: Path, run_log_home: Path, monkeypatch, capsys, log: str) -> None:
    runner = FakeRunner(stdout=claude_output('{"output_state": "approve", "findings": []}'))
    if log == "PYTEST_VERSION is set":
        monkeypatch.setenv("PYTEST_VERSION", "9")
        stderr_lines = 0
    else:
        (run_log_home / RUN_LOG_FOLDER).parent.mkdir(parents=True)
        (run_log_home / RUN_LOG_FOLDER).write_text("", encoding="utf-8")
        stderr_lines = 1
    result = _run_job(tmp_path, runner)
    assert (result["state"], result["output_state"], result["answer"]) == ("pass", "answered", {"output_state": "approve", "findings": []})
    assert len(capsys.readouterr().err.splitlines()) == stderr_lines
    if log == "PYTEST_VERSION is set":
        assert list(run_log_home.iterdir()) == []
