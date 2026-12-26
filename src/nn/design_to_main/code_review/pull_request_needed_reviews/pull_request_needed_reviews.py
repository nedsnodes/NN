"""Run every review that a pull request's latest commit still needs, at the same time, and print one answer.

Usage (only through the merge gate's launcher):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate needed-reviews NUMBER [--repo OWNER/REPO] [--dry-run]

It reads the PR's reviews from GitHub, and decides by code_review__runbook who must review the head:
  - First round: Claude, codex and agy, except the one that wrote the PR.
  - After a new commit: Claude, and each of codex and agy whose latest review requested changes. If neither did, codex,
    or agy if codex wrote the PR.
  - Tie-break: when all of those have reviewed the head, and codex or agy has requested changes on an earlier commit and
    again on the head, the other of the two decides on the head. The author starts it by running this command again.
Whoever has already reviewed the head isn't run again. Each review is the launcher's own command (review, codex-review,
agy-review), which posts it. A review that fails is run once more. If codex or agy still can't review, the other one
reviews in its place, unless it has already reviewed the head or wrote the PR. An approval settles the other's repeated
request only as a tie-break, never when both reviewed in the same round.

--dry-run names the reviews it would start, and starts none. changed then says whether a real run would start any.

Output is one JSON object on stdout: reviews (each reviewer's verdict on the head), findings (of the reviews it ran, each
with its reviewer), couldnt_review, still_running, reasons and next_step. output_state approve (exit 0: the head has the
approvals it needs, and no request for changes is open), planned (exit 0, --dry-run), request_changes, incomplete (a
review is missing or still running), not_open or too_large (exit 1), or error (exit 2).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

from nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review import PULL_REQUEST_AGY_REVIEW_TOOL
from nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review import (
    PULL_REQUEST_CODEX_REVIEW_TOKEN_FILE,
    PULL_REQUEST_CODEX_REVIEW_TOOL,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP,
    parse_pull_request_mini_agent_review_marker,
)
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_STANDING_STATES,
    GhRunner,
    SecondFamilyReviewError,
    build_second_family_review_gh,
    parse_second_family_review_marker,
    read_second_family_review_token,
)

PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME = "pull_request_needed_reviews"
MERGE_GATE_LAUNCHER = "/usr/local/bin/nn-merge-gate"
# Each reviewer and the launcher's command that runs it, in the order in which one of the last two stands in for the other.
REVIEW_COMMANDS = {"claude": "review", "codex": "codex-review", "agy": "agy-review"}
SECOND_FAMILY_TOOLS = {"codex": PULL_REQUEST_CODEX_REVIEW_TOOL, "agy": PULL_REQUEST_AGY_REVIEW_TOOL}
STILL_RUNNING_TEXT = "is still going"  # the launcher's words when the same review of this PR was started elsewhere
VERDICTS = ("approve", "request_changes")
EXIT_CODES = {"approve": 0, "planned": 0, "request_changes": 1, "incomplete": 1, "not_open": 1, "too_large": 1, "error": 2}

EXIT_CODE_HELP = (
    " Exit 0 if the head has the approvals it needs and no request for changes is open (with --dry-run: if it could plan), 1 if not, 2 if it could not tell."
)

CLAUDE_FAILED_STEP = (
    "For Claude's review, do what the reasons say. No PR merges without it, so if they name nobody to tell, message code_review_system_manager."
)

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class PostedReview:
    head_sha: str
    base_ref: str
    verdict: str
    url: str | None
    order: int  # its place among all the PR's reviews, oldest first


@dataclass
class NeededReviewsResult:
    output_state: str
    repo: str
    number: int
    head_sha: str | None = None
    changed: bool = False  # whether a review was posted
    dry_run: bool = False
    planned: list[str] = field(default_factory=list)  # --dry-run only: the reviewers it would start
    reviews: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    couldnt_review: list[dict] = field(default_factory=list)
    still_running: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    next_step: str | None = None


def read_posted_reviews(reviews: list[dict]) -> dict[str, list[PostedReview]]:
    """Each reviewer's own reviews of the PR, oldest first. A review counts only from the account that its tool posts as,
    and with the tool's marker, which names the commit, the base branch and the verdict."""
    posted: dict[str, list[PostedReview]] = {name: [] for name in REVIEW_COMMANDS}
    for order, review in enumerate(sorted(reviews, key=lambda r: r.get("submitted_at") or "")):
        login, body, url = (review.get("user") or {}).get("login"), review.get("body"), review.get("html_url")
        if login == f"{PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}[bot]" and (marker := parse_pull_request_mini_agent_review_marker(body)):
            posted["claude"].append(PostedReview(*marker, url, order))
        for name, tool in SECOND_FAMILY_TOOLS.items():
            if login == tool.github_login and (found := parse_second_family_review_marker(tool.name, body)):
                posted[name].append(PostedReview(found.head_sha, found.base_ref, found.verdict, url, order))
    return posted


def is_standing(review: dict) -> bool:
    """Whether the review tools count this review: they review a commit again once its review is dismissed."""
    return review.get("state") in SECOND_FAMILY_REVIEW_STANDING_STATES


def find_author(pr: dict) -> str | None:
    """codex or agy if it wrote the PR, by the account that opened it or the branch AGENT/TASK, else None."""
    login, prefix = (pr.get("user") or {}).get("login"), pr["head"]["ref"].split("/", 1)[0]
    return next((name for name, tool in SECOND_FAMILY_TOOLS.items() if login == tool.github_login or prefix == name), None)


@dataclass(frozen=True)
class ReviewState:
    """What the PR's reviews say about its head."""

    seconds: tuple[str, ...]  # codex and agy, without the PR's author
    on_head: dict[str, PostedReview]  # each reviewer's latest standing review of the head
    before: dict[str, str]  # each reviewer's latest verdict on an earlier commit

    @property
    def needed(self) -> list[str]:
        """Who must review the head, whether or not they have."""
        if not self.before:
            return ["claude", *self.seconds]
        asked_for_changes = [n for n in self.seconds if self.before.get(n) == "request_changes"]
        already_looked = [n for n in self.seconds if n in self.on_head]  # it may have stood in for one that couldn't
        return ["claude", *(asked_for_changes or already_looked[:1] or self.seconds[:1])]

    def repeats(self, name: str) -> bool:
        """Whether name requested changes in its latest review of an earlier commit, and again on the head."""
        return self.before.get(name) == "request_changes" and name in self.on_head and self.on_head[name].verdict == "request_changes"

    def find_tie_breaker(self, name: str) -> str | None:
        """The other of codex and agy, if it may decide on name's repeated request: it wasn't needed in this round itself."""
        return next((n for n in self.seconds if n not in self.needed), None) if name in self.seconds and self.repeats(name) else None

    def is_settled(self, name: str) -> bool:
        """Whether the tie-breaker has decided for the author, after name repeated its request on the head."""
        decision = self.on_head.get(self.find_tie_breaker(name) or "")
        return decision is not None and decision.verdict == "approve" and decision.order > self.on_head[name].order

    @property
    def undecided(self) -> list[str]:
        """Of codex and agy, those that requested changes before and haven't reviewed the head, if no one has decided in
        their place: only a reviewer that wasn't needed in this round itself may."""
        approved = any(n not in self.needed and n in self.on_head and self.on_head[n].verdict == "approve" for n in self.seconds)
        return [n for n in self.seconds if self.before.get(n) == "request_changes" and n not in self.on_head and not approved]

    @property
    def open_requests(self) -> list[str]:
        """Who requests changes on the head, without the requests that a tie-break has settled."""
        return [n for n, review in self.on_head.items() if review.verdict == "request_changes" and not self.is_settled(n)]


def build_review_state(pr: dict, reviews: list[dict]) -> ReviewState:
    head = (pr["head"]["sha"], pr["base"]["ref"])
    every, standing = read_posted_reviews(reviews), read_posted_reviews([r for r in reviews if is_standing(r)])
    on_head = {name: found[-1] for name, all_ in standing.items() if (found := [r for r in all_ if (r.head_sha, r.base_ref) == head])}
    # A new commit makes GitHub dismiss approvals of the old one, so a dismissed review still tells what the reviewer said then.
    before = {name: found[-1].verdict for name, all_ in every.items() if (found := [r for r in all_ if r.head_sha != head[0]])}
    author = find_author(pr)
    return ReviewState(tuple(n for n in SECOND_FAMILY_TOOLS if n != author), on_head, before)


def find_missing_reviewers(state: ReviewState) -> list[str]:
    """Who must review the head now: those needed who haven't yet or, when all have, the one who breaks a tie."""
    if missing := [n for n in state.needed if n not in state.on_head]:
        return missing
    tie_breakers = {state.find_tie_breaker(n) for n in state.open_requests} - {None, *state.on_head}
    return [n for n in state.seconds if n in tie_breakers]


def run_review(reviewer: str, repo: str, number: int, run: Runner) -> dict:
    """Run one review through the launcher, once more if it fails, and return its JSON. output_state is still_running if
    another run of it holds the launcher's lock."""
    answer: dict = {}
    for _ in range(2):
        done = run([MERGE_GATE_LAUNCHER, REVIEW_COMMANDS[reviewer], str(number), "--repo", repo], capture_output=True, text=True, check=False)
        try:
            answer = json.loads(done.stdout)
        except json.JSONDecodeError:
            lines = (done.stderr or done.stdout).strip().splitlines()
            answer = {"output_state": "error", "reasons": [f"exit {done.returncode}: {lines[-1][:300] if lines else 'no output'}"]}
        if any(STILL_RUNNING_TEXT in reason for reason in answer.get("reasons") or []):
            return {**answer, "output_state": "still_running"}
        if answer["output_state"] != "error":
            break
    return answer


def run_reviews(reviewers: list[str], repo: str, number: int, run: Runner) -> dict[str, dict]:
    with ThreadPoolExecutor(max_workers=max(len(reviewers), 1)) as pool:
        return dict(zip(reviewers, pool.map(lambda name: run_review(name, repo, number, run), reviewers), strict=True))


def read_pull_request(gh: GhRunner, repo: str, number: int) -> tuple[dict, list[dict]]:
    pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"]))
    pages = json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews?per_page=100"]))
    return pr, [review for page in pages for review in page]


def build_next_step(result: NeededReviewsResult, state: ReviewState) -> str:
    """What code_review__runbook has the author do now."""
    failed = [r["reviewer"] for r in result.couldnt_review]
    if result.output_state == "approve":
        note = "".join(f"Note on the PR that {name} couldn't review. " for name in failed)
        return (
            f"{note}Decline any minor finding in the PR description, and merge with the merge skill once CI is green. "
            "If you fix one instead, push, then run this command again."
        )
    if result.output_state == "too_large":
        return "Split the PR."
    if result.still_running:
        return f"Wait until the review by {' and '.join(result.still_running)} that is already running has ended, then run this command again. Push nothing before that."
    if state.open_requests:
        steps = [
            (
                "Fix or decline every finding: the fixes in one new commit, the declines in the PR description (code_review__runbook, step 5). "
                "Push (an empty commit if you declined everything), then run this command again."
            )
        ]
        for name in state.open_requests:
            decider = state.find_tie_breaker(name)
            if decider and decider not in state.on_head and decider not in failed:
                steps.append(
                    f"But if only findings of {name} that you declined before are left, push nothing and run this command again: {decider} then decides."
                )
            elif state.repeats(name):
                steps.append(f"But if only findings of {name} that you declined before are left, push nothing and ask nn-leader to decide.")
        return " ".join([*steps, CLAUDE_FAILED_STEP] if "claude" in failed else steps)
    if "claude" in failed:
        return CLAUDE_FAILED_STEP
    if stuck := [n for n in state.undecided if n in failed]:
        return f"{' and '.join(stuck)} requested changes before and can't review now, and nobody else may decide. Ask nn-leader to decide."
    if "claude" not in state.on_head or not all(n in failed for n in state.seconds):
        return "Do what the reasons say, then run this command again."
    if len(state.seconds) < len(SECOND_FAMILY_TOOLS):
        return "Neither codex nor agy could review, and one of them wrote the PR. Ask nn-leader what to do."
    return (
        "Neither codex nor agy could review. If the PR changes a protected file, ask nn-leader. "
        'Otherwise note "no other family could review" on the PR, and merge with the merge skill once CI is green.'
    )


def run_needed_reviews(result: NeededReviewsResult, gh: GhRunner, run: Runner = subprocess.run) -> None:
    """Fill in result as it goes, so that a failure after the reviews still shows what they posted."""
    repo, number = result.repo, result.number
    pr, reviews = read_pull_request(gh, repo, number)
    head = result.head_sha = pr["head"]["sha"]
    base = pr["base"]["ref"]
    if pr.get("state") != "open":
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} is {pr.get('state')}, so nothing was reviewed")
        return
    state = build_review_state(pr, reviews)
    needed = find_missing_reviewers(state)
    if result.dry_run:
        result.output_state, result.planned, result.changed = "planned", needed, bool(needed)
        return

    answers = run_reviews(needed, repo, number, run)
    failed = [n for n in needed if answers[n]["output_state"] == "error"]
    if any(n in state.seconds for n in failed):
        answers |= run_reviews([n for n in state.seconds if n not in answers and n not in state.on_head], repo, number, run)

    for name, answer in answers.items():
        said = answer["output_state"]
        if said == "still_running":
            result.still_running.append(name)
        elif said == "error":
            result.couldnt_review.append({"reviewer": name, "reasons": answer.get("reasons") or []})
            result.reasons.append(f"{name} couldn't review: {'; '.join(answer.get('reasons') or ['no reason given'])}")
        elif said not in VERDICTS:
            result.reasons += [f"{name}: {reason}" for reason in answer.get("reasons") or [said]]
        result.changed = result.changed or bool(answer.get("changed"))
        result.findings += [{"reviewer": name, **finding} for finding in answer.get("findings") or []]

    pr, reviews = read_pull_request(gh, repo, number)
    if pr.get("state") != "open":
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} became {pr.get('state')} during the reviews")
        return
    if (pr["head"]["sha"], pr["base"]["ref"]) != (head, base):
        result.output_state = "incomplete"
        result.reasons.append(f"the PR moved from {head[:7]} on {base} to {pr['head']['sha'][:7]} on {pr['base']['ref']} during the reviews")
        result.next_step = "Run this command again, and push nothing while it runs."
        return
    state = build_review_state(pr, reviews)
    summaries = {name: answer.get("summary") for name, answer in answers.items()}
    result.reviews = [
        {"reviewer": name, "verdict": review.verdict, "summary": summaries.get(name), "review_url": review.url} for name, review in state.on_head.items()
    ]
    approved = [n for n, review in state.on_head.items() if review.verdict == "approve"]
    if any(answer["output_state"] == "too_large" for answer in answers.values()):
        result.output_state = "too_large"
    elif result.still_running:
        result.output_state = "incomplete"
    elif state.open_requests:
        result.output_state = "request_changes"
    elif "claude" in approved and any(n in approved for n in state.seconds) and not state.undecided:
        result.output_state = "approve"
    else:
        result.output_state = "incomplete"
    result.next_step = build_next_step(result, state)


def build_pull_request_needed_reviews_gh() -> GhRunner:
    """A gh that reads as nn-codex, whose token the merge gate holds."""
    return build_second_family_review_gh(read_second_family_review_token(PULL_REQUEST_CODEX_REVIEW_TOOL, PULL_REQUEST_CODEX_REVIEW_TOKEN_FILE))


def run_pull_request_needed_reviews_cli(
    argv: list[str] | None = None, *, build_gh: Callable[[], GhRunner] = build_pull_request_needed_reviews_gh, run: Runner = subprocess.run
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.design_to_main.code_review.pull_request_needed_reviews", description=__doc__.split("\n\n")[0] + EXIT_CODE_HELP
    )
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument("--dry-run", action="store_true", help="name the reviews it would start, and start none")
    args = parser.parse_args(argv)
    result = NeededReviewsResult("error", args.repo, args.number, dry_run=args.dry_run)
    try:
        run_needed_reviews(result, build_gh(), run)
    except (SecondFamilyReviewError, PullRequestReviewError) as exc:
        result.reasons.append(str(exc))
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result.reasons.append(f"unexpected {type(exc).__name__}: {exc}")
    if result.output_state not in ("approve", "planned"):
        print(f"{PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME}: {result.output_state}: {result.next_step or '; '.join(result.reasons)}", file=sys.stderr)
    json.dump(asdict(result), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return EXIT_CODES[result.output_state]


if __name__ == "__main__":
    sys.stderr.write(
        f"{PULL_REQUEST_NEEDED_REVIEWS_TOOL_NAME}: Run it through the launcher instead: sudo -n -u nn-merge-gate {MERGE_GATE_LAUNCHER} needed-reviews NUMBER\n"
    )
    sys.exit(2)
