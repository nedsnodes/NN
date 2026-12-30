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
_CODE_RE = re.compile(r"(^```.*?^```[^\n]*$|(?<![`\\])`[^`\n]+`(?!`))", re.DOTALL | re.MULTILINE)
_NEEDLESS_ESCAPE_RE = re.compile(r"\\([_~`])")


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
    """The export writes naming\\_\\_AA, which a search for naming__AA would miss. Code has no escapes, so it stays as it is."""
    parts = _CODE_RE.split(markdown)
    return "".join(part if place % 2 else _NEEDLESS_ESCAPE_RE.sub(r"\1", part) for place, part in enumerate(parts))


def build_page_text(markdown: str, title: str, owner: str | None, titles: Mapping[str, str], readers: str = "") -> str:
    """readers: a sentence on who may read the page, if not everybody."""
    if owner:
        markdown = write_owner_line(markdown, owner)
    text = remove_needless_escapes(link_titles(markdown, titles))
    return f"{COPY_NOTICE.format(title=title, quoted_title=shlex.quote(title), readers=readers and ' ' + readers)}\n\n{text.strip()}\n"


def remove_copy_notice(page_text: str) -> str:
    return page_text.partition("\n\n")[2]


if __name__ == "__main__":
    sys.stderr.write("page_text: Run the package instead: uv run python -m nn.pinfo.docs_system.pages_folder_update\n")
    sys.exit(2)
