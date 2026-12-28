"""Sum up how NN's agents used its skills, mini-agents, subagents and docs: how often, who, what led to it, what it cost and how it ended.

The uses come from the transcripts of Claude Code sessions and from the logs of mini-agents (transcript_uses, mini_agent_uses). Trials, tests and
sessions that claude -p started are left out. codex and agy as agents aren't in it, except as code reviewers.

The summary goes to ~/.local/state/NN_logs/operations/skill_mini_agent_doc_uses/FROM_to_UNTIL.json. It holds no copy of any text. With
--uses_file, each use is also written as one JSON line with the IDs of its session and call, which find it in the transcript. The transcripts are
kept, so any period can be summed up again later.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import nn
from nn.agent_systems.agent_memory.user_decision_check.user_decision_check import THROWAWAY_DOC_PREFIXES
from nn.agent_systems.mini_agents.mini_agent_run_log__common import MINI_AGENT_RUNS_FOLDER
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import run_nn_gdocs
from nn.common.transcript_read__common import default_roots, list_transcripts
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.mini_agent_uses import GATE_LOGS, list_mini_agent_uses
from nn.operations.efficiency.skill_mini_agent_doc_use_summary.transcript_uses import (
    SKILL_LIST,
    UNNAMED_DOC,
    DocNames,
    ModelRequest,
    Use,
    add_subagent_figures,
    read_transcript_uses,
)

TOOL_NAME = "skill_mini_agent_doc_use_summary"
SENDER = "use-summary"
RECIPIENT = "efficiency_manager"
SUMMARIES_FOLDER = ".local/state/NN_logs/operations/skill_mini_agent_doc_uses"
WORKERS = 4
LISTED = 12
MOST_COMMON = 5
EXIT_CODES = {"summed_up": 0, "not_sent": 1, "send_unknown": 2}
RETIRED_FOLDERS = ("archived", "temp")
MASTERS = ("__prompt", "__instructions")  # programs load their exported text, which isn't a read of the doc

Runner = Callable[..., subprocess.CompletedProcess]


def read_doc_names(home: Path, run: Runner) -> DocNames:
    """The docs in NN's Drive folder, by title and by ID. The titles leave out retired and temporary docs, which nobody is meant to read."""
    folder = read_nn_agents_config(nn_agents_config_path(home))["folder_id"]
    files = run_nn_gdocs(["list-folder", folder], account="claude", run=run)["files"]
    pictures = {file["id"] for file in files if str(file.get("mimeType")).startswith("image/")}
    current = (
        file["name"]
        for file in files
        if file["id"] not in pictures
        and not file["name"].startswith(THROWAWAY_DOC_PREFIXES)
        and (file.get("folder") or "").split("/")[0] not in RETIRED_FOLDERS
    )
    return DocNames(frozenset(current), {file["id"]: file["name"] for file in files})


def list_skills(checkout: Path) -> frozenset[str]:
    return frozenset(path.parent.name for path in (checkout / ".agents/skills").glob("*/SKILL.md"))


def list_mini_agent_kinds(checkout: Path) -> set[str]:
    return {json.loads(path.read_text(encoding="utf-8"))["kind"] for path in (checkout / "src/nn").rglob("*__mini_agent_setup.json")}


def collect_uses(home: Path, start: datetime, end: datetime, docs: DocNames, skills: frozenset[str], gate_logs: Path) -> tuple[list[Use], float, int]:
    """Each use from start until before end, once, the price of all that the agents did in the transcripts that have been changed since start, and how many lines
    of those couldn't be read. A resumed or forked session repeats the records of the one that ended before it, so the oldest transcript goes first."""
    transcripts = sorted(list_transcripts(default_roots(home), start), key=lambda found: ("subagents" in found[0].parts, found[0].stat().st_mtime))
    uses: dict[str, Use] = {}
    requests: dict[str, ModelRequest] = {}
    unreadable = 0
    with ProcessPoolExecutor(WORKERS) as pool:
        paths, labels = [path for path, _ in transcripts], [label for _, label in transcripts]
        for found in pool.map(read_transcript_uses, paths, labels, [docs] * len(paths), [skills] * len(paths), chunksize=2):
            own = [request for request_id, request in found.requests.items() if request_id not in requests]
            for request_id, request in found.requests.items():
                requests.setdefault(request_id, request)
            unreadable += found.unreadable_lines
            subagents = [add_subagent_figures(found.subagent, own)] if found.subagent and own else []
            for use in found.uses + subagents:
                uses.setdefault(f"{use.kind}/{use.id}", use)
    uses |= {f"{use.kind}/{use.id}/{use.name}": use for use in list_mini_agent_uses(home, gate_logs)}
    return (
        [use for use in uses.values() if use.at and start <= datetime.fromisoformat(use.at) < end],
        sum(request.price for request in requests.values()),
        unreadable,
    )


def sum_up_group(uses: list[Use]) -> dict[str, Any]:
    """What the uses of one skill, doc, mini-agent or subagent have in common."""

    def count(values: Iterable[str]) -> dict[str, int]:
        return dict(Counter(value for value in values if value).most_common(MOST_COMMON))

    seconds = [use.seconds for use in uses if use.seconds is not None]
    sessions = {use.session for use in uses if use.session}
    return {
        "uses": len(uses),
        "sessions": len(sessions),
        "agents": len({use.agent for use in uses if use.agent}),
        "tokens_each": sum(use.tokens for use in uses) // len(uses),
        "price": round(sum(use.price for use in uses), 2),
        "later_price": round(sum(use.later_price for use in uses), 2),
        "median_seconds": round(median(seconds), 1) if seconds else None,
        "last_use": max(use.at for use in uses),
        "used_by": count(use.agent for use in uses),
        "led_by": count(use.led_by for use in uses),
        "turn_started_by": count(use.turn_started_by for use in uses),
        "states": count(use.state for use in uses),
    }


def sum_up_uses(uses: list[Use], docs: DocNames, skills: frozenset[str], mini_agents: set[str]) -> dict[str, Any]:
    groups: dict[str, dict[str, list[Use]]] = {kind: defaultdict(list) for kind in ("skill", "loaded_skill", "doc", "loaded_doc", "mini_agent", "subagent")}
    for use in uses:
        groups[use.kind if use.chosen else f"loaded_{use.kind}"][use.name].append(use)
    summary: dict[str, Any] = {}
    for kind, by_name in groups.items():
        totals = {name: sum_up_group(found) for name, found in by_name.items()}
        summary[kind] = dict(sorted(totals.items(), key=lambda item: -(item[1]["price"] + item[1]["later_price"])))
    code_reviewers = any(name.startswith("code-review") for name in groups["mini_agent"])
    summary["no_use_found"] = {
        "skill": sorted(skills - set(groups["skill"])),
        "mini_agent": sorted(mini_agents - set(groups["mini_agent"]) - ({"code-review"} if code_reviewers else set())),
        "doc": sorted(title for title in docs.titles - set(groups["doc"]) - set(groups["loaded_doc"]) if not title.endswith(MASTERS)),
    }
    return summary


def find_log_start(home: Path) -> date | None:
    days = sorted((home / MINI_AGENT_RUNS_FOLDER).glob("*.jsonl"))
    return date.fromisoformat(days[0].stem) if days else None


def build_message(output: dict[str, Any]) -> str:
    summary = output["summary"]
    lines = [
        f"The use of NN's skills, mini-agents and docs from {output['since']} until before {output['until']} (UTC). All of it is in {output['summary_file']}.",
        "$ is what the tokens would cost at list prices, not money paid: NN's plans have flat rates.",
        "The first $ is for loading or running it, the second for keeping its text in the context of the later requests.",
    ]
    titles = {
        "skill": "Skills:",
        "loaded_skill": f"Skill texts loaded without a call, {SKILL_LIST} at each start:",
        "mini_agent": "Mini-agents, and documentation_expert, which answers from copies of one saved session:",
        "subagent": "Subagents:",
        "loaded_doc": "Docs loaded at a start:",
        "doc": "Docs that agents read:",
    }
    for kind, title in titles.items():
        if summary[kind]:
            lines += ["", title]
        for name, group in list(summary[kind].items())[:LISTED]:
            why = ", ".join(f"{reason} {number}" for reason, number in list(group["led_by"].items())[:3])
            lines.append(
                f"- {name}: {group['uses']} uses by {group['agents']} agents, {f'{group["tokens_each"]:,} tokens each' if group['tokens_each'] else 'tokens unknown'}, ${group['price']:.2f} + ${group['later_price']:.2f}"
                + (f"; led by: {why}" if why else "")
            )
    unnamed = summary["doc"].get(UNNAMED_DOC, {}).get("uses", 0)
    lines += ["", f"No use found (but {unnamed} reads of docs couldn't be named, and neither sessions of codex and agy nor mini-agents on the Mac are read):"]
    lines += [
        f"- {kind}s: {', '.join(names[:LISTED])}{f' and {len(names) - LISTED} more' if len(names) > LISTED else ''}"
        for kind, names in summary["no_use_found"].items()
        if names
    ]
    lines += output.get("warnings", [])
    lines += ["", "Look at the dearest ones first. Seldom used isn't useless: check what it is for before you propose to drop it. No answer needed."]
    return "\n".join(lines)


def write_if_changed(path: Path, text: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    write_file_atomically(path, text, 0o600)
    return True


def find_last_week(today: date) -> tuple[date, date]:
    """The Monday that began the last finished week, and the Monday after it."""
    monday = today - timedelta(days=today.weekday())
    return monday - timedelta(days=7), monday


def run_use_summary_cli(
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
        description="Sum up the use of NN's skills, mini-agents, subagents and docs in a period, by default the last finished week, Monday to Sunday, UTC. "
        "Exit 0 if that is done, 1 if --send could not send it, 2 if it could not be done or nobody can tell whether it was sent.",
    )
    parser.add_argument("--since", type=date.fromisoformat, metavar="YYYY-MM-DD", help="the first day; default: the Monday of the last finished week")
    parser.add_argument("--until", type=date.fromisoformat, metavar="YYYY-MM-DD", help="the day after the last one; default: 7 days after --since")
    parser.add_argument("--uses_file", type=Path, metavar="FILE", help="also write each use to FILE, one JSON object per line")
    parser.add_argument("--send", action="store_true", help=f"send the main points to {RECIPIENT}")
    arguments = parser.parse_args(argv)
    since = arguments.since or find_last_week(today or datetime.now(UTC).date())[0]
    until = arguments.until or since + timedelta(days=7)
    if until <= since:
        parser.error(f"--until {until} must be after --since {since}")
    home, checkout = home or Path.home(), checkout or Path(nn.__file__).parents[2]
    output: dict[str, Any] = {"output_state": "summed_up", "changed": False, "since": str(since), "until": str(until), "reasons": []}
    try:
        docs, skills = read_doc_names(home, run), list_skills(checkout)
        start, end = (datetime.combine(day, time(), UTC) for day in (since, until))
        uses, price, unreadable = collect_uses(home, start, end, docs, skills, gate_logs)
        summary = sum_up_uses(uses, docs, skills, list_mini_agent_kinds(checkout))
        summary_file = home / SUMMARIES_FOLDER / f"{since}_to_{until}.json"
        output |= {"uses": len(uses), "summary_file": str(summary_file), "price_of_sessions_changed_since": round(price, 2), "unreadable_lines": unreadable}
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        if (log_began := find_log_start(home)) is None or log_began > since:
            output["warnings"] = [f"The log of mini-agents began on {log_began or 'no day yet'}, so no_use_found may name some that ran before."]
        kept = {key: value for key, value in output.items() if key not in ("output_state", "changed", "reasons")}
        report = json.dumps(kept | {"summary": summary}, indent=1, ensure_ascii=False) + "\n"
        output["changed"] = write_if_changed(summary_file, report)
        if arguments.uses_file:
            lines = "".join(json.dumps(asdict(use), ensure_ascii=False) + "\n" for use in sorted(uses, key=lambda use: use.at))
            output["changed"] = write_if_changed(arguments.uses_file, lines) or output["changed"]
        if arguments.send:
            outcome = run_send_named_agent_message(SENDER, RECIPIENT, build_message(output | {"summary": summary}), run)
            output["changed"] = output["changed"] or not outcome.refused
            if outcome.refused:
                output["output_state"] = "not_sent"
                output["reasons"].append(f"{RECIPIENT} didn't get the summary ({outcome.problem}). Send {RECIPIENT} a message that names {summary_file}.")
            elif outcome.problem:
                output["output_state"] = "send_unknown"
                output["reasons"].append(
                    f"{RECIPIENT} may or may not have got the summary ({outcome.problem}). Before you send it again, ask {RECIPIENT}; it is in {summary_file}."
                )
    except Exception as error:  # noqa: BLE001
        output["output_state"] = "error"
        output["reasons"].append(f"{type(error).__name__}: {error}")
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.operations.efficiency.{TOOL_NAME}\n")
    sys.exit(2)
