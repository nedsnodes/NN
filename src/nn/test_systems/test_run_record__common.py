"""Record an end_to_end_test or outside_dependency_test run and alert TEST_ALERT_RECIPIENT on failure (test_systems__contract, section 4).

Every run appends one results line to RESULTS_FOLDER/SUITE.jsonl.
On fail, step_malfunctioned or error it also writes an alert file to RESULTS_FOLDER/alerts/ (so the failure is kept even
when the message fails) and sends TEST_ALERT_RECIPIENT one message, also when a file can't be written.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.json_file__common import append_json_line

TEST_ALERT_RECIPIENT = "maintenance_manager"  # it passes each failure to the agent who can fix it
TEST_ALERT_STATES = ("fail", "step_malfunctioned", "error")
TEST_ALERT_KINDS = {
    "fail": "FAILED",
    "step_malfunctioned": "could not reach a verdict (step_malfunctioned: something outside NN was unavailable, so this is not a code regression)",
    "error": "could not run (error: its inputs or setup on ned-box are broken)",
}

Runner = Callable[..., subprocess.CompletedProcess]


def recorded_results_file(results_folder: Path, suite: str) -> Path:
    return results_folder / f"{suite}.jsonl"


def record_test_result(output: dict, results_folder: Path, suite: str, *, subject: str, details: str, next_run: str, sender: str, run: Runner) -> None:
    """Append the results line; on fail, step_malfunctioned or error, also write an alert file and send one message.

    The message has SUBJECT with what happened, where the results are, and DETAILS, which say how to run the suite again. After
    step_malfunctioned it also has NEXT_RUN: when the timer runs the suite again, and what to do until then. Whatever goes wrong is
    added to output's warnings.
    """
    results = recorded_results_file(results_folder, suite)
    try:
        append_json_line(results, output)
        where = f"Results: {results}."
    except OSError as error:
        output["warnings"].append(f"couldn't record the result in {results}: {error}")
        where = f"The result couldn't be recorded in {results} ({error})."
    if output["output_state"] not in TEST_ALERT_STATES:
        return
    alert = results_folder / "alerts" / f"{suite}-{output['started_at'].replace(':', '')}.json"
    try:
        alert.parent.mkdir(parents=True, exist_ok=True)
        alert.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
        where += f" Alert file: {alert}."
    except OSError as error:
        output["warnings"].append(f"couldn't write the alert file {alert}: {error}")
        where += f" The alert file {alert} couldn't be written ({error})."
    body = f"{subject} {TEST_ALERT_KINDS[output['output_state']]}: {'; '.join(output['reasons'])}.\n{where}\n{details}"
    if output["output_state"] == "step_malfunctioned":
        body += f"\n{next_run}"
    outcome = run_send_named_agent_message(sender, TEST_ALERT_RECIPIENT, body, run)
    if not outcome.reached:
        output["warnings"].append(f"couldn't send the alert to {TEST_ALERT_RECIPIENT} ({outcome.problem}). {where}")
