"""Turn a fetched page into plain text, and list its links."""

from __future__ import annotations

import re
import subprocess
import sys
from html.parser import HTMLParser
from urllib.parse import urljoin

from nn.tools.web_page_read.web_page_fetch__common import FetchedPage, PageRefused, PageUnreachable

PDF_READ_S = 60
LEFT_OUT = {"script", "style", "svg", "template", "annotation-xml"}
# Without a mark, 10 to the 6th would read 106.
MARKS = {"sup": "^", "sub": "_"}
NEW_LINE = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "title",
    "tr",
    "ul",
}
TEXT_TYPES = re.compile(r"text/.*|application/(.*\+)?(json|xml|yaml|x-yaml|javascript|x-ndjson|x-tex)")


class _PageText(HTMLParser):
    def __init__(self, address: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = address
        self.pieces: list[str] = []
        self.links: dict[str, str] = {}  # address -> its text
        self._left_out: list[str] = []
        self._pre = 0
        self._math = 0
        self._link: tuple[str, int] | None = None  # its address, and where its text starts in pieces

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in LEFT_OUT:
            self._left_out.append(tag)
        if self._left_out:
            return
        if tag in NEW_LINE:
            self.pieces.append("\n")
        self._pre += tag == "pre"
        self.pieces.append(MARKS.get(tag, ""))
        if tag == "math":
            if formula := dict(attrs).get("alttext"):  # the formula as TeX; the elements in it would give 12 for 1/2
                self.pieces.append(f" {formula} ")
                self._left_out.append(tag)
                return
            self._math += 1
        target = dict(attrs).get("href")
        if tag == "base" and target:
            self.base = urljoin(self.base, target)
        if tag == "a" and target:
            self._end_link()
            self._link = target, len(self.pieces)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in LEFT_OUT:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._left_out:
            del self._left_out[self._left_out.index(tag) :]
            return
        if self._left_out:
            return
        if tag == "a":
            self._end_link()
        if tag in ("td", "th"):
            self.pieces.append(" | ")
        if tag in NEW_LINE:
            self.pieces.append("\n")
        self._pre = max(0, self._pre - (tag == "pre"))
        self._math = max(0, self._math - (tag == "math"))

    def handle_data(self, data: str) -> None:
        if not self._left_out:
            self.pieces.append(data if self._pre else re.sub(r"\s+", " ", data))
            if self._math:
                self.pieces.append(" ")

    def _end_link(self) -> None:
        if self._link:
            target, start = self._link
            try:
                address = urljoin(self.base, target.strip())
            except ValueError:
                address = ""
            text = " ".join("".join(self.pieces[start:]).split())
            if address.startswith(("http://", "https://")) and not self.links.get(address):
                self.links[address] = text
            self._link = None


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n").replace("\xa0", " "))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _decode(page: FetchedPage) -> str:
    named = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?([\w-]+)", page.content[:4096], re.IGNORECASE)
    for charset in (page.charset, named and named[1].decode("ascii", "replace"), "utf-8"):
        if charset:
            try:
                return page.content.decode(charset, "replace")
            except LookupError:
                continue
    raise AssertionError("utf-8 is always known")


def is_pdf(page: FetchedPage) -> bool:
    return page.content_type == "application/pdf" or page.content.startswith(b"%PDF-")


def _read_pdf(page: FetchedPage) -> str:
    try:
        done = subprocess.run(["pdftotext", "-enc", "UTF-8", "-", "-"], input=page.content, capture_output=True, check=False, timeout=PDF_READ_S)
    except subprocess.TimeoutExpired:
        raise PageUnreachable(f"{page.address} is a PDF whose text couldn't be read in {PDF_READ_S} seconds.") from None
    if done.returncode != 0:
        raise PageRefused(f"{page.address} is a PDF that pdftotext can't read: {' '.join(done.stderr.decode('utf-8', 'replace').split())[:200]}")
    return done.stdout.decode("utf-8", "replace").replace("\f", "\n")


def read_page_text(page: FetchedPage, *, links_wanted: bool = False) -> tuple[str, dict[str, str]]:
    """The page's text, and its links as {address: text}. Raises PageRefused if it holds no text, unless its links are wanted and it has some."""
    links: dict[str, str] = {}
    if is_pdf(page):
        text = _read_pdf(page)
        why_empty = "is a PDF without text, probably scanned pictures"
    elif page.content_type in ("text/html", "application/xhtml+xml"):
        parser = _PageText(page.address)
        parser.feed(_decode(page))
        parser.close()
        text, links = "".join(parser.pieces), parser.links
        why_empty = "has no text of its own, probably because a program in it fetches the text, which this command doesn't run"
    elif TEXT_TYPES.fullmatch(page.content_type):
        text, why_empty = _decode(page), "is empty"
    else:
        raise PageRefused(f"{page.address} is {page.content_type}, not a page, a PDF or plain text.")
    text = _tidy(text)
    if not text and not (links_wanted and links):
        raise PageRefused(f"{page.address} {why_empty}.")
    return text, links


if __name__ == "__main__":
    sys.stderr.write("web_page_read: Run the command instead: uv run python -m nn.tools.web_page_read --help\n")
    sys.exit(2)
