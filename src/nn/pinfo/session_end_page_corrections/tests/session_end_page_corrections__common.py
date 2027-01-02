"""A made-up home, Google Docs, claude and message sender for the tests of session_end_page_corrections."""

import contextlib
import io
import json
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.session_end_page_corrections.session_end_page_corrections import main

AGENTS = ["demo_manager", "demo_coder", "other_manager", "demo_test_manager", "demo_test_coder", "demo_test_coder_2", "test_systems_manager", "pinfo_manager"]
CONFIG: dict[str, Any] = {
    "agents": {name: {} for name in AGENTS},
    "session_end_page_corrections_on": True,
    "session_end_page_corrections_max_usd_a_day": 1000,
}
SENTENCE = "Keep the list in the drawer."
NEW_TEXT = "Keep the list in the cabinet."
Proposal = dict[str, str]
Fact = dict[str, Any]


class ProgramStopped(BaseException):
    """Stands for whatever ends the program halfway. Not an Exception, so that it can't pass for a second reader that failed."""


@dataclass
class Page:
    title: str
    owner: str | None
    tag: str
    text: str
    suggested_text: str | None = None
    revision: int | None = 1
    drive_values_error: str | None = None
    open_to_anyone: bool | None = False


def session_id(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def proposal(page: str, sentence: str = SENTENCE, new_text: str = NEW_TEXT, **fields: str) -> Proposal:
    return {"op": "change", "page": page, "sentence": sentence, "new_text": new_text, "problem": "The list has moved.", "evidence": "I looked."} | fields


def found_fact(page: str, fact: str = "The list is locked at night.", **fields: Any) -> Fact:
    return {"fact": fact, "page": page, "evidence": "I tried it.", "search_words": ["locked"]} | fields


def copy_answer(*proposals: Proposal, found_out: Sequence[Fact] = ()) -> str:
    return json.dumps({"proposals": proposals, "found_out": found_out, "not_followed": []})


def verdict(word: str, why: str = "I checked it.") -> str:
    return json.dumps({"output_state": "judged", "verdict": word, "why": why})


@dataclass
class World:
    home: Path
    now: datetime = datetime(2026, 1, 10, 20, 0, tzinfo=UTC)
    pages: dict[str, Page] = field(default_factory=dict)
    copy_answers: list[str | None] = field(default_factory=list)  # None: this copy's claude exits 1
    reader_answer: str = verdict("right")
    first_reader_answers: list[str] = field(default_factory=list)  # what the second reader answers before reader_answer
    stop_at: str | None = None  # the second reader's brief that holds this ends the program
    write_fault: Literal["after_writing", "before_writing", "nothing_changed"] | None = None
    reads_fail_after_write: bool = False
    writes_directly: bool = False  # as in a header line of a #suggest page
    edited_meanwhile: tuple[Page, str] | None = None  # a page, and the text that somebody gives it while the second reader reads
    refusing_owner: str | None = None
    calls: list[list[str]] = field(default_factory=list)
    list_folder_fails: bool = False
    copies_made: int = 0
    copies_leave_transcripts: bool = False
    briefs: list[str] = field(default_factory=list)
    writes: list[list[dict[str, Any]]] = field(default_factory=list)
    messages: list[tuple[str, str]] = field(default_factory=list)  # owner and text

    def set_config(self, **settings: Any) -> None:
        self.write_config(CONFIG | {f"session_end_page_corrections_{name}": value for name, value in settings.items()})

    def write_config(self, config: Any) -> None:
        path = self.home / ".config/nn-agents/nn-agents.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config))

    def add_page(self, title: str, owner: str | None = "demo_manager", tag: str = "#edit", body: str = SENTENCE) -> Page:
        text = f"Parent: [[demo__AA]] · {tag}\n\n\n# How it works\n\nThis line stays.\n{body}\nThis one stays too.\n"
        self.pages[title] = Page(title, owner, tag, text)
        return self.pages[title]

    def propose(
        self, *proposals: Proposal, agent: str = "demo_manager", session: str = session_id(1), answers: list[str | None] | None = None
    ) -> tuple[int, dict[str, Any]]:
        """The first copy gives the proposals and the second none, unless answers gives the answer of each copy."""
        self.copy_answers = [copy_answer(*proposals), copy_answer()] if answers is None else list(answers)
        transcript = self.home / ".claude/projects/demo" / f"{session}.jsonl"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        record = {"type": "user", "sessionId": session, "cwd": str(self.home), "message": {"role": "user", "content": "Do the work."}}
        transcript.write_text(json.dumps(record) + "\n")
        return self.main("propose", "--agent", agent, "--transcript", str(transcript))

    def find_out(self, *facts: Fact, agent: str = "demo_manager", session: str = session_id(1)) -> tuple[int, dict[str, Any]]:
        """propose, with a first copy that gives only these facts and a second that gives nothing."""
        return self.propose(agent=agent, session=session, answers=[copy_answer(found_out=facts), copy_answer()])

    def daily(self, *options: str) -> tuple[int, dict[str, Any]]:
        return self.main("daily", *options)

    def main(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = main(list(arguments), home=self.home, run=self.run, now=lambda: self.now)
        return exit_code, json.loads(stdout.getvalue())

    @property
    def log_path(self) -> Path:
        return self.home / ".local/state/NN_logs/pinfo/session_end_page_corrections/corrections.jsonl"

    def log(self, kind: str) -> list[dict[str, Any]]:
        lines = [json.loads(line) for line in self.log_path.read_text().splitlines()] if self.log_path.exists() else []
        return [line for line in lines if line["kind"] == kind]

    def calls_of(self, subcommand: str) -> list[list[str]]:
        return [command for command in self.calls if subcommand in command]

    def outcomes(self) -> list[str]:
        return [line["outcome"] for line in self.log("proposal")]

    def fact_outcomes(self) -> list[str]:
        return [line["outcome"] for line in self.log("fact")]

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        """Called like subprocess.run, in text mode."""
        self.calls.append(command)
        exit_code, stdout = self._answer(command, options.get("input") or "", options)
        if options.get("check") and exit_code:
            raise subprocess.CalledProcessError(exit_code, command, stdout, "")
        return subprocess.CompletedProcess(command, exit_code, stdout, "")

    def _answer(self, command: list[str], text: str, options: dict[str, Any]) -> tuple[int, str]:
        if "--fork-session" in command:
            assert "--resume" in command
            return self._copy(Path(options["cwd"]))
        if "--system-prompt-file" in command:
            self.briefs.append(text)
            if self.stop_at and self.stop_at in text:
                raise ProgramStopped
            if self.edited_meanwhile:
                page, page.text = self.edited_meanwhile
                page.revision = 2
            return 0, claude_output(
                self.first_reader_answers.pop(0) if self.first_reader_answers else self.reader_answer, session_id="reader", total_cost_usd=0.5
            )
        if any("send_named_agent_message" in part for part in command):
            assert "--can_wait" in command
            owner = command[command.index("--to") + 1]
            if owner == self.refusing_owner:
                return 2, json.dumps({"output_state": "error", "reasons": ["The message can't be kept."]})
            self.messages.append((owner, text))
            return 0, json.dumps({"output_state": "kept"})
        if "doc_change_list_apply" in command:
            return self._write(command, json.loads(text))
        if "list-folder" in command:
            return self._list_folder(command)
        assert "read" in command, f"unknown program: {command}"
        return self._read(command)

    def _copy(self, folder: Path) -> tuple[int, str]:
        self.copies_made += 1
        if self.copies_leave_transcripts:  # as claude names the folder for the one that it runs in
            transcript = self.home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder)) / f"copy-{self.copies_made}.jsonl"
            transcript.parent.mkdir(parents=True, exist_ok=True)
            transcript.write_text(json.dumps({"type": "user", "sessionId": transcript.stem, "message": {"role": "user", "content": "Look back."}}) + "\n")
        answer = self.copy_answers.pop(0)
        if answer is None:
            return 1, ""
        # No transcript with this session ID has a price.
        return 0, claude_output(answer, session_id=f"copy-{self.copies_made}")

    def _list_folder(self, command: list[str]) -> tuple[int, str]:
        assert "--open_to_anyone" in command
        if self.list_folder_fails:
            return 2, json.dumps({"output_state": "error", "reasons": ["Google gave no answer."]})
        files = [{"id": f"id-{page.title}", "name": page.title, "folder": "demo", "open_to_anyone": page.open_to_anyone} for page in self.pages.values()]
        return 0, json.dumps({"output_state": "ok", "folder_id": "id-folder", "files": files, "folders": []})

    def _find_page(self, command: list[str]) -> Page | None:
        """Like nn-gdocs, by title or ID, but in any letter case."""
        words = {word.lower() for word in command}
        return next((page for page in self.pages.values() if words & {page.title.lower(), f"id-{page.title}".lower()}), None)

    def _read(self, command: list[str]) -> tuple[int, str]:
        if self.reads_fail_after_write and self.writes:
            return 2, json.dumps({"output_state": "error", "reasons": ["Google gave no answer."]})
        page = self._find_page(command)
        if page is None:
            return 1, json.dumps({"output_state": "not_found", "reasons": ["No Google Doc has that title."]})
        text = page.suggested_text if page.suggested_text and "apply" in command else page.text
        header = page.text.split("# How it works")[0]
        result = {
            "output_state": "ok",
            "title": page.title,
            "document_id": f"id-{page.title}",
            "revision_id": page.revision and f"r{page.revision}",
            "text": text,
        }
        result |= {"owner": page.owner} | ({"drive_values_error": page.drive_values_error} if page.drive_values_error else {})
        return 0, json.dumps(result | {"how_to_change": f"{page.tag} doc: the rules.", "header_before_first_hr": header})

    def _write(self, command: list[str], changes: list[dict[str, Any]]) -> tuple[int, str]:
        page = self._find_page(command)
        assert page is not None
        if command[command.index("--expected-revision-id") + 1] != f"r{page.revision}":
            return 1, json.dumps({"output_state": "conflict", "changed": False, "reasons": ["The doc has changed since it was read."]})
        self.writes.append(changes)
        text = page.suggested_text or page.text
        # The mark of a heading or a bullet is no text, so it can't be found.
        has_mark = any(re.match(r"(#+|-) ", change["find"]) for change in changes)
        if has_mark or any(text.count(change["find"]) != 1 for change in changes):
            return 1, json.dumps({"output_state": "refused", "changed": False, "changes": [{"index": 0, "op": "replace", "status": "not_found"}]})
        if self.write_fault == "nothing_changed":
            return 0, json.dumps({"output_state": "applied", "changed": False, "write_mode": "EDIT", "changes": []})
        for change in changes:
            assert change["op"] == "replace"
            text = text.replace(change["find"], change["text"])
        suggests = page.tag == "#suggest" and "edit" not in command and not self.writes_directly
        if self.write_fault != "before_writing":
            if suggests:
                page.suggested_text = text
            else:
                page.text = text
        if self.write_fault:
            return 2, json.dumps({"output_state": "error", "reasons": ["Google gave no clear answer. The change may have been made."]})
        applied = [{"index": index, "op": "replace", "status": "applied"} for index in range(len(changes))]
        return 0, json.dumps({"output_state": "applied", "changed": True, "write_mode": "SUGGEST" if suggests else "EDIT", "changes": applied})
