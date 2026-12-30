"""Find what the user decided in an agent's chat and no doc says yet, and send the agent a list.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.agent_memory.user_decision_check [--dry-run]

The timer nn-user-decision-check runs it once a day on ned-box. For each named agent, it takes what the user typed since
the agent's last check, each time with the agent's message just before it. A read-only mini-agent lists the lasting
decisions and looks for each in a copy of NN's Google Docs. The agent then gets a message with those that it didn't find;
nn-leader's go to pinfo_manager, because a program can't message nn-leader. See named_agent_lifecycle__HLD, section 7.

~/.local/state/user_decision_check holds the copy of the docs, state.json (up to where each agent's chat is
checked) and checks.jsonl (what each check found and cost). The docs and the chats are private: nothing there may go into the repo.

Every run brings the copy of the docs up to date, also when there is nothing to check, because the copy, docs/, is also the
backup of the docs that exist only in Drive. Don't remove or move it, or turn this job off, without putting another backup in its place.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from nn.agent_systems.agent_memory.user_decision_check.user_decision_messages import UserMessage, find_new_user_messages
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import MINI_AGENT_START_MODULE, NN_GDOCS_DEFAULT_BIN, read_mini_agent_setup
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.agent_systems.named_agents.named_agent_session_record import find_claude_project_folder
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.external_tool_wrapper__common import read_external_tool_input
from nn.common.json_file__common import append_json_line
from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs
from nn.common.prompt_file__common import read_prompt_file
from nn.pinfo.docs_system.citation_check.quote_match import find_quote
from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep import parse_doc_header
from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import hold_lock
from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers

TOOL_NAME = "user_decision_check"
EXIT_CODES = {"checked": 0, "nothing_to_check": 0, "busy": 1}
REPO = Path(__file__).resolve().parents[5]
SETUP_FILE = Path(__file__).with_name("user_decision_check__mini_agent_setup.json")
INSTRUCTIONS_PROMPT_FILE = Path(__file__).with_name("user_decision_check__prompt.md")
MESSAGE_PROMPT_FILE = Path(__file__).with_name("user_decision_check_message__prompt.md")
LEADER = "nn-leader"  # its session runs on the Mac, and a program can't message it
LEADER_RECIPIENT = "pinfo_manager"
# The user may still change their mind, or the agent may still write the decision down.
MIN_MESSAGE_AGE = timedelta(hours=4)
MAX_BRIEF_CHARACTERS = 120_000
MAX_CHECKS_AT_ONCE = 4
MAX_FAILED_TRIES = 3
THROWAWAY_DOC_PREFIXES = ("NN Test", "trial_", "[EXP COPY]")
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
WHAT_DOCS_SAY = {"partly": "a doc says only a part", "contradicted": "a doc says the opposite", "missing": "no doc says it"}

Runner = Callable[..., subprocess.CompletedProcess]
State = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class UserDecisionCheckPaths:
    config: Path = field(default_factory=nn_agents_config_path)
    claude_projects_folder: Path = Path.home() / ".claude" / "projects"
    mac_transcripts_folder: Path = Path.home() / ".local" / "state" / "nn-agents" / "mac-transcripts"
    worktrees_folder: Path = Path.home() / "NN-worktrees"
    state_folder: Path = Path.home() / ".local" / "state" / TOOL_NAME

    @property
    def state_file(self) -> Path:
        return self.state_folder / "state.json"

    @property
    def docs_folder(self) -> Path:
        return self.state_folder / "docs"


@dataclass(frozen=True)
class AgentTry:
    """What one run takes of one agent's chat."""

    agent: str
    messages: list[UserMessage]
    problem: str | None  # why it can't be checked


@dataclass(frozen=True)
class DecisionItem:
    """One decision in the mini-agent's answer."""

    decision: str
    user_quote: str
    status: Literal["on_a_page", "partly", "contradicted", "missing"]
    private: bool
    message: object = None  # its number in the brief; only a hint, because the quote decides
    file: str | None = None
    doc_quote: str | None = None
    gap: str | None = None
    harm: str | None = None
    belongs_in: str | None = None


@dataclass(frozen=True)
class DocsCopy:
    """The local copy of NN's Google Docs, after its update."""

    folder: Path
    drive_owners: dict[str, str]  # each file's owner as Drive holds it; a doc without one isn't here
    warnings: list[str]


@dataclass(frozen=True)
class CheckAnswer:
    items: list[dict[str, Any]] = field(default_factory=list)
    cost_usd: float = 0.0
    seconds: float | None = None
    problem: str | None = None


def format_timestamp(moment: datetime) -> str:
    """The moment as Claude Code writes it in a transcript."""
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def find_transcripts(paths: UserDecisionCheckPaths, agent: str) -> list[Path]:
    if agent == LEADER:
        folders = [folder for folder in paths.mac_transcripts_folder.glob("*") if folder.name.endswith(f"-NN-worktrees-{LEADER}")]
    else:
        folders = [find_claude_project_folder(paths.claude_projects_folder, paths.worktrees_folder / agent)]
    return sorted(transcript for folder in folders for transcript in folder.glob("*.jsonl"))


def plan_agent_try(paths: UserDecisionCheckPaths, agent: str, checked_until: str, now: datetime) -> AgentTry:
    """The agent's oldest new messages, as many as fit in one brief."""
    messages, problems = find_new_user_messages(find_transcripts(paths, agent), datetime.fromisoformat(checked_until), now - MIN_MESSAGE_AGE)
    taken: list[UserMessage] = []
    characters = 0
    for message in messages:
        characters += message.characters
        if taken and characters > MAX_BRIEF_CHARACTERS:
            break
        taken.append(message)
    return AgentTry(agent, taken, "; ".join(problems) or None)


def is_left_out(title: str, folder: str) -> bool:
    """Whether a decision that stands only in this doc isn't written down for good. folder is the doc's path in NN's folder."""
    return (
        folder.split("/")[0] in ("archived", "temp")
        or title.startswith(THROWAWAY_DOC_PREFIXES)
        or title.endswith("__handoff")
        or any(word in title.lower() for word in ("scratchpad", "archive"))
    )


def update_docs_folder(paths: UserDecisionCheckPaths, folder_id: str, run: Runner) -> DocsCopy:
    """Bring the copy of NN's Google Docs up to date, reading only those that changed, with a warning for each that can't be read.

    Raise NnGdocsError if the folder can't be listed."""

    def nn_gdocs(*arguments: str) -> dict[str, Any]:
        return run_nn_gdocs(arguments, account="claude", nn_gdocs=NN_GDOCS_DEFAULT_BIN, run=run)

    files = nn_gdocs("list-folder", folder_id, "--drive_values")["files"]
    paths.docs_folder.mkdir(mode=0o700, exist_ok=True)
    index_file = paths.state_folder / "docs_index.json"  # beside the docs folder, so that the mini-agent doesn't search it
    old_index = json.loads(index_file.read_text(encoding="utf-8")) if index_file.exists() else {}
    index, drive_owners, warnings = {}, {}, []
    for file in files:
        title, doc_id = file["name"], file["id"]
        if file["mimeType"] != GOOGLE_DOC_MIME_TYPE or is_left_out(title, file.get("folder") or ""):
            continue
        entry = {"file": f"{title.replace('/', '_')}.md", "modified_time": file["modifiedTime"]}
        if old_index.get(doc_id) != entry:
            try:
                write_file_atomically(paths.docs_folder / entry["file"], nn_gdocs("read", doc_id, "--pending_suggestions", "mark")["text"], 0o600)
            except NnGdocsError as error:
                warnings.append(f"{title} can't be read, so its old copy, if there is one, was used: {error}")
                entry = old_index.get(doc_id)
        if entry:
            index[doc_id] = entry
            if owner := (file.get("drive_values") or {}).get("owner"):
                drive_owners[entry["file"]] = owner
    current = {entry["file"] for entry in index.values()}
    for doc in paths.docs_folder.iterdir():
        if doc.name not in current:
            doc.unlink()
    write_file_atomically(index_file, json.dumps(index, indent=1) + "\n", 0o600)
    return DocsCopy(paths.docs_folder, drive_owners, warnings)


def build_brief(instructions: str, tried: AgentTry) -> str:
    """The instructions and the chat. The agent's name shows whose __instructions page counts."""
    chat = [
        f"=== {number}. AGENT, just before ===\n{'\n\n'.join(message.agent_texts) or '(nothing)'}\n\n=== {number}. USER ===\n{message.text}\n"
        for number, message in enumerate(tried.messages, 1)
    ]
    return f"{instructions}\n\n## The Chat\n\nThe agent in this chat is {tried.agent}.\n\n" + "\n".join(chat)


def ask_mini_agent(paths: UserDecisionCheckPaths, brief: str, timeout_s: float, run: Runner) -> CheckAnswer:
    """Run one mini-agent in the folder of docs. A failure is in the answer's problem; it isn't raised."""
    with tempfile.TemporaryDirectory(dir=paths.state_folder, prefix="check_") as folder:
        brief_file, answer_file = Path(folder) / "brief.md", Path(folder) / "answer.json"
        brief_file.write_text(brief, encoding="utf-8")
        options = [f"--brief-file={brief_file}", f"--answer-file={answer_file}", f"--cwd={paths.docs_folder}", f"--base-dir={REPO}"]
        try:
            done = run(
                [sys.executable, "-m", MINI_AGENT_START_MODULE, str(SETUP_FILE), *options], capture_output=True, text=True, timeout=timeout_s, check=False
            )
            record = json.loads(answer_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            return CheckAnswer(problem=f"the mini-agent gave no answer: {type(error).__name__}: {error}")
    cost_usd, seconds = record.get("cost_usd") or 0.0, record.get("wall_s")
    if done.returncode != 0 or record.get("output_state") != "answered":
        reasons = "; ".join(record.get("reasons") or []) or f"exit {done.returncode}"
        return CheckAnswer([], cost_usd, seconds, f"the mini-agent failed ({record.get('output_state')}): {reasons}")
    answer = record.get("answer")
    if isinstance(answer, dict) and answer.get("output_state") == "error":
        return CheckAnswer([], cost_usd, seconds, f"the mini-agent couldn't check: {answer.get('problem')}")
    try:
        if not isinstance(answer, dict) or answer.get("output_state") != "checked" or not isinstance(answer.get("items"), list):
            raise ValueError("it isn't {'output_state': 'checked', 'items': [...]}")
        for item in answer["items"]:
            read_decision_item(item)
    except ValueError as error:
        return CheckAnswer([], cost_usd, seconds, f"the mini-agent's answer has the wrong form: {error}")
    return CheckAnswer(answer["items"], cost_usd, seconds)


def read_decision_item(item: object) -> DecisionItem:
    """Raise ExternalToolTypeError, a ValueError, if a field is missing or has the wrong type; other fields are passed over."""
    known = {each.name for each in fields(DecisionItem)}
    return read_external_tool_input(DecisionItem, {name: value for name, value in item.items() if name in known} if isinstance(item, dict) else item)


def find_quoted_message(item: DecisionItem, messages: list[UserMessage]) -> UserMessage | None:
    """The message that holds the item's quote: the one that the item names, or else the first."""
    quote = item.user_quote.strip(" \n.…")  # dots may stand for words that the mini-agent left out at either end
    named = [messages[item.message - 1]] if isinstance(item.message, int) and 1 <= item.message <= len(messages) else []
    return next((message for message in [*named, *messages] if find_quote(quote, message.text, is_prose=True)), None)


def find_doc_owner(docs: DocsCopy, belongs_in: str) -> str:
    """The owner of the first doc named in belongs_in: Drive's, or else its header's, or "". A section's name may follow, with another doc in it."""
    named = [doc for doc in docs.folder.glob("*.md") if doc.stem in belongs_in]
    if not named:
        return ""
    first = min(named, key=lambda doc: (belongs_in.index(doc.stem), -len(doc.stem)))  # meta_tools__AA, not the tools__AA in it
    return docs.drive_owners.get(first.name) or parse_doc_header(remove_suggestion_markers(first.read_text(encoding="utf-8"))).owner


def format_decision(number: int, item: DecisionItem, message: UserMessage, docs: DocsCopy) -> str:
    sent = message.sent.astimezone(PACIFIC).strftime("%Y-%m-%d %H:%M %Z")
    lines = [f"{number}. {item.decision}", f'The user, {sent}, session {message.session_id}: "{item.user_quote}"']
    lines.append(f"What the docs lack: {WHAT_DOCS_SAY[item.status]}" + (f". {item.gap}" if item.gap else ""))
    if item.file and item.doc_quote:
        lines.append(f'{item.file} says: "{item.doc_quote}"')
    if item.belongs_in:
        owner = find_doc_owner(docs, item.belongs_in)
        lines.append(f"It belongs in: {item.belongs_in}" + (f" (owner: {owner})" if owner else ""))
    if item.private:
        lines.append("Private: it must stay out of the public repo, so write it only where no export to Git takes it.")
    return "\n   - ".join(lines)


def build_message(agent: str, found: list[tuple[DecisionItem, UserMessage]], docs: DocsCopy) -> str:
    chat = f"{LEADER}'s chat" if agent == LEADER else "your chat"
    decisions = [format_decision(number, item, message, docs) for number, (item, message) in enumerate(found, 1)]
    return "\n\n".join([read_prompt_file(MESSAGE_PROMPT_FILE, chat=chat), *decisions])


@dataclass
class DailyCheck:
    """One run: it changes the state and the output agent by agent, so that a run that stops partway sends no list twice."""

    paths: UserDecisionCheckPaths
    now: datetime
    run: Runner
    state: State
    output: dict[str, Any]

    def save_state(self) -> None:
        write_file_atomically(self.paths.state_file, json.dumps(self.state, indent=1) + "\n", 0o600)
        self.output["changed"] = True

    def record_success(self, tried: AgentTry) -> None:
        self.state[tried.agent] = {"checked_until": tried.messages[-1].timestamp, "failed_tries": 0}
        self.save_state()
        self.output["checked"].append({"agent": tried.agent, "messages": len(tried.messages)})

    def record_failure(self, tried: AgentTry, problem: str) -> None:
        self.output["reasons"].append(f"{tried.agent}: {problem}")
        entry = self.state[tried.agent]
        entry["failed_tries"] += 1
        if entry["failed_tries"] >= MAX_FAILED_TRIES:
            entry["failed_tries"] = 0
            if tried.messages:
                entry["checked_until"] = tried.messages[-1].timestamp
                self.output["skipped"].append({"agent": tried.agent, "messages": len(tried.messages)})
        self.save_state()

    def update_docs_and_check_agents(self, tries: list[AgentTry], folder_id: str) -> None:
        """Bring the copy of the docs up to date, also without tries, because it is a backup too. Then check the agents."""
        try:
            docs = update_docs_folder(self.paths, folder_id, self.run)
        except NnGdocsError as error:
            self.output["reasons"].append(f"NN's folder can't be listed, so the copy of the docs wasn't updated and no agent was checked: {error}")
            return
        self.output["warnings"] += docs.warnings
        to_check = [tried for tried in tries if not tried.problem]
        for tried in tries:
            if tried.problem:
                self.record_failure(tried, tried.problem)
        instructions = read_prompt_file(INSTRUCTIONS_PROMPT_FILE)
        timeout_s = read_mini_agent_setup(SETUP_FILE).timeout_s + 60  # mini_agent_start stops claude itself, and then says so
        with ThreadPoolExecutor(MAX_CHECKS_AT_ONCE) as pool:
            answers = {pool.submit(ask_mini_agent, self.paths, build_brief(instructions, tried), timeout_s, self.run): tried for tried in to_check}
            for answer in as_completed(answers):
                self.finish_check(answers[answer], answer.result(), docs)

    def finish_check(self, tried: AgentTry, answer: CheckAnswer, docs: DocsCopy) -> None:
        """Send the agent its list, and record the check."""
        self.output["cost_usd"] = round(self.output["cost_usd"] + answer.cost_usd, 4)
        quoted = [(item, find_quoted_message(item, tried.messages)) for item in map(read_decision_item, answer.items)]
        found = [(item, message) for item, message in quoted if message and item.status != "on_a_page"]
        problem = answer.problem
        if found and not problem:
            recipient = LEADER_RECIPIENT if tried.agent == LEADER else tried.agent
            problem = run_send_named_agent_message(TOOL_NAME, recipient, build_message(tried.agent, found, docs), self.run).problem
            if not problem:
                self.output["sent"].append({"agent": tried.agent, "to": recipient, "items": len(found)})
        if problem:
            self.record_failure(tried, problem)
        else:
            self.record_success(tried)
        record = {
            "time": format_timestamp(self.now),
            "agent": tried.agent,
            "messages": len(tried.messages),
            "items": answer.items,
            "dropped_items": sum(message is None for _, message in quoted),  # their quote isn't in the chat
            "cost_usd": answer.cost_usd,
            "seconds": answer.seconds,
            "problem": problem,
        }
        append_json_line(self.paths.state_folder / "checks.jsonl", record)


def check_user_decisions(paths: UserDecisionCheckPaths, now: datetime, dry_run: bool, run: Runner, output: dict[str, Any]) -> None:
    """Do the run, or plan it, and fill in output."""
    config = read_nn_agents_config(paths.config)
    state: State = json.loads(paths.state_file.read_text(encoding="utf-8")) if paths.state_file.exists() else {}
    agents = sorted({*config["agents"], LEADER})
    new_agents = {agent: {"checked_until": format_timestamp(now), "failed_tries": 0} for agent in agents if agent not in state}
    tries = [plan_agent_try(paths, agent, state[agent]["checked_until"], now) for agent in agents if agent in state]
    tries = [tried for tried in tries if tried.messages or tried.problem]
    if dry_run:
        output["would_check"] = [{"agent": tried.agent, "messages": len(tried.messages)} for tried in tries if not tried.problem]
        output["reasons"] = [f"{tried.agent}: {tried.problem}" for tried in tries if tried.problem]
        output["changed"] = bool(new_agents or tries)
    else:
        daily_check = DailyCheck(paths, now, run, deepcopy(state) | new_agents, output)
        if new_agents:
            daily_check.save_state()
        daily_check.update_docs_and_check_agents(tries, config["folder_id"])
    output["output_state"] = "error" if output["reasons"] else "checked" if tries else "nothing_to_check"


def run_user_decision_check(paths: UserDecisionCheckPaths, now: datetime, dry_run: bool = False, run: Runner = subprocess.run) -> dict[str, Any]:
    """Check every agent that has something new, or with dry_run only name them. Return the output, with the exit code."""
    output: dict[str, Any] = {"output_state": "error"}
    output |= {"dry_run": True, "would_check": []} if dry_run else {"checked": [], "sent": [], "skipped": []}
    output |= {"warnings": [], "reasons": [], "cost_usd": 0.0, "changed": False}
    try:
        if dry_run:
            check_user_decisions(paths, now, dry_run, run, output)
        else:
            paths.state_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with hold_lock(paths.state_folder / "lock") as is_held:
                if is_held:
                    check_user_decisions(paths, now, dry_run, run, output)
                else:
                    output["output_state"] = "busy"
                    output["reasons"].append("another run is at work, so this one did nothing")
    except Exception as error:  # noqa: BLE001
        output["output_state"] = "error"
        output["reasons"].append(f"the run stopped partway: {type(error).__name__}: {error}")
    return output | {"exit_code": EXIT_CODES.get(output["output_state"], COULD_NOT_ANSWER_EXIT_CODE)}


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=TOOL_NAME,
        description="Bring the local copy of NN's Google Docs up to date, which is also their backup. Then find what the user decided in "
        "each named agent's chat and no NN doc says yet, and send the agent a list. "
        "Exit 0 if every agent with something new was checked, or there was none; 1 if another run is at work; 2 if something failed: see reasons.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="name the agents that would be checked and the number of new messages; read no doc, start no model, send and write nothing",
    )
    return parser


def main(arguments: Sequence[str] | None = None, paths: UserDecisionCheckPaths | None = None, run: Runner = subprocess.run) -> int:
    options = build_parser().parse_args(arguments)
    output = run_user_decision_check(paths or UserDecisionCheckPaths(), datetime.now(UTC), dry_run=options.dry_run, run=run)
    del output["exit_code"]  # print_tool_output takes it from the same table
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run --project ~/NN python -m nn.agent_systems.agent_memory.user_decision_check", file=sys.stderr)
    sys.exit(2)
