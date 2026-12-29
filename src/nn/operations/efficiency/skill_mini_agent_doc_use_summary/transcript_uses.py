"""Find in Claude Code transcripts each use of a skill, a doc or a subagent: who, when, what led to it, what it cost and how it ended.

What this module knows about the transcripts beyond transcript_read__common:
- A Skill call loads the skill's text in a later record of type "user" with isMeta, whose sourceToolUseID is the call's ID. A skill that the user
  typed as /NAME has such a record without a call.
- An attachment of type "file" or "instructions" is a doc that was loaded at the start, not one that the agent chose to read. One of type
  "skill_listing" is the list of all skills, which every session loads.
- A subagent's transcript is subagents/agent-ID.jsonl, and agent-ID.meta.json beside it names its type.
- A subagent has no led_by, turn_started_by or state: its own transcript doesn't have them.
- A resumed or forked session repeats old records, so a use counts once, by the ID of its call or record.

Tokens are estimated as characters divided by 4. A text costs its price once when it is loaded, and then the price of a cache read in every later
request until the session is compacted or ends.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.claude_api_price__common import list_extra_requests, price_turn
from nn.common.transcript_read__common import EventKind, join_text, list_record_events

CHARACTERS_PER_TOKEN = 4
SKILL_LIST = "(list of all skills)"
UNNAMED_DOC = "(not a current NN doc, or named only by a shell variable)"
OWN_CHOICE = "own choice"  # nothing in the turn named it
TRIAL_AGENT = re.compile(r"trial|tmp|temp|zz|drill|pilot|test-")  # worktrees that agents make for trials and tests
# The command may stand in a shell variable or function, so only the word read is sure. DocNames then says whether what follows names a doc.
_GDOCS_READ = re.compile(r"""\sread(?:\s+--[\w-]+(?:[ =](?:"[^"]*"|'[^']*'|(?!-)\S+))?)*\s+("[^"]+"|'[^']+'|[^\s|;&"'-][^\s|;&]*)""")
_PROGRAM = re.compile(r"-m (?:\w+\.)*(\w+)")
_FILE_READ = re.compile(r"(?:^|[|;&\n(]\s*)(?:cat|sed|head|tail|less|awk|git show)\b([^|;&\n>]*)(?=$|[|;&\n])")
_ERROR_REDIRECT = re.compile(r"\s*2>>?\s*(?:&1|[^\s|;&)]+)")  # the text still goes to the agent
_MARKDOWN = re.compile(r"""[^\s"'=:]+\.md\b""")
_HERE_DOCUMENT = re.compile(r"<<-?\s*['\"]?(\w+).*?\n\s*\1\b", re.DOTALL)
_DRIVE_ID = re.compile(r"[-\w]{25,}")  # those seen so far have 28 to 44 characters
_SKILL_FILE = re.compile(r"skills/([\w-]+)/SKILL\.md$")
_SKILL_FOLDER = re.compile(r"skills/([\w-]+)")
_WORD = re.compile(r"\w+")
_HYPHENATED = re.compile(r"[\w-]+")  # nn-leader__instructions
_GDOCS_STATE = re.compile(r'"output_state": ?"(\w+)"')
_TOKEN_COUNTS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


@dataclass(frozen=True)
class DocNames:
    """The docs that count as NN's, and how a path or an ID in a command names one."""

    titles: frozenset[str]
    by_drive_id: dict[str, str]

    def find(self, name: str) -> str:
        name = name.strip("\"'")
        for drive_id in _DRIVE_ID.findall(name):
            if drive_id in self.by_drive_id:
                return self.by_drive_id[drive_id]
        if skill := _SKILL_FILE.search(name):
            return f"SKILL.md of {skill[1]}"
        if name.endswith("/.claude/CLAUDE.md"):
            return f"{'mac' if name.startswith('/Users/') else 'ned_box'}_claude__instructions"  # each machine has a master of its own
        title = re.sub(r"^\d\d_", "", name.rpartition("/")[2].removesuffix(".md"))  # start_docs/02_NN_principles.md
        return title if title in self.titles else UNNAMED_DOC


@dataclass
class Use:
    kind: str  # skill, doc or subagent; mini-agents come from their logs
    name: str
    id: str  # of the call or the record in the transcript
    at: str
    agent: str
    session: str
    branch: str = ""
    in_subagent: bool = False
    chosen: bool = True  # False: loaded at the start or again after a compaction
    turn_started_by: str = ""
    led_by: str = ""  # what last named it in the same turn
    version: str = ""  # of a skill: the start of its text's sha256
    model: str = ""
    effort: str = ""
    tokens: int = 0  # of the text loaded; of a mini-agent or subagent: all that it read and wrote
    price: float = 0.0
    later_price: float = 0.0  # what the text costs in the later requests of the session
    seconds: float | None = None
    state: str = ""


@dataclass(frozen=True)
class ModelRequest:
    model: str
    at: str
    tokens: int
    price: float
    asked_at: str  # when the prompt or result that it answers came


@dataclass
class TranscriptUses:
    uses: list[Use] = field(default_factory=list)
    requests: dict[str, ModelRequest] = field(default_factory=dict)  # by ID
    subagent: Use | None = None  # without its figures: a forked one repeats requests of its parent, which only the caller knows
    unreadable_lines: int = 0  # such as the last line of a session that is writing it


@dataclass
class _Session:
    """What is known while one transcript is read."""

    agent: str
    session: str
    in_subagent: bool
    docs: DocNames
    skills: frozenset[str]
    # Of each text: how many requests and compactions came before it, its characters, and the use.
    uses: list[tuple[int, int, int, Use]] = field(default_factory=list)
    calls: dict[str, tuple[str, dict[str, Any], Use, dict[str, str]]] = field(default_factory=dict)  # the last is what led to each doc it reads
    requests: dict[str, ModelRequest] = field(default_factory=dict)
    compactions: list[int] = field(default_factory=list)  # how many requests came before each
    turn_started_by: str = ""
    named_by: dict[str, str] = field(default_factory=dict)
    first_entrypoint: str = ""
    last_input_at: str = ""


def read_transcript_uses(path: Path, label: str, docs: DocNames, skills: frozenset[str]) -> TranscriptUses:
    """The uses in one transcript. Nothing for a trial or a session that claude -p started."""
    agent = label.partition(":")[2].partition(" subagent")[0]
    if TRIAL_AGENT.search(agent):
        return TranscriptUses()
    in_subagent = "subagents" in path.parts
    session = _Session(agent, path.parts[path.parts.index("subagents") - 1] if in_subagent else path.stem, in_subagent, docs, skills)
    unreadable = 0
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if line.startswith(('{"type":"api-request-shape"', '{"type":"call-started"')):  # large copies of what other records say
                continue
            try:
                record = json.loads(line)
            except ValueError:
                unreadable += 1
                continue
            if isinstance(record, dict):
                _read_record(record, session)
    if session.first_entrypoint == "sdk-cli":  # one opened again somewhere else has a second entrypoint
        return TranscriptUses()
    uses = [_price_text(use, before, compactions, characters, session) for before, compactions, characters, use in session.uses]
    is_compaction = path.stem.startswith("agent-acompact-")
    return TranscriptUses(uses, session.requests, _find_subagent(path, session) if in_subagent and not is_compaction else None, unreadable)


def _read_record(record: dict[str, Any], session: _Session) -> None:
    session.first_entrypoint = session.first_entrypoint or record.get("entrypoint") or ""
    kind, message = record.get("type"), record.get("message") or {}
    if kind == "system" and record.get("subtype") == "compact_boundary":
        session.compactions.append(len(session.requests))
    elif kind == "attachment":
        _read_attachment(record, session)
    elif kind == "assistant" and message.get("id") and message.get("model") != "<synthetic>":
        model, usage = message.get("model") or "", message.get("usage") or {}
        spent = [usage, *(extra for _, extra in list_extra_requests(model, usage))]
        tokens = sum(counts.get(key) or 0 for counts in spent for key in _TOKEN_COUNTS)
        begun = session.requests.get(message["id"])  # each block of an answer has a record of its own
        asked_at = begun.asked_at if begun else session.last_input_at
        session.requests[message["id"]] = ModelRequest(model, record.get("timestamp") or "", tokens, price_turn(model, usage), asked_at)
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                use = _new_use(record, session, block["id"], model=model, effort=record.get("effort") or "")
                tool, given = block.get("name") or "", block.get("input") or {}
                led_by = {
                    doc: session.named_by.get(doc, OWN_CHOICE) for doc in (session.docs.find(name) for name in _list_docs_read(tool, given, session.docs))
                }
                session.calls[block["id"]] = (tool, given, use, led_by)
                if tool == "Skill":
                    use.kind, use.name = "skill", str(given.get("skill"))
                    use.led_by = session.named_by.get(use.name, OWN_CHOICE)
    elif kind == "user":
        session.last_input_at = record.get("timestamp") or ""
        if not _read_skill_text(record, session):
            _read_results(record, session)
    _note_names(record, session)


def _new_use(record: dict[str, Any], session: _Session, use_id: str, **fields: Any) -> Use:
    return Use(
        kind="doc",
        name="",
        id=use_id,
        at=record.get("timestamp") or "",
        agent=session.agent,
        session=session.session,
        branch=record.get("gitBranch") or "",
        in_subagent=session.in_subagent,
        turn_started_by=session.turn_started_by,
        **fields,
    )


def _add_text(session: _Session, use: Use, characters: int) -> None:
    session.uses.append((len(session.requests), len(session.compactions), characters, use))


def _read_attachment(record: dict[str, Any], session: _Session) -> None:
    attachment = record.get("attachment") or {}
    record_id = record.get("uuid") or ""
    kind = attachment.get("type")
    texts: list[tuple[str, str]] = []  # name and text
    if kind == "file":
        content = attachment.get("content")
        file = content.get("file") if isinstance(content, dict) else None
        if str(attachment.get("filename")).endswith(".md") and isinstance(file, dict):
            texts = [(session.docs.find(attachment["filename"]), str(file.get("content") or ""))]
    elif kind == "instructions":
        texts = [(session.docs.find(str(file.get("path"))), str(file.get("content") or "")) for file in attachment.get("files") or []]
    elif kind == "skill_listing":
        texts = [(SKILL_LIST, str(attachment.get("content") or ""))]
    elif kind == "invoked_skills":
        texts = [(str(skill.get("name")), str(skill.get("content") or "")) for skill in attachment.get("skills") or []]
    for name, text in texts:
        use = _new_use(record, session, f"{record_id}/{name}", chosen=False)
        use.kind, use.name, use.led_by = "skill" if kind in ("skill_listing", "invoked_skills") else "doc", name, "start or compaction"
        _add_text(session, use, len(text))


def _read_skill_text(record: dict[str, Any], session: _Session) -> bool:
    """Whether the record is the text of a skill, which an earlier call or the user's /NAME loaded."""
    text = join_text((record.get("message") or {}).get("content"))
    if not record.get("isMeta") or not text.startswith("Base directory for this skill"):
        return False
    call = session.calls.get(record.get("sourceToolUseID") or "")
    if call and call[2].kind == "skill":
        use = call[2]
    else:
        use = _new_use(record, session, record.get("uuid") or "")
        use.kind, use.name, use.led_by = "skill", _name_loaded_skill(record, text), "typed by the user"
    use.version, use.state = hashlib.sha256(text.partition("\n")[2].encode()).hexdigest()[:12], "loaded"
    _add_text(session, use, len(text))
    return True


def _name_loaded_skill(record: dict[str, Any], text: str) -> str:
    """The folder of a skill from the claude.ai account doesn't have the skill's name, so invokedSkill goes first; older records lack it."""
    if name := (record.get("invokedSkill") or {}).get("name"):
        return str(name)
    folder = _SKILL_FOLDER.search(text)
    return folder[1] if folder else "?"


def _read_results(record: dict[str, Any], session: _Session) -> None:
    content = (record.get("message") or {}).get("content")
    failed = {event.call_id for event in list_record_events(record) if event.kind is EventKind.FAILED}  # a refused one doesn't have is_error
    for block in content if isinstance(content, list) else []:
        call = session.calls.get(str(block.get("tool_use_id"))) if isinstance(block, dict) else None
        if not call or block["tool_use_id"] in failed:
            continue
        tool, _, use, led_by = call
        text = join_text(block.get("content"))
        state = _GDOCS_STATE.search(text) if tool.startswith("mcp__") else None
        if state and state[1] != "ok":  # the MCP server's refusal isn't an error for Claude Code
            continue
        for name, source in led_by.items():
            read = Use(**{**vars(use), "name": name, "id": f"{use.id}/{name}", "state": "read", "led_by": source})
            _add_text(session, read, len(text) // len(led_by))


def _list_docs_read(tool: str, given: dict[str, Any], docs: DocNames) -> Iterator[str]:
    """The paths, titles or IDs of the docs that a call read, as the call names them."""
    if tool == "Read" and str(given.get("file_path")).endswith(".md"):
        yield str(given["file_path"])
    elif tool == "Bash":
        command = _ERROR_REDIRECT.sub("", _HERE_DOCUMENT.sub("", str(given.get("command") or "")))
        if "nn-gdocs" in command:
            yield from (name for name in _GDOCS_READ.findall(command) if "$" in name or docs.find(name) != UNNAMED_DOC)
        for arguments in _FILE_READ.findall(command):
            yield from _MARKDOWN.findall(arguments)
    elif "gdocs" in tool and "read" in tool:
        yield from (str(value) for key, value in given.items() if "doc" in key)


def _note_names(record: dict[str, Any], session: _Session) -> None:
    """Remember who started the turn, and which skills and docs its texts have named so far, and where."""
    if record.get("isCompactSummary"):  # Claude Code writes it in the middle of a turn
        return
    events = list_record_events(record)
    is_peer = (record.get("origin") or {}).get("kind") == "peer"  # another agent or a subagent's report; has isMeta too, like a skill's text
    has_result = any(event.kind in (EventKind.RESULT, EventKind.FAILED) for event in events)
    starts_turn = (
        record.get("type") == "user" and (is_peer or not record.get("isMeta")) and not has_result
    )  # a message that comes during a turn is an attachment
    for event in events:
        source = {
            EventKind.USER: "user",
            EventKind.PEER: "message from an agent",
            EventKind.HOOK: "hook",
            EventKind.RESULT: "result",
            EventKind.FAILED: "result",
            EventKind.PROGRAM: "program",
        }.get(event.kind)
        if source is None:
            continue
        if source == "result":
            source = _name_result(session.calls.get(event.call_id))
        elif event.speaker == "named_agent_start":
            source = "launch text"
        if record.get("isMeta") and event.text.startswith("Base directory for this skill"):
            source = f"skill {_name_loaded_skill(record, event.text)}"
        elif starts_turn and event.kind in (EventKind.USER, EventKind.PEER, EventKind.PROGRAM):
            session.turn_started_by, session.named_by = source, {}
        text = event.text.replace("\\_", "_")  # Markdown writes tools\_\_AA
        for name in session.docs.titles.intersection(_WORD.findall(text) + _HYPHENATED.findall(text)):
            session.named_by[name] = source
        for name in session.skills:
            if name in text and re.search(rf"(?<![\w/-])/?{name} skill|(?<![\w/-])/{name}(?![\w/.-])|skill,? {name}\b", text):
                session.named_by[name] = source


def _name_result(call: tuple[str, dict[str, Any], Use, dict[str, str]] | None) -> str:
    """Which page or program a result came from."""
    _, given, _, led_by = call or ("", {}, None, {})
    pages = [page for page in led_by if page != UNNAMED_DOC]
    if pages:
        return f"page {pages[0]}" if len(pages) == 1 else "several pages"
    command = str(given.get("command") or "")
    if program := _PROGRAM.search(command):
        return f"output of {program[1]}"
    return "output of nn-gdocs" if "nn-gdocs" in command else "output of another call"


def _price_text(use: Use, before: int, compactions: int, characters: int, session: _Session) -> Use:
    """Add what the text costs: once written to the cache, then read from it in each later request until a compaction."""
    end = session.compactions[compactions] if compactions < len(session.compactions) else len(session.requests)
    model = use.model or next((request.model for request in session.requests.values()), "")
    use.tokens = characters // CHARACTERS_PER_TOKEN
    use.price = price_turn(model, {"cache_creation_input_tokens": use.tokens})
    use.later_price = price_turn(model, {"cache_read_input_tokens": use.tokens}) * max(0, end - before - 1)
    return use


def _find_subagent(path: Path, session: _Session) -> Use:
    try:
        kind = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8")).get("agentType")
    except (OSError, ValueError):  # the Mac's copies don't have this file
        kind = None
    return Use(kind="subagent", name=str(kind or "unknown type"), id=path.stem, at="", agent=session.agent, session=session.session, in_subagent=True)


def add_subagent_figures(subagent: Use, requests: list[ModelRequest]) -> Use:
    """The subagent with the time, tokens and price of its own requests, of which there is at least one. The time begins with the prompt of the first."""
    first, last = min(requests, key=lambda request: request.at), max(requests, key=lambda request: request.at)
    models = [request.model for request in requests]
    subagent.at, subagent.model = first.at, max(models, key=models.count)
    subagent.tokens, subagent.price = sum(request.tokens for request in requests), sum(request.price for request in requests)
    if first.asked_at:
        subagent.seconds = (datetime.fromisoformat(last.at) - datetime.fromisoformat(first.asked_at)).total_seconds()
    return subagent


if __name__ == "__main__":
    sys.stderr.write("transcript_uses: Run the package instead: uv run python -m nn.operations.efficiency.skill_mini_agent_doc_use_summary\n")
    sys.exit(2)
