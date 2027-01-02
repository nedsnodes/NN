"""The fakes of design_code_differences_find's tests: a zoo's worktree and docs, the outside programs, and what the processes of D10 run.

The processes import this module by its name, which they can't do with a test file.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from multiprocessing.synchronize import Barrier
from pathlib import Path
from typing import Any

from nn.code_to_design.design_code_differences_find.design_code_differences_find import (
    DesignCodeDifferencesPaths,
    run_design_code_differences_find,
)

Json = dict[str, Any]

BOWLS = "Bowls are round. mark_bowls"
CONTRACT = f"""Covers: the zoo's park

## 1. For all commands

Every command prints JSON.

## 2. zoo_feed: what goes in

mark_goes_in

The otters eat at noon, and the herons eat at dawn. The bowls are those of section 5.

## 3. zoo_feed: what comes out

Badgers eat at night. mark_comes_out

## 4. zoo_feed_gate: the door

The gate stays shut. mark_gate

## 5. Bowls

{BOWLS}
"""
DOCS = {
    "zoo_park__contract": CONTRACT,
    "zoo__contract": "The whole zoo.\n\n## 1. zoo_feed: in the whole zoo\n\nThe zoo feeds its animals. mark_whole_zoo\n",
    "zoo_feed__HLD": "## Why\n\nHungry animals bite. mark_hld\n",
}

DESIGN = "the herons eat at dawn"
OTHER_DESIGN = "Badgers eat at night."
CODE = 'second = "herons at dusk"'
OTHER_CODE = 'third = "badgers at night"'


def model_difference(title: str, design: str | None = DESIGN, code: str | None = CODE) -> Json:
    return {"title": title, "difference": f"{title}: the sides differ", "case": f"{title}: at each meal", "design": design, "code": code}


def model_answer(*differences: Json) -> Json:
    return {"output_state": "answered", "cost_usd": 0.3, "answer": {"output_state": "compared", "differences": list(differences)}}


class FakeRun:
    """Takes the place of subprocess.run: passes git on, answers for nn-gdocs from docs, and for the model with record, which may be an exception.

    A key of docs is a title. TITLE#2 is a second doc with the same title. Sent messages are in messages, as (recipient, text).
    """

    def __init__(self, docs: dict[str, str], record: Json | Exception, before_answer: Callable[[], object] | None = None):
        self.docs = docs
        self.record = record
        self.before_answer = before_answer
        self.owner: str | None = "zoo_manager"  # Of every doc.
        self.message_exit_code = 0
        self.messages: list[tuple[str, str]] = []
        self.briefs: list[str] = []
        self.unknown: list[list[str]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        command = [str(part) for part in command]
        if Path(command[0]).name == "git":
            return subprocess.run(command, check=kwargs.pop("check", False), **kwargs)
        if "nn.agent_systems.mini_agents.mini_agent_start" in command:
            exit_code, answer = self._model(command)
        elif "nn.agent_systems.named_agents.send_named_agent_message" in command:
            exit_code, answer = self._message(command, kwargs["input"])
        else:
            exit_code, answer = self._gdocs(command)
        stdout: str | bytes = json.dumps(answer)
        if not (kwargs.get("text") or kwargs.get("encoding") or kwargs.get("universal_newlines")):
            stdout = json.dumps(answer).encode()
        if exit_code and kwargs.get("check"):
            raise subprocess.CalledProcessError(exit_code, command, stdout, stdout[:0])
        return subprocess.CompletedProcess(command, exit_code, stdout, stdout[:0])

    def _model(self, command: list[str]) -> tuple[int, Json]:
        options = dict(part.split("=", 1) for part in command if part.startswith("--") and "=" in part)
        self.briefs.append(Path(options["--brief-file"]).read_text(encoding="utf-8"))
        if self.before_answer:
            self.before_answer()
        if isinstance(self.record, Exception):
            raise self.record
        Path(options["--answer-file"]).write_text(json.dumps(self.record), encoding="utf-8")
        return (0 if self.record["output_state"] == "answered" else 2), self.record

    def _message(self, command: list[str], text: str | bytes) -> tuple[int, Json]:
        assert "--can_wait" in command and "--dry-run" not in command
        assert command[command.index("--from") + 1] == "code_to_design_manager"
        recipient = command[command.index("--to") + 1]
        if self.message_exit_code:
            return self.message_exit_code, {"output_state": "not_sent", "kept": [], "reasons": [f"{recipient} is no receiver"]}
        self.messages.append((recipient, text if isinstance(text, str) else text.decode()))
        return 0, {"output_state": "kept", "kept": [recipient], "reasons": []}

    def _gdocs(self, command: list[str]) -> tuple[int, Json]:
        if "list-folder" in command and "zoo_folder" in command:
            return 0, {"files": [{"id": f"id_of_{name}", "name": name.partition("#")[0]} for name in self.docs]}
        if "read" in command:
            for name, text in self.docs.items():
                if f"id_of_{name}" in command:
                    if "--pending_suggestions apply" not in " ".join(command).replace("=", " "):
                        for word in (" dawn", " bite"):  # Each stands in a pending suggestion, which nn-gdocs otherwise shows as marks.
                            text = text.replace(word, f"[-SUGGESTED_DEL: sometimes][+SUGGESTED_INS:{word}]")
                    return 0, {"text": text, "owner": self.owner}
        self.unknown.append(command)
        return 2, {"output_state": "error", "reasons": ["the fake doesn't know this command"]}


class Zoo:
    """A worktree, the docs in Drive, and the state folder of the commands."""

    def __init__(self, folder: Path):
        self.top = folder / "repo"
        self.state = folder / "state"
        self.config = folder / "nn-agents.json"
        if not self.config.exists():  # The processes of D10 share one.
            self.config.write_text('{"folder_id": "zoo_folder"}', encoding="utf-8")
        self.docs = dict(DOCS)
        self.now = datetime(2026, 4, 1, 12, tzinfo=UTC)

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            (self.top / name).parent.mkdir(parents=True, exist_ok=True)
            (self.top / name).write_text(text, encoding="utf-8")

    def commit(self, files: dict[str, str]) -> None:
        self.write(files)
        self.git("add", "--all")
        self.git("-c", "user.name=zoo", "-c", "user.email=zoo@example.com", "commit", "--quiet", "--message", "Change the zoo")

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=self.top, check=True, capture_output=True, text=True).stdout.strip()

    def start(self, arguments: list[str], fake: FakeRun) -> Json:
        paths = DesignCodeDifferencesPaths(repo=self.top, config=self.config, state_folder=self.state)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = run_design_code_differences_find(arguments, paths, fake, now=lambda: self.now)
        out: Json = json.loads(stdout.getvalue())
        assert not fake.unknown
        failed = out["output_state"] == "error"
        assert (exit_code, bool(out["reasons"])) == ((2, True) if failed else (0, False)), out
        if arguments[0] == "compare":
            assert stderr.getvalue() or not failed
            found = out["output_state"] == "found"
            assert (bool(out["findings"]), bool(out["what_to_do"]), out["changed"]) == (found, found, found), out
        return out

    def compare(self, *differences: Json, options: tuple[str, ...] = (), program: str = "zoo_feed") -> tuple[Json, FakeRun]:
        fake = FakeRun(self.docs, model_answer(*differences))
        return self.start(["compare", program, *options], fake), fake

    def compare_due(self, *differences: Json, options: tuple[str, ...] = (), fake: FakeRun | None = None) -> tuple[Json, FakeRun]:
        fake = fake or FakeRun(self.docs, model_answer(*differences))
        return self.start(["compare_due", *options], fake), fake

    def comparisons(self) -> list[Json]:
        path = self.state / "comparisons.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def answer(self, finding_id: str, answer: str, reason: str = "seen at lunch", case_happened: str = "yes") -> Json:
        arguments = ["record_answer", finding_id, answer, "--case_happened", case_happened, "--reason", reason]
        return self.start(arguments, FakeRun(self.docs, model_answer()))

    def saved(self) -> str:
        path = self.state / "findings.jsonl"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def saved_line(self, finding_id: str) -> str:
        [line] = [line for line in self.saved().split("\n") if f'"{finding_id}"' in line]
        return line

    def saved_values(self, finding_id: str) -> set[str]:
        return set(re.findall(r':\s*"([^"]*)"', self.saved_line(finding_id)))


def compare_at_once(folder: Path, meet: Barrier, run: int, _first_ids: list[str]) -> None:
    zoo = Zoo(folder)
    fake = FakeRun(zoo.docs, model_answer(*[model_difference(f"Run {run} finding {number}") for number in range(5)]), before_answer=meet.wait)
    out = zoo.start(["compare", "zoo_feed"], fake)
    (folder / f"out_{run}.json").write_text(json.dumps(out), encoding="utf-8")


def answer_at_once(folder: Path, meet: Barrier, run: int, first_ids: list[str]) -> None:
    zoo = Zoo(folder)
    meet.wait()
    for finding_id in first_ids[run::4]:
        assert zoo.answer(finding_id, "design", reason=f"reason for {finding_id}")["output_state"] == "recorded"


def compare_due_in_a_process(folder: Path, docs: dict[str, str]) -> None:
    zoo = Zoo(folder)
    zoo.docs = docs
    out, fake = zoo.compare_due(model_difference("Second run"))
    (folder / "second_run.json").write_text(json.dumps([out, fake.briefs, fake.messages]), encoding="utf-8")
