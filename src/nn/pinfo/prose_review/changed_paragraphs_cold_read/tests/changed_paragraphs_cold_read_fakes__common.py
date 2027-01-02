"""Runs changed_paragraphs_cold_read with a fake job_runner and a temporary home, as prose_review__contract, section 5, says."""

import io
import json
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nn.pinfo.prose_review.changed_paragraphs_cold_read.changed_paragraphs_cold_read import main
from nn.pinfo.prose_review.tests.finding_repeats__common import JUDGE, join_problems
from nn.pinfo.prose_review.tests.live_glossary__common import GLOSSARY_CALL, LINKS_AND_MARKS, REPO, live_glossary, nn_gdocs_result

STATES = {0: ["clean", "exempt", "current"], 1: ["findings_listed", "whole_read_due"], 2: ["error"]}
PLAN_FIELDS = {"output_state", "title", "model", "changed_paragraphs", "places", "readers", "page_reader", "glossary_conflict_check", "new_names"}
PLAN_FIELDS |= {"general_prompt_readers", "source_checker", "contract_promise_checker"}
FIELDS = PLAN_FIELDS | {"findings", "cost_usd", "cost_usd_by_reader", "wall_s"}
GAP = 3  # so many unchanged paragraphs between two places that the middle one is in neither
NAME_READER = "changed-paragraphs-new-names"  # the kind of its setup
PAGE_READER = "changed-paragraphs-page"
CONFLICT_CHECK = "glossary_conflict_check"
GENERAL_READER = "changed-paragraphs-general-prompt"
SOURCE_CHECKER = "changed-paragraphs-sources"
PROMISE_CHECKER = "changed-paragraphs-contract-promises"
KNOWN_NAMES = "my_big_lion, __init__, zebra_edit, walrus_manager and walrus_glossary"  # those in the texts of the tests that aren't about new names
NO_ANSWER = {"output_state": "error", "reasons": ["claude did not answer"]}


def answered(*findings, cost=0.1):
    answer = {"output_state": "answered", "findings": list(findings)}
    return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "cost_usd": cost, "wall_s": 1}


def answered_with(answer):
    return answered() | {"answer": {"output_state": "answered", **answer}}


def finding(anchor, problem="It can be read in two ways."):
    return {"anchor": anchor, "problem": problem, "confidence": "sure"}


def paragraph(number, words=8):
    """A paragraph whose words stand in no other one."""
    return " ".join(f"p{number:02}w{word}" for word in range(1, words + 1)) + "."


def join(paragraphs):
    return "\n\n".join(paragraphs) + "\n"


def before_the_change(paragraphs, changed):
    """The paragraphs as they were: each changed one had other words."""
    return [f"Old words of number {number}." if number in changed else text for number, text in enumerate(paragraphs)]


def find_paragraphs(text, paragraphs):
    """The numbers of the paragraphs that a text holds word for word, in the text's order."""
    return sorted((number for number, one in enumerate(paragraphs) if one in text), key=lambda number: text.index(paragraphs[number]))


def find_marked(text, lines):
    """Those of NEW's lines that a place shows with something added in front or behind, which is the mark of a changed paragraph."""
    worded = [line for line in lines if any(letter.isalnum() for letter in line)]
    added = [shown for shown in text.splitlines() if shown.strip() and shown not in lines]
    return [max(found, key=len) for shown in added if (found := [line for line in worded if line in shown])]


# A Google Doc and its cold_read_snapshot

BASE = [paragraph(number) for number in range(12)]
FIRST = [*BASE[:2], "The first change is here.", *BASE[3:]]
BOTH = [*FIRST[:8], "The second change is here.", *FIRST[9:]]


def save_snapshot(tool, **more):
    """The doc's cold_read_snapshot, after a full read by another session and then a fast one."""
    record = {"doc_id": "DOC9", "title": "Sea page", "read_at": "2026-12-24T19:00:00+00:00", "revision_id": "R1", "text": join(BASE), "session_id": "s0"}
    record |= {"readers": ["defect_hunt"], "models": ["some-model"], "context": "minimal", "findings": [{"anchor": "p01w1", "problem": "Why?"}]}
    record |= {"full_read_text": "An older text.", "full_read_at": "2026-12-20T19:00:00+00:00", "full_read_fingerprint": "v1:a", "full_read_session_id": "s0"}
    record |= more
    tool.snapshot.parent.mkdir(parents=True, exist_ok=True)
    tool.snapshot.write_text(json.dumps(record), encoding="utf-8")
    return record


def changed_paragraphs_cold_read_fields(text, at="2026-12-25T19:00:00+00:00", session="s1"):
    return {"text_at_changed_paragraphs_cold_read": join(text), "changed_paragraphs_cold_read_at": at, "changed_paragraphs_cold_read_session_id": session}


def small_checkout(folder, on_main):
    """A Git checkout whose origin/main has these files, given as texts by path. walrus_branch stands only on the branch that is checked out, and
    walrus_draft only in a file that isn't committed."""

    def git(*args):
        author = ["-c", "user.name=walrus", "-c", "user.email=walrus@example.com"]
        subprocess.run(["git", "-C", str(folder), *author, *args], check=True, capture_output=True)

    def write(path, text):
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")

    folder.mkdir()
    git("init", "--quiet", "--initial-branch=main")
    for path, text in on_main.items():
        write(path, text)
    git("add", ".")
    git("commit", "--quiet", "--message=The files on main")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("switch", "--quiet", "--create=work")
    write("work.md", "It has a walrus_branch.")
    git("add", ".")
    git("commit", "--quiet", "--message=Work")
    write("draft.md", "It has a walrus_draft.")
    return folder


@dataclass
class Ran:
    code: int
    result: dict
    err: str
    calls: list[str]  # the brief of each start of a place_reader
    general_calls: list[str]  # the brief of each start of a general_prompt_reader
    judge_calls: list[str]  # the brief of each start of the judge of repeats
    name_calls: list[str]  # the brief of each start of the name reader
    page_calls: list[str]  # what the page reader gets at each start, with its context
    source_calls: list[str]  # the brief of each start of the source checker
    promise_calls: list[str]  # what contract_promise_checker gets at each start, with its context
    conflict_calls: list[str]  # the brief of each start of the glossary conflict check
    logs: list[dict]  # those that this run wrote
    review_run_id: str | None  # these two are for the log of reviews, and no longer in the result
    finding_ids: list[str]

    def __getitem__(self, field):
        return self.result[field]

    @property
    def counts(self):
        return tuple(self.result[field] for field in ("changed_paragraphs", "places", "readers"))

    @property
    def briefs(self):
        """Each brief once, also if its reader was started twice."""
        return list(dict.fromkeys(self.calls))

    @property
    def place_texts(self):
        [log] = self.logs
        return log["place_texts"]

    def marked(self, lines):
        """Those of NEW's lines that are marked as changed, in the order of the text. A line that two readers see marked is there twice."""
        return [line for text in self.place_texts for line in find_marked(text, lines)]


def compared(*conflicts, cost=0.0):
    """The record of a glossary conflict check that worked."""
    return answered(cost=cost) | {"answer": {"output_state": "answered", "conflicts": list(conflicts)}}


def no_name_reader(brief, start):
    raise AssertionError("a name reader runs, although the test's text should hold no new name")


class Tool:
    """answer(brief, start) is what the fake place_reader gives, general_answer what the general_prompt_reader gives, judge_answer what the judge of repeats
    gives, name_answer what the name reader gives, page_answer what the page reader gives, and conflict_answer
    what the glossary conflict check gives. start is 1
    at the first start with a brief, and 2 at the second. doc is the answer of check_cold_read for the Google Doc that --doc reads. read_text is its text
    as nn-gdocs read gives it, with heading marks and table rows, if that differs, and doc_argument is how a test names the doc. repo is the checkout in which the command looks for names with the real git. If a test sets it to None, main gets none."""

    def __init__(self, folder: Path, capsys, repo: Path | None):
        self.folder, self.capsys, self.repo = folder, capsys, repo
        self.home = folder / "home"
        self.home.mkdir()
        self.log_folder = self.home / ".local/state/NN_logs/pinfo/prose_review/changed_paragraphs_cold_read"
        self.review_log = self.log_folder.with_name("review_results")
        self.answer: Callable[[str, int], dict] = lambda brief, start: answered()
        self.name_answer: Callable[[str, int], dict] = no_name_reader
        self.page_answer: Callable[[str, int], dict] = lambda brief, start: answered(cost=0)
        self.conflict_answer: Callable[[str, int], dict] = lambda brief, start: compared()
        self.conflict_check_fails = False  # both times, so that there is a warning
        self.general_answer: Callable[[str, int], dict] = lambda brief, start: answered(cost=0)
        self.general_first = 0  # how many general_prompt_readers end before any place_reader does, because otherwise they may be dropped
        self.source_answer: Callable[[str, int], dict] = lambda brief, start: answered(cost=0)  # what the source checker gives
        self.promise_answer: Callable[[str, int], dict] = lambda brief, start: answered(cost=0)  # what contract_promise_checker gives
        self.designs: dict[str, object] = {}  # by title: what nn-gdocs gives for the pages whose title ends in __HLD
        self.design_calls: list[str] = []  # the titles of the designs that nn-gdocs was to read
        self.design_fails = False  # so that there is a warning
        self.judge_answer: Callable[[str, int], dict] = lambda brief, start: join_problems(brief, [])
        self.judge_fails = False  # both times, so that there is a warning
        self.doc = {"output_state": "changed_a_little", "doc_id": "DOC9", "title": "Sea page", "revision_id": "R2", "text": "", "reasons": []}
        self.read_text: str | None = None
        self.text_from: str | None = None  # the file of a page kept elsewhere, whose read_text is Markdown, while doc has the words without the marks
        self.code_block = ""  # the text of the doc's one Google code block, whose place nn-gdocs read gives
        self.owner: str | None = None  # of the Google Doc, as nn-gdocs read gives it
        self.header: str | None = None  # what stands above its first rule, as nn-gdocs read gives it
        self.doc_argument = "DOC9"
        self.account = "claude"  # as which nn-gdocs reads
        self.snapshot = self.home / ".local/state/nn-agents/cold_reads/DOC9.json"
        self.glossary_failure: Exception | None = None  # how the read of the live glossary fails
        self.more_glossaries: dict[str, object] = {}  # by ID: what nn-gdocs gives for the glossaries besides NN_glossary
        self.git_failure: Exception | subprocess.CompletedProcess | None = None  # what each git call raises or returns, in place of the real git's result
        self.runner_calls: list[list[str]] = []
        self.calls: list[str] = []
        self.contexts: list[str] = []
        self.name_calls: list[str] = []
        self.name_contexts: list[str] = []
        self.page_calls: list[str] = []
        self.page_contexts: list[str] = []
        self.conflict_calls: list[str] = []
        self.conflict_contexts: list[str] = []
        self.conflict_timeouts: list[float] = []  # timeout_s of the setup at each start
        self.general_calls: list[str] = []
        self.judge_calls: list[str] = []
        self.source_calls: list[str] = []
        self.promise_calls: list[str] = []
        self.promise_contexts: list[str] = []
        self.general_ended = 0
        self.running = self.most_running = 0  # without the general_prompt_readers, which have places of their own
        self.lock = threading.Lock()
        self.a_general_ended = threading.Condition()

    def of_file(self):
        """The field that nn-gdocs gives only for a page kept elsewhere."""
        return {"text_from": self.text_from} if self.text_from else {}

    def runner(self, cmd, **kwargs):
        self.runner_calls.append(cmd)
        if cmd[0] == "git":
            assert [str(arg) for arg in cmd[1:3]] == ["-C", str(self.repo or REPO)]
            if self.git_failure:
                return nn_gdocs_result(cmd, self.git_failure)
            check = kwargs.pop("check", False)
            return subprocess.run(cmd, check=check, **kwargs)
        if cmd[3] == "check_cold_read" and cmd[4] in ("DOC9", self.doc["title"], self.doc_argument) and cmd[5:] == ["--with_text"]:
            return nn_gdocs_result(cmd, self.doc | self.of_file(), int(self.doc["output_state"] not in ("current", "exempt")))
        if cmd[3] == "read" and cmd[4] in ("DOC9", self.doc["title"], self.doc_argument) and cmd[5:] == LINKS_AND_MARKS:
            text = self.read_text or self.doc["text"]
            start = text.index(self.code_block) if self.code_block else 0
            read = {"output_state": "ok", "document_id": "DOC9", "title": self.doc["title"], "text": text, "owner": self.owner} | self.of_file()
            read["header_before_first_hr"] = self.header
            return nn_gdocs_result(cmd, read | {"code_blocks": [[start, start + len(self.code_block)]] if self.code_block else []})
        if cmd[3] == "read" and cmd[4].endswith("__HLD"):
            assert cmd[1:] == ["--account", self.account, "read", cmd[4], *LINKS_AND_MARKS] and kwargs["timeout"] == 60
            self.design_calls.append(cmd[4])
            return nn_gdocs_result(cmd, self.designs.get(cmd[4], subprocess.CompletedProcess(cmd, 2, "", "no doc has this title\n")))
        assert kwargs["timeout"] == 5
        if cmd[4] in self.more_glossaries:
            assert cmd[1:] == ["--account", self.account, "read", cmd[4], *LINKS_AND_MARKS]
            return nn_gdocs_result(cmd, self.more_glossaries[cmd[4]])
        assert cmd[1:] == ["--account", self.account, *GLOSSARY_CALL]
        glossary = live_glossary()
        glossary["text"] += "| seal\\_term | Live: a term whose name is written with a backslash. |\n"
        return nn_gdocs_result(cmd, self.glossary_failure or glossary)

    def job_runner(self, setup, pack, brief, *, cwd, pack_dir):
        by_kind = {
            NAME_READER: (self.name_calls, self.name_contexts, self.name_answer),
            PAGE_READER: (self.page_calls, self.page_contexts, self.page_answer),
            CONFLICT_CHECK: (self.conflict_calls, self.conflict_contexts, self.conflict_answer),
            GENERAL_READER: (self.general_calls, [], self.general_answer),
            JUDGE: (self.judge_calls, [], self.judge_answer),
            SOURCE_CHECKER: (self.source_calls, [], self.source_answer),
            PROMISE_CHECKER: (self.promise_calls, self.promise_contexts, self.promise_answer),
        }
        is_general = setup.kind == GENERAL_READER
        calls, contexts, answer = by_kind.get(setup.kind, (self.calls, self.contexts, self.answer))
        with self.lock:
            calls.append(brief)
            contexts.append(pack.text)
            if setup.kind == CONFLICT_CHECK:
                self.conflict_timeouts.append(setup.timeout_s)
            start = calls.count(brief)
            self.running += not is_general
            self.most_running = max(self.most_running, self.running)
        try:
            if self.general_first and setup.kind not in by_kind:
                with self.a_general_ended:
                    assert self.a_general_ended.wait_for(lambda: self.general_ended >= self.general_first, 10), "too few general_prompt_readers ran"
                time.sleep(0.1)  # until the command has its answer too
            return answer(brief, start)
        finally:
            with self.lock:
                self.running -= not is_general
            if is_general:
                with self.a_general_ended:
                    self.general_ended += 1
                    self.a_general_ended.notify_all()

    def log_files(self):
        return set(self.log_folder.iterdir()) if self.log_folder.is_dir() else set()

    def run_line(self):
        """The newest line in the log of reviews."""
        return json.loads((self.review_log / "runs.jsonl").read_text(encoding="utf-8").splitlines()[-1])

    def run(self, new, old=None, *options, on_stdin=False):
        """new and old are texts or bytes. Without old, there is no --old_file. on_stdin gives old that way."""
        argv = ["--file", self.write("new.md", new)]
        if old is not None:
            argv += ["--old_file", "-" if on_stdin else self.write("old.md", old)]
        return self.start(*argv, *options, stdin=old if on_stdin else "")

    def run_doc(self, *options):
        return self.start("--doc", self.doc_argument, *options)

    def start(self, *argv, stdin=""):
        self.runner_calls, self.calls, self.contexts, self.name_calls, self.name_contexts, self.most_running = [], [], [], [], [], 0
        self.general_calls, self.judge_calls, self.source_calls = [], [], []
        self.promise_calls, self.promise_contexts, self.design_calls = [], [], []
        self.general_ended = 0
        self.page_calls, self.page_contexts, self.conflict_calls, self.conflict_contexts, self.conflict_timeouts = [], [], [], [], []
        before = self.log_files()
        outside = {"home": self.home, "runner": self.runner, "job_runner": self.job_runner} | ({"repo": self.repo} if self.repo else {})
        code = main([str(arg) for arg in argv], stdin=io.StringIO(stdin), **outside)
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        for_the_log = result.pop("review_run_id", None), [found.pop("id") for found in result.get("findings", []) if "id" in found]
        failures = [self.glossary_failure, self.git_failure, *(one for one in self.more_glossaries.values() if isinstance(one, Exception))]
        fails = (
            self.log_folder.is_file() or any(failure is not None for failure in failures) or self.conflict_check_fails or self.judge_fails or self.design_fails
        )
        assert ("warnings" in result) == fails, result
        assert bool(self.name_calls) == bool(result.get("new_names") and "dry_run" not in result), result
        assert result["output_state"] in STATES[code] and ("reasons" in result) == (code == 2 or result["output_state"] == "whole_read_due"), result
        if "reasons" in result:
            assert result["reasons"] and all(isinstance(reason, str) and reason.strip() for reason in result["reasons"])
        logs = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(self.log_files() - before)]
        page_calls = [context + brief for context, brief in zip(self.page_contexts, self.page_calls, strict=True)]
        promise_calls = [context + brief for context, brief in zip(self.promise_contexts, self.promise_calls, strict=True)]
        calls = self.calls, self.general_calls, self.judge_calls, self.name_calls, page_calls, self.source_calls, promise_calls, self.conflict_calls
        return Ran(code, result, shown.err, *calls, logs, *for_the_log)

    def run_changes(self, paragraphs, changed, *options):
        """The paragraphs stand in NEW. In OLD, the changed ones, given by number, had other words."""
        return self.run(join(paragraphs), join(before_the_change(paragraphs, changed)), *options)

    def write(self, name, content):
        path = self.folder / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path
