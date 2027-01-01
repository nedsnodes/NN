"""The answer of run_reviews: its fields, and next_step, which tells the author what to do now."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field

from nn.common.project_settings__common import ReviewSettings
from nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review import CLAUDE_USAGE_LIMIT_PATTERN
from nn.design_to_main.code_review.pull_request_needed_reviews.review_state__common import REVIEW_COMMANDS, PostedReview, ReviewState

MERGE_GATE_LAUNCHER = "/usr/local/bin/nn-merge-gate"
VERDICTS = ("approve", "request_changes")
NN_REPO = "nedsnodes/NN"
REWORK_ROUND = 4  # of 576 PRs merged from 2026-12-26 to 12-28, 70 got this far
DECISION_ROUND = 6  # 27 of them got this far
DECISION_HOLDS_ROUNDS = 3
DECISIONS = ("take out", "split", "rewrite", "simpler promise", "count", "go on")
DECISION_LINE = re.compile(
    rf"^[^\w\n]*Round (\d+) decision by [\w-]+[^\w\n]+(?:{'|'.join(DECISIONS)})[^\w\n]+\w", re.IGNORECASE | re.MULTILINE
)  # all on one line, with a reason
CLAUDE_FAILED_STEP = (
    "For Claude's review, do what the reasons say. No PR merges without it, so if they name nobody to tell, message code_review_system_manager."
)
CLAUDE_LIMIT_STEP = (
    "Only Claude's own review has to wait for its usage limit. Claude says: {limit}\n"
    "Run this command again for that review when the limit resets, or once an hour if Claude names no time. "
    "nn-leader gets a message about the limit by itself, so tell nobody about it."
)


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


def is_decision_missing(description: str | None, review_round: int) -> bool:
    """Whether this round needs a decision by the author's manager that the PR's description doesn't have."""
    if review_round < DECISION_ROUND:
        return False
    due = review_round - (review_round - DECISION_ROUND) % DECISION_HOLDS_ROUNDS
    return not any(due <= int(decided) <= review_round for decided in DECISION_LINE.findall(description or ""))


def build_merge_words(repo: str) -> str:
    """What the author does once nothing holds up the merge. The merge skill is for NN only. Another project may need no checks on GitHub, and the author may not be the one who merges there."""
    if repo == NN_REPO:
        return "once CI is green, merge as the merge skill says"
    return "hand the PR over to whoever may merge it in this project, as external_projects__AA (in ~/NN-pages) says"


def build_review_command(reviewer: str, repo: str, number: int) -> list[str]:
    return [MERGE_GATE_LAUNCHER, REVIEW_COMMANDS[reviewer], str(number), "--repo", repo]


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


def list_steps_without_push(state: ReviewState, failed: list[str], claude_command: str, manager: str, merge_words: str) -> list[str]:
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
                f"Once Claude has approved it too: {merge_words}."
            )
        elif state.repeats(name):
            then = "Then run this command again only if this commit still lacks an approval that it needs."
            if name == "codex" and state.is_claude_waiting and "agy" in state.on_head and state.on_head["agy"].verdict == "approve":
                then = f"Then only Claude's approval is missing. This command would ask codex first, so start Claude's review alone: {claude_command}"
            steps.append(
                f"{only_declined} and ask {manager} to decide (if you are {manager} yourself, ask the manager that you work for or, if you work for none, a manager who didn't work on this PR). If it agrees with you, put its decision in the description. {then}"
            )
    return steps


def build_open_request_step(
    state: ReviewState, number: int, failed: list[str], description: str | None, claude_command: str, settings: ReviewSettings, merge_words: str
) -> str:
    without_push = [f"{step[0].upper()}{step[1:]}" for step in list_steps_without_push(state, failed, claude_command, settings.manager, merge_words)]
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
            f"{note}{build_late_request_step(unread) if unread else ''}Decline any minor finding in the PR description, then {build_merge_words(result.repo)}. "
            "Every new commit costs a whole new round of reviews, so fix a minor finding only if it is a plain bug that is worth one: then push, and run this command again."
        )
    if result.output_state == "too_large":
        return "Split the PR."
    if result.still_running:
        return f"Wait until the review by {' and '.join(result.still_running)} that is already running has ended, then run this command again. Push nothing before that."
    if state.open_requests:
        claude_command = f"sudo -n -u nn-merge-gate {' '.join(build_review_command('claude', result.repo, result.number))}"
        step = build_open_request_step(state, result.number, failed, description, claude_command, settings, build_merge_words(result.repo))
        return f"{note}{step}\n{claude_step}" if "claude" in failed else f"{note}{step}"
    if "claude" in failed:
        return claude_step
    if "claude" in state.on_head and "codex_or_agy" in settings.reviewers and all(n in failed for n in state.seconds):
        return f"No PR merges without codex's or agy's approval, and neither could review. Leave the pull request open, and tell {settings.manager}."
    if stuck := [n for n in state.undecided if n in failed]:
        return f"{' and '.join(stuck)} requested changes before and can't review now, and nobody else may decide. Ask {settings.manager} to decide (if you are {settings.manager} yourself, ask the manager that you work for or, if you work for none, a manager who didn't work on this PR)."
    return "Do what the reasons say, then run this command again."


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_needed_reviews: run it through the launcher instead: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate run_reviews NUMBER\n"
    )
    sys.exit(2)
