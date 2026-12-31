"""A fake Google for the nn-gdocs tests, and ways to run the command and the MCP tools against it.

It is built from tools__contract, section 9. The fake keeps each doc as a list of tokens, one for each of Google's index positions, and applies the
requests it gets, so a test judges a write by the doc it leaves.
"""

from __future__ import annotations

import asyncio
import copy
import html
import importlib
import io
import itertools
import json
import os
import re
import shutil
import socket
import sys
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from email import message_from_bytes
from html.entities import codepoint2name
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

ACCOUNT = "claude"
AGENT = "Agent"  # the display name that the fake HOME's human-edits-watch.json lists as an agent account
DOC_ID = "1DocForTests-0123456789-abcdefghijklmnopqrst"
NN_FOLDER_ID = "FolderForTests_abcdefghijklmnopqrstuvw"
DOC_MIME_TYPE = "application/vnd.google-apps.document"
DOCX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOWNLOAD_HOST = "doc-00-94-docstext.googleusercontent.com"  # where Google redirects the export of an old version to
PROGRAMS = ("nn_gdocs__cli", "nn_gdocs_mcp_server", "comment_thread_sweep_resolve")
PICTURE_ID = "kix.picture"
STYLE_APART = ".style_apart"  # ends the ID of a suggested named style that is a suggestion of its own, until it gets one
REST_OF_LINK = ".rest_of_link"  # ends the ID of a suggested link that widened to a whole old link, until it gets an ID of its own
NO_CONNECTION = (httpx.ConnectError, httpx.ConnectTimeout)  # nothing reaches Google
Token = dict[str, Any]


class BadRequest(Exception):
    """A request that Google would answer with HTTP 400."""


class NotFound(Exception):
    """A request that Google would answer with HTTP 404."""


class Forbidden(Exception):
    """A request that Google would answer with HTTP 403."""


def _units(text: str) -> list[str]:
    """Split text into UTF-16 code units, because Google counts positions in them."""
    raw = text.encode("utf-16-le")
    return [chr(int.from_bytes(raw[i : i + 2], "little")) for i in range(0, len(raw), 2)]


def _join(units: list[str]) -> str:
    return "".join(units).encode("utf-16-le", "surrogatepass").decode("utf-16-le")


def _char(unit: str, *, text_style: dict[str, Any] | None = None, inserted_by: str | None = None, deleted_by: str | None = None) -> Token:
    return {
        "kind": "char",
        "unit": unit,
        "text_style": dict(text_style or {}),
        "inserted_by": [inserted_by] if inserted_by else [],
        "deleted_by": [deleted_by] if deleted_by else [],
        "style_changes": {},
        "paragraph_style": {"namedStyleType": "NORMAL_TEXT"},
        "bullet": None,
        "paragraph_changes": {},  # on a line break: a suggestion's ID -> the paragraph_style and bullet that it would give the paragraph
    }


# A paragraph's bullet is None, one of these, or an item of a list that a write has made. The other ones are of a second list of the same kind.
LIST_ITEMS = {
    "bullet": {"listId": "kix.list"},
    "nested bullet": {"listId": "kix.list", "nestingLevel": 1},
    "nested nested bullet": {"listId": "kix.list", "nestingLevel": 2},
    "number": {"listId": "kix.numbers"},
    "nested number": {"listId": "kix.numbers", "nestingLevel": 1},
    "other bullet": {"listId": "kix.list2"},
    "other number": {"listId": "kix.numbers2"},
}
KIND_OF_PRESET = {"BULLET_DISC_CIRCLE_SQUARE": "bullet", "NUMBERED_DECIMAL_ALPHA_ROMAN": "number"}
PRESET_OF_LIST = dict(zip(("kix.list", "kix.list2", "kix.numbers", "kix.numbers2"), [p for p in KIND_OF_PRESET for _ in range(2)], strict=True))


# Items of other lists: their names are for text(), and their lists are in every doc. Each list has the same kind of number at its two levels.
OTHER_LIST_ITEMS = {
    "number of a second list": {"listId": "kix.second"},
    "nested number of a second list": {"listId": "kix.second", "nestingLevel": 1},
    "number from 5": {"listId": "kix.from_5"},
    "number from 12": {"listId": "kix.from_12"},
    "number with a bracket": {"listId": "kix.bracket"},
    "letter": {"listId": "kix.letters"},
    "roman number": {"listId": "kix.roman"},
}

# The other lists weren't made by a preset of KIND_OF_PRESET, so nothing that a write makes joins them by itself. Each has a name for lines().
KIND_OF_OTHER_LIST = {
    "kix.second": "number",
    "kix.from_5": "number",
    "kix.from_12": "number",
    "kix.bracket": "number",
    "kix.letters": "letter",
    "kix.roman": "roman number",
}


def _numbered_levels(glyph_type: str = "DECIMAL", *, first: int = 1, mark: str = ".") -> dict[str, Any]:
    levels = [{"glyphType": glyph_type, "glyphFormat": f"%{level}{mark}", "startNumber": first if level == 0 else 1} for level in range(2)]
    return {"listProperties": {"nestingLevels": levels}}


OTHER_LISTS = {
    "kix.second": _numbered_levels(),
    "kix.from_5": _numbered_levels(first=5),
    "kix.from_12": _numbered_levels(first=12),
    "kix.bracket": _numbered_levels(mark=")"),
    "kix.letters": _numbered_levels("ALPHA"),
    "kix.roman": _numbered_levels("UPPER_ROMAN"),
}


def _list_indent(bullet: dict[str, Any] | None) -> dict[str, Any]:
    """The indent of a list item at its level. It stays when the bullet is taken off, unless a write clears it."""
    if bullet is None:
        return {}
    start = 36 * (bullet.get("nestingLevel", 0) + 1)
    return {"indentStart": {"magnitude": start, "unit": "PT"}, "indentFirstLine": {"magnitude": start - 18, "unit": "PT"}}


def text(
    content: str,
    *,
    link: str | None = None,
    font: str | None = None,
    inserted_by: str | None = None,
    deleted_by: str | None = None,
    bullet: bool | str = False,
    style: str | None = None,
) -> list[Token]:
    """Tokens for a piece of a doc. A paragraph ends with a line break, whose token holds the paragraph's bullet and style.

    bullet is a name in LIST_ITEMS or OTHER_LIST_ITEMS, or True for a plain one."""
    text_style: dict[str, Any] = {"link": {"url": link}} if link else {}
    text_style |= {"weightedFontFamily": {"fontFamily": font, "weight": 400}} if font else {}
    tokens = [_char(u, text_style=text_style, inserted_by=inserted_by, deleted_by=deleted_by) for u in _units(content)]
    for token in tokens:
        if token["unit"] == "\n":
            token["bullet"] = (LIST_ITEMS | OTHER_LIST_ITEMS)["bullet" if bullet is True else bullet] if bullet else None
            token["paragraph_style"] |= {"namedStyleType": style or "NORMAL_TEXT"} | _list_indent(token["bullet"])
    return tokens


def _link(token: Token) -> dict[str, Any] | None:
    """The link in textStyle. Suggested text directly after a link has that link there, although the suggestion takes it off."""
    return token.get("text_style", {}).get("link")


def _link_as_suggested(token: Token, suggestion: str | None = None) -> dict[str, Any] | None:
    """The link that a token has with this suggestion accepted, and on text that is only suggested, with its own accepted."""
    changes = token.get("style_changes", {})
    change = changes.get(suggestion) if suggestion in changes or not token.get("inserted_by") else next(iter(changes.values()), None)
    return _link(token if change is None else {"text_style": change})


# What Google gives the text between Markdown's backticks: Roboto Mono in #188038.
CODE_STYLE = {
    "weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400},
    "foregroundColor": {"color": {"rgbColor": {"red": 0.09411765, "green": 0.5019608, "blue": 0.21960784}}},
}


def _styled(content: str, *names: str) -> list[Token]:
    """Tokens with these parts of CODE_STYLE."""
    return [token | {"text_style": {name: copy.deepcopy(CODE_STYLE[name]) for name in names}} for token in text(content)]


# What isn't plain words in a line. The part of a bare address before a <...> is a link, and the <...> is dropped even with a backslash before it.
CODE_LINK_OR_TAG = re.compile(
    r"""
    (?<!`)(?P<marks>`+)(?!`)(?P<code>.+?)(?<!`)(?P=marks)(?!`)
    | \[(?P<words>[^\[\]]*)\]\((?:(?P<address>https?://[^()\s<>]+)|<(?P<address_in_brackets>https?://[^<>\s]+)>)\)
    | (?P<cut_address>https?://[^\s<>\\]*)\\?<[^<>]*>
    | (?<!\\)<(?:
        (?P<line_break>br[ ]?/?)
        | (?P<linked>(?:https?://|mailto:)[^\s<>]+)
        | (?P<email>[\w.+-]+@[\w.-]+)
        | (?P<dropped>!--.*?--|/?[A-Za-z][\w-]*(?:\s[^<>]*)?/?)
      )>
    """,
    re.VERBOSE,
)
EMPHASIS = {1: {"italic": True}, 2: {"bold": True}, 3: {"bold": True, "italic": True}}  # by the number of asterisks or underscores


def _may_open(line: str, marks: re.Match[str], *, closes: bool = False) -> bool:
    """CommonMark's rule for asterisks and underscores: whether they may open emphasis, or close it. In **`x`**s the last ones can't close it, so all
    stay as typed. Underscores inside a word, as in a__b, never can.
    """
    before, after = line[: marks.start()][-1:] or " ", line[marks.end() :][:1] or " "
    inside, outside = (before, after) if closes else (after, before)
    return not inside.isspace() and (inside.isalnum() or not outside.isalnum()) and not (marks[0][0] == "_" and outside.isalnum())


def _from_markdown_words(line: str) -> list[Token]:
    """Text between backticks is code, [words](address) is a link, and text between asterisks or underscores is bold or italic. An address between < and >
    is a link, <br> ends the paragraph and adds an empty one, and any other tag or comment is dropped.

    A backslash before a mark goes outside code, and the rest is typed.
    """
    taken = [found.span() for found in CODE_LINK_OR_TAG.finditer(line)]
    marks = [m for m in re.finditer(r"(?<![\\*])\*{1,3}(?!\*)|(?<![\\_])_{1,3}(?!_)", line) if not any(start <= m.start() < end for start, end in taken)]
    for number, opening in enumerate(marks):
        for closing in marks[number + 1 :] if _may_open(line, opening) else []:
            if closing[0] == opening[0] and _may_open(line, closing, closes=True):
                inner = _from_markdown_words(line[opening.end() : closing.start()])
                for token in inner:
                    token["text_style"] |= EMPHASIS[len(opening[0])]
                return [*_from_markdown_words(line[: opening.start()]), *inner, *_from_markdown_words(line[closing.end() :])]
    tokens, position = [], 0
    for found in CODE_LINK_OR_TAG.finditer(line):
        tokens += text(_without_backslashes(line[position : found.start()]))
        if found["code"]:
            tokens += _styled(found["code"], *CODE_STYLE)
        elif found["words"] is not None:
            tokens += text(_without_backslashes(found["words"]), link=found["address"] or found["address_in_brackets"])
        elif found["line_break"]:
            tokens += text("\n\n")
        elif address := found["cut_address"] or found["linked"] or found["email"]:
            tokens += text(address, link=f"mailto:{address}" if found["email"] else address)
        position = found.end()
    return tokens + text(_without_backslashes(line[position:]))


def _without_backslashes(words: str) -> str:
    return re.sub(r"\\([_\[\]()`*#.:<-])", r"\1", words)


def _with_the_rest_of_its_code(line: str, following: list[str]) -> str:
    """The line, and the lines of the same paragraph that code between backticks goes on in, which are taken out of ``following``."""
    in_paragraph = list(itertools.takewhile(lambda below: not re.match(r"\s*$|```|\||#{1,6} |- ", below), following))
    for count in range(1, len(in_paragraph) + 1):
        joined = " ".join([line, *in_paragraph[:count]])
        if any(found["code"] and found.start() < len(line) < found.end() for found in CODE_LINK_OR_TAG.finditer(joined)):
            del following[:count]
            return _with_the_rest_of_its_code(joined, following)
    return line


def _ends_with_empty_paragraph(tokens: list[Token]) -> bool:
    return bool(tokens) and tokens[-1].get("unit") == "\n" and (len(tokens) == 1 or tokens[-2].get("unit", "\n") == "\n")


def from_markdown(markdown: str) -> list[Token]:
    """What Google makes of a Markdown file, as far as the tests need it: tables, headings, ``` blocks and what _from_markdown_words does.

    Each line is a paragraph, unless code between backticks goes on in the next one.
    """
    tokens: list[Token] = []
    lines = markdown.rstrip("\n").split("\n")
    while lines:
        line = lines.pop(0)
        if line.startswith("```") and "```" in lines:
            end = lines.index("```")
            edge = _styled("\ue907", "foregroundColor")
            while _ends_with_empty_paragraph(tokens):
                tokens.pop()
            if tokens and not tokens[-1].get("paragraph_style", {}).get("namedStyleType", "").startswith("HEADING") and tokens[-2].get("unit") != "\ue907":
                tokens += text("\n")
            tokens += [*edge, *_styled("".join(f"{code}\n" for code in lines[:end]), *CODE_STYLE), *copy.deepcopy(edge)]
            del lines[: end + 1]
            while lines and not lines[0]:
                del lines[0]
            if not (lines and re.match(r"#{1,6} ", lines[0])):  # else the closing edge is the first character of the heading
                tokens += text("\n")
        elif line.startswith("|") and lines and re.fullmatch(r"[|\s:-]+", lines[0]):
            del lines[0]
            rows = [line]
            while lines and lines[0].startswith("|"):
                rows.append(lines.pop(0))
            cells = [[_from_markdown_words(cell.strip()) for cell in row.strip().strip("|").split("|")] for row in rows]
            tokens.append({"kind": "table", "columns": [{"widthType": "EVENLY_DISTRIBUTED"} for _ in cells[0]]})
            for row in cells:
                tokens.append({"kind": "row"})
                for cell in row:
                    tokens += [{"kind": "cell"}, *cell, *text("\n")]
            tokens += [{"kind": "table_end"}, *(text("\n") if not lines else [])]
        else:
            heading = re.match(r"(#{1,6}) ", line)
            line = line if heading else _with_the_rest_of_its_code(line, lines)
            tokens += _from_markdown_words(line[heading.end() :] if heading else line)
            tokens += text("\n", style=f"HEADING_{len(heading[1])}" if heading else None)
    return tokens


def horizontal_line(*, inserted_by: str | None = None) -> list[Token]:
    return [{"kind": "line"} | ({"inserted_by": [inserted_by]} if inserted_by else {}), *text("\n", inserted_by=inserted_by)]


def picture() -> list[Token]:
    return [{"kind": "picture"}]


def chip(kind: str, words: str, *, inserted_by: str | None = None, deleted_by: str | None = None) -> list[Token]:
    """A smart chip: a person, a link to a file (richLink), a dropdown or a date (dateElement), which shows ``words``."""
    properties = {
        "person": {"personId": "kix.person", "personProperties": {"name": words, "email": "someone@example.com"}},
        "email": {"personId": "kix.person", "personProperties": {"email": words}},
        "richLink": {"richLinkId": "kix.file", "richLinkProperties": {"title": words, "uri": "https://example.com/file", "mimeType": DOC_MIME_TYPE}},
        "dropdown": {"dropdownProperties": {"displayValue": words}},
        "dateElement": {"dateId": "kix.date", "dateElementProperties": {"displayText": words, "timestamp": "2026-01-05T12:00:00Z", "locale": "en"}},
    }[kind]
    pending = {name: [by] for name, by in (("inserted_by", inserted_by), ("deleted_by", deleted_by)) if by}
    return [{"kind": "chip", "shows": words, **pending, "element": {"person" if kind == "email" else kind: properties | {"textStyle": {}}}}]


def table_of_contents(*lines: list[Token]) -> list[Token]:
    return [{"kind": "contents"}, *(token for line in lines for token in line), {"kind": "contents_end"}]


PERSON_WITH_ACCESS = "01234567890123456789"  # who can open a doc, as Drive's permissionIds gives it: a person, or anyoneWithLink or anyone
GREY = {"color": {"rgbColor": {"red": 0.9, "green": 0.9, "blue": 0.9}}}


def table(*rows: list[str], inserted_by: str | None = None, header_rows: int = 0) -> list[Token]:
    """The first ``header_rows`` rows are header rows, with bold words and a background."""
    by = {"inserted_by": [inserted_by]} if inserted_by else {}
    tokens: list[Token] = [{"kind": "table", "columns": [{"widthType": "EVENLY_DISTRIBUTED"} for _ in rows[0]], **by}]
    for number, row in enumerate(rows):
        is_header = number < header_rows
        tokens.append({"kind": "row", "style": {"tableHeader": True} if is_header else {}, **by})
        for cell in row:
            words = text(f"{cell}\n", inserted_by=inserted_by)
            tokens += [{"kind": "cell", "style": {"backgroundColor": copy.deepcopy(GREY)} if is_header else {}, **by}, *words]
            for token in words if is_header else []:
                token["text_style"]["bold"] = True
    return [*tokens, {"kind": "table_end", **by}]


def _whole_change(token: Token) -> dict[str, Any]:
    """The pending change of a paragraph's style and bullet: what all suggestions give together, except for a named style apart, if there is another change."""
    changes = list(token["paragraph_changes"].values())
    result = {"bullet": token["bullet"], "paragraph_style": token["paragraph_style"]}
    for change in [change for change in changes if not change.get("is_apart")] or changes[:1]:
        result = _changed_only(result, change)
    return result


def _changed_only(now: dict[str, Any], change: dict[str, Any]) -> dict[str, Any]:
    """The bullet and style of a paragraph after a pending change, which leaves alone what it doesn't change, such as a heading that another suggestion made."""
    was, old, new = change.get("was"), now["paragraph_style"], change["paragraph_style"]
    if not was:
        return {"bullet": change["bullet"], "paragraph_style": new}
    changed = {name for name in {*was["paragraph_style"], *new} if was["paragraph_style"].get(name) != new.get(name)}
    style = {name: value for name, value in old.items() if name not in changed} | {name: value for name, value in new.items() if name in changed}
    return {"bullet": change["bullet"] if change["bullet"] != was["bullet"] else now["bullet"], "paragraph_style": style}


def _fields(arguments: dict[str, Any]) -> set[str]:
    """The names in a request's field mask, without their subfields. Google refuses a request whose mask is empty."""
    if not arguments.get("fields"):
        raise BadRequest("At least one field must be listed in 'fields'. (Use '*' to indicate all fields.)")
    return {name.split(".")[0] for name in arguments["fields"].split(",")}


def _pending_style(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """A suggested text style as Google gives it: only the fields that it changes, and which ones those are."""
    changed = [name for name in sorted({*old, *new}) if old.get(name) != new.get(name)]
    return {"textStyle": copy.deepcopy({n: new[n] for n in changed if n in new}), "textStyleSuggestionState": {f"{n}Suggested": True for n in changed}}


def _part_end(tokens: list[Token], start: int) -> int:
    """Where the part that starts at ``start`` ends: a table, row or cell ends after all that it holds."""
    kind = tokens[start]["kind"]
    if kind not in ("table", "row", "cell"):
        return start + 1
    next_part = {"table": (), "row": ("row",), "cell": ("cell", "row")}[kind]
    inner_tables = 0
    for position in range(start + 1, len(tokens)):
        found = tokens[position]["kind"]
        if inner_tables == 0 and found in next_part:
            return position
        if found == "table_end":
            if inner_tables == 0:
                return position + 1 if kind == "table" else position
            inner_tables -= 1
        inner_tables += found == "table"
    raise AssertionError(f"the {kind} at {start} has no end")


def _without(tokens: list[Token], is_removed: Callable[[Token], bool]) -> list[Token]:
    """The tokens that are left. A table, row or cell that is removed takes all that it holds with it."""
    left, position = [], 0
    while position < len(tokens):
        if is_removed(tokens[position]):
            position = _part_end(tokens, position)
        else:
            left.append(tokens[position])
            position += 1
    return left


@dataclass
class FakeTab:
    tab_id: str
    title: str
    tokens: list[Token]
    document_style: dict[str, Any] = field(default_factory=lambda: {"documentFormat": {"documentMode": "PAGELESS"}})
    parent: str | None = None  # the ID of the tab that this one is under
    segments: dict[str, str] = field(default_factory=dict)  # the words of its headers, footers and footnotes, by those three names
    other_anchors: dict[str, dict[str, Any]] = field(default_factory=dict)  # the ranges of comments that aren't on any words of tokens, by anchor

    def segments_as_json(self) -> dict[str, Any]:
        out = {}
        for name, words in self.segments.items():
            segment_id = f"kix.{name}"
            end = len(_units(words))
            paragraph = {"elements": [{"startIndex": 0, "endIndex": end, "textRun": {"content": words, "textStyle": {}}}], "paragraphStyle": {}}
            content = [{"startIndex": 0, "endIndex": end, "paragraph": paragraph}]
            out[name] = {segment_id: {f"{name.removesuffix('s')}Id": segment_id, "content": content}}
        return out

    def content(self) -> list[dict[str, Any]]:
        elements, position = self._content_from(1)
        assert position == len(self.tokens)
        return [{"endIndex": 1, "sectionBreak": {}}, *elements]

    def _content_from(self, position: int) -> tuple[list[dict[str, Any]], int]:
        elements = []
        while position < len(self.tokens) and self.tokens[position]["kind"] in ("char", "line", "picture", "chip", "table", "contents"):
            read = {"table": self._table_from, "contents": self._contents_from}.get(self.tokens[position]["kind"], self._paragraph_from)
            element, position = read(position)
            elements.append(element)
        return elements, position

    def _contents_from(self, start: int) -> tuple[dict[str, Any], int]:
        content, end = self._content_from(start + 1)
        assert self.tokens[end]["kind"] == "contents_end"
        return {"startIndex": start, "endIndex": end + 1, "tableOfContents": {"content": content}}, end + 1

    def _paragraph_from(self, start: int) -> tuple[dict[str, Any], int]:
        elements: list[dict[str, Any]] = []
        position, last_format = start, None
        while True:
            token = self.tokens[position]
            if token["kind"] == "line":
                elements.append({"startIndex": position, "endIndex": position + 1, "horizontalRule": {"textStyle": {}} | self._pending(position)})
                last_format = None
            elif token["kind"] == "picture":
                elements.append({"startIndex": position, "endIndex": position + 1, "inlineObjectElement": {"inlineObjectId": PICTURE_ID, "textStyle": {}}})
                last_format = None
            elif token["kind"] == "chip":
                ((kind, chip_properties),) = token["element"].items()
                elements.append({"startIndex": position, "endIndex": position + 1, kind: copy.deepcopy(chip_properties) | self._pending(position)})
                last_format = None
            else:
                run_format = (token["text_style"], token["inserted_by"], token["deleted_by"], token["style_changes"])
                if run_format != last_format:
                    run: dict[str, Any] = {"units": [], "textStyle": copy.deepcopy(token["text_style"])}
                    for key, name in (("inserted_by", "suggestedInsertionIds"), ("deleted_by", "suggestedDeletionIds")):
                        if token[key]:
                            run[name] = list(token[key])
                    if token["style_changes"]:
                        changes = token["style_changes"].items()
                        run["suggestedTextStyleChanges"] = {suggestion: _pending_style(token["text_style"], new) for suggestion, new in changes}
                    elements.append({"startIndex": position, "endIndex": position, "textRun": run})
                    last_format = run_format
                elements[-1]["textRun"]["units"].append(token["unit"])
                elements[-1]["endIndex"] = position + 1
            position += 1
            if token.get("unit") == "\n":
                break
        for element in elements:
            if "textRun" in element:
                element["textRun"]["content"] = _join(element["textRun"].pop("units"))
        paragraph: dict[str, Any] = {"elements": elements, "paragraphStyle": copy.deepcopy(token["paragraph_style"])}
        if token["bullet"]:
            paragraph["bullet"] = dict(token["bullet"])
        has_style_apart = any(change.get("is_apart") for change in token["paragraph_changes"].values())
        for suggestion, change in token["paragraph_changes"].items():
            old, new = token["paragraph_style"], change["paragraph_style"]
            if has_style_apart and not change.get("is_apart"):
                new = new | {"namedStyleType": old["namedStyleType"]}
            if new != old or change.get("is_apart"):
                state = {f"{name}Suggested": True for name in sorted({*old, *new}) if old.get(name) != new.get(name)}
                pending = {"paragraphStyle": copy.deepcopy(new), "paragraphStyleSuggestionState": state}
                paragraph.setdefault("suggestedParagraphStyleChanges", {})[suggestion] = pending
            if change["bullet"] != token["bullet"]:
                pending = {"bullet": dict(change["bullet"] or {}), "bulletSuggestionState": {"listIdSuggested": True}}
                paragraph.setdefault("suggestedBulletChanges", {})[suggestion] = pending
        return {"startIndex": start, "endIndex": position, "paragraph": paragraph}, position

    def _pending(self, position: int) -> dict[str, Any]:
        """The suggestions that would add or delete a horizontal line or a chip, or a table, row or cell as a whole."""
        token = self.tokens[position]
        names = {"inserted_by": "suggestedInsertionIds", "deleted_by": "suggestedDeletionIds"}
        return {name: list(token[key]) for key, name in names.items() if token.get(key)}

    def _table_from(self, start: int) -> tuple[dict[str, Any], int]:
        position, rows = start + 1, []
        while self.tokens[position]["kind"] == "row":
            row_start, cells = position, []
            position += 1
            while self.tokens[position]["kind"] == "cell":
                cell_start = position
                content, position = self._content_from(position + 1)
                look = copy.deepcopy(self.tokens[cell_start].get("spans", {}) | self.tokens[cell_start].get("style", {}))
                cells.append({"startIndex": cell_start, "endIndex": position, "content": content, "tableCellStyle": look} | self._pending(cell_start))
            look = copy.deepcopy(self.tokens[row_start].get("style", {}))
            rows.append({"startIndex": row_start, "endIndex": position, "tableCells": cells, "tableRowStyle": look} | self._pending(row_start))
        columns = copy.deepcopy(self.tokens[start]["columns"])
        # Google can keep widths for columns that were removed, so the cells say how many columns there are.
        body = {"rows": len(rows), "columns": len(rows[0]["tableCells"]), "tableRows": rows, "tableStyle": {"tableColumnProperties": columns}}
        body |= self._pending(start)
        return {"startIndex": start, "endIndex": position + 1, "table": body}, position + 1


@dataclass
class FakeDoc:
    tabs: list[FakeTab]
    title: str = "Test doc"
    doc_id: str = DOC_ID
    revision: int = 1
    comments: list[dict[str, Any]] = field(default_factory=list)
    suggestions: list[dict[str, Any]] = field(default_factory=list)
    new_ids: int = 0
    list_presets: dict[str, str] = field(default_factory=lambda: PRESET_OF_LIST | KIND_OF_OTHER_LIST)  # by the list's ID
    suggested_lists: dict[str, str] = field(default_factory=dict)  # the ID of the suggestion that made a list, by the list's ID
    drive: dict[str, Any] = field(default_factory=dict)
    editors: list[str] = field(default_factory=lambda: ["agent@example.com"])
    hides_revision: bool = False  # as Google does in a read for an account that may not edit the doc. Here it goes for the answer to a write too
    revisions: list[dict[str, Any]] | None = None  # Drive's history, when a test needs more of it than editors gives
    # The same with what the doc held: each version's ID, its time, and the body of word/document.xml in its .docx.
    old_versions: list[tuple[str, str, str]] | None = None

    @property
    def tokens(self) -> list[Token]:
        return self.tabs[0].tokens

    def text(self, tab: int = 0, *, accepted: bool | None = None) -> str:
        """The words of a tab: all of them, or with pending suggestions accepted (True) or rejected (False)."""
        dropped = {None: None, True: "deleted_by", False: "inserted_by"}[accepted]
        return _join([t["unit"] for t in self.tabs[tab].tokens if t["kind"] == "char" and not (dropped and t[dropped])])

    def text_with_chips(self, *, accepted: bool = True) -> str:
        """The words of the first tab with each real chip as ⟨WORDS⟩ at its place, with pending suggestions accepted or rejected."""
        kept = [token for token in self.tokens if not token.get("deleted_by" if accepted else "inserted_by")]
        return _join([unit for token in kept for unit in (_units(f"⟨{token['shows']}⟩") if token["kind"] == "chip" else [token.get("unit", "")]) if unit])

    def view(self, *, accepted: bool = True) -> str:
        """The first tab as a reader sees it, with suggestions accepted or rejected: links as [words](address), new comments as {words: comment}."""
        dropped = "deleted_by" if accepted else "inserted_by"
        typed = _join([t["unit"] for t in self.tokens if t["kind"] == "char" and not t[dropped]])
        assert not re.search(r"\]\(https?://", typed), f"a link is only typed, not real: {typed}"
        starts = {thread["quoted_from"]: thread for thread in self.comments if "quoted_from" in thread}
        units: list[str] = []
        last_url = None
        for position, token in enumerate(self.tokens):
            if token["kind"] != "char" or token[dropped]:
                continue
            style = next(iter(token["style_changes"].values()), token["text_style"]) if accepted else token["text_style"]
            url = style.get("link", {}).get("url")
            if url != last_url:
                units += _units(f"]({last_url})") if last_url else []
                units += ["["] if url else []
                last_url = url
            if position in starts:
                units += _units("{" + starts[position]["quoted"] + ": " + starts[position]["headPost"]["content"] + "}")
            units.append(token["unit"])
        return _join(units)

    def fonts(self, *, accepted: bool = True) -> list[set[str | None]]:
        """The fonts of the words of each paragraph of the first tab, with suggestions accepted or rejected."""
        shown = copy.deepcopy(self)
        shown._settle_all(*(("deleted_by", "inserted_by") if accepted else ("inserted_by", "deleted_by")), accept=accepted)
        found: list[set[str | None]] = [set()]
        for token in shown.tokens:
            if token.get("unit") == "\n":
                found.append(set())
            elif token["kind"] == "char":
                found[-1].add(token["text_style"].get("weightedFontFamily", {}).get("fontFamily"))
        return found[:-1]

    def lines(self, *, accepted: bool = True) -> list[tuple[str, str]]:
        """Each paragraph of the first tab, in table cells too, with suggestions accepted or rejected: what it is (text, h1 to h6, or a list item, such as nested bullet) and its words."""
        shown = copy.deepcopy(self)
        shown._settle_all(*(("deleted_by", "inserted_by") if accepted else ("inserted_by", "deleted_by")), accept=accepted)
        found, units = [], []
        for token in shown.tokens:
            if token["kind"] != "char":
                continue
            if token["unit"] != "\n":
                units.append(token["unit"])
                continue
            style = token["paragraph_style"]["namedStyleType"]
            kinds = [style.replace("HEADING_", "h")] if style != "NORMAL_TEXT" else []
            if token["bullet"]:
                preset = self.list_presets[token["bullet"]["listId"]]
                kinds.append("nested " * token["bullet"].get("nestingLevel", 0) + KIND_OF_PRESET.get(preset, preset))
            found.append((" ".join(kinds) or "text", _join(units)))
            units = []
        return found

    def matches(self, expected: list[tuple[str, str]]) -> bool:
        """Whether lines() gives these, with the right indents. "any" stands for the look of a line that an edit wrote, where none is promised:
        only its words count then, with or without a typed mark in front of them."""
        shown = self.lines()
        written = {words for (kind, _), (_, words) in zip(expected, shown, strict=False) if kind == "any"}
        fits = [
            re.fullmatch(rf"(- |#+ |\d+\. )?{re.escape(words)}", now) if kind == "any" else (kind, words) == (kind_now, now)
            for (kind, words), (kind_now, now) in zip(expected, shown, strict=False)
        ]
        return len(expected) == len(shown) and all(fits) and all(words in written for words, _ in self.wrong_indents())

    def _indents(self, *, accepted: bool) -> list[tuple[str, dict[str, Any], dict[str, Any] | None]]:
        """The words of each paragraph of the first tab, its indents and its bullet, with suggestions accepted or rejected."""
        shown = copy.deepcopy(self)
        shown._settle_all(*(("deleted_by", "inserted_by") if accepted else ("inserted_by", "deleted_by")), accept=accepted)
        ends = [t for t in shown.tokens if t.get("unit") == "\n"]
        indents = [{name: value for name, value in end["paragraph_style"].items() if name.startswith("indent") and value} for end in ends]
        return [(words, indent, end["bullet"]) for (_, words), indent, end in zip(shown.lines(), indents, ends, strict=True)]

    def indented_lines(self) -> list[str]:
        """The words of the first tab's paragraphs that have an indent, of the first line or of all, with suggestions accepted."""
        return [words for words, indent, _ in self._indents(accepted=True) if indent]

    def lists(self, *, accepted: bool = True) -> dict[str, str]:
        """The ID of the list of each item in the first tab, by the item's words, with suggestions accepted or rejected."""
        return {words: bullet["listId"] for words, _, bullet in self._indents(accepted=accepted) if bullet}

    def wrong_indents(self, *, accepted: bool = True) -> list[tuple[str, dict[str, Any]]]:
        """The words and indents of the first tab's paragraphs whose indents aren't those of their list level, or none outside a list."""
        return [(words, indent) for words, indent, bullet in self._indents(accepted=accepted) if indent != _list_indent(bullet)]

    def snapshot(self) -> str:
        """Everything a reader could notice about the doc, for "nothing was written"."""
        return json.dumps([self.title, self.drive, self.comments, self.suggestions, [[t.title, t.tokens, t.document_style] for t in self.tabs]])

    def someone_inserts(self, before: str, new: str, *, bullet: bool | str = False) -> None:
        """Another person types ``new`` directly in front of the first ``before`` in the first tab, as list items if ``bullet`` says which."""
        units, wanted = [t.get("unit", "") for t in self.tokens], _units(before)
        position = next(i for i in range(len(units)) if units[i : i + len(wanted)] == wanted)
        self.tokens[position:position] = text(new, bullet=bullet)
        self.revision += 1

    def someone_deletes(self, words: str) -> None:
        """Another person deletes the first ``words`` in the first tab."""
        units, wanted = [t.get("unit", "") for t in self.tokens], _units(words)
        position = next(i for i in range(len(units)) if units[i : i + len(wanted)] == wanted)
        del self.tokens[position : position + len(wanted)]
        self.revision += 1

    def someone_replies(self, thread_id: str, words: str) -> None:
        """Another person replies in a comment thread."""
        author = {"displayName": "Someone", "me": False}
        reply = {"author": author, "content": words, "createTime": "2026-01-03T00:00:00Z", "postId": self.new_id("post")}
        self._thread("comment", thread_id)["replies"].append(reply)
        self.revision += 1

    def someone_settles(self, suggestion_id: str, status: str, *accepted_at: str) -> None:
        """Another person accepts or rejects a suggestion, whose thread stays, as in real Google, with a reply for each time in ``accepted_at``."""
        thread = self._thread("suggestion", suggestion_id)
        self._settle(suggestion_id, accept=status == "ACCEPTED")
        author = {"displayName": "Someone", "me": False}
        replies = [{"author": author, "content": "", "createTime": time, "postId": self.new_id("post"), "suggestionAction": "ACCEPT"} for time in accepted_at]
        self.suggestions.append(thread | {"status": status, "replies": [*thread["replies"], *replies]})
        self.revision += 1

    def new_id(self, kind: str) -> str:
        self.new_ids += 1
        return f"{kind}.new{self.new_ids}"

    def add_thread(self, kind: str, thread_id: str, author: str, words: str = "Please look.", status: str = "OPEN") -> None:
        """Add a comment or suggestion thread; ``kind`` is comment or suggestion."""
        post = {"author": {"displayName": author, "me": author == AGENT}, "content": words, "createTime": "2026-01-01T00:00:00Z", "postId": f"{thread_id}.0"}
        threads = self.comments if kind == "comment" else self.suggestions
        threads.append({f"{kind}Id": thread_id, "status": status, "headPost": post, "replies": []})

    def add_posts(self, *posts: tuple[str, str], status: str = "OPEN", kind: str = "comment") -> dict[str, Any]:
        """Add a comment or suggestion thread: its first post and its replies, each by someone at some time."""
        threads = self.comments if kind == "comment" else self.suggestions
        thread_id = f"{kind}.{len(threads)}"
        self.add_thread(kind, thread_id, posts[0][0], status=status)
        thread = threads[-1]
        thread["headPost"]["createTime"] = posts[0][1]
        for number, (name, time) in enumerate(posts[1:], 1):
            author = {"displayName": name, "me": name == AGENT}
            thread["replies"].append({"author": author, "content": "Done.", "createTime": time, "postId": f"{thread_id}.{number}"})
            thread["headPost"]["updateTime"] = time  # Google does this for every reply, whoever wrote it
        return thread

    def add_edit(self, name: str | None, time: str) -> dict[str, Any]:
        """Add a version to ``revisions``. Without a name, Drive doesn't say whose it is."""
        assert self.revisions is not None
        revision: dict[str, Any] = {"id": str(len(self.revisions)), "modifiedTime": time}
        if name:
            revision["lastModifyingUser"] = {"displayName": name, "me": name == AGENT, "emailAddress": f"{name}@example.com"}
        self.revisions.append(revision)
        return revision

    def find(self, words: str) -> tuple[int, int]:
        """Where the first ``words`` in the first tab start and end."""
        units, wanted = [t.get("unit", "") for t in self.tokens], _units(words)
        start = next(i for i in range(len(units)) if units[i : i + len(wanted)] == wanted)
        return start, start + len(wanted)

    def comment_on(self, words: str, thread_id: str, author: str, status: str = "OPEN", *, up_to: str | None = None) -> None:
        """Add a comment thread on the first ``words`` in the first tab, or on all from there to the end of the first ``up_to``."""
        start, end = self.find(words)
        self.add_thread("comment", thread_id, author, status=status)
        self._anchor_last_comment(self.tabs[0], start, self.find(up_to)[1] if up_to else end)

    def _anchor_last_comment(self, tab: FakeTab, start: int, end: int) -> None:
        thread = self.comments[-1]
        thread["anchorId"] = f"kix.{thread['commentId']}"
        thread["plainTextQuote"] = _join([t["unit"] for t in tab.tokens[start:end] if t["kind"] == "char"])
        for token in tab.tokens[start:end]:
            token["anchors"] = [*token.get("anchors", []), thread["anchorId"]]

    def _comment_anchors(self, tab: FakeTab) -> dict[str, Any]:
        """Where the comments are now: they move with their words."""
        places: dict[str, list[int]] = {}
        for position, token in enumerate(tab.tokens):
            for anchor in token.get("anchors", []):
                places.setdefault(anchor, []).append(position)
        ranges = {anchor: {"startIndex": found[0], "endIndex": found[-1] + 1} for anchor, found in places.items()} | tab.other_anchors
        return {anchor: {"anchorId": anchor, "ranges": [{**place, "tabId": tab.tab_id}]} for anchor, place in ranges.items()}

    # What Google does with a write.

    def batch_update(self, body: dict[str, Any]) -> dict[str, Any]:
        control = body.get("writeControl") or {}
        required = control.get("requiredRevisionId")
        if required and required != self.revision_id:
            raise BadRequest(f"The required revision ID '{required}' does not match the latest revision.")
        before = copy.deepcopy((self.tabs, self.comments, self.suggestions))
        self.just_deleted: tuple[FakeTab, int, Token] | None = None  # where the last text change of this batch deleted text, and its first character
        self.items_ended = {}  # the line breaks of paragraphs whose bullet this batch has taken off, by id()
        self.joined: tuple[FakeTab, str, str | None] | None = None  # see _join_the_end
        suggestion = self.new_id("suggest") if control.get("writeMode") == "SUGGEST" else None
        try:
            for request in body["requests"]:
                ((name, arguments),) = request.items()
                action = getattr(self, f"_do_{name}", None)
                assert action, f"the fake Google can't do {name}"
                action(arguments, suggestion)
        except (BadRequest, NotFound, Forbidden):
            self.tabs, self.comments, self.suggestions = before
            raise
        if suggestion:
            self._reset_deleted_words(suggestion)
            self._split_suggestion(suggestion)
            self._split_suggestion(suggestion + REST_OF_LINK)
            self._split_suggestion(suggestion + STYLE_APART)
            self._make_one_suggestion_at_the_end(old_threads=len(before[2]))
        self.revision += 1
        return {
            "documentId": self.doc_id,
            "replies": [{} for _ in body["requests"]],
            "writeControl": {} if self.hides_revision else {"requiredRevisionId": self.revision_id},
            "commentUpdateState": "ALL_SAVED" if any("omment" in name for r in body["requests"] for name in r) else "NO_UPDATES_REQUESTED",
        }

    def _join_the_end(self, tab: FakeTab, index: int, suggestion: str | None) -> None:
        """As the real Google does it: text that an account suggests at the end of a tab, directly after text there that it has suggested before,
        makes one suggestion with that text. Kept until the end of the batch: the tab, and the older IDs of the text and of the last paragraph's look."""
        text_ids = tab.tokens[index - 1].get("inserted_by", [])
        if not suggestion or self.joined or index != len(tab.tokens) - 1 or len(text_ids) != 1 or text_ids == [suggestion]:
            return
        mine = {thread["suggestionId"] for thread in self.suggestions if thread["headPost"]["author"]["me"]}
        if text_ids[0] in mine:
            look_ids = [name for name in tab.tokens[-1]["paragraph_changes"] if name in mine]
            self.joined = (tab, text_ids[0], look_ids[-1] if look_ids else None)

    def _make_one_suggestion_at_the_end(self, old_threads: int) -> None:
        if not self.joined:
            return
        tab, text_id, look_id = self.joined
        new = {thread["suggestionId"] for thread in self.suggestions[old_threads:]}
        gone, position = set(), len(tab.tokens) - 2
        while position > 0 and new & set(tab.tokens[position].get("inserted_by", [])):
            gone |= set(tab.tokens[position]["inserted_by"])
            tab.tokens[position]["inserted_by"] = [text_id]
            position -= 1
        changes = tab.tokens[-1]["paragraph_changes"]
        for name in [name for name in changes if look_id and name in new and not changes[name].get("is_apart")]:
            gone.add(name)
            changes[look_id] = {**changes.pop(name), "was": changes[look_id].get("was")}
        self.suggestions = [thread for thread in self.suggestions if thread["suggestionId"] not in gone]

    def _reset_deleted_words(self, suggestion: str) -> None:
        """Where a write suggests normal text for a heading and deletes words of it, Google adds a suggestion of its own that resets the text style of those words."""
        for tab in self.tabs:
            start = 0
            for position, token in enumerate(tab.tokens):
                if token.get("unit") != "\n":
                    continue
                words = [t for t in tab.tokens[start:position] if t["kind"] == "char" and suggestion in t["deleted_by"]]
                new = token["paragraph_changes"].get(suggestion, token)
                was_heading = token["paragraph_style"].get("namedStyleType", "").startswith("HEADING")
                if words and was_heading and new["paragraph_style"].get("namedStyleType") == "NORMAL_TEXT":
                    reset = self.new_id("suggest")
                    self.add_thread("suggestion", reset, AGENT, "")
                    for word in words:
                        word["style_changes"] = {**word["style_changes"], reset: {}}
                start = position + 1

    def _split_suggestion(self, suggestion: str) -> None:
        """Give each separate place that a write's suggestion changed an ID and a thread of its own. Places right beside each other share one,
        except when a new line break stands right in front of old words that are deleted, and when old words that only change their style stand beside
        words that are added or deleted.

        A pending change of a paragraph's style or bullet has its own, apart from the text's.
        """
        for keys in (("inserted_by", "deleted_by", "style_changes"), ("paragraph_changes",)):
            for tab in self.tabs:
                new, is_new_line, was_only_style = None, False, False
                for token in tab.tokens:
                    held_in = [key for key in keys if suggestion in token.get(key, [])]
                    is_only_style = held_in == ["style_changes"]
                    if held_in and (not new or (is_new_line and "deleted_by" in held_in) or is_only_style != was_only_style):
                        new = self.new_id("suggest")
                        self.add_thread("suggestion", new, AGENT, "")
                    elif not held_in:
                        new = None
                    was_only_style = is_only_style
                    is_new_line = token.get("unit") == "\n" and "inserted_by" in held_in and "deleted_by" not in held_in
                    for key in held_in:
                        if isinstance(token[key], dict):
                            token[key] = {new if name == suggestion else name: value for name, value in token[key].items()}
                        else:
                            token[key] = [new if name == suggestion else name for name in token[key]]

    @property
    def revision_id(self) -> str:
        return f"rev-{self.revision}"

    def _tab(self, place: dict[str, Any]) -> FakeTab:
        found = [t for t in self.tabs if t.tab_id == place.get("tabId", self.tabs[0].tab_id)]
        if not found:
            raise BadRequest("No tab with that ID.")
        return found[0]

    def _range(self, place: dict[str, Any]) -> tuple[FakeTab, int, int]:
        tab, start, end = self._tab(place), place["startIndex"], place["endIndex"]
        if not 1 <= start < end <= len(tab.tokens):
            raise BadRequest("The range is not in the document.")
        return tab, start, end

    def _paragraph_ends(self, place: dict[str, Any]) -> list[Token]:
        """The line break tokens of the paragraphs that a range touches."""
        tab, start, end = self._range(place)
        last = next(i for i in range(end - 1, len(tab.tokens)) if tab.tokens[i].get("unit") == "\n")
        return [t for t in tab.tokens[start : last + 1] if t.get("unit") == "\n"]

    def _do_insertText(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        if "endOfSegmentLocation" in arguments:
            tab = self._tab(arguments["endOfSegmentLocation"])
            index = len(tab.tokens) - 1
        else:
            tab, index = self._tab(arguments["location"]), arguments["location"]["index"]
        if not 1 <= index < len(tab.tokens) or tab.tokens[index]["kind"] not in ("char", "line", "chip", "picture"):
            raise BadRequest("The insertion index must be inside the bounds of an existing paragraph.")
        self._join_the_end(tab, index, suggestion)
        left, right = tab.tokens[index - 1], tab.tokens[index]
        neighbor = left if left["kind"] == "char" and left["unit"] != "\n" else right
        style = dict(neighbor.get("style_changes", {}).get(suggestion) or neighbor.get("text_style") or {}) | {
            "link": neighbor.get("text_style", {}).get("link")
        }
        link = _link if suggestion else _link_as_suggested
        if self.just_deleted and self.just_deleted[0] is tab and self.just_deleted[1] == index:
            # As the real Google does it: this text has the look of the text that was deleted here, but not its link.
            style = {**self.just_deleted[2]["text_style"], "link": style.get("link")}
        self.just_deleted = None
        if link(left) != link(right) or not style.get("link"):  # only text put inside a link gets the link
            style.pop("link", None)
        paragraph_end = next(t for t in tab.tokens[index:] if t.get("unit") == "\n")
        # As the real Google does it: what is suggested in the middle of text that the same write suggests to delete is itself deleted too.
        is_lost = suggestion and suggestion in left.get("deleted_by", []) and suggestion in right.get("deleted_by", [])
        new = [_char(u, text_style=style, inserted_by=suggestion, deleted_by=suggestion if is_lost else None) for u in _units(arguments["text"])]
        for token in new:
            if token["unit"] == "\n":
                token["text_style"].pop("link", None)
            elif suggestion and _link(left) and "link" not in style:  # until it is accepted, it is a part of the link that it follows
                token["style_changes"] = {suggestion: token["text_style"]}
                token["text_style"] = token["text_style"] | {"link": _link(left)}
            paragraph = paragraph_end["paragraph_changes"].get(suggestion, paragraph_end)
            token["bullet"], token["paragraph_style"] = paragraph["bullet"], dict(paragraph["paragraph_style"])
            if token["unit"] == "\n" and id(paragraph_end) in self.items_ended:
                self.items_ended[id(token)] = token
        if look := self._older_look(paragraph_end, suggestion):
            for token in new:
                if token["unit"] == "\n":
                    token["bullet"], token["paragraph_style"] = look["bullet"], dict(look["paragraph_style"])
        tab.tokens[index:index] = new

    def _older_look(self, paragraph_end: Token, suggestion: str | None) -> dict[str, Any] | None:
        """The pending look that an older suggestion gives a tab's last paragraph. As the real Google does it, a new suggestion there starts from that look:
        a line break that it puts in gets it at once, and what it asks for the paragraph is a change of it."""
        if not suggestion or all(paragraph_end is not tab.tokens[-1] for tab in self.tabs):
            return None
        older = [change for name, change in paragraph_end["paragraph_changes"].items() if not name.startswith(suggestion) and not change.get("is_apart")]
        return older[-1] if older else None

    def _do_deleteContentRange(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        tab, start, end = self._range(arguments["range"])
        kinds = [t["kind"] for t in tab.tokens[start:end]]
        whole_tables = kinds.count("table") == kinds.count("table_end") and tab.tokens[start]["kind"] in ("char", "line", "chip", "table")
        if end == len(tab.tokens) or not whole_tables:
            raise BadRequest("The range cannot be deleted.")
        if not suggestion:
            self._join_paragraphs(tab, start, end)
            first = tab.tokens[start]
            self.just_deleted = (tab, start, first) if first["kind"] == "char" and first["unit"] != "\n" else None
            del tab.tokens[start:end]
            return
        kept = [t for t in tab.tokens[start:end] if suggestion not in t.get("inserted_by", [])]
        for token in kept:
            if token["kind"] in ("char", "chip"):
                token["deleted_by"] = [*token.get("deleted_by", []), suggestion]
        tab.tokens[start:end] = kept

    def _join_paragraphs(self, tab: FakeTab, start: int, end: int) -> None:
        """Before a range is deleted: from inside a paragraph over its line break, the joined paragraph keeps the first one's style and bullet, else the last one's."""
        first = next((t for t in tab.tokens[start:end] if t.get("unit") == "\n"), None)
        starts_inside = start > 0 and tab.tokens[start - 1]["kind"] in ("char", "line", "picture", "chip") and tab.tokens[start - 1].get("unit") != "\n"
        if first and starts_inside and tab.tokens[end]["kind"] != "table":
            joined = next(t for t in tab.tokens[end:] if t.get("unit") == "\n")
            kept = _whole_change(first) if first["paragraph_changes"] else first
            joined |= {"bullet": kept["bullet"], "paragraph_style": dict(kept["paragraph_style"])}

    def _remove(self, tab: FakeTab, is_removed: Callable[[Token], bool], *, accept: bool) -> None:
        """Remove the text that a suggestion deletes, when it is accepted, or that it adds, when it is rejected. The first joins paragraphs as a direct edit does."""
        if accept:
            start = 0
            for removed, run in itertools.groupby([is_removed(token) for token in tab.tokens]):
                end = start + len(list(run))
                if removed and end < len(tab.tokens):
                    self._join_paragraphs(tab, start, end)
                start = end
        tab.tokens[:] = _without(tab.tokens, is_removed)

    def _links_cut_by(self, tokens: list[Token], start: int, end: int, suggestion: str | None) -> set[int]:
        """The positions of all the words of each link that lies partly in the range and partly outside it."""

        def link(position: int) -> dict[str, Any] | None:
            return _link_as_suggested(tokens[position], suggestion) if position < len(tokens) else None

        found: set[int] = set()
        for inside, outside in ((start, start - 1), (end - 1, end)):
            if link(inside) and link(inside) == link(outside):
                first = last = inside
                while link(first - 1) == link(inside):
                    first -= 1
                while link(last + 1) == link(inside):
                    last += 1
                found |= set(range(first, last + 1))
        return found

    def _do_updateTextStyle(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        tab, start, end = self._range(arguments["range"])
        new = arguments.get("textStyle", {})
        fields = _fields(arguments)
        sets_link = bool(new.get("link")) and bool(fields & {"link", "*"})
        whole_links = self._links_cut_by(tab.tokens, start, end, suggestion) if sets_link else set()
        styled = [(token, fields - {"link"} if i in whole_links else fields, new, suggestion) for i, token in enumerate(tab.tokens[start:end], start)]
        # A link that is set on a part of an old link goes on all of it, in a suggestion as one of its own.
        styled += [(tab.tokens[i], {"link"}, {"link": new["link"]}, suggestion and suggestion + REST_OF_LINK) for i in sorted(whole_links)]
        if end < len(tab.tokens) and tab.tokens[end].get("unit") == "\n":
            # A font or color that reaches a paragraph's last character also goes on its line break. A link doesn't.
            spreading = fields & {"weightedFontFamily", "foregroundColor"}
            styled += [(tab.tokens[end], spreading, {name: new[name] for name in spreading if name in new}, suggestion)] if spreading else []
        link_before = _link(tab.tokens[start - 1])
        for token, changed, values, change_id in styled:
            if token["kind"] != "char":
                continue
            if token["unit"] == "\n":  # a line break can't have a link
                changed, values = changed - {"link"}, {name: value for name, value in values.items() if name != "link"}
            if not changed:
                continue

            def restyled(old: dict[str, Any], changed: set[str] = changed, values: dict[str, Any] = values) -> dict[str, Any]:
                kept = {k: v for k, v in old.items() if k not in changed and "*" not in changed}
                return kept | {k: v for k, v in values.items() if k in changed or "*" in changed}

            others = {name: style for name, style in token["style_changes"].items() if name != change_id}
            pending = token["style_changes"].get(change_id)
            if change_id and change_id not in token["inserted_by"]:
                token["style_changes"] = {**others, change_id: restyled(pending or token["text_style"])}
                continue
            token["text_style"] = restyled(token["text_style"])
            if changed & {"link", "*"}:
                token["style_changes"] = others
                # Suggested text directly after a link is a part of that link until it is accepted.
                if change_id and link_before and _link(token) != link_before and token["unit"] != "\n":
                    token["style_changes"] = {**others, change_id: token["text_style"]}
                    token["text_style"] = token["text_style"] | {"link": link_before}
            elif pending is not None:
                token["style_changes"] = {**others, change_id: restyled(pending)}

    def _change_paragraph(self, token: Token, suggestion: str | None, change: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """Change a paragraph's style or bullet. A suggestion changes its own new paragraphs at once, and is pending on the others."""
        is_pending = suggestion and suggestion not in token["inserted_by"]
        now = token["paragraph_changes"].get(suggestion) or self._older_look(token, suggestion) or token if is_pending else token
        old = {"paragraph_style": now["paragraph_style"], "bullet": now["bullet"]}
        new = old | change(old)
        if not is_pending:
            token.update(new)
        elif new != old:
            marks = {name: value for name, value in now.items() if name == "is_lost_after_break"}
            was = token["paragraph_changes"].get(suggestion, {}).get("was") or old
            token["paragraph_changes"] = {**token["paragraph_changes"], suggestion: marks | new | {"was": was}}

    def _suggest_named_style(self, tab: FakeTab, token: Token, suggestion: str, change: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """As the real Google does it. A named style is a suggestion of its own, with the indents of the same request, when the same write has changed the
        paragraph's bullet before, or when the paragraph has that style already. A style for a heading's old line break, set after a line break was put
        into the heading, is lost when that one is accepted first."""
        bullet = token["paragraph_changes"].get(suggestion, token)["bullet"]
        self._change_paragraph(token, suggestion, change)
        new = token["paragraph_changes"].get(suggestion, token)["paragraph_style"]
        old_name = token["paragraph_style"]["namedStyleType"]
        if bullet != token["bullet"] or (token["bullet"] and new["namedStyleType"] == old_name):
            apart = {"paragraph_style": dict(new), "bullet": token["bullet"], "is_apart": True}
            token["paragraph_changes"] = {**token["paragraph_changes"], suggestion + STYLE_APART: apart}
        elif new["namedStyleType"] != old_name and old_name.startswith("HEADING") and self._break_inside_above(tab, token, suggestion):
            token["paragraph_changes"][suggestion]["is_lost_after_break"] = True

    def _break_inside_above(self, tab: FakeTab, paragraph_end: Token, suggestion: str) -> bool:
        """Whether this suggestion put a line break into the old paragraph that ends here, behind some of its old words."""
        above = tab.tokens[: next(i for i, token in enumerate(tab.tokens) if token is paragraph_end)]
        while above and not (above[-1].get("unit") == "\n" and suggestion in above[-1]["inserted_by"]):
            if above.pop().get("unit") == "\n":
                return False
        old_words = itertools.takewhile(lambda token: token.get("unit") != "\n" or suggestion in token["inserted_by"], reversed(above))
        return any(suggestion not in token.get("inserted_by", []) for token in old_words if token["kind"] in ("char", "chip", "picture"))

    def _do_updateParagraphStyle(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        """As the real Google does it. A direct edit that makes a paragraph normal text also clears its indents, unless the paragraph is a list item."""
        new = arguments.get("paragraphStyle", {})
        fields = _fields(arguments)  # one that has no new value is cleared

        is_made_normal = not suggestion and new.get("namedStyleType") == "NORMAL_TEXT" and bool(fields & {"namedStyleType", "*"})

        def change(old: dict[str, Any]) -> dict[str, Any]:
            cleared = fields | ({"indentStart", "indentFirstLine"} if is_made_normal and not old["bullet"] else set())
            kept = {name: value for name, value in old["paragraph_style"].items() if name not in cleared and "*" not in fields}
            return {"paragraph_style": {"namedStyleType": "NORMAL_TEXT"} | kept | {n: v for n, v in new.items() if n in fields or "*" in fields}}

        for token in self._paragraph_ends(arguments["range"]):
            if fields & {"namedStyleType", "*"}:
                self._clear_shared_formats(self._tab(arguments["range"]), token, suggestion)
            if suggestion and suggestion not in token["inserted_by"] and fields & {"namedStyleType", "*"}:
                self._suggest_named_style(self._tab(arguments["range"]), token, suggestion, change)
            else:
                self._change_paragraph(token, suggestion, change)

    def _clear_shared_formats(self, tab: FakeTab, paragraph_end: Token, suggestion: str | None) -> None:
        """As the real Google does it: a paragraph that gets a named style, also the one that it has, loses each format that all its words have, but not a link."""
        end = next(i for i, token in enumerate(tab.tokens) if token is paragraph_end)
        start = end
        while tab.tokens[start - 1]["kind"] in ("char", "line", "picture", "chip") and tab.tokens[start - 1].get("unit") != "\n":
            start -= 1
        looks = [token["style_changes"].get(suggestion, token["text_style"]) for token in tab.tokens[start:end] or [paragraph_end] if token["kind"] == "char"]
        shared = [name for name in (looks[0] if looks else {}) if name != "link" and all(look.get(name) == looks[0][name] for look in looks)]
        if shared:
            place = {"startIndex": start, "endIndex": max(end, start + 1), "tabId": tab.tab_id}
            self._do_updateTextStyle({"range": place, "textStyle": {}, "fields": ",".join(shared)}, suggestion)

    def _item_above(self, tab: FakeTab, paragraph_end: Token, suggestion: str | None) -> dict[str, Any] | None:
        """The bullet of the paragraph right above this one, or None."""
        position = next(i for i, token in enumerate(tab.tokens) if token is paragraph_end) - 1
        while tab.tokens[position]["kind"] in ("char", "line", "picture", "chip") and tab.tokens[position].get("unit") != "\n":
            position -= 1
        above = tab.tokens[position]
        return above["paragraph_changes"].get(suggestion, above)["bullet"] if above.get("unit") == "\n" else None

    def _do_createParagraphBullets(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        """As the real Google does it. An item of a list with the same preset stays as it is. One with another preset keeps its level and indent.

        A paragraph without a bullet joins the list right above it, at the level of the item there, if that has the same preset, and else starts a new list.
        When this batch has taken its bullet off, it keeps the indent that it has. A suggestion for an old item with the same preset changes nothing there, but
        leaves an unused list with a suggestion of its own."""
        tab, preset = self._tab(arguments["range"]), arguments["bulletPreset"]
        old_ends = [t for t in self._paragraph_ends(arguments["range"]) if suggestion and suggestion not in t["inserted_by"]]
        bullets = [end["paragraph_changes"].get(suggestion, end)["bullet"] for end in old_ends]
        if any(bullet and self.list_presets[bullet["listId"]] == preset for bullet in bullets):
            list_id = f"kix.new{len(self.list_presets)}"
            self.list_presets[list_id], self.suggested_lists[list_id] = preset, self.new_id("suggest")
            self.add_thread("suggestion", self.suggested_lists[list_id], AGENT, "")
        for token in self._paragraph_ends(arguments["range"]):
            above = self._item_above(tab, token, suggestion)
            was_ended = self.items_ended.pop(id(token), None) is not None
            has_list = bool(above) and self.list_presets[above["listId"]] == preset

            def change(old: dict[str, Any], above=above, was_ended=was_ended, has_list=has_list) -> dict[str, Any]:
                if old["bullet"] and self.list_presets[old["bullet"]["listId"]] == preset:
                    return {}
                if not has_list:
                    self.list_presets[f"kix.new{len(self.list_presets)}"] = preset
                in_list = {"listId": above["listId"] if has_list else list(self.list_presets)[-1]}
                if old["bullet"]:
                    return {"bullet": old["bullet"] | in_list}
                bullet = above if has_list else in_list
                keeps_indent = was_ended and "indentStart" in old["paragraph_style"]
                return {"bullet": bullet, "paragraph_style": old["paragraph_style"] | ({} if keeps_indent else _list_indent(bullet))}

            self._change_paragraph(token, suggestion, change)

    def _do_deleteParagraphBullets(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        for token in self._paragraph_ends(arguments["range"]):
            if token["paragraph_changes"].get(suggestion, token)["bullet"]:
                self.items_ended[id(token)] = token
            self._change_paragraph(token, suggestion, lambda _old: {"bullet": None})

    def _do_insertTableRow(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        cell = arguments["tableCellLocation"]
        tokens = self._tab(cell["tableStartLocation"]).tokens
        start = cell["tableStartLocation"]["index"]
        end = next(i for i in range(start, len(tokens)) if tokens[i]["kind"] == "table_end")
        rows = [i for i in range(start, end) if tokens[i]["kind"] == "row"]
        if tokens[start]["kind"] != "table" or cell.get("rowIndex", 0) >= len(rows):
            raise BadRequest("No such table cell.")
        row = cell.get("rowIndex", 0) + (1 if arguments.get("insertBelow") else 0)
        position = rows[row] if row < len(rows) else end
        by = {"inserted_by": [suggestion] if suggestion else []}
        beside = rows[cell.get("rowIndex", 0)]
        cells = [i for i in range(beside, _part_end(tokens, beside)) if tokens[i]["kind"] == "cell"]
        if cell.get("columnIndex", 0) >= len(cells):
            raise BadRequest("No such table cell.")
        # The new row takes the header mark and the cells' background of the row that the request names, also when it goes above that row.
        new = [{"kind": "row", "style": copy.deepcopy(tokens[beside].get("style", {})), **by}]
        for old in cells:  # not one for each width, because Google can keep widths for columns that were removed
            held = [t for t in tokens[old : _part_end(tokens, old)] if t["kind"] == "char"]
            # A new cell takes the text style, but no link, of the first character of the cell beside it.
            style = {name: value for name, value in held[0]["text_style"].items() if name != "link"}
            look = copy.deepcopy(tokens[old].get("style", {}))
            new += [{"kind": "cell", "style": look, **copy.deepcopy(by)}, _char("\n", text_style=style, inserted_by=suggestion)]
        tokens[position:position] = new

    def _do_deleteTableRow(self, arguments: dict[str, Any], suggestion: str | None) -> None:
        cell = arguments["tableCellLocation"]
        tokens = self._tab(cell["tableStartLocation"]).tokens
        start = cell["tableStartLocation"]["index"]
        if tokens[start]["kind"] != "table":
            raise BadRequest("No table starts there.")
        rows = [i for i in range(start, _part_end(tokens, start)) if tokens[i]["kind"] == "row"]
        if cell.get("rowIndex", 0) >= len(rows):
            raise BadRequest("No such table cell.")
        row = rows[cell.get("rowIndex", 0)]
        end = _part_end(tokens, row)
        if suggestion:
            for token in tokens[row:end]:
                token["deleted_by"] = [*token.get("deleted_by", []), suggestion]
        elif len(rows) == 1:  # a table goes with its last row
            del tokens[start : _part_end(tokens, start)]
        else:
            del tokens[row:end]

    def _do_updateTableColumnProperties(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        place = arguments["tableStartLocation"]
        token = self._tab(place).tokens[place["index"]]
        if token["kind"] != "table":
            raise BadRequest("No table starts there.")
        _fields(arguments)
        for column in arguments.get("columnIndices") or range(len(token["columns"])):
            token["columns"][column] = copy.deepcopy(arguments["tableColumnProperties"])

    def _do_updateDocumentStyle(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        _fields(arguments)
        self._tab(arguments).document_style.update(copy.deepcopy(arguments["documentStyle"]))

    def _do_insertComment(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        tab, start, end = self._range(arguments["range"])
        self.add_thread("comment", self.new_id("comment"), AGENT, arguments["content"])
        self.comments[-1]["quoted"] = _join([t["unit"] for t in tab.tokens[start:end] if t["kind"] == "char"])
        self.comments[-1]["quoted_from"] = start
        self._anchor_last_comment(tab, start, end)

    def _do_addCommentReply(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        kind = "comment" if "commentId" in arguments else "suggestion"
        thread = self._thread(kind, arguments[f"{kind}Id"])
        post = arguments["post"]
        author = {"displayName": AGENT, "me": True}
        action = post.get("commentAction")
        reply = {"author": author, "content": post.get("content", ""), "createTime": "2026-01-02T00:00:00Z", "postId": self.new_id("post")}
        thread["replies"].append(reply | ({"commentAction": action} if action else {}))
        thread["headPost"]["updateTime"] = reply["createTime"]  # Google does this for every reply, whoever wrote the first post
        if action in ("RESOLVE", "REOPEN"):
            thread["status"] = "RESOLVED" if action == "RESOLVE" else "OPEN"

    def _thread(self, kind: str, thread_id: str) -> dict[str, Any]:
        for thread in self.comments if kind == "comment" else self.suggestions:
            if thread[f"{kind}Id"] == thread_id:
                return thread
        raise NotFound(f"No {kind} with that ID.")

    def _settle(self, suggestion_id: str, *, accept: bool) -> None:
        self.suggestions.remove(self._thread("suggestion", suggestion_id))
        self.suggested_lists = {name: made_by for name, made_by in self.suggested_lists.items() if made_by != suggestion_id}
        removed, cleared = ("deleted_by", "inserted_by") if accept else ("inserted_by", "deleted_by")
        for tab in self.tabs:
            self._remove(tab, lambda token: suggestion_id in token.get(removed, []), accept=accept)
            above = None
            for token in [token for token in tab.tokens if accept and token.get("unit") == "\n"]:
                for change in token["paragraph_changes"].values():
                    if change.get("is_lost_after_break") and above and suggestion_id in above["inserted_by"]:
                        change["paragraph_style"]["namedStyleType"] = token["paragraph_style"]["namedStyleType"]
                above = token
            for token in tab.tokens:
                if cleared in token:
                    token[cleared] = [s for s in token[cleared] if s != suggestion_id]
                if token["kind"] == "char":
                    style = token["style_changes"].pop(suggestion_id, None)
                    if accept and style is not None:
                        token["text_style"] = style
                    paragraph = token["paragraph_changes"].pop(suggestion_id, None)
                    if accept and paragraph is not None:
                        self._accept_paragraph_change(token, paragraph)

    def _accept_paragraph_change(self, token: Token, change: dict[str, Any]) -> None:
        """As the real Google does it when a named style is a suggestion apart from the bullet's. If the bullet's is accepted first, a new bullet in place of
        an old one is lost. If the style's is, the paragraph then has the indent of its old level less one."""
        others = list(token["paragraph_changes"].values())
        if change.get("is_apart"):
            token["paragraph_style"] = change["paragraph_style"]
            for other in others:
                other["is_after_style"] = True
        elif any(other.get("is_apart") for other in others):
            style = change["paragraph_style"] | {"namedStyleType": token["paragraph_style"]["namedStyleType"]}
            token |= {"bullet": None if token["bullet"] else change["bullet"], "paragraph_style": style}
        elif change.get("is_after_style") and token["bullet"]:
            start = {"magnitude": 36 * token["bullet"].get("nestingLevel", 0), "unit": "PT"}
            kept = {name: value for name, value in token["paragraph_style"].items() if not name.startswith("indent")}
            token |= {"bullet": change["bullet"], "paragraph_style": kept | ({"indentStart": start} if start["magnitude"] else {})}
        else:
            token |= _changed_only(token, change)

    def _settle_all(self, removed: str, cleared: str, *, accept: bool) -> None:
        for tab in self.tabs:
            self._remove(tab, lambda token: bool(token.get(removed)), accept=accept)
            for token in tab.tokens:
                if cleared in token:
                    token[cleared] = []
                if token["kind"] == "char":
                    if accept and token["style_changes"]:
                        token["text_style"] = next(iter(token["style_changes"].values()))
                    if accept and token["paragraph_changes"]:
                        change = _whole_change(token)
                        token |= {"bullet": change["bullet"], "paragraph_style": change["paragraph_style"]}
                    token["style_changes"], token["paragraph_changes"] = {}, {}

    def _do_acceptSuggestion(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        self._settle(arguments["suggestionId"], accept=True)

    def _do_rejectSuggestion(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        self._settle(arguments["suggestionId"], accept=False)

    def _do_deleteSuggestion(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        if not self._thread("suggestion", arguments["suggestionId"])["headPost"]["author"]["me"]:
            raise Forbidden("Only the author of a suggestion can delete it.")
        self._settle(arguments["suggestionId"], accept=False)

    def _do_deleteComment(self, arguments: dict[str, Any], _suggestion: str | None) -> None:
        thread = self._thread("comment", arguments["commentId"])
        if not thread["headPost"]["author"]["me"]:
            raise BadRequest("Only the author of a comment can delete it.")
        self.comments.remove(thread)

    # What Google answers to a read.

    def as_json(self, parameters: httpx.QueryParams) -> dict[str, Any]:
        view = parameters.get("suggestionsViewMode", "SUGGESTIONS_INLINE")
        settled = {"PREVIEW_WITHOUT_SUGGESTIONS": ("inserted_by", "deleted_by"), "PREVIEW_SUGGESTIONS_ACCEPTED": ("deleted_by", "inserted_by")}
        if view in settled:
            shown = copy.deepcopy(self)
            shown._settle_all(*settled[view], accept=view == "PREVIEW_SUGGESTIONS_ACCEPTED")
            return shown.as_json(parameters.remove("suggestionsViewMode"))
        assert view in ("DEFAULT_FOR_CURRENT_ACCESS", "SUGGESTIONS_INLINE"), f"the fake Google can't show the view {view}"
        out: dict[str, Any] = {"documentId": self.doc_id, "title": self.title}
        if not self.hides_revision:
            out["revisionId"] = self.revision_id
        tabs = []
        for index, tab in enumerate(self.tabs):
            bullets = {
                "listProperties": {
                    "nestingLevels": [
                        {"glyphSymbol": "●", "glyphFormat": "%0"},
                        {"glyphSymbol": "○", "glyphFormat": "%1"},
                        {"glyphSymbol": "■", "glyphFormat": "%2"},
                    ]
                }
            }
            numbers = {"listProperties": {"nestingLevels": [{"glyphType": "DECIMAL", "glyphFormat": "%0."}, {"glyphType": "ALPHA", "glyphFormat": "%1."}]}}
            body = {
                "body": {"content": tab.content()},
                "documentStyle": copy.deepcopy(tab.document_style),
                "lists": {
                    list_id: (numbers if preset.startswith("NUMBERED") else bullets)
                    | ({"suggestedInsertionId": self.suggested_lists[list_id]} if list_id in self.suggested_lists else {})
                    for list_id, preset in self.list_presets.items()
                },
            }
            body |= tab.segments_as_json()
            body["lists"] |= copy.deepcopy(OTHER_LISTS)
            for properties in body["lists"].values():
                for level in properties["listProperties"]["nestingLevels"]:
                    level.setdefault("startNumber", 1)  # Google gives it for every level
            if any(token["kind"] == "picture" for token in tab.tokens):
                body["inlineObjects"] = {PICTURE_ID: {"objectId": PICTURE_ID, "inlineObjectProperties": {"embeddedObject": {"imageProperties": {}}}}}
            if parameters.get("commentsViewMode"):
                body["commentAnchors"] = self._comment_anchors(tab)
            tabs.append({"tabProperties": {"tabId": tab.tab_id, "title": tab.title, "index": index}, "documentTab": body})
        if parameters.get("includeTabsContent") == "true":
            by_id = {tab["tabProperties"]["tabId"]: tab for tab in tabs}
            for tab in self.tabs:
                if tab.parent:
                    by_id[tab.parent].setdefault("childTabs", []).append(by_id[tab.tab_id])
            out["tabs"] = [by_id[tab.tab_id] for tab in self.tabs if not tab.parent]
        else:
            out |= tabs[0]["documentTab"]
        if parameters.get("commentsViewMode"):
            hidden = ("quoted", "quoted_from")
            out["comments"] = [{k: copy.deepcopy(v) for k, v in thread.items() if k not in hidden} for thread in self.comments]
            out["suggestions"] = copy.deepcopy(self.suggestions)
        return out

    def drive_file(self) -> dict[str, Any]:
        mine = {"emailAddress": "agent@example.com", "displayName": AGENT, "me": True}
        capabilities = {"canTrash": True, "canRename": True, "canEdit": True}
        base = {"id": self.doc_id, "name": self.title, "mimeType": DOC_MIME_TYPE, "ownedByMe": True, "owners": [mine], "parents": ["root"], "trashed": False}
        base["permissionIds"] = [PERSON_WITH_ACCESS]
        file = base | {"capabilities": capabilities, "modifiedTime": "2026-01-01T00:00:00Z", "version": str(self.revision)} | self.drive
        return {key: value for key, value in file.items() if value is not None}  # Drive leaves out what the account may not see

    def drive_revisions(self) -> list[dict[str, Any]]:
        if self.revisions is not None:
            return self.revisions
        if self.old_versions is not None:
            revisions = [{"id": version, "modifiedTime": time} for version, time, _ in self.old_versions]
        else:
            people = [{"emailAddress": e, "displayName": e, "me": e == "agent@example.com"} for e in self.editors]
            revisions = [{"id": str(i), "modifiedTime": "2026-01-01T00:00:00Z", "lastModifyingUser": person} for i, person in enumerate(people)]
        address = f"https://docs.google.com/feeds/download/documents/export/Export?id={self.doc_id}"
        formats = {"text/html": "html", DOCX_MIME_TYPE: "docx", "application/pdf": "pdf"}
        for revision in revisions:
            revision["exportLinks"] = {kind: f"{address}&revision={revision['id']}&exportFormat={ending}" for kind, ending in formats.items()}
        return revisions

    def docx_of(self, version: str) -> bytes | None:
        """The export of an old version, or None if there is no such version."""
        bodies = {str(revision["id"]): "<w:p><w:r><w:t>Old text.</w:t></w:r></w:p>" for revision in self.drive_revisions()}
        bodies |= {version_id: body for version_id, _, body in self.old_versions or []}
        return _docx(bodies[version]) if version in bodies else None

    def drive_comments(self) -> list[dict[str, Any]]:
        """The same comment threads as in a read of the doc, in the form of Drive's API."""

        def post(found: dict[str, Any], **more: Any) -> dict[str, Any]:
            names = {"createTime": "createdTime", "author": "author", "content": "content", "commentAction": "action"}
            shown = {name: copy.deepcopy(found[key]) for key, name in names.items() if key in found}
            if changed := found.get("updateTime", found.get("createTime")):
                shown["modifiedTime"] = changed
            return shown | ({"action": shown["action"].lower()} if "action" in shown else {}) | more

        return [
            post(
                thread["headPost"],
                id=thread["commentId"],
                resolved=thread["status"] == "RESOLVED",
                replies=[post(reply, id=reply["postId"]) for reply in thread["replies"]],
            )
            for thread in self.comments
        ]

    def as_html(self) -> str:
        """Drive's HTML export: the words of all tabs and then of the open comments, but nothing that is only suggested.

        A link's address is in an href, in Google's wrapping. An address in a comment is only words. Each stretch of text with a look of its own
        has a tag, also in the middle of a word, and a letter outside ASCII and the second of two spaces are entities. A mark such as [a]
        stands where the words of an open comment end.
        """
        parts: list[str] = []

        def show(node: Any) -> None:
            if isinstance(node, list):
                for part in node:
                    show(part)
            elif isinstance(node, dict) and "textRun" in node:
                words, link = _html_words(node["textRun"]["content"]), node["textRun"]["textStyle"].get("link", {}).get("url")
                parts.append(_html_link(link, words) if link else f"<span>{words}</span>")
            elif isinstance(node, dict) and "inlineObjectElement" in node:
                parts.append('<span><img alt="" src="images/image1.png"></span>')
            elif isinstance(node, dict) and "richLink" in node:
                chip_properties = node["richLink"]["richLinkProperties"]
                parts.append(_html_link(chip_properties["uri"], html.escape(chip_properties["title"])))
            elif isinstance(node, dict):
                for part in node.values():
                    show(part)

        marked = copy.deepcopy(self)
        for number, thread in enumerate(thread for thread in self.comments if thread["status"] == "OPEN" and "anchorId" in thread):
            for tab in marked.tabs:
                ends = [i for i, token in enumerate(tab.tokens) if thread["anchorId"] in token.get("anchors", []) and token.get("unit", "\n") != "\n"]
                if ends:
                    tab.tokens.insert(ends[-1] + 1, tab.tokens[ends[-1]] | {"unit": chr(COMMENT_MARK + number)})
        show(marked.as_json(httpx.QueryParams({"includeTabsContent": "true", "suggestionsViewMode": "PREVIEW_WITHOUT_SUGGESTIONS"}))["tabs"])
        posts = [post for thread in self.comments if thread["status"] == "OPEN" for post in (thread["headPost"], *thread["replies"])]
        parts += [f'<div><p><a href="#cmnt_ref{i}">[{i}]</a><span>{html.escape(post["content"])}</span></p></div>' for i, post in enumerate(posts, 1)]
        return f"<html><body>{''.join(parts)}</body></html>"


COMMENT_MARK = 0xE000  # in as_html, this character and those after it stand for the marks of the comments


def _html_words(words: str) -> str:
    named = "".join(f"&{codepoint2name[ord(c)]};" if ord(c) > 127 and ord(c) in codepoint2name else c for c in html.escape(words))
    named = named.replace("  ", " &nbsp;")
    return re.sub("[\ue000-\ue0ff]", lambda mark: f'<sup><a href="#cmnt{ord(mark[0]) - COMMENT_MARK + 1}">[a]</a></sup>', named)


def _html_link(url: str, words: str) -> str:
    return f'<a href="https://www.google.com/url?q={quote(url, safe=":/")}&amp;sa=D&amp;source=editors&amp;ust=1&amp;usg=x">{words}</a>'


def _docx(body: str) -> bytes:
    """What an export of Google's has that the text comes from: a zip with word/document.xml."""
    names = "http://schemas.openxmlformats.org/"
    spaces = f'xmlns:w="{names}wordprocessingml/2006/main" xmlns:r="{names}officeDocument/2006/relationships"'
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as packed:
        packed.writestr("word/document.xml", f"<w:document {spaces}><w:body>{body}<w:sectPr/></w:body></w:document>")
    return file.getvalue()


def _field_mask(fields: str) -> dict[str, Any]:
    """Drive's fields parameter, such as "nextPageToken,files(id,owners/emailAddress)", as nested dicts. An empty dict means the whole value."""
    mask: dict[str, Any] = {}
    level, path, outer_levels = mask, mask, []
    for name, mark in re.findall(r"([^,()/\s]+)|([,()/])", fields):
        if name:
            path = path.setdefault(name, {})
        elif mark == "(":
            outer_levels.append(level)
            level = path
        elif mark == ")":
            level = path = outer_levels.pop()
        elif mark == ",":
            path = level
    return mask


def _masked(value: Any, mask: dict[str, Any]) -> Any:
    if isinstance(value, list):
        return [_masked(item, mask) for item in value]
    if not mask or "*" in mask or not isinstance(value, dict):
        return value
    return {name: _masked(part, mask[name]) for name, part in value.items() if name in mask}


def _error(status: int, message: str, name: str, *, details: list[dict[str, Any]] | None = None) -> httpx.Response:
    error = {"code": status, "message": message, "status": name} | ({"details": details} if details else {})
    return httpx.Response(status, json={"error": error})


class FakeGoogle:
    """Google Docs and Drive, holding the docs in ``docs``."""

    doc_id = DOC_ID
    nn_folder_id = NN_FOLDER_ID
    # What a doc is made of: google.add(google.text("Hello.\n"), google.table(["a", "b"]))
    text, table, horizontal_line = staticmethod(text), staticmethod(table), staticmethod(horizontal_line)
    chip, picture, table_of_contents = staticmethod(chip), staticmethod(picture), staticmethod(table_of_contents)
    code_style = CODE_STYLE

    def __init__(self) -> None:
        self.docs: dict[str, FakeDoc] = {}
        self.folders: dict[str, list[str]] = {"root": [], NN_FOLDER_ID: []}  # a folder's ID -> its parents' IDs
        self.requests_received = 0  # reads and writes, also those for which no connection came about, but not the next line's
        self.properties_read = 0  # reads of a doc's Drive properties alone, which a read command makes beside the read of the text
        self.writes_received = 0  # only those that reached Google
        self.lists_received = 0  # reads of what a Drive folder holds
        self.docs_read: list[str] = []  # the ID of each doc that was asked for, once for each read
        self.unexpected: list[str] = []
        # Another person's change, made just before a write arrives, or just after it was carried out.
        self.before_write: Callable[[], None] | None = None
        self.after_write: Callable[[], None] | None = None
        self.after_read: Callable[[], None] | None = None  # the same, just after a read of a doc's text was answered
        # How Google answers writes: an HTTP status (403 as for an API that is switched off), "NOT_SHARED" for the Docs API's 403 when the doc
        # isn't shared with the account, "FULL" for its answer when a doc is full, "NOT_SAVED" for HTTP 200 with comments or suggestions
        # that weren't saved, or an exception for no answer.
        # With write_lands, it carries the write out first.
        self.write_failure: int | str | type[httpx.TransportError] | None = None
        self.write_lands = False
        # How the next reads and writes fail, one failure for each request, before the settings here count. Bytes are the body of an HTTP 403.
        self.next_read_failures: list[int | bytes | type[httpx.TransportError]] = []
        self.next_write_failures: list[int | bytes | type[httpx.TransportError]] = []
        self.timeouts: list[dict[str, float | None]] = []  # each request's limits, in seconds
        # The waits before a request is sent again, in seconds. The tests skip them, and call after_wait instead.
        self.waits: list[float] = []
        self.after_wait: Callable[[], None] | None = None
        self.read_failure_after_write: int | None = None
        self.read_failure: int | type[httpx.TransportError] | None = None
        self.properties_failure: int | type[httpx.TransportError] | None = None  # how each read of a doc's Drive properties alone fails
        self.list_failure: int | type[httpx.TransportError] | None = None
        self.doc_failures: dict[str, int | str | bytes | type[httpx.TransportError]] = {}  # a doc's ID -> how reads of that doc alone fail
        # A doc's ID and what is asked of Drive about it (file, export, revisions, old_version or comments), or "changes" and a page's token -> how that alone fails.
        self.drive_failures: dict[tuple[str, str], int | bytes | type[httpx.TransportError]] = {}
        self.changes: list[dict[str, Any]] = []  # Drive's list of changes. A token is the number of changes that come before it
        self.users: dict[str, dict[str, str]] = {}  # an account's token -> who Drive says it is
        self.folder_names: dict[str, str] = {}  # a folder's ID -> its name, when that isn't its ID
        self.page_limit = 1000  # Drive may put fewer items on a page than were asked for

    def add(self, *tokens: list[Token], doc_id: str = DOC_ID, title: str = "Test doc") -> FakeDoc:
        """Add a doc with one tab."""
        doc = FakeDoc([FakeTab("t.0", "Tab 1", [{"kind": "section"}, *(t for part in tokens for t in part)])], title=title, doc_id=doc_id)
        self.docs[doc_id] = doc
        return doc

    def add_tab(self, doc: FakeDoc, *tokens: list[Token], tab_id: str = "t.second", title: str = "Second", parent: str | None = None) -> None:
        doc.tabs.append(FakeTab(tab_id, title, [{"kind": "section"}, *(t for part in tokens for t in part)], parent=parent))

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        if self.after_wait:
            self.after_wait()

    def answer(self, request: httpx.Request) -> httpx.Response:
        is_for_properties = request.method == "GET" and _field_mask(request.url.params.get("fields", "*")).keys() <= {"properties", "permissionIds"}
        self.requests_received += not is_for_properties
        self.properties_read += is_for_properties
        self.timeouts.append(request.extensions["timeout"])
        sign_in = request.headers.get("Authorization", "")
        if "\n" in sign_in:  # the real HTTP library refuses this before it sends anything
            raise httpx.LocalProtocolError(f"Illegal header value {sign_in.encode()!r}", request=request)
        try:
            return self._answer_properties(request) if is_for_properties else self._answer(request)
        except httpx.TransportError:
            raise
        except Exception as error:
            # A mistake in the fake or in a test's before_write. The tool may turn it into an ordinary error result, so the test fails when it ends.
            self.unexpected.append(repr(error))
            raise

    def _answer(self, request: httpx.Request) -> httpx.Response:
        is_read = request.method == "GET"
        next_failures = self.next_read_failures if is_read else self.next_write_failures
        next_failure = next_failures.pop(0) if next_failures else None
        no_connection = next_failure or (self.read_failure if is_read else self.write_failure)
        if no_connection in NO_CONNECTION:
            return self._fail(no_connection, request)
        if is_read:
            if self.read_failure_after_write and self.writes_received:
                return _error(self.read_failure_after_write, "Unavailable.", "UNAVAILABLE")
            failure = next_failure or self.read_failure
            return self._fail(failure, request) if failure else self._answer_read(request)
        self.writes_received += 1
        if self.before_write:
            self.before_write()
        failure = next_failure or self.write_failure  # before_write may have set it
        if failure is None:
            response = self._carry_out(request)
            if self.after_write:
                self.after_write()
            return response
        if self.write_lands:
            carried_out = self._carry_out(request)
            assert carried_out.status_code == 200, carried_out.text
        return self._fail(failure, request)

    def _answer_properties(self, request: httpx.Request) -> httpx.Response:
        """A read of a doc's Drive properties, and of who can open it. It comes at the same time as the read of its text, so next_read_failures leaves it out, and is for the text."""
        if failure := self.properties_failure or self.read_failure:
            return self._fail(failure, request)
        doc = self.docs.get(request.url.path.rsplit("/", 1)[-1])
        if not doc:
            return _error(404, "File not found.", "NOT_FOUND")
        return httpx.Response(200, json=_masked(doc.drive_file(), _field_mask(request.url.params["fields"])))

    def _fail(self, failure: int | str | bytes | type[httpx.TransportError], request: httpx.Request) -> httpx.Response:
        if isinstance(failure, bytes):
            return httpx.Response(403, content=failure)
        if failure == "NOT_SHARED":
            return _error(403, "The caller does not have permission", "PERMISSION_DENIED")
        if failure == "FULL":
            return _error(400, "Precondition check failed.", "FAILED_PRECONDITION")
        if failure == "NOT_SAVED":
            return httpx.Response(200, json={"replies": [{}], "commentUpdateState": "ALL_FAILED_UNKNOWN_REASON"})
        if isinstance(failure, int):
            names = {400: "INVALID_ARGUMENT", 403: "PERMISSION_DENIED", 404: "NOT_FOUND", 429: "RESOURCE_EXHAUSTED", 500: "INTERNAL", 503: "UNAVAILABLE"}
            info = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "SERVICE_DISABLED", "domain": "googleapis.com"}
            return _error(failure, "Something about the request.", names[failure], details=[info] if failure == 403 else None)
        raise failure("the fake Google gave no answer", request=request)

    def _folder(self, folder_id: str) -> dict[str, Any]:
        return {
            "id": folder_id,
            "name": self.folder_names.get(folder_id, folder_id),
            "mimeType": "application/vnd.google-apps.folder",
            "parents": self.folders[folder_id],
        }

    def _drive_list(self, request: httpx.Request, name: str, items: list[dict[str, Any]], default_fields: str, default_size: int) -> httpx.Response:
        """A page of a Drive list, with only the fields that were asked for."""
        asked = request.url.params
        start = int(asked.get("pageToken") or 0)
        end = start + min(int(asked.get("pageSize", default_size)), self.page_limit)
        page = {name: copy.deepcopy(items[start:end])} | ({"nextPageToken": str(end)} if end < len(items) else {})
        return httpx.Response(200, json=_masked(page, _field_mask(asked.get("fields", default_fields))))

    def _answer_changes(self, request: httpx.Request) -> httpx.Response:
        """A page of the changes after a token. The last page has the token for the next call."""
        asked, last = request.url.params, len(self.changes)
        token = asked.get("pageToken", "")
        if ("changes", token) in self.drive_failures:
            return self._fail(self.drive_failures["changes", token], request)
        if not token.isdigit() or int(token) > last:
            return _error(400, "Invalid Value", "INVALID_ARGUMENT")
        end = min(int(token) + min(int(asked.get("pageSize", 100)), self.page_limit), last)
        page = {"changes": copy.deepcopy(self.changes[int(token) : end])} | {"nextPageToken" if end < last else "newStartPageToken": str(end)}
        default_fields = "nextPageToken,newStartPageToken,changes(removed,fileId,file(id,name,mimeType))"
        return httpx.Response(200, json=_masked(page, _field_mask(asked.get("fields", default_fields))))

    def _unexpected(self, request: httpx.Request) -> httpx.Response:
        self.unexpected.append(f"{request.method} {request.url}")
        return _error(404, "The fake Google doesn't know this address.", "NOT_FOUND")

    def _answer_export_of_old_version(self, request: httpx.Request) -> httpx.Response:
        """The first address needs the access token, and redirects to a second one, which has the file."""
        asked = request.url.params
        doc = self.docs.get(asked.get("id", ""))
        docx = doc.docx_of(asked.get("revision", "")) if doc else None
        if not docx or asked.get("exportFormat") != "docx":
            return self._unexpected(request)
        if request.url.host == DOWNLOAD_HOST:
            return httpx.Response(200, content=docx, headers={"Content-Type": DOCX_MIME_TYPE})
        if request.headers.get("Authorization") != "Bearer made-up-token":
            return _error(401, "Invalid Credentials", "UNAUTHENTICATED")
        if (doc.doc_id, "old_version") in self.drive_failures:
            return self._fail(self.drive_failures[doc.doc_id, "old_version"], request)
        return httpx.Response(302, headers={"Location": f"https://{DOWNLOAD_HOST}/export?{request.url.query.decode()}"})

    def _answer_read(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        last = path.rsplit("/", 1)[-1]
        if host == "docs.googleapis.com" and path == f"/v1/documents/{last}":
            self.docs_read.append(last)
            if last in self.doc_failures:
                return self._fail(self.doc_failures[last], request)
            doc = self.docs.get(last)
            if doc and doc.drive.get("mimeType", DOC_MIME_TYPE) != DOC_MIME_TYPE:
                return _error(400, "This operation is not supported for this document", "FAILED_PRECONDITION")
            if not doc:
                return _error(404, "Requested entity was not found.", "NOT_FOUND")
            if "commentsViewMode" in request.url.params and request.url.params.get("suggestionsViewMode", "").startswith("PREVIEW"):
                return _error(400, "Request contains an invalid argument.", "INVALID_ARGUMENT")  # comments come only with the suggestions as they stand
            response = httpx.Response(200, json=doc.as_json(request.url.params))
            if self.after_read:
                self.after_read()
            return response
        if host in ("docs.google.com", DOWNLOAD_HOST):
            return self._answer_export_of_old_version(request)
        if host == "www.googleapis.com" and path == "/oauth2/v2/userinfo":
            return httpx.Response(200, json={"email": "agent@example.com", "name": AGENT})
        if host == "www.googleapis.com" and path == "/drive/v3/about" and self.users:
            user = self.users.get(request.headers.get("Authorization", "").removeprefix("Bearer "))
            return httpx.Response(200, json={"user": user}) if user else _error(401, "Invalid Credentials", "UNAUTHENTICATED")
        if host == "www.googleapis.com" and path == "/drive/v3/changes/startPageToken":
            if ("changes", "start") in self.drive_failures:
                return self._fail(self.drive_failures["changes", "start"], request)
            return httpx.Response(200, json={"startPageToken": str(len(self.changes))})
        if host == "www.googleapis.com" and path == "/drive/v3/changes":
            return self._answer_changes(request)
        if host == "www.googleapis.com" and path == "/drive/v3/files":
            query = request.url.params.get("q", "")
            by_name = re.match(r"name = '((?:[^'\\]|\\.)*)'", query)
            self.lists_received += not by_name
            if self.list_failure:
                return self._fail(self.list_failure, request)
            folders = [self._folder(folder_id) | {"trashed": False} for folder_id in self.folders]
            files = [*(d.drive_file() for d in self.docs.values()), *folders]
            if by_name:  # Drive looks everywhere, not only in the NN folder, and ignores the letter case
                name, kind = re.sub(r"\\(.)", r"\1", by_name[1]), re.search(r"mimeType\s*=\s*'([^']*)'", query)
                files = [f for f in files if f["name"].lower() == name.lower() and (not kind or f["mimeType"] == kind[1])]
            else:
                files = [f for f in files if any(f"'{p}' in parents" in query for p in f["parents"])]
            files = [f for f in files if not (f["trashed"] and re.search(r"trashed\s*=\s*false", query))]
            return self._drive_list(request, "files", files, "nextPageToken,files(id,name,mimeType)", 100)
        if host == "www.googleapis.com" and path.startswith("/drive/v3/files/"):
            parts = path.removeprefix("/drive/v3/files/").split("/")
            if parts[0] in self.folders and len(parts) == 1:
                return httpx.Response(200, json=self._folder(parts[0]))
            doc = self.docs.get(parts[0])
            if not doc:
                return _error(404, "File not found.", "NOT_FOUND")
            asked = parts[1] if len(parts) > 1 else "file"
            if (parts[0], asked) in self.drive_failures:
                return self._fail(self.drive_failures[parts[0], asked], request)
            if parts[1:] == ["export"]:
                if doc.drive.get("mimeType", DOC_MIME_TYPE) != DOC_MIME_TYPE or request.url.params.get("mimeType") != "text/html":
                    return _error(403, "Export only supports Docs Editors files.", "PERMISSION_DENIED")
                return httpx.Response(200, text=doc.as_html(), headers={"Content-Type": "text/html"})
            if parts[1:] == ["revisions"]:
                return self._drive_list(request, "revisions", doc.drive_revisions(), "nextPageToken,revisions(id,mimeType,modifiedTime)", 200)
            if parts[1:] == ["comments"]:
                if "fields" not in request.url.params:
                    return _error(400, "The 'fields' parameter is required for this method.", "INVALID_ARGUMENT")
                return self._drive_list(request, "comments", doc.drive_comments(), "", 20)
            if len(parts) == 1:
                fields = request.url.params.get("fields", "kind,id,name,mimeType")
                return httpx.Response(200, json=_masked(doc.drive_file(), _field_mask(fields)))
        return self._unexpected(request)

    def _carry_out(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        try:
            if host == "docs.googleapis.com" and path.endswith(":batchUpdate"):
                doc = self.docs.get(path.rsplit("/", 1)[-1].removesuffix(":batchUpdate"))
                if not doc:
                    return _error(404, "Requested entity was not found.", "NOT_FOUND")
                return httpx.Response(200, json=doc.batch_update(json.loads(request.content)))
        except BadRequest as error:
            return _error(400, str(error), "INVALID_ARGUMENT")
        except NotFound as error:
            return _error(404, str(error), "NOT_FOUND")
        except Forbidden as error:
            return _error(403, str(error), "PERMISSION_DENIED")
        if host == "www.googleapis.com" and request.method == "PATCH" and path.startswith("/drive/v3/files/"):
            doc = self.docs[path.rsplit("/", 1)[-1]]
            change = json.loads(request.content)
            doc.title = change.pop("name", doc.title)
            properties = doc.drive.get("properties", {}) | change.pop("properties", {})
            if kept := {name: value for name, value in properties.items() if value is not None}:
                doc.drive["properties"] = kept
            else:
                doc.drive.pop("properties", None)
            doc.drive |= change
            return httpx.Response(200, json=doc.drive_file())
        if host == "www.googleapis.com" and request.method == "POST" and path in ("/drive/v3/files", "/upload/drive/v3/files"):
            new_id = f"NewDoc{len(self.docs)}_abcdefghijklmnopqrstuvwxyz"
            # A new doc made from Markdown comes as multipart: its first part is the JSON, its second the Markdown.
            described = json.JSONDecoder().raw_decode(request.content.decode()[request.content.decode().index("{") :])[0]
            parts = message_from_bytes(b"Content-Type: " + request.headers["Content-Type"].encode() + b"\r\n\r\n" + request.content).get_payload()
            markdown = parts[1].get_payload(decode=True).decode() if path.startswith("/upload/") else ""
            doc = self.add(from_markdown(markdown), doc_id=new_id, title=described["name"])
            doc.drive["parents"] = described.get("parents", ["root"])
            doc.tabs[0].document_style = {"documentFormat": {"documentMode": "PAGES"}}
            return httpx.Response(200, json=doc.drive_file())
        return self._unexpected(request)


@dataclass
class CommandResult:
    exit_code: int
    out: dict[str, Any]
    stderr: str

    @property
    def state(self) -> str:
        return self.out["output_state"]

    @property
    def reasons(self) -> str:
        return "\n".join(self.out["reasons"])


@pytest.fixture(scope="session")
def _tool_modules(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    """nn_gdocs, imported afresh with HOME in an empty folder, because it fixes some paths when it is imported."""
    home = tmp_path_factory.mktemp("home")
    already_imported = {name: sys.modules.pop(name) for name in list(sys.modules) if name.split(".")[0] == "nn_gdocs"}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(home))
        for name in [n for n in os.environ if n.startswith("NN_GDOCS_")]:
            patch.delenv(name)
        for name in PROGRAMS:
            importlib.import_module(f"nn_gdocs.{name}")
        fresh = {name: sys.modules.pop(name) for name in list(sys.modules) if name.split(".")[0] == "nn_gdocs"}
    sys.modules.update(already_imported)
    return home, fresh


@pytest.fixture
def google(_tool_modules: tuple[Path, dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGoogle]:
    """The fake Google, wired to the command and the MCP server, with a signed-in account."""
    home, modules = _tool_modules
    for child in home.iterdir():
        shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    agent_accounts = home / ".config/nedsnodes/human-edits-watch.json"
    agent_accounts.parent.mkdir(parents=True)
    agent_accounts.write_text(json.dumps({"ignore_display_names": [AGENT]}))
    token_file = tmp_path / "config/tokens" / f"{ACCOUNT}.json"
    token_file.parent.mkdir(parents=True)
    made_up = {name: f"made-up-{name}" for name in ("token", "refresh_token", "client_id", "client_secret")}
    token_file.write_text(json.dumps(made_up | {"expiry": "2099-01-01T00:00:00Z"}))
    for name in [n for n in os.environ if n.startswith("NN_GDOCS_")]:
        monkeypatch.delenv(name)
    monkeypatch.delenv("NN_AGENT_NAME", raising=False)  # an agent that runs the tests has it, and it changes headers
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)  # the same agent has it, and with it read can print a writing guide
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NN_GDOCS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("NN_GDOCS_ACCOUNT", ACCOUNT)

    fake = FakeGoogle()
    real_client = modules["nn_gdocs.google_docs_client"].GoogleDocsClient

    def client_with_fake_google(*args: Any, **kwargs: Any) -> Any:
        return real_client(*args, **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(fake.answer)))

    for name, module in modules.items():
        if name != "nn_gdocs.google_docs_client" and getattr(module, "GoogleDocsClient", None) is real_client:
            monkeypatch.setattr(module, "GoogleDocsClient", client_with_fake_google)

    for name in ("google_docs_client", "agent_oauth_tokens"):
        # Without raising=False, code that never waits would fail for the missing name, not for what it does.
        monkeypatch.setattr(modules[f"nn_gdocs.{name}"], "sleep", fake.sleep, raising=False)

    look_up = socket.getaddrinfo

    def look_up_this_machine_only(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in ("127.0.0.1", "localhost"):
            fake.unexpected.append(f"a connection to {host}")
            raise OSError("tests may not use the network")
        return look_up(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", look_up_this_machine_only)

    already_imported = {name: sys.modules.pop(name) for name in list(sys.modules) if name.split(".")[0] == "nn_gdocs"}
    sys.modules.update(modules)
    yield fake
    for name in [n for n in sys.modules if n.split(".")[0] == "nn_gdocs"]:
        modules[name] = sys.modules.pop(name)
    sys.modules.update(already_imported)
    assert not fake.unexpected, f"requests that the fake Google can't answer: {fake.unexpected}"


@pytest.fixture
def run_command(google: FakeGoogle, _tool_modules: tuple[Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> Callable[..., CommandResult]:
    """Run nn-gdocs with the given arguments, and check that the exit code and stderr fit the state as section 1 says."""

    def run(*argv: str, account: str | None = ACCOUNT) -> CommandResult:
        capsys.readouterr()
        exit_code = _tool_modules[1]["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli([*(["--account", account] if account else []), *argv])
        captured = capsys.readouterr()
        result = CommandResult(exit_code, json.loads(captured.out), captured.err)
        if result.state in ("not_found", "conflict", "refused", "error"):
            assert any(line.startswith("nn-gdocs: ") for line in captured.err.splitlines()), result
            if "changes" not in result.out and "docs" not in result.out:
                assert exit_code == (2 if result.state == "error" else 1), result
                assert result.out["reasons"] and all(isinstance(reason, str) for reason in result.out["reasons"]), result
        elif result.state == "ok":
            assert exit_code == 0, result
        return result

    return run


@pytest.fixture
def create(google: FakeGoogle, run_command, tmp_path: Path) -> Callable[..., tuple[FakeDoc, dict[str, Any]]]:
    """Make a doc from Markdown, and give the doc and the result."""

    def run(markdown: str, title: str = "Fresh page") -> tuple[FakeDoc, dict[str, Any]]:
        page = tmp_path / "page.md"
        page.write_text(markdown)
        out = run_command("create", "--title", title, "--from-md", str(page)).out
        assert out["output_state"] == "ok", out
        return google.docs[out["document_id"]], out

    return run


@pytest.fixture
def run_sweep_resolve(google: FakeGoogle, _tool_modules: tuple[Path, dict[str, Any]], capsys: pytest.CaptureFixture[str]) -> Callable[..., CommandResult]:
    """Run comment_thread_sweep_resolve with the given arguments."""

    def run(*argv: str) -> CommandResult:
        capsys.readouterr()
        exit_code = _tool_modules[1]["nn_gdocs.comment_thread_sweep_resolve"].run_comment_thread_sweep_resolve([*argv, "--account", ACCOUNT])
        captured = capsys.readouterr()
        return CommandResult(exit_code, json.loads(captured.out), captured.err)

    return run


@pytest.fixture
def run_mcp_tool(google: FakeGoogle, _tool_modules: tuple[Path, dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Call an MCP tool. A tool error comes back as {"raised": its text}, which no result has."""

    def run(tool: str, **arguments: Any) -> dict[str, Any]:
        server = _tool_modules[1]["nn_gdocs.nn_gdocs_mcp_server"].mcp
        try:
            result = asyncio.run(server.call_tool(tool, arguments))
        except ToolError as error:
            return {"raised": str(error)}
        words = "".join(block.text for block in result.content)
        if result.is_error:
            return {"raised": words}
        out = json.loads(words)
        assert result.structured_content == out, "the two forms of the result differ"
        return out

    return run
