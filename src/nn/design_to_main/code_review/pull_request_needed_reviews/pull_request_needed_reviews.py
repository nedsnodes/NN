"""Run every review that a pull request's latest commit still needs, Claude's only once codex has approved it, and print one answer.

Usage (only through the merge gate's launcher):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate run_reviews NUMBER [--repo OWNER/REPO] [--dry-run]

The project's settings limit all that follows. Only the reviewers that project_settings.json names take part, and of codex and agy only those whose company
may read the repo (installation_settings.json). Where Claude is the only one, it waits for nobody. The line "Pages: ..." is needed only where pages_line is true,
and codex and agy are spared only where trials is.

It reads the PR's reviews from GitHub, and decides by code_review__runbook who must review the head:
  - First round: Claude, codex and agy, except the one that wrote the PR.
  - After a new commit: Claude and codex (agy if codex wrote the PR), and agy if its latest review requested changes.
  - Second look: whoever requests changes on the head reviews the same commit again once the PR's description has changed,
    because the author may have declined the findings there. A request that a tie-break settled needs none.
  - Tie-break: when all of those have reviewed the head, and codex has requested changes and then again on the head, agy
    decides on the head. codex decides on agy's repeated request, if it reviewed the head before the author answered it. The author starts it by running this command again.
Claude's reviews cost the most, so Claude waits for codex: its review starts, in the same run, once codex has approved the head
or a tie-break has settled codex's request on it. It also waits if agy has requested changes on the head by then, until the author has
answered: a repeated request doesn't hold it up. It starts at once if codex wrote the PR, can't review (failed twice), or
doesn't have to review because agy has done so in its place. The other reviews run at the same time.
It waits for agy only if codex wrote the PR or can't review, in a tie-break, and if agy takes a second look. Otherwise agy runs on after the answer,
and AGY_NOT_AWAITED_LOG_PATH gets a line, from which late_agy_finding_alert tells the author if agy requests changes.
Nobody else who has already reviewed the head is run again. Each review is the launcher's own command (claude_review, codex_review,
agy_review), which posts it. A review that it waits for is run once more if it fails. If codex or agy still can't review, the other one
reviews in its place, unless it has already reviewed the head or wrote the PR. codex's approval settles agy's repeated
request. agy's settles codex's only as a tie-break, never when both reviewed in the same round. A request by agy on an
earlier commit that came too late for codex to read the author's answer doesn't hold up an approved head: next_step has
the author answer it before the merge.

Until codex's weekly limit starts anew (CODEX_SPARED_UNTIL), codex doesn't review a PR that changes only plain pages of docs: agy reviews it
in codex's place, as if codex had written the PR, and codex only if agy fails twice. The exceptions are pages that agents get in their first
prompt (AGENT_START_FILES), and a PR that codex has already reviewed.

Until agy's weekly limit starts anew (AGY_SPARED_UNTIL in agy_sparing__common), agy isn't among those who review in the first round, unless codex doesn't
review the PR or the PR changes something in RISKY_PATHS there. It still stands in for codex and breaks ties. Until then
it also starts only once Claude has approved the commit, except if codex repeats a request for changes, because a request by Claude brings a new commit, which agy would have to review again.
The run waits for an agy that it starts after Claude's approval, so that nobody merges before its answer.

A PR that asks for the short way (short_way__common), a trial, is reviewed as if Claude were the only reviewer, unless the check of the short way
refuses it. If Claude approved the head before the description had the line that quotes the request as it is now, it reviews the head again.

If GitHub says that the PR conflicts with its base branch, it starts no review: the merge that settles the conflict is a
new commit, which needs a whole new round. If GitHub still doesn't know after a few questions, the reviews go on, and
it asks again after them.

A round is one reviewed commit. After round REWORK_ROUND or a later one, next_step asks which part most findings are about, and what the author does with it.
Round DECISION_ROUND, and every DECISION_HOLDS_ROUNDS rounds after it, starts only once the PR's description has the line
"Round N decision by AGENT: DECISION: REASON" (DECISION_LINE) from the author's manager. It isn't needed if no request
for changes was left open on the commit that was reviewed last, nor for a commit whose reviews have begun.

A PR's first review starts only once its description has the line "Pages: ..." (pages_line__common), which names the pages
that the change makes wrong. task_to_pull_request opens drafts without it, and a description can be written without that tool.

--dry-run names the reviews it would start, and starts none. changed then says whether a real run would start any.

Output is one JSON object on stdout: reviews (each reviewer's verdict on the head), findings (of the reviews it ran, each
with its reviewer), round, couldnt_review, still_running, not_awaited, reasons and next_step. output_state approve (exit 0: the head has the
approvals it needs, and no request for changes on it is open; next_step may still ask for answers to a late request by
agy on an earlier commit), planned (exit 0, --dry-run), request_changes, incomplete (a
review is missing or still running, or the PR conflicts), decision_needed or pages_line_needed (no review started), not_open or too_large (exit 1), or error (exit 2).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.installation_settings__common import INSTALLATION_SETTINGS_PATH, read_allowed_companies
from nn.common.json_file__common import append_json_line
from nn.common.project_settings__common import ReviewSettings
from nn.design_to_main.code_review.agy_sparing__common import AGY_SPARED_UNTIL, changes_risky_program, is_agy_spared
from nn.design_to_main.code_review.codex_sparing__common import CODEX_SPARED_UNTIL, is_codex_spared
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import (
    PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP,
    parse_pull_request_mini_agent_review_marker,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import changes_only_plain_pages
from nn.design_to_main.code_review.pull_request_needed_reviews.needed_reviews_answer import (
    MERGE_GATE_LAUNCHER,
    NeededReviewsResult,
    build_conflict_step,
    build_decision_step,
    build_next_step,
    build_review_command,
    is_decision_missing,
    list_reviews,
)
from nn.design_to_main.code_review.pull_request_needed_reviews.review_state__common import (
    ReviewState,
    build_review_state,
    find_author,
    find_missing_reviewers,
    has_reviewed,
)
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError, read_review_settings
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_TOOLS,
    GhRunner,
    build_second_family_review_gh,
)
from nn.design_to_main.git_and_github.pages_line__common import build_pages_line_step, has_pages_line
from nn.design_to_main.merge.short_way_check.short_way__common import asks_for_short_way, find_request, find_short_way_refusals
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError, mint_github_token

PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME = "pull_request_needed_reviews"
# A token of nn-review1 that can only read. It holds for one hour, and a run can take longer.
READ_PERMISSIONS = {"contents": "read", "pull_requests": "read"}
TOKEN_RENEWED_AFTER_S = 45 * 60
STILL_RUNNING_TEXT = "is still going"  # the launcher's words when the same review of this PR was started elsewhere
# One line for each commit whose author got the answer before agy's review. late_agy_finding_alert reads it.
AGY_NOT_AWAITED_LOG_PATH = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "agy_not_awaited.jsonl"
AGY_NOT_AWAITED_NOTE = " agy's review is still running. Don't wait for it: if it requests changes, you get a message that says what to do."
# The pages that agents get in their first prompt.
AGENT_START_FILES = Path(__file__).parents[3] / "agent_systems" / "agent_instructions" / "agent_start_files.json"
MAKE_UP_FOR_SHORT_WAY_STEP = (
    "Before the merge, make up for what the short way let you leave out: the contract and the test_manager's tests, where design_to_main__AA asks for them."
)
AGY_BUSY_REASON = "agy was still busy with a review of this PR that began earlier, so it wasn't started again. Don't wait for it: the merge doesn't need it."
AGY_EARLIER_RUN_POSTED_REASON = (
    "agy's review of this commit was posted by a run that began earlier, so its findings aren't in this answer: read them on the PR."
)
MERGEABLE_READS = 5  # GitHub often works out whether a PR conflicts only after the first question
MERGEABLE_READ_WAIT_S = 3
EXIT_CODES = {
    "approve": 0,
    "planned": 0,
    "request_changes": 1,
    "incomplete": 1,
    "decision_needed": 1,
    "pages_line_needed": 1,
    "not_open": 1,
    "too_large": 1,
    "error": 2,
}

CLAUDE_WAITS_REASON = (
    "claude's review of this commit is still missing: this command starts it once codex has approved the commit or a tie-break has settled codex's request, "
    "and once you have answered agy's first request for changes on it, if there is one"
)
AGY_AFTER_CLAUDE_REASON = f"agy's review isn't started yet: until {AGY_SPARED_UNTIL:%Y-%m-%d %H:%M} UTC agy is spared, and starts only once Claude has approved the commit or, if codex has repeated its request for changes, when you run this command again"
UNAWAITED_AGY_HELP = (
    f" It doesn't wait for agy, unless it is before {AGY_SPARED_UNTIL:%Y-%m-%d %H:%M} UTC, codex wrote the PR or can't review, agy breaks a tie, or agy looks again at the same commit. So agy's review may still run, and post, after this command"
    " has ended. If agy then requests changes, late_agy_finding_alert messages the author."
)
EXIT_CODE_HELP = " Exit 0 if the head has the approvals it needs and no request for changes on it is open and it doesn't conflict (with --dry-run: if it could plan), 1 if not, 2 if it could not tell. Do what next_step says also after exit 0: a late request by agy on an earlier commit may still need an answer."


Runner = Callable[..., subprocess.CompletedProcess]
Starter = Callable[..., subprocess.Popen]


class NeededReviewsError(RuntimeError):
    """The project's reviews can't start; the message says whom to tell."""


def read_answer(done: subprocess.CompletedProcess) -> dict:
    """The JSON that one run of a review printed. output_state is still_running if another run of it holds the launcher's lock."""
    try:
        answer = json.loads(done.stdout)
    except json.JSONDecodeError:
        lines = (done.stderr or done.stdout).strip().splitlines()
        return {"output_state": "error", "reasons": [f"exit {done.returncode}: {lines[-1][:300] if lines else 'no output'}"]}
    if any(STILL_RUNNING_TEXT in reason for reason in answer.get("reasons") or []):
        return {**answer, "output_state": "still_running"}
    return answer


def run_review(reviewer: str, repo: str, number: int, run: Runner, first_answer: dict | None = None) -> dict:
    """Run one review through the launcher, and once more if it fails. first_answer is that of a first run that was started elsewhere."""
    options = {"capture_output": True, "text": True, "check": False}
    answer = first_answer or read_answer(run(build_review_command(reviewer, repo, number), **options))
    return read_answer(run(build_review_command(reviewer, repo, number), **options)) if answer["output_state"] == "error" else answer


class UnawaitedReview:
    """agy's review, started in a session of its own so that it outlives this command. Its output goes to an unnamed file,
    since a pipe would break when this command ends."""

    def __init__(self, repo: str, number: int, start: Starter) -> None:
        self.output = tempfile.TemporaryFile("w+", encoding="utf-8")  # noqa: SIM115 - the review writes to it after this command
        command = build_review_command("agy", repo, number)
        # The folder that this command runs in is deleted when it ends.
        self.process = start(command, stdin=subprocess.DEVNULL, stdout=self.output, stderr=subprocess.DEVNULL, start_new_session=True, cwd=Path.home())

    def has_ended(self) -> bool:
        return self.process.poll() is not None

    def wait_for_answer(self) -> dict:
        code = self.process.wait()
        with self.output:
            self.output.seek(0)
            return read_answer(subprocess.CompletedProcess(["agy_review"], code, self.output.read(), ""))


def is_agy_awaited(state: ReviewState) -> bool:
    """Whether this run needs agy's verdict from the start: codex wrote the PR, agy breaks a tie, or
    agy looks again at the head: has_reviewed can't tell its two reviews of one commit apart."""
    return "codex" not in state.seconds or "agy" not in state.needed or "agy" in state.second_looks or "agy" in state.on_head


def log_agy_not_awaited(log_path: Path, repo: str, pr: dict, head: str) -> None:
    line = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "repo": repo, "number": pr["number"], "head_sha": head, "branch": pr["head"]["ref"]}
    append_json_line(log_path, line)


def run_reviews(reviewers: list[str], repo: str, number: int, run: Runner, started: UnawaitedReview | None = None) -> dict[str, dict]:
    """Run these reviews at the same time. started is agy's, if it already runs: then it is waited for, and run again only if it failed."""

    def run_one(name: str) -> dict:
        return run_review(name, repo, number, run, first_answer=started.wait_for_answer() if name == "agy" and started else None)

    with ThreadPoolExecutor(max_workers=max(len(reviewers), 1)) as pool:
        return dict(zip(reviewers, pool.map(run_one, reviewers), strict=True))


def find_second_reviewers(repo: str, settings: ReviewSettings, installation_settings: Path) -> tuple[str, ...]:
    """Those of codex and agy that may review this project; none if it wants only claude."""
    if "codex_or_agy" not in settings.reviewers:
        return ()
    companies = read_allowed_companies(repo, installation_settings)
    allowed = tuple(name for name, tool in SECOND_FAMILY_REVIEW_TOOLS.items() if tool.company in companies)
    if not allowed:
        raise NeededReviewsError(
            f"the settings of {repo} want a review by codex or agy, but {installation_settings} lets neither read it, so nothing was reviewed. Only the user decides which companies may read a repo: don't change that file, tell {settings.manager}"
        )
    return allowed


def find_refusals(gh: GhRunner, repo: str, pr: dict, reviews: list[dict], now: datetime) -> list[str]:
    """Why a PR that asks for the short way gets the ordinary reviews; an empty list means that only Claude reviews it."""
    try:
        return find_short_way_refusals(lambda arguments: gh(arguments).decode(), repo, pr, reviews, now)
    except Exception as exc:  # noqa: BLE001 - whatever goes wrong here, the PR can still get the ordinary reviews
        return [f"couldn't find out whether it may go the short way ({type(exc).__name__}: {exc})"]


def leave_out_reviews_without_request(pr: dict, reviews: list[dict]) -> list[dict]:
    """Without Claude's reviews of the head that don't repeat the description's line with the request: on the short way, neither the review tool nor the merge program counts them."""
    request, head = find_request(pr), pr["head"]["sha"]

    def counts(review: dict) -> bool:
        marker = parse_pull_request_mini_agent_review_marker(review.get("body"))
        return marker is None or marker[0] != head or (request is not None and request in review["body"])

    return [review for review in reviews if counts(review)]


def read_pull_request(gh: GhRunner, repo: str, number: int) -> tuple[dict, list[dict]]:
    pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"]))
    pages = json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews?per_page=100"]))
    return pr, [review for page in pages for review in page]


def read_mergeable(gh: GhRunner, repo: str, number: int, pr: dict, sleep: Callable[[float], None]) -> bool | None:
    """False if the PR conflicts with its base, and None if GitHub still hasn't worked it out after MERGEABLE_READS readings, pr being the first."""
    mergeable = pr.get("mergeable")
    for _ in range(MERGEABLE_READS - 1):
        if mergeable is not None:
            break
        sleep(MERGEABLE_READ_WAIT_S)
        mergeable = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"])).get("mergeable")
    return mergeable


def read_changed_files(gh: GhRunner, repo: str, number: int) -> tuple[list[dict], list[str]]:
    """The PR's changed files as GitHub gives them, and all their paths, old and new."""
    pages = json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/files?per_page=100"]))
    files = [file for page in pages for file in page]
    return files, [name for file in files for name in (file.get("previous_filename"), file["filename"]) if name]


def can_spare_codex(changed: list[str], reviewer_texts: tuple[str, ...]) -> bool:
    """Whether the PR changes only plain pages of docs, and none that agents get in their first prompt."""
    kinds = json.loads(AGENT_START_FILES.read_text(encoding="utf-8"))["kinds"]
    start_files = {entry["file"] for entries in kinds.values() for entry in entries if "file" in entry}
    return changes_only_plain_pages(changed, reviewer_texts) and start_files.isdisjoint(changed)


def run_needed_reviews(
    result: NeededReviewsResult,
    gh: GhRunner,
    run: Runner = subprocess.run,
    start: Starter = subprocess.Popen,
    not_awaited_log: Path = AGY_NOT_AWAITED_LOG_PATH,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    installation_settings: Path = INSTALLATION_SETTINGS_PATH,
) -> None:
    """Fill in result as it goes, so that a failure after the reviews still shows what they posted."""
    repo, number = result.repo, result.number
    pr, reviews = read_pull_request(gh, repo, number)
    description = pr.get("body")
    head = result.head_sha = pr["head"]["sha"]
    base = pr["base"]["ref"]
    if pr.get("state") != "open":
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} is {pr.get('state')}, so nothing was reviewed")
        return
    mergeable = read_mergeable(gh, repo, number, pr, sleep)
    started_at = now()
    settings = read_review_settings(gh, repo, pr)
    second_reviewers = find_second_reviewers(repo, settings, installation_settings)
    goes_short_way = False
    if asks_for_short_way(pr):
        refusals = find_refusals(gh, repo, pr, reviews, started_at)
        goes_short_way = not refusals
        if goes_short_way:
            second_reviewers = ()
            reviews = leave_out_reviews_without_request(pr, reviews)
        else:
            result.reasons.append(
                f"this PR gets the ordinary reviews, because the short way isn't open to it: {'; '.join(refusals)}. {MAKE_UP_FOR_SHORT_WAY_STEP}"
            )
    is_codex_short, is_agy_short = (settings.trials and is_spared(started_at) for is_spared in (is_codex_spared, is_agy_spared))
    changed = read_changed_files(gh, repo, number)[1] if is_codex_short or is_agy_short else []
    options = {
        "second_reviewers": second_reviewers,
        "without_codex": is_codex_short and can_spare_codex(changed, settings.reviewer_texts),
        "is_agy_left_out": is_agy_short and not changes_risky_program(changed),
    }
    without_codex = options["without_codex"]
    state, known = build_review_state(pr, reviews, **options), len(reviews)
    result.round = state.round
    if without_codex and "codex" not in state.seconds and find_author(pr) != "codex":
        result.reasons.append(
            f"codex doesn't review this PR: it changes only pages of docs, and codex is spared until {CODEX_SPARED_UNTIL:%Y-%m-%d %H:%M} UTC. agy reviews it in its place, and codex only if agy can't"
        )
    if state.is_agy_left_out and state.round == 1 and "agy" in state.seconds and "agy" not in state.needed and "agy" not in state.on_head:
        result.reasons.append(
            f"agy doesn't review this PR's first commit: it is spared until {AGY_SPARED_UNTIL:%Y-%m-%d %H:%M} UTC. It reviews only if codex can't, or to break a tie"
        )
    if mergeable is False:
        result.output_state = "incomplete"
        result.reviews = list_reviews(state, {})
        result.reasons.append(f"PR {number} conflicts with {base}, so no review was started")
        result.next_step = build_conflict_step(base)
        return
    last = state.last_round
    has_begun = bool(state.on_head or state.second_looks)
    if not has_begun and last and last.leaves_request_open and is_decision_missing(pr.get("body"), state.round):
        result.output_state = "decision_needed"
        result.reasons.append(f"PR {number} has had {state.round - 1} rounds of reviews, and its description has no decision for round {state.round}")
        result.next_step = build_decision_step(state.round, number, settings, has_open_findings=False)
        return
    is_first_review = not has_begun and last is None
    if settings.pages_line and is_first_review and not has_pages_line(description or ""):
        result.output_state = "pages_line_needed"
        result.reasons.append(f'PR {number}\'s description has no line "Pages: ...", so no review was started')
        result.next_step = (
            f"{build_pages_line_step()}\nThen run this command again. It needs no new commit: gh pr edit {number} --repo {repo} --body-file FILE "
            "replaces the whole description, so FILE must hold the old text too."
        )
        return
    needed = find_missing_reviewers(state)
    # Claude waits for codex. So if codex repeats its request, agy, which may then settle it, can't wait for Claude.
    is_agy_held = is_agy_short and "agy" in state.seconds and "agy" not in state.on_head and not state.repeats("codex")
    # A risky program gets one review by agy, which a request for changes may have put off in the first round.
    if is_agy_held and not state.is_agy_left_out and "agy" not in state.before and "agy" not in needed:
        needed.append("agy")
    is_agy_held = is_agy_held and "agy" in needed
    if result.dry_run:
        result.output_state, result.planned, result.changed = "planned", needed, bool(needed)
        result.reviews = list_reviews(state, {})
        if state.is_claude_waiting:
            result.reasons.append(CLAUDE_WAITS_REASON)
        return

    agy = UnawaitedReview(repo, number, start) if "agy" in needed and not is_agy_held and not is_agy_awaited(state) else None
    awaited = [n for n in needed if n != "agy" or (agy is None and not is_agy_held)]
    answers = run_reviews(awaited, repo, number, run)
    for name, answer in answers.items():
        result.add_answer(name, answer)
    failed = [n for n in awaited if n in state.seconds and answers[n]["output_state"] == "error"]
    # So that pages don't wait while agy can't review.
    codex_steps_in = ["codex"] if without_codex and find_author(pr) != "codex" and "codex" not in state.seconds else []
    second_batch: list[str] = []
    if failed:
        second_batch = [
            n
            for n in state.seconds
            if n not in answers and (n not in state.on_head or (n == "agy" and "codex" in state.second_looks and n not in state.up_to_date))
        ]
        second_batch += codex_steps_in
    if state.is_claude_waiting:
        pr, reviews = read_pull_request(gh, repo, number)
        is_same = pr.get("state") == "open" and (pr["head"]["sha"], pr["base"]["ref"]) == (head, base)
        if is_same and ("codex" in failed or not build_review_state(pr, reviews, description, known, **options).is_claude_waiting):
            second_batch.append("claude")
    if is_agy_short and agy is None and "agy" in second_batch:
        is_agy_held = True
        second_batch.remove("agy")
    later_answers = run_reviews(second_batch, repo, number, run, started=agy)
    if is_agy_held:
        claude = answers.get("claude") or later_answers.get("claude") or {}
        has_claude_approved = claude.get("output_state") == "approve" or ("claude" in state.on_head and state.on_head["claude"].verdict == "approve")
        if not has_claude_approved:
            result.reasons.append(AGY_AFTER_CLAUDE_REASON)
        else:
            later_answers |= run_reviews(["agy"], repo, number, run)
            if later_answers["agy"]["output_state"] == "error":
                later_answers |= run_reviews(codex_steps_in, repo, number, run)
    for name, answer in later_answers.items():
        result.add_answer(name, answer)
    answers |= later_answers

    agy_ended = agy is not None and agy.has_ended()  # asked before GitHub is, so that a review it posted is in what GitHub says
    pr, reviews = read_pull_request(gh, repo, number)
    if agy and "agy" not in answers:
        agy_posted = has_reviewed("agy", reviews, head, base)
        if agy_ended or agy_posted:
            answers["agy"] = agy.wait_for_answer()  # having posted, it is about to end
            if answers["agy"]["output_state"] != "still_running":
                result.add_answer("agy", answers["agy"])
            else:
                result.reasons.append(AGY_EARLIER_RUN_POSTED_REASON if agy_posted else AGY_BUSY_REASON)
        else:
            result.not_awaited.append("agy")
            log_agy_not_awaited(not_awaited_log, repo, pr, head)
    if pr.get("state") != "open":
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} became {pr.get('state')} during the reviews")
        return
    if (pr["head"]["sha"], pr["base"]["ref"]) != (head, base):
        result.output_state = "incomplete"
        result.reasons.append(f"the PR moved from {head[:7]} on {base} to {pr['head']['sha'][:7]} on {pr['base']['ref']} during the reviews")
        result.next_step = "Run this command again, and push nothing while it runs." + (AGY_NOT_AWAITED_NOTE if result.not_awaited else "")
        return
    if goes_short_way:
        found, reviews = len(reviews), leave_out_reviews_without_request(pr, reviews)
        if len(reviews) < found and not has_reviewed("claude", reviews, head, base):
            result.reasons.append(
                "a review by Claude of this commit doesn't count, because it doesn't repeat the description's line with the request as it is now"
            )
    state = build_review_state(pr, reviews, description, known, **options)
    result.round = state.round
    summaries = {name: answer.get("summary") for name, answer in answers.items()}
    result.reviews = list_reviews(state, summaries)
    unread = state.find_unread_request(known)
    if unread:
        result.reasons.append(f"agy requested changes on the earlier commit {unread.head_sha[:7]} too late for codex to read your answer: {unread.url}")
    approved = [n for n, review in state.on_head.items() if review.verdict == "approve"]
    is_too_large = any(answer["output_state"] == "too_large" for answer in answers.values())
    if state.is_claude_waiting and not is_too_large and "claude" not in answers:
        result.reasons.append(CLAUDE_WAITS_REASON)
    if is_too_large:
        result.output_state = "too_large"
    elif result.still_running:
        result.output_state = "incomplete"
    elif state.open_requests:
        result.output_state = "request_changes"
    elif "claude" in approved and (not second_reviewers or any(n in approved for n in state.seconds)) and not state.undecided:
        result.output_state = "approve"
    else:
        result.output_state = "incomplete"
    if result.output_state == "approve" and pr.get("mergeable") is False:
        result.output_state = "incomplete"
        result.reasons.append(f"PR {number} is approved, but conflicts with {base}, so it can't merge")
        result.next_step = build_conflict_step(base)
    else:
        result.next_step = build_next_step(result, state, unread, pr.get("body"), settings)
        if result.output_state == "approve" and asks_for_short_way(pr) and not goes_short_way:
            result.next_step = f"{MAKE_UP_FOR_SHORT_WAY_STEP} {result.next_step}"
    result.next_step += AGY_NOT_AWAITED_NOTE if result.not_awaited else ""


def build_pull_request_needed_reviews_gh(
    repo: str, mint_token: Callable[..., GitHubToken] = mint_github_token, run: Runner = subprocess.run, clock: Callable[[], float] = time.monotonic
) -> GhRunner:
    """A gh that reads this repo as nn-review1, whose key the merge gate holds."""
    gh, renewed_at = None, 0.0

    def read(arguments: list[str]) -> bytes:
        nonlocal gh, renewed_at
        if gh is None or clock() - renewed_at > TOKEN_RENEWED_AFTER_S:
            token = mint_token(PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP, [repo.rpartition("/")[2]], READ_PERMISSIONS)
            gh, renewed_at = build_second_family_review_gh(token.token, run), clock()
        return gh(arguments)

    return read


def run_pull_request_needed_reviews_cli(
    argv: list[str] | None = None,
    *,
    build_gh: Callable[[str], GhRunner] = build_pull_request_needed_reviews_gh,
    run: Runner = subprocess.run,
    start: Starter = subprocess.Popen,
    not_awaited_log: Path = AGY_NOT_AWAITED_LOG_PATH,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    installation_settings: Path = INSTALLATION_SETTINGS_PATH,
) -> int:
    parser = ToolArgumentParser(
        tool_name=PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME,
        prog="uv run python -m nn.design_to_main.code_review.pull_request_needed_reviews",
        description=__doc__.split("\n\n")[0] + UNAWAITED_AGY_HELP + EXIT_CODE_HELP,
    )
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument("--dry-run", action="store_true", help="name the reviews it would start, and start none")
    args = parser.parse_args(argv)
    result = NeededReviewsResult("error", args.repo, args.number, dry_run=args.dry_run)
    try:
        run_needed_reviews(result, build_gh(args.repo), run, start, not_awaited_log, sleep, now, installation_settings)
    except (NeededReviewsError, PullRequestReviewError, GitHubTokenMintError) as exc:
        result.reasons.append(str(exc))
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result.reasons.append(f"unexpected {type(exc).__name__}: {exc}")
    return print_tool_output(PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME, asdict(result), EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(
        f"{PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME}: Run it through the launcher instead: sudo -n -u nn-merge-gate {MERGE_GATE_LAUNCHER} run_reviews NUMBER\n"
    )
    sys.exit(2)
