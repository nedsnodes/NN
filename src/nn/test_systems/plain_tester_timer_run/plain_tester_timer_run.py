"""Have codex test a share of the open pull requests, and tell their authors what it found (test_systems__contract, section 10).

Usage (a systemd timer on ned-box starts it every 5 minutes):
    uv run --project ~/NN python -m nn.test_systems.plain_tester_timer_run [--dry_run]
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from nn import log_unusual_event
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.common.nn_agents_config__common import find_branch_agent, nn_agents_config_path, read_nn_agents_config
from nn.common.prompt_file__common import read_prompt_file

PLAIN_TESTER_TOOL_NAME = "plain_tester_timer_run"
SHARE = 0.5
DAY_LIMIT_USD = 190  # a run costs 2 to 7 dollars, so a day stays under the 200 above which the user must agree
UNKNOWN_COST_USD = 5
FINDINGS_MAX = 10
NO_SUCH_PAGE = 1  # the exit code of nn-gdocs read; most folders have no contract
NAMES_WITHOUT_CONTRACT = ("", "src", "nn", "tests", "docs")
GITHUB_REPO = "nedsnodes/NN"
OWNER = "test_systems_manager"
LEADER_CONTACT = "coordination_manager"  # a program can't message nn-leader, which runs on the Mac
JAILED_RUN = [sys.executable, "-m", "nn.test_systems.plain_tester_timer_run.jailed_run"]
JAILED_RUN_LIMIT_S = 3600  # jailed_run stops codex and pytest sooner itself
PROMPT_FILE = Path(__file__).with_name("plain_tester__prompt.md")
PULL_REQUEST_FIELDS = "number,title,body,headRefName,headRefOid,files"
FINDING_FIELDS = ("title", "input", "expected", "happened", "harm", "proof")

MESSAGE = """A plain tester found {count} in your pull request {number} (branch {branch}, commit {head}). It is codex, on trial: it got the finished change and tried it out. Each finding below was seen by running the code.
https://github.com/{repo}/pull/{number}

{findings}

Treat each like a review finding: repair it, or decline it if it isn't worth mending. The findings can't stop the merge. For each, add a line to the pull request's description that begins with "Plain tester" and says repaired, or declined and why. If the pull request has merged, repair a real bug in a new one.
The tests that show the faults are in {proofs}. Only the test side opens that folder: if you write the code, ask your test_manager instead.
If the branch is named for another agent, pass this on to that agent. Nobody waits for an answer."""
SHOWN_FINDING = """{place}. {title}
   Input: {input}
   Should happen: {expected}
   Happened: {happened}
   Harm: {harm}"""
ALSO_WITHOUT_CHANGE = "\n   The test fails without your change too."

Runner = Callable[..., subprocess.CompletedProcess]


class PlainTesterError(Exception):
    """An outside program failed, so there is no result."""

    def __init__(self, message: str, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def run_program(run: Runner, command: list[str], **options: object) -> str:
    done = run(command, capture_output=True, text=True, timeout=600, **options)
    if done.returncode != 0:
        raise PlainTesterError(f"{' '.join(command[:5])} exited {done.returncode}: {(done.stderr or '').strip()[-300:]}", done.returncode)
    return done.stdout


def is_code_outside_tests(path: str) -> bool:
    file = PurePosixPath(path)
    return file.suffix in (".py", ".sh") and "tests" not in file.parts[:-1] and not file.name.endswith("__test.py")


def is_drawn(number: int) -> bool:
    return int(hashlib.sha256(f"{PLAIN_TESTER_TOOL_NAME}:{number}".encode()).hexdigest()[:8], 16) / 2**32 < SHARE


def find_due_pull_request(run: Runner, log: list[dict]) -> dict | None:
    choice = ["--repo", GITHUB_REPO, "--state", "open", "--base", "main", "--draft=false", "--limit", "200"]
    pull_requests = json.loads(run_program(run, ["gh", "pr", "list", *choice, "--json", PULL_REQUEST_FIELDS]))
    tested = {line["number"] for line in log}
    due = [
        pull_request
        for pull_request in pull_requests
        if pull_request["number"] not in tested
        and is_drawn(pull_request["number"])
        and any(is_code_outside_tests(file["path"]) for file in pull_request["files"])
    ]
    return min(due, key=lambda pull_request: pull_request["number"], default=None)


def add_up_day_cost(log: list[dict], now: datetime) -> float:
    pacific = ZoneInfo("America/Los_Angeles")
    today = now.astimezone(pacific).date()
    costs = [line["cost_usd"] for line in log if datetime.fromisoformat(line["at"]).astimezone(pacific).date() == today]
    return sum(UNKNOWN_COST_USD if cost is None else cost for cost in costs)


def make_checkout(run: Runner, repo: Path, commit: str, checkout: Path, changed_files: list[str]) -> None:
    """The code at this commit, with an environment for each project that holds a changed file."""
    checkout.mkdir()
    archive = checkout.with_suffix(".tar")
    run_program(run, ["git", "-C", str(repo), "archive", f"--output={archive}", commit])
    with tarfile.open(archive) as tar:
        tar.extractall(checkout, filter="data")
    archive.unlink()
    folders = {folder for file in changed_files for folder in PurePosixPath(file).parents}
    for folder in sorted(folders):
        if (checkout / folder / "pyproject.toml").exists():
            run_program(run, [*JAILED_RUN, "--sync", str(checkout / folder), "--checkout", str(checkout)])


def write_contracts(run: Runner, home: Path, changed_files: list[str], folder: Path) -> None:
    """For each changed file, the contract of the nearest folder above it that has one: the page FOLDER__contract, most often only in Drive."""
    config = read_nn_agents_config(nn_agents_config_path(home))
    environment = {**os.environ, "NN_GDOCS_DEFAULT_FOLDER": str(config.get("folder_id", ""))}
    nn_gdocs = str(home / ".local/share/nn-gdocs-venv/bin/nn-gdocs")
    texts: dict[str, str | None] = {}
    for file in changed_files:
        for name in (parent.name for parent in PurePosixPath(file).parents if parent.name not in NAMES_WITHOUT_CONTRACT):
            title = f"{name}__contract"
            if title not in texts:
                try:
                    texts[title] = run_program(run, [nn_gdocs, "--account", "claude", "read", title, "--format", "text"], env=environment)
                except (PlainTesterError, OSError, subprocess.TimeoutExpired) as error:
                    texts[title] = None
                    if getattr(error, "exit_code", None) != NO_SUCH_PAGE:
                        log_unusual_event(
                            "6ae60850ce6a4a58b6e9175d69c80a86", "program_failed", "A contract couldn't be read, so codex tests without it", error, page=title
                        )
            if text := texts[title]:
                (folder / f"{title}.md").write_text(text, encoding="utf-8")
                break


def prepare_case(run: Runner, home: Path, pull_request: dict, case: Path) -> str:
    """Put into the folder case all that codex gets, and return its brief."""
    repo, head = home / "NN", pull_request["headRefOid"]
    changed_files = [file["path"] for file in pull_request["files"]]
    shutil.rmtree(case, ignore_errors=True)  # what a run that failed before codex started has left
    for folder in (case / "in", case / "handin"):
        folder.mkdir(parents=True)
    run_program(run, ["git", "-C", str(repo), "fetch", "--quiet", "origin"])
    base = run_program(run, ["git", "-C", str(repo), "merge-base", "origin/main", head]).strip()
    make_checkout(run, repo, base, case / "before", changed_files)
    make_checkout(run, repo, head, case / "after", changed_files)
    (case / "in/description.md").write_text(f"# {pull_request['title']}\n\n{pull_request['body']}\n", encoding="utf-8")
    (case / "in/change.diff").write_text(run_program(run, ["git", "-C", str(repo), "diff", base, head]), encoding="utf-8")
    write_contracts(run, home, changed_files, case / "in")
    return read_prompt_file(PROMPT_FILE, case=case, findings_max=FINDINGS_MAX)


def read_findings(handin: Path) -> list[dict] | None:
    """What codex handed in, or None if that is no list of findings."""
    file = handin / "findings.json"
    if file.is_symlink() or not file.is_file():
        return None
    try:
        findings = json.loads(file.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(findings, list) or not all(isinstance(finding, dict) for finding in findings):
        return None
    return [{field: str(finding.get(field, "")) for field in FINDING_FIELDS} for finding in findings]


def run_proof(run: Runner, proof: Path, checkout: Path) -> bool | None:
    """Whether the proof's test fails on this code, or None if it couldn't run."""
    if proof.is_symlink() or not proof.is_file():
        return None
    done = run([*JAILED_RUN, "--proof", str(proof), "--checkout", str(checkout)], capture_output=True, text=True, timeout=JAILED_RUN_LIMIT_S)
    return {0: False, 1: True}.get(done.returncode)


def build_message(pull_request: dict, shown: list[dict], proofs: Path) -> str:
    texts = [
        SHOWN_FINDING.format(place=place, **finding) + (ALSO_WITHOUT_CHANGE if finding["fails_without_change"] else "")
        for place, finding in enumerate(shown, 1)
    ]
    return MESSAGE.format(
        count="1 fault" if len(shown) == 1 else f"{len(shown)} faults",
        number=pull_request["number"],
        branch=pull_request["headRefName"],
        head=pull_request["headRefOid"][:7],
        repo=GITHUB_REPO,
        findings="\n".join(texts),
        proofs=proofs,
    )


def find_recipient(branch: str, home: Path) -> str:
    author = find_branch_agent(branch, {*read_nn_agents_config(nn_agents_config_path(home))["agents"], "nn-leader"}) or OWNER
    return LEADER_CONTACT if author == "nn-leader" else author


def run_plain_tester(run: Runner, home: Path, pull_request: dict, case: Path, brief: str, line: dict) -> None:
    """Have codex test the prepared case, run its proofs again and send the author what they show. Fills in the line for the log."""
    done = run([*JAILED_RUN, "--codex", "--handin", str(case / "handin")], input=brief, capture_output=True, text=True, timeout=JAILED_RUN_LIMIT_S)
    if done.returncode != 0:
        raise PlainTesterError(f"jailed_run exited {done.returncode}: {(done.stderr or '').strip()[-300:]}")
    answer = json.loads(done.stdout)
    line["cost_usd"] = answer["cost_usd"]
    if answer["problem"]:
        line["reasons"].append(answer["problem"])
    findings = read_findings(case / "handin")
    if findings is None:
        line["output_state"] = "no_result"
        line["reasons"].append(f"codex ended with exit code {answer['exit_code']} and left no list of findings")
        return
    line["claimed"] = len(findings)
    for finding in findings[:FINDINGS_MAX]:
        proof = case / "handin" / (Path(finding["proof"]).name or "no_proof_named")
        finding["fails_with_change"] = run_proof(run, proof, case / "after")
        finding["fails_without_change"] = run_proof(run, proof, case / "before")
        line["findings"].append(finding)
    line["output_state"] = "tested"
    if shown := [finding for finding in line["findings"] if finding["fails_with_change"]]:
        recipient = find_recipient(pull_request["headRefName"], home)
        message = build_message(pull_request, shown, case / "handin")
        outcome = run_send_named_agent_message(PLAIN_TESTER_TOOL_NAME, recipient, message, run)
        if outcome.refused:  # as while the author's session changes over: the message then waits for its next prompt
            outcome = run_send_named_agent_message(PLAIN_TESTER_TOOL_NAME, recipient, message, run, can_wait=True)
        if outcome.reached:
            line["sent_to"] = recipient
        else:
            line["output_state"] = "error"
            line["reasons"].append(f"the findings didn't reach {recipient}: {outcome.problem}")


def run_due_pull_request(run: Runner, home: Path, now: Callable[[], datetime], *, dry_run: bool) -> dict:
    log_file = home / ".local/state/NN_logs/test_systems/plain_tester.jsonl"
    log = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()] if log_file.exists() else []
    pull_request = find_due_pull_request(run, log)
    if pull_request is None:
        return {"output_state": "nothing_due", "changed": False, "reasons": []}
    number = pull_request["number"]
    if (cost := add_up_day_cost(log, now())) >= DAY_LIMIT_USD:
        return {
            "output_state": "over_day_limit",
            "changed": False,
            "number": number,
            "reasons": [f"today's tests cost {cost:.2f} dollars, and the limit is {DAY_LIMIT_USD}"],
        }
    if dry_run:
        return {"output_state": "planned", "changed": True, "number": number, "reasons": []}
    case, began = home / ".local/state/nn-agents/plain_tester" / str(number), time.monotonic()
    line = {"at": now().isoformat(), "number": number, "head_sha": pull_request["headRefOid"], "branch": pull_request["headRefName"]}
    line |= {"output_state": "error", "cost_usd": None, "seconds": 0, "claimed": 0, "sent_to": None, "reasons": [], "findings": []}
    try:
        brief = prepare_case(run, home, pull_request, case)
        try:
            run_plain_tester(run, home, pull_request, case, brief, line)
        except Exception as error:  # noqa: BLE001 - codex may have run, so the log must have its line, or the next run pays for it again
            line["output_state"] = "error"
            line["reasons"].append(f"{type(error).__name__}: {error}")
        line["seconds"] = round(time.monotonic() - began)
        append_json_line(log_file, line)
    finally:
        for folder in ("before", "after", "in"):
            shutil.rmtree(case / folder, ignore_errors=True)
    shown = sum(finding["fails_with_change"] is True for finding in line["findings"])
    return {key: line[key] for key in ("output_state", "number", "sent_to", "cost_usd", "seconds", "reasons")} | {"changed": True, "shown": shown}


def main(
    arguments: Sequence[str],
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = ToolArgumentParser(
        tool_name=PLAIN_TESTER_TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.test_systems.{PLAIN_TESTER_TOOL_NAME}",
        description="Have codex test one open pull request that is due, and tell its author what it found. Exit 0, or 2 if something failed.",
    )
    parser.add_argument("--dry_run", action="store_true", help="say which pull request is due; test, send and save nothing")
    options = parser.parse_args(arguments)
    try:
        output = run_due_pull_request(run, home or Path.home(), now, dry_run=options.dry_run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output = {"output_state": "error", "changed": None, "reasons": [f"{type(error).__name__}: {error}"]}
    output["dry_run"] = options.dry_run
    return print_tool_output(PLAIN_TESTER_TOOL_NAME, output, dict.fromkeys(("nothing_due", "over_day_limit", "planned", "tested"), 0))


if __name__ == "__main__":
    print(f"{PLAIN_TESTER_TOOL_NAME}: run uv run --project ~/NN python -m nn.test_systems.{PLAIN_TESTER_TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
