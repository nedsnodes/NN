"""A made-up home with talks, and a fake claude, nn-gdocs and message sender, for the tests of user_dialog_idea_check."""

import contextlib
import io
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.user_dialog_idea_check.user_dialog_idea_check import main

PACIFIC = ZoneInfo("America/Los_Angeles")
NOON = datetime(2027, 1, 12, 12, 0, tzinfo=PACIFIC)  # minute 0 of every talk
AGENTS = ["demo_manager", "demo_test_coder_2", "demo_test_manager", "other_manager", "pinfo_manager", "test_systems_manager"]
CONFIG: dict[str, Any] = {
    "agents": {name: {} for name in AGENTS},
    "user_dialog_idea_check_on": True,
    "user_dialog_idea_check_max_usd_a_day": 1000,
}
PAGE = "demo__notes"
STATE = ".local/state/NN_logs/pinfo/user_dialog_idea_check"
Record = dict[str, Any]


class ProgramStopped(BaseException):
    """Stands for whatever ends the program halfway. Not an Exception, so that it can't pass for a reader that failed."""


def minute(at: float | datetime) -> datetime:
    return at if isinstance(at, datetime) else NOON + timedelta(minutes=at)


def _stamp(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%S}.000Z"


def user(text: str, at: float | datetime, **fields: Any) -> Record:
    record = {"type": "user", "entrypoint": "cli", "origin": {"kind": "human"}, "timestamp": _stamp(minute(at))}
    return record | {"message": {"role": "user", "content": text}} | fields


def agent(text: str, at: float | datetime) -> Record:
    return {
        "type": "assistant",
        "entrypoint": "cli",
        "timestamp": _stamp(minute(at)),
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def never_read(text: str, at: float | datetime) -> Record:
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": _stamp(minute(at)), "content": text}


def idea(quote: str, **fields: Any) -> Record:
    found = {"idea": f"IDEA {quote}", "user_quote": quote, "page": PAGE, "sentence": f"SENTENCE {quote}", "delete_or_change": None, "private": False}
    return found | fields


def contradiction(quote: str, **fields: Any) -> Record:
    found = {"talk": f"SETTLED {quote}", "user_quote": quote, "page": PAGE, "page_quote": f"OLD {quote}", "who_is_wrong": "page"}
    return found | {"sentence": f"SENTENCE {quote}", "private": False} | fields


def reader_answer(*, ideas: Any = (), contradictions: Any = (), agent_mistakes: Any = ()) -> str:
    return json.dumps({"output_state": "read", "ideas": ideas, "contradictions": contradictions, "agent_mistakes": agent_mistakes})


NOTHING = reader_answer()
Answer = str | BaseException | subprocess.CompletedProcess[str]


@dataclass
class World:
    home: Path
    now: datetime = NOON
    owners: dict[str, str | None] = field(default_factory=lambda: {PAGE: "demo_manager"})  # the pages that exist
    unreadable_pages: set[str] = field(default_factory=set)
    refusing: set[str] = field(default_factory=set)  # the recipients whose message fails
    stops_at: str | None = None  # the program is stopped when it wants to write to this recipient
    answers: list[Answer] = field(default_factory=list)  # what the reader gives in turn; after the last one, NOTHING
    price: float | None = 0.5
    programs: list[str] = field(default_factory=list)
    briefs: list[str] = field(default_factory=list)
    messages: list[tuple[str, str]] = field(default_factory=list)  # recipient and text

    def __post_init__(self) -> None:
        (self.home / "NN-pages").mkdir()
        self.set_config()
        self.log_lines(*({"kind": "first_seen", "agent": name, "taken_until": minute(-60).isoformat()} for name in ["nn-leader", *AGENTS]))

    def set_config(self, **settings: Any) -> None:
        self.write_config(CONFIG | {f"user_dialog_idea_check_{name}": value for name, value in settings.items()})

    def write_config(self, config: Any) -> None:
        path = self.home / ".config/nn-agents/nn-agents.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config))

    @property
    def log_path(self) -> Path:
        return self.home / STATE / "dialog_ideas.jsonl"

    def log_lines(self, *lines: Record, at: datetime = NOON - timedelta(hours=1)) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a") as log:
            log.writelines(json.dumps({"at": at.isoformat()} | line) + "\n" for line in lines)

    def log(self, kind: str) -> list[Record]:
        lines = [json.loads(line) for line in self.log_path.read_text().splitlines()]
        return [line for line in lines if line["kind"] == kind]

    def stretches(self, agent_name: str = "demo_manager") -> list[tuple[float, float]]:
        """The first and the last minute of each stretch that was read."""
        times = [(line["from"], line["taken_until"]) for line in self.log("stretch") if line["agent"] == agent_name]
        return [tuple((datetime.fromisoformat(time) - NOON).total_seconds() / 60 for time in pair) for pair in times]

    def talk(self, *records: Record, agent_name: str = "demo_manager", session: int = 1, folder: str = "-Users-someone-NN-worktrees-nn-leader") -> Path:
        """Adds the records to a transcript, whose file is then as old as the newest of them."""
        if agent_name == "nn-leader":
            path = self.home / ".local/state/nn-agents/mac-transcripts" / folder
        else:
            path = self.home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.home / "NN-worktrees" / agent_name))
        path.mkdir(parents=True, exist_ok=True)
        path /= f"{session:08}-0000-4000-8000-000000000000.jsonl"
        with path.open("a") as transcript:
            transcript.writelines(json.dumps(record) + "\n" for record in records)
        newest = max(datetime.fromisoformat(json.loads(line)["timestamp"]).timestamp() for line in path.read_text().splitlines() if line.startswith("{"))
        os.utime(path, (newest, newest))
        return path

    def start(self, at: float | datetime, *options: str, answers: list[Answer] | None = None) -> tuple[int, Record]:
        """One run at this minute."""
        self.now = minute(at)
        if answers is not None:
            self.answers = list(answers)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(list(options), home=self.home, run=self.run, now=lambda: self.now)
        return exit_code, json.loads(stdout.getvalue())

    def files(self) -> dict[str, bytes]:
        return {str(path.relative_to(self.home)): path.read_bytes() for path in self.home.rglob("*") if path.is_file()}

    def told(self, recipient: str) -> str:
        """All that this recipient was sent."""
        return "\n".join(text for name, text in self.messages if name == recipient)

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        """Called like subprocess.run, in text mode."""
        command = [str(part) for part in command]
        answer = self._answer(command, options)
        if isinstance(answer, BaseException):
            raise answer
        if options.get("check") and answer.returncode:
            raise subprocess.CalledProcessError(answer.returncode, command, answer.stdout, answer.stderr)
        return answer

    def _answer(self, command: list[str], options: dict[str, Any]) -> BaseException | subprocess.CompletedProcess[str]:
        if "--system-prompt-file" in command:
            self.programs.append("claude")
            self.briefs.append(options["input"])
            assert Path(options["cwd"]) == self.home / "NN-pages"
            answer = self.answers.pop(0) if self.answers else NOTHING
            return subprocess.CompletedProcess(command, 0, claude_output(answer, total_cost_usd=self.price), "") if isinstance(answer, str) else answer
        if any("send_named_agent_message" in part for part in command):
            self.programs.append("send_named_agent_message")
            assert "--can_wait" in command
            recipient = command[command.index("--to") + 1]
            if recipient == self.stops_at:
                return ProgramStopped()
            if recipient in self.refusing:
                return subprocess.CompletedProcess(command, 2, "", "The message can't be kept.")
            self.messages.append((recipient, options["input"]))
            return subprocess.CompletedProcess(command, 0, json.dumps({"output_state": "kept"}), "")
        assert "read" in command, f"unknown program: {command}"
        self.programs.append("nn-gdocs")
        asked = command[command.index("read") + 1]
        title = next((page for page in self.owners if page.lower() == asked.lower()), asked)  # like nn-gdocs, in any letter case
        if title in self.unreadable_pages:
            return subprocess.CompletedProcess(command, 2, json.dumps({"output_state": "error", "reasons": ["Google gave no answer."]}), "")
        if title not in self.owners:
            return subprocess.CompletedProcess(command, 1, json.dumps({"output_state": "not_found", "reasons": ["No Google Doc has that title."]}), "")
        page = {"output_state": "ok", "title": title, "document_id": f"id-{title}", "revision_id": "r1", "text": "Words.", "owner": self.owners[title]}
        return subprocess.CompletedProcess(command, 0, json.dumps(page), "")
