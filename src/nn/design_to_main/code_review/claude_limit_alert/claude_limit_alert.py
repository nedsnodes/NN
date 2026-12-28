"""Tell nn-leader once when the merge gate's Claude account has hit a usage limit, because no pull request can then get nn-review1's approval.

Usage: uv run --project ~/NN python -m nn.design_to_main.code_review.claude_limit_alert [--dry-run]

pull_request_mini_agent_review writes claude's words into its log, in usage_limit, when a review fails because of the limit. This tool reads that
log and sends one message for each limit, not one for each review. It uses no model until there is something to send. A systemd timer on
ned-box starts it every 2 minutes.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output

CLAUDE_LIMIT_ALERT_TOOL_NAME = "claude_limit_alert"
LEADER_CONTACT = "agent_systems_manager"  # a program can't message nn-leader, which runs on the Mac (agent_messaging__HLD, section 5)

MESSAGE = """Please pass this on to nn-leader now, who tells the user: the merge gate's Claude account has hit its usage limit.
Claude says: {usage_limit}
First seen at {time}, in the review of https://github.com/{repo}/pull/{number}
Until the limit resets, nn-review1 can't review, so no pull request that still needs its approval can merge. codex and agy go on reviewing.
Only the user can end it sooner, with another Claude account for the merge gate or by buying more usage.
You get no further message about this limit. Nobody waits for an answer."""

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class AlertPaths:
    review_log: Path = Path("/var/lib/nn-merge-gate/code-review/pull_request_mini_agent_review.jsonl")
    state_file: Path = Path.home() / ".local/state/claude_limit_alert/reported.json"


def find_open_limits(review_log: Path) -> dict[str, dict]:
    """The first log line of each different usage limit since the last review that got a verdict, which shows that the limit before it was over."""
    limits: dict[str, dict] = {}
    for line in review_log.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry.get("verdict"):
            limits = {}
        elif text := entry.get("usage_limit"):
            limits.setdefault(text, entry)
    return limits


def alert_claude_limits(paths: AlertPaths, run: Runner, *, dry_run: bool) -> dict:
    output: dict = {"output_state": "nothing_new", "dry_run": dry_run, "changed": False, "sent": [], "reasons": []}
    if not paths.review_log.exists():
        reason = f"{paths.review_log} is missing, so no usage limit can be seen. The review tool writes it on ned-box: tell code_review_system_manager"
        return output | {"output_state": "error", "reasons": [reason]}
    # The limits that nn-leader knows about, each with the time of its first line in the log.
    reported: dict[str, str] = json.loads(paths.state_file.read_text(encoding="utf-8")) if paths.state_file.exists() else {}
    for text, entry in find_open_limits(paths.review_log).items():
        if reported.get(text) == entry["time"]:
            continue
        if not dry_run:
            message = MESSAGE.format(usage_limit=text, time=entry["time"], repo=entry["repo"], number=entry["number"])
            outcome = run_send_named_agent_message(CLAUDE_LIMIT_ALERT_TOOL_NAME, LEADER_CONTACT, message, run)
            if not outcome.reached:
                output["reasons"].append(f"the alert didn't reach {LEADER_CONTACT}: {outcome.problem}. The next run tries again")
                continue
            reported[text] = entry["time"]
            paths.state_file.parent.mkdir(parents=True, exist_ok=True)
            paths.state_file.write_text(json.dumps(reported, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        output["sent"].append({"to": LEADER_CONTACT, "usage_limit": text})
        output["changed"] = True
    if output["reasons"]:
        output["output_state"] = "error"
    elif output["sent"]:
        output["output_state"] = "planned" if dry_run else "sent"
    return output


def main(arguments: Sequence[str], paths: AlertPaths = AlertPaths(), run: Runner = subprocess.run) -> int:
    parser = ToolArgumentParser(
        tool_name=CLAUDE_LIMIT_ALERT_TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.design_to_main.code_review.{CLAUDE_LIMIT_ALERT_TOOL_NAME}",
        description="Exit 0 if every usage limit that the merge gate's Claude account has hit is reported, or there is none. Exit 2 if a message couldn't be sent.",
    )
    parser.add_argument("--dry-run", action="store_true", help="say which limits would be reported; send and save nothing")
    options = parser.parse_args(arguments)
    try:
        output = alert_claude_limits(paths, run, dry_run=options.dry_run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output = {"output_state": "error", "dry_run": options.dry_run, "changed": None, "reasons": [f"unexpected {type(error).__name__}: {error}"]}
    return print_tool_output(CLAUDE_LIMIT_ALERT_TOOL_NAME, output, {"nothing_new": 0, "planned": 0, "sent": 0})


if __name__ == "__main__":
    print(
        f"{CLAUDE_LIMIT_ALERT_TOOL_NAME}: run uv run --project ~/NN python -m nn.design_to_main.code_review.{CLAUDE_LIMIT_ALERT_TOOL_NAME}",
        file=sys.stderr,
    )
    sys.exit(2)
