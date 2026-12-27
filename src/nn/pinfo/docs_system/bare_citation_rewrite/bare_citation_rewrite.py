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
  - bare GitHub pull, issue and commit URLs (a #fragment is kept in the link,
    trailing sentence punctuation is not),
    and links whose text is the URL or a bare number.
GitHub closing keywords keep working: "Fixes nedsnodes/NN#12" stays as written
and gets the citation appended, "Fixes nedsnodes/NN#12 (GHI [title](url))".
It never rewrites by guessing. It reports, for a human or a later prompt step:
  - an untyped "#12" (it may be a list item, a heading or a ranking);
  - plurals such as "PRs 9 and 10";
  - bare hex strings that may be commit hashes;
  - bare Google Docs URLs, and links whose text is one (titles need a Drive
    lookup, not yet built);
  - any typed reference whose lookup fails or whose repo is unknown.
Code is left alone: inline code spans of any backtick count, and ``` or ~~~
fences (an unclosed fence runs to the end of the text). Running the node on its
own output changes nothing.

Output is JSON on stdout. output_state is "pass" when the text had no bare
citations, "fixed" when every bare citation was rewritten (callers such as
hooks replace the text), and "needs_human" when something was reported. The
exit code is 0 for pass and fixed, and 1 for needs_human. Input that isn't UTF-8
text gives output_state "error" with reasons, and exit code 2. Not handled yet:
Drive lookups, the judgment prompt, and the CLI hooks that would run this
before an agent publishes text.
"""

from __future__ import annotations

import argparse
import io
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
    """A GitHub lookup failed: not found, not authenticated, gh missing, or an answer that isn't usable."""


# lookup(repo, ref, ref_kind) where ref_kind is "number" (a PR or issue) or "commit".
GitHubLookup = Callable[[str, str, str], GitHubItem]

REPO = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+"
SHA = r"[0-9a-f]{7,40}"
QUOTED = r'"(?:\\.|[^"\\\n])*"'
COMMIT_SUBJECT_AFTER_LINK = re.compile(r"\s+" + QUOTED)
CITATION_LINK_START = re.compile(r"(?:PR|GHI) \[", re.IGNORECASE)
GITHUB_ITEM_ADDRESS = rf"https://github\.com/(?P<repo>{REPO})/(?P<kind>pull|issues|commit)/(?P<ref>{SHA}|\d+)"
# An address in prose has no clear end. So the part from # or ? on holds only the characters that GitHub uses there, and any
# mark or punctuation after it, such as the dash --, stays in the text. Without that part, an address can still be followed by _, which closes italics.
GITHUB_URL = re.compile(GITHUB_ITEM_ADDRESS + r"(?:[#?](?:[A-Za-z0-9_=&%#?+]|-(?!-))*[A-Za-z0-9=]|(?!_*[^\W_]|/))")
# A link's address ends at its closing parenthesis, so it may hold anything there.
GITHUB_LINK_TARGET = re.compile(GITHUB_ITEM_ADDRESS + r"(?:[#?]\S*)?")
GOOGLE_DOC_URL = re.compile(r"https://docs\.google\.com/document/d/[A-Za-z0-9_-]+(?:[^\s)\]]*[^\s)\].,;:!?])?")
# One pass over the text finds, whichever starts first: a fenced block, a
# Markdown link (with an optional type word before it and quoted subject after
# it), or an inline code span. Everything between them is prose.
SEGMENT = re.compile(
    r"(?P<fence>^ {0,3}(?:(?P<ticks_fence>`{3,})[^\n]*\n.*?(?:^ {0,3}(?P=ticks_fence)`*[ \t]*\r?$|\Z)"
    r"|(?P<tilde_fence>~{3,})[^\n]*\n.*?(?:^ {0,3}(?P=tilde_fence)~*[ \t]*\r?$|\Z)))"
    r"|(?P<link>(?P<prefix>(?<![^\W_])(?<![^\W_]_)(?<![^\W_]__)(?:PR|pull request|GHI|issue|commit)\s+)?"
    r"\[(?P<text>(?:\\.|[^\]\\])*)\]\((?P<url>[^)\s]+)\))"
    r"|(?P<code>(?P<ticks>`+)(?!`).+?(?<!`)(?P=ticks)(?!`))",
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)
CLOSING_REFERENCE = re.compile(
    rf"\b(?P<keyword>close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+(?:(?P<repo>{REPO})#|#)(?P<ref>\d+)\b",
    re.IGNORECASE,
)
QUOTED_COMMIT = re.compile(rf"\bcommit\s+{SHA}\s+{QUOTED}", re.IGNORECASE)
TYPED_REFERENCE = re.compile(
    r"\b(?P<type>PR|pull request|GHI|issue)\s+#?(?P<ref>\d+)\b"
    rf"|\b(?P<commit>commit)\s+(?P<sha>{SHA})\b",
    re.IGNORECASE,
)
REPO_QUALIFIED_REFERENCE = re.compile(rf"(?<![\w/])(?P<repo>{REPO})#(?P<ref>\d+)\b")
PLURAL_REFERENCE = re.compile(r"\b(?:PRs|pull requests|GHIs|issues|commits)\s+#?\d+(?:(?:,\s*|\s+and\s+)#?\d+)+", re.IGNORECASE)
UNTYPED_NUMBER = re.compile(r"(?<![\w#&/\\])#(?P<ref>\d+)\b")
BARE_HEX = re.compile(r"(?<![\w#/.-])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![\w-])")
BARE_LINK_TEXT = re.compile(r"\s*(?:(?:PR|GHI|issue|pull request|commit)\s*)?#?[0-9a-f]{1,40}\s*", re.IGNORECASE)


def fetch_github_item(repo: str, ref: str, ref_kind: str) -> GitHubItem:
    """Look up a PR or issue (ref_kind "number") or a commit (ref_kind "commit") through gh."""
    path = f"repos/{repo}/{'issues' if ref_kind == 'number' else 'commits'}/{ref}"
    data = _run_gh_api(path)
    if ref_kind == "number":
        kind = "pr" if data.get("pull_request") else "issue"
        return GitHubItem(kind=kind, title=_text_field(data, "title", path), url=_text_field(data, "html_url", path))
    commit = data.get("commit")
    message = _text_field(commit if isinstance(commit, dict) else {}, "message", path)
    subject = (message.splitlines() or [""])[0]
    return GitHubItem(kind="commit", title=subject, url=_text_field(data, "html_url", path), short_sha=_text_field(data, "sha", path)[:7])


def _text_field(data: dict, name: str, path: str) -> str:
    value = data.get(name)
    if not isinstance(value, str):
        raise GitHubLookupError(f"gh api {path} gave no usable {name}")
    return value


def _run_gh_api(path: str) -> dict:
    try:
        done = subprocess.run(["gh", "api", path], check=False, capture_output=True, encoding="utf-8", timeout=30)
    except FileNotFoundError as exc:
        raise GitHubLookupError("gh CLI not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitHubLookupError(f"gh api {path} timed out") from exc
    except OSError as exc:
        raise GitHubLookupError(f"gh could not be run: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise GitHubLookupError(f"gh api {path} gave output that isn't UTF-8") from exc
    if done.returncode != 0:
        reason = (done.stderr or done.stdout).strip().splitlines()
        raise GitHubLookupError(f"gh api {path} failed: {reason[-1] if reason else 'no output'}")
    try:
        data = json.loads(done.stdout)
    except json.JSONDecodeError as exc:
        raise GitHubLookupError(f"gh api {path} gave output that isn't JSON") from exc
    if not isinstance(data, dict):
        raise GitHubLookupError(f"gh api {path} gave JSON that isn't an object")
    return data


def format_nn_citation(item: GitHubItem, url: str | None = None) -> str:
    """Write an item the way NN Citations says to cite it, escaping what would break the Markdown."""
    url = url or item.url
    if item.kind == "commit":
        subject = item.title.replace("\\", "\\\\").replace('"', '\\"')
        return f'commit [{item.short_sha}]({url}) "{subject}"'
    title = re.sub(r"([\\\[\]])", r"\\\1", item.title)
    label = "PR" if item.kind == "pr" else "GHI"
    return f"{label} [{title}]({url})"


def rewrite_bare_citations(text: str, default_repo: str | None, lookup: GitHubLookup = fetch_github_item) -> BareCitationRewriteResult:
    """Rewrite every bare citation that can be identified for certain; report the rest."""
    rewriter = _Rewriter(default_repo, lookup)
    pieces: list[str] = []
    position = 0
    while (m := SEGMENT.search(text, position)) is not None:
        pieces.append(rewriter.rewrite_prose(text[position : m.start()], next_text=text[m.start() :]))
        if m.group("link"):
            replacement, end = rewriter.rewrite_link(m)
        else:
            replacement, end = m.group(0), m.end()
        pieces.append(replacement)
        position = end
    pieces.append(rewriter.rewrite_prose(text[position:]))
    rewriter.result.text = "".join(pieces)
    return rewriter.result


class _Rewriter:
    def __init__(self, default_repo: str | None, lookup: GitHubLookup) -> None:
        self.default_repo = default_repo
        self.lookup = lookup
        self.cache: dict[tuple[str, str, str], GitHubItem | GitHubLookupError] = {}
        self.result = BareCitationRewriteResult(text="")

    def report(self, original: str, reason: str) -> None:
        self.result.unresolved.append({"original": original, "reason": reason})

    def find(self, repo: str, ref: str, ref_kind: str) -> GitHubItem:
        key = (repo, ref, ref_kind)
        if key not in self.cache:
            try:
                self.cache[key] = self.lookup(repo, ref, ref_kind)
            except GitHubLookupError as exc:
                self.cache[key] = exc
        found = self.cache[key]
        if isinstance(found, GitHubLookupError):
            raise found
        return found

    def resolve(self, original: str, repo: str, ref: str, expected: str | None = None, url: str | None = None) -> str:
        """Return the NN-citation for one reference, or the original text after reporting why not."""
        ref_kind = "number" if ref.isdigit() and expected != "commit" else "commit"
        try:
            item = self.find(repo, ref, ref_kind)
        except GitHubLookupError as exc:
            self.report(original, str(exc))
            return original
        if expected == "pr" and item.kind != "pr":
            self.report(original, f"{repo}#{ref} is an issue, not a PR")
            return original
        if expected == "issue" and item.kind != "issue":
            self.report(original, f"{repo}#{ref} is a PR, not an issue")
            return original
        citation = format_nn_citation(item, url)
        if citation == original:
            return original  # a title that looks like a number or a hash
        self.result.rewrites.append({"original": original, "citation": citation})
        return citation

    def rewrite_link(self, m: re.Match) -> tuple[str, int]:
        """Return the replacement for one link and where the text after it starts."""
        link, link_text, url = m.group("link"), m.group("text"), m.group("url")
        prefix = (m.group("prefix") or "").strip().lower()
        github = GITHUB_LINK_TARGET.fullmatch(url)
        if not (github and github.group("kind") == "commit" and prefix == "commit"):
            return self._rewrite_link_core(link, link_text, url, github), m.end()
        # Only a commit link owns the quoted subject that follows it.
        subject = COMMIT_SUBJECT_AFTER_LINK.match(m.string, m.end())
        end = subject.end() if subject else m.end()
        if subject and link_text.strip() != url:
            return m.string[m.start() : end], end  # already 'commit [1a2b3c4](url) "subject"'
        return self.resolve(m.string[m.start() : end], github.group("repo"), github.group("ref"), "commit", url=url), end

    def _rewrite_link_core(self, link: str, link_text: str, url: str, github: re.Match | None) -> str:
        text_is_url = link_text.strip() == url
        text_is_bare = bool(BARE_LINK_TEXT.fullmatch(link_text)) and any(ch.isdigit() for ch in link_text)
        if github and (text_is_url or text_is_bare):
            expected = "commit" if github.group("kind") == "commit" else None
            return self.resolve(link, github.group("repo"), github.group("ref"), expected, url=url)
        if GOOGLE_DOC_URL.fullmatch(link_text.strip()):
            self.report(link, "link text is a bare Google Docs URL; write the doc's title as the link text")
        elif text_is_bare:
            self.report(link, "link text is a bare number; give it the item's title")
        return link

    def rewrite_prose(self, prose: str, next_text: str = "") -> str:
        # Each step replaces what it handles with a placeholder, so later steps
        # never match inside text an earlier step already rewrote or reported.
        kept: list[str] = []

        def keep(replacement: str) -> str:
            kept.append(replacement)
            return f"\x00{len(kept) - 1}\x00"

        def github_url(m: re.Match) -> str:
            expected = "commit" if m.group("kind") == "commit" else None
            return keep(self.resolve(m.group(0), m.group("repo"), m.group("ref"), expected, url=m.group(0)))

        def doc_url(m: re.Match) -> str:
            self.report(m.group(0), "bare Google Docs link; write the doc's title as the link text")
            return keep(m.group(0))

        def closing(m: re.Match) -> str:
            if re.fullmatch(r"\s*\(\s*", m.string[m.end() :]) and CITATION_LINK_START.match(next_text):
                return keep(m.group(0))  # already followed by "(GHI [title](url))", which starts the next segment
            repo = m.group("repo") or self.default_repo
            if repo is None:
                self.report(m.group(0), "repo unknown; pass --default-repo or write owner/repo#N")
                return keep(m.group(0))
            citation = self.resolve(m.group(0), repo, m.group("ref"))
            # Keep GitHub's closing syntax as written so the issue still closes on merge.
            return keep(m.group(0) if citation == m.group(0) else f"{m.group(0)} ({citation})")

        def plural(m: re.Match) -> str:
            self.report(m.group(0), "several items cited by number; cite each by title")
            return keep(m.group(0))

        def qualified(m: re.Match) -> str:
            return keep(self.resolve(m.group(0), m.group("repo"), m.group("ref")))

        def typed(m: re.Match) -> str:
            if self.default_repo is None:
                self.report(m.group(0), "repo unknown; pass --default-repo or write owner/repo#N")
                return keep(m.group(0))
            if m.group("commit"):
                return keep(self.resolve(m.group(0), self.default_repo, m.group("sha"), "commit"))
            kind = m.group("type").lower()
            expected = "pr" if kind in ("pr", "pull request") else "issue"
            return keep(self.resolve(m.group(0), self.default_repo, m.group("ref"), expected))

        prose = QUOTED_COMMIT.sub(lambda m: keep(m.group(0)), prose)
        prose = GITHUB_URL.sub(github_url, prose)
        prose = GOOGLE_DOC_URL.sub(doc_url, prose)
        prose = CLOSING_REFERENCE.sub(closing, prose)
        prose = PLURAL_REFERENCE.sub(plural, prose)
        prose = REPO_QUALIFIED_REFERENCE.sub(qualified, prose)
        prose = TYPED_REFERENCE.sub(typed, prose)
        for m in UNTYPED_NUMBER.finditer(prose):
            self.report(m.group(0), "untyped number; if it cites a PR or GHI, write its type and title")
        for m in BARE_HEX.finditer(prose):
            self.report(m.group(0), 'looks like a commit hash; write commit <hash> "<subject>"')
        # A kept piece can hold an earlier placeholder, so expand until none remain.
        for _ in range(len(kept)):
            prose = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], prose)
        return prose


def run_bare_citation_rewrite_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nn.pinfo.docs_system.bare_citation_rewrite",
        description="Rewrite bare citations in text on stdin into NN-citations; print JSON.",
    )
    parser.add_argument(
        "--default-repo",
        help="owner/repo that typed references like 'PR 12' belong to. Pass it only for text about one repo "
        "(a PR body or commit message in that repo): in text spanning repos, 'PR 9' could be another repo's PR 9.",
    )
    args = parser.parse_args(argv)
    try:
        if isinstance(sys.stdin, io.TextIOWrapper):
            sys.stdin.reconfigure(encoding="utf-8", errors="strict")  # in the C locale Python would let bad bytes through
        result = rewrite_bare_citations(sys.stdin.read(), args.default_repo, lookup=fetch_github_item)
    except Exception as exc:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        reason = f"The text on stdin isn't UTF-8: {exc}" if isinstance(exc, UnicodeDecodeError) else " ".join(str(exc).split()) or type(exc).__name__
        print(f"bare_citation_rewrite: {reason}", file=sys.stderr)
        print(json.dumps({"output_state": "error", "reasons": [reason]}))
        return 2
    json.dump(result.to_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 1 if result.output_state == "needs_human" else 0
