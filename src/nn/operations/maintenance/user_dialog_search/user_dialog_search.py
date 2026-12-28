"""Print what the user and an agent said to each other about a topic, in all of the agent's sessions.

The user talks mostly with nn-leader, so nn-leader's sessions are searched too, whichever agent is asked for.
The promises are in maintenance__contract, section 21.
"""

from __future__ import annotations

import re
import shlex
import sys
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from nn.agent_systems.agent_memory.user_decision_check.user_decision_messages import list_turns_by_time
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC, QUESTION_PATTERN, SessionDialog, read_session_dialog, read_typed_text
from nn.common.command_frame__common import ToolArgumentParser
from nn.common.transcript_read__common import redact
from nn.operations.maintenance.transcript_search.transcript_search import hide_credentials
from nn.pinfo.docs_system.citation_check.citation_check__common import Findings
from nn.pinfo.docs_system.citation_check.session_search import PASTED_RE, SessionFolders, list_records

TOOL_NAME = "user_dialog_search"
LEADER = "nn-leader"
HEADER = "A later statement replaces an earlier one, and the current page wins over both, unless the user said something newer than the page."
DEFAULT_LIMIT = 30
SHOWN_OF_USER = 3000  # characters
SHOWN_OF_AGENT = 300
SHOWN_OF_QUESTION = 1000
SHOWN_BEFORE_QUOTE = 100
SHORT_ANSWER = 60  # A reply this short, such as "Yes", gets its topic from the question that it answers.
NOT_SEARCHED = "It doesn't see what the user answered to the question tool or when they refused a tool call."
SEARCH_THESE = "uv run --project ~/NN python -m nn.operations.maintenance.transcript_search {} --regex --kinds result,failed --days 30 --agent {}"
WORKERS = 8  # half of ned-box's processors
LAUNCH_OPENING = "Start up as "  # Launch texts from before 2026-12-10 don't say that the user didn't type them.
PARAGRAPH_BREAK = re.compile(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)")
# "asked the user" and the like introduce the agent's own question.
USER_QUOTE = re.compile(
    r"(?<!asked )(?<!told )(?<!to )\b(?P<before>the user\b[^\"“”]{0,200}(?:[:,]|\b(?:said|says|wrote|answered)))\s*"
    r"(?:\"(?P<straight>[^\"]+)\"|“(?P<curly>[^”]+)”)",
    re.IGNORECASE,
)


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


def hide_secrets(text: str) -> str:
    """Done before the search, because what stands only in a hidden part isn't a hit."""
    return hide_credentials(redact(text), is_shell_command=False)


def shorten(text: str, pattern: re.Pattern[str], length: int) -> str:
    """The part of a text around the first match, or its beginning."""
    text = " ".join(text.split())
    match = pattern.search(text)
    start = max(0, match.start() - length // 3) if match and len(text) > length else 0
    return f"{'…' if start else ''}{text[start : start + length]}{'…' if start + length < len(text) else ''}"


def to_pacific(timestamp: str) -> datetime:
    return datetime.fromisoformat(timestamp).astimezone(PACIFIC)


def find_question(text: str) -> str:
    """The last paragraph that asks something, or ""."""
    return next((paragraph for paragraph in reversed(PARAGRAPH_BREAK.split(text)) if QUESTION_PATTERN.search(paragraph)), "")


def choose_agent_texts(before: list[str], is_short: bool, pattern: re.Pattern[str]) -> list[str] | None:
    """Of the agent's reports since the user's last message, what the user may answer: the newest and, if that asks nothing, the newest question.
    For a short answer, the question that holds a topic, or None if there is none."""
    asking = next((text for text in reversed(before) if QUESTION_PATTERN.search(text)), "")
    if is_short:
        paragraphs = [paragraph for paragraph in PARAGRAPH_BREAK.split(asking) if pattern.search(paragraph) and QUESTION_PATTERN.search(paragraph)]
        return [shorten(paragraph, pattern, SHOWN_OF_QUESTION) for paragraph in paragraphs] or None
    newest = before[-1] if before else ""
    texts = [shorten(newest, pattern, SHOWN_OF_AGENT)] if newest else []
    question = shorten(find_question(asking), pattern, SHOWN_OF_QUESTION)
    if question in "".join(texts):
        return texts
    if " ".join(newest.split()).startswith(question):  # the report is that question
        return [question]
    return [*texts, question] if asking == newest else [question, *texts]  # as they were written


def find_exchanges(dialog: SessionDialog, agent: str, session: str, pattern: re.Pattern[str]) -> Iterator[Exchange]:
    # What the agent wrote last in each of its turns is its report to the user. The rest is notes on its work.
    reports = {turn.agent_turn: replace(turn, text=hide_secrets(turn.text)) for turn in dialog.turns if turn.speaker == "AGENT"}
    report_times = {(turn.timestamp, turn.agent_turn) for turn in reports.values()}
    before: list[str] = []
    for timestamp, turn in list_turns_by_time(dialog):
        if turn.speaker == "AGENT" and (turn.timestamp, turn.agent_turn) in report_times:
            before.append(reports[turn.agent_turn].text)
        typed = hide_secrets(read_typed_text(turn.text)) if turn.speaker == "USER" and not turn.text.startswith(LAUNCH_OPENING) else ""
        if not typed:
            continue
        may_answer, before = before, []  # a question that the user has answered isn't what the next message answers
        own_words, pasted = PASTED_RE.sub(" [PASTED TEXT] ", typed), [match["inside"] for match in PASTED_RE.finditer(typed) if pattern.search(match["inside"])]
        is_found = bool(pasted or pattern.search(PASTED_RE.sub(" ", typed)))  # not in the mark for pasted text
        if not is_found and len(typed) >= SHORT_ANSWER:
            continue
        agent_texts = choose_agent_texts(may_answer, not is_found, pattern)
        if agent_texts is None:
            continue
        lines = [f"AGENT: {text}" for text in agent_texts]
        lines.append(f"USER: {shorten(own_words, pattern, SHOWN_OF_USER)}")
        lines += [f"PASTED BY THE USER, maybe someone else's words: {shorten(text, pattern, SHOWN_OF_AGENT)}" for text in pasted]
        answer = reports.get(turn.agent_turn) if turn.agent_turn else None  # 0: never read
        if answer and answer.timestamp >= timestamp:
            lines.append(f"AGENT: {shorten(answer.text, pattern, SHOWN_OF_AGENT)}")
        yield Exchange(to_pacific(timestamp), agent, session, tuple(lines), own_words)


def find_passed_on_quotes(dialog: SessionDialog, agent: str, session: str, pattern: re.Pattern[str]) -> Iterator[Exchange]:
    """What nn-leader quoted from the user to this agent. Its messages also quote pages, and questions to the user."""
    for timestamp, turn in list_turns_by_time(dialog):
        if turn.speaker != f"MESSAGE FROM {LEADER}":
            continue
        for match in USER_QUOTE.finditer(turn.text):
            if match["before"].rstrip(" :,").endswith("I asked"):
                continue
            quote = hide_secrets(match["straight"] or match["curly"])
            introduction = " ".join(hide_secrets(match["before"]).split())[-SHOWN_BEFORE_QUOTE:]  # so that a reader sees whose words they are
            if pattern.search(quote):
                yield Exchange(
                    to_pacific(timestamp), agent, session, (f'{LEADER} QUOTED THE USER: …{introduction} "{shorten(quote, pattern, SHOWN_OF_USER)}"',), quote
                )


def search_session(record: Path, agent: str, pattern: re.Pattern[str]) -> tuple[list[Exchange], list[Exchange], str]:
    """The exchanges, nn-leader's quotes, and what couldn't be read, or ""."""
    dialog, session = read_session_dialog(record), record.stem.rpartition("__")[2][:8]
    unread = f"{dialog.unreadable_lines} lines of {record}" if dialog.unreadable_lines else ""
    return list(find_exchanges(dialog, agent, session, pattern)), list(find_passed_on_quotes(dialog, agent, session, pattern)), unread


def is_said_in(quote: str, said: str) -> bool:
    """Whether every part of a quote is in what the user said. A quote may leave out words, which it marks with ... or [...]."""
    parts = [" ".join(part.split()).casefold() for part in re.split(r"\[?(?:\.\.\.|…)\]?", quote)]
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
        reason = f"there is no session of an agent called {agent}: give the full name that it has now, such as tools_manager"
        raise ValueError("; ".join([reason, *(f"not searched: {part}" for part in unread)]))
    pattern = build_pattern(topics)
    jobs = [(record, name) for name, found in records.items() for record in found]
    with ProcessPoolExecutor(min(WORKERS, len(jobs))) as pool:
        found = list(pool.map(search_session, *zip(*jobs, strict=True), [pattern] * len(jobs), chunksize=4))
    # A resumed session repeats what the one before it holds, and nn-leader's quotes are mostly from its own chat.
    exchanges = {(exchange.when, exchange.user_text): exchange for spoken, _, _ in found for exchange in spoken}
    said = " ".join(" ".join(exchange.user_text.split()).casefold() for exchange in exchanges.values())
    unread += [missed for _, _, missed in found if missed]
    for _, quotes, _ in found:
        for quote in quotes:
            if not is_said_in(quote.user_text, said):
                exchanges.setdefault((quote.when, quote.user_text), quote)
    return sorted(exchanges.values())


def print_user_dialogs(home: Path, agent: str, topics: list[str], limit: int) -> int:
    """Returns the exit code."""
    unread: list[str] = []
    exchanges = search_user_dialogs(home, agent, topics, unread)
    for part in unread:
        print(f"{TOOL_NAME}: not searched: {part}", file=sys.stderr)
    if not exchanges:
        commands = "; ".join(SEARCH_THESE.format(shlex.quote(build_pattern(topics).pattern), name) for name in dict.fromkeys([agent, LEADER]))
        found_nothing = f"the user typed nothing about this to {agent} or {LEADER} in the sessions that were searched. Try other words. {NOT_SEARCHED} To search these: {commands}"
        print(f"{TOOL_NAME}: {'error' if unread else 'not_found'}: {found_nothing}", file=sys.stderr)
        return 2 if unread else 1
    shown = exchanges[-limit:]
    count = f"{len(exchanges)} found" + (f"; only the newest {len(shown)} are shown, --limit N shows more" if len(shown) < len(exchanges) else "")
    text = "\n\n".join([f"{HEADER}\n{count}.", *(exchange.to_text() for exchange in shown)])
    print(text)
    return 0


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
            f'Example: uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME} maintenance_manager backup "cloud copy" "time machine". An exchange is found if the user\'s words hold one of the topics, or if the user '
            "answered in a few words, such as Yes, a question that holds one. Long texts are cut; to read on, search the session, whose ID starts with the 8 characters "
            f"in brackets. {NOT_SEARCHED} To search these: {SEARCH_THESE.format('TOPIC', 'AGENT')}"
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
    try:
        return print_user_dialogs(home or Path.home(), args.agent, args.topics, args.limit)
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        print(f"{TOOL_NAME}: error: {' '.join(str(error).split()) or type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}\n")
    sys.exit(2)
