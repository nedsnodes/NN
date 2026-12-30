"""A temporary NN repo and home directory for the tests of tool_message_cold_read, with the fakes that prose_review__contract, section 3, names.

Git is real. The fake model reads the pieces and messages of each call from the brief that it gets. By default it makes one message of each piece and
calls every message ok. A test changes only the answers that it is about."""

import copy
import errno
import itertools
import json
import os
import re
import shutil
import signal
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.common.transcript_read__common import default_roots

TOOL_FOLDER = Path(__file__).resolve().parents[1]  # beside the tool's code, where its setup files are
LIST, READ, COMPARE = "tool-message-list", "tool-message-read", "tool-message-compare"
NO_ANSWER = {"output_state": "error", "reasons": ["claude did not answer"]}
UNPARSED_ANSWER = {"output_state": "unparsed_answer", "reasons": ["the answer is not a JSON object"], "result": "Sorry, no.", "cost_usd": 0.1, "wall_s": 1}
CALL_COST = 0.1
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
STATES = {
    "run": {0: "clean", 1: "findings_listed", 2: "error"},
    "record_decision": {0: "recorded", 1: "not_found", 2: "error"},
    "decisions_report": {0: "reported", 2: "error"},
}
TOOLS_PAGE = "src/nn/tools/tools__AA.md"
NN_COMMAND = "uv run --project ~/NN python -m nn.tools.a go"
NAMED_CONTEXT_FILES = {
    "AGENTS.md": "# Working in NN\n",
    "src/nn/pinfo/glossaries/docs/NN_glossary.md": "Owner: glossaries\\_manager · Status: #live\n\n---\n\n| Term | Meaning |\n| --- | --- |\n",
    "src/nn/pinfo/naming__AA.md": "Owner: pinfo\\_manager · Status: #live\n\n---\n\n# Names\n",
}
Answer = dict
Change = Callable[[Answer], object] | dict  # changes an answer in place, or is the record given instead of it


def read_setup(kind: str) -> dict:
    """The setup file of a kind of model call."""
    [setup_file] = TOOL_FOLDER.glob(f"{kind.replace('-', '_')}__*_setup.json")
    return json.loads(setup_file.read_text(encoding="utf-8"))


def context_files() -> dict[str, str]:
    """A text for each context file, by its path. The setup files name them, so that a new glossary breaks no test."""
    names = dict.fromkeys(name for kind in (LIST, READ, COMPARE) for name in read_setup(kind)["files"])
    return {name: f"# {Path(name).stem}\n" for name in names} | NAMED_CONTEXT_FILES


def tool_path(name: str) -> str:
    return f"src/nn/tools/{name}.py"


def texts(name: str, count: int) -> list[str]:
    """The pieces of a made-up program. Their order in the program isn't their alphabetical order."""
    return [f"Message {number} of {name} was shown to you" for number in range(count, 0, -1)]


def source(pieces: list[str], lines: int = 0) -> str:
    """A program with one piece on each line from line 2 on, filled up to a number of lines."""
    code = ["def report():", *(f"    print({json.dumps(piece)})" for piece in pieces)]
    return "\n".join(code + ["    # nothing here"] * (lines - len(code))) + "\n"


def give_one_twice(answer: Answer) -> None:
    answer["messages"].append(answer["messages"][0])


def fail_without_a_folder(answer: Answer) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def in_batches(pieces: list[str]) -> list[list[str]]:
    return [pieces[start : start + 40] for start in range(0, len(pieces), 40)]


def run_git(*words: str | Path) -> str:
    return subprocess.run(["git", *map(str, words)], check=True, capture_output=True, text=True).stdout


def read_tree(folder: Path) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def is_one_more_line(before: bytes, after: bytes) -> bool:
    return after.startswith(before) and len(after.splitlines()) == len(before.splitlines()) + 1


def _read_numbered_lines(brief: str) -> dict[str, str]:
    """The brief's lines such as 12: "no task for {..}" or m1: "...", by number or id. Other lines, such as the program's code, are left out."""
    found = {}
    for line in brief.splitlines():
        if match := re.fullmatch(r'(m?\d+): (".*")', line):
            try:
                found[match[1]] = json.loads(match[2])
            except ValueError:
                continue
    return found


@dataclass(frozen=True)
class ModelCall:
    kind: str
    given: dict[str, str]  # the pieces by number, or the messages by id
    brief: str


class CommandAnswer(dict):
    """The JSON object that a command printed, with its exit code."""

    def __init__(self, code: int, fields: dict) -> None:
        super().__init__(fields)
        self.code = code


class Transcripts:
    """Writes transcripts in the form that transcript_read__common describes, where it looks for them under the temporary home."""

    def __init__(self, home: Path, now: Callable[[], datetime]) -> None:
        self.now = now
        self.folders = {root.machine: root.path / f"{root.folder_glob[:-1]}-worktrees-trial".replace("*", "x") for root in default_roots(home)}
        self.numbers = itertools.count(1)

    def write(self, *records, machine="ned-box", days_ago=1.0, session=None):
        """Writes records into a transcript, a new one unless it is given a session's name."""
        when = self.now() - timedelta(days=days_ago)
        path = self.folders[machine] / f"{session or f'session{next(self.numbers)}'}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps({"timestamp": when.isoformat().replace("+00:00", "Z"), "uuid": f"uuid{next(self.numbers)}"} | record) + "\n")
        os.utime(path, (when.timestamp(), when.timestamp()))

    def result(self, text, command=NN_COMMAND, failed=False, tool=None):
        """The records of a command and its result, or of a call of another tool than Bash."""
        call = f"call{next(self.numbers)}"
        asked = {"type": "tool_use", "id": call, "name": tool or "Bash", "input": {"doc": "DOC-OF-THE-TOOL"} if tool else {"command": command}}
        got = {"type": "tool_result", "tool_use_id": call, "content": text, "is_error": failed}
        return [
            {"type": "assistant", "message": {"role": "assistant", "content": [asked]}},
            {"type": "user", "message": {"role": "user", "content": [got]}},
        ]

    def parallel_results(self, *results):
        """One record with the calls of several commands, and one with all their results."""
        calls, answers = zip(*(self.result(text, command) for text, command in results), strict=True)
        for records in (calls, answers):
            for record in records[1:]:
                records[0]["message"]["content"] += record["message"]["content"]
        return [calls[0], answers[0]]

    def see(self, text, times, **where):
        for _ in range(times):
            self.write(*self.result(text), **where)


class World:
    def __init__(self, folder: Path, capsys=None) -> None:
        self.capsys = capsys
        self.home, self.origin, self.author, self.repo = (folder / name for name in ("home", "origin.git", "author", "repo"))
        self.tool_folder = self.home / ".local/state/tool_message_cold_read"
        self.log = self.home / ".local/state/NN_logs/pinfo/prose_review/tool_message_cold_read/runs.jsonl"
        self.now = NOW
        self.transcripts = Transcripts(self.home, lambda: self.now)
        self.messages: list[tuple[str, ...]] = []  # messages made of these pieces; every other piece is a message of its own
        self.not_for_agents: set[str] = set()
        self.verdicts: dict[str, str] = {}  # by message; ok for every other
        self.spoiled: list[tuple[str, str, Change]] = []  # the kind of call, a text that it shows, and the change
        self.send_failures: dict[str, str] = {}  # the reason, by owner
        self.with_real_sender = False
        self.during_call: Callable[[str], None] | None = None
        self.calls: list[ModelCall] = []
        self.notices: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    @classmethod
    def build(cls, folder: Path) -> "World":
        made = cls(folder)
        made.home.mkdir()
        made.author.mkdir()
        run_git("init", "-q", "--bare", "--template=", "--initial-branch=main", made.origin)
        made.commit(context_files() | {TOOLS_PAGE: "Parent: NN\\_\\_AA · Owner: tools\\_manager · Status: #live\n\n---\n\n# Tools\n"})
        run_git("clone", "-q", "--template=", made.origin, made.repo)
        return made

    @classmethod
    def copy(cls, template: Path, folder: Path, capsys) -> "World":
        shutil.copytree(template, folder, dirs_exist_ok=True)
        config = folder / "repo/.git/config"
        config.write_text(config.read_text().replace(str(template), str(folder)))
        return cls(folder, capsys)

    # What is on main

    def commit(self, files: dict[str, str | bytes | None]) -> None:
        """Changes files on origin's main, which the clone doesn't learn of. None deletes a file."""
        for name, text in files.items():
            path = self.author / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text if isinstance(text, bytes) else text.encode())
        there = ("--git-dir", self.origin, "--work-tree", self.author)
        run_git(*there, "add", "--all", self.author)
        run_git(*there, "commit", "-q", "-m", "Change")

    def add(self, **counts: int) -> None:
        """Puts programs with this many pieces of their own on main, such as a=40 for src/nn/tools/a.py."""
        self.commit({tool_path(name): source(texts(name, count)) for name, count in counts.items()})

    # The fakes

    def spoil(self, kind: str, program: str, change: Change, number: int | None = None) -> None:
        """Changes the model's answers of this kind to the calls that show pieces of this program, or the one with this number in texts()."""
        self.spoiled.append((kind, f" of {program} " if number is None else f"Message {number} of {program} ", change))

    def mislead(self, *messages: str) -> None:
        """Makes these messages misled, and lets each come once, because a misled finding is sent only once its message came."""
        for message in messages:
            if self.verdicts.get(message) != "misled":
                self.verdicts[message] = "misled"
                self.transcripts.see(message, 1)

    def job_runner(self, setup, pack, brief, *, cwd, pack_dir) -> dict:
        given = _read_numbered_lines(brief)
        with self._lock:
            self.calls.append(ModelCall(setup.kind, given, brief))
        if self.during_call:
            self.during_call(setup.kind)
        answer = {LIST: self._list, READ: self._read, COMPARE: self._compare}[setup.kind](given)
        for kind, shown, change in self.spoiled:
            if kind == setup.kind and any(shown in text for text in given.values()):
                if isinstance(change, dict):
                    return copy.deepcopy(change)
                change(answer)
        return {"output_state": "answered", "answer": answer, "result": json.dumps(answer), "cost_usd": CALL_COST, "wall_s": 1}

    def _list(self, given: dict[str, str]) -> Answer:
        numbers = {text: int(number) for number, text in given.items()}
        joined = [message for message in self.messages if set(message) <= set(numbers)]
        alone = [(text,) for text in numbers if text not in self.not_for_agents and not any(text in message for message in joined)]
        messages = [
            {
                "id": f"m{place}",
                "pieces": [numbers[text] for text in message],
                "text": (whole := " ".join(message)),
                "shown_when": f"SHOWN-WHEN {whole}",
                "right_step": f"RIGHT-STEP {whole}",
            }
            for place, message in enumerate(joined + alone, 1)
        ]
        return {"output_state": "answered", "messages": messages, "not_for_agents": [numbers[text] for text in numbers if text in self.not_for_agents]}

    def _read(self, given: dict[str, str]) -> Answer:
        messages = [{"id": key, "next_step": f"READER-STEP {text}", "guesses": f"GUESSES {text}"} for key, text in given.items()]
        return {"output_state": "answered", "messages": messages}

    def _compare(self, given: dict[str, str]) -> Answer:
        messages = []
        for key, text in given.items():
            verdict = self.verdicts.get(text, "ok")
            why = {"reason": None, "better_wording": None} if verdict == "ok" else {"reason": f"REASON {text}", "better_wording": f"BETTER {text}"}
            messages.append({"id": key, "verdict": verdict, **why})
        return {"output_state": "answered", "messages": messages}

    def send(self, owner: str, text: str) -> str | None:
        self.notices.append((owner, text))
        return self.send_failures.get(owner)

    # The command

    def call_main(self, *argv: str) -> int:
        from nn.pinfo.prose_review.tool_message_cold_read.tool_message_cold_read import main

        sender = {} if self.with_real_sender else {"send": self.send}
        return main(list(argv), home=self.home, repo=self.repo, now=lambda: self.now, job_runner=self.job_runner, **sender)

    def command(self, *argv: str) -> CommandAnswer:
        """Runs any command but one with bad arguments, and checks what holds for each of them."""
        code = self.call_main(*argv)
        shown = self.capsys.readouterr()
        assert "Traceback" not in shown.err
        answer = CommandAnswer(code, json.loads(shown.out))
        expected = "planned" if "--dry_run" in argv and code == 0 else STATES[argv[0]][code]
        assert answer["output_state"] == expected, answer
        assert "--dry_run" not in argv or answer["dry_run"] is True
        if code == 2:
            assert answer["reasons"] and all(isinstance(reason, str) and reason for reason in answer["reasons"])
        return answer

    def run(self, *options: str) -> CommandAnswer:
        """Runs the command run. Afterwards, calls and notices hold only those of this run."""
        self.calls, self.notices = [], []
        return self.command("run", *options)

    def start(self, *options: str, hours_later: float = 0) -> CommandAnswer:
        """What the timer does, this many hours later."""
        self.now += timedelta(hours=hours_later)
        return self.run("--if_due", *options)

    def settle(self) -> None:
        """The first real run, after which every piece that comes to main is new."""
        assert self.run().code == 0

    def run_killed(self) -> None:
        """Runs the command run and kills this process during its first model call."""
        self.during_call = lambda kind: os.kill(os.getpid(), signal.SIGKILL)
        self.call_main("run")

    # What happened

    def batches(self) -> list[list[str]]:
        """The pieces of each batch that the model got, the batches in alphabetical order because they run at the same time."""
        return sorted(list(call.given.values()) for call in self.calls if call.kind == LIST)

    def programs_and_sizes(self) -> list[tuple[list[str], int]]:
        """What batches() holds, as a dry run gives it."""
        return sorted((sorted({tool_path(re.search(r" of (\w+) ", text)[1]) for text in batch}), len(batch)) for batch in self.batches())
