"""Search a pull request, an issue or a commit on GitHub, through gh.

Not a tool: run citation_check instead.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any, NamedTuple

from nn.pinfo.docs_system.citation_check.citation_check__common import (
    MAX_SPOTS,
    CitationCheckError,
    Findings,
    Runner,
    describe_spot,
    refuse_empty_quote,
    run_reader,
)
from nn.pinfo.docs_system.citation_check.quote_match import find_quote

GITHUB_URL_RE = re.compile(r"https?://(?:www\.)?github\.com/", re.IGNORECASE)
_REPO = GITHUB_URL_RE.pattern + r"(?P<repo>[\w.-]+/[\w.-]+)"
_COMMIT_URL_RE = re.compile(_REPO + r"/(?:commit|pull/\d+/(?:commits|changes))/(?P<sha>[0-9a-f]{7,40})/?(?:\?[^#]*)?", re.IGNORECASE)
_THREAD_URL_RE = re.compile(_REPO + r"/(?:pull|issues)/(?P<number>\d+)/?(?:\?[^#]*)?", re.IGNORECASE)
_POST_URL_RE = re.compile(
    _REPO + r"/(?:pull|issues)/(?P<number>\d+)(?:/files|/changes)?/?(?:\?[^#]*)?"
    r"#(?:issuecomment-(?P<comment>\d+)|pullrequestreview-(?P<review>\d+)|(?:discussion_)?r(?P<review_comment>\d+))",
    re.IGNORECASE,
)


class _Post(NamedTuple):
    """One text on GitHub. A quote must stand inside one."""

    part: str
    link: str
    author: str | None
    time: str
    text: str


def fetch_pages(path: str, run: Runner) -> list[Any]:
    """Every page of what GitHub answers. One object, such as an issue, is one page."""
    done = run_reader(["gh", "api", "--hostname", "github.com", "--paginate", "--slurp", path], run)
    if done.returncode != 0:  # stdout then has GitHub's error, which is JSON too
        lines = done.stderr.decode(errors="replace").splitlines()
        reason = " ".join([line for line in lines if line.startswith("gh: ")] or lines)[:400]  # gh can add hints
        raise CitationCheckError(
            f"gh couldn't read {path}: {reason or f'exit code {done.returncode}'}. Check the link, and whether your GitHub account can open it"
        )
    try:
        pages = json.loads(done.stdout)
    except ValueError as error:
        raise CitationCheckError(f"gh gave output for {path} that isn't JSON") from error
    if not isinstance(pages, list) or not pages:  # a list without entries still has one page
        raise CitationCheckError(f"gh gave output for {path} that isn't a list of pages")
    return pages


def build_post(part: str, item: dict[str, Any], text_key: str = "body") -> _Post:
    """Its time is when it was posted, also if its text was edited later. Its author is None if the account is gone."""
    time = item.get("submitted_at") if part == "review" else item["created_at"]  # GitHub leaves it out until the review is submitted
    return _Post(part, item["html_url"], (item["user"] or {}).get("login"), time or "", item[text_key] or "")


def read_commit(repo: str, sha: str, run: Runner) -> _Post:
    item = fetch_pages(f"repos/{repo}/commits/{sha}", run)[0]  # a commit of many files has several pages, each with the message
    author = item["commit"]["author"]
    return _Post("commit message", item["html_url"], (item["author"] or {}).get("login") or author["name"], author["date"], item["commit"]["message"])


def read_post(link: re.Match[str], run: Runner) -> _Post:
    """The one comment, review or review comment that the link names."""
    repo, number = link["repo"], link["number"]
    if link["review"]:
        part, path = "review", f"pulls/{number}/reviews/{link['review']}"
    elif link["comment"]:
        part, path = "comment", f"issues/comments/{link['comment']}"
    else:
        part, path = "review comment", f"pulls/comments/{link['review_comment']}"
    [item] = fetch_pages(f"repos/{repo}/{path}", run)
    parent = item["issue_url"] if part == "comment" else item["pull_request_url"]
    if parent.rpartition("/")[2] != number:  # GitHub finds a comment by its ID alone
        raise CitationCheckError(f"the {part} in this link isn't in #{number}; it is at {item['html_url']}")
    return build_post(part, item)


def read_thread(repo: str, number: str, findings: Findings, run: Runner) -> list[_Post]:
    """The title and description of a pull request or issue, then everything posted in it, oldest first."""
    [thread] = fetch_pages(f"repos/{repo}/issues/{number}", run)  # GitHub counts a pull request as an issue too
    lists = {"comment": f"issues/{number}/comments"}
    if thread.get("pull_request"):
        lists |= {"review": f"pulls/{number}/reviews", "review comment": f"pulls/{number}/comments"}
    posts = []
    for part, path in lists.items():
        try:
            posts += [build_post(part, item) for page in fetch_pages(f"repos/{repo}/{path}?per_page=100", run) for item in page]
        except CitationCheckError as error:
            findings.unread.append(f"the {part}s: {error}")
    return [build_post("title", thread, "title"), build_post("description", thread), *sorted(posts, key=lambda post: post.time)]


def search_github(source: str, quote: str, run: Runner) -> Findings:
    refuse_empty_quote(quote, is_prose=True)
    findings = Findings()
    if link := _COMMIT_URL_RE.fullmatch(source):
        posts = [read_commit(link["repo"], link["sha"], run)]
    elif link := _POST_URL_RE.fullmatch(source):
        posts = [read_post(link, run)]
    elif link := _THREAD_URL_RE.fullmatch(source):
        posts = read_thread(link["repo"], link["number"], findings, run)
    else:
        raise CitationCheckError(
            "citation_check can't search this GitHub link, only one to a pull request, an issue, a commit, or one comment or review; look at the page yourself"
        )
    for post in posts:
        matches = find_quote(quote, post.text, is_prose=True)
        findings.count += len(matches)
        for start, end in matches[: MAX_SPOTS - len(findings.spots)]:
            spot = {"link": post.link, "part": post.part, "author": post.author, "time": post.time or None}
            findings.spots.append({**spot, **describe_spot(post.text, start, end)})
    return findings


if __name__ == "__main__":
    print("github_search is not a tool; run uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check instead", file=sys.stderr)
    sys.exit(2)
