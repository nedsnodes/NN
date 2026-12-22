"""Review a pull request with codex, the gpt model family, and post its verdict on GitHub as nn-codex.

Usage (only through the merge gate's launcher, which alone can read the nn-codex token):
    sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER [--repo OWNER/REPO] [--dry-run]

pull_request_merge counts an nn-codex approval of a PR's head as the other model family's approval that merge
gate files need, so this tool is a gate file itself. It:
  1. Reads the nn-codex token (a fine-grained token of the GitHub user nn-codex) from --token-file, and does
     every GitHub call with it alone.
  2. Stops if the PR isn't open, or if nn-codex already has a standing review of this head against this base
     branch (so a rerun after a failed post posts at most once, and a retargeted PR is reviewed again).
  3. Runs pull_request_review's codex reviewer on the head commit: codex exec in bwrap, with the home folder
     hidden, a private CODEX_HOME holding only a copy of auth.json, and GitHub's tarball of the head as its only
     tree. codex reviews in two passes: the first reports every problem it suspects, without the context pack or the
     brief's reporting rules, and the second checks those findings with the same brief and pack as nn-review1.
  4. Checks the answer's shape. A blocking or important finding makes the verdict request_changes.
  5. Reads the PR again, and posts nothing if it closed or its head or base changed. Otherwise it posts APPROVE,
     or COMMENT when the verdict is request_changes, pinned to the reviewed head, with a marker line naming that
     head, the base and the verdict. A merge never gates on codex's verdict, so codex never posts a change request:
     its approval counts as the other family's, and its findings still appear on the PR.

--dry-run does steps 1 to 5 except the post, and prints the review body it would post.

Output is one JSON object on stdout. output_state approve (exit 0), planned (exit 0, --dry-run),
request_changes, already_reviewed, not_open, too_large or head_moved (exit 1; also a changed base), or error (exit 2).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from nn.pull_requests.pull_request_mini_agent_review.pull_request_mini_agent_review import (
    PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES,
    build_code_fence,
    validate_pull_request_mini_agent_review_answer,
)
from nn.pull_requests.pull_request_review.pull_request_review import (
    GH_TIMEOUT_S,
    REVIEWERS,
    PullRequestReviewError,
    PullRequestReviewResult,
    review_pull_request,
)

PULL_REQUEST_CODEX_REVIEW_TOOL_NAME = "pull_request_codex_review"
PULL_REQUEST_CODEX_REVIEW_GITHUB_LOGIN = "nn-codex"
PULL_REQUEST_CODEX_REVIEW_TOKEN_FILE = Path.home() / ".config" / "nn-codex" / "github-token"
PULL_REQUEST_CODEX_REVIEW_REVIEWER = next(r for r in REVIEWERS if r.family == "gpt")
PULL_REQUEST_CODEX_REVIEW_TIMEOUT_S = 1800
# The NN checkout this file is in (src/nn/pull_requests/pull_request_codex_review/ is four folders below it): the
# launcher runs it from a fresh worktree at main, so the reviewer's context pack is main's.
PULL_REQUEST_CODEX_REVIEW_NN_DIR = Path(__file__).resolve().parents[4]
PULL_REQUEST_CODEX_REVIEW_MARKER_PREFIX = "<!-- pull_request_codex_review sha="
PULL_REQUEST_CODEX_REVIEW_MARKER_PATTERN = re.compile(
    re.escape(PULL_REQUEST_CODEX_REVIEW_MARKER_PREFIX) + r"([0-9a-f]{40}) base=(\S+) verdict=(approve|request_changes) -->"
)
# codex's request_changes posts as COMMENT, never REQUEST_CHANGES, so pull_request_merge never gates on codex's verdict.
PULL_REQUEST_CODEX_REVIEW_EVENTS = {"approve": "APPROVE", "request_changes": "COMMENT"}
# The review states that stop a rerun; CHANGES_REQUESTED covers reviews posted before codex switched to COMMENT.
PULL_REQUEST_CODEX_REVIEW_STANDING_STATES = ("APPROVED", "COMMENTED", "CHANGES_REQUESTED")
EXIT_CODES = {"approve": 0, "planned": 0, "request_changes": 1, "already_reviewed": 1, "not_open": 1, "too_large": 1, "head_moved": 1, "error": 2}

GhRunner = Callable[[list[str]], bytes]
Review = Callable[..., PullRequestReviewResult]


class PullRequestCodexReviewError(RuntimeError):
    """A step failed; the message says what to do."""


@dataclass
class PullRequestCodexReviewResult:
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

    def to_json(self) -> dict:
        return asdict(self)


def read_pull_request_codex_review_token(path: Path) -> str:
    try:
        token = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise PullRequestCodexReviewError(
            f"can't read the nn-codex token {path} ({type(exc).__name__}); only the merge gate holds it, so run this through the launcher"
        ) from None
    if not token or any(c.isspace() for c in token):
        raise PullRequestCodexReviewError(f"{path} doesn't hold one token; tell nn-leader")
    return token


def build_pull_request_codex_review_gh(token: str, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> GhRunner:
    """A gh runner that authenticates as nn-codex and nothing else: the token goes in a minimal environment."""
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


def parse_pull_request_codex_review_marker(body: str | None) -> tuple[str, str, str] | None:
    """(sha, base, verdict) from the marker on a review body's last line, or None. Only the last line counts, since the
    tool writes it there after codex's text."""
    lines = (body or "").rstrip().splitlines()
    match = PULL_REQUEST_CODEX_REVIEW_MARKER_PATTERN.fullmatch(lines[-1].strip()) if lines else None
    return (match[1], match[2], match[3]) if match else None


def find_pull_request_codex_review_verdict(reviews: list[dict], head_sha: str, base_ref: str) -> str | None:
    """The verdict of nn-codex's latest standing review of head_sha against base_ref, or None. Only the user nn-codex's approvals,
    comments and change requests count, so a marker quoted anywhere else can't stop the tool from posting."""
    verdict = None
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        user = review.get("user") or {}
        if user.get("login") != PULL_REQUEST_CODEX_REVIEW_GITHUB_LOGIN or user.get("type") != "User":
            continue
        if review.get("state") not in PULL_REQUEST_CODEX_REVIEW_STANDING_STATES:
            continue
        marker = parse_pull_request_codex_review_marker(review.get("body"))
        if marker and marker[:2] == (head_sha, base_ref):
            verdict = marker[2]
    return verdict


def build_pull_request_codex_review_body(answer: dict, head_sha: str, base_ref: str, model: str) -> str:
    """The GitHub review body, from the answer's checked fields only. Codex's text is quoted in fenced blocks, so
    it can't forge the marker line or format the page."""

    def quote(text: str) -> str:
        text = " ".join(text.split())
        fence = build_code_fence(text)
        return f"{fence}text\n{text}\n{fence}"

    verdict = "Approve" if answer["output_state"] == "approve" else "Request changes"
    lines = [f"**Codex review: {verdict}.**", "", quote(answer["summary"]), ""]
    for severity in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES:
        group = [f for f in answer["findings"] if f["severity"] == severity]
        if not group:
            continue
        lines += [f"### {severity.capitalize()}", ""]
        for n, finding in enumerate(group, 1):
            where = f"{finding['file']}:{finding['line']}" if finding.get("line") else finding["file"]
            lines += [f"{n}. {' '.join(where.replace('`', '').split())}", "", quote(finding["summary"]), ""]
    lines.append(
        f"_Read-only review by codex ({model}) on {head_sha[:7]}, posted by {PULL_REQUEST_CODEX_REVIEW_TOOL_NAME} through the merge gate. "
        f"pull_request_merge counts an {PULL_REQUEST_CODEX_REVIEW_GITHUB_LOGIN} approval of the head as the other model family's._"
    )
    lines.append(f"{PULL_REQUEST_CODEX_REVIEW_MARKER_PREFIX}{head_sha} base={base_ref} verdict={answer['output_state']} -->")
    return "\n".join(lines)


def review_pull_request_with_codex(
    repo: str,
    number: int,
    gh: GhRunner,
    *,
    dry_run: bool = False,
    review: Review = review_pull_request,
    nn_dir: Path = PULL_REQUEST_CODEX_REVIEW_NN_DIR,
    timeout_s: float = PULL_REQUEST_CODEX_REVIEW_TIMEOUT_S,
) -> PullRequestCodexReviewResult:
    result = PullRequestCodexReviewResult("error", repo, number)
    pr = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"]))
    head = result.head_sha = pr["head"]["sha"]
    base = result.base_ref = pr["base"]["ref"]
    if pr.get("state") != "open":
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} is {pr.get('state')}, so it wasn't reviewed")
        return result
    reviews = [item for page in json.loads(gh(["api", "--paginate", "--slurp", f"repos/{repo}/pulls/{number}/reviews?per_page=100"])) for item in page]
    standing = find_pull_request_codex_review_verdict(reviews, head, base)
    if standing:
        result.output_state = "already_reviewed"
        result.reasons.append(
            f"{PULL_REQUEST_CODEX_REVIEW_GITHUB_LOGIN} already reviewed {head[:7]} against {base} ({standing}); push a new commit for a new review"
        )
        return result

    observed = review(repo, number, reviewers=(PULL_REQUEST_CODEX_REVIEW_REVIEWER,), nn_dir=nn_dir, timeout_s=timeout_s, gh=gh)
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
        raise PullRequestCodexReviewError(f"codex gave no usable answer ({state}: {'; '.join(problems)[:500]}), so nothing was posted; run this again once")
    answer = {"output_state": outcome.output_state, "summary": outcome.summary, "findings": outcome.findings}
    problems = validate_pull_request_mini_agent_review_answer(answer)
    if problems:
        raise PullRequestCodexReviewError(f"codex's answer can't be used, so nothing was posted: {'; '.join(problems)[:500]}")
    if any(f["severity"] in ("blocking", "important") for f in answer["findings"]):
        answer["output_state"] = "request_changes"
    result.summary, result.findings = answer["summary"], answer["findings"]
    body = build_pull_request_codex_review_body(answer, head, base, PULL_REQUEST_CODEX_REVIEW_REVIEWER.model)

    now = json.loads(gh(["api", f"repos/{repo}/pulls/{number}"]))
    if now.get("state") != "open":
        result.output_state = "not_open"
        result.reasons.append(f"PR {number} became {now.get('state')} during the review, so nothing was posted")
        return result
    if (now["head"]["sha"], now["base"]["ref"]) != (head, base):
        result.output_state = "head_moved"
        result.reasons.append(
            f"the PR moved from {head[:7]} on {base} to {now['head']['sha'][:7]} on {now['base']['ref']} during the review; nothing was posted, so run this again"
        )
        return result
    if dry_run:
        result.output_state, result.body, result.changed = "planned", body, True
        return result
    event = PULL_REQUEST_CODEX_REVIEW_EVENTS[answer["output_state"]]
    result.changed = None  # from here a failure may come after GitHub saved the review
    try:
        posted = json.loads(
            gh(["api", "-X", "POST", f"repos/{repo}/pulls/{number}/reviews", "-f", f"commit_id={head}", "-f", f"event={event}", "-f", f"body={body}"])
        )
    except (PullRequestReviewError, json.JSONDecodeError) as exc:
        raise PullRequestCodexReviewError(
            f"posting the review failed ({exc}), but GitHub may have saved it. Run this again: it stops if the review of {head[:7]} is there"
        ) from exc
    result.changed = True
    result.output_state = answer["output_state"]
    result.review_url = posted.get("html_url")
    return result


def run_pull_request_codex_review_cli(
    argv: list[str] | None = None,
    *,
    review: Review = review_pull_request,
    build_gh: Callable[[str], GhRunner] = build_pull_request_codex_review_gh,
) -> int:
    parser = argparse.ArgumentParser(prog=f"uv run python -m nn.pull_requests.{PULL_REQUEST_CODEX_REVIEW_TOOL_NAME}", description=__doc__.split("\n\n")[0])
    parser.add_argument("number", type=int, help="PR number")
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument(
        "--token-file", type=Path, default=PULL_REQUEST_CODEX_REVIEW_TOKEN_FILE, help="the nn-codex token (default ~/.config/nn-codex/github-token)"
    )
    parser.add_argument("--dry-run", action="store_true", help="review, but print the body instead of posting it")
    args = parser.parse_args(argv)
    result = PullRequestCodexReviewResult("error", args.repo, args.number)
    try:
        if args.number <= 0:
            raise PullRequestCodexReviewError(f"PR number {args.number} is not a positive number")
        gh = build_gh(read_pull_request_codex_review_token(args.token_file))
        result = review_pull_request_with_codex(args.repo, args.number, gh, dry_run=args.dry_run, review=review)
    except PullRequestCodexReviewError as exc:
        result.reasons.append(str(exc))
        result.changed = None if "may have saved it" in str(exc) else False
    except (PullRequestReviewError, json.JSONDecodeError, KeyError, OSError) as exc:
        result.reasons.append(f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result.reasons.append(f"unexpected {type(exc).__name__}: {exc}")
    if result.output_state not in ("approve", "planned"):
        print(f"{PULL_REQUEST_CODEX_REVIEW_TOOL_NAME}: {result.output_state}: {'; '.join(result.reasons) or 'see the findings'}", file=sys.stderr)
    json.dump(result.to_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return EXIT_CODES.get(result.output_state, 2)


if __name__ == "__main__":
    sys.stderr.write(
        f"{PULL_REQUEST_CODEX_REVIEW_TOOL_NAME}: Run it through the launcher instead: sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate codex-review NUMBER\n"
    )
    sys.exit(2)
