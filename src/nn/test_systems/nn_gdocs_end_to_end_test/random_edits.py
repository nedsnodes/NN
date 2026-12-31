"""Random edits of a real Google Doc with nn-gdocs, checked after each step against this file's own record of the doc.

A run is a series of episodes. Each episode writes the same kind of page anew, without nn-gdocs, and then does a few random
reads, edits, suggestions, comments and table changes with it. After each step it reads the doc from Google itself, also without
nn-gdocs, and compares: words, kind and level of each paragraph, list numbers, links, bold and code font, table rows, where each
comment stands, and what the doc would be with its open suggestions accepted and rejected. So a fault in what nn-gdocs reads can't
hide a fault in what it writes. The seed and the episode's number give the same steps again.

The record promises only what tools__contract, sections 2 and 4, promise; what they leave open is not tried.
"""

from __future__ import annotations

import copy
import json
import queue
import random
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from nn.test_systems.nn_gdocs_end_to_end_test.google_doc import (
    GoogleDoc,
    GoogleUnavailableError,
    MismatchError,
    check_no_stray_format,
    describe_doc,
    pending_suggestions,
    read_runs,
    span,
    tab_of,
    text_at,
)
from nn.test_systems.nn_gdocs_end_to_end_test.page_record__common import (
    HEADER_LINES,
    PLAIN,
    TERM,
    Change,
    Edit,
    Look,
    Page,
    Paragraph,
    Table,
    describe_page,
    give_kind,
    in_order,
    put_beside,
    put_in_place,
    swap_words,
)

GOOGLE_UNAVAILABLE = re.compile(
    r"HTTP (5\d\d|429)|timed? ?out|Temporary failure|Connection (reset|refused|aborted)|Name or service not known|Network error|Transient error|rateLimitExceeded|userRateLimitExceeded|RATE_LIMIT_EXCEEDED",
    re.IGNORECASE,
)
COMMAND_LIMIT_S = 120
STEPS_IN_AN_EPISODE = 6
CONSONANTS, VOWELS = "bdfgklmnprstvz", "aiou"


def says_google_is_unavailable(exit_code: int, stdout: str, stderr: str) -> bool:
    """Whether nn-gdocs ended because of Google or the network. A 403 without permission or a 404 isn't that."""
    return exit_code == 2 and GOOGLE_UNAVAILABLE.search(stdout + stderr) is not None


def show_difference(expected: Sequence[str], found: Sequence[str]) -> str:
    """The lines that differ, with the line above them."""
    start = next((number for number, (one, two) in enumerate(zip(expected, found, strict=False)) if one != two), min(len(expected), len(found)))
    end = 0
    while end < min(len(expected), len(found)) - start and expected[-1 - end] == found[-1 - end]:
        end += 1
    above = max(0, start - 1)
    return "\n".join(
        [f"  must be: {line}" for line in expected[above : len(expected) - end]] + [f"  is:      {line}" for line in found[above : len(found) - end]]
    )


class Episode:
    """A page written anew and a few random steps on it. All that happens is in log, so that a failure can be understood without running it again."""

    def __init__(self, nn_gdocs: Sequence[str], google: GoogleDoc, seed: str, folder: Path) -> None:
        self.nn_gdocs = [*nn_gdocs, "--account", google.account]
        self.google = google
        self.random = random.Random(seed)
        self.folder = folder
        self.log: list[str] = []
        self.used_words: set[str] = set()
        self.keys = 0
        self.edits: list[Edit] = []
        self.comments: dict[str, str] = {}
        self.commented: set[int] = set()
        self.first_page, self.table = self.make_page()

    # -- making things up --

    def word(self) -> str:
        """Six letters, so that no word is part of another."""
        while True:
            word = "".join(self.random.choice(letters) for letters in (CONSONANTS, VOWELS) * 3)
            if word not in self.used_words:
                self.used_words.add(word)
                return word

    def words(self, least: int = 3, most: int = 6) -> str:
        return " ".join(self.word() for _ in range(self.random.randint(least, most)))

    def paragraph(self, kind: str, words: str | None = None, look: Look = PLAIN, **more: int) -> Paragraph:
        self.keys += 1
        return Paragraph(self.keys, kind, [(words or self.words(), look)], **more)

    def make_page(self) -> tuple[Page, Table]:
        linked = self.paragraph("normal")
        linked.runs = [(self.words(2, 3) + " ", PLAIN), (self.words(3, 3), Look(link=f"https://example.com/{self.word()}")), (" " + self.words(2, 3), PLAIN)]
        bold = self.paragraph("normal")
        bold.runs = [(self.words(2, 3) + " ", PLAIN), (self.words(2, 2), Look(bold=True)), (" " + self.words(2, 3), PLAIN)]
        parts = [
            [self.paragraph(self.random.choice(("h1", "h2"))), self.paragraph("normal"), linked],
            [self.paragraph("bullet"), self.paragraph("bullet"), self.paragraph("bullet", level=1), self.paragraph("bullet")],
            [self.paragraph("number", list_key=1) for _ in range(self.random.randint(3, 4))],
            [self.paragraph("h3"), bold],
            [self.paragraph("normal", look=Look(code=True)) for _ in range(3)],
        ]
        self.random.shuffle(parts)
        page = [paragraph for part in parts for paragraph in (*part, self.paragraph("normal"))]
        # The first paragraphs are normal text, so that a change right below the table is ordinary use.
        page = [self.paragraph("normal"), self.paragraph("normal"), *page]
        table = [[self.word(), self.word(), self.word()]] + [[self.word(), self.words(1, 2), self.words(1, 2)] for _ in range(3)]
        return page, table

    # -- the record --

    def page(self, *, with_suggestions: bool) -> Page:
        page = copy.deepcopy(self.first_page)
        for edit in self.edits:
            if with_suggestions or not edit.pending:
                edit.apply(page)
        return page

    def pending_keys(self) -> set[int]:
        return {key for edit in self.edits if edit.pending for key in edit.touched}

    def free(self, wanted: Callable[[Paragraph], bool] = lambda _paragraph: True) -> Paragraph | None:
        """A random paragraph without pending changes that is as wanted. The last one is left out, because its line break can't go."""
        taken = self.pending_keys()
        found = [paragraph for paragraph in self.page(with_suggestions=False)[:-1] if paragraph.key not in taken and wanted(paragraph)]
        return self.random.choice(found) if found else None

    def free_pair(self, wanted: Callable[[Paragraph, Paragraph], bool]) -> tuple[Paragraph, Paragraph] | None:
        """Two paragraphs beside each other, also when the open suggestions are accepted."""
        taken = self.pending_keys()
        now, then = self.page(with_suggestions=False), self.page(with_suggestions=True)
        beside = {(one.key, two.key) for one, two in pairwise(then)}
        found = [(one, two) for one, two in pairwise(now[:-1]) if (one.key, two.key) in beside and not {one.key, two.key} & taken and wanted(one, two)]
        return self.random.choice(found) if found else None

    # -- nn-gdocs --

    def call(self, *arguments: str, exit_codes: Sequence[int] = (0,)) -> dict:
        self.log.append(" ".join(json.dumps(part, ensure_ascii=False) if re.search(r"\s|^$", part) else part for part in arguments))
        try:
            done = subprocess.run([*self.nn_gdocs, *arguments], capture_output=True, text=True, timeout=COMMAND_LIMIT_S, check=False)
        except subprocess.TimeoutExpired:
            raise GoogleUnavailableError(f"nn-gdocs {arguments[0]} timed out after {COMMAND_LIMIT_S} seconds") from None
        except OSError as error:  # says nothing about what nn-gdocs does; whether the pull request is at fault shows when main's is tried
            raise GoogleUnavailableError(f"nn-gdocs couldn't be started: {error}") from None
        answer = done.stdout.strip() or done.stderr.strip()
        if done.returncode not in exit_codes:
            kind = GoogleUnavailableError if says_google_is_unavailable(done.returncode, done.stdout, done.stderr) else MismatchError
            raise kind(f"nn-gdocs {arguments[0]} ended with exit {done.returncode}, expected {' or '.join(map(str, exit_codes))}: {answer[-700:]}")
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise MismatchError(f"nn-gdocs {arguments[0]} printed no JSON: {answer[-300:]}") from None

    def apply_list(self, changes: list[dict], mode: str) -> dict:
        file = self.folder / "changes.json"
        file.write_text(json.dumps(changes), encoding="utf-8")
        self.log.append(f"changes.json: {json.dumps(changes, ensure_ascii=False)}")
        return self.call("doc_change_list_apply", self.google.doc_id, "--changes", str(file), "--mode", mode)

    # -- the comparison --

    def check(self) -> dict:
        """Compare the doc with the record. Returns the doc as Google gives it with the suggestions in it."""
        raw = self.google.read()
        has_pending = bool(pending_suggestions(raw))
        views = [
            ("with the suggestions accepted", "PREVIEW_SUGGESTIONS_ACCEPTED", True),
            ("with the suggestions rejected", "PREVIEW_WITHOUT_SUGGESTIONS", False),
        ]
        if not has_pending and not any(edit.pending for edit in self.edits):
            views = [("without any suggestion", "", False)]
        for name, view, with_suggestions in views:
            found = describe_doc(self.google.read(view) if view else raw)
            expected = describe_page(self.page(with_suggestions=with_suggestions), self.table)
            if found != expected:
                raise MismatchError(f"the doc {name} isn't as it must be:\n{show_difference(expected, found)}")
        self.check_comments(raw)
        check_no_stray_format(raw)
        return raw

    def check_comments(self, raw: dict) -> None:
        places = tab_of(raw).get("commentAnchors", {})
        open_now = {thread["headPost"]["content"]: thread for thread in raw.get("comments", []) if thread.get("status") == "OPEN"}
        for text, words in self.comments.items():
            if text not in open_now:
                raise MismatchError(f"the comment {text!r} on {words!r} is gone")
            ranges = places.get(open_now[text].get("anchorId"), {}).get("ranges", [])
            on = "".join(text_at(raw, place["startIndex"], place["endIndex"]) for place in ranges)
            if on != words:
                raise MismatchError(f"the comment {text!r} stands on {on!r}, not on {words!r}")

    def check_read(self) -> None:
        """What nn-gdocs itself reads must be the same page: the marks, the numbers, the links and the table."""
        text = self.call("read", self.google.doc_id)["text"]
        expected = []
        for line, paragraph in zip(describe_page(self.page(with_suggestions=True), [["", ""]])[1:], self.page(with_suggestions=True), strict=True):
            words = "".join(f"[{words}]({look.link})" if look.link else words for words, look in paragraph.runs)
            if paragraph.kind.startswith("h"):
                words = "#" * int(paragraph.kind[1]) + f" {words}"
            elif paragraph.kind == "bullet" and paragraph.level == 0:
                words = f"- {words}"
            elif paragraph.kind == "number":
                words = f"{line.split()[1]}. {words}"
            expected.append(words)
        expected[:0] = ["| " + " | ".join(row) + " |" for row in self.table]
        found = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("| ---") and line not in HEADER_LINES]
        if found != expected:
            raise MismatchError(f"nn-gdocs read doesn't show the page as it is:\n{show_difference(expected, found)}")

    # -- the changes that can be asked for --

    def change_words(self) -> Change | None:
        paragraph = self.free(lambda one: one.key not in self.commented)
        if not paragraph:
            return None
        text, _look = self.random.choice([run for run in paragraph.runs if run[0].strip()])
        old = self.random.choice(text.split())
        new = self.words(1, 2)
        return Change({"op": "replace", "find": old, "text": new}, Edit(swap_words(paragraph.key, old, new), {paragraph.key}, changed_words=new))

    def change_lines(self) -> Change | None:
        """As many new lines as old ones; one of them may stay as it is."""
        pair = self.free_pair(lambda one, two: one.is_uniform and two.is_uniform and not {one.key, two.key} & self.commented)
        if not pair:
            return None
        kept = self.random.choice((0, 1, None))
        new = [one.words if number == kept else self.words() for number, one in enumerate(pair)]
        swaps = [swap_words(one.key, one.words, words) for one, words in zip(pair, new, strict=True)]
        listed = {"op": "replace", "find": "\n".join(one.words for one in pair), "text": "\n".join(new)}
        return Change(listed, Edit(in_order(*swaps), {one.key for one in pair}))

    def change_number_of_lines(self) -> Change | None:
        """One line stays, with its comments and links, and the other becomes two list items or headings."""
        first_stays = self.random.random() < 0.5

        def fits(one: Paragraph, two: Paragraph) -> bool:
            stays, goes = (one, two) if first_stays else (two, one)
            if goes.key in self.commented or not goes.is_uniform or goes.kind == "number" or goes.level or stays.kind == "number":
                return False
            return not goes.is_code or stays.kind == "normal"

        pair = self.free_pair(fits)
        if not pair:
            return None
        stays, goes = pair if first_stays else reversed(pair)
        kind, mark = self.random.choice((("bullet", "- "), ("h3", "### ")))
        new = [self.paragraph(kind) for _ in range(2)]
        lines = [mark + one.words for one in new]
        lines.insert(0 if first_stays else 2, stays.words)
        listed = {"op": "replace", "find": "\n".join(one.words for one in pair), "text": "\n".join(lines)}
        return Change(listed, Edit(put_in_place(goes.key, new), {stays.key, goes.key, *(one.key for one in new)}))

    def add_line(self) -> Change | None:
        below = self.random.random() < 0.6
        beside = self.free(lambda one: not one.runs[-1 if below else 0][1].bold and not one.is_code)
        if not beside:
            return None
        choices = ["bullet", "h3"]
        if not beside.is_list_item or below:
            choices.append("plain")
        if beside.kind == "number":
            choices.append("number")
        choice = self.random.choice(choices)
        if choice == "number":
            page = self.page(with_suggestions=True)
            items = [one.key for one in page if one.kind == "number" and one.list_key == beside.list_key]
            new = self.paragraph("number", list_key=beside.list_key)
            mark = f"{items.index(beside.key) + 1 + below}. "
        elif choice == "plain" and beside.is_list_item:  # it goes on with the list
            new, mark = self.paragraph(beside.kind, level=beside.level, list_key=beside.list_key), ""
        else:
            new = self.paragraph(choice.replace("plain", "normal"))
            mark = {"bullet": "- ", "h3": "### ", "plain": ""}[choice]
        touched = {beside.key, new.key}
        if below:  # below a heading, nn-gdocs puts the new line in at the start of the next paragraph, which then has a pending change too
            keys = [one.key for one in self.page(with_suggestions=True)]
            touched.add(keys[keys.index(beside.key) + 1])
        edit = Edit(put_beside(beside.key, [new], below=below), touched)
        anchor = beside.words.split()[-1 if below else 0]
        if below:
            return Change({"op": "insert_after", "find": anchor, "text": f"\n{mark}{new.words}"}, edit)
        return Change({"op": "insert_before", "find": anchor, "text": f"{mark}{new.words}\n"}, edit)

    def change_kind(self) -> Change | None:
        paragraph = self.free(lambda one: not one.level)
        if not paragraph:
            return None
        kind = self.random.choice([kind for kind in ("h2", "h4", "bullet", "normal") if kind != paragraph.kind])
        listed = {"op": "paragraph_kind_set", "find": paragraph.words.split()[0], "kind": "normal_text" if kind == "normal" else kind}
        return Change(listed, Edit(give_kind(paragraph.key, kind), {paragraph.key}))

    # -- the steps --

    def step_text(self) -> None:
        """One to three changes, as edits or as suggestions, in one command."""
        makers = [self.change_words, self.change_lines, self.change_number_of_lines, self.add_line, self.change_kind]
        weights = [2, 1, 3, 4, 2]
        suggest = self.random.random() < 0.5
        changes: list[Change] = []
        touched: set[int] = set()
        for maker in self.random.choices(makers, weights, k=self.random.choice((1, 1, 2, 3))):
            change = maker()
            if change and not change.edit.touched & touched and not self.are_beside(change.edit.touched, touched):
                changes.append(change)
                touched |= change.edit.touched
        if not changes:
            return
        for change in changes:
            change.edit.pending = suggest
        before = set(pending_suggestions(self.google.read())) if suggest else set()
        # Google can make a change right beside a suggestion part of that one. Only the result of a list then names the suggestion.
        names_needed = suggest and self.are_beside(touched, self.pending_keys())
        by_command = len(changes) == 1 and not names_needed and self.random.random() < 0.6
        command = self.command_of(changes[0].listed, suggest=suggest) if by_command else None
        if command:
            self.call(*command)
        else:
            answer = self.apply_list([change.listed for change in changes], "suggest" if suggest else "edit")
            for change, result in zip(changes, answer["changes"], strict=True):
                change.edit.suggestion_ids = set(result.get("suggestion_ids", []))
        self.edits += [change.edit for change in changes]
        raw = self.check()
        if not suggest:
            return
        new = set(pending_suggestions(raw)) - before
        if command:  # its result names no suggestions
            changes[0].edit.suggestion_ids = new
        elif not_named := new.difference(*(change.edit.suggestion_ids for change in changes)):
            raise MismatchError(f"the result doesn't name these suggestions that the command made: {', '.join(sorted(not_named))}")

    def are_beside(self, some: set[int], others: set[int]) -> bool:
        """Changes of one list that meet can overlap, which is refused. That isn't tried."""
        keys = [paragraph.key for paragraph in self.page(with_suggestions=True)]
        return any(one in some and two in others or one in others and two in some for one, two in pairwise(keys))

    def command_of(self, listed: dict, *, suggest: bool) -> list[str] | None:
        doc = self.google.doc_id
        if listed["op"] == "replace":
            return ["suggest-replace" if suggest else "edit-replace", doc, "--find", listed["find"], "--replace", listed["text"]]
        if listed["op"] == "insert_after":
            return ["suggest-insert" if suggest else "edit-insert", doc, "--after", listed["find"], "--text", listed["text"]]
        return None

    def step_append(self) -> None:
        suggest = self.random.random() < 0.5
        last = self.page(with_suggestions=True)[-1]
        if last.key in self.pending_keys():
            return
        kind, mark = self.random.choice((("bullet", "- "), ("h2", "## "), ("normal", "")))
        new = self.paragraph(kind)
        before = set(pending_suggestions(self.google.read()))
        self.call("edit-append", self.google.doc_id, "--text", f"\n{mark}{new.words}", *(["--suggest"] if suggest else []))
        edit = Edit(put_beside(last.key, [new], below=True), {last.key, new.key}, pending=suggest)
        self.edits.append(edit)
        edit.suggestion_ids = set(pending_suggestions(self.check())) - before

    def step_comment(self) -> None:
        paragraph = self.free(lambda one: one.key not in self.commented)
        if not paragraph:
            return
        words = " ".join(max((text for text, _look in paragraph.runs), key=len).split()[:2])
        text = f"remark {self.word()}"
        self.call("comment", self.google.doc_id, "--quote", words, "--text", text)
        self.comments[text] = words
        self.commented.add(paragraph.key)
        self.check()

    def step_settle(self) -> None:
        """Accept or reject what belongs to one pending change, a suggestion at a time in random order, together with the changes that share one with it."""
        waiting = [edit for edit in self.edits if edit.pending]
        if waiting:
            self.settle(self.random.choice(waiting), accept=self.random.random() < 0.7)
            self.check()

    def settle(self, first: Edit, *, accept: bool) -> None:
        together, ids = [first], set(first.suggestion_ids)
        while more := [edit for edit in self.edits if edit.pending and edit not in together and edit.suggestion_ids & ids]:
            together += more
            ids = ids.union(*(edit.suggestion_ids for edit in more))
        waiting = [suggestion_id for suggestion_id in pending_suggestions(self.google.read()) if suggestion_id in ids]
        for suggestion_id in self.random.sample(waiting, len(waiting)):
            if suggestion_id in pending_suggestions(self.google.read()):
                self.call("accept-suggestion" if accept else "reject-suggestion", self.google.doc_id, "--suggestion-id", suggestion_id)
        for edit in together:
            edit.pending = False
        if not accept:
            self.edits = [edit for edit in self.edits if edit not in together]

    def step_table(self) -> None:
        choice = self.random.choice(("rows", "rows", "cell", "delete"))
        rows = self.table
        if choice == "delete" and len(rows) > 3:
            row = self.random.randrange(1, len(rows))
            changes = [{"op": "table_row_delete", "row_key": rows[row][0]}]
            after = rows[:row] + rows[row + 1 :]
        elif choice == "cell":
            row, column = self.random.randrange(1, len(rows)), self.random.randrange(1, 3)
            new = self.words(2, 3)  # one word in place of a glossary term would stay green
            changes = [{"op": "table_cell_set", "row_key": rows[row][0], "column": rows[0][column], "text": new, "expect": rows[row][column]}]
            after = copy.deepcopy(rows)
            after[row][column] = new
        else:
            row = self.random.choice((0, 0, self.random.randrange(1, len(rows))))
            new_rows = [[self.word(), self.words(1, 2), self.random.choice((TERM, self.words(2, 3)))] for _ in range(self.random.randint(1, 2))]
            changes = [{"op": "table_row_insert", "find": rows[row][0], "cells": cells} for cells in new_rows]
            after = rows[: row + 1] + new_rows + rows[row + 1 :]
        self.apply_list(changes, "edit")
        self.table = after
        self.check()

    def step_draft(self) -> None:
        """Change a saved draft, while somebody else changes the doc, and apply it."""
        draft = Path(self.call("doc_draft_save", self.google.doc_id, "--dir", str(self.folder / f"draft_{len(self.log)}"))["draft"])
        lines = draft.read_text(encoding="utf-8").splitlines()
        page = self.page(with_suggestions=False)
        taken = self.pending_keys() | self.commented
        plain = [one for one in page[:-1] if one.key not in taken and one.is_uniform and not one.is_code and not one.level]
        if len(plain) < 4:
            return
        suggest = self.random.random() < 0.4
        others, changed, deleted = self.random.sample(plain, 3)
        first, second = page[0], page[1]
        if self.random.random() < 0.4 and first in plain and second in plain and changed not in (first, second):
            others, deleted = first, second  # right below the table, where most agents add things
        applies = []

        def line_of(paragraph: Paragraph) -> int:
            return next(number for number, line in enumerate(lines) if paragraph.words in line)

        touched = {changed.key, deleted.key}
        old = self.random.choice(changed.words.split())
        new_word = self.word()
        lines[line_of(changed)] = lines[line_of(changed)].replace(old, new_word)
        applies.append(swap_words(changed.key, old, new_word))
        kind, mark = self.random.choice((("bullet", "- "), ("normal", ""), ("h3", "### ")))
        added = self.paragraph(kind)
        lines.insert(line_of(deleted), mark + added.words)
        applies.append(put_beside(deleted.key, [added], below=False))
        lines.pop(line_of(deleted))
        applies.append(put_in_place(deleted.key, []))
        draft.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.log.append(f"in the draft: {old!r} became {new_word!r}, {mark + added.words!r} was added above {deleted.words!r}, and that line was deleted")
        if self.random.random() < 0.6:
            self.delete_as_somebody_else(others)
            self.edits.append(Edit(put_in_place(others.key, []), set()))
        before = set(pending_suggestions(self.google.read()))
        answer = self.call("doc_draft_apply", str(draft), "--mode", "suggest" if suggest else "edit")
        edit = Edit(in_order(*applies), touched | {added.key}, pending=suggest)
        self.edits.append(edit)
        named = {suggestion_id for change in answer.get("changes", []) for suggestion_id in change.get("suggestion_ids", [])}
        edit.suggestion_ids = (set(pending_suggestions(self.check())) - before) | named

    def delete_as_somebody_else(self, paragraph: Paragraph) -> None:
        raw = self.google.read()
        for element in tab_of(raw)["body"]["content"]:
            if "paragraph" in element and "".join(text for text, _look in read_runs(element["paragraph"])) == paragraph.words:
                self.google.write([{"deleteContentRange": {"range": span(element["startIndex"], element["endIndex"])}}], raw)
                self.log.append(f"somebody else deleted the line {paragraph.words!r}")
                return
        raise MismatchError(f"the line {paragraph.words!r} isn't in the doc")

    def step_refusal(self) -> None:
        """A change that must be refused, and must leave the doc as it is."""
        suggested = [edit.changed_words for edit in self.edits if edit.pending and edit.changed_words]
        if suggested:
            self.call("suggest-replace", self.google.doc_id, "--find", self.random.choice(suggested), "--replace", self.word(), exit_codes=(1,))
        else:
            self.call("edit-replace", self.google.doc_id, "--find", self.word(), "--replace", self.word(), exit_codes=(1,))
        self.check()

    def run(self) -> None:
        self.google.write_page(self.first_page, self.table)
        found, expected = describe_doc(self.google.read()), describe_page(self.first_page, self.table)
        if found != expected:
            raise RuntimeError(f"the test itself didn't write its first page as it should:\n{show_difference(expected, found)}")
        steps = [self.step_text, self.step_append, self.step_comment, self.step_settle, self.step_table, self.step_draft, self.step_refusal]
        for step in self.random.choices(steps, [6, 1, 1.5, 2, 2, 1.5, 0.7], k=STEPS_IN_AN_EPISODE):
            step()
        self.check_read()
        while waiting := [edit for edit in self.edits if edit.pending]:
            self.settle(self.random.choice(waiting), accept=self.random.random() < 0.8)
        self.check()


@dataclass
class RandomEditsReport:
    seed: str
    episodes: int = 0
    seconds: float = 0
    failures: list[dict] = field(default_factory=list)  # each has episode, reason and steps
    interrupted: list[dict] = field(default_factory=list)  # like failures: the episodes that Google or the network, or a hanging nn-gdocs, cut short
    unavailable: str = ""  # why the run wasn't done to its end, if so: then it says nothing about nn-gdocs


def run_random_edits(
    nn_gdocs: Sequence[str],
    lanes: Sequence[tuple[str, str]],
    seed: str,
    episodes: Sequence[int],
    limit_s: float,
    open_doc: Callable[[str, str], GoogleDoc] = GoogleDoc,
    make_episode: Callable[[Sequence[str], GoogleDoc, str, Path], Episode] = Episode,
) -> RandomEditsReport:
    """Run the episodes, on all lanes at the same time; none begins after limit_s seconds. A failure ends its episode, not the run.

    A lane is a doc and the account that changes it. Google limits the requests of each account, so each lane has its own.
    """
    report = RandomEditsReport(seed)
    began = time.monotonic()
    waiting = queue.SimpleQueue()
    for number in episodes:
        waiting.put(number)

    def work(doc_id: str, account: str) -> None:
        google = open_doc(doc_id, account)
        google.delete_comments()  # those of the run before
        while time.monotonic() - began <= limit_s and not report.unavailable:
            try:
                number = waiting.get_nowait()
            except queue.Empty:
                return
            with tempfile.TemporaryDirectory(prefix="nn-gdocs-random-edits-") as folder:
                episode = make_episode(nn_gdocs, google, f"{seed}/{number}", Path(folder))
                try:
                    episode.run()
                except MismatchError as error:
                    report.failures.append({"episode": number, "reason": str(error), "steps": episode.log})
                except GoogleUnavailableError as error:
                    report.interrupted.append({"episode": number, "reason": str(error), "steps": episode.log})
                    report.unavailable = str(error)
                    return
            report.episodes += 1

    with ThreadPoolExecutor(len(lanes)) as pool:
        for lane in [pool.submit(work, *lane) for lane in lanes]:
            try:
                lane.result()
            except GoogleUnavailableError as error:
                report.unavailable = str(error)
    if report.episodes < len(episodes) and not report.unavailable:
        report.unavailable = f"only {report.episodes} of {len(episodes)} episodes were done in {limit_s} seconds"
    report.failures.sort(key=lambda failure: failure["episode"])
    report.seconds = round(time.monotonic() - began, 1)
    return report


if __name__ == "__main__":
    sys.stderr.write("nn_gdocs_end_to_end_test: run it as a package: uv run python -m nn.test_systems.nn_gdocs_end_to_end_test NUMBER\n")
    sys.exit(2)
