"""Turn nn-gdocs' Markdown export of an NN page into the text of its file in ~/NN-pages."""

from __future__ import annotations

import re
import shlex
import sys
from collections.abc import Mapping

from nn.pinfo.docs_system.docs_export.docs_export import DOC_URL_RE, INLINE_LINK_RE, unwrap_google_redirect, write_owner_line

COPY_NOTICE = (
    "(A copy of the Google Doc {title}. Never edit this file: change the doc, for example with nn-gdocs doc_change_list_apply {quoted_title} --changes FILE. "
    "Changes made with nn-gdocs on ned-box show here within seconds, others after about 3 minutes.{readers})"
)
HOME_NOTICE = (
    "(The home of the page {title} is this file. Never edit it by hand: change it with uv run --project ~/NN python -m nn.pinfo.docs_system.page_change {quoted_title} "
    "--changes FILE. Its Google Doc is a copy, which gets each change within a few minutes.{readers})"
)
SERVER_NOTICE = (
    "(The home of the page {title} is the page server. This file is a copy of its version {version}, and gets each change within seconds. Never edit it: "
    "change the page with {change_command}. A cold read still reads the Google Doc, which gets each change up to some minutes later: look there before you start one{readers})"
)
_SERVER_VERSION_RE = re.compile(r"\(The home of the page .* is the page server\. This file is a copy of its version (\d+), ")
# Read from left to right, so that each part is taken for what it is: a backslash before a backtick starts no code, and one in code is no escape.
_ESCAPE_RE = re.compile(
    r"""
    ^(?P<fence>`{3,})[^`\n]*\n.*?^(?P=fence)`*[ ]*$   # a code block
    | \\(?P<mark>[!-/:-@\[-`{-~])                     # an escape
    | (?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`)  # a code span
    | (?<=[^\\]\])\((?:[^()\s]|\([^()\s]*\))*\)            # a link's address
    """,
    re.DOTALL | re.MULTILINE | re.VERBOSE,
)


def find_linked_doc(address: str) -> str | None:
    """The ID of the Google Doc that a link's address in the export leads to."""
    doc = DOC_URL_RE.search(unwrap_google_redirect(address).replace("\\_", "_"))
    return doc[1] if doc else None


def list_linked_docs(markdown: str) -> list[str]:
    return sorted({doc_id for link in INLINE_LINK_RE.finditer(markdown) if (doc_id := find_linked_doc(link[2]))})


def link_titles(markdown: str, titles: Mapping[str, str]) -> str:
    """Write a link to an NN page as [[TITLE]], after its words if they aren't the title. titles: by doc ID. Other links stay as they are."""

    def rewrite(link: re.Match[str]) -> str:
        words = link[1]
        title = titles.get(find_linked_doc(link[2]) or "")
        if title is None:
            return link[0]
        plain_words = re.sub(r"\\(.)|[*`]", r"\1", words).strip()
        return f"[[{title}]]" if plain_words == title else f"{words} ([[{title}]])"

    return INLINE_LINK_RE.sub(rewrite, markdown)


def remove_needless_escapes(markdown: str) -> str:
    """The export writes naming\\_\\_AA and 2\\> FILE. A search would miss the first, and a copied command would write no file with the second.
    Code and links' addresses have no escapes, so they stay as they are, and a table row keeps those of its bars, which would end the cell."""

    def rewrite(part: re.Match[str]) -> str:
        mark = part["mark"]
        if mark is None or (mark == "|" and markdown.startswith("|", markdown.rfind("\n", 0, part.start()) + 1)):
            return part[0]
        return mark

    return _ESCAPE_RE.sub(rewrite, markdown)


def build_page_text(markdown: str, title: str, owner: str | None, titles: Mapping[str, str], readers: str = "") -> str:
    """readers: a sentence on who may read the page, if not everybody."""
    if owner:
        markdown = write_owner_line(markdown, owner)
    text = remove_needless_escapes(link_titles(markdown, titles))
    return f"{COPY_NOTICE.format(title=title, quoted_title=shlex.quote(title), readers=readers and ' ' + readers)}\n\n{text.strip()}\n"


def build_home_notice(title: str, readers: str = "") -> str:
    """The first line of a page whose home is its file. readers: as in build_page_text."""
    return HOME_NOTICE.format(title=title, quoted_title=shlex.quote(title), readers=readers and " " + readers)


def build_server_notice(title: str, version: int, change_command: str, readers: str = "") -> str:
    """The first line of a page whose home is the page server. readers: as in build_page_text."""
    return SERVER_NOTICE.format(title=title, version=version, change_command=change_command, readers=f". {readers}" if readers else "")


def read_server_version(page_text: str) -> int | None:
    """Which version on the page server this copy has, or None if its first line doesn't say."""
    found = _SERVER_VERSION_RE.match(page_text)
    return int(found[1]) if found else None


def is_home_file(page_text: str) -> bool:
    """Whether the page's home isn't its Google Doc any more, as its first line says."""
    return page_text.startswith("(The home of the page ")


def remove_copy_notice(page_text: str) -> str:
    """The page without its first line, which one of the notices is."""
    return page_text.partition("\n\n")[2]


if __name__ == "__main__":
    sys.stderr.write("page_text: Run the package instead: uv run python -m nn.pinfo.docs_system.pages_folder_update\n")
    sys.exit(2)
