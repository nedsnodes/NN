"""Rename docs, then give the links to them in the other NN docs the new title as their words.

Only words that are exactly the old title change. Each doc is read once and written once, tied to that read, so a doc that
changes in between stays as it is and is named in the result. Running the same renames again, each with its old title as
expect_title, finishes what is left.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_doc_id
from nn_gdocs.doc_body_elements__common import _flatten_tabs, select_tab
from nn_gdocs.doc_header_lines__common import resolve_write_mode
from nn_gdocs.doc_text_index import _all_positions, _build_char_index_map_with_links, text_snippet
from nn_gdocs.junk_doc_check import EXPORTS_AT_ONCE, docs_to_search
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError, FileHomeRefusedError, RenameRefusedError, WriteUnconfirmedError
from nn_gdocs.pages_kept_elsewhere import find_titles_in_frozen_page, is_frozen
from nn_gdocs.pages_with_file_as_home import page_list_warnings, why_text_stays
from nn_gdocs.plan_doc_changes__common import plan_doc_changes
from nn_gdocs.print_cli_result__common import DOC_HELP, CommandList, _load_json_list, _print_json, _print_reasons

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient

_RENAME_FIELDS = {"doc", "title", "expect_title"}


@dataclass(frozen=True)
class _Titles:
    old: str
    new: str


@dataclass
class _LinkReport:
    changed: list[dict[str, Any]] = field(default_factory=list)
    left: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    not_listed: bool = False  # Drive didn't list the docs, so none was looked at

    def fields(self) -> dict[str, Any]:
        return {"links_changed": self.changed, "links_left": self.left, "docs_failed": self.failed}


def _why(exc: Exception) -> str:
    return " ".join(str(exc).split())


def _may_show_old_title(page_html: str, titles: dict[str, _Titles]) -> bool:
    """Whether a doc's HTML has a link to a renamed doc, and that doc's old title somewhere in its text."""
    linked = [t for doc_id, t in titles.items() if re.search(rf'href="[^"]*{re.escape(doc_id)}', page_html)]
    if not linked:
        return False
    text = _plain_spaces(html.unescape(re.sub(r"<[^>]+>", "", page_html)))  # bold on part of a title puts tags inside it
    return any(_plain_spaces(t.old) in text for t in linked)


def _plain_spaces(text: str) -> str:
    return text.replace("\xa0", " ")


def _old_title_links(text: str, link_of_char: list[dict[str, Any] | None], titles: dict[str, _Titles]) -> list[tuple[int, _Titles]]:
    """Where in the text a link to a renamed doc has exactly its old title as its words."""
    found = []
    start = 0
    while start < len(text):
        url = (link_of_char[start] or {}).get("url") or ""
        end = start + 1
        while end < len(text) and url and (link_of_char[end] or {}).get("url") == url:
            end += 1
        found += [(start, t) for doc_id, t in titles.items() if doc_id in url and text[start:end] == t.old]
        start = end
    return found


def _spans_with_suggestion(node: Any, field_name: str) -> list[tuple[int, int, str]]:
    """The start, end and link address of each run of the doc's text that has a pending suggestion in this field."""
    if isinstance(node, list):
        return [span for item in node for span in _spans_with_suggestion(item, field_name)]
    if not isinstance(node, dict):
        return []
    run = node.get("textRun") or {}
    if run.get(field_name):
        return [(node["startIndex"], node["endIndex"], (run.get("textStyle", {}).get("link") or {}).get("url") or "")]
    return _spans_with_suggestion(list(node.values()), field_name)


def _fix_doc(client: GoogleDocsClient, file: dict[str, Any], titles: dict[str, _Titles], report: _LinkReport, *, dry_run: bool) -> None:
    doc_id = file["id"]
    about_doc = {"document_id": doc_id, "doc_title": file["name"], "url": doc_url(doc_id)}
    new_titles = {t.old: t.new for t in titles.values()}
    if (in_file := find_titles_in_frozen_page(doc_id, new_titles)) is not None:
        why = why_text_stays(doc_id)
        report.left += [
            {**about_doc, "words": old, "new_title": new_titles[old], "context": text_snippet(page.markdown, pos, len(old)), "why": why}
            for page, old, pos in in_file
        ]
        return
    raw = client.get_raw_doc(doc_id, include_comments=False)
    requests: list[dict[str, Any]] = []
    left = []
    count = 0
    for tab in _flatten_tabs(raw["tabs"]):
        tab_id = tab["tabProperties"]["tabId"]
        body = select_tab(raw, tab_id=tab_id, id_only=True)[0].get("body", {}).get("content", [])
        text, starts, ends, *_, link_of_char = _build_char_index_map_with_links(body, skip_suggested_insertions=True)
        # A link that loses words to a pending deletion shows a title only until someone rejects it, so it is left out.
        deleted = _spans_with_suggestion(body, "suggestedDeletionIds")
        links = [
            (pos, t)
            for pos, t in _old_title_links(text, link_of_char, titles)
            if not any(url == link_of_char[pos]["url"] and a <= ends[pos + len(t.old) - 1] and starts[pos] <= b for a, b, url in deleted)
        ]
        if not links:
            continue
        if home := why_text_stays(doc_id):
            left += [{**about_doc, "words": t.old, "new_title": t.new, "context": text_snippet(text, pos, len(t.old)), "why": home} for pos, t in links]
            continue
        pending = _spans_with_suggestion(body, "suggestedTextStyleChanges")
        kept = [(pos, t) for pos, t in links if any(a < ends[pos + len(t.old) - 1] and starts[pos] < b for a, b, _ in pending)]
        links = [link for link in links if link not in kept]
        why = "a pending suggestion changes its format or address"
        left += [{**about_doc, "words": t.old, "new_title": t.new, "context": text_snippet(text, pos, len(t.old)), "why": why} for pos, t in kept]
        if not links:
            continue
        is_suggest = resolve_write_mode(raw, "auto", tab_id, True)[0] == "SUGGEST"
        changes = [{"op": "replace", "find": t.old, "text": t.new, "occurrence": _all_positions(text, t.old).index(pos) + 1} for pos, t in links]
        plan = plan_doc_changes(raw, changes, mode="edit", tab_id=tab_id, tab_id_only=True, header_only=is_suggest)
        requests += plan.requests
        for (pos, t), result in zip(links, plan.results, strict=True):
            if result["status"] == "would_apply":
                count += 1
                continue
            why = "it is in the text of a #suggest doc" if result["status"] == "not_in_header" else result["reason"]
            left.append({**about_doc, "words": t.old, "new_title": t.new, "context": text_snippet(text, pos, len(t.old)), "why": why})
    if count and not dry_run:
        client.batch_update(doc_id, {"requests": requests, "writeControl": {"requiredRevisionId": raw["revisionId"], "writeMode": "EDIT"}})
    if count:
        report.changed.append({**about_doc, "count": count})
    report.left += left


def _fix_links(client: GoogleDocsClient, titles: dict[str, _Titles], folder: str, *, dry_run: bool) -> _LinkReport:
    """Change the words of the links in the NN docs. A doc that can't be read or written is in ``failed``, and the others go on."""
    report = _LinkReport()

    def needs_a_read(file: dict[str, Any]) -> bool:
        if is_frozen(file["id"]):
            return True
        try:
            return _may_show_old_title(client.export_html(file["id"]), titles)
        except (RuntimeError, httpx.HTTPError):  # Drive doesn't export a doc with big pictures
            return True

    docs = docs_to_search(client, folder)
    with ThreadPoolExecutor(EXPORTS_AT_ONCE) as pool:
        to_read = [file for file, needed in zip(docs, pool.map(needs_a_read, docs), strict=True) if needed]
    for file in to_read:
        try:
            _fix_doc(client, file, titles, report, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 - the titles are changed already, so every doc must be tried and named
            report.failed.append({"document_id": file["id"], "doc_title": file["name"], "url": doc_url(file["id"]), "why": _why(exc)})
    return report


def _rename_and_fix(
    client: GoogleDocsClient, renames: list[dict[str, Any]], *, dry_run: bool, titles_only: bool, raises: bool = False
) -> tuple[list[dict[str, Any]], _LinkReport, list[str], list[str]]:
    """The result of each rename, the links, why the links may be unfinished, and warnings.

    With ``titles_only``, the links stay as they are. With ``raises``, a rename that fails raises.
    """
    results = []
    titles: dict[str, _Titles] = {}
    for item in renames:
        doc_id = extract_doc_id(item["doc"])
        old = item.get("expect_title")
        try:
            result = client.rename_doc(doc_id, title=item["title"], expect_title=old, dry_run=dry_run)
        except (FileHomeRefusedError, RenameRefusedError, RuntimeError, ValueError, httpx.HTTPError) as exc:
            if raises:
                raise
            state = "refused" if isinstance(exc, (FileHomeRefusedError, RenameRefusedError)) else "not_found" if isinstance(exc, ApiNotFoundError) else "error"
            changed = None if isinstance(exc, WriteUnconfirmedError) else False
            results.append({"output_state": state, "changed": changed, "document_id": doc_id, "title": item["title"], "reasons": [_why(exc)]})
            continue
        results.append(result)
        old = result["old_title"] if result["changed"] else old
        if old and old != item["title"]:
            titles[doc_id] = _Titles(old, item["title"])
    if not titles or titles_only:
        return results, _LinkReport(), [], []
    if not (folder := nn_folder()):
        return results, _LinkReport(), [], ["No NN folder is set, so links that show an old title weren't looked for."]
    try:
        report = _fix_links(client, titles, folder, dry_run=dry_run)
    except (RuntimeError, httpx.HTTPError) as exc:
        return results, _LinkReport(not_listed=True), [f"The docs that may show an old title couldn't be listed: {_why(exc)}"], []
    return results, report, [f"{doc['doc_title']} ({doc['document_id']}): {doc['why']}" for doc in report.failed], page_list_warnings()


def rename_doc_and_links(
    client: GoogleDocsClient, doc: str, *, title: str, expect_title: str | None = None, titles_only: bool = False, dry_run: bool = False
) -> dict[str, Any]:
    """Rename one doc and fix the words of the links to it. A refused rename raises, as ``GoogleDocsClient.rename_doc`` does."""
    (result,), report, unfinished, warnings = _rename_and_fix(
        client, [{"doc": doc, "title": title, "expect_title": expect_title}], dry_run=dry_run, titles_only=titles_only, raises=True
    )
    if unfinished:
        old = result["old_title"] if result["changed"] else expect_title
        unfinished.append(
            f"Links in these docs may still show the old title. To finish them, run this rename again, but name the doc by its ID, {result['document_id']}, and add --expect-title {old!r}."
        )
        result = {**result, "output_state": "error" if report.not_listed else "unfinished"}
    elif report.changed:
        result = {**result, "output_state": "would_rename" if dry_run else "renamed"}
    result = {**result, "changed": result["changed"] or bool(report.changed)}
    return {**result, **report.fields(), "reasons": unfinished, "warnings": warnings}


def rename_docs(client: GoogleDocsClient, renames: Any, *, titles_only: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Rename many docs, looking through the NN docs only once for links that show an old title."""
    if not isinstance(renames, list) or not renames:
        raise ValueError("the list of renames must be a non-empty JSON list of objects.")
    for i, item in enumerate(renames):
        if (
            not isinstance(item, dict)
            or not {"doc", "title"} <= set(item) <= _RENAME_FIELDS
            or not all(isinstance(v, str) and v.strip() for v in item.values())
        ):
            raise ValueError(f"rename {i} must be an object with doc and title, and expect_title if wanted, each a non-empty string. Nothing was renamed.")
    if len({extract_doc_id(item["doc"]) for item in renames}) < len(renames):
        raise ValueError("the list names a doc twice. Nothing was renamed.")
    results, report, unfinished, warnings = _rename_and_fix(client, renames, dry_run=dry_run, titles_only=titles_only)
    states = {result["output_state"] for result in results}
    failed = [f"{result['document_id']}: {reason}" for result in results for reason in result.get("reasons") or []]
    if "error" in states or report.not_listed:
        state = "error"
    elif states <= {"refused", "not_found"}:
        state = "refused"
    elif failed or unfinished:
        state = "unfinished"
    else:
        state = "would_rename" if dry_run else "renamed"
    if unfinished:
        unfinished.append(
            "Links in these docs may still show an old title. To finish them, run the same list again, with each doc's old title as its expect_title."
        )
    changed = [*(result["changed"] for result in results), bool(report.changed)]
    return {
        "output_state": state,
        "changed": True if any(changed) else None if None in changed else False,
        "dry_run": dry_run,
        "renames": results,
        **report.fields(),
        "reasons": [*failed, *unfinished],
        "warnings": warnings,
    }


def add_rename_command(sub: CommandList) -> None:
    rn = sub.add_parser(
        "rename",
        help="Rename a doc, and give the links to it in other NN docs the new title.",
        description=(
            "Rename one Drive file, or with --changes many. Then, in the other NN docs, change the words of each link to it that are exactly the old "
            "title: everywhere in the text of #edit docs (not in footnotes, page headers or page footers), and in the header of #suggest docs. links_changed counts them; links_left lists those that stay, because "
            "they are in the text of a #suggest doc or a pending suggestion touches them; docs_failed names the docs that couldn't be read or written. "
            "Links that are only in a pending suggestion are neither changed nor listed. This takes about half a minute. With --expect-title, refuses "
            "unless the current title is exactly OLD. For a doc already titled NEW, only links that still show OLD are changed, so the same command "
            "with the doc's ID and --expect-title OLD finishes an interrupted run. Refuses a trashed file or one Drive says you cannot rename. Exit 0 if renamed (or would be, with --dry-run), "
            "1 if refused, not found or unfinished (a rename in the list or a doc's links failed), 2 on error."
        ),
    )
    rn.add_argument("doc", nargs="?", help=f"{DOC_HELP} Leave it out with --changes.")
    rn.add_argument("--title", metavar="NEW", help="The new title; required without --changes.")
    rn.add_argument("--expect-title", metavar="OLD", help="The doc's exact current title; refuse if it differs.")
    rn.add_argument(
        "--changes",
        metavar="FILE",
        help='Rename many docs, looking through the NN docs only once: a JSON list of {"doc": ID, "title": NEW, "expect_title": OLD}, expect_title optional; - reads stdin.',
    )
    rn.add_argument("--titles_only", action="store_true", help="Leave the links in other docs as they are, and so write into no doc.")
    rn.add_argument("--dry-run", action="store_true", help="Run every check and report, without changing anything.")
    rn.set_defaults(run=_run_rename)


def _run_rename(client: GoogleDocsClient, args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.changes is not None:
        if args.doc or args.title is not None or args.expect_title is not None:
            parser.error("--changes can't go with DOC, --title or --expect-title.")
        report = rename_docs(client, _load_json_list(args.changes), titles_only=args.titles_only, dry_run=args.dry_run)
    elif args.doc and args.title is not None:
        report = rename_doc_and_links(client, args.doc, title=args.title, expect_title=args.expect_title, titles_only=args.titles_only, dry_run=args.dry_run)
    else:
        parser.error("rename needs DOC and --title NEW, or --changes FILE.")
    _print_json(report)
    if report["reasons"]:
        _print_reasons(report)
    return {"renamed": 0, "would_rename": 0, "error": 2}.get(report["output_state"], 1)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs rename --help\n")
    sys.exit(2)
