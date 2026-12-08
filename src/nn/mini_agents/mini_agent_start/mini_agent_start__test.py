from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from nn.mini_agents.mini_agent_start.mini_agent_start import (
    MiniAgentRecipeError,
    build_claude_command,
    build_mini_agent_context_pack,
    parse_mini_agent_answer,
    read_mini_agent_recipe,
    run_mini_agent_start_cli,
)


def _recipe(tmp_path: Path, **over) -> Path:
    (tmp_path / "AGENTS.md").write_text("Always use worktrees.\n", encoding="utf-8")
    data = {"kind": "code-review", "model": "claude-sonnet-5-5", "files": ["AGENTS.md"], "tools": ["Read", "Grep"], "timeout_s": 60} | over
    path = tmp_path / "x__mini_agent_recipe.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _brief(tmp_path: Path, text: str = "Review this. Answer as JSON with output_state.") -> Path:
    path = tmp_path / "brief.md"
    path.write_text(text, encoding="utf-8")
    return path


class FakeRunner:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "", raises: Exception | None = None, post_returncode: int = 0) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.stdout, self.returncode, self.stderr, self.raises, self.post_returncode = stdout, returncode, stderr, raises, post_returncode

    def __call__(self, cmd, **kwargs):
        self.calls.append((list(cmd), kwargs))
        if self.raises and cmd[0] == "claude":
            raise self.raises
        if "entry-post" in cmd:
            return subprocess.CompletedProcess(cmd, self.post_returncode, "", "auth expired")
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, self.stderr)


def _claude_out(result: str, **over) -> str:
    out = {
        "result": result,
        "is_error": False,
        "session_id": "s1",
        "total_cost_usd": 0.02,
        "num_turns": 1,
        "usage": {"input_tokens": 5, "cache_read_input_tokens": 900, "output_tokens": 40},
    }
    return json.dumps(out | over)


def _run(tmp_path: Path, runner: FakeRunner, capsys, *extra: str, recipe: Path | None = None, brief: Path | None = None) -> tuple[int, dict]:
    recipe = recipe or _recipe(tmp_path)
    brief = brief or _brief(tmp_path)
    argv = [
        str(recipe),
        "--brief-file",
        str(brief),
        "--answer-file",
        str(tmp_path / "answer.json"),
        "--base-dir",
        str(tmp_path),
        "--cwd",
        str(tmp_path),
        *extra,
    ]
    code = run_mini_agent_start_cli(
        argv, runner=runner, pack_dir=tmp_path / "packs", nn_gdocs_bin=tmp_path / "nn-gdocs", now=lambda: datetime(2026, 12, 8, 16, 0, 0)
    )
    captured = capsys.readouterr()
    return code, json.loads(captured.out) | {"_stderr": captured.err}


def test_pack_is_byte_stable_and_changes_with_its_files(tmp_path: Path) -> None:
    recipe = read_mini_agent_recipe(_recipe(tmp_path))
    a, b = build_mini_agent_context_pack(recipe, tmp_path), build_mini_agent_context_pack(recipe, tmp_path)
    assert a == b and len(a.sha256) == 64 and "===== FILE: AGENTS.md =====" in a.text
    (tmp_path / "AGENTS.md").write_text("Changed.\n", encoding="utf-8")
    assert build_mini_agent_context_pack(recipe, tmp_path).sha256 != a.sha256


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        ({"kind": "Code Review"}, "kind must be"),
        ({"model": ""}, "model must be"),
        ({"files": []}, "files must be"),
        ({"tools": ["mcp__x__y"]}, "unknown tools"),
        ({"timeout_s": 0}, "timeout_s must be"),
    ],
)
def test_recipe_rejects_bad_fields(tmp_path: Path, over: dict, needle: str) -> None:
    with pytest.raises(MiniAgentRecipeError, match=needle):
        read_mini_agent_recipe(_recipe(tmp_path, **over))


def test_recipe_rejects_bad_json_and_missing_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(MiniAgentRecipeError, match="not valid JSON"):
        read_mini_agent_recipe(bad)
    with pytest.raises(MiniAgentRecipeError, match="can't read recipe"):
        read_mini_agent_recipe(tmp_path / "missing.json")


def test_claude_command_preapproves_only_recipe_tools(tmp_path: Path) -> None:
    cmd = build_claude_command(read_mini_agent_recipe(_recipe(tmp_path)), tmp_path / "p.txt")
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep"
    assert cmd[cmd.index("--allowedTools") + 1 : cmd.index("--permission-mode")] == ["Read", "Grep"]
    assert "--strict-mcp-config" in cmd and "--no-session-persistence" in cmd
    no_tools = build_claude_command(read_mini_agent_recipe(_recipe(tmp_path, tools=[])), tmp_path / "p.txt")
    assert no_tools[no_tools.index("--tools") + 1] == "" and "--allowedTools" not in no_tools


def test_parse_answer_accepts_whole_json_or_last_fenced_block() -> None:
    assert parse_mini_agent_answer('{"output_state": "approve"}') == {"output_state": "approve"}
    text = 'Notes.\n```json\n{"output_state": "x"}\n```\nMore.\n```json\n{"output_state": "request_changes", "findings": []}\n```'
    assert parse_mini_agent_answer(text) == {"output_state": "request_changes", "findings": []}
    assert parse_mini_agent_answer('{"verdict": "ok"}') is None
    assert parse_mini_agent_answer("plain prose") is None


def test_answered_writes_answer_file_and_feeds_brief_on_stdin(tmp_path: Path, capsys) -> None:
    runner = FakeRunner(stdout=_claude_out('{"output_state": "approve", "findings": []}'))
    code, out = _run(tmp_path, runner, capsys)
    assert code == 0 and out["output_state"] == "answered" and out["answer"]["output_state"] == "approve"
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))
    assert saved["pack_sha256"] == out["pack_sha256"] and saved["cache_read_input_tokens"] == 900
    cmd, kwargs = runner.calls[0]
    assert kwargs["input"].startswith("Review this.")
    pack_file = Path(cmd[cmd.index("--system-prompt-file") + 1])
    assert pack_file.read_text(encoding="utf-8").startswith("You are a mini-agent of kind code-review.")


def test_unparsed_answer_exits_1_and_keeps_raw_text(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, FakeRunner(stdout=_claude_out("Looks fine to me.")), capsys)
    assert code == 1 and out["output_state"] == "unparsed_answer" and out["result"] == "Looks fine to me."
    assert "tighten the brief" in out["reasons"][0]


@pytest.mark.parametrize(
    ("runner", "needle"),
    [
        (FakeRunner(raises=subprocess.TimeoutExpired("claude", 60)), "timed out after 60s"),
        (FakeRunner(raises=FileNotFoundError("claude")), "could not start claude"),
        (FakeRunner(stdout="not json", returncode=1, stderr="boom\nlast line"), "without JSON output: last line"),
        (FakeRunner(stdout=_claude_out("API down", is_error=True, subtype="error_during_execution"), returncode=1), "claude reported an error"),
    ],
)
def test_claude_failures_exit_2_and_still_write_answer_file(tmp_path: Path, capsys, runner: FakeRunner, needle: str) -> None:
    code, out = _run(tmp_path, runner, capsys)
    assert code == 2 and out["output_state"] == "error" and needle in out["reasons"][0]
    assert json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))["output_state"] == "error"
    assert out["_stderr"].startswith("mini_agent_start: ")


def test_bad_inputs_exit_2_without_running_claude(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, brief=_brief(tmp_path, "   \n"))
    assert code == 2 and "is empty" in out["reasons"][0] and runner.calls == []
    code, out = _run(tmp_path, runner, capsys, recipe=_recipe(tmp_path, files=["missing.md"]))
    assert code == 2 and "can't read context-pack file" in out["reasons"][0] and runner.calls == []


def test_dry_run_writes_nothing(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, "--dry-run")
    assert code == 0 and out["dry_run"] is True and out["command"][0] == "claude"
    assert runner.calls == [] and not (tmp_path / "answer.json").exists() and not (tmp_path / "packs").exists()


def test_detach_starts_tmux_with_absolute_paths_and_no_detach_flag(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, "--detach")
    assert code == 0 and out["output_state"] == "started" and out["tmux_session"] == "mini-code-review-160000"
    cmd, _ = runner.calls[0]
    assert cmd[:6] == ["tmux", "new-session", "-d", "-s", "mini-code-review-160000", "-c"]
    inner = cmd[-1]
    assert "--detach" not in inner and str((tmp_path / "answer.json").resolve()) in inner and "nn.mini_agents.mini_agent_start" in inner


def test_detach_reports_tmux_failure(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, FakeRunner(returncode=1, stderr="duplicate session"), capsys, "--detach")
    assert code == 2 and "tmux new-session failed: duplicate session" in out["reasons"][0]


def test_post_to_posts_entry_and_warns_on_failure(tmp_path: Path, capsys) -> None:
    (tmp_path / "nn-gdocs").write_text("", encoding="utf-8")
    runner = FakeRunner(stdout=_claude_out('{"output_state": "approve"}'))
    code, out = _run(tmp_path, runner, capsys, "--post-to", "DOC", "--post-to-handles", "agy")
    post_cmd, _ = runner.calls[1]
    assert code == 0 and post_cmd[3:] == ["entry-post", "DOC", "--from", "mini-agent", "--to", "agy", post_cmd[-1]]
    assert "mini-agent code-review finished: answered" in post_cmd[-1] and "warnings" not in out
    code, out = _run(tmp_path, FakeRunner(stdout=_claude_out('{"output_state": "approve"}'), post_returncode=2), capsys, "--post-to", "DOC")
    assert code == 0 and "scratchpad post exited 2: auth expired" in out["warnings"][0]


def test_post_to_fires_on_input_errors_too(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, _out = _run(tmp_path, runner, capsys, "--post-to", "DOC", brief=_brief(tmp_path, " "))
    assert code == 2 and len(runner.calls) == 1 and "mini-agent unknown finished: error" in runner.calls[0][0][-1]
    assert json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))["output_state"] == "error"


def test_model_override_and_github_tokens_scrubbed(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("KEEP_ME", "1")
    runner = FakeRunner(stdout=_claude_out('{"output_state": "approve"}'))
    code, out = _run(tmp_path, runner, capsys, "--model", "claude-haiku-5-5")
    cmd, kwargs = runner.calls[0]
    assert code == 0 and cmd[cmd.index("--model") + 1] == "claude-haiku-5-5" and out["model"] == "claude-haiku-5-5"
    assert "GH_TOKEN" not in kwargs["env"] and kwargs["env"]["KEEP_ME"] == "1"
