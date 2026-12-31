"""Try the nn-gdocs of a pull request on real Google Docs before it merges, and post the result on the pull request.

Usage, on ned-box, from an agent's own worktree and session:
    uv run python -m nn.test_systems.nn_gdocs_end_to_end_test NUMBER [--no_comment]

It takes the head of the pull request, does random reads, edits, suggestions, comments and table changes with its nn-gdocs on three
fixed scratch docs, and compares after each step (random_edits). An episode that fails is run again, and then with main's nn-gdocs: only
one that fails twice and passes on main counts against the pull request. If Google can't be reached, with main's nn-gdocs either, the
result is a success too, so that an outage never holds up a merge. pull_request_merge lets a pull request that changes nn-gdocs merge only with a comment that says success.

Output is one JSON object on stdout. output_state: "passed", "google_unavailable" (both post success), "failed" (posts failure), or "error"
(posts nothing). Exit 0, 2, 1 and 2. Whatever isn't a plain pass is in the log with its steps: ~/.local/state/NN_logs/test_systems/.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.command_run__common import run_command
from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import append_json_line
from nn.test_systems.nn_gdocs_end_to_end_test.random_edits__common import RandomEditsReport, run_random_edits
from nn.test_systems.nn_gdocs_end_to_end_test.result_comment__common import CHECK_NAME, COMMAND, build_result_line

GITHUB_REPO = "nedsnodes/NN"
REPO = Path(__file__).resolve().parents[4]  # the checkout that this code is in
NN_GDOCS_PROJECT = "src/nn/tools/gdocs_tools/nn_gdocs"
LINKED_FROM_NN_GDOCS = "src/nn/common/program_run_log__common.py"  # nn-gdocs has a link to it, and drops its logging without a word if it isn't there
MAIN = "origin/main"
OWNER = "test_systems_manager"
# Each account has its own limit of requests at Google, so each has its own doc.
LANES = (
    ("1TVFpHo9Bo3DEofgUbn_Td3iE6P_HjuwiLeM837ytoi8", "claude"),
    ("1fDvtHqgg8Tg5-f7XlnmoaUy1h6ZE744rwawmhxhV9_s", "codex"),
    ("1OCmgWyaDwPX-Y1PERRdcKFRhH1etp-lxzl1V4iNVVnE", "agy"),
)
EPISODES = 12
EPISODES_TO_REACH_GOOGLE = 6  # more than there are lanes, so that a slow Google shows: the last ones begin only when others are done
RUN_LIMIT_S = 240  # no episode begins after this; a run takes 1 to 3 minutes, by how busy ned-box and Google are
LOCK_WAIT_S = 20 * 60
EXIT_CODES = {"passed": 0, "failed": 1}  # google_unavailable gives 2: nothing is known about this nn-gdocs
STATES_IN_WORDS = {
    "passed": "The nn-gdocs of this pull request passed {episodes} random series of edits on real Google Docs.",
    "google_unavailable": "Google couldn't be reached, so this pull request's nn-gdocs wasn't tried out to the end. That doesn't hold it up.",
    "failed": "The nn-gdocs of this pull request did something wrong on a real Google Doc that main's doesn't do. The author has the steps.",
}

Runner = Callable[..., subprocess.CompletedProcess]


class EndToEndTestError(Exception):
    """git, GitHub or uv failed, or the pull request can't be tried, so there is no result."""


def lock_file(home: Path) -> Path:
    return home / ".local/state/nn-tests" / f"{CHECK_NAME}.lock"


def read_head(number: int, run: Runner) -> str:
    fields = "headRefOid,isCrossRepository,state"
    asked = run_command(["gh", "pr", "view", str(number), "--repo", GITHUB_REPO, "--json", fields], run, timeout=60, error=EndToEndTestError)
    pull_request = json.loads(asked.stdout)
    if pull_request["isCrossRepository"]:  # NN is public, and the run has this machine's logins
        raise EndToEndTestError(f"pull request {number} comes from a fork, and a stranger's code never runs here")
    if pull_request["state"] != "OPEN":
        raise EndToEndTestError(f"pull request {number} is {pull_request['state'].lower()}, not open")
    return pull_request["headRefOid"]


def install_nn_gdocs(commit: str, folder: Path, run: Runner) -> list[str]:
    """Put the commit's nn-gdocs in folder and return the command that runs it."""
    folder.mkdir()
    archive = run(["git", "-C", str(REPO), "archive", commit, NN_GDOCS_PROJECT, LINKED_FROM_NN_GDOCS], capture_output=True, timeout=60)
    if archive.returncode != 0:
        raise EndToEndTestError(f"git archive {commit} exited {archive.returncode}: {archive.stderr.decode(errors='replace')[-300:]}")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as files:
        files.extractall(folder, filter="data")
    project = folder / NN_GDOCS_PROJECT
    # With this variable, uv would put the pull request's nn-gdocs in place of the one that everybody uses.
    environment = {name: value for name, value in os.environ.items() if name != "UV_PROJECT_ENVIRONMENT"}
    run_command(["uv", "sync", "--quiet", "--frozen", "--no-dev", "--project", str(project)], run, timeout=300, error=EndToEndTestError, env=environment)
    return [str(project / ".venv" / "bin" / "nn-gdocs")]


def judge(edits: Callable[..., RandomEditsReport], install: Callable[[str], list[str]], head: str) -> dict:
    """Run the episodes on head, and those that fail again there and on main."""
    seed = head[:12]

    def try_twice(nn_gdocs: list[str], episodes: Sequence[int]) -> RandomEditsReport:
        """A run that wasn't done to its end counts for nothing and is made once more."""
        report = edits(nn_gdocs, LANES, seed, episodes, RUN_LIMIT_S)
        return edits(nn_gdocs, LANES, seed, episodes, RUN_LIMIT_S) if report.unavailable else report

    nn_gdocs = install(head)
    first = try_twice(nn_gdocs, range(EPISODES))
    output = {
        "episodes": first.episodes,
        "seconds": first.seconds,
        "failures": [],
        "also_on_main": [],
        "only_once": [],
        "interrupted": first.interrupted,
        "unchecked": [],
    }
    if first.unavailable:  # is it Google, or a head that hangs or sends what Google can't answer?
        output["unchecked"] = first.failures
        reasons = [first.unavailable]
        if edits(install(MAIN), LANES, seed, range(EPISODES_TO_REACH_GOOGLE), RUN_LIMIT_S * EPISODES_TO_REACH_GOOGLE / EPISODES).unavailable:
            return output | {"output_state": "google_unavailable", "reasons": reasons}
        reasons.append("main's nn-gdocs reached Google right afterwards, so the cause is in this nn-gdocs")
        return output | {"output_state": "failed", "reasons": reasons}
    if not first.failures:
        return output | {"output_state": "passed", "reasons": []}
    failed = {failure["episode"]: failure for failure in first.failures}
    second = try_twice(nn_gdocs, sorted(failed))
    again = {failure["episode"] for failure in second.failures}
    on_main = try_twice(install(MAIN), sorted(again)) if again and not second.unavailable else second
    if unavailable := second.unavailable or on_main.unavailable:
        raise EndToEndTestError(f"episodes {sorted(failed)} failed, and Google was unavailable when they were to be run again: {unavailable}. Run this again")
    main_too = {failure["episode"] for failure in on_main.failures} & again
    output["only_once"] = [failed[number] for number in sorted(set(failed) - again)]
    output["also_on_main"] = [failed[number] for number in sorted(main_too)]
    output["failures"] = [failed[number] for number in sorted(again - main_too)]
    reasons = [f"episode {failure['episode']}: {failure['reason']}" for failure in output["failures"]]
    return output | {"output_state": "failed" if reasons else "passed", "reasons": reasons}


def post_result(number: int, head: str, output: dict, run: Runner) -> None:
    """The comment is public, so it holds no text of Google's or of the doc."""
    state = "failure" if output["output_state"] == "failed" else "success"
    words = STATES_IN_WORDS[output["output_state"]].format(episodes=output["episodes"])
    body = f"{words}\n\n{build_result_line(state, head)}"
    run_command(["gh", "pr", "comment", str(number), "--repo", GITHUB_REPO, "--body", body], run, timeout=60, error=EndToEndTestError)


def tell_owner(number: int, output: dict, log: Path, run: Runner) -> str:
    """Report what is no fault of the pull request to the owner of this test. Returns a warning, or nothing."""
    notes = {
        "Google was unavailable": output["output_state"] == "google_unavailable",
        "a fault that main has too": bool(output["also_on_main"]),
        "an episode that failed only once": bool(output["only_once"]),
        "episodes that failed and couldn't be checked again": bool(output["unchecked"]),
    }
    seen = " and ".join(note for note, is_so in notes.items() if is_so)
    if not seen:
        return ""
    text = f"{CHECK_NAME} on pull request {number} saw {seen}. The steps are in the last line for {number} of {log}."
    outcome = run_send_named_agent_message(CHECK_NAME.replace("_", "-"), OWNER, text, run, can_wait=True)
    return "" if outcome.reached else f"couldn't tell {OWNER}: {outcome.problem}"


def run_end_to_end_test(number: int, home: Path, run: Runner, edits: Callable[..., RandomEditsReport], *, no_comment: bool) -> dict:
    head = read_head(number, run)
    run_command(["git", "-C", str(REPO), "fetch", "--quiet", "origin", "main", head], run, timeout=120, error=EndToEndTestError)
    log = home / ".local/state/NN_logs/test_systems" / f"{CHECK_NAME}.jsonl"
    with hold_lock(lock_file(home), LOCK_WAIT_S) as is_mine:
        if not is_mine:
            raise EndToEndTestError(f"another run has held the scratch docs for {LOCK_WAIT_S // 60} minutes; run this again")
        with tempfile.TemporaryDirectory(prefix="nn-gdocs-end-to-end-test-") as folder:
            output = judge(edits, lambda commit: install_nn_gdocs(commit, Path(folder) / commit.replace("/", "_"), run), head)
    output = {"pull_request": number, "head": head, "seed": head[:12], **output, "log": str(log), "warnings": []}
    if warning := tell_owner(number, output, log, run):
        output["warnings"].append(warning)
    append_json_line(log, {"at": datetime.now().astimezone().isoformat(timespec="seconds"), **output})
    if not no_comment:
        post_result(number, head, output, run)
    return output


def main(
    arguments: Sequence[str],
    home: Path | None = None,
    run: Runner = subprocess.run,
    edits: Callable[..., RandomEditsReport] = run_random_edits,
) -> int:
    parser = ToolArgumentParser(
        tool_name=CHECK_NAME,
        prog=COMMAND,
        description=(
            "Try the nn-gdocs of a pull request's head on real Google Docs, 1 to 4 minutes, and post the result on the pull request. "
            "pull_request_merge asks for it when a pull request changes nn-gdocs. Start it together with the reviews, and again after each new commit. "
            "Runs take turns. Exit 0 if it passed, 1 if it failed (reasons and failures say on which steps), 2 if Google was unavailable, which doesn't hold up the merge, or on an error (output_state says which)."
        ),
    )
    parser.add_argument("number", type=int, metavar="NUMBER", help="the pull request")
    parser.add_argument("--no_comment", action="store_true", help="post nothing on the pull request")
    options = parser.parse_args(arguments)
    work = lambda: run_end_to_end_test(options.number, home or Path.home(), run, edits, no_comment=options.no_comment)
    return run_and_print_tool_output(CHECK_NAME, work, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write("nn_gdocs_end_to_end_test: run it as a package: uv run python -m nn.test_systems.nn_gdocs_end_to_end_test NUMBER\n")
    sys.exit(2)
