"""Have AI readers read the messages that NN's programs give agents, and tell each program's owner which ones mislead.

Usage:
    uv run --project ~/NN python -m nn.pinfo.prose_review.tool_message_cold_read run [--if_due | --program PATH ...] [--dry_run]
    uv run --project ~/NN python -m nn.pinfo.prose_review.tool_message_cold_read record_decision ID [ID ...] --decision accepted|declined|mistaken [--reason TEXT]
    uv run --project ~/NN python -m nn.pinfo.prose_review.tool_message_cold_read decisions_report [--days N]

run reads the programs on origin/main and takes the next batches of unread message pieces. For each batch, one mini-agent
lists the whole messages and the right next step from the code, then one for each message says what it would do after that
message, without the code or the other messages, and then one compares the two. A message that misled its reader goes to
the program's owner, and so does one that left the reader guessing if agents get it often. With --program it is a trial of
those programs, which sends nothing and marks nothing as read. The design is tool_message_cold_read__HLD.

A timer starts run --if_due every four hours. That takes batches only if the wait since the last round is over (job_pace__common). During the
wait it still notes the new pieces, and sends findings whose message an agent has got by now.
"""

from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import build_mini_agent_context_pack, read_mini_agent_setup, run_mini_agent_job
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.page_owner_find__common import find_owner
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import hold_lock
from nn.pinfo.prose_review.job_pace__common import JobPace, RunningRound, start_round
from nn.pinfo.prose_review.tool_message_cold_read.cold_read_records import (
    FAILURES_BEFORE_SET_ASIDE,
    Finding,
    Records,
    RecordsFolder,
    count_decisions,
    record_decision,
    write_round_results,
)
from nn.pinfo.prose_review.tool_message_cold_read.message_calls import MISLED, PROMPT_FILES, SETUP_FILES, AskModel, BatchReading, read_batch
from nn.pinfo.prose_review.tool_message_cold_read.message_pieces import Batch, Program, build_batches, is_program, read_program
from nn.pinfo.prose_review.tool_message_cold_read.message_sightings import (
    DAYS_COUNTED,
    Sighting,
    can_be_counted,
    count_sightings,
    find_missing_transcripts,
    find_rarest_sighting,
    list_fixed_parts,
    normalize_text,
)

TOOL_NAME = "tool_message_cold_read"
COMMAND = f"uv run --project ~/NN python -m nn.pinfo.prose_review.{TOOL_NAME}"
REPO_ROOT = Path(__file__).resolve().parents[5]
PACK_FOLDER = Path(".local/state/nn-agents/mini-agent-packs")  # in the home folder
NOTICE_FILE = Path(__file__).with_name("tool_message_notice__prompt.md")
CHECK_VERSION = 1  # raise it when the prompts or steps change so that they could find more: then all pieces are read again
DEFAULT_OWNER = "prose_review_system_manager"
MAX_NEW_BATCHES, MAX_OLD_BATCHES = 8, 2  # a run
MIN_TIMES_SEEN = 5  # for a guessed finding to be sent
MODEL_CALLS_AT_ONCE = 10  # of a run, all its batches together
SYMBOLIC_LINK_MODE = "120000"  # as git ls-tree shows it
GIT_TIMEOUT_S = 120
DECISIONS = ("accepted", "declined", "mistaken")
EXIT_CODES = {"clean": 0, "planned": 0, "recorded": 0, "reported": 0, "findings_listed": 1, "not_found": 1}

Runner = Callable[..., subprocess.CompletedProcess]


class ColdReadError(Exception):
    """The command can't go on; the message says why and what to do."""


@dataclass(frozen=True)
class Outside:
    """What the command works with outside itself, so that tests can replace it."""

    home: Path
    repo: Path
    now: Callable[[], datetime]
    runner: Runner
    job_runner: Callable[..., dict[str, Any]]
    send: Callable[[str, str], str | None]


# --- origin/main ---


@dataclass
class Main:
    """The files of one commit of origin/main."""

    outside: Outside
    commit: str = ""
    paths: list[str] = field(default_factory=list)
    programs: dict[str, Program] = field(default_factory=dict)  # by path, in the order of the paths
    warnings: list[str] = field(default_factory=list)

    def fetch(self) -> None:
        self._git("fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
        self.commit = self._git("rev-parse", "origin/main").strip()
        entries = [entry.split("\t", 1) for entry in self._git("ls-tree", "-r", "-z", self.commit, "--", "src/nn").split("\0") if entry]
        self.paths = sorted(path for kind, path in entries if not kind.startswith(SYMBOLIC_LINK_MODE))  # what a link leads to has its own path
        for path in filter(is_program, self.paths):
            try:
                self.programs[path] = read_program(path, self.read(path))
            except (SyntaxError, ValueError) as error:
                self.warnings.append(f"{path} was left out, because Python can't parse it: {error}")

    def read(self, path: str) -> str:
        return self._git("show", f"{self.commit}:{path}")

    def _git(self, *arguments: str) -> str:
        command = ["git", "-C", str(self.outside.repo), *arguments]
        try:
            done = self.outside.runner(command, capture_output=True, text=True, encoding="utf-8", timeout=GIT_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ColdReadError(f"{' '.join(command)} couldn't run: {error}") from error
        if done.returncode != 0:
            raise ColdReadError(f"{' '.join(command)} failed (exit {done.returncode}): {done.stderr.strip()[-300:]}")
        return done.stdout

    @property
    def pieces(self) -> set[str]:
        return {piece for program in self.programs.values() for piece in program.pieces}


# --- Which batches are next ---


@dataclass(frozen=True)
class Unread:
    """The pieces on main that a run could take, without those set aside."""

    new: set[str]
    old: set[str]  # also those that were read, but under a lower CHECK_VERSION

    def __bool__(self) -> bool:
        return bool(self.new or self.old)


def find_unread(pieces: set[str], records: Records) -> Unread:
    read = set(records.read_pieces)
    read_again = {piece for piece in read if records.read_versions.get(piece, 1) < CHECK_VERSION}
    old = pieces if records.old_pieces is None else pieces & (set(records.old_pieces) | read_again)
    left = pieces - (read - read_again) - records.set_aside
    return Unread(new=left - old, old=left & old)


def choose_batches(main: Main, records: Records, unread: Unread, sightings: dict[str, Sighting], now: datetime) -> tuple[list[Batch], bool]:
    """The next batches, and whether the limits leave out any."""

    def waited_since(program: Program) -> str:
        return min((records.first_seen.get(piece, now.isoformat()) for piece in program.pieces if piece in unread.new), default="")

    def times_seen(program: Program) -> int:
        return max((sightings[piece].count for piece in program.pieces if piece in unread.old and piece in sightings), default=0)

    programs = list(main.programs.values())  # by path, which the sorts keep where they find no difference
    new = build_batches(sorted(programs, key=waited_since), unread.new)
    old = build_batches(sorted(programs, key=times_seen, reverse=True), unread.old)
    return new[:MAX_NEW_BATCHES] + old[:MAX_OLD_BATCHES], len(new) > MAX_NEW_BATCHES or len(old) > MAX_OLD_BATCHES


# --- Reading ---


def build_ask(outside: Outside, main: Main) -> AskModel:
    """Reads every file that the calls need, so that a missing or broken one stops the run before any model runs."""
    setups = {call: read_mini_agent_setup(file) for call, file in SETUP_FILES.items()}
    for file in PROMPT_FILES.values():
        read_prompt_file(file, programs="", pieces="", messages="")
    with tempfile.TemporaryDirectory(prefix="nn_tool_message_cold_read_") as folder:
        for name in {name for setup in setups.values() for name in setup.files}:
            file = Path(folder) / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(main.read(name), encoding="utf-8")
        packs = {call: build_mini_agent_context_pack(setup, Path(folder)) for call, setup in setups.items()}

    def ask(call: str, brief: str) -> dict[str, Any]:
        try:
            with tempfile.TemporaryDirectory(prefix="nn_tool_message_cold_read_") as empty:
                return outside.job_runner(setups[call], packs[call], brief, cwd=Path(empty), pack_dir=outside.home / PACK_FOLDER)
        except OSError as error:  # such as a full /tmp: only this batch fails, and the cost of its earlier calls is kept
            return {"output_state": "error", "reasons": [f"the {call} call couldn't start or clean up: {error}"]}

    return ask


def list_findings(reading: BatchReading, found_at: str, round_id: str) -> list[Finding]:
    findings = []
    for found in reading.findings:
        key = json.dumps([found_at, reading.batch.programs, found.pieces, found.message.id])
        findings.append(
            Finding(
                id=hashlib.sha256(key.encode()).hexdigest()[:8],
                found_at=found_at,
                pieces=list(found.pieces),
                batch_programs=list(reading.batch.programs),
                message=found.message.text,
                shown_when=found.message.shown_when,
                right_step=found.message.right_step,
                reader_step=found.step.next_step,
                reader_guesses=found.step.guesses,
                verdict=found.judgment.verdict,
                reason=found.judgment.reason or "",
                better_wording=found.judgment.better_wording or "",
                round_id=round_id,
            )
        )
    return findings


def count_times_seen(finding: Finding, sightings: dict[str, Sighting]) -> int:
    """A message came at most as often as its rarest piece. 0 if none of its pieces can be counted."""
    rarest = find_rarest_sighting(finding.pieces, sightings)
    return rarest.count if rarest else 0


def show_finding(finding: Finding, main: Main, sightings: dict[str, Sighting]) -> dict[str, Any]:
    """The finding as the output gives it, with its places on main now."""
    places = [path for path, program in main.programs.items() if not program.pieces.keys().isdisjoint(finding.pieces)]
    program = next((path for path in sorted(finding.batch_programs) if path in places), places[0])
    lines = main.programs[program].pieces
    return {
        "id": finding.id,
        "program": program,
        "other_programs": [path for path in places if path != program],
        "line": min(lines[piece] for piece in finding.pieces if piece in lines),
        "message": finding.message,
        "shown_when": finding.shown_when,
        "right_step": finding.right_step,
        "reader_step": finding.reader_step,
        "reader_guesses": finding.reader_guesses,
        "verdict": finding.verdict,
        "reason": finding.reason,
        "better_wording": finding.better_wording,
        "times_seen_at_most": count_times_seen(finding, sightings),
    }


# --- Notices ---


def is_same_message(one: Finding, other: Finding) -> bool:
    """Whether all fixed parts of each finding's pieces stand in the other's message. The lists of pieces can differ if two batches gave the message."""

    def holds(finding: Finding, pieces: list[str]) -> bool:
        text = normalize_text(finding.message)
        return all(part in text for piece in pieces for part in list_fixed_parts(piece))

    return holds(one, other.pieces) and holds(other, one.pieces)


def shares_piece(one: Finding, other: Finding) -> bool:
    return not set(one.pieces).isdisjoint(other.pieces)


def is_due(finding: Finding, sightings: dict[str, Sighting]) -> bool:
    """Whether agents get the message often enough. A misled reader counts once an agent has got it, or if code can't tell whether one has."""
    if finding.notice_failed:  # it was due already
        return True
    times_seen = count_times_seen(finding, sightings)
    if finding.verdict == MISLED:
        return times_seen > 0 or not any(map(can_be_counted, finding.pieces))
    return times_seen >= MIN_TIMES_SEEN


@dataclass(frozen=True)
class FindingsToSend:
    chosen: list[Finding]
    due_ids: set[str]  # also of those that a chosen one covers


def choose_findings_to_send(records: Records, pieces: set[str], sightings: dict[str, Sighting]) -> FindingsToSend:
    """Of the waiting findings that are due, those that no other one covers: of several that share a piece or are on the same message, one is chosen.
    Those with a piece that is gone from main, or on a message that was sent before, are taken out of the records."""
    sent = [finding for finding in records.findings if finding.sent_at is not None]
    records.findings = [
        f for f in records.findings if f.sent_at is not None or (pieces.issuperset(f.pieces) and not any(is_same_message(f, earlier) for earlier in sent))
    ]
    due = [f for f in records.findings if f.sent_at is None and is_due(f, sightings)]
    chosen: list[Finding] = []
    for finding in sorted(due, key=lambda f: f.verdict != MISLED):
        if not any(shares_piece(finding, other) or is_same_message(finding, other) for other in chosen):
            chosen.append(finding)
    return FindingsToSend(chosen, {finding.id for finding in due})


def drop_covered_findings(records: Records, sent_ids: set[str], due_ids: set[str]) -> None:
    """After a notice has gone out, drop the waiting findings that its findings cover. A misled one that only shares a piece and wasn't due stays,
    because it can be right when the sent one isn't."""
    sent = [finding for finding in records.findings if finding.id in sent_ids]

    def is_covered(finding: Finding) -> bool:
        can_go = finding.verdict != MISLED or finding.id in due_ids
        return any(is_same_message(finding, other) or (can_go and shares_piece(finding, other)) for other in sent)

    records.findings = [finding for finding in records.findings if finding.sent_at is not None or not is_covered(finding)]


def build_notice(findings: list[dict[str, Any]]) -> str:
    parts = []
    for finding in findings:
        lines = [f"## {finding['id']}: {finding['program']}, line {finding['line']} ({finding['verdict']})"]
        if finding["other_programs"]:
            lines.append(f"- A text of it is also in: {', '.join(finding['other_programs'])}")
        lines += [
            f"- Message: {finding['message']}",
            f"- When an agent gets it: {finding['shown_when']}",
            f"- How often agents got it in the last {DAYS_COUNTED} days, as far as code can count it: {finding['times_seen_at_most']}",
            f"- Right next step, judged from the code: {finding['right_step']}",
            f"- What the AI reader would have done: {finding['reader_step']}",
        ]
        if finding["reader_guesses"]:
            lines.append(f"- What the AI reader had to guess: {finding['reader_guesses']}")
        lines += [f"- Reason: {finding['reason']}", f"- Better wording: {finding['better_wording']}"]
        parts.append("\n".join(lines))
    ids = " ".join(finding["id"] for finding in findings)
    return read_prompt_file(NOTICE_FILE, count=len(findings), findings="\n\n".join(parts), command=COMMAND, ids=ids)


def send_findings(main: Main, folder: RecordsFolder, sightings: dict[str, Sighting], output: dict[str, Any]) -> None:
    """Send each owner one notice. What was sent goes in the output's findings, and what couldn't be in its reasons."""
    to_send = folder.change(lambda records: choose_findings_to_send(records, main.pieces, sightings))
    by_owner: dict[str, list[dict[str, Any]]] = {}
    for finding in to_send.chosen:
        shown = show_finding(finding, main, sightings)
        by_owner.setdefault(find_owner(shown["program"], main.paths, main.read) or DEFAULT_OWNER, []).append(shown)
    for owner, findings in by_owner.items():
        problem = main.outside.send(owner, build_notice(findings))
        sent_ids = {finding["id"] for finding in findings}

        def note(records: Records, sent_ids: set[str] = sent_ids, problem: str | None = problem) -> None:
            for finding in records.findings:
                if finding.id in sent_ids and finding.sent_at is None:
                    finding.notice_failed = problem is not None
                    finding.sent_at = None if problem else main.outside.now().isoformat()
            if problem is None:
                drop_covered_findings(records, sent_ids, to_send.due_ids)

        folder.change(note)
        if problem:
            output["reasons"].append(
                f"the notice to {owner} with {len(findings)} finding(s) may not have arrived: {problem}. The next run sends it again, which can repeat it."
            )
        else:
            output["findings"] += findings


# --- run ---


def run_cold_read(outside: Outside, program_paths: list[str], dry_run: bool, if_due: bool) -> dict[str, Any]:
    output: dict[str, Any] = {
        "output_state": "error",
        **({"dry_run": True} if dry_run else {}),
        "changed": False,
        "reasons": [],
        "warnings": [],
        "findings": [],
        "pieces_read": 0,
        "new_pieces_left": None,
        "old_pieces_left": None,
        "cost_usd": 0.0,
    }
    folder, started = RecordsFolder(outside.home), outside.now()
    is_trial = bool(program_paths)
    if not is_trial:
        output |= {"batches_left_out_because": None, "next_round_at": None}
    running_round = None
    with ExitStack() as held:
        try:
            if not dry_run:
                folder.check_writable()
                if not is_trial and not held.enter_context(hold_lock(folder.run_lock_file)):
                    if if_due:  # the timer starts it again soon
                        return output | {"output_state": "clean", "other_run_is_going": True}
                    output["reasons"].append("another run is still going. Nothing was read or sent. Run this again when that one has ended.")
                    return output
            pace = JobPace(folder.folder)
            running_round = start_round(started, was_early=not pace.is_wait_over(started))
            batches = _read_and_send(outside, folder, program_paths, dry_run, if_due, started, pace, running_round, output)
        except Exception as error:  # noqa: BLE001 - so that the run's line and its cost are saved
            output["reasons"].append(describe_error(error))
            batches = []
        if running_round and not is_trial:
            try:
                if not dry_run:
                    if running_round.has_read:
                        JobPace(folder.folder).end_round(running_round, outside.now())
                    write_round_results(folder, outside.now())
                output["next_round_at"] = JobPace(folder.folder).show_next_round_time()
            except (OSError, ValueError) as error:
                output["reasons"].append(f"when the next round may start couldn't be saved or read: {describe_error(error)}")
        if output["reasons"]:
            output["output_state"] = "error"
        elif dry_run:
            return {
                "output_state": "findings_listed" if output["findings_to_send"] else "planned",
                "dry_run": True,
                "changed": output["changed"],
                "warnings": output["warnings"],
                "batches": [{"programs": list(batch.programs), "pieces": len(batch.pieces)} for batch in batches],
                "findings_to_send": output["findings_to_send"],
                **({} if is_trial else {key: output[key] for key in ("batches_left_out_because", "next_round_at")}),
            }
        else:
            output["output_state"] = "findings_listed" if output["findings"] else "clean"
        output["cost_usd"] = round(output["cost_usd"], 4)
        output["changed"] = folder.was_changed
        if not dry_run:
            counts = {key: output[key] for key in ("output_state", "pieces_read", "new_pieces_left", "old_pieces_left", "cost_usd")}
            counts |= {"if_due": if_due, "batches_left_out_because": output.get("batches_left_out_because")}
            try:
                folder.add_run({"at": started.isoformat(), "trial": is_trial, **counts, "batches": len(batches), "findings": len(output["findings"])})
            except OSError as error:
                output["output_state"] = "error"
                output["reasons"].append(f"the run's line couldn't be saved in {folder.runs_file}: {error}")
    return output


def _read_and_send(
    outside: Outside,
    folder: RecordsFolder,
    program_paths: list[str],
    dry_run: bool,
    if_due: bool,
    started: datetime,
    pace: JobPace,
    running_round: RunningRound,
    output: dict[str, Any],
) -> list[Batch]:
    """Do the run's work and note it in the output and the round as it goes; return the batches that it took, or that a dry run would take."""
    is_trial, is_real = bool(program_paths), not program_paths and not dry_run
    main = Main(outside, warnings=output["warnings"])
    main.fetch()
    chosen = [path.removeprefix("./") for path in program_paths]
    if unknown := [path for path in chosen if path not in main.programs]:
        raise ColdReadError(f"not a program that can be read on origin/main: {', '.join(unknown)}. Give the path of a Python file from the top of the repo.")
    pieces = main.pieces
    saved = folder.read()
    if is_real:
        records = folder.change(lambda records: note_pieces_on_main(records, pieces, started))
    else:
        records = saved if is_trial else note_pieces_on_main(copy.deepcopy(saved), pieces, started)
    unread = find_unread(pieces, records)
    selected = [program for path, program in main.programs.items() if path in chosen]
    output["warnings"] += find_missing_transcripts(outside.home)
    sightings = count_sightings(pieces, outside.home, started)  # of those already read too: an unread message can hold them
    has_more = False
    if is_trial:
        batches = build_batches(selected, pieces)
    elif if_due and running_round.was_early:
        batches, output["batches_left_out_because"] = [], "wait"
    else:
        batches, has_more = choose_batches(main, records, unread, sightings, started)
        output["batches_left_out_because"] = None if unread else "nothing_unread"
    ask = build_ask(outside, main)
    build_notice([])  # like build_ask, so that a missing or broken file stops the run before any model runs
    if dry_run:
        # Of those that wait since an earlier run. What the batches will bring isn't known yet.
        output["findings_to_send"] = [] if is_trial else [finding.id for finding in choose_findings_to_send(records, pieces, sightings).chosen]
        output["changed"] = not is_trial and bool(batches or output["findings_to_send"] or records != saved)
        return batches

    readings = []
    trial_findings: list[Finding] = []
    next_try = "Run the trial again once." if is_trial else "The next runs try it again by themselves, unless a warning says that its pieces are set aside."
    # A pool for the batches and one for their model calls: a batch waits for its calls, so in one pool the batches could take every thread.
    with ThreadPoolExecutor(max_workers=MODEL_CALLS_AT_ONCE) as call_pool, ThreadPoolExecutor(max_workers=MODEL_CALLS_AT_ONCE) as batch_pool:
        for future in as_completed([batch_pool.submit(read_batch, batch, main.programs, sightings, ask, call_pool) for batch in batches]):
            reading = future.result()
            readings.append(reading)
            output["cost_usd"] += reading.cost_usd
            running_round.has_read |= reading.model_answered
            if reading.problem:
                continue
            output["pieces_read"] += len(reading.batch.pieces)
            findings = list_findings(reading, started.isoformat(), running_round.id)
            if is_trial:
                trial_findings += findings
            else:
                folder.change(lambda records, reading=reading, findings=findings: note_batch_read(records, reading.batch, findings))
    failed = [reading for reading in readings if reading.problem]
    is_outage = bool(failed) and not running_round.has_read  # which says nothing about the pieces
    running_round.left_rest = has_more or bool(failed)
    is_reported = is_trial
    if batches and not is_trial:
        is_reported = bool(pace.choose_failures_to_report({"outage"} if is_outage else set(), started, once_a_day=if_due, save=True))
    output["reasons" if is_reported else "warnings"] += [
        f"a batch of {len(reading.batch.pieces)} pieces of {', '.join(reading.batch.programs)} wasn't read: {reading.problem}. {next_try}" for reading in failed
    ]
    if is_trial:
        shown = [show_finding(finding, main, sightings) for finding in trial_findings]
        output["findings"] = sorted(shown, key=lambda f: (f["verdict"] != MISLED, f["program"], f["line"]))
    else:
        if failed and not is_outage:
            folder.change(lambda records: note_failures(records, [reading.batch for reading in failed]))
        send_findings(main, folder, sightings, output)
    records = folder.read()
    left = find_unread(pieces, records)
    output["new_pieces_left"], output["old_pieces_left"] = len(left.new), len(left.old)
    if set_aside := records.set_aside & pieces:
        programs = " ".join(f"--program {path}" for path, program in main.programs.items() if not set_aside.isdisjoint(program.pieces))
        output["warnings"].append(
            f"{len(set_aside)} piece(s) are set aside, because their batches failed {FAILURES_BEFORE_SET_ASIDE} times. "
            f"Only a trial of their programs reads them: {COMMAND} run {programs}"
        )
    return batches


def note_pieces_on_main(records: Records, pieces: set[str], now: datetime) -> Records:
    if records.old_pieces is None:
        records.old_pieces = sorted(pieces)
    unread_new = pieces - set(records.old_pieces) - set(records.read_pieces)
    records.first_seen = {piece: records.first_seen.get(piece, now.isoformat()) for piece in sorted(unread_new)}
    return records


def note_batch_read(records: Records, batch: Batch, findings: list[Finding]) -> None:
    read_before = set(records.read_pieces)
    records.read_pieces += [piece for piece in batch.pieces if piece not in read_before]
    if CHECK_VERSION > 1:
        records.read_versions |= dict.fromkeys(batch.pieces, CHECK_VERSION)
    records.findings += findings
    for piece in batch.pieces:
        records.failures.pop(piece, None)
        records.first_seen.pop(piece, None)


def note_failures(records: Records, batches: list[Batch]) -> None:
    for batch in batches:
        for piece in batch.pieces:
            records.failures[piece] = records.failures.get(piece, 0) + 1


# --- The command ---


def describe_error(error: Exception) -> str:
    return str(error) if isinstance(error, ColdReadError) else f"{type(error).__name__}: {error}"


def read_days(text: str) -> int:
    days = int(text)
    if days < 1:
        raise ValueError
    return days


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=COMMAND,
        description="Have AI readers read the messages that NN's programs give agents, and tell the programs' owners which ones mislead.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run",
        help="read the unread messages that are next, and send the findings",
        description="Exit 0 if the run sent no finding, 1 if it sent at least one (a trial: found one), 2 if anything failed. Reads the unread messages that "
        "are next, and sends the findings to the programs' owners. A batch of messages whose reading failed is only a warning, unless no model call "
        "gave an answer or this is a trial. With --dry_run: exit 0 if no finding waits to be sent, 1 if at least one does, 2 if anything failed.",
    )
    which = run.add_mutually_exclusive_group()
    which.add_argument(
        "--if_due",
        action="store_true",
        help="for the timer: read only if the wait since the last round is over, which grows while no owner accepts a finding. "
        "Findings that wait are sent all the same. If another run is going, do nothing and exit 0",
    )
    which.add_argument(
        "--program",
        action="append",
        default=[],
        metavar="PATH",
        help="a trial of this program, from the top of the repo: it sends nothing and marks nothing as read. Repeatable",
    )
    run.add_argument("--dry_run", action="store_true", help="list the batches that a run would take; run no model, write and send nothing")
    decide = commands.add_parser(
        "record_decision",
        help="record what you decided about findings",
        description="Exit 0 if the decision is recorded, 1 if an ID is unknown (then nothing is saved), 2 on an error.",
    )
    decide.add_argument("ids", nargs="+", metavar="ID", help="the finding's ID, from the notice")
    decide.add_argument(
        "--decision",
        required=True,
        choices=DECISIONS,
        help="accepted: the message is or will be changed; declined: the finding is right, but not worth a change; mistaken: the finding is wrong",
    )
    decide.add_argument("--reason", metavar="TEXT", help="why, in a sentence")
    report = commands.add_parser(
        "decisions_report",
        help="count the findings by decision",
        description="Exit 0 with the number of findings that were sent in the last days, by decision, and the model cost of that time, or 2 on an error.",
    )
    report.add_argument("--days", type=read_days, default=28, metavar="N", help="how many days back, at least 1 (default 28)")
    return parser


def send_notice(owner: str, text: str) -> str | None:
    return run_send_named_agent_message(TOOL_NAME, owner, text, subprocess.run, can_wait=True).problem


def main(
    argv: Sequence[str] | None = None,
    *,
    home: Path | None = None,
    repo: Path = REPO_ROOT,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    runner: Runner = subprocess.run,
    job_runner: Callable[..., dict[str, Any]] = run_mini_agent_job,
    send: Callable[[str, str], str | None] = send_notice,
) -> int:
    args = build_parser().parse_args(argv)
    outside = Outside(home or Path.home(), repo, now, runner, job_runner, send)
    folder = RecordsFolder(outside.home)
    try:
        if args.command == "run":
            output = run_cold_read(outside, args.program, args.dry_run, args.if_due)
        elif args.command == "record_decision":
            unknown = record_decision(folder, args.ids, args.decision, args.reason, now())
            if unknown:
                reason = f"unknown finding IDs: {', '.join(unknown)}. Nothing was saved. Copy the IDs from the notice, and run this again with all of them."
                output = {"output_state": "not_found", "unknown_ids": unknown, "reasons": [reason]}
            else:
                output = {"output_state": "recorded", "changed": folder.was_changed}
                try:
                    write_round_results(folder, now())
                except (OSError, ValueError) as error:
                    reason = (
                        f"the decision is saved, but not yet what it says about the pace of the job: {describe_error(error)}. Run the same command once more."
                    )
                    output |= {"output_state": "error", "reasons": [reason]}
        else:
            output = {"output_state": "reported", **count_decisions(folder, DECISIONS, args.days, now())}
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output = {"output_state": "error", "reasons": [describe_error(error)]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {COMMAND}", file=sys.stderr)
    sys.exit(2)
