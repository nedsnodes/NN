"""Runaway-loop guard: record a job's estimated run cost and refuse a run that would take its rolling 24-hour spend past the cap.

Not a budget (the user, 2026-12-10: cost is irrelevant until NN runs at full scale). The default cap sits well above any
job's normal daily spend, so only a loop that runs far more often than planned reaches it. On exit 1 the caller skips the
run and alerts agent_systems_manager, which passes on what nn-leader must see.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import NoReturn

from nn.agent_systems.named_agents.send_named_agent_message import COMMAND as SEND_MESSAGE_COMMAND

_COMMAND = "uv run python -m nn.operations.efficiency.daily_spend_cap"
_DEFAULT_CAP = Decimal(100)  # normal jobs spend at most about $11 a day (4 Fable judge runs at $2.77)
_DAY_SECONDS = 24 * 60 * 60


def _usd(value: str | Decimal) -> Decimal:
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("USD amount must be a finite non-negative number") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("USD amount must be a finite non-negative number")
    return amount


def _job_name(value: str) -> str:
    if not value.strip():
        raise ValueError("job name must not be blank")
    return value


def reserve_daily_spend(
    job: str,
    cost_usd: Decimal,
    cap_usd: Decimal = _DEFAULT_CAP,
    *,
    ledger_dir: Path | None = None,
    now: float | None = None,
) -> dict:
    """Record an admitted run and return its result, or refuse it without appending."""
    _job_name(job)
    cost_usd = _usd(cost_usd)
    cap_usd = _usd(cap_usd)
    if ledger_dir is None:
        ledger_dir = Path.home() / ".local" / "state" / "nn-agents" / "spend"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    path = ledger_dir / "runs.jsonl"

    with path.open("a+b") as ledger:
        # Keep the lock from the first read through the append so concurrent jobs
        # cannot both reserve the same remaining budget.
        fcntl.flock(ledger, fcntl.LOCK_EX)
        timestamp = time.time() if now is None else now
        total = cost_usd
        ledger.seek(0)
        for number, line in enumerate(ledger, start=1):
            try:
                if not line.endswith(b"\n"):
                    raise ValueError("unfinished record")
                entry = json.loads(line)
                recorded_at, recorded_job = entry["timestamp"], entry["job"]
                if isinstance(recorded_at, bool) or not isinstance(recorded_at, int | float) or not math.isfinite(recorded_at):
                    raise ValueError("invalid timestamp")
                if not isinstance(entry["cost_usd"], str) or not isinstance(recorded_job, str):
                    raise TypeError("cost_usd and job must be strings")
                recorded_cost = _usd(entry["cost_usd"])
                _job_name(recorded_job)
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
                raise ValueError(f"Invalid spend record at {path}:{number}. Restore the ledger before retrying.") from exc
            if recorded_job == job and timestamp - _DAY_SECONDS < recorded_at <= timestamp:
                total += recorded_cost

        result = {"output_state": "recorded", "reasons": [], "warnings": [], "total_usd": str(total), "cap_usd": str(cap_usd)}
        if total > cap_usd:
            result["output_state"] = "over_cap"
            message = f"daily_spend_cap refused {job}: USD {total} in 24 hours would exceed the USD {cap_usd} cap"
            result["reasons"].append(
                f"Job {job} would spend USD {total} in 24 hours, exceeding the USD {cap_usd} cap, which suggests a runaway loop. "
                f'Skip this run and message agent_systems_manager: "{message}". Without SendMessage, run: '
                f'{SEND_MESSAGE_COMMAND} --from YOUR-NAME --to agent_systems_manager "{message}"'
            )
            return result

        record = (json.dumps({"job": job, "timestamp": timestamp, "cost_usd": str(cost_usd)}) + "\n").encode("utf-8")
        offset = ledger.tell()
        if os.write(ledger.fileno(), record) != len(record):
            ledger.truncate(offset)
            raise OSError(f"Incomplete append to {path}. The run was not recorded.")
        return result


class _SpendArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"daily_spend_cap: error: {message}\n")


def run_daily_spend_cap_cli(argv: list[str] | None = None, *, ledger_dir: Path | None = None) -> int:
    parser = _SpendArgumentParser(
        prog=_COMMAND,
        description="Runaway-loop guard: record a job's run cost. Exit 0 if recorded, 1 if it would pass the cap (skip the run and alert agent_systems_manager), 2 on error.",
    )
    parser.add_argument("job", help="job name used to track spending")
    parser.add_argument("cost_usd", help="estimated cost of this run in USD")
    parser.add_argument("--cap-usd", default=str(_DEFAULT_CAP), help="USD per rolling 24 hours that only a runaway loop should reach (default: %(default)s)")
    args = parser.parse_args(argv)
    try:
        job = _job_name(args.job)
        cost_usd = _usd(args.cost_usd)
        cap_usd = _usd(args.cap_usd)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        result = reserve_daily_spend(job, cost_usd, cap_usd, ledger_dir=ledger_dir)
        code = 1 if result["output_state"] == "over_cap" else 0
    except Exception as exc:  # noqa: BLE001 - report unexpected failures as exit 2
        result = {"output_state": "error", "reasons": [str(exc)], "warnings": []}
        code = 2
    if code:
        print(f"daily_spend_cap: {' '.join(result['reasons'][0].split())}", file=sys.stderr)
    print(json.dumps(result))
    return code


if __name__ == "__main__":
    sys.stderr.write(f"daily_spend_cap: Run the package instead: {_COMMAND}\n")
    sys.exit(2)
