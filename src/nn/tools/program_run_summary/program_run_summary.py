"""Sum up each finished week of the log of program runs (program_run_log), send the summary, and compress the week's lines.

A week goes from Monday to Sunday, UTC, as the log's files do. For each finished week that still has daily files, oldest first:
1. write its summary to ~/.local/state/NN_logs/tools/program_run_summaries/week_MONDAY.json;
2. send its main points to RECIPIENTS;
3. put its lines into one file, ~/.local/state/NN_logs/tools/program_runs/week_MONDAY.jsonl.gz, and delete the daily files.
If a step fails, the daily files stay, and the next run does that week again. No line of the log is ever dropped.
It fails if the log has no file of today, because its own run would be in it: otherwise a broken log would look like programs that nobody uses.
"""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import nn
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.program_run_log__common import FOLDER

TOOL_NAME = "program_run_summary"
SENDER = "program-run-summary"
RECIPIENTS = "maintenance_manager,efficiency_manager"
END_TO_END_TEST_CHECKOUT = "NN-test"
END_TO_END_TEST_STARTERS = ("nn-end-to-end-tests.service", "nn-lifecycle-trial")  # for what those tests run from the main checkout, such as nn-gdocs
UNUSED_AFTER_DAYS = 60
PROGRAMS_LISTED = 10
EXIT_CODES = {"nothing_due": 0, "summed_up": 0}

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class ProgramRunSummaryPaths:
    home: Path = field(default_factory=Path.home)
    source: Path = field(default_factory=lambda: Path(nn.__file__).parent.parent)  # the folder that holds nn/

    @property
    def runs(self) -> Path:
        return self.home / FOLDER

    @property
    def summaries(self) -> Path:
        return self.home / ".local/state/NN_logs/tools/program_run_summaries"


@dataclass
class ProgramUse:
    """What one program did in one week."""

    runs: int = 0
    exit_1: int = 0  # the program answered no, or crashed
    exit_2_or_more: int = 0  # it couldn't do its work
    no_end: int = 0  # it was killed, replaced itself with another program, or was still going
    seconds: float = 0.0
    cpu_seconds: float = 0.0  # its children's too
    last_use: str = ""
    started_by: Counter[str] = field(default_factory=Counter)

    def to_json(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "exit_1": self.exit_1,
            "exit_2_or_more": self.exit_2_or_more,
            "no_end": self.no_end,
            "seconds": round(self.seconds, 1),
            "cpu_seconds": round(self.cpu_seconds, 1),
            "last_use": self.last_use,
            "started_by": dict(self.started_by.most_common()),
        }


def find_finished_weeks(runs_folder: Path, today: date) -> dict[date, list[Path]]:
    """The daily files of each week that is over, by the week's Monday."""
    weeks: dict[date, list[Path]] = {}
    for file in sorted(runs_folder.glob("????-??-??.jsonl")):
        day = date.fromisoformat(file.stem)
        monday = day - timedelta(days=day.weekday())
        if monday + timedelta(days=7) <= today:
            weeks.setdefault(monday, []).append(file)
    return weeks


def sum_up_lines(lines: Iterable[str]) -> tuple[dict[str, ProgramUse], int]:
    """The use of each program, and how many lines couldn't be read, such as one cut off by a full disk."""
    uses: dict[str, ProgramUse] = {}
    open_runs: dict[str, ProgramUse] = {}
    unreadable = 0
    for line in lines:
        try:
            entry = json.loads(line)
            if "program" in entry:
                if Path(entry["checkout"]).name == END_TO_END_TEST_CHECKOUT or entry["started_by"] in END_TO_END_TEST_STARTERS:
                    continue
                use = uses.setdefault(entry["program"], ProgramUse())
                use.runs += 1
                use.no_end += 1
                use.last_use = max(use.last_use, entry["at"])
                use.started_by[entry["started_by"]] += 1
                open_runs[entry["run"]] = use
            elif use := open_runs.pop(entry["run"], None):  # else its start was left out, or is in the week before
                use.no_end -= 1
                use.seconds += entry["seconds"]
                use.cpu_seconds += entry["cpu_seconds"] + entry["cpu_seconds_of_children"]
                exit_code = entry["exit_code"] or 0
                use.exit_1 += exit_code == 1
                use.exit_2_or_more += exit_code not in (0, 1)
        except (ValueError, KeyError, TypeError):
            unreadable += 1
    return uses, unreadable


def is_still_there(program: str, source: Path) -> bool:
    """Whether a program is still in the repo, which an agent's throwaway script never was; nn-gdocs counts as there."""
    if program.endswith(".py"):
        return any((source / "nn").rglob(program))
    if not program.startswith("nn."):
        return True
    path = source.joinpath(*program.split("."))
    return path.with_suffix(".py").is_file() or (path / "__main__.py").is_file()


def find_unused_programs(last_use: dict[str, str], log_began: str, end: date, source: Path) -> dict[str, str | None]:
    """The programs without a run for UNUSED_AFTER_DAYS, with their last use, or None if the log has no run of them."""
    limit = (end - timedelta(days=UNUSED_AFTER_DAYS)).isoformat()
    if log_began > limit:
        return {}
    folders = [file.parent.relative_to(source).parts for file in (source / "nn").rglob("__main__.py")]
    packages = {".".join(parts) for parts in folders if ".venv" not in parts}  # nn_gdocs can have a venv of its own there
    known = packages | {program for program in last_use if is_still_there(program, source)}
    return {program: last_use.get(program) for program in sorted(known) if last_use.get(program, "") < limit}


def sum_up_week(monday: date, files: list[Path], paths: ProgramRunSummaryPaths) -> dict[str, Any]:
    uses, unreadable = sum_up_lines(line for file in files for line in file.read_text(encoding="utf-8", errors="replace").splitlines())
    earlier = [file for file in sorted(paths.summaries.glob("week_*.json")) if file.stem < f"week_{monday}"]
    before = json.loads(earlier[-1].read_text(encoding="utf-8")) if earlier else {"log_began": files[0].stem, "last_use": {}}
    last_use = before["last_use"] | {program: use.last_use for program, use in uses.items()}
    end = monday + timedelta(days=7)
    return {
        "week": f"{monday} to {end - timedelta(days=1)}",
        "log_began": before["log_began"],
        "programs": {program: use.to_json() for program, use in sorted(uses.items(), key=lambda item: -item[1].cpu_seconds)},
        "unused": find_unused_programs(last_use, before["log_began"], end, paths.source),
        "unreadable_lines": unreadable,
        "last_use": last_use,
    }


def format_duration(seconds: float) -> str:
    return f"{seconds / 3600:.1f} h" if seconds >= 3600 else f"{seconds / 60:.1f} min" if seconds >= 60 else f"{seconds:.1f} s"


def list_top_programs(title: str, programs: dict[str, Any], key: str) -> list[str]:
    top = sorted((name for name in programs if programs[name][key]), key=lambda name: -programs[name][key])[:PROGRAMS_LISTED]
    if not top:
        return []
    lines = ["", title]
    for name in top:
        use = programs[name]
        starters = ", ".join(starter or "unknown" for starter in list(use["started_by"])[:3])
        lines.append(
            f"- {name}: {use['runs']} runs, {format_duration(use['seconds'])} in all, {format_duration(use['cpu_seconds'])} CPU, "
            f"exit 1: {use['exit_1']}, exit 2 or more: {use['exit_2_or_more']}, no end: {use['no_end']}; mostly started by {starters}"
        )
    return lines


def build_summary_message(summary: dict[str, Any], summary_file: Path) -> str:
    programs = summary["programs"]
    lines = [
        f"The runs of NN's programs on this machine from {summary['week']} (UTC): {sum(use['runs'] for use in programs.values())} runs of {len(programs)} programs.",
        f"All programs are in {summary_file}. What the log leaves out, such as shell scripts, is in program_run_log__HLD, section 2.",
        "CPU includes the programs that a program started, so some time counts twice.",
        *list_top_programs("Most CPU:", programs, "cpu_seconds"),
        *list_top_programs("Most time in all (a program that waits or runs as a service is here too):", programs, "seconds"),
        *list_top_programs("Couldn't do their work most often (exit 2 or more):", programs, "exit_2_or_more"),
    ]
    if summary["unused"]:
        lines += ["", f"No run for {UNUSED_AFTER_DAYS} days or more:"]
        lines += [f"- {program}: {'last run ' + used[:10] if used else 'no run in the log'}" for program, used in summary["unused"].items()]
    lines += [
        "",
        "efficiency_manager: the first two lists show what is worth making faster.",
        "maintenance_manager: look at the programs that fail often."
        + (" Ask the owners of the unused ones whether they are still needed; a tool that is seldom needed may stay." if summary["unused"] else ""),
        "No answer needed.",
    ]
    return "\n".join(lines)


def replace_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    unfinished = path.with_name(f"{path.name}.unfinished")
    unfinished.write_bytes(content)
    unfinished.chmod(0o600)
    os.replace(unfinished, path)


def finish_week(monday: date, files: list[Path], paths: ProgramRunSummaryPaths, run: Runner, output: dict[str, Any]) -> None:
    """Sum up, send and compress one week; output says how far it came."""
    archive = paths.runs / f"week_{monday}.jsonl.gz"
    if not archive.exists():  # else a former run stopped while it deleted the daily files
        summary = sum_up_week(monday, files, paths)
        summary_file = paths.summaries / f"week_{monday}.json"
        replace_file(summary_file, json.dumps(summary, indent=2, ensure_ascii=False).encode())
        output["changed"] = True
        output["summaries"].append(str(summary_file))
        outcome = run_send_named_agent_message(SENDER, RECIPIENTS, build_summary_message(summary, summary_file), run)
        if not outcome.reached:
            raise RuntimeError(f"nobody got the summary {summary_file} ({outcome.problem}); the next run sends it again")
        if outcome.problem:
            missed = ", ".join(name for name in RECIPIENTS.split(",") if name not in outcome.sent)
            output["warnings"].append(f"{missed} didn't get the summary ({outcome.problem}). Send {missed} a message that names {summary_file}.")
        replace_file(archive, gzip.compress(b"".join(file.read_bytes() for file in files)))
    archived = gzip.decompress(archive.read_bytes())
    if lacking := [str(file) for file in files if file.read_bytes() not in archived]:
        raise RuntimeError(f"{archive} lacks lines of {', '.join(lacking)}, so nothing was deleted: add them to it by hand, then delete those files")
    output["changed"] = True
    for file in files:
        file.unlink()


def run_program_run_summary(paths: ProgramRunSummaryPaths, run: Runner, today: date, dry_run: bool) -> dict[str, Any]:
    if not (paths.runs / f"{today}.jsonl").exists():  # this run itself is in it, unless the log is broken
        raise FileNotFoundError(f"{paths.runs} has no file of today, so runs aren't being logged: find out why with src/nn/common/program_run_log__common.py")
    weeks = find_finished_weeks(paths.runs, today)
    output: dict[str, Any] = {"output_state": "summed_up" if weeks else "nothing_due", "changed": False, "dry_run": dry_run, "summaries": [], "warnings": []}
    if dry_run:
        output["changed"] = bool(weeks)
        output["planned_actions"] = [f"sum up, send and compress the week from {monday}" for monday in weeks]
        return output
    try:
        for monday, files in weeks.items():
            finish_week(monday, files, paths, run, output)
    except Exception as error:  # noqa: BLE001
        output |= {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return output


def run_program_run_summary_cli(
    argv: list[str] | None = None,
    paths: ProgramRunSummaryPaths | None = None,
    run: Runner = subprocess.run,
    today: date | None = None,
) -> int:
    parser = ToolArgumentParser(
        prog="uv run python -m nn.tools.program_run_summary",
        tool_name=TOOL_NAME,
        description=(
            f"Sum up each finished week of the log of program runs, send it to {RECIPIENTS}, and compress the week's lines. "
            "Exit 0 if that is done or nothing was due, 2 if it could not be done."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="say which weeks are due; write and send nothing")
    arguments = parser.parse_args(argv)
    try:
        output = run_program_run_summary(paths or ProgramRunSummaryPaths(), run, today or datetime.now(UTC).date(), arguments.dry_run)
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "changed": False, "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.tools.program_run_summary\n")
    sys.exit(2)
