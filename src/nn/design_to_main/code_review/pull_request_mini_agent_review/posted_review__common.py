"""What pull_request_mini_agent_review posts on GitHub: the text of a review with its marker, and how to read it back."""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Callable, Container

# The review tool reads PRs and posts its verdict as this GitHub App; pull_request_merge merges no PR without its approval.
PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP = "nn-review1"
PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX = "<!-- pull_request_mini_agent_review sha="
PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PATTERN = re.compile(
    re.escape(PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX) + r"([0-9a-f]{40}) base=(\S+) verdict=(approve|request_changes) -->"
)
PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES = ("blocking", "important", "minor")
OPTIONAL_FINDINGS_NOTE = (
    "Optional: nothing here has to be fixed before the merge. A new commit cancels the approvals and costs a new round of reviews, "
    "so if nothing else needs one, fix only a plain bug that is worth it, and decline the rest in the PR description."
)


def parse_pull_request_mini_agent_review_marker(body: str | None) -> tuple[str, str, str] | None:
    """(sha, base, verdict) from the marker on a review body's last line, or None if that line isn't one.

    Only the last line counts: the tool always writes the marker there, after the mini-agent's text, so a marker
    the PR's text talked the mini-agent into quoting can't stand in for it."""
    lines = (body or "").rstrip().splitlines()
    match = PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PATTERN.fullmatch(lines[-1].strip()) if lines else None
    return (match[1], match[2], match[3]) if match else None


def hash_description(description: str | None) -> str:
    """What a review's description line holds, to tell whether the PR's description has changed since."""
    return hashlib.sha256("\n".join((description or "").split()).encode()).hexdigest()[:16]


def build_description_line(description: str | None) -> str:
    """The line above the marker of every posted review: which description its reviewer read."""
    return f"<!-- reviewed_description {hash_description(description)} -->"


def parse_description_line(body: str | None) -> str | None:
    """The hash on the line above the marker of a review's body, or None if there is none, as in older reviews."""
    lines = (body or "").rstrip().splitlines()
    match = re.fullmatch(r"<!-- reviewed_description ([0-9a-f]{16}) -->", lines[-2].strip()) if len(lines) > 1 else None
    return match[1] if match else None


def build_passed_agent_texts_line(agent_texts: str) -> str:
    """The line of a posted review whose reviewer found nothing in these changes to agent texts that stops the merge."""
    return f"<!-- agent_texts_passed {hashlib.sha256(agent_texts.encode()).hexdigest()[:16]} -->"


def have_agent_texts_passed(reviews: list[dict], agent_texts: str) -> bool:
    """Whether an earlier review by this tool, dismissed or not, passed exactly these changes to agent texts."""
    line, account = build_passed_agent_texts_line(agent_texts), (f"{PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}[bot]", "Bot")
    own = [review for review in reviews if ((user := review.get("user") or {}).get("login"), user.get("type")) == account]
    return any(line in (review.get("body") or "").splitlines() for review in own)


def find_standing_verdict(
    reviews: list[dict],
    head_sha: str,
    base_ref: str,
    description: str | None,
    *,
    account: tuple[str, str],
    states: Container[str | None],
    parse_marker: Callable[[str | None], tuple[str, str, str] | None],
) -> str | None:
    """The verdict of the latest standing review of head_sha against base_ref, or None if there is none, or if the description
    has changed since that review.

    account: the GitHub login that the tool posts as, and its type: Bot or User. Nobody else's review counts.
    states: the GitHub review states that count.
    parse_marker: gives (sha, base, verdict) from a review's body, or None if the tool didn't write it."""
    verdict = None
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        user = review.get("user") or {}
        if (user.get("login"), user.get("type")) != account or review.get("state") not in states:
            continue
        marker = parse_marker(review.get("body"))
        if marker and marker[:2] == (head_sha, base_ref):
            verdict = marker[2] if parse_description_line(review.get("body")) == hash_description(description) else None
    return verdict


def find_pull_request_mini_agent_review_verdict(reviews: list[dict], head_sha: str, base_ref: str, description: str | None) -> str | None:
    """The verdict of this tool's latest standing review of head_sha against base_ref, or None if there is none, or if the
    description has changed since that review.

    Only nn-review1[bot]'s approvals and change requests count: a marker in anyone else's review, in a comment, or in a
    dismissed review would otherwise stop the tool from posting the approval pull_request_merge needs."""
    return find_standing_verdict(
        reviews,
        head_sha,
        base_ref,
        description,
        account=(f"{PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}[bot]", "Bot"),
        states=("APPROVED", "CHANGES_REQUESTED"),
        parse_marker=parse_pull_request_mini_agent_review_marker,
    )


def build_code_fence(text: str) -> str:
    """A backtick fence longer than any backtick run in text, so the text can't close it and escape its data block."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def remove_email_addresses(text: str) -> str:
    """text without email addresses: a reviewer's context can hold the signed-in account's address, and reviews are public."""
    return EMAIL_PATTERN.sub("(email removed)", text)


def build_severity_heading(severity: str, output_state: str) -> list[str]:
    """The lines above a posted review's findings of one severity. An approval says that they are optional: beside "Fix: ...",
    a reader took them for required, and a needless commit cancels the approvals and costs a new round of reviews."""
    lines = [f"### {severity.capitalize()}", ""]
    if output_state == "approve":
        lines += [OPTIONAL_FINDINGS_NOTE, ""]
    return lines


def build_pull_request_mini_agent_review_body(
    answer: dict,
    head_sha: str,
    base_ref: str,
    description: str | None,
    *,
    model: str,
    scrub: list[str],
    passed_agent_texts: str = "",
    request: str | None = None,
) -> str:
    """The GitHub review body, from the answer's checked fields only, with each scrub path (the temp folders) and every
    email address removed. request: the description's line that quotes the request, if the PR asks for the short way. The merge program looks for exactly this line."""
    scrub = sorted(set(scrub), key=len, reverse=True)  # longest first, so /private/var/x is removed before /var/x

    def clean(text: str) -> str:
        for path in scrub:
            text = text.replace(path + "/", "").replace(path, ".")
        return " ".join(remove_email_addresses(text).split())

    verdict = "Approve" if answer["output_state"] == "approve" else "Request changes"
    lines = [f"**Mini-agent first review: {verdict}.** {clean(answer['summary'])}", ""]
    for severity in PULL_REQUEST_MINI_AGENT_REVIEW_SEVERITIES:
        group = [f for f in answer["findings"] if f["severity"] == severity]
        if not group:
            continue
        lines += build_severity_heading(severity, answer["output_state"])
        for n, finding in enumerate(group, 1):
            where = f"{finding['file']}:{finding['line']}" if finding.get("line") else finding["file"]
            lines.append(f"{n}. `{clean(where)}`: {clean(finding['summary'])}")
        lines.append("")
    lines.append(
        f"_Read-only review by the code_review mini-agent ({model}) on {head_sha[:7]}; it read the code but ran nothing. "
        f"Posted as {PULL_REQUEST_MINI_AGENT_REVIEW_GITHUB_APP}, whose approval of the head commit every merge needs, besides nn-codex's or nn-agy's, except on the short way._"
    )
    if request:
        lines += ["", "This review judged the change by this line of the description:", "", request, ""]
    if passed_agent_texts:
        lines.append(build_passed_agent_texts_line(passed_agent_texts))
    lines.append(build_description_line(description))
    lines.append(f"{PULL_REQUEST_MINI_AGENT_REVIEW_MARKER_PREFIX}{head_sha} base={base_ref} verdict={answer['output_state']} -->")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.stderr.write(
        "pull_request_mini_agent_review: run the package instead: uv run --project ~/NN python -P -m nn.design_to_main.code_review.pull_request_mini_agent_review --help\n"
    )
    sys.exit(2)
