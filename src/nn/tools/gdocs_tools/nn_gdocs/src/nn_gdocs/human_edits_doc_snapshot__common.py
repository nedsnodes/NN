"""Take from one version of a doc what human-edits-watch compares: its answers, suggestions, comments and text."""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from dataclasses import dataclass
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
    body_sha: str = ""


@dataclass(frozen=True)
class SuggestionSnapshot:
    suggestion_id: str
    deleted_text: str
    inserted_text: str
    author: dict[str, Any]

    def has_same_text(self, other: SuggestionSnapshot) -> bool:
        """Compare without the author, which a suggestion restored from the state file doesn't have."""
        return (self.deleted_text, self.inserted_text) == (other.deleted_text, other.inserted_text)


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
    non_answer_text_sha: str
    suggestions_sha: str
    comments_sha: str
    answers: list[AnswerEntry]
    non_answer_lines: list[str]
    item_blocks: list[tuple[str, str]]
    full_accepted_text: str
    suggestions_by_id: dict[str, SuggestionSnapshot]
    suggestion_replies: list[SuggestionReply]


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
    parts: list[str] = []
    has_non_ws = False
    all_bold = True
    has_hr = False
    for pe in elements:
        if "horizontalRule" in pe:
            has_hr = True
        tr = pe.get("textRun")
        if not tr:
            continue
        if tr.get("suggestedInsertionIds"):
            continue
        txt = tr.get("content", "")
        if not txt:
            continue
        # Convert Google Docs Shift+Enter vertical tabs to newlines inside the same paragraph.
        txt = txt.replace("\u000b", "\n")
        parts.append(txt)
        if txt.strip():
            has_non_ws = True
            if not bool((tr.get("textStyle") or {}).get("bold")):
                all_bold = False
    text = "".join(parts).rstrip("\n")
    return text, (has_non_ws and all_bold), has_hr


def read_comment_quote(comment: dict[str, Any]) -> str:
    """The words that a Drive comment is on, as they read in the doc. Drive gives them as HTML, with &#39; for an apostrophe."""
    return html.unescape(str((comment.get("quotedFileContent") or {}).get("value") or ""))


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


def compute_comments_sha(comments: list[dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 over non-deleted Drive comments and replies."""
    canonical: list[dict[str, Any]] = []
    for cm in sorted((c for c in comments if isinstance(c, dict) and not c.get("deleted")), key=lambda c: str(c.get("id") or "")):
        replies = [
            {
                "id": str(rp.get("id") or ""),
                "action": rp.get("action"),
                "content": str(rp.get("content") or ""),
            }
            for rp in sorted((r for r in (cm.get("replies") or []) if isinstance(r, dict) and not r.get("deleted")), key=lambda r: str(r.get("id") or ""))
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
    item_blocks: list[tuple[str, str]] = []

    current_item_title: str | None = None
    current_item_lines: list[str] = []
    current_item_body_lines: list[str] = []
    title_counts: dict[str, int] = {}

    def _flush_item() -> None:
        nonlocal current_item_lines, current_item_body_lines
        if current_item_title is not None and current_item_lines:
            item_blocks.append((current_item_title, "\n".join(current_item_lines)))
        current_item_lines = []
        current_item_body_lines = []

    for n, el in enumerate(body_content):
        if "paragraph" in el:
            p = el["paragraph"]
            style = (p.get("paragraphStyle") or {}).get("namedStyleType", "NORMAL_TEXT")
            text, is_all_bold, has_hr = _paragraph_accepted_text_and_bold(p)
            stripped = text.strip()
            if stripped:
                all_accepted_lines.append(stripped)
                if n in header:
                    stripped = without_notified_entry(stripped)
                compared_lines.append(stripped)

            if has_hr or style in _HEADING_STYLES:
                _flush_item()
                current_item_title = None
                if stripped:
                    non_answer_lines.append(stripped)
                    if style == "HEADING_3":  # user_tasks_list_updating__runbook gives each item one as its title
                        current_item_title = stripped
                        current_item_lines = [stripped]
                continue

            if not stripped:
                continue

            if is_all_bold and _ITEM_TITLE_PREFIX_RE.match(stripped):
                _flush_item()
                current_item_title = stripped
                current_item_lines = [stripped]
                current_item_body_lines = []
                non_answer_lines.append(stripped)
                continue

            if _ALL_YES_PREFIX_RE.match(stripped):
                _flush_item()
                current_item_title = "All yes"
                current_item_lines = [stripped]
                current_item_body_lines = [stripped]
                non_answer_lines.append(stripped)
                continue

            ans_match = _ANSWER_LINE_RE.match(stripped)
            if ans_match is not None:
                ans_text = ans_match.group(1).strip()
                base_title = current_item_title or f"(untitled #{len(answers) + 1})"
                occ = title_counts.get(base_title, 0) + 1
                title_counts[base_title] = occ
                key = base_title if occ == 1 else f"{base_title}#{occ}"
                body_sha = _sha256_canonical(current_item_body_lines) if current_item_body_lines else ""
                answers.append(AnswerEntry(key=key, index=len(answers), item_title=current_item_title, text=ans_text, body_sha=body_sha))
                if current_item_title is not None:
                    current_item_lines.append(stripped)
                continue

            non_answer_lines.append(stripped)
            if current_item_title is not None:
                current_item_lines.append(stripped)
                current_item_body_lines.append(stripped)
        elif "table" in el and not _has_insertion_marker(el["table"]):
            for row in el["table"].get("tableRows", []):
                if _has_insertion_marker(row):
                    continue
                cells: list[str] = []
                for cell in row.get("tableCells", []):
                    if _has_insertion_marker(cell):
                        continue
                    c_parts: list[str] = []
                    for cel in _join_over_suggested_breaks(cell.get("content", [])):
                        if "paragraph" in cel:
                            ct, _, _ = _paragraph_accepted_text_and_bold(cel["paragraph"])
                            if ct.strip():
                                c_parts.append(ct.strip())
                    cells.append(" ".join(c_parts))
                row_str = " | ".join(cells).strip()
                if row_str:
                    all_accepted_lines.append(row_str)
                    compared_lines.append(row_str)
                    non_answer_lines.append(row_str)
                    if current_item_title is not None:
                        current_item_lines.append(row_str)
                        current_item_body_lines.append(row_str)

    _flush_item()

    # Extract inline suggestions + authors via render_document_markdown.
    rendered = render_document_markdown(raw_doc, tab_id=tab_id, tab_id_only=tab_id_only)
    sug_authors: dict[str, dict[str, Any]] = {}
    for st in rendered.get("suggestion_threads") or []:
        sid = st.get("suggestionId")
        if isinstance(sid, str) and sid:
            head = st.get("headPost") if isinstance(st.get("headPost"), dict) else {}
            author = head.get("author") if isinstance(head.get("author"), dict) else {}
            sug_authors[sid] = author

    sug_buckets: dict[str, dict[str, list[str]]] = {}
    for s in rendered.get("suggestions") or []:
        stype = s.get("type")
        txt = str(s.get("text") or "")
        for sid in s.get("ids") or []:
            if not isinstance(sid, str) or not sid:
                continue
            bucket = sug_buckets.setdefault(sid, {"deletion": [], "insertion": []})
            if stype in bucket:
                bucket[stype].append(txt)

    suggestions_by_id: dict[str, SuggestionSnapshot] = {}
    canonical_sugs: list[dict[str, str]] = []
    for sid in sorted(sug_buckets):
        deleted = "".join(sug_buckets[sid]["deletion"])
        inserted = "".join(sug_buckets[sid]["insertion"])
        suggestions_by_id[sid] = SuggestionSnapshot(
            suggestion_id=sid,
            deleted_text=deleted,
            inserted_text=inserted,
            author=sug_authors.get(sid, {}),
        )
        canonical_sugs.append({"id": sid, "deleted": deleted, "inserted": inserted})

    effective_comments = comments if comments is not None else []
    return DocSnapshot(
        document_id=str(raw_doc.get("documentId") or ""),
        revision_id=raw_doc.get("revisionId"),
        text_sha=_sha256_canonical(compared_lines),
        non_answer_text_sha=_sha256_canonical(non_answer_lines),
        suggestions_sha=_sha256_canonical(canonical_sugs),
        comments_sha=compute_comments_sha(effective_comments),
        answers=answers,
        non_answer_lines=non_answer_lines,
        item_blocks=item_blocks,
        full_accepted_text="\n".join(all_accepted_lines),
        suggestions_by_id=suggestions_by_id,
        suggestion_replies=_list_suggestion_replies(raw_doc),
    )


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs human-edits-watch --help\n")
    sys.exit(2)
