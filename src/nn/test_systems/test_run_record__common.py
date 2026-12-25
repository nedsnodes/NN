"""Record an end_to_end_test or outside_dependency_test run and alert TEST_ALERT_RECIPIENT on failure (NN Test Systems__hld §4.3 and §5).

Every run appends one results line to RESULTS_FOLDER/SUITE.jsonl and rewrites RESULTS_FOLDER/SUITE.last-run.
On fail, no_answer or error it also writes an alert file to RESULTS_FOLDER/alerts/ (so the failure is kept even
when the message fails) and sends TEST_ALERT_RECIPIENT one message.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message

TEST_ALERT_RECIPIENT = "maintenance_manager"  # it passes each failure to the agent who can fix it
TEST_ALERT_STATES = ("fail", "no_answer", "error")
TEST_ALERT_KINDS = {
    "fail": "FAILED",
    "no_answer": "could not reach a verdict (no_answer: something outside NN was unavailable, so this is not a code regression)",
    "error": "could not run (error: its inputs or setup on ned-box are broken)",
}

Runner = Callable[..., subprocess.CompletedProcess]


def recorded_results_file(results_folder: Path, suite: str) -> Path:
    return results_folder / f"{suite}.jsonl"


def recorded_last_run_stamp(results_folder: Path, suite: str) -> Path:
    """Holds the started_at of the suite's last recorded run; the end_to_end_test stamps outside_dependency_test reads it."""
    return results_folder / f"{suite}.last-run"


def write_test_result(output: dict, results_folder: Path, suite: str) -> Path | None:
    """Append the results line and rewrite the stamp; on fail, no_answer or error, write and return an alert file."""
    results_folder.mkdir(parents=True, exist_ok=True)
    with recorded_results_file(results_folder, suite).open("a", encoding="utf-8") as results:
        results.write(json.dumps(output) + "\n")
    recorded_last_run_stamp(results_folder, suite).write_text(output["started_at"] + "\n", encoding="utf-8")
    if output["output_state"] not in TEST_ALERT_STATES:
        return None
    alerts = results_folder / "alerts"
    alerts.mkdir(parents=True, exist_ok=True)
    alert = alerts / f"{suite}-{output['started_at'].replace(':', '')}.json"
    alert.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    return alert


def read_alert_scratchpad_id(path: Path) -> str:
    config = json.loads(path.read_text(encoding="utf-8"))
    scratchpad_id = config.get("scratchpad_id") if isinstance(config, dict) else None
    if not isinstance(scratchpad_id, str) or not scratchpad_id:
        raise ValueError(f"{path} has no scratchpad_id")
    return scratchpad_id


def send_test_alert(body: str, alert: Path, *, sender: str, run: Runner) -> str | None:
    """Send body to TEST_ALERT_RECIPIENT; return a warning if it wasn't delivered."""
    outcome = run_send_named_agent_message(sender, TEST_ALERT_RECIPIENT, body, run)
    return None if outcome.reached else f"couldn't send the alert to {TEST_ALERT_RECIPIENT} ({outcome.problem}); it is in {alert}"
