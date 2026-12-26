"""Say whether a source contains a quote, and where.

Usage:
    uv run --project ~/NN python -m nn.PIA.prose_info.citation_check SOURCE --quote "TEXT" [--commit HASH]

SOURCE is a file path or a link to a Google Doc. Plain code: it asks no AI model and changes nothing.

Output is one JSON object on stdout: output_state "found" (exit 0), "not_found" (exit 1) or "error" (exit 2: it couldn't tell).
The promises are in prose_info__contract, section 12. Design: citation_check__HLD.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, NoReturn

from nn.PIA.prose_info.citation_check.quote_match import find_quote, show_links_as_text, show_visible_text
from nn.PIA.prose_info.docs_export.docs_export import DOC_URL_RE, resolve_nn_gdocs_bin

CITATION_CHECK_TOOL_NAME = "citation_check"
CITATION_CHECK_COMMAND = "uv run --project ~/NN python -m nn.PIA.prose_info.citation_check"
CITATION_CHECK_EXIT_CODES = {"found": 0, "not_found": 1, "error": 2}
WORDS_AROUND_QUOTE = 100
MAX_SPOTS = 10
READ_TIMEOUT_S = 120

Runner = Callable[..., subprocess.CompletedProcess]
Spot = dict[str, Any]

_NOT_BUILT_RE = re.compile(r"https?://github\.com/[^/]+/[^/]+/(?:pull|issues|commit)/|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
_HEADING_RE = re.compile(r"^#{1,6} +(\S.*)$", re.MULTILINE)
_FENCED_CODE_RE = re.compile(r"^ {0,3}(```+|~~~+).*?(?:^ {0,3}\1[`~]*\s*?$|\Z)", re.MULTILINE | re.DOTALL)
_MARKER_PATTERNS = {"insertion": r"\[\+SUGGESTED_INS:", "deletion": r"\[-SUGGESTED_DEL:", "style": r"\[[+-]SUGGESTED_LINK:"}


class CitationCheckError(Exception):
    """The tool can't tell whether the source contains the quote."""


@dataclass
class Findings:
    """What a search of one source found."""

    count: int = 0
    spots: list[Spot] = field(default_factory=list)  # the first MAX_SPOTS, or a few more
    unread: list[str] = field(default_factory=list)  # each part of the source that couldn't be read, and why
    if_accepted: list[Spot] = field(default_factory=list)  # suggestions that would bring the quote in


# --- What every kind of source shares ---


def cut_words(text: str) -> str:
    """The first WORDS_AROUND_QUOTE words, with their line breaks, and what is left of a word that the quote ends in."""
    return re.match(rf"\S*(?:\s+\S+){{0,{WORDS_AROUND_QUOTE}}}", text)[0]


def describe_spot(text: str, start: int, end: int) -> Spot:
    return {"words": text[start:end], "before": cut_words(text[:start][::-1])[::-1], "after": cut_words(text[end:])}


def find_heading(text: str, position: int, code_blocks: Sequence[Sequence[int]]) -> str | None:
    """The last heading that starts at or before position. A # line in a code block is a comment."""
    headings = [m for m in _HEADING_RE.finditer(text) if m.start() <= position and not any(start <= m.start() < end for start, end in code_blocks)]
    return re.sub(r"[*`\\]", "", show_links_as_text(headings[-1][1])).strip() if headings else None


def refuse_empty_quote(quote: str, *, is_prose: bool) -> None:
    if not show_visible_text(quote, is_prose=is_prose).text:
        raise CitationCheckError("the quote is empty; give the source's exact words")


def run_reader(command: list[str], run: Runner, **options: Any) -> subprocess.CompletedProcess:
    try:
        return run(command, capture_output=True, timeout=READ_TIMEOUT_S, **options)
    except subprocess.TimeoutExpired as error:
        raise CitationCheckError(f"{Path(command[0]).name} took longer than {READ_TIMEOUT_S} seconds") from error


# --- Files ---


def read_file_text(path: Path, commit: str | None, run: Runner) -> str:
    try:
        if commit is None:
            content = path.read_bytes()
        else:
            folder = next(parent for parent in path.absolute().parents if parent.is_dir())  # the file, or its folder, may be gone since
            name = f"{commit}:./{path.absolute().relative_to(folder)}"
            done = run_reader(["git", "-C", str(folder), "cat-file", "blob", name], run)
            if done.returncode != 0:
                raise CitationCheckError(f"git couldn't read {path} at commit {commit}: {done.stderr.decode(errors='replace').strip()}")
            content = done.stdout
        return content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise CitationCheckError(f"{path} isn't a UTF-8 text file") from error
    except OSError as error:
        raise CitationCheckError(f"{path} couldn't be read: {error.strerror}") from error


def search_file(path: Path, quote: str, commit: str | None, run: Runner) -> Findings:
    is_markdown = path.suffix.lower() == ".md"
    refuse_empty_quote(quote, is_prose=is_markdown)
    text = read_file_text(path, commit, run)
    code_blocks = [m.span() for m in _FENCED_CODE_RE.finditer(text)] if is_markdown else []
    matches = find_quote(quote, text, is_prose=is_markdown)
    findings = Findings(count=len(matches))
    for start, end in matches[:MAX_SPOTS]:
        spot: Spot = {"path": str(path), "line": text.count("\n", 0, start) + 1}
        if is_markdown:
            spot["heading"] = find_heading(text, start, code_blocks)
        findings.spots.append({**spot, **describe_spot(text, start, end)})
    return findings


# --- Google Docs ---


class _Change(NamedTuple):
    """A pending suggestion's place in one version of a text; start equals end where that version doesn't have its words."""

    start: int
    end: int
    kind: str
    ids: tuple[str, ...]
    text: str


@dataclass
class _Version:
    """A tab's text without its pending suggestions, or as it would be with all of them accepted."""

    text: str = ""
    changes: list[_Change] = field(default_factory=list)

    def list_suggestions(self, start: int, end: int, *, at_the_ends: bool = False) -> list[Spot]:
        """The suggestions among the words from start to end; with at_the_ends, also those right before or after them."""
        touched: dict[tuple[str, tuple[str, ...]], str] = {}
        for c in self.changes:
            is_among = start < c.start < end if c.start == c.end else c.start < end and start < c.end
            if is_among or (at_the_ends and c.start <= end and start <= c.end):
                touched[c.kind, c.ids] = touched.get((c.kind, c.ids), "") + c.text
        return [{"ids": list(ids), "type": kind, "text": words} for (kind, ids), words in touched.items()]


def build_marker_pattern(kind: str, words: str) -> str:
    """What nn-gdocs read shows for a suggestion of this kind: its marker with the words, which may be a link or have an escaped bar."""
    spelled = "|".join(dict.fromkeys([re.escape(words), re.escape(words.replace("|", r"\|"))]))
    return rf"{_MARKER_PATTERNS[kind]}(\[\[(?:{spelled})\]\]|\[(?:{spelled})\]\([^\n]*?\)(?=\])|(?:{spelled}))\]"


def split_versions(text: str, suggestions: list[dict[str, Any]]) -> tuple[_Version, _Version]:
    """The text that nn-gdocs read gave, without its pending suggestions and with them, both without the markers.

    The list of suggestions says what stands in each marker, so a bracket in the words, or a doc that writes about markers, does no harm.
    """
    now, accepted = _Version(), _Version()
    done = 0
    patterns: Counter[str] = Counter()
    for index, entry in enumerate(suggestions):
        kind, words = entry["type"], entry["text"].removesuffix("\n")
        following = suggestions[index + 1] if index + 1 < len(suggestions) else {}
        is_deleted_insertion = kind == "insertion" and following.get("type") == "deletion" and following.get("start") == entry.get("start")
        if not words or is_deleted_insertion or (kind == "style" and not words.strip()):  # such an entry has no marker of its own
            continue
        pattern = build_marker_pattern(kind, words)
        patterns[pattern] += 1
        found = re.compile(pattern).search(text, done)
        if found is None:
            raise CitationCheckError(f"the pending suggestion {', '.join(entry['ids'])} couldn't be found in the text that nn-gdocs read gave")
        previous = suggestions[index - 1] if index else {}
        was_inserted = kind == "deletion" and previous.get("type") == "insertion" and previous.get("start") == entry.get("start")
        for version, has_words in ((now, kind != "insertion" and not was_inserted), (accepted, kind != "deletion")):
            version.text += text[done : found.start()]
            start = len(version.text)
            version.text += found[1] if has_words else ""
            if kind != "style":  # it changes only a link's address
                version.changes.append(_Change(start, len(version.text), kind, tuple(entry["ids"]), words))
        done = found.end()
    for pattern, count in patterns.items():
        if len(re.findall(pattern, text)) > count:
            raise CitationCheckError("the doc's own text has the same words in a suggestion marker as a pending suggestion, so the two can't be told apart")
    for version in (now, accepted):
        version.text += text[done:]
    return now, accepted


def search_tab(doc: dict[str, Any], quote: str, link: str, tab_title: str | None) -> Findings:
    now, accepted = split_versions(doc["text"], doc.get("suggestions") or [])
    matches = find_quote(quote, now.text, is_prose=True)
    findings = Findings(count=len(matches))
    # nn-gdocs gives the places of code blocks in its own text, so look there for the lines that only look like headings.
    comments = {line for start, end in doc.get("code_blocks") or [] for line in doc["text"][start:end].splitlines() if line.startswith("#")}
    code_blocks = [m.span() for m in _HEADING_RE.finditer(now.text) if m[0] in comments]
    place: Spot = {"link": link, **({"tab": tab_title} if tab_title else {})}
    for start, end in matches[:MAX_SPOTS]:
        spot = {**place, "heading": find_heading(now.text, start, code_blocks), **describe_spot(now.text, start, end)}
        if suggestions := now.list_suggestions(start, end):
            spot["pending_suggestions"] = suggestions
        findings.spots.append(spot)
    if not findings.spots:
        for start, end in find_quote(quote, accepted.text, is_prose=True)[:MAX_SPOTS]:
            findings.if_accepted.append({**place, "pending_suggestions": accepted.list_suggestions(start, end, at_the_ends=True)})
    return findings


def search_comments(doc: dict[str, Any], quote: str, link: str) -> list[Spot]:
    """The comments and their replies, and the replies to suggestions, in the order that Google gives them."""
    spots = []
    for thread in [*(doc.get("comments") or []), *(doc.get("suggestion_threads") or [])]:
        for post in [thread.get("headPost") or {}, *(thread.get("replies") or [])]:
            content = str(post.get("content") or "")
            for start, end in find_quote(quote, content, is_prose=True):
                spot = {
                    "link": link,
                    "comment_id": thread.get("commentId") or thread.get("suggestionId"),
                    "author": (post.get("author") or {}).get("displayName"),
                    "time": post.get("createTime"),
                    "attached_to": html.unescape(thread.get("plainTextQuote") or thread.get("summaryText") or "") or None,  # Google gives it as HTML
                }
                spots.append({**spot, **describe_spot(content, start, end)})
    return spots


def read_google_doc(doc_id: str, tab_id: str | None, nn_gdocs: list[str], run: Runner) -> dict[str, Any]:
    done = run_reader([*nn_gdocs, "read", doc_id, "--include-closed", *(["--tab", tab_id] if tab_id else [])], run, text=True)
    try:
        doc = json.loads(done.stdout) if done.returncode == 0 else None
    except json.JSONDecodeError:
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("text"), str):
        raise CitationCheckError(f"nn-gdocs read failed with exit code {done.returncode}: {' '.join((done.stderr or done.stdout).split())[:400]}")
    return doc


def search_google_doc(doc_id: str, quote: str, nn_gdocs: list[str], run: Runner) -> Findings:
    refuse_empty_quote(quote, is_prose=True)
    link = f"https://docs.google.com/document/d/{doc_id}/edit"
    first = read_google_doc(doc_id, None, nn_gdocs, run)
    tabs = first.get("tabs") or []
    findings = Findings()
    for tab in tabs if len(tabs) > 1 else [{"tab_id": first.get("tab_id")}]:
        tab_id, title = tab["tab_id"], tab.get("title")
        try:
            doc = first if tab_id == first.get("tab_id") else read_google_doc(doc_id, tab_id, nn_gdocs, run)
            in_tab = search_tab(doc, quote, f"{link}?tab={tab_id}" if title else link, title)
        except CitationCheckError as error:
            findings.unread.append(f"tab {title or tab_id}: {error}")
            continue
        findings.count += in_tab.count
        findings.spots.extend(in_tab.spots)
        findings.if_accepted.extend(in_tab.if_accepted)
    in_comments = search_comments(first, quote, link)
    findings.count += len(in_comments)
    findings.spots.extend(in_comments)
    return findings


# --- The command ---


def search_source(source: str, quote: str, commit: str | None, nn_gdocs: Sequence[str] | None, run: Runner) -> Findings:
    if google_doc := DOC_URL_RE.match(source):
        if commit:
            raise CitationCheckError("--commit works only with a file; leave it out for a Google Doc")
        return search_google_doc(google_doc[1], quote, list(nn_gdocs or [resolve_nn_gdocs_bin(), "--account", "claude"]), run)
    path = Path(source).expanduser()
    if _NOT_BUILT_RE.match(source) and not path.exists():
        raise CitationCheckError("citation_check can't search GitHub or sessions yet, only files and Google Docs; look at this source yourself")
    if re.match(r"\w+://", source):
        raise CitationCheckError("citation_check can't search this kind of link, only a link to a Google Doc; look at the page yourself")
    if commit is None and not path.exists():
        raise CitationCheckError(
            f"there is no file {path.absolute()}. Give a file's path or a link to a Google Doc; agents' names and sessions can't be searched yet"
        )
    return search_file(path, quote, commit, run)


def check_citation(
    source: str, quote: str, *, commit: str | None = None, nn_gdocs: Sequence[str] | None = None, run: Runner = subprocess.run
) -> dict[str, Any]:
    """Whether source contains the quote, and where. The result's output_state is found, not_found or error."""
    output: dict[str, Any] = {"output_state": "error", "source": source, "quote": quote, "spots": [], "more_spots": 0, "reasons": [], "warnings": []}
    try:
        findings = search_source(source, quote, commit, nn_gdocs, run)
    except Exception as error:  # noqa: BLE001 - an error must never look like a no
        output["reasons"].append(" ".join(str(error).split()) or type(error).__name__)
        return output
    output.update(spots=findings.spots[:MAX_SPOTS], more_spots=max(0, findings.count - MAX_SPOTS))
    if findings.spots:
        output["output_state"] = "found"
        output["warnings"].extend(f"the list of spots may be incomplete, because a part couldn't be read: {part}" for part in findings.unread)
    elif findings.unread:
        output["reasons"].extend(f"the quote isn't in what was read, but a part couldn't be read: {part}" for part in findings.unread)
    else:
        output["output_state"] = "not_found"
        output["reasons"].append("The source doesn't contain these words now. Look at it yourself before you rely on the citation.")
        if DOC_URL_RE.match(source):
            output["reasons"].append("The tool can't see a doc's footnotes and smart chips (a person, date or file shown as a chip).")
        if findings.if_accepted:
            output["if_accepted"] = findings.if_accepted[:MAX_SPOTS]
            output["reasons"].append("It would contain them if the pending suggestions listed in if_accepted were accepted.")
    return output


class _CitationCheckArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{CITATION_CHECK_TOOL_NAME}: error: {message}\n")


def build_citation_check_parser() -> argparse.ArgumentParser:
    parser = _CitationCheckArgumentParser(
        prog=CITATION_CHECK_COMMAND,
        allow_abbrev=False,
        description="Exit 0 if the source contains the quote, 1 if it doesn't, 2 if the tool could not tell. Prints where, as JSON.",
    )
    parser.add_argument("source", metavar="SOURCE", help="a file's path, or a link to a Google Doc")
    parser.add_argument("--quote", required=True, metavar="TEXT", help='the exact words to look for; "-" reads them from stdin')
    parser.add_argument("--commit", metavar="HASH", help="read the file as it was at this commit, not as it is on disk")
    return parser


def run_citation_check_cli(argv: Sequence[str] | None = None, *, nn_gdocs: Sequence[str] | None = None, run: Runner = subprocess.run) -> int:
    args = build_citation_check_parser().parse_args(argv)
    try:
        quote = sys.stdin.read() if args.quote == "-" else args.quote
        output = check_citation(args.source, quote, commit=args.commit, nn_gdocs=nn_gdocs, run=run)
        text = json.dumps(output, indent=1, ensure_ascii=False)
        text.encode()
    except Exception as error:  # noqa: BLE001 - a crash would exit 1, which means not_found
        reason = "the quote isn't UTF-8 text" if isinstance(error, UnicodeError) else " ".join(str(error).split()) or type(error).__name__
        output = {"output_state": "error", "source": args.source, "quote": None, "spots": [], "more_spots": 0, "reasons": [reason], "warnings": []}
        text = json.dumps(output, indent=1)
    if output["output_state"] == "error":
        print(f"{CITATION_CHECK_TOOL_NAME}: {'; '.join(output['reasons'])}", file=sys.stderr)
    print(text)
    return CITATION_CHECK_EXIT_CODES[output["output_state"]]


if __name__ == "__main__":
    print(f"citation_check.py is not the entry point; run {CITATION_CHECK_COMMAND} instead", file=sys.stderr)
    sys.exit(2)
