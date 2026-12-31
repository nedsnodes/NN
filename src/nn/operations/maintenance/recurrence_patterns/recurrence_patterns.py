"""Search NN's transcripts for the signs of problems whose root cause is known: is a fixed one back, and what do the others cost?

recurrence_patterns.json holds the signs. Each has:
  id, problem   a name for it, and what went wrong
  report        where its root cause is written, such as a pull request
  owner         the agent who gets the report again
  fixed         when the fix was merged (UTC), or null for a problem that is known and left as it is
  fix_cost      for one that isn't fixed: the NN_cost of the fix, in minutes over 1,000 days
  kinds         the kinds of event to look in: FAIL and OUT (the result of a failed and of any other call), RUN (a shell
                command), SAY (what the agent wrote) and USER (what was written to the agent)
  pattern       a regular expression for the event's text, in which a line break is written as a backslash and an n with a
                space on each side
  but_not       a second one, for hits to leave out, or ""
  known_case    when the problem showed before the fix (UTC), to the second
  question      optional, for a pattern that also finds much else: what a cheap model is asked about each hit (recurrence_judge). Only a hit
                that gets a yes counts, or one that the model didn't answer

A sign that doesn't find its known case is wrong: --check runs each over the second before and after its known case. A sign can also hit a text that is
only about the problem, so maintenance_manager looks at each hit after a fix, sends a real one to the owner with the report, and records with
--judged whether the sign was right. failed_calls_digest runs the search daily.

The same search looks for calls of what was cut from NN's programs (cut_names.json, read by cut_names): each cut is a sign for 60 days.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_job
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import read_JSON_file
from nn.common.transcript_read__common import EventKind, default_roots, list_record_events, list_transcripts, read_records, redact
from nn.operations.maintenance.recurrence_patterns.cut_names import CUT_NAMES_FILE, WATCH_TIME, CutName, read_cut_names
from nn.operations.maintenance.recurrence_patterns.recurrence_judge import HitToJudge, JobRunner, judge_hits, mark_match

TOOL_NAME = "recurrence_patterns"
SIGNS_FILE = Path(__file__).with_name("recurrence_patterns.json")
KINDS = frozenset({"FAIL", "OUT", "RUN", "SAY", "USER"})
CHECK_MARGIN = timedelta(seconds=1)
OLD_COPY_TIME = timedelta(hours=2)  # after a merge, agents still run the old code for a while
EXAMPLES_SHOWN = 3
# Texts about the signs, and answers of transcript_search and transcript_part_read, which quote old events.
OWN_MARKS = (TOOL_NAME, "recurrence_judge", "root_cause_signs", '"known_case"', '"by_kind"', "transcript_part_read: ")
ONE_CALL_COST = 0.016  # the NN_cost of recovering once: one more call of an agent, about 160,000 tokens, most of them cached
MIN_DAYS_PRICED = 7  # fewer days say too little about how often a problem happens
DAYS_PRICED = 1000
EXIT_CODES = {"nothing_new": 0, "checked": 0, "recorded": 0, "found": 1, "sign_missed_its_case": 1, "error": 2}


@dataclass(frozen=True)
class Sign:
    id: str
    problem: str
    report: str
    owner: str
    fixed: datetime | None
    kinds: frozenset[str]
    pattern: re.Pattern[str]
    but_not: re.Pattern[str] | None
    known_case: datetime
    fix_cost: float
    question: str = ""
    search_end: datetime | None = None  # only for a cut

    def matches(self, kind: str, text: str) -> re.Match[str] | None:
        if kind not in self.kinds or (self.but_not and self.but_not.search(text)):
            return None
        return self.pattern.search(text)


@dataclass
class SignHits:
    sign: Sign
    count: int = 0
    examples: list[tuple[datetime, str]] = field(default_factory=list)  # the last ones, by time

    def add(self, when: datetime, example: str) -> None:
        self.count += 1
        self.examples = sorted([*self.examples, (when, example)])[-EXAMPLES_SHOWN:]


@dataclass
class SignPaths:
    home: Path = field(default_factory=Path.home)
    signs_file: Path = SIGNS_FILE
    cut_names_file: Path = CUT_NAMES_FILE

    @property
    def counts_file(self) -> Path:
        """Per sign: days searched, hits, how often it was judged right or a false alarm, the fix after which its problem is known to be
        back, and whether the cost of an unfixed one was reported."""
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager" / "recurrence_patterns_counts.json"

    @property
    def pack_dir(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "mini-agent-packs"


def parse_utc(text: str) -> datetime:
    when = datetime.fromisoformat(text)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def read_signs(path: Path) -> list[Sign]:
    signs = []
    for number, item in enumerate(read_JSON_file(path, list, "correct it"), start=1):
        name = item.get("id", f"sign {number}") if isinstance(item, dict) else f"sign {number}"
        try:
            for key in ("id", "problem", "report", "owner", "pattern", "but_not", "known_case"):
                if not isinstance(item[key], str):
                    raise TypeError(f"{key} must be text")
            if item["fixed"] is None and (isinstance(item["fix_cost"], bool) or not isinstance(item["fix_cost"], int | float)):
                raise TypeError("fix_cost must be a number")
            if not isinstance(item.get("question", ""), str):
                raise TypeError("question must be text")
            kinds = frozenset(item["kinds"])
            if not kinds or kinds - KINDS:
                raise ValueError(f"kinds must be some of {sorted(KINDS)}, got {sorted(kinds)}")
            signs.append(
                Sign(
                    id=item["id"],
                    problem=item["problem"],
                    report=item["report"],
                    owner=item["owner"],
                    fixed=None if item["fixed"] is None else parse_utc(item["fixed"]),
                    kinds=kinds,
                    pattern=re.compile(item["pattern"]),
                    but_not=re.compile(item["but_not"]) if item["but_not"] else None,
                    known_case=parse_utc(item["known_case"]),
                    fix_cost=float(item["fix_cost"]) if item["fixed"] is None else 0.0,
                    question=item.get("question", ""),
                )
            )
        except (KeyError, TypeError, ValueError, re.error) as error:
            raise ValueError(f"{path}, {name}: {type(error).__name__}: {error}") from error
    if len({sign.id for sign in signs}) != len(signs):
        raise ValueError(f"{path}: two signs have the same id")
    return signs


def build_cut_sign(cut: CutName) -> Sign:
    return Sign(
        id=cut.id,
        problem=f"{cut.name} was cut.",
        report=cut.report,
        owner=cut.owner,
        fixed=cut.cut,
        kinds=frozenset({"FAIL", "OUT"}),  # OUT too, because a pipe such as | tail hides that the call failed
        pattern=cut.build_error_pattern(),
        but_not=None,
        known_case=cut.cut,
        fix_cost=0.0,
        search_end=cut.cut + WATCH_TIME,
    )


def read_signs_and_cuts(paths: SignPaths) -> list[Sign]:
    return read_signs(paths.signs_file) + [build_cut_sign(cut) for cut in read_cut_names(paths.cut_names_file)]


def flatten_text(text: str) -> str:
    """An event's text on one line, as the patterns see it. It is empty for a text about the signs, such as the digest's entry or the file of
    signs, because it quotes hits and would hit again each time someone reads it."""
    if any(mark in text for mark in OWN_MARKS):
        return ""
    return re.sub(r"\s*\n\s*", r" \\n ", redact(text))


def list_events(record: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """The kind, as the signs name it, and the text of each event in one record of a transcript."""
    for event in list_record_events(record):
        if event.kind in (EventKind.USER, EventKind.PEER, EventKind.PROGRAM, EventKind.AGENT):
            yield "SAY" if record["type"] == "assistant" else "USER", flatten_text(event.text)
        elif event.kind in (EventKind.RESULT, EventKind.FAILED):
            yield "FAIL" if event.kind == EventKind.FAILED else "OUT", flatten_text(event.text)
        elif event.kind == EventKind.CALL and event.tool == "Bash":
            yield "RUN", flatten_text(event.text)


Window = tuple[datetime, datetime]


def search_signs(paths: SignPaths, signs: dict[str, tuple[Sign, Window]], job_runner: JobRunner) -> tuple[dict[str, SignHits], list[str]]:
    """Each sign's hits in its own window, in one pass over the transcripts, and why the model left some of them unjudged. A fork or a resumed
    session copies old records into a new file, so each record counts once."""
    hits = {name: SignHits(sign) for name, (sign, _) in signs.items()}
    if not signs:
        return hits, []
    questions: list[tuple[SignHits, datetime, str, HitToJudge]] = []
    since, until = min(start for _, (start, _) in signs.values()), max(end for _, (_, end) in signs.values())
    seen: set[str] = set()
    for path, agent in list_transcripts(default_roots(paths.home), since):
        for _, when, record in read_records(path, since, until):
            due = [sign for sign, (start, end) in signs.values() if start <= when < end]
            uuid = record.get("uuid")
            if not due or uuid in seen:
                continue
            if uuid:
                seen.add(uuid)
            for kind, text in list_events(record):
                for sign in due:
                    if match := sign.matches(kind, text):
                        # Only the match: what stands beside it can be a password, which has no shape to hide it by. In a cut's match, so can another argument.
                        shown = sign.problem if sign.search_end else match.group()[:300]
                        example = f"{when:%m-%d %H:%MZ} {agent}: {shown}"
                        if sign.question:
                            hit = HitToJudge(sign.problem, sign.question, agent, kind, mark_match(text, *match.span()))
                            questions.append((hits[sign.id], when, example, hit))
                        else:
                            hits[sign.id].add(when, example)
    answers, reasons = judge_hits([hit for *_, hit in questions], job_runner, paths.pack_dir)
    for (found, when, example, _), answer in zip(questions, answers, strict=True):
        if answer is not False:
            found.add(when, example)
    return hits, reasons


def read_counts(path: Path) -> dict[str, dict[str, Any]]:
    return read_JSON_file(path, dict, "delete it to start the counts again") if path.exists() else {}


def build_signs_entry(hits: dict[str, SignHits], counts: dict[str, dict[str, Any]], since: datetime, unjudged: list[str]) -> str:
    """The part of the digest's message on signs, or "" if there is nothing to look at."""
    unsettled = [h for h in hits.values() if h.sign.fixed and h.count and counts[h.sign.id].get("failed_fix_made_at") != h.sign.fixed.isoformat()]
    back = [h for h in unsettled if not h.sign.search_end]
    missed = [h for h in unsettled if h.sign.search_end]
    costly = [h.sign for h in hits.values() if is_worth_fixing(h.sign, counts[h.sign.id])]
    lines = [f"{reason}. They count as hits, so look at those listed below yourself." for reason in unjudged]
    if back:
        lines.append(
            "Signs of fixed problems (recurrence_patterns). maintenance_manager: look at the hits, because a text about a problem can hit too. If one "
            "is real, send the owner the report and the new case. Either way, record it with the command under the sign; put false_alarm for right if "
            "it isn't real."
        )
    for h in back:
        lines.append(
            f"- {h.sign.id}: {h.count} hits since {since:%m-%d %H:%MZ}, all after its fix. {h.sign.problem} Report: {h.sign.report}. Owner: {h.sign.owner}."
        )
        lines += list_examples_and_command(h)
    if missed:
        lines.append(
            "Calls of what was cut from NN's programs. maintenance_manager: look at why each was made. If an agent needs what was cut, send the owner "
            "the case, and record it with the command under the name. If a text still names it, have the text corrected; for that, or if nobody "
            "needs it, put false_alarm for right."
        )
    for h in missed:
        lines.append(f"- {h.sign.id}: {h.count} hits since {since:%m-%d %H:%MZ}. Cut by: {h.sign.report}. Owner: {h.sign.owner}.")
        lines += list_examples_and_command(h)
    if costly:
        lines.append("Known problems that we don't fix, and that now cost more than a fix (minutes over 1,000 days). Tell each owner once:")
    for sign in costly:
        count = counts[sign.id]
        cost = price_over_1000_days(count)
        lines.append(
            f"- {sign.id}: {count['hits']} times in {count['days']:.0f} days, about {cost:.0f}; a fix {sign.fix_cost:g}. {sign.problem} Owner: {sign.owner}."
        )
    return "\n".join(lines)


def list_examples_and_command(found: SignHits) -> list[str]:
    command = f"uv run --project ~/NN python -m nn.operations.maintenance.recurrence_patterns --judged {found.sign.id} right"
    return [*(f"    {example}" for _, example in found.examples), f"    {command}"]


def price_over_1000_days(count: dict[str, Any]) -> float:
    return count["hits"] / count["days"] * DAYS_PRICED * ONE_CALL_COST


def is_worth_fixing(sign: Sign, count: dict[str, Any]) -> bool:
    if sign.fixed or count["days"] < MIN_DAYS_PRICED or count.get("cost_reported"):
        return False
    return price_over_1000_days(count) > sign.fix_cost


def search_and_count(paths: SignPaths, since: datetime, now: datetime, dry_run: bool, job_runner: JobRunner) -> tuple[str, dict[str, int]]:
    """Search the time from since to now, add the hits to the counts, and return the entry for the digest and each sign's hits."""
    signs = read_signs_and_cuts(paths)
    # An empty window is fine: a fix of the last hours has nothing to search yet, and a cut nothing any more after its search_end.
    windows = {s.id: (s, (max(since, s.fixed + OLD_COPY_TIME) if s.fixed else since, min(now, s.search_end or now))) for s in signs}
    hits, unjudged = search_signs(paths, windows, job_runner)
    counts = read_counts(paths.counts_file)  # after the search, so that a judgment saved during it isn't lost
    for sign in signs:
        count = counts.setdefault(sign.id, {"days": 0, "hits": 0, "right": 0, "false_alarms": 0})
        start, end = windows[sign.id][1]
        count["days"] += max(end - start, timedelta(0)) / timedelta(days=1)
        count["hits"] += hits[sign.id].count
    entry = build_signs_entry(hits, counts, since, unjudged)
    for sign in signs:
        if is_worth_fixing(sign, counts[sign.id]):
            counts[sign.id]["cost_reported"] = now.isoformat(timespec="seconds")
    if not dry_run:
        write_file_atomically(paths.counts_file, json.dumps(counts, indent=1), 0o600)
    return entry, {name: h.count for name, h in hits.items() if h.count}


def find_missed_cases(paths: SignPaths, sign_id: str, job_runner: JobRunner) -> tuple[list[str], int]:
    """The signs that don't find their known case, or whose question gets no yes for it, and how many were checked. sign_id is an ID, or all."""
    signs = [sign for sign in read_signs(paths.signs_file) if sign_id in (sign.id, "all")]
    if not signs:
        raise ValueError(f"{paths.signs_file} has no sign {sign_id}")
    hits, unjudged = search_signs(paths, {s.id: (s, (s.known_case - CHECK_MARGIN, s.known_case + CHECK_MARGIN)) for s in signs}, job_runner)
    if unjudged:
        raise RuntimeError(f"{'; '.join(unjudged)}. Run the check again")
    missed = [name for name, h in hits.items() if not h.count]
    return missed, len(signs)


def record_judgment(paths: SignPaths, sign_id: str, judgment: str) -> None:
    sign = next((s for s in read_signs_and_cuts(paths) if s.id == sign_id), None)
    if sign is None:
        raise ValueError(f"neither {paths.signs_file} nor {paths.cut_names_file} has {sign_id}")
    counts = read_counts(paths.counts_file)
    count = counts.setdefault(sign_id, {"days": 0, "hits": 0, "right": 0, "false_alarms": 0})
    count["right" if judgment == "right" else "false_alarms"] += 1
    if judgment == "right" and sign.fixed:
        count["failed_fix_made_at"] = sign.fixed.isoformat()  # quiet until the file has the time of the next fix
    write_file_atomically(paths.counts_file, json.dumps(counts, indent=1), 0o600)


def run_recurrence_patterns_cli(
    argv: list[str] | None = None, paths: SignPaths | None = None, now: datetime | None = None, job_runner: JobRunner = run_mini_agent_job
) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.recurrence_patterns",
        description=(
            "Search NN's Claude transcripts for the signs of problems whose root cause is known (recurrence_patterns.json), and for calls of what was "
            "cut from NN's programs in the last 60 days (cut_names.json). Without an option, search "
            "the last --hours and change nothing; failed_calls_digest runs the search that counts, daily. A cheap model judges the hits of a sign that "
            "has a question, in a search and in --check. Exit 0 if nothing needs a look, every "
            "checked sign finds its known case, or the judgment is recorded; 1 if a fixed problem may be back, something that was cut was called, an unfixed one costs more than its "
            "fix, or a sign misses its known case; 2 on an error."
        ),
    )
    what = parser.add_mutually_exclusive_group()
    what.add_argument(
        "--check",
        metavar="ID",
        help="check that a sign, or with 'all' every sign, finds its known case; do it once a new sign is in recurrence_patterns.json, before you commit it",
    )
    what.add_argument("--judged", nargs=2, metavar=("ID", "JUDGMENT"), help="record that the hits of a sign or a cut were 'right' or a 'false_alarm'")
    parser.add_argument("--hours", type=int, default=24, help="how far back to search (default 24)")
    args = parser.parse_args(argv)
    if args.hours <= 0:
        parser.error(f"--hours must be positive, got {args.hours}")
    if args.judged and args.judged[1] not in ("right", "false_alarm"):
        parser.error(f"JUDGMENT must be right or false_alarm, got {args.judged[1]}")
    paths = paths or SignPaths()
    try:
        if args.check is not None:
            missed, checked = find_missed_cases(paths, args.check, job_runner)
            result: dict[str, Any] = {"output_state": "sign_missed_its_case" if missed else "checked", "checked": checked, "missed": missed}
        elif args.judged:
            record_judgment(paths, *args.judged)
            result = {"output_state": "recorded", "changed": True}
        else:
            until = now or datetime.now(UTC)
            entry, hits = search_and_count(paths, until - timedelta(hours=args.hours), until, True, job_runner)
            result = {"output_state": "found" if entry else "nothing_new", "changed": False, "hits": hits, "entry": entry}
    except Exception as error:  # noqa: BLE001
        reason = " ".join(f"{type(error).__name__}: {error}".split())
        result = {"output_state": "error", "reasons": [reason]}
    return print_tool_output(TOOL_NAME, result, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.recurrence_patterns\n")
    sys.exit(2)
