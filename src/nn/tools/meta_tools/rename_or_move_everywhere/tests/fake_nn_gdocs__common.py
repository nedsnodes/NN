"""A fake nn-gdocs for the tests of rename_or_move_everywhere. It keeps its docs in a JSON file and answers as tools__contract, sections 1 to 8, says.

It answers from the process of the tests, because a new Python for each of the thousands of calls would take most of their time.
NnGdocsAnswers.write_program makes the program that the tool runs in its place: a bash script that sends its arguments and its stdin here, and prints the answer.
A tab is a list of runs, [TEXT, STATE, ADDRESS]: STATE is plain, deleted (pending deletion) or inserted (only suggested), and ADDRESS is a link's, or null.
Of the rules on links it has those that decide where a changed name leads: a new text that is the exact title of another doc leads to that doc,
and any other keeps the link of the words that it replaces, unless preserve_link is false.
A write also sets the doc's #last_edit, if its first tab has one, to the time LAST_EDIT.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import shlex
import socketserver
import threading
from itertools import groupby
from pathlib import Path
from typing import Any

Json = dict[str, Any]

GOOGLE_DOC = "application/vnd.google-apps.document"
LAST_EDIT = "2026-12-27T07:00Z"


class NnGdocsError(Exception):
    """The planned failure of a write."""


def option(arguments: list[str], name: str, default: str | None = None) -> str | None:
    return arguments[arguments.index(name) + 1] if name in arguments else default


def places(text: str, words: str) -> list[int]:
    found, start = [], text.find(words)
    while start >= 0:
        found.append(start)
        start = text.find(words, start + len(words))
    return found


class Tab:
    """A tab's characters. The text that a change can find leaves out what is only suggested, and has a zero byte for each character pending deletion."""

    def __init__(self, runs: list[Any]) -> None:
        self.letters = [(letter, state, address) for text, state, address in runs for letter in text]
        self.text = "".join(letter for letter, *_ in self.letters)
        self.findable = [index for index, (_, state, _) in enumerate(self.letters) if state != "inserted"]
        self.findable_text = "".join("\0" if self.letters[index][1] == "deleted" else self.text[index] for index in self.findable)

    def runs(self) -> list[Any]:
        return [["".join(letter for letter, *_ in run), *kind] for kind, run in groupby(self.letters, key=lambda letter: letter[1:])]

    def changeable(self, words: str) -> list[tuple[int, int]]:
        """Where a change finds these words: the first character and the one after the last."""
        return [(self.findable[at], self.findable[at + len(words) - 1] + 1) for at in places(self.findable_text, words)]

    def readings(self, words: str) -> set[tuple[int, int]]:
        """Where these words stand, in any letter case, with all pending suggestions accepted or all rejected."""
        found = set()
        for left_out in ("deleted", "inserted"):
            kept = [index for index, (_, state, _) in enumerate(self.letters) if state != left_out]
            text = "".join(self.text[index] for index in kept).lower()
            found |= {(kept[at], kept[at + len(words) - 1] + 1) for at in places(text, words.lower())}
        return found

    def pending(self, start: int, end: int) -> bool:
        return any(state != "plain" for _, state, _ in self.letters[max(0, start - 1) : end + 1])

    def link(self, start: int, end: int) -> str | None:
        addresses = {address for *_, address in self.letters[start:end]}
        address = addresses.pop() if len(addresses) == 1 else None
        return None if address and address.startswith("#") else address  # a place in the same doc

    def paragraph(self, start: int) -> tuple[int, str]:
        first = self.text.rfind("\n", 0, start) + 1
        return first, self.text[first:].split("\n", 1)[0]


class FakeNnGdocs:
    def __init__(self, state_file: Path, journal: Path, stdin: str) -> None:
        self.state_file, self.journal, self.stdin = state_file, journal, stdin
        self.state: Json = json.loads(state_file.read_text())

    def save(self) -> None:
        self.state_file.write_text(json.dumps(self.state))

    def write(self, target: str, words: list[list[str]], change: Any) -> bool:
        """Make one write, note what the journal held just before it, and say whether nn-gdocs could check it.

        The write numbered fail_at fails once, as fail_as says, after or before the change.
        """
        journal = self.journal.read_text() if self.journal.exists() else ""
        self.state["writes"].append({"target": target, "words": words, "journal": journal})
        fails = len(self.state["writes"]) == self.state["fail_at"]
        if not fails or self.state["fail_after_the_change"]:
            change()
        self.save()
        if fails and self.state["fail_as"] != "unverified":
            raise NnGdocsError(self.state["fail_as"])
        return not fails

    def url(self, doc_id: str) -> str:
        return f"https://docs.google.com/document/d/{doc_id}/edit"

    def revision(self, doc: Json) -> str:
        """Another one whenever the doc holds something else."""
        return hashlib.sha256(json.dumps(doc["tabs"]).encode()).hexdigest()[:20]

    def stamp(self, doc: Json, tab_id: str, runs: list[Any]) -> None:
        """Put the text of a tab in place, and the time of this edit into the header."""
        doc["tabs"][tab_id] = runs
        first = next(iter(doc["tabs"]))
        doc["tabs"][first] = [[re.sub(r"(?<=#last_edit: )(pending|[\d-]+(T[\d:]+Z)?)", LAST_EDIT, run[0]), *run[1:]] for run in doc["tabs"][first]]

    def list_folder(self) -> Json:
        return {
            "files": [{"id": doc_id, "name": doc["title"], "folder": doc["folder"], "mimeType": doc["mime_type"]} for doc_id, doc in self.state["docs"].items()]
        }

    def rename(self, doc_id: str, arguments: list[str]) -> Json:
        if "--titles_only" not in arguments:
            raise SystemExit("without --titles_only, a rename also changes the words of links")
        doc = self.state["docs"].get(doc_id) or self.state["folders"].get(doc_id)
        if doc is None:
            return {"output_state": "not_found", "changed": False, "document_id": doc_id, "reasons": ["not there"]}
        old, title, expected = doc["title"], option(arguments, "--title"), option(arguments, "--expect-title")
        if old not in (title, expected or old):
            return {"output_state": "refused", "changed": False, "document_id": doc_id, "title": old, "reasons": [f"the title is {old}, not {expected}"]}
        dry_run = "--dry-run" in arguments
        if old != title and not dry_run:
            self.write(doc_id, [[old, str(title)]], lambda: doc.update(title=title))
        state = "would_rename" if dry_run else "renamed"
        return {"output_state": state, "changed": old != title, "dry_run": dry_run, "document_id": doc_id, "title": title, "reasons": [], "warnings": []}

    def docs_text_find(self, arguments: list[str]) -> Json:
        texts = arguments[arguments.index("--") + 1 :]
        docs = []
        for doc_id, doc in self.state["docs"].items():
            if doc["mime_type"] != GOOGLE_DOC or "archived" in doc["folder"].split("/"):
                continue
            mode = "SUGGEST" if doc["suggest"] and option(arguments, "--mode", "auto") == "auto" else "EDIT"
            title_matches = [t for t in texts if t.lower() in doc["title"].lower()]
            hits, link_hits, exported = [], [], False
            for tab_id, runs in doc["tabs"].items():
                tab = Tab(runs)
                found = self.hits(tab_id, tab, mode, texts)
                exported = exported or any(state != "inserted" for hit in found for _, state, _ in tab.letters[hit[0] : hit[1]])
                hits += [hit for *_, hit in found]
                link_hits += [
                    {"tab_id": tab_id, "words": words, "address": address, "occurrence": 1 if state == "plain" else None}
                    for words, state, address in runs
                    if address and any(t.lower() in address.lower() for t in texts)
                ]
            if title_matches or exported or link_hits:
                fields = {"document_id": doc_id, "title": doc["title"], "url": self.url(doc_id), "revision_id": self.revision(doc), "write_mode": mode}
                docs.append(fields | {"title_matches": title_matches, "hits": hits, "link_hits": link_hits})
        return {"output_state": "found" if docs else "not_found", "docs": docs, "reasons": [] if docs else ["nothing found"], "warnings": []}

    def hits(self, tab_id: str, tab: Tab, mode: str, texts: list[str]) -> list[tuple[int, int, Json]]:
        hits = []
        for start, end in sorted(set().union(*(tab.readings(words) for words in texts))):
            words = tab.text[start:end]
            if words in self.state["not_found_by_search"]:
                continue
            same = tab.changeable(words)
            first, paragraph = tab.paragraph(start)
            hit = {
                "text": words,
                "tab_id": tab_id,
                "paragraph": paragraph,
                "start_in_paragraph": start - first,
                "link": tab.link(start, end),
                "holds_link": any(address for *_, address in tab.letters[start:end]),
                "write_mode": mode,
                "occurrence": same.index((start, end)) + 1 if (start, end) in same else None,
                "overlaps_pending_suggestion": tab.pending(start, end),
                "beside_suggestion": tab.pending(start, end),
            }
            hits.append((start, end, hit))
        return hits

    def address(self, doc_id: str, tab: Tab, start: int, end: int, change: Json) -> str | None:
        """Where the new text leads."""
        new = change["text"]
        beside = (tab.text[start - 1 : start], tab.text[end : end + 1])
        alone = not re.match(r"[\w/\\.#$@=~-]", beside[0]) and not re.match(r"[\w/\\(=-]", beside[1])
        named = [other_id for other_id, other in self.state["docs"].items() if other["title"] == new and other["mime_type"] == GOOGLE_DOC]
        if alone and "_" in new and len(named) == 1 and named != [doc_id]:
            return self.url(named[0])
        return tab.link(start, end) if change.get("preserve_link", True) else None

    def doc_change_list_apply(self, doc_id: str, arguments: list[str]) -> Json:
        doc = self.state["docs"][doc_id]
        if doc_id in self.state["changed_before_a_write"]:  # by somebody else, after the search
            doc["tabs"]["t.0"] = [[self.state["changed_before_a_write"].pop(doc_id), "plain", None]]
            self.save()
        if option(arguments, "--mode") != "edit":
            raise SystemExit("the fake nn-gdocs makes no suggestions")
        if option(arguments, "--expected-revision-id", self.revision(doc)) != self.revision(doc):
            return {"output_state": "conflict", "changed": False, "document_id": doc_id, "reasons": ["the doc has changed"]}
        tab_id = str(option(arguments, "--tab", next(iter(doc["tabs"]))))
        tab = Tab(doc["tabs"][tab_id])
        dry_run = "--dry-run" in arguments
        good = "would_apply" if dry_run else "applied"
        results: list[Json] = []
        planned: list[tuple[int, int, Json, Json]] = []
        for index, change in enumerate(json.loads(self.stdin)):
            at, number = tab.changeable(change["find"]), change.get("occurrence")
            result: Json = {"index": index, "op": change["op"], "status": good}
            results.append(result)
            if not at or (number or 1) > len(at):
                result["status"] = "not_found"
                continue
            start, end = at[(number or 1) - 1]
            if index in self.state["refused_changes"].get(doc_id, []):
                result["status"] = "invalid"
            elif number is None and len(at) > 1:
                result["status"] = "ambiguous"
            elif tab.pending(start, end):
                result["status"] = "overlaps_pending_suggestion"
            elif any(start < other_end and other_start < end for other_start, other_end, *_ in planned):
                result["status"] = "overlaps_other_change"
            else:
                planned.append((start, end, change, result))
        words = [[tab.text[start:end], change["text"]] for start, end, change, _ in planned]
        new_letters = [[(letter, "plain", self.address(doc_id, tab, start, end, change)) for letter in change["text"]] for start, end, change, _ in planned]
        for (start, end, *_), new in sorted(zip(planned, new_letters, strict=True), key=lambda one: -one[0][0]):
            tab.letters[start:end] = new
        after = Tab(tab.runs())
        for start, _, change, result in planned:
            moved = sum(len(other["text"]) - (other_end - other_start) for other_start, other_end, other, _ in planned if other_start < start)
            result["paragraph"] = after.paragraph(start + moved)[1]
        changed = after.runs() != Tab(doc["tabs"][tab_id]).runs()
        if changed and not dry_run and not self.write(doc_id, words, lambda: self.stamp(doc, tab_id, after.runs())):
            for *_, result in planned:
                result["status"] = "unverified"
        statuses = {result["status"] for result in results}
        state = good if statuses <= {good} else "partly_applied" if statuses & {good, "unverified"} else "refused"
        fields = {"output_state": state, "changed": changed, "dry_run": dry_run, "document_id": doc_id, "write_mode": "EDIT", "revision_id": self.revision(doc)}
        return fields | {"changes": results, "reasons": [r["status"] for r in results if r["status"] != good], "warnings": []}

    def run(self, command: str, arguments: list[str]) -> Json:
        if command == "list-folder":
            return self.list_folder()
        if command == "rename":
            return self.rename(arguments[0], arguments[1:])
        if command == "docs_text_find":
            return self.docs_text_find(arguments)
        if command != "doc_change_list_apply":
            raise AssertionError(f"the fake nn-gdocs has no command {command}")
        if arguments[0] not in self.state["docs"]:
            return {"output_state": "not_found", "reasons": ["no such doc"]}
        return self.doc_change_list_apply(arguments[0], arguments[1:])


PROGRAM = """#!/bin/bash
exec 3<>/dev/tcp/127.0.0.1/{port} || exit 2
input=
if [[ " $* " == *" --changes - "* ]]; then IFS= read -r -d '' input; fi
printf '%s\\0' $(($# + 3)) {state_file} {journal} "$@" "$input" >&3
IFS= read -r code <&3 || exit 2
IFS= read -r -d '' answer <&3
printf '%s' "$answer"
exit "$code"
"""


def answer(state_file: Path, journal: Path, arguments: list[str], stdin: str) -> tuple[int, Json]:
    """The exit code and the JSON of one call."""
    assert arguments[0] == "--account", "each call starts with --account NAME"
    with state_file.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # the tool makes some calls at the same time
        try:
            fake = FakeNnGdocs(state_file, journal, stdin)
            if arguments[1] not in fake.state["accounts"]:
                fake.state["accounts"].append(arguments[1])
                fake.save()
            result = {"output_state": "ok"} | fake.run(arguments[2], arguments[3:])
        except NnGdocsError as failure:
            state = str(failure)
            result = {"output_state": state, "changed": None if state == "error" else False, "reasons": [f"the planned failure: {state}"]}
    codes = {"error": 2, "not_found": 1, "refused": 1, "conflict": 1, "partly_applied": 1}
    return codes.get(result["output_state"], 0), result


class _Call(socketserver.StreamRequestHandler):
    def _word(self) -> str:
        word = bytearray()
        while (letter := self.rfile.read(1)) != b"\0":
            assert letter, "the call ended too early"
            word += letter
        return word.decode()

    def handle(self) -> None:
        state_file, journal, *arguments, stdin = [self._word() for _ in range(int(self._word()))]
        code, result = answer(Path(state_file), Path(journal), arguments, stdin)
        self.wfile.write(f"{code}\n{json.dumps(result)}\n".encode())


class NnGdocsAnswers(socketserver.ThreadingTCPServer):
    """Answers the calls of all trials, from threads of this process, until it is closed."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Call)
        self.thread = threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05})
        self.thread.start()

    def close(self) -> None:
        self.shutdown()
        self.server_close()
        self.thread.join()

    def write_program(self, path: Path, state_file: Path, journal: Path) -> None:
        port = self.server_address[1]
        path.write_text(PROGRAM.format(port=port, state_file=shlex.quote(str(state_file)), journal=shlex.quote(str(journal))))
        path.chmod(0o755)
