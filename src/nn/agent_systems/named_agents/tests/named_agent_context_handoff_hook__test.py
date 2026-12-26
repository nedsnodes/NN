import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from nn.agent_systems.named_agents import named_agent_context_handoff_hook as hook
from nn.agent_systems.named_agents.named_agent_create import NAMED_AGENT_NAME_PATTERN

CODERS = ("trial_coder", "trial_test_coder", "trial_coder_2")


def assistant(tokens: int, sidechain: bool = False) -> str:
    usage = {"input_tokens": 2, "cache_read_input_tokens": tokens - 2 - 10, "cache_creation_input_tokens": 10, "output_tokens": 50}
    return json.dumps({"type": "assistant", "isSidechain": sidechain, "message": {"usage": usage}})


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "NN-worktrees" / "trial-manager").mkdir(parents=True)
    for name in ("trial-expert", "trial_expert", "trial_expert_2", *CODERS):
        (tmp_path / "NN-worktrees" / name).mkdir(parents=True)
    return tmp_path


def write_transcript(home: Path, *lines: str) -> Path:
    transcript = home / "session.jsonl"
    transcript.write_text("\n".join(lines) + "\n")
    return transcript


def run(home: Path, transcript: Path, project: str = "trial-manager", session: str = "s1") -> str:
    stdin = io.StringIO(json.dumps({"session_id": session, "transcript_path": str(transcript), "cwd": "/elsewhere"}))
    stdout = io.StringIO()
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / project)}
    assert hook.main(stdin, stdout, environ, home) == 0
    return stdout.getvalue()


def test_name_pattern_matches_named_agent_create():
    assert hook.NAMED_AGENT_NAME_PATTERN.pattern == NAMED_AGENT_NAME_PATTERN.pattern


def test_below_threshold_is_silent(home):
    assert run(home, write_transcript(home, assistant(320_000))) == ""


def test_past_threshold_reminds_once_per_session(home):
    transcript = write_transcript(home, assistant(100_000), assistant(363_572))
    reminder = json.loads(run(home, transcript))["hookSpecificOutput"]
    assert reminder["hookEventName"] == "UserPromptSubmit"
    assert "36% of the 1M window, past the 33%" in reminder["additionalContext"]
    assert "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park trial-manager nn-claude --hand-off" in reminder["additionalContext"]
    assert run(home, transcript) == ""
    assert run(home, transcript, session="s2") != ""


@pytest.mark.parametrize("expert", ["trial-expert", "trial_expert", "trial_expert_2"])
def test_expert_threshold_is_90_percent(home, expert):
    assert run(home, write_transcript(home, assistant(800_000)), project=expert) == ""
    assert "past the 90%" in run(home, write_transcript(home, assistant(910_000)), project=expert, session="s3")


@pytest.mark.parametrize("coder", CODERS)
def test_coder_threshold_is_50_percent(home, coder):
    assert run(home, write_transcript(home, assistant(490_000)), project=coder) == ""
    reminder = json.loads(run(home, write_transcript(home, assistant(520_000)), project=coder))["hookSpecificOutput"]["additionalContext"]
    assert "52%" in reminder and "50%" in reminder and "33%" not in reminder
    assert re.search(rf"named_agent_park {coder} \S+ --hand-off", reminder)


def test_sidechain_and_zero_usage_entries_are_skipped(home):
    zero = json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 0}}})
    transcript = write_transcript(home, assistant(100_000), assistant(500_000, sidechain=True), zero, '{"type":"user"}')
    assert run(home, transcript) == ""


@pytest.mark.parametrize("project_dir", ["forks/trial-manager", "NN-worktrees/agent_systems_manager-some-task", "NN-test"])
def test_outside_named_agent_worktrees_is_silent(home, project_dir):
    folder = home / project_dir
    folder.mkdir(parents=True)
    transcript = write_transcript(home, assistant(900_000))
    stdin = io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(transcript)}))
    stdout = io.StringIO()
    assert hook.main(stdin, stdout, {"CLAUDE_PROJECT_DIR": str(folder)}, home) == 0
    assert stdout.getvalue() == ""


def test_falls_back_to_cwd_without_project_dir_variable(home):
    transcript = write_transcript(home, assistant(400_000))
    stdin = io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(transcript), "cwd": str(home / "NN-worktrees" / "trial-manager")}))
    stdout = io.StringIO()
    hook.main(stdin, stdout, {}, home)
    assert "past the 33%" in stdout.getvalue()


def test_cut_first_line_of_the_tail_is_skipped(home, monkeypatch):
    last = assistant(400_000)
    monkeypatch.setattr(hook, "TRANSCRIPT_TAIL_BYTES", len(last) + 20)
    transcript = write_transcript(home, assistant(100_000), assistant(200_000), last)
    assert hook.context_tokens_or_none(transcript) == 400_000
    monkeypatch.setattr(hook, "TRANSCRIPT_TAIL_BYTES", len(last) - 5)
    assert hook.context_tokens_or_none(transcript) is None


@pytest.mark.parametrize(
    "stdin_text",
    ["not json", json.dumps({"session_id": "s1", "transcript_path": "/no/such/file.jsonl"}), json.dumps({"session_id": "s1"})],
)
def test_errors_fail_open(home, stdin_text):
    stdout = io.StringIO()
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / "trial-manager")}
    assert hook.main(io.StringIO(stdin_text), stdout, environ, home) == 0
    assert stdout.getvalue() == ""


def test_missing_transcript_is_silent_and_not_an_error(home):
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / "trial-manager")}
    stdout = io.StringIO()
    hook.main(io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(home / "none.jsonl")})), stdout, environ, home)
    assert stdout.getvalue() == ""
    assert not (home / ".local" / "state" / "nn-agents" / "context-handoff-hook" / "errors.log").exists()


def test_errors_are_logged(home):
    environ = {"CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / "trial-manager")}
    hook.main(io.StringIO(json.dumps({"session_id": "s1", "transcript_path": str(home)})), io.StringIO(), environ, home)
    log = home / ".local" / "state" / "nn-agents" / "context-handoff-hook" / "errors.log"
    assert "IsADirectoryError" in log.read_text()


def test_runs_as_a_stdlib_script_by_path(home):
    """The settings command runs the file by path, so it must import nothing from nn."""
    script = Path(hook.__file__)
    transcript = write_transcript(home, assistant(400_000))
    done = subprocess.run(
        [sys.executable, "-I", str(script)],
        check=False,
        input=json.dumps({"session_id": "s9", "transcript_path": str(transcript)}),
        capture_output=True,
        text=True,
        env={"HOME": str(home), "CLAUDE_PROJECT_DIR": str(home / "NN-worktrees" / "trial-manager")},
        timeout=30,
    )
    assert done.returncode == 0
    assert "past the 33%" in json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]


def test_settings_json_registers_the_hook():
    settings = json.loads((Path(__file__).parents[5] / ".claude" / "settings.json").read_text())
    commands = [h["command"] for group in settings["hooks"]["UserPromptSubmit"] for h in group["hooks"]]
    assert any("named_agent_context_handoff_hook.py" in command and command.endswith("|| true") for command in commands)


def test_settings_command_never_exits_2_when_the_script_is_missing(tmp_path):
    """Exit 2 from a UserPromptSubmit hook blocks the prompt, so a missing script must still exit 0."""
    settings = json.loads((Path(__file__).parents[5] / ".claude" / "settings.json").read_text())
    command = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    done = subprocess.run(
        ["bash", "-c", command],
        input="{}",
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={"HOME": str(tmp_path), "CLAUDE_PROJECT_DIR": str(tmp_path)},
    )
    assert done.returncode == 0


def test_a_broken_reminder_file_fails_open_and_keeps_the_sessions_reminder(home, monkeypatch):
    transcript = write_transcript(home, assistant(400_000))
    monkeypatch.setattr(hook, "REMINDER_FILE", home / "missing__prompt.md")
    assert run(home, transcript) == ""
    state = home / ".local" / "state" / "nn-agents" / "context-handoff-hook"
    assert "missing__prompt.md" in (state / "errors.log").read_text()
    monkeypatch.undo()
    assert "40% of the 1M window" in run(home, transcript)
