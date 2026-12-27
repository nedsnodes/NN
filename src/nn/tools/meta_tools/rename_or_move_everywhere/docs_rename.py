"""Rename in Google Docs: titles, Drive folders and text, and take it back. All reads and writes go through nn-gdocs.

Nothing is written into a doc that the caller didn't allow. A place that nn-gdocs refuses is reported, and a second run tries it again.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fnmatch import fnmatch
from functools import partial
from typing import Any

from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.tools.meta_tools.rename_or_move_everywhere.journal import Journal
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import NameMatcher
from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere import Change, Job, changes_in, with_changes

DOC_TEXT, TITLE = "doc_text", "title"  # the kinds of steps in the journal
ALL, NAMES, SENTENCES = "all", "names", "sentences"
CONTEXT_CHARS = 30
DOCS_AT_ONCE = 2  # all Claude agents share one quota
SEARCH_TIMEOUT_S = 600.0
_TIMES = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\dZ")  # nn-gdocs writes the time of each edit into a doc's header


@dataclass(frozen=True)
class DocsScope:
    folder_id: str
    only: frozenset[str] | None  # the documents that may be changed; None is every NN doc
    mode: str = "auto"  # auto: suggestions in the text of a #suggest doc; edit: direct edits there too
    what: str = ALL  # names, sentences whose wording was decided by hand, or all
    only_if_named: frozenset[str] = frozenset()  # documents that "every NN doc" leaves out, because each change to them needs the user's yes

    def allows(self, document_id: str) -> bool:
        return document_id not in self.only_if_named if self.only is None else document_id in self.only


@dataclass
class Docs:
    account: str
    journal: Journal
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run

    def call(self, *arguments: str, stdin: Any = None) -> dict[str, Any]:
        """The JSON that nn-gdocs prints, also when it refused something (exit 1)."""
        run = self.run if stdin is None else partial(self.run, input=json.dumps(stdin))
        try:
            return run_nn_gdocs(arguments, account=self.account, run=run, timeout_s=SEARCH_TIMEOUT_S)
        except NnGdocsError as error:
            if error.exit_code == 1 and error.output is not None:
                return error.output
            raise

    def find(self, texts: Iterable[str], mode: str) -> list[dict[str, Any]]:
        """Every doc that holds one of these texts, in any letter case."""
        wanted = sorted({text.lower(): text for text in texts}.values())
        found = self.call("docs_text_find", "--mode", mode, "--", *wanted)
        if found["output_state"] == "error":
            raise RuntimeError(f"docs_text_find couldn't read every doc: {'; '.join(found['reasons'])[:400]}")
        return found["docs"]


def why_kept(title: str, job: Job) -> str | None:
    return next((why for pattern, why in job.keep.items() if fnmatch(f"doc:{title}", pattern)), None)


def rename_titles(docs: Docs, job: Job, scope: DocsScope, *, dry_run: bool) -> dict[str, Any]:
    """Rename the docs, and with them the words of the links to them, and then the Drive folders named in the names file."""
    matcher = NameMatcher(job.renames)
    wanted = []
    for file in docs.call("list-folder", scope.folder_id)["files"]:
        title = file["name"]
        changes, _ = changes_in(title, title, matcher, job.decisions, is_code=True)
        if changes and scope.allows(file["id"]) and not why_kept(title, job):
            wanted.append({"doc": file["id"], "title": with_changes(title, changes), "expect_title": title})
    report: dict[str, Any] = {"titles": [f"{item['expect_title']} -> {item['title']}" for item in wanted], "left": []}
    folders = [folder for folder in job.drive_folders if scope.allows(folder["id"])]
    folders = [folder for folder in folders if _rename_folder(docs, folder, "--dry-run").get("changed") is not False]  # False: it has its new name
    report["folders"] = [f"{folder['old']} -> {folder['new']}" for folder in folders]
    if dry_run:
        return report
    if wanted:
        steps = [docs.journal.start(TITLE, doc=item["doc"], before=item["expect_title"], after=item["title"]) for item in wanted]
        report["left"] += _problems(docs.call("rename", "--changes", "-", stdin=wanted))
        for step in steps:
            docs.journal.done(step)
    for folder in folders:
        step = docs.journal.start(TITLE, doc=folder["id"], before=folder["old"], after=folder["new"])
        report["left"] += _problems(_rename_folder(docs, folder))
        docs.journal.done(step)
    return report


def _rename_folder(docs: Docs, folder: dict[str, str], *options: str) -> dict[str, Any]:
    return docs.call("rename", folder["id"], "--title", folder["new"], "--expect-title", folder["old"], *options)


def _problems(result: dict[str, Any]) -> list[str]:
    return [*(result.get("reasons") or []), *(f"nn-gdocs warns: {warning}" for warning in result.get("warnings") or [])]


@dataclass
class Edit:
    """One change in one doc, and how undo finds it again: the words around it afterwards, and its place among all places that then look the same."""

    old: str
    new: str
    occurrence: int
    before: str = ""
    after: str = ""
    nth: int = 0
    alike: int = 0

    def fields(self) -> dict[str, Any]:
        return vars(self)


def _context(paragraph: str, start: int, end: int) -> tuple[str, str]:
    plain = _TIMES.sub(lambda time: "0" * len(time[0]), paragraph)
    return plain[max(0, start - CONTEXT_CHARS) : start], plain[end : end + CONTEXT_CHARS]


def _by_paragraph(hits: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The hits that can be changed, in groups that each stand in one paragraph; two paragraphs with the same words make two groups."""
    groups: list[list[dict[str, Any]]] = []
    for hit in hits:
        if hit["occurrence"] is None:
            continue
        last = groups[-1][-1] if groups else None
        if last and last["paragraph"] == hit["paragraph"] and _span(last) < _span(hit):
            groups[-1].append(hit)
        else:
            groups.append([hit])
    return groups


def _span(hit: dict[str, Any]) -> tuple[int, int]:
    return hit["start_in_paragraph"], hit["start_in_paragraph"] + len(hit["text"])


def edits_of(doc: dict[str, Any], tab_id: str, matcher: NameMatcher, job: Job, what: str) -> tuple[list[Edit], list[str]]:
    """The edits of one tab, from the places docs_text_find gave, and the places that no edit can change now."""
    title = doc["title"]
    hits = [hit for hit in doc["hits"] if hit["tab_id"] == tab_id]
    left = set()
    planned: dict[str, dict[tuple[int, int], Change]] = {}
    for paragraph in {hit["paragraph"] for hit in hits}:
        changes, open_hits = changes_in(title, paragraph, matcher, job.decisions, is_code=False)
        left |= {f"{title}: {open_hit.longer_name!r} needs a decision, in {paragraph[:120]!r}" for open_hit in open_hits}
        planned[paragraph] = {(change.start, change.end): change for change in changes if what == ALL or change.is_sentence == (what == SENTENCES)}
    for hit in hits:
        if hit["occurrence"] is None and _span(hit) in planned[hit["paragraph"]]:
            why = "a pending suggestion touches it" if hit["overlaps_pending_suggestion"] else "it holds a picture or the like"
            left.add(f"{title}: {hit['text']!r} can't be changed, because {why}, in {hit['paragraph'][:120]!r}")

    news = {change.new for changes in planned.values() for change in changes.values()}
    edits = []
    alike: dict[tuple[str, str, str], list[Edit | None]] = defaultdict(list)  # every place that then holds a new name, in the doc's order
    for group in _by_paragraph(hits):
        paragraph = group[0]["paragraph"]
        made = [(planned[paragraph][_span(hit)], hit) for hit in group if _span(hit) in planned[paragraph]]
        after = with_changes(paragraph, [change for change, _ in made])
        edit_at = {}
        shift = 0
        for change, hit in made:
            edit = Edit(hit["text"], change.new, hit["occurrence"])
            edit_at[change.start + shift, change.new] = edit
            edits.append(edit)
            shift += len(change.new) - (change.end - change.start)
        for new in news:
            for match in re.finditer(f"(?={re.escape(new)})", after):
                edit = edit_at.get((match.start(), new))
                context = _context(after, match.start(), match.start() + len(new))
                if edit:
                    edit.before, edit.after = context
                alike[new, *context].append(edit)
    for places in alike.values():
        for nth, place in enumerate(places):
            if place:
                place.nth, place.alike = nth, len(places)
    return edits, sorted(left)


def rename_text(docs: Docs, job: Job, scope: DocsScope, *, dry_run: bool) -> dict[str, Any]:
    matcher = NameMatcher(job.renames)
    pairs = [*((rename.old, rename.new) for rename in job.renames), *((decision.find, decision.new) for decision in job.decisions if decision.new is not None)]
    texts = [text for pair in pairs for text in pair]  # the new ones too, so that undo can tell what stood there before
    report: dict[str, Any] = {"edits": {}, "kept": {}, "left": []}
    jobs = []
    # The names file knows the docs by their titles from before the rename.
    old_titles = {step["doc"]: step["before"] for step in docs.journal.steps.values() if step["kind"] == TITLE and step["state"] != "undone"}
    for doc in docs.find(texts, scope.mode):
        doc["title"] = old_titles.get(doc["document_id"], doc["title"])
        if why := why_kept(doc["title"], job):
            report["kept"][doc["title"]] = f"{why} ({len(doc['hits'])} places)"
            continue
        if not scope.allows(doc["document_id"]):
            if scope.only is None:
                report["kept"][doc["title"]] = f"the user must say yes to each change; then give its ID in --docs ({len(doc['hits'])} places)"
            continue
        for link in doc["link_hits"]:
            if changes_in(doc["title"], link["address"], matcher, job.decisions, is_code=True)[0]:
                report["left"].append(f"{doc['title']}: the link {link['words']!r} leads to {link['address']}; change it with nn-gdocs edit-link")
        for tab_id in dict.fromkeys(hit["tab_id"] for hit in doc["hits"]):
            edits, left = edits_of(doc, tab_id, matcher, job, scope.what)
            report["left"] += left
            if edits:
                report["edits"][doc["title"]] = report["edits"].get(doc["title"], 0) + len(edits)
                jobs.append((doc, tab_id, edits))
    if dry_run:
        report["planned"] = [{"title": doc["title"], "tab_id": tab_id, "edits": [edit.fields() for edit in edits]} for doc, tab_id, edits in jobs]
        return report
    with ThreadPoolExecutor(DOCS_AT_ONCE) as pool:
        for problems in pool.map(lambda work: _edit_tab(docs, *work, mode=scope.mode), jobs):
            report["left"] += problems
    return report


def _edit_tab(docs: Docs, doc: dict[str, Any], tab_id: str, edits: Sequence[Edit], *, mode: str) -> list[str]:
    changes = [{"op": "replace", "find": edit.old, "text": edit.new, "occurrence": edit.occurrence} for edit in edits]
    step = docs.journal.start(DOC_TEXT, doc=doc["document_id"], title=doc["title"], tab_id=tab_id, edits=[edit.fields() for edit in edits])
    result = docs.call("doc_change_list_apply", doc["document_id"], "--changes", "-", "--tab", tab_id, "--mode", mode, stdin=changes)
    outcomes = {change["index"]: change for change in result.get("changes") or []}
    # A change that was refused left nothing; one that couldn't be checked may stand, so undo looks for it.
    stands = {index for index, change in outcomes.items() if change["status"] in ("applied", "unverified")}
    suggestions = {str(index): change["suggestion_ids"] for index, change in outcomes.items() if change.get("suggestion_ids")}
    more = _link_suggestions(docs, doc["document_id"], tab_id, {suggestion for ids in suggestions.values() for suggestion in ids})
    docs.journal.done(step, stands=sorted(stands), suggestions=suggestions, more_suggestions=more)
    problems = [f"{doc['title']}: {problem}" for problem in _problems(result)]
    for index in sorted(stands):
        paragraph = outcomes[index].get("paragraph")
        edit = edits[index]
        if paragraph is not None and not paragraph.endswith("…") and edit.new not in paragraph:  # nn-gdocs cuts a long paragraph there
            problems.append(f"{doc['title']}: change {index} ({edit.old!r} to {edit.new!r}) isn't where it should be; read the doc around {paragraph[:120]!r}")
    return problems


def _link_suggestions(docs: Docs, document_id: str, tab_id: str, own: set[str]) -> list[str]:
    """Suggesting new words for a part of a link also makes a suggestion on the rest of the link, which doc_change_list_apply doesn't report."""
    if not own:
        return []
    pending = docs.call("read", document_id, "--tab", tab_id).get("suggestions") or []
    ends = {item["start"] + len(item["text"]) for item in pending if own & set(item["ids"])}
    starts = {item["start"] for item in pending if own & set(item["ids"])}
    return sorted(
        {
            suggestion
            for item in pending
            if item["type"] == "style" and item.get("url") and (item["start"] in ends or item["start"] + len(item["text"]) in starts)
            for suggestion in item["ids"]
            if suggestion not in own
        }
    )


def undo_doc_steps(docs: Docs, steps: Sequence[dict[str, Any]]) -> list[str]:
    """Take the text changes of these steps back. Where the text was changed since then, it is left and reported."""
    left = []
    wanted: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    titles = {step["doc"]: step["title"] for step in steps}
    for step in steps:
        suggestions = step.get("suggestions", {})
        for suggestion in dict.fromkeys([*(one for ids in suggestions.values() for one in ids), *step.get("more_suggestions", ())]):
            result = docs.call("delete-suggestion", step["doc"], "--suggestion-id", suggestion)
            left += [f"{step['title']}: suggestion {suggestion} wasn't deleted: {reason}" for reason in result.get("reasons") or []]
        for index, edit in enumerate(step["edits"]):
            if str(index) not in suggestions and (step["state"] == "started" or index in step["stands"]):
                wanted[step["doc"], step["tab_id"]].append(edit)
    if wanted:
        left += _put_back(docs, wanted, titles)
    for step in steps:
        docs.journal.undone(step["step"])
    return left


def _put_back(docs: Docs, wanted: dict[tuple[str, str], list[dict[str, Any]]], titles: dict[str, str]) -> list[str]:
    left = []
    found = {doc["document_id"]: doc for doc in docs.find([edit["new"] for edits in wanted.values() for edit in edits], "edit")}
    for (document_id, tab_id), edits in wanted.items():
        standing = defaultdict(list)
        for hit in found.get(document_id, {}).get("hits", ()):
            if hit["tab_id"] == tab_id and hit["occurrence"] is not None:
                standing[hit["text"], *_context(hit["paragraph"], *_span(hit))].append(hit["occurrence"])
        changes = []
        for edit in edits:
            occurrences = standing[edit["new"], edit["before"], edit["after"]]
            if len(occurrences) == edit["alike"]:
                changes.append({"op": "replace", "find": edit["new"], "text": edit["old"], "occurrence": occurrences[edit["nth"]]})
            else:
                left.append(
                    f"{titles[document_id]}: {edit['new']!r} was {edit['old']!r} between {edit['before']!r} and {edit['after']!r}; "
                    f"the rename left {edit['alike']} such places and now there are {len(occurrences)}, so it stays"
                )
        if changes:
            result = docs.call("doc_change_list_apply", document_id, "--changes", "-", "--tab", tab_id, "--mode", "edit", stdin=changes)
            left += [f"{titles[document_id]}: {problem}" for problem in _problems(result)]
    return left


def undo_titles(docs: Docs, steps: Sequence[dict[str, Any]]) -> list[str]:
    items = [{"doc": step["doc"], "title": step["before"], "expect_title": step["after"]} for step in steps]
    left = _problems(docs.call("rename", "--changes", "-", stdin=items))
    for step in steps:
        docs.journal.undone(step["step"])
    return left


if __name__ == "__main__":
    sys.stderr.write("Run the tool instead: uv run python -m nn.tools.meta_tools.rename_or_move_everywhere --help\n")
    sys.exit(2)
