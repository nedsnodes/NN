"""Print what the standard exercises took and cost each day, as a Markdown table (test_systems__contract, section 12).

Usage: uv run --project ~/NN python -m nn.test_systems.standard_exercises_run.standard_exercises_table [--days N]
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import read_JSON_lines
from nn.test_systems.standard_exercises_run.standard_exercises_run import EXERCISES

TOKENS = ("new_input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")


def show_run(line: dict | None) -> list[str]:
    """The four cells of one exercise on one day."""
    if line is None:
        return ["", "", "", ""]
    tokens = None if line["output_tokens"] is None else f"{sum(line[name] for name in TOKENS) / 1000:.0f}"
    dollars = None if line["cost_usd"] is None else f"{line['cost_usd']:.2f}"
    return [line["output_state"], f"{line['seconds'] / 60:.1f}", dollars or "?", tokens or "?"]


def build_table(lines: list[dict], days: int) -> str:
    last_runs: dict[str, dict[str, dict]] = {}
    for line in lines:
        last_runs.setdefault(line["at"][:10], {})[line["exercise"]] = line
    heads = ["Day", *(f"{name}{what}" for name in EXERCISES for what in ("", ": minutes", ": $", ": thousand tokens"))]
    rows = [heads, ["---"] * len(heads)]
    for day in sorted(last_runs)[-days:]:
        rows.append([day, *(cell for name in EXERCISES for cell in show_run(last_runs[day].get(name)))])
    return "\n".join(f"| {' | '.join(row)} |" for row in rows)


def main(arguments: Sequence[str], home: Path | None = None) -> int:
    parser = ToolArgumentParser(
        tool_name="standard_exercises_table",
        description="Print a Markdown table of the standard exercises, a row for each day. Exit 0 if it is printed, and 2 if the log can't be read.",
    )
    parser.add_argument("--days", type=int, default=20, help="how many days with a run to show, the newest last (default 20)")
    options = parser.parse_args(arguments)
    log = (home or Path.home()) / ".local/state/NN_logs/test_systems/standard_exercises.jsonl"
    try:
        table = build_table(read_JSON_lines(log), options.days)
    except Exception as error:  # noqa: BLE001 - whatever goes wrong, the caller gets a reason and exit code 2
        return print_tool_output("standard_exercises_table", {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}, {})
    print(table)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
