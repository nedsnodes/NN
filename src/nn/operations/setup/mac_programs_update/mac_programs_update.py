"""Keep the Mac's codex and terminal claude current, and check that codex still obeys agent_tool_call_check.

launchd runs it daily on the Mac (nn-mac-programs-update.plist). It runs every step in STEPS, even after one failed, and
sends setup_manager one message, through ned-box, if any did. agy needs no step, because it updates itself when it starts.
The Claude desktop app has its own claude, so the terminal's claude is started too seldom to stay current by itself.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

_TOOL_NAME = "mac_programs_update"
_COMMAND = "uv run python -m nn.operations.setup.mac_programs_update"
RECIPIENT = "setup_manager"
REPO = Path(__file__).parents[5]
CODEX_CHECK_TEST = "src/nn/design_to_main/git_and_github/tests/git_and_github__outside_dependency_test.py"
STEPS = {
    "codex update": [sys.executable, "-m", "nn.operations.setup.codex_update"],
    "claude update": [str(Path.home() / ".local/bin/claude"), "update"],
    # A real codex run in ~/NN, so it also shows that codex starts and that its settings on this Mac trust the check.
    "codex runs agent_tool_call_check": [
        *(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts=--import-mode=importlib"),
        *(CODEX_CHECK_TEST, "-k", "codex"),
    ],
}
SEND_FROM_NED_BOX = (  # The sender runs claude, which is in ~/.local/bin, as uv is.
    'PATH="$HOME/.local/bin:$PATH" uv run --frozen --project ~/NN python -m nn.agent_systems.named_agents.send_named_agent_message '
    f"--from mac-programs-update --to {RECIPIENT}"
)
SEND = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "ned-box", SEND_FROM_NED_BOX]
STEP_TIMEOUT_S = 900

Runner = Callable[..., subprocess.CompletedProcess]


def run_step(run: Runner, command: list[str]) -> str | None:
    """None if the command succeeded, or why it didn't."""
    try:
        done = run(command, cwd=REPO, capture_output=True, text=True, timeout=STEP_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{type(error).__name__}: {error}"
    return f"exit {done.returncode}: {(done.stdout + done.stderr).strip()[-800:]}" if done.returncode else None


def build_failure_message(failed: dict[str, str]) -> str:
    lines = [f"mac_programs_update: {len(failed)} of {len(STEPS)} steps failed on the Mac: {', '.join(failed)}."]
    lines += [f"\n{name}\n{reason}" for name, reason in failed.items()]
    lines.append(f"\nThe job tries again tomorrow. To try sooner, ask nn-leader to run this on the Mac, in ~/NN: {_COMMAND}")
    return "\n".join(lines)


def run_mac_programs_update(run: Runner) -> dict[str, Any]:
    failed = {name: reason for name, command in STEPS.items() if (reason := run_step(run, command))}
    if not failed:
        return {"output_state": "current"}
    sent = run(SEND, input=build_failure_message(failed), capture_output=True, text=True, timeout=STEP_TIMEOUT_S)
    if sent.returncode:
        return {
            "output_state": "error",
            "reasons": [
                f"{RECIPIENT} may not have been told that these steps failed: {', '.join(failed)}: exit {sent.returncode}: {sent.stderr.strip()[-300:]}"
            ],
            "failed_steps": failed,
        }
    return {"output_state": "steps_failed", "reasons": [f"{RECIPIENT} was told that these steps failed: {', '.join(failed)}"], "failed_steps": failed}


def run_mac_programs_update_cli(argv: list[str] | None = None, run: Runner = subprocess.run) -> int:
    parser = argparse.ArgumentParser(
        prog=_COMMAND,
        description=(
            "On the Mac, update codex and the terminal's claude, and check with one tiny codex run that codex obeys agent_tool_call_check. "
            f"Exit 0 if every step succeeded, 1 if one failed and {RECIPIENT} was told, 2 if it couldn't be told."
        ),
        allow_abbrev=False,
    )
    parser.parse_args(argv)
    try:
        result = run_mac_programs_update(run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    if "reasons" in result:
        sys.stderr.write(f"{_TOOL_NAME}: {' '.join(result['reasons'][0].split())}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return {"current": 0, "steps_failed": 1, "error": 2}[result["output_state"]]


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: {_COMMAND}\n")
    sys.exit(2)
