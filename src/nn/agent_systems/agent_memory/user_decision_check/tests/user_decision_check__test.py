"""The promises in section 14 of agent_systems__contract, with a fake for nn-gdocs, mini_agent_start and send_named_agent_message."""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nn.agent_systems.agent_memory.user_decision_check.user_decision_check import UserDecisionCheckPaths, main, run_user_decision_check
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import run_mini_agent_start_cli
from nn.agent_systems.tests.claude_terminals__common import RECONNECT_RECORD, type_line_to_go_on
from nn.agent_systems.tests.nn_gdocs_read__common import without_mark_option
from nn.common.tests.claude_output__common import claude_output

NOW = datetime(2026, 12, 26, 20, tzinfo=UTC)
LONG_AGO = NOW - timedelta(days=30)
TRIAL, OTHER, LEADER = "trial_manager", "other_manager", "nn-leader"
FOLDER_ID = "FOLDER"
MINI_AGENT_START = "nn.agent_systems.mini_agents.mini_agent_start"
SEND = "nn.agent_systems.named_agents.send_named_agent_message"
DOC_TYPE = "application/vnd.google-apps.document"
EXIT_CODES = {"checked": 0, "nothing_to_check": 0, "busy": 1, "error": 2}


def hours(number):
    return timedelta(hours=number)


def stamp(moment):
    return f"{moment:%Y-%m-%dT%H:%M:%S}.000Z"


def session(number):
    return f"{number:08}-2222-4333-8444-555555555555"


def types(text, at, **fields):
    record = {"type": "user", "entrypoint": "cli", "origin": {"kind": "human"}, "timestamp": stamp(at), "message": {"role": "user", "content": text}}
    return {**record, **fields}


def desktop_app_puts_in(text, at, **marks):
    """A text that the desktop app put into the session. Only the marks tell it from what a user typed."""
    record = {**types(text, at), "promptSource": "sdk", **marks}
    del record["origin"]
    return record


def queues(text, at):
    """What the user typed and the session never read."""
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": stamp(at), "content": text}


def writes(text, at):
    message = {"role": "assistant", "content": [{"type": "text", "text": text}]}
    return {"type": "assistant", "entrypoint": "cli", "timestamp": stamp(at), "message": message}


def item(quote, status="missing", **fields):
    """An item as the mini-agent gives it. The fake fills in message, its number in the brief."""
    return {
        "decision": f"DECIDED: {quote}", "user_quote": quote, "status": status, "file": None, "doc_quote": None, "gap": f"LACKS: {quote}",
        "harm": None, "belongs_in": None, "private": False, **fields,
    }  # fmt: skip


class World:
    """Temporary folders with made-up chats, and the programs that the tool calls. Up to four checks may call run at once."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.paths = UserDecisionCheckPaths(
            config=folder / "nn-agents.json",
            claude_projects_folder=folder / "projects",
            mac_transcripts_folder=folder / "mac-transcripts",
            worktrees_folder=folder / "NN-worktrees",
            state_folder=folder / "state",
        )
        for path in (self.paths.claude_projects_folder, self.paths.mac_transcripts_folder, self.paths.worktrees_folder, self.paths.state_folder):
            path.mkdir(parents=True)
        self.state_file = self.paths.state_folder / "state.json"
        self.lock = threading.Lock()
        self.files: list[dict] = []  # what the NN folder lists
        self.texts: dict[str, str] = {}  # each doc's text
        self.typed: list[str] = []
        self.items: list[dict] = []  # the mini-agent finds those whose message is in its brief
        self.breaking = lambda program, about: None  # may answer a command, or raise, before the fake does
        self.commands: list[list[str]] = []
        self.unlisted: list[list[str]] = []
        self.read: list[str] = []
        self.briefs: list[str] = []
        self.setups: list[dict] = []
        self.docs_seen: list[dict[str, str]] = []  # for each mini-agent, the files in its folder of docs
        self.sent: list[tuple[str, str]] = []
        self.running = self.most_running = 0
        self.set_agents(TRIAL)
        self.add_doc("STYLE", "style__AA", "tools_manager")

    # --- setting things up

    def set_agents(self, *names) -> None:
        """These agents are in the config, and an earlier run has seen them and nn-leader."""
        self.paths.config.write_text(json.dumps({"folder_id": FOLDER_ID, "agents": {name: {"github_account": "nn-claude"} for name in names}}))
        self.set_state(**dict.fromkeys((*names, LEADER), LONG_AGO))

    def set_state(self, **checked_until) -> None:
        self.state_file.write_text(json.dumps({name: {"checked_until": stamp(at), "failed_tries": 0} for name, at in checked_until.items()}))

    def state(self, agent=TRIAL) -> tuple[datetime, int]:
        state = json.loads(self.state_file.read_text())[agent]
        return datetime.fromisoformat(state["checked_until"]), state["failed_tries"]

    def folder_of(self, agent) -> Path:
        if agent == LEADER:
            return self.paths.mac_transcripts_folder / "-Users-someone-NN-worktrees-nn-leader"
        return self.paths.claude_projects_folder / re.sub(r"[^A-Za-z0-9]", "-", str(self.paths.worktrees_folder / agent))

    def chat(self, *records, agent=TRIAL, number=1, folder=None) -> Path:
        """Adds these records to one session's transcript."""
        transcript = (folder or self.folder_of(agent)) / f"{session(number)}.jsonl"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        with transcript.open("a") as file:
            file.writelines(json.dumps(record) + "\n" for record in records)
        self.typed += [record["message"]["content"] for record in records if record["type"] == "user" and isinstance(record["message"]["content"], str)]
        return transcript

    def add_doc(self, doc_id, name, owner="tools_manager", text="", **fields) -> None:
        self.files.append({"id": doc_id, "name": name, "mimeType": DOC_TYPE, "modifiedTime": "2026-12-01T10:00:00.000Z", **fields})
        self.texts[doc_id] = f"Parent: agent_systems__AA · Owner: {owner} · Status: #not_user_approved · #edit\n\n---\n\nTHE TEXT OF {doc_id}. {text}\n"

    def edit_doc(self, doc_id, text) -> None:
        [file] = [file for file in self.files if file["id"] == doc_id]
        file["modifiedTime"], self.texts[doc_id] = "2026-12-20T10:00:00.000Z", text

    def remove_doc(self, doc_id) -> None:
        """The doc leaves the NN folder."""
        self.files = [file for file in self.files if file["id"] != doc_id]

    def docs_copy(self) -> dict[str, str]:
        return {path.name: path.read_text() for path in (self.paths.state_folder / "docs").iterdir()}

    def lines(self) -> list[dict]:
        """What checks.jsonl says about each check."""
        file = self.paths.state_folder / "checks.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def everything(self):
        """Every folder, and every file with its content."""
        return {str(path): path.read_bytes() if path.is_file() else None for path in self.folder.rglob("*")}

    # --- running it

    def check(self, now=NOW, *, dry_run=False) -> dict:
        result = run_user_decision_check(self.paths, now, dry_run=dry_run, run=self.run)
        assert self.unlisted == []
        assert result["exit_code"] == EXIT_CODES[result["output_state"]]
        if result["output_state"] != "busy":
            assert bool(result["reasons"]) is (result["output_state"] == "error")
        return result

    def run(self, command, **options):
        command = [str(part) for part in command]
        with self.lock:
            self.commands.append(command)
        if Path(command[0]).name == "nn-gdocs" and command[1:3] == ["--account", "claude"] and len(command) > 4:
            verb, target, *more = command[3:]
            if verb == "list-folder" and target == FOLDER_ID and more == ["--drive_values"]:
                return self.breaking("list-folder", target) or done(command, json.dumps({"files": self.files}))
            if target in self.texts and without_mark_option(command[3:]) == ["read", target]:
                with self.lock:
                    self.read.append(target)
                return self.breaking("read", target) or done(command, json.dumps({"text": self.texts[target]}))
        if command[1:3] == ["-m", MINI_AGENT_START]:
            return self.run_mini_agent(command)
        if command[1:6] == ["-m", SEND, "--from", "user_decision_check", "--to"] and len(command) == 7:
            broken = self.breaking("send", options["input"])
            if not broken:
                with self.lock:
                    self.sent.append((command[6], options["input"]))
            return broken or done(command)
        with self.lock:
            self.unlisted.append(command)
        raise AssertionError(f"the contract lists no such command: {command}")

    def run_mini_agent(self, command):
        options = dict(part[2:].split("=", 1) for part in command[4:] if part.startswith("--") and "=" in part)
        brief = Path(options["brief-file"]).read_text()
        docs = {str(path.relative_to(options["cwd"])): path.read_text() for path in Path(options["cwd"]).rglob("*") if path.is_file()}
        with self.lock:
            self.briefs.append(brief)
            self.setups.append(json.loads(Path(command[3]).read_text()))
            self.docs_seen.append(docs)
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        try:
            numbers = {text: number for number, text in enumerate(sorted((text for text in set(self.typed) if text in brief), key=brief.index), 1)}
            items = []
            for found in self.items:
                holding = [number for text, number in numbers.items() if found.get("in", found["user_quote"]) in text]
                if holding:
                    items.append({**{key: value for key, value in found.items() if key != "in"}, "message": holding[0]})
            answer = {"output_state": "answered", "cost_usd": 0.5, "wall_s": 20, "answer": {"output_state": "checked", "items": items}}
            Path(options["answer-file"]).write_text(json.dumps(answer))
            return self.breaking("mini-agent", (brief, Path(options["answer-file"]))) or done(command)
        finally:
            with self.lock:
                self.running -= 1


def done(command, stdout="", returncode=0):
    return subprocess.CompletedProcess(command, returncode, stdout, "" if returncode == 0 else "it failed")


def fails(program, about=""):
    """The program fails when this text is in what it gets."""

    def breaking(called, given):
        if called == program and about in (given[0] if program == "mini-agent" else given):
            return done([program], returncode=2)
        return None

    return breaking


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


OLD = NOW - hours(10)


# --- a whole run


SENT = {  # for each status: the user's words, the decision, what the docs lack, the doc where it belongs, its owner, and a doc found with its words
    "partly": (
        "Never merge on a Friday.", "No merges before a weekend", "Only one day is named", "merge__AA", "merge_manager",
        "calendar__AA.md", "Sundays are for rest",
    ),
    "contradicted": (
        "Use tabs in every file.", "Indent without spaces", "Four blanks are wanted", "style__AA", "tools_manager",
        "editor__AA.md", "Press the long key",
    ),
    "missing": (
        "Reports go to the wiki.", "Findings have one home", "Nothing names a place", "wiki__AA", "wiki_manager",
        "report__AA.md", "Write it up at once",
    ),
}  # fmt: skip
ON_A_PAGE = ("Blue is our color.", "The brand has one shade")


def run_whole(folder, *, private=None):
    """Two sessions, and one item of each status. The one whose status is private has to stay out of the public repo."""
    world = World(folder)
    world.add_doc("MERGE", "merge__AA", owner="merge_manager")
    world.add_doc("WIKI", "wiki__AA", owner="wiki_manager")
    world.chat(types(f"Listen. {SENT['partly'][0]} {ON_A_PAGE[0]}", OLD), number=1)
    world.chat(types(f"{SENT['contradicted'][0]} {SENT['missing'][0]}", OLD + hours(1)), number=2)
    world.items = [
        item(quote, status, decision=decision, gap=gap, belongs_in=doc, private=status == private, file=file, doc_quote=doc_quote)
        for status, (quote, decision, gap, doc, _, file, doc_quote) in SENT.items()
    ]
    world.items.append(item(ON_A_PAGE[0], "on_a_page", decision=ON_A_PAGE[1], gap=None, file="style__AA.md", doc_quote="Blue."))
    return world, world.check()


def test_a_whole_run_sends_the_agent_what_no_doc_says_yet(tmp_path):
    world, result = run_whole(tmp_path, private="contradicted")
    assert result["output_state"] == "checked" and result["cost_usd"] == 0.5 and result["skipped"] == [] and result["warnings"] == []
    assert result["changed"] is True
    assert result["checked"] == [{"agent": TRIAL, "messages": 2}] and result["sent"] == [{"agent": TRIAL, "to": TRIAL, "items": 3}]
    [(recipient, text)] = world.sent
    assert recipient == TRIAL and not any(said in text for said in ON_A_PAGE)
    typed = {"partly": (OLD, session(1)), "contradicted": (OLD + hours(1), session(2)), "missing": (OLD + hours(1), session(2))}
    for status, (at, session_id) in typed.items():
        start, end = part_about(text, status)
        when = f"{at.astimezone(ZoneInfo('America/Los_Angeles')):%Y-%m-%d %H:%M} PST"
        assert all(said in text[start:end] for said in (*SENT[status], when, session_id)), (status, text[start:end])
    assert world.state() == (OLD + hours(1), 0)
    [line] = world.lines()
    expected = {"agent": TRIAL, "messages": 2, "dropped_items": 0, "cost_usd": 0.5, "seconds": 20, "problem": None}
    assert {field: line[field] for field in expected} == expected and line["time"]
    assert all(decision in json.dumps(line["items"]) for _, decision, *_ in (*SENT.values(), ON_A_PAGE))

    again = world.check()
    assert (again["output_state"], again["changed"], len(world.briefs), len(world.sent)) == ("nothing_to_check", False, 1, 1)


def part_about(text, status):
    """Where the part about this item starts and ends: after all that the item before it says, and before all that the next one says."""
    spans = {name: (min(map(text.index, said)), max(text.rindex(words) + len(words) for words in said)) for name, said in SENT.items()}
    first, last = spans.pop(status)
    assert all(end <= first or start >= last for start, end in spans.values()), "the items are mixed up"
    return max((end for _, end in spans.values() if end <= first), default=0), min((start for start, _ in spans.values() if start >= last), default=len(text))


def test_only_a_private_item_has_the_mark(tmp_path):
    """The mark's words and its place in the item aren't promised. It is what the message has more when one item is private."""
    plain = run_whole(tmp_path / "none")[0].sent[0][1]
    for status in SENT:
        text = run_whole(tmp_path / status, private=status)[0].sent[0][1]
        place = len(os.path.commonprefix([plain, text]))
        start, end = part_about(plain, status)
        assert len(text) > len(plain) and text.endswith(plain[place:]) and start <= place <= end, (status, text)


def says_to_correct_on_a_condition(text):
    """One sentence holds both, in either order. "Even if" is no condition."""
    sentences = re.split(r"(?<=[.!?])\s+|\n", text.lower())
    return any(re.search(r"\b(correct|fix|change)\b", each) and re.search(r"(?<!\beven )\b(if|when|unless)\b", each) for each in sentences)


def test_the_same_item_reads_differently_when_the_docs_say_a_part_the_opposite_or_nothing(tmp_path):
    texts = set()
    for status in SENT:
        world = World(tmp_path / status)
        world.chat(types("Always use tabs.", OLD))
        world.items = [item("Always use tabs.", status, file="style__AA.md", doc_quote="Use spaces.")]
        world.check()
        texts.add(world.sent[0][1])
        if status == "contradicted":  # the doc may be right, and the user's words out of date
            assert says_to_correct_on_a_condition(world.sent[0][1]), world.sent[0][1]
            # the agent may find the decision on one page, and must still correct the other
            assert re.search(r"\b(correct|fix|change)(s|ed)?\b[^.]*\beven (if|when|though)\b[^.]*\b(another|other)\b", world.sent[0][1])
    assert len(texts) == 3


@pytest.mark.parametrize(
    ("belongs_in", "in_drive", "owner"),
    [
        ("meta_tools__AA.md, section 2", {}, "meta_owner"),
        ("tools__AA.md, table entry for meta_tools__AA", {}, "plain_owner"),
        ("meta_tools__AA", {"drive_values": {"owner": "drive_owner"}}, "drive_owner"),
        ("meta_tools__AA", {"drive_values": None}, "meta_owner"),
        ("meta_tools__AA", {"drive_values": {"owner": None}}, "meta_owner"),
    ],
)
def test_the_owner_is_that_of_the_doc_that_belongs_in_names_first(world, belongs_in, in_drive, owner):
    """One title stands inside the other. Drive's owner counts before the header's."""
    world.add_doc("PLAIN", "tools__AA", owner="plain_owner")
    world.add_doc("META", "meta_tools__AA", owner="meta_owner", **in_drive)
    world.chat(types("Always use tabs.", OLD))
    world.items = [item("Always use tabs.", belongs_in=belongs_in)]
    world.check()
    assert set(re.findall("meta_owner|plain_owner|drive_owner", world.sent[0][1])) == {owner}


def test_an_item_that_is_null_wherever_it_can_be_is_sent(world):
    world.chat(types("Always use tabs.", OLD))
    world.items = [item("Always use tabs.", gap=None)]
    assert world.check()["sent"] == [{"agent": TRIAL, "to": TRIAL, "items": 1}]
    assert "DECIDED: Always use tabs." in world.sent[0][1]


# --- which messages


def test_each_agent_gets_its_own_items_and_nn_leaders_go_to_pinfo_manager(world):
    world.set_agents(TRIAL, OTHER)
    world.chat(types("Trial decides.", OLD))
    world.chat(types("Other decides.", OLD), agent=OTHER)
    world.chat(types("Leader decides.", OLD), agent=LEADER)
    world.chat(types("Leader decides more.", OLD), folder=world.paths.mac_transcripts_folder / "-Volumes-x-NN-worktrees-nn-leader")
    world.items = [item(quote) for quote in ("Trial decides.", "Other decides.", "Leader decides.", "Leader decides more.")]
    result = world.check()
    sent = {recipient: set(re.findall(r"DECIDED: ([\w ]+\.)", text)) for recipient, text in world.sent}
    assert sent == {TRIAL: {"Trial decides."}, OTHER: {"Other decides."}, "pinfo_manager": {"Leader decides.", "Leader decides more."}}
    assert len(world.sent) == 3 and {"agent": LEADER, "to": "pinfo_manager", "items": 2} in result["sent"]
    assert {recipient for recipient, text in world.sent if LEADER in text} == {"pinfo_manager"}  # it is told whose chat the items come from
    named = {tuple(name for name in (TRIAL, OTHER) if name in brief) for brief in world.briefs if "Leader decides" not in brief}
    assert named == {(TRIAL,), (OTHER,)}
    assert all((TRIAL in brief) is ("Trial decides." in brief) for brief in world.briefs)


@pytest.mark.parametrize("case", ["not in the config", "a subagent's", "a program's session"])
def test_other_chats_are_not_read(world, case):
    if case == "not in the config":
        world.set_state(**{TRIAL: LONG_AGO, LEADER: LONG_AGO, "stranger": LONG_AGO})
        world.chat(types("Not this.", OLD), agent="stranger")
    if case == "a subagent's":
        world.chat(types("Not this.", OLD), folder=world.folder_of(TRIAL) / session(1) / "subagents")
    if case == "a program's session":
        world.chat({"type": "mode", "mode": "normal"}, types("Not this.", OLD, entrypoint="sdk-cli"))
    assert world.check()["output_state"] == "nothing_to_check" and world.briefs == []


def test_a_reminder_that_a_program_put_before_the_users_words_is_taken_out(world):
    reminder = {"type": "text", "text": "<system-reminder>\nNOT TYPED\n</system-reminder>\n\n"}
    world.chat(types([reminder, {"type": "text", "text": "Always use tabs."}], OLD))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert "Always use tabs." in world.briefs[0] and "NOT TYPED" not in world.briefs[0]


def peer_message(text):
    return f'Another Claude session sent a message:\n<cross-session-message from="uds:/tmp/1.sock" from-name="agy_manager">\n{text}\n</cross-session-message>'


REPORT = '<agent-message from="a23f83e57847a7d42">\nNOT TYPED\n</agent-message>'
SUBAGENT = {"kind": "peer", "from": "a23f83e57847a7d42", "senderTaskId": "a23f83e57847a7d42", "name": "Explore"}
NOT_TYPED_MARK, HOST_ORIGIN = {"hostSaysNotTyped": True}, {"turnOrigin": "host_synthetic"}
OF_DESKTOP_APP = {
    "a text of the desktop app": desktop_app_puts_in("NOT TYPED", OLD, **NOT_TYPED_MARK, **HOST_ORIGIN),
    "a text of the desktop app, with only hostSaysNotTyped": desktop_app_puts_in("NOT TYPED", OLD, **NOT_TYPED_MARK),
    "a text of the desktop app, with only its turnOrigin": desktop_app_puts_in("NOT TYPED", OLD, **HOST_ORIGIN),
}
NOT_TYPED = {
    **OF_DESKTOP_APP,
    "a subagent's report": types("<task-notification>\nNOT TYPED\n</task-notification>", OLD, origin={"kind": "task-notification"}),
    "a subagent's report as another agent's message": types(f"Another Claude session sent a message:\n{REPORT}", OLD, origin=SUBAGENT, isMeta=True),
    "an interruption": types([{"type": "text", "text": "[Request interrupted by user for tool use] NOT TYPED"}], OLD),
    "a program's text": types("Base directory for this skill: NOT TYPED", OLD, origin=None, isMeta=True),
    "another agent's message": types(peer_message("NOT TYPED"), OLD, origin={"kind": "peer", "from": "uds:/tmp/1.sock", "name": "agy_manager"}, isMeta=True),
}


@pytest.mark.parametrize("record", NOT_TYPED.values(), ids=NOT_TYPED)
def test_only_what_the_user_typed_counts(world, record):
    world.chat(record, types("I typed this.", OLD + hours(1)))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert "I typed this." in world.briefs[0] and "NOT TYPED" not in world.briefs[0]


def test_with_only_texts_of_the_desktop_app_there_is_nothing_to_check(world):
    whole, some_lines = "NOT TYPED, QUEUED", "NOT TYPED, LINE TWO\nNOT TYPED, LINE THREE"
    texts = whole, f"LINE ONE\n{some_lines}\nLINE FOUR"
    queued_first = queues(whole, OLD), queues(some_lines, OLD), *(desktop_app_puts_in(text, OLD, **NOT_TYPED_MARK, **HOST_ORIGIN) for text in texts)
    world.chat(*queued_first, *OF_DESKTOP_APP.values())
    assert world.check()["output_state"] == "nothing_to_check"


@pytest.mark.parametrize("line_above", ["Another Claude session sent a message:\n", ""], ids=["with the line above it", "without it"])
def test_a_subagents_report_that_the_user_pasted_counts_as_typed(world, line_above):
    pasted = f"{line_above}{REPORT.replace('NOT TYPED', 'All links work.')}\nAlways check the links like this."
    world.chat(NOT_TYPED["a subagent's report as another agent's message"], types(pasted, OLD + hours(1)))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert pasted in world.briefs[0] and "NOT TYPED" not in world.briefs[0]


def test_a_message_that_the_session_never_read_counts_as_typed(world):
    world.chat(writes("Working.", OLD), queues("Always use tabs.", OLD + hours(1)))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert "Always use tabs." in world.briefs[0] and world.state() == (OLD + hours(1), 0)


def test_what_named_agents_reconnect_and_continue_types_does_not_count_as_typed(world):
    world.chat({**RECONNECT_RECORD, "timestamp": stamp(OLD)}, types(type_line_to_go_on(), OLD))
    assert world.check()["output_state"] == "nothing_to_check"


def test_a_message_of_only_images_does_not_count_as_typed(world):
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
    world.chat(types([image], OLD), types([{"type": "text", "text": "[Image #1]"}, image], OLD))  # the two forms in real transcripts
    assert world.check()["output_state"] == "nothing_to_check"
    world.chat(types([{"type": "text", "text": "Make it look like this."}, image], OLD + hours(1)))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}] and "Make it look like this." in world.briefs[0]


def built_in_command(name, arguments, at):
    """A command of Claude Code's own, as it records it: without an origin."""
    parts = [f"<command-name>/{name}</command-name>", f"<command-message>{name}</command-message>", f"<command-args>{arguments}</command-args>"]
    return {key: value for key, value in types("\n            ".join(parts), at).items() if key != "origin"}


def test_a_slash_command_counts_as_typed_only_with_arguments(world):
    of_a_skill = types("<command-message>merge</command-message>\n<command-name>/merge</command-name>", OLD)
    world.chat(built_in_command("login", "", OLD), of_a_skill)
    assert world.check()["output_state"] == "nothing_to_check"
    world.chat(built_in_command("loop", "5m check it", OLD + hours(1)))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}] and "/loop 5m check it" in world.briefs[0]


def made_up_key(letter):
    """A private key as somebody pastes it. The made-up secrets are put together here, so that no scanner takes them for real ones."""
    lines = [f"-----{edge} OPENSSH PRIVATE {'KEY'}-----" for edge in ("BEGIN", "END")]
    return "\n".join([lines[0], *[letter * 70] * 5, letter * 20 + "==", lines[1]])


SECRETS = {
    "tokens": ("gh" + "p_" + "a1B2c3D4e5F6" * 3, "sk-" + "ant-" + "api03-" + "Zy9Xw8Vu7" * 10 + "AA"),
    "private keys": (made_up_key("Q"), made_up_key("Z")),
}


@pytest.mark.parametrize(("of_user", "of_agent"), SECRETS.values(), ids=SECRETS)
def test_a_secret_in_the_chat_goes_nowhere(world, of_user, of_agent):
    world.chat(writes(f"I found {of_agent} in a file. " + "It was long. " * 40, OLD), types(f"Never print a secret such as {of_user} again.", OLD + hours(1)))
    said = "Never print a secret such as [REDACTED] again."
    world.typed = [said]
    world.items = [item(said)]
    result = world.check()
    assert result["sent"] == [{"agent": TRIAL, "to": TRIAL, "items": 1}]
    assert said in world.briefs[0] and "I found [REDACTED] in a file." in world.briefs[0] and said in world.sent[0][1]
    chats = str(world.paths.claude_projects_folder)
    written = [content for path, content in world.everything().items() if content and not path.startswith(chats)]
    seen = "\n".join([world.briefs[0], world.sent[0][1], json.dumps([result, world.commands]), *(content.decode() for content in written)])
    assert not any(line in seen for secret in (of_user, of_agent) for line in secret.splitlines())


def test_a_message_in_two_transcripts_counts_once(world):
    world.chat(types("Copied.", OLD), number=1)
    world.chat(types("Copied.", OLD), types("New.", OLD + hours(1)), number=2)
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 2}]
    assert world.briefs[0].count("Copied.") == 1 and "New." in world.briefs[0]


@pytest.mark.parametrize(("length", "has_long", "taken"), [(400, True, "B"), (399, True, "LB"), (399, False, "B")], ids=["400", "399", "399, none is longer"])
def test_a_message_comes_with_the_agents_message_before_it_and_a_short_one_with_the_last_long_one(world, length, has_long, taken):
    texts = {"F": "F" * 450, "L": "L" * 400, "S": "S" * 350, "B": "B" * length}
    if not has_long:
        texts["F"], texts["L"] = "F" * 399, "L" * 399
    world.chat(*[writes(text, OLD + hours(number)) for number, text in enumerate(texts.values())], types("yes, do that", OLD + hours(5)))
    world.check()
    assert {letter for letter, text in texts.items() if text in world.briefs[0]} == set(taken)
    assert "yes, do that" in world.briefs[0]


def test_the_agents_message_before_the_users_is_the_one_before_it_in_time(world):
    """The user wrote while the agent was working, so the transcript has the message below what the agent wrote after it."""
    minute = timedelta(minutes=1)
    queued = {"type": "queued_command", "prompt": "No, use tabs.", "commandMode": "prompt", "origin": {"kind": "human"}, "timestamp": stamp(OLD + minute)}
    delivered = {"type": "attachment", "entrypoint": "cli", "timestamp": stamp(OLD + minute), "attachment": queued}
    world.chat(writes("B" * 400, OLD), writes("A" * 400, OLD + 2 * minute), delivered)
    world.check()
    assert "No, use tabs." in world.briefs[0] and "B" * 400 in world.briefs[0] and "A" * 400 not in world.briefs[0]


def test_a_message_is_checked_once_it_is_four_hours_old(world):
    world.chat(types("Exactly four hours.", NOW - hours(4)), types("A second younger.", NOW - hours(4) + timedelta(seconds=1)))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert world.check()["output_state"] == "nothing_to_check"
    assert world.check(NOW + hours(4))["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert [("Exactly four hours." in brief, "A second younger." in brief) for brief in world.briefs] == [(True, False), (False, True)]


@pytest.mark.parametrize(
    ("has_state", "has_chats"), [(False, True), (True, True), (True, False)], ids=["no state yet", "a state without the agent", "no transcripts yet"]
)
def test_of_an_agent_seen_for_the_first_time_only_what_comes_later_counts(world, has_state, has_chats):
    world.set_state(**{OTHER: LONG_AGO, LEADER: LONG_AGO})
    if not has_state:
        shutil.rmtree(world.paths.state_folder)
    if has_chats:
        world.chat(types("Long ago.", LONG_AGO), types("An hour before.", NOW - hours(1)))
    result = world.check()
    assert (result["output_state"], result["changed"], world.briefs) == ("nothing_to_check", True, [])
    assert world.state() == (NOW, 0)
    world.chat(types("Afterwards.", NOW + hours(1)))
    assert world.check(NOW + hours(10))["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert "Afterwards." in world.briefs[0] and "Long ago." not in world.briefs[0] and "An hour before." not in world.briefs[0]


# --- the size


def numbered(number, size):
    return f"<{number:03}>" + "x" * (size - 10) + f"</{number:02}>"


@pytest.mark.parametrize("long_ones", ["the user's", "the agent's"])
def test_a_run_takes_the_oldest_messages_up_to_120000_characters_and_the_next_run_the_rest(world, long_ones):
    size, short = 7_000, 20
    sizes = (short, size) if long_ones == "the agent's" else (size, short)
    for number in range(25):
        at = LONG_AGO + hours(number + 1)
        world.chat(writes("A" + numbered(number, sizes[1]), at - timedelta(minutes=1)), types(numbered(number, sizes[0]), at))
    results = [world.check(), world.check()]
    assert world.check()["output_state"] == "nothing_to_check"
    taken = [[number for number in range(25) if numbered(number, sizes[0]) in brief] for brief in world.briefs]
    assert taken[0] + taken[1] == list(range(25)) and 110_000 // size <= len(taken[0]) <= 120_000 // (size + short)
    assert [result["checked"][0]["messages"] for result in results] == [len(numbers) for numbers in taken]


def test_messages_well_below_the_limit_are_checked_in_one_run(world):
    world.chat(*[types(numbered(number, 7_000), LONG_AGO + hours(number + 1)) for number in range(15)])
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 15}]


def test_an_agents_message_that_goes_along_twice_counts_twice(world):
    world.chat(
        writes("L" * 70_000, OLD),
        writes("Shall I?", OLD),
        types("First.", OLD + hours(1)),
        writes("And this?", OLD + hours(1)),
        types("Second.", OLD + hours(2)),
    )
    for text in ("First.", "Second."):
        assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}]
        assert "L" * 70_000 in world.briefs[-1] and [said for said in ("First.", "Second.") if said in world.briefs[-1]] == [text]


def test_a_message_that_is_too_long_by_itself_is_checked_alone(world):
    world.chat(types("L" * 130_000, OLD), types("The next one.", OLD + hours(1)))
    for _ in range(2):
        assert world.check()["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert "L" * 130_000 in world.briefs[0] and "The next one." not in world.briefs[0] and "The next one." in world.briefs[1]


# --- the docs


@pytest.fixture
def check_again(world):
    """The user types something new, and a run checks it. Returns the result, the docs that it read and the docs that the mini-agent sees."""
    rounds = []

    def run_round():
        rounds.append(NOW + hours(10 * len(rounds)))
        world.chat(types(f"Message {len(rounds)}.", rounds[-1] - hours(5)))
        world.read.clear()
        result = world.check(rounds[-1])
        return result, sorted(world.read), world.docs_seen[-1]

    return run_round


def test_only_docs_that_changed_are_read_again(world, check_again):
    world.add_doc("MERGE", "merge/or/not__AA")
    world.add_doc("GONE", "gone__AA")
    _, read, seen = check_again()
    assert read == ["GONE", "MERGE", "STYLE"]
    assert seen == {"style__AA.md": world.texts["STYLE"], "merge_or_not__AA.md": world.texts["MERGE"], "gone__AA.md": world.texts["GONE"]}
    world.edit_doc("MERGE", "A NEWER TEXT")
    world.remove_doc("GONE")
    _, read, seen = check_again()
    assert read == ["MERGE"] and seen == {"style__AA.md": world.texts["STYLE"], "merge_or_not__AA.md": "A NEWER TEXT"}


def test_a_new_owner_in_drive_is_named_although_the_doc_did_not_change(world, check_again):
    world.add_doc("PLAN", "plan__AA", owner="header_owner", drive_values={"owner": "first_owner"})
    world.items = [item("Message 1.", belongs_in="plan__AA"), item("Message 2.", belongs_in="plan__AA")]
    check_again()
    world.files[-1]["drive_values"] = {"owner": "second_owner"}
    _, read, _ = check_again()
    assert read == []
    assert [set(re.findall("header_owner|first_owner|second_owner", text)) for _, text in world.sent] == [{"first_owner"}, {"second_owner"}]


def test_some_docs_are_left_out(world, check_again):
    world.add_doc("A", "agents_Scratchpad_2026")
    world.add_doc("B", "old_ARCHIVE__AA")
    world.add_doc("C", "tools_manager__handoff")
    world.add_doc("D", "a_picture", mimeType="image/png")
    world.add_doc("E", "session__handoff_rules")
    world.add_doc("F", "a_scratchpad")
    world.add_doc("G", "archived_plans")
    world.add_doc("H", "NN Test of a table")
    world.add_doc("I", "trial_manager__instructions")
    world.add_doc("J", "a_plan", folder="temp")
    world.add_doc("K", "another_plan", folder="temp/pinfo/docs")
    world.add_doc("L", "how_a_trial_runs__AA")  # its name only holds it
    world.add_doc("M", "[EXP COPY] style__AA")
    assert check_again()[1] == ["E", "L", "STYLE"]


def test_archived_docs_are_left_out_and_a_doc_that_moves_there_loses_its_file(world, check_again):
    world.add_doc("LIVE", "plan__AA", folder="pinfo/docs")
    world.add_doc("OLD", "plan__AA", folder="archived/pinfo/docs")  # listed after the live one, whose file it would overwrite
    world.add_doc("TOP", "retired__AA", folder="archived")
    world.add_doc("MOVES", "moves__AA", folder="pinfo/docs")
    _, read, seen = check_again()
    assert read == ["LIVE", "MOVES", "STYLE"]
    assert seen == {"style__AA.md": world.texts["STYLE"], "plan__AA.md": world.texts["LIVE"], "moves__AA.md": world.texts["MOVES"]}
    world.files[-1]["folder"] = "archived/pinfo/docs"
    _, read, seen = check_again()
    assert read == [] and seen == {"style__AA.md": world.texts["STYLE"], "plan__AA.md": world.texts["LIVE"]}


def test_a_doc_that_cannot_be_read_keeps_its_old_file_and_is_tried_again(world, check_again):
    check_again()
    old = world.texts["STYLE"]
    world.edit_doc("STYLE", "A NEWER TEXT")
    world.breaking = fails("read")
    result, read, seen = check_again()
    assert result["output_state"] == "checked" and result["warnings"] and read[0] == "STYLE" and seen == {"style__AA.md": old}
    world.breaking = lambda program, about: None
    result, read, seen = check_again()
    assert result["warnings"] == [] and read == ["STYLE"] and seen == {"style__AA.md": "A NEWER TEXT"}


def test_nobody_is_checked_when_the_folder_cannot_be_listed(world):
    world.chat(types("Always use tabs.", OLD))
    world.breaking = fails("list-folder")
    result = world.check()
    assert (result["output_state"], result["changed"]) == ("error", False)
    assert world.briefs == [] and world.sent == [] and world.state() == (LONG_AGO, 0)


def test_the_copy_of_the_docs_is_brought_up_to_date_when_there_is_nobody_to_check(world):
    world.add_doc("GONE", "gone__AA")
    world.check()
    world.edit_doc("STYLE", "A NEWER TEXT")
    world.remove_doc("GONE")
    world.add_doc("NEW", "new__AA")
    result = world.check()
    copy = {"style__AA.md": "A NEWER TEXT", "new__AA.md": world.texts["NEW"]}
    assert (result["output_state"], result["changed"], result["warnings"]) == ("nothing_to_check", False, []) and world.docs_copy() == copy

    world.files[0]["modifiedTime"] = "2026-12-21T10:00:00.000Z"
    world.breaking = fails("read")
    result = world.check()
    assert result["output_state"] == "nothing_to_check" and "style__AA" in " ".join(result["warnings"]) and world.docs_copy() == copy
    world.breaking = fails("list-folder")
    assert world.check()["output_state"] == "error" and world.docs_copy() == copy
    assert world.briefs == []


# --- the items


def test_an_item_whose_quote_the_user_did_not_type_is_dropped(world):
    world.chat(writes("The agent proposes tabs.", OLD - hours(1)), types("Yes.\n\nAlways   use tabs.", OLD))
    world.items = [
        item("The agent proposes tabs.", **{"in": "Yes."}),
        item("Nobody said this.", **{"in": "Yes."}),
        item("Yes. Always use\ntabs.", decision="DECIDED: tabs", **{"in": "Yes."}),
    ]
    assert world.check()["sent"] == [{"agent": TRIAL, "to": TRIAL, "items": 1}]
    [(_, text)] = world.sent
    assert "DECIDED: tabs" in text and "proposes" not in text and "Nobody" not in text


def test_the_message_that_an_item_names_gives_the_time_and_the_session(world):
    world.chat(types("Use tabs. First.", OLD), number=1)
    world.chat(types("Use tabs. Second.", OLD + hours(1)), number=2)
    world.items = [item("Use tabs.", **{"in": "Second."})]
    world.check()
    [(_, text)] = world.sent
    assert session(2) in text and "2026-12-26 03:00 PST" in text and session(1) not in text and "2026-12-26 02:00" not in text


def test_the_real_mini_agent_start_takes_the_command_and_its_answer_is_read(world, monkeypatch):
    """Only claude is a fake here."""
    world.chat(types("Always use tabs.", OLD))
    reply = json.dumps({"output_state": "checked", "items": [{**item("Always use tabs."), "message": 1}]})

    def claude(command, **options):
        assert command[0] == "claude"
        return done(command, claude_output(reply))

    def run_for_real(command):
        return done(command, returncode=run_mini_agent_start_cli(command[3:], runner=claude, pack_dir=world.folder / "packs"))

    monkeypatch.setattr(world, "run_mini_agent", run_for_real)
    assert world.check()["sent"] == [{"agent": TRIAL, "to": TRIAL, "items": 1}]
    assert "DECIDED: Always use tabs." in world.sent[0][1]


QUOTED = {
    "a part of a word": ("Yes", False),
    "a part of a word with an apostrophe": ("you can", False),
    "another order": ("you Yesterday can't", False),
    "whole words": ("Yesterday you", True),
    "another case": ("YESTERDAY you can't", True),
    "other quotation marks": ("said “no tabs”", True),
    "without the Markdown marks": ("in every file", True),
    "three dots at both ends": ("... you can't have said...", True),
    "an ellipsis at both ends": ("… you can't have said…", True),
}


@pytest.mark.parametrize(("quote", "is_sent"), QUOTED.values(), ids=QUOTED)
def test_a_quote_has_the_users_words_in_their_order_whatever_the_marks_and_the_case(world, quote, is_sent):
    world.chat(types('Yesterday you can\'t have said "no tabs" in **every** file.', OLD))
    world.items = [item(quote, **{"in": "Yesterday"})]
    assert world.check()["output_state"] == "checked" and len(world.sent) == is_sent


@pytest.mark.parametrize(
    "items",
    [[item(f"Nobody said {what}.", **{"in": "Always"}) for what in ("this", "that")], [], [item("Always use tabs.", "on_a_page")]],
    ids=["all dropped", "none", "all in the docs"],
)
def test_without_an_item_to_send_nothing_is_sent_and_the_check_is_done(world, items):
    world.chat(types("Always use tabs.", OLD))
    world.items = items
    result = world.check()
    assert (result["output_state"], result["sent"], world.sent) == ("checked", [], [])
    [line] = world.lines()
    assert line["dropped_items"] == sum("Nobody" in found["user_quote"] for found in items)
    assert [found["user_quote"] for found in line["items"]] == [found["user_quote"] for found in items]
    assert world.state() == (OLD, 0)


def test_at_most_four_mini_agents_run_at_once(world):
    agents = [f"agent_{number}" for number in range(6)]
    world.set_agents(*agents)
    for agent in agents:
        world.chat(types(f"This is for {agent}.", OLD), agent=agent)
    world.breaking = lambda program, about: time.sleep(0.05) if program == "mini-agent" else None  # so that they overlap
    assert sorted(checked["agent"] for checked in world.check()["checked"]) == agents
    assert world.most_running <= 4 and len(world.briefs) == 6
    assert {setup["model"] for setup in world.setups} == {"claude-sonnet-5-6"}


# --- failures


def answers_something_else(program, about):
    if program == "mini-agent" and "Trial" in about[0]:
        about[1].write_text(json.dumps({"output_state": "unparsed_answer", "cost_usd": 0.5, "wall_s": 20}))


def cannot_read_the_docs(program, about):
    if program == "mini-agent" and "Trial" in about[0]:
        answer = {"output_state": "error", "problem": "The search for Zanzibar broke."}
        about[1].write_text(json.dumps({"output_state": "answered", "cost_usd": 0.5, "wall_s": 20, "answer": answer}))


def cannot_be_run(program, about):
    if program == "mini-agent" and "Trial" in about[0]:
        raise FileNotFoundError("python")


def spoils_its_item(**changes):
    """The item of Trial's answer has these values instead. None takes the field away."""

    def breaking(program, about):
        if program == "mini-agent" and "Trial" in about[0]:
            answer = json.loads(about[1].read_text())
            [found] = answer["answer"]["items"]
            answer["answer"]["items"] = [{key: value for key, value in {**found, **changes}.items() if key not in changes or value is not None}]
            about[1].write_text(json.dumps(answer))

    return breaking


FAILURES = {
    "mini_agent_start exits 2": fails("mini-agent", "Trial"),
    "another output_state": answers_something_else,
    "the mini-agent can't read the docs": cannot_read_the_docs,
    "mini_agent_start can't be run": cannot_be_run,
    "an item without a decision": spoils_its_item(decision=None),
    "an item without a user_quote": spoils_its_item(user_quote=None),
    "an item without a status": spoils_its_item(status=None),
    "an item without private": spoils_its_item(private=None),
    "an item with an unknown status": spoils_its_item(status="unclear"),
    "the message can't be sent": fails("send", "Trial"),
    "a transcript can't be read": None,
}


NOT_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root can read every file")


@NOT_ROOT
@pytest.mark.parametrize("breaking", FAILURES.values(), ids=FAILURES)
def test_a_failure_of_one_agent_leaves_the_others_alone_and_is_tried_again(world, breaking):
    world.set_agents(TRIAL, OTHER)
    transcript = world.chat(types("Trial decides.", OLD))
    world.chat(types("Other decides.", OLD), agent=OTHER)
    world.items = [item("Trial decides."), item("Other decides.")]
    if breaking:
        world.breaking = breaking
    else:
        transcript.chmod(0)
    result = world.check()
    assert result["checked"] == [{"agent": OTHER, "messages": 1}]
    problems = {line["agent"]: line["problem"] for line in world.lines()}
    assert problems[OTHER] is None
    if breaking is None:  # no check ran
        assert TRIAL not in problems
    elif breaking is not cannot_be_run:  # whether that check ran isn't said
        assert problems[TRIAL]
    if breaking is cannot_read_the_docs:  # its own words say what went wrong, and the check has its cost
        assert "The search for Zanzibar broke." in problems[TRIAL] and "The search for Zanzibar broke." in " ".join(result["reasons"])
        assert [line["cost_usd"] for line in world.lines()] == [0.5, 0.5] and result["cost_usd"] == 1
    assert result["output_state"] == "error" and [recipient for recipient, _ in world.sent] == [OTHER]
    assert world.state() == (LONG_AGO, 1) and world.state(OTHER) == (OLD, 0) and result["skipped"] == []
    world.breaking = lambda program, about: None
    transcript.chmod(0o600)
    result = world.check()
    assert (result["output_state"], result["checked"]) == ("checked", [{"agent": TRIAL, "messages": 1}])
    assert [recipient for recipient, _ in world.sent] == [OTHER, TRIAL] and world.state() == (OLD, 0)


@NOT_ROOT
@pytest.mark.parametrize("has_new", [False, True], ids=["nothing new", "new messages"])
def test_a_transcript_that_cannot_be_read_is_a_failed_try_whatever_the_others_hold(world, has_new):
    world.chat(types("One.", OLD), types("Two.", OLD + hours(1)), number=1)
    world.chat(types("Unreadable.", OLD), number=2).chmod(0)
    before = LONG_AGO if has_new else OLD + hours(1)
    world.set_state(**{TRIAL: before, LEADER: LONG_AGO})
    for tries in (1, 2):
        result = world.check()
        assert (result["output_state"], result["skipped"], world.state()) == ("error", [], (before, tries))
    third = world.check()
    assert (third["output_state"], third["skipped"]) == ("error", [{"agent": TRIAL, "messages": 2}] if has_new else [])
    assert world.state() == (OLD + hours(1), 0) and world.briefs == []


def test_a_line_that_is_not_json_is_passed_over(world):
    transcript = world.chat(types("Before it.", OLD))
    with transcript.open("a") as file:
        file.write("{damaged\n")
    world.chat(types("After it.", OLD + hours(1)))
    assert world.check()["checked"] == [{"agent": TRIAL, "messages": 2}]
    assert "Before it." in world.briefs[0] and "After it." in world.briefs[0]


def test_what_the_third_failed_try_in_a_row_took_is_skipped(world):
    world.chat(types("Old.", OLD), types("Old enough at the third try.", NOW - hours(2)), types("Still too young then.", NOW))
    world.breaking = fails("mini-agent")
    for tries, now in ((1, NOW), (2, NOW + hours(1))):
        assert world.check(now)["skipped"] == [] and world.state() == (LONG_AGO, tries)
    third = world.check(NOW + hours(2))
    assert (third["output_state"], third["skipped"]) == ("error", [{"agent": TRIAL, "messages": 2}])
    assert world.state() == (NOW - hours(2), 0)
    world.breaking = lambda program, about: None
    assert world.check(NOW + hours(3))["output_state"] == "nothing_to_check"
    assert world.check(NOW + hours(4))["checked"] == [{"agent": TRIAL, "messages": 1}]
    assert "Still too young then." in world.briefs[-1] and "Old" not in world.briefs[-1]


def test_a_success_ends_the_row_of_failed_tries(world):
    world.chat(types("Always use tabs.", OLD))
    world.breaking = fails("mini-agent")
    world.check()
    world.check()
    world.breaking = lambda program, about: None
    assert world.check()["output_state"] == "checked" and world.state() == (OLD, 0)


def test_what_the_third_failed_try_left_for_the_next_run_is_checked_then(world):
    for number in range(25):
        world.chat(types(numbered(number, 7_000), LONG_AGO + hours(number + 1)))
    world.breaking = fails("mini-agent")
    skipped = [world.check()["skipped"] for _ in range(3)][-1][0]["messages"]
    world.breaking = lambda program, about: None
    assert 0 < skipped < 25 and world.check()["checked"] == [{"agent": TRIAL, "messages": 25 - skipped}]
    assert [number for number in range(25) if numbered(number, 7_000) in world.briefs[-1]] == list(range(skipped, 25))


def test_a_damaged_state_is_an_error_and_changes_nothing(world):
    world.add_doc("GONE", "gone__AA")
    world.check()  # an earlier run, which wrote the state and the copy of the docs, and may have left a file for its lock
    world.edit_doc("STYLE", "A NEWER TEXT")
    world.remove_doc("GONE")
    world.chat(types("Always use tabs.", OLD))
    world.state_file.write_text("{damaged")
    before = world.everything()
    assert world.check()["output_state"] == "error"
    assert world.briefs == [] and world.sent == [] and world.everything() == before


def test_a_second_run_at_the_same_time_is_busy_and_changes_nothing(world):
    world.add_doc("GONE", "gone__AA")
    world.chat(types("Always use tabs.", OLD))
    second = []

    def start_another_run(program, about):
        if program == "mini-agent" and not second:
            world.edit_doc("STYLE", "A NEWER TEXT")
            world.remove_doc("GONE")
            before, commands = world.everything(), len(world.commands)
            second.append(world.check())
            second.append((world.everything() == before, len(world.commands) - commands))

    world.breaking = start_another_run
    assert world.check()["output_state"] == "checked"
    assert (second[0]["output_state"], second[0]["exit_code"]) == ("busy", 1) and second[1] == (True, 0)
    assert world.check()["output_state"] == "nothing_to_check"


# --- --dry-run, and the command


@pytest.mark.parametrize("case", ["agents to check", "nobody to check", "an agent seen for the first time", "no state folder"])
def test_a_dry_run_says_what_it_would_check_and_does_nothing(world, case):
    world.set_agents(TRIAL, OTHER)
    world.chat(types("One.", OLD), types("Two.", OLD), types("Too young.", NOW))
    world.chat(types("Three.", OLD), agent=OTHER)
    expected = {TRIAL: 2, OTHER: 1}
    if case == "an agent seen for the first time":
        world.set_state(**{TRIAL: LONG_AGO, LEADER: LONG_AGO})
        expected = {TRIAL: 2}
    if case == "nobody to check":
        world.set_state(**dict.fromkeys((TRIAL, OTHER, LEADER), OLD))
        expected = {}
    if case == "no state folder":
        shutil.rmtree(world.paths.state_folder)
        expected = {}
    before = world.everything()
    result = world.check(dry_run=True)
    assert result["exit_code"] == 0 and not {"checked", "sent", "skipped"} & result.keys()
    assert {would["agent"]: would["messages"] for would in result["would_check"]} == expected
    assert world.read == world.briefs == world.sent == [] and world.everything() == before
    assert result["dry_run"] is True and result["changed"] is world.check()["changed"] is (case != "nobody to check")


@pytest.mark.parametrize(("listing_fails", "options", "code"), [(False, [], 0), (True, [], 2), (False, ["--dry-run"], 0)], ids=["checked", "error", "dry run"])
def test_the_command_prints_the_result_and_exits_with_its_code(world, capsys, listing_fails, options, code):
    """It uses the real clock, so the message is of the year before."""
    world.set_state(**{TRIAL: NOW - timedelta(days=400)})
    world.chat(types("Always use tabs.", NOW - timedelta(days=365)))
    if listing_fails:
        world.breaking = fails("list-folder")
    assert main(options, world.paths, run=world.run) == code
    output = json.loads(capsys.readouterr().out)
    lists = {"would_check"} if options else {"checked", "sent", "skipped"}
    assert {"output_state", "reasons", "warnings", "changed", "cost_usd", *lists} <= output.keys() and EXIT_CODES[output["output_state"]] == code
    assert output["would_check" if options else "checked"] == ([] if listing_fails else [{"agent": TRIAL, "messages": 1}])
