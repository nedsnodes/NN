"""Which pages are kept by another program than Google Docs. nn-gdocs doesn't change the Google Docs of these pages, and says which command changes the page.

The list is read anew at each call, because a page can get onto it while the MCP server runs. No program writes the Google Doc of a page that is
frozen, so nn-gdocs takes the text of such a doc from the page's file.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import sys
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn_gdocs.doc_body_elements__common import _flatten_tabs
from nn_gdocs.doc_paragraph_marks__common import fence_after
from nn_gdocs.doc_text_index import _build_char_index_map_with_links
from nn_gdocs.nn_gdocs_errors import FileHomeRefusedError

PAGES_KEPT_ELSEWHERE = Path.home() / ".config" / "nn-agents" / "pages_kept_elsewhere.json"
PAGE_FOLDERS = (Path.home() / "NN-pages", Path.home() / "NN-closed-pages")
_KEPT_UP_TO_DATE, _FROZEN = "kept_up_to_date", "frozen"


class PageListError(RuntimeError):
    """A list of the pages whose docs nn-gdocs doesn't change can't be used, so nobody can tell whether a doc is on it (exit 2)."""


@dataclass(frozen=True)
class PageKeptElsewhere:
    title: str
    change_command: str  # with the title in it
    is_frozen: bool  # no program writes the Google Doc any more

    @property
    def why_doc_stays(self) -> str:
        return (
            f"the page {self.title!r} is kept by another program than Google Docs, so a change or a comment made in this Google Doc would not reach it. "
            f"Change the page with this command: {self.change_command}"
        )


def read_pages_kept_elsewhere() -> dict[str, PageKeptElsewhere]:
    """These pages, each by its doc's ID. Without the file there are none."""
    try:
        found = json.loads(PAGES_KEPT_ELSEWHERE.read_text(encoding="utf-8"))
        command, pages = found["change_command"], found["pages"]
        if not isinstance(command, str) or not all(isinstance(page["doc_id"], str) for page in pages.values()):
            raise TypeError("change_command and each doc_id must be texts")
        if unknown := [title for title, page in pages.items() if page["google_doc"] not in (_KEPT_UP_TO_DATE, _FROZEN)]:
            raise ValueError(f"google_doc must be {_KEPT_UP_TO_DATE} or {_FROZEN}, and isn't for {unknown[0]!r}")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        why = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
        raise PageListError(
            f"The list of the pages that are kept elsewhere, {PAGES_KEPT_ELSEWHERE}, can't be used ({why}). Tell docs_manager, whose program writes it"
        ) from exc
    return {
        page["doc_id"]: PageKeptElsewhere(title, command.replace("TITLE", shlex.quote(title)), page["google_doc"] == _FROZEN) for title, page in pages.items()
    }


def is_kept_elsewhere(doc_id: str) -> bool:
    """For what doesn't change the doc: there, a list that can't be used counts as empty."""
    try:
        return doc_id in read_pages_kept_elsewhere()
    except PageListError:
        return False


def refuse_if_kept_elsewhere(doc_id: str) -> None:
    """Refuse what is refused only for these docs, such as a comment or another title."""
    if page := read_pages_kept_elsewhere().get(doc_id):
        raise FileHomeRefusedError(f"Nothing was changed in {doc_id}: {page.why_doc_stays}")


def kept_elsewhere_warnings() -> list[str]:
    """The warning for a command that goes on although the list can't be used."""
    try:
        read_pages_kept_elsewhere()
    except PageListError as exc:
        return [f"{exc}. Until then, nn-gdocs changes no doc's text, and what it reads of a page that is kept elsewhere can be out of date."]
    return []


@dataclass(frozen=True)
class FrozenPage:
    path: Path
    markdown: str  # the file without its first line, which says what the file is

    @property
    def written_at(self) -> datetime:
        return datetime.fromtimestamp(self.path.stat().st_mtime, UTC)

    @property
    def header(self) -> str:
        """What stands above the first line ---."""
        rule = re.search(r"^---[ \t]*$", self.markdown, re.MULTILINE)
        return self.markdown[: rule.start()] if rule else ""

    @property
    def links(self) -> list[dict[str, str]]:
        return [{"text": link["words"], "url": link["address"]} for link in _LINK_RE.finditer(self.markdown)]

    @property
    def revision_id(self) -> str:
        return f"file_{hashlib.sha256(self.markdown.encode()).hexdigest()[:32]}"


def _find_file(title: str) -> Path | None:
    return next((path for folder in PAGE_FOLDERS if (path := folder / f"{title}.md").is_file()), None)


def _frozen_pages() -> dict[str, PageKeptElsewhere]:
    """By doc ID. A list that can't be used counts as empty, because reading goes on."""
    try:
        return {doc_id: page for doc_id, page in read_pages_kept_elsewhere().items() if page.is_frozen}
    except PageListError:
        return {}


def read_frozen_page(doc_id: str) -> FrozenPage | None:
    """The page's file, if the doc is frozen. Without the file, that is an error: the old text in Google is never given in its place."""
    page = _frozen_pages().get(doc_id)
    if not page:
        return None
    path = _find_file(page.title)
    if not path:
        raise RuntimeError(
            f"The text of the page {page.title!r} is in its file, {page.title}.md, and that is in none of {', '.join(map(str, PAGE_FOLDERS))}. "
            "The Google Doc's text is out of date, so it isn't given instead. Tell docs_manager"
        )
    return FrozenPage(path, path.read_text(encoding="utf-8").partition("\n")[2].lstrip("\n"))


def text_from(doc_id: str) -> dict[str, str]:
    """The field of a result that says which file gave the text of a frozen doc; no field for any other doc."""
    page = read_frozen_page(doc_id)
    return {"text_from": str(page.path)} if page else {}


def refuse_if_frozen(doc_id: str) -> None:
    if (page := read_pages_kept_elsewhere().get(doc_id)) and page.is_frozen:
        raise FileHomeRefusedError(f"No draft was saved of {doc_id}: {page.why_doc_stays}")


def leave_out_frozen(files: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """The files of a folder whose text in Google counts, and the warnings that go with a look at all of them."""
    frozen = _frozen_pages()
    titles = [file["name"] for file in files if file["id"] in frozen]
    left_out = (
        [
            f"Left out, because their text is in files and the Google Docs are out of date: {', '.join(titles)}. Their files are in {' and '.join(map(str, PAGE_FOLDERS))}."
        ]
        if titles
        else []
    )
    return [file for file in files if file["id"] not in frozen], [*left_out, *kept_elsewhere_warnings()]


def with_times_of_files(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The files of a folder, in which a frozen doc was modified when its page's file was last written, if that is later."""
    paths = {doc_id: path for doc_id, page in _frozen_pages().items() if (path := _find_file(page.title))}

    def time_of(file: dict[str, Any]) -> dict[str, str]:
        if not (path := paths.get(file["id"])) or "modifiedTime" not in file:
            return {}
        written = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        return {"modifiedTime": as_time_of_Google(written)} if written > datetime.fromisoformat(file["modifiedTime"]) else {}

    return [{**file, **time_of(file)} for file in files] if paths else files


def as_time_of_Google(time: datetime) -> str:
    return time.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def old_versions_warnings(doc_id: str) -> list[str]:
    """What the old versions in Google lack of a frozen doc."""
    if not (page := _frozen_pages().get(doc_id)):
        return []
    path = _find_file(page.title) or PAGE_FOLDERS[0] / f"{page.title}.md"
    return [f"Google has no later versions of the page {page.title!r}: they are in the Git history of {path.parent}, in the file {path.name}."]


def with_text_of_file(raw: dict[str, Any]) -> dict[str, Any]:
    """A documents.get result with the words of the page's file in one tab, if the doc is frozen. Only for reading: its indexes aren't those of the doc."""
    page = read_frozen_page(str(raw.get("documentId")))
    if not page:
        return raw
    tabs = [tab["documentTab"] for tab in _flatten_tabs(raw.get("tabs") or [])]
    old_text = "\n".join(_build_char_index_map_with_links(tab.get("body", {}).get("content", []))[0] for tab in tabs)
    content: list[dict[str, Any]] = []
    index = 1
    for kind, words in _PlainText(old_text).paragraphs(page.markdown):
        end = index + len(words.encode("utf-16-le")) // 2 + 1
        element = {"horizontalRule": {}} if kind == "rule" else {"textRun": {"content": f"{words}\n"}}
        paragraph = {"elements": [{"startIndex": index, "endIndex": end, **element}], "paragraphStyle": {"namedStyleType": kind}}
        content.append({"startIndex": index, "endIndex": end, "paragraph": paragraph})
        index = end
    about_tab = (raw.get("tabs") or [{}])[0].get("tabProperties", {})
    return {**raw, "revisionId": page.revision_id, "tabs": [{"tabProperties": about_tab, "documentTab": {"body": {"content": content}}}]}


_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(?P<words>.+?)(?<!`)\1(?!`)")
_LINK_RE = re.compile(r"(?<!\[)\[(?P<words>(?:[^\[\]]|\[[^\[\]]*\])+)\]\((?P<address>(?:https?:|mailto:|#)(?:[^()\s]|\([^()\s]*\))*)\)")
_TITLE_RE = re.compile(r"\[\[(?P<words>[^\[\]]+)\]\]")
_EMPHASIS_RE = re.compile(r"(?<![\w*])(\*{1,3})(?=[^\s*])(?P<words>.+?)(?<=[^\s*])\1(?![\w*])")
_MARKS_IN_LINE = (_LINK_RE, _TITLE_RE, _EMPHASIS_RE, _EMPHASIS_RE)  # twice, for italic words in bold ones
_LINE_MARK_RE = re.compile(r"\s*(?:(?P<heading>#{1,6})|[-*]|\d+[.)]) +(?=\S)")
_LINE_BELOW_HEAD_RE = re.compile(r"\|(?:\s*:?-+:?\s*\|)+\s*")
_TITLE_BESIDE_LINK_RE = re.compile(r"(?<=\S) \(\[\[[^\[\]]+\]\]\)")  # the page that a link leads to, if its words aren't the title
_CODE_PLACE = "\ue000"
_BAR_RE = re.compile(r"(?<!\\)\|")


class _PlainText:
    """Takes the marks out of Markdown, so that it has the words that a Google Doc of it has in its text.

    The file doesn't show whether a mark was typed, as in a prompt, or stands for a look, such as bold. The old text in Google does: marks that stand
    there too, around the same words, were typed, and stay.
    """

    def __init__(self, old_text: str) -> None:
        self._typed = {found[0] for mark in (_CODE_RE, *_MARKS_IN_LINE) for found in mark.finditer(old_text)}
        self._old_lines = {line.strip() for line in old_text.split("\n")}

    def paragraphs(self, markdown: str) -> Iterator[tuple[str, str]]:
        """The style and the words of each paragraph. Each cell of a table has its own. Left out are empty lines, and the owner, who is only in Drive."""
        lines = markdown.split("\n")
        fence: str | None = None
        in_table = False
        for n, line in enumerate(lines):
            was_open, fence = fence, fence_after(line, fence)
            in_table = line.startswith("|") and not fence and (in_table or bool(_LINE_BELOW_HEAD_RE.fullmatch("".join(lines[n + 1 : n + 2]))))
            if was_open or fence:
                yield "NORMAL_TEXT", line
            elif in_table and not _LINE_BELOW_HEAD_RE.fullmatch(line):
                for cell in _BAR_RE.split(line.strip())[1:-1]:
                    yield from (("NORMAL_TEXT", self._words(part.strip().replace("\\|", "|"))) for part in cell.split("<br>"))
            elif line.strip() == "---":
                yield "rule", ""
            elif line.strip() and not in_table and not (n == 0 and line.startswith("Owner: ")):
                mark = _LINE_MARK_RE.match(line)
                words = self._words(line[mark.end() :] if mark else line)
                is_typed = mark is not None and f"{mark[0]}{words}".strip() in self._old_lines
                kind = f"HEADING_{len(mark['heading'])}" if mark and mark["heading"] and not is_typed else "NORMAL_TEXT"
                yield kind, f"{mark[0]}{words}" if mark and is_typed else words

    def _words(self, line: str) -> str:
        """Without any marks, if the old text has this paragraph so, and else with the marks that were typed somewhere in it."""
        for form in (line, _TITLE_BESIDE_LINK_RE.sub("", line)):
            if (words := self._without_marks(form, typed=frozenset())).strip() in self._old_lines:
                return words
        return self._without_marks(line, typed=self._typed)

    @staticmethod
    def _without_marks(line: str, *, typed: Collection[str]) -> str:
        codes: list[str] = []

        def put_aside(code: re.Match[str]) -> str:
            words = code["words"]
            codes.append(code[0] if code[0] in typed else words[1:-1] if words.startswith(" `") or words.endswith("` ") else words)
            return _CODE_PLACE

        line = _CODE_RE.sub(put_aside, line.replace("<strong>", "").replace("</strong>", ""))
        for mark in _MARKS_IN_LINE:
            line = mark.sub(lambda found: found[0] if found[0] in typed else found["words"], line)
        return re.sub(_CODE_PLACE, lambda _: codes.pop(0), line)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
