"""Runs changed_paragraphs_cold_read with a fake job_runner and a temporary home, as prose_review__contract, section 5, says."""

import io
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nn.pinfo.prose_review.changed_paragraphs_cold_read.changed_paragraphs_cold_read import main
from nn.pinfo.prose_review.tests.live_glossary__common import GLOSSARY_CALL, live_glossary, nn_gdocs_result

STATES = {0: "clean", 1: "findings_listed", 2: "error"}
PLAN_FIELDS = {"output_state", "title", "model", "changed_paragraphs", "places", "readers"}
FIELDS = PLAN_FIELDS | {"findings", "cost_usd", "wall_s"}
GAP = 3  # so many unchanged paragraphs between two places that the middle one is in neither


def answered(*findings, cost=0.1):
    answer = {"output_state": "answered", "findings": list(findings)}
    return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "cost_usd": cost, "wall_s": 1}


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


@dataclass
class Ran:
    code: int
    result: dict
    err: str
    calls: list[str]  # the brief of each start of a reader
    logs: list[dict]  # those that this run wrote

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


class Tool:
    """answer(brief, start) is what the fake reader gives. start is 1 at the first start with a brief, and 2 at the second."""

    def __init__(self, folder: Path, capsys):
        self.folder, self.capsys = folder, capsys
        self.home = folder / "home"
        self.home.mkdir()
        self.log_folder = self.home / ".local/state/NN_logs/pinfo/prose_review/changed_paragraphs_cold_read"
        self.answer: Callable[[str, int], dict] = lambda brief, start: answered()
        self.glossary_failure: Exception | None = None  # how the read of the live glossary fails
        self.calls: list[str] = []
        self.contexts: list[str] = []
        self.running = self.most_running = 0
        self.lock = threading.Lock()

    def nn_gdocs(self, cmd, **kwargs):
        assert cmd[1:] == ["--account", "claude", *GLOSSARY_CALL] and kwargs["timeout"] == 5
        return nn_gdocs_result(cmd, self.glossary_failure or live_glossary())

    def job_runner(self, setup, pack, brief, *, cwd, pack_dir):
        with self.lock:
            self.calls.append(brief)
            self.contexts.append(pack.text)
            start = self.calls.count(brief)
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        try:
            return self.answer(brief, start)
        finally:
            with self.lock:
                self.running -= 1

    def log_files(self):
        return set(self.log_folder.iterdir()) if self.log_folder.is_dir() else set()

    def run(self, new, old=None, *options, on_stdin=False):
        """new and old are texts or bytes. Without old, there is no --old_file. on_stdin gives old that way."""
        argv = ["--file", self.write("new.md", new)]
        if old is not None:
            argv += ["--old_file", "-" if on_stdin else self.write("old.md", old)]
        return self.start(*argv, *options, stdin=old if on_stdin else "")

    def start(self, *argv, stdin=""):
        self.calls, self.contexts, self.most_running = [], [], 0
        before = self.log_files()
        code = main([str(arg) for arg in argv], stdin=io.StringIO(stdin), home=self.home, runner=self.nn_gdocs, job_runner=self.job_runner)
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        assert ("warnings" in result) == (self.log_folder.is_file() or self.glossary_failure is not None), result
        assert result["output_state"] == STATES[code] and ("reasons" in result) == (code == 2), result
        if code == 2:
            assert result["reasons"] and all(isinstance(reason, str) and reason.strip() for reason in result["reasons"])
        logs = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(self.log_files() - before)]
        return Ran(code, result, shown.err, self.calls, logs)

    def run_changes(self, paragraphs, changed, *options):
        """The paragraphs stand in NEW. In OLD, the changed ones, given by number, had other words."""
        return self.run(join(paragraphs), join(before_the_change(paragraphs, changed)), *options)

    def write(self, name, content):
        path = self.folder / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path
