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

GROUPS, EDITS_IN_A_GROUP = 8, 60
CODE_EDGE = "\ue907"  # stands at both ends of one of Google's own code blocks
STYLES = {"heading": "HEADING_2", "deep heading": "HEADING_4"}
KINDS = ["heading", "deep heading", "bullet", "nested bullet", "number", "nested number", "letter", "text", "text", "empty", "table", "typed code", "code block"]
FEATURES = ["link", "comment", "chip", "picture", "others' insertion", "others' deletion"]
EDGES = ["line start", "line end", "over a line break", "end of the doc", "end of a cell", "inside a line"]
COMMANDS = ["edit-replace", "suggest-replace", "edit-insert", "suggest-insert", "edit-append", "edit-link", "doc_change_list_apply", "doc_draft_apply"]
MARKS = ["", "", "- ", "## ", "1. ", "2. "]


@dataclass
class Edit:
    """The text between two tokens of the old doc, and the new text in its place."""

    start: int
    end: int
    new: str
    link: str | None = None  # for edit-link: the words stay, and get this address
    whole_lines: bool = False  # whole new lines beside a paragraph, which stays as it is


@dataclass
class Trial:
    """One doc and one command. ``seen`` names the neighbors, edges and commands that it tries."""

    google: Any
    rng: random.Random
    folder: Path
    used: set[str] = field(default_factory=set)
    seen: set[str] = field(default_factory=set)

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
        pieces: list[list[dict[str, Any]]] = [text(word) for word in self.words(3, 6)]
        for feature in rng.sample(FEATURES, rng.choice([0, 1, 2, 2])):
            place, words = rng.randrange(len(pieces) + 1), " ".join(self.words(1, 2))
            if feature == "link":
                piece = text(words, link=f"https://example.com/{self.word()}")
            elif feature == "comment":
                piece = text(words)
                self.commented.append(words)
            elif feature == "chip":
                piece = self.google.chip("dateElement", words)
            elif feature == "picture":
                piece = self.google.picture()
            else:
                suggestion = f"suggest.other{len(self.suggested)}"
                self.suggested.append(suggestion)
                piece = text(words, **{"inserted_by" if "insertion" in feature else "deleted_by": suggestion})
            pieces.insert(place, piece)
        tokens = [token for piece in pieces for token in [*piece, *text(" ")]][:-1]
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

    def make_doc(self, tag: str) -> Any:
        self.commented: list[str] = []
        self.suggested: list[str] = []
        kinds: list[str] = []
        while len(kinds) < 7:
            kind = self.rng.choice(KINDS)
            if not kinds or kind != kinds[-1]:
                kinds.append(kind)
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
        """Some words that follow each other, mostly from one edge to the next."""
        places = self.places(tokens)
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

    def note(self, tokens: list[dict[str, Any]], edit: Edit) -> None:
        """Note which neighbors and edges the edit has."""
        start, end = edit.start, edit.end
        near = tokens[max(start - 2, 0) : end + 2]
        self.seen |= {name for token in near for name in _neighbors(token)}
        self.seen |= {_kind(tokens, position) for position in (start, max(end - 1, start))}
        line_start = tokens[start - 1].get("unit") == "\n" or tokens[start - 1]["kind"] == "cell"
        line_end = end >= len(tokens) or tokens[end].get("unit") == "\n"
        self.seen |= {"line start"} if line_start else set()
        self.seen |= {"line end"} if line_end else {"inside a line"}
        self.seen |= {"over a line break"} if any(token.get("unit") == "\n" for token in tokens[start:end]) else set()
        self.seen |= {"end of the doc"} if end >= len(tokens) - 1 else set()
        self.seen |= {"end of a cell"} if line_end and end + 1 < len(tokens) and tokens[end + 1]["kind"] in ("cell", "row", "table_end") else set()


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
    for edit in sorted(edits, key=lambda edit: (edit.start, edit.end), reverse=True):
        if edit.link:
            for token in tokens[edit.start : edit.end]:
                token.setdefault("text_style", {})["link"] = {"url": edit.link}
        else:
            tokens[edit.start : edit.end] = [token | {"is_new": True} for token in google.text(edit.new)]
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


def _run(trial: Trial, command: str, doc: Any, run_command: Any) -> tuple[Any, list[Edit], list[Any]]:
    """Make a random edit with the command. Gives its result, the edits that it says it made, and how it was called."""
    google, rng, tokens = trial.google, trial.rng, doc.tokens
    is_suggested = command.startswith("suggest") or "#suggest" in _text(tokens[:40])
    hidden = ("deleted_by",) if is_suggested else ("deleted_by", "inserted_by")

    def shown(start: int, end: int) -> str:
        return _text(tokens[start:end], without=hidden)

    if command.endswith("replace"):
        edit = trial.replacement(tokens)
        call = [command, google.doc_id, "--find", shown(edit.start, edit.end), "--replace", edit.new]
    elif command.endswith("insert"):
        start, end, edit = trial.insertion(tokens)
        call = [command, google.doc_id, "--after", shown(start, end), "--text", edit.new]
    elif command == "edit-append":
        new = rng.choice(["", " ", "\n"]) + "\n".join(trial.new_lines(tokens, 0, 0))
        edit = Edit(len(tokens) - 1, len(tokens) - 1, new)
        call = [command, google.doc_id, "--text", new]
    elif command == "edit-link":
        start, end = trial.pick(tokens)
        edit = Edit(start, end, "", link="https://example.com/new")
        call = [command, google.doc_id, "--text", shown(start, end), "--url", edit.link]
    elif command == "doc_change_list_apply":
        edits, changes = [], []
        for _ in range(rng.randint(1, 4)):
            op = rng.choice(["replace", "insert_after", "insert_before"])
            if op == "replace":
                edit = trial.replacement(tokens)
                start, end = edit.start, edit.end
            else:
                start, end, edit = trial.insertion(tokens, before=op == "insert_before")
            edits.append(edit)
            changes.append({"op": op, "find": shown(start, end), "text": edit.new})
        file = trial.folder / "changes.json"
        file.write_text(json.dumps(changes))
        for edit in edits:
            trial.note(tokens, edit)
        result = run_command(command, google.doc_id, "--changes", str(file))
        made = [edit for edit, change in zip(edits, result.out.get("changes", []), strict=False) if change["status"] == "applied"]
        return result, made, changes
    else:
        return _run_draft(trial, doc, run_command)
    trial.note(tokens, edit)
    result = run_command(*call)
    return result, [edit] if result.state == "ok" else [], call


def _run_draft(trial: Trial, doc: Any, run_command: Any) -> tuple[Any, list[Edit], list[Any]]:
    """Change a word or two in a draft, or add lines below a paragraph, and apply it."""
    tokens, rng = doc.tokens, trial.rng
    folder = trial.folder / f"draft{len(list(trial.folder.iterdir()))}"
    file = Path(run_command("doc_draft_save", trial.google.doc_id, "--dir", str(folder)).out["draft"])
    draft = file.read_text()
    for _ in range(50):
        start, end = trial.pick(tokens, most_words=2)
        old = _text(tokens[start:end])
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
        trial.note(tokens, edit)
        file.write_text(changed)
        result = run_command("doc_draft_apply", str(file))
        return result, [edit] if result.state in ("ok", "applied") else [], [edit.start, old, edit.new]
    raise AssertionError("no place for an edit in the draft")


def _wrong_number(run_command: Any, google: Any, edits: list[Edit], result: Any) -> str | None:
    """A typed number that read shows as another one, without a warning that names the line."""
    shown = run_command("read", google.doc_id, "--pending_suggestions", "apply").out["text"]
    for number, words in re.findall(r"^(\d)\. (.+)$", "\n".join(edit.new for edit in edits), re.MULTILINE):
        now = re.search(rf"^(\d+)\. {re.escape(words)}$", shown, re.MULTILINE)
        if now and now[1] != number and not any(words in warning for warning in result.out.get("warnings", [])):
            return f"{number}. {words} is now number {now[1]}, and no warning names it"
    return None


def _fault(trial: Trial, command: str, run_command: Any) -> tuple[str | None, bool]:
    """What the edit broke, if anything, with all that is needed to see it, and whether anything was written."""
    google = trial.google
    is_suggest_doc = trial.rng.random() < 0.4
    doc = trial.make_doc("suggest" if is_suggest_doc else "edit")
    before = copy.deepcopy(doc)
    result, edits, call = _run(trial, command, doc, run_command)
    if not edits:
        fault = None if doc.snapshot() == before.snapshot() and result.out.get("reasons") else "nothing was applied, but the doc changed or no reason says why"
    else:
        expected = _expected(google, before.tokens, edits)
        accepted = _settle_all(doc, "acceptSuggestion", trial.rng)
        fault = _difference(expected, _items(accepted.tokens)) or _changed_paragraph(before, accepted, edits)
        if not fault and _own_suggestions(doc):
            rejected = _settle_all(doc, "rejectSuggestion", trial.rng)
            if rejected.text() != before.text() or _items(rejected.tokens) != _items(before.tokens):
                fault = f"with all parts rejected, the doc is {rejected.text()!r}"
            else:
                fault = _changed_paragraph(before, rejected, [])
        fault = fault or (_wrong_number(run_command, google, edits, result) if any(re.search(r"^\d\. ", edit.new, re.MULTILINE) for edit in edits) else None)
    if fault:
        fault = f"{fault}\n  call: {call}\n  doc: {before.lines()}\n  view: {before.view()!r}\n  now: {doc.lines()}\n  result: {result.state} {result.out.get('warnings')} {result.out.get('reasons')}"
    return fault, bool(edits)


@pytest.mark.parametrize("group", range(GROUPS))
def test_random_edits_lose_nothing_outside_the_edit(google, run_command, tmp_path, group) -> None:
    seen: Counter[str] = Counter()
    faults, written = [], 0
    for number in range(EDITS_IN_A_GROUP):
        seed = group * EDITS_IN_A_GROUP + number
        command = COMMANDS[number % len(COMMANDS)]
        trial = Trial(google, random.Random(seed), tmp_path)
        try:
            fault, is_written = _fault(trial, command, run_command)
        except Exception as error:
            error.add_note(f"seed {seed}, {command}")
            raise
        faults += [f"seed {seed}, {command}: {fault}"] if fault else []
        written += is_written
        seen.update(trial.seen | {command})
    assert not faults, f"{len(faults)} faults, the first of them:\n" + "\n".join(faults[:3])
    never = [name for name in (*KINDS, *FEATURES, *EDGES, *COMMANDS) if not seen[name]]
    assert not never and written > EDITS_IN_A_GROUP / 2, (never, written)
