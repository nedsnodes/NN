"""Run transcript_sweep for the hourly timer: log each run, and hand new judge-worthy flags to maintenance-manager.

Each run sweeps the last 65 minutes (5 minutes of overlap, so a late timer misses nothing) and appends one line to
~/.local/state/nn-agents/maintenance-manager/transcript-sweep.jsonl. A seen-flags file keeps each flag from being
reported twice. When a hard_stop or denial flag is new, it posts one scratchpad entry to maintenance-manager, which
judges the window with Fable (NN Maintenance__hld §3). A flag whose post failed stays unseen, so the next run retries.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.maintenance.transcript_sweep.transcript_sweep import JUDGE_KINDS, default_roots, sweep_transcripts

_TOOL_NAME = "transcript_sweep_timer_run"
SENDER = "transcript-sweep"
RECIPIENT = "maintenance-manager"
WINDOW_MINUTES = 65
SEEN_KEEP = timedelta(hours=3)  # longer than the window, so overlapping runs never report a flag again
MAX_FLAGS_POSTED = 10

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class TimerPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def state_folder(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance-manager"

    @property
    def runs_log(self) -> Path:
        return self.state_folder / "transcript-sweep.jsonl"

    @property
    def seen_file(self) -> Path:
        return self.state_folder / "transcript-sweep-seen.json"

    @property
    def config(self) -> Path:
        return self.home / ".config" / "nn-agents" / "nn-agents.json"

    @property
    def nn_gdocs(self) -> Path:
        return self.home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"


def flag_key(flag: dict[str, str]) -> str:
    return "|".join((flag["kind"], flag["agent"], flag["time"], flag["what"], flag["excerpt"][:120]))


def read_seen(path: Path, now: datetime) -> dict[str, str]:
    """Seen flag keys and when each was first seen, dropping entries older than SEEN_KEEP."""
    if not path.exists():
        return {}
    seen = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(seen, dict):
        raise TypeError(f"{path} is not a JSON object; delete it to start fresh (flags from the last hour may be reported again)")
    return {key: when for key, when in seen.items() if now - datetime.fromisoformat(when) < SEEN_KEEP}


def write_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


def build_judge_entry(new_flags: list[dict[str, str]], runs_log: Path) -> str:
    lines = [f"New hard-stop or denial flags from the hourly transcript sweep ({len(new_flags)}). Please judge them with Fable (NN Maintenance__hld §3):"]
    for flag in new_flags[:MAX_FLAGS_POSTED]:
        lines.append(f"- {flag['kind']}: {flag['agent']} at {flag['time']}, {flag['what']}: {flag['excerpt'][:160]}")
    if len(new_flags) > MAX_FLAGS_POSTED:
        lines.append(f"- … and {len(new_flags) - MAX_FLAGS_POSTED} more; all are in {runs_log}")
    lines.append(f"Full run results: {runs_log} (last line).")
    return "\n".join(lines)


def post_entry(body: str, paths: TimerPaths, docs_account: str, run: Runner) -> str | None:
    """Post body to maintenance-manager; return a warning if it couldn't be posted."""
    try:
        scratchpad = json.loads(paths.config.read_text(encoding="utf-8"))["scratchpad_id"]
        posted = run(
            [str(paths.nn_gdocs), "--account", docs_account, "entry-post", scratchpad, "--from", SENDER, "--to", RECIPIENT, body],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        return f"couldn't post the new flags to {RECIPIENT} ({type(error).__name__}: {error}); the next run will retry"
    if posted.returncode != 0:
        return f"couldn't post the new flags to {RECIPIENT} (nn-gdocs exit {posted.returncode}: {posted.stderr.strip()[:200]}); the next run will retry"
    return None


def run_transcript_sweep_timer(paths: TimerPaths, now: datetime, docs_account: str, run: Runner, dry_run: bool) -> dict[str, Any]:
    sweep = sweep_transcripts(default_roots(paths.home), WINDOW_MINUTES, now)
    seen = read_seen(paths.seen_file, now)
    new_flags = [flag for flag in sweep["flags"] if flag_key(flag) not in seen]
    to_judge = [flag for flag in new_flags if flag["kind"] in JUDGE_KINDS]
    result: dict[str, Any] = {
        "output_state": "posted" if to_judge else "nothing_to_judge",
        "dry_run": dry_run,
        "window": sweep["window"],
        "total_cost_usd": sweep["total_cost_usd"],
        "flag_counts": sweep["flag_counts"],
        "new_flags": new_flags,
        "warnings": list(sweep["warnings"]),
    }
    if dry_run:
        result["planned"] = [f"append a run line to {paths.runs_log}", f"record {len(new_flags)} new flags in {paths.seen_file}"]
        if to_judge:
            result["planned"].append(f"post {len(to_judge)} new hard-stop or denial flags to {RECIPIENT}")
        return result
    posted_ok = True
    if to_judge:
        warning = post_entry(build_judge_entry(to_judge, paths.runs_log), paths, docs_account, run)
        if warning:
            posted_ok = False
            result.update({"output_state": "error", "reasons": [warning]})
    stamp = now.isoformat(timespec="seconds")
    for flag in new_flags:
        if posted_ok or flag["kind"] not in JUDGE_KINDS:
            seen[flag_key(flag)] = stamp
    paths.runs_log.parent.mkdir(parents=True, exist_ok=True)
    with paths.runs_log.open("a", encoding="utf-8") as log:
        log.write(json.dumps({"time": stamp, **{k: result[k] for k in ("output_state", "total_cost_usd", "flag_counts", "new_flags")}}) + "\n")
    write_atomically(paths.seen_file, json.dumps(seen, indent=1))
    return result


_EXIT_CODES = {"nothing_to_judge": 0, "posted": 1, "error": 2}


def run_transcript_sweep_timer_cli(
    argv: list[str] | None = None, paths: TimerPaths | None = None, now: datetime | None = None, run: Runner = subprocess.run
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.maintenance.transcript_sweep_timer_run",
        description=(
            "Sweep the last 65 minutes of NN transcripts, log the run, and post any new hard-stop or denial flags to "
            "maintenance-manager on the scratchpad. Exit 0 if nothing new needs judging, 1 if new flags were posted, "
            "2 if it could not sweep or post."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that posts (default claude)")
    parser.add_argument("--dry-run", action="store_true", help="sweep and report, but write no files and post nothing")
    args = parser.parse_args(argv)
    try:
        result = run_transcript_sweep_timer(paths or TimerPaths(), now or datetime.now(UTC), args.docs_account, run, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{_TOOL_NAME}: {type(exc).__name__}: {exc}\n")
        print(json.dumps({"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}))
        return 2
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {'; '.join(result['reasons'])}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return _EXIT_CODES[result["output_state"]]


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.maintenance.transcript_sweep_timer_run\n")
    sys.exit(2)
