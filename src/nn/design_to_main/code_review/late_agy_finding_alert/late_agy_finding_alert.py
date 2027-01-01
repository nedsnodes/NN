"""Tell the author of a pull request when agy requests changes after pull_request_needed_reviews has answered.

Usage: uv run --project ~/NN python -m nn.design_to_main.code_review.late_agy_finding_alert [--dry-run]

run_reviews doesn't wait for agy, and logs each commit that agy was still reviewing (AGY_NOT_AWAITED_LOG_PATH). This tool looks for agy's
answer on those commits in the review log, and messages the agent that the pull request's branch is named for. It reads only files on ned-box,
where a systemd timer starts it every 2 minutes.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import find_branch_agent, nn_agents_config_path, read_nn_agents_config

LATE_AGY_FINDING_ALERT_TOOL_NAME = "late_agy_finding_alert"
OWNER = "code_review_system_manager"
LEADER_CONTACT = "agent_systems_manager"  # a program can't message nn-leader, which runs on the Mac (agent_messaging__HLD, section 5)
GATE_LOG_FOLDER = Path("/var/lib/nn-merge-gate/code-review")  # where the merge gate's account keeps the logs of the review tools
STATE_FILE = Path.home() / ".local/state/late_agy_finding_alert/done.json"
AGENTS_FILE = nn_agents_config_path()
GIVE_UP_AFTER = timedelta(hours=24)  # agy has failed if it hasn't answered by then: a review takes at most 30 minutes
SERIOUS = ("blocking", "important")

MESSAGE = """agy requests changes on pull request {number} (branch {branch}), commit {head}, which it finished reviewing after run_reviews had answered.
https://github.com/{repo}/pull/{number}

{findings}

Judge each finding by code_review__runbook, step 5. If run_reviews is running on this pull request, let it finish before you push.
- If the pull request is still open, and Claude and codex approve a newer commit than this one, push nothing, unless a finding would do harm once merged: break something that works on main, lose data, or publish a key or private text. In doubt, it is harm.
  Answer each finding in one line of the description before you merge: fixed, declined and why, or follow-up, with a link to its pull request or its row in agent_tasks__list, which must exist before the merge.
- Otherwise, if the pull request is still open, fix or decline them together with the other reviewers' findings. Skip what a newer commit has already fixed.
  If you decline all of them, put each finding and your reason in the description, push nothing, and start run_reviews again: it has a reviewer read your reasons, if none has yet.
- If it is merged, fix a real bug in a new pull request, and leave the rest.
If the branch is named for another agent, pass this on to that agent. Nobody waits for an answer."""

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class AlertPaths:
    not_awaited_log: Path = GATE_LOG_FOLDER / "agy_not_awaited.jsonl"
    review_log: Path = GATE_LOG_FOLDER / "pull_request_review.jsonl"
    state_file: Path = STATE_FILE
    agents_file: Path = AGENTS_FILE


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def find_commit(entry: dict) -> str:
    return f"{entry['repo']}#{entry['number']}@{entry['head_sha']}"


def find_recipient(branch: str, agents: dict[str, dict]) -> str:
    """The agent that the branch AGENT/TASK is named for, or OWNER if there is no such agent."""
    author = find_branch_agent(branch, {*agents, "nn-leader"}) or OWNER
    return LEADER_CONTACT if author == "nn-leader" else author


def build_message(commit: dict, findings: list[dict]) -> str:
    lines = [f"- {f['severity']}, {f['file']}{':' + str(f['line']) if f.get('line') else ''}: {f['summary']}" for f in findings]
    return MESSAGE.format(number=commit["number"], repo=commit["repo"], branch=commit["branch"], head=commit["head_sha"][:7], findings="\n".join(lines))


def alert_late_agy_findings(paths: AlertPaths, run: Runner, now: datetime, *, dry_run: bool) -> dict:
    output: dict = {"output_state": "nothing_new", "dry_run": dry_run, "changed": False, "sent": [], "reasons": []}
    # Commits that are done with, each with the time of its line in the log.
    done: dict[str, str] = json.loads(paths.state_file.read_text(encoding="utf-8")) if paths.state_file.exists() else {}
    recent = [c for c in read_log(paths.not_awaited_log) if now - datetime.fromisoformat(c["at"]) < GIVE_UP_AFTER]
    waiting = {find_commit(c): c for c in recent if find_commit(c) not in done}
    if not waiting:
        return output
    answers: dict[str, dict] = {}
    for review in read_log(paths.review_log):
        if review["family"] == "gemini" and review["output_state"] in ("approve", "request_changes"):
            answers.setdefault(find_commit(review), review)  # its first review of a commit: run_reviews waits for a second look
    for key in waiting.keys() & answers.keys():
        commit, findings = waiting[key], [f for f in answers[key]["findings"] if f["severity"] in SERIOUS]
        if findings:
            recipient = find_recipient(commit["branch"], read_nn_agents_config(paths.agents_file)["agents"])
            if dry_run:
                output |= {"output_state": "planned", "changed": True, "sent": [*output["sent"], {"to": recipient, "number": commit["number"]}]}
                continue
            outcome = run_send_named_agent_message(LATE_AGY_FINDING_ALERT_TOOL_NAME, recipient, build_message(commit, findings), run)
            if not outcome.reached:
                output["reasons"].append(
                    f"agy's late findings on PR {commit['number']} didn't reach {recipient}, and the next run tries again: {outcome.problem}"
                )
                continue  # the next run tries again
            output["sent"].append({"to": recipient, "number": commit["number"]})
            output["changed"] = True
        if not dry_run:
            done[key] = commit["at"]
            save_state(paths.state_file, done, now)
    if output["reasons"]:
        output["output_state"] = "error"
    elif output["sent"] and not dry_run:
        output["output_state"] = "sent"
    return output


def save_state(state_file: Path, done: dict[str, str], now: datetime) -> None:
    """Keep only the commits that the log's window still covers."""
    kept = {key: at for key, at in done.items() if now - datetime.fromisoformat(at) < GIVE_UP_AFTER}
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(kept, indent=1) + "\n", encoding="utf-8")


def main(
    arguments: Sequence[str],
    paths: AlertPaths = AlertPaths(),
    run: Runner = subprocess.run,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = ToolArgumentParser(
        tool_name=LATE_AGY_FINDING_ALERT_TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.design_to_main.code_review.{LATE_AGY_FINDING_ALERT_TOOL_NAME}",
        description="Exit 0 if every late request for changes by agy has reached its author, or there is none. Exit 2 if one couldn't be sent.",
    )
    parser.add_argument("--dry-run", action="store_true", help="say who would get a message; send and save nothing")
    options = parser.parse_args(arguments)
    try:
        output = alert_late_agy_findings(paths, run, clock(), dry_run=options.dry_run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output = {"output_state": "error", "dry_run": options.dry_run, "changed": None, "reasons": [f"unexpected {type(error).__name__}: {error}"]}
    return print_tool_output(LATE_AGY_FINDING_ALERT_TOOL_NAME, output, {"nothing_new": 0, "planned": 0, "sent": 0})


if __name__ == "__main__":
    print(
        f"{LATE_AGY_FINDING_ALERT_TOOL_NAME}: run uv run --project ~/NN python -m nn.design_to_main.code_review.{LATE_AGY_FINDING_ALERT_TOOL_NAME}",
        file=sys.stderr,
    )
    sys.exit(2)
