"""Tests of changed_docs_cold_read. Google Docs, the readers and the messages are fakes; the records and snapshots are real files in a temporary home."""

import difflib
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.prose_review.changed_docs_cold_read.changed_docs_cold_read import main
from nn.pinfo.prose_review.cold_read.run_cold_read import run_cold_read
from nn.pinfo.prose_review.tests.kept_cases__common import NEW_TEXT, keep_cases, read_of, saving_lines, trying_line
from nn.pinfo.prose_review.tests.live_glossary__common import MARKS

NOW = datetime(2026, 12, 28, 13, tzinfo=UTC)  # 5:00 in the Pacific time zone
NEVER_READ_SINCE = datetime(2026, 12, 26, tzinfo=UTC)  # since when a doc waits that nobody has ever read, if it is there at the first run
FIRST_READ = "2026-12-01T00:00:00+00:00"
OLD_LINE = "An old line that stays."


HUNTS = ["defect_hunt", "defect_hunt_2"]
FULL = [*HUNTS, "sentence_restater"]
TERM_CHECKERS = ["misused_terms_checker", "paraphrased_terms_checker"]  # those that half of the reads get
CHANGED_PARAGRAPHS_LIMIT = 100  # changed_paragraphs_cold_reads in 24 hours
CHANGED_PARAGRAPHS_READ = "nn.pinfo.prose_review.changed_paragraphs_cold_read"
COMMENT_START = re.compile(r"Cold read(?: \((writing_guide_checker)\))?: ")


def fingerprint(text: str) -> str:
    return f"v1:{hashlib.sha256(text.encode()).hexdigest()[:16]}"


def lines(label: str, words: int) -> str:
    """Lines of four words each."""
    return "\n".join(f"New line {label} {number}." for number in range(words // 4))


def words_changed(old: str, new: str) -> int:
    """The fewest words added, removed or replaced, for texts like the ones here, in which the words that stay keep their order."""
    steps = difflib.SequenceMatcher(None, old.split(), new.split(), autojunk=False).get_opcodes()
    return sum(max(old_end - old_start, new_end - new_start) for kind, old_start, old_end, new_start, new_end in steps if kind != "equal")


def finding_ids(count: int) -> list[str]:
    """The IDs of a read's findings in the order in which it gives them out. The numbers in the owner's file run the other way."""
    return [f"f{number}" for number in range(count, 0, -1)]


def without_numbers(text: str) -> str:
    """The text of a comment in the owner's file, in which each finding begins with its number."""
    findings = [re.fullmatch(r"\[\d+\] (.+)", finding, re.DOTALL) for finding in text.split("\n\n")]
    assert all(findings), text
    return "\n\n".join(finding[1] for finding in findings if finding)


def full_read_fields(snapshot: dict) -> dict:
    return {field: value for field, value in snapshot.items() if field.startswith("full_read_")}


def kind_said(notice: str, name: str) -> str:
    """Whether the notice says that the doc's read was of the kind changed_paragraphs, fast or full."""
    (kind,) = {kind for line in notice.splitlines() if name in line for kind in re.findall(r"\b(changed_paragraphs|fast|full)\b", line)}
    return kind


def check_reminder_of_kept_cases(world: "World", notice: str, name: str, cases_file: Path) -> None:
    """The notice says how to try the doc's mended text on its kept cases: first a command that saves this text, and then one that tries it."""
    [(line, saved)] = saving_lines(notice, world.home / "reminder").items()
    assert saved == (NEW_TEXT, read_of(f"ID-{name}", "claude")) and line < trying_line(notice, cases_file)


def only_warned_about(output: dict, *names: str) -> bool:
    """Whether a run names these docs in warnings, and gives no reason for an error."""
    return not output.get("reasons") and all(name in " ".join(output["warnings"]) for name in names)


def activity(text_changed: float | None = 120, user_changed: int | None = None, user_commented: int | None = None) -> dict[str, str | None]:
    """When a doc was last changed or commented on, each in minutes before NOW. None: unknown, or never."""
    minutes = {"text_changed_at": text_changed, "user_changed_at": user_changed, "user_commented_at": user_commented}
    return {field: None if ago is None else (NOW - timedelta(minutes=ago)).isoformat() for field, ago in minutes.items()}


class World:
    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.capsys, self.now = home, capsys, NOW
        self.texts: dict[str, str] = {}  # by name; a doc's ID is ID-NAME
        self.marked_texts: dict[str, str] = {}  # the texts with their pending suggestions marked, for the docs that have any
        self.suggestions: dict[str, list[str]] = {}  # the text of each pending suggestion of these docs; of a link, only its words
        self.owners: dict[str, str | None] = {}  # tools_manager for every other doc
        self.folders: dict[str, str] = {}  # tools for every other doc
        self.exempt_docs: set[str] = set()
        self.drive: dict[str, dict[str, str | None]] = {}  # last_full_review in Drive: time and fingerprint
        self.gives_fingerprint = True  # whether check_cold_read does
        self.drive_problem: str | None = None
        self.findings: dict[str, tuple[list[dict], list[dict]]] = {}  # what the readers find: placed and unplaced
        self.failing: dict[tuple[str, str], list[str]] = {}  # the readers that fail in the fast or full read of a doc, so that it doesn't count
        self.unparsed: set[str] = set()  # those of them that give an unparsed_answer; the others give an error
        self.readers = ["defect_hunt"]  # that answer in a fast read
        self.failed_readers, self.cold_read_warnings = [], []  # of a read that counts
        self.draws: list[float] = []  # what the next lots give; after them, each gives 0.9
        self.times_drawn = 0
        self.term_checkers: list[list[str]] = []  # the readers that each fast or full read was given with --with_reader
        self.term_checkers_fail = False
        self.finders: dict[str, str] = {}  # by its problem: the reader of a finding, if it is none of those that the start of its comment tells
        self.anchors: dict[str, str] = {}  # by its problem: the quote of a finding whose comment covers the quotes of others too
        self.joined: dict[str, list[dict]] = {}  # by the problem of a finding: those that were joined into it
        self.without_run_line: set[str] = set()  # the docs whose reads can't write their line in the log of reviews
        self.settled_by: dict[str, str | None] = {}  # by doc: NN_REVIEW_SETTLED_BY in the environment of its last read
        self.while_reading: dict[str, Callable[[], object]] = {}  # what happens during the next read of a doc
        self.before_reading: dict[str, Callable[[], object]] = {}  # what happens before run_cold_read checks a doc the next time
        self.refused_reads: list[tuple[str, str]] = []  # the reads that run_cold_read refused, because the changed promises of a contract are unchecked
        self.send_problem: str | None = None
        self.activity: dict[str, dict[str, str | None]] = {}  # activity() for every other doc
        self.modified: dict[str, tuple[str, str]] = {}  # each doc's text when it was last listed, and its modifiedTime
        self.list_fails = False  # whether list-folder does
        self.failing_checks: set[str] = set()  # the docs for which check_cold_read fails
        self.checks: set[str] = set()  # the docs for which check_cold_read was called
        self.changed_paragraphs_findings: dict[str, list[dict]] = {}
        self.failing_changed_paragraphs: set[str] = set()  # the docs whose changed_paragraphs_cold_read fails
        self.unreadable: set[str] = set()  # the docs for which nn-gdocs read fails
        self.reads: list[tuple[str, str]] = []  # each doc, and changed_paragraphs, fast or full
        self.without_codex: list[str] = []  # the docs whose fast read was started with --without_codex
        self.notices: list[tuple[str, str]] = []
        self.refused: list[list[str]] = []  # commands that the job must not give nn-gdocs
        self.snapshots = home / ".local/state/nn-agents/cold_reads"
        self.snapshots.mkdir(parents=True)
        self.review_log = home / ".local/state/NN_logs/pinfo/prose_review/review_results"
        self.uses_folder = home / ".local/state/NN_logs/operations/skill_mini_agent_doc_uses"
        self.uses_folder.mkdir(parents=True)
        self.queue_log = home / ".local/state/NN_logs/pinfo/prose_review/changed_docs_cold_read/queue.jsonl"
        self.save_uses({})
        (home / ".config/nn-agents").mkdir(parents=True)
        agents = ["tools_manager", "docs_manager", "agent_systems_manager", "pinfo_manager", "nn-leader"]
        (home / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"agents": {agent: {} for agent in agents}}))

    def add_doc(self, name: str, new_words: int, **snapshot: object) -> None:
        """A doc that has got new_words since its last read."""
        self.save_snapshot(name, FIRST_READ, OLD_LINE, **snapshot)
        self.texts[name] = f"{OLD_LINE}\n{lines(name, new_words)}"

    def save_snapshot(self, name: str, read_at: str, text: str, **more: object) -> None:
        record = {"doc_id": f"ID-{name}", "title": name, "read_at": read_at, "revision_id": "R", "text": text, "session_id": None}
        record |= {"readers": ["defect_hunt"], "models": ["some-model"], "context": "minimal"}
        if "full_read_text" in more:
            record |= {"full_read_at": FIRST_READ, "full_read_fingerprint": fingerprint(str(more["full_read_text"])), "full_read_session_id": None}
        record |= more
        (self.snapshots / f"ID-{name}.json").write_text(json.dumps(record))

    def read_snapshot(self, name: str) -> dict:
        return json.loads((self.snapshots / f"ID-{name}.json").read_text())

    def save_uses(self, uses: dict[str, int]) -> None:
        """How often agents read each doc: every other doc in each of the two newest weeks, and other counts in the files that don't count."""
        misleading = {name: 1000 - count for name, count in uses.items()}
        files = {"2026-12-07_to_2026-12-14": dict([*uses.items()][::2]), "2026-12-14_to_2026-12-21": dict([*uses.items()][1::2])}
        files |= {"2026-11-30_to_2026-12-07": misleading, "2026-12-14_to_2026-12-22": misleading}
        for dates, counts in files.items():
            summary = {"doc": {name: {"uses": count, "sessions": 1} for name, count in counts.items()}}
            (self.uses_folder / f"{dates}.json").write_text(json.dumps({"summary": summary}))

    def save_drive(self, name: str, time: str, text: str) -> None:
        self.drive[name] = {"time": time, "fingerprint": fingerprint(text)}

    def runner(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        if "--doc" in command:
            environment = kwargs.get("env") or os.environ
            self.settled_by[command[command.index("--doc") + 1].removeprefix("ID-")] = environment.get("NN_REVIEW_SETTLED_BY")
        if any(word.startswith(CHANGED_PARAGRAPHS_READ) for word in command):
            code, output = self._changed_paragraphs_cold_read(command)
        else:
            code, output = self._cold_read(command) if "--doc_change_list_file" in command else self._nn_gdocs(command[3:])
        return subprocess.CompletedProcess(command, code, json.dumps(output), "")

    def _nn_gdocs(self, words: list[str]) -> tuple[int, dict]:
        if words[0] == "list-folder" and self.list_fails:
            return 2, {"output_state": "error", "reasons": ["Google doesn't answer"]}
        if words[0] == "list-folder":
            return 0, {"output_state": "ok", "files": [self._listed(name, "--drive_values" in words) for name in self.texts]}
        (name,) = (word.removeprefix("ID-") for word in words if word.startswith("ID-"))
        text = self.texts[name]
        if words[0] == "read" and name in self.unreadable:
            return 2, {"output_state": "error", "reasons": ["Google doesn't answer"]}
        if words[0] == "read":
            assert " ".join(MARKS) in " ".join(words), "without the marks, nobody can tell which words are only suggested"
            marked = self.marked_texts.get(name, text)
            if "--link_addresses" not in words:  # then a link to an NN doc by its title shows only the title
                marked = re.sub(r"\[(\w+)\]\(https://docs\.google\.com/[^)]*\)", r"[[\1]]", marked)
            answer = {"output_state": "ok", "title": name, "text": marked, "owner": self.owners.get(name, "tools_manager")}
            kinds = {text: "deletion" if f"[-SUGGESTED_DEL:{text}]" in marked else "insertion" for text in self.suggestions.get(name, [])}
            return 0, answer | {"suggestions": [{"type": kind, "text": text} for text, kind in kinds.items()]}
        options = dict(zip(words[2::2], words[3::2], strict=False))
        if words[0] == "doc_full_review_record" and {"--time"} <= set(options) <= {"--time", "--fingerprint"}:
            assert re.fullmatch(r"[\d-]{10}T\d\d:\d\dZ", options["--time"])
            if self.drive_problem:
                return 2, {"output_state": "error", "reasons": [self.drive_problem]}
            if name not in self.drive or self.drive[name]["time"][:16] <= options["--time"][:16]:  # both in UTC, and an older one can be only a day
                self.drive[name] = {"time": options["--time"], "fingerprint": options.get("--fingerprint")}
            return 0, {"output_state": "ok", "changed": True, "header_changes": []}
        if words[0] != "check_cold_read":
            self.refused.append(words)
            return 2, {"output_state": "error", "reasons": ["not for this job"]}
        self.checks.add(name)
        if name in self.failing_checks:
            return 2, {"output_state": "error", "reasons": ["Google doesn't answer"]}
        answer = {"doc_id": f"ID-{name}", "title": name, "text": text, "words_changed": None, "words_unread": None, "read_at": None, "reasons": []}
        answer["fingerprint"] = fingerprint(text) if self.gives_fingerprint else None
        if "--with_activity" in words:
            answer["activity"] = self.activity.get(name, activity())
        if name in self.exempt_docs:
            return 0, {"output_state": "exempt", **answer}
        if not (self.snapshots / f"ID-{name}.json").exists():
            return 1, {"output_state": "never", **answer}
        snapshot = self.read_snapshot(name)
        changed = words_changed(snapshot["text"], text)
        unread = min(changed, words_changed(snapshot.get("text_at_changed_paragraphs_cold_read", snapshot["text"]), text))
        state = "changed" if changed > 100 else "changed_a_little" if unread > 10 else "current"
        answer |= {"read_at": snapshot["read_at"], "words_changed": min(changed, 101), "words_unread": min(unread, 11)}  # as the real one counts
        return int(state != "current"), {"output_state": state, **answer}

    def _listed(self, name: str, drive_values: bool) -> dict:
        file = {"id": f"ID-{name}", "name": name, "folder": self.folders.get(name, "tools"), "mimeType": "application/vnd.google-apps.document"}
        if name not in self.modified or self.modified[name][0] != self.texts[name]:
            self.modified[name] = (self.texts[name], self.now.isoformat())
        file["modifiedTime"] = self.modified[name][1]
        if drive_values:
            owner = self.owners.get(name, "tools_manager")
            file["drive_values"] = {"owner": owner, "owner_is_chosen": False, "last_full_review": self.drive.get(name), "user_approval": None}
        return file

    def _changed_paragraphs_cold_read(self, command: list[str]) -> tuple[int, dict]:
        """What changed_paragraphs_cold_read --doc prints and saves (the contract, section 5)."""
        words = command[next(place for place, word in enumerate(command) if word.startswith(CHANGED_PARAGRAPHS_READ)) + 1 :]
        words.remove("--no_hurry")
        options = dict(zip(words[::2], words[1::2], strict=True))
        name = options["--doc"].removeprefix("ID-")
        assert options == {"--doc": f"ID-{name}", "--account": "claude"}
        self.reads.append((name, "changed_paragraphs"))
        self.while_reading.pop(name, lambda: None)()
        if name in self.failing_changed_paragraphs:
            return 2, {"output_state": "error", "reasons": ["a reader failed: it broke."], "findings": [], "cost_usd": 0.3}
        check = self._nn_gdocs(["check_cold_read", f"ID-{name}"])[1]
        state = check["output_state"]
        if state == "changed" and name.endswith("__contract") and check["words_unread"] > 10:
            state = "changed_a_little"  # the changed paragraphs of a contract are read in this case too
        if state in ("never", "changed"):
            return 1, {"output_state": "whole_read_due", "reasons": [f"run run_cold_read --doc ID-{name}"]}
        if state != "changed_a_little":
            return 0, {"output_state": state}
        saved = self.read_snapshot(name) | {
            "text_at_changed_paragraphs_cold_read": self.texts[name],
            "changed_paragraphs_cold_read_at": self.now.isoformat(),
            "changed_paragraphs_cold_read_session_id": None,
        }
        saved.pop("changed_paragraphs_cold_read_fixes_included", None)
        (self.snapshots / f"ID-{name}.json").write_text(json.dumps(saved))
        given = self.changed_paragraphs_findings.get(name, [])
        findings = [finding | {"id": found_id, "found_by": ["place_reader"]} for finding, found_id in zip(given, finding_ids(len(given)), strict=True)]
        output = {"title": name, "model": "some-model", "changed_paragraphs": 3, "places": 1, "readers": 1, "page_reader": True, "new_names": []}
        output |= {"findings": findings, "cost_usd": 0.3, "cost_usd_by_reader": {"place_reader": 0.2, "general_prompt_reader": 0.1}, "wall_s": 9.5}
        output |= {"general_prompt_readers": {"started": 1, "answered": 1}, "repeats_judge_cost_usd": 0, "review_run_id": self.run_id(name)}
        return int(bool(findings)), {"output_state": "findings_listed" if findings else "clean", **output}

    def _cold_read(self, command: list[str]) -> tuple[int, dict]:
        name = command[command.index("--doc") + 1].removeprefix("ID-")
        kind = "full" if "--full" in command else "fast"
        assert "--allow_unchecked_promises" not in command
        self.before_reading.pop(name, lambda: None)()
        check = self._nn_gdocs(["check_cold_read", f"ID-{name}"])[1]
        if name.endswith("__contract") and check["output_state"] in ("changed", "changed_a_little") and check["words_unread"] > 10:
            self.refused_reads.append((name, kind))
            return 1, {"output_state": "changed_promises_unchecked", "reasons": [f"run changed_paragraphs_cold_read --doc ID-{name}"]}
        self.reads.append((name, kind))
        spares_codex = "--without_codex" in command
        assert not (spares_codex and kind == "full"), "a bad argument"
        self.without_codex += [name] * spares_codex
        self.while_reading.pop(name, lambda: None)()
        added = sorted(command[place + 1] for place, word in enumerate(command) if word == "--with_reader")
        self.term_checkers.append(added)
        no_read = self.failing.get((name, kind), [])
        failed = no_read or self.failed_readers
        answered = [reader for reader in (FULL if kind == "full" else ["sentence_restater"] if spares_codex else self.readers) if reader not in failed]
        if added and self.term_checkers_fail:
            failed = [*failed, *added]
        else:
            answered += added
        changes, unplaced = self.findings.get(name, ([], []))
        out = Path(command[command.index("--doc_change_list_file") + 1])
        out.write_text(json.dumps([{"op": "comment", "doc": name, **change} for change in changes]))
        found_by_file = out.with_name(f"{out.stem}__found_by.json")
        found_by_file.write_text(json.dumps(self._found_by(changes, unplaced)))
        output = {
            "unplaced": unplaced,
            "found_by_file": str(found_by_file),
            "repeats_judge_cost_usd": 0,
            "review_run_id": self.run_id(name),
            "header": "Parent: tools__AA · Status: #not_user_approved",
            "readers": [{"reader": reader, "output_state": "answered", "cost_usd": 0.2} for reader in answered]
            + [{"reader": reader, "output_state": "unparsed_answer" if reader in self.unparsed else "error", "cost_usd": None} for reader in failed],
        }
        if no_read:
            return 2, {"output_state": "error", "reasons": [f"the {reader} reader failed (error): it broke." for reader in no_read], **output}
        self._save_read(name, kind, answered)
        said = [*self.cold_read_warnings, *(["codex was left out on request"] if spares_codex else [])]
        said += [f"the {reader} reader failed (error): it broke." for reader in added if self.term_checkers_fail]
        warnings = {"warnings": said} if said else {}
        return int(bool(changes)), {"output_state": "findings_listed" if changes else "clean", **output, **warnings}

    def _found_by(self, changes: list[dict], unplaced: list[dict]) -> list[dict]:
        """What stands in found_by.json (the contract, section 10): one object for each finding of the doc_change_list and of unplaced, in that order."""
        found = []
        for change in changes:
            for text in re.split(r"\n\n(?=Cold read)", change["text"]):
                start = COMMENT_START.match(text)
                problem = text[start.end() :]
                found.append((self.anchors.get(problem, change["find"]), problem, self.finders.get(problem, start[1] or "defect_hunt")))
        found += [(one["anchor"], one["problem"], "writing_guide_checker" if one["from_writing_guide"] else "defect_hunt") for one in unplaced]
        return [
            {"id": found_id, "anchor": anchor, "problem": problem, "found_by": [reader], "joined": self.joined.get(problem, [])}
            for (anchor, problem, reader), found_id in zip(found, finding_ids(len(found)), strict=True)
        ]

    def draw(self) -> float:
        self.times_drawn += 1
        return self.draws.pop(0) if self.draws else 0.9

    def run_id(self, name: str) -> str | None:
        return None if name in self.without_run_line else f"run-{name}"

    def outcome_lines(self) -> list[dict]:
        """Those in the log of reviews, without their times."""
        file = self.review_log / "outcomes.jsonl"
        lines = [json.loads(line) for line in file.read_text().splitlines()] if file.is_file() else []
        assert all(datetime.fromisoformat(line.pop("at")).utcoffset() == timedelta(0) for line in lines)
        return lines

    def _save_read(self, name: str, kind: str, readers: list[str]) -> None:
        """The snapshot that run_cold_read saves (the contract, section 1)."""
        path, more = self.snapshots / f"ID-{name}.json", {}
        if kind == "full":
            more = {"full_read_text": self.texts[name], "full_read_at": self.now.isoformat()}
            more["full_read_check_version"] = run_cold_read.FULL_READ_CHECK_VERSION
            if not self.gives_fingerprint:
                more["full_read_fingerprint"] = None
        elif path.exists():
            earlier = self.read_snapshot(name)
            if "full_read_text" in earlier:
                more = full_read_fields(earlier)
        self.save_snapshot(name, self.now.isoformat(), self.texts[name], readers=readers, **more)

    def send(self, owner: str, text: str) -> str | None:
        self.notices.append((owner, text))
        return self.send_problem

    def command(self, *argv: str) -> tuple[int, dict]:
        code = main(list(argv), home=self.home, now=lambda: self.now, runner=self.runner, send=self.send, draw=self.draw)
        return code, json.loads(self.capsys.readouterr().out)

    def start(self, hours_later: float = 0, *options: str) -> tuple[int, dict]:
        """What the timer does, this many hours later."""
        self.now += timedelta(hours=hours_later)
        self.reads, self.notices = [], []
        return self.command("run", *options)

    def run_next_day(self) -> tuple[int, dict]:
        return self.start(24)

    def run_next_day_and_each_hour(self, starts: int) -> list[tuple[int, dict]]:
        """So many starts, the first of them a day later. Keeps the reads and the notices of all of them."""
        self.now += timedelta(hours=23)
        self.reads, self.notices, answers = [], [], []
        for _ in range(starts):
            self.now += timedelta(hours=1)
            answers.append(self.command("run"))
        return answers

    def queue(self) -> list[dict]:
        """The queue that a dry run gives now, with waiting_since as a time."""
        queue = self.command("run", "--dry_run")[1]["queue"]
        assert all(set(entry) == {"doc", "read", "words_changed", "waiting_since"} for entry in queue)
        return [entry | {"waiting_since": datetime.fromisoformat(entry["waiting_since"])} for entry in queue]

    def queue_lines(self) -> list[dict]:
        return [json.loads(line) for line in self.queue_log.read_text().splitlines()]

    def save_queue_lines(self, *lines: tuple[float, int, int]) -> None:
        """Each with its age in days, its queue_length and its reads_per_run."""
        self.queue_log.parent.mkdir(parents=True, exist_ok=True)
        more = {"docs_held_back_by_owner_limit": 0, "owners_with_two_unrecorded_docs": [], "longest_waiting_doc": None, "longest_waiting_since": None}
        records = [
            {"at": (self.now - timedelta(days=days)).isoformat(), "queue_length": length, "reads_per_run": reads, **more} for days, length, reads in lines
        ]
        self.queue_log.write_text("".join(f"{json.dumps(record)}\n" for record in records))

    def edit(self, name: str, label: str, new_words: int) -> None:
        """Someone other than the user adds words to the doc now."""
        self.texts[name] += f"\n{lines(label, new_words)}"
        self.activity[name] = activity() | {"text_changed_at": self.now.isoformat()}

    def run_changed_paragraphs_cold_reads(self, *options: str, minutes_later: int = 0) -> tuple[int, dict]:
        self.now += timedelta(minutes=minutes_later)
        self.reads, self.notices, self.checks = [], [], set()
        return self.command("run_changed_paragraphs_cold_reads", *options)

    def docs_read(self, kind: str) -> list[str]:
        return sorted(name for name, read in self.reads if read == kind)

    def sent_findings(self) -> dict[str, list[str]]:
        """The text of each finding in the files of findings, by doc, without the numbers."""
        files = (self.home / ".local/state/changed_docs_cold_read/findings").iterdir()
        found = [finding for file in files for finding in json.loads(file.read_text())]
        return {name: [without_numbers(finding["text"]) for finding in found if finding["doc"].removeprefix("ID-") == name] for name in self.texts}


@pytest.fixture
def world(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    monkeypatch.setenv("NN_GDOCS_BIN", "nn-gdocs")
    made = World(tmp_path, capsys)
    yield made
    assert made.refused == []


def comment(quote: str, *problems: str, start: str = "Cold read: ") -> dict:
    return {"find": quote, "text": "\n\n".join(f"{start}{problem}" for problem in problems)}


def changed_paragraphs_finding(anchor: str | None, problem: str, anchor_found: bool = True) -> dict:
    return {"section": None, "anchor": anchor, "problem": problem, "anchor_found": anchor_found and anchor is not None}


def test_a_doc_that_is_due_for_a_day_is_read_and_its_owner_gets_the_findings_worth_a_look(world):
    world.add_doc(
        "a__notes", 120, text_at_changed_paragraphs_cold_read=f"{OLD_LINE}\nNew line a__notes 0.\nNew line a__notes 1."
    )  # what a changed_paragraphs_cold_read saw still counts as new
    world.add_doc("b__notes", 160)
    world.add_doc("current__notes", 88)
    world.add_doc("tools__AA", 160)  # in changed_docs_cold_read_left_out.json
    world.findings["a__notes"] = (
        [
            comment("New line a__notes 1", "Who does this?", 'Bad name: "line".', "Why?"),
            comment(f"3. {OLD_LINE}", "Which line?", 'Bad name: "old".'),
            comment("Status: #not_user_approved", "What is not_user_approved?", 'Bad name: "not_user_approved".'),
            comment("Parent: tools__AA", "Missing: the owner.", start="Cold read (writing_guide_checker): "),
            comment(OLD_LINE, "Wrong audience: this is for testers.", start="Cold read (writing_guide_checker): "),
            comment(f"| {OLD_LINE} | New line a__notes 0. |", "Which row?"),
        ],
        [
            {"from_writing_guide": False, "anchor": "New line", "problem": "Where is it?", "reason": "occurs 10 times"},
            {"from_writing_guide": False, "anchor": None, "problem": "What is missing?", "reason": "the anchor is empty"},
            {"from_writing_guide": False, "anchor": OLD_LINE, "problem": "Which old line?", "reason": "occurs 2 times"},
            {"from_writing_guide": True, "anchor": OLD_LINE, "problem": "Missing: a heading.", "reason": "occurs 2 times"},
        ],
    )
    [cases_file] = keep_cases(world.home, "a__notes")
    assert world.command("run")[0] == 0 and world.reads == []

    (code, output), (code_of_b, output_of_b) = world.run_next_day_and_each_hour(2)

    numbers = ["queue_length", "docs_held_back_by_owner_limit", "reads_per_run", "reads_left_out_because"]
    assert code_of_b == 0 and output_of_b["sent"] == [] and [output_of_b[number] for number in numbers] == [0, 0, 1, None]
    assert code == 1 and output["sent"] == [{"doc": "a__notes", "owner": "tools_manager", "findings": 11}]
    assert [output[number] for number in numbers] == [1, 0, 1, None]
    assert world.reads == [("a__notes", "fast"), ("b__notes", "fast")]  # by title, though b__notes has more changed words
    [(owner, notice)] = world.notices
    assert owner == "tools_manager" and "record_findings_taken ID-a__notes --taken_numbers" in notice and "--real_fault_numbers" in notice
    assert "b__notes" not in notice
    check_reminder_of_kept_cases(world, notice, "a__notes", cases_file)
    [findings_file] = (world.home / ".local/state/changed_docs_cold_read/findings").iterdir()
    assert str(findings_file) in notice
    assert [finding["text"] for finding in json.loads(findings_file.read_text())] == [
        '[1] Cold read: Who does this?\n\n[2] Cold read: Bad name: "line".\n\n[3] Cold read: Why?',
        '[4] Cold read: Bad name: "old".',
        '[5] Cold read: Bad name: "not_user_approved".',
        "[6] Cold read (writing_guide_checker): Missing: the owner.",
        "[7] Cold read (writing_guide_checker): Wrong audience: this is for testers.",
        "[8] Cold read: Which row?",
        "[9] Where is it?",
        "[10] What is missing?",
        "[11] Missing: a heading.",
    ]


def test_a_doc_that_its_owner_had_read_in_between_waits_another_day(world):
    world.add_doc("a__notes", 120)
    world.command("run")
    world.save_snapshot("a__notes", world.now.isoformat(), OLD_LINE)
    world.run_next_day()
    assert world.reads == []
    world.run_next_day()
    assert world.reads == [("a__notes", "fast")]


def test_after_record_findings_taken_the_fixes_do_not_make_the_doc_due_again(world):
    world.add_doc("a__notes", 120)
    world.findings["a__notes"] = ([comment("New line a__notes 1", "Who does this?"), comment("New line a__notes 2", "When?")], [])
    world.command("run")
    world.run_next_day()
    world.texts["a__notes"] += "\nfix" * 150
    world.run_next_day()
    world.run_next_day()
    assert world.reads == []  # its owner hasn't recorded anything yet

    assert record_findings_taken(world, "a__notes", 1, real_faults=2) == 1
    assert record_findings_taken(world, "a__notes", 2, real_faults=1) == 0

    text_after_fixes = world.texts["a__notes"]
    assert world.read_snapshot("a__notes")["text"] == text_after_fixes
    world.texts["a__notes"] += "\nlater" * 150
    assert record_findings_taken(world, "a__notes", 2, real_faults=1) == 0
    assert world.read_snapshot("a__notes")["text"] == text_after_fixes
    code, report = world.command("findings_taken_report")
    assert code == 0 and [report[key] for key in ("docs_read", "findings_of_recorded_reads", "taken", "real_faults", "not_recorded_yet")] == [1, 2, 2, 1, []]


def test_a_warning_without_a_failed_reader_is_no_failure(world):
    world.add_doc("a__notes", 120)
    world.cold_read_warnings = ["the live glossary couldn't be read."]
    world.command("run")
    code, output = world.run_next_day()
    assert code == 0 and output["reasons"] == [] and "live glossary" in output["warnings"][0]


def test_when_another_reader_stood_in_the_findings_are_sent_the_run_says_so_and_the_report_keeps_it_apart(world):
    for name in ("a__notes", "b__notes"):
        world.add_doc(name, 120)
        world.findings[name] = ([comment(f"New line {name} 1", "Who does this?")], [])
    world.owners["b__notes"] = "docs_manager"
    world.command("run")
    del world.texts["b__notes"]
    world.run_next_day()
    world.add_doc("b__notes", 120)
    world.readers, world.failed_readers, world.cold_read_warnings = (
        ["sentence_restater"],
        ["defect_hunt"],
        ["the defect_hunt reader failed (error): no credits."],
    )
    world.run_next_day()
    code, output = world.run_next_day()
    assert code == 1 and [sent["doc"] for sent in output["sent"]] == ["b__notes"]
    assert only_warned_about(output, "b__notes") and "no credits" in " ".join(output["warnings"])
    assert record_findings_taken(world, "a__notes", 1, real_faults=1) == record_findings_taken(world, "b__notes", 0) == 0
    teams = world.command("findings_taken_report")[1]["by_readers"]
    assert {team: counts["taken"] for team, counts in teams.items()} == {"defect_hunt": 1, "sentence_restater": 0}


def test_record_findings_taken_leaves_a_newer_read_alone(world):
    world.add_doc("a__notes", 120)
    world.findings["a__notes"] = ([comment("New line a__notes 1", "Who does this?")], [])
    world.command("run")
    world.run_next_day()
    world.save_snapshot("a__notes", (world.now + timedelta(hours=1)).isoformat(), "What the newer read saw.")
    assert record_findings_taken(world, "a__notes", 1) == 0
    assert world.read_snapshot("a__notes")["text"] == "What the newer read saw."


def test_a_failed_read_or_notice_is_an_error_and_is_tried_again(world):
    world.add_doc("a__notes", 120)
    world.add_doc("b__notes", 120)
    for name in ("a__notes", "b__notes"):
        world.findings[name] = ([comment(f"New line {name} 1", "Who does this?")], [])
    world.owners["b__notes"] = "docs_manager"
    world.failing, world.send_problem = {("a__notes", "fast"): ["defect_hunt", "sentence_restater"]}, "no session"
    world.command("run")
    world.add_doc("c__HLD", 148, full_read_text=OLD_LINE)
    (code_of_a, output_of_a), (code_of_b, output_of_b) = world.run_next_day_and_each_hour(2)
    assert code_of_a == code_of_b == 2 and world.reads == [("a__notes", "fast"), ("b__notes", "fast")]
    assert "a__notes" in " ".join(output_of_a["reasons"]) and "docs_manager" in " ".join(output_of_b["reasons"])

    world.failing, world.send_problem = {}, None
    world.now += timedelta(days=1)
    world.reads, world.notices = [], []
    world.add_doc("d__HLD", 120, full_read_text=OLD_LINE)  # the dry run is the first to see it
    files_before = {path: path.read_bytes() for path in world.home.rglob("*") if path.is_file()}
    code, plan = world.command("run", "--dry_run")
    assert code == 1 and plan["to_send"] == ["b__notes"]
    assert [plan[number] for number in ("queue_length", "docs_held_back_by_owner_limit", "reads_per_run")] == [2, 0, 1]
    assert [(doc["doc"], doc["read"], doc["words_changed"]) for doc in plan["queue"]] == [("a__notes", "fast", 101), ("c__HLD", "full", 101)]
    assert [(doc["doc"], doc["read"], doc["words_changed"]) for doc in plan["to_read"]] == [("a__notes", "fast", 101)]
    assert world.reads == world.notices == []
    assert {path: path.read_bytes() for path in world.home.rglob("*") if path.is_file()} == files_before

    code, output = world.command("run")
    assert code == 1 and world.reads == [("a__notes", "fast")]
    notices = dict(world.notices)
    assert len(world.notices) == 2 and "ID-a__notes" in notices["tools_manager"] and "ID-b__notes" in notices["docs_manager"]
    assert "b__notes" not in notices["tools_manager"] and "a__notes" not in notices["docs_manager"]
    assert sorted(sent["doc"] for sent in output["sent"]) == ["a__notes", "b__notes"]
    assert world.start(1)[0] == 0 and world.reads == [("c__HLD", "full")]


# Full reads

PRESENT = f"{OLD_LINE}\n{lines('new', 120)}"
NEARLY = f"{OLD_LINE}\n{lines('new', 28)}"  # 92 words less
OTHER = "Another text."
NEW_LINES = lines("new", 120).splitlines()
# 98 words away from PRESENT, though few of its words stand in the same order: three lines have moved, and the others have three other words each
REARRANGED = "\n".join([OLD_LINE, *NEW_LINES[-3:], *(line.replace("New line new", "Some words here") for line in NEW_LINES[:-3])])


@pytest.mark.parametrize(
    ("title", "snapshot", "text_in_drive", "read"),
    [
        ("both__HLD", {"text": OLD_LINE, "full_read_text": OLD_LINE}, None, "full"),
        ("since_full__HLD", {"text": PRESENT, "full_read_text": OLD_LINE}, None, "full"),
        ("little__HLD", {"text": NEARLY, "full_read_text": NEARLY}, OTHER, None),
        ("rearranged__HLD", {"text": PRESENT, "full_read_text": REARRANGED}, OTHER, None),
        ("by_full__HLD", {"text": NEARLY, "readers": FULL}, OTHER, "full"),
        ("by_fast__HLD", {"text": NEARLY}, OTHER, "full"),
        ("day_in_drive__HLD", {"text": OLD_LINE, "full_read_text": OLD_LINE}, OTHER, "full"),
        ("in_drive__HLD", {"text": PRESENT}, PRESENT, None),
        ("both_but_in_drive__HLD", {"text": OLD_LINE, "full_read_text": OLD_LINE}, PRESENT, "fast"),
        ("not_in_drive__HLD", {"text": PRESENT}, None, "full"),
        ("never__HLD", None, None, "full"),
        ("never_but_in_drive__HLD", None, PRESENT, "fast"),
        ("some__notes", {"text": OLD_LINE}, None, "fast"),
        ("some__instructions", None, None, "full"),
        ("archived__notes", None, None, None),
        ("exempt__notes", None, None, None),
    ],
)
def test_which_read_a_settled_doc_gets(world, title: str, snapshot: dict[str, Any] | None, text_in_drive: str | None, read: str | None):
    """Drive can have only the day of the last full review."""
    world.texts[title] = PRESENT
    world.folders["archived__notes"], world.exempt_docs = "archived", {"exempt__notes"}
    if snapshot:
        world.save_snapshot(title, FIRST_READ, **snapshot)
    if text_in_drive:
        world.save_drive(title, "2026-11-20" if title == "day_in_drive__HLD" else FIRST_READ, text_in_drive)
    assert world.command("run")[0] == 0 and world.reads == []
    assert world.run_next_day()[0] == 0 and world.reads == ([(title, read)] if read else [])


def test_a_doc_has_settled_once_it_has_kept_its_text_for_a_day_but_for_100_words(world):
    world.add_doc("busy__HLD", 0, full_read_text=OLD_LINE)
    world.add_doc("calm__HLD", 120, full_read_text=OLD_LINE)
    reads = []
    for day in range(4):
        if day < 3:
            world.texts["busy__HLD"] += f"\n{lines(f'day_{day}', 120)}"
        if day == 1:
            world.texts["calm__HLD"] += f"\n{lines('more', 88)}"
        assert [code for code, _ in world.run_next_day_and_each_hour(2)] == [0, 0]
        reads.append(sorted(world.reads))
    assert reads == [[], [("busy__HLD", "fast"), ("calm__HLD", "full")], [], [("busy__HLD", "full")]]


def add_doc_due_for_full_only(world: World, name: str = "only_full__HLD") -> str:
    world.texts[name] = text = f"{OLD_LINE}\n{lines('only_full', 300)}"
    world.save_snapshot(name, FIRST_READ, text, full_read_text=OLD_LINE)
    return name


@pytest.mark.parametrize("uses", ["known", "no file", "not JSON"])
def test_of_the_docs_that_wait_since_one_day_those_that_agents_read_most_often_go_first(world, uses: str):
    """If nobody knows how often agents read them, their titles do, and never the number of changed words."""
    names = [f"both_{number}__HLD" for number in range(5)]
    for number, name in reversed([*enumerate(names)]):
        world.add_doc(name, 140 + 4 * number, full_read_text=OLD_LINE)
    world.save_uses(dict(zip(names, (0, 1, 2, 2, 99), strict=True)))  # of the two that are read equally often, the first by title goes first
    if uses == "no file":
        for path in world.uses_folder.iterdir():
            path.unlink()
    elif uses == "not JSON":
        (world.uses_folder / "2026-12-14_to_2026-12-21.json").write_text("not JSON")
    world.command("run")
    answers = world.run_next_day_and_each_hour(5)
    expected = [names[number] for number in ((4, 2, 3, 1, 0) if uses == "known" else range(5))]
    assert world.reads == [(name, "full") for name in expected]
    assert all(code == 0 and bool(output.get("warnings")) == (uses != "known") for code, output in answers)


def test_a_full_read_without_one_of_its_defect_hunts_counts(world):
    world.add_doc("a__HLD", 120, full_read_text=OLD_LINE)
    world.findings["a__HLD"] = ([comment("New line a__HLD 1.", "Who does this?")], [])
    world.failed_readers, world.cold_read_warnings = ["defect_hunt_2"], ["the defect_hunt_2 reader failed (error): no credits."]
    world.command("run")
    code, output = world.run_next_day()
    assert code == 1 and world.reads == [("a__HLD", "full")] and output["reasons"] == [] and "no credits" in " ".join(output["warnings"])
    [(_, notice)] = world.notices
    assert kind_said(notice, "a__HLD") == "full" and world.sent_findings()["a__HLD"] == ["Cold read: Who does this?"]
    assert record_findings_taken(world, "a__HLD", 1) == 0
    for _ in range(2):
        assert world.run_next_day()[0] == 0 and world.reads == []


def test_a_full_read_sends_the_findings_on_text_that_is_new_since_the_last_full_read(world):
    middle = f"{OLD_LINE}\n{lines('middle', 120)}"
    for name, more in (("a__HLD", {"full_read_text": OLD_LINE}), ("b__HLD", {})):
        world.save_snapshot(name, FIRST_READ, middle, **more)
        world.texts[name] = f"{middle}\n{lines('last', 120)}"
    world.add_doc("c__notes", 120)
    world.add_doc("leaders__notes", 120)
    world.add_doc("strangers__notes", 120)
    world.add_doc("nobodys__notes", 120)
    world.owners |= {"c__notes": "docs_manager", "leaders__notes": "nn-leader", "strangers__notes": "gone_manager", "nobodys__notes": None}
    for name in ("a__HLD", "b__HLD"):
        world.findings[name] = ([comment(OLD_LINE, "Old?"), comment("New line middle 1.", "Middle?"), comment("New line last 1.", "Last?")], [])
    for name in ("c__notes", "leaders__notes", "strangers__notes", "nobodys__notes"):
        world.findings[name] = ([comment(f"New line {name} 1.", "Who?")], [])
    world.command("run")
    assert [code for code, _ in world.run_next_day_and_each_hour(6)] == [1] * 6 and world.docs_read("full") == ["a__HLD", "b__HLD"]
    sent = world.sent_findings()
    assert sorted(sent["a__HLD"]) == ["Cold read: Last?", "Cold read: Middle?"]
    assert sorted(sent["b__HLD"]) == ["Cold read: Last?", "Cold read: Middle?", "Cold read: Old?"]
    notices = {doc: (owner, notice) for owner, notice in world.notices for doc in re.findall(r"record_findings_taken ID-(\w+)", notice)}
    assert len(world.notices) == len(notices) == 6
    assert {name: owner for name, (owner, _) in notices.items()} == {
        "a__HLD": "tools_manager",
        "b__HLD": "tools_manager",
        "c__notes": "docs_manager",
        "leaders__notes": "agent_systems_manager",
        "strangers__notes": "pinfo_manager",
        "nobodys__notes": "pinfo_manager",
    }
    for name, (_, notice) in notices.items():
        assert kind_said(notice, name) == ("full" if name in ("a__HLD", "b__HLD") else "fast")


# record_findings_taken after a full read


def make_a_full_read(world: World) -> None:
    """The job makes a full read of a__HLD, with one finding."""
    world.add_doc("a__HLD", 120, full_read_text=OLD_LINE)
    world.findings["a__HLD"] = ([comment("New line a__HLD 1.", "Who does this?")], [])
    world.command("run")
    assert world.run_next_day()[0] == 1 and world.reads == [("a__HLD", "full")] and world.drive == {}


@pytest.fixture
def fully_read(world):
    make_a_full_read(world)
    return world


def record_findings_taken(world: World, name: str, taken: int, real_faults: int = 0) -> int:
    """The owner takes the first findings of the file, so many of them, and calls the first of these real faults."""
    first, real = (",".join(str(number) for number in range(1, count + 1)) or "none" for count in (taken, real_faults))
    return world.command("record_findings_taken", f"ID-{name}", "--taken_numbers", first, "--real_fault_numbers", real)[0]


def state(world: World, name: str) -> tuple[str, str, str | None, datetime]:
    """The snapshot's text and full_read_text, and the fingerprint and time in Drive."""
    snapshot, review = world.read_snapshot(name), world.drive[name]
    return snapshot["text"], snapshot["full_read_text"], review["fingerprint"], datetime.fromisoformat(review["time"])


THREE = [comment(f"New line a__notes {number}.", f"Problem {number}?") for number in (1, 2, 3)]


def recorded_counts(world: World) -> tuple[int, int, int]:
    report = world.command("findings_taken_report")[1]
    return report["docs_recorded"], report["taken"], report["real_faults"]


@pytest.mark.parametrize(
    ("options", "code", "expected"),
    [
        (["--taken_numbers", "1,3", "--real_fault_numbers", "3"], 0, (1, 2, 1)),
        (["--taken_numbers", "none", "--real_fault_numbers", "none"], 0, (1, 0, 0)),
        (["--taken_numbers", "1,4", "--real_fault_numbers", "none"], 1, (0, 0, 0)),
        (["--taken_numbers", "1,1", "--real_fault_numbers", "none"], 1, (0, 0, 0)),
        (["--taken_numbers", "1", "--real_fault_numbers", "2"], 1, (0, 0, 0)),
        (["--taken", "2", "--real_faults", "1"], 1, (0, 0, 0)),
        (["--taken_numbers", "1, 3", "--real_fault_numbers", "3"], 2, (0, 0, 0)),
        (["--taken_numbers", "1,3", "--real_fault_numbers", "3", "--taken", "2", "--real_faults", "1"], 2, (0, 0, 0)),
    ],
    ids=["two", "none", "not in the file", "one twice", "a real fault that isn't taken", "counts", "with a space", "options of both kinds"],
)
def test_the_owner_records_the_numbers_of_the_findings(world, options: list[str], code: int, expected: tuple[int, int, int]):
    world.add_doc("a__notes", 120)
    world.findings["a__notes"] = (THREE, [])
    world.command("run")
    assert world.run_next_day()[0] == 1
    if code == 2:
        with pytest.raises(SystemExit) as stopped:
            world.command("record_findings_taken", "ID-a__notes", *options)
        shown = world.capsys.readouterr()
        assert stopped.value.code == 2 and shown.out == "" and "usage" in shown.err.lower()
    else:
        got, output = world.command("record_findings_taken", "ID-a__notes", *options)
        assert (got, output["output_state"]) == (code, ["recorded", "refused"][code])
    assert recorded_counts(world) == expected and len(world.outcome_lines()) == expected[0]


def save_read_from_before_the_numbers(world: World) -> None:
    """What the job had saved after a fast read of a__notes whose three findings it had sent, when it didn't number them yet."""
    folder, at, round_id = world.home / ".local/state/changed_docs_cold_read", NOW.isoformat(), "2026-12-20T130000Z_6a3230"
    file = folder / "findings/2026-12-20T1300__a__notes__ID-a__notes.json"
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps([{"op": "comment", "doc": "a__notes", **change} for change in THREE]))
    read = {"doc_id": "ID-a__notes", "name": "a__notes", "owner": "tools_manager", "at": at, "snapshot_read_at": at, "found": 3, "sent": 3, "cost_usd": 0.2}
    read |= {"findings_file": str(file), "notice_sent": True, "taken": None, "real_faults": None, "readers": ["defect_hunt"], "kind": "fast"}
    records = {"due_since": {}, "reads": [read | {"is_in_drive": False, "round_id": round_id}], "failed_full_reads": [], "both_defect_hunts_failed_at": None}
    (folder / "records.json").write_text(json.dumps(records | {"failed_changed_paragraphs_cold_reads": [], "failing_docs": {}}))
    pace = {"rounds": {round_id: {"ended_at": at, "was_early": False, "left_rest": False}}, "reported_at": {}}
    (folder / "pace.json").write_text(json.dumps(pace))
    (folder / "rounds.jsonl").write_text(json.dumps({"round": round_id, "at": at, "result": "open"}) + "\n")
    world.add_doc("a__notes", 120)
    world.save_snapshot("a__notes", at, world.texts["a__notes"])


def test_a_read_whose_notice_went_out_before_the_numbers_is_recorded_with_counts(world):
    save_read_from_before_the_numbers(world)
    code, output = world.command("record_findings_taken", "ID-a__notes", "--taken_numbers", "1,3", "--real_fault_numbers", "3")
    assert (code, output["output_state"]) == (1, "refused") and recorded_counts(world) == (0, 0, 0)
    code, output = world.command("record_findings_taken", "ID-a__notes", "--taken", "2", "--real_faults", "1")
    assert (code, output["output_state"]) == (0, "recorded") and recorded_counts(world) == (1, 2, 1) and world.outcome_lines() == []


def test_a_finding_on_unchanged_text_is_sent_if_one_on_changed_text_was_joined_into_it(world):
    world.add_doc("a__notes", 120)
    world.findings["a__notes"] = ([comment(OLD_LINE, "Which one is right?", "Which line?")], [])
    world.joined["Which one is right?"] = [{"reader": "general_prompt_reader", "anchor": "New line a__notes 1.", "problem": "It says the opposite."}]
    world.command("run")
    assert world.run_next_day()[0] == 1 and world.sent_findings() == {"a__notes": ["Cold read: Which one is right?"]}


def test_each_finding_in_one_comment_is_chosen_by_its_own_quote_and_reader(world):
    """The comment covers unchanged and new text. The first finding quotes only unchanged text. So does the last one, but it is of writing_guide_checker."""
    world.add_doc("a__notes", 120)
    new_line = "New line a__notes 0."
    of_guide = comment("", "A heading is missing.", start="Cold read (writing_guide_checker): ")["text"]
    both = comment(f"{OLD_LINE}\n{new_line}", "Which old line?", "Which new line?")
    world.findings["a__notes"] = ([both | {"text": f"{both['text']}\n\n{of_guide}"}], [])
    world.anchors = {"Which old line?": OLD_LINE, "Which new line?": new_line, "A heading is missing.": OLD_LINE}
    world.command("run")
    assert world.run_next_day()[0] == 1
    [file] = (world.home / ".local/state/changed_docs_cold_read/findings").iterdir()
    [sent] = json.loads(file.read_text())
    assert sent["text"] == "[1] Cold read: Which new line?\n\n[2] Cold read (writing_guide_checker): A heading is missing."
    assert world.command("record_findings_taken", "ID-a__notes", "--taken_numbers", "1", "--real_fault_numbers", "none")[0] == 0
    [line] = world.outcome_lines()
    assert line["results"] == {"f3": "not_sent", "f2": "taken", "f1": "declined"}


def test_what_the_owner_records_goes_to_the_log_of_reviews_by_the_ids_of_the_run(world):
    """The first finding of a__notes is left out, because its text hasn't changed, and so is the only one of c__notes. The IDs run against the numbers."""
    world.add_doc("a__notes", 120)
    world.add_doc("c__notes", 120)
    world.findings["a__notes"] = ([comment(OLD_LINE, "Which line?"), *THREE[:2]], [{"from_writing_guide": False, "problem": "Where?", "reason": "none"}])
    world.findings["a__notes"][1][0]["anchor"] = None
    world.findings["c__notes"] = ([comment(OLD_LINE, "Which line?")], [])
    world.command("run")
    assert [code for code, _ in world.run_next_day_and_each_hour(2)] == [1, 0] and world.reads == [("a__notes", "fast"), ("c__notes", "fast")]
    [left_out] = world.outcome_lines()
    assert (left_out["run_id"], left_out["source"], left_out["results"]) == ("run-c__notes", "owner", {"f1": "not_sent"})

    world.add_doc("b__notes", 48)
    quotes = [f"New line b__notes {number}." for number in (1, 2, 3)]
    world.changed_paragraphs_findings["b__notes"] = [changed_paragraphs_finding(quote, f"What is {quote}") for quote in quotes]
    world.activity["b__notes"] = activity(120)
    assert world.run_changed_paragraphs_cold_reads()[0] == 1
    assert world.settled_by == dict.fromkeys(["a__notes", "b__notes", "c__notes"], "owner")

    first_and_third, none = ("--taken_numbers", "1,3", "--real_fault_numbers", "3"), ("--taken_numbers", "none", "--real_fault_numbers", "none")
    for name, options in (("a__notes", first_and_third), ("b__notes", first_and_third), ("a__notes", none)):
        assert world.command("record_findings_taken", f"ID-{name}", *options)[0] == 0
    of_owner = {"f3": "taken", "f2": "declined", "f1": "taken"}
    assert world.outcome_lines()[1:] == [
        {"run_id": "run-a__notes", "source": "owner", "results": of_owner | {"f4": "not_sent"}, "real_faults": ["f1"]},
        {"run_id": "run-b__notes", "source": "owner", "results": of_owner, "real_faults": ["f1"]},
        {"run_id": "run-a__notes", "source": "owner", "results": dict.fromkeys(of_owner, "declined") | {"f4": "not_sent"}, "real_faults": []},
    ]


@pytest.mark.parametrize("problem", ["the log can't be written", "the read has no run line"])
def test_without_a_line_in_the_log_of_reviews_the_numbers_are_saved_all_the_same(world, problem: str):
    world.add_doc("a__notes", 120)
    world.findings["a__notes"] = (THREE, [])
    if problem == "the read has no run line":
        world.without_run_line = {"a__notes"}
    else:
        (world.review_log / "outcomes.jsonl").mkdir(parents=True)
    world.command("run")
    assert world.run_next_day()[0] == 1
    code, output = world.command("record_findings_taken", "ID-a__notes", "--taken_numbers", "1,3", "--real_fault_numbers", "3")
    assert (code, output["output_state"]) == (0, "recorded") and recorded_counts(world) == (1, 2, 1) and world.outcome_lines() == []


def test_after_a_fast_read_with_findings_the_full_one_waits_for_record_findings_taken(world):
    world.add_doc("a__HLD", 120, full_read_text=OLD_LINE)
    world.findings["a__HLD"] = ([comment("New line a__HLD 1.", "Who does this?")], [])
    world.command("run")
    world.texts["a__HLD"] += f"\n{lines('more', 120)}"  # so it hasn't settled
    assert world.run_next_day()[0] == 1 and world.reads == [("a__HLD", "fast")]
    for _ in range(2):
        assert world.run_next_day()[0] == 0 and world.reads == []
    assert record_findings_taken(world, "a__HLD", 1) == 0
    world.run_next_day()
    assert world.reads == [("a__HLD", "full")]


def test_after_a_full_read_with_findings_every_read_waits_for_record_findings_taken(fully_read):
    world = fully_read
    world.texts["a__HLD"] += f"\n{lines('more', 148)}"
    for _ in range(2):
        assert world.run_next_day()[0] == 0 and world.reads == []
    assert record_findings_taken(world, "a__HLD", 1) == 0
    for _ in range(2):
        assert world.run_next_day()[0] == 0 and world.reads == []


def test_record_findings_taken_refuses_a_doc_on_which_the_job_sent_nothing(world):
    world.add_doc("a__HLD", 88)
    world.save_snapshot("a__HLD", FIRST_READ, OLD_LINE, readers=FULL, full_read_text=OLD_LINE)
    world.save_drive("a__HLD", FIRST_READ, OLD_LINE)
    world.command("run")
    snapshot, drive = world.read_snapshot("a__HLD"), dict(world.drive)
    code, output = world.command("record_findings_taken", "ID-a__HLD", "--taken_numbers", "1", "--real_fault_numbers", "none")
    assert (code, output["output_state"]) == (1, "refused") and world.read_snapshot("a__HLD") == snapshot and world.drive == drive


@pytest.mark.parametrize(
    ("read_since", "taken", "text", "full_read_text", "gives_fingerprint"),
    [
        ("changed_paragraphs", 1, "now", "now", True),
        (None, 0, "read", "read", True),
        (None, 0, "read", "read", False),
        ("fast", 1, "since", "now", True),
        ("full", 1, "since", "since", True),
    ],
)
def test_record_findings_taken_after_a_full_read(world, read_since: str | None, taken: int, text: str, full_read_text: str, gives_fingerprint: bool):
    """The doc changes twice after the read, by 120 words and by 148. read_since is a read that someone else makes between the two.

    If check_cold_read gave no fingerprint at the read, Drive gets only its time.
    """
    world.gives_fingerprint = gives_fingerprint
    make_a_full_read(world)
    world.gives_fingerprint, read_at = True, world.now
    texts = {"read": world.texts["a__HLD"]}
    texts["since"] = f"{texts['read']}\n{lines('since', 120)}"
    texts["now"] = f"{texts['since']}\n{lines('fix', 148)}"
    world.now += timedelta(hours=1)
    if read_since == "changed_paragraphs":
        world.save_snapshot(
            "a__HLD", read_at.isoformat(), texts["read"], **full_read_fields(world.read_snapshot("a__HLD")), text_at_changed_paragraphs_cold_read=texts["since"]
        )
    elif read_since == "fast":
        world.save_snapshot("a__HLD", world.now.isoformat(), texts["since"], **full_read_fields(world.read_snapshot("a__HLD")))
    elif read_since == "full":
        world.save_snapshot("a__HLD", world.now.isoformat(), texts["since"], readers=FULL, full_read_text=texts["since"], full_read_at=world.now.isoformat())
        world.save_drive("a__HLD", world.now.isoformat(), texts["since"])
        read_at = world.now
    world.texts["a__HLD"] = texts["now"]
    world.now += timedelta(hours=1)
    expected = (texts[text], texts[full_read_text], fingerprint(texts[full_read_text]) if gives_fingerprint else None, read_at)
    assert record_findings_taken(world, "a__HLD", taken) == 0 and state(world, "a__HLD") == expected
    world.texts["a__HLD"] += f"\n{lines('later', 148)}"
    assert record_findings_taken(world, "a__HLD", taken) == 0 and state(world, "a__HLD") == expected
    assert world.read_snapshot("a__HLD").get("text_at_changed_paragraphs_cold_read") == (texts["now"] if read_since == "changed_paragraphs" else None)


def test_a_recorded_doc_is_not_due_again_and_the_report_counts_each_kind_of_read_apart(fully_read):
    world = fully_read
    world.add_doc("b__notes", 120, full_read_text=OLD_LINE)
    world.save_drive("b__notes", FIRST_READ, OLD_LINE)
    world.findings["b__notes"] = ([comment("New line b__notes 1.", "Who?"), comment("New line b__notes 2.", "When?")], [])
    world.run_next_day()
    world.run_next_day()
    assert world.reads == [("b__notes", "fast")]
    drive_before = world.drive["b__notes"]
    for name in ("a__HLD", "b__notes"):
        world.texts[name] += f"\n{lines('fix', 148)}"
        assert record_findings_taken(world, name, 1) == 0
    assert world.read_snapshot("b__notes")["full_read_text"] == OLD_LINE and world.drive["b__notes"] == drive_before
    for _ in range(3):
        assert world.run_next_day()[0] == 0 and world.reads == []
    world.add_doc("c__notes", 48)
    world.changed_paragraphs_findings["c__notes"] = [
        changed_paragraphs_finding("New line c__notes 1.", "Who?"),
        changed_paragraphs_finding(None, "When?"),
        changed_paragraphs_finding(None, "Where?"),
    ]
    assert (
        world.run_changed_paragraphs_cold_reads()[0] == 1
        and world.reads == [("c__notes", "changed_paragraphs")]
        and record_findings_taken(world, "c__notes", 2) == 0
    )
    by_read = world.command("findings_taken_report")[1]["by_read"]
    counts = ["docs_read", "docs_recorded", "findings_of_recorded_reads", "taken"]
    assert {kind: [found[count] for count in counts] for kind, found in by_read.items()} == {
        "full": [1, 1, 1, 1],
        "fast": [1, 1, 2, 1],
        "changed_paragraphs": [1, 1, 3, 2],
    }


def test_record_findings_taken_that_cannot_write_drive_is_an_error_and_works_the_next_time(fully_read):
    world, read_at = fully_read, fully_read.now
    world.texts["a__HLD"] += f"\n{lines('fix', 148)}"
    text = world.texts["a__HLD"]
    world.drive_problem = "Drive is down"
    assert record_findings_taken(world, "a__HLD", 1) == 2 and world.drive == {}
    world.drive_problem = None
    world.texts["a__HLD"] += f"\n{lines('later', 148)}"
    assert record_findings_taken(world, "a__HLD", 1) == 0
    assert state(world, "a__HLD") == (text, text, fingerprint(text), read_at)


def test_record_findings_taken_while_a_run_reads_another_doc_and_neither_loses_what_the_other_saves(fully_read):
    world, read_at, codes = fully_read, fully_read.now, []
    world.add_doc("b__HLD", 120, full_read_text=OLD_LINE)
    world.findings["b__HLD"] = ([comment("New line b__HLD 1.", "Who?"), comment("New line b__HLD 2.", "When?")], [])
    world.run_next_day()
    world.texts["a__HLD"] += f"\n{lines('fix', 148)}"
    text = world.texts["a__HLD"]
    world.while_reading["b__HLD"] = lambda: codes.append(record_findings_taken(world, "a__HLD", 1))
    code, output = world.run_next_day()
    assert codes == [0] and code == 1 and output["sent"] == [{"doc": "b__HLD", "owner": "tools_manager", "findings": 2}]
    assert state(world, "a__HLD") == (text, text, fingerprint(text), read_at)
    counts = ["docs_read", "docs_recorded", "findings_of_recorded_reads", "taken"]
    report = world.command("findings_taken_report")[1]
    assert [report[key] for key in counts] == [2, 1, 1, 1]
    assert record_findings_taken(world, "b__HLD", 2) == 0
    report = world.command("findings_taken_report")[1]
    assert [report[key] for key in counts] == [2, 2, 3, 3]


@pytest.mark.parametrize("problem", [None, "Drive is down"])
def test_the_run_itself_records_a_full_read_without_findings(world, problem: str | None):
    world.add_doc("a__HLD", 120, full_read_text=OLD_LINE)
    world.command("run")
    world.drive_problem = problem
    assert world.run_next_day()[0] == (2 if problem else 0) and world.reads == [("a__HLD", "full")]
    read_at, text = world.now, world.texts["a__HLD"]
    assert ("a__HLD" in world.drive) == (problem is None)
    world.drive_problem = None
    world.texts["a__HLD"] += f"\n{lines('later', 12)}"
    for _ in range(2):
        assert world.run_next_day()[0] == 0 and world.reads == []
    assert state(world, "a__HLD") == (text, text, fingerprint(text), read_at)


# One page an hour. A start is a run, by the timer or by hand. Unless a test says otherwise, no read has findings.


def add_never_read(world: World, *names: str) -> None:
    for name in names:
        world.texts[name] = PRESENT


def left_out_because(answer: tuple[int, dict]) -> str | None:
    """Why the start made no read, or fewer than it could. It is no error."""
    code, output = answer
    assert (code, output["output_state"]) == (0, "nothing_sent")
    return output["reads_left_out_because"]


def test_the_doc_that_has_waited_longest_goes_first_and_on_the_same_day_the_one_that_agents_read_most(world):
    """The days are those of UTC. A page that is new after the first run waits since the run that first sees it."""
    world.now = datetime(2026, 12, 29, 1, tzinfo=UTC)
    add_never_read(world, "old_often__notes", "old_seldom__notes")
    world.add_doc("changed__notes", 120)
    world.add_doc("later_often__notes", 0)
    world.save_uses({"old_often__notes": 5, "old_seldom__notes": 1, "changed__notes": 9, "later_often__notes": 20, "busy__notes": 50})
    assert left_out_because(world.start()) is None and world.reads == [("old_often__notes", "fast")]
    assert left_out_because(world.start(1)) is None and world.reads == [("old_seldom__notes", "fast")]
    world.texts["later_often__notes"] += f"\n{lines('later', 120)}"
    assert left_out_because(world.start(2)) == "nothing_to_read" and world.reads == []
    world.texts["busy__notes"] = lines("busy", 400)
    assert left_out_because(world.start(21)) is None and world.reads == [("later_often__notes", "fast")]
    assert left_out_because(world.start(21)) is None and world.reads == [("changed__notes", "fast")]
    assert left_out_because(world.start(1)) is None and world.reads == [("busy__notes", "fast")]


def test_since_when_a_doc_waits(world):
    """For the fast and for the full read apart: a read by somebody else ends the wait for it, and so does an edit after which the doc hasn't settled."""
    world.now = first_day = datetime(2026, 12, 29, 1, tzinfo=UTC)
    fillers = [f"filler_{number}__notes" for number in range(3)]  # they are read on the first three days
    for name in fillers:
        world.add_doc(name, 120)
    world.save_uses(dict.fromkeys(fillers, 9))
    for name in ("fast_since__HLD", "full_since__HLD"):
        world.add_doc(name, 120, full_read_text=OLD_LINE)
    add_doc_due_for_full_only(world, "edited__HLD")
    world.start()
    assert world.reads == []
    world.start(21)
    settled_at = world.now
    assert world.reads == [(fillers[0], "fast")]

    world.now += timedelta(hours=1)
    world._save_read("fast_since__HLD", "fast", ["defect_hunt"])
    world._save_read("full_since__HLD", "full", FULL)
    world.add_doc("second_day__notes", 120)
    world.start(23)
    second_day = world.now
    for name in ("full_since__HLD", "edited__HLD"):
        world.texts[name] += f"\n{lines('third_day', 120)}"
    world.start(24)
    third_day = world.now
    assert world.reads == [(fillers[2], "fast")]

    world.now = first_day + timedelta(days=4)
    queue = world.queue()
    assert [(entry["doc"], entry["read"], entry["waiting_since"]) for entry in queue[:2]] == [
        ("fast_since__HLD", "full", settled_at),
        ("second_day__notes", "fast", second_day),
    ]
    assert queue[0]["words_changed"] == 101  # counting stops there
    assert sorted((entry["doc"], entry["read"], entry["waiting_since"]) for entry in queue[2:]) == [
        ("edited__HLD", "full", third_day),
        ("full_since__HLD", "full", third_day),
    ]
    assert world.start()[0] == 0 and world.reads == [("fast_since__HLD", "full")]


def test_prompts_instructions_and_pages_that_nobody_has_read_wait_until_they_have_settled_and_then_go_first(world):
    names = ["never__HLD", "never__prompt", "nn-leader__instructions", "some__messages"]
    add_never_read(world, *names)
    world.texts["never__HLD"] = OLD_LINE  # a short one counts as changed by more than 100 words too
    world.add_doc("a__notes", 120)
    for hours_later in (0, 1):
        world.start(hours_later)
        assert world.reads == [] and not {entry["doc"] for entry in world.queue()} & {*names}
    world.now += timedelta(hours=20)
    queue = world.queue()
    assert sorted((entry["doc"], entry["read"], entry["words_changed"], entry["waiting_since"]) for entry in queue[:-1]) == [
        (name, "full", 101, NEVER_READ_SINCE) for name in names
    ]
    assert queue[-1]["doc"] == "a__notes"
    reads = []
    for hours_later in (0, 1, 1, 1, 1, 1):
        world.start(hours_later)
        reads.append(world.reads)
    assert sorted(reads[:4]) == [[(name, "full")] for name in names] and reads[4:] == [[("a__notes", "fast")], []]


def give_a_finding(world: World, *names: str) -> None:
    for name in names:
        world.findings[name] = ([comment(world.texts[name].splitlines()[-1], "Who does this?")], [])


def add_docs_of_two_owners(world: World) -> None:
    """Three docs of tools_manager, and then one of docs_manager. Nobody has ever read them, so all are ready. The first two have findings."""
    names = ["a1__notes", "a2__notes", "a3__notes", "b1__notes"]
    add_never_read(world, *names)
    give_a_finding(world, *names[:2])
    world.owners["b1__notes"] = "docs_manager"
    world.save_uses({name: 9 - number for number, name in enumerate(names)})


def test_an_owner_of_two_docs_with_unrecorded_findings_gets_no_third_one_read(world):
    """Its other docs keep their places."""
    add_docs_of_two_owners(world)
    for name, hours_later in (("a1__notes", 0), ("a2__notes", 1)):
        code, output = world.start(hours_later)
        assert code == 1 and world.reads == [(name, "fast")]
        [(owner, notice)] = world.notices
        assert owner == "tools_manager" and re.findall(r"record_findings_taken ID-(\w+)", notice) == [name]
    assert output["docs_held_back_by_owner_limit"] == 1
    assert left_out_because(world.start(1)) is None and world.reads == [("b1__notes", "fast")]
    code, output = answer = world.start(1)
    assert left_out_because(answer) == "nothing_to_read" and world.reads == [] and output["docs_held_back_by_owner_limit"] == 1

    world.texts["a1__notes"] += f"\n{lines('more', 120)}"
    world.add_doc("b2__notes", 120)
    world.owners["b2__notes"] = "docs_manager"
    world.start(1)
    assert world.reads == []
    world.now += timedelta(hours=21)
    code, plan = world.command("run", "--dry_run")
    assert [entry["doc"] for entry in plan["queue"]] == ["b2__notes"] and plan["docs_held_back_by_owner_limit"] == 2
    assert record_findings_taken(world, "a2__notes", 0) == 0
    world.start()
    assert world.reads == [("a3__notes", "fast")]
    world.start(1)
    assert world.reads == [("b2__notes", "fast")]


@pytest.mark.parametrize("case", ["notices that can't be sent", "docs of nn-leader", "findings on changed paragraphs"])
def test_which_docs_with_unrecorded_findings_count_for_the_owner_limit(world, case: str):
    """The agent that counts is the one that gets the notices, also when they can't be sent. Findings on changed paragraphs don't count."""
    if case == "findings on changed paragraphs":
        for name in ("a1__notes", "a2__notes"):
            world.add_doc(name, 48)
            world.changed_paragraphs_findings[name] = [changed_paragraphs_finding(f"New line {name} 1.", "Who does this?")]
        assert world.run_changed_paragraphs_cold_reads()[0] == 1 and len(world.reads) == 2
        add_never_read(world, "a3__notes")
        world.start()
        assert world.reads == [("a3__notes", "fast")]
        return
    add_docs_of_two_owners(world)
    if case == "docs of nn-leader":
        world.owners |= {"a1__notes": "agent_systems_manager", "a2__notes": "nn-leader", "a3__notes": "nn-leader"}
    else:
        world.send_problem = "no session"
    reads = []
    for hours_later in (0, 1, 1, 1):
        world.start(hours_later)
        reads += world.reads
    assert reads == [("a1__notes", "fast"), ("a2__notes", "fast"), ("b1__notes", "fast")]


def add_four_docs_of_which_some_fail(world: World, *failing: int) -> list[str]:
    """All are ready, in the order of their numbers."""
    names = [f"p{number}__notes" for number in range(1, 5)]
    add_never_read(world, *names)
    world.save_uses({name: 9 - number for number, name in enumerate(names)})
    world.failing = {(names[number - 1], "fast"): ["defect_hunt", "sentence_restater"] for number in failing}
    return names


def test_a_doc_whose_read_failed_is_tried_again_after_4_hours_and_the_others_go_on(world):
    """While it goes on failing, it is an error at most once in 24 hours, and otherwise a warning."""
    names = add_four_docs_of_which_some_fail(world, 1)
    code, output = world.start()
    assert code == 2 and world.reads == [(names[0], "fast")] and names[0] in " ".join(output["reasons"])
    for name in names[1:]:
        assert world.start(1)[0] == 0 and world.reads == [(name, "fast")]
    code, output = world.start(1)
    assert code == 0 and world.reads == [(names[0], "fast")] and only_warned_about(output, names[0])
    code, output = world.start(21)
    assert code == 2 and world.reads == [(names[0], "fast")] and names[0] in " ".join(output["reasons"])


def test_after_two_failed_reads_in_a_row_one_is_tried_every_4_hours_until_one_works(world):
    """So that an AI account without credits doesn't cost a failed read an hour. Once the read of every doc has failed, the first one is tried again."""
    names = add_four_docs_of_which_some_fail(world, 1, 2, 3, 4)
    for name, hours_later in ((names[0], 0), (names[1], 1)):
        assert world.start(hours_later)[0] == 2 and world.reads == [(name, "fast")]

    def pause(hours_later: int) -> None:
        answer = world.start(hours_later)
        assert left_out_because(answer) == "failed_reads" and world.reads == [] and answer[1]["queue_length"] == 4

    for name in names[2:]:
        for _ in range(3):
            pause(1)
        assert world.start(1)[0] == 2 and world.reads == [(name, "fast")]
    for hours_later in (1, 2):
        pause(hours_later)
    world.failing = {}
    for name in names[:2]:
        assert left_out_because(world.start(1)) is None and world.reads == [(name, "fast")]


def test_a_doc_that_goes_on_failing_does_not_keep_the_others_from_their_reads(world):
    """It is the first in the queue. The second fails once, so there is a pause of 4 hours, and after it a doc is tried that hasn't failed."""
    names = add_four_docs_of_which_some_fail(world, 1, 2)
    for name, hours_later in ((names[0], 0), (names[1], 1)):
        assert world.start(hours_later)[0] == 2 and world.reads == [(name, "fast")]
    del world.failing[names[1], "fast"]
    reads = []
    for hours_later in (4, 1, 1, 1):
        world.start(hours_later)
        reads += world.reads
    assert reads == [(names[number], "fast") for number in (2, 0, 1, 3)]


def test_after_a_full_read_without_any_defect_hunt_only_fast_reads_are_made_for_20_hours(world):
    """Codex is then probably out of credits. The doc whose read failed gets its fast read without a wait of 4 hours."""
    names = ["f1__HLD", "f2__HLD", "b__HLD"]
    for name in ("f1__HLD", "b__HLD"):
        world.add_doc(name, 120, full_read_text=OLD_LINE)
    add_doc_due_for_full_only(world, "f2__HLD")
    world.save_uses({name: 9 - number for number, name in enumerate(names)})
    world.failing = {(name, "full"): HUNTS for name in names}
    world.now = datetime(2026, 12, 29, 2, tzinfo=UTC)
    world.start()
    assert world.reads == []
    code, output = world.start(20)
    assert code == 2 and world.reads == [("f1__HLD", "full")] and "f1__HLD" in " ".join(output["reasons"])
    world.failing = {}
    for name in ("f1__HLD", "b__HLD"):
        assert left_out_because(world.start(1)) is None and world.reads == [(name, "fast")]
    for _ in range(3, 20):
        assert left_out_because(world.start(1)) == "nothing_to_read" and world.reads == []
    assert world.start(2)[0] == 0 and len(world.docs_read("full")) == len(world.reads) == 1


def test_a_run_makes_two_reads_while_the_queue_is_long_and_grows(world):
    """The queue has 27 docs at first. The first run of each day in the Pacific time zone writes a line, and sets how many reads the later runs make."""
    names = [f"doc_{number:02}__notes" for number in range(27)]
    add_never_read(world, *names)
    world.save_uses({name: 99 - number for number, name in enumerate(names)})
    world.owners |= dict.fromkeys(names[1:3], "docs_manager")
    give_a_finding(world, *names[1:3])
    world.save_queue_lines((10, 30, 1), (4, 25, 1))

    code, output = world.start()
    assert code == 0 and world.reads == [(names[0], "fast")] and (output["queue_length"], output["reads_per_run"]) == (26, 2)
    [_, _, line] = world.queue_lines()
    assert (line["queue_length"], line["reads_per_run"], line["docs_held_back_by_owner_limit"]) == (26, 2, 0)
    assert datetime.fromisoformat(line["at"]) == world.now and datetime.fromisoformat(line["longest_waiting_since"]) == NEVER_READ_SINCE
    assert line["longest_waiting_doc"] in names[1:]

    new = [f"new_{number}__notes" for number in range(5)]
    add_never_read(world, *new)
    code, output = world.start(1)
    assert code == 1 and world.reads == [(name, "fast") for name in names[1:3]] and output["reads_left_out_because"] is None
    assert [owner for owner, _ in world.notices] == ["docs_manager"] * 2
    world.start(12)  # the next day in UTC, but not in the Pacific time zone
    assert len(world.reads) == 2 and len(world.queue_lines()) == 3
    for hours_later, reads, expected in ((11, 2, (25, 2)), (24, 2, (23, 1))):
        output = world.start(hours_later)[1]
        assert len(world.reads) == reads and (output["queue_length"], output["reads_per_run"]) == expected
        line = world.queue_lines()[-1]
        assert (line["queue_length"], line["reads_per_run"]) == expected and datetime.fromisoformat(line["at"]) == world.now
    assert len(world.queue_lines()) == 5
    world.start(1)
    assert len(world.reads) == 1


@pytest.mark.parametrize("line", [(4, 26, 1), (2, 10, 1)], ids=["the queue doesn't grow", "no line is 3 days old"])
def test_a_run_goes_on_with_one_read_if_the_queue_is_not_known_to_grow(world, line: tuple[float, int, int]):
    names = [f"doc_{number:02}__notes" for number in range(27)]
    add_never_read(world, *names)
    world.save_queue_lines(line)
    output = world.start()[1]
    assert (output["queue_length"], output["reads_per_run"]) == (26, 1)
    world.start(1)
    assert len(world.reads) == 1


def test_the_second_read_of_a_run_goes_by_what_the_first_one_found(world):
    """The first one gives the owner its second doc with unrecorded findings, so the next doc of the same owner is passed over."""
    add_never_read(world, "a0__notes")
    names = ["a1__notes", "a2__notes", "b1__notes"]
    for name in names:
        world.add_doc(name, 120)
    give_a_finding(world, "a0__notes", "a1__notes")
    world.owners["b1__notes"] = "docs_manager"
    world.save_uses({name: 9 - number for number, name in enumerate(names)})
    assert world.start()[0] == 1 and world.reads == [("a0__notes", "fast")]
    world.now += timedelta(days=1)
    world.save_queue_lines((4, 26, 2))
    assert world.start()[0] == 1 and world.reads == [("a1__notes", "fast"), ("b1__notes", "fast")]


@pytest.mark.parametrize(
    ("name", "drawn", "fail"),
    [
        pytest.param("a__notes", 0.49, False, id="a fast read"),
        pytest.param("a__HLD", 0.49, False, id="a full read"),
        pytest.param("a__notes", 0.5, False, id="not drawn"),
        pytest.param("a__notes", 0.49, True, id="they fail"),
    ],
)
def test_a_read_gets_the_two_readers_for_glossary_terms_by_lot(world, name: str, drawn: float, fail: bool):
    """The owner gets their findings like the others, and isn't told whose they are."""
    world.add_doc(name, 120, full_read_text=OLD_LINE)
    give_a_finding(world, name)
    world.start()
    world.now += timedelta(days=1)
    world.command("run", "--dry_run")
    assert world.times_drawn == 0
    is_drawn = drawn < 0.5
    world.draws, world.term_checkers_fail = [drawn], fail
    if is_drawn and not fail:
        world.finders = {"Who does this?": TERM_CHECKERS[0]}
    code, output = world.start()
    assert code == 1 and world.times_drawn == 1 and world.term_checkers == [TERM_CHECKERS if is_drawn else []]
    assert [(doc["doc"], doc["with_term_checkers"]) for doc in output["docs_read"]] == [(name, is_drawn)]
    [(_, notice)] = world.notices
    [file] = (world.home / ".local/state/changed_docs_cold_read/findings").iterdir()
    assert [finding["text"] for finding in json.loads(file.read_text())] == ["[1] Cold read: Who does this?"]
    assert not [reader for reader in TERM_CHECKERS if reader in notice + file.read_text()]


def test_each_read_has_a_lot_of_its_own(world):
    """Also the second try of a failed read, and the second read of a run."""
    add_never_read(world, "a__notes")
    for name in ("b__notes", "c__notes"):  # ready a day later
        world.add_doc(name, 120)
    world.failing = {("a__notes", "fast"): ["defect_hunt", "sentence_restater"]}
    world.draws = [0.1, 0.9]
    assert world.start()[0] == 2
    world.failing = {}
    output = world.start(4)[1]
    assert world.term_checkers == [TERM_CHECKERS, []] and [doc["with_term_checkers"] for doc in output["docs_read"]] == [False]

    world.now += timedelta(days=1)
    world.save_queue_lines((4, 26, 2))
    world.draws, world.term_checkers = [0.1, 0.9], []
    output = world.start()[1]
    assert len(world.reads) == 2 and world.term_checkers == [TERM_CHECKERS, []]
    assert [doc["with_term_checkers"] for doc in output["docs_read"]] == [True, False]


def test_a_doc_that_can_not_be_checked_is_an_error_once_a_day(world):
    world.add_doc("a__notes", 120)
    world.failing_checks = {"a__notes"}
    for hours_later, is_error in ((0, True), *[(4, False)] * 5, (5, True)):
        code, output = world.start(hours_later)
        assert code == (2 if is_error else 0) and world.reads == []
        if is_error:
            assert "a__notes" in " ".join(output["reasons"])
        else:
            assert output["output_state"] == "nothing_sent" and only_warned_about(output, "a__notes")


@pytest.mark.parametrize("refused", ["notice", "record in Drive"])
def test_what_is_refused_again_and_again_is_an_error_once_a_day(world, refused: str):
    """Each owner whose notice can't be sent, and each doc whose full read can't be recorded, counts apart."""
    of_notice = refused == "notice"
    first, second = (f"{name}__{'notes' if of_notice else 'HLD'}" for name in ("first", "second"))
    names = ["tools_manager", "docs_manager"] if of_notice else [first, second]

    def add(name: str, owner: str) -> None:
        world.add_doc(name, 120, full_read_text=OLD_LINE)
        world.owners[name] = owner
        if of_notice:
            give_a_finding(world, name)

    def start(hours_later: float, reads: list[str], *, error: str | None, warned: list[str]) -> None:
        code, output = world.start(hours_later)
        assert [name for name, _ in world.reads] == reads and (code, output["output_state"]) == ((2, "error") if error else (0, "nothing_sent"))
        said = {field: " ".join(output.get(field) or []) for field in ("reasons", "warnings")}
        assert [name for name in names if name in said["reasons"]] == ([error] if error else [])
        assert [name for name in names if name in said["warnings"]] == warned

    add(first, "tools_manager")
    world.start()
    add(second, "docs_manager")
    world.send_problem, world.drive_problem = ("no session", None) if of_notice else (None, "Drive is down")
    start(23, [first], error=names[0], warned=[])
    start(4, [], error=None, warned=names[:1])
    start(17, [second], error=names[1], warned=names[:1])
    start(4, [], error=names[0], warned=names[1:])
    world.send_problem = world.drive_problem = None
    code, output = world.start(4)
    assert (code, output["output_state"]) == ((1, "findings_sent") if of_notice else (0, "nothing_sent"))
    assert len(world.notices) == (2 if of_notice else 0) and set(world.drive) == (set() if of_notice else {first, second})


def test_until_a_given_time_no_full_read_is_started_and_the_fast_ones_spare_codex(world):
    """The doc that is due only for a full read keeps its place, and the one that got its fast read instead is still due for the full one. The two that
    nobody has ever read wait too, also the one that changes meanwhile and hasn't settled."""
    end = datetime(2027, 1, 6, 1, 48, tzinfo=UTC)
    options = ("--without_codex_until", "2027-01-06T01:48Z")

    def start(hours_before_the_end: float, *more: str) -> dict:
        world.now, world.reads, world.without_codex = end - timedelta(hours=hours_before_the_end), [], []
        code, output = world.command("run", *more, *options)
        assert code == 0 and output["without_codex"] is (hours_before_the_end > 0)
        said = " ".join([*output.get("reasons", []), *output.get("warnings", [])])
        assert not [name for name in waiting if name in said]
        return output

    def place_of_full_only(plan: dict) -> tuple[str, datetime]:
        [entry] = [entry for entry in plan["queue"] if entry["doc"] == waiting[0]]
        return entry["read"], datetime.fromisoformat(entry["waiting_since"])

    world.add_doc("z__notes", 120)
    world.add_doc("both__HLD", 160, full_read_text=OLD_LINE)
    waiting = [add_doc_due_for_full_only(world), "never__HLD", "never_and_busy__HLD"]
    add_never_read(world, *waiting[1:])
    start(70)
    assert world.reads == []
    world.texts["never_and_busy__HLD"] += f"\n{lines('more', 120)}"
    start(49.5)  # it finds the docs settled, and they have been due for more than 20 hours
    assert world.reads == [("both__HLD", "fast")] and world.without_codex == ["both__HLD"]
    settled_at = world.now
    plan = start(48, "--dry_run")
    assert [(doc["doc"], doc["read"]) for doc in plan["to_read"]] == [("z__notes", "fast")] and place_of_full_only(plan) == ("full", settled_at)
    start(48)
    assert world.reads == [("z__notes", "fast")] and world.without_codex == ["z__notes"]
    for hours_before_the_end in (47, 4):
        assert start(hours_before_the_end)["reads_left_out_because"] == "nothing_to_read" and world.reads == []
    assert place_of_full_only(start(0, "--dry_run")) == ("full", settled_at)
    reads = []
    for hours_after_the_end in range(4):
        start(-hours_after_the_end)
        reads += world.reads
        assert world.without_codex == []
    assert sorted(reads[:2]) == [("never__HLD", "full"), ("never_and_busy__HLD", "full")]
    assert sorted(reads[2:]) == [("both__HLD", "full"), (waiting[0], "full")]

    world.reads = []
    for wrong in ("2027-01-06", "2027-01-06T01:48"):
        with pytest.raises(SystemExit) as stopped:
            world.command("run", "--without_codex_until", wrong)
        assert stopped.value.code == 2 and world.capsys.readouterr().out == "" and world.reads == []


@pytest.mark.parametrize(
    ("title", "full_read", "version", "is_read"),
    [
        ("a__HLD", {"full_read_text": PRESENT, "full_read_check_version": 1}, 2, True),
        ("a__HLD", {"full_read_text": PRESENT}, 2, True),
        ("a__HLD", {"full_read_text": PRESENT, "full_read_check_version": 2}, 2, False),
        ("a__HLD", {}, 2, False),
        ("a__notes", {"full_read_text": PRESENT, "full_read_check_version": 1}, 2, False),
        ("a__HLD", {"full_read_text": PRESENT}, 1, False),
    ],
    ids=["a lower version", "no version", "the present version", "no full read known", "a doc that gets no full reads", "no version, and the first one now"],
)
def test_a_higher_version_of_the_full_read_makes_an_unchanged_doc_due(world, monkeypatch, title: str, full_read: dict, version: int, is_read: bool):
    """The present text has been read, and Drive has its fingerprint. A finding on it counts as one on changed text."""
    monkeypatch.setattr(run_cold_read, "FULL_READ_CHECK_VERSION", version)
    world.texts[title] = PRESENT
    world.save_snapshot(title, FIRST_READ, PRESENT, **full_read)
    world.save_drive(title, FIRST_READ, PRESENT)
    world.findings[title] = ([comment(OLD_LINE, "Which line?")], [])
    world.command("run")
    assert world.run_next_day()[0] == int(is_read) and world.reads == ([(title, "full")] if is_read else [])
    if is_read:
        assert world.sent_findings()[title] == ["Cold read: Which line?"] and record_findings_taken(world, title, 0) == 0
        code, output = world.run_next_day()
        assert code == 0 and world.reads == [] and output["reads_left_out_because"] == "nothing_to_read"


# run_changed_paragraphs_cold_reads


def test_which_docs_get_a_changed_paragraphs_cold_read(world):
    """A doc must have been quiet for an hour, also when its own read would start, and only a doc that has changed a little is due."""
    for name, new_words, times in (
        ("quiet__notes", 48, activity(61)),
        ("quiet__HLD", 48, activity(61)),
        ("unknown_times__notes", 48, activity(None)),
        ("busy__notes", 48, activity(59)),
        ("commented__notes", 48, activity(120, user_commented=30)),
        ("changed__notes", 120, activity()),
        ("never__notes", 48, activity()),
        ("current__notes", 4, activity()),
        ("exempt__notes", 48, activity()),
        ("some__instructions", 48, activity()),
        ("some__prompt", 48, activity()),
        ("nn-leader__instructions", 48, activity()),
        ("tools__AA", 48, activity()),  # in changed_docs_cold_read_left_out.json
        ("first__notes", 48, activity(180)),
        ("edited_meanwhile__notes", 48, activity(60.5)),  # so it is behind the three others with a known time
    ):
        world.add_doc(name, new_words)
        world.activity[name] = times
    (world.snapshots / "ID-never__notes.json").unlink()
    world.exempt_docs = {"exempt__notes"}
    for name in ("first__notes", "quiet__HLD", "quiet__notes"):  # each of them, because some reads run at the same time
        world.while_reading[name] = lambda: world.edit("edited_meanwhile__notes", "more", 4)
    assert world.run_changed_paragraphs_cold_reads()[0] == 0
    read = ["first__notes", "nn-leader__instructions", "quiet__HLD", "quiet__notes", "some__instructions", "some__prompt", "unknown_times__notes"]
    assert world.docs_read("changed_paragraphs") == read and len(world.reads) == len(read)
    assert world.run_changed_paragraphs_cold_reads(minutes_later=15)[0] == 0 and world.reads == [("busy__notes", "changed_paragraphs")]
    assert world.run_changed_paragraphs_cold_reads(minutes_later=46)[0] == 0 and ("edited_meanwhile__notes", "changed_paragraphs") in world.reads


def test_the_changed_paragraphs_of_a_contract_are_read_after_20_quiet_minutes_also_if_over_100_words_changed(world):
    """The whole read that is due after over 100 changed words is made as well, a day later."""
    for name, new_words, quiet_for in (
        ("little__contract", 48, 21),
        ("much__contract", 120, 21),
        ("busy__contract", 120, 19),  # it is checked again, though other docs with so many changed words are not
        ("some__notes", 48, 21),
        ("much__HLD", 120, 120),
    ):
        world.add_doc(name, new_words)
        world.activity[name] = activity(quiet_for)
    add_never_read(world, "never__contract")
    world.activity["never__contract"] = activity(21)
    world.save_drive("much__contract", FIRST_READ, world.texts["much__contract"])  # so that no full read is due
    world.command("run")
    assert world.run_changed_paragraphs_cold_reads()[0] == 0
    assert sorted(world.reads) == [("little__contract", "changed_paragraphs"), ("much__contract", "changed_paragraphs")]
    assert world.run_changed_paragraphs_cold_reads(minutes_later=15)[0] == 0 and world.reads == [("busy__contract", "changed_paragraphs")]
    world.texts = {"much__contract": world.texts["much__contract"]}
    assert world.run_next_day()[0] == 0 and world.reads == [("much__contract", "fast")]


def test_run_leaves_a_contract_in_the_queue_until_its_changed_paragraphs_are_read(world):
    """A whole read would count them as read, and contract_promise_checker would never see them. A contract that nobody has ever read isn't held up."""
    world.now = datetime(2026, 12, 29, 1, tzinfo=UTC)
    names = ["long__contract", "short__contract", "changed__notes"]
    for name in names:
        world.add_doc(name, 120, full_read_text=OLD_LINE)
    world.save_snapshot("short__contract", FIRST_READ, f"{OLD_LINE}\n{lines('short__contract', 72)}", full_read_text=OLD_LINE)  # so 48 words are unread
    add_never_read(world, "never__contract")
    world.add_doc("late__notes", 0)
    world.save_uses({name: 9 - number for number, name in enumerate([*names, "never__contract", "late__notes"])})
    assert world.start()[0] == 0 and world.reads == []
    world.edit("late__notes", "late", 120)
    assert world.start(4)[0] == 0 and world.reads == []  # so late__notes is ready 24 hours after the first start
    assert left_out_because(world.start(17)) is None and world.reads == [("never__contract", "full")]
    code, plan = world.command("run", "--dry_run")
    assert code == 0 and [entry["doc"] for entry in plan["queue"]] == names and [entry["doc"] for entry in plan["to_read"]] == ["changed__notes"]
    assert left_out_because(world.start(1)) is None and world.reads == [("changed__notes", "fast")]
    answer = world.start(1)
    assert left_out_because(answer) == "nothing_to_read" and world.reads == []
    assert answer[1]["queue_length"] == 2 and not answer[1].get("reasons")

    assert world.run_changed_paragraphs_cold_reads(minutes_later=30)[0] == 0
    assert world.docs_read("changed_paragraphs") == ["long__contract", "short__contract"]
    world.edit("long__contract", "few", 8)  # too few for another changed_paragraphs_cold_read, so they don't hold it up
    assert left_out_because(world.start(0.5)) is None and world.reads == [("long__contract", "full")]
    assert world.refused_reads == []

    world.before_reading["short__contract"] = lambda: world.edit("short__contract", "meanwhile", 12)  # after run has chosen it
    code, output = world.start(1)
    assert world.refused_reads == [("short__contract", "full")] and world.reads == [("late__notes", "fast")] and world.notices == []
    assert (code, output["output_state"], output["queue_length"]) == (0, "nothing_sent", 1) and not output.get("reasons")
    assert [entry["doc"] for entry in output["docs_read"]] == ["late__notes"]
    assert world.run_changed_paragraphs_cold_reads(minutes_later=30)[0] == 0 and world.reads == [("short__contract", "changed_paragraphs")]
    assert left_out_because(world.start(0.5)) is None and world.reads == [("short__contract", "full")]  # a failed read would have to wait 4 hours


def test_after_a_changed_paragraphs_cold_read_with_findings_every_read_waits_for_record_findings_taken(world):
    world.add_doc("a__notes", 48)
    world.changed_paragraphs_findings["a__notes"] = [changed_paragraphs_finding("New line a__notes 1.", "Who does this?")]
    assert world.run_changed_paragraphs_cold_reads()[0] == 1 and world.reads == [("a__notes", "changed_paragraphs")]
    world.edit("a__notes", "more", 48)
    assert world.run_changed_paragraphs_cold_reads(minutes_later=120)[0] == 0 and world.reads == []
    world.edit("a__notes", "much_more", 120)
    for _ in range(3):
        assert world.run_next_day()[0] == 0 and world.reads == []
    assert record_findings_taken(world, "a__notes", 1) == 0
    reads = []
    for _ in range(2):
        world.run_next_day()
        reads += world.reads
    assert reads == [("a__notes", "fast")]


def test_after_a_fast_read_with_findings_the_one_of_changed_paragraphs_waits_for_record_findings_taken(world):
    world.add_doc("a__notes", 120)
    world.findings["a__notes"] = ([comment("New line a__notes 1.", "Who does this?")], [])
    world.command("run")
    assert world.run_next_day()[0] == 1 and world.reads == [("a__notes", "fast")]
    world.edit("a__notes", "more", 48)
    assert world.run_changed_paragraphs_cold_reads(minutes_later=120)[0] == 0 and world.reads == []
    assert record_findings_taken(world, "a__notes", 0) == 0
    assert world.run_changed_paragraphs_cold_reads(minutes_later=15)[0] == 0 and world.reads == [("a__notes", "changed_paragraphs")]


def test_a_doc_is_checked_again_only_after_a_change_or_a_failed_check_and_then_read(world):
    world.add_doc("a__notes", 4)  # current
    world.add_doc("b__notes", 120)  # changed
    world.add_doc("c__notes", 48)
    world.failing_checks = {"c__notes"}
    code, output = world.run_changed_paragraphs_cold_reads()
    assert code == 0 and only_warned_about(output, "c__notes") and world.checks == {"a__notes", "b__notes", "c__notes"} and world.reads == []
    world.failing_checks = set()
    assert (
        world.run_changed_paragraphs_cold_reads(minutes_later=15)[0] == 0
        and world.checks == {"c__notes"}
        and world.reads == [("c__notes", "changed_paragraphs")]
    )
    world.edit("a__notes", "more", 48)
    world.save_snapshot("b__notes", world.now.isoformat(), f"{OLD_LINE}\n{lines('b__notes', 72)}")  # its text stays
    assert world.run_changed_paragraphs_cold_reads(minutes_later=120)[0] == 0 and sorted(world.reads) == [
        ("a__notes", "changed_paragraphs"),
        ("b__notes", "changed_paragraphs"),
    ]


def test_the_limit_of_changed_paragraphs_cold_reads_counts_failed_ones_and_puts_the_docs_that_the_user_changed_first(world):
    names = [f"doc_{number:03}__notes" for number in range(CHANGED_PARAGRAPHS_LIMIT + 2)]
    for number, name in enumerate(names):
        world.add_doc(name, 48)
        world.activity[name] = activity(300 - number)
    of_user, failing = names[-2:], names[0]
    for name in of_user:
        world.activity[name] = activity(70, user_changed=70)
    world.failing_changed_paragraphs = {failing}
    code, output = world.run_changed_paragraphs_cold_reads()
    first = {name for name, _ in world.reads}
    assert (code, output["output_state"]) == (0, "nothing_sent") and only_warned_about(output, failing)
    assert len(world.reads) == len(first) == CHANGED_PARAGRAPHS_LIMIT and {failing, *of_user} <= first
    world.failing_changed_paragraphs = set()
    assert world.run_changed_paragraphs_cold_reads(minutes_later=15)[0] == 0 and world.reads == []
    assert world.run_changed_paragraphs_cold_reads(minutes_later=25 * 60 - 15)[0] == 0
    assert world.docs_read("changed_paragraphs") == sorted({*names} - first | {failing})


def test_after_three_failed_changed_paragraphs_cold_reads_in_a_row_the_run_starts_no_more(world):
    for number in range(5):
        world.add_doc(f"doc_{number}__notes", 48)
    world.failing_changed_paragraphs = {*world.texts}
    code, output = world.run_changed_paragraphs_cold_reads()
    assert code == 0 and len(world.reads) == 3 and only_warned_about(output, *(name for name, _ in world.reads))


def test_every_finding_of_a_changed_paragraphs_cold_read_is_sent(world):
    """Also those on unchanged text, about a missing link, without one place in the doc, or where Google Docs takes no comment of their own."""
    world.add_doc("a__notes", 48)
    world.add_doc("b__notes", 48)
    world.texts["a__notes"] += "\nSay it.\nSay it.\nFirst read b__notes."
    link = "[b__notes](https://docs.google.com/document/d/ID-b__notes/edit)"
    marked = world.texts["a__notes"].replace("a__notes 7.", "a__notes[+SUGGESTED_INS: 7].")
    marked = marked.replace("line a__notes 9.", "line[-SUGGESTED_DEL: of] a__notes 9.")
    world.marked_texts["a__notes"] = marked.replace("read b__notes.", f"read [+SUGGESTED_INS:{link}].")
    world.suggestions["a__notes"] = [" 7", " of", "b__notes"]
    world.changed_paragraphs_findings["a__notes"] = [
        changed_paragraphs_finding(OLD_LINE, "It contradicts the change."),
        changed_paragraphs_finding(None, "What is missing?"),
        changed_paragraphs_finding("It stands nowhere.", "Which one?", anchor_found=False),
        changed_paragraphs_finding("Say it.", "To whom?"),
        changed_paragraphs_finding("New  line a__notes 5.", "Which line?"),  # the reader's quote has other spaces
        changed_paragraphs_finding("New line a__notes 3.", "b__notes has no link."),
        changed_paragraphs_finding("a__notes 3.", "Why three?"),  # a part of the anchor before it
        changed_paragraphs_finding("New line a__notes 7.", "Why seven?"),  # a part of it is only suggested
        changed_paragraphs_finding("read b__notes", "Why first?"),  # the link in it is only suggested
        changed_paragraphs_finding("New line a__notes 9.", "Why nine?"),  # a deletion is suggested inside it
    ]
    [cases_file] = keep_cases(world.home, "a__notes")
    code, output = world.run_changed_paragraphs_cold_reads()
    assert (code, output["output_state"]) == (1, "findings_sent")
    read = {doc["doc"]: (doc["read"], doc["found"], doc["to_send"]) for doc in output["docs_read"]}
    assert read == {"a__notes": ("changed_paragraphs", 10, 10), "b__notes": ("changed_paragraphs", 0, 0)} and output["cost_usd"] == pytest.approx(0.6)
    assert output["sent"] == [{"doc": "a__notes", "owner": "tools_manager", "findings": 10}] and world.times_drawn == 0
    [(owner, notice)] = world.notices
    assert (
        owner == "tools_manager"
        and "record_findings_taken ID-a__notes" in notice
        and kind_said(notice, "a__notes") == "changed_paragraphs"
        and "ID-b__notes" not in notice
    )
    check_reminder_of_kept_cases(world, notice, "a__notes", cases_file)
    [findings_file] = (world.home / ".local/state/changed_docs_cold_read/findings").iterdir()
    assert str(findings_file) in notice
    found = {without_numbers(finding["text"]): finding for finding in json.loads(findings_file.read_text())}
    placed = {text: (finding["op"], finding["find"]) for text, finding in found.items() if not finding.get("not_placed_because")}
    assert placed == {"It contradicts the change.": ("comment", OLD_LINE), "b__notes has no link.": ("comment", "New line a__notes 3.")}
    assert {*found} - {*placed} == {"What is missing?", "Which one?", "To whom?", "Which line?", "Why three?", "Why seven?", "Why first?", "Why nine?"}


@pytest.mark.parametrize(
    ("taken", "read_since", "text_at_changed_paragraphs_cold_read"),
    [(1, None, "now"), (0, None, "read"), (1, "whole", None), (1, "changed_paragraphs", "since")],
)
def test_record_findings_taken_after_a_changed_paragraphs_cold_read_moves_only_text_at_changed_paragraphs_cold_read(
    world, taken: int, read_since: str | None, text_at_changed_paragraphs_cold_read: str | None
):
    """And nothing at all after read_since, a later read by someone else."""
    world.add_doc("a__HLD", 48, full_read_text=OLD_LINE)
    world.save_drive("a__HLD", FIRST_READ, OLD_LINE)
    world.changed_paragraphs_findings["a__HLD"] = [changed_paragraphs_finding("New line a__HLD 1.", "Who does this?")]
    assert world.run_changed_paragraphs_cold_reads()[0] == 1
    texts = {"read": world.texts["a__HLD"]}
    world.now += timedelta(hours=1)
    if read_since:
        world.edit("a__HLD", "since", 20)
        texts["since"], read_at = world.texts["a__HLD"], world.now.isoformat()
        full_read = full_read_fields(world.read_snapshot("a__HLD"))
        if read_since == "whole":
            world.save_snapshot("a__HLD", read_at, texts["since"], **full_read)
        else:
            world.save_snapshot(
                "a__HLD",
                FIRST_READ,
                OLD_LINE,
                **full_read,
                text_at_changed_paragraphs_cold_read=texts["since"],
                changed_paragraphs_cold_read_at=read_at,
                changed_paragraphs_cold_read_session_id="s2",
            )
        world.now += timedelta(hours=1)
    world.edit("a__HLD", "fix", 28)
    texts["now"] = world.texts["a__HLD"]
    before, drive = world.read_snapshot("a__HLD"), dict(world.drive)
    world.now += timedelta(hours=1)
    assert record_findings_taken(world, "a__HLD", taken) == 0
    after = world.read_snapshot("a__HLD")
    assert (
        after.get("text_at_changed_paragraphs_cold_read") == (texts[text_at_changed_paragraphs_cold_read] if text_at_changed_paragraphs_cold_read else None)
        and world.drive == drive
    )
    assert [after[field] for field in ("text", "read_at", "full_read_text")] == [before[field] for field in ("text", "read_at", "full_read_text")]
    assert not read_since or after == before


@pytest.mark.parametrize("problem", ["whole_read_due", "current", "error"])
def test_a_changed_paragraphs_cold_read_that_gives_nothing_does_not_stop_the_next_one(world, problem: str):
    """The doc changes much more meanwhile, and is left to run; or someone else reads it meanwhile; or the read fails, and is tried again."""
    fails = problem == "error"
    world.add_doc("a__notes", 48)
    world.add_doc("b__notes", 48)
    world.activity["a__notes"] = activity(180)  # so it is the first
    if fails:
        world.failing_changed_paragraphs = {"a__notes"}
        world.changed_paragraphs_findings["b__notes"] = [changed_paragraphs_finding("New line b__notes 1.", "Who does this?")]
    elif problem == "current":
        world.while_reading["a__notes"] = lambda: world.save_snapshot(
            "a__notes", FIRST_READ, OLD_LINE, text_at_changed_paragraphs_cold_read=world.texts["a__notes"]
        )
    else:
        world.while_reading["a__notes"] = lambda: world.edit("a__notes", "more", 120)
    code, output = world.run_changed_paragraphs_cold_reads()
    assert world.docs_read("changed_paragraphs") == ["a__notes", "b__notes"] and code == (1 if fails else 0)
    assert [owner for owner, _ in world.notices] == (["tools_manager"] if fails else []) and [sent["doc"] for sent in output["sent"]] == ["b__notes"] * fails
    assert only_warned_about(output, "a__notes") if fails else not output.get("reasons")
    assert problem != "current" or [doc["doc"] for doc in output["docs_read"]] == ["b__notes"]
    world.failing_changed_paragraphs = set()
    assert world.run_changed_paragraphs_cold_reads(minutes_later=120)[0] == 0 and world.reads == ([("a__notes", "changed_paragraphs")] if fails else [])


def test_a_doc_that_nn_gdocs_cannot_read_gets_its_changed_paragraphs_cold_read_in_the_next_run(world):
    world.add_doc("a__notes", 48)
    world.changed_paragraphs_findings["a__notes"] = [changed_paragraphs_finding("New line a__notes 1.", "Who does this?")]
    world.unreadable, before = {"a__notes"}, world.read_snapshot("a__notes")
    code, output = world.run_changed_paragraphs_cold_reads()
    assert code == 0 and only_warned_about(output, "a__notes")
    assert world.reads == world.notices == [] and world.read_snapshot("a__notes") == before
    world.unreadable = set()
    assert world.run_changed_paragraphs_cold_reads(minutes_later=120)[0] == 1 and world.reads == [("a__notes", "changed_paragraphs")]
    assert [owner for owner, _ in world.notices] == ["tools_manager"] and world.sent_findings() == {"a__notes": ["Who does this?"]}


@pytest.mark.parametrize("fails", ["list-folder", "send"])
def test_a_failure_that_is_not_about_one_doc_is_an_error_and_loses_nothing(world, fails: str):
    world.add_doc("a__notes", 48)
    world.changed_paragraphs_findings["a__notes"] = [changed_paragraphs_finding("New line a__notes 1.", "Who does this?")]
    world.list_fails, world.send_problem = fails == "list-folder", "no session" if fails == "send" else None
    code, output = world.run_changed_paragraphs_cold_reads()
    assert (code, output["output_state"]) == (2, "error") and output["reasons"]
    world.list_fails, world.send_problem = False, None
    assert world.run_changed_paragraphs_cold_reads(minutes_later=15)[0] == 1 and world.reads == (
        [] if fails == "send" else [("a__notes", "changed_paragraphs")]
    )
    [(owner, notice)] = world.notices
    assert owner == "tools_manager" and "record_findings_taken ID-a__notes" in notice


def test_a_doc_that_goes_on_failing_is_an_error_at_its_third_failure_and_then_once_a_day(world):
    """From then on it is read only every 4 hours. A read that works starts the count again."""
    a_read = [("a__notes", "changed_paragraphs")]
    world.add_doc("a__notes", 48)

    def run(minutes_later: int, reads: list[tuple[str, str]], *, is_error: bool = False) -> dict:
        code, output = world.run_changed_paragraphs_cold_reads(minutes_later=minutes_later)
        assert sorted(world.reads) == reads and code == (2 if is_error else 0), (code, world.reads, output)
        assert ("a__notes" in " ".join(output["reasons"])) if is_error else not output.get("reasons")
        return output

    world.failing_checks = {"a__notes"}
    assert only_warned_about(run(0, []), "a__notes")
    world.failing_checks, world.failing_changed_paragraphs = set(), {"a__notes"}
    assert only_warned_about(run(15, a_read), "a__notes")
    world.add_doc("b__notes", 48)
    world.changed_paragraphs_findings["b__notes"] = [changed_paragraphs_finding("New line b__notes 1.", "Who does this?")]
    third = run(15, [*a_read, ("b__notes", "changed_paragraphs")], is_error=True)
    assert third["output_state"] == "error" and "b__notes" not in " ".join(third["reasons"])
    assert [sent["doc"] for sent in third["sent"]] == ["b__notes"] and len(world.notices) == 1
    run(15, [])
    assert only_warned_about(run(4 * 60, a_read), "a__notes")
    run(20 * 60, a_read, is_error=True)
    world.failing_changed_paragraphs = set()
    run(4 * 60 + 15, a_read)
    world.edit("a__notes", "more", 20)
    world.failing_changed_paragraphs = {"a__notes"}
    run(2 * 60, a_read)
    run(15, a_read)
    run(15, a_read, is_error=True)


def test_while_run_is_going_another_run_and_run_changed_paragraphs_cold_reads_do_nothing(world):
    world.add_doc("a__notes", 120)
    world.add_doc("b__notes", 48)
    world.command("run")
    ended = []
    commands = (["run"], ["run_changed_paragraphs_cold_reads"])
    world.while_reading["a__notes"] = lambda: ended.extend(world.command(*words) for words in commands)
    assert world.run_next_day()[0] == 0 and world.reads == [("a__notes", "fast")]
    assert [(code, output["output_state"], output["other_run_is_going"]) for code, output in ended] == [(0, "nothing_sent", True)] * 2


def test_run_waits_for_a_run_changed_paragraphs_cold_reads_that_is_going(world):
    world.add_doc("a__notes", 120)
    world.add_doc("b__notes", 48)
    world.add_doc("c__notes", 48)
    world.command("run")
    world.now += timedelta(days=1)
    codes: list[int] = []

    def start(command: str) -> None:
        codes.append(main([command], home=world.home, now=lambda: world.now, runner=world.runner, send=world.send, draw=world.draw))

    run = threading.Thread(target=start, args=["run"], daemon=True)

    def start_run() -> None:
        run.start()
        time.sleep(0.5)  # long enough for a run that doesn't wait to make its read

    world.while_reading |= {"b__notes": start_run}
    world.activity["b__notes"] = activity(180)  # so it is the first
    start("run_changed_paragraphs_cold_reads")
    run.join(60)
    assert (
        not run.is_alive()
        and codes == [0, 0]
        and world.docs_read("changed_paragraphs") == ["b__notes", "c__notes"]
        and world.reads[2:] == [("a__notes", "fast")]
    )
    printed, outputs = world.capsys.readouterr().out.strip(), []
    while printed:
        output, end = json.JSONDecoder().raw_decode(printed)
        outputs.append(output)
        printed = printed[end:].strip()
    assert sorted(sorted((doc["doc"], doc["read"]) for doc in output["docs_read"]) for output in outputs) == [
        [("a__notes", "fast")],
        [("b__notes", "changed_paragraphs"), ("c__notes", "changed_paragraphs")],
    ]


def test_count_only_logs_each_doc_once_for_each_change_and_leaves_it_to_be_read(world):
    """Each run counts on from the one before, as if that one had read the doc."""
    world.add_doc("a__notes", 48)
    world.add_doc("b__notes", 72, text_at_changed_paragraphs_cold_read=f"{OLD_LINE}\n{lines('b__notes', 40)}")
    world.activity["a__notes"] = activity(120, user_changed=120)
    snapshots = [world.read_snapshot(name) for name in world.texts]
    log = world.home / ".local/state/NN_logs/pinfo/prose_review/changed_docs_cold_read/changed_paragraphs_cold_reads_counted.jsonl"

    def count(minutes_later: int) -> list[tuple[str, int, bool]]:
        """Each doc that would be read, its words, and whether the user changed it."""
        code, output = world.run_changed_paragraphs_cold_reads("--count_only", minutes_later=minutes_later)
        assert (code, output["output_state"]) == (0, "counted") and world.reads == world.notices == []
        return sorted((doc["doc"], doc["words"], doc["by_user"]) for doc in output["would_read"])

    assert count(0) == [("a__notes", 48, True), ("b__notes", 32, False)]
    logged = [json.loads(line) for line in log.read_text().splitlines()]
    assert sorted((line["doc"], line["doc_id"], line["words"], line["by_user"]) for line in logged) == [
        ("a__notes", "ID-a__notes", 48, True),
        ("b__notes", "ID-b__notes", 32, False),
    ]
    assert [datetime.fromisoformat(line["at"]) for line in logged] == [world.now] * 2
    assert count(15) == []
    world.edit("b__notes", "more", 24)
    assert count(120) == [("b__notes", 24, False)] and len(log.read_text().splitlines()) == 3
    assert [world.read_snapshot(name) for name in world.texts] == snapshots
    assert world.run_changed_paragraphs_cold_reads(minutes_later=15)[0] == 0 and world.docs_read("changed_paragraphs") == ["a__notes", "b__notes"]
