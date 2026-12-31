"""Take from one version of a doc what human-edits-watch compares: its answers, suggestions, comments and text."""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

from nn_gdocs.doc_body_elements__common import _has_insertion_marker, select_tab
from nn_gdocs.doc_header_edit import without_notified_entry
from nn_gdocs.doc_header_lines__common import header_lines_in_text
from nn_gdocs.render_doc_read__common import render_document_markdown

_ITEM_TITLE_PREFIX_RE = re.compile(r"^(?:Task|Question|Suggestion)\s*:", re.IGNORECASE)
_ALL_YES_PREFIX_RE = re.compile(r"^(?:All yes\s*:|To accept every recommendation below)", re.IGNORECASE)
_ANSWER_LINE_RE = re.compile(r"^Answer\s*:(.*)$", re.IGNORECASE | re.DOTALL)
_HEADING_STYLES = frozenset({"TITLE", "HEADING_1", "HEADING_2", "HEADING_3", "HEADING_4", "HEADING_5", "HEADING_6"})


@dataclass(frozen=True)
class AnswerEntry:
    key: str
    index: int
    item_title: str | None
    text: str
    item_number: int  # among the items with the same title
    number_in_item: int  # of its Answer: line, empty ones included
    line_above: str = ""  # the nearest one in the item that is neither the title nor an Answer: line
    item_sha: str = ""  # of the item's lines without its title and the words of its answers; empty if it has no other text


@dataclass(frozen=True)
class SavedAnswers:
    """The answers of an earlier read, from the state file."""

    answers: list[AnswerEntry]
    item_titles: list[str]


@dataclass(frozen=True)
class SuggestionSnapshot:
    suggestion_id: str
    deleted_text: str
    inserted_text: str
    author: dict[str, Any] = field(compare=False)  # a suggestion restored from the state file doesn't have it


@dataclass(frozen=True)
class SuggestionReply:
    suggestion_id: str
    reply_id: str
    quote: str
    content: str
    author: dict[str, Any]
    modified_time: str


@dataclass(frozen=True)
class CommentReply:
    reply_id: str
    content: str
    action: str | None
    author: dict[str, Any]
    modified_time: str


@dataclass(frozen=True)
class DocSnapshot:
    document_id: str
    revision_id: str | None
    text_sha: str
    suggestions_sha: str
    comments_sha: str
    answers: list[AnswerEntry]
    non_answer_lines: list[str]
    item_blocks: list[tuple[str, str]]
    full_accepted_text: str
    suggestions_by_id: dict[str, SuggestionSnapshot]
    suggestion_replies: list[SuggestionReply]

    @property
    def item_titles(self) -> list[str]:
        """The title of each item, also of those without an answer."""
        return [title for title, _ in self.item_blocks]


def _sha256_canonical(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _join_over_suggested_breaks(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The elements, with each paragraph whose line break is only suggested as the start of the next one, as it reads without the suggestion."""
    joined: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []  # the runs of such paragraphs
    for el in content:
        if "paragraph" not in el:
            joined.append(el)
            continue
        runs = held + (el["paragraph"].get("elements") or [])
        held = []
        last = runs[-1].get("textRun", {}) if runs else {}
        if last.get("suggestedInsertionIds") and last.get("content", "").endswith("\n"):
            held = runs
        else:
            joined.append({**el, "paragraph": {**el["paragraph"], "elements": runs}})
    return joined


def _paragraph_accepted_text_and_bold(paragraph: dict[str, Any]) -> tuple[str, bool, bool]:
    """Return ``(accepted_text, is_all_bold, has_hr)`` for a Docs API paragraph."""
    elements = paragraph.get("elements") or []
    has_hr = any("horizontalRule" in element for element in elements)
    text = ""
    bold: set[bool] = set()  # of the runs with words
    for element in elements:
        run = element.get("textRun") or {}
        if run.get("suggestedInsertionIds"):
            continue
        # Convert Google Docs Shift+Enter vertical tabs to newlines inside the same paragraph.
        run_text = (run.get("content") or "").replace("\u000b", "\n")
        text += run_text
        if run_text.strip():
            style = run.get("textStyle") or {}
            bold.add(bool(style.get("bold")))
    return text.rstrip("\n"), bold == {True}, has_hr


def _cell_text(cell: dict[str, Any]) -> str:
    elements = _join_over_suggested_breaks(cell.get("content", []))
    texts = [_paragraph_accepted_text_and_bold(el["paragraph"])[0].strip() for el in elements if "paragraph" in el]
    return " ".join(filter(None, texts))


def _list_table_lines(table: dict[str, Any]) -> list[str]:
    """One line for each row that has words, without rows and cells that are only suggested."""
    if _has_insertion_marker(table):
        return []
    lines: list[str] = []
    for row in table.get("tableRows", []):
        if not _has_insertion_marker(row):
            cells = [_cell_text(cell) for cell in row.get("tableCells", []) if not _has_insertion_marker(cell)]
            lines.append(" | ".join(cells).strip())
    return list(filter(None, lines))


def read_comment_quote(comment: dict[str, Any]) -> str:
    """The words that a Drive comment is on, as they read in the doc. Drive gives them as HTML, with &#39; for an apostrophe."""
    quoted = comment.get("quotedFileContent") or {}
    return html.unescape(str(quoted.get("value") or ""))


def list_comment_replies(comment: dict[str, Any]) -> list[CommentReply]:
    """The replies on a Drive comment, without deleted ones."""
    return [
        CommentReply(
            reply_id=str(reply["id"]),
            content=str(reply.get("content") or ""),
            action=reply.get("action"),
            author=reply["author"] if isinstance(reply.get("author"), dict) else {},
            modified_time=str(reply.get("modifiedTime") or ""),
        )
        for reply in comment.get("replies") or []
        if isinstance(reply, dict) and not reply.get("deleted") and reply.get("id")
    ]


def _sort_live(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The comments, or the replies on one, without deleted ones, by their IDs."""
    live = [item for item in items if isinstance(item, dict) and not item.get("deleted")]
    return sorted(live, key=lambda item: str(item.get("id") or ""))


def compute_comments_sha(comments: list[dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 over non-deleted Drive comments and replies."""
    canonical: list[dict[str, Any]] = []
    for cm in _sort_live(comments):
        replies = [
            {
                "id": str(rp.get("id") or ""),
                "action": rp.get("action"),
                "content": str(rp.get("content") or ""),
            }
            for rp in _sort_live(cm.get("replies") or [])
        ]
        canonical.append(
            {
                "id": str(cm.get("id") or ""),
                "resolved": bool(cm.get("resolved")),
                "content": str(cm.get("content") or ""),
                "replies": replies,
            }
        )
    return _sha256_canonical(canonical)


def _list_suggestion_replies(raw_doc: dict[str, Any]) -> list[SuggestionReply]:
    """Every reply with text on the doc's suggestions, closed ones included: a person may reply and then accept."""
    return [
        SuggestionReply(
            suggestion_id=thread["suggestionId"],
            reply_id=post["postId"],
            quote=html.unescape(thread.get("summaryText") or ""),
            content=post["content"],
            author=post.get("author") or {},
            modified_time=post.get("updateTime") or post.get("createTime") or "",
        )
        for thread in raw_doc.get("suggestions") or []
        for post in thread.get("replies") or []
        if post.get("content")
    ]


def _header_elements(body: list[dict[str, Any]]) -> range:
    """The numbers of the elements of body that are the doc's header lines; a horizontal line or a table ends them."""
    texts = []
    for el in body:
        text, _, has_rule = _paragraph_accepted_text_and_bold(el.get("paragraph") or {})
        texts.append("---" if has_rule or "table" in el else text)
    return header_lines_in_text(texts)


def parse_doc_snapshot(
    raw_doc: dict[str, Any],
    *,
    comments: list[dict[str, Any]] | None = None,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> DocSnapshot:
    """Build a structured ``DocSnapshot`` with separate text, suggestions, and comments hashes.

    An ``Answer:`` entry is strictly the accepted text on its ``Answer:`` paragraph (including
    any Shift+Enter soft line breaks inside that same paragraph). Separate paragraphs below an
    ``Answer:`` line are never joined to the answer, so agent notes or footers added after an
    item can never contaminate a human answer.
    """
    doc_tab, _ = select_tab(raw_doc, tab_id=tab_id, id_only=tab_id_only)
    body_content = _join_over_suggested_breaks(doc_tab.get("body", {}).get("content", []))

    header = _header_elements(body_content)
    all_accepted_lines: list[str] = []
    compared_lines: list[str] = []  # the same, but in the header without what nn-gdocs keeps up to date there
    non_answer_lines: list[str] = []
    answers: list[AnswerEntry] = []
    items: list[tuple[str | None, list[str]]] = []  # the lines of each item after its title, and of the text between items after None
    lines_of_answers_item: list[list[str]] = []  # for each answer: the lines of its item without the title, with "" for each Answer: line

    current_item_title: str | None = None
    current_item_lines: list[str] = []
    current_item_body_lines: list[str] = []
    current_line_above = ""
    current_item_answers = 0
    item_counts: Counter[str | None] = Counter({None: 1})
    title_counts: Counter[str] = Counter()

    def _start_item(title: str | None) -> None:
        nonlocal current_item_title, current_item_lines, current_item_body_lines, current_line_above, current_item_answers
        current_item_title = title
        current_item_lines = []
        current_item_body_lines = []
        current_line_above = ""
        current_item_answers = 0
        item_counts[title] += 1
        items.append((title, current_item_lines))

    def _add_body_line(line: str) -> None:
        nonlocal current_line_above
        current_line_above = line
        non_answer_lines.append(line)
        current_item_lines.append(line)
        current_item_body_lines.append(line)

    for n, el in enumerate(body_content):
        for row_line in _list_table_lines(el.get("table", {})):
            all_accepted_lines.append(row_line)
            compared_lines.append(row_line)
            _add_body_line(row_line)
        if "paragraph" not in el:
            continue

        p = el["paragraph"]
        style = (p.get("paragraphStyle") or {}).get("namedStyleType")
        text, is_all_bold, has_hr = _paragraph_accepted_text_and_bold(p)
        stripped = text.strip()
        is_break = has_hr or style in _HEADING_STYLES
        if is_break:
            _start_item(None)
        if stripped:
            all_accepted_lines.append(stripped)
            if n in header:
                stripped = without_notified_entry(stripped)
            compared_lines.append(stripped)
        if not stripped:
            continue

        is_bold_title = is_all_bold and _ITEM_TITLE_PREFIX_RE.match(stripped)
        if is_break or is_bold_title:
            if style == "HEADING_3" or not is_break:  # user_tasks_list_updating__runbook gives each item a HEADING_3 as its title
                _start_item(stripped)
            else:
                current_line_above = stripped
            non_answer_lines.append(stripped)
            current_item_lines.append(stripped)
            continue

        if _ALL_YES_PREFIX_RE.match(stripped):
            _start_item("All yes")
        ans_match = _ANSWER_LINE_RE.match(stripped)
        if ans_match is None:
            _add_body_line(stripped)
            continue

        base_title = current_item_title or f"(untitled #{len(answers) + 1})"
        title_counts[base_title] += 1
        occ = title_counts[base_title]
        key = base_title if occ == 1 else f"{base_title}#{occ}"
        current_item_answers += 1
        current_item_body_lines.append("")
        lines_of_answers_item.append(current_item_body_lines)
        answers.append(
            AnswerEntry(
                key=key,
                index=len(answers),
                item_title=current_item_title,
                text=ans_match.group(1).strip(),
                item_number=item_counts[current_item_title],
                number_in_item=current_item_answers,
                line_above=current_line_above,
            )
        )
        current_item_lines.append(stripped)

    answers = [replace(answer, item_sha=_sha256_canonical(lines) if any(lines) else "") for answer, lines in zip(answers, lines_of_answers_item, strict=True)]

    # Extract inline suggestions + authors via render_document_markdown.
    rendered = render_document_markdown(raw_doc, tab_id=tab_id, tab_id_only=tab_id_only)
    sug_authors = {thread.get("suggestionId"): (thread.get("headPost") or {}).get("author") or {} for thread in rendered.get("suggestion_threads") or []}
    sug_texts: dict[str, dict[str, str]] = {}
    for s in rendered.get("suggestions") or []:
        for sid in filter(None, s.get("ids") or []):
            texts = sug_texts.setdefault(sid, {"deletion": "", "insertion": ""})
            if s.get("type") in texts:
                texts[s["type"]] += str(s.get("text") or "")

    suggestions_by_id = {
        sid: SuggestionSnapshot(suggestion_id=sid, deleted_text=texts["deletion"], inserted_text=texts["insertion"], author=sug_authors.get(sid, {}))
        for sid, texts in sorted(sug_texts.items())
    }
    canonical_sugs = [{"id": sid, "deleted": sug.deleted_text, "inserted": sug.inserted_text} for sid, sug in suggestions_by_id.items()]

    return DocSnapshot(
        document_id=str(raw_doc.get("documentId") or ""),
        revision_id=raw_doc.get("revisionId"),
        text_sha=_sha256_canonical(compared_lines),
        suggestions_sha=_sha256_canonical(canonical_sugs),
        comments_sha=compute_comments_sha(comments or []),
        answers=answers,
        non_answer_lines=non_answer_lines,
        item_blocks=[(title, "\n".join(lines)) for title, lines in items if title],
        full_accepted_text="\n".join(all_accepted_lines),
        suggestions_by_id=suggestions_by_id,
        suggestion_replies=_list_suggestion_replies(raw_doc),
    )


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
