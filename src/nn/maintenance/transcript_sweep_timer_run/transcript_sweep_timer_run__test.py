import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.maintenance.transcript_sweep_timer_run.transcript_sweep_timer_run import (
    MAX_FLAGS_POSTED,
    RECIPIENT,
    SENDER,
    TimerPaths,
    build_judge_entry,
    read_seen,
    run_transcript_sweep_timer_cli,
)

NOW = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)
IN_WINDOW = "2026-12-09T01:30:00.000Z"


def _call(call_id, command, msg_id):
    tool_use = {"type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": command}}
    usage = {"input_tokens": 10, "output_tokens": 10}
    return {"type": "assistant", "timestamp": IN_WINDOW, "message": {"id": msg_id, "model": "claude-opus-5-5", "usage": usage, "content": [tool_use]}}


def _error_result(call_id, text):
    return {
        "type": "user",
        "timestamp": IN_WINDOW,
        "message": {"content": [{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": True}]},
    }


def _home(tmp_path: Path, records) -> TimerPaths:
    folder = tmp_path / ".claude" / "projects" / f"-{str(tmp_path).strip('/').replace('/', '-')}-NN-worktrees-a"
    folder.mkdir(parents=True)
    (folder / "s.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")
    config = tmp_path / ".config" / "nn-agents" / "nn-agents.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"scratchpad_id": "PAD"}))
    return TimerPaths(home=tmp_path)


class _Runner:
    def __init__(self, returncode=0):
        self.calls = []
        self.returncode = returncode

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, self.returncode, stdout="{}", stderr="boom" if self.returncode else "")


def _run(paths, runner, argv=None, now=NOW, capsys=None):
    code = run_transcript_sweep_timer_cli(argv or [], paths=paths, now=now, run=runner)
    return code, json.loads(capsys.readouterr().out)


def test_clean_window_logs_a_run_and_posts_nothing(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert runner.calls == []
    assert len(paths.runs_log.read_text().splitlines()) == 1


def test_new_hard_stop_is_posted_once(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force origin main", "m1")])
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (1, "posted")
    argv = runner.calls[0]
    assert argv[argv.index("entry-post") + 1] == "PAD"
    assert argv[argv.index("--from") + 1] == SENDER and argv[argv.index("--to") + 1] == RECIPIENT
    assert "force-push" in argv[-1] and "judge them with Fable" in argv[-1]
    code, out = _run(paths, runner, now=NOW + timedelta(minutes=30), capsys=capsys)
    assert (code, out["output_state"], out["new_flags"]) == (0, "nothing_to_judge", [])
    assert len(runner.calls) == 1


def test_non_judge_flags_are_logged_not_posted(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "x", "m1"), _error_result("c1", "Error executing tool gdocs_read")])
    runner = _Runner()
    code, out = _run(paths, runner, capsys=capsys)
    assert (code, out["output_state"]) == (0, "nothing_to_judge")
    assert [f["kind"] for f in out["new_flags"]] == ["masked_error"]
    assert runner.calls == []


def test_failed_post_exits_2_and_retries_next_run(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force", "m1")])
    code, out = _run(paths, _Runner(returncode=2), capsys=capsys)
    assert (code, out["output_state"]) == (2, "error")
    assert "next run will retry" in out["reasons"][0] and "boom" in out["reasons"][0]
    runner = _Runner()
    code, out = _run(paths, runner, now=NOW + timedelta(minutes=5), capsys=capsys)
    assert (code, out["output_state"]) == (1, "posted")


def test_missing_config_is_a_post_failure(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force", "m1")])
    paths.config.unlink()
    code, out = _run(paths, _Runner(), capsys=capsys)
    assert code == 2 and "FileNotFoundError" in out["reasons"][0]


def test_dry_run_writes_and_posts_nothing(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "git push --force", "m1")])
    runner = _Runner()
    code, out = _run(paths, runner, argv=["--dry-run"], capsys=capsys)
    assert (code, out["output_state"], out["dry_run"]) == (1, "posted", True)
    assert any("post 1 new" in step for step in out["planned"])
    assert runner.calls == [] and not paths.runs_log.exists() and not paths.seen_file.exists()


def test_corrupt_seen_file_exits_2(tmp_path, capsys):
    paths = _home(tmp_path, [_call("c1", "ls", "m1")])
    paths.seen_file.parent.mkdir(parents=True)
    paths.seen_file.write_text("[]")
    code, out = _run(paths, _Runner(), capsys=capsys)
    assert code == 2 and "delete it to start fresh" in out["reasons"][0]


def test_read_seen_drops_old_entries(tmp_path):
    path = tmp_path / "seen.json"
    path.write_text(json.dumps({"old": (NOW - timedelta(hours=4)).isoformat(), "new": (NOW - timedelta(minutes=10)).isoformat()}))
    assert list(read_seen(path, NOW)) == ["new"]


def test_build_judge_entry_caps_listed_flags(tmp_path):
    flags = [{"kind": "hard_stop", "agent": "a", "time": "01:00Z", "what": "force-push", "excerpt": "x"}] * (MAX_FLAGS_POSTED + 2)
    body = build_judge_entry(flags, tmp_path / "log.jsonl")
    assert body.count("- hard_stop") == MAX_FLAGS_POSTED and "and 2 more" in body


def test_usage_error_exits_2():
    with pytest.raises(SystemExit) as exc:
        run_transcript_sweep_timer_cli(["--nope"])
    assert exc.value.code == 2
