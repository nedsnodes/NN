"""Review one NN pull request with the code_review mini-agent and post its review on GitHub as a comment.

Usage:
    uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review NUMBER
        [--repo OWNER/REPO] [--repo-dir DIR] [--dry-run] [--review_past_commit SHA [--effort LEVEL]]

Its verdict gates merging: pull_request_merge needs this tool's approval, posted as the
GitHub App nn-review1, besides codex's or agy's except on the short way (the user, 2026-12-10; NN GitHub Accounts and Tokens__hld). Steps, all code
except the review itself:
  1. Read the PR from GitHub (gh, as the GitHub App nn-review1, with a token minted for this run). A PR that is closed, or whose head commit already
     carries this tool's review of the description as it is now, ends here: nothing is run or posted.
  2. Fetch the PR head and its base into --repo-dir (a clone of the repo), and diff base...head. A diff over
     PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES is not reviewed (output_state too_large): split it, since
     pull_request_merge needs this tool's approval.
  3. Export the head commit into a temporary folder, where the mini-agent runs and reads, and build its context pack
     from the files that review_rules in the repo's project_settings.json names, all on its default branch in --repo-dir (fetched
     first), so a PR can't change its own reviewer's rules, and the pack stays byte-identical (and cached) across PRs. Since its verdict gates merging, the tool also
     refuses to run unless the NN code it runs from (src/nn) matches origin/main.
  4. Run the mini-agent (NN Mini-Agent__hld) twice, each time in a jail (reviewer_jail__common), and check each answer against the answer shape before acting on it.
     The first pass gets no context pack, and the find prompt in place of the brief's reporting rules, so it reports
     every problem it suspects. The second gets the pack and the brief in pull_request_mini_agent_review__prompt.md,
     checks those findings, drops the wrong and trivial ones, and looks for broken NN rules, which the first can't know.
     If the PR changes texts for agents together with code, a second review of those texts, also of two passes, runs beside
     it (TEXT_BESIDE_CODE_FOCUS), unless an earlier one passed the same changes to them. Both must approve.
     If the PR asks for the short way, the second pass also judges whether the quoted request is exact and the change does just that,
     and the posted review repeats the line with the quote.
  5. Post a GitHub review on the head commit as nn-review1, built only from the answer's checked fields: APPROVE
     or REQUEST_CHANGES. pull_request_merge merges no PR without nn-review1[bot]'s approval of the head commit (the user,
     2026-12-10). Its body's last line is a marker naming the
     commit, the base branch it was diffed against and the verdict, which step 1 and pull_request_merge read: a
     retargeted PR has a new diff, so it needs a new review.
  6. Append one line per review to PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH: PR, commit, context pack, verdict, the
     findings suspected by the first pass, kept and dropped, cost, time and tokens. A second line, or one for each
     of the two reviews, goes to the log of all kinds of reviews, in the folder review_results beside it (review_run_line__common).

--review_past_commit SHA instead reviews that commit of the PR, open or merged, to measure the reviewer: same steps 2 to 4
without the second review of texts for agents (pull_request_review_replay run --text_beside_code replays that one), with
--effort in place of the setup's (default: claude's own default), but its GitHub token can only read, nothing is posted
or logged, and the answer, turns, tokens and refused tool calls go to stdout (output_state replayed, exit 0; error, exit 2,
if there is no usable answer).

Stdout is one JSON object. Exit 0 if the mini-agent approves the head commit (with --dry-run, output_state
planned: if it would run), 1 if it requests changes or the PR
was not reviewed (closed or too large), 2 on error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import (
    MINI_AGENT_EFFORTS,
    MINI_AGENT_PACK_DIR,
    MiniAgentContextPack,
    run_mini_agent_job,
)
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import (
    PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP,
    PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES,
    build_pull_request_mini_agent_review_body,
    find_pull_request_mini_agent_review_verdict,
    have_agent_texts_passed,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_answer_check__common import (
    REVIEW_FINDING_KEYS,
    drop_findings_without_evidence,
    validate_pull_request_mini_agent_review_answer,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import TEXT_BESIDE_CODE_FOCUS, read_agent_texts_beside_code
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_job__common import (
    PASS_TOTAL_KEYS,
    PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH,
    PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER,
    PULL_REQUEST_MINI_AGENT_REVIEW_RULES_COMMIT,
    PullRequestMiniAgentReviewError,
    ReviewJob,
    Runner,
    build_review_briefs,
    build_review_job,
    read_pull_request_diff,
    run_command,
    run_two_pass_review,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_run_line__common import (
    REVIEW_RESULTS_FOLDER,
    ReviewPass,
    list_prompt_files,
    log_code_review_run,
)
from nn.design_to_main.code_review.reviewer_jail__common import jail_claude
from nn.design_to_main.git_and_github.fetch_with_token__common import GitFetchError, fetch_with_token
from nn.design_to_main.merge.short_way_check.short_way__common import SECOND_REVIEWERS, SHORT_WAY_REPO, asks_for_short_way, find_request
from nn.identity_and_security.github_token_mint.github_token_mint import (
    GitHubToken,
    GitHubTokenMintError,
    build_github_token_environment,
    mint_github_token,
)

PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME = "pull_request_mini_agent_review"
# Main's code (--project ~/NN) with the working folder off the import path (-P), from the author's own worktree.
PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND = "uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review"
PULL_REQUEST_MINI_AGENT_REVIEW_EXIT_CODES = {"approve": 0, "planned": 0, "replayed": 0, "request_changes": 1, "not_open": 1, "too_large": 1, "error": 2}
PULL_REQUEST_MINI_AGENT_REVIEW_DEFAULT_REPO = "nedsnodes/NN"
# The GitHub review event for each verdict.
PULL_REQUEST_MINI_AGENT_REVIEW_EVENTS = {"approve": "APPROVE", "request_changes": "REQUEST_CHANGES"}
# About 50K tokens of diff: past that a cheap single pass misses too much, and the PR needs the full review.
PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES = 200_000
PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "pull_request_mini_agent_review.jsonl"
# The NN checkout this file is in: src/nn/design_to_main/code_review/pull_request_mini_agent_review/ is five folders below it.
PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR = Path(__file__).resolve().parents[5]
# This tool's verdict gates merging, so it runs only when the NN code it runs from (this file, its brief and everything
# it imports, all under src/nn) is main's: a PR can't review itself with an edited reviewer. The setup's
# standing docs always come from origin/main too, so a PR can't change the rules of its own review, and a PR that changes them is reviewed under the old ones.
PULL_REQUEST_MINI_AGENT_REVIEW_SOURCE_PATH = "src/nn"
# nn-review1's token is narrowed to the PR's repository and what reviewing needs: read the PR, post the review.
PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS = {"contents": "read", "pull_requests": "write"}
# What claude says when its sign-in is missing, expired or revoked. No field of its JSON output marks all of these.
CLAUDE_SIGN_IN_FAILURE_PATTERN = re.compile(r"Please run /login|Failed to authenticate")
# What claude says when its account has used up its share, such as "You've hit your weekly limit · resets Jan 2, 2027, 3am (America/Los_Angeles)".
# It doesn't always name a time. The other wordings stand in claude's program.
CLAUDE_USAGE_LIMIT_PATTERN = re.compile(
    r"(?i)(?:You've hit your [^\n]*?limit|You're out of (?:extra usage|usage credits)|(?:Claude (?:AI )?)?usage limit reached)[^\n]*"
)


@dataclass
class PullRequestMiniAgentReviewResult:
    output_state: str = "error"
    repo: str = ""
    number: int = 0
    head_sha: str | None = None
    dry_run: bool = False
    changed: bool | None = False
    review_url: str | None = None
    summary: str | None = None
    findings: list[dict] = field(default_factory=list)
    cost_usd: float | None = None
    wall_s: float | None = None
    planned_actions: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    replay: dict | None = None

    def to_json(self) -> dict:
        data = {k: v for k, v in self.__dict__.items() if v not in (None, [])}
        data.setdefault("changed", self.changed)
        if not self.dry_run:
            data.pop("dry_run", None)
            data.pop("planned_actions", None)
        return data


def read_claude_version(runner: Runner) -> str | None:
    """The installed claude's version for the log (None if it can't say), since how deeply claude reviews can change with it."""
    try:
        return run_command(runner, ["claude", "--version"], timeout=30).stdout.strip() or None
    except PullRequestMiniAgentReviewError:
        return None


def check_pull_request_mini_agent_review_source_is_main(
    runner: Runner,
    nn_dir: Path,
    ref: str,
) -> None:
    """Raise unless nn_dir's src/nn (tracked files as they are on disk, and no untracked ones) matches ref."""
    source = PULL_REQUEST_MINI_AGENT_REVIEW_SOURCE_PATH
    try:
        proc = runner(["git", "-C", str(nn_dir), "diff", "--quiet", ref, "--", source], capture_output=True, text=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PullRequestMiniAgentReviewError(f"could not compare {nn_dir}/{source} with {ref}: {exc}; nothing was run or posted") from exc
    untracked = run_command(runner, ["git", "-C", str(nn_dir), "ls-files", "--others", "--exclude-standard", "--", source]).stdout.strip()
    if proc.returncode not in (0, 1):
        raise PullRequestMiniAgentReviewError(f"could not compare {nn_dir}/{source} with {ref}: {proc.stderr.strip()[:300]}; nothing was run or posted")
    if proc.returncode == 1 or untracked:
        raise PullRequestMiniAgentReviewError(
            f"the NN code this tool runs from ({nn_dir}/{source}) differs from {ref}, and its verdict gates merging; nothing was run or "
            f"posted. Run main's copy from your worktree: git -C ~/NN pull --ff-only, then {PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND} NUMBER, "
            "keeping your other options"
        )


def find_request_to_judge(repo: str, pr: dict, reviews: list[dict]) -> str | None:
    """The line that quotes the request, if the PR may merge with Claude's approval alone (short_way__common). A PR that codex or agy has reviewed may not."""
    if repo != SHORT_WAY_REPO or not asks_for_short_way(pr) or any((review.get("user") or {}).get("login") in SECOND_REVIEWERS for review in reviews):
        return None
    return find_request(pr)


def append_pull_request_mini_agent_review_log(log_path: Path, entry: dict) -> str | None:
    """Append one JSON line to the cost log; return a warning instead of failing the review if it can't."""
    try:
        append_json_line(log_path, entry)
    except OSError as exc:
        return f"the review is done, but its cost line wasn't logged to {log_path}: {exc}; make that folder writable"
    return None


def run_side_by_side(run_review: Callable[[ReviewJob], Any], job: ReviewJob, text_job: ReviewJob | None, *, runner: Runner) -> tuple[Any, Any]:
    """What run_review returns for each of the two jobs, run at the same time. Without a text_job, its part is None."""
    if text_job is None:
        return run_review(job), None
    with ThreadPoolExecutor(max_workers=1) as pool:
        text_review = pool.submit(run_review, text_job)
        try:
            return run_review(job), text_review.result()
        except BaseException:
            # SIGTERM stops only the main thread's claude, and leaving the pool waits for the other one: stop that too.
            runner(["pkill", "-P", str(os.getpid())], capture_output=True, text=True, check=False, timeout=60)
            raise


def review_pull_request_with_mini_agent(
    repo: str,
    number: int,
    *,
    repo_dir: Path,
    dry_run: bool = False,
    runner: Runner = subprocess.run,
    pack_dir: Path = MINI_AGENT_PACK_DIR,
    log_path: Path = PULL_REQUEST_MINI_AGENT_REVIEW_LOG_PATH,
    nn_dir: Path = PULL_REQUEST_MINI_AGENT_REVIEW_NN_DIR,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    result: PullRequestMiniAgentReviewResult | None = None,
    github_env: dict[str, str] | None = None,
    past_commit: str | None = None,
    replay_effort: str | None = None,
) -> PullRequestMiniAgentReviewResult:
    """Review the PR, filling result as it goes, so a caller that catches an error still reports what was done.

    With past_commit, review that commit instead and return before anything is posted or logged."""
    result = result or PullRequestMiniAgentReviewResult(repo=repo, number=number, dry_run=dry_run)
    pr_api_path = f"repos/{repo}/pulls/{number}"
    pr = json.loads(run_command(runner, ["gh", "api", pr_api_path], env=github_env).stdout)
    head_sha, base_ref = pr["head"]["sha"], pr["base"]["ref"]
    if past_commit:
        head_sha = past_commit
    result.head_sha = head_sha
    if pr["state"] != "open" and not past_commit:
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} in {repo} is {pr['state']}, so it was not reviewed; nothing to do")
        return result
    description = pr.get("body")
    pages = json.loads(run_command(runner, ["gh", "api", "--paginate", "--slurp", f"{pr_api_path}/reviews"], env=github_env).stdout)
    reviews = [review for page in pages for review in page]
    request = find_request_to_judge(repo, pr, reviews)
    # A review from before the author set the label hasn't judged the request.
    standing = [review for review in reviews if request in (review.get("body") or "")] if request else reviews
    prior = find_pull_request_mini_agent_review_verdict(standing, head_sha, base_ref, description)
    if prior and not past_commit:
        result.output_state = prior
        result.reasons.append(
            f"head {head_sha[:7]} on {base_ref} already has this tool's review ({prior}) of the same description; change the description or push a new commit to review again"
        )
        return result

    base, default_branch = f"origin/{base_ref}", pr["base"]["repo"]["default_branch"]
    branches = [f"+refs/heads/{branch}:refs/remotes/origin/{branch}" for branch in dict.fromkeys((base_ref, default_branch))]
    try:
        fetch_with_token(runner, repo_dir, repo, [*branches, f"refs/pull/{number}/head"], github_env)
    except GitFetchError as exc:
        raise PullRequestMiniAgentReviewError(str(exc)) from exc
    try:
        run_command(runner, ["git", "-C", str(repo_dir), "cat-file", "-e", f"{head_sha}^{{commit}}"])
    except PullRequestMiniAgentReviewError as exc:
        raise PullRequestMiniAgentReviewError(
            f"PR {number}'s head {head_sha[:7]} is not in {repo_dir} after fetching; it was force-pushed while this ran, so run this again"
        ) from exc
    diff, diff_stat = read_pull_request_diff(runner, repo_dir, base, head_sha)
    diff_bytes = len(diff.encode("utf-8"))
    if diff_bytes > PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES:
        result.output_state = "too_large"
        result.reasons.append(
            f"PR {number}'s diff is {diff_bytes} bytes, over the {PULL_REQUEST_MINI_AGENT_REVIEW_DIFF_MAX_BYTES}-byte cap for a single "
            "mini-agent pass; nothing was posted, and pull_request_merge needs this tool's approval. Split the PR into smaller ones"
        )
        return result

    try:
        run_command(runner, ["git", "-C", str(nn_dir), "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main"])
    except PullRequestMiniAgentReviewError as exc:
        raise PullRequestMiniAgentReviewError(
            f"could not fetch NN's main into {nn_dir}, where the reviewer's model and effort come from ({exc}); nothing was run or posted. "
            "Check the network and that git -C NN-CHECKOUT remote get-url origin works, then run this again"
        ) from exc
    check_pull_request_mini_agent_review_source_is_main(runner, nn_dir, PULL_REQUEST_MINI_AGENT_REVIEW_RULES_COMMIT)

    with tempfile.TemporaryDirectory(prefix="nn-pr-review-") as tmp:
        job = build_review_job(
            runner,
            repo,
            pr,
            head_sha,
            diff,
            diff_stat,
            folder=Path(tmp),
            repo_dir=repo_dir,
            nn_dir=nn_dir,
            project_commit=f"origin/{default_branch}",
            use_small_pack=number % 2 == 0 and not past_commit,
        )
        if request:
            job = replace(job, brief=f"{job.brief}\n\n{job.project.prompts.parts['short_way_request']}")
        setup, project, pack, brief, head_dir = job.setup, job.project, job.project.pack, job.brief, job.head_dir
        if past_commit:
            setup = replace(setup, effort=replay_effort)

        agent_texts = read_agent_texts_beside_code(diff, project.settings.reviewer_texts)
        text_job = None
        if agent_texts and not past_commit and not have_agent_texts_passed(reviews, agent_texts):
            text_find_brief, text_brief = build_review_briefs(repo, pr, head_sha, diff, diff_stat, TEXT_BESIDE_CODE_FOCUS, project.prompts)
            text_job = replace(job, focus=TEXT_BESIDE_CODE_FOCUS, find_brief=text_find_brief, brief=text_brief)

        def run_review(job: ReviewJob) -> tuple[dict, list[dict]]:
            """The review's record, and one record for each of its passes."""
            pass_records: list[dict] = []

            def run_pass(pass_pack: MiniAgentContextPack, pass_brief: str) -> dict:
                pass_records.append(run_mini_agent_job(setup, pass_pack, pass_brief, cwd=head_dir, pack_dir=pack_dir, runner=jail_claude(runner)))
                return pass_records[-1]

            return run_two_pass_review(run_pass, job.project, job.find_brief, job.brief, job.focus), pass_records

        def log_run_line(job: ReviewJob, record: dict, pass_records: list[dict], findings: list[dict] | None) -> None:
            """findings: those that the review reports, or None if it gave no usable answer."""
            found = [record.get("candidates"), None if findings is None else len(findings)]  # by the first pass, and by the second
            log_code_review_run(
                log_path.parent,
                reader="claude",
                effort=setup.effort,
                prompt_files=list_prompt_files(
                    job.focus,
                    project.prompts,
                    find_opening=PULL_REQUEST_MINI_AGENT_REVIEW_OPENING_PROMPT_PATH,
                    check_role=PULL_REQUEST_MINI_AGENT_REVIEW_PROMPT_FOLDER / job.focus.check_role_prompt,
                ),
                passes=[
                    ReviewPass(model=setup.model, seconds=one.get("wall_s"), cost_usd=one.get("cost_usd"), findings=count)
                    for one, count in zip(pass_records, found, strict=False)
                ],
                answered=findings is not None,
                findings=findings or [],
                head_dir=head_dir,
                repo=repo,
                pr=pr,
                head_sha=head_sha,
                diff=diff,
                now=now(),
            )

        if dry_run and not past_commit:
            result.output_state = "planned"
            result.changed = True
            only_if = " if there are any" if job.focus.ends_if_nothing_found else ""
            result.planned_actions = [
                f"run the code_review mini-agent ({setup.model}) on {head_sha[:7]}, once to find problems and once more to check them{only_if}, with a {len(brief)}-character brief and pack {pack.sha256[:12]}",
                f"post its verdict (APPROVE or REQUEST_CHANGES) as {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP} on PR {number} in {repo} at {head_sha[:7]}",
                f"append a cost line to {log_path}, and a line for the review to the log in {log_path.parent / REVIEW_RESULTS_FOLDER}",
            ]
            if text_job:
                result.planned_actions.insert(1, "run the same mini-agent beside it, to find what agents will do wrong with the changed texts for agents")
            return result
        (record, pass_records), text_review = run_side_by_side(run_review, job, text_job, runner=runner)
        state, answer = record["output_state"], record.get("answer")
        problems = validate_pull_request_mini_agent_review_answer(answer) if state == "answered" else record.get("reasons", [])
        if past_commit:
            result.replay = {**record, "effort": setup.effort, "claude_version": read_claude_version(runner)}
            result.replay.pop("suspected", None)  # pull_request_review_replay prints the first pass
            result.reasons += problems
            result.output_state = "replayed" if state == "answered" and not problems else "error"
            if result.output_state == "replayed":
                label = job.focus.failure_quote_label
                result.replay["dropped"] = drop_findings_without_evidence(
                    answer, head_dir=head_dir, pack_text=pack.text, description=description, failure_label=label
                )
            return result
        text_record, text_pass_records = text_review or ({}, [])
        costs = [one["cost_usd"] for one in (record, text_record) if one.get("cost_usd") is not None]
        result.cost_usd = sum(costs) if costs else None
        result.wall_s = max((one["wall_s"] for one in (record, text_record) if one.get("wall_s") is not None), default=None)
        text_problems = []
        if text_review:
            text_answer = text_record.get("answer")
            answered = text_record["output_state"] == "answered"
            text_problems = validate_pull_request_mini_agent_review_answer(text_answer) if answered else text_record.get("reasons", [])
        log_entry = {
            "time": now().isoformat(timespec="seconds"),
            "repo": repo,
            "number": number,
            "head_sha": head_sha,
            "additions": pr.get("additions"),
            "deletions": pr.get("deletions"),
            "diff_bytes": diff_bytes,
            "model": record.get("model"),
            "effort": setup.effort,
            "pack": "small" if project.is_small_pack else "full",
            "focus": job.focus.name,
            "claude_version": read_claude_version(runner),
            "mini_agent_output_state": state,
            **{k: record.get(k) for k in (*PASS_TOTAL_KEYS, "candidates", "suspected")},
        }
        if text_review:
            log_entry["text_beside_code"] = {"verdict": None, **{k: text_record.get(k) for k in (*PASS_TOTAL_KEYS, "candidates", "suspected")}}
        if text_problems and not problems:
            state, problems = text_record["output_state"], text_problems
            log_entry["mini_agent_output_state"] = state
        if problems:
            log_entry["verdict"] = None
            what_failed = "; ".join(problems)[:500]
            limit = CLAUDE_USAGE_LIMIT_PATTERN.search(what_failed) if state == "error" else None
            if limit:
                log_entry["usage_limit"] = limit[0]  # claude_limit_alert reads it
            warning = append_pull_request_mini_agent_review_log(log_path, log_entry)
            result.warnings += [warning] if warning else []
            log_run_line(job, record, pass_records, None)
            if text_review:
                log_run_line(text_job, text_record, text_pass_records, None)
            if limit:
                raise PullRequestMiniAgentReviewError(
                    "the merge gate's Claude account has hit its usage limit, so nn-review1 can't review any PR, and nothing was posted. "
                    "Claude's words, at the end here, say when the limit resets: don't run it again before. If they name no time, run it again once an hour. "
                    f"claude_limit_alert tells nn-leader, so nobody needs to be told. Claude says: {limit[0]}"  # last, because run_reviews passes these words on
                )
            if state == "error" and CLAUDE_SIGN_IN_FAILURE_PATTERN.search(what_failed):
                raise PullRequestMiniAgentReviewError(
                    "the merge gate isn't signed in to Claude, so nn-review1 can't review any PR until the user signs it in again: tell nn-leader now. "
                    "This is the gate's own sign-in, so signing in as yourself doesn't help; merge_gate_install.py says how it is made. "
                    f"Nothing was posted: {what_failed}"
                )
            raise PullRequestMiniAgentReviewError(
                f"the mini-agent's answer ({state}) can't be used, so nothing was posted: {what_failed}. "
                "Run this again once; if it fails the same way, tell code_review_system_manager"
            )

        def keep_proven_findings(job: ReviewJob, answer: dict) -> dict:
            """Take the findings without evidence out of answer, and return what the log says of the review."""
            label = job.focus.failure_quote_label
            dropped = drop_findings_without_evidence(answer, head_dir=head_dir, pack_text=pack.text, description=description, failure_label=label)
            return {
                "dropped": dropped,
                "rejected": answer.get("rejected"),  # by the second pass, each with its reason; only the code focus asks for it
                "verdict": answer["output_state"],
                "findings": {s: sum(f["severity"] == s for f in answer["findings"]) for s in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES},
                "kept": [{key: finding.get(key) for key in REVIEW_FINDING_KEYS} for finding in answer["findings"]],
            }

        log_entry |= keep_proven_findings(job, answer)
        log_run_line(job, record, pass_records, answer["findings"])
        passed_agent_texts = ""
        if text_review:
            log_entry["text_beside_code"] |= keep_proven_findings(text_job, text_answer)
            log_run_line(text_job, text_record, text_pass_records, text_answer["findings"])
            passed_agent_texts = agent_texts if text_answer["output_state"] == "approve" else ""
            answer = {
                "output_state": "approve" if answer["output_state"] == text_answer["output_state"] == "approve" else "request_changes",
                "summary": f"{answer['summary']} The texts for agents: {text_answer['summary']}",
                "findings": answer["findings"] + text_answer["findings"],
            }
            log_entry["verdict"] = answer["output_state"]
        warning = append_pull_request_mini_agent_review_log(log_path, log_entry)
        result.warnings += [warning] if warning else []
        body = build_pull_request_mini_agent_review_body(
            answer,
            head_sha,
            base_ref,
            description,
            model=setup.model,
            scrub=[str(head_dir), str(head_dir.resolve()), tmp, str(Path(tmp).resolve())],
            passed_agent_texts=passed_agent_texts,
            request=request,
        )

    result.changed = None  # from here a failure may come after GitHub saved the review
    try:
        posted = json.loads(
            run_command(
                runner,
                [
                    "gh",
                    "api",
                    "-X",
                    "POST",
                    f"{pr_api_path}/reviews",
                    "-f",
                    f"commit_id={head_sha}",
                    "-f",
                    f"event={PULL_REQUEST_MINI_AGENT_REVIEW_EVENTS[answer['output_state']]}",
                    "-f",
                    f"body={body}",
                ],
                env=github_env,
            ).stdout
        )
    except (PullRequestMiniAgentReviewError, json.JSONDecodeError) as exc:
        raise PullRequestMiniAgentReviewError(
            f"posting the review failed ({exc}), but GitHub may have saved it. Run this again: if the review for {head_sha[:7]} is there, it does nothing, "
            "unless the PR's description has changed since"
        ) from exc
    result.changed = True
    result.output_state = answer["output_state"]
    result.summary = answer["summary"]
    result.findings = answer["findings"]
    result.review_url = posted.get("html_url")
    return result


def print_pull_request_mini_agent_review_stderr(message: str) -> None:
    print(f"{PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME}: {' '.join(message.split())}", file=sys.stderr)


def raise_on_sigterm(*_: object) -> NoReturn:
    """The command's SIGTERM handler. By default SIGTERM ends Python at once, which would leave the temporary folder and claude behind."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # uv passes on its own SIGTERM, so a second one can come during the cleanup
    raise RuntimeError("SIGTERM stopped the review")


def parse_commit_sha(text: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a full 40-character commit SHA")
    return text


def run_pull_request_mini_agent_review_cli(
    argv: list[str] | None = None,
    *,
    runner: Runner = subprocess.run,
    mint_token: Callable[..., GitHubToken] = mint_github_token,
    **kwargs,
) -> int:
    parser = ToolArgumentParser(
        tool_name=PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME,
        prog=PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND,
        description=(
            "Exit 0 if the mini-agent approves the head commit (with --dry-run: if it would run), 1 if it requests changes or the PR was not reviewed (closed or too large), 2 on error. "
            f"Runs the code_review mini-agent on a PR and posts its verdict as the GitHub App {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}: "
            "an approval, which every merge needs, or a change request."
        ),
    )
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default=PULL_REQUEST_MINI_AGENT_REVIEW_DEFAULT_REPO, help="owner/repo (default nedsnodes/NN)")
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=Path.cwd(),
        help="a clone of the repo to fetch into, or an empty folder to make one in (default: current folder); its checkout is not changed",
    )
    parser.add_argument("--dry-run", action="store_true", help="read the PR and build the brief; run no mini-agent and post nothing")
    parser.add_argument(
        "--review_past_commit",
        type=parse_commit_sha,
        metavar="SHA",
        help="review this commit of the PR, post nothing, add nothing to the review log, and print the run; exit 0 if it gave a usable answer, 1 if the diff is too large, 2 on error",
    )
    parser.add_argument("--effort", choices=MINI_AGENT_EFFORTS, help="with --review_past_commit: claude's effort (default: claude's own default)")
    args = parser.parse_args(argv)
    if args.effort and not args.review_past_commit:
        parser.error("--effort needs --review_past_commit: a real review uses the setup's effort")
    if args.review_past_commit and args.dry_run:
        parser.error("--review_past_commit posts nothing, so it takes no --dry-run")
    result = PullRequestMiniAgentReviewResult(repo=args.repo, number=args.number, dry_run=args.dry_run)
    try:
        permissions = PULL_REQUEST_MINI_AGENT_REVIEW_TOKEN_PERMISSIONS
        if args.review_past_commit:
            permissions = dict.fromkeys(permissions, "read")
        token = mint_token(PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP, [args.repo.rpartition("/")[2]], permissions)
        review_pull_request_with_mini_agent(
            args.repo,
            args.number,
            repo_dir=args.repo_dir,
            dry_run=args.dry_run,
            runner=runner,
            result=result,
            github_env=build_github_token_environment(token, dict(os.environ)),
            past_commit=args.review_past_commit,
            replay_effort=args.effort,
            **kwargs,
        )
    except (PullRequestMiniAgentReviewError, GitHubTokenMintError, json.JSONDecodeError, KeyError) as exc:
        result.output_state = "error"
        result.reasons.append(str(exc))
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result.output_state = "error"
        result.changed = None
        result.reasons.append(
            f"unexpected {type(exc).__name__}: {exc}. A review may already be posted; check before running this again: "
            f"gh pr view {args.number} --repo {args.repo} --comments"
        )
    for warning in result.warnings:
        print_pull_request_mini_agent_review_stderr(f"warning: {warning}")
    return print_tool_output(PULL_REQUEST_MINI_AGENT_REVIEW_TOOL_NAME, result.to_json(), PULL_REQUEST_MINI_AGENT_REVIEW_EXIT_CODES)


if __name__ == "__main__":
    print_pull_request_mini_agent_review_stderr(f"run it as: {PULL_REQUEST_MINI_AGENT_REVIEW_COMMAND}")
    sys.exit(2)
