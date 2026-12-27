"""A fake nn-gdocs for the tests of rename_or_move_everywhere. It keeps its docs in a JSON file and answers as tools__contract, sections 1 to 8, says.

Run as a program: fake_nn_gdocs__common.py STATE_FILE JOURNAL_FILE, then what nn-gdocs would get.
A tab is a list of pieces: a string is plain text, and {"id", "old", "new"} a pending suggestion that replaces old with new.
"""

from __future__ import annotations

import fcntl
import json
import sys
from pathlib import Path
from typing import Any

Json = dict[str, Any]

GOOGLE_DOC = "application/vnd.google-apps.document"


class NnGdocsError(Exception):
    """The planned failure of a write."""


def render(tab: list[Any], mode: str) -> tuple[str, str]:
    """The tab's text and, for each character, p (plain), d (pending deletion) or i (only suggested; left out for a direct edit)."""
    text = kinds = ""
    for piece in tab:
        if isinstance(piece, str):
            text, kinds = text + piece, kinds + "p" * len(piece)
        else:
            text, kinds = text + piece["old"], kinds + "d" * len(piece["old"])
            if mode == "suggest":
                text, kinds = text + piece["new"], kinds + "i" * len(piece["new"])
    return text, kinds


def places(text: str, words: str) -> list[int]:
    found, start = [], text.find(words)
    while start >= 0:
        found.append(start)
        start = text.find(words, start + len(words))
    return found


def searchable(text: str, kinds: str) -> str:
    return "".join("\0" if kind == "d" else letter for letter, kind in zip(text, kinds, strict=True))


def touches(kinds: str, start: int, end: int) -> bool:
    return any(kind != "p" for kind in kinds[max(0, start - 1) : end + 1])


def marked(tab: list[Any]) -> str:
    """The tab's text as read shows it."""
    parts = []
    for piece in tab:
        if isinstance(piece, str):
            parts.append(piece)
            continue
        parts.append(f"[-SUGGESTED_DEL:{piece['old']}]" if piece["old"] else "")
        parts.append(f"[+SUGGESTED_INS:{piece['new']}]" if piece["new"] else "")
    return "".join(parts)


class FakeNnGdocs:
    def __init__(self, state_file: Path, journal: Path) -> None:
        self.state_file, self.journal = state_file, journal
        self.state: Json = json.loads(state_file.read_text())

    def save(self) -> None:
        self.state_file.write_text(json.dumps(self.state))

    def write(self, target: str, mode: str, words: list[list[str]], change: Any) -> None:
        """Make one write, and note what the journal held just before it. The write numbered fail_at fails once, after or before the change."""
        number = len(self.state["writes"]) + 1
        journal = self.journal.read_text() if self.journal.exists() else ""
        self.state["writes"].append({"target": target, "mode": mode, "words": words, "journal": journal})
        fails = number == self.state["fail_at"]
        if not fails or self.state["fail_after_the_change"]:
            change()
        self.save()
        if fails:
            raise NnGdocsError(self.state["fail_as"])

    def mode(self, doc: Json, asked: str) -> str:
        return "edit" if asked == "edit" or not doc["suggest"] else "suggest"

    def url(self, doc_id: str) -> str:
        return f"https://docs.google.com/document/d/{doc_id}/edit"

    def list_folder(self) -> Json:
        return {
            "files": [{"id": doc_id, "name": doc["title"], "folder": doc["folder"], "mimeType": doc["mime_type"]} for doc_id, doc in self.state["docs"].items()]
        }

    def rename_one(self, doc_id: str, title: str, expected: str | None, *, dry_run: bool, titles_only: bool) -> Json:
        doc = self.state["docs"].get(doc_id) or self.state["folders"].get(doc_id)
        if doc is None:
            return {"output_state": "not_found", "changed": False, "document_id": doc_id, "reasons": ["not there"]}
        old = doc["title"]
        if old not in (title, expected or old):
            return {"output_state": "refused", "changed": False, "document_id": doc_id, "title": old, "reasons": [f"the title is {old}, not {expected}"]}
        if dry_run:
            would = {"output_state": "would_rename", "changed": old != title, "dry_run": True}
            return would | {"document_id": doc_id, "title": title, "reasons": [], "warnings": []}
        link_words = expected if old == title else old

        if old != title:
            self.write(doc_id, "title", [[old, title]], lambda: doc.update(title=title))
        if link_words and not titles_only:
            for other_id, other in self.state["docs"].items():
                if not other["suggest"]:
                    self.rename_links(other_id, other, doc_id, link_words, title)
        return {"output_state": "renamed", "changed": old != title, "document_id": doc_id, "title": title, "reasons": [], "warnings": []}

    def rename_links(self, other_id: str, other: Json, doc_id: str, old: str, new: str) -> None:
        links = [link for link in other["links"] if doc_id in link["address"] and link["words"] == old]

        def change() -> None:
            for link in links:
                tab = other["tabs"][link["tab"]]
                tab[:] = [piece.replace(old, new) if isinstance(piece, str) else piece for piece in tab]
                link["words"] = new

        if links:
            self.write(other_id, "link words", [[old, new]], change)

    def rename(self, arguments: list[str]) -> Json:
        dry_run, titles_only = "--dry-run" in arguments, "--titles_only" in arguments
        extra: Json = {"dry_run": dry_run, "reasons": [], "warnings": [], "links": [], "links_left": [], "docs_failed": []}
        if arguments[0] != "--changes":
            expected = arguments[arguments.index("--expect-title") + 1] if "--expect-title" in arguments else None
            title = arguments[arguments.index("--title") + 1]
            return extra | self.rename_one(arguments[0], title, expected, dry_run=dry_run, titles_only=titles_only)
        changes = json.load(sys.stdin)
        if not changes or len({c["doc"] for c in changes}) < len(changes):
            return extra | {"output_state": "error", "changed": False, "reasons": ["an empty list, or a doc that is named twice"]}
        renames = [self.rename_one(c["doc"], c["title"], c.get("expect_title"), dry_run=dry_run, titles_only=titles_only) for c in changes]
        good = "would_rename" if dry_run else "renamed"
        done = [r for r in renames if r["output_state"] == good]
        state = good if len(done) == len(renames) else "unfinished" if done else "refused"
        reasons = [reason for r in renames for reason in r["reasons"]]
        return extra | {"output_state": state, "changed": any(r["changed"] for r in renames), "renames": renames, "reasons": reasons}

    def docs_text_find(self, arguments: list[str]) -> Json:
        asked = arguments[arguments.index("--mode") + 1] if "--mode" in arguments else "auto"
        texts = arguments[arguments.index("--") + 1 :]
        docs = []
        for doc_id, doc in self.state["docs"].items():
            if doc["mime_type"] != GOOGLE_DOC:
                continue
            mode = self.mode(doc, asked)
            title_matches = [t for t in texts if t.lower() in doc["title"].lower()]
            hits, link_hits = [], []
            for tab_id, tab in doc["tabs"].items():
                hits += self.hits(doc, tab_id, tab, mode, texts)
                link_hits += [
                    {"tab_id": tab_id, "words": link["words"], "address": link["address"], "occurrence": 1}
                    for link in doc["links"]
                    if link["tab"] == tab_id and any(t.lower() in link["address"].lower() for t in texts)
                ]
            if title_matches or hits or link_hits:
                docs.append(
                    {
                        "document_id": doc_id,
                        "title": doc["title"],
                        "url": self.url(doc_id),
                        "write_mode": mode.upper(),
                        "title_matches": title_matches,
                        "hits": hits,
                        "link_hits": link_hits,
                    }
                )
        return {"output_state": "found" if docs else "not_found", "docs": docs, "reasons": [] if docs else ["nothing found"], "warnings": []}

    def hits(self, doc: Json, tab_id: str, tab: list[Any], mode: str, texts: list[str]) -> list[Json]:
        text, kinds = render(tab, mode)
        plain = searchable(text, kinds)
        found: set[tuple[int, int]] = set()
        for words in texts:
            found |= {(at, at + len(words)) for at in places(text.lower(), words.lower())}
        hits = []
        for start, end in sorted(found):
            words = text[start:end]
            same = places(plain, words)
            paragraph_start = text.rfind("\n", 0, start) + 1
            links = [link for link in doc["links"] if link["tab"] == tab_id]
            inside = [link["address"] for link in links if any(at <= start and end <= at + len(link["words"]) for at in places(text, link["words"]))]
            hits.append(
                {
                    "text": words,
                    "tab_id": tab_id,
                    "paragraph": text[paragraph_start:].split("\n", 1)[0],
                    "start_in_paragraph": start - paragraph_start,
                    "link": inside[0] if inside else None,
                    "write_mode": mode.upper(),
                    "occurrence": same.index(start) + 1 if start in same else None,
                    "overlaps_pending_suggestion": touches(kinds, start, end),
                }
            )
        return hits

    def doc_change_list_apply(self, doc_id: str, arguments: list[str]) -> Json:
        doc = self.state["docs"][doc_id]
        mode = self.mode(doc, arguments[arguments.index("--mode") + 1] if "--mode" in arguments else "auto")
        tab_id = arguments[arguments.index("--tab") + 1] if "--tab" in arguments else next(iter(doc["tabs"]))
        tab = doc["tabs"][tab_id]
        text, kinds = render(tab, mode)
        plain = searchable(text, kinds)
        dry_run = "--dry-run" in arguments
        good = "would_apply" if dry_run else "applied"
        results, planned = [], []
        for index, change in enumerate(json.load(sys.stdin)):
            result: Json = {"index": index, "op": change["op"], "status": good}
            at = places(plain, change["find"])
            number = change.get("occurrence")
            if not at or (number or 1) > len(at):
                result["status"] = "not_found"
            elif number is None and len(at) > 1:
                result["status"] = "ambiguous"
            else:
                start = at[(number or 1) - 1]
                end = start + len(change["find"])
                if touches(kinds, start, end):
                    result["status"] = "overlaps_pending_suggestion"
                elif any(start < other_end and other_start < end for other_start, other_end, *_ in planned):
                    result["status"] = "overlaps_other_change"
                else:
                    planned.append((start, end, change["text"], result))
                    result["paragraph"] = text[text.rfind("\n", 0, start) + 1 :].split("\n", 1)[0].replace(change["find"], change["text"])
            results.append(result)
        words = [[text[start:end], new] for start, end, new, _ in planned if text[start:end] != new]

        def change_doc() -> None:
            for start, end, new, result in sorted(planned, key=lambda p: -p[0]):
                self.replace(doc, tab_id, mode, start, end, new, result)

        if words and not dry_run:
            self.write(doc_id, mode, words, change_doc)
        applied = [r for r in results if r["status"] == good]
        return {
            "output_state": good if len(applied) == len(results) else "partly_applied" if applied else "refused",
            "changed": bool(words),
            "dry_run": dry_run,
            "document_id": doc_id,
            "write_mode": mode.upper(),
            "changes": results,
            "reasons": [r["status"] for r in results if r["status"] != good],
            "warnings": [],
        }

    def replace(self, doc: Json, tab_id: str, mode: str, start: int, end: int, new: str, result: Json) -> None:
        tab, at = doc["tabs"][tab_id], 0
        text = render(tab, mode)[0]
        old = text[start:end]
        for number, piece in enumerate(tab):
            length = len(render([piece], mode)[0])
            if isinstance(piece, str) and at <= start and end <= at + length:
                before, after = piece[: start - at], piece[end - at :]
                if mode == "edit":
                    for link in doc["links"]:
                        at_link = text.find(link["words"]) if link["tab"] == tab_id else -1
                        if at_link >= 0 and at_link <= start and end <= at_link + len(link["words"]):
                            link["words"] = link["words"][: start - at_link] + new + link["words"][end - at_link :]
                    tab[number : number + 1] = [before + new + after]
                else:
                    self.state["last_id"] += 1
                    made = self.state["joins"] or f"suggest.{self.state['last_id']}"  # Google can make a change part of an older suggestion
                    result["suggestion_ids"] = [made]
                    tab[number : number + 1] = [before, {"id": made, "old": old, "new": new}, after]
                return
            at += length

    def read(self, doc_id: str, arguments: list[str]) -> Json:
        doc = self.state["docs"][doc_id]
        tab_id = arguments[arguments.index("--tab") + 1] if "--tab" in arguments else next(iter(doc["tabs"]))
        tab = doc["tabs"][tab_id]
        suggestions = []
        for number, piece in enumerate(tab):
            if isinstance(piece, str):
                continue
            start = len(marked(tab[:number]))
            for kind, words in (("deletion", piece["old"]), ("insertion", piece["new"])):
                if words:
                    suggestions.append({"type": kind, "ids": [piece["id"]], "text": words, "start": start, "url": self.url(doc_id)})
        return {"document_id": doc_id, "title": doc["title"], "tab_id": tab_id, "text": marked(tab), "suggestions": suggestions}

    def delete_suggestion(self, doc_id: str, suggestion: str) -> Json | None:
        for tab in self.state["docs"][doc_id]["tabs"].values():
            for number, piece in enumerate(tab):
                if isinstance(piece, dict) and piece["id"] == suggestion:

                    def change(tab: list[Any] = tab, number: int = number, piece: Json = piece) -> None:
                        before = tab[number - 1] if number and isinstance(tab[number - 1], str) else None
                        after = tab[number + 1] if number + 1 < len(tab) and isinstance(tab[number + 1], str) else None
                        first, last = number - (before is not None), number + 1 + (after is not None)
                        tab[first:last] = [(before or "") + piece["old"] + (after or "")]

                    self.write(doc_id, "delete-suggestion", [[piece["new"], piece["old"]]], change)
                    return {"changed": True, "document_id": doc_id, "reasons": [], "warnings": []}
        return None

    def run(self, command: str, arguments: list[str]) -> Json:
        if command == "list-folder":
            return self.list_folder()
        if command == "rename":
            return self.rename(arguments)
        if command == "docs_text_find":
            return self.docs_text_find(arguments)
        doc_id = arguments[0]
        if doc_id not in self.state["docs"]:
            return {"output_state": "not_found", "reasons": ["no such doc"]}
        if command == "doc_change_list_apply":
            return self.doc_change_list_apply(doc_id, arguments)
        if command == "read":
            return self.read(doc_id, arguments)
        if command == "delete-suggestion":
            result = self.delete_suggestion(doc_id, arguments[arguments.index("--suggestion-id") + 1])
            return result or {"output_state": "not_found", "reasons": ["no such suggestion"]}
        raise SystemExit(f"the fake nn-gdocs has no command {command}")


def main() -> None:
    state_file, journal, *arguments = sys.argv[1:]
    if arguments[0] != "--account":
        raise SystemExit("each call starts with --account NAME")
    lock = Path(state_file).with_suffix(".lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # the tool makes some calls at the same time; the lock ends with this process
    try:
        result = {"output_state": "ok"} | FakeNnGdocs(Path(state_file), Path(journal)).run(arguments[2], arguments[3:])
    except NnGdocsError as failure:
        state = str(failure)
        result = {"output_state": state, "changed": None if state == "error" else False, "reasons": [f"the planned failure: {state}"]}
    print(json.dumps(result))
    if result["output_state"] == "error":
        raise SystemExit(2)
    raise SystemExit(1 if result["output_state"] in ("not_found", "refused", "conflict", "partly_applied", "unfinished") else 0)


if __name__ == "__main__":
    main()
