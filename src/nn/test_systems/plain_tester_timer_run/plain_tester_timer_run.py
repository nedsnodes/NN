"""Have codex, and for some of them Claude too, test a share of the open pull requests, and tell their authors what they found (test_systems__contract, section 10).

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
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from nn import log_unusual_event
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.command_run__common import run_command
from nn.common.json_file__common import append_json_line
from nn.common.nn_agents_config__common import find_branch_agent, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file

PLAIN_TESTER_TOOL_NAME = "plain_tester_timer_run"
SHARE = 0.5
CLAUDE_SHARE = 0.25  # of all pull requests that change code: half of those that codex tests
CODEX_RESTS_UNTIL = datetime(2027, 1, 6, 1, 48, tzinfo=UTC)  # until its weekly limit starts anew, codex is kept for reviews, and Claude tests in its place
DAY_LIMIT_USD = 190  # both testers together cost 2 to 9 dollars a pull request, so a day stays about under the 200 above which the user must agree
UNKNOWN_COST_USD = 5
FINDINGS_MAX = 10  # of each tester
NO_SUCH_PAGE = 1  # the exit code of nn-gdocs read; most folders have no contract
NAMES_WITHOUT_CONTRACT = ("", "src", "nn", "tests", "docs")
GITHUB_REPO = "nedsnodes/NN"
OWNER = "test_systems_manager"
JAILED_RUN = [sys.executable, "-m", "nn.test_systems.plain_tester_timer_run.jailed_run"]
JAILED_RUN_LIMIT_S = 3600  # jailed_run stops codex and pytest sooner itself
PROMPT_FILE = Path(__file__).with_name("plain_tester__prompt.md")
PULL_REQUEST_FIELDS = "number,title,body,headRefName,headRefOid,isCrossRepository,files"
FINDING_FIELDS = ("title", "input", "expected", "happened", "harm", "proof")

MESSAGE = """Plain testing found {count} in your pull request {number} (branch {branch}, commit {head}). Tested by {testers}, on trial: each got the finished change and tried it out, without seeing what another one found. Each finding below was seen by running the code.
https://github.com/{repo}/pull/{number}

{findings}

Treat each like a review finding: repair it, or decline it if it isn't worth mending. The findings can't stop the merge. For each, add a line to the pull request's description that begins with "Plain tester" and its number, and says one of these:
- repaired, and which test now guards it. The test side makes that test from the proof named below the finding. If no test is worth it by tests_worth_writing_rules, say why instead.
- declined, and why.
- the same as another finding of this message, and which.
If the pull request has merged, repair a real bug in a new one.
Only the test side opens the proofs: if you write the code, ask your test_manager instead.
If the branch is named for another agent, pass this on to that agent. Nobody waits for an answer."""
SHOWN_FINDING = """{number}. ({tester}) {title}
   Input: {input}
   Should happen: {expected}
   Happened: {happened}
   Harm: {harm}
   Proof: {proof_file}"""
ALSO_WITHOUT_CHANGE = "\n   The test fails without your change too."

Runner = Callable[..., subprocess.CompletedProcess]


class PlainTesterError(Exception):
    """An outside program failed, so there is no result."""


def run_program(run: Runner, command: list[str]) -> str:
    return run_command(command, run, timeout=600, error=PlainTesterError).stdout


def is_code_outside_tests(path: str) -> bool:
    file = PurePosixPath(path)
    return file.suffix in (".py", ".sh") and "tests" not in file.parts[:-1] and not file.name.endswith("__test.py") and file.name != "conftest.py"


def read_draw(number: int) -> float:
    """The number from 0 to 1 that decides, for good, which testers a pull request gets."""
    return int(hashlib.sha256(f"{PLAIN_TESTER_TOOL_NAME}:{number}".encode()).hexdigest()[:8], 16) / 2**32


def choose_testers(number: int, now: datetime) -> list[str]:
    """Claude tests only what codex tests too, so that the two can be compared on the same changes, or all of it while codex rests."""
    if now < CODEX_RESTS_UNTIL:
        return ["claude"]
    return ["codex", "claude"] if read_draw(number) < CLAUDE_SHARE else ["codex"]


def find_due_pull_request(run: Runner, log: list[dict]) -> dict | None:
    choice = ["--repo", GITHUB_REPO, "--state", "open", "--base", "main", "--draft=false", "--limit", "200"]
    pull_requests = json.loads(run_program(run, ["gh", "pr", "list", *choice, "--json", PULL_REQUEST_FIELDS]))
    tested = {line["number"] for line in log}
    due = [
        pull_request
        for pull_request in pull_requests
        if pull_request["number"] not in tested
        and not pull_request["isCrossRepository"]  # NN is public, and a tester's jail holds the login of its model
        and read_draw(pull_request["number"]) < SHARE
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
    run_in_folder = partial(run, env={**os.environ, "NN_GDOCS_DEFAULT_FOLDER": str(config.get("folder_id", ""))})
    nn_gdocs = home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"
    texts: dict[str, str] = {}
    for file in changed_files:
        for name in (parent.name for parent in PurePosixPath(file).parents if parent.name not in NAMES_WITHOUT_CONTRACT):
            title = f"{name}__contract"
            if title not in texts:
                try:
                    texts[title] = run_nn_gdocs(["read", title], account="claude", nn_gdocs=nn_gdocs, run=run_in_folder)["text"]
                except NnGdocsError as error:
                    texts[title] = ""
                    if error.exit_code != NO_SUCH_PAGE:
                        log_unusual_event(
                            "6ae60850ce6a4a58b6e9175d69c80a86", "program_failed", "A contract couldn't be read, so the testers do without it", error, page=title
                        )
            if texts[title]:
                (folder / f"{title}.md").write_text(texts[title], encoding="utf-8")
                break


def prepare_case(run: Runner, home: Path, pull_request: dict, case: Path) -> None:
    """Put into the folder case all that the testers get, except their briefs."""
    repo, head = home / "NN", pull_request["headRefOid"]
    git = ["git", "-C", str(repo)]
    shutil.rmtree(case, ignore_errors=True)
    (case / "in").mkdir(parents=True)
    base = run_program(run, [*git, "merge-base", "origin/main", head]).strip()
    changed_files = run_program(run, [*git, "-c", "core.quotePath=false", "diff", "--name-only", base, head]).splitlines()
    make_checkout(run, repo, base, case / "before", changed_files)
    make_checkout(run, repo, head, case / "after", changed_files)
    (case / "in/description.md").write_text(f"# {pull_request['title']}\n\n{pull_request['body']}\n", encoding="utf-8")
    (case / "in/change.diff").write_text(run_program(run, [*git, "diff", base, head]), encoding="utf-8")
    write_contracts(run, home, changed_files, case / "in")


def read_findings(handin: Path) -> list[dict] | None:
    """What a tester handed in, or None if that is no list of findings."""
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
    command = [*JAILED_RUN, "--proof", str(proof), "--checkout", str(checkout)]
    try:
        done = run(command, capture_output=True, text=True, timeout=JAILED_RUN_LIMIT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: False, 1: True}.get(done.returncode)


def build_message(pull_request: dict, lines: list[dict], case: Path) -> str:
    """Number the findings to show through all testers, and put them into one text."""
    shown = [(line["tester"], finding) for line in lines for finding in line["findings"] if finding["fails_with_change"]]
    texts = []
    for number, (tester, finding) in enumerate(shown, 1):
        finding["number"] = number
        proof_file = find_proof(case, tester, finding)
        texts.append(SHOWN_FINDING.format(tester=tester, proof_file=proof_file, **finding) + (ALSO_WITHOUT_CHANGE if finding["fails_without_change"] else ""))
    return MESSAGE.format(
        count="1 fault" if len(shown) == 1 else f"{len(shown)} faults",
        number=pull_request["number"],
        branch=pull_request["headRefName"],
        head=pull_request["headRefOid"][:7],
        testers=" and ".join(line["tester"] for line in lines if line["output_state"] == "tested"),
        repo=GITHUB_REPO,
        findings="\n".join(texts),
    )


def find_recipient(branch: str, home: Path) -> str:
    return find_branch_agent(branch, set(read_nn_agents_config(nn_agents_config_path(home))["agents"])) or OWNER


def find_proof(case: Path, tester: str, finding: dict) -> Path:
    return case / tester / "handin" / (Path(finding["proof"]).name or "no_proof_named")


def run_tester(run: Runner, case: Path, line: dict) -> None:
    """Have the line's tester test the prepared case. Fills in the line: its state, its cost and what it handed in."""
    tester, began = line["tester"], time.monotonic()
    handin = case / tester / "handin"
    handin.mkdir(parents=True)
    try:
        brief = read_prompt_file(PROMPT_FILE, case=case, handin=handin, findings_max=FINDINGS_MAX)
        line["cost_usd"] = None  # from here on, it isn't known
        command = [*JAILED_RUN, "--tester", tester, "--handin", str(handin), "--case", str(case)]
        answer = json.loads(run_command(command, run, timeout=JAILED_RUN_LIMIT_S, error=PlainTesterError, input=brief).stdout)
        line["cost_usd"] = answer["cost_usd"]
        if answer["problem"]:
            line["reasons"].append(f"{tester}: {answer['problem']}")
        findings = read_findings(handin)
        if findings is None:
            line["output_state"] = "no_result"
            line["reasons"].append(f"{tester} ended with exit code {answer['exit_code']} and left no list of findings")
        else:
            line["output_state"] = "tested"
            line["claimed"] = len(findings)
            line["findings"] = [{**finding, "number": None} for finding in findings[:FINDINGS_MAX]]
    except Exception as error:  # noqa: BLE001 - the other tester's findings must still be sent
        fail_line(line, f"{tester}: {type(error).__name__}: {error}")
    line["seconds"] = round(time.monotonic() - began)


def fail_line(line: dict, error: Exception | str) -> None:
    line["output_state"] = "error"
    line["reasons"].append(error if isinstance(error, str) else f"{type(error).__name__}: {error}")


def send_findings(run: Runner, home: Path, pull_request: dict, case: Path, lines: list[dict]) -> None:
    with_shown = [line for line in lines if any(finding["fails_with_change"] for finding in line["findings"])]
    if not with_shown:
        return
    recipient = find_recipient(pull_request["headRefName"], home)
    message = build_message(pull_request, lines, case)
    outcome = run_send_named_agent_message(PLAIN_TESTER_TOOL_NAME, recipient, message, run)
    if outcome.refused:  # as while the author's session changes over: the message then waits for its next prompt
        outcome = run_send_named_agent_message(PLAIN_TESTER_TOOL_NAME, recipient, message, run, can_wait=True)
    if outcome.reached:
        for line in with_shown:
            line["sent_to"] = recipient
        return
    what = "didn't reach" if outcome.refused else "may or may not have reached"
    for line in lines:
        fail_line(line, f"the findings {what} {recipient}: {outcome.problem}")


def test_pull_request(run: Runner, home: Path, pull_request: dict, case: Path, lines: list[dict]) -> None:
    """Have the testers test the pull request at the same time, run their proofs again and send the author what these show. Fills in the lines."""
    prepare_case(run, home, pull_request, case)
    with ThreadPoolExecutor(len(lines)) as pool:
        list(pool.map(lambda line: run_tester(run, case, line), lines))
    for line in lines:
        for finding in line["findings"]:
            proof = find_proof(case, line["tester"], finding)
            finding["fails_with_change"] = run_proof(run, proof, case / "after")
            finding["fails_without_change"] = run_proof(run, proof, case / "before")
    send_findings(run, home, pull_request, case, lines)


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
    # Before there is a line for the log: that a fetch fails, as when another one runs, says nothing about the pull request.
    run_program(run, ["git", "-C", str(home / "NN"), "fetch", "--quiet", "origin"])
    case = home / ".local/state/nn-agents/plain_tester" / str(number)
    common = {"at": now().isoformat(), "number": number, "head_sha": pull_request["headRefOid"], "branch": pull_request["headRefName"]}
    # Until a tester is done, its line says error, so that whatever happens is in the log.
    empty = {"output_state": "error", "cost_usd": 0, "seconds": 0, "claimed": 0, "sent_to": None}
    lines = [{**common, "tester": tester, **empty, "reasons": [], "findings": []} for tester in choose_testers(number, now())]
    began = time.monotonic()
    try:
        test_pull_request(run, home, pull_request, case, lines)
    except Exception as error:  # noqa: BLE001 - the log must have the lines, or the next run takes up, and pays for, the same pull request again
        for line in lines:
            fail_line(line, error)
    finally:
        for line in lines:
            append_json_line(log_file, line)
        for folder in ("before", "after", "in"):
            shutil.rmtree(case / folder, ignore_errors=True)
    states = {line["output_state"] for line in lines}
    costs = [line["cost_usd"] for line in lines]
    return {
        "output_state": next(state for state in ("error", "no_result", "tested") if state in states),
        "changed": True,
        "number": number,
        "shown": sum(finding["number"] is not None for line in lines for finding in line["findings"]),
        "sent_to": next((line["sent_to"] for line in lines if line["sent_to"]), None),
        "cost_usd": None if None in costs else sum(costs),
        "seconds": round(time.monotonic() - began),
        "reasons": list(dict.fromkeys(reason for line in lines for reason in line["reasons"])),
    }


def main(
    arguments: Sequence[str],
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = ToolArgumentParser(
        tool_name=PLAIN_TESTER_TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.test_systems.{PLAIN_TESTER_TOOL_NAME}",
        description="Have the plain testers test one open pull request that is due, and tell its author what they found. Exit 0, or 2 if something failed.",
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
