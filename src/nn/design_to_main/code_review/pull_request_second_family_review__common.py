"""What the programs that make, read or count the second family's reviews share: review a PR's head with one non-Claude reviewer and post its verdict.

pull_request_second_family_review calls review_pull_request_with_second_family with one of SECOND_FAMILY_REVIEW_TOOLS and
a gh that acts as its login. It:
  1. Stops if the PR isn't open, or if the login already has a standing review of this head against this base branch, with
     the description as it is now (so a rerun after a failed post doesn't post twice, and a PR with another base or description is reviewed again).
  2. Refuses the repo if installation_settings.json doesn't let the reviewer's company read it.
  3. Runs that one reviewer of pull_request_review on the head commit, with the same brief and rules as nn-review1.
  4. Checks the answer's shape. A blocking or important finding makes the verdict request_changes.
  5. Reads the PR again, and posts nothing if it closed or its head or base changed. But it does post a request for
     changes if the PR only got a new commit or was merged, since its author can still act on the findings. It posts APPROVE,
     or COMMENT when the verdict is request_changes, pinned to the reviewed head, with a marker line naming that
     head, the base, the verdict and the model. A merge never gates on these reviewers' verdicts, so they never post
     a change request: an approval counts as the other family's, and findings still appear on the PR.

pull_request_merge reads the marker.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from nn.common.command_frame__common import print_tool_output
from nn.common.installation_settings__common import INSTALLATION_SETTINGS_PATH, read_allowed_companies
from nn.design_to_main.code_review.agy_medium_trial__common import choose_agy_model
from nn.design_to_main.code_review.codex_sparing__common import ShortRepeat, build_short_repeat_line, find_short_repeat, is_codex_spared
from nn.design_to_main.code_review.pull_request_mini_agent_review.posted_review__common import (
    PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES,
    build_code_fence,
    build_description_line,
    build_severity_heading,
    find_standing_verdict,
    remove_email_addresses,
)
from nn.design_to_main.code_review.pull_request_mini_agent_review.review_answer_check__common import validate_pull_request_mini_agent_review_answer
from nn.design_to_main.code_review.pull_request_review.pull_request_review import (
    REVIEWERS,
    PullRequestReviewError,
    PullRequestReviewResult,
    Reviewer,
    read_review_settings,
    review_pull_request,
)

SECOND_FAMILY_REVIEW_TIMEOUT_S = 1800
GH_TIMEOUT_S = 120
# request_changes posts as COMMENT, never REQUEST_CHANGES, so pull_request_merge never gates on this verdict.
SECOND_FAMILY_REVIEW_EVENTS = {"approve": "APPROVE", "request_changes": "COMMENT"}
# The review states that stop a rerun; CHANGES_REQUESTED covers reviews posted before codex switched to COMMENT.
SECOND_FAMILY_REVIEW_STANDING_STATES = ("APPROVED", "COMMENTED", "CHANGES_REQUESTED")
EXIT_CODES = {"approve": 0, "planned": 0, "request_changes": 1, "already_reviewed": 1, "not_open": 1, "too_large": 1, "head_moved": 1, "error": 2}

GhRunner = Callable[[list[str]], bytes]
Review = Callable[..., PullRequestReviewResult]


class SecondFamilyReviewError(RuntimeError):
    """A step failed; the message says what to do."""


@dataclass(frozen=True)
class SecondFamilyReviewTool:
    name: str  # starts its marker line, so it stays although no program has this name any more: pull_request_merge finds standing reviews by it
    github_login: str  # the GitHub user it posts as
    agent: str  # the reviewer's name in the posted text: codex or agy
    company: str  # its name in installation_settings.json: the one that gets what the reviewer reads
    reviewer: Reviewer


SECOND_FAMILY_REVIEW_TOOLS = {
    "codex": SecondFamilyReviewTool("pull_request_codex_review", "nn-codex", "codex", "openai", next(r for r in REVIEWERS if r.family == "gpt")),
    "agy": SecondFamilyReviewTool("pull_request_agy_review", "nn-agy", "agy", "google", next(r for r in REVIEWERS if r.family == "gemini")),
}


@dataclass(frozen=True)
class SecondFamilyReviewMarker:
    head_sha: str
    base_ref: str
    verdict: str
    model: str | None  # None on reviews posted before the marker named the model


@dataclass
class SecondFamilyReviewResult:
    output_state: str
    repo: str
    number: int
    head_sha: str | None = None
    base_ref: str | None = None
    changed: bool | None = False  # None: the post failed after GitHub may have saved it
    summary: str | None = None
    findings: list[dict] = field(default_factory=list)
    review_url: str | None = None
    body: str | None = None  # --dry-run only: what would be posted
    reasons: list[str] = field(default_factory=list)
    dry_run: bool = False

    def to_json(self) -> dict:
        return asdict(self)


def read_second_family_review_token(tool: SecondFamilyReviewTool, path: Path) -> str:
    """The GitHub token of the user the tool posts as, from the merge gate's file."""
    try:
        token = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise SecondFamilyReviewError(
            f"can't read the {tool.github_login} token {path} ({type(exc).__name__}); only the merge gate holds it, so run this through the launcher"
        ) from None
    if not token or any(c.isspace() for c in token):
        raise SecondFamilyReviewError(f"{path} doesn't hold one token; tell nn-leader")
    return token


def build_second_family_review_gh(token: str, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> GhRunner:
    """A gh runner that authenticates with this token and nothing else: the token goes in a minimal environment."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(Path.home()), "GH_TOKEN": token, "GH_PROMPT_DISABLED": "1", "LANG": "C.UTF-8"}

    def gh(args: list[str]) -> bytes:
        try:
            done = run(["gh", *args], check=False, capture_output=True, timeout=GH_TIMEOUT_S, env=env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PullRequestReviewError(f"gh {' '.join(args[:2])} failed: {exc}") from exc
        if done.returncode != 0:
            lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
            raise PullRequestReviewError(f"gh {' '.join(args[:2])} failed: {lines[-1] if lines else 'no output'}")
        return done.stdout

    return gh


def build_second_family_review_marker(tool: SecondFamilyReviewTool, marker: SecondFamilyReviewMarker) -> str:
    return f"<!-- {tool.name} sha={marker.head_sha} base={marker.base_ref} verdict={marker.verdict} model={marker.model} -->"


def parse_second_family_review_marker(tool_name: str, body: str | None) -> SecondFamilyReviewMarker | None:
    """The marker on a review body's last line, or None. Only the last line counts, since the tool writes it there after
    the reviewer's text."""
    lines = (body or "").rstrip().splitlines()
    pattern = rf"<!-- {re.escape(tool_name)} sha=([0-9a-f]{{40}}) base=(\S+) verdict=(approve|request_changes)(?: model=(\S+))? -->"
    match = re.fullmatch(pattern, lines[-1].strip()) if lines else None
    return SecondFamilyReviewMarker(match[1], match[2], match[3], match[4]) if match else None


def find_second_family_review_verdict(tool: SecondFamilyReviewTool, reviews: list[dict], head_sha: str, base_ref: str, description: str | None) -> str | None:
    """The verdict of the tool's latest standing review of head_sha against base_ref, or None if there is none, or if the
    description has changed since that review. Only the user it posts as counts, so a marker quoted anywhere else can't stop the tool from posting."""

    def parse_marker(body: str | None) -> tuple[str, str, str] | None:
        marker = parse_second_family_review_marker(tool.name, body)
        return (marker.head_sha, marker.base_ref, marker.verdict) if marker else None

    return find_standing_verdict(
        reviews,
        head_sha,
        base_ref,
        description,
        account=(tool.github_login, "User"),
        states=SECOND_FAMILY_REVIEW_STANDING_STATES,
        parse_marker=parse_marker,
    )


def find_codex_short_repeat(reviews: list[dict], gh: GhRunner, repo: str, head_sha: str, base_ref: str) -> ShortRepeat | None:
    """The short repeat review that is enough for this head, by codex's reviews so far, dismissed ones included. It gets agy's latest review
    too if that requests changes, because codex's approval settles such a request."""
    earlier: dict[str, list[tuple[SecondFamilyReviewMarker, str]]] = {"codex": [], "agy": []}
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        for name, found in earlier.items():
            tool = SECOND_FAMILY_REVIEW_TOOLS[name]
            marker = parse_second_family_review_marker(tool.name, review.get("body"))
            if marker and marker.base_ref == base_ref and (review.get("user") or {}).get("login") == tool.github_login:
                found.append((marker, review["body"]))
    agy_request = next((body for marker, body in earlier["agy"][-1:] if marker.verdict == "request_changes"), None)
    return find_short_repeat(gh, repo, head_sha, [(marker.head_sha, body) for marker, body in earlier["codex"]], agy_request)


def build_second_family_review_body(
    tool: SecondFamilyReviewTool,
    answer: dict,
    head_sha: str,
    base_ref: str,
    description: str | None,
    *,
    models: str,
    short_repeat_since: str | None = None,
) -> str:
    """The GitHub review body, from the answer's checked fields only, with every email address removed. The reviewer's
    text is quoted in fenced blocks and file names in code spans, so it can't forge the marker line or format the page."""

    def quote(text: str) -> str:
        text = " ".join(remove_email_addresses(text).split())
        fence = build_code_fence(text)
        return f"{fence}text\n{text}\n{fence}"

    verdict = "Approve" if answer["output_state"] == "approve" else "Request changes"
    lines = [f"**{tool.agent.capitalize()} review: {verdict}.**", "", quote(answer["summary"]), ""]
    for severity in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES:
        group = [f for f in answer["findings"] if f["severity"] == severity]
        if not group:
            continue
        lines += build_severity_heading(severity, answer["output_state"])
        for n, finding in enumerate(group, 1):
            where = f"{finding['file']}:{finding['line']}" if finding.get("line") else finding["file"]
            lines += [f"{n}. `{' '.join(remove_email_addresses(where).replace('`', '').split())}`", "", quote(finding["summary"]), ""]
    lines.append(
        f"_Read-only review by {tool.agent} ({models}) on {head_sha[:7]}, posted by {tool.name} through the merge gate. "
        f"pull_request_merge counts an {tool.github_login} approval of the head as the other model family's._"
    )
    if short_repeat_since:
        lines.append(
            f"_A short repeat review: it checked only the changes since {short_repeat_since[:7]}, {tool.agent}'s earlier findings, and those of agy's latest review if that requested changes._"
        )
        lines.append(build_short_repeat_line(short_repeat_since))
    lines.append(build_description_line(description))
    lines.append(build_second_family_review_marker(tool, SecondFamilyReviewMarker(head_sha, base_ref, answer["output_state"], tool.reviewer.model)))
    return "\n".join(lines)


def review_pull_request_with_second_family(
    tool: SecondFamilyReviewTool,
    repo: str,
    number: int,
    gh: GhRunner,
    *,
    dry_run: bool = False,
    review: Review = review_pull_request,
    timeout_s: float = SECOND_FAMILY_REVIEW_TIMEOUT_S,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    installation_settings: Path = INSTALLATION_SETTINGS_PATH,
) -> SecondFamilyReviewResult:
    result = SecondFamilyReviewResult("error", repo, number, dry_run=dry_run)
    if tool.company not in read_allowed_companies(repo, installation_settings):
        raise SecondFamilyReviewError(
            f"{tool.agent} may not read {repo}: {installation_settings} doesn't name {tool.company} for it, so nothing was sent. Only the user decides which companies may read a repo: don't change that file, tell nn-leader"
        )
    pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"]))
    head = result.head_sha = pr["head"]["sha"]
    base = result.base_ref = pr["base"]["ref"]
    if pr.get("state") != "open":
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} is {pr.get('state')}, so it wasn't reviewed")
        return result
    has_trials = read_review_settings(gh, repo, pr).trials
    if tool.agent == "agy" and has_trials:
        tool = replace(tool, reviewer=replace(tool.reviewer, model=choose_agy_model(number, now())))
    reviews = [item for page in json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews?per_page=100"])) for item in page]
    standing = find_second_family_review_verdict(tool, reviews, head, base, pr.get("body"))
    if standing:
        result.output_state = "already_reviewed"
        result.reasons.append(
            f"{tool.github_login} already reviewed {head[:7]} against {base} ({standing}) with the same description; change the description or push a new commit for a new review"
        )
        return result

    short_repeat = find_codex_short_repeat(reviews, gh, repo, head, base) if tool.agent == "codex" and has_trials and is_codex_spared(now()) else None
    more = {"short_repeat": short_repeat} if short_repeat else {}
    observed = review(repo, number, reviewers=(tool.reviewer,), timeout_s=timeout_s, gh=gh, **more)
    if observed.output_state == "too_large":
        result.output_state = "too_large"
        result.reasons += observed.reasons
        return result
    if observed.head_sha != head:
        result.output_state = "head_moved"
        result.reasons.append(f"the head moved from {head[:7]} while the review started; nothing was posted, so run this again")
        return result
    outcome = observed.reviewers[0] if observed.reviewers else None
    if outcome is None or outcome.output_state not in ("approve", "request_changes"):
        problems = (outcome.problems if outcome else []) or observed.reasons
        state = outcome.output_state if outcome else "no answer"
        raise SecondFamilyReviewError(f"{tool.agent} gave no usable answer ({state}: {'; '.join(problems)[:500]}), so nothing was posted; run this again once")
    answer = {"output_state": outcome.output_state, "summary": outcome.summary, "findings": outcome.findings}
    problems = validate_pull_request_mini_agent_review_answer(answer)
    if problems:
        raise SecondFamilyReviewError(f"{tool.agent}'s answer can't be used, so nothing was posted: {'; '.join(problems)[:500]}")
    result.summary, result.findings = answer["summary"], answer["findings"]
    ran = [outcome.find_model] if outcome.candidates is None else [outcome.find_model, outcome.model]  # no suspicion, no second pass
    body = build_second_family_review_body(
        tool, answer, head, base, pr.get("body"), models=", then ".join(dict.fromkeys(ran)), short_repeat_since=outcome.short_repeat_since
    )

    pr_now = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"]))
    # A request for changes is still worth its author's time after a new commit or the merge. An approval isn't.
    is_late_request = answer["output_state"] == "request_changes" and pr_now["base"]["ref"] == base and (pr_now.get("state") == "open" or pr_now.get("merged"))
    if pr_now.get("state") != "open" and not is_late_request:
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} became {pr_now.get('state')} during the review, so nothing was posted")
        return result
    if (pr_now["head"]["sha"], pr_now["base"]["ref"]) != (head, base) and not is_late_request:
        result.output_state = "head_moved"
        result.reasons.append(
            f"the PR moved from {head[:7]} on {base} to {pr_now['head']['sha'][:7]} on {pr_now['base']['ref']} during the review; nothing was posted, so run this again"
        )
        return result
    if dry_run:
        result.output_state, result.body, result.changed = "planned", body, True
        return result
    event = SECOND_FAMILY_REVIEW_EVENTS[answer["output_state"]]
    result.changed = None  # from here a failure may come after GitHub saved the review
    try:
        posted = json.loads(
            gh(["api", "-X", "POST", f"repos/{repo}/pulls/{number}/reviews", "-f", f"commit_id={head}", "-f", f"event={event}", "-f", f"body={body}"])
        )
    except (PullRequestReviewError, json.JSONDecodeError) as exc:
        raise SecondFamilyReviewError(
            f"posting the review failed ({exc}), but GitHub may have saved it. Run this again: if the review of {head[:7]} is there, it stops, unless the PR's description has changed since"
        ) from exc
    result.changed = True
    result.output_state = answer["output_state"]
    result.review_url = posted.get("html_url")
    return result


def run_second_family_review_cli(
    tool: SecondFamilyReviewTool,
    args: argparse.Namespace,
    build_gh: Callable[[], GhRunner],
    review: Review = review_pull_request,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    installation_settings: Path = INSTALLATION_SETTINGS_PATH,
) -> int:
    """Review args.number in args.repo and print the result as JSON. build_gh returns a gh that acts as the tool's login, or raises."""
    result = SecondFamilyReviewResult("error", args.repo, args.number, dry_run=args.dry_run)
    try:
        if args.number <= 0:
            raise SecondFamilyReviewError(f"PR number {args.number} is not a positive number")
        result = review_pull_request_with_second_family(
            tool, args.repo, args.number, build_gh(), dry_run=args.dry_run, review=review, now=now, installation_settings=installation_settings
        )
    except SecondFamilyReviewError as exc:
        result.reasons.append(str(exc))
        result.changed = None if "may have saved it" in str(exc) else False
    except (PullRequestReviewError, json.JSONDecodeError, KeyError, OSError) as exc:
        result.reasons.append(f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result.reasons.append(f"unexpected {type(exc).__name__}: {exc}")
    return print_tool_output(tool.name, result.to_json(), EXIT_CODES)
