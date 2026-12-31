"""Open nn-leader on this Mac if it is closed. launchd runs this, only when ned-box asks (nn-leader-open.plist).

The Mac's forced command (mac_request_from_ned_box_forced_command.py) starts the launchd job and waits for its answer.
A launchd job is used, not the ssh login itself, because Claude's sign-in is in the keychain of the user's desktop
session. launchd never runs the job twice at once, so two requests can't start two nn-leaders. The job ends only when
the new session's record exists, or after RECORD_WAIT_S, when its tmux session counts as open.

nn-leader is open if a running claude works in its worktree or has its name, wherever it was started (the desktop app
gives it another title), or if its tmux session or its park helper's exists. If that can't be told, nothing is started.

It takes no arguments. Its answer is one JSON line, printed and added to ANSWERS: output_state is opened, already_open or
not_opened, with bridge_session_id (its Remote Control session, or ""), reasons and the time. Exit 0 if nn-leader is
open, 1 if it was left closed on purpose, 2 if it couldn't be opened or the job couldn't tell.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_session_record import find_newest_session_transcript

AGENT = "nn-leader"
GITHUB_ACCOUNT = "nn-claude"
START_MODULE = "nn.agent_systems.named_agents.named_agent_start"
ANSWERS = Path(".local") / "state" / "nn-agents" / "nn-leader-open.jsonl"  # under the home folder; the forced command reads it
TMUX_SESSIONS = (AGENT, f"{AGENT}-park")
MAXIMUM_STARTS_PER_HOUR = 3  # one that crashes at once would otherwise start again with every message
COMMAND_TIMEOUT_S = 10
# named_agent_start may wait 30 seconds each for a git fetch and for gh, and then starts the agent anyway.
START_TIMEOUT_S = 75
RECORD_WAIT_S = 40

Runner = Callable[..., subprocess.CompletedProcess]


def is_running_claude(pid: str, run: Runner) -> bool:
    done = run(["/bin/ps", "-o", "command=", "-p", pid], capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S)
    return done.returncode == 0 and "claude" in done.stdout.lower()


def find_open_session(home: Path, run: Runner) -> dict[str, Any] | None:
    """Claude Code's record of a running nn-leader: one that is on Remote Control before one that isn't, and then the one started last.

    A folder or record that can't be read raises, so nothing is started."""
    worktree = (home / "NN-worktrees" / AGENT).resolve()
    found: list[dict[str, Any]] = []
    try:
        files = sorted((home / ".claude" / "sessions").iterdir())  # not glob, which shows an unreadable folder as an empty one
    except FileNotFoundError:
        files = []
    for file in files:
        if file.suffix != ".json" or not file.stem.isdigit() or not is_running_claude(file.stem, run):
            continue  # a crashed session leaves its record behind
        try:
            record = json.loads(file.read_text(encoding="utf-8"))
            in_worktree = Path(record["cwd"]).resolve().is_relative_to(worktree)
        except FileNotFoundError:  # it ended meanwhile
            continue
        if in_worktree or record.get("name") == AGENT:
            found.append(record)
    # At a hand-off, the old session can still be open when the new one starts.
    return max(found, key=lambda record: (bool(record.get("bridgeSessionId")), record.get("startedAt") or 0), default=None)


def find_open_tmux_session(run: Runner) -> str | None:
    for name in TMUX_SESSIONS:
        if run(["tmux", "has-session", "-t", f"={name}"], capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S).returncode == 0:
            return name
    return None


def count_starts_within_hour(answers: Path, now: datetime) -> int:
    try:
        lines = answers.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return 0
    records = [json.loads(line) for line in lines]
    return sum(record["start_tried"] and now - datetime.fromisoformat(record["time"]) < timedelta(hours=1) for record in records)


def build_start_command(home: Path) -> list[str]:
    """named_agent_start, with the dialog of nn-leader's newest session, since a session in the desktop app isn't recorded there."""
    transcript = find_newest_session_transcript(home / ".claude" / "projects", home / "NN-worktrees" / AGENT)
    follow = ["--previous_transcript", str(transcript)] if transcript else ["--fresh"]
    return [sys.executable, "-m", START_MODULE, AGENT, GITHUB_ACCOUNT, *follow]


def open_nn_leader(home: Path, run: Runner, now: Callable[[], datetime], sleep: Callable[[float], None]) -> dict[str, Any]:
    answer: dict[str, Any] = {"output_state": "not_opened", "bridge_session_id": "", "reasons": [], "start_tried": False}
    session = find_open_session(home, run)
    tmux_session = None if session else find_open_tmux_session(run)
    if session or tmux_session:
        bridge = str((session or {}).get("bridgeSessionId") or "")
        why = [] if bridge else [f"{AGENT} is open on the Mac but isn't on Remote Control" if session else f"the Mac's tmux session {tmux_session} is open"]
        return {**answer, "output_state": "already_open", "bridge_session_id": bridge, "reasons": why}
    if count_starts_within_hour(home / ANSWERS, now()) >= MAXIMUM_STARTS_PER_HOUR:
        reason = f"a start of {AGENT} was tried {MAXIMUM_STARTS_PER_HOUR} times within the last hour, and it isn't open. ~/{ANSWERS} on the Mac has the result of each try"
        return {**answer, "reasons": [reason]}
    answer["start_tried"] = True
    try:
        started = run(build_start_command(home), cwd=home / "NN", capture_output=True, text=True, timeout=START_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {**answer, "reasons": [f"named_agent_start took over {START_TIMEOUT_S} seconds, so {AGENT} may still open"]}
    if started.returncode != 0:
        return {**answer, "reasons": [f"named_agent_start exited {started.returncode}: {started.stderr.strip()[-500:]}"]}
    deadline = now() + timedelta(seconds=RECORD_WAIT_S)
    while now() < deadline:
        try:
            session = find_open_session(home, run)
        except Exception:  # noqa: BLE001 (a record that is being written, or a slow ps)
            session = None
        if session and session.get("bridgeSessionId"):
            return {**answer, "output_state": "opened", "bridge_session_id": str(session["bridgeSessionId"])}
        sleep(1)
    if session:
        return {**answer, "output_state": "opened", "reasons": [f"{AGENT} opened, but wasn't on Remote Control after {RECORD_WAIT_S} seconds"]}
    if find_open_tmux_session(run):
        reason = f"{AGENT}'s tmux session started, but Claude wasn't running in it after {RECORD_WAIT_S} seconds. See it with: tmux attach -t {AGENT}"
    else:
        reason = f"{AGENT} started and ended again within {RECORD_WAIT_S} seconds. Claude may not be signed in"
    return {**answer, "reasons": [reason]}


def add_answer(answers: Path, line: str) -> None:
    answers.parent.mkdir(parents=True, exist_ok=True)
    with answers.open("a", encoding="utf-8") as file:
        file.write(line + "\n")


def run_nn_leader_start_on_message(
    *,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    home = home or Path.home()
    exit_code = 2
    try:
        answer = open_nn_leader(home, run, now, sleep)
        exit_code = 0 if answer["output_state"] != "not_opened" else 2 if answer["start_tried"] else 1
    except Exception as error:  # noqa: BLE001 (the one top-level catch every NN tool has)
        reason = f"the job that opens {AGENT} failed ({type(error).__name__}: {error})"
        answer = {"output_state": "not_opened", "bridge_session_id": "", "reasons": [reason], "start_tried": False}
    line = json.dumps({**answer, "time": now().isoformat(timespec="microseconds")})
    print(line)
    try:
        add_answer(home / ANSWERS, line)
    except OSError as error:
        print(f"nn_leader_start_on_message: the answer couldn't be added to {home / ANSWERS} ({type(error).__name__})", file=sys.stderr)
        return 2
    return exit_code


if __name__ == "__main__":
    if sys.argv[1:] in (["--help"], ["-h"]):
        print(__doc__)
        sys.exit(0)
    if sys.argv[1:]:
        print("nn_leader_start_on_message: usage: nn_leader_start_on_message, with no arguments", file=sys.stderr)
        sys.exit(2)
    sys.exit(run_nn_leader_start_on_message())
