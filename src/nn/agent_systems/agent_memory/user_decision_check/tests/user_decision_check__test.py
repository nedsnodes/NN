"""The promises in section 14 of agent_systems__contract: the daily copy of NN's Google Docs, with a fake for nn-gdocs, and the order of a session's turns."""

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nn.agent_systems.agent_memory.user_decision_check.user_decision_check import UserDecisionCheckPaths, main, run_user_decision_check
from nn.agent_systems.agent_memory.user_decision_check.user_decision_messages import list_turns_by_time
from nn.agent_systems.named_agents.named_agent_session_dialog import read_session_dialog
from nn.agent_systems.tests.nn_gdocs_read__common import without_mark_option

FOLDER_ID = "FOLDER"
DOC_TYPE = "application/vnd.google-apps.document"
EXIT_CODES = {"copied": 0, "would_copy": 0, "busy": 1, "error": 2}
FIELDS = {"output_state", "read", "deleted", "reasons", "warnings", "changed", "dry_run"}


class World:
    """A made-up NN folder in Drive, and the copy of its docs in a temporary folder."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.paths = UserDecisionCheckPaths(config=folder / "nn-agents.json", state_folder=folder / "state")
        self.paths.config.write_text(json.dumps({"folder_id": FOLDER_ID, "agents": {}}))
        self.docs = self.paths.state_folder / "docs"
        self.files: list[dict] = []  # what the NN folder lists
        self.texts: dict[str, str] = {}  # each doc's text
        self.edits = 0
        self.breaking = lambda verb, target: None  # may answer a command, or raise, before the fake does
        self.read: list[str] = []  # the docs that the newest run read, or tried to read
        self.unlisted: list[list[str]] = []

    def add_doc(self, doc_id: str, name: str, **fields) -> None:
        self.files.append({"id": doc_id, "name": name, "mimeType": DOC_TYPE, "modifiedTime": "2026-12-01T10:00:00.000Z", **fields})
        self.texts[doc_id] = f"THE TEXT OF {doc_id}.\n\n- It has an é, a \\_ and spaces at the end.  \n\n"

    def change_doc(self, doc_id: str, **fields) -> None:
        [file] = [file for file in self.files if file["id"] == doc_id]
        file |= fields

    def edit_doc(self, doc_id: str) -> None:
        self.edits += 1
        self.change_doc(doc_id, modifiedTime=f"2026-12-20T10:00:{self.edits:02}.000Z")
        self.texts[doc_id] = f"TEXT {self.edits} OF {doc_id}.\n"

    def remove_doc(self, doc_id: str) -> None:
        """The doc leaves the NN folder."""
        self.files = [file for file in self.files if file["id"] != doc_id]

    def copy(self) -> dict[str, str]:
        return {str(path.relative_to(self.docs)): path.read_bytes().decode() for path in self.docs.rglob("*") if path.is_file()}

    def everything(self) -> dict[str, bytes | None]:
        """Every folder, and every file with its content."""
        return {str(path): path.read_bytes() if path.is_file() else None for path in self.folder.rglob("*")}

    def check(self, **options) -> dict:
        self.read = []
        result = run_user_decision_check(self.paths, run=self.run, **options)
        assert self.unlisted == [] and result.keys() >= FIELDS
        assert result["exit_code"] == EXIT_CODES[result["output_state"]] and result["dry_run"] is options.get("dry_run", False)
        if result["output_state"] != "busy":
            assert bool(result["reasons"]) is (result["output_state"] == "error")
        return result

    def run(self, command, **_options):
        command = [str(part) for part in command]
        if Path(command[0]).name == "nn-gdocs" and command[1:3] == ["--account", "claude"] and len(command) > 4:
            verb, target, *more = command[3:]
            if verb == "list-folder" and target == FOLDER_ID and more == ["--drive_values"]:
                return self.breaking(verb, target) or done(json.dumps({"files": self.files}))
            if target in self.texts and without_mark_option(command[3:]) == ["read", target]:
                self.read.append(target)
                return self.breaking(verb, target) or done(json.dumps({"text": self.texts[target]}))
        self.unlisted.append(command)
        raise AssertionError(f"the contract lists no such command: {command}")


def done(stdout="", returncode=0):
    return subprocess.CompletedProcess(["nn-gdocs"], returncode, stdout, "it failed" if returncode else "")


def cannot_read(*doc_ids):
    return lambda verb, target: done(returncode=1) if verb == "read" and target in doc_ids else None


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


# --- the copy


COPIED = {
    "PLAIN": "tools__AA",
    "SLASHES": "plans/2026/december",
    "SCRATCHPAD": "tools scratchpad",
    "HANDOFF": "session__handoff_rules",
    "TRIAL": "the_trial_of_docs",
}
LEFT_OUT = {
    "ARCHIVE": {"name": "docs archive 2025"},
    "CAPITAL": {"name": "The Archive"},
    "ENDS_IN_HANDOFF": {"name": "tools_manager__handoff"},
    "TEST": {"name": "NN Test of tables"},
    "TRIAL_AGENT": {"name": "trial_manager__instructions"},
    "EXPERIMENT": {"name": "[EXP COPY] tools__AA"},
    "IN_ARCHIVED": {"name": "old__AA", "folder": "archived"},
    "BELOW_ARCHIVED": {"name": "tools__AA", "folder": "archived/pinfo/docs"},
    "IN_TEMP": {"name": "draft__AA", "folder": "temp"},
    "BELOW_TEMP": {"name": "sketch__AA", "folder": "temp/pinfo"},
    "SHEET": {"name": "prices", "mimeType": "application/vnd.google-apps.spreadsheet"},
}


def test_every_doc_is_copied_with_its_text_unchanged_but_those_left_out(world):
    for doc_id, name in COPIED.items():
        world.add_doc(doc_id, name, folder="pinfo/docs")
    for doc_id, fields in LEFT_OUT.items():
        world.add_doc(doc_id, **fields)
    result = world.check()
    assert (result["output_state"], result["read"], result["deleted"], result["changed"]) == ("copied", len(COPIED), [], True)
    assert sorted(world.read) == sorted(COPIED)
    assert world.copy() == {f"{name.replace('/', '_')}.md": world.texts[doc_id] for doc_id, name in COPIED.items()}
    again = world.check()
    assert (again["output_state"], again["read"], again["changed"], world.read) == ("copied", 0, False, [])


def lose_the_file(world):
    (world.docs / "x__AA.md").unlink()


CHANGES = {  # what happens between two runs, the docs that the second run reads, the titles that it deletes, and the title of each file afterwards
    "a new doc": (lambda world: world.add_doc("NEW", "new__AA"), ["NEW"], [], {"X": "x__AA", "Y": "y__AA", "NEW": "new__AA"}),
    "a new modifiedTime": (lambda world: world.edit_doc("X"), ["X"], [], {"X": "x__AA", "Y": "y__AA"}),
    "a new title": (lambda world: world.change_doc("X", name="z__AA"), ["X"], ["x__AA"], {"X": "z__AA", "Y": "y__AA"}),
    "a lost file": (lose_the_file, ["X"], [], {"X": "x__AA", "Y": "y__AA"}),
    "a doc that left the folder": (lambda world: world.remove_doc("X"), [], ["x__AA"], {"Y": "y__AA"}),
    "a doc that moved to archived/": (lambda world: world.change_doc("X", folder="archived"), [], ["x__AA"], {"Y": "y__AA"}),
    "a title that is left out": (lambda world: world.change_doc("X", name="x__handoff"), [], ["x__AA"], {"Y": "y__AA"}),
}


def is_replaced(leave):
    """x__AA leaves the copy, and its candidate gets the title."""

    def change(world):
        leave(world)
        world.change_doc("CANDIDATE", name="x__AA")

    return change


def swap_titles(world):
    world.change_doc("X", name="x__AA__candidate")
    world.change_doc("CANDIDATE", name="x__AA")


HANDOVERS = {  # how a title goes from one doc to another, and the title of each file afterwards
    "x__AA moves to archived/": (is_replaced(lambda world: world.change_doc("X", folder="archived")), {"CANDIDATE": "x__AA"}),
    "x__AA leaves the folder": (is_replaced(lambda world: world.remove_doc("X")), {"CANDIDATE": "x__AA"}),
    "two docs swap their titles": (swap_titles, {"CANDIDATE": "x__AA", "X": "x__AA__candidate"}),
}


def test_the_next_run_brings_the_copy_up_to_date_and_loses_no_file(tmp_path):
    def assert_holds(world, titles):
        assert world.copy() == {f"{name}.md": world.texts[doc_id] for doc_id, name in titles.items()}

    for number, (case, (change, read, deleted, titles)) in enumerate(CHANGES.items()):
        (tmp_path / str(number)).mkdir()
        world = World(tmp_path / str(number))
        world.add_doc("X", "x__AA")
        world.add_doc("Y", "y__AA")
        world.check()
        change(world)
        result = world.check()
        assert (result["output_state"], world.read, result["read"], result["deleted"], result["changed"]) == ("copied", read, len(read), deleted, True), case
        assert_holds(world, titles)
        assert world.check()["changed"] is False, case

    for case, (change, titles) in HANDOVERS.items():
        for docs in (("X", "CANDIDATE"), ("CANDIDATE", "X")):
            folder = tmp_path / f"{case} {docs[0]}".replace("/", "")
            folder.mkdir()
            world = World(folder)
            for doc_id in docs:
                world.add_doc(doc_id, {"X": "x__AA", "CANDIDATE": "x__AA__candidate"}[doc_id])
            world.check()
            change(world)
            assert world.check()["output_state"] == "copied", (case, docs)
            assert_holds(world, titles)


LISTING_FAILS = {
    "exit 1": lambda verb, target: done(returncode=1) if verb == "list-folder" else None,
    "no JSON": lambda verb, target: done("Sign in first.") if verb == "list-folder" else None,
    "hangs": subprocess.TimeoutExpired("nn-gdocs", 60),
}


def test_a_failure_leaves_the_files_as_they_were(world):
    for doc_id, name in {"X": "x__AA", "Y": "y__AA", "GONE": "gone__AA"}.items():
        world.add_doc(doc_id, name)
    world.check()
    old_text = world.texts["X"]

    world.edit_doc("X")
    world.edit_doc("Y")
    world.breaking = cannot_read("X")
    result = world.check()
    assert result["output_state"] == "copied" and any("x__AA" in warning for warning in result["warnings"])
    assert (world.copy()["x__AA.md"], world.copy()["y__AA.md"]) == (old_text, world.texts["Y"])
    world.breaking = lambda verb, target: None
    assert world.check()["warnings"] == [] and world.read == ["X"] and world.copy()["x__AA.md"] == world.texts["X"]

    world.change_doc("X", name="z__AA")
    world.breaking = cannot_read("X")
    result = world.check()  # X is the only doc to be read
    assert result["output_state"] == "copied" and result["warnings"] and world.copy().keys() == {"x__AA.md", "y__AA.md", "gone__AA.md"}
    world.edit_doc("Y")
    world.breaking = cannot_read("X", "Y")
    assert world.check()["output_state"] == "error" and sorted(world.read) == ["X", "Y"]

    world.remove_doc("GONE")
    before = world.copy()
    config = world.paths.config.read_text()

    def assert_changes_nothing():
        result = world.check()
        assert (result["output_state"], result["changed"], world.copy()) == ("error", False, before)

    for failure in LISTING_FAILS.values():
        world.breaking = raises(failure) if isinstance(failure, Exception) else failure
        assert_changes_nothing()
    world.breaking = lambda verb, target: None
    world.paths.config.unlink()
    assert_changes_nothing()
    world.paths.config.write_text(config)
    assert world.check()["deleted"] and world.copy().keys() == {"z__AA.md", "y__AA.md"}


def raises(error):
    def breaking(verb, target):
        raise error

    return breaking


# --- two runs at once, --dry-run, and the command


def test_a_second_run_at_the_same_time_is_busy_and_changes_no_file(world):
    world.add_doc("X", "x__AA")
    world.add_doc("GONE", "gone__AA")
    world.check()
    world.edit_doc("X")
    second = []

    def start_another_run(verb, target):
        if verb == "read" and not second:
            world.remove_doc("GONE")
            before = world.everything()
            second.append(world.check())
            assert world.everything() == before

    world.breaking = start_another_run
    assert world.check()["output_state"] == "copied"
    assert (second[0]["output_state"], second[0]["exit_code"]) == ("busy", 1)
    assert world.check()["output_state"] == "copied" and world.copy().keys() == {"x__AA.md"}


def test_a_dry_run_says_what_a_real_run_would_do_and_does_nothing(world):
    world.add_doc("X", "x__AA")
    world.add_doc("GONE", "gone__AA")

    def check_dry():
        before = world.everything()
        result = world.check(dry_run=True)
        assert result["output_state"] == "would_copy" and world.read == [] and world.everything() == before
        return result["read"], result["deleted"], result["changed"]

    assert check_dry() == (2, [], True)
    assert not world.paths.state_folder.exists()
    world.check()
    assert check_dry() == (0, [], False)
    world.add_doc("NEW", "new__AA")
    world.edit_doc("X")
    world.remove_doc("GONE")
    assert check_dry() == (2, ["gone__AA"], True)

    during = []

    def start_a_dry_run(verb, target):
        if verb == "read" and not during:
            during.append(None)
            during.append(run_user_decision_check(world.paths, dry_run=True, run=world.run)["output_state"])

    world.breaking = start_a_dry_run
    assert world.check()["output_state"] == "copied" and during == [None, "would_copy"]


def test_the_command_prints_the_result_and_exits_with_its_code(world, capsys):
    world.add_doc("X", "x__AA")
    listing_fails = LISTING_FAILS["exit 1"]
    for options, breaking, output_state in (
        (["--dry-run"], world.breaking, "would_copy"),
        ([], world.breaking, "copied"),
        ([], listing_fails, "error"),
    ):
        world.breaking = breaking
        code = main(options, world.paths, run=world.run)
        output = json.loads(capsys.readouterr().out)
        assert output.keys() >= FIELDS and (code, output["output_state"]) == (EXIT_CODES[output_state], output_state)


# --- the turns of a session, in the order of their times


def test_turns_are_listed_in_the_order_in_which_they_were_sent(tmp_path):
    def at(clock):
        return f"2026-12-26T{clock}.000Z"

    def agent_writes(text, clock):
        message = {"role": "assistant", "content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
        return {"type": "assistant", "entrypoint": "cli", "timestamp": at(clock), "message": message}

    typed = {"type": "user", "entrypoint": "cli", "origin": {"kind": "human"}, "timestamp": at("12:01:00"), "message": {"role": "user", "content": "SECOND"}}
    never_read = {"type": "queue-operation", "operation": "enqueue", "timestamp": at("12:01:30"), "content": "THIRD"}
    transcript = tmp_path / "session.jsonl"
    records = [agent_writes("FIRST", "12:00:00"), agent_writes("FOURTH", "12:02:00"), typed, never_read]
    transcript.write_text("".join(json.dumps(record) + "\n" for record in records))
    listed = [(datetime.fromisoformat(moment), turn.text) for moment, turn in list_turns_by_time(read_session_dialog(transcript))]
    minutes = {"FIRST": (0, 0), "SECOND": (1, 0), "THIRD": (1, 30), "FOURTH": (2, 0)}
    assert listed == [(datetime(2026, 12, 26, 12, *clock, tzinfo=UTC), text) for text, clock in minutes.items()]
