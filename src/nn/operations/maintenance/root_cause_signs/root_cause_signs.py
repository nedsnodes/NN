"""Search NN's transcripts for the signs of problems whose root cause is known: is a fixed one back, and what do the others cost?

root_cause_signs.json holds the signs. Each has:
  id, problem   a name for it, and what went wrong
  report        where its root cause is written, such as a pull request
  owner         the agent who gets the report again
  fixed         when the fix was merged (UTC), or null for a problem that is known and left as it is
  fix_cost      for one that isn't fixed: the NN_cost of the fix, in minutes over 1,000 days
  kinds         the kinds of event to look in: FAIL and OUT (the result of a failed and of any other call), RUN (a shell
                command), SAY (what the agent wrote) and USER (what was written to the agent)
  pattern       a regular expression for the event's text, in which a line break is written as a backslash and an n with a
                space on each side, and long texts are cut in the middle
  but_not       a second one, for hits to leave out, or ""
  known_case    when the problem showed before the fix (UTC), to the second

A sign that doesn't find its known case is wrong: --check runs each over the second before and after its known case. A sign can also hit a text that is
only about the problem, so maintenance_manager looks at each hit after a fix, sends a real one to the owner with the report, and records with
--judged whether the sign was right. failed_calls_digest runs the search daily.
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

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.operations.maintenance.transcript_sweep.transcript_sweep import TranscriptRoot, default_roots, label_transcript, redact
from nn.operations.maintenance.transcript_sweep_timer_run.transcript_sweep_timer_run import write_atomically

TOOL_NAME = "root_cause_signs"
SIGNS_FILE = Path(__file__).with_name("root_cause_signs.json")
KINDS = frozenset({"FAIL", "OUT", "RUN", "SAY", "USER"})
CHECK_MARGIN = timedelta(seconds=1)
OLD_COPY_TIME = timedelta(hours=2)  # after a merge, agents still run the old code for a while
HEAD_CHARS, TAIL_CHARS = 3000, 900
EXAMPLES_SHOWN = 3
OWN_MARKS = (TOOL_NAME, '"known_case"')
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

    def matches(self, kind: str, text: str) -> re.Match[str] | None:
        if kind not in self.kinds or (self.but_not and self.but_not.search(text)):
            return None
        return self.pattern.search(text)


@dataclass
class SignHits:
    sign: Sign
    count: int = 0
    examples: list[tuple[datetime, str]] = field(default_factory=list)  # the last ones, by time


@dataclass
class SignPaths:
    home: Path = field(default_factory=Path.home)
    signs_file: Path = SIGNS_FILE

    @property
    def counts_file(self) -> Path:
        """Per sign: days searched, hits, how often it was judged right or a false alarm, the fix after which its problem is known to be
        back, and whether the cost of an unfixed one was reported."""
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager" / "root_cause_signs_counts.json"


def parse_utc(text: str) -> datetime:
    when = datetime.fromisoformat(text)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def read_JSON_file(path: Path, shape: type, what_to_do: str) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{path} is not valid JSON ({error}); {what_to_do}") from error
    if not isinstance(data, shape):
        raise TypeError(f"{path} must hold a JSON {'list' if shape is list else 'object'}; {what_to_do}")
    return data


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
                )
            )
        except (KeyError, TypeError, ValueError, re.error) as error:
            raise ValueError(f"{path}, {name}: {type(error).__name__}: {error}") from error
    if len({sign.id for sign in signs}) != len(signs):
        raise ValueError(f"{path}: two signs have the same id")
    return signs


def flatten_text(content: Any) -> str:
    """The text of a message or a result on one line, as the patterns see it. It is empty for a text about the signs, such as the digest's entry
    or the file of signs, because it quotes hits and would hit again each time someone reads it."""
    if isinstance(content, list):
        content = "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    if any(mark in str(content) for mark in OWN_MARKS):
        return ""
    text = redact(str(content or ""))
    if len(text) > HEAD_CHARS + TAIL_CHARS:
        text = f"{text[:HEAD_CHARS]} [...] {text[-TAIL_CHARS:]}"
    return re.sub(r"\s*\n\s*", r" \\n ", text)


def list_events(record: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """The kind and the text of each event in one record of a transcript."""
    waited = record.get("attachment")
    if isinstance(waited, dict) and waited.get("type") == "queued_command":  # a message that arrived while the agent was working
        yield "USER", flatten_text(waited.get("prompt"))
        return
    message = record.get("message")
    if record.get("type") not in ("assistant", "user") or not isinstance(message, dict):
        return
    content = message.get("content")
    for part in [{"type": "text", "text": content}] if isinstance(content, str) else content or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            yield "SAY" if record["type"] == "assistant" else "USER", flatten_text(part.get("text"))
        elif part.get("type") == "tool_use" and part.get("name") == "Bash" and isinstance(part.get("input"), dict):
            yield "RUN", flatten_text(part["input"].get("command"))
        elif part.get("type") == "tool_result":
            yield "FAIL" if part.get("is_error") else "OUT", flatten_text(part.get("content"))


Window = tuple[datetime, datetime]


def search_signs(roots: list[TranscriptRoot], signs: dict[str, tuple[Sign, Window]]) -> dict[str, SignHits]:
    """Each sign's hits in its own window, in one pass over the transcripts. A fork or a resumed session copies old records into a new
    file, so each record counts once."""
    hits = {name: SignHits(sign) for name, (sign, _) in signs.items()}
    if not signs:
        return hits
    since = min(start for _, (start, _) in signs.values())
    days = {day for _, window in signs.values() for day in list_days(window)}
    in_days = re.compile(rf'"timestamp"\s*:\s*"(?:{"|".join(sorted(days))})')
    seen: set[str] = set()
    for root in roots:
        if root.required and not root.path.is_dir():
            raise FileNotFoundError(f"{root.path} is missing, so there is nothing to search")
        for path in sorted(p for folder in root.path.glob(root.folder_glob) for p in folder.rglob("*.jsonl")):
            if path.stat().st_mtime < since.timestamp():
                continue
            agent = label_transcript(root.machine, root.path, path)
            with path.open(encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    if not in_days.search(line):
                        continue  # cheaper than reading the JSON
                    try:
                        record = json.loads(line)
                        when = parse_utc(record["timestamp"])
                    except (ValueError, KeyError, TypeError):
                        continue  # the sweep reports lines that can't be read
                    due = [sign for sign, (start, end) in signs.values() if start <= when < end]
                    uuid = record.get("uuid")
                    if not due or uuid in seen:
                        continue
                    if uuid:
                        seen.add(uuid)
                    for kind, text in list_events(record):
                        for sign in due:
                            if match := sign.matches(kind, text):
                                found = hits[sign.id]
                                found.count += 1
                                # What stands beside a token can be a password, which has no shape to hide it by.
                                around = (0, 0) if "[REDACTED]" in match.group() else (60, 120)
                                shown = text[max(0, match.start() - around[0]) : match.end() + around[1]][:300]
                                found.examples = sorted([*found.examples, (when, f"{when:%m-%d %H:%MZ} {agent}: {shown}")])[-EXAMPLES_SHOWN:]
    return hits


def list_days(window: Window) -> list[str]:
    start, end = (time.astimezone(UTC).date() for time in window)
    return [str(start + timedelta(days=n)) for n in range((end - start).days + 1)]


def read_counts(path: Path) -> dict[str, dict[str, Any]]:
    return read_JSON_file(path, dict, "delete it to start the counts again") if path.exists() else {}


def build_signs_entry(hits: dict[str, SignHits], counts: dict[str, dict[str, Any]], hours: int) -> str:
    """The part of the digest's message on signs, or "" if there is nothing to look at."""
    back = [h for h in hits.values() if h.sign.fixed and h.count and counts[h.sign.id].get("back_after") != h.sign.fixed.isoformat()]
    costly = [h.sign for h in hits.values() if is_worth_fixing(h.sign, counts[h.sign.id])]
    lines = []
    if back:
        lines.append(
            "Signs of fixed problems (root_cause_signs). maintenance_manager: look at the hits, because a text about a problem can hit too. If one "
            "is real, send the owner the report and the new case. Either way, record it with the command under the sign; put false_alarm for right if "
            "it isn't real."
        )
    for h in back:
        lines.append(
            f"- {h.sign.id}: {h.count} hits in the last {hours} hours, all after its fix. {h.sign.problem} Report: {h.sign.report}. Owner: {h.sign.owner}."
        )
        lines += [f"    {example}" for _, example in h.examples]
        lines.append(f"    uv run --project ~/NN python -m nn.operations.maintenance.root_cause_signs --judged {h.sign.id} right")
    if costly:
        lines.append("Known problems that we don't fix, and that now cost more than a fix (minutes over 1,000 days). Tell each owner once:")
    for sign in costly:
        count = counts[sign.id]
        cost = price_over_1000_days(count)
        lines.append(
            f"- {sign.id}: {count['hits']} times in {count['days']:.0f} days, about {cost:.0f}; a fix {sign.fix_cost:g}. {sign.problem} Owner: {sign.owner}."
        )
    return "\n".join(lines)


def price_over_1000_days(count: dict[str, Any]) -> float:
    return count["hits"] / count["days"] * DAYS_PRICED * ONE_CALL_COST


def is_worth_fixing(sign: Sign, count: dict[str, Any]) -> bool:
    if sign.fixed or count["days"] < MIN_DAYS_PRICED or count.get("cost_reported"):
        return False
    return price_over_1000_days(count) > sign.fix_cost


def search_and_count(paths: SignPaths, now: datetime, hours: int, dry_run: bool) -> tuple[str, dict[str, int]]:
    """Search the last hours, add the hits to the counts, and return the entry for the digest and each sign's hits."""
    signs = read_signs(paths.signs_file)
    since = now - timedelta(hours=hours)
    # An empty window is fine: a fix of the last hours has nothing to search yet.
    hits = search_signs(default_roots(paths.home), {s.id: (s, (max(since, s.fixed + OLD_COPY_TIME) if s.fixed else since, now)) for s in signs})
    counts = read_counts(paths.counts_file)  # after the search, so that a judgment saved during it isn't lost
    for sign in signs:
        count = counts.setdefault(sign.id, {"days": 0, "hits": 0, "right": 0, "false_alarms": 0})
        count["days"] += hours / 24
        count["hits"] += hits[sign.id].count
    entry = build_signs_entry(hits, counts, hours)
    for sign in signs:
        if is_worth_fixing(sign, counts[sign.id]):
            counts[sign.id]["cost_reported"] = now.isoformat(timespec="seconds")
    if not dry_run:
        write_atomically(paths.counts_file, json.dumps(counts, indent=1))
    return entry, {name: h.count for name, h in hits.items() if h.count}


def find_missed_cases(paths: SignPaths, sign_id: str) -> tuple[list[str], int]:
    """The signs that don't find their known case, and how many were checked. sign_id is an ID, or all."""
    signs = [sign for sign in read_signs(paths.signs_file) if sign_id in (sign.id, "all")]
    if not signs:
        raise ValueError(f"{paths.signs_file} has no sign {sign_id}")
    hits = search_signs(default_roots(paths.home), {s.id: (s, (s.known_case - CHECK_MARGIN, s.known_case + CHECK_MARGIN)) for s in signs})
    missed = [name for name, h in hits.items() if not h.count]
    return missed, len(signs)


def record_judgment(paths: SignPaths, sign_id: str, judgment: str) -> None:
    sign = next((s for s in read_signs(paths.signs_file) if s.id == sign_id), None)
    if sign is None:
        raise ValueError(f"{paths.signs_file} has no sign {sign_id}")
    counts = read_counts(paths.counts_file)
    count = counts.setdefault(sign_id, {"days": 0, "hits": 0, "right": 0, "false_alarms": 0})
    count["right" if judgment == "right" else "false_alarms"] += 1
    if judgment == "right" and sign.fixed:
        count["back_after"] = sign.fixed.isoformat()  # quiet until the file has the time of the next fix
    write_atomically(paths.counts_file, json.dumps(counts, indent=1))


def run_root_cause_signs_cli(argv: list[str] | None = None, paths: SignPaths | None = None, now: datetime | None = None) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.root_cause_signs",
        description=(
            "Search NN's Claude transcripts for the signs of problems whose root cause is known (root_cause_signs.json). Without an option, search "
            "the last --hours and change nothing; failed_calls_digest runs the search that counts, daily. Exit 0 if nothing needs a look, every "
            "checked sign finds its known case, or the judgment is recorded; 1 if a fixed problem may be back, an unfixed one costs more than its "
            "fix, or a sign misses its known case; 2 on an error."
        ),
    )
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--check", metavar="ID", help="check that a sign, or with 'all' every sign, finds its known case; do it before you add one")
    what.add_argument("--judged", nargs=2, metavar=("ID", "JUDGMENT"), help="record that a sign's hits were 'right' or a 'false_alarm'")
    parser.add_argument("--hours", type=int, default=24, help="how far back to search (default 24)")
    args = parser.parse_args(argv)
    if args.hours <= 0:
        parser.error(f"--hours must be positive, got {args.hours}")
    if args.judged and args.judged[1] not in ("right", "false_alarm"):
        parser.error(f"JUDGMENT must be right or false_alarm, got {args.judged[1]}")
    paths = paths or SignPaths()
    try:
        if args.check:
            missed, checked = find_missed_cases(paths, args.check)
            result: dict[str, Any] = {"output_state": "sign_missed_its_case" if missed else "checked", "checked": checked, "missed": missed}
        elif args.judged:
            record_judgment(paths, *args.judged)
            result = {"output_state": "recorded", "changed": True}
        else:
            entry, hits = search_and_count(paths, now or datetime.now(UTC), args.hours, dry_run=True)
            result = {"output_state": "found" if entry else "nothing_new", "changed": False, "hits": hits, "entry": entry}
    except Exception as error:  # noqa: BLE001
        reason = " ".join(f"{type(error).__name__}: {error}".split())
        result = {"output_state": "error", "reasons": [reason]}
    return print_tool_output(TOOL_NAME, result, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.root_cause_signs\n")
    sys.exit(2)
