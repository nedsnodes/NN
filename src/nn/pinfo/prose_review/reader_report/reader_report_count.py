"""The command count of reader_report: for each group, the sessions of its half, the reports, and what became of them."""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Container
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.pinfo.prose_review.reader_report.reader_report__common import Window, half_of_session
from nn.pinfo.prose_review.reader_report.report_records__common import GROUPS, join_same_reports, open_records, read_reports

TRIAL_AGENT = "nn-lifecycle-trial"  # started by tests, so it isn't in the trial


def count_reports(home: Path, window: Window | None, decisions: tuple[str, ...]) -> dict[str, Any]:
    records = open_records(home).read()
    reports = read_reports(home)
    distinct = join_same_reports(reports, records)
    sessions = count_sessions(home, window) if window else Counter()
    groups = []
    for kind, half in GROUPS:
        theirs = [report for report in distinct if report.first.group == (kind, half)]
        sent_ids = [sent_id for report in theirs if (sent_id := report.find_in(records.sent))]
        decided = Counter(records.sent[sent_id]["decision"] for sent_id in sent_ids)
        saved = [report for report in reports if report.group == (kind, half)]
        groups.append(
            {
                "kind": kind,
                "half": half,
                "sessions": sessions[half],
                "saved": len(saved),
                "left_out": sum(report.id in records.left_out for report in saved),
                "distinct": len(theirs),
                "sent": len(sent_ids),
                **{decision: decided[decision] for decision in decisions},
                "undecided": decided[None],
            }
        )
    shown_window = {"start": window.start.isoformat(), "end": window.end.isoformat()} if window else None
    return {"output_state": "counted", "window": shown_window, "groups": groups}


def count_sessions(home: Path, window: Window) -> Counter[str]:
    """How many sessions of named agents began in the week, by half."""
    agents = read_nn_agents_config(nn_agents_config_path(home)).get("agents", {}).keys() - {TRIAL_AGENT}
    transcripts = [path for path in (home / ".claude" / "projects").rglob("*.jsonl") if "subagents" not in path.parts]
    return Counter(half_of_session(session) for session in {path.stem for path in transcripts if _is_in_trial(path, window, agents)})


def _is_in_trial(transcript: Path, window: Window, agents: Container[str]) -> bool:
    """Whether a named agent's session began in the week and wasn't started with claude -p. It reads only as many lines as it needs."""
    began = entrypoint = None
    is_named = False
    with transcript.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            # Reading the JSON of each line would take minutes for all the transcripts.
            if not ((began is None and '"timestamp"' in line) or (entrypoint is None and '"entrypoint"' in line) or '"agent-name"' in line):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            if began is None and (began := _read_time(entry.get("timestamp"))) and not window.holds(began):
                return False
            if entrypoint is None and (entrypoint := entry.get("entrypoint")) == "sdk-cli":
                return False
            is_named = is_named or (entry.get("type") == "agent-name" and entry.get("agentName") in agents)
            if began and entrypoint and is_named:
                return True
    return began is not None and is_named


def _read_time(timestamp: object) -> datetime | None:
    try:
        time = datetime.fromisoformat(str(timestamp))
    except ValueError:
        return None
    return time if time.tzinfo else None


if __name__ == "__main__":
    print("reader_report: Run the package instead: uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report", file=sys.stderr)
    sys.exit(2)
