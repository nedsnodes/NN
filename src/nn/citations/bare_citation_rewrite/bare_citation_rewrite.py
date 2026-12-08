"""Rewrite bare citations (PR 12, #12, a bare GitHub URL) into NN-citations.

An NN-citation names its type and its title, and links to the item, so a reader
can open it in one step: "PR [Add the citation node](https://github.com/...)".
This node finds citations that are bare, rewrites the ones it can identify for
certain, and reports the rest.

It rewrites a citation only when both its type and its repo are known and the
GitHub lookup succeeds:
  - typed references: "PR 12", "PR #12", "pull request 12", "GHI 12",
    "issue #12", "commit 1a2b3c4" (repo from --default-repo);
  - repo-qualified references: "nedsnodes/NN#12";
  - bare GitHub pull, issue and commit URLs, and links whose text is the URL.
It never rewrites by guessing. It reports, for a human or a later prompt step:
  - an untyped "#12" (it may be a list item, a heading or a ranking);
  - plurals such as "PRs 9 and 10";
  - bare hex strings that may be commit hashes;
  - bare Google Docs URLs (titles need a Drive lookup, not yet built);
  - any typed reference whose lookup fails or whose repo is unknown.
Text inside `code spans` and fenced code blocks is left alone.

Output is JSON on stdout. output_state is "pass" when the text had no bare
citations, "fixed" when every bare citation was rewritten (callers such as hooks
replace the text), and "needs_human" when something was reported. The exit code
is 0 for pass and fixed, and 1 for needs_human. What it does not handle yet: Drive lookups, the judgment
prompt, and the CLI hooks that would run it before an agent publishes text.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class GitHubItem:
    """A PR, issue or commit, as returned by a lookup."""

    kind: str  # "pr", "issue" or "commit"
    title: str
    url: str
    short_sha: str = ""


@dataclass
class BareCitationRewriteResult:
    """What the node did to one piece of text."""

    text: str
    rewrites: list[dict] = field(default_factory=list)
    unresolved: list[dict] = field(default_factory=list)

    @property
    def output_state(self) -> str:
        if self.unresolved:
            return "needs_human"
        return "fixed" if self.rewrites else "pass"

    def to_json(self) -> dict:
        return {
            "output_state": self.output_state,
            "text": self.text,
            "rewrites": self.rewrites,
            "unresolved": self.unresolved,
        }


class GitHubLookupError(Exception):
    """A GitHub lookup failed: not found, not authenticated, or gh missing."""


GitHubLookup = Callable[[str, str], GitHubItem]

REPO = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+"
GITHUB_URL = re.compile(
    rf"https://github\.com/(?P<repo>{REPO})/(?P<kind>pull|issues|commit)/(?P<ref>[0-9a-f]{{7,40}}|\d+)(?![\w/])"
)
MARKDOWN_LINK = re.compile(
    r"(?P<prefix>\b(?:PR|pull request|GHI|issue|commit)\s+)?\[(?P<text>[^\]]*)\]\((?P<url>[^)\s]+)\)"
    r'(?P<subject>\s+"[^"\n]*")?',
    re.IGNORECASE,
)
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
TYPED_REFERENCE = re.compile(
    r"\b(?P<type>PR|pull request|GHI|issue)\s+#?(?P<ref>\d+)\b"
    r"|\b(?P<commit>commit)\s+(?P<sha>[0-9a-f]{7,40})\b(?!\s*\")",
    re.IGNORECASE,
)
REPO_QUALIFIED_REFERENCE = re.compile(rf"(?<![\w/])(?P<repo>{REPO})#(?P<ref>\d+)\b")
PLURAL_REFERENCE = re.compile(r"\b(?:PRs|pull requests|GHIs|issues|commits)\s+#?\d+(?:(?:,\s*|\s+and\s+)#?\d+)+", re.IGNORECASE)
UNTYPED_NUMBER = re.compile(r"(?<![\w#&/])#(?P<ref>\d+)\b")
BARE_HEX = re.compile(r"(?<![\w#/.-])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![\w-])")
GOOGLE_DOC_URL = re.compile(r"https://docs\.google\.com/document/d/[A-Za-z0-9_-]+[^\s)\]]*")


def fetch_github_item(repo: str, ref: str) -> GitHubItem:
    """Look up a PR, issue or commit through the gh CLI."""
    if re.fullmatch(r"\d+", ref):
        data = _run_gh_api(f"repos/{repo}/issues/{ref}")
        kind = "pr" if data.get("pull_request") else "issue"
        return GitHubItem(kind=kind, title=data["title"], url=data["html_url"])
    data = _run_gh_api(f"repos/{repo}/commits/{ref}")
    subject = data["commit"]["message"].splitlines()[0]
    return GitHubItem(kind="commit", title=subject, url=data["html_url"], short_sha=data["sha"][:7])


def _run_gh_api(path: str) -> dict:
    try:
        done = subprocess.run(["gh", "api", path], check=False, capture_output=True, text=True, timeout=30)
    except FileNotFoundError as exc:
        raise GitHubLookupError("gh CLI not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitHubLookupError(f"gh api {path} timed out") from exc
    if done.returncode != 0:
        reason = (done.stderr or done.stdout).strip().splitlines()
        raise GitHubLookupError(f"gh api {path} failed: {reason[-1] if reason else 'no output'}")
    return json.loads(done.stdout)


def format_nn_citation(item: GitHubItem) -> str:
    """Write an item the way NN Citations says to cite it."""
    if item.kind == "commit":
        return f'commit [{item.short_sha}]({item.url}) "{item.title}"'
    label = "PR" if item.kind == "pr" else "GHI"
    return f"{label} [{item.title}]({item.url})"


def rewrite_bare_citations(
    text: str, default_repo: str | None, lookup: GitHubLookup = fetch_github_item
) -> BareCitationRewriteResult:
    """Rewrite every bare citation that can be identified for certain; report the rest."""
    result = BareCitationRewriteResult(text="")
    pieces: list[str] = []
    position = 0
    for code in CODE.finditer(text):
        pieces.append(_rewrite_prose(text[position : code.start()], default_repo, lookup, result))
        pieces.append(code.group(0))
        position = code.end()
    pieces.append(_rewrite_prose(text[position:], default_repo, lookup, result))
    result.text = "".join(pieces)
    return result


def _rewrite_prose(prose: str, default_repo: str | None, lookup: GitHubLookup, result: BareCitationRewriteResult) -> str:
    # Markdown links are handled first and then protected, so nothing inside
    # a link's text or URL is matched again.
    protected: list[str] = []

    def protect(replacement: str) -> str:
        protected.append(replacement)
        return f"\x00{len(protected) - 1}\x00"

    def replace_link(m: re.Match) -> str:
        link_text, url, prefix = m.group("text"), m.group("url"), (m.group("prefix") or "").strip().lower()
        github = GITHUB_URL.fullmatch(url)
        if prefix == "commit" and github and github.group("kind") == "commit":
            return protect(m.group(0))  # already 'commit [1a2b3c4](url) "subject"'; the subject may hold "(#9)"
        link = m.group(0)[: len(m.group(0)) - len(m.group("subject") or "")]
        tail = m.group("subject") or ""
        if github and (link_text.strip() == url or _is_bare_reference(link_text)):
            return protect(_resolve(link, github.group("repo"), github.group("ref"), lookup, result)) + tail
        if _is_bare_reference(link_text):
            result.unresolved.append({"original": link, "reason": "link text is a bare number; give it the item's title"})
        return protect(link) + tail

    prose = MARKDOWN_LINK.sub(replace_link, prose)

    def replace_url(m: re.Match) -> str:
        return protect(_resolve(m.group(0), m.group("repo"), m.group("ref"), lookup, result))

    prose = GITHUB_URL.sub(replace_url, prose)

    def report_doc_url(m: re.Match) -> str:
        result.unresolved.append({"original": m.group(0), "reason": "bare Google Docs link; write the doc's title as the link text"})
        return protect(m.group(0))

    prose = GOOGLE_DOC_URL.sub(report_doc_url, prose)

    def report_plural(m: re.Match) -> str:
        result.unresolved.append({"original": m.group(0), "reason": "several items cited by number; cite each by title"})
        return protect(m.group(0))

    prose = PLURAL_REFERENCE.sub(report_plural, prose)

    def replace_qualified(m: re.Match) -> str:
        return protect(_resolve(m.group(0), m.group("repo"), m.group("ref"), lookup, result))

    prose = REPO_QUALIFIED_REFERENCE.sub(replace_qualified, prose)

    def replace_typed(m: re.Match) -> str:
        if m.group("commit"):
            ref, kind = m.group("sha"), "commit"
        else:
            ref, kind = m.group("ref"), m.group("type").lower()
        if default_repo is None:
            result.unresolved.append({"original": m.group(0), "reason": "repo unknown; pass --default-repo or write owner/repo#N"})
            return protect(m.group(0))
        return protect(_resolve(m.group(0), default_repo, ref, lookup, result, expected_kind=kind))

    prose = TYPED_REFERENCE.sub(replace_typed, prose)

    for m in UNTYPED_NUMBER.finditer(prose):
        result.unresolved.append({"original": m.group(0), "reason": "untyped number; if it cites a PR or GHI, write its type and title"})
    for m in BARE_HEX.finditer(prose):
        result.unresolved.append({"original": m.group(0), "reason": "looks like a commit hash; write commit <hash> \"<subject>\""})

    return re.sub(r"\x00(\d+)\x00", lambda m: protected[int(m.group(1))], prose)


def _is_bare_reference(link_text: str) -> bool:
    return bool(re.fullmatch(r"\s*(?:(?:PR|GHI|issue|pull request|commit)\s*)?#?[0-9a-f]{1,40}\s*", link_text, re.IGNORECASE)) and any(
        ch.isdigit() for ch in link_text
    )


def _resolve(
    original: str,
    repo: str,
    ref: str,
    lookup: GitHubLookup,
    result: BareCitationRewriteResult,
    expected_kind: str | None = None,
) -> str:
    try:
        item = lookup(repo, ref)
    except GitHubLookupError as exc:
        result.unresolved.append({"original": original, "reason": str(exc)})
        return original
    if expected_kind in ("pr", "pull request") and item.kind != "pr":
        result.unresolved.append({"original": original, "reason": f"{repo}#{ref} is an issue, not a PR"})
        return original
    if expected_kind in ("ghi", "issue") and item.kind != "issue":
        result.unresolved.append({"original": original, "reason": f"{repo}#{ref} is a PR, not an issue"})
        return original
    citation = format_nn_citation(item)
    result.rewrites.append({"original": original, "citation": citation})
    return citation


def run_bare_citation_rewrite_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn.citations.bare_citation_rewrite",
        description="Rewrite bare citations in text on stdin into NN-citations; print JSON.",
    )
    parser.add_argument("--default-repo", help="owner/repo that typed references like 'PR 12' belong to")
    args = parser.parse_args(argv)
    result = rewrite_bare_citations(sys.stdin.read(), args.default_repo, lookup=fetch_github_item)
    json.dump(result.to_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 1 if result.output_state == "needs_human" else 0
