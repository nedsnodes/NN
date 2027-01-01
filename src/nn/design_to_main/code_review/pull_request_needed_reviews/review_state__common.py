"""What a pull request's posted reviews say about its latest commit, and who must still review it."""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace

from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import (
    PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP,
    hash_description,
    parse_description_line,
    parse_pull_request_mini_agent_review_marker,
)
from nn.design_to_main.code_review.pull_request_second_family_review__common import (
    SECOND_FAMILY_REVIEW_STANDING_STATES,
    SECOND_FAMILY_REVIEW_TOOLS,
    parse_second_family_review_marker,
)

# Each reviewer and the launcher's command that runs it, in the order in which one of the last two stands in for the other.
REVIEW_COMMANDS = {"claude": "claude_review", "codex": "codex_review", "agy": "agy_review"}


@dataclass(frozen=True)
class PostedReview:
    head_sha: str
    base_ref: str
    verdict: str
    url: str | None
    order: int  # its place among all the PR's reviews, oldest first
    standing: bool  # whether the review tools count it: they review a commit again once its review is dismissed
    description: str | None  # the hash of the PR's description that its reviewer read. None in older reviews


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


def find_missing_reviewers(state: ReviewState) -> list[str]:
    """Who must review the head now: those needed who haven't yet or, when all have, whoever decides on a repeated request.
    A Claude that waits for codex isn't one of them."""
    if missing := [n for n in state.needed if n not in state.on_head and not (n == "claude" and state.is_claude_waiting)]:
        return missing
    deciders = {state.find_decider(n) for n in state.open_requests}
    return [n for n in state.seconds if n in deciders]


def has_reviewed(name: str, reviews: list[dict], head: str, base: str) -> bool:
    """Whether name has a standing review of this head against this base."""
    return any(review.standing and (review.head_sha, review.base_ref) == (head, base) for review in read_posted_reviews(reviews)[name])


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_needed_reviews: run it through the launcher instead: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate run_reviews NUMBER\n"
    )
    sys.exit(2)
