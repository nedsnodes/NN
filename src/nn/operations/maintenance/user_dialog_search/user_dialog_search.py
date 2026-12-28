"""Print what the user and an agent said to each other about a topic, in all of the agent's sessions.

The user talks mostly with nn-leader, so nn-leader's sessions are searched too, whichever agent is asked for.
The promises are in maintenance__contract, section 21.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC, QUESTION_PATTERN, SessionDialog, Turn, keep_user_talk, read_session_dialog
from nn.common.command_frame__common import ToolArgumentParser
from nn.common.transcript_read__common import redact
from nn.operations.maintenance.transcript_search.transcript_search import hide_credentials
from nn.pinfo.docs_system.citation_check.citation_check__common import Findings
from nn.pinfo.docs_system.citation_check.session_search import SessionFolders, list_records

TOOL_NAME = "user_dialog_search"
LEADER = "nn-leader"
HEADER = "A later statement replaces an earlier one, and the current page wins over both, unless the user said something newer than the page."
DEFAULT_LIMIT = 30
SHOWN_OF_USER = 3000  # characters
SHOWN_OF_AGENT = 300
SHOWN_OF_QUESTION = 1000
SHORT_ANSWER = 60  # A reply this short, such as "Yes", gets its topic from the question that it answers.
WORKERS = 8  # half of ned-box's processors
LAUNCH_OPENING = "Start up as "  # Launch texts from before 2026-12-10 don't say that the user didn't type them.
PARAGRAPH_BREAK = re.compile(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)")
QUOTE = re.compile(r'"([^"]*)"|“([^”]*)”')
SHORTEST_QUOTE = 15  # characters; a shorter one is mostly a name or a label


@dataclass(frozen=True, order=True)
class Exchange:
    when: datetime
    agent: str
    session: str
    lines: tuple[str, ...]
    user_text: str  # what the user said in it, to recognize a quote or a second copy of it

    def to_text(self) -> str:
        return "\n".join([f"{self.when:%Y-%m-%d %H:%M %Z} [{self.agent} {self.session}]", *(f"  {line}" for line in self.lines)])


def build_pattern(topics: list[str]) -> re.Pattern[str]:
    """Any of the topics, with any spaces and line breaks between its words. Case doesn't count."""
    return re.compile("|".join(r"\s+".join(map(re.escape, topic.split())) for topic in topics), re.IGNORECASE)


def shorten(text: str, pattern: re.Pattern[str], length: int) -> str:
    """The part of a text around the first match, or its beginning."""
    text = " ".join(hide_credentials(redact(text), is_shell_command=False).split())
    match = pattern.search(text)
    start = max(0, match.start() - length // 3) if match and len(text) > length else 0
    return f"{'…' if start else ''}{text[start : start + length]}{'…' if start + length < len(text) else ''}"


def split_exchanges(turns: Iterable[Turn]) -> Iterator[tuple[list[Turn], list[Turn], list[Turn]]]:
    """What the agent wrote before, what the user then said, and what the agent answered. An answer is also what the user's next words may answer."""
    before: list[Turn] = []
    said: list[Turn] = []
    after: list[Turn] = []
    for turn in turns:
        if turn.speaker != "USER":
            (after if said else before).append(turn)
        elif after:
            yield before, said, after
            before, said, after = after, [turn], []
        else:
            said.append(turn)
    if said:
        yield before, said, after


def read_when(turn: Turn) -> datetime:
    return datetime.fromisoformat(turn.timestamp).astimezone(PACIFIC)


def find_exchanges(dialog: SessionDialog, agent: str, session: str, pattern: re.Pattern[str]) -> Iterator[Exchange]:
    talk = keep_user_talk(dialog)
    turns = [turn for turn in [*talk.turns, *talk.unread] if turn.speaker in ("USER", "AGENT") and not turn.text.startswith(LAUNCH_OPENING)]
    for before, said, after in split_exchanges(turns):
        user_text = "\n".join(turn.text for turn in said)
        questions = []
        if not pattern.search(user_text):
            if len(user_text) >= SHORT_ANSWER:
                continue
            paragraphs = [paragraph for turn in before for paragraph in PARAGRAPH_BREAK.split(turn.text)]
            questions = [paragraph for paragraph in paragraphs if pattern.search(paragraph) and QUESTION_PATTERN.search(paragraph)]
            if not questions:
                continue
        asked = [shorten(text, pattern, SHOWN_OF_QUESTION) for text in questions] or [shorten(turn.text, pattern, SHOWN_OF_AGENT) for turn in before[-1:]]
        lines = [f"AGENT: {text}" for text in asked]
        lines += [f"USER: {shorten(turn.text, pattern, SHOWN_OF_USER)}" for turn in said]
        lines += [f"AGENT: {shorten(turn.text, pattern, SHOWN_OF_AGENT)}" for turn in after[:1]]
        yield Exchange(read_when(said[0]), agent, session, tuple(lines), user_text)


def find_passed_on_quotes(dialog: SessionDialog, agent: str, session: str, pattern: re.Pattern[str]) -> Iterator[Exchange]:
    """What nn-leader quoted from the user to this agent."""
    for turn in dialog.turns:
        if turn.speaker != f"MESSAGE FROM {LEADER}" or "user" not in turn.text.casefold():
            continue
        for match in QUOTE.finditer(turn.text):
            quote = match[1] or match[2] or ""
            if len(quote) >= SHORTEST_QUOTE and pattern.search(quote):
                yield Exchange(read_when(turn), agent, session, (f"{LEADER} QUOTED: {shorten(quote, pattern, SHOWN_OF_USER)}",), quote)


def search_session(record: Path, agent: str, pattern: re.Pattern[str]) -> tuple[list[Exchange], list[Exchange]]:
    dialog, session = read_session_dialog(record), record.stem.rpartition("__")[2][:8]
    return list(find_exchanges(dialog, agent, session, pattern)), list(find_passed_on_quotes(dialog, agent, session, pattern))


def is_said_in(quote: str, said: str) -> bool:
    """Whether every part of a quote is in what the user said. A quote may leave out words, which it marks with [...]."""
    parts = [" ".join(part.split()).casefold() for part in re.split(r"\[(?:\.\.\.|…)\]", quote)]
    return all(part in said for part in parts)


def search_user_dialogs(home: Path, agent: str, topics: list[str], unread: list[str]) -> list[Exchange]:
    """The exchanges, oldest first. What couldn't be read is added to unread."""
    folders = SessionFolders(
        projects=home / ".claude/projects",
        mac_transcripts=home / ".local/state/nn-agents/mac-transcripts",
        links=home / ".local/state/NN_logs/agent_systems/session_records",
        agent_renames=home / ".local/state/NN_logs/agent_systems/named_agents/agent_renames.txt",
    )
    if not folders.mac_transcripts.is_dir():
        unread.append(f"the Mac's sessions, because {folders.mac_transcripts} is missing: run this on ned-box, or ask maintenance_manager")
    findings = Findings(is_session=True)
    records = {name: list_records(name, folders, findings) for name in dict.fromkeys([agent, LEADER])}
    unread += dict.fromkeys(findings.unread)
    if not records[agent]:
        raise ValueError(f"there is no session of an agent called {agent}: give the full name that it has now, such as tools_manager")
    pattern = build_pattern(topics)
    jobs = [(record, name) for name, found in records.items() for record in found]
    with ProcessPoolExecutor(min(WORKERS, len(jobs))) as pool:
        found = list(pool.map(search_session, *zip(*jobs, strict=True), [pattern] * len(jobs), chunksize=4))
    # A resumed session repeats what the one before it holds, and nn-leader's quotes are mostly from its own chat.
    exchanges = {(exchange.when, exchange.user_text): exchange for spoken, _ in found for exchange in spoken}
    said = " ".join(" ".join(exchange.user_text.split()).casefold() for exchange in exchanges.values())
    for _, quotes in found:
        for quote in quotes:
            if not is_said_in(quote.user_text, said):
                exchanges.setdefault((quote.when, quote.user_text), quote)
    return sorted(exchanges.values())


def run_user_dialog_search_cli(argv: list[str] | None = None, home: Path | None = None) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}",
        description=(
            "Run this on ned-box. It prints, as text, what the user and AGENT said to each other about a topic in all of AGENT's sessions, also under its old names, "
            "oldest first. The user talks mostly with nn-leader, so nn-leader's sessions are searched too, and what nn-leader quoted from the user to AGENT. "
            "Exit 0 if something was found, 1 if nothing was, 2 if it could not search."
        ),
        epilog=(
            f'Example: {TOOL_NAME} maintenance_manager backup "cloud copy" "time machine". An exchange is found if the user\'s words hold one of the topics, or if the user '
            "answered in a few words, such as Yes, a question that holds one. Long texts are cut; to read on, search the session, whose ID starts with the 8 characters "
            "in brackets. For everything else that was said, use transcript_search."
        ),
    )
    parser.add_argument("agent", metavar="AGENT", help="the agent's name now, such as tools_manager")
    parser.add_argument("topics", metavar="TOPIC", nargs="+", help="words to find, in this order; case doesn't count. With several, any one is enough")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"how many exchanges to print, the newest (default {DEFAULT_LIMIT})")
    args = parser.parse_args(argv)
    if not all(topic.strip() for topic in args.topics):
        parser.error("a TOPIC is empty")
    if args.limit <= 0:
        parser.error("--limit must be above 0")
    unread: list[str] = []
    try:
        exchanges = search_user_dialogs(home or Path.home(), args.agent, args.topics, unread)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        print(f"{TOOL_NAME}: error: {' '.join(str(error).split()) or type(error).__name__}", file=sys.stderr)
        return 2
    for part in unread:
        print(f"{TOOL_NAME}: not searched: {part}", file=sys.stderr)
    if not exchanges:
        print(f"{TOOL_NAME}: not_found: the user said nothing about this to {args.agent} or {LEADER}; try other words", file=sys.stderr)
        return 1
    shown = exchanges[-args.limit :]
    count = f"{len(exchanges)} found" + (f"; only the newest {len(shown)} are shown, --limit N shows more" if len(shown) < len(exchanges) else "")
    text = "\n\n".join([f"{HEADER}\n{count}.", *(exchange.to_text() for exchange in shown)])
    print(text.encode("utf-8", "backslashreplace").decode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}\n")
    sys.exit(2)
