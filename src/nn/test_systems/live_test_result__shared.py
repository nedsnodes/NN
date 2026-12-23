"""Record a live-test or canary run and alert nn-leader on failure (NN Test Systems__hld §4.3 and §5).

Every run appends one results line to RESULTS_FOLDER/SUITE.jsonl and rewrites RESULTS_FOLDER/SUITE.last-run.
On fail, no_answer or error it also writes an alert file to RESULTS_FOLDER/alerts/ (so the failure is kept even
when Drive is down) and posts one scratchpad entry to nn-leader.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

TEST_ALERT_RECIPIENT = "nn-leader"
TEST_ALERT_STATES = ("fail", "no_answer", "error")
TEST_ALERT_KINDS = {
    "fail": "FAILED",
    "no_answer": "could not reach a verdict (no_answer: something outside NN was unavailable, so this is not a code regression)",
    "error": "could not run (error: its inputs or setup on ned-box are broken)",
}

Runner = Callable[..., subprocess.CompletedProcess]


def live_test_results_file(results_folder: Path, suite: str) -> Path:
    return results_folder / f"{suite}.jsonl"


def live_test_last_run_stamp(results_folder: Path, suite: str) -> Path:
    """Holds the started_at of the suite's last recorded run; the live-suite stamps canary reads it."""
    return results_folder / f"{suite}.last-run"


def write_test_result(output: dict, results_folder: Path, suite: str) -> Path | None:
    """Append the results line and rewrite the stamp; on fail, no_answer or error, write and return an alert file."""
    results_folder.mkdir(parents=True, exist_ok=True)
    with live_test_results_file(results_folder, suite).open("a", encoding="utf-8") as results:
        results.write(json.dumps(output) + "\n")
    live_test_last_run_stamp(results_folder, suite).write_text(output["started_at"] + "\n", encoding="utf-8")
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


def post_test_alert(body: str, alert: Path, *, nn_gdocs: Path, alert_config: Path, docs_account: str, sender: str, run: Runner) -> str | None:
    """Post body to nn-leader on the scratchpad named in alert_config; return a warning if it couldn't be posted."""
    try:
        scratchpad = read_alert_scratchpad_id(alert_config)
        posted = run(
            [str(nn_gdocs), "--account", docs_account, "entry-post", scratchpad, "--from", sender, "--to", TEST_ALERT_RECIPIENT, body],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return f"couldn't post the alert to {TEST_ALERT_RECIPIENT} ({error}); it is in {alert}"
    if posted.returncode != 0:
        return f"couldn't post the alert to {TEST_ALERT_RECIPIENT} (nn-gdocs exit {posted.returncode}); it is in {alert}"
    return None
