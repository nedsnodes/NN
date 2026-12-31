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

LEFT_OUT = Path(__file__).parents[1] / "least_useful_lines_cut_left_out.json"  # the real list
NOW = datetime(2026, 12, 30, 20, tzinfo=UTC)
STATES = {0: ["cut", "nothing_cut", "planned", "reported"], 1: ["refused"], 2: ["error"]}
CUTTER, CHECKER = "least-useful-lines-cut", "least-useful-lines-check"  # the kinds of the two readers' setups
JOB_WRITER, WORKER, JUDGE, SORTER = (f"least-useful-lines-{step}" for step in ("jobs", "worker", "judge", "sort"))  # those of the test of each cut
ANSWER_LISTS = {CUTTER: "cuts", CHECKER: "cuts", JOB_WRITER: "jobs", WORKER: "answers", JUDGE: "verdicts", SORTER: "cuts"}
FILLER_WORDS = "naps over there until noon"  # they stand in every page
LOOKS = ["old", "wet", "calm", "loud", "slow", "shy", "bold", "pale", "round", "tired", "happy", "grey"]
ANIMALS = ["seal", "otter", "gull", "crab", "whale", "heron", "newt", "swan", "toad", "goose", "stork", "mole"]
HISTORY_UNREAD = "the doc's history couldn't be read"  # then nn-gdocs gives no time of the last change either
ACCOUNTS_UNREAD = "the list of our agent accounts couldn't be read"
READER_FAILS = {"output_state": "error", "reasons": ["the program did not answer"]}
NO_CUTS_FIELD = {"output_state": "answered", "answer": {"output_state": "answered"}, "result": "It looks fine.", "cost_usd": 0.1, "wall_s": 1}


def fillers(name, count):
    """Sentences of ten words that all differ, also from page to page, and hold no fact that code looks for."""
    return [f"The {LOOKS[n // 12]} {ANIMALS[n % 12]} of {name} naps over there until noon." for n in range(count)]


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
    text: str  # without the open suggestions; shown() has them
    owner: str | None
    folder: str
    header: str | None
    changed_at: datetime
    revision: int = 1
    comments: list[str] = field(default_factory=list)  # the words that each open comment quotes: those it was made on, also if they were changed since
    googles_code: list[str] = field(default_factory=list)  # lines that are in code blocks of Google Docs
    gives_time: bool = True  # check_cold_read says when the page was last changed
    user_changed_at: datetime | None = None
    unread: str | None = None  # HISTORY_UNREAD or ACCOUNTS_UNREAD: why check_cold_read can't say who changed the page
    check_fails: bool = False  # the call of check_cold_read fails
    refuses: str | None = None  # nn-gdocs refuses a change of these words
    suggested: dict[str, tuple[str, str]] = field(default_factory=dict)  # the old and the new words of each suggestion that was ever made, by ID
    open: list[str] = field(default_factory=list)  # the IDs of those that nobody has accepted or rejected
    unclear_write: str | None = None  # "written" or "not written": nn-gdocs then exits 2, whatever it did

    @property
    def doc_id(self):
        return f"ID-{self.title}"

    def shown(self, marks=False):
        """The page as agents read it: with the open suggestions, which marks shows as such."""
        text = self.text
        for old, new in (self.suggested[one] for one in self.open):
            assert text.count(old) == 1, "no words that these tests suggest to cut stand twice"
            line_break = "\n" if old.endswith("\n") else ""  # the real one puts it behind the mark
            marked = f"[-SUGGESTED_DEL:{old.removesuffix(line_break)}]{line_break}" + (f"[+SUGGESTED_INS:{new}]" if new else "")
            text = text.replace(old, marked if marks else new)
        return text

    def suggest(self, old, new):
        name = f"suggest.{self.title}.{len(self.suggested)}"
        self.suggested[name] = (old, new)
        self.open.append(name)
        return name

    def settle(self, now, *rejected):
        """The user rejects the open suggestions that take out these words, and accepts the others."""
        for one in self.open:
            old, new = self.suggested[one]
            if not any(words in old for words in rejected):
                self.text = self.text.replace(old, new)
        self.open, self.revision, self.changed_at, self.user_changed_at = [], self.revision + 1, now, now

    def change(self, now, text):
        """Somebody else changes the page."""
        self.text, self.revision, self.changed_at = text, self.revision + 1, now


@dataclass
class Trial:
    """What the test of a cut gives. left_out_by is the kind of the step whose answer leaves the cut out."""

    verdict: str = "met"
    ordinary: str = "yes"
    harm: str | None = "wrong"
    left_out_by: str | None = None
    job: str | None = None  # this and the next two are set when the job writer writes the job
    point: str | None = None
    answer: str | None = None

    def write_job(self, number):
        self.job = f"Somebody asks you what comes after step {number} of the dance."
        self.point, self.answer = f"The agent looks up step {number} first.", f"I would guess what follows {number} and say so."


def cut(*old, new=None, reason="anyway", quote=None, copy=1):
    """What the first reader answers: old holds the units. copy says which one it means if they stand on the page more than once."""
    return {"old": old, "joined": new, "reason": reason, "quote": quote, "copy": copy}


def with_nth_replaced(text, old, new, nth):
    parts = text.split(old)
    return old.join(parts[:nth]) + new + old.join(parts[nth:])


class World:
    """cuts has what the first reader wants to cut, by page. The second one calls each cut needless, unless verdicts has another answer for some of its
    old words, or None if it leaves the cut out. trials has the test of each cut, by page and by words of the cut; for any other cut the job writer
    answers that no job needs it. failures has what a reader gives instead, by page and kind: a record, a function that spoils its list, or a list of
    these for its first starts."""

    def __init__(self, folder: Path, capsys):
        self.capsys, self.home, self.repo, self.now = capsys, folder / "home", folder / "repo", NOW
        self.folder = self.home / ".local/state/nn-agents/prose_review_system_manager/least_useful_lines_cut"
        self.folder.mkdir(parents=True)
        self.passes, self.cut_lines = self.folder / "passes.jsonl", self.folder / "cut_lines.jsonl"
        agents = ["red_manager", "blue_manager", "pinfo_manager", "agent_systems_manager"]
        (self.home / ".config/nn-agents").mkdir(parents=True)
        (self.home / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"agents": {agent: {} for agent in agents}}))
        self.left_out([*json.loads(LEFT_OUT.read_text(encoding="utf-8")), "left_out_walrus__runbook"])
        self.pages: dict[str, Page] = {}
        self.cuts: dict[str, list[dict]] = {}
        self.verdicts: dict[str, dict | None] = {}
        self.trials: dict[str, dict[str, Trial]] = {}
        self.jobs_written = 0
        self.failures: dict[tuple[str, str], object] = {}
        self.while_checking: dict[str, Callable[[], object]] = {}  # what happens while the second reader has a page's cuts
        self.starts: list[tuple[str, str]] = []  # the page and the kind of each start of a reader
        self.given: list[tuple[str, str]] = []  # the kind of each start, and all that the reader got
        self.not_offered: list[str] = []  # units that a reader was to cut, but that had no ID in its brief
        self.applied: list[tuple[str, dict]] = []  # the page and the options of each doc_change_list_apply
        self.messages: list[tuple[str, str]] = []  # those that arrived in the last run
        self.send_fails = False
        self.lock = threading.RLock()

    def left_out(self, titles):
        file = self.repo / "src/nn/pinfo/prose_review/least_useful_lines_cut/least_useful_lines_cut_left_out.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(titles))

    def add_page(self, title, *lines, sentences=112, owner="red_manager", folder="herd/docs", has_header=True, minutes_ago=120, tag="#live", **more):
        """A page of more than 1,000 words, unless sentences says fewer. The lines stand in its middle."""
        header = f"Parent: [[herd__AA]] · {tag}\nRead to change: [[herd__HLD]]" if has_header else None
        filler = paragraphs(fillers(title.replace("_", ""), sentences))
        half = len(filler) // 2
        body = ["## The first part", *filler[:half], "## The middle part", *lines, "## The last part", *filler[half:]]
        text = "\n".join([*([header, "", ""] if header else []), *body]) + "\n"
        self.pages[title] = Page(title, text, owner, folder, header, self.now - timedelta(minutes=minutes_ago), **more)
        return self.pages[title]

    def add_words(self, title, words, *sentences):
        """New sentences, together this many words, in a paragraph of their own at the end of the page."""
        page = self.pages[title]
        count = words - sum(len(sentence.split()) for sentence in sentences)
        assert count % 10 == 0
        new = [sentence for sentence in fillers(title.replace("_", ""), 144) if sentence not in page.text][: count // 10]
        assert len(new) == count // 10
        page.change(self.now, f"{page.text}{' '.join([*new[:2], *sentences, *new[2:]])}\n")

    def add_share(self, title, percent, *sentences, already=0):
        """As add_words, with as many words as it takes for the new ones, with those already there, to be about this share of the page's words."""
        words = len(self.pages[title].shown().split())
        self.add_words(title, round((percent * words - 100 * already) / (100 - percent) / 10) * 10, *sentences)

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
        text = page.shown(marks)
        if options.get("--format") == "text":
            return subprocess.CompletedProcess(cmd, 0, text, f"nn-gdocs: '{page.title}' is the doc {page.doc_id}\n")
        answer = {"output_state": "ok", "document_id": page.doc_id, "title": page.title, "tab_id": "t.0", "revision_id": f"R{page.revision}"}
        code_blocks = [[text.index(f"{line}\n"), text.index(f"{line}\n") + len(line) + 1] for line in page.googles_code]
        answer |= {"header_before_first_hr": page.header, "text": text, "owner": page.owner, "owner_from": "drive", "code_blocks": code_blocks}
        answer["how_to_change"] = f"#{'suggest' if '#suggest' in (page.header or '') else 'edit'} doc: only the user changes the #edit or #suggest tag."
        comments = [
            {"commentId": f"doco.{number}", "anchorId": f"kix.{number}", "headPost": {"content": "Is this right?"}, "replies": [], "status": "OPEN"}
            | {"plainTextQuote": html.escape(words), "text_gone": False}
            for number, words in enumerate(page.comments)
        ]
        parts = [(one, kind, words) for one in page.open for kind, words in zip(("deletion", "insertion"), page.suggested[one], strict=True) if words]
        suggestions = [{"type": kind, "ids": [one], "text": words, "start": text.find(words)} for one, kind, words in parts] if marks else []
        threads = [{"suggestionId": one, "status": "OPEN", "headPost": {"postId": one}, "summaryText": "Delete: words"} for one in page.open]
        answer |= {} if marks else {"applied_suggestion_ids": page.open}
        return nn_gdocs_result(cmd, answer | {"suggestions": suggestions, "suggestion_threads": threads, "comments": comments})

    def check(self, cmd, page, options):
        if page.check_fails:
            return nn_gdocs_result(cmd, {"output_state": "error", "reasons": ["Google doesn't answer"]}, 2)
        times = {"text_changed_at": page.changed_at if page.gives_time else None, "user_changed_at": page.user_changed_at, "user_commented_at": None}
        unknown = {HISTORY_UNREAD: ["text_changed_at", "user_changed_at"], ACCOUNTS_UNREAD: ["user_changed_at"]}.get(page.unread, [])
        activity = {name: f"{time:%Y-%m-%dT%H:%M:%SZ}" if time and name not in unknown else None for name, time in times.items()}
        reasons = [f"{page.unread} (RuntimeError: 403)"] if page.unread and "--with_activity" in options else []
        answer = {"output_state": "changed", "doc_id": page.doc_id, "title": page.title, "revision_id": f"R{page.revision}", "reasons": reasons}
        return nn_gdocs_result(cmd, answer | ({"activity": activity} if "--with_activity" in options else {}), 1)

    def apply(self, cmd, page, changes, options):
        """As the real one: direct edits, but suggestions with --mode suggest, or without --mode on a page with #suggest in its header."""
        self.applied.append((page.title, options))
        assert "--expected-revision-id" in options, "the tool must say which revision its readers saw"
        dry_run = "--dry-run" in options
        answer = {"document_id": page.doc_id, "changed": False, "dry_run": dry_run, "warnings": []}
        if options["--expected-revision-id"] != f"R{page.revision}":
            reasons = ["The doc is no longer at the expected revision, so nothing was written."]
            return nn_gdocs_result(cmd, answer | {"output_state": "conflict", "reasons": reasons}, 1)
        mode = options.get("--mode", "auto")
        suggests = mode == "suggest" or (mode == "auto" and "#suggest" in (page.header or ""))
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
                rows.append(row | {"status": "would_apply" if dry_run else "applied"})
                given.append((change["find"], change["text"], wanted, rows[-1]))
        if given and not dry_run and page.unclear_write != "not written":
            for old, new, nth, row in given:
                if suggests:
                    row["suggestion_ids"] = [page.suggest(old, new)]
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
        with self.lock:
            if setup.kind in (JUDGE, SORTER):  # they don't see the page
                [title] = [title for title, trials in self.trials.items() if any(trial.job and trial.job in brief for trial in trials.values())]
            else:
                [title] = [title for title in self.pages if f" of {title.replace('_', '')} naps" in given]
            self.starts.append((title, setup.kind))
            self.given.append((setup.kind, given))
            failure = self.failures.get((title, setup.kind))
            if isinstance(failure, list):
                failure = failure.pop(0) if failure else None
        if isinstance(failure, dict):
            return failure
        if setup.kind == CHECKER:
            self.while_checking.get(title, lambda: None)()
        by_kind = {CUTTER: self.cut_answer, CHECKER: self.check_answer, JOB_WRITER: self.write_jobs}
        by_kind |= {WORKER: self.do_jobs, JUDGE: self.judge_jobs, SORTER: self.sort_cuts}
        with self.lock:
            answer = by_kind[setup.kind](title, brief)
        answer = {"output_state": "answered", ANSWER_LISTS[setup.kind]: failure(answer) if callable(failure) else answer}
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

    def cuts_in(self, title, brief):
        """The number and the old words of each cut in the brief, which also explains the form of a cut with an example."""
        on_page = " ".join(self.pages[title].shown().split())
        found = [(int(number), " ".join(old.split())) for number, old in re.findall(r"<<CUT (\d+): (.*?) ?=>>", brief, re.DOTALL)]
        return [(number, old) for number, old in found if old in on_page]

    def check_answer(self, title, brief):
        answer = []
        for number, old in self.cuts_in(title, brief):
            verdict = next((verdict for words, verdict in self.verdicts.items() if words in old), {"verdict": "needless", "quote": None})
            if verdict:
                answer.append({"cut": number, **verdict})
        return answer

    def trial_of(self, title, old):
        return next((trial for words, trial in self.trials.get(title, {}).items() if words in old), None)

    def write_jobs(self, title, brief):
        answer = []
        for number, old in self.cuts_in(title, brief):
            trial = self.trial_of(title, old)
            if not trial:
                answer.append({"cut": number, "job": None, "point": None})
            elif trial.left_out_by != JOB_WRITER:
                self.jobs_written += 1
                trial.write_job(100 + self.jobs_written)
                answer.append({"cut": number, "job": trial.job, "point": trial.point})
        return answer

    def jobs_in(self, title, brief):
        """The number and the trial of each job in the brief."""
        parts = re.findall(r"\bJOB (\d+)\b(.*?)(?=\bJOB \d+\b|\Z)", brief, re.DOTALL)
        return [(int(number), trial) for number, text in parts for trial in self.trials[title].values() if trial.job and trial.job in text]

    def do_jobs(self, title, brief):
        return [{"job": number, "answer": trial.answer} for number, trial in self.jobs_in(title, brief) if trial.left_out_by != WORKER]

    def judge_jobs(self, title, brief):
        return [{"job": number, "verdict": trial.verdict} for number, trial in self.jobs_in(title, brief) if trial.left_out_by != JUDGE]

    def sort_cuts(self, title, brief):
        answer = []
        for number, old in self.cuts_in(title, brief):
            trial = self.trial_of(title, old)
            if trial.left_out_by != SORTER:
                answer.append({"cut": number, "ordinary": trial.ordinary} | ({"harm": trial.harm} if trial.harm else {}))
        return answer

    def send(self, owner, text):
        if self.send_fails:
            return "the agent is being handed over to a new session"
        self.messages.append((owner, text))
        return None

    def command(self, *argv):
        self.starts, self.given, self.not_offered, self.applied, self.messages = [], [], [], [], []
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
