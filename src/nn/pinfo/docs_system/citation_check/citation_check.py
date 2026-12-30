"""Say whether a source contains a quote, and where.

Usage:
    uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check SOURCE --quote "TEXT" [--commit HASH] [--since DATE] [--only_user]

SOURCE is a file path, a link to a Google Doc or to a pull request, issue, commit, comment or review on GitHub, a Claude Code session ID,
or the name of a named agent, for all its sessions. Plain code: it asks no AI model and changes nothing.

Output is one JSON object on stdout: output_state "found" (exit 0), "not_found" (exit 1) or "error" (exit 2: it couldn't tell).
The promises are in docs_system__contract, section 12. Design: citation_check__HLD.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

from nn.common.command_frame__common import ToolArgumentParser
from nn.pinfo.docs_system.citation_check.citation_check__common import (
    MAX_SPOTS,
    CitationCheckError,
    Findings,
    Runner,
    Spot,
    describe_spot,
    refuse_empty_quote,
    run_reader,
)
from nn.pinfo.docs_system.citation_check.github_search import GITHUB_URL_RE, search_github
from nn.pinfo.docs_system.citation_check.quote_match import find_quote, show_links_as_text
from nn.pinfo.docs_system.citation_check.session_search import AGENT_NAME_RE, SESSION_ID_RE, SessionFolders, search_sessions
from nn.pinfo.docs_system.dead_thread_sweep.dead_thread_sweep import DEFAULT_COPIES_DIR
from nn.pinfo.docs_system.docs_export.docs_export import DOC_URL_RE, resolve_nn_gdocs_bin
from nn.tools.gdocs_tools.remove_suggestion_markers import drop_bare_item_mark

CITATION_CHECK_TOOL_NAME = "citation_check"
CITATION_CHECK_COMMAND = "uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check"
CITATION_CHECK_EXIT_CODES = {"found": 0, "not_found": 1, "error": 2}

_HEADING_RE = re.compile(r"^#{1,6} +(\S.*)$", re.MULTILINE)
_FENCED_CODE_RE = re.compile(r"^ {0,3}(```+|~~~+).*?(?:^ {0,3}\1[`~]*\s*?$|\Z)", re.MULTILINE | re.DOTALL)
_MARKER_PATTERNS = {"insertion": r"\[\+SUGGESTED_INS:", "deletion": r"\[-SUGGESTED_DEL:", "style": r"\[[+-]SUGGESTED_LINK:"}


# --- Headings ---


def find_heading(text: str, position: int, code_blocks: Sequence[Sequence[int]]) -> str | None:
    """The last heading that starts at or before position. A # line in a code block is a comment."""
    headings = [m for m in _HEADING_RE.finditer(text) if m.start() <= position and not any(start <= m.start() < end for start, end in code_blocks)]
    return re.sub(r"[*`\\]", "", show_links_as_text(headings[-1][1])).strip() if headings else None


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

    def cut_to(self, shorter: str) -> None:
        """Take off the end of the text, down to ``shorter``."""
        self.text, end = shorter, len(shorter)
        self.changes = [c._replace(start=min(c.start, end), end=min(c.end, end)) for c in self.changes]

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
    for index, entry in enumerate(suggestions):
        kind, words = entry["type"], entry["text"].removesuffix("\n")
        following = suggestions[index + 1] if index + 1 < len(suggestions) else {}
        is_deleted_insertion = kind == "insertion" and following.get("type") == "deletion" and following.get("start") == entry.get("start")
        if not words or is_deleted_insertion or (kind == "style" and not words.strip()):  # such an entry has no marker of its own
            continue
        found = re.compile(build_marker_pattern(kind, words)).search(text, done)
        if found is None:
            raise CitationCheckError(f"the pending suggestion {', '.join(entry['ids'])} couldn't be found in the text that nn-gdocs read gave")
        previous = suggestions[index - 1] if index else {}
        was_inserted = kind == "deletion" and previous.get("type") == "insertion" and previous.get("start") == entry.get("start")
        for version, has_words in ((now, kind != "insertion" and not was_inserted), (accepted, kind != "deletion")):
            version.text += text[done : found.start()]
            if not has_words:
                version.cut_to(drop_bare_item_mark(version.text, text[found.end() : found.end() + 1]))
            start = len(version.text)
            version.text += found[1] if has_words else ""
            if kind != "style":  # it changes only a link's address
                version.changes.append(_Change(start, len(version.text), kind, tuple(entry["ids"]), words))
        done = found.end()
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
                    "comment_id": _thread_id(thread),
                    "author": (post.get("author") or {}).get("displayName"),
                    "time": post.get("createTime"),
                    "attached_to": html.unescape(thread.get("plainTextQuote") or thread.get("summaryText") or "") or None,  # Google gives it as HTML
                }
                spots.append({**spot, **describe_spot(content, start, end)})
    return spots


def read_google_doc(doc_id: str, tab_id: str | None, nn_gdocs: list[str], run: Runner) -> dict[str, Any]:
    done = run_reader([*nn_gdocs, "read", doc_id, "--include-closed", "--pending_suggestions", "mark", *(["--tab", tab_id] if tab_id else [])], run, text=True)
    try:
        doc = json.loads(done.stdout) if done.returncode == 0 else None
    except json.JSONDecodeError:
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("text"), str):
        raise CitationCheckError(f"nn-gdocs read failed with exit code {done.returncode}: {' '.join((done.stderr or done.stdout).split())[:400]}")
    return doc


def _thread_id(thread: dict[str, Any]) -> str | None:
    return thread.get("commentId") or thread.get("suggestionId")


def search_deleted_threads(doc: dict[str, Any], doc_id: str, quote: str, link: str, copies_dir: Path) -> Findings:
    """Search the copies that dead_thread_sweep saved of threads that are no longer in the doc, each thread in its newest copy only."""
    findings = Findings()
    seen = {_thread_id(thread) for thread in [*(doc.get("comments") or []), *(doc.get("suggestion_threads") or [])]}
    for path in sorted((copies_dir / doc_id).glob("*.json"), reverse=True):  # the names are the times they were saved
        try:
            threads = [item["thread"] for item in json.loads(path.read_text(encoding="utf-8"))["threads"] if item["id"] not in seen]
            spots = search_comments({"comments": threads}, quote, link)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            findings.unread.append(f"the copy of deleted threads {path}: {' '.join(str(error).split()) or type(error).__name__}")
            continue
        seen.update(_thread_id(thread) for thread in threads)
        findings.spots.extend({**spot, "deleted_thread_copy": str(path)} for spot in spots)
    findings.count = len(findings.spots)
    return findings


def search_google_doc(doc_id: str, quote: str, nn_gdocs: list[str], run: Runner, copies_dir: Path) -> Findings:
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
    in_copies = search_deleted_threads(first, doc_id, quote, link, copies_dir)
    findings.count += in_copies.count
    findings.spots.extend(in_copies.spots)
    findings.unread.extend(in_copies.unread)
    return findings


# --- The command ---


@dataclass(frozen=True)
class SearchOptions:
    """What the caller asked for beside the source and the quote."""

    commit: str | None = None  # for a file
    since: date | None = None  # for sessions
    only_user: bool = False  # for sessions


def search_source(
    source: str, quote: str, options: SearchOptions, nn_gdocs: Sequence[str] | None, folders: SessionFolders, run: Runner, copies_dir: Path
) -> Findings:
    path = Path(source).expanduser()
    google_doc = DOC_URL_RE.match(source)
    is_github = GITHUB_URL_RE.match(source) is not None
    is_link = google_doc or is_github
    is_file = not is_link and (options.commit is not None or path.is_file())
    is_session = not is_link and not is_file and (SESSION_ID_RE.fullmatch(source) or AGENT_NAME_RE.fullmatch(source))
    if options.commit is not None and is_link:
        raise CitationCheckError("--commit works only with a file; leave it out for a link")
    if options.commit is not None and not options.commit.strip():  # git would read the file as it is staged
        raise CitationCheckError("--commit is empty; give a commit, or leave it out")
    if (options.since or options.only_user) and not is_session:
        raise CitationCheckError("--since and --only_user work only with a session ID or an agent's name; leave them out")
    if google_doc:
        account = os.environ.get("NN_GDOCS_ACCOUNT", "claude")
        return search_google_doc(google_doc[1], quote, list(nn_gdocs or [resolve_nn_gdocs_bin(), "--account", account]), run, copies_dir)
    if is_github:
        return search_github(source, quote, run)
    if is_file:
        return search_file(path, quote, options.commit, run)
    if is_session:
        return search_sessions(source, quote, options.since, options.only_user, folders)
    if re.match(r"\w+://", source):
        raise CitationCheckError("citation_check can't search this kind of link, only a link to a Google Doc or to GitHub; look at the page yourself")
    if path.is_dir():
        raise CitationCheckError(f"{path} is a folder; give one file")
    raise CitationCheckError(f"there is no file {path.absolute()}. Give a file's path, a link to a Google Doc or to GitHub, a session ID or an agent's name")


def check_citation(
    source: str,
    quote: str,
    *,
    commit: str | None = None,
    since: date | None = None,
    only_user: bool = False,
    nn_gdocs: Sequence[str] | None = None,
    session_folders: SessionFolders | None = None,
    run: Runner = subprocess.run,
    deleted_threads_dir: Path = DEFAULT_COPIES_DIR,
) -> dict[str, Any]:
    """Whether source contains the quote, and where. The result's output_state is found, not_found or error."""
    output: dict[str, Any] = {"output_state": "error", "source": source, "quote": quote, "spots": [], "more_spots": 0, "reasons": [], "warnings": []}
    try:
        options = SearchOptions(commit, since, only_user)
        findings = search_source(source, quote, options, nn_gdocs, session_folders or SessionFolders(), run, deleted_threads_dir)
    except Exception as error:  # noqa: BLE001 - an error must never look like a no
        output["reasons"].append(" ".join(str(error).split()) or type(error).__name__)
        return output
    output.update(spots=findings.spots[:MAX_SPOTS], more_spots=max(0, findings.count - MAX_SPOTS))
    if findings.spots:
        output["output_state"] = "found"
        output["warnings"].extend(f"the list of spots may be incomplete, because a part couldn't be read: {part}" for part in findings.unread)
        if any(spot.get("pasted") for spot in output["spots"]):
            output["warnings"].append("The user pasted the words of each spot that has pasted, so someone else may have written them.")
    elif findings.unread:
        output["reasons"].extend(f"the quote isn't in what was read, but a part couldn't be read: {part}" for part in findings.unread)
    else:
        output["output_state"] = "not_found"
        left_out = [*([f"messages from before {since}"] if since else []), *(["messages that the user didn't write"] if only_user else [])]
        searched = f"The source, without {' and '.join(left_out)}," if left_out else "The source"
        output["reasons"].append(f"{searched} doesn't contain these words now.")
        if only_user:
            output["reasons"].append(
                "So this citation doesn't show that the user said them. Check first that you copied the words exactly. If you did, and the user may have said them "
                "to nn-leader in the last few minutes, run the same command again for up to 5 minutes, because nn-leader's chat record is about a minute behind. "
                "If they still aren't there, ask whoever gave you the citation for a better one. Until you have one, act as if the user hadn't said it. "
                "Don't drop --only_user or --since to find them: older words, or an agent's, don't count."
            )
        else:
            output["reasons"].append("Look at it yourself before you rely on the citation.")
        if DOC_URL_RE.match(source):
            output["reasons"].append(
                "The tool can't see a doc's footnotes. It sees a smart chip (a person, date or file) as <chip: WORDS>, so write it like that in a quote that goes over one."
            )
            if not deleted_threads_dir.is_dir():
                output["reasons"].append(
                    "Comment threads that NN has deleted from the doc were not searched, because this machine has no copies of them. ned-box has them: "
                    "run the same command there before you take this as a no."
                )
        if GITHUB_URL_RE.match(source):
            output["reasons"].append(
                "On GitHub the tool searches only what the link names: a pull request's or issue's title, description, comments and reviews, "
                "or one comment, review or commit message. It doesn't search a pull request's changed files or the messages of its commits."
            )
        if findings.is_session:
            output["reasons"].append(
                "In a session the tool doesn't search the user's answers to the question tool, their reasons for rejecting a tool call, "
                "what the agent sent with SendMessage, the names of slash commands, or messages that the session never read."
            )
        if findings.if_accepted:
            output["if_accepted"] = findings.if_accepted[:MAX_SPOTS]
            output["reasons"].append("It would contain them if the pending suggestions listed in if_accepted were accepted.")
    return output


USER_WORDS_HELP = r"""to check that the user said something:
  In a chat: SOURCE is the agent whose chat it was, usually nn-leader. Add --only_user and --since DATE. A spot marked
    pasted doesn't count, because the user copied those words from somewhere else.
  In a comment on a Google Doc: SOURCE is the doc's link, without --only_user and --since. The spot must have a
    comment_id, and its author must be the user's own account. On ned-box, the tool also searches the copies of threads
    that NN has deleted from the doc since; such a spot counts too, and its deleted_thread_copy names the copy.
  In a Google Doc's text, such as after "Answer:": this tool can't tell who typed it. On ned-box, list the reports of
    what the user typed there. They are in nn-leader's chat record, as output of nn-gdocs human-edits-watch, and this
    command leaves out reports that somebody only quoted in a message. Put the doc's ID in place of DOC_ID:
      grep -hF '\"kind\": \"answer\"' ~/.local/state/nn-agents/mac-transcripts/*nn-leader*/*.jsonl | jq -cR '
        fromjson?
        | (select(.type == "user") | .message.content[]? | select(.type == "tool_result") | .content | (.[]?.text, strings)),
          (select(.origin.kind? == "task-notification") | .message.content),
          (.attachment | select(.type? == "queued_command" and .origin.kind? == "task-notification") | .prompt),
          (.attachment | select(.type? == "edited_text_file" and (.filename | strings | test("/tasks/[^/]+[.]output$"))) | .snippet)
        | strings | split("\n")[] | capture("(?<report>[{]\"kind\": \"answer\".*[}])").report | fromjson?
        | select(.document_id == "DOC_ID")'
    The words count only if a report has them as its answer, without the tag coalesced_with_agent_edit, which means that
    an agent may have typed them. If the user changed the answer later, only the newest report counts. No report comes
    when the user deletes an answer, so if the words are no longer in the doc, ask nn-leader. If item_title is null, or
    that item of the doc has more than one question, the report doesn't say which question was answered: compare its time
    with the doc, or ask nn-leader.
  By accepting a suggestion in a Google Doc: there are no words to quote, so this tool can't check it. Ask for the doc
    and the suggestion's ID, and look on ned-box who accepted it. Put them in place of DOC_ID and SUGGESTION_ID, and your
    nn-gdocs account (claude, codex or agy) in place of ACCOUNT:
      (~/.local/share/nn-gdocs-venv/bin/nn-gdocs --account ACCOUNT read DOC_ID --include-closed | jq '.suggestion_threads[]'
       cat ~/.local/state/nn-agents/deleted_threads/DOC_ID/*.json 2>/dev/null | jq '.threads[].thread') | jq -c '
        select(.suggestionId == "SUGGESTION_ID")
        | (.replies // []) as $replies
        | ($replies | map(select(.suggestionAction | IN("ACCEPT", "REJECT"))) | max_by(.createTime)) as $decision
        | {status, summaryText, decided_by: $decision.author.displayName, decided_at: $decision.createTime,
           replies: [$replies[] | select((.content // "") != "") | {author: .author.displayName, createTime, updateTime, content}]}'
    The second line reads the copies of suggestions that NN has deleted from the doc since. It counts as the user's yes only
    if status is ACCEPTED and decided_by is the user's own account, and only to the text of that suggestion. The user's own
    words in replies can limit the yes or take it back. If summaryText is cut short, read the whole text in the doc. If
    it isn't there, or was edited after the user accepted it, ask nn-leader what the user saw.
  nn-leader's chat record is about a minute behind, so if the words or the report aren't there yet, look again for up to
  5 minutes. The words, or the accepted suggestion, must clearly cover what you are about to do. If you find neither, or
  what you find doesn't cover it, you have no approval: ask nn-leader."""


def build_citation_check_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=CITATION_CHECK_TOOL_NAME,
        prog=CITATION_CHECK_COMMAND,
        description="Exit 0 if the source contains the quote, 1 if it doesn't, 2 if the tool could not tell. Prints where, as JSON.",
        epilog=USER_WORDS_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "source", metavar="SOURCE", help="a file's path, a link to a Google Doc or to GitHub, a session ID, or a named agent's name for all its sessions"
    )
    parser.add_argument(
        "--quote",
        required=True,
        metavar="TEXT",
        help='the exact words to look for; "-" reads them from stdin, as in --quote - < FILE, so that the shell can\'t change a $ or a backtick',
    )
    parser.add_argument("--commit", metavar="HASH", help="read the file as it was at this commit, not as it is on disk")
    parser.add_argument("--since", metavar="DATE", type=date.fromisoformat, help="leave out messages from before this day, such as 2026-12-20 (Pacific time)")
    parser.add_argument("--only_user", action="store_true", help="in a session, search only what the user wrote")
    return parser


def run_citation_check_cli(
    argv: Sequence[str] | None = None,
    *,
    nn_gdocs: Sequence[str] | None = None,
    session_folders: SessionFolders | None = None,
    run: Runner = subprocess.run,
    deleted_threads_dir: Path = DEFAULT_COPIES_DIR,
) -> int:
    args = build_citation_check_parser().parse_args(argv)
    try:
        quote = sys.stdin.read() if args.quote == "-" else args.quote
        output = check_citation(
            args.source,
            quote,
            commit=args.commit,
            since=args.since,
            only_user=args.only_user,
            nn_gdocs=nn_gdocs,
            session_folders=session_folders,
            run=run,
            deleted_threads_dir=deleted_threads_dir,
        )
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
