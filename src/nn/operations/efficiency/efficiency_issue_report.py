"""Report what costs much or fails often in the logs of each finished day, each issue once, and keep the list of issues with their states.

It reads the log of program runs, and the uses that skill_mini_agent_doc_use_summary finds. An issue is reported when it is new, when it comes back
after it was fixed, or when it is clearly worse than when it was last reported. The first message of each week has all open issues. If there is nothing
to say, nothing is sent, so that a quiet day costs no agent a turn. Without --send, a run only shows what it would send.
"""

from __future__ import annotations

import gzip
import json
import shlex
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import nn
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.program_run_log__common import FOLDER as PROGRAM_RUNS_FOLDER
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.mini_agent_uses import GATE_LOGS
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.skill_mini_agent_doc_use_summary import Runner, collect_uses, list_skills, read_doc_names
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.transcript_uses import UNNAMED_DOC, Use
from nn.tools.program_run_summary.program_run_summary import sum_up_lines

TOOL_NAME = "efficiency_issue_report"
SENDER = "efficiency-issue-report"
RECIPIENT = "efficiency_manager"
ISSUES_FILE = ".local/state/efficiency_issue_report/issues.json"
STATES = ("new", "in_work", "fixed", "accepted")
STATES_WITH_REASON = ("in_work", "accepted")
EXIT_CODES = {"checked": 0, "nothing_due": 0, "set": 0, "not_sent": 1, "unknown_issue": 1, "send_unknown": 2}
LEAST_FAILURES, LEAST_FAILED_SHARE = 5, 0.05
MANY_FAILURES = 50  # reported whatever their share: each costs an agent about two calls
LEAST_CPU_SECONDS = 3600
LEAST_PRICE = 10
WORSE, MUCH_MORE = 1.5, 3  # times the figure, and times the day's total, when it was last reported
MIXED_NAMES = (f"doc/{UNNAMED_DOC}", f"loaded_doc/{UNNAMED_DOC}", "subagent/unknown type")  # many unrelated things, which nobody could settle as one issue
FIXED_SHOWN_DAYS = 7


@dataclass
class Issue:
    state: str
    first_day: str
    last_day: str  # the last day on which it was over the limit
    noted: float  # the figure when it was last reported
    noted_total: float
    latest: float
    latest_total: float
    what: str
    reason: str = ""
    set_at: str = ""


@dataclass(frozen=True)
class Finding:
    """One issue on one day: figure is for one run or use, or the share that failed, and total is for the whole day."""

    name: str
    figure: float
    total: float
    what: str


def read_run_lines(folder: Path, since: date) -> tuple[dict[str, list[str]], list[str]]:
    """The lines of the runs that began on each day from since on, and the end lines of all runs from then on."""
    starts: dict[str, list[str]] = defaultdict(list)
    ends = []
    weeks = {date.fromisoformat(file.name[5:15]): file for file in folder.glob("week_*.jsonl.gz")}
    days = {date.fromisoformat(file.stem): file for file in folder.glob("????-??-??.jsonl")}
    # program_run_summary deletes the daily files only after it has written the week's, so both can be there
    left = {day: file for day, file in days.items() if day - timedelta(days=day.weekday()) not in weeks}
    for first, file in sorted((weeks | left).items()):
        is_week = first in weeks
        if first + timedelta(days=6 if is_week else 0) < since:
            continue
        text = gzip.decompress(file.read_bytes()).decode("utf-8", "replace") if is_week else file.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            try:
                entry = json.loads(line)
                if "program" in entry:
                    starts[entry["at"][:10]].append(line)
                else:
                    ends.append(line)
            except (ValueError, KeyError, TypeError):  # such as a line cut off by a full disk
                continue
    return starts, ends


def find_program_issues(lines: list[str]) -> Iterator[Finding]:
    programs, _ = sum_up_lines(lines, {})
    for program, use in programs.items():
        failed, share = use.exit_2_or_more, use.exit_2_or_more / use.runs
        if failed >= MANY_FAILURES or (failed >= LEAST_FAILURES and share >= LEAST_FAILED_SHARE):
            yield Finding(f"fails/{program}", share, failed, f"{failed} of {use.runs} runs ended with exit code 2 or more ({share:.1%})")
        if use.cpu_seconds >= LEAST_CPU_SECONDS:
            each = use.cpu_seconds / use.runs
            yield Finding(f"cpu/{program}", each, use.cpu_seconds, f"{use.cpu_seconds / 3600:.1f} hours of CPU in {use.runs} runs, {each:.1f} seconds each")


def find_price_issues(uses: list[Use]) -> Iterator[Finding]:
    prices: dict[str, list[float]] = defaultdict(list)
    for use in uses:
        prices[f"{use.kind if use.chosen else f'loaded_{use.kind}'}/{use.name}"].append(use.price)
    for name, found in prices.items():
        if sum(found) >= LEAST_PRICE and name not in MIXED_NAMES:
            each = sum(found) / len(found)
            yield Finding(f"price/{name}", each, sum(found), f"${sum(found):.2f} at list prices for {len(found)} uses, ${each:.2f} each")


def find_issues(home: Path, checkout: Path, gate_logs: Path, days: list[date], run: Runner) -> dict[date, list[Finding]]:
    starts, ends = read_run_lines(home / PROGRAM_RUNS_FOLDER, days[0])
    if missing := [str(day) for day in days if str(day) not in starts]:
        raise FileNotFoundError(f"{home / PROGRAM_RUNS_FOLDER} has no run of {', '.join(missing)}: find out why with src/nn/common/program_run_log__common.py")
    begin, end = datetime.combine(days[0], time(), UTC), datetime.combine(days[-1] + timedelta(days=1), time(), UTC)
    uses, _, _ = collect_uses(home, begin, end, read_doc_names(home, run), list_skills(checkout), gate_logs)
    uses_of_day: dict[date, list[Use]] = defaultdict(list)
    for use in uses:
        uses_of_day[datetime.fromisoformat(use.at).astimezone(UTC).date()].append(use)
    return {day: [*find_program_issues(starts[str(day)] + ends), *find_price_issues(uses_of_day[day])] for day in days}


def note_findings(issues: dict[str, Issue], found: dict[date, list[Finding]]) -> list[str]:
    """Bring issues up to date with what was found, and give the names of those to report."""
    latest = {finding.name: (str(day), finding) for day, findings in sorted(found.items()) for finding in findings}
    first = {finding.name: str(day) for day, findings in sorted(found.items(), reverse=True) for finding in findings}
    reported = []
    for name, (day, finding) in latest.items():
        issue = issues.get(name)
        if issue is None:
            issues[name] = Issue("new", first[name], day, finding.figure, finding.total, finding.figure, finding.total, finding.what)
            reported.append(name)
            continue
        issue.last_day, issue.latest, issue.latest_total, issue.what = day, finding.figure, finding.total, finding.what
        is_worse = finding.figure >= WORSE * issue.noted or finding.total >= MUCH_MORE * issue.noted_total
        came_back = issue.state == "fixed" and day > issue.set_at[:10]
        if came_back:
            issue.state = "new"
        if came_back or (issue.state != "fixed" and is_worse):
            issue.noted, issue.noted_total = finding.figure, finding.total
            reported.append(name)
    return reported


def list_open_issues(issues: dict[str, Issue], today: date) -> list[str]:
    recent = str(today - timedelta(days=FIXED_SHOWN_DAYS))
    return [name for name, issue in issues.items() if issue.state in ("new", "in_work") or (issue.state == "fixed" and issue.set_at[:10] >= recent)]


def describe_issue(name: str, issue: Issue, today: date) -> str:
    days = (today - date.fromisoformat(issue.last_day)).days
    reason = f" ({issue.reason})" if issue.reason else ""
    return f"- {shlex.quote(name)}: {issue.state}{reason}. {issue.what}; last over the limit {days} {'day' if days == 1 else 'days'} ago, first on {issue.first_day}."


def build_message(issues: dict[str, Issue], reported: list[str], listed: list[str], today: date) -> str:
    """The message, or nothing if there is nothing to say."""
    parts = []
    if reported:
        parts.append(
            "\n".join(["Efficiency issues that are new, came back or got clearly worse:", *(describe_issue(name, issues[name], today) for name in reported)])
        )
    if others := [name for name in listed if name not in reported]:
        parts.append("\n".join(["All other open issues, and those fixed in the last week:", *(describe_issue(name, issues[name], today) for name in others)]))
    if parts:
        parts.append(
            f"Settle each one, then note it: uv run python -m nn.operations.efficiency.{TOOL_NAME} --set ISSUE STATE --reason TEXT, with ISSUE as written above, quotes included "
            f"(STATE: {', '.join(STATES)}). efficiency_manager__runbook, section 2, says how. No answer needed."
        )
    return "\n\n".join(parts)


@dataclass
class IssueList:
    checked_until: date | None = None
    issues: dict[str, Issue] = field(default_factory=dict)


def read_issue_list(path: Path) -> IssueList:
    if not path.exists():
        return IssueList()
    kept = json.loads(path.read_text(encoding="utf-8"))
    issues = {name: Issue(**issue) for name, issue in kept["issues"].items()}
    return IssueList(date.fromisoformat(kept["checked_until"]), issues)


def write_issue_list(path: Path, kept: IssueList) -> None:
    fields = {
        "checked_until": str(kept.checked_until),
        "issues": {name: asdict(issue) for name, issue in kept.issues.items()},
    }
    write_file_atomically(path, json.dumps(fields, indent=1, ensure_ascii=False) + "\n", 0o600)


def set_issue_state(path: Path, name: str, state: str, reason: str, now: datetime, output: dict[str, Any]) -> None:
    kept = read_issue_list(path)
    if name not in kept.issues:
        output["output_state"] = "unknown_issue"
        output["reasons"].append(f"{path} has no issue {name}. It has: {', '.join(kept.issues) or 'none'}")
        return
    issue = kept.issues[name]
    output["output_state"] = "set"
    if (issue.state, issue.reason) == (state, reason):
        return
    issue.state, issue.reason, issue.set_at = state, reason, now.isoformat(timespec="seconds")
    write_issue_list(path, kept)
    output["changed"] = True


def check_days(home: Path, checkout: Path, gate_logs: Path, run: Runner, today: date, send: bool, output: dict[str, Any]) -> None:
    path = home / ISSUES_FILE
    kept = read_issue_list(path)
    day = kept.checked_until or today - timedelta(days=1)
    days = [day + timedelta(days=number) for number in range((today - day).days)]
    is_first_of_week = day < today - timedelta(days=today.weekday())  # no run has checked anything since Monday began
    if not days:
        output["output_state"] = "nothing_due"
        return
    if send and kept.checked_until is None:  # else, if this very first run fails, tomorrow's would begin a day later
        write_issue_list(path, IssueList(day))
        output["changed"] = True
    reported = note_findings(kept.issues, find_issues(home, checkout, gate_logs, days, run))
    message = build_message(kept.issues, reported, list_open_issues(kept.issues, today) if is_first_of_week else [], today)
    output |= {"days": [str(day) for day in days], "reported": reported, "message": message}
    if not send:
        return
    if message:
        outcome = run_send_named_agent_message(SENDER, RECIPIENT, message, run)
        if outcome.refused:
            output["output_state"] = "not_sent"
            output["reasons"].append(f"{RECIPIENT} didn't get the message ({outcome.problem}). No issue was saved, so the next run sends it again.")
            return
        if outcome.problem:
            output["output_state"] = "send_unknown"
            output["reasons"].append(f"{RECIPIENT} may or may not have got the message ({outcome.problem}). The issues are in {path}.")
    kept.checked_until = today
    write_issue_list(path, kept)
    output["changed"] = True


def run_efficiency_issue_report_cli(
    argv: list[str] | None = None,
    home: Path | None = None,
    checkout: Path | None = None,
    gate_logs: Path = GATE_LOGS,
    run: Runner = subprocess.run,
    today: date | None = None,
) -> int:
    parser = ToolArgumentParser(
        prog=f"uv run python -m nn.operations.efficiency.{TOOL_NAME}",
        tool_name=TOOL_NAME,
        description="Check the logs of each finished day (UTC) that hasn't been checked for what costs much or fails often, and with --send keep the list of issues. "
        "Exit 0 if that is done or nothing was due, 1 if the message could not be sent or --set names no known issue, "
        "2 if it could not be done or nobody can tell whether the message was sent.",
    )
    parser.add_argument(
        "--send",
        action="store_true",
        help=f"send {RECIPIENT} the issues that are new or clearly worse, once a week all open ones, and save them; without it, only show what would be sent",
    )
    parser.add_argument("--set", nargs=2, metavar=("ISSUE", "STATE"), help=f"only change the state of one issue: {', '.join(STATES)}")
    parser.add_argument("--reason", default="", help="with --set: the task row, or why the issue is accepted, in a few words")
    arguments = parser.parse_args(argv)
    if arguments.reason and not arguments.set:
        parser.error("--reason goes with --set")
    if arguments.set and arguments.send:
        parser.error("--set doesn't go with --send")
    if arguments.set and arguments.set[1] not in STATES:
        parser.error(f"{arguments.set[1]} is no state; the states are {', '.join(STATES)}")
    if arguments.set and arguments.set[1] in STATES_WITH_REASON and not arguments.reason:
        parser.error(f"--set ISSUE {arguments.set[1]} needs --reason")
    home, checkout = home or Path.home(), checkout or Path(nn.__file__).parents[2]
    output: dict[str, Any] = {"output_state": "checked", "changed": False, "reasons": [], "days": [], "reported": []}
    try:
        if arguments.set:
            now = datetime.combine(today, time(), UTC) if today else datetime.now(UTC)
            set_issue_state(home / ISSUES_FILE, *arguments.set, arguments.reason, now, output)
        else:
            check_days(home, checkout, gate_logs, run, today or datetime.now(UTC).date(), arguments.send, output)
    except Exception as error:  # noqa: BLE001
        output["output_state"] = "error"
        output["reasons"].append(f"{type(error).__name__}: {error}")
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.exit(run_efficiency_issue_report_cli())
