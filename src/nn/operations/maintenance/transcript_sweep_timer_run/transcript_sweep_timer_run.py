"""Run transcript_sweep for the hourly timer: log each run, and hand new judge-worthy flags to maintenance_manager.

Each hourly run sweeps the last 190 minutes, so the next two runs still see a flag whose message failed. It appends one line,
whose costs and flag counts are for that whole window and so overlap the runs before it, to
~/.local/state/nn-agents/maintenance_manager/transcript-sweep.jsonl. A seen-flags file keeps each flag from being
reported twice. When a needs_user_approval or denial flag is new, it sends one message to maintenance_manager, which
judges it (NN Maintenance__hld §3). It also tells agy, on the scratchpad, and agent_systems_manager, in a message, about any open NN PR
whose latest head has gone 30+ minutes after its last commit without a review from another account. Anything whose post
failed stays unseen, so the next run retries.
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

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.operations.maintenance.transcript_sweep.transcript_sweep import JUDGE_KINDS, default_roots, sweep_transcripts

_TOOL_NAME = "transcript_sweep_timer_run"
SENDER = "transcript-sweep"
RECIPIENT = "maintenance_manager"
WINDOW_MINUTES = 190  # three hourly runs, and the timer's random delay
SEEN_KEEP = timedelta(hours=4)  # longer than the window, so overlapping runs never report a flag again
MAX_FLAGS_POSTED = 10
# A PR whose latest head has had no review from another account this long after its last commit is stuck
# (seen-file entries expire after SEEN_KEEP, so a still-stuck review is posted again every few hours).
STUCK_REVIEW_AFTER = timedelta(minutes=30)
REVIEW_REPOS = ("nedsnodes/NN",)
MAX_OPEN_PRS_READ = 100
# agy still reads the scratchpad; agent_systems_manager gets a message, and tells nn-leader if agy is down.
STUCK_REVIEW_SCRATCHPAD_RECIPIENT = "agy"
STUCK_REVIEW_MESSAGE_RECIPIENT = "agent_systems_manager"

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class TimerPaths:
    home: Path = field(default_factory=Path.home)

    @property
    def state_folder(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager"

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
    start_fresh = "delete it to start fresh (flags from the last few hours may be reported again)"
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{path} is not valid JSON ({error}); {start_fresh}") from error
    if not isinstance(seen, dict):
        raise TypeError(f"{path} is not a JSON object; {start_fresh}")
    return {key: when for key, when in seen.items() if now - datetime.fromisoformat(when) < SEEN_KEEP}


def write_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


def build_judge_entry(new_flags: list[dict[str, str]], runs_log: Path) -> str:
    lines = [
        f"New flags for denials or for actions that need the user's approval, from the hourly transcript sweep ({len(new_flags)}). Please judge them (NN Maintenance__hld §3):"
    ]
    for flag in new_flags[:MAX_FLAGS_POSTED]:
        lines.append(f"- {flag['kind']}: {flag['agent']} at {flag['time']}, {flag['what']}: {flag['excerpt'][:160]}")
    if len(new_flags) > MAX_FLAGS_POSTED:
        lines.append(f"- … and {len(new_flags) - MAX_FLAGS_POSTED} more; all are in {runs_log}")
    lines.append(f"Full run results: {runs_log} (last line).")
    return "\n".join(lines)


def find_stuck_reviews(run: Runner, now: datetime) -> tuple[list[dict[str, Any]], list[str]]:
    """Open, non-draft PRs whose latest head has no review from another account STUCK_REVIEW_AFTER after its last commit."""
    stuck: list[dict[str, Any]] = []
    warnings: list[str] = []
    for repo in REVIEW_REPOS:
        fields = "number,title,url,author,isDraft,headRefOid,reviews"
        try:
            command = ["gh", "pr", "list", "--repo", repo, "--state", "open", "--limit", str(MAX_OPEN_PRS_READ), "--json", fields]
            listed = run(command, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            warnings.append(f"couldn't list open PRs in {repo} ({type(error).__name__}: {error}); stuck reviews there weren't checked")
            continue
        if listed.returncode != 0:
            warnings.append(
                f"couldn't list open PRs in {repo} (gh exit {listed.returncode}: {listed.stderr.strip()[:200]}); stuck reviews there weren't checked"
            )
            continue
        try:
            prs = json.loads(listed.stdout)
            if not isinstance(prs, list):
                raise TypeError(f"expected a list, got {type(prs).__name__}")
            stuck += [found for pr in prs if (found := _find_stuck_review(repo, pr, run, now))]
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError) as error:
            warnings.append(f"couldn't read the open PRs in {repo} ({type(error).__name__}: {error}); stuck reviews there weren't checked")
            continue
        if len(prs) >= MAX_OPEN_PRS_READ:
            warnings.append(f"only the {MAX_OPEN_PRS_READ} newest open PRs in {repo} were checked for stuck reviews")
    return stuck, warnings


def _read_commit_date(repo: str, sha: str, run: Runner) -> datetime:
    """Asked for on its own, because gh lists only a PR's first 100 commits, so the last one listed may not be the head."""
    read = run(["gh", "api", f"repos/{repo}/commits/{sha}"], capture_output=True, text=True, timeout=60)
    if read.returncode != 0:
        raise OSError(f"gh exit {read.returncode} for commit {sha[:7]}: {read.stderr.strip()[:200]}")
    return datetime.fromisoformat(json.loads(read.stdout)["commit"]["committer"]["date"])


def _find_stuck_review(repo: str, pr: dict[str, Any], run: Runner, now: datetime) -> dict[str, Any] | None:
    """What to report about one open PR, or None if it isn't waiting too long for a review."""
    if pr["isDraft"] or "DO NOT MERGE" in pr["title"].upper():
        return None
    author = pr["author"]["login"]
    reviewed = any(r["author"]["login"] != author and (r.get("commit") or {}).get("oid") == pr["headRefOid"] for r in pr["reviews"])
    if reviewed:
        return None
    waiting = now - _read_commit_date(repo, pr["headRefOid"], run)
    if waiting < STUCK_REVIEW_AFTER:
        return None
    return {
        "repo": repo,
        "number": pr["number"],
        "title": pr["title"],
        "url": pr["url"],
        "head": pr["headRefOid"][:7],
        "waiting_minutes": int(waiting.total_seconds() // 60),
    }


def stuck_review_key(pr: dict[str, Any], recipient: str) -> str:
    return f"stuck_review|{recipient}|{pr['repo']}#{pr['number']}@{pr['head']}"


def build_stuck_review_entry(stuck: list[dict[str, Any]]) -> str:
    lines = [f"Waiting for review for {STUCK_REVIEW_AFTER.seconds // 60}+ minutes at the latest head, with no review from another account:"]
    lines += [f'- {pr["repo"]} PR "{pr["title"]}" ({pr["url"]}) at {pr["head"]}, {pr["waiting_minutes"]} min' for pr in stuck]
    lines.append("agy: please review, or say here why not. agent_systems_manager: if agy is down, tell nn-leader.")
    return "\n".join(lines)


def send_message(body: str, recipient: str, run: Runner) -> str | None:
    """Send body to recipient; return a warning if it wasn't delivered."""
    outcome = run_send_named_agent_message(SENDER, recipient, body, run)
    return None if outcome.reached else f"couldn't send to {recipient} ({outcome.problem}); the next run will retry"


def post_entry(body: str, paths: TimerPaths, docs_account: str, run: Runner, recipients: str) -> str | None:
    """Post body to recipients on the scratchpad; return a warning if it couldn't be posted."""
    try:
        scratchpad = json.loads(paths.config.read_text(encoding="utf-8"))["scratchpad_id"]
        posted = run(
            [str(paths.nn_gdocs), "--account", docs_account, "entry-post", scratchpad, "--from", SENDER, "--to", recipients, body],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        return f"couldn't post to {recipients} ({type(error).__name__}: {error}); the next run will retry"
    if posted.returncode != 0:
        return f"couldn't post to {recipients} (nn-gdocs exit {posted.returncode}: {posted.stderr.strip()[:200]}); the next run will retry"
    return None


def run_transcript_sweep_timer(paths: TimerPaths, now: datetime, docs_account: str, run: Runner, dry_run: bool) -> dict[str, Any]:
    sweep = sweep_transcripts(default_roots(paths.home), WINDOW_MINUTES, now)
    seen = read_seen(paths.seen_file, now)
    new_flags = [flag for flag in sweep["flags"] if flag_key(flag) not in seen]
    to_judge = [flag for flag in new_flags if flag["kind"] in JUDGE_KINDS]
    stuck, stuck_warnings = find_stuck_reviews(run, now)
    stuck_recipients = (STUCK_REVIEW_SCRATCHPAD_RECIPIENT, STUCK_REVIEW_MESSAGE_RECIPIENT)
    untold = {recipient: [pr for pr in stuck if stuck_review_key(pr, recipient) not in seen] for recipient in stuck_recipients}
    new_stuck = [pr for pr in stuck if any(pr in prs for prs in untold.values())]
    result: dict[str, Any] = {
        "output_state": "posted" if to_judge or new_stuck else "nothing_to_judge",
        "dry_run": dry_run,
        "window": sweep["window"],
        "total_cost_usd": sweep["total_cost_usd"],
        "flag_counts": sweep["flag_counts"],
        "new_flags": new_flags,
        "new_stuck_reviews": new_stuck,
        "warnings": list(sweep["warnings"]) + stuck_warnings,
    }
    if dry_run:
        result["planned"] = [f"append a run line to {paths.runs_log}", f"record {len(new_flags)} new flags in {paths.seen_file}"]
        if to_judge:
            result["planned"].append(f"post {len(to_judge)} new flags for denials or for actions that need the user's approval to {RECIPIENT}")
        if new_stuck:
            result["planned"].append(f"post {len(new_stuck)} stuck reviews to {STUCK_REVIEW_SCRATCHPAD_RECIPIENT} and {STUCK_REVIEW_MESSAGE_RECIPIENT}")
        return result
    posted_ok = True
    if to_judge:
        warning = send_message(build_judge_entry(to_judge, paths.runs_log), RECIPIENT, run)
        if warning:
            posted_ok = False
            result.update({"output_state": "error", "reasons": [warning]})
    stamp = now.isoformat(timespec="seconds")
    for recipient, prs in untold.items():
        if not prs:
            continue
        body = build_stuck_review_entry(prs)
        on_scratchpad = recipient == STUCK_REVIEW_SCRATCHPAD_RECIPIENT
        warning = post_entry(body, paths, docs_account, run, recipient) if on_scratchpad else send_message(body, recipient, run)
        if warning:
            result.update({"output_state": "error", "reasons": [*result.get("reasons", []), warning]})
        else:
            seen.update({stuck_review_key(pr, recipient): stamp for pr in prs})
    for flag in new_flags:
        if posted_ok or flag["kind"] not in JUDGE_KINDS:
            seen[flag_key(flag)] = stamp
    paths.runs_log.parent.mkdir(parents=True, exist_ok=True)
    with paths.runs_log.open("a", encoding="utf-8") as log:
        log.write(
            json.dumps({"time": stamp, **{k: result[k] for k in ("output_state", "window", "total_cost_usd", "flag_counts", "new_flags", "new_stuck_reviews")}})
            + "\n"
        )
    write_atomically(paths.seen_file, json.dumps(seen, indent=1))
    return result


_EXIT_CODES = {"nothing_to_judge": 0, "posted": 1, "error": 2}


def run_transcript_sweep_timer_cli(
    argv: list[str] | None = None, paths: TimerPaths | None = None, now: datetime | None = None, run: Runner = subprocess.run
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.operations.maintenance.transcript_sweep_timer_run",
        description=(
            f"Sweep the last {WINDOW_MINUTES} minutes of NN transcripts, log the run, and post any new flags for denials or for actions that need the user's approval to "
            "maintenance_manager, and any PR stuck 30+ minutes without review to agy, on the scratchpad, and to agent_systems_manager. "
            "Exit 0 if nothing new was posted, 1 if anything was posted, "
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
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.transcript_sweep_timer_run\n")
    sys.exit(2)
