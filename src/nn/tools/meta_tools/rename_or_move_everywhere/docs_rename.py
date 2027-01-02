"""Rename in Google Docs: titles, Drive folders and text, and take it back. All reads and writes go through nn-gdocs.

Nothing is written into a doc that the caller didn't allow. A place that nn-gdocs refuses is reported, and a second run tries it again.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from fnmatch import fnmatch
from functools import partial
from pathlib import Path
from typing import Any

from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.tools.meta_tools.rename_or_move_everywhere.journal import Journal
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import NameMatcher
from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere import (
    Change,
    Decision,
    DecisionsClashError,
    Job,
    changes_in,
    why_kept,
    with_changes,
    without_tokens,
)

DOC_TEXT, TITLE = "doc_text", "title"  # the kinds of steps in the journal
ALL, NAMES, SENTENCES = "all", "names", "sentences"
GOOGLE_DOC = "application/vnd.google-apps.document"
CONTEXT_CHARS = 30
DOCS_AT_ONCE = 2  # all Claude agents share one quota
SEARCH_TIMEOUT_S = 600.0
ARCHIVE_FOLDER = "archived"  # docs_text_find leaves out what is in a folder of this name, so its titles stay too
_MADE_INTO_FORMAT = re.compile(r"\[\[|\]\(|^(?:- |#{1,6} )")  # nn-gdocs turns these into a link, a list item or a heading
_LAST_EDIT = re.compile(r"(#last[-_]edit: *)(?:\d{4}-\d\d-\d\d(?:T\d\d:\d\dZ)?|pending)")  # nn-gdocs writes the time of each edit there


@dataclass(frozen=True)
class DocsScope:
    folder_id: str
    only: frozenset[str] | None  # the documents that may be changed; None is every NN doc
    edits_suggest_docs: bool = False  # the user has approved direct edits in #suggest docs; else those docs stay as they are
    what: str = ALL  # names, sentences whose wording was decided by hand, or all
    only_if_named: frozenset[str] = frozenset()  # documents that "every NN doc" leaves out, because each change to them needs the user's yes

    def allows(self, document_id: str) -> bool:
        return document_id not in self.only_if_named if self.only is None else document_id in self.only


@dataclass
class Docs:
    account: str | None  # None: nn-gdocs then says that it needs one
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

    def find(self, texts: Iterable[str], mode: str) -> dict[str, Any]:
        """docs: every doc that holds one of these texts, in any letter case. docs_left_out: the frozen docs, which weren't searched.

        mode edit gives the places for direct edits in #suggest docs too.
        """
        wanted = sorted({text.lower(): text for text in texts}.values())
        return self.call("docs_text_find", "--mode", mode, "--", *wanted)


def rename_titles(docs: Docs, job: Job, scope: DocsScope, *, dry_run: bool) -> dict[str, Any]:
    """Rename the docs, and then the Drive folders named in the names file. The words of links to them are text, which rename_text changes."""
    matcher = NameMatcher(job.renames, job.files)
    wanted, left, kept = [], [], {}
    files = docs.call("list-folder", scope.folder_id)["files"]
    for file in files:
        title = file["name"]
        if not scope.allows(file["id"]) or why_kept(f"doc:{title}", job):
            continue
        changes, open_hits = changes_in(title, title, matcher, job.decisions, is_code=True)
        if ARCHIVE_FOLDER in file["folder"].split("/"):
            if changes or open_hits:
                kept[title] = "it is archived, and the text of an archived doc stays too"
            continue
        left += [f"{title}: {hit.longer_name!r} in the title needs a decision" for hit in open_hits]
        if changes and file["mimeType"] == GOOGLE_DOC:
            wanted.append({"id": file["id"], "old": title, "new": with_changes(title, changes)})
        elif changes:
            left.append(f"{title} isn't a Google Doc, so its title stays; rename it by hand if it should change")
    report: dict[str, Any] = {"titles": [], "folders": [], "kept": kept, "changed": False, "left": left}
    report["seen"] = [item["id"] for item in (*files, *job.drive_folders)]
    for what, items in (("titles", wanted), ("folders", [folder for folder in job.drive_folders if scope.allows(folder["id"])])):
        for item in items:
            result = _rename_title(docs, item, dry_run=dry_run)
            left += _problems(result)
            if result.get("changed"):
                report[what].append(f"{item['old']} -> {item['new']}")
            report["changed"] = _either(report["changed"], result.get("changed", False))
    return report


def _rename_title(docs: Docs, item: dict[str, str], *, dry_run: bool) -> dict[str, Any]:
    command = ("rename", item["id"], "--title", item["new"], "--expect-title", item["old"], "--titles_only")
    result = docs.call(*command, "--dry-run")
    if dry_run or not result.get("changed"):  # refused, or it has its new title
        return result
    step = docs.journal.start(TITLE, doc=item["id"], before=item["old"], after=item["new"])
    result = docs.call(*command)
    if result.get("changed") is False or result["output_state"] in ("refused", "not_found"):
        docs.journal.undone(step)
    else:
        docs.journal.done(step)
    return result


def _either(one: bool | None, other: bool | None) -> bool | None:
    """Whether at least one of two writes changed something; None if that isn't known."""
    return True if one or other else None if None in (one, other) else False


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
    is_link: bool = False
    new_title_of: str | None = None  # the ID of the doc whose title the new text is; nn-gdocs then makes a link of it, which undo takes off
    is_unsure: bool = False  # nn-gdocs couldn't check its last write, so it may stand or not

    @property
    def key(self) -> tuple[str, int]:
        return self.old, self.occurrence

    def fields(self) -> dict[str, Any]:
        return vars(self)


def _context(paragraph: str, start: int, end: int) -> tuple[str, str]:
    paragraph = without_tokens(paragraph)  # the journal and the reports show these words
    before, after = (_LAST_EDIT.sub(r"\1", part) for part in (paragraph[:start], paragraph[end:]))
    return before[-CONTEXT_CHARS:], after[:CONTEXT_CHARS]


def _by_paragraph(hits: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The hits that can be changed, in groups that each stand in one paragraph; two paragraphs with the same words make two groups."""
    groups: list[list[dict[str, Any]]] = []
    for hit in hits:
        if not _can_change(hit):
            continue
        last = groups[-1][-1] if groups else None
        if last and last["paragraph"] == hit["paragraph"] and _span(last) < _span(hit):
            groups[-1].append(hit)
        else:
            groups.append([hit])
    return groups


def _can_change(hit: dict[str, Any]) -> bool:
    return hit["occurrence"] is not None and not hit["beside_suggestion"]


def _span(hit: dict[str, Any]) -> tuple[int, int]:
    return hit["start_in_paragraph"], hit["start_in_paragraph"] + len(hit["text"])


def edits_of(
    doc: dict[str, Any],
    tab_id: str,
    matcher: NameMatcher,
    job: Job,
    what: str,
    ids: Mapping[str, str],
    *,
    refused: Collection[tuple[str, int]] = (),
) -> tuple[list[Edit], list[str]]:
    """The edits of one tab, from the places docs_text_find gave, and the places that no edit can change now.

    ids has the ID of each doc by its title now. refused are edits that weren't made.
    """
    title = doc["title"]
    hits = [hit for hit in doc["hits"] if hit["tab_id"] == tab_id]
    left = set()
    planned: dict[str, dict[tuple[int, int], Change]] = {}

    def leave(paragraph: str, change: Change, why: str) -> None:
        shown = without_tokens(paragraph)
        left.add(f"{title}: in {shown[:120]!r}, {shown[change.start : change.end]!r} stays, because {why}")

    for paragraph in {hit["paragraph"] for hit in hits}:
        changes, open_hits = changes_in(title, paragraph, matcher, job.decisions, is_code=False)
        left |= {f"{title}: {open_hit.longer_name!r} needs a decision, in {without_tokens(paragraph)[:120]!r}" for open_hit in open_hits}
        planned[paragraph] = {(change.start, change.end): change for change in changes if what == ALL or change.is_sentence == (what == SENTENCES)}
        found = defaultdict(list)  # two paragraphs can have the same words
        for hit in hits:
            if hit["paragraph"] == paragraph:
                found[_span(hit)].append(hit)
        has_all = any(_can_change(hit) for same in found.values() for hit in same)  # else it is a reading of the paragraph that no edit sees
        for span, change in list(planned[paragraph].items()):
            old, new = paragraph[change.start : change.end], change.new
            if not new.strip() or "\n" in new or _MADE_INTO_FORMAT.search(new) or _MADE_INTO_FORMAT.search(old):
                leave(paragraph, change, f"nn-gdocs would write {new!r} or its undo in another form; change it by hand")
            elif span not in found:
                if has_all:
                    leave(paragraph, change, "the search didn't give this spelling; change it by hand")
            else:
                for hit in found[span]:
                    if why := _why_left(hit, new, ids):
                        leave(paragraph, change, why)
                continue
            del planned[paragraph][span]

    paragraphs = []
    for group in _by_paragraph(hits):
        paragraph = group[0]["paragraph"]
        made = [
            (
                change,
                Edit(hit["text"], change.new, hit["occurrence"], is_link=bool(hit["link"]), new_title_of=ids.get(change.new)),
            )
            for hit in group
            if (change := planned[paragraph].get(_span(hit))) and not _why_left(hit, change.new, ids) and (hit["text"], hit["occurrence"]) not in refused
        ]
        paragraphs.append((paragraph, made))
    _note_places(paragraphs)
    return [edit for _, made in paragraphs for _, edit in made], sorted(left)


def _note_places(paragraphs: Sequence[tuple[str, Sequence[tuple[Change, Edit | None]]]]) -> None:
    """Write into each edit what undo finds it by once these changes are made. The paragraphs are in the doc's order; a change without an edit is only made."""
    news = {edit.new for _, made in paragraphs for _, edit in made if edit}
    alike: dict[tuple[str, str, str], list[Edit | None]] = defaultdict(list)  # every place that then holds a new name
    for paragraph, made in paragraphs:
        after = with_changes(paragraph, [change for change, _ in made])
        edit_at = {}
        shift = 0
        for change, edit in made:
            if edit:
                edit_at[change.start + shift, change.new] = edit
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


def _why_left(hit: dict[str, Any], new: str, ids: Mapping[str, str]) -> str | None:
    """Why this place can't get its new text now, or None."""
    if not _can_change(hit):
        if hit["beside_suggestion"]:
            return "a pending suggestion touches it; once that is accepted or rejected, run the same command again"
        return "it holds a picture or the like; change it by hand"
    if hit["holds_link"] and not hit["link"]:
        return "only a part of it is a link, or its link leads to a place in the same doc, and an edit or its undo would lose the link; change it by hand"
    if hit["link"] and new in ids and not _leads_to_doc(hit["link"], ids[new]):
        return f"nn-gdocs would make its link, {without_tokens(hit['link'])}, lead to the doc {new}; change it by hand"
    return None


def _leads_to_doc(address: str, document_id: str) -> bool:
    """Whether this link leads to the doc as a whole, and not to a heading or a tab in it."""
    return f"/d/{document_id}" in address and "#" not in address and not re.search(r"[?&]tab=(?!t\.0(?:&|$))", address)


def _texts_to_find(job: Job, matcher: NameMatcher) -> list[str]:
    """Every spelling of an old name that a text search can find, and the new names, so that undo can tell what stood there before."""
    decided = [text for decision in job.decisions if decision.new is not None for text in (decision.find, decision.new)]
    names = [text for rename in job.renames for text in (rename.new, rename.old, *matcher.spellings(rename.old))]
    return [text for text in [*names, *decided] if text.strip() and "\n" not in text]


def _places_in_frozen_page(page: dict[str, Any], title: str, matcher: NameMatcher, decisions: Sequence[Decision], what: str) -> str | None:
    """What to report of a page whose text is in a file, because its Google Doc is frozen; None if no old name is to change there."""
    if page["file"] is None:
        return f"{title}: its Google Doc is frozen, and the page's file is missing, so nobody knows whether an old name is there; tell docs_manager"
    try:
        text = Path(page["file"]).read_text(encoding="utf-8").partition("\n")[2]  # the first line says what the file is
    except (OSError, UnicodeDecodeError) as error:
        return f"{title}: its Google Doc is frozen, and the page's file can't be read, so nobody knows whether an old name is there: {error}"
    changes, open_hits = changes_in(title, text, matcher, decisions, is_code=False)
    count = len(open_hits) + sum(what == ALL or change.is_sentence == (what == SENTENCES) for change in changes)
    if not count:
        return None
    return (
        f"{title}: {count} places stay, because its Google Doc is frozen and the page's text is kept in a file. The plan file lists them under places: "
        "leave those whose decided starts with keep, and decide the undecided ones first. If it is a test plan or a list of risky cases that you may not read, "
        "ask test_systems_manager to change them. Otherwise use the command that how_to_change names in the output of "
        f"nn-gdocs read {page['document_id']} --pending_suggestions mark"
    )


def rename_text(docs: Docs, job: Job, scope: DocsScope, *, dry_run: bool) -> dict[str, Any]:
    matcher = NameMatcher(job.renames, job.files)
    report: dict[str, Any] = {"edits": {}, "kept": {}, "changed": False, "left": [], "seen": []}
    jobs: list[tuple[dict[str, Any], Job, dict[str, list[Edit]]]] = []
    # The names file knows the docs by their titles from before the rename.
    old_titles = {step["doc"]: step["before"] for step in docs.journal.steps.values() if step["kind"] == TITLE and step["state"] != "undone"}
    searched = docs.find(_texts_to_find(job, matcher), "edit" if scope.edits_suggest_docs else "auto")
    found = searched["docs"]
    ids = {doc["title"]: doc["document_id"] for doc in found}
    titles = {title for doc in found for title in (doc["title"], old_titles.get(doc["document_id"]) or doc["title"])}
    for decision in job.decisions:
        if "\n" in decision.find and any(fnmatch(title, decision.path) for title in titles):
            why = "spans paragraphs, which apply_text can't do; give it one for each paragraph, or the path of its file"
            raise DecisionsClashError(f"the decision on {decision.find!r} {why}")

    def known_as(doc: dict[str, Any]) -> tuple[str, tuple[Decision, ...], str | None]:
        """The doc's title from before the rename, the decisions as they count there, and why it is kept, if it is."""
        title_now = doc["title"]
        title = old_titles.get(doc["document_id"], title_now)
        # What was added to the names file since the title changed knows the doc by its new title.
        decisions = tuple(replace(decision, path="*") if fnmatch(title_now, decision.path) else decision for decision in job.decisions)
        return title, decisions, why_kept(f"doc:{title}", job) or why_kept(f"doc:{title_now}", job)

    for page in searched["docs_left_out"]:
        report["seen"].append(page["document_id"])
        title, decisions, why = known_as(page)
        if not why and scope.allows(page["document_id"]) and (problem := _places_in_frozen_page(page, title, matcher, decisions, scope.what)):
            report["left"].append(problem)
    for doc in found:
        report["seen"].append(doc["document_id"])
        doc["title"], decisions, why = known_as(doc)
        job_here = replace(job, decisions=decisions)
        if why:
            report["kept"][doc["title"]] = f"{why} ({len(doc['hits'])} places)"
            continue
        if not scope.allows(doc["document_id"]):
            if scope.only is None:
                report["kept"][doc["title"]] = (
                    f"agents never edit this doc directly: suggest each change there with nn-gdocs doc_change_list_apply --mode suggest ({len(doc['hits'])} places)"
                )
            continue
        left = []
        for link in doc["link_hits"]:
            changes, open_hits = changes_in(doc["title"], link["address"], matcher, decisions, is_code=True)
            words, address = without_tokens(link["words"]), without_tokens(link["address"])
            if changes:
                left.append(f"{doc['title']}: the link {words!r} leads to {address}; change it with nn-gdocs edit-link")
            left += [f"{doc['title']}: {hit.longer_name!r} needs a decision, in the link address {address}" for hit in open_hits]
        by_tab = {}
        for tab_id in dict.fromkeys(hit["tab_id"] for hit in doc["hits"]):
            by_tab[tab_id], more = edits_of(doc, tab_id, matcher, job_here, scope.what, ids)
            left += more
        count = sum(map(len, by_tab.values()))
        if not scope.edits_suggest_docs and "SUGGEST" in (doc["write_mode"], *(hit["write_mode"] for hit in doc["hits"])):
            if count or left:
                by_hand = f"; {len(left)} more need a person or a decision, such as {left[0]}" if left else ""
                report["left"].append(f"{doc['title']} is a #suggest doc, so {count} places stay that --suggest_docs edit changes directly{by_hand}")
            continue
        report["left"] += left
        if count:
            jobs.append((doc, job_here, {tab_id: edits for tab_id, edits in by_tab.items() if edits}))
    if dry_run:
        report["planned"] = [
            {"title": doc["title"], "document_id": doc["document_id"], "tab_id": tab_id, "edits": [edit.fields() for edit in edits]}
            for doc, _, by_tab in jobs
            for tab_id, edits in by_tab.items()
        ]

    def edit_doc(work: tuple[dict[str, Any], Job, dict[str, list[Edit]]]) -> tuple[str, int, bool | None, list[str]]:
        doc, job_here, by_tab = work
        changed: bool | None = False
        count = 0
        problems = []
        for tab_id, edits in by_tab.items():  # one after the other, because each write is tied to the doc's revision

            def made(refused: set[tuple[str, int]], tab_id: str = tab_id) -> list[Edit]:
                return edits_of(doc, tab_id, matcher, job_here, scope.what, ids, refused=refused)[0]

            number, has_changed, more = _edit_tab(docs, doc, tab_id, edits, made, dry_run=dry_run)
            count += number
            changed = _either(changed, has_changed)
            problems += more
        return doc["title"], count, changed, problems

    with ThreadPoolExecutor(DOCS_AT_ONCE) as pool:
        for title, count, changed, problems in pool.map(edit_doc, jobs):
            if count:
                report["edits"][title] = report["edits"].get(title, 0) + count
            report["left"] += problems
            report["changed"] = _either(report["changed"], changed)
    return report


def _apply_changes(docs: Docs, doc: dict[str, Any], tab_id: str, changes: list[dict[str, Any]], *, dry_run: bool = False) -> dict[str, Any]:
    """Write into the doc as it was found: an occurrence counts only there. Then doc has its new revision, for the next write."""
    command = ["doc_change_list_apply", doc["document_id"], "--changes", "-", "--tab", tab_id, "--mode", "edit", *(["--dry-run"] if dry_run else [])]
    if not doc["revision_id"]:
        return {"changed": False, "changes": [], "reasons": ["Google gives no revision ID of it, as for a doc that this account may not edit"]}
    result = docs.call(*command, "--expected-revision-id", doc["revision_id"], stdin=changes)
    doc["revision_id"] = result.get("revision_id") or doc["revision_id"]
    if result["output_state"] == "conflict":
        return {"changed": False, "changes": [], "reasons": ["somebody changed the doc since the search, so nothing was written; run the same command again"]}
    return result


def _edit_tab(
    docs: Docs, doc: dict[str, Any], tab_id: str, edits: Sequence[Edit], made: Callable[[set[tuple[str, int]]], list[Edit]], *, dry_run: bool
) -> tuple[int, bool | None, list[str]]:
    """Make the edits; made gives them again without the refused occurrences, for what undo must look for. Return how many stand, what nn-gdocs says of changed, and problems."""
    changes = [{"op": "replace", "find": edit.old, "text": edit.new, "occurrence": edit.occurrence} for edit in edits]
    title = doc["title"]
    if dry_run:
        result = _apply_changes(docs, doc, tab_id, changes, dry_run=True)
        count = sum(change["status"] == "would_apply" for change in result.get("changes") or [])
        return count, count > 0, [f"{title}: {problem}" for problem in _problems(result)]
    step = docs.journal.start(DOC_TEXT, doc=doc["document_id"], title=title, tab_id=tab_id, edits=[edit.fields() for edit in edits])
    result = _apply_changes(docs, doc, tab_id, changes)
    problems = [f"{title}: {problem}" for problem in _problems(result)]
    outcomes = {change["index"]: change for change in result.get("changes") or []}
    # A change that was refused left nothing; one that couldn't be checked may stand, so undo looks for it.
    stands = {index for index, change in outcomes.items() if change["status"] in ("applied", "unverified")}
    if not stands:
        docs.journal.undone(step)
        return 0, result.get("changed"), problems
    unsure = {edits[index].key for index in stands if outcomes[index]["status"] == "unverified"}
    standing = made({edit.key for n, edit in enumerate(edits) if n not in stands})
    docs.journal.done(step, edits=[{**edit.fields(), "is_unsure": edit.key in unsure} for edit in standing])
    return len(stands), result.get("changed"), problems


def undo_doc_steps(docs: Docs, steps: Sequence[dict[str, Any]]) -> tuple[bool | None, list[str]]:
    """Take the text changes of these steps back, the newest first; return whether a doc changed, and what was left and why. What can't be taken back now stays in the journal for the next undo.

    The words around a change are those just after its own step, so of two steps on one tab, the older waits until the newer is undone.
    """
    changed: bool | None = False
    left = []
    waiting = list(steps)
    while waiting:
        batch: dict[tuple[str, str], dict[str, Any]] = {}
        for step in waiting:
            batch.setdefault((step["doc"], step["tab_id"]), step)
        waiting = [step for step in waiting if not any(step is taken for taken in batch.values())]
        texts = [edit[key] for step in batch.values() for edit in step["edits"] for key in ("new", "old")]  # an old text can be a doc's title
        found = {doc["document_id"]: doc for doc in docs.find(texts, "edit")["docs"]} if texts else {}
        ids = {doc["title"]: document_id for document_id, doc in found.items()}
        for step in batch.values():
            has_changed, must_wait, more = _undo_doc_step(docs, step, found.get(step["doc"]), ids)
            changed = _either(changed, has_changed)
            left += more
            if must_wait:
                older = [other for other in waiting if (other["doc"], other["tab_id"]) == (step["doc"], step["tab_id"])]
                waiting = [other for other in waiting if other not in older]
                if older:
                    left.append(
                        f"{step['title']}: the earlier changes in that tab aren't undone yet, because this one must be undone first. "
                        "Clear what the other messages about this doc say is in its way, then run undo again"
                    )
    return changed, left


def _undo_doc_step(docs: Docs, step: dict[str, Any], doc: dict[str, Any] | None, ids: Mapping[str, str]) -> tuple[bool | None, bool, list[str]]:
    """Return whether the doc changed, whether a later undo can take more of this step back, and problems. doc is None if it holds none of these texts any more."""
    number, title = step["step"], step["title"]
    changed: bool | None = False
    changes, sent, waiting, gone, left = _edits_back(step, doc["hits"] if doc else (), ids)
    if doc and changes:
        docs.journal.done(number, undoing=True)  # if the answer doesn't come, the next undo may find these places put back
        result = _apply_changes(docs, doc, step["tab_id"], changes)
        changed = result.get("changed")
        left += [f"{title}: {problem}" for problem in _problems(result)]
        status = {change["index"]: change["status"] for change in result.get("changes") or []}
        waiting += _edits_not_taken_back([hit for hit in doc["hits"] if hit["tab_id"] == step["tab_id"]], sent, status)
        if "unverified" in status.values():
            left.append(f"{title}: nn-gdocs couldn't check that every old name is back; run undo again")
    if remaining := [*gone, *waiting]:
        if (doc and changes) or step.get("undoing") or len(remaining) < len(step["edits"]):
            docs.journal.done(number, edits=remaining, undoing=False)
    else:
        docs.journal.undone(number)
    return changed, bool(waiting), left


def _edits_not_taken_back(
    hits: Iterable[dict[str, Any]], sent: Sequence[tuple[dict[str, Any], dict[str, Any]]], status: Mapping[int, str]
) -> list[dict[str, Any]]:
    """The edits that nn-gdocs didn't take back, each with the words that stand around it now that others beside it were."""
    if "applied" not in status.values():
        return [{**edit, "is_unsure": status.get(n) == "unverified"} for n, (edit, _) in enumerate(sent)]
    number = {id(hit): n for n, (_, hit) in enumerate(sent)}
    paragraphs = []
    for group in _by_paragraph(hits):
        made: list[tuple[Change, Edit | None]] = []
        for hit in group:
            if (n := number.get(id(hit))) is None:
                continue
            edit = sent[n][0]
            is_back = status.get(n) == "applied"
            left = None if is_back else Edit(**{**edit, "is_unsure": status.get(n) == "unverified"})
            made.append((Change(*_span(hit), edit["old"] if is_back else edit["new"], False), left))
        paragraphs.append((group[0]["paragraph"], made))
    _note_places(paragraphs)
    return [edit.fields() for _, made in paragraphs for _, edit in made if edit]


def _edits_back(
    step: dict[str, Any], hits: Iterable[dict[str, Any]], ids: Mapping[str, str]
) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """The changes that put the old words back, the edits they are for with their places, those that must wait, those whose place is gone, and problems."""
    may_be_gone = step["state"] == "started" or step.get("undoing")  # the edit was never made, or is taken back already
    standing = defaultdict(list)
    for hit in hits:
        if hit["tab_id"] == step["tab_id"]:
            standing[hit["text"], *_context(hit["paragraph"], *_span(hit))].append(hit)
    ready, blocked, gone, problems = [], [], [], []
    for edit in step["edits"]:
        places = standing[edit["new"], edit["before"], edit["after"]]
        if len(places) == edit["alike"]:
            (blocked if _is_blocked(edit, places[edit["nth"]], ids) else ready).append((edit, places[edit["nth"]]))
        elif places or not (may_be_gone or edit["is_unsure"]):
            gone.append(edit)
            problems.append(
                f"{step['title']}: {edit['new']!r} was {edit['old']!r} between {edit['before']!r} and {edit['after']!r}; "
                f"the rename left {edit['alike']} such places and now there are {len(places)}, so it stays"
            )
    # What stands near a blocked place waits with it, because undo finds each place by the words around it.
    waiting = list(blocked)
    for edit, hit in waiting:
        near = [item for item in ready if _are_near(item[1], hit) or _place(item[0]) == _place(edit)]
        waiting += near
        ready = [item for item in ready if item not in near]
    problems += [
        f"{step['title']}: {edit['new']!r} can't be put back while a pending suggestion or a picture is there, or a link that would be lost or lead elsewhere, in {without_tokens(hit['paragraph'])[:120]!r}"
        for edit, hit in blocked
    ]
    changes = [
        {
            "op": "replace",
            "find": edit["new"],
            "text": edit["old"],
            "occurrence": hit["occurrence"],
            **({} if _keeps_link(edit, hit) else {"preserve_link": False}),
        }
        for edit, hit in ready
    ]
    return changes, ready, [edit for edit, _ in waiting], gone, problems


def _is_blocked(edit: dict[str, Any], hit: dict[str, Any], ids: Mapping[str, str]) -> bool:
    if not _can_change(hit):
        return True
    if hit["holds_link"] and not hit["link"]:  # a part of it is a link, or it leads to a place in this doc
        return True
    return _keeps_link(edit, hit) and bool(hit["link"]) and edit["old"] in ids and not _leads_to_doc(hit["link"], ids[edit["old"]])


def _keeps_link(edit: dict[str, Any], hit: dict[str, Any]) -> bool:
    """Whether the link that stands there now was there before, or a person made it since. nn-gdocs links each doc's title in a new text."""
    made_by_nn_gdocs = not hit["link"] or (edit["new_title_of"] and _leads_to_doc(hit["link"], edit["new_title_of"]))
    return edit["is_link"] or not made_by_nn_gdocs


def _are_near(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether a change to one of these places changes the words around the other."""
    (start, end), (other_start, other_end) = _span(one), _span(other)
    return one["paragraph"] == other["paragraph"] and start - other_end < CONTEXT_CHARS and other_start - end < CONTEXT_CHARS


def _place(edit: dict[str, Any]) -> tuple[str, str, str]:
    return edit["new"], edit["before"], edit["after"]


def undo_title(docs: Docs, step: dict[str, Any]) -> list[str]:
    left = _problems(docs.call("rename", step["doc"], "--title", step["before"], "--expect-title", step["after"], "--titles_only"))
    if not left:
        docs.journal.undone(step["step"])
    return left


if __name__ == "__main__":
    sys.stderr.write("Run the tool instead: uv run python -m nn.tools.meta_tools.rename_or_move_everywhere --help\n")
    sys.exit(2)
