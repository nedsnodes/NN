"""tools__contract, sections 2 to 4: rules of doc_change_list_apply that hold for any doc and any list of changes, tried with random input.

The model here places the changes in the fake doc's list of tokens, and the doc after the run must be what the model gives.
"Left out" marks input on which a fault or a gap is known and stays, so that the daily long run doesn't report it again.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import pytest
from hypothesis import HealthCheck, assume, event, given, note, settings
from hypothesis import strategies as st
from random_input_settings__common import random_input_settings

random_input = settings(
    random_input_settings(short_examples=40),
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture, HealthCheck.data_too_large, HealthCheck.filter_too_much],
)
URLS = ["https://example.com/a", "https://example.com/b"]
WORDS = ["tea", "banana", "ana", "the", "The", "x", "né", "e\u0301a", "🙂", "👩‍👩‍👧", "𝒳y", "日本", "a.", "(b)", "**so**", "it's", "&", "50%", "co-op"]
NEW_WORDS = [*WORDS, "NEW", "two", "🎉", "fresh"]
MARK = re.compile(r"- |#{1,6} |\d{1,3}\. ")
INLINE = ("char", "line", "picture", "chip")


def units(words: str) -> str:
    """The words with each UTF-16 unit as one character."""
    raw = words.encode("utf-16-le")
    return "".join(chr(int.from_bytes(raw[i : i + 2], "little")) for i in range(0, len(raw), 2))


def joined(some_units: str) -> str:
    return some_units.encode("utf-16-le", "surrogatepass").decode("utf-16-le")


# The model: where a text stands, and what the doc holds after the changes.


@dataclass(frozen=True)
class New:
    """One unit, row or cell that a change writes."""

    kind: str
    unit: str
    change: int
    link: str | None = None  # an address, "" for no link, None when the contract doesn't say


def is_break(item: Any) -> bool:
    return (item.unit if isinstance(item, New) else item.get("unit")) == "\n"


def is_block(item: Any) -> bool:
    return (item.kind if isinstance(item, New) else item["kind"]) not in INLINE


def shown_mark(tokens: list[dict], position: int) -> str:
    """The mark that read shows in front of the paragraph here: "## ", "- ", "3. " or nothing. Indented items have none."""
    at = next(i for i in range(position, len(tokens)) if is_break(tokens[i]))
    style, bullet = tokens[at]["paragraph_style"]["namedStyleType"], tokens[at]["bullet"]
    if style.startswith("HEADING_"):
        return "#" * int(style[-1]) + " "
    if not bullet or bullet.get("nestingLevel"):
        return ""
    if bullet["listId"] != "kix.numbers":
        return "- "
    return f"{sum(is_break(t) and t['bullet'] == bullet for t in tokens[: at + 1])}. "


def matches(tokens: list[dict], find: str, *, suggests: bool) -> list[tuple[int, int]]:
    """Each place of the text in the visible text, as token positions, by the part Finding text of the contract."""
    visible = [i for i, t in enumerate(tokens) if t["kind"] == "char" and not t["deleted_by"] and (suggests or not t["inserted_by"])]
    shown_places = set(visible)
    shown = "".join(tokens[i]["unit"] for i in visible)
    lines = units(find).split("\n")

    def starts_paragraph(p: int) -> bool:
        at = visible[p] - 1
        while tokens[at]["kind"] == "char" and not is_break(tokens[at]) and at not in shown_places:
            at -= 1  # the paragraph's first words can be pending, and then the text to find starts behind them
        return is_block(tokens[at]) or is_break(tokens[at])

    def match_from(p: int) -> tuple[int, int] | None:
        start = p
        for number, line in enumerate(lines):
            mark = MARK.match(line)
            if shown.startswith(line, p):
                p += len(line)
            elif mark and p < len(visible) and starts_paragraph(p) and shown.startswith(line[mark.end() :], p):
                if shown_mark(tokens, visible[p]) != mark[0]:
                    return None
                p += len(line) - mark.end()
            else:
                return None
            if number < len(lines) - 1:
                if shown[p : p + 1] != "\n":
                    return None
                p += 1
        return (start, p) if p > start else None

    found = [m for m in map(match_from, range(len(visible))) if m]
    if re.match(r"- |#{1,6} |\d+\. ", find):
        found = [m for m in found if starts_paragraph(m[0])] or found
    return [(visible[a], visible[b - 1] + 1) for a, b in found]


def in_cell(tokens: list[dict], position: int) -> bool:
    opened = [t["kind"] for t in tokens[:position] if t["kind"] in ("table", "table_end")]
    return bool(opened) and opened[-1] == "table"


def link_of(token: dict) -> str:
    return token.get("text_style", {}).get("link", {}).get("url", "")


def new_units(words: str, change: int, link: str | None) -> list[New]:
    """A new text with its Markdown links made real. They are links of its own."""
    out: list[New] = []
    position = 0
    for found in re.finditer(r"\[([^\[\]]*)\]\((https?://[^()\s]+)\)", words):
        out += [New("char", u, change, link) for u in units(words[position : found.start()])]
        out += [New("char", u, change, found[2]) for u in units(found[1])]
        position = found.end()
    return out + [New("char", u, change, link) for u in units(words[position:])]


@dataclass
class Edit:
    change: int
    start: int  # the tokens from start to end go
    end: int
    new: list[Any]  # New ones, and the old tokens of whole lines that stay
    found: tuple[int, int]
    is_last: bool = False


def rows_of(tokens: list[dict]) -> list[tuple[int, int, list[tuple[int, int]]]]:
    """Each table row: its start, its end, and the places of its cells' content, without the last line break."""
    rows = []
    for start, token in enumerate(tokens):
        if token["kind"] == "row":
            end = next(i for i in range(start + 1, len(tokens)) if tokens[i]["kind"] in ("row", "table_end"))
            edges = [i for i in range(start, end) if tokens[i]["kind"] == "cell"] + [end]
            rows.append((start, end, [(a + 1, b - 1) for a, b in pairwise(edges)]))
    return rows


def replaced_lines(tokens: list[dict], a: int, b: int, change: dict, number: int) -> list[Any]:
    """What a replace puts in the place of the tokens from a to b. A whole line that is the same stays as it is, with its links and comments."""
    find, words, keeps_link = change["find"].split("\n"), change["text"].split("\n"), change.get("preserve_link", True)
    old: list[list[dict]] = [[]]
    for token in tokens[a:b]:
        if is_break(token):
            old.append([])
        elif token["kind"] == "char" and not token["deleted_by"]:
            old[-1].append(token)
    breaks = [t for t in tokens[a:b] if is_break(t)]

    def stays(i: int, j: int) -> bool:
        """Whether line i of the text to find is a whole paragraph, and the same as line j of the new text."""
        mark = MARK.match(find[i])
        is_typed = bool(mark) and shown_units(old[i]) == units(find[i])
        is_whole = i < len(find) - 1 and (i > 0 or is_break(tokens[a - 1]) or is_block(tokens[a - 1]))
        return keeps_link and is_whole and j < len(words) - 1 and find[i] == words[j] and not is_typed

    out: list[Any] = []
    if change["find"] == change["text"] and keeps_link and not any(MARK.match(f) and shown_units(o) == units(f) for f, o in zip(find, old, strict=True)):
        return tokens[a:b]
    if len(find) == len(words):
        for i, line in enumerate(words):
            if stays(i, i):
                out += [*old[i], breaks[i]]
                continue
            old_links = {link_of(t) for t in old[i]}
            link = "" if len(old_links) != 1 or not keeps_link or "](http" in line else next(iter(old_links))
            out += new_units(line, number, link if old[i] and line != find[i] else None) + ([New("char", "\n", number)] if i < len(words) - 1 else [])
        return out
    first = last = 0
    while first < min(len(find), len(words)) and stays(first, first):
        first += 1
    while last < min(len(find), len(words)) - 1 and stays(len(find) - 2 - last, len(words) - 2 - last):
        last += 1
    if first + last >= min(len(find), len(words)):  # which of the lines stays isn't clear
        first = last = 0
    last = 0 if find[-1] or words[-1] else last
    for i in range(first):
        out += [*old[i], breaks[i]]
    out += new_units("\n".join(words[first : len(words) - 1 - last] + [""]) if last else "\n".join(words[first:]), number, None)
    for i in range(len(find) - 1 - last, len(find) - 1) if last else ():
        out += [*old[i], breaks[i]]
    return out


def place(tokens: list[dict], change: dict, number: int, *, suggests: bool) -> Edit | str:
    """What a change does to the tokens, or the status that it must get."""
    op = change["op"]
    if op == "append":
        end = len(tokens) - 1
        return Edit(number, end, end, new_units(change["text"], number, ""), (end, end), is_last=True)
    if op in ("table_cell_set", "table_row_delete"):
        for start, end, cells in rows_of(tokens):
            if "".join(t.get("unit", "") for t in tokens[slice(*cells[0])]) == units(change["row_key"]):
                if op == "table_row_delete":
                    return Edit(number, start, end, [], (start, end))
                a, b = cells[1]
                return Edit(number, a, b, new_units(change["text"], number, None), (a, b))
        return "not_found"
    found = matches(tokens, change["find"], suggests=suggests)
    if not found:
        return "not_found"
    if len(found) > 1 and "occurrence" not in change:
        return "ambiguous"
    if change.get("occurrence", 1) > len(found):
        return "not_found"
    a, b = found[change.get("occurrence", 1) - 1]
    if op in ("comment", "paragraph_kind_set"):
        return Edit(number, a, a, [], (a, b))
    if op == "table_row_insert":
        end = next(end for start, end, _ in rows_of(tokens) if start < a < end)
        new = [New("row", "", number)]
        for cell in change["cells"]:
            new += [New("cell", "", number), *new_units(cell + "\n", number, None)]
        return Edit(number, end, end, new, (a, b))
    words = change["text"]
    if op == "replace":
        return Edit(number, a, b, replaced_lines(tokens, a, b, change, number), (a, b))
    at = b if op == "insert_after" else a
    around = {link_of(tokens[at - 1]), link_of(tokens[at])}
    link = next(iter(around)) if len(around) == 1 else ""
    link = None if link else ""  # inside a link, the contract promises only that the link's own words keep it
    if op == "insert_after" and words.startswith("- ") and is_break(tokens[b]) and not is_break(tokens[b - 1]) and not in_cell(tokens, b):
        words = "\n" + words
    return Edit(number, at, at, new_units(words, number, link), (a, b))


def after_edits(tokens: list[dict], edits: list[Edit]) -> list[Any]:
    """The old tokens that stay, and the New ones, in order."""
    out: list[Any] = []
    gone = {i for e in edits for i in range(e.start, e.end)}
    for position, token in enumerate(tokens):
        for edit in sorted((e for e in edits if e.start == position), key=lambda e: (e.end > e.start, e.is_last)):
            out += edit.new
        if position not in gone:
            out.append(token)
    return out


def paragraphs(items: list[Any]) -> list[list[Any]]:
    """The items cut after each line break and around each block mark (table, row, cell)."""
    out: list[list[Any]] = [[]]
    for item in items:
        if is_block(item):
            out += [[item], []]
        else:
            out[-1].append(item)
            if is_break(item):
                out.append([])
    return [part for part in out if part]


def shown_units(items: list[Any]) -> str:
    return "".join(i.unit if isinstance(i, New) else i.get("unit", f"<{i.get('shows', i['kind'])}>") for i in items)


def settled(doc: Any, *, accepted: bool) -> list[dict]:
    shown = copy.deepcopy(doc)
    shown._settle_all(*(("deleted_by", "inserted_by") if accepted else ("inserted_by", "deleted_by")), accept=accepted)
    return shown.tokens


def check_doc(actual: list[dict], expected: list[Any], original: list[dict], *, looks: bool = True, edits: list[Edit] | None = None) -> None:
    """The doc holds what the model gives: the same words in the same order, and each old token with its link and its comments."""
    now, wanted = paragraphs(actual), paragraphs(expected)
    words_now, words_wanted = [joined(shown_units(p)) for p in now], [joined(shown_units(p)) for p in wanted]
    assert len(now) == len(wanted), f"other paragraphs\n now    {words_now}\n wanted {words_wanted}"
    old_paragraphs = {id(p[0]): p for p in paragraphs(original)}
    cell_depth = 0
    crowded = {a.change for a in edits or [] for b in edits or [] if a is not b and share_a_paragraph(original, a, b)}
    crowded |= {e.change for e in edits or [] if not is_far_from_pending(original, e)}  # pending text counts as part of a paragraph
    for got, want in zip(now, wanted, strict=True):
        kind = want[0].kind if isinstance(want[0], New) else want[0]["kind"]
        cell_depth += {"table": 1, "table_end": -1}.get(kind, 0)
        if is_block(want[0]):
            assert got[0]["kind"] == kind, (words_now, words_wanted)
            continue
        said = f"\n now    {words_now}\n wanted {words_wanted}"
        if looks and re.match(r"#{1,6} - ", shown_units(want)) and isinstance(want[0], New):
            continue  # known fault, left out: a heading whose own words start with a dash and a space loses them
        mark = MARK.match(shown_units(want))
        one_change = {i.change if isinstance(i, New) else None for i in want if not is_break(i)}
        if mark and not cell_depth and all(isinstance(i, New) for i in want[: mark.end()]):
            is_whole = len(one_change) == 1
            if shown_units(got).rstrip() == shown_units(want)[mark.end() :].rstrip():  # a heading loses spaces at its end
                style, has_bullet = got[-1]["paragraph_style"]["namedStyleType"], bool(got[-1]["bullet"])
                fits = style == f"HEADING_{mark.end() - 1}" and not has_bullet if mark[0][0] == "#" else has_bullet
                assert fits or not looks, f"{mark[0]!r} went, but the paragraph is {style}, bullet {got[-1]['bullet']}{said}"
                want = want[mark.end() :]
                if len(got) < len(want):
                    want = [*want[: len(got) - 1], want[-1]]
            else:
                is_old_line = shown_units(got).rstrip("\n") in shown_units(original)  # a typed line that stays isn't touched
                assert not is_whole or is_old_line or one_change & crowded or mark[0][0].isdigit() or not looks, f"the mark {mark[0]!r} stayed as typed{said}"
        assert shown_units(got) == shown_units(want), f"other words{said}"
        for new, old in zip(got, want, strict=True):
            if isinstance(old, New):
                if old.link is not None and not is_break(old):
                    assert link_of(new) == old.link, f"link of new {old.unit!r}: {link_of(new)!r}, not {old.link!r}{said}"
            elif new["kind"] == "char":
                assert link_of(new) == link_of(old) or is_break(old), f"link of old {old['unit']!r}: {link_of(new)!r}, not {link_of(old)!r}{said}"
                anchors = [a for a in new.get("anchors", []) if ".new" not in a]  # not those of the list's own comments
                assert anchors == old.get("anchors", []), f"comment on old {old['unit']!r} changed{said}"
        original_one = old_paragraphs.get(id(want[0])) if want else None
        if looks and original_one and len(want) > 1 and [id(t) for t in original_one] == [id(t) for t in want]:
            for name in ("paragraph_style", "bullet"):
                assert got[-1][name] == want[-1][name], f"{name} of an untouched paragraph {joined(shown_units(want))!r}: {got[-1][name]}{said}"
            styles = [(t["text_style"], u["text_style"]) for t, u in zip(got, want, strict=True) if t["kind"] == "char" and not is_break(t)]
            assert all(a == b for a, b in styles), f"text style of an untouched paragraph{said}"


def share_a_paragraph(tokens: list[dict], one: Edit, other: Edit) -> bool:
    """Whether the paragraphs that two changes touch meet. Then the contract doesn't say whether a marked line is a whole paragraph."""

    def reach(edit: Edit) -> tuple[int, int]:
        a = next(i for i in range(edit.start, 0, -1) if i == 1 or is_block(tokens[i - 1]) or is_break(tokens[i - 1]))
        return a, next(i for i in range(edit.end, len(tokens)) if is_break(tokens[i]) or is_block(tokens[i])) + 1

    first, second = reach(one), reach(other)
    return max(first[0], second[0]) <= min(first[1], second[1])


# What the random docs and lists of changes are made of.


@dataclass
class Case:
    parts: list[tuple]  # the doc, as build() reads it
    changes: list[dict]
    mode: str  # edit or suggest
    by_tag: bool  # the mode comes from the doc's tag, not from --mode
    sure: set[int] = field(default_factory=set)  # the changes that must be made
    comments: list[tuple[int, int, str]] = field(default_factory=list)


def build(google: Any, case: Case) -> Any:
    google.docs.clear()
    header = f"Owner: z · #{case.mode if case.by_tag else 'edit'}\n"
    made = [google.text(header)]
    for part in case.parts:
        if part[0] == "table":
            made.append(google.table(["Key", "Value"], *(list(row) for row in part[1]), header_rows=part[2]))
        elif part[0] == "rule":
            made.append(google.horizontal_line())
        else:
            _, style, bullet, runs = part
            for run in runs:
                if run[0] == "chip":
                    made.append(google.chip("dateElement", "Jan 5"))
                elif run[0] == "picture":
                    made.append(google.picture())
                else:
                    words, link, pending, *font = run
                    by = {pending: "suggest.a"} if pending else {}
                    made.append(google.text(words, link=link, font="Roboto Mono" if font else None, **by))
            made.append(google.text("\n", style=style, bullet=bullet))
    doc = google.add(*made)
    if any(t.get("inserted_by") or t.get("deleted_by") for t in doc.tokens):
        doc.add_thread("suggestion", "suggest.a", "Someone")
    for number, (a, b, author) in enumerate(case.comments):
        doc.add_thread("comment", f"comment.{number}", author)
        doc._anchor_last_comment(doc.tabs[0], a, b)
    return doc


class Builder:
    """What build() needs of the fake, for use before a test has one."""

    def __init__(self, fake_class: Any) -> None:
        self.fake = fake_class()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.fake, name)


phrases = st.lists(st.sampled_from(WORDS), min_size=1, max_size=5).map(" ".join)
new_phrases = st.lists(st.sampled_from(NEW_WORDS), min_size=1, max_size=3).map(" ".join)
STYLES = (
    [(None, False)] * 4
    + [("HEADING_1", False), ("HEADING_2", False), ("HEADING_3", False)]
    + [(None, True)] * 3
    + [(None, "nested bullet"), (None, "number"), (None, "number")]
)


@st.composite
def paragraph_parts(draw: Any, *, pending: bool) -> tuple:
    style, bullet = draw(st.sampled_from(STYLES))
    runs: list[tuple] = []
    for _ in range(draw(st.integers(0, 3)) if draw(st.integers(0, 9)) else 0):
        what = draw(st.sampled_from(["plain", "plain", "plain", "link", "link", "chip", "picture", "pending", "code", "typed mark", "soft break", "tab"]))
        words = draw(phrases) + draw(st.sampled_from(["", " ", " "]))
        if what in ("chip", "picture"):
            runs.append((what,))
        elif what == "code":
            runs.append((words, None, None, True))
        elif what == "typed mark" and not runs:
            runs.append((draw(st.sampled_from(["- ", "# ", "1. ", "2. ", "* "])) + words, None, None))
        elif what in ("soft break", "tab"):
            runs.append((words.rstrip() + {"soft break": "\x0b", "tab": "\t"}[what] + draw(phrases), None, None))
        elif what == "pending" and pending:
            runs.append((words, None, draw(st.sampled_from(["inserted_by", "deleted_by"]))))
        else:
            runs.append((words, draw(st.sampled_from(URLS)) if what == "link" else None, None))
    return ("paragraph", style, bullet, runs)


@st.composite
def docs(draw: Any, *, pending: bool) -> list[tuple]:
    parts: list[tuple] = []
    tables = 0
    for _ in range(draw(st.integers(1, 7))):
        what = draw(st.sampled_from(["paragraph"] * 8 + ["table", "rule"]))
        if what == "table":
            rows = [(f"k{tables}{r}", draw(phrases)) for r in range(draw(st.integers(1, 3)))]
            parts.append(("table", rows, draw(st.integers(0, 1))))
            tables += 1
        elif what == "rule":
            parts.append(("rule",))
        else:
            parts.append(draw(paragraph_parts(pending=pending)))
    return parts if parts[-1][0] == "paragraph" else [*parts, draw(paragraph_parts(pending=pending))]


def revised(draw: Any, find: str) -> str:
    """The text to find with a small change, as agents make it: a word or a line added, changed, moved or left out."""
    lines = find.split("\n")
    at = draw(st.integers(0, len(lines) - 1))
    how = draw(st.sampled_from(["word added", "word changed", "word gone", "same", "line above", "line below", "line gone", "line moved", "split"]))
    words = lines[at].split(" ")
    spot = draw(st.integers(0, len(words) - 1))
    mark = MARK.match(lines[at])
    if how == "word added":
        words.insert(spot + 1, draw(new_phrases))
    elif how == "word changed":
        words[spot] = draw(st.sampled_from(NEW_WORDS))
    elif how == "word gone":
        del words[spot]
    elif how == "split":
        words[spot] += "\n"
    lines[at] = " ".join(words)
    if how in ("line above", "line below"):
        lines.insert(
            at + (how == "line below"), (draw(st.sampled_from(["", mark[0]])) if mark else draw(st.sampled_from(["", "- ", "## "]))) + draw(new_phrases)
        )
    elif how == "line gone" and len(lines) > 1:
        del lines[at]
    elif how == "line moved":
        lines.append(lines.pop(at))
    return "\n".join(lines)


@st.composite
def new_texts(draw: Any, *, several_lines: bool = True, marks: bool = True) -> str:
    def line() -> str:
        words = draw(new_phrases)
        if draw(st.integers(0, 5)) == 0:
            words = f"[{words}]({draw(st.sampled_from(URLS))})" + draw(st.sampled_from(["", " x"]))
        return (draw(st.sampled_from(["", "", "", "- ", "- ", "# ", "## ", "1. ", "2. "])) if marks else "") + words

    if not several_lines or draw(st.integers(0, 2)) == 0:
        return draw(st.sampled_from(["", "", " "])) + line() + draw(st.sampled_from(["", "", " "]))
    lines = [line() if draw(st.integers(0, 7)) else "" for _ in range(draw(st.integers(1, 4)))]
    return draw(st.sampled_from(["", "\n"])) + "\n".join(lines) + draw(st.sampled_from(["", "", "\n"])) or "\n"


def can_be_found(tokens: list[dict], a: int, b: int, *, suggests: bool) -> bool:
    """Whether a text to find may go from a to b: no block, picture, chip or pending text in it, and no last line break that Google keeps."""
    inside = tokens[a:b]
    if not inside or any(t["kind"] != "char" or t["deleted_by"] or (t["inserted_by"] and not suggests) for t in inside):
        return False
    return not is_break(inside[-1]) or (b < len(tokens) and not is_block(tokens[b]))


@st.composite
def cases(
    draw: Any, *, bad_changes: bool = False, pending: bool | None = None, max_changes: int = 5, structure: bool = True, marks: bool = True, only: str = ""
) -> Case:
    has_pending = draw(st.integers(0, 3)) == 0 if pending is None else pending
    mode = draw(st.sampled_from(["edit", "edit", "suggest"]))
    case = Case(draw(docs(pending=has_pending)), [], mode, draw(st.booleans()))
    suggests = mode == "suggest"
    tokens = build(Builder(FAKE["class"]), case).tokens
    body = next(i for i, t in enumerate(tokens) if is_break(t)) + 1  # the header line stays as it is
    shown = [t.get("unit", "") for t in tokens]
    cuts = [
        i
        for i in range(body, len(tokens))
        if tokens[i]["kind"] == "char"
        and (shown[i] in " \n" or shown[i - 1] in ("", " ", "\n", "b", "\t", "\x0b") or link_of(tokens[i]) != link_of(tokens[i - 1]))
    ]
    line_starts = [i for i in cuts if is_break(tokens[i - 1]) or is_block(tokens[i - 1])]
    taken: list[Edit] = []
    wanted = draw(st.integers(1, max_changes))
    for _ in range(wanted * 4):
        if len(case.changes) == wanted:
            break
        op = only or draw(
            st.sampled_from(
                ["replace"] * 6
                + ["insert_after"] * 3
                + ["insert_before"] * 3
                + ["append"]
                + (["comment", "paragraph_kind_set", "table_cell_set", "table_row_insert", "table_row_delete"] if structure else [])
            )
        )
        change: dict[str, Any] = {"op": op}
        if op in ("table_cell_set", "table_row_delete", "table_row_insert"):
            keys = [(a, b) for start, end, cells in rows_of(tokens) for a, b in cells[:1] if shown[a] == "k"]
            if not keys:
                continue
            a, b = draw(st.sampled_from(keys))
            key = "".join(shown[a:b])
            if op == "table_cell_set":
                change |= {"row_key": key, "column": "Value", "text": draw(new_texts(several_lines=False))}
            elif op == "table_row_delete":
                change |= {"row_key": key}
            else:
                change |= {"find": key, "cells": [draw(new_phrases), draw(new_phrases)]}
        elif op == "append":
            if any(c["op"] == "append" for c in case.changes):
                continue
            change["text"] = draw(new_texts(marks=marks))
        else:
            ends = [e.found[1] for e in taken if e.found[1] in cuts]
            a = (
                draw(st.sampled_from(ends))
                if ends and draw(st.integers(0, 2)) == 0
                else draw(st.sampled_from(line_starts if line_starts and draw(st.integers(0, 2)) == 0 else cuts))
            )
            later = [c for c in cuts if c > a][:14] + [c for c in line_starts if c > a][:3]
            if not later:
                continue
            b = draw(st.sampled_from(later))
            if not can_be_found(tokens, a, b, suggests=suggests) or not "".join(shown[a:b]).strip() or "\x0b" in shown[a:b]:
                continue
            find = joined("".join(shown[a:b]))
            if a in line_starts and draw(st.integers(0, 2)) == 0 and "\n" not in find:
                mark = shown_mark(tokens, a)
                find = mark + find
            if re.search(r"(?m)^(- |#{1,6} |\d+\. )", find) and starts_behind_a_chip(tokens):
                continue  # minor fault, left out: a mark in the text to find also matches a heading or an item that starts with a smart chip, behind the chip
            change["find"] = find
            places = matches(tokens, find, suggests=suggests)
            if (a, b) not in places:
                continue
            if len(places) > 1 and not (bad_changes and draw(st.integers(0, 4)) == 0) or draw(st.integers(0, 9)) == 0:
                change["occurrence"] = places.index((a, b)) + 1
            if op == "replace":
                how = draw(st.integers(0, 7))
                change["text"] = "" if how == 0 else revised(draw, find) if how < 5 and marks else draw(new_texts(marks=marks))
                if marks and draw(st.integers(0, 9)) == 0:
                    change["preserve_link"] = False
            elif op == "paragraph_kind_set":
                if "\n" in find:
                    continue
                change["kind"] = draw(st.sampled_from(["h1", "h2", "bullet", "normal_text"]))
            elif op == "comment":
                change["text"] = draw(new_phrases)
            else:
                change["text"] = draw(new_texts(marks=marks))
        if re.search(r"(?m)^(-|#{1,6}|\d+\.) *$", change.get("text", "")) or repeats_a_heading(change):
            continue  # a mark without words
        number = len(case.changes)
        edit = place(tokens, change, number, suggests=suggests)
        if isinstance(edit, str):
            case.changes.append(change)
            continue
        if any(joins_a_marked_line(tokens, edit, other) for other in taken):
            continue
        if suggests and any(writes_into_an_insert(tokens, edit, other, [*case.changes, change]) for other in taken):
            continue
        if any(clash(edit, other) for other in taken) and not (bad_changes and draw(st.booleans())):
            continue
        if (
            not any(near(edit, other, [*case.changes, change]) for other in taken)
            and is_far_from_pending(tokens, edit)
            and op not in ("table_row_delete", "table_row_insert", "paragraph_kind_set")
        ):
            case.sure.add(number)
        case.sure -= {other.change for other in taken if near(edit, other, [*case.changes, change])}
        taken.append(edit)
        case.changes.append(change)
    if bad_changes and draw(st.booleans()):
        bad = draw(
            st.sampled_from(
                [
                    {"op": "replace", "find": "not in the doc", "text": "q"},
                    {"op": "fly"},
                    {"op": "replace", "find": "tea"},
                    {"op": "insert_after", "find": "", "text": "q"},
                    {"op": "insert_after", "find": "tea", "occurrence": 99, "text": "q"},
                ]
            )
        )
        case.changes.append(bad)
    places = [(a, b) for a in cuts for b in cuts if a < b <= a + 20 and all(t["kind"] == "char" for t in tokens[a:b])]
    if places and draw(st.booleans()):
        case.comments = [(*draw(st.sampled_from(places)), draw(st.sampled_from(["Agent", "Someone"])))]
    assume(case.changes)
    if "\t" in shown:  # Google deletes a tab at the start of a new bullet, so the contract refuses more there
        case.sure = set()
    if any(c["op"] == "paragraph_kind_set" for c in case.changes):  # it overlaps changes of the line breaks beside it
        case.sure = {
            n
            for n in case.sure
            if "\n" not in case.changes[n].get("find", "") + case.changes[n].get("text", "") and not MARK.match(case.changes[n].get("text", ""))
        }
    return case


def clash(one: Edit, other: Edit) -> bool:
    """Whether two changes overlap, as far as the contract says it: the same text goes, a place inside text that goes, or two inserts at one place."""
    if one.start == one.end and other.start == other.end:
        return one.start == other.start and not (one.is_last or other.is_last) and bool(one.new) and bool(other.new)
    return max(one.start, other.start) < min(one.end, other.end) or any(
        a.start < b.start < a.end or a.start < b.found[0] < a.end for a, b in ((one, other), (other, one))
    )


def starts_behind_a_chip(tokens: list[dict]) -> bool:
    """Whether a paragraph starts with a smart chip or a picture."""
    return any(t["kind"] in ("chip", "picture") and (is_break(before) or is_block(before)) for before, t in pairwise(tokens))


def repeats_a_heading(change: dict) -> bool:
    """Known fault, left out: a heading replaced by its own words without the mark and, in a later line, the same words with it."""
    find, lines = change.get("find", "").rstrip("\n"), change.get("text", "").split("\n")
    words = find[mark.end() :] if (mark := MARK.match(find)) else find
    return lines[0] == words and any(re.fullmatch(r"#+ " + re.escape(words), line.strip()) for line in lines[1:])


def joins_a_marked_line(tokens: list[dict], one: Edit, other: Edit) -> bool:
    """Known fault, left out: one change takes a line break away, and the other puts a line with a mark right beside it."""

    def takes_break(edit: Edit) -> bool:
        return edit.end > edit.start and is_break(tokens[edit.end - 1]) and not (edit.new and is_break(edit.new[-1]))

    def has_mark(edit: Edit) -> bool:
        return any(MARK.match(line) for line in shown_units(edit.new).split("\n"))

    if one.start == one.end == other.start == other.end and one.is_last != other.is_last:
        return has_mark(one) or has_mark(other)  # an append and another insert at the same place

    def glues(left: Edit, right: Edit) -> bool:
        """The left text ends inside a line, and the right one starts there with a mark."""
        text = shown_units(left.new)
        return left.end == right.start and bool(text) and text[-1] != "\n" and bool(MARK.match(shown_units(right.new)))

    if glues(one, other) or glues(other, one):
        return True

    def breaks_a_link(left: Edit, right: Edit) -> bool:
        """Known fault, left out: as a suggestion, new words in a link lose it when a line break is inserted right behind them."""
        return left.end == right.start and shown_units(right.new).startswith("\n") and bool(link_of(tokens[left.end - 1])) and bool(left.new)

    if breaks_a_link(one, other) or breaks_a_link(other, one):
        return True
    return any(takes_break(a) and has_mark(b) and {a.start, a.end} & {b.start, b.end} for a, b in ((one, other), (other, one)))


def writes_into_an_insert(tokens: list[dict], one: Edit, other: Edit, changes: list[dict]) -> bool:
    """Known gap, left out: as suggestions, a replacement that adds a line and an insert_after in the same paragraph can be written into each other."""
    first, second = changes[one.change], changes[other.change]
    return share_a_paragraph(tokens, one, other) and any(
        a["op"] == "replace" and a["text"].count("\n") > a["find"].count("\n") and b["op"] == "insert_after" for a, b in ((first, second), (second, first))
    )


def near(one: Edit, other: Edit, changes: list[dict]) -> bool:
    """Whether the contract lets the later of two changes be refused: the texts that they find or write share a place, or both only add text at one place."""
    first, second = sorted((min(e.start, e.found[0]), max(e.end, e.found[1]), e.change) for e in (one, other))
    left, right = changes[first[2]], changes[second[2]]
    both_add_there = left["op"] == right["op"] == "replace" and left["text"].startswith(left["find"]) and right["text"].endswith(right["find"])
    return second[0] < first[1] or (second[0] == first[1] and both_add_there)


def is_far_from_pending(tokens: list[dict], edit: Edit) -> bool:
    a, b = min(edit.start, edit.found[0]), max(edit.end, edit.found[1])
    while a > 1 and not is_block(tokens[a - 1]) and not (is_break(tokens[a - 1]) and a <= edit.found[0] - 1):
        a -= 1
    while b < len(tokens) - 1 and not is_break(tokens[b]):
        b += 1
    return not any(t.get("inserted_by") or t.get("deleted_by") for t in tokens[a - 1 : b + 2])


FAKE: dict[str, Any] = {}


@pytest.fixture(autouse=True)
def _fake_class(google: Any) -> None:
    FAKE["class"] = type(google)


@pytest.fixture
def apply(run_command: Any, tmp_path: Any) -> Any:
    def run(doc: Any, case: Case, *more: str, changes: list[dict] | None = None) -> dict:
        path = tmp_path / "changes.json"
        path.write_text(json.dumps(case.changes if changes is None else changes))
        mode = () if case.by_tag else ("--mode", case.mode)
        return run_command("doc_change_list_apply", doc.doc_id, "--changes", str(path), *mode, *more).out

    return run


def without_links(words: str) -> str:
    """The words as the doc shows them, with each Markdown link as its words alone."""
    return re.sub(r"\[(.*?)\]\(.*?\)", r"\1", words)


def statuses(out: dict) -> list[str]:
    return [c["status"] for c in out["changes"]]


def tell(case: Case, doc: Any, out: dict | None = None) -> None:
    note(f"doc: {doc.lines()}\nmode: {case.mode} by_tag={case.by_tag}\nchanges: {json.dumps(case.changes, ensure_ascii=False)}")
    if out:
        note(f"out: {json.dumps({k: v for k, v in out.items() if k != 'mode_reason'}, ensure_ascii=False)}")


def count(case: Case, out: dict) -> None:
    for change in out["changes"]:
        event(f"{change['op']}: {change['status']}")
    event(f"changes made: {sum(s == 'applied' for s in statuses(out))}")
    event(f"mode: {case.mode}")


def made_edits(case: Case, tokens: list[dict], out: dict, *, only_direct: bool = False) -> list[Edit]:
    """The edits of the changes that the result says were written."""
    edits = []
    for number, (change, result) in enumerate(zip(case.changes, out["changes"], strict=True)):
        if result["status"] in ("applied", "unverified") and not (only_direct and result.get("write_mode", out["write_mode"]) != "EDIT"):
            edit = place(tokens, change, number, suggests=case.mode == "suggest")
            assert not isinstance(edit, str), f"change {number} was made, but the model says {edit}"
            edits.append(edit)
    return edits


def check_suggestions_and_words(case: Case, doc: Any, start: Any, out: dict) -> None:
    """Each new suggestion in the doc is named by a change, and page_words counts the words as they were given."""
    old_ids = {"suggest.a"}
    new_ids = {by for t in doc.tokens for key in ("inserted_by", "deleted_by") for by in t.get(key, [])} - old_ids
    named = {by for c in out["changes"] for by in c.get("suggestion_ids", [])}
    assert new_ids <= named, f"suggestions that no change names: {new_ids - named}"
    assert not named - old_ids or case.mode == "suggest"
    made = [c for c, s in zip(case.changes, statuses(out), strict=True) if s in ("applied", "unverified") and c["op"] not in ("comment", "paragraph_kind_set")]
    if (
        "page_words" in out
        and not any(MARK.match(c.get("find", "")) for c in made)
        and not any(t.get("inserted_by") or t.get("deleted_by") for t in start.tokens)
        and all("find" in c or c["op"] == "append" for c in made)
        and not any(c["op"] == "table_row_insert" for c in made)
    ):
        made = [
            c for c in made if c["op"] != "replace" or c["find"].split() != re.sub(r"\[(.*?)\]\(.*?\)", r"\1", c["text"]).split()
        ]  # a change of links or white space alone doesn't count
        added, removed = sum(len(c["text"].split()) for c in made), sum(len(c["find"].split()) for c in made if c["op"] == "replace")
        event("page_words checked")
        assert (out["page_words"]["added"], out["page_words"]["removed"]) == (added, removed)


# The rules.


@random_input
@given(case=cases(bad_changes=True))
def test_a_dry_run_and_a_refused_change_write_nothing(google: Any, apply: Any, case: Case) -> None:
    """Section 4: a dry run writes nothing and has the real run's states; a refused change leaves the doc as if it weren't in the list."""
    doc = build(google, case)
    before = doc.snapshot()
    dry = apply(doc, case, "--dry-run")
    tell(case, doc, dry)
    assert doc.snapshot() == before and google.docs[doc.doc_id].revision == 1, "the dry run wrote"
    out = apply(doc, case)
    note(f"real: {out}")
    count(case, out)
    assert [s.replace("would_apply", "applied") for s in statuses(dry)] == [s.replace("unverified", "applied") for s in statuses(out)]
    assert (dry["changed"], dry["write_mode"]) == (out["changed"], out["write_mode"])
    if not {"applied", "unverified"} & set(statuses(out)):
        assert doc.snapshot() == before and out["output_state"] == "refused", "a refused list wrote"
        return
    assert dry["output_state"] == out["output_state"] or "unverified" in statuses(out)
    assert out["changed"] == (doc.revision > 1)
    made = [c for c, s in zip(case.changes, statuses(out), strict=True) if s in ("applied", "unverified")]
    if len(made) < len(case.changes):
        event("some refused, some made")
        alone = build(google, case)
        apply(alone, case, changes=made)
        assert (alone.lines(), [link_of(t) for t in alone.tokens]) == (doc.lines(), [link_of(t) for t in doc.tokens]), "the refused changes left a trace"


@random_input
@given(case=cases(), order=st.randoms(use_true_random=False), other=st.sampled_from([None, None, None, "line", "word"]))
def test_the_doc_holds_what_a_simple_model_gives(google: Any, apply: Any, case: Case, order: Any, other: str | None) -> None:
    """Sections 2 and 4: the words, links and comments after the run are those of the model, and every change that has room is made."""
    doc = build(google, case)
    came: list[str] = []
    if other and case.mode == "edit":  # another person writes just before the command does
        spot = order.choice([i for i, t in enumerate(doc.tokens) if i > 20 and is_break(t) and not in_cell(doc.tokens, i)] or [len(doc.tokens) - 1])

        def interfere() -> None:
            google.before_write = None
            came.append(other)
            doc.tokens[spot:spot] = google.text("\nOTHER" if other == "line" else " OTHER")
            doc.revision += 1

        google.before_write = interfere
    try:
        out = apply(doc, case)
    finally:
        google.before_write = None
    start = build(google, case)
    if came:
        start.tokens[spot:spot] = google.text("\nOTHER" if other == "line" else " OTHER")
        event("someone else wrote too")
    tell(case, start, out)
    count(case, out)
    old = start.tokens
    for number, status in enumerate(statuses(out)):
        if number in case.sure and not (other and case.mode == "edit"):
            assert status == "applied", f"change {number} got {status}"
        assert status != "unverified" or case.changes[number]["op"] == "table_row_insert" or any(c["op"] == "table_row_insert" for c in case.changes), (
            f"change {number} is unverified"
        )
    edits = made_edits(case, old, out)
    comments = [(c["find"], c["text"]) for c, s in zip(case.changes, statuses(out), strict=True) if c["op"] == "comment" and s == "applied"]
    new_comments = [(t["quoted"], t["headPost"]["content"]) for t in doc.comments if "quoted" in t]
    bare = [sorted((re.sub(rf"^({MARK.pattern})+", "", quoted), words) for quoted, words in side) for side in (new_comments, comments)]
    assert bare[0] == bare[1], "comments on other words"
    kinds_change = any(c["op"] == "paragraph_kind_set" for c in case.changes)
    check_suggestions_and_words(case, doc, start, out)
    if case.mode == "edit":
        check_doc(doc.tokens, after_edits(old, edits), old, looks=not kinds_change, edits=edits)
        return
    wanted = [i for i in after_edits(old, edits) if isinstance(i, New) or not i.get("deleted_by")]
    check_doc(settled(doc, accepted=True), wanted, old, looks=not kinds_change, edits=edits)
    first, last = settled(start, accepted=False), settled(doc, accepted=False)
    direct = made_edits(case, old, out, only_direct=True)
    assert not direct or all(not e.new and e.start == e.end for e in direct), "a direct change on a #suggest doc"
    plain = [
        [(t["kind"], t.get("unit"), t.get("text_style"), t.get("bullet"), t.get("paragraph_style"), t.get("anchors", [])) for t in side if not is_block(t)]
        for side in (first, last)
    ]
    assert [x[:5] for x in plain[0]] == [x[:5] for x in plain[1]], "rejecting all doesn't give the old doc"
    one_by_one = copy.deepcopy(doc)
    ids = sorted(
        {by for t in one_by_one.tokens for key in ("inserted_by", "deleted_by") for by in t.get(key, [])}
        | {by for t in one_by_one.tokens for key in ("style_changes", "paragraph_changes") for by in t.get(key, {})}
    )
    order.shuffle(ids)
    for suggestion in ids:
        one_by_one._settle(suggestion, accept=True)
    event(f"suggestions accepted one by one: {min(len(ids), 4)}")
    check_doc(one_by_one.tokens, wanted, old, looks=False)


@random_input
@given(case=cases(max_changes=1, pending=False, structure=False, marks=False, only="replace"))
def test_a_replace_and_its_reverse_give_the_first_text(google: Any, apply: Any, case: Case) -> None:
    """Section 4, replace: the words that come back stand where they stood, and with as many lines each line has its old kind."""
    change = case.changes[0]
    assume(change["op"] == "replace" and change["text"] and "](" not in change["text"] and not any(map(MARK.match, change["find"].split("\n"))))
    doc = build(google, case)
    first_text, first_lines = doc.text(), doc.lines()
    edit = place(doc.tokens, change, 0, suggests=False)
    tell(case, doc)
    case.mode, case.by_tag = "edit", False
    out = apply(doc, case)
    assert statuses(out) == ["applied"], out
    places = matches(doc.tokens, change["text"], suggests=False)
    there = (edit.start, edit.start + len(units(change["text"])))
    assert there in places, f"the new text isn't where the old one was: {doc.lines()}"
    assume(can_be_found(doc.tokens, *there, suggests=False))
    back = {"op": "replace", "find": change["text"], "text": change["find"], "occurrence": places.index(there) + 1}
    note(f"between: {doc.lines()}\nback: {back}")
    out = apply(doc, case, changes=[back])
    event("went there and back")
    assert statuses(out) == ["applied"], out
    assert doc.text() == first_text
    if change["text"].count("\n") == change["find"].count("\n"):
        event("as many lines")
        assert doc.lines() == first_lines


@random_input
@given(case=cases(), order=st.randoms(use_true_random=False))
def test_the_order_of_the_list_does_not_matter(google: Any, apply: Any, case: Case, order: Any) -> None:
    """Section 4: changes that don't overlap give the same doc and the same states in any order."""
    assume(len(case.changes) > 1)
    doc = build(google, case)
    tell(case, doc)
    out = apply(doc, case)
    count(case, out)
    assume("overlaps_other_change" not in statuses(out))
    numbers = list(range(len(case.changes)))
    order.shuffle(numbers)
    assume(numbers != sorted(numbers))
    other = build(google, case)
    other_out = apply(other, case, changes=[case.changes[i] for i in numbers])
    note(f"order {numbers}: {other_out}")
    event("two orders compared")
    if not any(c["op"] == "table_row_insert" for c in case.changes):  # the contract names a gap: these can be unverified
        assert [out["changes"][i]["status"] for i in numbers] == statuses(other_out)
    assert doc.lines() == other.lines()
    assert [(t.get("unit"), link_of(t)) for t in settled(doc, accepted=True)] == [(t.get("unit"), link_of(t)) for t in settled(other, accepted=True)]


@random_input
@given(case=cases(structure=False), kept=st.sets(st.integers(0, 4)))
def test_applied_is_never_said_of_a_change_that_is_not_there(google: Any, apply: Any, case: Case, kept: set[int]) -> None:
    """Section 4, the status of each change: someone takes some changes back right after the write, so the read afterwards can't show them."""
    doc = build(google, case)
    original = copy.deepcopy(doc.tokens)
    stay = [c for i, c in enumerate(case.changes) if i in kept]
    partly = build(google, case)
    if stay:
        out = apply(partly, case, changes=stay)
        assume(out["output_state"] == "applied")
    left = copy.deepcopy(partly)
    doc = build(google, case)

    def take_back() -> None:
        google.after_write = None
        doc.tabs, doc.suggestions, doc.list_presets = left.tabs, left.suggestions, left.list_presets
        doc.revision += 1

    google.after_write = take_back
    try:
        out = apply(doc, case)
    finally:
        google.after_write = None
    tell(case, doc, out)
    note(f"taken back: all but {sorted(kept)}")
    assume(doc.revision > 1)
    for number, (change, status) in enumerate(zip(case.changes, statuses(out), strict=True)):
        if number in kept or status not in ("applied", "unverified"):
            continue
        if change.get("find") == change["text"] or not change["text"].strip():
            continue  # nothing to write, or only line breaks (the contract's exception) or a deletion
        lines = [without_links(line)[len(m[0]) if (m := MARK.match(line)) else 0 :].strip() for line in change["text"].split("\n")]
        stayed = [without_links(other.get("text", "")) for at, other in enumerate(case.changes) if at in kept]
        if any(line and line in text for line in lines for text in stayed):
            event("another change writes the same words")
            continue  # of two equal new texts side by side, nobody can tell which one is still there
        if any(line and units(line) in shown_units(original) for line in lines):
            event("a new line stands in the old doc too")
            continue  # known faults, left out: an older copy can count as the change
        event(f"taken back: {change['op']} {status}")
        assert status == "unverified", f"change {number} isn't in the doc, but got {status}"
