"""Runs changed_paragraphs_cold_read with a fake job_runner and a temporary home, as prose_review__contract, section 5, says."""

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
TOOL_FOLDER = "src/nn/pinfo/prose_review/changed_paragraphs_cold_read"
SETUP_FILE = f"{TOOL_FOLDER}/changed_paragraphs_cold_read__mini_agent_setup.json"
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


@dataclass
class Call:
    brief: str
    context: str
    cwd: Path
    in_cwd: list

    @property
    def given(self):
        return f"{self.context}\n{self.brief}"


@dataclass
class Ran:
    code: int
    result: dict
    err: str
    calls: list[Call]
    logs: list[dict]  # those that this run wrote

    def __getitem__(self, field):
        return self.result[field]

    @property
    def counts(self):
        return tuple(self.result[field] for field in ("changed_paragraphs", "places", "readers"))

    @property
    def briefs(self):
        """Each brief once, also if its reader was started twice."""
        return list(dict.fromkeys(call.brief for call in self.calls))

    @property
    def place_texts(self):
        [log] = self.logs
        return find_place_texts(log)


def find_place_texts(log):
    return log["place_texts"]


class Tool:
    """answer(brief, start) is what the fake reader gives. start is 1 at the first start with a brief, and 2 at the second."""

    def __init__(self, folder: Path, capsys):
        self.folder, self.capsys = folder, capsys
        self.home = folder / "home"
        self.state_folder = self.home / ".local/state/nn-agents"
        self.state_folder.mkdir(parents=True)
        self.log_folder = self.state_folder / "changed_paragraphs_cold_reads"
        self.answer: Callable[[str, int], dict] = lambda brief, start: answered()
        self.calls: list[Call] = []
        self.running = self.most_running = 0
        self.lock = threading.Lock()

    def job_runner(self, setup, pack, brief, *, cwd, pack_dir):
        with self.lock:
            self.calls.append(Call(brief, pack.text, Path(cwd), list(Path(cwd).iterdir())))
            start = sum(call.brief == brief for call in self.calls)
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        try:
            return self.answer(brief, start)
        finally:
            with self.lock:
                self.running -= 1

    def start(self, *argv, job_runner=None):
        """Runs the command with these arguments, and returns the exit code and what it printed."""
        from nn.pinfo.prose_review.changed_paragraphs_cold_read.changed_paragraphs_cold_read import main

        try:
            code = main([str(arg) for arg in argv], home=self.home, job_runner=job_runner or self.job_runner)
        except SystemExit as stopped:  # argparse stops this way
            code = stopped.code
        return code, self.capsys.readouterr()

    def log_files(self):
        return set(self.log_folder.iterdir()) if self.log_folder.is_dir() else set()

    def run(self, new, old=None, *options, job_runner=None):
        """new and old are texts, or bytes, or None for a file that isn't there. Without old, there is no --old_file."""
        self.calls, self.most_running = [], 0
        argv = ["--file", self.write("new.md", new)]
        if old is not None:
            argv += ["--old_file", self.write("old.md", old)]
        before = self.log_files()
        code, shown = self.start(*argv, *options, job_runner=job_runner)
        assert "Traceback" not in shown.err
        result = json.loads(shown.out)
        assert result["output_state"] == STATES[code], result
        assert ("reasons" in result) == (code == 2)
        if code == 2:
            assert result["reasons"] and all(isinstance(reason, str) and reason.strip() for reason in result["reasons"])
            assert result["reasons"][0] in shown.err.splitlines()
        logs = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(self.log_files() - before)]
        return Ran(code, result, shown.err, self.calls, logs)

    def run_changes(self, paragraphs, changed, *options):
        """The paragraphs stand in NEW. In OLD, the changed ones, given by number, had other words."""
        return self.run(join(paragraphs), join(before_the_change(paragraphs, changed)), *options)

    def write(self, name, content):
        path = self.folder / name
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path
