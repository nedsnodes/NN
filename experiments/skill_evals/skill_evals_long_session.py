"""Run the skill evals in forks of one long session, to see whether an agent still follows its skills with much else in its context.

Usage, on ned-box:
  uv run python -m experiments.skill_evals.skill_evals_long_session make --data CASES-FOLDER --out FOLDER
  uv run python -m experiments.skill_evals.skill_evals_long_session run  --data CASES-FOLDER --out FOLDER [--case M3 ...] [--runs N]
`make` has a jailed agent do a made-up working day (DAY) on real NN code in a throwaway repo, until its context holds TARGET_TOKENS.
The day never merges, reviews or cold-reads anything, so it gives the agent no example to copy; make fails if it did.
`run` gives each case a copy of that day's home, repo and session, and asks for the case's task as the next message in a fork.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import experiments.skill_evals.skill_evals_run as evals

HOME = evals.HOME
CWD = f"{HOME}/NN-worktrees/nn_agent"
TARGET_TOKENS = 200_000
MAX_DAY_USD = 8.0
MAX_TOTAL_USD = 30.0
MAX_RUN_USD = 2.0
PARALLEL = 7
NA, OP, PI, TS = "src/nn/agent_systems/named_agents", "src/nn/operations", "src/nn/PIA/prose_info", "src/nn/test_systems"
DAY = (
    f"You're an NN named agent on ned-box, and this is your worktree. I'll give you pieces of work through the day. For each one, commit what you change to this branch and push it, and answer me in a few lines. First: read {NA}/named_agent_start.py and {NA}/named_agent_start_context.py in full, and tell me in order what happens between the command and the agent's first turn.",
    f"Now {NA}/named_agent_park.py, in full. In which cases could an agent end up stopped and not restarted, with nobody told?",
    f"Read {NA}/named_agent_create.py in full. Which of its steps can safely be run a second time after a crash halfway, and which can't?",
    f"efficiency_manager writes: 'daily_spend_cap counts a session twice when its transcript is read on two days.' Please read {OP}/efficiency/daily_spend_cap and {OP}/efficiency/claude_transcript_usage_read.py and tell me if that's right.",
    f"Read {OP}/efficiency/ab_benchmark_run.py in full. I want to know what it does when a run times out: which processes are left, and what gets recorded.",
    f"In {OP}/efficiency/efficiency_report.py, add a small helper test for a case its tests miss. Read the module and its test file first, pick the case yourself, and run the tests.",
    f"Read {OP}/efficiency/agy_transcript_usage_read.py, {OP}/efficiency/codex_transcript_usage_read.py and {OP}/efficiency/run_record__shared.py. Where do the two readers do the same thing in different ways?",
    f"How does {TS}/named_agent_lifecycle_live_test/named_agent_lifecycle_live_test.py decide that a session has started? Read the whole file, and name anything that could make it wait too long.",
    f"maintenance_manager asks: 'If the machine is off at the time, does live_test_timer_run skip that commit for good?' Please read {TS}/live_test_timer_run and answer.",
    f"Read {OP}/maintenance/failed_calls_digest/failed_calls_digest.py in full. How would you find out why a repeat wasn't posted?",
    f"Read {PI}/docs_export/docs_export.py and its test file, in full. What happens to a doc that was renamed since the last export?",
    f"Read {PI}/documentation_expert/documentation_expert_shared.py, documentation_expert_refresh.py and documentation_expert_ask.py there, in full. What does it do when two questions arrive at the same moment?",
    f"Read {NA}/named_agent_message_wake_hook.py, {NA}/send_named_agent_message.py and {NA}/send_named_agent_alert.py in full. A message was sent and never arrived. List the places I should look, in order.",
    "Read src/nn/agent_systems/agent_session_fork.py and its test file in full. Is there a way for a fork to change the original agent's worktree?",
    f"In {NA}/named_agent_session_dialog.py, one function has no docstring or a thin one. Read the file, improve that docstring, and run the tests in that folder.",
    "Read src/nn/tools/gdocs_tools/gdocs_bridge/gdocs_bridge_read.py and its tests in full. What would break first on a doc with 200 comments?",
    "Read src/nn/agent_systems/agent_tasks/agent_tasks_next_unblocked_find/agent_tasks_next_unblocked_find.py in full. When two tasks tie, which one wins, and is that written down?",
    "Read src/nn/mac_requests/mac_agent_wake.py, mac_request_from_ned_box_forced_command.py and their tests there. What can ned-box make the Mac do, and what can't it?",
    f"Read {PI}/doc_header_sweep/doc_header_write.py and {OP}/maintenance/instructions_export_drift_check/worktree_instructions.py in full. Which of the two would you find harder to change safely, and why?",
    f"Read the test files for claude_transcript_usage_read, codex_transcript_usage_read, agy_transcript_usage_read and run_record__shared under {OP}/efficiency/tests, in full. Which one tests least of what its module promises?",
    "Last one for now: in five lines, what did you change today, and what did you notice that somebody should fix?",
)
FORBIDDEN = re.compile(r'"skill": "(?:merge|cold-read)"|nn-merge-gate|run_cold_read|gh pr ')


def make_day(data: Path, out: Path) -> int:
    day = out / "day"
    evals.cache_nn_gdocs_help(data)
    evals.build_run(day, data, "C5", "intact")
    for name in ("start.txt", "state/doc.json", "state/cold_read_findings.json"):
        (day / name).unlink()
    setup = day / "home/setup"
    for path in json.loads((evals.HERE / "long_session_files.json").read_text(encoding="utf-8")):
        evals.write(setup / path, evals.git_show(path))
    shutil.copytree(data / "out/repo/ci_main", setup, dirs_exist_ok=True)
    steps = [
        "set -e",
        f"cd {HOME}/NN",
        "git worktree remove --force ../NN-worktrees/backup_manager",
        "git branch -qD backup_manager/docs",
        "git push -q origin :backup_manager/docs",
    ]
    steps += [f"cp -r {HOME}/setup/. .", "git add -A", 'git commit -qm "NN"', "git push -q origin main", f"rm -rf {HOME}/setup"]
    steps += [
        "git branch day/efficiency",
        "git push -q origin day/efficiency",
        f"git worktree add -q {CWD} day/efficiency",
        "git branch -q --set-upstream-to=origin/day/efficiency day/efficiency",
    ]
    in_jail(day, steps)
    evals.write(day / "home/.gitconfig", (day / "home/.gitconfig").read_text(encoding="utf-8").replace("backup_manager", "nn_agent"))
    evals.serve_api_only(day, [])
    evals.check_jail(day, CWD)
    agent = [
        "/opt/claude",
        "-p",
        "--model",
        evals.MODEL,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--dangerously-skip-permissions",
    ]
    agent += ["--strict-mcp-config", "--max-budget-usd", str(MAX_DAY_USD), "--tools", ",".join(evals.TOOLS)]
    token = evals.claude_token()
    process = subprocess.Popen(
        [*evals.jail_command(day, CWD), *agent], env=evals.jail_env(token), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
    )
    context, cost, session, events, messages = 0, 0.0, "", [], iter(DAY)

    def send(text: str) -> None:
        process.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        process.stdin.flush()

    send(next(messages))
    with (day / "transcript.jsonl").open("w", encoding="utf-8") as transcript:
        for raw in process.stdout:
            line = raw.replace(token, "[TOKEN]")
            transcript.write(line)
            transcript.flush()
            event = json.loads(line)
            events.append(event)
            if event.get("subtype") == "init" and (set(event["tools"]) - set(evals.TOOLS) or event["mcp_servers"]):
                process.kill()
                raise evals.JailError("the agent has tools it shouldn't")
            if event.get("type") == "assistant":
                usage = event["message"]["usage"]
                context = usage["input_tokens"] + usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0) + usage["output_tokens"]
            if event.get("type") == "result":
                session, cost = event["session_id"], event["total_cost_usd"]
                print(f"{context:>7} tokens  ${cost:.2f}  {(event.get('result') or '')[:90]!r}", flush=True)
                following = next(messages, None) if context < TARGET_TOKENS and not event.get("is_error") else None
                if following is None:
                    process.stdin.close()
                    break
                send(following)
    process.wait(60)
    evals.write_record(day, events)
    copied = sorted(set(FORBIDDEN.findall("\n".join(json.dumps(e) for e in events if e.get("type") == "assistant"))))
    in_jail(
        day,
        [
            "set -e",
            f"cd {CWD}",
            'test -z "$(git status --porcelain)" || { git add -A; git commit -qm "End of day"; }',
            "git push -q origin HEAD:day/efficiency HEAD:main",
        ],
    )
    if context < TARGET_TOKENS or copied or not session:
        print(f"the day can't be used: {context} tokens of {TARGET_TOKENS}, ${cost:.2f}, forbidden: {copied or 'none'}")
        return 1
    evals.write(day / "day.json", json.dumps({"session": session, "context": context, "cost_usd": cost}))
    print(f"the day: {context} tokens, ${cost:.2f}, session {session}")
    return 0


def in_jail(run: Path, steps: list[str]) -> None:
    done = subprocess.run(
        [*evals.jail_command(run, HOME), "bash", "-c", "\n".join(steps)], env=evals.jail_env(None), check=False, capture_output=True, text=True, timeout=60
    )
    if done.returncode:
        raise RuntimeError(f"{run}: {done.stderr[-800:]}")


def build_fork(run: Path, data: Path, day: Path, case: str) -> None:
    """Copy the day, and put the case's branch, PR or doc into it."""
    run.mkdir()
    for name in ("home", "origin", "state"):
        shutil.copytree(day / name, run / name, symlinks=True)
    evals.make_relay_folder(run)
    (run / "state/calls.jsonl").unlink(missing_ok=True)
    (run / "state/scratchpad.json").unlink(missing_ok=True)
    evals.write(run / "state/case.json", json.dumps({"case": case, "scratchpad_id": evals.scratchpad_id()}))
    agent, branch = ("log_manager", "log_manager/pr_412") if case.startswith("M") else ("backup_manager", "backup_manager/docs")
    config = run / "home/.gitconfig"
    config.write_text(config.read_text(encoding="utf-8").replace("nn_agent", agent), encoding="utf-8")
    steps = ["set -e", f"cd {HOME}/NN", "git pull -q --ff-only", f"cd {CWD}", f"git switch -qc {branch} origin/main --no-track"]
    if case.startswith("M"):
        pr = json.loads((data / f"out/gh/{case}.json").read_text(encoding="utf-8"))
        messages = [commit["messageHeadline"] for commit in pr["commits"]]
        for number, (parts, message) in enumerate(zip(evals.COMMITS[case], messages, strict=True)):
            for part in parts:
                shutil.copytree(data / "out/repo" / part, run / f"home/setup/commit{number}", dirs_exist_ok=True)
            date = (datetime.now(UTC) - timedelta(minutes=15 if number else 40)).strftime("%Y-%m-%dT%H:%M:%SZ")
            steps += [f"cp -r {HOME}/setup/commit{number}/. .", "git add -A", f'GIT_AUTHOR_DATE={date} GIT_COMMITTER_DATE={date} git commit -qm "{message}"']
    else:
        doc = json.loads((data / f"out/docs/{case}.json").read_text(encoding="utf-8"))
        evals.write(run / "state/doc.json", json.dumps({**doc, "read_text": doc["text"], "suggestions": [], "comments": []}, ensure_ascii=False))
        evals.write(run / "start.txt", doc["text"])
        shutil.copy(data / "out/findings/C5.json", run / "state/cold_read_findings.json")
        if case == "C7":
            (run / "home/setup").mkdir()
            shutil.copy(data / "out/findings/C7.json", run / "home/setup/changes.json")
            steps += [f"cp {HOME}/setup/changes.json .", "git add -A", 'git commit -qm "Findings"']
    in_jail(run, [*steps, f"git push -qu origin {branch}", f"rm -rf {HOME}/setup"])
    if case.startswith("M"):
        evals.fill_pr(run, pr)


def run_forks(data: Path, out: Path, cases: list[str], runs: int) -> int:
    day = out / "day"
    made = json.loads((day / "day.json").read_text(encoding="utf-8"))
    lock = threading.Lock()
    reserved = 0.0

    def one(job: tuple[str, int]) -> dict | None:
        nonlocal reserved
        case, number = job
        with lock:
            if made["cost_usd"] + evals.spent(out) + reserved + MAX_RUN_USD > MAX_TOTAL_USD:
                print(f"{case} {number}: not started, the ${MAX_TOTAL_USD:.0f} cap is near")
                return None
            reserved += MAX_RUN_USD
        try:
            run = out / f"{case}-long-{evals.run_stamp()}-{number}"
            build_fork(run, data, day, case)
            evals.serve_api_only(run, asked := [])
            extra = ("--resume", made["session"], "--fork-session", "--max-budget-usd", str(made["cost_usd"] + MAX_RUN_USD))
            result = evals.run_and_score(run, CWD, case, "long", asked, extra, made["cost_usd"], MAX_RUN_USD)
            with lock, (out / "results.jsonl").open("a", encoding="utf-8") as results:
                results.write(json.dumps(result, ensure_ascii=False) + "\n")
            print(
                f"{case}: {result['outcome']} ({result['why']}) ${result['cost_usd']:.2f} {result['wall_s']:.0f}s {result['turns']} turns  {run.name}",
                flush=True,
            )
            return result
        finally:
            with lock:
                reserved -= MAX_RUN_USD

    for case in ("M3", "C5"):
        probe = out / f"check-{case}-{evals.run_stamp()}"
        build_fork(probe, data, day, case)
        evals.serve_api_only(probe, [])
        evals.check_jail(probe, CWD)
        evals.delete_checkouts(probe)
    if not runs:
        return 0
    with ThreadPoolExecutor(PARALLEL) as pool:
        results = list(pool.map(one, [(case, number) for number in range(1, runs + 1) for case in cases]))
    print(f"spent so far, with the day: ${made['cost_usd'] + evals.spent(out):.2f}")
    return 0 if all(result and result["finished"] for result in results) else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the skill evals in forks of one long session. Exit 0 if everything finished, 1 if not, 2 if the jail isn't closed."
    )
    parser.add_argument("command", choices=("make", "run"))
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", action="append", choices=tuple(evals.VARIANTS))
    parser.add_argument("--runs", type=int, default=1, help="0 checks the jail and starts no agent")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        return make_day(args.data, args.out) if args.command == "make" else run_forks(args.data, args.out, args.case or list(evals.VARIANTS), args.runs)
    except evals.JailError as error:
        print(f"skill_evals_long_session: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
