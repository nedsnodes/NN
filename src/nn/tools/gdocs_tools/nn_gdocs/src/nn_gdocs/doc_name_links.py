"""Find the names of NN docs and NN's glossary terms in new text, so that a write can link the names and show the terms in green.

A name is the exact title of a Google Doc in the NN folder. The titles come from one Drive listing, kept on disk for an hour.
The IDs of the folders below the NN folder are kept in the same way, in a file of their own, for the lookup of a doc by its title.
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
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from nn_gdocs.doc_body_elements__common import _has_deletion_marker, select_tab, utf16_len
from nn_gdocs.doc_header_lines__common import header_lines_in_text
from nn_gdocs.doc_paragraph_marks__common import fence_after
from nn_gdocs.doc_paragraph_place__common import EXACT_SOURCE_TITLE_ENDINGS, TextAround
from nn_gdocs.doc_text_index import SHORT_LINK_RE, build_char_index_map
from nn_gdocs.prepare_markdown_import__common import markdown_code_spans

KEPT_MAX_AGE = timedelta(hours=1)
_DOC_ADDRESS_START = "https://docs.google.com/document/d/"
_NOT_AFTER = r"(?<![\w/\\.\-#$@=~])"
_NOT_BEFORE = r"(?![\w/\\\-(=]|\.\w|\]\()"
_TERM_NOT_AFTER = r"(?<![\w/.\-#$])"
_TERM_NOT_BEFORE = r"(?![\w/\-]|[.@]\w)"
# In Markdown a term stays plain beside a backtick, and beside asterisks with a letter on their other side: backticks there would spoil either mark.
_TERM_NOT_AFTER_IN_MARKDOWN = _TERM_NOT_AFTER + r"(?<![`\\])(?<!\w\*)(?<!\w\*\*)(?<!\w\*\*\*)"
_TERM_NOT_BEFORE_IN_MARKDOWN = r"(?!`|\*+\w|\\?[\w/\-]|\\?[.@]\w)"
_MARKDOWN_HEADING_RE = re.compile(r"^ {0,3}#{1,6}[ \t].*$|^[^\n]*\S[^\n]*\n {0,3}(?:=+|-+)[ \t]*$", re.MULTILINE)
_BARE_URL_RE = re.compile(r"https?://[^\s|<>]+", re.IGNORECASE)
_TYPED_BOLD_RE = re.compile(r"\*\*(?![\s*])[^\n\x0b]*?(?<![\s*])\*\*")
_BACKTICK_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`)[^\n\x0b]*?(?<!`)\1(?!`)")
# In Markdown: [words], with the (address) or [reference] after them, and <address> or an HTML tag.
_MARKDOWN_BRACKETS_RE = re.compile(
    r"\[(?:[^\[\]\n]|\n(?!\s*\n)|\[[^\[\]\n]*\])*\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\[\]\n]*\])?"
    r"|<[^<>\n]*>"
)


_MARKDOWN_UNDERSCORE_BOLD_RE = re.compile(r"(?<![\w\\])__(?=[^\s_])[^\n]*?[^\s_]__(?!\w)")
# One word or a list such as "tester, #tester". No path or address, and no "tester.", whose period isn't part of a term.
_WORD_OR_LIST_RE = re.compile(r"[#$]?\w(?:[\w.-]*\w)?(?:,[ \t]*[#$]?\w(?:[\w.-]*\w)?)*")
_MARKDOWN_PARAGRAPH_RE = re.compile(r"(?:^[^\n]*\S[^\n]*(?:\n|\Z))+", re.MULTILINE)


@dataclass(frozen=True)
class InlineLinkSpan:
    """UTF-16 range and target URL of a link in new text."""

    utf16_start: int
    utf16_end: int
    url: str


@dataclass(frozen=True)
class NamesFound:
    """What a write does to the names and glossary terms in its new text."""

    links: list[InlineLinkSpan] = field(default_factory=list)
    green: list[tuple[int, int]] = field(default_factory=list)  # UTF-16 ranges
    clears_font: bool = False  # the text would take the font of a green term or of code, and must not
    keeps_font: list[tuple[int, int]] = field(default_factory=list)  # the UTF-16 ranges of its lines in or on a code fence, which stay code all the same

    def __bool__(self) -> bool:
        return bool(self.links or self.green or self.clears_font)


@dataclass(frozen=True)
class CodeFontVerdict:
    """What new text does with the monospaced font of whole lines that it replaces."""

    code_font: Literal["kept", "dropped"]
    new_text: str
    fence: str | None = None  # the code fence of the new text that is open where a change puts its part of it
    line_start: int = 0  # the doc index of the line whose words these are:
    in_doubt: bool = True  # whether the caller has to know that the font is kept
    staying: tuple[tuple[int, int, bool], ...] = ()  # the doc ranges of the words of that line that stay and lose the font, and whether they have a link

    def warning(self, account: str, doc_id: str, tab_id: str | None, write_mode: str, *, dry_run: bool) -> str:
        start = next((line for line in self.new_text.split("\n") if line.strip()), "")
        start = f"{start[:40]}..." if len(start) > 40 else start
        is_suggested = write_mode == "SUGGEST" and not dry_run
        command = f"nn-gdocs --account {account}"
        doc_and_tab = f"{doc_id} --tab {tab_id}" if tab_id else doc_id
        apply = f"doc_change_list_apply {doc_and_tab} --mode {write_mode.lower()}"
        take_back = (
            f"take back each of its suggestions, whose IDs {command} read {doc_and_tab} --pending_suggestions mark lists under suggestions: {command} delete-suggestion {doc_id} --suggestion-id SUGGESTION-ID. "
            "But if any of them also holds other changes, leave them all as they are, and stop here"
        )
        fence = "~~~" if "```" in self.new_text else "```"  # one that no line of the new text closes
        lines = "\\nNEW-LINES" if self.code_font == "kept" else f"\\n{fence}\\nNEW-LINES\\n{fence}"
        write_anew = (
            f"run {command} {apply} --changes - with this list as its input: "
            f'[{{"op": "replace", "find": "OLD-LINES\\n", "text": ""}}, {{"op": "insert_after", "find": "WORDS-ABOVE", "text": "{lines}", "ends_list": true}}]. '
            "OLD-LINES are these lines as the doc has them now, and WORDS-ABOVE the last words that stand above them, enough of them to stand only "
            'there in the doc. If OLD-LINES end the doc, find "\\nOLD-LINES". Run it with --dry-run first, and without it only if both changes are would_apply: '
            "one of them alone would delete the lines or leave them there twice. But if an open comment stands on OLD-LINES, leave them as they are: "
            "it would lose its words."
        )
        if self.code_font == "kept":
            first = f"- If it isn't code, first {take_back}. Then OLD-LINES below are the lines that it was to replace.\n" if is_suggested else ""
            return (
                f"The new text that starts with {start!r} has the code font of the lines that it replaced.\n"
                "- If it is code, do nothing.\n"
                "- If it isn't code, but the last words above it have a monospaced font too, leave it as it is: nn-gdocs can't give it the ordinary font there. "
                "The lines below are for text with ordinary words right above it.\n"
                f"{first}- If it isn't code, give it the ordinary font: {write_anew}"
            )
        keep_it = (
            f"run {command} {apply} --changes - with this list as its input, and not a draft: "
            f'[{{"op": "replace", "find": "OLD-LINES", "text": "{fence}\\nNEW-LINES\\n{fence}"}}]. '
            "OLD-LINES are the lines to replace, as the doc has them now. The new text keeps their font then. "
            "But if an open comment stands on OLD-LINES, leave them as they are: it would lose its words.\n"
        )
        way_back = (
            f"- If it is code, {keep_it}"
            if dry_run
            else f"- If it is code, {take_back}. Then {keep_it}"
            if is_suggested
            else "- If it is code, the font is gone, and nn-gdocs can't set one. To have at least its - and # stay as typed and no name in it "
            f"become a link, {write_anew}\n"
        )
        return (
            f"The new text that starts with {start!r} doesn't have the code font of the lines that it replaced, "
            "except between lines of ```, because a line of it is now a list item or a heading.\n"
            "- If it is no code, do nothing.\n"
            f"{way_back}"
            "- From now on, send code between lines of ```: it keeps the font of the lines that it replaces."
        )


# Given the plain text of a write, the links typed in it and the numbers of its lines that will be in a heading or title, says what to do with its names.
NameFinder = Callable[[str, list[InlineLinkSpan], Collection[int]], NamesFound]


def find_no_names(_text: str, _typed_links: list[InlineLinkSpan], _headings: Collection[int]) -> NamesFound:
    """The NameFinder for text whose names and terms stay plain."""
    return NamesFound()


def state_folder() -> Path:
    return Path.home() / ".local" / "state" / "nn-gdocs"


def write_state_json(path: Path, value: Any) -> None:
    """Replace the file in one step, so that nobody ever reads half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as new_file:
        json.dump(value, new_file, ensure_ascii=False)
    Path(new_file.name).replace(path)


def _kept_titles_path(folder_id: str) -> Path:
    return state_folder() / "doc-titles" / f"{folder_id}.json"


def _read_kept(path: Path, key: str, is_usable: Callable[[Any], bool], *, any_age: bool = False) -> Any:
    """The value kept at ``path``, or None if there is none that can be used or, without ``any_age``, if it is older than an hour."""
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError):
        kept = json.loads(path.read_text(encoding="utf-8"))
        is_fresh = timedelta(0) <= datetime.now(UTC) - datetime.fromisoformat(kept["saved_at"]) <= KEPT_MAX_AGE
        if (is_fresh or any_age) and is_usable(kept[key]):
            return kept[key]
    return None


def _keep(path: Path, key: str, value: Any) -> None:
    write_state_json(path, {"saved_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), key: value})


def _load_kept(path: Path, key: str, is_usable: Callable[[Any], bool], load: Callable[[], Any]) -> Any:
    """The value kept at ``path``, or else a newly loaded one, which is then kept for an hour."""
    value = _read_kept(path, key, is_usable)
    if value is None:
        value = load()
        _keep(path, key, value)
    return value


def _are_titles(docs: Any) -> bool:
    return all(isinstance(title, str) for title in docs.values())


def load_doc_titles(folder_id: str, list_doc_titles: Callable[[], dict[str, str]]) -> dict[str, str]:
    """The title of each Google Doc in the folder, by doc ID."""
    titles: dict[str, str] = _load_kept(_kept_titles_path(folder_id), "docs", _are_titles, list_doc_titles)
    return titles


def guess_doc_id_of_title(folder_id: str, title: str) -> str | None:
    """The ID of the only doc with this title in the kept list, however old that is. It may be wrong by now."""
    docs: dict[str, str] = _read_kept(_kept_titles_path(folder_id), "docs", _are_titles, any_age=True) or {}
    ids = [doc_id for doc_id, kept_title in docs.items() if kept_title == title]
    return ids[0] if len(ids) == 1 else None


def load_folder_ids(folder_id: str, wanted: set[str], list_folder_ids: Callable[[], set[str]]) -> set[str]:
    """The IDs of the folder and of all folders below it: those kept for an hour, or newly listed ones if none are kept or one of ``wanted`` isn't among them."""
    path = state_folder() / "folder-ids" / f"{folder_id}.json"
    kept = _read_kept(path, "folders", lambda ids: isinstance(ids, list) and all(isinstance(i, str) for i in ids))
    if kept is not None and wanted <= set(kept):
        return set(kept)
    folder_ids = list_folder_ids()
    _keep(path, "folders", sorted(folder_ids))
    return folder_ids


def load_glossary_terms(glossary_id: str, read_glossary: Callable[[], dict[str, Any]]) -> list[str]:
    """The terms of the glossary, whose raw doc ``read_glossary`` gives."""
    path = state_folder() / "glossary-terms" / f"{glossary_id}.json"
    terms: list[str] = _load_kept(
        path, "terms", lambda kept: isinstance(kept, list) and all(isinstance(t, str) and t for t in kept), lambda: glossary_terms(read_glossary())
    )
    return terms


def glossary_terms(raw_glossary: dict[str, Any]) -> list[str]:
    """The comma-separated terms in the first column of each table in the glossary's first tab, as they read with its suggestions accepted."""
    doc_tab, _ = select_tab(raw_glossary)
    terms: set[str] = set()
    for element in doc_tab.get("body", {}).get("content", []):
        table = element.get("table") or {}
        for row in table.get("tableRows", [])[1:]:
            first_cell = (row.get("tableCells") or [{}])[0]
            if any(_has_deletion_marker(part) for part in (table, row, first_cell)):
                continue
            cell, *_ = build_char_index_map(first_cell.get("content", []))
            terms.update(term.strip() for term in re.split(r"[,\n\x0b]", cell))
    return sorted(terms - {""})


def delete_kept_titles(folder_id: str) -> None:
    """Make the next write list the folder again, because a title in it has changed."""
    with contextlib.suppress(OSError):
        _kept_titles_path(folder_id).unlink(missing_ok=True)


_NOTHING_AROUND = TextAround()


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


def _fenced_ranges(text: str, fence: str | None) -> list[tuple[int, int]]:
    """The UTF-16 ranges of the lines in or on a code fence."""
    ranges: list[tuple[int, int]] = []
    offset = 0
    for line in text.split("\n"):
        was_open, fence = fence, fence_after(line, fence)
        end = offset + utf16_len(line)
        if was_open is not None or fence is not None:
            ranges.append((offset, end))
        offset = end + 1
    return ranges


def _paragraphs_with_lone_backtick(markdown: str) -> Iterator[tuple[int, int]]:
    """The paragraphs with a backtick that has no partner on its line: backticks added there could pair with it."""
    code = _code_spans(markdown, TextAround())
    for paragraph in _MARKDOWN_PARAGRAPH_RE.finditer(markdown):
        if any(not _overlaps_any(at, at + 1, code) for at in (paragraph.start() + tick.start() for tick in re.finditer("`", paragraph[0]))):
            yield paragraph.span()


def _parts_outside(text: str, spans: list[tuple[int, int]]) -> list[str]:
    """The parts of the text that are in none of the spans, which may overlap or lie partly outside it."""
    parts, at = [], 0
    for start, end in [*sorted(spans), (len(text), len(text))]:
        if start > at:
            parts.append(text[at:start])
        at = max(at, end)
    return parts


def _overlaps_any(start: int, end: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start < span_end and span_start < end for span_start, span_end in spans)


def _spelled(name: str, *, markdown: bool) -> str:
    """A pattern for the name; in Markdown, a punctuation mark in it may have a backslash before it."""
    return "".join(("" if c.isalnum() or c.isspace() or not markdown else r"\\?") + re.escape(c) for c in name)


def _longest_first(names: Iterable[str], *, markdown: bool) -> str:
    return "|".join(_spelled(name, markdown=markdown) for name in sorted(names, key=len, reverse=True))


def _without_backslashes(markdown: str) -> str:
    return re.sub(r"\\(\W|_)", r"\1", markdown)


def _may_be_title(text: str) -> bool:
    return "_" in text or text.startswith("NN ")


def _address(doc_id: str) -> str:
    return f"{_DOC_ADDRESS_START}{doc_id}/edit"


class DocNameLinker:
    """Finds the names of NN docs and the glossary terms in the new text that one command writes to one doc.

    The titles and the terms are each loaded at most once, and only when some text could hold one. ``warnings`` then says what went wrong.
    ``load_terms`` gives the terms of one of the ``glossaries``, by its doc ID. Without glossaries no term gets a color.
    """

    def __init__(
        self,
        load_titles: Callable[[], dict[str, str]] | None,
        *,
        doc_id: str | None,
        doc_title: str,
        load_terms: Callable[[str], list[str]] | None = None,
        glossaries: Collection[str] = (),
        forget_titles: Callable[[], None] | None = None,
    ) -> None:
        self.warnings: list[str] = []
        self._doc_id = doc_id
        self._doc_title = doc_title
        self._load_titles = load_titles
        self._forget_titles = forget_titles  # makes the next load list the folder again; None once that was done
        is_left_alone = doc_title.strip().endswith(EXACT_SOURCE_TITLE_ENDINGS)
        self._warns_of_stars = not is_left_alone  # they are meant in a file's exact source
        self._links_names = load_titles is not None and not is_left_alone
        self._load_terms = None if is_left_alone or not glossaries else load_terms
        self._glossaries = glossaries
        self.load_error: str | None = None

    @functools.cached_property
    def _doc_ids_by_any_title(self) -> dict[str, list[str]]:
        assert self._load_titles is not None
        try:
            titles = self._load_titles()
        except Exception as exc:  # noqa: BLE001 - a missing link is no reason to lose the caller's write
            self.load_error = f"the list of titles couldn't be loaded ({type(exc).__name__}: {' '.join(str(exc).split())})"
            self.warnings.append(f"The names of NN docs in the new text were not made links, because {self.load_error}.")
            return {}
        by_title: dict[str, list[str]] = {}
        for doc_id, title in titles.items():
            by_title.setdefault(title, []).append(doc_id)
        return by_title

    @functools.cached_property
    def _doc_ids_by_title(self) -> dict[str, list[str]]:
        """Only the titles that become links by themselves."""
        return {title: doc_ids for title, doc_ids in self._doc_ids_by_any_title.items() if _may_be_title(title)}

    def _name_pattern(self, *, markdown: bool) -> re.Pattern[str] | None:
        """Matches any title, the longest first. In Markdown, a punctuation mark in it may have a backslash before it."""
        titles = self._doc_ids_by_title
        return re.compile(f"{_NOT_AFTER}(?:{_longest_first(titles, markdown=markdown)}){_NOT_BEFORE}") if titles else None

    @functools.cached_property
    def _terms(self) -> frozenset[str]:
        if self._load_terms is None:
            return frozenset()
        terms: set[str] = set()
        for glossary in self._glossaries:
            try:
                terms.update(self._load_terms(glossary))
            except Exception as exc:  # noqa: BLE001 - a missing color is no reason to lose the caller's write
                why = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
                self.warnings.append(
                    f"The glossary {glossary} couldn't be read ({why}), so its terms in the new text may not be green, and text put beside a green term may "
                    "look like code. Leave the text as it is; if the next writes warn too, check that you can read the doc with this ID, which "
                    "glossary_id or more_glossary_ids in nn-agents.json names."
                )
        return frozenset(terms)

    def _term_pattern(self, text: str, code: list[tuple[int, int]], *, markdown: bool = False) -> re.Pattern[str] | None:
        """Matches any glossary term, the longest first; None if the text outside ``code`` can't hold one."""
        if self._load_terms is None or not any(c.isalpha() for part in _parts_outside(text, code) for c in part) or not self._terms:
            return None
        not_after, not_before = (_TERM_NOT_AFTER_IN_MARKDOWN, _TERM_NOT_BEFORE_IN_MARKDOWN) if markdown else (_TERM_NOT_AFTER, _TERM_NOT_BEFORE)
        return re.compile(f"{not_after}(?:{_longest_first(self._terms, markdown=markdown)}){not_before}")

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

    def knows_doc(self, doc_id: str) -> bool:
        """Whether the doc is in the NN folder. Raises ValueError if the titles can't be loaded."""
        try:
            return self._load_titles is not None and doc_id in self._load_titles()
        except Exception as exc:
            raise ValueError(f"The list of the NN folder's docs couldn't be loaded ({type(exc).__name__}: {' '.join(str(exc).split())}). Try again.") from exc

    def writing_guide(self) -> str | None:
        """What to tell the maker of this doc: the address of SUBTYPE_writing__runbook, for a title that ends in __SUBTYPE. None without such a guide or without the titles."""
        subtype = self._doc_title.rpartition("__")[2] if "__" in self._doc_title else ""
        if not subtype or self._load_titles is None or self.load_error:
            return None
        with contextlib.suppress(Exception):  # a missing hint is no reason to lose the new doc
            guides = [doc_id for doc_id, title in self._load_titles().items() if title == f"{subtype}_writing__runbook"]
            return f"Guide for this kind of page: {_address(guides[0])}. Compare your page with it before the cold read." if guides else None
        return None

    def is_short_link(self, words: str, url: str) -> bool:
        """Whether [[WORDS]] stands for exactly this link, so that a read may leave out the address."""
        if self._load_titles is None or not _may_be_title(words) or not url.startswith(_DOC_ADDRESS_START) or not SHORT_LINK_RE.fullmatch(f"[[{words}]]"):
            return False
        return [_address(doc_id) for doc_id in self._doc_ids_by_title.get(words, [])] == [url]

    def _find_doc_ids(self, title: str) -> list[str]:
        """The docs with that title. The kept list may be out of date, so unless exactly one doc has it, the folder is listed again, once."""
        doc_ids = self._doc_ids_by_title.get(title, [])
        if len(doc_ids) != 1 and not self.load_error and self._forget_titles:
            self._forget_titles()
            self._forget_titles = None
            del self._doc_ids_by_any_title, self._doc_ids_by_title
            doc_ids = self._doc_ids_by_title.get(title, [])
        return doc_ids

    def write_out_short_links(self, text: str, *, markdown: bool = False, replaced: str = "", around: TextAround = _NOTHING_AROUND) -> str:
        """The new text with each [[TITLE]] as [TITLE](address); in Markdown for Drive, code stays as it is.

        Raises ValueError if the titles can't be loaded or not exactly one doc has that title, because the brackets would then land in the doc.
        Brackets stay if the replaced text of the doc has them too, as many times, or if they are wholly in code, given what the text lands in.
        All new text that isn't a comment comes through here, so this also warns of ** that agents take for bold. Drive makes real bold of it.
        """
        may_have_stars = "**" in text and not markdown and self._warns_of_stars
        if not may_have_stars and not SHORT_LINK_RE.search(text):
            return text
        code = markdown_code_spans(text) if markdown else _code_spans(text, around)
        in_code_font = around.is_code and not self.takes_green(around)
        if may_have_stars and not in_code_font:
            self._warn_of_stars(text, code)

        def as_link(match: re.Match[str]) -> str:
            title = _without_backslashes(match[1]) if markdown else match[1]
            is_in_code = in_code_font or _overlaps_any(*match.span(), code)
            if not _may_be_title(title):
                if self._links_names and not is_in_code and text != replaced:
                    self._warn_of_title_without_link(match[0], title)
                return match[0]
            if markdown and is_in_code:
                return match[0]
            if self._load_titles is None:
                self._warn_once(
                    f"{match[0]} stays as typed, because no NN folder is set (NN_GDOCS_DEFAULT_FOLDER, or folder_id in ~/.config/nn-agents/nn-agents.json), so the titles of NN docs aren't known. If it came from a read, "
                    "the link is lost: put it back by replacing these characters with [TITLE](ADDRESS)."
                )
                return match[0]
            doc_ids = self._find_doc_ids(title)
            if self.load_error:
                raise ValueError(f"The text was not written, because {match[0]} may stand for a link to an NN doc, and {self.load_error}. Try again.")
            if len(doc_ids) == 1:
                return f"[{match[1]}]({_address(doc_ids[0])})"
            found = f"{len(doc_ids)} docs in the NN folder have" if doc_ids else "no doc in the NN folder has"
            is_code = in_code_font or any(start <= match.start() and match.end() <= end for start, end in code)
            if is_code or text.count(match[0]) <= replaced.count(match[0]):
                self._warn_once(f"{match[0]} stays as typed, because {found} that title. For a link, write [WORDS](ADDRESS).")
                return match[0]
            raise ValueError(
                f"The text was not written, because {found} the title in {match[0]}. For a link, write [WORDS](ADDRESS); for plain text, leave out the brackets."
            )

        return SHORT_LINK_RE.sub(as_link, text)

    def _warn_of_stars(self, text: str, code: list[tuple[int, int]]) -> None:
        without_code = text
        for start, end in code:
            without_code = without_code[:start] + "x" * (end - start) + without_code[end:]
        bold = [text[m.start() : m.end()] for m in _TYPED_BOLD_RE.finditer(without_code) if any(c.isalnum() for c in m[0])]
        if bold:
            first = bold[0] if len(bold[0]) <= 60 else f"{bold[0][:57]}..."
            more = f" and {len(bold) - 1} more like it" if len(bold) > 1 else ""
            self._warn_once(
                f"The stars in {first!r}{more} go into the doc as characters, not as bold: nn-gdocs can't make bold. "
                "Leave them out, or take them out if the text is written already, unless they are meant."
            )

    def _warn_of_title_without_link(self, typed: str, title: str) -> None:
        """Say so when [[WORDS]] was meant as a link, but isn't one for a title such as AGENTS. The kept list is good enough here."""
        doc_ids = self._doc_ids_by_any_title.get(title, [])
        if len(doc_ids) == 1:
            self._warn_once(
                f"{typed} stays as typed, although a doc has that title: double square brackets make a link only if the title holds an underscore "
                f"or starts with NN and a space. For a link, write [{title}]({_address(doc_ids[0])}) in their place."
            )

    def _may_link(self, text: str, code: list[tuple[int, int]]) -> bool:
        """Whether the text outside ``code``, whose spans are in order, could hold a name, so that the titles are worth loading."""
        if not self._links_names:
            return False
        return any("_" in part or "NN " in part for part in _parts_outside(text, code))

    def at(self, around: TextAround) -> NameFinder:
        """The NameFinder for text that lands at one place in the doc."""
        return functools.partial(self._find_names, around)

    def without_links_at(self, around: TextAround) -> NameFinder:
        """The NameFinder for text whose names stay plain, because its link is being taken off; its terms are still green."""
        return functools.partial(self._find_names, around, links_names=False)

    def takes_green(self, around: TextAround) -> bool:
        """Whether text there would take the font of a green term, rather than of code, which has the same one."""
        if not around.green_run:  # an empty paragraph, such as a new cell below a green one, shows no term to tell
            return around.green_run is not None and bool(self._terms)
        return all(part in self._terms for part in re.split(r",\s*", around.green_run))

    def takes_code_font(self, around: TextAround) -> bool:
        """Whether text there would take the font of code, or stands in one of Google's code blocks."""
        return around.is_code and not self.takes_green(around)

    def without_code_font(self, around: TextAround) -> TextAround:
        """The same place, for text that counts as ordinary text and must not take the font of code there, but for its lines in a code fence."""
        return replace(around, is_code=False, drops_font=True) if self.takes_code_font(around) else around

    def _find_names(
        self, around: TextAround, text: str, typed_links: list[InlineLinkSpan], in_headings: Collection[int], *, links_names: bool = True
    ) -> NamesFound:
        takes_green = self.takes_green(around)
        if around.is_code and not takes_green:
            return NamesFound()
        code = _code_spans(text, around)
        whole = around.before + text + around.after
        shift = len(around.before)
        plain = [*code, *((m.start() - shift, m.end() - shift) for regex in (_BARE_URL_RE, SHORT_LINK_RE) for m in regex.finditer(whole))]
        typed = [(link.utf16_start, link.utf16_end) for link in typed_links]

        def matches(pattern: re.Pattern[str] | None, plain: list[tuple[int, int]], links: list[tuple[int, int]]) -> Iterator[tuple[int, int, str]]:
            """The UTF-16 range of each match that is wholly in the new text and touches nothing that stays as it is."""
            for match in pattern.finditer(whole, shift) if pattern else ():
                start, end = match.start() - shift, match.end() - shift
                utf16_start = utf16_len(text[:start])
                utf16_end = utf16_start + utf16_len(match[0])
                if end <= len(text) and not _overlaps_any(start, end, plain) and not _overlaps_any(utf16_start, utf16_end, links):
                    yield utf16_start, utf16_end, match[0]

        names = matches(self._name_pattern(markdown=False) if links_names and self._may_link(text, code) else None, plain, typed)
        links = [InlineLinkSpan(start, end, url) for start, end, title in names if (url := self._url_of(title))]
        is_word_or_list = _WORD_OR_LIST_RE.fullmatch(text) is not None
        if takes_green and around.replaces_green_run and is_word_or_list and not links and not typed and not in_headings:
            return NamesFound()
        plain += self._lines_without_color(text, around, in_headings)
        terms = matches(self._term_pattern(text, plain), plain, [*typed, *((link.utf16_start, link.utf16_end) for link in links)])
        return NamesFound(
            links, [(start, end) for start, end, _ in terms], takes_green or around.drops_font, _fenced_ranges(text, around.fence) if around.drops_font else []
        )

    @staticmethod
    def _lines_without_color(text: str, around: TextAround, in_headings: Collection[int]) -> Iterator[tuple[int, int]]:
        """The headings, titles and header lines of the new text."""
        lines = text.split("\n")
        header: Collection[int] = ()
        if around.is_whole_text:
            header = header_lines_in_text(lines)
        elif around.in_header:
            header = {*header_lines_in_text(lines, in_header=True), *([0] if around.before or len(lines) == 1 else [])}
        offset = 0
        for n, line in enumerate(lines):
            if n in header or n in in_headings:
                yield offset, offset + len(line)
            offset += len(line) + 1

    def link_names_in_markdown(self, markdown: str) -> str:
        """The Markdown with each name written as a link, for Drive to import."""
        code = markdown_code_spans(markdown)
        pattern = self._name_pattern(markdown=True) if self._may_link(markdown, code) else None
        if pattern is None:
            return markdown
        taken = [*code, *(m.span() for regex in (_MARKDOWN_BRACKETS_RE, _BARE_URL_RE, SHORT_LINK_RE) for m in regex.finditer(markdown))]

        def as_link(match: re.Match[str]) -> str:
            typed = match[0]
            title = typed if typed in self._doc_ids_by_title else _without_backslashes(typed)
            url = None if _overlaps_any(*match.span(), taken) else self._url_of(title)
            return f"[{typed}]({url})" if url else typed

        return pattern.sub(as_link, markdown)

    def color_terms_in_markdown(self, markdown: str) -> str:
        """The Markdown with backticks around each glossary term, which Drive imports as green text. Names must be links already."""
        code = markdown_code_spans(markdown)
        regexes = (_MARKDOWN_BRACKETS_RE, _BARE_URL_RE, SHORT_LINK_RE, _MARKDOWN_HEADING_RE, _MARKDOWN_UNDERSCORE_BOLD_RE)
        header = self._lines_without_color(markdown, TextAround(is_whole_text=True), ())
        taken = [*header, *code, *_paragraphs_with_lone_backtick(markdown), *(m.span() for regex in regexes for m in regex.finditer(markdown))]
        pattern = self._term_pattern(markdown, taken, markdown=True)
        if pattern is None:
            return markdown
        return pattern.sub(lambda m: m[0] if _overlaps_any(*m.span(), taken) else f"`{_without_backslashes(m[0])}`", markdown)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
