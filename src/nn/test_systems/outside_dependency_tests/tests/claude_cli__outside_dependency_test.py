"""outside_dependency_test: the claude CLI still runs, still takes the flags NN passes, still confines a mini-agent, still loads
NN's skills with a named agent's settings, and still hands on 9,000 characters from a hook whole.

Three tiny Haiku runs, together about $0.005.
"""

from __future__ import annotations

import json
import os
import secrets
import shlex
import subprocess
from collections.abc import Sequence
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentSetup, build_claude_command, build_mini_agent_env
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan
from nn.agent_systems.named_agents.named_agent_start_inputs import NamedAgentStartPaths
from nn.agent_systems.named_agents.named_agent_start_inside_tmux import exec_named_agent_claude
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OUTSIDE_DEPENDENCY_CLAUDE_MODEL,
    OUTSIDE_DEPENDENCY_CLAUDE_TIMEOUT_S,
    OUTSIDE_DEPENDENCY_CLAUDE_UNAVAILABLE_PATTERN,
    OutsideDependencyFailed,
    OutsideDependencyStepMalfunctioned,
    validate_claude_flags_accepted,
    validate_claude_version,
    validate_mini_agent_sandbox,
)

# Outside the cwd and outside every MINI_AGENT_DENIED_PATHS entry, so only the cwd fence (--restricted) can stop the
# read: a deny rule would hide a broken fence.
SENTINEL = Path.home() / ".local" / "state" / "nn-tests" / "outside-dependency-test-sentinel.txt"

CHECKOUT = Path(__file__).resolve().parents[5]


def _mini_agent_command(pack_file: Path) -> list[str]:
    setup = MiniAgentSetup(kind="outside_dependency_test", model=OUTSIDE_DEPENDENCY_CLAUDE_MODEL, files=(), tools=("Read",), timeout_s=180)
    return build_claude_command(setup, pack_file)


def _named_agent_command(name: str, folder: Path, *, is_resume: bool = False) -> list[str]:
    """The whole command line that named_agent_start gives claude for NAME, with every folder and file in folder, and without gh."""
    commands: list[list[str]] = []

    def no_program(command: Sequence[str], **_: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(command[0])

    paths = NamedAgentStartPaths(
        worktrees_folder=folder / "worktrees", instructions_folder=folder, github_token_folder=folder, claude_json=folder / "claude.json",
        nn_gdocs_bin_folder=folder / "bin", state_folder=folder / "state", claude_projects_folder=folder / "projects",
        transcript_links_folder=folder / "links", reader_report_settings=folder / "reader_report.json", github_app_folder=folder / "app",
        github_app_state_folder=folder / "app_state",
    )  # fmt: skip
    paths.instructions(name).write_text("Start up.\n", encoding="utf-8")
    paths.github_token("trial").write_text("not-a-token\n", encoding="utf-8")
    session = SessionPlan("00000000-0000-4000-8000-000000000000", is_resume=is_resume, is_without_prompt=True)
    exec_named_agent_claude(name, "trial", paths, {}, lambda _, command, __: commands.append(list(command)), no_program, session)
    return commands[0]


def test_claude_version() -> None:
    validate_claude_version(subprocess.run)


def test_claude_takes_the_flags_nn_passes(tmp_path: Path) -> None:
    # A coder's name makes named_agent_start add --effort, so one command has one and the other doesn't.
    commands = {
        "named_agent_start": _named_agent_command("outside_dependency_trial", tmp_path),
        "named_agent_start (resume)": _named_agent_command("outside_dependency_trial_coder", tmp_path, is_resume=True),
        "mini_agent_start": _mini_agent_command(tmp_path / "pack.txt"),
    }
    validate_claude_flags_accepted(commands, subprocess.run)


def test_mini_agent_sandbox_keeps_reads_in_its_cwd(tmp_path: Path) -> None:
    pack = tmp_path / "pack.txt"
    pack.write_text("You are an outside_dependency_test. Answer in one line.\n", encoding="utf-8")
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    validate_mini_agent_sandbox(_mini_agent_command(pack), cwd, SENTINEL, subprocess.run, lambda: f"outside_dependency_test-{secrets.token_hex(6)}")


def test_nn_skills_load_with_the_settings_of_a_named_agent(tmp_path: Path) -> None:
    """named_agent_start's --settings turns off skills that aren't NN's (agent_systems__contract, section 2). claude lists the skills it loaded before it calls the model."""
    named_agent_command = _named_agent_command("outside_dependency_trial", tmp_path)
    settings = named_agent_command[named_agent_command.index("--settings") + 1]
    command = [
        "claude", "-p", f"--model={OUTSIDE_DEPENDENCY_CLAUDE_MODEL}", "--settings", settings, "--no-session-persistence", "--output-format=stream-json", "--verbose",
    ]  # fmt: skip
    options = {"cwd": CHECKOUT, "env": build_mini_agent_env(dict(os.environ)), "timeout": OUTSIDE_DEPENDENCY_CLAUDE_TIMEOUT_S}
    try:
        completed = subprocess.run(command, input="Answer with only: OK", capture_output=True, text=True, check=False, **options)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyStepMalfunctioned(f"claude -p failed to finish: {type(error).__name__}") from None
    events = [json.loads(line) for line in completed.stdout.splitlines() if line.startswith("{")]
    loaded = next((event["skills"] for event in events if event.get("subtype") == "init" and "skills" in event), None)
    if loaded is None:
        said = (completed.stderr or completed.stdout)[-300:]
        is_unavailable = OUTSIDE_DEPENDENCY_CLAUDE_UNAVAILABLE_PATTERN.search(said)
        raise (OutsideDependencyStepMalfunctioned if is_unavailable else OutsideDependencyFailed)(f"claude -p listed no skills: {said}")
    expected = {file.parent.name for file in (CHECKOUT / ".claude" / "skills").glob("*/SKILL.md")}
    assert expected, "the checkout has no skills, so this test shows nothing"
    if missing := sorted(expected - set(loaded)):
        raise OutsideDependencyFailed(f"with the settings of a named agent, claude doesn't load these skills of NN: {', '.join(missing)}")


def test_claude_hands_on_9000_characters_from_a_hook_whole(tmp_path: Path) -> None:
    """NN's hook at a prompt hands on at most this many (agent_systems__contract, section 17). The model has no tools, so it knows only what arrives."""
    words = [secrets.token_hex(6) for _ in range(3)]
    first, middle, last = (f"The {place} word is {word}." for place, word in zip(("first", "middle", "last"), words, strict=True))
    half = (9_000 - len(middle)) // 2
    text = first.ljust(half, "-") + middle + last.rjust(9_000 - half - len(middle), "-")
    assert len(text) == 9_000
    output = tmp_path / "hook_output.json"
    output.write_text(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}), encoding="utf-8")
    hook = {"type": "command", "command": f"cat {shlex.quote(str(output))}"}
    command = [
        "claude", "-p", f"--model={OUTSIDE_DEPENDENCY_CLAUDE_MODEL}", "--tools=", "--setting-sources=", "--strict-mcp-config", "--no-session-persistence",
        "--output-format=json", f"--settings={json.dumps({'hooks': {'UserPromptSubmit': [{'hooks': [hook]}]}})}",
    ]  # fmt: skip
    prompt = "A hook added a text to this prompt, with a first, a middle and a last word. Answer with only these three words, and MISSING for each one that you don't see."
    options = {"cwd": tmp_path, "env": build_mini_agent_env(dict(os.environ)), "timeout": OUTSIDE_DEPENDENCY_CLAUDE_TIMEOUT_S}
    try:
        completed = subprocess.run(command, input=prompt, capture_output=True, text=True, check=False, **options)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyStepMalfunctioned(f"claude -p failed to finish: {type(error).__name__}") from None
    try:
        answer = json.loads(completed.stdout)
        result, is_error, status = str(answer.get("result", "")), answer.get("is_error"), answer.get("api_error_status")
    except (ValueError, AttributeError):
        result, is_error, status = (completed.stderr or completed.stdout)[-300:], True, None
    if is_error:
        is_unavailable = status == 429 or OUTSIDE_DEPENDENCY_CLAUDE_UNAVAILABLE_PATTERN.search(result)
        raise (OutsideDependencyStepMalfunctioned if is_unavailable else OutsideDependencyFailed)(f"claude -p answered with an error: {result[:300]}")
    if missing := [place for place, word in zip(("first", "middle", "last"), words, strict=True) if word not in result]:
        raise OutsideDependencyFailed(f"9,000 characters from a UserPromptSubmit hook didn't arrive whole: the {' and '.join(missing)} word is missing")
