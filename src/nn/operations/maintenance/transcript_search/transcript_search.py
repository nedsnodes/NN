"""Search what the user, agents and tools said in the transcripts of NN's Claude sessions, on ned-box and in its copies of the Mac's.

It prints one short line for each hit, so that an agent doesn't have to write a script or read a transcript to find something.
The promises are in maintenance__contract, section 17.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.transcript_read__common import EventKind, default_roots, list_record_events, list_transcripts, read_records, redact, shorten_session_id

TOOL_NAME = "transcript_search"
DEFAULT_DAYS = 3.0
DEFAULT_LIMIT = 30
SHOWN_BESIDE_MATCH = 100  # characters on each side
SHOWN_OF_MATCH = 300
MAX_DAYS = 36_500
OWN_COMMAND = re.compile(rf"-m\s+nn\.operations\.maintenance\.(?:{TOOL_NAME}|transcript_part_read)\b")  # both print what is in other transcripts
# A variable or a field that holds a credential, by its name: a password has no shape of its own, so redact can't know it. What a command works
# out, such as "$(cat FILE)", is no secret.
_CREDENTIAL_WORD = "[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY)"
_HIDDEN = r"\[REDACTED\]"
_SHELL_VALUE = r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|\\.|[^\s"'\\;&|])+"""  # quoted and unquoted parts can stand side by side
CREDENTIAL_IN_JSON = re.compile(rf'("(?i:{_CREDENTIAL_WORD})"\s*:\s*)"(?:[^"\\]|\\.)*"')
CREDENTIAL_LINE = re.compile(rf'^({_CREDENTIAL_WORD}=)(?!"?\$[({{]|{_HIDDEN}).+$', re.MULTILINE)  # as env prints it
CREDENTIAL = re.compile(rf"""\b({_CREDENTIAL_WORD}["']?(?:=|:[ ]?))(?!"?\$[({{\w]|{_HIDDEN}){_SHELL_VALUE}""", re.DOTALL)
WORKERS = 8  # half of ned-box's processors
EXIT_CODES = {"found": 0, "not_found": 1}


@dataclass(frozen=True, order=True)
class Hit:
    when: datetime
    path: Path
    line: int
    number: int  # of the event in its record
    agent: str
    kind: str
    speaker: str
    shown: str
    uuid: str

    @property
    def session(self) -> str:
        return shorten_session_id(self.path)

    def to_line(self) -> str:
        who = f"{self.kind} ({self.speaker})" if self.speaker else self.kind
        return f"{self.when.astimezone(PACIFIC):%m-%d %H:%M} {self.agent} {who}: {self.shown} [{self.session}:{self.line}]"


def build_pattern(text: str, is_regex: bool) -> re.Pattern[str]:
    """Words match across line breaks and any number of spaces. Case doesn't count."""
    return re.compile(text if is_regex else r"\s+".join(map(re.escape, text.split())), re.IGNORECASE)


def hide_credentials(text: str, *, is_shell_command: bool) -> str:
    """This hides the usual forms; whoever searches can read the transcripts anyway."""
    text = CREDENTIAL_IN_JSON.sub(r"\1[REDACTED]", text)
    if not is_shell_command:  # in one, another command can follow the value on the same line
        text = CREDENTIAL_LINE.sub(r"\1[REDACTED]", text)
    return CREDENTIAL.sub(r"\1[REDACTED]", text)


def show_match(text: str, match: re.Match[str]) -> str:
    start, end = max(0, match.start() - SHOWN_BESIDE_MATCH), min(len(text), match.end() + SHOWN_BESIDE_MATCH)
    found = match.group() if len(match.group()) <= SHOWN_OF_MATCH else match.group()[:SHOWN_OF_MATCH] + "…"
    shown = " ".join(f"{text[start : match.start()]}{found}{text[match.end() : end]}".split())
    return f"{'…' if start else ''}{shown}{'…' if end < len(text) else ''}"


def search_transcript(transcript: tuple[Path, str], pattern: re.Pattern[str], kinds: frozenset[str], start: datetime, end: datetime) -> list[Hit]:
    path, agent = transcript
    hits = []
    own_calls: set[str] = set()
    for line, when, record in read_records(path, start, end):
        for number, event in enumerate(list_record_events(record)):
            if event.tool == "Bash" and OWN_COMMAND.search(event.text):
                own_calls.add(event.call_id)
            if event.kind not in kinds or (event.call_id and event.call_id in own_calls) or not pattern.search(event.text):
                continue
            # Only now, because hiding secrets in every text is slow. What is found only in a secret isn't a hit.
            text = hide_credentials(redact(event.text), is_shell_command=event.tool == "Bash")
            if match := pattern.search(text):
                shown = show_match(text, match)
                hits.append(Hit(when, path, line, number, agent, event.kind, event.speaker or event.tool, shown, str(record.get("uuid") or "")))
    return hits


def search_transcripts(home: Path, pattern: re.Pattern[str], kinds: frozenset[str], agent: str, start: datetime, end: datetime, limit: int) -> dict[str, Any]:
    roots = default_roots(home)
    transcripts = [(path, label) for path, label in list_transcripts(roots, start) if agent.casefold() in label.casefold()]
    warnings = [
        f"{root.path} is missing, so no session of {root.machine} was searched: run this on ned-box, or ask maintenance_manager why mac_files_push stopped"
        for root in roots
        if not root.path.is_dir()
    ]
    if agent and not transcripts:
        nobody = f"no transcript of an agent whose name holds {agent!r} was changed in that time; names look like ned-box:tools_manager or mac:nn-leader"
        raise ValueError("; ".join([nobody, *warnings]))
    search = partial(search_transcript, pattern=pattern, kinds=kinds, start=start, end=end)
    with ProcessPoolExecutor(min(WORKERS, len(transcripts) or 1)) as pool:
        found = [hit for hits in pool.map(search, transcripts, chunksize=4) for hit in hits]
    # A resumed or forked session, or a subagent's, repeats records of the session it came from. The agent's own copy goes first.
    unique: dict[Any, Hit] = {}
    for hit in sorted(found, key=lambda hit: ("subagents" in hit.path.parts, hit)):
        unique.setdefault((hit.uuid or (hit.path, hit.line), hit.number), hit)
    hits = sorted(unique.values())
    shown = hits[-limit:]
    if len(hits) > limit:
        warnings.append(f"only the newest {limit} of {len(hits)} hits are shown; narrow the search with --kinds or --agent, or raise --limit")
    return {
        "output_state": "found" if hits else "not_found",
        "count": len(hits),
        "counts": {"by_kind": dict(Counter(hit.kind for hit in hits).most_common()), "by_agent": dict(Counter(hit.agent for hit in hits).most_common(10))},
        "hits": [hit.to_line() for hit in shown],
        "transcripts": {hit.session: str(hit.path) for hit in shown},
        "reasons": [] if hits else [f"nothing found in {len(transcripts)} transcripts since {start.astimezone(PACIFIC):%Y-%m-%d %H:%M %Z}"],
        "warnings": warnings,
    }


def run_transcript_search_cli(argv: list[str] | None = None, home: Path | None = None, now: datetime | None = None) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}",
        description=(
            "Run this on ned-box. It searches the transcripts of NN's Claude sessions there, and its copies of the Mac's, which can be a minute or more behind. Codex and "
            "Gemini sessions aren't searched. Each hit is one line: Pacific time, agent, kind, the text around the match, and [SESSION:LINE]; "
            "transcripts gives each SESSION's file. To read what stands around a hit in full, give its SESSION:LINE to nn.operations.maintenance.transcript_part_read. "
            "A Bash call that names either command is left out, with its result. Exit 0 if something was found, 1 if nothing was, 2 if it could not search."
        ),
        epilog=(
            "Kinds: user (what the user typed), peer (a message from another agent), program (the launch text, reminders, skills and task "
            "notifications), agent (what the agent wrote), call (a tool call, also a message that it sent), result (a call's result), failed (the "
            "result of a call that failed or was refused) and hook (what a hook told the agent). To prove that the user said something, use "
            "citation_check. Not searched: a slash command's name, the reminders that the app puts before the user's words, messages that the session never read, the agent's thinking, and the description of a Bash call."
        ),
    )
    parser.add_argument("text", metavar="TEXT", help="the words to find, in this order; case and line breaks don't count")
    parser.add_argument("--regex", action="store_true", help="TEXT is a Python regular expression")
    parser.add_argument("--kinds", default=",".join(EventKind), help="the kinds to search, comma-separated (default: all)")
    parser.add_argument("--agent", default="", help="only sessions whose agent's name holds this, such as tools_manager or mac:nn-leader")
    parser.add_argument("--days", type=float, default=DEFAULT_DAYS, help=f"how far back to search (default {DEFAULT_DAYS:g})")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"how many hits to show, the newest (default {DEFAULT_LIMIT})")
    args = parser.parse_args(argv)
    kinds = frozenset(args.kinds.split(","))
    if unknown := kinds - set(EventKind):
        parser.error(f"--kinds must be some of {', '.join(EventKind)}, got {', '.join(sorted(unknown))}")
    if not args.text.strip():
        parser.error("TEXT is empty")
    if not 0 < args.days <= MAX_DAYS or args.limit <= 0:
        parser.error(f"--days must be above 0 and at most {MAX_DAYS}, and --limit above 0")
    try:
        pattern = build_pattern(args.text, args.regex)
    except (re.error, ValueError, OverflowError, RecursionError) as error:
        parser.error(f"TEXT isn't a regular expression that Python can read: {error}")
    end = now or datetime.now(UTC)
    try:
        result = search_transcripts(home or Path.home(), pattern, kinds, args.agent, end - timedelta(days=args.days), end, args.limit)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, result, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}\n")
    sys.exit(2)
