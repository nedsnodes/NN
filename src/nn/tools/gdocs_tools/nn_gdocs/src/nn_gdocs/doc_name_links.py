"""Find the names of NN docs in new text, so that a write can link each one to its doc.

A name is the exact title of a Google Doc in the NN folder. The titles come from one Drive listing, kept on disk for an hour.
Names in code, paths and links stay plain text; tools__contract, section 2, has the rules.
[[TITLE]] is the short form of the same link: a read shows it, and in new text it is a link that was typed on purpose.
"""

from __future__ import annotations

import contextlib
import functools
import json
import re
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn_gdocs.doc_text_index import SHORT_LINK_RE, TextAround, fence_after, utf16_len

KEPT_TITLES_MAX_AGE = timedelta(hours=1)
# Many of these docs hold a file's exact source, or belong to one agent that rewrites them often.
_TITLE_ENDINGS_WITHOUT_LINKS = ("__prompt", "__instructions", "__handoff")
_DOC_ADDRESS_START = "https://docs.google.com/document/d/"
_NOT_AFTER = r"(?<![\w/\\.\-#$@=~])"
_NOT_BEFORE = r"(?![\w/\\\-(=]|\.\w|\]\()"
_BARE_URL_RE = re.compile(r"https?://[^\s|<>]+")
_BACKTICK_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`)[^\n\x0b]*?(?<!`)\1(?!`)")
# In Markdown: [words], with the (address) or [reference] after them, and <address> or an HTML tag.
_MARKDOWN_BRACKETS_RE = re.compile(
    r"\[(?:[^\[\]\n]|\n(?!\s*\n)|\[[^\[\]\n]*\])*\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\[\]\n]*\])?"
    r"|<[^<>\n]*>"
)


@dataclass(frozen=True)
class InlineLinkSpan:
    """UTF-16 range and target URL of a link in new text."""

    utf16_start: int
    utf16_end: int
    url: str


# Given the plain text of a write and the links typed in it, returns the links for the names in it.
NameFinder = Callable[[str, list[InlineLinkSpan]], list[InlineLinkSpan]]


def find_no_names(_text: str, _typed_links: list[InlineLinkSpan]) -> list[InlineLinkSpan]:
    """The NameFinder for text whose names stay plain."""
    return []


def _kept_titles_path(folder_id: str) -> Path:
    return Path.home() / ".local" / "state" / "nn-gdocs" / "doc-titles" / f"{folder_id}.json"


def _read_kept_titles(path: Path) -> dict[str, str] | None:
    """The kept titles by doc ID, or None if there are none that can be used."""
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        docs = kept["docs"]
        is_fresh = timedelta(0) <= datetime.now(UTC) - datetime.fromisoformat(kept["saved_at"]) <= KEPT_TITLES_MAX_AGE
        return docs if is_fresh and all(isinstance(title, str) for title in docs.values()) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def load_doc_titles(folder_id: str, list_doc_titles: Callable[[], dict[str, str]]) -> dict[str, str]:
    """The title of each Google Doc in the folder, by doc ID: the kept ones, or else a new listing, which is then kept."""
    path = _kept_titles_path(folder_id)
    kept = _read_kept_titles(path)
    if kept is not None:
        return kept
    docs = list_doc_titles()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as new_file:
        json.dump({"saved_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "docs": docs}, new_file, ensure_ascii=False)
    Path(new_file.name).replace(path)
    return docs


def delete_kept_titles(folder_id: str) -> None:
    """Make the next write list the folder again, because a title in it has changed."""
    with contextlib.suppress(OSError):
        _kept_titles_path(folder_id).unlink(missing_ok=True)


def _code_spans(text: str, around: TextAround) -> list[tuple[int, int]]:
    """The parts of ``text`` that are code: lines in or on a code fence, and text between backticks on one line."""
    spans: list[tuple[int, int]] = []
    fence, offset = around.fence, 0
    lines = text.split("\n")
    for n, line in enumerate(lines):
        was_open, fence = fence, fence_after(line, fence)
        if was_open is not None or fence is not None:
            spans.append((offset, offset + len(line)))
        else:
            before = around.before if n == 0 else ""
            after = around.after if n == len(lines) - 1 else ""
            shift = offset - len(before)
            for match in _BACKTICK_SPAN_RE.finditer(before + line + after):
                start, end = max(0, match.start() + shift), min(len(text), match.end() + shift)
                if start < end:
                    spans.append((start, end))
        offset += len(line) + 1
    return spans


def _overlaps_any(start: int, end: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start < span_end and span_start < end for span_start, span_end in spans)


def _may_be_title(text: str) -> bool:
    return "_" in text or text.startswith("NN ")


def _address(doc_id: str) -> str:
    return f"{_DOC_ADDRESS_START}{doc_id}/edit"


class DocNameLinker:
    """Finds the names of NN docs in the new text that one command writes to one doc.

    The titles are loaded at most once, and only when some text could hold a name. ``warnings`` then says what went wrong.
    """

    def __init__(self, load_titles: Callable[[], dict[str, str]] | None, *, doc_id: str | None, doc_title: str) -> None:
        self.warnings: list[str] = []
        self._doc_id = doc_id
        self._doc_title = doc_title
        self._load_titles = load_titles
        self._links_names = load_titles is not None and not doc_title.strip().endswith(_TITLE_ENDINGS_WITHOUT_LINKS)
        self._load_error: str | None = None

    @functools.cached_property
    def _doc_ids_by_title(self) -> dict[str, list[str]]:
        assert self._load_titles is not None
        try:
            titles = self._load_titles()
        except Exception as exc:  # noqa: BLE001 - a missing link is no reason to lose the caller's write
            self._load_error = f"the list of titles couldn't be loaded ({type(exc).__name__}: {' '.join(str(exc).split())})"
            self.warnings.append(f"The names of NN docs in the new text were not made links, because {self._load_error}.")
            return {}
        by_title: dict[str, list[str]] = {}
        for doc_id, title in titles.items():
            if _may_be_title(title):
                by_title.setdefault(title, []).append(doc_id)
        return by_title

    def _name_pattern(self, *, markdown: bool) -> re.Pattern[str] | None:
        """Matches any title, the longest first. In Markdown, a punctuation mark in it may have a backslash before it."""
        titles = sorted(self._doc_ids_by_title, key=len, reverse=True)
        if not titles:
            return None
        spelled = ["".join(("" if c.isalnum() or c.isspace() else r"\\?") + re.escape(c) for c in t) if markdown else re.escape(t) for t in titles]
        return re.compile(f"{_NOT_AFTER}(?:{'|'.join(spelled)}){_NOT_BEFORE}")

    def _url_of(self, title: str) -> str | None:
        """The address a name links to, or None if it stays plain: the doc's own title, or one that several docs share."""
        doc_ids = self._doc_ids_by_title[title]
        if title == self._doc_title or self._doc_id in doc_ids:
            return None
        if len(doc_ids) > 1:
            warning = (
                f"{title!r} was not made a link, because {len(doc_ids)} docs in the NN folder have that title: "
                f"{', '.join(sorted(doc_ids))}. To link it, run nn-gdocs edit-link with the address of the doc you mean."
            )
            self._warn_once(warning)
            return None
        return _address(doc_ids[0])

    def _warn_once(self, warning: str) -> None:
        if warning not in self.warnings:
            self.warnings.append(warning)

    def is_short_link(self, words: str, url: str) -> bool:
        """Whether [[WORDS]] stands for exactly this link, so that a read may leave out the address."""
        if self._load_titles is None or not _may_be_title(words) or not url.startswith(_DOC_ADDRESS_START) or not SHORT_LINK_RE.fullmatch(f"[[{words}]]"):
            return False
        return [_address(doc_id) for doc_id in self._doc_ids_by_title.get(words, [])] == [url]

    def write_out_short_links(self, text: str, *, markdown: bool = False) -> str:
        """The new text with each [[TITLE]] as [TITLE](address); in Markdown for Drive, code stays as it is.

        Raises ValueError if the titles can't be loaded, because the brackets would then land in the doc.
        """
        if not SHORT_LINK_RE.search(text):
            return text
        code = _code_spans(text, TextAround()) if markdown else []

        def as_link(match: re.Match[str]) -> str:
            title = re.sub(r"\\(\W|_)", r"\1", match[1]) if markdown else match[1]
            if not _may_be_title(title) or _overlaps_any(*match.span(), code):
                return match[0]
            if self._load_titles is None:
                self._warn_once(
                    f"{match[0]} stays as typed, because no NN folder is set (NN_GDOCS_DEFAULT_FOLDER, or folder_id in ~/.config/nn-agents/nn-agents.json), so the titles of NN docs aren't known. If it came from a read, "
                    "the link is lost: put it back by replacing these characters with [TITLE](ADDRESS)."
                )
                return match[0]
            doc_ids = self._doc_ids_by_title.get(title, [])
            if self._load_error:
                raise ValueError(f"The text was not written, because {match[0]} may stand for a link to an NN doc, and {self._load_error}. Try again.")
            if len(doc_ids) == 1:
                return f"[{match[1]}]({_address(doc_ids[0])})"
            found = f"{len(doc_ids)} docs in the NN folder have" if doc_ids else "no doc in the NN folder has"
            self._warn_once(f"{match[0]} stays as typed, because {found} that title. For a link, write [WORDS](ADDRESS).")
            return match[0]

        return SHORT_LINK_RE.sub(as_link, text)

    def _may_link(self, text: str, code: list[tuple[int, int]]) -> bool:
        """Whether the text outside ``code``, whose spans are in order, could hold a name, so that the titles are worth loading."""
        if not self._links_names:
            return False
        starts, ends = [0, *(end for _, end in code)], [*(start for start, _ in code), len(text)]
        return any("_" in text[start:end] or "NN " in text[start:end] for start, end in zip(starts, ends, strict=True) if start < end)

    def at(self, around: TextAround) -> NameFinder:
        """The NameFinder for text that lands at one place in the doc."""
        return functools.partial(self._find_names, around)

    def _find_names(self, around: TextAround, text: str, typed_links: list[InlineLinkSpan]) -> list[InlineLinkSpan]:
        code = _code_spans(text, around)
        pattern = self._name_pattern(markdown=False) if not around.is_code and self._may_link(text, code) else None
        if pattern is None:
            return []
        typed = [(link.utf16_start, link.utf16_end) for link in typed_links]
        found: list[InlineLinkSpan] = []
        shift = len(around.before)
        whole = around.before + text + around.after
        plain = [*code, *((m.start() - shift, m.end() - shift) for regex in (_BARE_URL_RE, SHORT_LINK_RE) for m in regex.finditer(whole))]
        for match in pattern.finditer(whole, shift):
            start, end = match.start() - shift, match.end() - shift
            utf16_start = utf16_len(text[:start])
            utf16_end = utf16_start + utf16_len(match[0])
            if end > len(text) or _overlaps_any(start, end, plain) or _overlaps_any(utf16_start, utf16_end, typed):
                continue
            url = self._url_of(match[0])
            if url:
                found.append(InlineLinkSpan(utf16_start, utf16_end, url))
        return found

    def link_names_in_markdown(self, markdown: str) -> str:
        """The Markdown with each name written as a link, for Drive to import."""
        code = _code_spans(markdown, TextAround())
        pattern = self._name_pattern(markdown=True) if self._may_link(markdown, code) else None
        if pattern is None:
            return markdown
        taken = [*code, *(m.span() for regex in (_MARKDOWN_BRACKETS_RE, _BARE_URL_RE, SHORT_LINK_RE) for m in regex.finditer(markdown))]

        def as_link(match: re.Match[str]) -> str:
            typed = match[0]
            title = typed if typed in self._doc_ids_by_title else re.sub(r"\\(\W|_)", r"\1", typed)
            url = None if _overlaps_any(*match.span(), taken) else self._url_of(title)
            return f"[{typed}]({url})" if url else typed

        return pattern.sub(as_link, markdown)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
