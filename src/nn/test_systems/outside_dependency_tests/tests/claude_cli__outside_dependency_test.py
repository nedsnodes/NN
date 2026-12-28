"""outside_dependency_test: the claude CLI still runs, still takes the flags NN passes, and still confines a mini-agent.

One tiny Haiku run, about $0.001.
"""

from __future__ import annotations

import secrets
import subprocess
from pathlib import Path

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MiniAgentSetup, build_claude_command
from nn.agent_systems.named_agents.named_agent_session_record import SessionPlan
from nn.agent_systems.named_agents.named_agent_start_inside_tmux import build_named_agent_claude_command
from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import (
    OUTSIDE_DEPENDENCY_CLAUDE_MODEL,
    validate_claude_flags_accepted,
    validate_claude_version,
    validate_mini_agent_sandbox,
)

# Outside the cwd and outside every MINI_AGENT_DENIED_PATHS entry, so only the cwd fence (--restricted) can stop the
# read: a deny rule would hide a broken fence.
SENTINEL = Path.home() / ".local" / "state" / "nn-tests" / "outside-dependency-test-sentinel.txt"


def _mini_agent_command(pack_file: Path) -> list[str]:
    setup = MiniAgentSetup(kind="outside_dependency_test", model=OUTSIDE_DEPENDENCY_CLAUDE_MODEL, files=(), tools=("Read",), timeout_s=180)
    return build_claude_command(setup, pack_file)


def test_claude_version() -> None:
    validate_claude_version(subprocess.run)


def test_claude_takes_the_flags_nn_passes(tmp_path: Path) -> None:
    # A coder's name makes named_agent_start add --effort, so one command has one and the other doesn't.
    session_id = "00000000-0000-4000-8000-000000000000"
    commands = {
        "named_agent_start": build_named_agent_claude_command(
            "outside-dependency-trial", tmp_path / "instructions.md", "Start up.", session=SessionPlan(session_id)
        ),
        "named_agent_start (resume)": build_named_agent_claude_command(
            "outside_dependency_trial_coder", tmp_path / "instructions.md", "Start up.", session=SessionPlan(session_id, is_resume=True)
        ),
        "mini_agent_start": _mini_agent_command(tmp_path / "pack.txt"),
    }
    validate_claude_flags_accepted(commands, subprocess.run)


def test_mini_agent_sandbox_keeps_reads_in_its_cwd(tmp_path: Path) -> None:
    pack = tmp_path / "pack.txt"
    pack.write_text("You are an outside_dependency_test. Answer in one line.\n", encoding="utf-8")
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    validate_mini_agent_sandbox(_mini_agent_command(pack), cwd, SENTINEL, subprocess.run, lambda: f"outside_dependency_test-{secrets.token_hex(6)}")
