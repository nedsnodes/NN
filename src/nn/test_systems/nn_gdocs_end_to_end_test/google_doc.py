"""The test's doc as Google itself gives it, read and written without nn-gdocs."""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from nn.test_systems.nn_gdocs_end_to_end_test.page_record__common import HEADER_LINES, Look, Page, Table, describe_runs

DOCS_API = "https://docs.googleapis.com/v1/documents"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
# Google Drive gives its rate limit as HTTP 403 with one of these reasons.
RATE_LIMIT_REASON = re.compile("rateLimitExceeded|userRateLimitExceeded|RATE_LIMIT_EXCEEDED")
CODE_FONT = re.compile(r"mono|courier|consolas", re.IGNORECASE)


class GoogleUnavailableError(Exception):
    """Google or the network failed, which says nothing about nn-gdocs."""


class MismatchError(Exception):
    """The doc, or an answer of nn-gdocs, isn't what it must be."""


class GoogleDoc:
    """The scratch doc, read and written without nn-gdocs."""

    def __init__(self, doc_id: str, account: str) -> None:
        self.doc_id = doc_id
        self.account = account
        self.token = self._fetch_token()

    def _send(self, url: str, body: bytes | None, headers: dict[str, str], method: str | None = None, *, can_repeat: bool) -> dict:
        """can_repeat: whether the request may be sent again when it isn't known what became of it. At a rate limit nothing was done, so any may."""
        for wait_s in (3, 10, 30, None):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method=method), timeout=60) as response:
                    return json.loads(response.read() or b"{}")
            except urllib.error.HTTPError as error:
                answer = error.read().decode(errors="replace")
                problem = f"HTTP {error.code}: {answer[:600]}"
                at_rate_limit = error.code == 429 or (error.code == 403 and RATE_LIMIT_REASON.search(answer) is not None)
                if error.code < 500 and not at_rate_limit:
                    raise RuntimeError(f"Google refused a request of the test itself: {problem}") from None
            except (OSError, http.client.HTTPException, ValueError) as error:
                problem, at_rate_limit = f"{type(error).__name__}: {error}", False
            if wait_s is None or not (can_repeat or at_rate_limit):
                break
            time.sleep(wait_s)
        raise GoogleUnavailableError(problem)

    def _fetch_token(self) -> str:
        config = Path(os.environ.get("NN_GDOCS_CONFIG_DIR") or Path.home() / ".config" / "nn-gdocs").expanduser()  # as nn-gdocs finds it
        saved = json.loads((config / "tokens" / f"{self.account}.json").read_text(encoding="utf-8"))
        form = {key: saved[key] for key in ("client_id", "client_secret", "refresh_token")} | {"grant_type": "refresh_token"}
        return self._send(saved["token_uri"], urllib.parse.urlencode(form).encode(), {}, can_repeat=True)["access_token"]

    def _call(self, url: str, body: dict | None = None, method: str | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        return self._send(url, None if body is None else json.dumps(body).encode(), headers, method, can_repeat=body is None and method is None)

    def read(self, view: str = "SUGGESTIONS_INLINE") -> dict:
        comments = "&commentsViewMode=COMMENTS_VIEW_MODE_INCLUDED" if view == "SUGGESTIONS_INLINE" else ""
        return self._call(f"{DOCS_API}/{self.doc_id}?includeTabsContent=true&suggestionsViewMode={view}{comments}")

    def write(self, requests: list[dict], seen: dict) -> None:
        """seen: the doc as it was read. Google refuses the write if the doc has changed since."""
        self._call(f"{DOCS_API}/{self.doc_id}:batchUpdate", {"requests": requests, "writeControl": {"requiredRevisionId": seen["revisionId"]}})

    def delete_comments(self) -> None:
        listed = self._call(f"{DRIVE_API}/{self.doc_id}/comments?fields=comments(id)&pageSize=100")
        for comment in listed.get("comments", []):
            self._call(f"{DRIVE_API}/{self.doc_id}/comments/{comment['id']}", method="DELETE")

    def write_page(self, page: Page, table: Table) -> None:
        """Replace all that the doc holds by the header, the table and the page."""
        old = self.read()
        if left := pending_suggestions(old):  # one on the last line break would outlive the text
            self.write([{"rejectSuggestion": {"suggestionId": suggestion_id}} for suggestion_id in left], old)
            old = self.read()
        old_end = tab_of(old)["body"]["content"][-1]["endIndex"] - 1
        requests: list[dict] = [{"deleteContentRange": {"range": span(1, old_end)}}] if old_end > 1 else []
        lines = [*HEADER_LINES, *("\t" * paragraph.level + paragraph.words for paragraph in page)]
        text = "\n".join(lines)
        everything = span(1, 1 + len(text))
        requests += [
            {"deleteParagraphBullets": {"range": span(1, 2)}},
            {"insertText": {"location": {"index": 1}, "text": text}},
            {"updateTextStyle": {"range": everything, "textStyle": {}, "fields": "*"}},
            {"updateParagraphStyle": {"range": everything, "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"}, "fields": "*"}},
        ]
        start = 1 + sum(len(line) + 1 for line in HEADER_LINES)
        table_at = start
        bullets: list[dict] = []
        number = 0
        while number < len(page):
            paragraph = page[number]
            at = start + paragraph.level
            for words, look in paragraph.runs:
                style = {"bold": True} if look.bold else {}
                style |= {"weightedFontFamily": {"fontFamily": "Courier New"}} if look.code else {}
                style |= {"link": {"url": look.link}} if look.link else {}
                if style:
                    requests.append({"updateTextStyle": {"range": span(at, at + len(words)), "textStyle": style, "fields": ",".join(style)}})
                at += len(words)
            if paragraph.kind.startswith("h"):
                named = {"namedStyleType": f"HEADING_{paragraph.kind[1]}"}
                requests.append({"updateParagraphStyle": {"range": span(start, at), "paragraphStyle": named, "fields": "namedStyleType"}})
            if paragraph.is_list_item:  # one request for a whole list, or each item would be a list of its own
                first = start
                while number + 1 < len(page) and page[number + 1].kind == paragraph.kind:
                    start = at + 1
                    number += 1
                    at = start + page[number].level + len(page[number].words)
                preset = "BULLET_DISC_CIRCLE_SQUARE" if paragraph.kind == "bullet" else "NUMBERED_DECIMAL_ALPHA_ROMAN"
                bullets.append({"createParagraphBullets": {"range": span(first, at), "bulletPreset": preset}})
            start = at + 1
            number += 1
        requests += reversed(bullets)  # the last one first: each takes out its tabs, which moves what is below it
        # Google puts a line break in front of a new table, which would leave an empty paragraph: put it at the end of the introduction.
        requests.append({"insertTable": {"location": {"index": table_at - 1}, "rows": len(table), "columns": len(table[0])}})
        columns = len(table[0])
        for row in range(len(table) - 1, -1, -1):
            for column in range(columns - 1, -1, -1):
                cell = table_at + 3 + row * (2 * columns + 1) + 2 * column
                requests.append({"insertText": {"location": {"index": cell}, "text": table[row][column]}})
                if row == 0:
                    style = {"range": span(cell, cell + len(table[0][column])), "textStyle": {"bold": True}, "fields": "bold"}
                    requests.append({"updateTextStyle": style})
        requests.append({"pinTableHeaderRows": {"tableStartLocation": {"index": table_at}, "pinnedHeaderRowsCount": 1}})
        self.write(requests, old)


def span(start: int, end: int) -> dict:
    return {"startIndex": start, "endIndex": end}


def tab_of(raw: dict) -> dict:
    return raw["tabs"][0]["documentTab"]


def read_runs(paragraph: dict) -> list[tuple[str, Look]]:
    """The runs of a paragraph with their looks; runs beside each other that look alike are one."""
    runs: list[tuple[str, Look]] = []
    for element in paragraph["elements"]:
        run = element.get("textRun")
        text = run["content"].rstrip("\n") if run else "<not text>"
        if not text:
            continue
        style = run["textStyle"] if run else {}
        font = style.get("weightedFontFamily", {}).get("fontFamily", "")
        look = Look(style.get("bold", False), bool(CODE_FONT.search(font)), style.get("link", {}).get("url", ""))
        if runs and runs[-1][1] == look:
            runs[-1] = (runs[-1][0] + text, look)
        else:
            runs.append((text, look))
    return runs


def describe_doc(raw: dict) -> list[str]:
    """What the doc holds, a line for each paragraph below the introduction and each table row. Empty paragraphs are left out."""
    tab = tab_of(raw)
    counts: dict[str, int] = {}
    lines = []
    for element in tab["body"]["content"]:
        if "table" in element:
            for row in element["table"]["tableRows"]:
                cells = []
                for cell in row["tableCells"]:
                    runs = [run for content in cell["content"] for run in read_runs(content["paragraph"])]
                    cells.append(describe_runs(runs))
                lines.append(("header row " if row["tableRowStyle"].get("tableHeader") else "row ") + " | ".join(cells))
            continue
        if "paragraph" not in element:
            continue
        paragraph = element["paragraph"]
        kind = paragraph["paragraphStyle"].get("namedStyleType", "NORMAL_TEXT")
        kind = f"h{kind[-1]}" if kind.startswith("HEADING_") else kind.lower().replace("normal_text", "normal")
        if bullet := paragraph.get("bullet"):
            level = bullet.get("nestingLevel", 0)
            shape = tab["lists"][bullet["listId"]]["listProperties"]["nestingLevels"][level]
            if shape.get("glyphType") == "DECIMAL":
                counts[bullet["listId"]] = counts.get(bullet["listId"], 0) + 1
                mark = f"number {counts[bullet['listId']]}"
            else:
                mark = "bullet" if "glyphSymbol" in shape else "other list item"
            kind = f"{mark} level {level}" if kind == "normal" else f"{kind} {mark} level {level}"
        runs = read_runs(paragraph)
        if runs:
            lines.append(f"{kind}: {describe_runs(runs)}")
    return [line for line in lines if line.removeprefix("normal: ") not in HEADER_LINES]


def text_at(raw: dict, start: int, end: int) -> str:
    """The words between two places of the doc. The words that this program writes have no character that Google counts twice."""
    found = []
    for element in tab_of(raw)["body"]["content"]:
        for part in element.get("paragraph", {}).get("elements", []):
            if "textRun" in part and part["startIndex"] < end and part["endIndex"] > start:
                found.append(part["textRun"]["content"][max(0, start - part["startIndex"]) : end - part["startIndex"]])
    return "".join(found)


def pending_suggestions(raw: dict) -> list[str]:
    """The IDs in the order in which they stand in the doc, and then those that only its lists have. Google draws the IDs anew each time, so only their places are the same in a second run."""
    return list(dict.fromkeys(re.findall(r'"(suggest\.[^"]+)"', json.dumps([tab_of(raw)["body"], tab_of(raw).get("lists")]))))


def check_no_stray_format(raw: dict) -> None:
    """A suggested change of words must suggest no format for the words beside them. A suggested heading or list item does, for its own paragraph."""
    for element in tab_of(raw)["body"]["content"]:
        paragraph = element.get("paragraph", {})
        of_the_kind = {*paragraph.get("suggestedParagraphStyleChanges", {}), *paragraph.get("suggestedBulletChanges", {})}
        for part in paragraph.get("elements", []):
            run = part.get("textRun", {})
            words = run.get("content", "").strip()
            stray = set(run.get("suggestedTextStyleChanges", {})) - of_the_kind
            if words and stray and not run.get("suggestedInsertionIds") and not run.get("suggestedDeletionIds"):
                raise MismatchError(f"a format is suggested for {words!r}, which nobody asked for: {json.dumps(run['suggestedTextStyleChanges'])[:300]}")


if __name__ == "__main__":
    sys.stderr.write("nn_gdocs_end_to_end_test: run it as a package: uv run python -m nn.test_systems.nn_gdocs_end_to_end_test NUMBER\n")
    sys.exit(2)
