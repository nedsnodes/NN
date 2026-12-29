"""On the Mac, tell the user when ned-box has stopped answering, because then no program on ned-box can.

It stays quiet when the reason may be the Mac's: it has no network, isn't at home, or has just woken up. At home means that the Mac uses the
same router as when ned-box last answered.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn import log_unusual_event
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output

TOOL_NAME = "ned_box_answer_check"
PROGRAM = f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}"
NED_BOX = "ned-box"
STATE_FILE = Path(".local/state/nn-agents/ned-box-answer-check.json")
TELL_AFTER = timedelta(minutes=15)
LONGEST_GAP = timedelta(minutes=8)  # launchd looks every 5 minutes; after a longer gap the Mac slept
# A shared connection of an agent could be a dead one, so this asks by itself.
ASK = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ControlPath=none", NED_BOX, "true"]
SSH_COULD_NOT_CONNECT = 255  # also when ned-box answered and refused the sign-in, which these words show
REFUSALS = ("Permission denied", "Host key verification failed")
COMMAND_TIMEOUT_S = 30
ALERT_STAYS_S = 240  # launchd starts no look while the alert stands, so it ends before the next one, which sees whether ned-box is back
ALERT_SCRIPT = f"on run argv\ndisplay alert (item 1 of argv) message (item 2 of argv) as critical giving up after {ALERT_STAYS_S}\nend run"
ALERT_TITLE = "ned-box doesn't answer"
TRIAL_TITLE = "Only a trial: ned-box is fine, and there is nothing to do. A real alert looks like this:"
ALERT_TEXT = """It last answered before {since}. Until it is back, NN's agents on it can't work.

Please go to ned-box and look at its power light.
1. If the light is off, press the power button once, and wait 3 minutes.
2. If it is on, ned-box may be running with its network down: check its network cable or Wi-Fi.
3. If it still doesn't answer, tell nn-leader in Claude what you see. Please don't switch ned-box off before nn-leader says so, because work may be running on it."""
EXIT_CODES = {"answers": 0, "not_judged": 0, "no_answer_yet": 0, "told": 0, "told_before": 0}

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class LookState:
    home_router: str | None = None  # its hardware address, when ned-box last answered
    last_look: str | None = None
    silent_since: str | None = None  # the first look of this row without an answer
    told: bool = False


def read_state(file: Path) -> LookState:
    try:
        return LookState(**json.loads(file.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return LookState()
    except (OSError, ValueError, TypeError) as error:  # a damaged file must not silence the alert for good
        log_unusual_event("f21eb0df695b9899ce98c6e204f31fca", "file_unusable", "The memory of the last looks can't be read, so it counts as empty", error)
        return LookState()


def write_state(file: Path, state: LookState) -> None:
    write_file_atomically(file, json.dumps(asdict(state)) + "\n", 0o600)


def hold_open(state: LookState, now: datetime) -> LookState:
    """So that the next look shows the alert again: the minutes in which this one stood there are no sleep of the Mac."""
    return replace(state, told=False, last_look=(now + timedelta(seconds=ALERT_STAYS_S)).isoformat())


def find_router(run: Runner) -> str | None:
    """The hardware address of the router that the Mac uses now, or None without a network. Its IP address is the same in many homes."""
    route = run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S, check=False)
    gateway = re.search(r"gateway: (\S+)", route.stdout)
    if not gateway:
        return None
    table = run(["arp", "-n", gateway[1]], capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S, check=False)
    address = re.search(r" at ([0-9a-f]+(?::[0-9a-f]+){5}) ", table.stdout, re.IGNORECASE)
    return address[1] if address else None


def does_ned_box_answer(run: Runner) -> bool:
    try:
        done = run(ASK, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        return False
    return done.returncode != SSH_COULD_NOT_CONNECT or any(refusal in done.stderr for refusal in REFUSALS)


def show_alert(since: datetime, run: Runner, title: str = ALERT_TITLE) -> bool:
    """Whether somebody clicked it. If nobody does, macOS takes it away after ALERT_STAYS_S."""
    text = ALERT_TEXT.format(since=f"{since.astimezone():%H:%M}")
    done = run(["osascript", "-e", ALERT_SCRIPT, title, text], capture_output=True, text=True, timeout=ALERT_STAYS_S + 60, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"the alert couldn't be shown: osascript exited {done.returncode}: {(done.stderr or '').strip()[-300:]}")
    return "gave up:true" not in (done.stdout or "")


def look(state: LookState, now: datetime, run: Runner) -> tuple[str, LookState]:
    """The output_state, and what to remember. An outage is told once, however often the Mac sleeps or leaves home meanwhile."""
    seen = replace(state, last_look=now.isoformat())
    if does_ned_box_answer(run):
        return "answers", LookState(home_router=find_router(run) or state.home_router, last_look=seen.last_look)
    router = find_router(run)
    if router is None or router != state.home_router:
        return "not_judged", replace(seen, silent_since=None)
    if state.told:
        return "told_before", seen
    has_slept = state.last_look is None or now - datetime.fromisoformat(state.last_look) > LONGEST_GAP
    if has_slept or state.silent_since is None:
        return "no_answer_yet", replace(seen, silent_since=now.isoformat())
    if now - datetime.fromisoformat(state.silent_since) < TELL_AFTER:
        return "no_answer_yet", seen
    return "told", replace(seen, told=True)


def run_ned_box_answer_check(file: Path, now: datetime, run: Runner, dry_run: bool) -> dict[str, Any]:
    output_state, state = look(read_state(file), now, run)
    if not dry_run:
        write_state(file, state)  # first, because the alert stays until somebody clicks
        if output_state == "told" and state.silent_since:
            try:
                was_seen = show_alert(datetime.fromisoformat(state.silent_since), run)
            except subprocess.TimeoutExpired:
                write_state(file, hold_open(state, now))
                raise
            except (OSError, RuntimeError):
                write_state(file, replace(state, told=False))
                raise
            if not was_seen:  # the user may be asleep or away, so the next look shows it again if ned-box is still silent
                write_state(file, hold_open(state, now))
    output = {"output_state": output_state, "dry_run": dry_run, "changed": True, "silent_since": state.silent_since}
    if dry_run:
        output["planned_actions"] = [f"update {file}", *(["show the alert"] if output_state == "told" else [])]
    return output


def run_ned_box_answer_check_cli(
    argv: Sequence[str] | None = None, *, home: Path | None = None, now: datetime | None = None, run: Runner = subprocess.run
) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=PROGRAM,
        description=(
            f"On the Mac: ask whether ned-box answers, and show the user one alert once it hasn't for {TELL_AFTER.seconds // 60} minutes. launchd "
            "runs it every 5 minutes. It says nothing if the Mac has no network, isn't at home or has just woken up. Exit 0 if it could look, 2 if not."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="only look: remember nothing and show nothing")
    parser.add_argument("--show_alert", action="store_true", help="only show the alert, to try it")
    args = parser.parse_args(argv)
    moment = now or datetime.now(UTC)
    try:
        if args.show_alert:
            show_alert(moment, run, TRIAL_TITLE)
            output: dict[str, Any] = {"output_state": "told", "dry_run": False, "changed": False}
        else:
            output = run_ned_box_answer_check((home or Path.home()) / STATE_FILE, moment, run, args.dry_run)
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {PROGRAM}", file=sys.stderr)
    sys.exit(2)
