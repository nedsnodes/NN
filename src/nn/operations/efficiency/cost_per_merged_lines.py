"""Log for each finished day what NN cost for each 100 merged lines and for each merged pull request, to show whether NN gets cheaper.

The cost is the list price of the Claude sessions on this machine and of the code reviews. Studies are counted apart, as far as a rule can tell
them: the sessions of STUDY_AGENTS and all runs outside a named agent's own session, such as claude -p. One day is noisy, so read three together.
A deleted line counts like an added one, so a day of much deleting looks as good as one of much writing.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import suppress
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

import nn
from nn.common.claude_api_price__common import price_turn
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line, read_JSON_lines
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.mini_agent_uses import GATE_LOGS, list_mini_agent_uses
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.skill_mini_agent_doc_use_summary import Runner

TOOL_NAME = "cost_per_merged_lines"
LOG = ".local/state/NN_logs/operations/cost_per_merged_lines/days.jsonl"
ZONE = ZoneInfo("America/Los_Angeles")
MOST_DAYS = 7  # that one run catches up on
STUDY_AGENTS = ("efficiency", "benchmark-systems", "external-benchmarks")
NOT_WRITTEN = ("package-lock.json", "uv.lock", "docs_export_manifest.json")
EXPORT_MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
EXIT_CODES = {"logged": 0, "nothing_due": 0}
_AGENT_FOLDER = re.compile(r"-NN-worktrees-(.+)")
_RENAMED_PART = re.compile(r"\{.* => (.*)\}")  # git writes a renamed file as src/{old => new}/name.py, or as old.py => new.py
_RETIRED_DOC = re.compile(r'^-\s+"(.+\.md)": \{', re.MULTILINE)  # a line that a change took out of the manifest


def find_day(at: str) -> date:
    return datetime.fromisoformat(at).astimezone(ZONE).date()


def read_transcript(path: Path) -> tuple[bool, dict[str, tuple[date, float]]]:
    """Whether claude -p wrote it, and the day and price of each request by its ID. A request has a line for each part of its answer."""
    is_headless, requests = False, {}
    if not path.exists():  # deleted since it was listed, as a program does with the copy of a session that it forked
        return is_headless, requests
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"usage"' not in line:
                continue
            try:
                record = json.loads(line)
                message = record["message"]
                requests[message["id"]] = (find_day(record["timestamp"]), price_turn(message["model"], message["usage"]))
            except (ValueError, KeyError, TypeError):  # a line cut off by a crash, or one that is no answer
                continue
            is_headless = is_headless or record.get("entrypoint") == "sdk-cli"
    return is_headless, requests


def sum_claude_cost(home: Path, days: list[date]) -> dict[date, Counter[str]]:
    begin = datetime.combine(days[0], time(), ZONE).timestamp()
    root = home / ".claude/projects"

    changed_at = {}
    for path in root.rglob("*.jsonl"):
        with suppress(FileNotFoundError):  # deleted since it was listed
            changed_at[path] = path.stat().st_mtime

    def rank(path: Path) -> tuple[bool, bool, float]:
        return "subagents" in path.parts, _find_agent(root, path) is None, changed_at[path]

    # A request that stands in several files counts for the first: a session's own file goes before its subagents', a named agent's
    # before the copy that a fork leaves in another folder, and then the older one, from which a resumed session copied.
    files = sorted((path for path, changed in changed_at.items() if changed >= begin), key=rank)
    costs: dict[date, Counter[str]] = defaultdict(Counter)
    seen: set[str] = set()
    with ProcessPoolExecutor(4) as pool:
        for path, (is_headless, requests) in zip(files, pool.map(read_transcript, files, chunksize=16), strict=True):
            agent = _find_agent(root, path)
            is_study = is_headless or agent is None or agent.startswith(STUDY_AGENTS)
            for request, (day, price) in requests.items():
                if request not in seen:
                    costs[day]["studies" if is_study else "sessions"] += price
            seen |= requests.keys()
    return costs


def _find_agent(root: Path, path: Path) -> str | None:
    agent = _AGENT_FOLDER.search(path.relative_to(root).parts[0])
    return agent[1] if agent else None


def list_exported_docs(checkout: Path, since: str, run: Runner) -> set[str]:
    """Those of now and those that left the manifest since then, because an export also deletes the files of retired pages."""
    log = ["log", "origin/main", "--first-parent", "-p", "--format=", f"--since={since}", "--", EXPORT_MANIFEST]
    manifest, changes = (
        run(["git", "-C", str(checkout), *command], check=True, capture_output=True, text=True, timeout=120).stdout
        for command in (["show", f"origin/main:{EXPORT_MANIFEST}"], log)
    )
    return {*json.loads(manifest)["files"], *_RETIRED_DOC.findall(changes)}


def count_merges(checkout: Path, days: list[date], run: Runner, fetch: bool) -> dict[date, list[Counter[str]]]:
    """The changed lines, by kind, of each pull request merged into main on each day. Each is one commit. Lock files and exported docs don't count."""
    since = datetime.combine(days[0], time(), ZONE).isoformat()
    command = ["git", "-C", str(checkout), "log", "origin/main", "--first-parent", "-M", "--numstat", "--format=commit %cI", f"--since={since}"]
    if fetch:
        run(["git", "-C", str(checkout), "fetch", "--quiet", "origin", "main"], check=True, capture_output=True, text=True, timeout=120)
    exported = list_exported_docs(checkout, since, run)
    merges: dict[date, list[Counter[str]]] = defaultdict(list)
    lines: Counter[str] = Counter()
    for line in run(command, check=True, capture_output=True, text=True, timeout=120).stdout.splitlines():
        if line.startswith("commit "):
            lines = Counter()
            merges[find_day(line.removeprefix("commit "))].append(lines)
        elif line:
            added, deleted, name = line.split("\t")
            name = _RENAMED_PART.sub(r"\1", name).replace("//", "/").split(" => ")[-1]
            if added != "-" and name not in exported and not name.endswith(NOT_WRITTEN):  # "-" stands for a binary file
                kind = "tests" if "/tests/" in name else "texts" if name.endswith(".md") else "programs"
                lines[kind] += int(added) + int(deleted)
    return merges


def measure_days(home: Path, checkout: Path, gate_logs: Path, days: list[date], run: Runner, fetch: bool) -> list[dict[str, Any]]:
    costs, merges = sum_claude_cost(home, days), count_merges(checkout, days, run, fetch)
    for use in list_mini_agent_uses(home, gate_logs):
        if use.name.startswith("code-review by "):
            costs[find_day(use.at)]["reviews"] += use.price
    rows = []
    for day in days:
        cost, sizes = costs[day], [lines.total() for lines in merges[day]]
        dollars, by_kind = cost["sessions"] + cost["reviews"], sum(merges[day], Counter())
        rows.append(
            {
                "day": str(day),
                "dollars_per_100_lines": round(100 * dollars / sum(sizes), 2) if sum(sizes) else None,
                "median_lines_per_pull_request": median(sizes) if sizes else None,
                "dollars_per_pull_request": round(dollars / len(sizes), 2) if sizes else None,
                "pull_requests": len(sizes),
                "lines": sum(sizes),
                **{f"lines_of_{kind}": by_kind[kind] for kind in ("programs", "tests", "texts")},
                **{f"dollars_of_{name}": round(cost[name], 2) for name in ("sessions", "reviews", "studies")},
            }
        )
    return rows


def list_due_days(log: Path, today: date) -> list[date]:
    logged = [row["day"] for row in read_JSON_lines(log)]
    first = max(date.fromisoformat(logged[-1]) + timedelta(days=1) if logged else date.min, today - timedelta(days=MOST_DAYS))
    return [first + timedelta(days=number) for number in range((today - first).days)]


def run_cost_per_merged_lines_cli(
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
        description=f"Log what NN cost for each 100 merged lines and for each merged pull request, without its studies, on each finished day (Pacific time) that "
        f"~/{LOG} doesn't have yet, at most the last {MOST_DAYS}. Exit 0 if that is done or nothing was due, 2 on an error.",
    )
    parser.add_argument("--dry-run", action="store_true", help="only show the days, by the merges that the checkout already knows, and log and fetch nothing")
    arguments = parser.parse_args(argv)
    home, checkout = home or Path.home(), checkout or Path(nn.__file__).parents[2]
    output: dict[str, Any] = {"output_state": "logged", "changed": False, "dry_run": arguments.dry_run, "reasons": [], "days": []}
    try:
        log = home / LOG
        if days := list_due_days(log, today or datetime.now(UTC).astimezone(ZONE).date()):
            output["days"] = measure_days(home, checkout, gate_logs, days, run, fetch=not arguments.dry_run)
            if not arguments.dry_run:
                for row in output["days"]:
                    append_json_line(log, row)
            output["changed"] = True
        else:
            output["output_state"] = "nothing_due"
    except Exception as error:  # noqa: BLE001
        output["output_state"] = "error"
        cause = error.stderr.strip() if isinstance(error, subprocess.CalledProcessError) and error.stderr else ""
        output["reasons"].append(
            f"{type(error).__name__}: {error} {cause} No day was logged. When the cause is gone, run {parser.prog} again: it does the same days."
        )
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.exit(run_cost_per_merged_lines_cli())
