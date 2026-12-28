"""tools__contract, section 2, "What every edit keeps": random edits, at the edges of unlike neighbors, lose nothing outside the edit.

Each edit has fixed seeds. The doc's words are all different, so each word of the old doc is either in the text that the edit replaces, or must be there
once afterwards, in the same order, with its link, its comments and the pending suggestions of others. The looks of the lines that an edit writes aren't
checked, because few of them are promised.
"""

from __future__ import annotations

import copy
import json
import random
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

GROUPS, EDITS_IN_A_GROUP = 8, 200
CODE_EDGE = "\ue907"  # stands at both ends of one of Google's own code blocks
STYLES = {"heading": "HEADING_2", "deep heading": "HEADING_4"}
KINDS = [
    "heading",
    "deep heading",
    "bullet",
    "nested bullet",
    "number",
    "nested number",
    "letter",
    "text",
    "text",
    "empty",
    "table",
    "typed code",
    "code block",
]
FEATURES = ["link", "comment", "chip", "picture", "others' insertion", "others' deletion"]
EDGES = ["line start", "line end", "over a line break", "end of the doc", "end of a cell", "inside a line"]
COMMANDS = ["edit-replace", "suggest-replace", "edit-insert", "suggest-insert", "edit-append", "edit-link", "doc_change_list_apply", "doc_draft_apply"]
OPS = ["replace", "insert_after", "insert_before", "append", "paragraph_kind_set", "table_cell_set", "table_row_insert"]
MARKS = ["", "", "- ", "## ", "1. ", "2. "]


@dataclass
class Edit:
    """The text between two tokens of the old doc, and what comes in its place."""

    start: int
    end: int
    new: str = ""
    link: str | None = None  # for edit-link: the words stay, and get this address
    cells: list[str] | None = None  # a new table row
    only_kind: bool = False  # the words stay, and their paragraph gets another kind
    whole_lines: bool = False  # whole new lines beside a paragraph, which stays as it is
    op: str = ""  # its kind in a change list


@dataclass
class Trial:
    """One doc and one command."""

    google: Any
    rng: random.Random
    folder: Path
    used: set[str] = field(default_factory=set)
    hidden: tuple[str, ...] = ()  # the pending suggestions whose words the command doesn't see

    # The doc.

    def word(self) -> str:
        while True:
            word = "".join(self.rng.choice("bdfgklmnprstvz") + self.rng.choice("aeiou") for _ in range(3))
            if word not in self.used:
                self.used.add(word)
                return word

    def words(self, least: int, most: int) -> list[str]:
        return [self.word() for _ in range(self.rng.randint(least, most))]

    def paragraph(self, kind: str) -> list[dict[str, Any]]:
        """A paragraph of unlike pieces. The comments are added when the doc is there."""
        text, rng = self.google.text, self.rng
        pieces: list[list[dict[str, Any]]] = [text(f"{word} ") for word in self.words(3, 6)]
        for feature in rng.sample(FEATURES, rng.choice([0, 1, 2, 2])):
            place, words = rng.randrange(len(pieces) + 1), " ".join(self.words(1, 2))
            if feature == "link":
                piece = [*text(words, link=f"https://example.com/{self.word()}"), *text(" ")]
            elif feature == "comment":
                piece = text(f"{words} ")
                self.commented.append(words)
            elif feature == "chip":
                piece = [*self.google.chip("dateElement", words), *text(" ")]
            elif feature == "picture":
                piece = [*self.google.picture(), *text(" ")]
            else:
                suggestion = f"suggest.other{len(self.suggested)}"
                self.suggested.append(suggestion)
                piece = text(f"{words} ", **{"inserted_by" if "insertion" in feature else "deleted_by": suggestion})
            pieces.insert(place, piece)
        tokens = [token for piece in pieces for token in piece][:-1]
        return [*tokens, *text("\n", style=STYLES.get(kind), bullet=False if kind in STYLES or kind == "text" else kind)]

    def block(self, kind: str) -> list[dict[str, Any]]:
        text = self.google.text
        lines = [" ".join(self.words(1, 3)) + "\n" for _ in range(self.rng.randint(1, 3))]
        if kind == "empty":
            return text("\n")
        if kind == "table":
            return self.google.table(*([" ".join(self.words(1, 3)) for _ in range(2)] for _ in range(self.rng.randint(2, 3))))
        if kind == "typed code":
            return [*text("```\n"), *text("".join(lines), font="Roboto Mono"), *text("```\n")]
        if kind == "code block":
            return [*text(CODE_EDGE), *text("".join(lines), font="Roboto Mono"), *text(f"{CODE_EDGE}\n")]
        return self.paragraph(kind)

    def make_doc(self, tag: str, *, with_table: bool) -> Any:
        self.commented: list[str] = []
        self.suggested: list[str] = []
        kinds: list[str] = []
        while len(kinds) < 7:
            kind = self.rng.choice(KINDS)
            if not kinds or kind != kinds[-1]:
                kinds.append(kind)
        if with_table and "table" not in kinds:
            kinds.append("table")
        if kinds[-1] == "table":  # Google keeps a paragraph below each table
            kinds.append("text")
        doc = self.google.add(self.google.text(f"Owner: x · #{tag}\n"), *(self.block(kind) for kind in kinds))
        for number, words in enumerate(self.commented):
            doc.comment_on(words, f"comment.{number}", "The user")
        for suggestion in self.suggested:
            doc.add_thread("suggestion", suggestion, "The user")
        return doc

    # The edit.

    def places(self, tokens: list[dict[str, Any]]) -> list[tuple[int, int]]:
        """Where each word below the header starts and ends."""
        start, found = next(i for i, token in enumerate(tokens) if token.get("unit") == "\n") + 1, []
        for position in range(start, len(tokens)):
            if _is_letter(tokens[position]):
                if found and found[-1][1] == position:
                    found[-1] = (found[-1][0], position + 1)
                else:
                    found.append((position, position + 1))
        return found

    def is_at_an_edge(self, tokens: list[dict[str, Any]], place: tuple[int, int]) -> bool:
        beside = tokens[max(place[0] - 2, 0) : place[0]] + tokens[place[1] : place[1] + 2]
        inside = tokens[place[0]]
        return any(t["kind"] != "char" or t["unit"] == "\n" or _attributes(t) != _attributes(inside) for t in beside)

    def pick(self, tokens: list[dict[str, Any]], most_words: int = 4) -> tuple[int, int]:
        """Some words that the command sees and that follow each other, mostly from one edge to the next."""
        places = [place for place in self.places(tokens) if not any(tokens[place[0]][pending] for pending in self.hidden)]
        edges = [number for number, place in enumerate(places) if self.is_at_an_edge(tokens, place)]
        first = self.rng.choice(edges if edges and self.rng.random() < 0.8 else range(len(places)))
        last = min(first + self.rng.choice(range(most_words)), len(places) - 1)
        start, end = places[first][0], places[last][1]
        if any(token["kind"] in ("cell", "row", "table", "table_end") for token in tokens[start:end]):
            end = places[first][1]  # a match over a cell's edge is always refused, so it shows nothing
        return start, end

    def new_lines(self, tokens: list[dict[str, Any]], start: int, end: int) -> list[str]:
        old = [word for word in re.findall("[a-z]+", _text(tokens[start:end])) if word] or [_text(tokens[slice(*self.rng.choice(self.places(tokens)))])]
        lines = []
        for _ in range(self.rng.choice([1, 1, 2, 3])):
            words = self.words(1, 2) + (self.rng.sample(old, 1) if self.rng.random() < 0.4 else [])
            self.rng.shuffle(words)
            lines.append(self.rng.choice(MARKS) + " ".join(words))
        return lines

    def replacement(self, tokens: list[dict[str, Any]]) -> Edit:
        start, end = self.pick(tokens)
        return Edit(start, end, "" if self.rng.random() < 0.1 else "\n".join(self.new_lines(tokens, start, end)))

    def insertion(self, tokens: list[dict[str, Any]], *, before: bool = False) -> tuple[int, int, Edit]:
        """The words beside which it goes, and the insertion."""
        start, end = self.pick(tokens, most_words=2)
        place = start if before else end
        at_line_edge = tokens[place - 1 if before else place].get("unit") == "\n"
        lines = "\n".join(self.new_lines(tokens, start, end))
        if self.rng.random() < (0.8 if at_line_edge else 0.2):
            return start, end, Edit(place, place, f"{lines}\n" if before else f"\n{lines}", whole_lines=at_line_edge)
        words = " ".join(self.words(1, 2))
        return start, end, Edit(place, place, f"{words} " if before else f" {words}")


def _seen(tokens: list[dict[str, Any]], edit: Edit) -> set[str]:
    """Which neighbors and edges the edit has."""
    start, end = edit.start, edit.end
    seen = {name for token in tokens[max(start - 2, 0) : end + 2] for name in _neighbors(token)}
    seen |= {_kind(tokens, position) for position in (start, max(end - 1, start))}
    line_end = end >= len(tokens) or tokens[end].get("unit") == "\n"
    is_cell_end = line_end and end + 1 < len(tokens) and tokens[end + 1]["kind"] in ("cell", "row", "table_end")
    edges = {
        "line start": tokens[start - 1].get("unit") == "\n" or tokens[start - 1]["kind"] == "cell",
        "line end": line_end,
        "inside a line": not line_end,
        "over a line break": any(token.get("unit") == "\n" for token in tokens[start:end]),
        "end of the doc": end >= len(tokens) - 1,
        "end of a cell": is_cell_end,
        "empty": "\n\n" in (_text(tokens[start - 2 : start]), _text(tokens[end : end + 2])),
    }
    return seen | {name for name, is_there in edges.items() if is_there} | {edit.op}


def _is_letter(token: dict[str, Any]) -> bool:
    return token["kind"] == "char" and token["unit"].isalpha()


def _text(tokens: list[dict[str, Any]], *, without: tuple[str, ...] = ()) -> str:
    return "".join(token["unit"] for token in tokens if token["kind"] == "char" and not any(token[pending] for pending in without))


def _attributes(token: dict[str, Any]) -> tuple[Any, ...]:
    """What must stay on a word or a chip: its link, its comments and what others suggest for it."""
    pending = tuple(tuple(one for one in token.get(name, []) if one.startswith("suggest.other")) for name in ("inserted_by", "deleted_by"))
    return token.get("text_style", {}).get("link", {}).get("url"), tuple(sorted(token.get("anchors", []))), pending


def _neighbors(token: dict[str, Any]) -> set[str]:
    url, comments, (inserted, deleted) = _attributes(token)
    found = {"link": url, "comment": comments, "others' insertion": inserted, "others' deletion": deleted}
    return {name for name, is_there in found.items() if is_there} | ({token["kind"]} & {"chip", "picture"})


def _kind(tokens: list[dict[str, Any]], position: int) -> str:
    """The kind of the block that holds this place, one of KINDS."""
    before = tokens[:position]
    if sum(token["kind"] == "table" for token in before) > sum(token["kind"] == "table_end" for token in before):
        return "table"
    if sum(token.get("unit") == CODE_EDGE for token in before) % 2:
        return "code block"
    if _text(before).count("```\n") % 2:
        return "typed code"
    end = next((token for token in tokens[position:] if token.get("unit") == "\n"), tokens[-1])
    if tokens[position - 1].get("unit") == "\n" == tokens[min(position, len(tokens) - 1)].get("unit"):
        return "empty"
    names = {"kix.list": "bullet", "kix.numbers": "number", "kix.letters": "letter"}
    if end["bullet"]:
        return ("nested " if end["bullet"].get("nestingLevel") else "") + names[end["bullet"]["listId"]]
    return {style: kind for kind, style in STYLES.items()}.get(end["paragraph_style"]["namedStyleType"], "text")


def _items(tokens: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    """Each word, chip, picture, cell and edge of a code block, in order, with what must stay on it. A word that the edit writes has None for that."""
    items: list[tuple[str, Any]] = []
    letters: list[dict[str, Any]] = []
    for token in [*tokens, {"kind": "end"}]:
        if _is_letter(token):
            letters.append(token)
            continue
        if letters:
            is_new = any(letter.get("is_new") for letter in letters)
            items.append((_text(letters), None if is_new else sorted({_attributes(letter) for letter in letters}, key=str)))
            letters = []
        if token["kind"] in ("chip", "picture"):
            items.append((token.get("shows", "picture"), [_attributes(token)]))
        elif token["kind"] in ("table", "row", "cell", "table_end") or token.get("unit") == CODE_EDGE:
            items.append((token.get("unit", token["kind"]), None))
    return items


def _expected(google: Any, tokens: list[dict[str, Any]], edits: list[Edit]) -> list[tuple[str, Any]]:
    tokens = copy.deepcopy(tokens)
    in_order = sorted(enumerate(edits), key=lambda numbered: (numbered[1].start, numbered[1].end, numbered[1].op == "append", numbered[0]))
    for _, edit in reversed(in_order):
        if edit.link:
            for token in tokens[edit.start : edit.end]:
                token.setdefault("text_style", {})["link"] = {"url": edit.link}
        elif not edit.only_kind:
            new = google.table(edit.cells)[1:-1] if edit.cells else google.text(edit.new)
            tokens[edit.start : edit.end] = [token | {"is_new": True} for token in new]
    return _items(tokens)


def _difference(expected: list[tuple[str, Any]], found: list[tuple[str, Any]]) -> str | None:
    for number in range(max(len(expected), len(found))):
        wanted, got = (items[number] if number < len(items) else ("nothing more", None) for items in (expected, found))
        if wanted[0] != got[0] or (wanted[1] is not None and wanted[1] != got[1]):
            return f"item {number} is {got}, not {wanted}, after {[word for word, _ in expected[max(number - 4, 0) : number]]}"
    return None


def _paragraphs(doc: Any) -> list[tuple[int, int, tuple[Any, ...]]]:
    """Where each paragraph that has words starts and ends, and its words, style, bullet, level and fonts."""
    found, start = [], 0
    for position, token in enumerate(doc.tokens):
        if token.get("unit") != "\n":
            start = position + 1 if token["kind"] in ("cell", "row", "table", "table_end") else start
            continue
        inside = [one for one in doc.tokens[start:position] if one["kind"] == "char"]
        looks = {json.dumps({name: value for name, value in one["text_style"].items() if name != "link"}, sort_keys=True) for one in inside}
        bullet = token["bullet"] and (doc.list_presets[token["bullet"]["listId"]], token["bullet"].get("nestingLevel", 0))
        if words := tuple(re.findall("[a-z]+", _text(inside))):
            found.append((start, position, (words, token["paragraph_style"]["namedStyleType"], bullet, tuple(sorted(looks)))))
        start = position + 1
    return found


def _changed_paragraph(before: Any, after: Any, edits: list[Edit]) -> str | None:
    """A paragraph outside the edits whose words, style, bullet, level or font isn't in the new doc as it was."""
    now = [looks for _, _, looks in _paragraphs(after)]
    for start, end, looks in _paragraphs(before):
        is_touched = any(edit.start <= end and edit.end >= start and not edit.whole_lines for edit in edits)
        if not is_touched and looks not in now:
            return f"the paragraph {looks} is now {[one for one in now if set(one[0]) & set(looks[0])]}"
    return None


def _own_suggestions(doc: Any) -> list[str]:
    names = ("inserted_by", "deleted_by", "style_changes", "paragraph_changes")
    return sorted({one for token in doc.tokens for name in names for one in token.get(name, ()) if not one.startswith("suggest.other")})


def _settle_all(doc: Any, action: str, rng: random.Random) -> Any:
    """The doc after all parts of the new suggestions are accepted or rejected, in a random order."""
    doc = copy.deepcopy(doc)
    while pending := _own_suggestions(doc):
        doc.batch_update({"requests": [{action: {"suggestionId": rng.choice(pending)}}]})
    return doc


def _change(trial: Trial, tokens: list[dict[str, Any]], op: str) -> tuple[Edit, dict[str, Any]]:
    """A change for a change list, and what it does."""
    rng = trial.rng
    rows = [position for position, token in enumerate(tokens) if token["kind"] == "row"]
    if op.startswith("table") and rows:
        row = rng.choice([row for row in rows if tokens[row - 1]["kind"] != "table"])
        first, second = [position for position in range(row, len(tokens)) if tokens[position]["kind"] == "cell"][:2]
        ends = [next(i for i in range(cell, len(tokens)) if tokens[i].get("unit") == "\n") for cell in (first, second)]
        key = _text(tokens[first : ends[0]])
        if op == "table_row_insert":
            cells = [" ".join(trial.words(1, 2)) for _ in range(2)]
            return Edit(ends[1] + 1, ends[1] + 1, cells=cells, whole_lines=True, op=op), {"op": op, "find": key, "cells": cells}
        top = max(position for position in range(row) if tokens[position]["kind"] == "table")
        heading = [position for position in range(top, row) if tokens[position]["kind"] == "cell"][1]
        column = _text(tokens[heading : next(i for i in range(heading, row) if tokens[i].get("unit") == "\n")])
        edit = Edit(second + 1, ends[1], " ".join(trial.words(1, 3)), op=op)
        return edit, {"op": op, "row_key": key, "column": column, "text": edit.new}
    if op == "append":
        edit = Edit(len(tokens) - 1, len(tokens) - 1, rng.choice(["", " ", "\n"]) + "\n".join(trial.new_lines(tokens, 0, 0)), op=op)
        return edit, {"op": op, "text": edit.new}
    if op == "paragraph_kind_set":
        start, end = trial.pick(tokens, most_words=1)
        kind = rng.choice(["h1", "h3", "bullet", "normal_text"])
        return Edit(start, end, only_kind=True, op=op), {"op": op, "find": _text(tokens[start:end]), "kind": kind}
    if op.startswith("insert"):
        start, end, edit = trial.insertion(tokens, before=op == "insert_before")
    else:
        op, edit = "replace", trial.replacement(tokens)
        start, end = edit.start, edit.end
    edit.op = op
    return edit, {"op": op, "find": _text(tokens[start:end], without=trial.hidden), "text": edit.new}


def _run(trial: Trial, command: str, doc: Any, run_command: Any) -> tuple[Any, list[Edit], list[Any]]:
    """Make a random edit with the command. Gives its result, the edits that it says it made, and how it was called."""
    google, tokens = trial.google, doc.tokens
    is_suggested = command.startswith("suggest") or "#suggest" in _text(tokens[:40])
    trial.hidden = ("deleted_by",) if is_suggested and command != "edit-link" else ("deleted_by", "inserted_by")
    if command == "doc_draft_apply":
        return _run_draft(trial, doc, run_command)
    if command == "doc_change_list_apply":
        edits, changes = zip(*(_change(trial, tokens, trial.rng.choice(OPS)) for _ in range(trial.rng.randint(1, 4))), strict=True)
        file = trial.folder / "changes.json"
        file.write_text(json.dumps(changes))
        result = run_command(command, google.doc_id, "--changes", str(file))
        statuses = [change["status"] for change in result.out.get("changes", [])]
        return result, [edit for edit, status in zip(edits, statuses, strict=False) if status in ("applied", "unverified")], [*changes, statuses]
    if command == "edit-link":
        start, end = trial.pick(tokens)
        edit = Edit(start, end, link="https://example.com/new")
        options = ["--text", _text(tokens[start:end], without=trial.hidden), "--url", edit.link]
    else:
        edit, change = _change(trial, tokens, {"replace": "replace", "insert": "insert_after", "append": "append"}[command.partition("-")[2]])
        while _holds_others_suggestion(tokens, edit):  # not refused today by suggest-replace, and by edit-replace on a #suggest doc
            edit, change = _change(trial, tokens, "replace")
        edit.op = ""
        find = {"replace": ["--find", change.get("find")], "insert": ["--after", change.get("find")], "append": []}[command.partition("-")[2]]
        options = [*find, "--replace" if command.endswith("replace") else "--text", edit.new]
    result = run_command(command, google.doc_id, *options)
    return result, [edit] if result.state == "ok" else [], [command, *options]


def _run_draft(trial: Trial, doc: Any, run_command: Any) -> tuple[Any, list[Edit], list[Any]]:
    """Change a word or two in a draft, or add lines below a paragraph, and apply it."""
    tokens, rng = doc.tokens, trial.rng
    folder = trial.folder / f"draft{len(list(trial.folder.iterdir()))}"
    file = Path(run_command("doc_draft_save", trial.google.doc_id, "--dir", str(folder)).out["draft"])
    draft = file.read_text()
    for _ in range(50):
        start, end = trial.pick(tokens, most_words=2)
        old = _text(tokens[start:end], without=trial.hidden)
        if "\n" in old or draft.count(old) != 1:
            continue
        line_end = next(i for i in range(end, len(tokens)) if tokens[i].get("unit") == "\n")
        if rng.random() < 0.6:
            edit = Edit(start, end, " ".join(trial.words(1, 2)))
            changed = draft.replace(old, edit.new)
        elif _kind(tokens, start) in ("table", "code block"):
            continue
        else:
            lines = "\n".join(trial.new_lines(tokens, start, end))
            edit = Edit(line_end, line_end, f"\n{lines}", whole_lines=True)
            above, below = draft[: draft.index(old)], draft[draft.index(old) :]
            line, line_break, rest = below.partition("\n")
            changed = f"{above}{line}\n{lines}{line_break}{rest}"
        file.write_text(changed)
        result = run_command("doc_draft_apply", str(file))
        return result, [edit] if result.state in ("ok", "applied") else [], [edit.start, old, edit.new]
    raise AssertionError("no place for an edit in the draft")


def _wrong_number(run_command: Any, google: Any, edits: list[Edit], result: Any) -> str | None:
    """A typed number that read shows as another one, without a warning. A warning names the first such line, and counts those right below it."""
    shown = run_command("read", google.doc_id, "--pending_suggestions", "apply").out["text"]
    for number, words in re.findall(r"^(\d)\. (.+)$", "\n".join(edit.new for edit in edits), re.MULTILINE):
        now = re.search(rf"^(\d+)\. {re.escape(words)}$", shown, re.MULTILINE)
        if now and now[1] != number:
            is_named = any(words in warning for warning in result.out.get("warnings", []))
            return None if is_named else f"{number}. {words} is now number {now[1]}, and no warning names it"
    return None


def _holds_others_suggestion(tokens: list[dict[str, Any]], edit: Edit) -> bool:
    return not edit.link and not edit.only_kind and any(any(_attributes(token)[2]) for token in tokens[edit.start : edit.end])


def _fault(trial: Trial, before: Any, doc: Any, result: Any, edits: list[Edit], run_command: Any) -> str | None:
    """What the command broke, if anything."""
    if not edits:
        is_told = bool(result.out.get("reasons"))
        return None if doc.snapshot() == before.snapshot() and is_told else "nothing was applied, but the doc changed or no reason says why"
    if any(_holds_others_suggestion(before.tokens, edit) for edit in edits):
        return "the replaced text holds the suggestion of another person"
    if pending := _own_suggestions(doc):
        rejected = _settle_all(doc, "rejectSuggestion", trial.rng)
        if rejected.text() != before.text() or _items(rejected.tokens) != _items(before.tokens):
            return f"with all of {pending} rejected, the doc is {rejected.text()!r}"
        if fault := _changed_paragraph(before, rejected, []):
            return f"with all of {pending} rejected, {fault}"
    accepted = _settle_all(doc, "acceptSuggestion", trial.rng)
    fault = _difference(_expected(trial.google, before.tokens, edits), _items(accepted.tokens)) or _changed_paragraph(before, accepted, edits)
    has_number = any(re.search(r"^\d\. ", edit.new, re.MULTILINE) for edit in edits)
    return fault or (_wrong_number(run_command, trial.google, edits, result) if has_number else None)


@pytest.mark.parametrize("group", range(GROUPS))
def test_random_edits_lose_nothing_outside_the_edit(google, run_command, tmp_path, group) -> None:
    seen: Counter[str] = Counter()
    faults = []
    for number in range(EDITS_IN_A_GROUP):
        seed, command = group * EDITS_IN_A_GROUP + number, COMMANDS[number % len(COMMANDS)]
        trial = Trial(google, random.Random(seed), tmp_path)
        doc = trial.make_doc("suggest" if trial.rng.random() < 0.4 else "edit", with_table=command == "doc_change_list_apply")
        before = copy.deepcopy(doc)
        try:
            result, edits, call = _run(trial, command, doc, run_command)
            fault = _fault(trial, before, doc, result, edits, run_command)
        except Exception as error:
            error.add_note(f"seed {seed}, {command}, on {before.lines()}")
            raise
        if fault:
            told = [result.state, result.out.get("reasons"), result.out.get("warnings")]
            faults.append(f"seed {seed}, {command}: {fault}\n  call: {call}\n  old doc: {before.lines()}\n  new doc: {doc.lines()}\n  result: {told}")
        for edit in edits:  # a refused change shows nothing, so it doesn't count
            seen.update(_seen(before.tokens, edit) | {command})
    assert not faults, f"{len(faults)} faults, the first of them:\n" + "\n".join(faults[:3])
    never = [name for name in (*KINDS, *FEATURES, *EDGES, *COMMANDS, *OPS) if not seen[name]]
    assert not never, never
