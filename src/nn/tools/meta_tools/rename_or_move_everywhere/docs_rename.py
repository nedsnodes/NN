"""Rename in Google Docs: titles, Drive folders and text, and take it back. All reads and writes go through nn-gdocs.

Nothing is written into a doc that the caller didn't allow. A place that nn-gdocs refuses is reported, and a second run tries it again.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Any

from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.tools.meta_tools.rename_or_move_everywhere.journal import Journal
from nn.tools.meta_tools.rename_or_move_everywhere.name_matching import NameMatcher
from nn.tools.meta_tools.rename_or_move_everywhere.rename_or_move_everywhere import Change, Job, changes_in, why_kept, with_changes

DOC_TEXT, TITLE = "doc_text", "title"  # the kinds of steps in the journal
ALL, NAMES, SENTENCES = "all", "names", "sentences"
GOOGLE_DOC = "application/vnd.google-apps.document"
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


def rename_titles(docs: Docs, job: Job, scope: DocsScope, *, dry_run: bool) -> dict[str, Any]:
    """Rename the docs, and then the Drive folders named in the names file. The words of links to them are text, which rename_text changes."""
    matcher = NameMatcher(job.renames)
    wanted, left = [], []
    files = docs.call("list-folder", scope.folder_id)["files"]
    for file in files:
        title = file["name"]
        if not scope.allows(file["id"]) or why_kept(f"doc:{title}", job):
            continue
        changes, open_hits = changes_in(title, title, matcher, job.decisions, is_code=True)
        left += [f"{title}: {hit.longer_name!r} in the title needs a decision" for hit in open_hits]
        if changes and file["mimeType"] == GOOGLE_DOC:
            wanted.append({"id": file["id"], "old": title, "new": with_changes(title, changes)})
        elif changes:
            left.append(f"{title} isn't a Google Doc, so its title stays; rename it by hand if it should change")
    report: dict[str, Any] = {"titles": [], "folders": [], "changed": False, "left": left}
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
    if result.get("changed") is False:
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

    @property
    def key(self) -> tuple[str, int]:
        return self.old, self.occurrence

    def fields(self) -> dict[str, Any]:
        return vars(self)


def _context(paragraph: str, start: int, end: int) -> tuple[str, str]:
    plain = _TIMES.sub(lambda time: "0" * len(time[0]), paragraph)
    return plain[max(0, start - CONTEXT_CHARS) : start], plain[end : end + CONTEXT_CHARS]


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
    return hit["occurrence"] is not None and not hit["overlaps_pending_suggestion"]


def _span(hit: dict[str, Any]) -> tuple[int, int]:
    return hit["start_in_paragraph"], hit["start_in_paragraph"] + len(hit["text"])


def edits_of(
    doc: dict[str, Any], tab_id: str, matcher: NameMatcher, job: Job, what: str, *, refused: Collection[tuple[str, int]] = ()
) -> tuple[list[Edit], list[str]]:
    """The edits of one tab, from the places docs_text_find gave, and the places that no edit can change now. refused are edits that weren't made."""
    title = doc["title"]
    hits = [hit for hit in doc["hits"] if hit["tab_id"] == tab_id]
    left = set()
    planned: dict[str, dict[tuple[int, int], Change]] = {}
    for paragraph in {hit["paragraph"] for hit in hits}:
        changes, open_hits = changes_in(title, paragraph, matcher, job.decisions, is_code=False)
        left |= {f"{title}: {open_hit.longer_name!r} needs a decision, in {paragraph[:120]!r}" for open_hit in open_hits}
        wanted = [change for change in changes if what == ALL or change.is_sentence == (what == SENTENCES)]
        by_hand = [change for change in wanted if not change.new.strip() or "\n" in change.new or "](" in change.new]
        left |= {f"{title}: undo couldn't find {change.new!r} again, so make this change by hand, in {paragraph[:120]!r}" for change in by_hand}
        planned[paragraph] = {(change.start, change.end): change for change in wanted if change not in by_hand}
    for hit in hits:
        if not _can_change(hit) and _span(hit) in planned[hit["paragraph"]]:
            why = "a pending suggestion touches it" if hit["overlaps_pending_suggestion"] else "it holds a picture or the like"
            left.add(f"{title}: {hit['text']!r} can't be changed, because {why}, in {hit['paragraph'][:120]!r}")

    news = {change.new for changes in planned.values() for change in changes.values()}
    edits = []
    alike: dict[tuple[str, str, str], list[Edit | None]] = defaultdict(list)  # every place that then holds a new name, in the doc's order
    for group in _by_paragraph(hits):
        paragraph = group[0]["paragraph"]
        made = [(planned[paragraph][_span(hit)], hit) for hit in group if _span(hit) in planned[paragraph] and (hit["text"], hit["occurrence"]) not in refused]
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


def _texts_to_find(job: Job, matcher: NameMatcher) -> list[str]:
    """Every spelling of an old name that a text search can find, and the new names, so that undo can tell what stood there before."""
    decided = [text for decision in job.decisions if decision.new is not None for text in (decision.find, decision.new)]
    names = [text for rename in job.renames for text in (rename.new, *matcher.spellings(rename.old))]
    return [text for text in [*names, *decided] if text.strip() and "\n" not in text]


def rename_text(docs: Docs, job: Job, scope: DocsScope, *, dry_run: bool) -> dict[str, Any]:
    matcher = NameMatcher(job.renames)
    report: dict[str, Any] = {"edits": {}, "kept": {}, "changed": False, "left": [], "seen": []}
    jobs = []
    # The names file knows the docs by their titles from before the rename.
    old_titles = {step["doc"]: step["before"] for step in docs.journal.steps.values() if step["kind"] == TITLE and step["state"] != "undone"}
    for doc in docs.find(_texts_to_find(job, matcher), scope.mode):
        report["seen"].append(doc["document_id"])
        doc["title"] = old_titles.get(doc["document_id"], doc["title"])
        if why := why_kept(f"doc:{doc['title']}", job):
            report["kept"][doc["title"]] = f"{why} ({len(doc['hits'])} places)"
            continue
        if not scope.allows(doc["document_id"]):
            if scope.only is None:
                report["kept"][doc["title"]] = f"the user must say yes to each change; then give its ID in --docs ({len(doc['hits'])} places)"
            continue
        for link in doc["link_hits"]:
            changes, open_hits = changes_in(doc["title"], link["address"], matcher, job.decisions, is_code=True)
            if changes:
                report["left"].append(f"{doc['title']}: the link {link['words']!r} leads to {link['address']}; change it with nn-gdocs edit-link")
            report["left"] += [f"{doc['title']}: {hit.longer_name!r} needs a decision, in the link address {link['address']}" for hit in open_hits]
        for tab_id in dict.fromkeys(hit["tab_id"] for hit in doc["hits"]):
            edits, left = edits_of(doc, tab_id, matcher, job, scope.what)
            report["left"] += left
            if edits:
                report["edits"][doc["title"]] = report["edits"].get(doc["title"], 0) + len(edits)
                jobs.append((doc, tab_id, edits))
    if dry_run:
        report["planned"] = [{"title": doc["title"], "tab_id": tab_id, "edits": [edit.fields() for edit in edits]} for doc, tab_id, edits in jobs]

    def edit_tab(work: tuple[dict[str, Any], str, list[Edit]]) -> tuple[bool | None, list[str]]:
        doc, tab_id, edits = work
        return _edit_tab(
            docs, doc, tab_id, edits, lambda refused: edits_of(doc, tab_id, matcher, job, scope.what, refused=refused)[0], mode=scope.mode, dry_run=dry_run
        )

    with ThreadPoolExecutor(DOCS_AT_ONCE) as pool:
        for changed, problems in pool.map(edit_tab, jobs):
            report["left"] += problems
            report["changed"] = _either(report["changed"], changed)
    return report


def _edit_tab(
    docs: Docs, doc: dict[str, Any], tab_id: str, edits: Sequence[Edit], made: Callable[[set[tuple[str, int]]], list[Edit]], *, mode: str, dry_run: bool
) -> tuple[bool | None, list[str]]:
    """Make the edits; made gives them again without the refused occurrences, for what undo must look for. Return what nn-gdocs says of changed, and problems."""
    changes = [{"op": "replace", "find": edit.old, "text": edit.new, "occurrence": edit.occurrence} for edit in edits]
    command = ("doc_change_list_apply", doc["document_id"], "--changes", "-", "--tab", tab_id, "--mode", mode)
    title = doc["title"]
    if dry_run:
        result = docs.call(*command, "--dry-run", stdin=changes)
        return any(change["status"] == "would_apply" for change in result.get("changes") or []), [f"{title}: {problem}" for problem in _problems(result)]
    suggests = any(hit["write_mode"] == "SUGGEST" for hit in doc["hits"] if hit["tab_id"] == tab_id)
    older = {suggestion for item in _pending(docs, doc["document_id"], tab_id) for suggestion in item["ids"]} if suggests else set()
    known = {"older": sorted(older)} if suggests else {}  # so that undo can tell the suggestions of a write that gave no answer
    step = docs.journal.start(DOC_TEXT, doc=doc["document_id"], title=title, tab_id=tab_id, edits=[edit.fields() for edit in edits], suggestions=[], **known)
    result = docs.call(*command, stdin=changes)
    problems = [f"{title}: {problem}" for problem in _problems(result)]
    outcomes = {change["index"]: change for change in result.get("changes") or []}
    # A change that was refused left nothing; one that couldn't be checked may stand, so undo looks for it.
    stands = {index for index, change in outcomes.items() if change["status"] in ("applied", "unverified")}
    if not stands:
        docs.journal.undone(step)
        return result.get("changed"), problems
    suggested = {index: set(outcomes[index].get("suggestion_ids") or ()) for index in stands}
    own = {suggestion for ids in suggested.values() for suggestion in ids} - older
    problems += [
        f"{title}: {edits[index].new!r} became part of an older suggestion, {', '.join(sorted(ids & older))}, which undo will leave"
        for index, ids in suggested.items()
        if ids & older
    ]
    standing = [
        edit for edit in made({edit.key for n, edit in enumerate(edits) if n not in stands}) if edit.key not in {edits[n].key for n in stands if suggested[n]}
    ]
    docs.journal.done(step, edits=[edit.fields() for edit in standing], suggestions=sorted(own))
    if own:
        docs.journal.done(step, suggestions=sorted({*own, *_link_suggestions(_pending(docs, doc["document_id"], tab_id), own, older)}))
    for index in sorted(stands):
        paragraph = outcomes[index].get("paragraph")
        edit = edits[index]
        if paragraph is not None and not paragraph.endswith("…") and edit.new not in paragraph:  # nn-gdocs cuts a long paragraph there
            problems.append(f"{title}: change {index} ({edit.old!r} to {edit.new!r}) isn't where it should be; read the doc around {paragraph[:120]!r}")
    return result.get("changed"), problems


def _pending(docs: Docs, document_id: str, tab_id: str) -> list[dict[str, Any]]:
    return docs.call("read", document_id, "--tab", tab_id).get("suggestions") or []


def _link_suggestions(pending: Sequence[dict[str, Any]], own: set[str], older: set[str]) -> set[str]:
    """Suggesting new words for a part of a link also makes a suggestion on the rest of the link, which doc_change_list_apply doesn't report."""
    ends = {item["start"] + len(item["text"]) for item in pending if own & set(item["ids"])}
    starts = {item["start"] for item in pending if own & set(item["ids"])}
    return {
        suggestion
        for item in pending
        if item["type"] == "style" and item.get("url") and (item["start"] in ends or item["start"] + len(item["text"]) in starts)
        for suggestion in item["ids"]
        if suggestion not in older
    }


def undo_doc_steps(docs: Docs, steps: Sequence[dict[str, Any]]) -> list[str]:
    """Take the text changes of these steps back, the newest first. What can't be taken back now stays in the journal for the next undo.

    The words around a change are those just after its own step, so of two steps on one tab, the older waits until the newer is undone.
    """
    left = []
    waiting = list(steps)
    while waiting:
        batch: dict[tuple[str, str], dict[str, Any]] = {}
        for step in waiting:
            batch.setdefault((step["doc"], step["tab_id"]), step)
        waiting = [step for step in waiting if not any(step is taken for taken in batch.values())]
        news = [edit["new"] for step in batch.values() for edit in step["edits"]]
        found = {doc["document_id"]: doc for doc in docs.find(news, "edit")} if news else {}
        for step in batch.values():
            left += _undo_doc_step(docs, step, found.get(step["doc"], {}).get("hits", ()))
    return left


def _undo_doc_step(docs: Docs, step: dict[str, Any], hits: Iterable[dict[str, Any]]) -> list[str]:
    number, title = step["step"], step["title"]
    left, kept = [], []
    suggestions = step["suggestions"] or (_suggestions_without_answer(docs, step) if step["state"] == "started" and "older" in step else [])
    pending = {one for item in _pending(docs, step["doc"], step["tab_id"]) for one in item["ids"]} if suggestions else set()
    if not step.get("undoing"):  # else a former undo deleted those that are gone
        gone = [suggestion for suggestion in suggestions if suggestion not in pending]
        left += [f"{title}: suggestion {suggestion} was accepted or rejected since; look whether an old name must go back there" for suggestion in gone]
    if suggestions:
        docs.journal.done(number, undoing=True)
    for suggestion in [one for one in suggestions if one in pending]:
        if reasons := docs.call("delete-suggestion", step["doc"], "--suggestion-id", suggestion).get("reasons"):
            left += [f"{title}: suggestion {suggestion} wasn't deleted: {reason}" for reason in reasons]
            kept.append(suggestion)
    changes, sent, remaining, problems = _edits_back(step, hits)
    left += problems
    if changes:
        docs.journal.done(number, suggestions=kept, undoing=True)  # if the answer doesn't come, the next undo may find these places put back
        result = docs.call("doc_change_list_apply", step["doc"], "--changes", "-", "--tab", step["tab_id"], "--mode", "edit", stdin=changes)
        left += [f"{title}: {problem}" for problem in _problems(result)]
        back = {change["index"] for change in result.get("changes") or [] if change["status"] in ("applied", "unverified")}
        remaining += [edit for n, edit in enumerate(sent) if n not in back]
    if kept or remaining:
        docs.journal.done(number, edits=remaining, suggestions=kept, undoing=False)
    else:
        docs.journal.undone(number)
    return left


def _suggestions_without_answer(docs: Docs, step: dict[str, Any]) -> list[str]:
    """The suggestions that a write made which never gave its answer: they are newer than the step, and hold one of its new texts."""
    pending = _pending(docs, step["doc"], step["tab_id"])
    older = set(step["older"])
    news = {edit["new"] for edit in step["edits"]}
    own = {suggestion for item in pending if item["type"] == "insertion" and item["text"] in news for suggestion in item["ids"]} - older
    return sorted({*own, *_link_suggestions(pending, own, older)})


def _edits_back(step: dict[str, Any], hits: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """The changes that put the old words back, the edits they are for, the edits that must stay, and why."""
    may_be_gone = step["state"] == "started" or step.get("undoing")  # the edit was never made, or is taken back already
    standing = defaultdict(list)
    for hit in hits:
        if hit["tab_id"] == step["tab_id"]:
            standing[hit["text"], *_context(hit["paragraph"], *_span(hit))].append(hit)
    ready, blocked, gone, problems = [], [], [], []
    for edit in step["edits"]:
        places = standing[edit["new"], edit["before"], edit["after"]]
        if len(places) == edit["alike"]:
            (ready if _can_change(places[edit["nth"]]) else blocked).append((edit, places[edit["nth"]]))
        elif places or not may_be_gone:
            gone.append(edit)
            problems.append(
                f"{step['title']}: {edit['new']!r} was {edit['old']!r} between {edit['before']!r} and {edit['after']!r}; "
                f"the rename left {edit['alike']} such places and now there are {len(places)}, so it stays"
            )
    # What stands near a blocked place waits with it, because undo finds each place by the words around it.
    waiting = list(blocked)
    for edit, _ in waiting:
        near = [item for item in ready if item[0]["new"] in edit["before"] + edit["after"] or _place(item[0]) == _place(edit)]
        waiting += near
        ready = [item for item in ready if item not in near]
    problems += [
        f"{step['title']}: {edit['new']!r} can't be put back while a pending suggestion or a picture is on it, in {hit['paragraph'][:120]!r}"
        for edit, hit in blocked
    ]
    changes = [{"op": "replace", "find": edit["new"], "text": edit["old"], "occurrence": hit["occurrence"]} for edit, hit in ready]
    return changes, [edit for edit, _ in ready], [*gone, *(edit for edit, _ in waiting)], problems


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
