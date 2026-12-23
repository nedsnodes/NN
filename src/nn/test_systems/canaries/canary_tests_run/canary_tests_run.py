"""Run NN's canary tests once and record the result: the job ned-box's daily systemd user timer runs.

Usage (the timer runs it daily; run it by hand the same way):
    uv run --project ~/NN python -m nn.test_systems.canaries.canary_tests_run [--dry-run]

Canary tests (*__canary_test.py, NN Test Systems__hld §5) check that the outside programs and APIs NN relies on
still behave as NN's code expects. Plain uv run pytest skips them; this job runs the files in CANARY_TEST_FILES
with pytest and reads pytest's JUnit report. A check that raises CanaryNoAnswer couldn't reach a verdict; any
other failure is a verdict.

Every run appends a results line to ~/.local/state/nn-tests/canaries.jsonl. On fail, no_answer or error it also
writes an alert file to ~/.local/state/nn-tests/alerts/ and posts one scratchpad entry to nn-leader.

Output is one JSON object on stdout. output_state: "pass" (every check passed), "fail" (a check failed),
"no_answer" (no check failed, but some couldn't reach a verdict), "error" (pytest couldn't run or collect the
canaries, or its report was unreadable). Exit 0 for pass, 1 for fail, 2 for no_answer and error. --dry-run runs
the canaries (they only read) and reports the verdict, but records nothing and posts nothing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from nn.test_systems.live_test_result__shared import TEST_ALERT_KINDS, live_test_results_file, post_test_alert, write_test_result

CANARY_TOOL_NAME = "canary_tests_run"
CANARY_SUITE = "canaries"
CANARY_SENDER = "canary-tests-run"
CANARY_EXIT_CODES = {"pass": 0, "fail": 1}
CANARY_PYTEST_TIMEOUT_S = 10 * 60
CANARY_NO_ANSWER_EXCEPTION = "CanaryNoAnswer"
CANARY_FOLDER = Path(__file__).resolve().parents[1]
CANARY_TEST_FILES = (
    "claude_cli__canary_test.py",
    "github_tokens__canary_test.py",
    "google_docs__canary_test.py",
    "live_suite_stamps__canary_test.py",
)

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class CanaryPaths:
    canary_folder: Path = CANARY_FOLDER
    results_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-tests")
    alert_config: Path = field(default_factory=lambda: Path.home() / ".config" / "nn-agents" / "nn-agents.json")
    nn_gdocs: Path = field(default_factory=lambda: Path.home() / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs")

    def canary_files(self) -> list[Path]:
        return [self.canary_folder / name for name in CANARY_TEST_FILES]


class CanaryRunError(Exception):
    """pytest couldn't run or collect the canaries, or its report was unreadable."""


def build_canary_pytest_command(python: str, files: Sequence[Path], junit: Path) -> list[str]:
    # The project's addopts ignore *__canary_test.py; replace them. Files named on the command line are
    # collected whatever python_files says.
    return [python, "-m", "pytest", "-o", "addopts=--import-mode=importlib", "-p", "no:cacheprovider", "-q", f"--junitxml={junit}", *map(str, files)]


def read_canary_junit(junit: Path) -> dict[str, dict]:
    """Each test's outcome ("pass", "fail" or "no_answer") and reason, keyed by file::test."""
    try:
        root = ElementTree.parse(junit).getroot()
    except (OSError, ElementTree.ParseError) as error:
        raise CanaryRunError(f"can't read pytest's report {junit}: {error}") from error
    checks: dict[str, dict] = {}
    for case in root.iter("testcase"):
        name = f"{case.get('classname', '').rsplit('.', 1)[-1]}::{case.get('name', '')}"
        problem = next((child for child in case if child.tag in ("failure", "error", "skipped")), None)
        if problem is None:
            checks[name] = {"outcome": "pass"}
            continue
        message = " ".join((problem.get("message") or problem.text or problem.tag).split())[:400]
        raised = message.split(":", 1)[0]  # pytest's message starts with the exception's qualified name
        outcome = "no_answer" if problem.tag != "skipped" and raised.rsplit(".", 1)[-1] == CANARY_NO_ANSWER_EXCEPTION else "fail"
        checks[name] = {"outcome": outcome, "reason": message if problem.tag != "skipped" else f"skipped: {message}"}
    return checks


def run_canary_tests(paths: CanaryPaths, run: Runner, python: str) -> dict:
    files = paths.canary_files()
    missing = [str(path) for path in files if not path.is_file()]
    if missing:
        raise CanaryRunError(f"canary files missing: {missing}")
    with tempfile.TemporaryDirectory(prefix="nn-canaries-") as folder:
        junit = Path(folder) / "junit.xml"
        try:
            completed = run(
                build_canary_pytest_command(python, files, junit), cwd=paths.canary_folder, capture_output=True, text=True, timeout=CANARY_PYTEST_TIMEOUT_S
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CanaryRunError(f"pytest failed to run: {type(error).__name__}: {error}") from error
        if completed.returncode not in (0, 1):  # 2 interrupted (a collection error), 3 internal, 4 usage, 5 nothing collected
            tail = (completed.stdout + completed.stderr).strip()[-400:]
            raise CanaryRunError(f"pytest exited {completed.returncode} without a verdict: {tail}")
        checks = read_canary_junit(junit)
    if not checks:
        raise CanaryRunError("pytest's report lists no canary checks")
    outcomes = {check["outcome"] for check in checks.values()}
    if completed.returncode == 0 and outcomes != {"pass"}:
        raise CanaryRunError(f"pytest exited 0 but its report shows {sorted(outcomes)}")
    if completed.returncode == 1 and outcomes == {"pass"}:
        raise CanaryRunError("pytest exited 1 but its report shows every check passed")
    state = "fail" if "fail" in outcomes else "no_answer" if "no_answer" in outcomes else "pass"
    reasons = [f"{name}: {check['reason']}" for name, check in checks.items() if check["outcome"] != "pass"]
    return {"output_state": state, "checks": {name: check["outcome"] for name, check in checks.items()}, "reasons": reasons}


def record_canary_result(output: dict, paths: CanaryPaths, run: Runner, docs_account: str) -> None:
    alert = write_test_result(output, paths.results_folder, CANARY_SUITE)
    if alert is None:
        return
    body = (
        f"Canary tests {TEST_ALERT_KINDS[output['output_state']]}: {'; '.join(output['reasons'])}. "
        f"Results: {live_test_results_file(paths.results_folder, CANARY_SUITE)}. Alert file: {alert}. "
        f"Rerun by hand on ned-box: uv run --project ~/NN python -m nn.test_systems.canaries.{CANARY_TOOL_NAME}"
    )
    warning = post_test_alert(body, alert, nn_gdocs=paths.nn_gdocs, alert_config=paths.alert_config, docs_account=docs_account, sender=CANARY_SENDER, run=run)
    if warning:
        output["warnings"].append(warning)


def build_canary_tests_run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"uv run --project ~/NN python -m nn.test_systems.canaries.{CANARY_TOOL_NAME}",
        allow_abbrev=False,
        description=(
            "Exit 0 if every canary check passed, 1 if one failed, 2 if it couldn't reach a verdict. Runs NN's canary tests "
            "(the outside programs and APIs NN relies on) and alerts nn-leader on failure."
        ),
    )
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that posts alerts (default claude)")
    parser.add_argument("--dry-run", action="store_true", help="run the canaries and report; record nothing, post nothing")
    return parser


def print_canary_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{CANARY_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return CANARY_EXIT_CODES.get(output["output_state"], 2)


def main(arguments: Sequence[str], paths: CanaryPaths | None = None, run: Runner = subprocess.run, python: str = sys.executable) -> int:
    paths = paths or CanaryPaths()
    args = build_canary_tests_run_parser().parse_args(arguments)
    output: dict = {"suite": CANARY_SUITE, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "dry_run": args.dry_run, "changed": True, "warnings": []}
    try:
        output.update(run_canary_tests(paths, run, python))
    except CanaryRunError as error:
        output.update({"output_state": "error", "reasons": [str(error)]})
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output.update({"output_state": "error", "reasons": [f"unexpected {type(error).__name__}: {error}"]})
    if args.dry_run:
        planned = [f"append a results line to {live_test_results_file(paths.results_folder, CANARY_SUITE)}"]
        if output["output_state"] != "pass":
            planned.append("write an alert file and post one scratchpad entry to nn-leader")
        output["planned_actions"] = planned
    else:
        try:
            record_canary_result(output, paths, run, args.docs_account)
        except Exception as error:  # noqa: BLE001 - recording must never hide the verdict already reached
            output["warnings"].append(f"couldn't record the result under {paths.results_folder}: {error}")
    summary = None if output["output_state"] == "pass" else f"{output['output_state']}: {'; '.join(output['reasons'])}"
    return print_canary_output(output, summary)


if __name__ == "__main__":
    sys.stderr.write(f"{CANARY_TOOL_NAME}: run it as a package: uv run --project ~/NN python -m nn.test_systems.canaries.{CANARY_TOOL_NAME}\n")
    sys.exit(2)
