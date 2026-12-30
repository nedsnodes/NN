"""Runs least_useful_lines_cut with fakes, as prose_review__contract, section 9, says. The fake nn-gdocs really changes the text of its pages."""

import html
import json
import re
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.pinfo.prose_review.least_useful_lines_cut.least_useful_lines_cut import main
from nn.pinfo.prose_review.tests.live_glossary__common import nn_gdocs_result

NOW = datetime(2026, 12, 30, 20, tzinfo=UTC)
STATES = {0: ["cut", "nothing_cut", "planned", "reported"], 1: ["refused"], 2: ["error"]}
CUTTER, CHECKER = "least-useful-lines-cut", "least-useful-lines-check"  # the kinds of the two readers' setups
LOOKS = ["old", "wet", "calm", "loud", "slow", "shy", "bold", "pale", "round", "tired", "happy", "grey"]
ANIMALS = ["seal", "otter", "gull", "crab", "whale", "heron", "newt", "swan", "toad", "goose", "stork", "mole"]
READER_FAILS = {"output_state": "error", "reasons": ["the program did not answer"]}
NO_CUTS_FIELD = {"output_state": "answered", "answer": {"output_state": "answered"}, "result": "It looks fine.", "cost_usd": 0.1, "wall_s": 1}


def fillers(name, count, start=0):
    """Sentences of ten words that all differ, also from page to page, and hold no fact that code looks for."""
    return [f"The {LOOKS[n // 12]} {ANIMALS[n % 12]} of {name} naps there until noon." for n in range(start, start + count)]


def paragraphs(sentences, size=8):
    return [" ".join(sentences[n : n + size]) for n in range(0, len(sentences), size)]


def shape(text):
    """The words of each line, without empty lines: how much white space a cut leaves isn't promised."""
    return [line.split() for line in text.splitlines() if line.strip()]


def without(text, *cuts):
    """The text without these words. A pair is old words and what stands there now."""
    for cut in cuts:
        old, new = cut if isinstance(cut, tuple) else (cut, "")
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


@dataclass
class Page:
    title: str
    text: str  # without the pending suggestions
    owner: str | None
    folder: str
    header: str | None
    changed_at: datetime
    is_suggest: bool = False
    revision: int = 1
    pending: list[tuple[str, str]] = field(default_factory=list)  # old and new words of each suggestion
    comments: list[str] = field(default_factory=list)  # the words that each open comment quotes: those it was made on, also if they were changed since
    googles_code: list[str] = field(default_factory=list)  # lines that are in code blocks of Google Docs
    gives_time: bool = True  # check_cold_read says when the page was last changed
    refuses: str | None = None  # nn-gdocs refuses a change of these words
    unclear_write: str | None = None  # "written" or "not written": nn-gdocs then exits 2, whatever it did

    @property
    def doc_id(self):
        return f"ID-{self.title}"

    def shown(self, marks=False):
        text = self.text
        for old, new in self.pending:
            marked = f"[-SUGGESTED_DEL:{old}]" + (f"[+SUGGESTED_INS:{new}]" if new else "")
            text = text.replace(old, marked if marks else new, 1)
        return text

    def change(self, now, text):
        """Somebody else changes the page."""
        self.text, self.revision, self.changed_at = text, self.revision + 1, now

    def reject(self, now, words):
        """The owner rejects the suggestion that takes out these words."""
        [suggestion] = [one for one in self.pending if words in one[0]]
        self.pending.remove(suggestion)
        self.revision, self.changed_at = self.revision + 1, now


def cut(*old, new=None, reason="anyway", quote=None, copy=1):
    """What the first reader answers: old holds the units. copy says which one it means if they stand on the page more than once."""
    return {"old": old, "joined": new, "reason": reason, "quote": quote, "copy": copy}


def with_nth_replaced(text, old, new, nth):
    parts = text.split(old)
    return old.join(parts[:nth]) + new + old.join(parts[nth:])


class World:
    """cuts has what the first reader wants to cut, by page. The second one calls each cut needless, unless verdicts has another answer for some of its
    old words, or None if it leaves the cut out. failures has what a reader gives instead, by page and kind."""

    def __init__(self, folder: Path, capsys):
        self.capsys, self.home, self.repo, self.now = capsys, folder / "home", folder / "repo", NOW
        self.folder = self.home / ".local/state/nn-agents/prose_review_system_manager/least_useful_lines_cut"
        self.folder.mkdir(parents=True)
        self.passes, self.cut_lines = self.folder / "passes.jsonl", self.folder / "cut_lines.jsonl"
        agents = ["red_manager", "blue_manager", "pinfo_manager", "agent_systems_manager"]
        (self.home / ".config/nn-agents").mkdir(parents=True)
        (self.home / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"agents": {agent: {} for agent in agents}}))
        self.left_out(["left_out_walrus__runbook"])
        self.pages: dict[str, Page] = {}
        self.cuts: dict[str, list[dict]] = {}
        self.verdicts: dict[str, dict | None] = {}
        self.failures: dict[tuple[str, str], dict] = {}
        self.while_checking: dict[str, Callable[[], object]] = {}  # what happens while the second reader has a page's cuts
        self.starts: list[tuple[str, str]] = []  # the page and the kind of each start of a reader
        self.not_offered: list[str] = []  # units that a reader was to cut, but that had no ID in its brief
        self.applied: list[tuple[str, dict]] = []  # the page and the options of each doc_change_list_apply
        self.messages: list[tuple[str, str]] = []  # those that arrived in the last run
        self.send_fails = False
        self.lock = threading.RLock()

    def left_out(self, titles):
        file = self.repo / "src/nn/pinfo/prose_review/least_useful_lines_cut/least_useful_lines_cut_left_out.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(titles))

    def add_page(
        self, title, *lines, sentences=112, owner="red_manager", is_suggest=False, folder="herd/docs", has_header=True, minutes_ago=120, tag="#live", **more
    ):
        """A page of more than 1,000 words, unless sentences says fewer. The lines stand in its middle."""
        header = f"Parent: [[herd__AA]] · {tag}{' · #suggest' if is_suggest else ''}\nRead to change: [[herd__HLD]]" if has_header else None
        filler = paragraphs(fillers(title.replace("_", ""), sentences))
        half = len(filler) // 2
        body = ["## The first part", *filler[:half], "## The middle part", *lines, "## The last part", *filler[half:]]
        text = "\n".join([*([header, "", ""] if header else []), *body]) + "\n"
        self.pages[title] = Page(title, text, owner, folder, header, self.now - timedelta(minutes=minutes_ago), is_suggest, **more)
        return self.pages[title]

    def add_words(self, title, words, *sentences):
        """New sentences, together this many words, in a paragraph of their own at the end of the page."""
        page = self.pages[title]
        count = words - sum(len(sentence.split()) for sentence in sentences)
        assert count % 10 == 0
        new = fillers(title.replace("_", ""), count // 10, start=130)
        page.change(self.now, f"{page.text}{' '.join([*new[:2], *sentences, *new[2:]])}\n")

    def find(self, doc):
        for page in self.pages.values():
            if doc in (page.title, page.doc_id) or f"/d/{page.doc_id}/" in f"{doc}/":
                return page
        return None

    def runner(self, cmd, **kwargs):
        words = [str(word) for word in cmd]
        assert words[0] == str(self.home / ".local/share/nn-gdocs-venv/bin/nn-gdocs") and words[1] == "--account"
        command, plain, options, rest = words[3], [], {}, iter(words[4:])
        for word in rest:
            if word.startswith("--"):
                name, is_joined, value = word.partition("=")
                is_flag = name in {"--dry-run", "--with_activity", "--with_text", "--drive_values", "--link_addresses", "--open_to_anyone"}
                options[name] = value if is_joined else True if is_flag else next(rest)
            else:
                plain.append(word)
        with self.lock:
            if command == "list-folder":
                files = [self.listed(page, "--drive_values" in options) for page in self.pages.values()]
                return nn_gdocs_result(cmd, {"output_state": "ok", "files": files, "folders": []})
            assert command in {"read", "check_cold_read", "doc_change_list_apply"}, f"not a call for this tool: {words}"
            changes = None
            if command == "doc_change_list_apply":
                file = options.get("--changes") or plain.pop()
                changes = json.loads(kwargs["input"] if file == "-" else Path(file).read_text(encoding="utf-8"))
                plain = plain or [changes[0]["doc"]]
            page = self.find(plain[0])
            if not page:
                return nn_gdocs_result(cmd, {"output_state": "not_found", "reasons": ["no Google Doc has that title"]}, 1)
            if changes is not None:
                return self.apply(cmd, page, changes, options)
            return self.read(cmd, page, options) if command == "read" else self.check(cmd, page, options)

    def listed(self, page, has_drive_values):
        file = {"id": page.doc_id, "name": page.title, "folder": page.folder, "mimeType": "application/vnd.google-apps.document"}
        file["modifiedTime"] = page.changed_at.isoformat()
        values = {"owner": page.owner, "owner_is_chosen": False, "last_full_review": None, "user_approval": None}
        return file | ({"drive_values": values} if has_drive_values else {})

    def read(self, cmd, page, options):
        marks = options.get("--pending_suggestions") == "mark"
        if options.get("--format") == "text":
            return subprocess.CompletedProcess(cmd, 0, page.shown(marks), f"nn-gdocs: '{page.title}' is the doc {page.doc_id}\n")
        answer = {"output_state": "ok", "document_id": page.doc_id, "title": page.title, "tab_id": "t.0", "revision_id": f"R{page.revision}"}
        text = page.shown(marks)
        code_blocks = [[text.index(f"{line}\n"), text.index(f"{line}\n") + len(line) + 1] for line in page.googles_code]
        answer |= {"header_before_first_hr": page.header, "text": text, "owner": page.owner, "owner_from": "drive", "code_blocks": code_blocks}
        answer["how_to_change"] = f"#{'suggest' if page.is_suggest else 'edit'} doc: only the user changes the #edit or #suggest tag."
        pending = [{"type": kind, "text": text} for one in page.pending for kind, text in zip(("deletion", "insertion"), one, strict=True) if text]
        comments = [
            {"commentId": f"doco.{number}", "anchorId": f"kix.{number}", "headPost": {"content": "Is this right?"}, "replies": [], "status": "OPEN"}
            | {"plainTextQuote": html.escape(words), "text_gone": False}
            for number, words in enumerate(page.comments)
        ]
        return nn_gdocs_result(cmd, answer | {"suggestions": pending if marks else [], "comments": comments})

    def check(self, cmd, page, options):
        activity = {"text_changed_at": page.changed_at.isoformat() if page.gives_time else None, "user_changed_at": None, "user_commented_at": None}
        answer = {"output_state": "changed", "doc_id": page.doc_id, "title": page.title, "revision_id": f"R{page.revision}", "reasons": []}
        return nn_gdocs_result(cmd, answer | ({"activity": activity} if "--with_activity" in options else {}), 1)

    def apply(self, cmd, page, changes, options):
        """As the real one: direct edits, but suggestions on a #suggest page, unless --mode says otherwise."""
        self.applied.append((page.title, options))
        assert "--expected-revision-id" in options, "the tool must say which revision its readers saw"
        dry_run = "--dry-run" in options
        answer = {"document_id": page.doc_id, "changed": False, "dry_run": dry_run, "warnings": []}
        if options["--expected-revision-id"] != f"R{page.revision}":
            reasons = ["The doc is no longer at the expected revision, so nothing was written."]
            return nn_gdocs_result(cmd, answer | {"output_state": "conflict", "reasons": reasons}, 1)
        mode = options.get("--mode", "auto")
        suggests = mode == "suggest" or (mode == "auto" and page.is_suggest)
        before, given, rows = page.shown(), [], []
        for index, change in enumerate(changes):
            assert change["op"] == "replace", "a cut only takes words out or puts fewer in their place"
            places, wanted = before.count(change["find"]), change.get("occurrence", 1)
            row = {"index": index, "op": "replace"}
            if page.refuses and page.refuses in change["find"]:
                rows.append(row | {"status": "overlaps_pending_suggestion", "reason": "the find text touches a pending suggestion"})
            elif places < wanted or (places > 1 and "occurrence" not in change):
                rows.append(row | {"status": "ambiguous" if places else "not_found", "reason": f"the find text is there {places} times"})
            else:
                given.append((change["find"], change["text"], wanted))
                rows.append(row | {"status": "would_apply" if dry_run else "applied"} | ({"suggestion_ids": [f"suggest.{index}"]} if suggests else {}))
        if given and not dry_run and page.unclear_write != "not written":
            for old, new, nth in given:
                if suggests:
                    assert before.count(old) == 1, "no unit of a #suggest page in these tests stands twice"
                    page.pending.append((old, new))
                else:
                    page.text = with_nth_replaced(page.text, old, new, nth)
            page.revision, page.changed_at = page.revision + 1, self.now
        if page.unclear_write and not dry_run:
            return nn_gdocs_result(cmd, {"output_state": "error", "reasons": ["Google gave no clear answer, so the changes may have landed."]}, 2)
        state = "applied" if len(given) == len(changes) else "partly_applied" if given else "refused"
        reasons = [f"change {row['index']} (replace): {row['status']}: {row['reason']}" for row in rows if "reason" in row]
        answer |= {"output_state": state, "changed": bool(given), "write_mode": "SUGGEST" if suggests else "EDIT", "revision_id": f"R{page.revision}"}
        return nn_gdocs_result(cmd, answer | {"changes": rows, "reasons": reasons}, int(state != "applied"))

    def job_runner(self, setup, pack, brief, *, cwd, pack_dir):
        given = f"{pack.text}\n{brief}"
        [title] = [title for title in self.pages if f" of {title.replace('_', '')} naps" in given]
        with self.lock:
            self.starts.append((title, setup.kind))
        if (title, setup.kind) in self.failures:
            return self.failures[title, setup.kind]
        if setup.kind == CUTTER:
            answer = self.cut_answer(title, brief)
        else:
            assert setup.kind == CHECKER
            self.while_checking.get(title, lambda: None)()
            answer = self.check_answer(brief)
        answer = {"output_state": "answered", "cuts": answer}
        return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "cost_usd": 0.1, "wall_s": 1}

    def cut_answer(self, title, brief):
        answer = []
        for one in self.cuts.get(title, []):
            found = [re.findall(rf"\[(s\d+)\] (?:[-*] |\d+\. )?{re.escape(unit)}", brief)[one["copy"] - 1 :] for unit in one["old"]]
            if all(found):
                answer.append({"ids": [ids[0] for ids in found], **{name: one[name] for name in ("joined", "reason", "quote")}})
            else:
                self.not_offered += one["old"]
        return answer

    def check_answer(self, brief):
        answer = []
        for number, old in re.findall(r"<<CUT (\d+): (.*?) ?=>>", brief, re.DOTALL):
            verdict = next((verdict for words, verdict in self.verdicts.items() if words in old), {"verdict": "needless", "quote": None})
            if verdict:
                answer.append({"cut": int(number), **verdict})
        return answer

    def send(self, owner, text):
        if self.send_fails:
            return "the agent is being handed over to a new session"
        self.messages.append((owner, text))
        return None

    def command(self, *argv):
        self.starts, self.not_offered, self.applied, self.messages = [], [], [], []
        fakes = {"now": lambda: self.now, "runner": self.runner, "job_runner": self.job_runner, "send": self.send}
        code = main(list(argv), home=self.home, repo=self.repo, **fakes)
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        assert result["output_state"] in STATES[code] and (code != 2 or result["reasons"]), result
        return code, result

    def run_later(self, hours=2):
        """A run so many hours after everything that happened before."""
        self.now += timedelta(hours=hours)
        return self.command("run")

    def lines(self, file):
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []

    def cut_words(self, title):
        """The old words of each cut of the page that cut_lines.jsonl has."""
        return [" ".join(line["cut"].split()) for line in self.lines(self.cut_lines) if line["page"] == title]
