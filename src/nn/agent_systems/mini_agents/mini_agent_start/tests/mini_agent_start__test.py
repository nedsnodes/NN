from __future__ import annotations

import errno
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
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
    run_job_in_empty_folder,
    run_mini_agent_job,
    run_mini_agent_start_cli,
)
from nn.common.installation_settings__common import PRIVATE_PROJECTS_FOLDERS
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
    tmp_path: Path,
    runner: Callable[..., subprocess.CompletedProcess],
    capsys,
    *extra: str,
    setup: Path | None = None,
    brief: Path | None = None,
    cwd: Path | None = None,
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
    in_home = ("~/.config/**", "~/.ssh/**", "~/.claude/**", "~/.claude.json", "~/.local/share/**")
    elsewhere = ("//root/**", "//etc/**", "//proc/**", "//mnt/**", "//media/**", "//var/tmp/**")
    private_projects = tuple(f"/{folder}/**" for folder in PRIVATE_PROJECTS_FOLDERS)  # two slashes, as in //etc/nn/**
    denied = cmd[cmd.index("--disallowedTools") + 1].split(",")
    assert sorted(denied) == sorted(f"{tool}({path})" for tool in ("Read", "Grep") for path in in_home + elsewhere + private_projects)
    no_tools = build_claude_command(read_mini_agent_setup(_setup(tmp_path, tools=[])), tmp_path / "p.txt")
    assert no_tools[no_tools.index("--tools") + 1] == "" and not {"--allowedTools", "--disallowedTools"} & set(no_tools)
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
    ("reply", "answer"),
    [
        ('I read it.\n\n{"output_state": "ok", "note": "a } and a \\" and a {"}\n\nThat is all.', {"output_state": "ok", "note": 'a } and a " and a {'}),
        ('First {"output_state": "draft"}, then {"output_state": "ok"}, as asked.', {"output_state": "ok"}),
        ('{"output_state": "ok"}, unlike {"output_state": " "} or {"verdict": "no"} or {this}.', {"output_state": "ok"}),
        ('The form {"output_state": ...} or {x} was asked for: {"output_state": "ok"}', {"output_state": "ok"}),
        ('Here: {"output_state": "ok", "checks": [{"output_state": "no"}]}', {"output_state": "ok", "checks": [{"output_state": "no"}]}),
        ('Here: {"checks": [{"output_state": "no"}], "last": {"output_state": "no"}}', None),
        ('Here: [{"output_state": "draft"}, {"output_state": "ok"}].', {"output_state": "ok"}),
        ('```json\n{"output_state": "ok"}\n```\nIt isn\'t {"output_state": "no"}.', {"output_state": "ok"}),
    ],
    ids=[
        "sentences around it",
        "the last of two",
        "unusable ones after it",
        "broken ones before it",
        "others in it",
        "only inside another",
        "in a list",
        "a block first",
    ],
)
def test_parse_answer_finds_an_object_between_sentences(reply: str, answer: dict | None) -> None:
    assert parse_mini_agent_answer(reply) == answer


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
    assert (saved["state"], saved["output_state"]) == ("pass", "answered") and "next" not in out and "next" not in saved
    assert saved["pack_sha256"] == out["pack_sha256"] and saved["cache_read_input_tokens"] == 900
    [(cmd, kwargs)] = runner.calls  # it runs nothing beside claude, so it posts nothing
    assert cmd[0] == "claude" and kwargs["input"].startswith("Review this.") and kwargs["timeout"] == 60  # the setup's timeout_s
    assert kwargs["env"]["CLAUDE_CODE_PROMPT_CACHE_TTL"] == (cache_ttl or "5m")
    pack_file = Path(cmd[cmd.index("--system-prompt-file") + 1])
    pack = pack_file.read_text(encoding="utf-8")
    assert ("Always use worktrees." in pack) is bool(files)


@pytest.mark.parametrize(
    ("before", "after"), [("```json\n", "\n```"), ("```\n", "\n```"), ("So: ", "\nThat is all.")], ids=["json block", "block", "sentences"]
)
def test_answered_keeps_the_reply_text_around_the_json_object(tmp_path: Path, capsys, before: str, after: str) -> None:
    reply = f'## Question 1\n[s1]\n- says hello\n\n{before}{{"output_state": "answered", "findings": []}}{after}'
    code, out = _run(tmp_path, FakeRunner(stdout=claude_output(reply)), capsys)
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))
    assert code == 0 and out["answer"] == saved["answer"] == {"output_state": "answered", "findings": []}
    assert out["result"] == reply and saved["result"] == reply


FAILED_WITHOUT_RESULT = {"type": "result", "subtype": "error_max_turns", "is_error": True, "errors": ["Out of turns", "Out of money"]}


ADVISES_ANOTHER_RUN = re.compile(r"\b(again|once more)\b", re.IGNORECASE)


def test_unparsed_answer_exits_2_and_keeps_raw_text(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, FakeRunner(stdout=claude_output("Looks fine to me.")), capsys)
    assert (code, out["state"], out["output_state"]) == (2, "step_malfunctioned", "unparsed_answer") and out["result"] == "Looks fine to me."
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))
    assert saved["result"] == "Looks fine to me."
    for output in (out, saved):  # only next advises another run, because reasons and stderr may reach a reader who can't see result
        assert re.search(r"\bresult\b", output["next"]) and re.search(r"\bonce\b", output["next"])
        assert any(reason.strip() for reason in output["reasons"]) and not ADVISES_ANOTHER_RUN.search(" ".join(output["reasons"]))
    assert out["_stderr"].startswith("mini_agent_start: unparsed_answer: ") and not ADVISES_ANOTHER_RUN.search(out["_stderr"])


@pytest.mark.parametrize(
    ("runner", "state", "needle"),
    [
        (FakeRunner(raises=subprocess.TimeoutExpired("claude", 60)), "timed_out", "timed out after 60s"),
        (FakeRunner(raises=FileNotFoundError("claude")), "step_malfunctioned", "could not start claude"),
        (FakeRunner(stdout="not json", returncode=1, stderr="boom\nlast line"), "step_malfunctioned", "last line"),
        (FakeRunner(stdout=claude_output("API down", is_error=True), returncode=1, stderr="A MERE NOTE"), "step_malfunctioned", "API down"),
        (FakeRunner(stdout=claude_output('{"output_state": "approve"}', is_error=True)), "step_malfunctioned", "approve"),  # it exits 0
        (FakeRunner(stdout=json.dumps(FAILED_WITHOUT_RESULT), returncode=1, stderr="A MERE NOTE"), "step_malfunctioned", "Out of turns; Out of money"),
        (FakeRunner(stdout=json.dumps(FAILED_WITHOUT_RESULT | {"result": " \n"}), returncode=1), "step_malfunctioned", "Out of turns; Out of money"),
        (FakeRunner(stdout="Segmentation fault", returncode=1), "step_malfunctioned", "Segmentation fault"),
        (FakeRunner(returncode=1), "step_malfunctioned", ""),  # claude says nothing at all
        (FakeRunner(stdout="[1, 2]", stderr="odd"), "step_malfunctioned", "odd"),
        (FakeRunner(stdout='"just a string"'), "step_malfunctioned", "just a string"),
    ],
)
def test_claude_failures_exit_2_and_still_write_answer_file(tmp_path: Path, capsys, runner: FakeRunner, state: str, needle: str) -> None:
    code, out = _run(tmp_path, runner, capsys)
    assert (code, out["state"], out["output_state"]) == (2, state, "error")
    [reason] = out["reasons"]
    assert needle in reason and reason.strip() and "A MERE NOTE" not in reason
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))
    assert (saved["state"], saved["output_state"]) == (state, "error") and "next" not in out and "next" not in saved
    assert out["_stderr"].startswith("mini_agent_start: ")


def test_bad_inputs_exit_2_without_running_claude(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()
    code, out = _run(tmp_path, runner, capsys, brief=_brief(tmp_path, "   \n"))
    assert (code, out["state"], out["output_state"]) == (2, "step_malfunctioned", "error") and "is empty" in out["reasons"][0] and runner.calls == []
    saved = json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))  # with --detach, a caller learns the result only from this file
    assert (saved["state"], saved["output_state"]) == ("step_malfunctioned", "error")
    code, out = _run(tmp_path, runner, capsys, setup=_setup(tmp_path, files=["missing.md"]))
    assert code == 2 and "can't read context-pack file" in out["reasons"][0] and runner.calls == []
    (tmp_path / "empty.md").write_text(" \n", encoding="utf-8")
    code, out = _run(tmp_path, runner, capsys, setup=_setup(tmp_path, files=["empty.md"]))
    assert code == 2 and "empty.md is empty; fill it or remove it from the setup" in out["reasons"][0] and runner.calls == []


def test_claude_json_with_bad_usage_and_result_types_does_not_crash(tmp_path: Path, capsys) -> None:
    out_text = json.dumps({"result": 5, "usage": "n/a", "is_error": False})
    code, out = _run(tmp_path, FakeRunner(stdout=out_text), capsys)
    assert (code, out["state"], out["output_state"]) == (2, "step_malfunctioned", "unparsed_answer") and out["input_tokens"] is None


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
    folder = tmp_path / "another folder"
    folder.mkdir()
    code, out = _run(tmp_path, runner, capsys, "--detach", cwd=folder)
    assert code == 0 and out["output_state"] == "started" and out["tmux_session"] == "mini-code-review-160000-a1b2c3"
    cmd, kwargs = runner.calls[0]
    assert cmd[:7] == ["tmux", "new-session", "-d", "-s", "mini-code-review-160000-a1b2c3", "-c", str(folder.resolve())]
    assert cmd[8:10] == ["-m", "nn.agent_systems.mini_agents.mini_agent_start"] and "timeout" in kwargs
    inner = cmd[10:]
    assert "--detach" not in inner and f"--answer-file={(tmp_path / 'answer.json').resolve()}" in inner

    claude = FakeRunner(stdout=claude_output('{"output_state": "approve"}'))
    assert run_mini_agent_start_cli(inner, runner=claude, pack_dir=tmp_path / "packs") == 0  # what tmux runs
    [(cmd, kwargs)] = claude.calls
    assert cmd[0] == "claude" and Path(kwargs["cwd"]) == folder.resolve()
    assert json.loads((tmp_path / "answer.json").read_text(encoding="utf-8"))["output_state"] == "answered"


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


def test_answer_file_write_failure_keeps_the_answer(tmp_path: Path, capsys) -> None:
    def runner(command: list[str], **_) -> subprocess.CompletedProcess:
        (tmp_path / "answer.json").mkdir()  # a folder is in the way when the answer is written
        return subprocess.CompletedProcess(command, 0, claude_output('{"output_state": "approve"}'), "")

    code, out = _run(tmp_path, runner, capsys)
    assert (code, out["state"], out["output_state"]) == (2, "step_malfunctioned", "error") and out["job_output_state"] == "answered"
    assert out["answer"] == {"output_state": "approve"} and out["cost_usd"] == 0.02 and "answer_file" not in out
    assert "could not write answer file" in out["reasons"][0] and "save it from here" in out["reasons"][0]


def test_every_stderr_line_starts_with_the_tool_name(tmp_path: Path, capsys) -> None:
    runner = FakeRunner(stdout="not json", returncode=1, stderr="first\nsecond")
    code, out = _run(tmp_path, runner, capsys, brief=_brief(tmp_path, "x"), setup=_setup(tmp_path, kind="multi"))
    assert code == 2
    for line in out["_stderr"].splitlines():
        assert line.startswith("mini_agent_start: ")
    code, out = _run(tmp_path, FakeRunner(), capsys, setup=_setup(tmp_path, files=["no\nsuch.md"]))
    assert code == 2 and out["_stderr"].count("\n") == 1 and out["_stderr"].startswith("mini_agent_start: error: ")


def test_model_override_and_github_tokens_scrubbed(tmp_path: Path, capsys, monkeypatch) -> None:
    tokens = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"}
    for name in tokens:
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("KEEP_ME", "1")
    runner = FakeRunner(stdout=claude_output('{"output_state": "approve"}'))
    code, out = _run(tmp_path, runner, capsys, "--model", "claude-haiku-5-5")
    cmd, kwargs = runner.calls[0]
    assert code == 0 and cmd[cmd.index("--model") + 1] == "claude-haiku-5-5" and out["model"] == "claude-haiku-5-5"
    assert not tokens & set(kwargs["env"]) and kwargs["env"]["KEEP_ME"] == "1"


def test_a_broken_pack_prompt_file_is_a_start_error_naming_it(tmp_path: Path, monkeypatch) -> None:
    setup = read_mini_agent_setup(_setup(tmp_path))
    monkeypatch.setattr(mas, "MINI_AGENT_START_PROMPT_FILE", tmp_path / "missing__prompt.md")
    with pytest.raises(MiniAgentStartError, match="missing__prompt.md"):
        build_mini_agent_context_pack(setup, tmp_path)


RUN_LOG_FOLDER = Path(".local/state/NN_logs/agent_systems/mini_agent_runs")
RUN_LOG_USAGE = {"input_tokens": 5, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 70, "output_tokens": 40}
RUN_LOG_RESULT_FIELDS = {"kind", "model", "pack_sha256", "cost_usd", *RUN_LOG_USAGE, "output_state"}
RUN_LOG_FIELDS = RUN_LOG_RESULT_FIELDS | {"at", "effort", "seconds", "program", "run", "session", "started_by", "checkout", "saved_request", "reply_end"}


@pytest.fixture
def run_log_home(tmp_path: Path, monkeypatch) -> Path:
    """An empty HOME, with the log of the runs turned on, on Linux, because on a Mac no request is saved."""
    monkeypatch.setattr(sys, "platform", "linux")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    return home


def _run_job(
    tmp_path: Path, runner: FakeRunner, *, shared_text: str = "Always use worktrees.\n", brief: str = "Review this.", cwd: Path | None = None, **over
) -> dict:
    """shared_text is the text of the one file in the pack."""
    setup = read_mini_agent_setup(_setup(tmp_path, **({"effort": "high"} | over)))
    (tmp_path / "AGENTS.md").write_text(shared_text, encoding="utf-8")
    pack = build_mini_agent_context_pack(setup, tmp_path)
    return run_mini_agent_job(setup, pack, brief, cwd=cwd or tmp_path, pack_dir=tmp_path / "packs", runner=runner)


def _logged(home: Path) -> list[tuple[str, dict]]:
    """Each line of the log, with the name of its file. There are two files only if midnight passes."""
    files = sorted((home / RUN_LOG_FOLDER).iterdir())
    return [(file.name, json.loads(line)) for file in files for line in file.read_text(encoding="utf-8").splitlines()]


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

    logged = _logged(run_log_home)
    lines = [line for _, line in logged]
    assert [line["output_state"] for line in lines] == ["answered", "error", "error"]
    for (file_name, line), result in zip(logged, results, strict=True):
        assert set(line) == RUN_LOG_FIELDS
        assert {name: line[name] for name in RUN_LOG_RESULT_FIELDS} == {name: result.get(name) for name in RUN_LOG_RESULT_FIELDS}
        at = datetime.strptime(line["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        assert started <= at <= ended and file_name == f"{at.date()}.jsonl"
        assert line["seconds"] >= 0 and line["seconds"] == round(line["seconds"], 1)
        assert (line["run"], line["session"], line["started_by"]) == ("run-1", "session-1", "trial_manager")
        assert line["checkout"] == str(Path(__file__).resolve().parents[6]) and line["reply_end"] is None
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


# --- the saved request and answer of each run


SAVED_REQUESTS = Path(".local/state/nn-agents/agent_temp_files_kept/mini_agent_requests")
SAVED_FIELDS = {"id", "setup", "pack", "brief", "answer", "reasons", "cwd", "cwd_commit", "cwd_has_uncommitted_changes"} | {
    "agent_binary", "agent_binary_version", "secrets_hidden"
}  # fmt: skip


class FakeClaude(FakeRunner):
    """Keeps the pack and the brief that it got, as bytes, and calls before_answer before it answers."""

    def __init__(self, reply: str = '{"output_state": "approve"}', *, before_answer: Callable[[], object] = lambda: None, **failure) -> None:
        super().__init__(**({"stdout": claude_output(reply)} | failure))
        self.before_answer = before_answer
        self.got: list[tuple[bytes, bytes]] = []

    def __call__(self, cmd, **kwargs):
        if cmd[0] == "claude":
            self.got.append((Path(cmd[cmd.index("--system-prompt-file") + 1]).read_bytes(), kwargs["input"].encode()))
            self.before_answer()
        return super().__call__(cmd, **kwargs)


def _sha256(text: bytes) -> str:
    return hashlib.sha256(text).hexdigest()


def _saved(home: Path) -> list[tuple[dict, Path]]:
    """Each line in runs.jsonl, with the folder of its day, oldest first."""
    folders = sorted((home / SAVED_REQUESTS).iterdir())
    return [(json.loads(line), folder) for folder in folders for line in (folder / "runs.jsonl").read_text(encoding="utf-8").splitlines()]


def _saved_text(folder: Path, sha256: str) -> bytes:
    return gzip.decompress((folder / "texts" / f"{sha256}.txt.gz").read_bytes())


def _git(folder: Path, *arguments: str) -> str:
    command = ["git", "-c", "user.name=trial", "-c", "user.email=trial@example.com", *arguments]
    return subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, text: str) -> str:
    (repo / "code.py").write_text(text, encoding="utf-8")
    _git(repo, "add", "code.py")
    _git(repo, "commit", "-q", "-m", "A change")
    return _git(repo, "rev-parse", "HEAD")


def test_the_request_and_the_answer_of_each_run_are_saved(tmp_path: Path, run_log_home: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    first_commit = _commit(repo, "x = 1\n")
    shared_text, brief, reply = (f"{start}: é 🙂\n\nThe end.\n" for start in ("The rules", "The task", "The reply"))
    reply += '```json\n{"output_state": "approve"}\n```\n'
    claude = FakeClaude(reply, before_answer=lambda: _commit(repo, "x = 2\n"))
    old_umask = os.umask(0o022)
    try:
        result = _run_job(tmp_path, claude, shared_text=shared_text, brief=brief, cwd=repo)
        [(line, folder)] = _saved(run_log_home)
        assert result["output_state"] == "answered" and set(line) == SAVED_FIELDS and re.fullmatch("[0-9a-f]{12}", line["id"])
        assert [logged["saved_request"] for _, logged in _logged(run_log_home)] == [f"{folder.name}/{line['id']}"]
        assert datetime.now(UTC).date() - datetime.strptime(folder.name, "%Y-%m-%d").date() <= timedelta(days=1)
        setup = {"kind": "code-review", "model": "claude-sonnet-5-5", "files": ["AGENTS.md"], "tools": ["Read", "Grep"], "timeout_s": 60}
        setup |= {"effort": "high", "cache_ttl": "5m"}
        assert {name: line["setup"].get(name) for name in setup} == setup
        [(pack_got, brief_got)] = claude.got
        assert shared_text.encode() in pack_got and (line["pack"], line["brief"]) == (_sha256(pack_got), _sha256(brief_got))
        assert (_saved_text(folder, line["pack"]), _saved_text(folder, line["brief"])) == (pack_got, brief_got)
        assert (line["answer"], line["reasons"], line["agent_binary"], line["secrets_hidden"]) == (reply, [], "claude", False)
        assert (Path(line["cwd"]), line["cwd_commit"], line["cwd_has_uncommitted_changes"]) == (repo, first_commit, False)

        claude.before_answer = lambda: None
        (repo / "code.py").write_text("x = 3\n", encoding="utf-8")
        _run_job(tmp_path, claude, shared_text=shared_text, brief="Another task.", cwd=repo)
        second = _saved(run_log_home)[1][0]
        assert second["id"] != line["id"] and second["pack"] == line["pack"] and second["brief"] != line["brief"]
        assert (second["cwd_commit"], second["cwd_has_uncommitted_changes"]) == (_git(repo, "rev-parse", "HEAD"), True)
        assert len({file.name for file in (run_log_home / SAVED_REQUESTS).glob("*/texts/*")}) == 3
        _run_job(tmp_path, claude, cwd=repo, tools=None)
        third = _saved(run_log_home)[2][0]
        assert (Path(third["cwd"]), third["cwd_commit"], third["cwd_has_uncommitted_changes"]) == (repo, None, None)
    finally:
        os.umask(old_umask)
    assert [cmd[0] for cmd, _ in claude.calls] == ["claude"] * 3
    saved = [run_log_home / SAVED_REQUESTS, *(run_log_home / SAVED_REQUESTS).rglob("*")]
    assert {(path.is_dir(), path.stat().st_mode & 0o777) for path in saved} == {(True, 0o700), (False, 0o600)}


def test_a_run_without_a_usable_answer_is_saved_too(tmp_path: Path, run_log_home: Path) -> None:
    fails = FakeClaude(stdout="not json", returncode=1, stderr="boom")
    times_out = FakeClaude(raises=subprocess.TimeoutExpired("claude", 60))
    unparsed = FakeClaude("Looks fine to me.\n")
    results = [_run_job(tmp_path, claude, brief=f"Task {number}") for number, claude in enumerate((fails, times_out, unparsed))]
    assert [result["output_state"] for result in results] == ["error", "error", "unparsed_answer"]
    assert any(reason.strip() for reason in results[2]["reasons"])
    assert "next" not in results[2] and not ADVISES_ANOTHER_RUN.search(json.dumps(results[2])), "it advises the calling program, which can't judge the reply"
    lines = _saved(run_log_home)
    for (line, folder), claude in zip(lines, (fails, times_out, unparsed), strict=True):
        assert [(_saved_text(folder, line["pack"]), _saved_text(folder, line["brief"]))] == claude.got
    assert [line["answer"] for line, _ in lines] == [None, None, "Looks fine to me.\n"]
    assert [line["reasons"] for line, _ in lines[:2]] == [result["reasons"] for result in results[:2]] and all(line["reasons"] for line, _ in lines[:2])


def test_the_log_keeps_the_end_of_a_reply_without_a_usable_answer(tmp_path: Path, run_log_home: Path) -> None:
    token = "ghp_" + "a1B2c3D4e5F6" * 3  # put together here, so that no Git hook takes it for a real one
    long_reply = " ".join(str(number) for number in range(1000)) + "\n"
    cut_token = f"Words, then {token} {'and more ' * 54}"  # the last 500 characters begin inside the token
    assert token not in cut_token[-500:] and token[-8:] in cut_token[-500:]
    for reply in ("Looks fine, é.\n", f"It has {token} in it.", long_reply, cut_token):
        assert _run_job(tmp_path, FakeClaude(reply))["output_state"] == "unparsed_answer"
    ends = [line["reply_end"] for _, line in _logged(run_log_home)]
    assert ends[:3] == ["Looks fine, é.\n", "It has [REDACTED] in it.", long_reply[-500:]]
    assert len(ends) == 4 and token[-8:] not in ends[3] and ends[3].endswith("and more " * 50)


@pytest.mark.parametrize("place", ["pack", "brief", "answer", "reasons"])
def test_a_secret_is_hidden_in_what_is_saved_and_nowhere_else(tmp_path: Path, run_log_home: Path, place: str) -> None:
    token = "ghp_" + "a1B2c3D4e5F6" * 3  # put together here, so that no Git hook takes it for a real one
    text = f"é, then {token} and more."
    claude = FakeClaude(stdout="not json", returncode=1, stderr=text) if place == "reasons" else FakeClaude(text if place == "answer" else "No secret.")
    texts = {"shared_text": text} if place == "pack" else {"brief": text} if place == "brief" else {}
    result = _run_job(tmp_path, claude, **texts)
    [(line, folder)] = _saved(run_log_home)
    [(pack_got, brief_got)] = claude.got
    given = {"pack": pack_got.decode(), "brief": brief_got.decode(), "answer": result.get("result"), "reasons": result["reasons"]}
    assert [name for name, value in given.items() if token in str(value)] == [place]  # claude and the caller get it as it is
    assert (line["pack"], line["brief"], line["secrets_hidden"]) == (_sha256(pack_got), _sha256(brief_got), True)
    saved = {name: _saved_text(folder, line[name]).decode() for name in ("pack", "brief")} | {name: line[name] for name in ("answer", "reasons")}
    assert saved[place] == json.loads(json.dumps(given[place]).replace(token, "[REDACTED]"))
    files = [file.read_bytes() for file in run_log_home.rglob("*") if file.is_file()]
    assert not any(token.encode() in (gzip.decompress(file) if file.startswith(b"\x1f\x8b") else file) for file in files)


@pytest.mark.parametrize("missing", ["the folder of all days", "the folder of the texts", "git"])
def test_a_run_that_cannot_be_saved_whole_returns_the_same_result(tmp_path: Path, run_log_home: Path, monkeypatch, capsys, missing: str) -> None:
    repo, folder, today = tmp_path / "repo", run_log_home / SAVED_REQUESTS, datetime.now(UTC).date()
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, "x = 1\n")
    if missing == "git":
        (tmp_path / "no programs").mkdir()
        monkeypatch.setenv("PATH", str(tmp_path / "no programs"))
        in_the_way = []
    else:
        in_the_way = [folder] if missing == "the folder of all days" else [folder / str(today + timedelta(days=days)) / "texts" for days in (0, 1)]
    for place in in_the_way:
        place.parent.mkdir(parents=True)
        place.write_text("", encoding="utf-8")
    claude = FakeClaude('{"output_state": "approve", "findings": []}')
    result = _run_job(tmp_path, claude, cwd=repo)
    assert (result["state"], result["output_state"], result["answer"]) == ("pass", "answered", {"output_state": "approve", "findings": []})
    assert len(capsys.readouterr().err.splitlines()) == 1
    [(_, logged)] = _logged(run_log_home)
    assert logged["output_state"] == "answered"
    if missing == "git":
        [(line, day)] = _saved(run_log_home)
        assert logged["saved_request"] == f"{day.name}/{line['id']}" and line["answer"] == result["result"]
        assert [(_saved_text(day, line["pack"]), _saved_text(day, line["brief"]))] == claude.got
    else:
        assert logged["saved_request"] is None


def test_on_a_mac_no_request_is_saved(tmp_path: Path, run_log_home: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    brief = "Review this, on a Mac."
    answered = _run_job(tmp_path, FakeClaude('{"output_state": "approve", "findings": []}'), brief=brief)
    failed = _run_job(tmp_path, FakeClaude(stdout="not json", returncode=1, stderr="boom"), brief=brief)
    assert (answered["state"], answered["output_state"], answered["answer"]) == ("pass", "answered", {"output_state": "approve", "findings": []})
    assert (failed["state"], failed["output_state"], failed.get("answer")) == ("step_malfunctioned", "error", None)
    assert capsys.readouterr().err == ""
    lines = [line for _, line in _logged(run_log_home)]
    assert [(set(line), line["output_state"], line["saved_request"]) for line in lines] == [(RUN_LOG_FIELDS, "answered", None), (RUN_LOG_FIELDS, "error", None)]
    paths = list(run_log_home.rglob("*"))
    assert not any(path.name == SAVED_REQUESTS.name for path in paths)
    files = [path.read_bytes() for path in paths if path.is_file()]
    assert not any(brief.encode() in (gzip.decompress(file) if file.startswith(b"\x1f\x8b") else file) for file in files)


FIVE_RUNS = """
import json, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup, run_mini_agent_job

sys.platform = "linux"
folder, briefs = Path(sys.argv[1]), sys.argv[2:]
setup = read_mini_agent_setup(folder / "x__mini_agent_setup.json")
pack = build_mini_agent_context_pack(setup, folder)

def run(brief):
    def claude(command, **options):
        (folder / "begun" / brief).touch()
        end = time.monotonic() + 40
        while len(list((folder / "begun").iterdir())) < 20:  # the runs of all four processes answer at the same moment
            assert time.monotonic() < end, "not all runs have begun"
            time.sleep(0.002)
        (folder / "got" / brief).write_text(options["input"], encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, json.dumps({"result": (folder / "replies" / brief).read_text(encoding="utf-8"), "is_error": False}), "")
    return run_mini_agent_job(setup, pack, brief, cwd=folder, pack_dir=folder / "packs", runner=claude)["output_state"]

with ThreadPoolExecutor(5) as pool:
    print(json.dumps(list(pool.map(run, briefs))))
"""


def test_runs_that_end_at_the_same_moment_are_each_saved_whole(tmp_path: Path, run_log_home: Path) -> None:
    """20 runs with the same pack, in four processes with five threads each."""
    _setup(tmp_path)
    for name in ("begun", "got", "replies"):
        (tmp_path / name).mkdir()
    briefs = [f"task_{number:02}" for number in range(20)]
    for brief in briefs:
        (tmp_path / "replies" / brief).write_text(f"{brief} é " * 20_000 + '\n```json\n{"output_state": "approve"}\n```', encoding="utf-8")
    commands = [[sys.executable, "-c", FIVE_RUNS, str(tmp_path), *briefs[first : first + 5]] for first in range(0, 20, 5)]
    processes = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for command in commands]
    printed = [process.communicate(timeout=60) for process in processes]
    assert printed == [('["answered", "answered", "answered", "answered", "answered"]\n', "")] * 4

    lines = _saved(run_log_home)
    assert len({line["id"] for line, _ in lines}) == len(lines) == 20
    assert sorted(logged["saved_request"] for _, logged in _logged(run_log_home)) == sorted(f"{folder.name}/{line['id']}" for line, folder in lines)
    expected = {_sha256((tmp_path / "got" / brief).read_bytes()): (tmp_path / "replies" / brief).read_text(encoding="utf-8") for brief in briefs}
    assert {line["brief"]: line["answer"] for line, _ in lines} == expected
    texts = {file.name: _sha256(gzip.decompress(file.read_bytes())) for file in (run_log_home / SAVED_REQUESTS).glob("*/texts/*")}
    assert len(texts) == 21 and all(name == f"{sha256}.txt.gz" for name, sha256 in texts.items())


# --- a job in an empty temporary folder of its own


@pytest.fixture
def temporary_folder(tmp_path: Path, monkeypatch) -> Path:
    """Python's temporary folder, empty."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _job_arguments(tmp_path: Path) -> tuple:
    setup = read_mini_agent_setup(_setup(tmp_path))
    return setup, build_mini_agent_context_pack(setup, tmp_path), "Review this."


def test_a_job_gets_an_empty_folder_of_its_own_that_is_deleted_afterwards(tmp_path: Path, temporary_folder: Path) -> None:
    arguments, packs = _job_arguments(tmp_path), tmp_path / "packs"
    calls = []

    def run_in_empty_folder() -> dict:
        return run_job_in_empty_folder(run_job, *arguments, pack_dir=packs, folder_prefix="page_read_")

    def run_job(*given, **options) -> dict:
        folder = options["cwd"]
        calls.append((given, options, list(folder.iterdir())))
        is_first = len(calls) == 1
        (folder / "a folder").mkdir()
        files = [folder / "a file", folder / "a folder" / "a file"]
        for file in files:
            file.write_text("TEXT", encoding="utf-8")
        if is_first:  # another job runs meanwhile
            assert run_in_empty_folder() == {"output_state": "answered", "answer": "of the second"}
            assert [file.read_text(encoding="utf-8") for file in files] == ["TEXT", "TEXT"] and list(temporary_folder.iterdir()) == [folder]
        return {"output_state": "answered", "answer": "of the first" if is_first else "of the second"}

    assert run_in_empty_folder() == {"output_state": "answered", "answer": "of the first"}
    assert list(temporary_folder.iterdir()) == [] and len(calls) == 2
    folders = [options["cwd"] for _, options, _ in calls]
    assert calls == [(arguments, {"cwd": folder, "pack_dir": packs}, []) for folder in folders] and folders[0] != folders[1]
    assert all(isinstance(folder, Path) and folder.parent == temporary_folder and folder.name.startswith("page_read_") for folder in folders)


@pytest.mark.parametrize("case", ["no folder can be made", "OSError", "ValueError", "a dict, and the folder stays", "ValueError, and the folder stays"])
def test_a_folder_problem_in_a_job_never_loses_its_answer_or_raises(tmp_path: Path, temporary_folder: Path, case: str) -> None:
    arguments, answered, mistake = _job_arguments(tmp_path), {"output_state": "answered", "answer": "yes"}, ValueError("a mistake")
    folders = []

    def run_job(*given, cwd: Path, **options) -> dict:
        folders.append(cwd)
        (cwd / "a file").write_text("TEXT", encoding="utf-8")
        if "the folder stays" in case:
            temporary_folder.chmod(0o500)
        if case == "OSError":
            raise OSError("the disk is full")
        if "ValueError" in case:
            raise mistake
        return answered

    def run_in_empty_folder() -> dict:
        return run_job_in_empty_folder(run_job, *arguments, pack_dir=tmp_path / "packs", folder_prefix="page_read_")

    if case == "no folder can be made":
        temporary_folder.rmdir()
    try:
        if "ValueError" in case:
            with pytest.raises(ValueError) as raised:
                run_in_empty_folder()
            assert raised.value is mistake
        elif case == "a dict, and the folder stays":
            assert run_in_empty_folder() == {"output_state": "answered", "answer": "yes"}
        else:
            result = run_in_empty_folder()
            [reason] = result["reasons"]
            assert (result["output_state"], result["state"]) == ("error", "step_malfunctioned") and isinstance(reason, str)
            assert ("the disk is full" if case == "OSError" else os.strerror(errno.ENOENT)) in reason
    finally:
        if temporary_folder.exists():
            temporary_folder.chmod(0o700)
    assert len(folders) == (case != "no folder can be made")
    if case != "no folder can be made":
        assert list(temporary_folder.iterdir()) == (folders if "the folder stays" in case else [])
