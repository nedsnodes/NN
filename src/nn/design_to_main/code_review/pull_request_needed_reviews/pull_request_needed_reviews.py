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
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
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
    hash_description,
    parse_description_line,
    parse_pull_request_mini_agent_review_marker,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import CLAUDE_USAGE_LIMIT_PATTERN
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_focus__common import changes_only_plain_pages
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError, read_review_settings
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_STANDING_STATES,
    SECOND_FAMILY_REVIEW_TOOLS,
    GhRunner,
    build_second_family_review_gh,
    parse_second_family_review_marker,
)
from nn.design_to_main.git_and_github.pages_line__common import build_pages_line_step, has_pages_line
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError, mint_github_token

PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME = "pull_request_needed_reviews"
MERGE_GATE_LAUNCHER = "/usr/local/bin/nn-merge-gate"
# Each reviewer and the launcher's command that runs it, in the order in which one of the last two stands in for the other.
REVIEW_COMMANDS = {"claude": "claude_review", "codex": "codex_review", "agy": "agy_review"}
# A token of nn-review1 that can only read. It holds for one hour, and a run can take longer.
READ_PERMISSIONS = {"contents": "read", "pull_requests": "read"}
TOKEN_RENEWED_AFTER_S = 45 * 60
STILL_RUNNING_TEXT = "is still going"  # the launcher's words when the same review of this PR was started elsewhere
# One line for each commit whose author got the answer before agy's review. late_agy_finding_alert reads it.
AGY_NOT_AWAITED_LOG_PATH = Path.home() / ".local" / "state" / "nn-agents" / "code-review" / "agy_not_awaited.jsonl"
AGY_NOT_AWAITED_NOTE = " agy's review is still running. Don't wait for it: if it requests changes, you get a message that says what to do."
# The pages that agents get in their first prompt.
AGENT_START_FILES = Path(__file__).parents[3] / "agent_systems" / "agent_instructions" / "agent_start_files.json"
AGY_BUSY_REASON = "agy was still busy with a review of this PR that began earlier, so it wasn't started again. Don't wait for it: the merge doesn't need it."
AGY_EARLIER_RUN_POSTED_REASON = (
    "agy's review of this commit was posted by a run that began earlier, so its findings aren't in this answer: read them on the PR."
)
VERDICTS = ("approve", "request_changes")
MERGEABLE_READS = 5  # GitHub often works out whether a PR conflicts only after the first question
MERGEABLE_READ_WAIT_S = 3
REWORK_ROUND = 4  # of 576 PRs merged from 2026-12-26 to 12-28, 70 got this far
DECISION_ROUND = 6  # 27 of them got this far
DECISION_HOLDS_ROUNDS = 3
DECISIONS = ("take out", "split", "rewrite", "simpler promise", "count", "go on")
DECISION_LINE = re.compile(
    rf"^[^\w\n]*Round (\d+) decision by [\w-]+[^\w\n]+(?:{'|'.join(DECISIONS)})[^\w\n]+\w", re.IGNORECASE | re.MULTILINE
)  # all on one line, with a reason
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

CLAUDE_FAILED_STEP = (
    "For Claude's review, do what the reasons say. No PR merges without it, so if they name nobody to tell, message code_review_system_manager."
)

CLAUDE_LIMIT_STEP = (
    "Only Claude's own review has to wait for its usage limit. Claude says: {limit}\n"
    "Run this command again for that review when the limit resets, or once an hour if Claude names no time. "
    "nn-leader gets a message about the limit by itself, so tell nobody about it."
)

Runner = Callable[..., subprocess.CompletedProcess]
Starter = Callable[..., subprocess.Popen]


class NeededReviewsError(RuntimeError):
    """The project's reviews can't start; the message says whom to tell."""


@dataclass(frozen=True)
class PostedReview:
    head_sha: str
    base_ref: str
    verdict: str
    url: str | None
    order: int  # its place among all the PR's reviews, oldest first
    standing: bool  # whether the review tools count it: they review a commit again once its review is dismissed
    description: str | None  # the hash of the PR's description that its reviewer read. None in older reviews


@dataclass
class NeededReviewsResult:
    output_state: str
    repo: str
    number: int
    head_sha: str | None = None
    changed: bool = False  # whether a review was posted
    dry_run: bool = False
    round: int | None = None  # which reviewed commit of the PR the head is, or will be
    planned: list[str] = field(default_factory=list)  # --dry-run only: the reviewers it would start
    reviews: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    couldnt_review: list[dict] = field(default_factory=list)
    still_running: list[str] = field(default_factory=list)
    not_awaited: list[str] = field(default_factory=list)  # agy, if it was still reviewing when this answer was given
    reasons: list[str] = field(default_factory=list)
    next_step: str | None = None

    def add_answer(self, name: str, answer: dict) -> None:
        said = answer["output_state"]
        if said == "still_running":
            self.still_running.append(name)
        elif said == "error":
            self.couldnt_review.append({"reviewer": name, "reasons": answer.get("reasons") or []})
            self.reasons.append(f"{name} couldn't review: {'; '.join(answer.get('reasons') or ['no reason given'])}")
        elif said not in VERDICTS:
            self.reasons += [f"{name}: {reason}" for reason in answer.get("reasons") or [said]]
        self.changed = self.changed or bool(answer.get("changed"))
        self.findings += [{"reviewer": name, **finding} for finding in answer.get("findings") or []]


def read_posted_reviews(reviews: list[dict]) -> dict[str, list[PostedReview]]:
    """Each reviewer's own reviews of the PR, oldest first. A review counts only from the account that its tool posts as,
    and with the tool's marker, which names the commit, the base branch and the verdict."""
    posted: dict[str, list[PostedReview]] = {name: [] for name in REVIEW_COMMANDS}
    for order, review in enumerate(sorted(reviews, key=lambda r: r.get("submitted_at") or "")):
        login, body, url = (review.get("user") or {}).get("login"), review.get("body"), review.get("html_url")
        description = parse_description_line(body)
        standing = review.get("state") in SECOND_FAMILY_REVIEW_STANDING_STATES
        if login == f"{PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}[bot]" and (marker := parse_pull_request_mini_agent_review_marker(body)):
            posted["claude"].append(PostedReview(*marker, url, order, standing, description))
        for name, tool in SECOND_FAMILY_REVIEW_TOOLS.items():
            if login == tool.github_login and (found := parse_second_family_review_marker(tool.name, body)):
                posted[name].append(PostedReview(found.head_sha, found.base_ref, found.verdict, url, order, standing, description))
    return posted


def find_author(pr: dict) -> str | None:
    """codex or agy if it wrote the PR, by the account that opened it or the branch AGENT/TASK, else None."""
    login, prefix = (pr.get("user") or {}).get("login"), pr["head"]["ref"].split("/", 1)[0]
    return next((name for name, tool in SECOND_FAMILY_REVIEW_TOOLS.items() if login == tool.github_login or prefix == name), None)


@dataclass(frozen=True)
class ReviewState:
    """What the PR's reviews say about its head."""

    seconds: tuple[str, ...]  # codex and agy, without the PR's author; none in a project that only claude reviews
    on_head: dict[str, PostedReview]  # each reviewer's latest standing review of the head
    before: dict[str, PostedReview]  # each reviewer's latest review before that one: of an earlier commit, or of the head with another description
    round: int  # the reviewed earlier commits, and the head
    up_to_date: tuple[str, ...]  # whose review in on_head read the PR's description as it is now, and with it the author's answers
    last_round: ReviewState | None = None  # what the reviews said about the earlier commit that was reviewed last
    # Who requests changes on the head and must look again, because the description has changed. They are in before, not in on_head.
    second_looks: tuple[str, ...] = ()
    is_agy_left_out: bool = False  # of the first round, if codex reviews in it

    def asked_before(self, name: str) -> bool:
        return name in self.before and self.before[name].verdict == "request_changes"

    @property
    def needed(self) -> list[str]:
        """Who must review the head, whether or not they have."""
        # On a first commit, before can hold Claude's request, if Claude's review was started alone and the description has changed since.
        if not self.before or (self.round == 1 and not any(n in self.on_head or n in self.before for n in self.seconds)):
            return ["claude", *(self.seconds[:1] if self.is_agy_left_out else self.seconds)]
        asked_for_changes = [n for n in self.seconds if self.asked_before(n)]
        already_looked = [n for n in self.seconds if n in self.on_head]  # it may have stood in for one that couldn't
        if not asked_for_changes:
            return ["claude", *(already_looked[:1] or self.seconds[:1])]
        return ["claude", *(n for n in self.seconds if n in asked_for_changes or n == self.seconds[0])]

    def repeats(self, name: str) -> bool:
        """Whether name requested changes before, and again on the head, or twice on the head."""
        return self.asked_before(name) and name in self.on_head and self.on_head[name].verdict == "request_changes"

    def find_tie_breaker(self, name: str) -> str | None:
        """The other of codex and agy, if it may decide on name's repeated request: it wasn't needed in this round itself."""
        return next((n for n in self.seconds if n not in self.needed), None) if name in self.seconds and self.repeats(name) else None

    def is_settled(self, name: str) -> bool:
        """Whether the tie-breaker has decided for the author, after name repeated its request on the head and with the description that name read."""
        decision = self.on_head.get(self.find_tie_breaker(name) or "")
        request = self.on_head.get(name)
        return decision is not None and decision.verdict == "approve" and decision.order > request.order and decision.description == request.description

    @property
    def is_approved_by_codex(self) -> bool:
        return "codex" in self.on_head and self.on_head["codex"].verdict == "approve"

    @property
    def is_claude_waiting(self) -> bool:
        """Whether Claude's review of the head is missing, but would probably be wasted now, because the author still has to act: codex hasn't
        approved the head and no tie-break has settled its request, or agy has made a first request on it that the author hasn't answered."""
        if "claude" in self.on_head or "codex" not in self.needed:
            return False
        is_agy_unanswered = "agy" in self.open_requests and not self.repeats("agy")
        return is_agy_unanswered or not (self.is_approved_by_codex or self.is_settled("codex"))

    def find_decider(self, name: str) -> str | None:
        """Who may still decide on name's repeated request by reviewing the head: the tie-breaker, or the other one if it approved
        the head without having read the author's answer. For agy's request, that one is asked only if no other request is open."""
        if name not in self.seconds or not self.repeats(name):
            return None
        other = next((n for n in self.seconds if n != name), None)
        approved = other in self.on_head and self.on_head[other].verdict == "approve" and (name == "codex" or self.open_requests == ["agy"])
        decider = other if approved else self.find_tie_breaker(name)
        return None if decider in self.up_to_date else decider

    @property
    def undecided(self) -> list[str]:
        """Of codex and agy, those that requested changes before and haven't reviewed the head, if no one has decided in
        their place. For agy, codex's review of a newer commit is enough, but nobody's review of the same commit: agy's request may
        have come late, so that not even the newest description answers it. For codex, only agy's approval is enough, and only if
        agy wasn't needed in this round itself and, for a request on the head, has read the author's answer."""
        agy = self.on_head.get("agy")
        agy_approves = agy is not None and agy.verdict == "approve" and "agy" not in self.needed
        if "codex" in self.second_looks and agy_approves:
            agy_approves = "agy" in self.up_to_date and agy.order > self.before["codex"].order
        missing = [n for n in self.seconds if self.asked_before(n) and n not in self.on_head]
        return [n for n in missing if (not agy_approves if n == "codex" else n in self.second_looks or "codex" not in self.on_head)]

    @property
    def leaves_request_open(self) -> bool:
        """Whether a request for changes on this commit, or an earlier one that nobody has decided since, is still open."""
        return bool(self.open_requests or self.undecided) or (self.asked_before("claude") and "claude" not in self.on_head)

    def find_unread_request(self, known: int) -> PostedReview | None:
        """agy's late request on an earlier commit: codex reviewed the head without seeing how the author answered it: it came
        after codex's review, or during this run, which began when the PR had known reviews."""
        codex, agy = self.on_head.get("codex"), self.before.get("agy")
        if codex is None or agy is None or "agy" in self.on_head or "agy" in self.second_looks or not self.asked_before("agy"):
            return None
        return agy if agy.order >= known or agy.order > codex.order else None

    @property
    def open_requests(self) -> list[str]:
        """Who requests changes on the head, without the requests that a tie-break has settled."""
        return [n for n, review in self.on_head.items() if review.verdict == "request_changes" and not self.is_settled(n)]


def find_reviews_before(posted: dict[str, list[PostedReview]], sha: str, on_commit: dict[str, PostedReview]) -> dict[str, PostedReview]:
    """Each reviewer's latest review before its review in on_commit, which are those of the commit sha: a review of another commit,
    or of this one with another description."""

    def is_before(name: str, review: PostedReview) -> bool:
        if review.head_sha != sha:
            return True
        latest = on_commit.get(name)
        return latest is not None and review.order < latest.order and review.base_ref == latest.base_ref and review.description != latest.description

    return {name: found[-1] for name, all_ in posted.items() if (found := [r for r in all_ if is_before(name, r)])}


def build_last_round(posted: dict[str, list[PostedReview]], seconds: tuple[str, ...], head_sha: str) -> ReviewState | None:
    """What the reviews said about the earlier commit that was reviewed last, dismissed reviews included. None if there is none."""
    earlier = {name: [r for r in all_ if r.head_sha != head_sha] for name, all_ in posted.items()}
    first_review = {r.head_sha: r.order for r in sorted((r for all_ in earlier.values() for r in all_), key=lambda r: r.order, reverse=True)}
    if not first_review:
        return None
    last = max(first_review, key=first_review.__getitem__)  # not the latest review: agy may still answer on an older commit
    on_last = {name: found[-1] for name, all_ in earlier.items() if (found := [r for r in all_ if r.head_sha == last])}
    return ReviewState(seconds, on_last, find_reviews_before(earlier, last, on_last), len(first_review), up_to_date=tuple(on_last))


def build_review_state(
    pr: dict,
    reviews: list[dict],
    description_at_start: str | None = None,
    known: int | None = None,
    *,
    second_reviewers: tuple[str, ...] = tuple(SECOND_FAMILY_REVIEW_TOOLS),
    without_codex: bool = False,
    is_agy_left_out: bool = False,
) -> ReviewState:
    """For the state after a run: description_at_start is the PR's description when the run began, which its reviews read, also if
    the author has changed it since. known is how many reviews the PR had then. The author can't have answered a later one.
    second_reviewers: those of codex and agy that review this project.
    without_codex: agy reviews in codex's place, as if codex had written the PR, unless codex has already reviewed the PR: then only codex, or whoever decides in its place, settles its requests.
    is_agy_left_out: agy doesn't have to review in the first round if codex does."""
    head = (pr["head"]["sha"], pr["base"]["ref"])
    posted = read_posted_reviews(reviews)
    on_head = {name: found[-1] for name, all_ in posted.items() if (found := [r for r in all_ if r.standing and (r.head_sha, r.base_ref) == head])}
    # A new commit makes GitHub dismiss approvals of the old one, so a dismissed review still tells what the reviewer said then.
    before = find_reviews_before(posted, head[0], on_head)
    left_out = find_author(pr) or ("codex" if without_codex and not posted["codex"] else None)
    seconds = tuple(n for n in second_reviewers if n != left_out)
    last_round = build_last_round(posted, seconds, head[0])
    current = {hash_description(pr.get("body")), hash_description(description_at_start or pr.get("body"))}
    up_to_date = tuple(name for name, review in on_head.items() if review.description in current)
    state = ReviewState(seconds, on_head, before, last_round.round + 1 if last_round else 1, up_to_date, last_round, is_agy_left_out=is_agy_left_out)
    asked = {name: on_head[name] for name in state.open_requests if name not in up_to_date and (known is None or on_head[name].order < known)}
    others = {name: review for name, review in on_head.items() if name not in asked}
    return replace(state, on_head=others, before=before | asked, second_looks=tuple(asked))


def is_decision_missing(description: str | None, review_round: int) -> bool:
    """Whether this round needs a decision by the author's manager that the PR's description doesn't have."""
    if review_round < DECISION_ROUND:
        return False
    due = review_round - (review_round - DECISION_ROUND) % DECISION_HOLDS_ROUNDS
    return not any(due <= int(decided) <= review_round for decided in DECISION_LINE.findall(description or ""))


def find_missing_reviewers(state: ReviewState) -> list[str]:
    """Who must review the head now: those needed who haven't yet or, when all have, whoever decides on a repeated request.
    A Claude that waits for codex isn't one of them."""
    if missing := [n for n in state.needed if n not in state.on_head and not (n == "claude" and state.is_claude_waiting)]:
        return missing
    deciders = {state.find_decider(n) for n in state.open_requests}
    return [n for n in state.seconds if n in deciders]


def build_review_command(reviewer: str, repo: str, number: int) -> list[str]:
    return [MERGE_GATE_LAUNCHER, REVIEW_COMMANDS[reviewer], str(number), "--repo", repo]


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


def has_reviewed(name: str, reviews: list[dict], head: str, base: str) -> bool:
    """Whether name has a standing review of this head against this base."""
    return any(review.standing and (review.head_sha, review.base_ref) == (head, base) for review in read_posted_reviews(reviews)[name])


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


def build_conflict_step(base: str) -> str:
    return (
        f"1. In the PR's worktree, run: git fetch origin && git merge origin/{base}\n"
        "2. Resolve the conflict, and fix or decline any finding that is still open.\n"
        "3. Commit, push, and run this command again."
    )


def build_late_request_step(late: PostedReview) -> str:
    return (
        f"Before you merge, answer the findings of agy's late review of the earlier commit {late.head_sha[:7]} ({late.url}), each in one line of the PR description:\n"
        "- fixed, if this commit already does that;\n"
        "- declined, and why;\n"
        "- or follow-up, with a link to its pull request or its row in agent_tasks__list, which must exist before the merge.\n"
        "Push a fix now only for what would do harm once merged: break something that works on main, lose data, or publish a key or private text. In doubt, it is harm. "
        "Then run this command again. If nothing would do harm, push nothing.\n"
    )


def build_root_cause_step(number: int, settings: ReviewSettings) -> str:
    """Only half of the PRs get this sentence. The halves don't follow even and odd numbers, which decide other things in reviews."""
    return "Load the root-cause skill before you fix anything more. " if settings.trials and number % 4 in (0, 1) else ""


def build_decision_step(review_round: int, number: int, settings: ReviewSettings, *, has_open_findings: bool) -> str:
    next_due = review_round + DECISION_HOLDS_ROUNDS - (review_round - DECISION_ROUND) % DECISION_HOLDS_ROUNDS
    return (
        f"{'' if has_open_findings else build_root_cause_step(number, settings)}Round {review_round} of reviews, which a new commit needs, starts only when the author's manager has decided how this PR goes on. Ask it before you fix anything more:\n"
        "1. Send it the PR's link, your lines 'Common part after round ...', what you propose, and, if there is a common part, the simplest promise that it could keep with the input it gets, also if you propose something else. A coder or test_coder asks its manager. "
        f"A manager asks the manager one level up in the list at the top of agents_roster, or {settings.manager} if it is at the top level itself. An author without a manager asks {settings.manager}. {settings.manager} itself asks the manager that it works for or, if it works for none, a manager who didn't work on this PR.\n"
        f"2. It answers with one of these and a reason: {', '.join(DECISIONS)}. "
        "(take out: the part that draws the findings leaves this PR. split: the PR is divided into several. simpler promise: the contract or the description promises less there, and the code follows it. "
        "count: count in the logs or files how often the rare cases occur, and handle only those that do.) "
        "Put its answer in the PR description, on a line of its own, in this form:\n"
        f"Round {review_round} decision by AGENT: DECISION: REASON\n"
        f"3. {'Do what it decided, but push only once, together with the answers to the findings as said below' if has_open_findings else 'Do what it decided, push if that changed the code, and run this command again'}. "
        f"The next decision is due at round {next_due}."
    )


def build_rework_step(review_round: int, number: int, settings: ReviewSettings) -> str:
    return (
        f"{build_root_cause_step(number, settings)}This was round {review_round} of reviews, so don't just patch again. First name the part of this PR that most findings of all rounds are about, "
        "and what the contract or the description promises of it. Choose one answer for that part:\n"
        "- taken out: the job didn't ask for it.\n"
        "- simpler promise: it can't keep its promise with the input it gets, for example because it has to guess. Put the simplest promise that it can keep into the contract or the description, and rewrite the part to that.\n"
        "- counted: each finding names one more rare case. Count in the logs or files how often such cases occur, handle only those that do, and let the program stop at the others with a message that names a way on.\n"
        "- rewritten: the promise is right, but the code is tangled. Have it rewritten from scratch (three_round_rewrite in NN_glossary).\n"
        "- unchanged: none of these fits.\n"
        "Write the answer in the PR description, on a line of its own, in this form:\n"
        f"Common part after round {review_round}: PART: ANSWER: REASON\n"
        f"If the findings have no part in common, write only: Common part after round {review_round}: none\n"
    )


def list_steps_without_push(state: ReviewState, failed: list[str], claude_command: str, manager: str) -> list[str]:
    """For each repeated request on the head, what the author does if it holds only findings that were declined before."""
    steps = []
    for name in state.open_requests:
        only_declined = f"if only findings of {name} that you declined before are left, push nothing"
        decider = state.find_decider(name)
        if name == "codex" and "agy" in state.open_requests and not state.repeats("agy"):
            continue  # agy decided against the author, or raised something new: the author answers that first
        elif decider and decider not in failed:
            steps.append(f"{only_declined}, leave the description as it is, and run this command again: {decider} then decides.")
        elif name == "agy" and state.is_approved_by_codex and state.open_requests != ["agy"]:
            continue  # what the other request needs comes first
        elif name == "agy" and state.is_approved_by_codex and state.repeats(name) and not decider:
            steps.append(
                f"{only_declined}: codex has approved this commit with your reasons in the description, and that settles them. "
                "Merge with the merge skill once Claude has approved it too and CI is green."
            )
        elif state.repeats(name):
            then = "Then run this command again only if this commit still lacks an approval that it needs."
            if name == "codex" and state.is_claude_waiting and "agy" in state.on_head and state.on_head["agy"].verdict == "approve":
                then = f"Then only Claude's approval is missing. This command would ask codex first, so start Claude's review alone: {claude_command}"
            steps.append(
                f"{only_declined} and ask {manager} to decide (if you are {manager} yourself, ask the manager that you work for or, if you work for none, a manager who didn't work on this PR). If it agrees with you, put its decision in the description. {then}"
            )
    return steps


def build_open_request_step(state: ReviewState, number: int, failed: list[str], description: str | None, claude_command: str, settings: ReviewSettings) -> str:
    without_push = [f"{step[0].upper()}{step[1:]}" for step in list_steps_without_push(state, failed, claude_command, settings.manager)]
    # agy has read the declines of what codex repeats, so where it agrees with codex, that is decided. If agy repeats its request too, nn-leader decides.
    both_ask = {"codex", "agy"} <= {*state.open_requests}
    lost_to_agy = both_ask and state.repeats("codex") and not state.repeats("agy") and "agy" in state.up_to_date
    lost = "Fix every finding of codex that agy agrees with: agy has decided against you there, so declining it again changes nothing.\n" if lost_to_agy else ""
    decline = (
        f"{lost}Fix or decline every {'other ' if lost else ''}finding (code_review__runbook, step 5), and put each decline in the PR description, with the finding and your reason. "
        "If you declined new findings and that leaves nothing to fix, push nothing and run this command again: whoever requested changes reviews this commit again, because the description has changed."
    )
    fix = "put all fixes in one new commit, push, and run this command again."
    rework = build_rework_step(state.round, number, settings) if state.round >= REWORK_ROUND else ""
    if is_decision_missing(description, state.round + 1):
        fix = f"{rework}Don't act on that answer yet. {build_decision_step(state.round + 1, number, settings, has_open_findings=True)}\nFor what stays in this PR: {fix}"
    elif rework:
        fix = f"{rework}Then {fix}"
    # What needs no new commit comes first, or the author asks for a decision or a rewrite that nobody needs.
    when = "If you fix anything" + (
        f", also after a decision by {settings.manager}" if any(f"ask {settings.manager} to decide" in step for step in without_push) else ""
    )
    return "\n".join([*without_push, decline, f"{when}: {fix}"])


def list_reviews(state: ReviewState, summaries: dict[str, str | None]) -> list[dict]:
    on_head = state.on_head | {name: state.before[name] for name in state.second_looks}
    return [{"reviewer": name, "verdict": review.verdict, "summary": summaries.get(name), "review_url": review.url} for name, review in on_head.items()]


def build_next_step(result: NeededReviewsResult, state: ReviewState, unread: PostedReview | None, description: str | None, settings: ReviewSettings) -> str:
    """What code_review__runbook has the author do now."""
    failed = [r["reviewer"] for r in result.couldnt_review]
    claude_reasons = "\n".join(reason for r in result.couldnt_review if r["reviewer"] == "claude" for reason in r["reasons"])
    limit = CLAUDE_USAGE_LIMIT_PATTERN.search(claude_reasons)
    claude_step = CLAUDE_LIMIT_STEP.format(limit=limit[0]) if limit else CLAUDE_FAILED_STEP
    note = "".join(f"Note on the PR that {name} couldn't review. " for name in failed if name in state.seconds)
    if result.output_state == "approve":
        return (
            f"{note}{build_late_request_step(unread) if unread else ''}Decline any minor finding in the PR description, and merge with the merge skill once CI is green. "
            "Every new commit costs a whole new round of reviews, so fix a minor finding only if it is a plain bug that is worth one: then push, and run this command again."
        )
    if result.output_state == "too_large":
        return "Split the PR."
    if result.still_running:
        return f"Wait until the review by {' and '.join(result.still_running)} that is already running has ended, then run this command again. Push nothing before that."
    if state.open_requests:
        claude_command = f"sudo -n -u nn-merge-gate {' '.join(build_review_command('claude', result.repo, result.number))}"
        step = build_open_request_step(state, result.number, failed, description, claude_command, settings)
        return f"{note}{step}\n{claude_step}" if "claude" in failed else f"{note}{step}"
    if "claude" in failed:
        return claude_step
    if "claude" in state.on_head and "codex_or_agy" in settings.reviewers and all(n in failed for n in state.seconds):
        return f"No PR merges without codex's or agy's approval, and neither could review. Leave the pull request open, and tell {settings.manager}."
    if stuck := [n for n in state.undecided if n in failed]:
        return f"{' and '.join(stuck)} requested changes before and can't review now, and nobody else may decide. Ask {settings.manager} to decide (if you are {settings.manager} yourself, ask the manager that you work for or, if you work for none, a manager who didn't work on this PR)."
    return "Do what the reasons say, then run this command again."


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
