"""Tests of doc_header_sweep against section 3 of docs_system__contract. runner is a fake Drive that keeps what is written to it."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from nn.pinfo.docs_system.doc_header_sweep.doc_header_sweep__cli import run_doc_header_sweep_cli
from nn.pinfo.docs_system.docs_export.docs_export import DocsExportError

GOOGLE_DOC = "application/vnd.google-apps.document"
ROSTER = "| Agent | Area | Live? |\n| --- | --- | --- |\n| nn-leader | All | yes |\n| tools_manager | Tools | yes |\n| pinfo_manager | Pinfo system | no |\n"
START = datetime(2026, 12, 20, 20, 0, tzinfo=UTC)
LAST_EDIT = ("--apply", "--field", "last_edit")
BOTH = (*LAST_EDIT, "--field", "owner")
NEW_DOCS = ("--apply", "--field", "owner", "--check_new_docs")
SETTLED = timedelta(minutes=30)
DAY = timedelta(days=1)
NO_PROBLEMS: dict[str, Any] = {"checked": 0, "waiting": 0, "problems": []}


def tag(time: datetime) -> str:
    return time.strftime("%Y-%m-%dT%H:%MZ")


def page(
    owner: str = "tools_manager", edited: str = "2026-12-20T20:00Z", text: str = "Text.", mode: str = "#edit", parent: str = "tools__AA", more: str = ""
) -> str:
    link = f"[{parent}](https://docs.google.com/document/d/id-{parent}/edit)"
    return f"Parent: {link} · Owner: {owner} · Status: #raw · {mode} · #last_edit: {edited}{more}\n\n---\n\n{text}\n"


def in_drive(
    owner: str | None = None, chosen: bool = False, approval: dict[str, Any] | None = None, full_review: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The drive_values of a doc in the folder's list."""
    return {"owner": owner, "owner_is_chosen": chosen, "last_full_review": full_review, "user_approval": approval}


class Drive:
    """Docs by title. A doc's ID is id-TITLE. with_suggestions holds texts, also of tabs by ID, with pending suggestions accepted."""

    def __init__(self) -> None:
        self.texts: dict[str, str] = {}
        self.folders: dict[str, str] = {}
        self.modified: dict[str, datetime] = {}
        self.with_suggestions: dict[str, str] = {}
        self.write_mode: dict[str, str] = {}
        self.failures: dict[tuple[str, str], list[str]] = {}
        self.dry_run_answers: dict[str, dict[str, Any]] = {}  # replaces fields of what a dry run prints
        self.write_moves_the_time = True  # False: Drive's list still shows the time from before the write
        self.write_lands_but_fails = False
        self.list_lags: dict[str, datetime] = {}  # the old times that the folder's list still shows
        self.drive_values: dict[str, dict[str, Any] | None] = {}  # by title; for a doc that isn't here, Drive has no values
        self.hidden: set[str] = set()  # docs that the folder's list doesn't show at the moment
        self.just_before: dict[tuple[str, str], Callable[[], Any]] = {}  # what the user does before the next such call, by its name and doc
        self.just_after: dict[tuple[str, str], Callable[[], Any]] = {}
        self.other_tabs: dict[str, dict[str, str]] = {}  # the text of each tab after the first, by doc and tab ID
        self.when_called: Callable[[], None] = lambda: None
        self.calls: list[tuple[str, str]] = []
        self.add("NN__AA", page("nn-leader", parent="NN__AA"), "")
        self.add("agents_roster", page("nn-leader", parent="NN__AA", text=ROSTER), "")
        self.add("tools__AA", page(parent="NN__AA"), "tools")
        self.add("a__HLD", page())

    def add(self, title: str, text: str, folder: str = "tools/docs") -> None:
        self.texts[title], self.folders[title], self.modified[title] = text, folder, START

    def edit(self, title: str, text: str, after: timedelta = timedelta(days=1)) -> datetime:
        self.texts[title], self.modified[title] = text, START + after
        return self.modified[title]

    def __call__(self, arguments: list[str]) -> dict[str, Any]:
        self.when_called()
        call = (arguments[0], arguments[1].removeprefix("id-"))
        self.just_before.pop(call, lambda: None)()
        answer = self._answer(arguments)
        self.just_after.pop(call, lambda: None)()
        return answer

    def _answer(self, arguments: list[str]) -> dict[str, Any]:
        if arguments[0] == "list-folder":
            self._fail_if_told("list-folder", "")
            assert "--drive_values" in arguments, "without it, the list doesn't show the owners and approvals that Drive holds"
            stamp = {title: time.isoformat().replace("+00:00", "Z") for title, time in {**self.modified, **self.list_lags}.items()}
            return {
                "files": [
                    {"id": f"id-{title}", "name": title, "mimeType": GOOGLE_DOC, "folder": folder, "modifiedTime": stamp[title]}
                    | {"drive_values": self.drive_values.get(title, in_drive())}
                    for title, folder in self.folders.items()
                    if title not in self.hidden
                ]
                + [{"id": "id-sheet", "name": "sheet", "mimeType": "application/vnd.google-apps.spreadsheet", "folder": "tools", "modifiedTime": tag(START)}]
            }
        title = arguments[1].removeprefix("id-")
        if arguments[0] == "probe-doc":
            self._fail_if_told("probe", title)
            if title not in self.texts:
                raise DocsExportError("nn-gdocs exited 1: no such doc")
            return {"document_id": arguments[1], "name": title, "modified_time": self.modified[title].isoformat().replace("+00:00", "Z")}
        if arguments[0] in ("read", "export"):
            self.calls.append(("get", title))
            self._fail_if_told("get", title)
            pending = self.with_suggestions.get(title, self.texts[title])
            assert arguments[0] == "export" or "--link_addresses" in arguments, "without it, a read shows links to NN docs without their addresses"
            if arguments[0] == "export":
                other_tabs = self.other_tabs.get(title, {})
                if "--tab" in arguments:
                    tab = arguments[arguments.index("--tab") + 1]
                    self._fail_if_told("tab", tab)
                    markdown = self.with_suggestions.get(tab, other_tabs[tab]) if "apply" in arguments else other_tabs[tab]
                    return {"export_mode": "x", "markdown": markdown, "applied_suggestion_ids": [], "skipped_tabs": []}
                skipped = [{"tab_id": tab, "title": f"Title of {tab}"} for tab in other_tabs]
                markdown = pending if "apply" in arguments else self.texts[title]
                return {"export_mode": "x", "markdown": markdown, "applied_suggestion_ids": [], "skipped_tabs": skipped}
            text = self.texts[title] if pending == self.texts[title] else "[+SUGGESTED_INS:x]" + self.texts[title]
            header, line, _ = text.partition("\n---\n")
            return {"title": title, "text": text, "header_before_first_hr": header if line else "", "links": [], "suggestions": [], "comments": []}
        assert arguments[0] == "doc_change_list_apply"
        command = "dry run" if "--dry-run" in arguments else "write"
        self.calls.append((command, title))
        self._fail_if_told(command, title)
        assert command == "dry run" or self.write_mode.get(title, "EDIT") == "EDIT", "it wrote a suggestion"
        lines = []
        text = self.texts[title]
        stamp = "skipped_header_only"
        for change in json.loads(Path(arguments[arguments.index("--changes") + 1]).read_text(encoding="utf-8")):
            assert change["op"] == "replace" and change["occurrence"] == 1
            before, _, after = text.partition(change["find"])
            assert before != text
            text = before + change["text"] + after
            lines.append({"paragraph": before.rpartition("\n")[2] + (change["text"] + after).partition("\n")[0]})
            if "last" in change["find"]:
                stamp = "skipped_overlap"
        if command == "write":
            self.texts[title] = text
            if self.write_moves_the_time:
                self.modified[title] += timedelta(hours=1)
            if self.write_lands_but_fails:
                raise DocsExportError("nn-gdocs ran past 120 seconds")
        answer = {"write_mode": self.write_mode.get(title, "EDIT"), "changes": lines, "last_edit": {"action": stamp}}
        return {**answer, **self.dry_run_answers.get(title, {})} if command == "dry run" else answer

    def _fail_if_told(self, command: str, title: str) -> None:
        if self.failures.get((command, title)):
            raise DocsExportError(self.failures[command, title].pop(0))

    def called(self, command: str) -> list[str]:
        return [title for name, title in self.calls if name == command]


class Sweep:
    """The command, run in this process on a Drive."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys, self.drive = capsys, Drive()
        self.paths = {
            name: tmp_path / f"{name}.json" for name in ("agents_config", "export_config", "settled_owners", "state", "new_docs_state", "created_docs")
        }
        agents = {name: {} for name in ("pinfo_manager", "second_manager", "writer_manager")}
        config = {"folder_id": "F", "agents_roster_id": "id-agents_roster", "scratchpad_id": "id-pad", "agents": agents}
        self.paths["agents_config"].write_text(json.dumps(config))
        export = {"account": "claude", "doc_export_map": {"id-README": "README.md", "id-exported__HLD": "src/nn/tools/docs/exported__HLD.md"}}
        self.paths["export_config"].write_text(json.dumps(export))
        self.paths["settled_owners"].write_text("{}")
        self.waits: list[float] = []
        self.messages: list[str] = []
        self.message_exit = 0
        self.message_failures: dict[str, int | Exception] = {}  # by the agent it goes to
        self.now = START

    @property
    def state(self) -> Path:
        return self.paths["state"]

    def run(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        self.drive.calls.clear()
        self.waits.clear()
        needs = {"state": "--apply", "new_docs_state": "--check_new_docs", "created_docs": "--check_new_docs"}
        used = [name for name in self.paths if name not in needs or needs[name] in arguments]
        options = [part for name in used for part in (f"--{name}", str(self.paths[name]))]
        code = run_doc_header_sweep_cli([*arguments, *options], self.drive, self.waits.append, self._send, now=lambda: self.now)
        captured = self.capsys.readouterr()
        output = json.loads(captured.out)
        if code == 2:
            assert output["output_state"] == "error" and output["reasons"] and captured.err.strip()
        return code, output

    def _send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.messages.append(" ".join([*map(str, command), str(options.get("input", ""))]))
        failure = self.message_failures.get(recipient(self.messages[-1]), self.message_exit)
        if isinstance(failure, Exception):
            raise failure
        return subprocess.CompletedProcess(command, failure, stdout="{}", stderr="")


def recipient(message: str) -> str:
    match = re.search(r"--to[ =](\S+)", message)
    assert match and "send_named_agent_message" in message and re.search(r"--from[ =]doc_header_sweep ", message)
    return match[1]


@pytest.fixture
def sweep(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Sweep:
    return Sweep(tmp_path, capsys)


def titles(entries: list[dict[str, Any]]) -> list[str]:
    assert all(entry["doc_id"] == f"id-{entry['doc']}" for entry in entries)
    return sorted(entry["doc"] for entry in entries)


def add_pinfo(drive: Drive) -> None:
    """A second subsystem, with a live manager, and a live test_manager for tools."""
    roster = drive.texts["agents_roster"].replace("| Pinfo system | no |", "| Pinfo system | yes |")
    drive.texts["agents_roster"] = roster + "| tools_test_manager | Tests of tools | yes |\n"
    drive.add("pinfo__AA", page("pinfo_manager", parent="NN__AA"), "pinfo")


def add_code_review(drive: Drive, *live: str) -> None:
    """A system inside another one whose manager and test_manager are live. The agents in live are live too."""
    agents = ("design_to_main_manager", "design_to_main_test_manager", *live)
    drive.texts["agents_roster"] += "".join(f"| {agent} | Its area | yes |\n" for agent in agents)
    drive.add("design_to_main__AA", page("design_to_main_manager", parent="NN__AA"), "design_to_main")
    drive.add("code_review__AA", page("code_review_system_manager", parent="design_to_main__AA"), "design_to_main/code_review")


def difference(output: dict[str, Any], title: str, field: str) -> dict[str, Any]:
    (entry,) = [entry for entry in output["differences"] if (entry["doc"], entry["field"]) == (title, field)]
    return entry


def differing(output: dict[str, Any]) -> set[tuple[str, str]]:
    return {(entry["doc"], entry["field"]) for entry in output["differences"]}


def fields_that_differ(output: dict[str, Any], title: str = "a__HLD") -> dict[str, str]:
    return {entry["field"]: entry["kind"] for entry in output["differences"] if entry["doc"] == title}


# Which docs, and what a header is (3.1)


def test_docs_that_are_left_out(sweep: Sweep) -> None:
    assert sweep.run()[1]["docs_read"] == 4
    for title, folder in [("old__HLD", "archived/tools"), ("NN Test — x", "tools"), ("trial_x__HLD", "tools"), ("pad", "tools"), ("README", "")]:
        sweep.drive.add(title, "No header.\n", folder)
    code, output = sweep.run()
    assert (code, output["output_state"], output["docs_read"], output["differences"]) == (0, "clean", 4, [])


@pytest.mark.parametrize("title", ["trials__HLD", "x_trial_y__HLD", "NN Tests__HLD"])
def test_a_title_that_is_only_like_a_test_docs_is_covered(sweep: Sweep, title: str) -> None:
    sweep.drive.add(title, "No header.\n")
    assert fields_that_differ(sweep.run()[1], title)


@pytest.mark.parametrize("filler, found", [(6, True), (7, False)])
def test_a_header_has_at_most_8_lines_above_the_line(sweep: Sweep, filler: int, found: bool) -> None:
    first, *rest = page().replace("Owner: tools_manager · ", "").split("\n")
    sweep.drive.add("a__HLD", "\n\n".join([first, *["More."] * filler, "Owner: tools_manager"]) + "\n".join(rest))
    assert ("owner" not in fields_that_differ(sweep.run()[1])) is found


def test_without_a_line_the_header_is_the_first_run_of_header_lines(sweep: Sweep) -> None:
    lines = page().split("\n")[0].replace(" · ", "\n")
    sweep.drive.add("a__HLD", f"A title\n\n{lines}\n\nText.\n\nOwner: nobody\n")
    assert "owner" not in fields_that_differ(sweep.run()[1])


READ_TO_USE = "Read to use: [tools__runbook](https://docs.google.com/document/d/id-tools__runbook/edit)"
READ_TO_CHANGE = "Read to change: [NN__AA](https://docs.google.com/document/d/id-NN__AA/edit)"


@pytest.mark.parametrize(
    "links",
    [
        "Related: [NN__AA](https://docs.google.com/document/d/id-NN__AA/edit)",
        READ_TO_USE,
        READ_TO_CHANGE,
        READ_TO_USE.replace("Read to use:", "**Read to use:**"),
    ],
)
def test_without_a_line_the_fields_below_a_line_of_links_are_found(sweep: Sweep, links: str) -> None:
    parent, fields = page().split("\n")[0].split(" · ", 1)
    sweep.drive.add("a__HLD", f"{parent}\n\n{links}\n\n{fields}\n\nText.\n")
    assert fields_that_differ(sweep.run()[1]) == {}


@pytest.mark.parametrize("above, found", [(8, True), (9, False)])
def test_without_a_line_at_most_8_lines_stand_above_the_header(sweep: Sweep, above: int, found: bool) -> None:
    sweep.drive.add("a__HLD", "x\n\n" * above + page().split("\n")[0] + "\n\nText.\n")
    assert (sweep.run()[0] == 0) is found


TAGS = "#live · #suggest"
SHORT_HEADERS = {  # the doc's text, and which of owner and edit_mode (#suggest) its header has
    "one line": (f"{TAGS}\n\nText.\n", {"edit_mode"}),
    "two lines and dated tags": ("#live\n#suggest · #last_edit: 2026-12-20T20:00Z · #last_full_review: pending\n\nText.\n", {"edit_mode"}),
    "other separators": ("#live, #suggest | #zero_context #stable\n\nText.\n", {"edit_mode"}),
    "hyphens, marks and a backslash": ("**#live** · `#suggest` · <em>#self-readable</em> · #zero\\_context\n\nText.\n", {"edit_mode"}),
    "4 lines above": ("x\n\n" * 4 + f"{TAGS}\n\nText.\n", {"edit_mode"}),
    "5 lines above": ("x\n\n" * 5 + f"{TAGS}\n\nText.\n", set()),
    "only the first run": (f"#live\n\nText.\n\n{TAGS}\n", set()),
    "a field on the 9th line": (f"{TAGS}\n\n" + "x\n\n" * 7 + "Owner: tools_manager\n\nText.\n", {"owner"}),
    "a field on the 10th line": (f"{TAGS}\n\n" + "x\n\n" * 8 + "Owner: tools_manager\n\nText.\n", {"edit_mode"}),
    "words after the tags": (f"{TAGS} are the tags of a live page.\n\nText.\n", set()),
    "words before the tags": (f"Use {TAGS}\n\nText.\n", set()),
    "a tag that isn't one": (f"{TAGS} · #lively\n\nText.\n", set()),
    "above a field": (f"{TAGS}\nOwner: tools_manager\n\nText.\n", {"owner", "edit_mode"}),
    "between fields": (f"{page().partition(' · ')[0]}\n{TAGS}\nOwner: tools_manager\n\nText.\n", {"owner", "edit_mode"}),
    "below a field": (f"Owner: tools_manager\n{TAGS}\n\nText.\n", {"owner", "edit_mode"}),
    "a mention below a field": (f"Owner: tools_manager\nUse {TAGS}\n\nText.\n", {"owner"}),
}


@pytest.mark.parametrize("text, has", SHORT_HEADERS.values(), ids=SHORT_HEADERS.keys())
def test_lines_of_only_tags_are_a_header_or_part_of_one(sweep: Sweep, text: str, has: set[str]) -> None:
    sweep.drive.add("a__HLD", text)
    assert {"owner", "edit_mode"} - set(fields_that_differ(sweep.run()[1])) == has


@pytest.mark.parametrize("around", ["**{}**", "*{}*", "`{}`", "<strong>{}</strong>", "<em>{}</em>"])
def test_marks_make_no_difference_to_a_header_line(sweep: Sweep, around: str) -> None:
    header, rest = page().split("\n", 1)
    for name in ("Parent:", "Owner:", "Status:", "tools_manager", "#raw"):
        header = header.replace(name, around.format(name))
    sweep.drive.add("a__HLD", f"{header}\n{rest}")
    assert sweep.run()[0] == 0


def test_a_doc_with_no_header_lacks_every_field_that_must_be_there(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", "Only text.\n")
    assert set(fields_that_differ(sweep.run()[1])) == {"parent", "owner", "status", "edit_mode"}


# The report (3.2)


def test_the_report_describes_each_difference_and_changes_nothing(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page("tools-manager").replace("#last_edit", "#last-edit"))
    before = dict(sweep.drive.texts)
    code, output = sweep.run()
    assert (code, output["output_state"], output["changed"]) == (1, "differences_found", False)
    owner, spelling = sorted(output["differences"], key=lambda entry: entry["field"])
    assert (owner["field"], owner["doc"], owner["doc_id"], owner["folder"]) == ("owner", "a__HLD", "id-a__HLD", "tools/docs")
    assert (owner["kind"], owner["now"], owner["should_be"], owner["suggestion_pending"]) == ("fix", "tools-manager", "tools_manager", False)
    assert (spelling["field"], spelling["kind"], spelling["should_be"]) == ("tag_spelling", "fix", "#last_edit")
    assert output["counts"] == {"owner: fix": 1, "tag_spelling: fix": 1}
    assert sweep.drive.texts == before and not sweep.drive.called("dry run") and not sweep.drive.called("write")


def test_field_limits_the_report_and_may_be_repeated(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", "Only text.\n")
    assert set(fields_that_differ(sweep.run("--field", "status")[1])) == {"status"}
    assert set(fields_that_differ(sweep.run("--field", "status", "--field", "owner")[1])) == {"status", "owner"}
    assert sweep.run("--field", "tag_spelling")[0] == 0


@pytest.mark.parametrize(
    "title, change, field, kind",
    [
        ("exported__HLD", ("", ""), "exports_to", "fix"),
        ("exported__HLD", (" · Status", " · Exports To: src/nn/other.md · Status"), "exports_to", "fix"),
        ("a__HLD", (" · Status", " · Exports To: src/nn/other.md · Status"), "exports_to", "decide"),
        ("a__HLD", ("Status: #raw · ", ""), "status", "missing"),
        ("a__HLD", (" · #edit", ""), "edit_mode", "missing"),
        ("a__HLD", ("#raw", "#live"), "last_user_approval", "missing"),
        ("a__HLD", ("#raw", "#aspirational"), "last_user_approval", "missing"),
        ("a__HLD", ("#raw", "#live · #last_user_approval: pending"), "last_user_approval", "missing"),
    ],
)
def test_one_wrong_field_is_the_only_difference(sweep: Sweep, title: str, change: tuple[str, str], field: str, kind: str) -> None:
    sweep.drive.add(title, page().replace(*change))
    _, output = sweep.run()
    assert fields_that_differ(output, title) == {field: kind}
    if title == "exported__HLD":
        assert output["differences"][0]["should_be"] == "src/nn/tools/docs/exported__HLD.md"


@pytest.mark.parametrize("change", [("#edit", "#suggest"), ("#raw", "#live · #last_user_approval: 2026-12-24"), ("#raw", "#placeholder")])
def test_a_header_that_is_right_gives_no_difference(sweep: Sweep, change: tuple[str, str]) -> None:
    sweep.drive.add("a__HLD", page().replace(*change))
    sweep.drive.add("exported__HLD", page(more=" · Exports To: src/nn/tools/docs/exported__HLD.md"))
    assert sweep.run()[1]["differences"] == []


def test_an_agent_that_is_live_only_in_a_pending_suggestion_counts_as_live(sweep: Sweep) -> None:
    sweep.drive.add("pinfo__AA", page("pinfo_manager", parent="NN__AA"), "pinfo")
    assert fields_that_differ(sweep.run()[1], "pinfo__AA") == {"owner": "decide"}
    roster = sweep.drive.texts["agents_roster"]
    sweep.drive.with_suggestions["agents_roster"] = roster.replace("| Pinfo system | no |", "| Pinfo system | yes |")
    assert sweep.run()[0] == 0


# The report: parent


def test_the_parent_is_the_page_of_the_nearest_subsystem_folder(sweep: Sweep) -> None:
    add_pinfo(sweep.drive)
    for title, folder, parent in [
        ("naming__AA", "pinfo/naming", "pinfo__AA"),
        ("right__HLD", "pinfo/naming/docs", "naming__AA"),
        ("wrong__HLD", "pinfo/naming/docs", "pinfo__AA"),
        ("deep__HLD", "pinfo/naming/vetting/docs", "naming__AA"),
        ("inside__HLD", "pinfo/naming/vetting/docs", "deep__HLD"),
        ("in_tests__list", "pinfo/naming/tests", "pinfo__AA"),
        ("page_above__AA", "pinfo/naming/page_above", "pinfo__AA"),
    ]:
        sweep.drive.add(title, page("pinfo_manager", parent=parent), folder)
    sweep.drive.add("none__HLD", page("pinfo_manager").partition(" · ")[2], "pinfo/docs")
    code, output = sweep.run("--field", "parent")
    found = {entry["doc"]: (entry["kind"], entry["should_be"]) for entry in output["differences"]}
    naming = ("fix", "naming__AA")
    assert (code, found) == (1, {"wrong__HLD": naming, "in_tests__list": naming, "page_above__AA": naming, "none__HLD": ("fix", "pinfo__AA")})


def test_an_escaped_underscore_in_the_parents_name_is_the_same_name(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page().replace("[tools__AA]", "[tools\\_\\_AA]").replace("tools_manager", "tools\\_manager"))
    assert sweep.run()[0] == 0


def test_a_subsystems_page_may_be_in_its_docs_folder(sweep: Sweep) -> None:
    add_pinfo(sweep.drive)
    sweep.drive.add("naming__AA", page("pinfo_manager", parent="pinfo__AA"), "pinfo/naming/docs")
    sweep.drive.add("rules__HLD", page("pinfo_manager", parent="naming__AA"), "pinfo/naming/docs")
    sweep.drive.add("vet__HLD", page("pinfo_manager", parent="rules__HLD"), "pinfo/naming/vetting")
    assert sweep.run()[1]["differences"] == []


def test_of_two_pages_the_one_named_after_the_folder_counts_and_the_other_is_accepted(sweep: Sweep) -> None:
    sweep.drive.add("writing__AA", page(), "tools")
    sweep.drive.add("steps__runbook", page(parent="writing__AA"), "tools")
    code, output = sweep.run()
    assert (code, output["folders_with_no_main_page"]) == (0, {})


def test_of_two_pages_the_one_whose_name_starts_with_the_folders_counts(sweep: Sweep) -> None:
    main = "pinfo_prose_information__AA"
    add_pinfo(sweep.drive)
    del sweep.drive.texts["pinfo__AA"], sweep.drive.folders["pinfo__AA"]
    sweep.drive.add(main, page("pinfo_manager", parent="NN__AA"), "pinfo")
    sweep.drive.add("naming__AA", page("pinfo_manager", parent=main), "pinfo")
    sweep.drive.add("right__HLD", page("pinfo_manager", parent=main), "pinfo/docs")
    sweep.drive.add("wrong__HLD", page("pinfo_manager", parent="NN__AA"), "pinfo/docs")
    _, output = sweep.run("--field", "parent")
    found = {entry["doc"]: (entry["kind"], entry["should_be"]) for entry in output["differences"]}
    assert (found, output["folders_with_no_main_page"]) == ({"wrong__HLD": ("fix", main)}, {})


@pytest.mark.parametrize(
    "pages, main",
    [
        (("naming__AA", "naming_rules__AA"), "naming__AA"),
        (("a__AA", "naming_rules__AA"), "naming_rules__AA"),
        (("a__AA", "namings__AA"), None),
        (("a__AA", "my_naming__AA"), None),
        (("naming_a__AA", "naming_b__AA"), None),
    ],
)
def test_which_of_two_pages_is_named_after_the_folder(sweep: Sweep, pages: tuple[str, str], main: str | None) -> None:
    add_pinfo(sweep.drive)
    for title in pages:
        sweep.drive.add(title, page("pinfo_manager", parent="pinfo__AA"), "pinfo/naming")
    sweep.drive.add("b__HLD", page("pinfo_manager", parent="pinfo__AA"), "pinfo/naming")
    _, output = sweep.run("--field", "parent")
    entry = difference(output, "b__HLD", "parent")
    assert (entry["kind"], entry.get("should_be")) == (("fix", main) if main else ("decide", None))
    listed = {folder: sorted(titles) for folder, titles in output["folders_with_no_main_page"].items()}
    assert listed == ({} if main else {"pinfo/naming": sorted(pages)})


def test_two_pages_and_none_named_after_the_folder_is_to_be_decided(sweep: Sweep) -> None:
    add_pinfo(sweep.drive)
    for title, parent in [("one__AA", "pinfo__AA"), ("two__AA", "pinfo__AA"), ("b__HLD", "pinfo__AA")]:
        sweep.drive.add(title, page("pinfo_manager", parent=parent), "pinfo/mixed")
    _, output = sweep.run("--field", "parent")
    entry = difference(output, "b__HLD", "parent")
    assert (entry["kind"], entry["best_guess"]) == ("decide", "")
    assert {folder: sorted(pages) for folder, pages in output["folders_with_no_main_page"].items()} == {"pinfo/mixed": ["one__AA", "two__AA"]}


def test_a_parent_inside_the_docs_own_subsystem_is_accepted_even_if_that_has_no_page(sweep: Sweep) -> None:
    sweep.drive.add("gizmo__HLD", page("nn-leader", parent="NN__AA"), "gizmo")
    sweep.drive.add("details__HLD", page("nn-leader", parent="gizmo__HLD"), "gizmo/docs")
    sweep.drive.add("other__HLD", page("nn-leader", parent="agents_roster"), "gizmo/docs")
    assert differing(sweep.run("--field", "parent")[1]) == {("other__HLD", "parent")}


def test_a_subsystems_own_page_cannot_have_a_parent_inside_the_subsystem(sweep: Sweep) -> None:
    sweep.drive.add("tools__AA", page(parent="a__HLD"), "tools")
    entry = difference(sweep.run()[1], "tools__AA", "parent")
    assert (entry["kind"], entry["should_be"]) == ("fix", "NN__AA")


@pytest.mark.parametrize("folder", ["", "agents", "agents/docs", "agents/tools_manager", "temp", "temp/docs", "temp/moved/deeper"])
def test_in_a_folder_of_no_subsystem_any_parent_is_accepted_but_not_none(sweep: Sweep, folder: str) -> None:
    sweep.drive.add("b__list", page("nn-leader", parent="tools__AA"), folder)
    assert sweep.run("--field", "parent")[0] == 0
    sweep.drive.add("b__list", page("nn-leader").partition(" · ")[2], folder)
    entry = difference(sweep.run("--field", "parent")[1], "b__list", "parent")
    assert (entry["kind"], entry["best_guess"]) == ("decide", "NN__AA")


@pytest.mark.parametrize("folder, right", [("tools/temp", "tools__AA"), ("temporary", "NN__AA")])
def test_only_the_top_temp_folder_belongs_to_no_subsystem(sweep: Sweep, folder: str, right: str) -> None:
    sweep.drive.add("b__list", page("nn-leader", parent="agents_roster"), folder)
    entry = difference(sweep.run("--field", "parent")[1], "b__list", "parent")
    assert (entry["kind"], entry["should_be"]) == ("fix", right)


def test_a_second_page_in_the_top_folder_does_not_hide_the_first(sweep: Sweep) -> None:
    sweep.drive.add("other__AA", page("nn-leader", parent="NN__AA"), "")
    assert sweep.run()[0] == 0


@pytest.mark.parametrize("title", ["x__prompt", "x_skill__instructions"])
def test_the_other_parent_of_a_prompt_or_of_instructions_for_no_agent_is_to_be_decided(sweep: Sweep, title: str) -> None:
    sweep.drive.add("right__prompt", page())
    sweep.drive.add("right__instructions", page())
    sweep.drive.add(title, page(parent="agents_roster"))
    output = sweep.run()[1]
    assert differing(output) == {(title, "parent")}
    entry = difference(output, title, "parent")
    assert (entry["kind"], entry["best_guess"]) == ("decide", "agents_roster")


@pytest.mark.parametrize("title", ["b__HLD", "b__prompt"])
@pytest.mark.parametrize(
    "parent",
    [
        "Parent: tools__AA",
        "Parent: [b](https://docs.google.com/document/d/id-{title}/edit)",
        "Parent: [tools__AA](https://example.com/?u=https://docs.google.com/document/d/id-tools__AA/edit)",
    ],
)
def test_a_parent_that_does_not_lead_to_another_nn_doc_is_a_fix(sweep: Sweep, title: str, parent: str) -> None:
    sweep.drive.add(title, " · ".join([parent.format(title=title), page().partition(" · ")[2]]))
    entry = difference(sweep.run()[1], title, "parent")
    assert (entry["kind"], entry["should_be"]) == ("fix", "tools__AA")


@pytest.mark.parametrize("kind, owner", [("handoff", "tools_manager"), ("instructions", "nn-leader")])
def test_an_agents_own_doc_may_name_the_roster_in_plain_text(sweep: Sweep, kind: str, owner: str) -> None:
    sweep.drive.add(f"tools_manager__{kind}", "Parent: agents_roster · " + page(owner).partition(" · ")[2], "agents/tools_manager")
    assert sweep.run()[0] == 0


@pytest.mark.parametrize("parent, right", [("", True), ("Parent: [NN__AA](https://docs.google.com/document/d/id-NN__AA/edit) · ", False)])
def test_the_last_link_in_index_is_the_parent_only_if_there_is_no_parent(sweep: Sweep, parent: str, right: bool) -> None:
    links = [f"[{title}](https://docs.google.com/document/d/id-{title}/edit)" for title in ("NN__AA", "tools__AA")]
    sweep.drive.add("a__HLD", f"Index: {' › '.join(links)} · {parent}{page().partition(' · ')[2]}")
    assert (sweep.run()[0] == 0) is right


def test_a_parent_through_a_google_redirect_is_accepted(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page().replace("](", "](https://www.google.com/url?q=", 1))
    assert sweep.run()[0] == 0


@pytest.mark.parametrize("kind, owner", [("handoff", "tools_manager"), ("instructions", "nn-leader")])
@pytest.mark.parametrize("address", ["https://docs.google.com/document/d/id-tools__AA/edit", "https://example.com/"])
def test_a_link_that_is_only_labelled_as_the_roster_is_a_fix(sweep: Sweep, kind: str, owner: str, address: str) -> None:
    title = f"tools_manager__{kind}"
    sweep.drive.add(title, f"Parent: [agents_roster]({address}) · " + page(owner).partition(" · ")[2], "agents/tools_manager")
    entry = difference(sweep.run()[1], title, "parent")
    assert (entry["kind"], entry["should_be"]) == ("fix", "agents_roster")


def test_an_agents_own_docs_belong_under_the_roster(sweep: Sweep) -> None:
    add_pinfo(sweep.drive)
    no_status = ("Status: #raw · ", "")
    sweep.drive.add("tools-manager__handoff", page(parent="agents_roster").replace(*no_status), "agents/tools_manager")
    sweep.drive.add("tools_manager__instructions", page("nn-leader", parent="agents_roster"), "tools/docs")
    wrong = "pinfo_manager__handoff"
    sweep.drive.add(wrong, page("nn-leader", parent="NN__AA").replace(*no_status), "")
    output = sweep.run()[1]
    assert differing(output) == {(wrong, "parent"), (wrong, "owner")}
    assert difference(output, wrong, "parent")["should_be"] == "agents_roster"
    owner = difference(output, wrong, "owner")
    assert (owner["kind"], owner["best_guess"]) == ("decide", "pinfo_manager")


SETTLED_DOC = "tools_manager__instructions"
OLD_SPELLING = "tools-manager__instructions"  # the same agent, but not the same title


@pytest.mark.parametrize(
    "title, settled, right, wrong, kind",
    [
        (SETTLED_DOC, SETTLED_DOC, "tools__AA", "agents_roster", "decide"),
        (SETTLED_DOC, OLD_SPELLING, "agents_roster", "tools__AA", "fix"),
        (OLD_SPELLING, SETTLED_DOC, "agents_roster", "tools__AA", "fix"),
        ("tools_manager__handoff", "tools_manager__handoff", "agents_roster", "tools__AA", "fix"),
    ],
)
def test_an_instructions_doc_is_not_an_agents_if_the_settled_owners_file_has_its_exact_title(
    sweep: Sweep, title: str, settled: str, right: str, wrong: str, kind: str
) -> None:
    sweep.paths["settled_owners"].write_text(json.dumps({settled: {"owner": "tools_manager"}}))
    sweep.drive.add(title, page(parent=right))
    assert sweep.run("--field", "parent")[0] == 0
    sweep.drive.add(title, page(parent=wrong))
    entry = difference(sweep.run("--field", "parent")[1], title, "parent")
    assert (entry["kind"], entry["should_be" if kind == "fix" else "best_guess"]) == (kind, right if kind == "fix" else wrong)


def test_a_settled_instructions_doc_has_the_settled_owner_and_may_not_name_the_roster_in_plain_text(sweep: Sweep) -> None:
    sweep.paths["settled_owners"].write_text(json.dumps({SETTLED_DOC: {"owner": "tools_manager"}}))
    sweep.drive.add(SETTLED_DOC, "Parent: agents_roster · " + page("nn-leader").partition(" · ")[2])
    output = sweep.run()[1]
    assert differing(output) == {(SETTLED_DOC, "parent"), (SETTLED_DOC, "owner")}
    for field, value in (("parent", "tools__AA"), ("owner", "tools_manager")):
        entry = difference(output, SETTLED_DOC, field)
        assert (entry["kind"], entry["should_be"]) == ("fix", value)


# The report: owner


@pytest.mark.parametrize(
    "title, folder, owner, kind, value, why",
    [
        ("b__HLD", "tools/docs", "tools-manager", "fix", "tools_manager", ""),
        ("b__HLD", "tools/docs", "old-manager", "decide", "tools_manager", "is not a live agent"),
        ("b__HLD", "tools/docs", "nn-leader", "decide", "tools_manager", ""),
        ("b__HLD", "tools/docs", "pinfo_manager", "decide", "pinfo_manager", "its folder says tools_manager"),
        ("b__HLD", "tools/docs", "", "decide", "tools_manager", ""),
        ("b__HLD", "PINFO/naming", "naming_manager", "decide", "pinfo_manager", "naming_manager is not a live agent"),
        ("b__HLD", "pinfo/naming", "naming_manager", "decide", "pinfo_manager", "naming_manager is not a live agent"),
        ("b__AA", "tools", "pinfo_manager", "decide", "tools_manager", "its folder says tools_manager"),
        ("b__HLD", "common/docs", "pinfo_manager", "decide", "pinfo_manager", "its folder says nn-leader"),
        ("b__HLD", "common/docs", "old-manager", "decide", "nn-leader", "is not a live agent"),
        ("b__HLD", "agents", "pinfo-manager", "fix", "pinfo_manager", ""),
        ("b__HLD", "agents", "old-manager", "decide", "", "is not a live agent"),
        ("b__test_plan", "tools/docs", "tools_manager", "decide", "tools_manager", "its folder says tools_test_manager"),
        ("tools_manager__instructions", "agents/tools_manager", "tools_manager", "decide", "nn-leader", ""),
        ("tools_manager__handoff", "agents/tools_manager", "pinfo_manager", "decide", "tools_manager", ""),
        ("tools_manager__instructions", "tools/docs", "tools_manager", "decide", "nn-leader", ""),
        ("tools_manager__handoff", "pinfo/docs", "pinfo_manager", "decide", "tools_manager", ""),
    ],
)
def test_an_owner_that_differs(sweep: Sweep, title: str, folder: str, owner: str, kind: str, value: str, why: str) -> None:
    add_pinfo(sweep.drive)
    sweep.drive.add(title, page(owner), folder)
    entry = difference(sweep.run("--field", "owner")[1], title, "owner")
    assert entry["kind"] == kind and why in entry.get("why", "")
    assert entry["should_be" if kind == "fix" else "best_guess"] == value


@pytest.mark.parametrize(
    "title, folder, owner", [("b__test_plan", "tools/docs", "tools_test_manager"), ("b__HLD", "common", "nn-leader"), ("b__HLD", "agents", "pinfo_manager")]
)
def test_an_owner_that_is_right(sweep: Sweep, title: str, folder: str, owner: str) -> None:
    add_pinfo(sweep.drive)
    sweep.drive.add(title, page(owner), folder)
    assert sweep.run("--field", "owner")[0] == 0


def test_a_test_plan_is_the_managers_when_no_test_manager_is_live(sweep: Sweep) -> None:
    sweep.drive.add("b__test_plan", page("tools_manager"))
    assert sweep.run("--field", "owner")[0] == 0


def test_an_agent_owns_the_folder_whose_name_has_system_where_its_own_has_none(sweep: Sweep) -> None:
    """docs_manager and docs_test_manager own pinfo/docs_system, and not pinfo_manager, whose folder is above it."""
    add_pinfo(sweep.drive)
    sweep.drive.texts["agents_roster"] += "| docs_manager | Its area | yes |\n| docs_test_manager | Its area | yes |\n"
    sweep.drive.add("b__HLD", page("docs_manager"), "pinfo/docs_system/docs")
    sweep.drive.add("b__test_plan", page("docs_test_manager"), "pinfo/docs_system/docs")
    assert sweep.run("--field", "owner")[1]["differences"] == []
    sweep.drive.add("c__HLD", page("pinfo_manager"), "pinfo/docs_system")
    assert difference(sweep.run("--field", "owner")[1], "c__HLD", "owner")["best_guess"] == "pinfo_manager"


def test_an_agent_named_after_the_system_owns_its_folder_and_not_the_agent_of_the_folder_above(sweep: Sweep) -> None:
    add_code_review(sweep.drive, "code_review_system_manager", "code_review_system_test_manager")
    docs = {"b__HLD": "code_review_system_manager", "b__test_plan": "code_review_system_test_manager"}
    for title, owner in docs.items():
        sweep.drive.add(title, page(owner), "design_to_main/code_review/docs")
    sweep.drive.add("c__HLD", page("design_to_main_manager"), "design_to_main/docs")
    sweep.drive.add("c__test_plan", page("design_to_main_test_manager"), "design_to_main/docs")
    code, output = sweep.run("--field", "owner")
    assert (code, output["differences"]) == (0, [])
    for title, owner in docs.items():
        sweep.drive.add(title, page("design_to_main_manager"), "design_to_main/code_review/docs")
    sweep.drive.add("code_review__AA", page("design_to_main_manager"), "design_to_main/code_review")
    output = sweep.run("--field", "owner")[1]
    for title, owner in {**docs, "code_review__AA": "code_review_system_manager"}.items():
        entry = difference(output, title, "owner")
        assert entry["kind"] == "decide" and f"its folder says {owner}" in entry["why"]
    assert difference(output, "code_review__AA", "owner")["best_guess"] == "code_review_system_manager"


def test_the_manager_with_the_ordinary_name_comes_first_but_after_a_test_manager_for_a_test_plan(sweep: Sweep) -> None:
    add_code_review(sweep.drive, "code_review_system_manager", "code_review_manager", "code_review_system_test_manager")
    sweep.drive.add("code_review__AA", page("code_review_manager", parent="design_to_main__AA"), "design_to_main/code_review")
    sweep.drive.add("b__test_plan", page("code_review_system_test_manager"), "design_to_main/code_review/docs")
    code, output = sweep.run("--field", "owner")
    assert (code, output["differences"]) == (0, [])


@pytest.mark.parametrize(
    "folder, live, owner",
    [
        ("test_systems", ["test_systems_test_manager", "test_systems_tester", "test_systems_manager"], "test_systems_test_manager"),
        ("test_systems", ["test_systems_tester", "test_systems_manager"], "test_systems_manager"),
        ("code_review", ["code_review_system_test_manager", "code_review_manager"], "code_review_system_test_manager"),
        ("code_review", ["code_review_test_manager", "code_review_system_manager"], "code_review_test_manager"),
        ("code_review", ["code_review_system_tester", "code_review_system_manager"], "code_review_system_manager"),
        ("code_review", ["code_review_system_tester"], "design_to_main_test_manager"),
    ],
)
def test_a_test_plan_belongs_to_the_test_manager_then_the_manager_and_never_first_to_a_tester(sweep: Sweep, folder: str, live: list[str], owner: str) -> None:
    add_code_review(sweep.drive, *live)
    sweep.drive.add("b__test_plan", page(owner), f"design_to_main/{folder}/docs")
    assert "b__test_plan" not in {title for title, _ in differing(sweep.run("--field", "owner")[1])}
    for other in {*live, "design_to_main_test_manager", "design_to_main_manager"} - {owner}:
        sweep.drive.add("b__test_plan", page(other), f"design_to_main/{folder}/docs")
        entry = difference(sweep.run("--field", "owner")[1], "b__test_plan", "owner")
        assert entry["kind"] == "decide" and f"its folder says {owner}" in entry["why"], other


def test_a_test_manager_owns_only_the_test_plan(sweep: Sweep) -> None:
    add_code_review(sweep.drive, "test_systems_test_manager", "test_systems_manager")
    sweep.drive.add("b__HLD", page("test_systems_manager"), "design_to_main/test_systems/docs")
    assert "b__HLD" not in {title for title, _ in differing(sweep.run("--field", "owner")[1])}
    sweep.drive.add("b__HLD", page("test_systems_test_manager"), "design_to_main/test_systems/docs")
    assert "its folder says test_systems_manager" in difference(sweep.run("--field", "owner")[1], "b__HLD", "owner")["why"]


def add_guides(drive: Drive, **areas: str) -> None:
    """The folder tools/guides, whose main page is guides__AA, and these live agents with their areas in the roster."""
    drive.texts["agents_roster"] += "".join(f"| {agent} | {area} | yes |\n" for agent, area in areas.items())
    drive.add("guides__AA", page("docs_manager"), "tools/guides")


@pytest.mark.parametrize(
    "areas, title, owner",
    [
        ({"docs_manager": r"Guides (guides\_\_AA)."}, "b__HLD", "docs_manager"),
        ({"docs_manager": "Guides ([guides__AA](https://docs.google.com/document/d/id-guides__AA/edit))."}, "b__HLD", "docs_manager"),
        ({"docs_manager": "guides__AA", "docs_test_manager": "Tests of guides__AA"}, "b__HLD", "docs_manager"),
        ({"docs_manager": "guides__AA", "docs_test_manager": "Tests"}, "b__test_plan", "docs_test_manager"),
        ({"docs_manager": "guides__AA", "docs_tester": "Tests"}, "b__test_plan", "docs_manager"),
        ({"docs_manager": "guides__AA", "guides_manager": "Guides"}, "b__HLD", "guides_manager"),
        ({"docs_manager": "guides__AA", "other_manager": "Not guides__AA"}, "b__HLD", "tools_manager"),
        ({"docs_manager": "other_guides__AA"}, "b__HLD", "tools_manager"),
    ],
)
def test_a_manager_not_named_after_the_folder_owns_it_if_its_roster_row_names_the_main_page(
    sweep: Sweep, areas: dict[str, str], title: str, owner: str
) -> None:
    add_guides(sweep.drive, **areas)
    sweep.drive.add(title, page(owner, parent="guides__AA"), "tools/guides/docs")
    assert title not in {doc for doc, _ in differing(sweep.run("--field", "owner")[1])}
    sweep.drive.add(title, page("nn-leader", parent="guides__AA"), "tools/guides/docs")
    entry = difference(sweep.run("--field", "owner")[1], title, "owner")
    assert owner in (entry.get("value"), entry.get("best_guess"))


def test_a_settled_owner_wins_over_the_folder(sweep: Sweep) -> None:
    sweep.paths["settled_owners"].write_text('{"a__HLD": {"owner": "agy"}}')
    entry = difference(sweep.run()[1], "a__HLD", "owner")
    assert (entry["kind"], entry["should_be"]) == ("fix", "agy")
    sweep.drive.add("a__HLD", page("agy"))
    assert sweep.run()[0] == 0


def test_a_hyphenated_name_in_the_roster_is_the_same_agent(sweep: Sweep) -> None:
    sweep.drive.texts["agents_roster"] = sweep.drive.texts["agents_roster"].replace("| tools_manager |", "| `tools-manager` |")
    assert sweep.run()[0] == 0


# The owner and the approval that Drive holds


def settle(sweep: Sweep, owner: str) -> None:
    sweep.paths["settled_owners"].write_text(json.dumps({"a__HLD": {"owner": owner}} if owner else {}))


@pytest.mark.parametrize("settled", ["", "nn-leader"])
def test_a_live_owner_set_on_purpose_is_right_and_the_header_keeps_its_own(sweep: Sweep, settled: str) -> None:
    add_pinfo(sweep.drive)
    settle(sweep, settled)
    sweep.drive.add("a__HLD", page("tools-manager"))
    sweep.drive.drive_values["a__HLD"] = in_drive("pinfo_manager", chosen=True)
    assert sweep.run()[1]["differences"] == []
    for first_run in (True, False):  # the second run checks the owner from the record
        code, output = sweep.run(*BOTH)
        assert (code, output["written"], output["docs_read"] > 0) == (0, [], first_run)
    assert sweep.drive.texts["a__HLD"] == page("tools-manager")
    sweep.drive.drive_values["a__HLD"] = in_drive()
    assert titles(sweep.run(*BOTH)[1]["written"]) == ["a__HLD"]
    assert sweep.drive.texts["a__HLD"] == page(settled or "tools_manager")


@pytest.mark.parametrize("settled", ["", "tools_manager"])
def test_an_owner_set_on_purpose_that_is_not_live_is_to_be_decided(sweep: Sweep, settled: str) -> None:
    settle(sweep, settled)
    sweep.drive.add("a__HLD", page("tools-manager"))
    sweep.drive.drive_values["a__HLD"] = in_drive("pinfo_manager", chosen=True)
    entry = difference(sweep.run()[1], "a__HLD", "owner")
    assert (entry["kind"], entry["now"]) == ("decide", "pinfo_manager")
    assert "set on purpose" in entry["why"] and "is not a live agent" in entry["why"]
    assert sweep.run(*BOTH)[1]["written"] == []
    assert sweep.drive.texts["a__HLD"] == page("tools-manager")


@pytest.mark.parametrize(
    "values, header, settled, expected, header_afterwards",
    [
        (in_drive("tools_manager"), "nn-leader", "", None, "nn-leader"),
        (in_drive("nn-leader"), "tools_manager", "", ("decide", "nn-leader"), "tools_manager"),
        (in_drive("tools_manager"), "nn-leader", "agy", ("fix", "tools_manager"), "nn-leader"),  # Drive has an owner, so nothing is written
        (in_drive(None), "nn-leader", "agy", ("fix", "nn-leader"), "agy"),
        (in_drive("agy"), "tools_manager", "agy", None, "tools_manager"),
        (in_drive(None), "nn-leader", "", ("decide", "nn-leader"), "nn-leader"),
        (None, "nn-leader", "", ("decide", "nn-leader"), "nn-leader"),
    ],
)
def test_the_owner_in_drive_counts_before_the_one_in_the_header(
    sweep: Sweep, values: dict[str, Any] | None, header: str, settled: str, expected: tuple[str, str] | None, header_afterwards: str
) -> None:
    """expected has the kind of the difference and the owner that it says the doc has now."""
    settle(sweep, settled)
    sweep.drive.add("a__HLD", page(header))
    sweep.drive.drive_values["a__HLD"] = values
    found = [(entry["kind"], entry["now"]) for entry in sweep.run()[1]["differences"]]
    assert found == ([expected] if expected else [])
    for writes in (header_afterwards != header, False):  # the second run checks the owner from the record
        code, output = sweep.run(*BOTH)
        assert (code, titles(output["written"])) == (0, ["a__HLD"] if writes else [])
        assert sweep.drive.texts["a__HLD"] == page(header_afterwards)


@pytest.mark.parametrize("header", ["#live", "#aspirational · #last_user_approval: pending"])
def test_an_approval_in_drive_is_enough(sweep: Sweep, header: str) -> None:
    sweep.drive.add("a__HLD", page().replace("#raw", header))
    approval = {"time": "2026-12-24T10:00Z", "fingerprint": "abc"}
    for values, missing in ((in_drive(approval=approval), {}), (in_drive(), {"last_user_approval": "missing"})):
        sweep.drive.drive_values["a__HLD"] = values
        assert fields_that_differ(sweep.run()[1]) == missing


# The report: other fields, suggestions and failures


def test_a_blank_field_does_not_take_its_value_from_the_next_line(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page().replace("Owner: tools_manager · Status: #raw · ", "Owner:\n\nStatus:\n\n"))
    output = sweep.run()[1]
    assert fields_that_differ(output) == {"owner": "decide", "status": "missing"}
    assert difference(output, "a__HLD", "owner")["now"] == ""


def test_every_tag_with_a_hyphen_is_named_with_its_right_spelling(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page(more=" · #last-full-review: pending · #last-full-review: pending").replace("#last_edit", "#last-edit"))
    entry = difference(sweep.run()[1], "a__HLD", "tag_spelling")
    assert (entry["now"], entry["should_be"]) == ("#last-edit #last-full-review", "#last_edit #last_full_review")


@pytest.mark.parametrize("suggested, settles", [("tools_manager", True), ("nn-leader", False)])
def test_a_pending_suggestion_is_marked_if_it_would_settle_the_difference(sweep: Sweep, suggested: str, settles: bool) -> None:
    sweep.drive.add("a__HLD", page("tools-manager"))
    sweep.drive.with_suggestions["a__HLD"] = page(suggested)
    output = sweep.run()[1]
    entry = difference(output, "a__HLD", "owner")
    assert (entry["now"], entry["suggestion_pending"], output["suggestions_pending"]) == ("tools-manager", settles, int(settles))


def test_an_unreadable_doc_does_not_stop_the_others(sweep: Sweep) -> None:
    sweep.drive.add("b__HLD", page("tools-manager"))
    sweep.drive.failures["get", "a__HLD"] = ["no access"] * 9
    code, output = sweep.run()
    assert code == 2
    assert fields_that_differ(output, "b__HLD") == {"owner": "fix"}
    assert any("a__HLD" in reason for reason in output["reasons"])


@pytest.mark.parametrize("name", ["agents_config", "export_config", "settled_owners"])
@pytest.mark.parametrize("content", [None, "{", "[]"])
@pytest.mark.parametrize("arguments", [(), BOTH])
def test_a_missing_or_bad_config_is_an_error(sweep: Sweep, name: str, content: str | None, arguments: tuple[str, ...]) -> None:
    sweep.paths[name].unlink()
    if content is not None:
        sweep.paths[name].write_text(content)
    sweep.drive.edit("a__HLD", page("tools-manager"))
    assert sweep.run(*arguments)[0] == 2
    assert not sweep.drive.called("write") and not sweep.state.exists()


@pytest.mark.parametrize("arguments", [(), BOTH])
def test_no_list_of_docs_or_no_live_leader_is_an_error(sweep: Sweep, arguments: tuple[str, ...]) -> None:
    sweep.drive.edit("a__HLD", page("tools-manager"))
    sweep.drive.failures["list-folder", ""] = ["no access"] * 9
    assert sweep.run(*arguments)[0] == 2
    sweep.drive.failures.clear()
    sweep.drive.texts["agents_roster"] = page("nn-leader", parent="NN__AA", text=ROSTER.replace("| All | yes |", "| All | no |"))
    assert sweep.run(*arguments)[0] == 2
    assert not sweep.drive.called("write")


def test_help_exits_0_and_prints_no_json(sweep: Sweep) -> None:
    with pytest.raises(SystemExit) as stopped:
        sweep.run("--help")
    assert stopped.value.code == 0 and not sweep.capsys.readouterr().out.startswith("{")


@pytest.mark.parametrize(
    "arguments",
    [
        ["--field", "colour"],
        ["--apply"],
        ["--apply", "--field", "parent"],
        ["--apply", "--field", "owner", "--field", "status"],
        ["--field", "last_edit"],
        ["--dry_run"],
        ["--post_problems"],
        ["--check_new_docs"],
        ["--doc", "id-a__HLD"],
        ["--apply", "--field", "owner", "--doc", "id-a__HLD", "--check_new_docs"],
    ],
)
def test_a_bad_argument_exits_2_and_prints_no_json(sweep: Sweep, arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        sweep.run(*arguments)
    assert (stopped.value.code, sweep.capsys.readouterr().out, sweep.drive.calls) == (2, "", [])


@pytest.mark.parametrize("times, waits, code", [(1, [20], 0), (2, [20, 40], 0), (3, [20, 40], 2)])
def test_googles_read_limit_is_waited_out_twice(sweep: Sweep, times: int, waits: list[int], code: int) -> None:
    sweep.drive.failures["get", "a__HLD"] = ["nn-gdocs exited 2: HTTP 429 quota"] * times
    assert sweep.run()[0] == code
    assert sweep.waits == waits


# --apply: when #last_edit moves (3.3)


def test_the_first_run_only_records_and_the_next_edit_is_dated(sweep: Sweep) -> None:
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["output_state"], output["changed"], output["docs_first_seen"], output["written"]) == (0, "done", False, 4, [])
    assert sweep.state.exists()
    time = sweep.drive.edit("a__HLD", page(text="New."))
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["output_state"], output["changed"], titles(output["written"])) == (0, "done", True, ["a__HLD"])
    assert output["written"][0]["changes"]
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["changed"], output["docs_first_seen"]) == (0, False, 0)


def change_the_header(drive: Drive) -> None:
    drive.edit("a__HLD", page().replace("#raw", "#placeholder"))


def embolden_a_word(drive: Drive) -> None:
    drive.edit("a__HLD", page(text="**Text**."))


def italicize_a_word(drive: Drive) -> None:
    drive.edit("a__HLD", page(text="*Text*."))


def code_a_word(drive: Drive) -> None:
    drive.edit("a__HLD", page(text="`Text`."))


def add_a_comment(drive: Drive) -> None:
    drive.edit("a__HLD", page())


def add_a_suggestion(drive: Drive) -> None:
    drive.edit("a__HLD", page())
    drive.with_suggestions["a__HLD"] = page(text="Suggested text.")


@pytest.mark.parametrize("change", [change_the_header, embolden_a_word, italicize_a_word, code_a_word, add_a_comment, add_a_suggestion])
def test_only_accepted_text_below_the_header_counts_as_an_edit(sweep: Sweep, change: Callable[[Drive], None]) -> None:
    sweep.run(*LAST_EDIT)
    change(sweep.drive)
    before = dict(sweep.drive.texts)
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["changed"], output["written"]) == (0, False, [])
    assert sweep.drive.texts == before


DOC_LINK = "[words](https://docs.google.com/document/d/id-tools__AA/edit)"
OTHER_DOC_LINK = "[words](https://docs.google.com/document/d/id-NN__AA/edit?tab=t.0#heading=h.1)"
WRAPPED_DOC_LINK = f"[words](https://www.google.com/url?q={quote('https://docs.google.com/document/d/id-NN__AA/edit', safe='')}&sa=D)"
SITE_LINK = "[words](https://example.com/one)"


@pytest.mark.parametrize(
    "before, after, counts",
    [
        ("words", DOC_LINK, False),
        (DOC_LINK, "words", False),
        (DOC_LINK, OTHER_DOC_LINK, False),
        ("words", WRAPPED_DOC_LINK, False),
        (DOC_LINK, DOC_LINK.replace("words", "new words"), True),
        (SITE_LINK, SITE_LINK.replace("one", "two"), True),
        ("words", SITE_LINK, True),
        (DOC_LINK, SITE_LINK, True),
        (SITE_LINK, SITE_LINK.replace("one", "?u=https://docs.google.com/document/d/id-NN__AA/edit"), True),
    ],
)
def test_a_link_to_a_google_doc_is_no_edit_but_its_words_and_other_links_are(sweep: Sweep, before: str, after: str, counts: bool) -> None:
    sweep.drive.add("a__HLD", page(text=f"See {before} and {SITE_LINK}."))
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text=f"See {after} and {SITE_LINK}."))
    code, output = sweep.run(*LAST_EDIT)
    assert (code, titles(output["written"])) == (0, ["a__HLD"] if counts else [])


def test_without_a_line_only_text_below_the_header_lines_counts_as_an_edit(sweep: Sweep) -> None:
    doc = page(text="Text.\n\nOwner: quoted").replace("\n\n---", "")
    sweep.drive.add("a__HLD", doc)
    sweep.run(*LAST_EDIT)
    for hours, header_edit in enumerate(("#placeholder", "#live · #last_user_approval: 2026-12-20"), start=1):
        edited = doc.replace("#raw", header_edit)
        sweep.drive.edit("a__HLD", edited, timedelta(hours=hours))
        assert sweep.run(*LAST_EDIT)[1]["changed"] is False
        assert sweep.drive.texts["a__HLD"] == edited
    for days, (old, new) in enumerate([("Text.", "New."), ("Owner: quoted", "Owner: changed")], start=2):
        edited = sweep.drive.texts["a__HLD"].replace(old, new)
        before = edited.partition("#last_edit: ")[2][:17]
        time = sweep.drive.edit("a__HLD", edited, timedelta(days=days))
        assert sweep.run(*LAST_EDIT)[1]["changed"] is True
        assert sweep.drive.texts["a__HLD"] == edited.replace(before, tag(time))


def test_only_text_below_a_short_header_counts_as_an_edit(sweep: Sweep) -> None:
    doc = "#live · #suggest · #last_edit: 2026-12-20T20:00Z\n\nText.\n"
    sweep.drive.add("a__HLD", doc)
    sweep.run(*LAST_EDIT)
    edited = doc.replace("#live", "#stable · #live").replace("\n\nText", "\n#last_full_review: pending\n\nText")
    sweep.drive.edit("a__HLD", edited)
    assert (sweep.run(*LAST_EDIT)[1]["written"], sweep.drive.texts["a__HLD"]) == ([], edited)
    edited = edited.replace("Text.", "New.")
    time = sweep.drive.edit("a__HLD", edited, 2 * DAY)
    assert titles(sweep.run(*LAST_EDIT)[1]["written"]) == ["a__HLD"]
    assert sweep.drive.texts["a__HLD"] == edited.replace("2026-12-20T20:00Z", tag(time))


@pytest.mark.parametrize("new_lines", [READ_TO_USE, READ_TO_CHANGE, f"{READ_TO_USE}\n\n{READ_TO_CHANGE}"])
def test_without_a_line_new_lines_of_links_instead_of_related_are_no_edit(sweep: Sweep, new_lines: str) -> None:
    fields = page().split("\n")[0]
    sweep.drive.add("a__HLD", f"{fields}\n\nRelated: {DOC_LINK}\n\nText.\n")
    sweep.run(*LAST_EDIT)
    edited = f"{fields}\n\n{new_lines}\n\nText.\n"
    sweep.drive.edit("a__HLD", edited)
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["written"], sweep.drive.texts["a__HLD"]) == (0, [], edited)
    sweep.drive.edit("a__HLD", edited.replace("Text.", "New."), 2 * DAY)
    assert titles(sweep.run(*LAST_EDIT)[1]["written"]) == ["a__HLD"]


@pytest.mark.parametrize("minutes_later, moves", [(-60, False), (0, False), (1, False), (2, True), (3, True)])
def test_the_time_moves_forward_by_two_minutes_or_more(sweep: Sweep, minutes_later: int, moves: bool) -> None:
    sweep.run(*LAST_EDIT)
    modified = START + timedelta(days=1)
    now = tag(modified - timedelta(minutes=minutes_later))
    sweep.drive.edit("a__HLD", page(edited=now, text="New."))
    assert sweep.run(*LAST_EDIT)[1]["changed"] is moves
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(modified) if moves else now, text="New.")


@pytest.mark.parametrize("review", ["#last_fast_review", "#last_full_review", "#last_user_approval"])
def test_an_edit_then_reviewed_has_the_time_of_the_review(sweep: Sweep, review: str) -> None:
    sweep.run(*LAST_EDIT)
    reviewed = START + timedelta(hours=5)
    sweep.drive.edit("a__HLD", page(text="New.", more=f" · {review}: {tag(reviewed)}"))
    sweep.run(*LAST_EDIT)
    (last_edit,) = [part for part in sweep.drive.texts["a__HLD"].split("\n")[0].split(" · ") if part.startswith("#last_edit: ")]
    assert last_edit == f"#last_edit: {tag(reviewed)}"


@pytest.mark.parametrize("review", [tag(START - timedelta(hours=5)), tag(START + timedelta(days=2)), "2026-12-21", "pending", "2026-13-45T15:00Z"])
def test_an_edit_is_dated_as_usual_unless_the_review_came_between(sweep: Sweep, review: str) -> None:
    sweep.run(*LAST_EDIT)
    more = f" · #last_fast_review: {review}"
    time = sweep.drive.edit("a__HLD", page(text="New.", more=more))
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.", more=more)


def at(hours: int) -> dict[str, Any]:
    """An approval or a review in Drive, some hours after the doc was recorded."""
    return {"time": tag(START + timedelta(hours=hours)), "fingerprint": "abc"}


@pytest.mark.parametrize(
    "values, header, hours",
    [
        (in_drive(approval=at(5)), "", 5),
        (in_drive(full_review=at(5)), "", 5),
        (in_drive(approval=at(7), full_review=at(5)), "", 5),
        (in_drive(approval=at(5)), f" · #last_fast_review: {at(7)['time']}", 5),
        (in_drive(approval=at(7)), f" · #last_fast_review: {at(5)['time']}", 5),
        (in_drive(approval=at(-5), full_review=at(48)), "", 24),
        (in_drive(approval={"time": "2026-12-21", "fingerprint": "abc"}), "", 24),
    ],
)
def test_an_approval_or_a_full_review_in_drive_limits_the_time_too(sweep: Sweep, values: dict[str, Any], header: str, hours: int) -> None:
    """The text is edited, approved or reviewed, and then a comment moves the doc's modified time to 24 hours after its record."""
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New.", more=header), timedelta(hours=24))
    sweep.drive.drive_values["a__HLD"] = values
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(START + timedelta(hours=hours)), text="New.", more=header)


def test_a_time_just_before_the_approval_is_not_rewritten(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    approved = START + timedelta(hours=5)
    text = page(edited=tag(approved - timedelta(minutes=1)), text="New.", more=f" · #last_user_approval: {tag(approved)}")
    sweep.drive.edit("a__HLD", text)
    assert sweep.run(*LAST_EDIT)[1]["changed"] is False
    assert sweep.drive.texts["a__HLD"] == text


def test_a_review_earlier_than_the_time_in_the_header_does_not_move_it_back(sweep: Sweep) -> None:
    assert sweep.run(*LAST_EDIT)[0] == 0
    reviewed, now = START + timedelta(hours=5), START + timedelta(hours=10)
    text = page(edited=tag(now), text="New.", more=f" · #last_full_review: {tag(reviewed)}")
    sweep.drive.edit("a__HLD", text)
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["changed"], output["waiting"]) == (0, False, [])
    assert sweep.drive.texts["a__HLD"] == text


def test_an_approval_still_limits_the_time_after_the_owner_was_corrected(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page("tools-manager"))
    assert sweep.run(*BOTH)[1]["changed"] is True
    approved = START + timedelta(hours=5)
    more = f" · #last_user_approval: {tag(approved)}"
    sweep.drive.edit("a__HLD", page(text="New.", more=more))
    sweep.run(*BOTH)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(approved), text="New.", more=more)


def test_the_time_is_cut_to_the_minute_and_not_rounded(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    modified = datetime(2026, 12, 25, 7, 59, 59, 900_000, tzinfo=UTC)
    sweep.drive.edit("a__HLD", page(edited="2026-12-24", text="New."), modified - START)
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited="2026-12-25T07:59Z", text="New.")


@pytest.mark.parametrize("edited", ["2026-12-30", "2026-12-30T09:00Z"])
def test_a_later_date_or_time_never_moves_back(sweep: Sweep, edited: str) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(edited=edited, text="New."))
    assert sweep.run(*LAST_EDIT)[1]["changed"] is False
    assert sweep.drive.texts["a__HLD"] == page(edited=edited, text="New.")


@pytest.mark.parametrize("modified, moves", [("2026-12-25T07:59", False), ("2026-12-25T08:05", True)])
def test_a_plain_date_counts_as_a_pacific_day(sweep: Sweep, modified: str, moves: bool) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(edited="2026-12-25", text="New."), datetime.fromisoformat(f"{modified}Z") - START)
    assert sweep.run(*LAST_EDIT)[1]["changed"] is moves
    assert sweep.drive.texts["a__HLD"] == page(edited=f"{modified}Z" if moves else "2026-12-25", text="New.")


def test_old_spellings_are_dated_and_limited_too_and_kept(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    reviewed = tag(START + timedelta(hours=5))
    for spelling in ("#last-edit", "#last_edit"):
        text = page(text=f"New, {spelling}.", more=f" · #last-fast-review: {reviewed}").replace("#last_edit: ", f"{spelling}: ")
        sweep.drive.add("a__HLD", page(text="Old."))
        sweep.state.unlink()
        sweep.run(*LAST_EDIT)
        sweep.drive.edit("a__HLD", text)
        sweep.run(*LAST_EDIT)
        assert sweep.drive.texts["a__HLD"] == text.replace(tag(START), reviewed)


def test_words_after_the_value_are_kept(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    time = sweep.drive.edit("a__HLD", page(edited="2026-12-20, checked", text="New."))
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=f"{tag(time)}, checked", text="New.")


def test_a_plain_date_stays_until_the_text_changes(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page(edited="2026-12-01"))
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(edited="2026-12-01"))
    assert sweep.run(*LAST_EDIT)[1]["changed"] is False
    time = sweep.drive.edit("a__HLD", page(edited="2026-12-01", text="New."), timedelta(days=2))
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")


@pytest.mark.parametrize("unusable", ["yesterday", "2026-12-24T20:00", "2026-13-45T20:00Z", "2026-13-45", ""])
def test_a_doc_with_no_last_edit_gets_none_and_an_unusable_one_waits(sweep: Sweep, unusable: str) -> None:
    without = page().replace(" · #last_edit: 2026-12-20T20:00Z", "")
    sweep.drive.add("b__HLD", without)
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("b__HLD", without.replace("Text.", "New. #last_edit: 2026-12-01"))
    sweep.drive.edit("a__HLD", page(edited=unusable, text="New."))
    for _ in range(2):
        code, output = sweep.run(*LAST_EDIT)
        assert (code, output["changed"], titles(output["waiting"])) == (0, False, ["a__HLD"])
        assert output["waiting"][0]["why"]
    time = sweep.drive.edit("a__HLD", page(edited="pending", text="New."), timedelta(days=2))
    output = sweep.run(*LAST_EDIT)[1]
    assert (titles(output["written"]), output["waiting"]) == (["a__HLD"], [])
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")


def test_the_owner_is_corrected_while_the_date_waits(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page("tools-manager", edited="soon", text="New."))
    output = sweep.run(*BOTH)[1]
    assert (titles(output["written"]), titles(output["waiting"])) == (["a__HLD"], ["a__HLD"])
    assert sweep.drive.texts["a__HLD"] == page(edited="soon", text="New.")
    output = sweep.run(*BOTH)[1]
    assert (output["written"], titles(output["waiting"])) == ([], ["a__HLD"])


# --apply: what it writes, and what it leaves alone


@pytest.mark.parametrize("mode", ["#edit", "#suggest"])
def test_both_values_are_written_and_nothing_else_in_the_doc_changes(sweep: Sweep, mode: str) -> None:
    text = "Owner: tools-manager, and #last_edit: 2026-12-20T20:00Z, are quoted here."
    sweep.run(*LAST_EDIT)
    time = sweep.drive.edit("a__HLD", page("tools-manager", text=text, mode=mode))
    others = {title: body for title, body in sweep.drive.texts.items() if title != "a__HLD"}
    code, output = sweep.run(*BOTH)
    assert (code, titles(output["written"])) == (0, ["a__HLD"])
    assert sweep.drive.texts == {**others, "a__HLD": page(edited=tag(time), text=text, mode=mode)}


@pytest.mark.parametrize("field, owner, edited", [("owner", "tools_manager", False), ("last_edit", "tools-manager", True)])
def test_only_the_named_field_is_written(sweep: Sweep, field: str, owner: str, edited: bool) -> None:
    sweep.run(*LAST_EDIT)
    time = sweep.drive.edit("a__HLD", page("tools-manager", text="New."))
    sweep.run("--apply", "--field", field)
    assert sweep.drive.texts["a__HLD"] == page(owner, edited=tag(time if edited else START), text="New.")


def test_a_run_for_owner_alone_makes_no_records(sweep: Sweep) -> None:
    sweep.drive.edit("a__HLD", page("tools-manager"))
    assert sweep.run("--apply", "--field", "owner")[1]["changed"] is True
    assert sweep.run(*LAST_EDIT)[1]["docs_first_seen"] == 4


def test_an_edit_is_still_dated_after_a_run_for_owner_alone(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page("tools-manager", text="New."))
    sweep.run("--apply", "--field", "owner")
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(sweep.drive.modified["a__HLD"] - timedelta(hours=1)), text="New.")


@pytest.mark.parametrize("fields", [BOTH, ("--apply", "--field", "owner")])
@pytest.mark.parametrize("confirmed", [True, False])
def test_an_owner_is_written_once_though_drives_list_still_has_the_old_time(sweep: Sweep, fields: tuple[str, ...], confirmed: bool) -> None:
    text = "Quoted: Owner: tools-manager"
    sweep.drive.add("a__HLD", page("tools-manager", text=text))
    sweep.run(*LAST_EDIT)
    sweep.drive.write_moves_the_time, sweep.drive.write_lands_but_fails = False, not confirmed
    assert sweep.run(*fields)[0] == (0 if confirmed else 2)
    sweep.drive.write_lands_but_fails = False
    code, output = sweep.run(*fields)
    assert (code, output["changed"], output["refused"]) == (0, False, [])
    assert sweep.drive.texts["a__HLD"] == page(text=text)


def test_an_owner_to_decide_or_missing_is_not_written(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page("nn-leader"))
    sweep.drive.add("b__HLD", page().replace("Owner: tools_manager · ", ""))
    before = dict(sweep.drive.texts)
    code, output = sweep.run("--apply", "--field", "owner")
    assert (code, output["changed"], output["written"], sweep.drive.texts) == (0, False, [], before)


def test_a_doc_that_drive_says_is_unchanged_is_not_read_but_its_owner_is_checked(sweep: Sweep) -> None:
    sweep.run(*BOTH)
    code, output = sweep.run(*BOTH)
    assert (code, output["docs_read"]) == (0, 0)
    sweep.paths["settled_owners"].write_text('{"a__HLD": {"owner": "nn-leader", "why": "the user said so"}}')
    output = sweep.run(*BOTH)[1]
    assert titles(output["written"]) == ["a__HLD"]
    assert sweep.drive.texts["a__HLD"] == page("nn-leader")


# --apply: limits, refusals, failures and dry runs


@pytest.mark.parametrize("docs, left", [(20, 0), (21, 1)])
def test_at_most_20_docs_are_written_and_the_rest_by_the_next_run(sweep: Sweep, docs: int, left: int) -> None:
    names = [f"doc_{number}__HLD" for number in range(docs)]
    for name in names:
        sweep.drive.add(name, page())
    sweep.run(*LAST_EDIT)
    times = {name: sweep.drive.edit(name, page(text="New.")) for name in names}
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["output_state"], len(output["written"]), len(output["left_over"])) == (0, "done", 20, left)
    assert sorted(titles(output["written"]) + titles(output["left_over"])) == sorted(names)
    assert all(entry["changes"] for entry in output["left_over"])
    waiting = titles(output["left_over"])
    output = sweep.run(*LAST_EDIT)[1]
    assert (titles(output["written"]), output["left_over"]) == (waiting, [])
    assert all(sweep.drive.texts[name] == page(edited=tag(times[name]), text="New.") for name in names)


def test_docs_are_written_in_order_of_folder_and_then_title(sweep: Sweep) -> None:
    order = [(folder, f"{letter}{number:02}__HLD") for folder, letter in (("tools", "c"), ("tools/docs", "b"), ("tools/tests", "a")) for number in range(7)]
    for folder, title in order[::-2] + order[1::2]:  # neither the order of the list nor its reverse
        sweep.drive.add(title, page("tools-manager"), folder)
    output = sweep.run("--apply", "--field", "owner")[1]
    assert sweep.drive.called("write") == [title for _, title in order[:20]]
    assert titles(output["left_over"]) == [order[20][1]]


def test_a_write_that_may_have_landed_counts_toward_the_20(sweep: Sweep) -> None:
    names = [f"doc_{number}__HLD" for number in range(21)]
    for name in names:
        sweep.drive.add(name, page("tools-manager"))
    sweep.drive.failures["write", names[0]] = ["nn-gdocs exited 1 for x: unverified"]
    code, output = sweep.run(*BOTH)
    assert (code, len(output["written"]), len(output["left_over"]), len(sweep.drive.called("write"))) == (2, 19, 1, 20)


def test_a_refused_write_does_not_count_toward_the_20(sweep: Sweep) -> None:
    names = [f"doc_{number}__HLD" for number in range(21)]
    for name in names:
        sweep.drive.add(name, page("tools-manager"))
    sweep.drive.write_mode[names[0]] = "SUGGEST"
    code, output = sweep.run(*BOTH)
    assert (code, titles(output["refused"]), len(output["written"]), output["left_over"]) == (1, [names[0]], 20, [])


@pytest.mark.parametrize("answer", [{"changes": [{"paragraph": "A quoted #last_edit: 2026-12-20T20:00Z"}]}, {"last_edit": {"action": "would_stamp"}}, "exit 1"])
def test_a_write_that_would_not_be_a_plain_header_edit_is_refused(sweep: Sweep, answer: dict[str, Any] | str) -> None:
    sweep.run(*LAST_EDIT)
    time = sweep.drive.edit("a__HLD", page(text="New."))
    if isinstance(answer, str):
        sweep.drive.failures["dry run", "a__HLD"] = ["nn-gdocs exited 1 for x: not_found"]
    else:
        sweep.drive.dry_run_answers["a__HLD"] = answer
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["output_state"], output["changed"], titles(output["refused"])) == (1, "refused", False, ["a__HLD"])
    assert output["refused"][0]["why"] and not sweep.drive.called("write")
    sweep.drive.dry_run_answers.clear()
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")


def test_a_write_that_would_be_a_suggestion_is_refused_on_every_run(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    time = sweep.drive.edit("tools__AA", page(parent="NN__AA", text="New."))
    sweep.drive.write_mode["a__HLD"] = "SUGGEST"
    for written in (["tools__AA"], []):
        code, output = sweep.run(*LAST_EDIT)
        assert (code, output["output_state"], titles(output["refused"]), titles(output["written"])) == (1, "refused", ["a__HLD"], written)
        assert output["refused"][0]["why"] and output["refused"][0]["changes"]
        assert "a__HLD" not in sweep.drive.called("write")
    assert sweep.drive.texts["a__HLD"] == page(text="New.")
    assert sweep.drive.texts["tools__AA"] == page(edited=tag(time), parent="NN__AA", text="New.")
    sweep.drive.write_mode.clear()
    assert titles(sweep.run(*LAST_EDIT)[1]["written"]) == ["a__HLD"]


@pytest.mark.parametrize("command", ["get", "probe", "dry run", "write"])
def test_a_failure_in_one_doc_leaves_the_others_done_and_is_tried_again(sweep: Sweep, command: str) -> None:
    sweep.run(*LAST_EDIT)
    time = sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text="New."))
    sweep.drive.failures[command, "a__HLD"] = ["nn-gdocs exited 2: HTTP 500"] * 9
    code, output = sweep.run(*LAST_EDIT)
    assert (code, titles(output["written"])) == (2, ["tools__AA"])
    assert any("a__HLD" in reason for reason in output["reasons"])
    sweep.drive.failures.clear()
    code, output = sweep.run(*LAST_EDIT)
    assert (code, titles(output["written"])) == (0, ["a__HLD"])
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")


def test_an_error_wins_over_a_refusal(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text="New."))
    sweep.drive.write_mode["a__HLD"] = "SUGGEST"
    sweep.drive.failures["write", "tools__AA"] = ["nn-gdocs exited 2: HTTP 500"]
    code, output = sweep.run(*LAST_EDIT)
    assert (code, titles(output["refused"])) == (2, ["a__HLD"])


def test_a_dry_run_changes_nothing_and_the_real_run_does_what_it_said(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page("tools-manager", text="New."))
    before, state = dict(sweep.drive.texts), sweep.state.read_bytes()
    code, planned = sweep.run(*BOTH, "--dry_run", "--post_problems")
    assert planned["changed"] is True and len(planned["written"][0]["changes"]) == 2
    assert (code, planned["output_state"], planned["dry_run"], titles(planned["written"])) == (0, "done", True, ["a__HLD"])
    assert (sweep.drive.texts, sweep.state.read_bytes(), sweep.drive.called("write"), sweep.messages) == (before, state, [], [])
    code, done = sweep.run(*BOTH)
    assert (code, done["dry_run"], done["written"]) == (0, False, planned["written"])


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to any folder")
def test_what_was_written_is_reported_though_the_state_file_cannot_be_saved(sweep: Sweep, tmp_path: Path) -> None:
    sweep.drive.add("a__HLD", page("tools-manager"))
    sweep.paths["state"] = tmp_path / "locked" / "state.json"
    sweep.state.parent.mkdir(mode=0o555)
    code, output = sweep.run(*BOTH)
    assert (code, output["changed"], titles(output["written"])) == (2, True, ["a__HLD"])


def test_a_first_dry_run_makes_no_state_file(sweep: Sweep) -> None:
    assert sweep.run(*LAST_EDIT, "--dry_run")[1]["docs_first_seen"] == 4
    assert not sweep.state.exists()


@pytest.mark.parametrize("damage", [b"", b"{", b"[]", b'"x"', b'{"caf\xe9": {}}', b'{"id-a__HLD": 5}', b'{"id-a__HLD": {"owner_text": "x"}}'])
def test_a_damaged_state_file_is_kept_and_nothing_is_written(sweep: Sweep, damage: bytes) -> None:
    sweep.drive.edit("a__HLD", page("tools-manager"))
    sweep.state.write_bytes(damage)
    before = dict(sweep.drive.texts)
    assert sweep.run(*BOTH)[0] == 2
    assert (sweep.state.read_bytes(), sweep.drive.texts, sweep.drive.called("write")) == (damage, before, [])


# --apply: old records, --doc, and two runs at once

OLD_TEXT = "See [tools__AA](https://docs.google.com/document/d/id-tools__AA/edit) and [this](https://example.com/one)."
OLD_HASHES = {  # the four docs as the sweep recorded them when links to Google Docs still counted, a__HLD with OLD_TEXT
    "NN__AA": ("nn-leader", "f06dce27b84e18ccb3c7e94a0679c279cd42027da23bcf1e1ca1f94e365ea420"),
    "a__HLD": ("tools_manager", "caf878276c4aae66b641f32c8fdff9bec2f7e56600a114a2e7010cefe5c2eaf3"),
    "agents_roster": ("nn-leader", "982f0767b6c8b9f02183b91617ed38ba1757a2d33468efd85174fe7b31370008"),
    "tools__AA": ("tools_manager", "f06dce27b84e18ccb3c7e94a0679c279cd42027da23bcf1e1ca1f94e365ea420"),
}


@pytest.mark.parametrize(
    "text, dated",
    [(None, False), (OLD_TEXT, False), (OLD_TEXT.replace("See", "Read"), True), (OLD_TEXT.replace("id-tools__AA", "id-NN__AA"), True)],
)
def test_old_records_are_compared_once_by_the_old_rule(sweep: Sweep, text: str | None, dated: bool) -> None:
    """With text None, Drive shows no change since the record. Otherwise the doc was modified, and its text is now this one."""
    sweep.drive.add("a__HLD", page(text=OLD_TEXT))
    old = {
        f"id-{title}": {"modified_time": "2026-12-20T20:00:00Z", "owner_text": f"Owner: {owner}", "text_sha256": text_hash}
        for title, (owner, text_hash) in OLD_HASHES.items()
    }
    sweep.state.write_text(json.dumps(old))
    if text:
        sweep.drive.edit("a__HLD", page(text=text))
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["docs_read"], output["docs_first_seen"], titles(output["written"])) == (0, 4, 0, ["a__HLD"] if dated else [])
    sweep.run(*LAST_EDIT)
    assert sweep.run(*LAST_EDIT)[1]["docs_read"] == 0
    now = sweep.drive.texts["a__HLD"].replace("id-tools__AA", "id-agents_roster").replace("id-NN__AA", "id-agents_roster")
    sweep.drive.edit("a__HLD", now, timedelta(days=3))
    assert sweep.run(*LAST_EDIT)[1]["written"] == []


def test_doc_limits_the_run_and_leaves_the_other_records(sweep: Sweep) -> None:
    sweep.drive.add("b__HLD", page())
    sweep.run(*BOTH)
    others = {name: record for name, record in json.loads(sweep.state.read_text()).items() if name != "id-a__HLD"}
    for title in ("a__HLD", "b__HLD"):
        sweep.drive.edit(title, page("tools-manager", text="New."))
    code, output = sweep.run(*BOTH, "--doc", "id-a__HLD")
    assert (code, output["output_state"], titles(output["written"]), output["not_covered"], output["docs_read"]) == (0, "done", ["a__HLD"], [], 1)
    records = json.loads(sweep.state.read_text())
    assert {name: record for name, record in records.items() if name != "id-a__HLD"} == others
    output = sweep.run(*BOTH)[1]
    assert titles(output["written"]) == ["b__HLD"] and "not_covered" not in output


def test_doc_records_only_the_docs_it_names(sweep: Sweep) -> None:
    code, output = sweep.run(*LAST_EDIT, "--doc", "id-a__HLD", "--doc", "id-tools__AA")
    assert (code, output["docs_first_seen"], output["written"]) == (0, 2, [])
    assert sweep.run(*LAST_EDIT)[1]["docs_first_seen"] == 2


def test_doc_sees_a_change_that_the_folders_list_does_not_show_yet(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    time = sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.list_lags["a__HLD"] = START
    assert sweep.run(*LAST_EDIT)[1]["written"] == []
    code, output = sweep.run(*LAST_EDIT, "--doc", "id-a__HLD")
    assert (code, titles(output["written"])) == (0, ["a__HLD"])
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")
    for lags in ({"a__HLD": START}, {}):
        sweep.drive.list_lags = lags
        assert sweep.run(*LAST_EDIT)[1]["written"] == []


def test_an_edit_after_a_doc_run_is_dated_when_the_list_has_caught_up(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.list_lags["a__HLD"] = START
    assert titles(sweep.run(*LAST_EDIT, "--doc", "id-a__HLD")[1]["written"]) == ["a__HLD"]
    time = sweep.drive.edit("a__HLD", sweep.drive.texts["a__HLD"].replace("New.", "Newer."), timedelta(days=2))
    assert sweep.run(*LAST_EDIT)[1]["written"] == []
    sweep.drive.list_lags.clear()
    assert titles(sweep.run(*LAST_EDIT)[1]["written"]) == ["a__HLD"]
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="Newer.")


@pytest.mark.parametrize("arguments", [(), ("--doc", "id-a__HLD")])
def test_an_edit_after_the_docs_were_listed_is_dated_by_the_same_run(sweep: Sweep, arguments: tuple[str, ...]) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    second = timedelta(days=1, hours=5)
    sweep.drive.just_before["export", "a__HLD"] = lambda: sweep.drive.edit("a__HLD", page(text="Newer."), second)
    assert titles(sweep.run(*LAST_EDIT, *arguments)[1]["written"]) == ["a__HLD"]
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(START + second), text="Newer.")
    assert sweep.run(*LAST_EDIT)[1]["written"] == []


@pytest.mark.parametrize("arguments", [(), ("--doc", "id-a__HLD")])
@pytest.mark.parametrize(
    "before, moment",
    [("new words", "after the export"), ("a comment", "after the export"), ("no record", "after the export"), ("new words", "before the write")],
)
def test_an_edit_after_the_export_is_found_by_the_next_run(sweep: Sweep, before: str, moment: str, arguments: tuple[str, ...]) -> None:
    """The first of the two runs reads the doc because of new words or a comment, or because it has no record yet."""
    if before != "no record":
        sweep.run(*LAST_EDIT)
        sweep.drive.edit("a__HLD", page(text="New." if before == "new words" else "Text."))
    second = timedelta(days=1, hours=5)
    hooks, call = (sweep.drive.just_after, "export") if moment == "after the export" else (sweep.drive.just_before, "doc_change_list_apply")
    hooks[call, "a__HLD"] = lambda: sweep.drive.edit("a__HLD", page(text="Newer."), second)
    assert sweep.run(*LAST_EDIT, *arguments)[0] == 0
    assert not hooks, "the edit was never made"
    assert sweep.run(*LAST_EDIT)[0] == 0
    text = sweep.drive.texts["a__HLD"]
    match = re.search(r"#last_edit: (\S+)", text)
    assert match and text == page(edited=match[1], text="Newer.")
    assert datetime.strptime(match[1], "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC) >= START + second - timedelta(minutes=2)
    assert sweep.run(*LAST_EDIT)[1]["written"] == []


@pytest.mark.parametrize("named", [False, True])
def test_doc_keeps_the_record_of_a_doc_that_the_list_does_not_show(sweep: Sweep, named: bool) -> None:
    sweep.drive.add("b__HLD", page())
    sweep.run(*LAST_EDIT)
    time = sweep.drive.edit("b__HLD", page(text="New."))
    sweep.drive.hidden = {"b__HLD"}
    assert sweep.run(*LAST_EDIT, "--doc", "id-a__HLD", *(("--doc", "id-b__HLD") if named else ()))[0] == 0
    sweep.drive.hidden.clear()
    output = sweep.run(*LAST_EDIT)[1]
    assert (output["docs_first_seen"], titles(output["written"])) == (0, ["b__HLD"])
    assert sweep.drive.texts["b__HLD"] == page(edited=tag(time), text="New.")


def test_doc_reads_even_a_doc_whose_time_has_not_changed(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    assert sweep.run(*LAST_EDIT, "--doc", "id-a__HLD")[1]["docs_read"] == 1


def test_an_id_that_the_sweep_does_not_cover_is_listed_and_is_no_error(sweep: Sweep) -> None:
    sweep.drive.add("old__HLD", page("tools-manager"), "archived/tools")
    sweep.drive.add("pad", page("tools-manager"), "tools")
    outside = ["id-old__HLD", "id-pad", "id-sheet", "id-nowhere", "https://docs.google.com/document/d/id-tools__AA/edit"]
    arguments = [part for doc in outside for part in ("--doc", doc)]
    sweep.drive.edit("a__HLD", page("tools-manager"))
    code, output = sweep.run(*BOTH, *arguments, "--doc", "id-a__HLD")
    assert (code, output["output_state"], output["reasons"], titles(output["written"])) == (0, "done", [], ["a__HLD"])
    assert sorted(output["not_covered"]) == sorted(outside)
    code, output = sweep.run(*BOTH, *arguments)
    assert (code, output["written"], output["docs_read"], sorted(output["not_covered"])) == (0, [], 0, sorted(outside))


def test_doc_with_dry_run_changes_nothing(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    records, texts = sweep.state.read_bytes(), dict(sweep.drive.texts)
    planned = sweep.run(*LAST_EDIT, "--doc", "id-a__HLD", "--dry_run")[1]
    assert (titles(planned["written"]), sweep.state.read_bytes(), sweep.drive.texts) == (["a__HLD"], records, texts)
    assert sweep.run(*LAST_EDIT, "--doc", "id-a__HLD")[1]["written"] == planned["written"]


@pytest.mark.parametrize("call", ["probe", "get"])
def test_a_named_doc_that_cannot_be_read_is_an_error_and_is_tried_again(sweep: Sweep, call: str) -> None:
    sweep.run(*LAST_EDIT)
    for title in ("a__HLD", "tools__AA"):
        sweep.drive.edit(title, page(text="New."))
    sweep.drive.failures[call, "a__HLD"] = ["no access"] * 18
    both = ("--doc", "id-a__HLD", "--doc", "id-tools__AA")
    code, output = sweep.run(*LAST_EDIT, *both)
    assert (code, titles(output["written"])) == (2, ["tools__AA"])
    reason_with(output, "Not read: a__HLD")
    sweep.drive.failures.clear()
    code, output = sweep.run(*LAST_EDIT, *both)
    assert (code, titles(output["written"])) == (0, ["a__HLD"])


@pytest.mark.parametrize("first, second, waits", [((), (), True), (("--dry_run",), (), False), ((), ("--dry_run",), False)])
def test_of_two_runs_at_once_the_second_waits_unless_one_is_a_dry_run(sweep: Sweep, first: tuple[str, ...], second: tuple[str, ...], waits: bool) -> None:
    """The second run starts while the first one reads its doc. Each run is for a doc of its own."""
    sweep.drive.add("b__HLD", page())
    sweep.run(*LAST_EDIT)
    for title in ("a__HLD", "b__HLD"):
        sweep.drive.edit(title, page(text="New."))
    options = [part for name in ("agents_config", "export_config", "settled_owners", "state") for part in (f"--{name}", str(sweep.paths[name]))]
    codes: dict[str, int] = {}
    waited: list[bool] = []

    def run(doc: str, extra: tuple[str, ...], runner: Callable[[list[str]], dict[str, Any]]) -> None:
        codes[doc] = run_doc_header_sweep_cli([*LAST_EDIT, "--doc", doc, *extra, *options], runner)

    other = threading.Thread(target=run, args=("id-b__HLD", second, sweep.drive), daemon=True)

    def start_the_other(arguments: list[str]) -> dict[str, Any]:
        if arguments[0] in ("read", "export") and arguments[1] == "id-a__HLD" and not waited:
            other.start()
            other.join(0.3 if waits else 20)
            waited.append(other.is_alive())
        return sweep.drive(arguments)

    run("id-a__HLD", first, start_the_other)
    other.join(20)
    sweep.capsys.readouterr()
    assert (waited, codes) == ([waits], {"id-a__HLD": 0, "id-b__HLD": 0})
    assert sorted(sweep.drive.called("write")) == [title for title, extra in (("a__HLD", first), ("b__HLD", second)) if not extra]
    code, output = sweep.run(*LAST_EDIT)
    assert (code, titles(output["written"])) == (0, [title for title, extra in (("a__HLD", first), ("b__HLD", second)) if extra])


def test_a_real_run_locks_a_file_beside_the_state_file_and_a_dry_run_does_not(sweep: Sweep) -> None:
    lock = sweep.state.with_suffix(".lock")
    sweep.run(*LAST_EDIT, "--dry_run")
    assert not lock.exists()
    sweep.run(*LAST_EDIT)
    assert lock.exists()


# --post_problems


def test_reasons_are_sent_to_the_manager_but_a_refusal_is_not_a_reason(sweep: Sweep) -> None:
    assert sweep.run(*LAST_EDIT, "--post_problems")[0] == 0
    assert sweep.messages == []
    sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.write_mode["a__HLD"] = "SUGGEST"
    assert sweep.run(*LAST_EDIT, "--post_problems")[0] == 1
    assert sweep.messages == []
    sweep.drive.failures["dry run", "a__HLD"] = ["nn-gdocs exited 2: HTTP 500"] * 9
    reasons = sweep.run(*LAST_EDIT, "--post_problems")[1]["reasons"]
    (message,) = sweep.messages
    assert "send_named_agent_message" in message and "docs_manager" in message
    assert all(reason in message for reason in reasons)


def test_a_run_that_could_not_start_is_sent_too_but_not_by_a_dry_run(sweep: Sweep) -> None:
    sweep.drive.failures["get", "agents_roster"] = ["no access"] * 18
    assert sweep.run(*BOTH, "--post_problems", "--dry_run")[0] == 2
    assert sweep.messages == []
    reasons = sweep.run(*BOTH, "--post_problems")[1]["reasons"]
    (message,) = sweep.messages
    assert all(reason in message for reason in reasons)


def test_a_message_that_cannot_be_sent_is_one_more_reason(sweep: Sweep) -> None:
    sweep.drive.failures["get", "a__HLD"] = ["no access"] * 18
    reasons = sweep.run(*LAST_EDIT)[1]["reasons"]
    assert sweep.messages == []
    sweep.message_exit = 1
    assert len(sweep.run(*LAST_EDIT, "--post_problems")[1]["reasons"]) == len(reasons) + 1


# The words an agent acts on (3.2, 3.3 and 3.4)


def reason_with(output: dict[str, Any], words: str) -> str:
    (reason,) = [reason for reason in output["reasons"] if words in reason]
    return reason


def test_the_report_names_each_doc_it_could_not_read(sweep: Sweep) -> None:
    for title in ("a__HLD", "tools__AA"):
        sweep.drive.failures["get", title] = ["no access"] * 9
    reasons = [reason.replace("id-a__HLD", "").replace("id-tools__AA", "") for reason in sweep.run()[1]["reasons"]]
    for title in ("a__HLD", "tools__AA"):
        assert any("Not read" in reason and title in reason for reason in reasons)


def test_apply_names_a_doc_it_could_not_read_and_says_it_is_tried_again(sweep: Sweep) -> None:
    sweep.drive.failures["get", "a__HLD"] = ["no access"] * 9
    assert "The next run tries again" in reason_with(sweep.run(*LAST_EDIT)[1], "Not read: a__HLD (id-a__HLD)")


@pytest.mark.parametrize("error", ["nn-gdocs ran past 120 seconds", "nn-gdocs exited 1 for x: unverified"])
def test_a_write_that_may_have_landed_is_named_as_not_confirmed(sweep: Sweep, error: str) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text="New."))
    sweep.drive.failures["write", "a__HLD"] = [error]
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["refused"]) == (2, [])
    reason_with(output, "Not confirmed as written: a__HLD (id-a__HLD)")
    assert not any("Not confirmed as written: tools__AA" in reason for reason in output["reasons"])


def test_a_damaged_state_file_is_to_be_deleted_and_one_that_cannot_be_opened_kept(sweep: Sweep) -> None:
    sweep.state.write_text("{")
    damaged = reason_with(sweep.run(*LAST_EDIT)[1], str(sweep.state))
    assert "delete the file" in damaged and "keep the file" not in damaged
    sweep.state.unlink()
    sweep.state.mkdir()
    unopened = reason_with(sweep.run(*LAST_EDIT)[1], str(sweep.state))
    assert "keep the file" in unopened and "delete the file" not in unopened


@pytest.mark.parametrize("content", [None, "{", "[]", "{}"])
@pytest.mark.parametrize("arguments", [(), BOTH])
def test_a_bad_agents_config_is_named(sweep: Sweep, tmp_path: Path, content: str | None, arguments: tuple[str, ...]) -> None:
    sweep.paths["agents_config"] = tmp_path / "ids-of-this-test.json"
    if content is not None:
        sweep.paths["agents_config"].write_text(content)
    reason_with(sweep.run(*arguments)[1], "ids-of-this-test.json")


@pytest.mark.parametrize("agents", [None, {}, ["pinfo_manager"], "pinfo_manager"])
@pytest.mark.parametrize("arguments", [(), BOTH, NEW_DOCS])
def test_every_run_needs_the_agents_field(sweep: Sweep, agents: object, arguments: tuple[str, ...]) -> None:
    """With agents None, the field is missing."""
    path = sweep.paths["agents_config"]
    config = {**json.loads(path.read_text()), "agents": agents}
    path.write_text(json.dumps({name: value for name, value in config.items() if value is not None}))
    sweep.drive.edit("a__HLD", page("tools-manager"))
    code, output = sweep.run(*arguments)
    assert (code, sweep.drive.called("write"), "new_docs" in output) == (2, [], False)
    reason_with(output, str(path))


@pytest.mark.parametrize("arguments", [(), BOTH])
def test_a_roster_without_a_live_leader_is_the_reason(sweep: Sweep, arguments: tuple[str, ...]) -> None:
    sweep.drive.texts["agents_roster"] = page("nn-leader", parent="NN__AA", text=ROSTER.replace("| All | yes |", "| All | no |"))
    reason_with(sweep.run(*arguments)[1], "no live nn-leader")


@pytest.mark.parametrize("owner, words", [("pinfo_manager", "pinfo_manager is not a live agent"), ("other_manager", "its folder says tools_manager")])
def test_why_an_owner_is_to_be_decided(sweep: Sweep, owner: str, words: str) -> None:
    sweep.drive.texts["agents_roster"] += "| other_manager | Other | yes |\n"
    sweep.drive.add("a__HLD", page(owner))
    (entry,) = sweep.run()[1]["differences"]
    assert (entry["doc"], entry["field"], entry["kind"]) == ("a__HLD", "owner", "decide")
    assert words in entry["why"]


# --check_new_docs (3.5)


def link_to(title: str, name: str = "", more: str = "/edit") -> str:
    return f"[{name or title}](https://docs.google.com/document/d/id-{title}{more})"


ADDRESS = "https://docs.google.com/document/d/id-b__HLD/edit"


def no_parent(owner: str = "tools_manager") -> str:
    return page(owner).partition(" · ")[2]


def check(sweep: Sweep, *arguments: str, after: timedelta = timedelta(0)) -> tuple[int, dict[str, Any]]:
    sweep.now += after
    sweep.messages.clear()
    return sweep.run(*NEW_DOCS, *arguments)


def new_docs(sweep: Sweep, docs: dict[str, str], folder: str = "tools/docs") -> None:
    """Runs once to record the drive's docs as old, adds the docs, and runs again to list them."""
    check(sweep)
    for title, text in docs.items():
        sweep.drive.add(title, text, folder)
    code, output = check(sweep, after=timedelta(hours=1))
    assert (code, output["new_docs"], sweep.messages) == (0, {"checked": 0, "waiting": len(docs), "problems": []}, [])


def alerts(sweep: Sweep) -> list[dict[str, Any]]:
    path = sweep.paths["new_docs_state"].with_suffix(".alerts.jsonl")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_the_first_run_records_every_doc_as_old(sweep: Sweep) -> None:
    sweep.drive.add("b__HLD", no_parent())
    for wait in (timedelta(0), SETTLED, SETTLED):
        code, output = check(sweep, after=wait)
        assert (code, output["output_state"], output["new_docs"]) == (0, "done", {"checked": 0, "waiting": 0, "problems": []})
        assert sweep.messages == [] and sweep.paths["new_docs_state"].exists()


def test_a_new_doc_that_its_parent_page_does_not_link_to_is_reported_once_after_30_minutes(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": page(), "b__prompt": page()})
    code, output = check(sweep, after=SETTLED - timedelta(seconds=1))
    assert (code, output["new_docs"], sweep.messages) == (0, {"checked": 0, "waiting": 2, "problems": []}, [])
    code, output = check(sweep, after=timedelta(seconds=1))
    assert (code, output["output_state"], output["reasons"]) == (0, "done", [])
    assert (output["new_docs"]["checked"], output["new_docs"]["waiting"]) == (2, 0)
    (problem,) = output["new_docs"]["problems"]
    assert (problem["doc"], problem["doc_id"], problem["owner"], problem["expected_parent"]) == ("b__HLD", "id-b__HLD", "tools_manager", "tools__AA")
    assert "doesn't link to it" in problem["missing"]
    (message,) = sweep.messages
    assert recipient(message) == "pinfo_manager" and "b__prompt" not in message
    assert "[b__HLD](https://docs.google.com/document/d/id-b__HLD" in message
    assert all(words in message for words in ("tools_manager", "tools__AA", problem["missing"], *RULE_PLACES))
    assert "Inside the repo" not in message
    for _ in range(2):
        code, output = check(sweep, after=SETTLED)
        assert (code, output["new_docs"], sweep.messages) == (0, {"checked": 0, "waiting": 0, "problems": []}, [])
    (alert,) = alerts(sweep)
    assert alert["time"]


@pytest.mark.parametrize(
    "values, header, expected",
    [
        (in_drive("second_manager"), "writer_manager", "second_manager"),
        (in_drive("second_manager"), "", "second_manager"),
        (in_drive(None), "writer_manager", "writer_manager"),
        (in_drive(None), "", ""),
    ],
)
def test_a_problem_names_the_owner_in_drive_or_else_the_one_in_the_header(sweep: Sweep, values: dict[str, Any], header: str, expected: str) -> None:
    text = page(header) if header else page().replace("Owner: tools_manager · ", "")
    sweep.drive.drive_values["b__HLD"] = values
    new_docs(sweep, {"b__HLD": text})
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    (message,) = sweep.messages
    assert problem["owner"] == expected and expected in message and ("none" in message) is (not expected)
    assert not any(name in message for name in {"second_manager", "writer_manager"} - {expected})


RULE_PLACES = ("pinfo__runbook", "What Is on a Subsystem's Page", "directory_structure__AA")
HANDOFF = "tools_manager__handoff"
HANDOFFS = "temp/handoffs"
LIVE_TEST = "test_systems/named_agent_lifecycle_live_test"
WRONG_FOLDER = "isn't in the Drive folder temp/handoffs/"


@pytest.mark.parametrize(
    "title, owner, folder",
    [
        (HANDOFF, "tools_manager", HANDOFFS),
        (HANDOFF, "tools_manager", LIVE_TEST),
        ("tools_manager__instructions", "nn-leader", "agents/tools_manager"),
        ("tools_manager__instructions", "nn-leader", "tools/docs"),
    ],
)
def test_an_agents_own_doc_needs_no_link_from_the_roster(sweep: Sweep, title: str, owner: str, folder: str) -> None:
    new_docs(sweep, {title: page(owner, parent="agents_roster")}, folder)
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


@pytest.mark.parametrize(
    "folder", ["", "agents/tools_manager", "tools/docs", "temp", "handoffs", "temp/handoffs_old", "tools/temp/handoffs", "test_systems", f"{LIVE_TEST}_old"]
)
def test_a_new_handoff_outside_its_folder_is_a_problem(sweep: Sweep, folder: str) -> None:
    new_docs(sweep, {HANDOFF: page(parent="agents_roster")}, folder)
    code, output = check(sweep, after=SETTLED)
    assert (code, output["output_state"], output["new_docs"]["checked"]) == (0, "done", 1)
    (problem,) = output["new_docs"]["problems"]
    assert (problem["doc"], problem["expected_parent"]) == (HANDOFF, "agents_roster")
    assert WRONG_FOLDER in problem["missing"]
    (message,) = sweep.messages
    assert all(words in message for words in (HANDOFF, problem["missing"], "agents_roster"))


def test_a_new_settled_instructions_doc_belongs_under_its_folders_page(sweep: Sweep) -> None:
    sweep.paths["settled_owners"].write_text(json.dumps({SETTLED_DOC: {"owner": "tools_manager"}}))
    text = f"Parent: agents_roster · {no_parent()}"
    new_docs(sweep, {SETTLED_DOC: text, OLD_SPELLING: text})
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert (problem["doc"], problem["expected_parent"]) == (SETTLED_DOC, "tools__AA")


@pytest.mark.parametrize("folder", ["agents/tools_manager", HANDOFFS, LIVE_TEST])
@pytest.mark.parametrize("text, missing", [(no_parent(), "no Parent"), (page(), "is wrong or isn't a link")])
def test_a_handoffs_parent_is_checked_in_every_folder_and_before_the_folder(sweep: Sweep, folder: str, text: str, missing: str) -> None:
    new_docs(sweep, {HANDOFF: text}, folder)
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert missing in problem["missing"] and WRONG_FOLDER not in problem["missing"]
    assert problem["expected_parent"] == "agents_roster"


def in_git(path: str, before: str = "Exports To:") -> str:
    """The words in a header that name the doc's Git path."""
    return f" · {before} {path}"


PINFO_PATH = "src/nn/pinfo/docs/b__HLD.md"
GIT_FOLDER = "the Git path in its header belongs to"


@pytest.mark.parametrize(
    "folder, header, is_in, belongs_in, parent",
    [
        ("tools/docs", page(more=in_git(PINFO_PATH)), "the Drive folder tools/docs/", "the Drive folder pinfo/docs/", "pinfo__AA"),
        ("tools/docs", page(more=in_git(PINFO_PATH, "master of")), "the Drive folder tools/docs/", "the Drive folder pinfo/docs/", "pinfo__AA"),
        ("tools/docs", page(more=in_git(PINFO_PATH, "Master of:")), "the Drive folder tools/docs/", "the Drive folder pinfo/docs/", "pinfo__AA"),
        ("tools/docs", page(more=in_git(PINFO_PATH, "this doc exports to")), "the Drive folder tools/docs/", "the Drive folder pinfo/docs/", "pinfo__AA"),
        ("", page(more=in_git(PINFO_PATH)), "the top of the NN Drive folder", "the Drive folder pinfo/docs/", "pinfo__AA"),
        (
            "tools/docs",
            no_parent().replace("\n", in_git("src/nn/b__HLD.md") + "\n", 1),
            "the Drive folder tools/docs/",
            "the top of the NN Drive folder",
            "NN__AA",
        ),
        ("tools/docs", page(more=in_git("src/nn/tools/b__HLD.md")), "the Drive folder tools/docs/", "the Drive folder tools/", "tools__AA"),
        ("tools", page(more=in_git("src/nn/tools/docs/b__HLD.md")), "the Drive folder tools/", "the Drive folder tools/docs/", "tools__AA"),
        ("Pinfo/docs", page(more=in_git(PINFO_PATH)), "the Drive folder Pinfo/docs/", "the Drive folder pinfo/docs/", "pinfo__AA"),
    ],
)
def test_a_new_doc_in_another_folder_than_its_git_path_names_is_a_problem(
    sweep: Sweep, folder: str, header: str, is_in: str, belongs_in: str, parent: str
) -> None:
    add_pinfo(sweep.drive)
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("b__HLD")), "tools")
    new_docs(sweep, {"b__HLD": header}, folder)
    code, output = check(sweep, after=SETTLED)
    assert (code, output["output_state"], output["new_docs"]["checked"]) == (0, "done", 1)
    (problem,) = output["new_docs"]["problems"]
    assert (problem["doc"], problem["expected_parent"]) == ("b__HLD", parent)
    assert all(words in problem["missing"] for words in (GIT_FOLDER, is_in))
    assert "move the doc there, or correct the path" in problem["missing"].partition(belongs_in)[2]
    (message,) = sweep.messages
    assert all(words in message for words in (problem["missing"], parent, *RULE_PLACES))


@pytest.mark.parametrize(
    "folder, more",
    [
        ("tools/docs", in_git("src/nn/tools/docs/b__HLD.md")),
        ("tools/docs", in_git("src/nn/tools/docs/b__HLD.md", "master of")),
        ("tools/gdocs_tools", in_git("src/nn/tools/gdocs\\_tools/b\\_\\_HLD.md")),
        ("", in_git("src/nn/b__HLD.md")),
        ("tools/docs", in_git("src/nn/tools/docs/b__HLD.md") + in_git(PINFO_PATH, "master of")),
        ("tools/docs", in_git("README.md")),
        ("tools/docs", in_git("docs/pinfo/b__HLD.md")),
        ("tools/docs", in_git(".agents/skills/b/SKILL.md", "master of")),
        ("tools/docs", in_git("src/nn/tools/gdocs_tools/nn_gdocs/src/nn_gdocs/b__HLD.md")),
        ("tools/docs", f"\n\n---\n\nExports To: {PINFO_PATH}"),
    ],
)
def test_a_new_doc_in_the_folder_of_its_git_path_or_without_such_a_path_is_no_problem(sweep: Sweep, folder: str, more: str) -> None:
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("b__HLD")), "tools")
    new_docs(sweep, {"b__HLD": page(more=more)}, folder)
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


def test_a_test_plan_and_a_list_of_risky_cases_need_no_link_but_docs_with_nearly_their_titles_do(sweep: Sweep) -> None:
    need_a_link = ["b__list", "b_cases__list", "b_risky_cases__HLD", "b_risky_cases_old__list", "b_test_plan__HLD"]
    new_docs(sweep, {title: page() for title in ("b__test_plan", "b_risky_cases__list", *need_a_link)})
    result = check(sweep, after=SETTLED)[1]["new_docs"]
    assert (result["checked"], titles(result["problems"])) == (7, sorted(need_a_link))
    assert all("doesn't link to it" in problem["missing"] for problem in result["problems"])
    (message,) = sweep.messages
    assert "b__test_plan" not in message and "b_risky_cases__list" not in message


@pytest.mark.parametrize("title", ["b__test_plan", "b_risky_cases__list"])
@pytest.mark.parametrize(
    "header, missing", [(page(more=in_git(PINFO_PATH)), GIT_FOLDER), (no_parent(), "no Parent"), (page(parent="NN__AA"), "is wrong or isn't a link")]
)
def test_a_doc_that_needs_no_link_still_needs_its_folder_and_parent(sweep: Sweep, title: str, header: str, missing: str) -> None:
    add_pinfo(sweep.drive)
    new_docs(sweep, {title: header})
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert problem["doc"] == title and missing in problem["missing"]


def test_the_wrong_folder_is_reported_before_any_other_problem(sweep: Sweep) -> None:
    """Each doc also has another problem. The second check reports it, if the doc is in the right folder by then. Only a doc whose author was told gets one."""
    add_pinfo(sweep.drive)
    git = in_git(PINFO_PATH)
    docs = {
        "none__HLD": (f"Owner: tools_manager{git} · Status: #raw · #edit\n\n---\n\nText.\n", "no Parent"),
        "wrong__HLD": (page(more=git), "is wrong or isn't a link"),
        "unlinked__HLD": (page(parent="pinfo__AA", more=git), "doesn't link to it"),
        HANDOFF: (page(parent="agents_roster", more=git), WRONG_FOLDER),
    }
    new_docs(sweep, {title: text for title, (text, _) in docs.items()})
    set_authors(sweep, **dict.fromkeys(docs, "writer_manager"))
    problems = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert titles(problems) == sorted(docs)
    for problem in problems:
        assert GIT_FOLDER in problem["missing"] and docs[problem["doc"]][1] not in problem["missing"]
        assert problem["expected_parent"] == ("agents_roster" if problem["doc"] == HANDOFF else "pinfo__AA")
    sweep.drive.folders.update(dict.fromkeys(docs, "pinfo/docs"))
    problems = check(sweep, after=DAY)[1]["new_docs"]["problems"]
    assert titles(problems) == sorted(docs)
    for problem in problems:
        assert docs[problem["doc"]][1] in problem["missing"] and GIT_FOLDER not in problem["missing"]


@pytest.mark.parametrize(
    "title, folder, path, parent, expected",
    [
        ("pinfo__AA", "pinfo/docs", "src/nn/pinfo/pinfo__AA.md", "NN__AA", "NN__AA"),
        ("pinfo__AA", "tools/docs", "src/nn/pinfo/pinfo__AA.md", "tools__AA", "NN__AA"),
        ("merge__AA", "design_to_main/merge/docs", "src/nn/design_to_main/merge/merge__AA.md", "design_to_main__AA", "design_to_main__AA"),
        ("b__HLD", "tools/docs", "src/nn/b__HLD.md", "tools__AA", "tools__AA"),
        ("b__HLD", "tools/docs", "src/nn/design_to_main/docs/b__HLD.md", "in_design__HLD", "in_design__HLD"),
        ("b__prompt", "tools/docs", "src/nn/design_to_main/b__prompt.md", "agents_roster", "agents_roster"),
        ("b__instructions", "tools/docs", "src/nn/design_to_main/b__instructions.md", "tools__AA", "tools__AA"),
        ("b__HLD", "tools/docs", "src/nn/design_to_main/docs/b__HLD.md", "agents_roster", "design_to_main__AA"),
    ],
)
def test_the_expected_parent_is_the_present_one_only_if_the_right_folder_accepts_it(
    sweep: Sweep, title: str, folder: str, path: str, parent: str, expected: str
) -> None:
    add_code_review(sweep.drive)
    sweep.drive.add("in_design__HLD", page("design_to_main_manager", parent="design_to_main__AA"), "design_to_main/docs")
    new_docs(sweep, {title: page(parent=parent, more=in_git(path))}, folder)
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert GIT_FOLDER in problem["missing"] and problem["expected_parent"] == expected


def test_a_suggested_git_path_counts(sweep: Sweep) -> None:
    add_pinfo(sweep.drive)
    new_docs(sweep, {"b__prompt": page()})
    sweep.drive.with_suggestions["b__prompt"] = page(more=in_git(PINFO_PATH))
    sweep.drive.edit("b__prompt", page())
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert GIT_FOLDER in problem["missing"]


def test_the_top_page_needs_no_parent_and_no_link(sweep: Sweep) -> None:
    top = sweep.drive.texts.pop("NN__AA").partition(" · ")[2]
    for kept in (sweep.drive.folders, sweep.drive.modified):
        del kept["NN__AA"]
    new_docs(sweep, {"NN__AA": top}, "")
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


@pytest.mark.parametrize(
    "text, counts",
    [
        (f"See {link_to('b__HLD')}.", True),
        (f"| Page |\n| --- |\n| {link_to('b__HLD', 'the design', '/edit?tab=t.0#heading=h.1')} |", True),
        (f"See {link_to('b__HLD', '`b__HLD`')}.", True),
        (f"See [b](https://www.google.com/url?q={ADDRESS}&sa=D&source=editors).", True),
        (f"See [b](https://www.google.com/url?q={quote(ADDRESS, safe='')}&sa=D).", True),
        ("See b__HLD.", False),
        (f"See {ADDRESS}.", False),
        (f"See [b__HLD](https://example.com/?u={ADDRESS}).", False),
        (f"See {link_to('a__HLD', ADDRESS)}.", False),
        (f"See {link_to('b__HLD2', 'b__HLD')}.", False),
    ],
)
def test_a_link_counts_if_it_leads_to_the_docs_id(sweep: Sweep, text: str, counts: bool) -> None:
    new_docs(sweep, {"b__HLD": page()})
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text=text))
    output = check(sweep, after=SETTLED)[1]
    assert (output["new_docs"]["checked"], titles(output["new_docs"]["problems"])) == (1, [] if counts else ["b__HLD"])
    assert all("doesn't link to it" in problem["missing"] for problem in output["new_docs"]["problems"])


@pytest.mark.parametrize("parent", ["{}", "`{}`", "[tools__AA](https://example.com/?u={})"])
def test_a_parent_that_only_looks_like_a_link_is_a_problem(sweep: Sweep, parent: str) -> None:
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("b__HLD")), "tools")
    address = ADDRESS.replace("b__HLD", "tools__AA")
    new_docs(sweep, {"b__HLD": f"Parent: {parent.format(address)} · {no_parent()}"})
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert (problem["doc"], problem["expected_parent"]) == ("b__HLD", "tools__AA")
    assert "is wrong or isn't a link" in problem["missing"]


@pytest.mark.parametrize("parent", ["agents_roster", "[agents_roster](https://example.com/)"])
def test_an_agents_new_doc_may_name_the_roster_in_plain_text_only(sweep: Sweep, parent: str) -> None:
    new_docs(sweep, {"tools_manager__instructions": f"Parent: {parent} · {no_parent('nn-leader')}"}, "agents/tools_manager")
    problems = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert [problem["expected_parent"] for problem in problems] == ([] if parent == "agents_roster" else ["agents_roster"])
    assert all("is wrong or isn't a link" in problem["missing"] for problem in problems)


def test_a_new_docs_parent_may_go_through_a_google_redirect(sweep: Sweep) -> None:
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("b__HLD")), "tools")
    new_docs(sweep, {"b__HLD": page().replace("](", "](https://www.google.com/url?q=", 1)})
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


def test_a_parent_whose_label_is_code_is_a_link(sweep: Sweep) -> None:
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("b__HLD")), "tools")
    new_docs(sweep, {"b__HLD": page().replace("[tools__AA]", "[`tools__AA`]")})
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


@pytest.mark.parametrize("linked", [True, False])
def test_every_tab_of_the_parent_page_is_searched(sweep: Sweep, linked: bool) -> None:
    new_docs(sweep, {"b__HLD": page()})
    sweep.drive.edit("tools__AA", sweep.drive.texts["tools__AA"])
    sweep.drive.other_tabs["tools__AA"] = {"t.two": "Nothing here.", "t.three": link_to("b__HLD") if linked else "See b__HLD."}
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"]["checked"], titles(output["new_docs"]["problems"])) == (0, 1, [] if linked else ["b__HLD"])


def test_a_link_that_is_only_suggested_on_a_later_tab_counts(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": page()})
    sweep.drive.edit("tools__AA", sweep.drive.texts["tools__AA"])
    sweep.drive.other_tabs["tools__AA"] = {"t.two": "Nothing here."}
    sweep.drive.with_suggestions["t.two"] = link_to("b__HLD")
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


@pytest.mark.parametrize("linking_tab", ["first", "second"])
def test_a_tab_after_the_first_link_need_not_be_readable(sweep: Sweep, linking_tab: str) -> None:
    new_docs(sweep, {"b__HLD": page()})
    link, nothing = link_to("b__HLD"), "Nothing here."
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text=link if linking_tab == "first" else nothing))
    sweep.drive.other_tabs["tools__AA"] = {"t.two": link if linking_tab == "second" else nothing, "t.three": nothing}
    sweep.drive.failures["tab", "t.three"] = ["no access"] * 9
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"]) == (0, {"checked": 1, "waiting": 0, "problems": []})


def test_a_new_doc_that_cannot_be_read_is_told_to_the_sweeps_manager(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    sweep.drive.edit("b__HLD", no_parent())
    sweep.drive.failures["get", "b__HLD"] = ["no access"] * 18
    code, output = check(sweep, "--post_problems", after=SETTLED)
    (message,) = sweep.messages
    assert code == 2 and "--to docs_manager" in message
    assert reason_with(output, "Not checked: b__HLD") in message


def test_a_run_that_writes_a_header_reports_new_docs_as_usual(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent(), "b__prompt": page()})
    sweep.drive.edit("a__HLD", page("tools-manager"))
    output = check(sweep, after=SETTLED)[1]
    assert titles(output["written"]) == ["a__HLD"] and set(output["new_docs"]) == {"checked", "waiting", "problems"}
    (problem,) = output["new_docs"]["problems"]
    assert (output["new_docs"]["checked"], output["new_docs"]["waiting"]) == (2, 0)
    assert set(problem) == {"doc", "doc_id", "owner", "missing", "expected_parent", "author", "to"}


def test_a_new_doc_is_checked_by_the_next_run_if_a_tab_of_its_parent_page_cannot_be_read(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": page()})
    sweep.drive.edit("tools__AA", sweep.drive.texts["tools__AA"])
    sweep.drive.other_tabs["tools__AA"] = {"t.two": link_to("b__HLD")}
    sweep.drive.failures["tab", "t.two"] = ["no access"] * 9
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"], sweep.messages) == (2, {"checked": 0, "waiting": 0, "problems": []}, [])
    reason_with(output, "Not checked: b__HLD")
    sweep.drive.failures.clear()
    code, output = check(sweep)
    assert (code, output["new_docs"]) == (0, {"checked": 1, "waiting": 0, "problems": []})


@pytest.mark.parametrize("slow_run, wait, counts", [("first", SETTLED, (1, 0)), ("second", SETTLED - timedelta(seconds=1), (0, 1))])
def test_the_time_of_a_run_is_the_time_it_starts(sweep: Sweep, slow_run: str, wait: timedelta, counts: tuple[int, int]) -> None:
    """A minute passes at each call of nn-gdocs, in the run that lists the doc or in the one that may check it."""

    def time_passes() -> None:
        sweep.now += timedelta(minutes=1)

    check(sweep)
    sweep.drive.add("b__HLD", no_parent())
    listed = sweep.now
    for run, start in (("first", listed), ("second", listed + wait)):
        sweep.now = start
        sweep.drive.when_called = time_passes if run == slow_run else lambda: None
        output = check(sweep)[1]["new_docs"]
    assert (output["checked"], output["waiting"]) == counts


def test_a_link_in_the_parent_pages_header_counts(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": page()})
    sweep.drive.edit("tools__AA", page(parent="NN__AA", more=f"\n\nRead to use: {link_to('b__HLD')}"))
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


@pytest.mark.parametrize("links", [READ_TO_USE, READ_TO_CHANGE])
def test_without_a_line_a_new_docs_parent_below_a_line_of_links_is_found(sweep: Sweep, links: str) -> None:
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("b__HLD")), "tools")
    parent, fields = page().split("\n")[0].split(" · ", 1)
    new_docs(sweep, {"b__HLD": f"{fields}\n\n{links}\n\n{parent}\n\nText.\n"})
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


def test_a_doc_with_a_missing_or_wrong_parent_is_one_problem_each_and_all_go_in_one_message(sweep: Sweep) -> None:
    linked = " ".join(link_to(title) for title in ("wrong__HLD", "plain__HLD"))
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=linked), "tools")
    plain = "Parent: tools__AA · " + no_parent()
    new_docs(
        sweep,
        {
            "none__HLD": no_parent().replace("Owner: tools_manager · ", ""),
            "wrong__HLD": page(parent="NN__AA"),
            "plain__HLD": plain,
            "none__prompt": no_parent(),
        },
    )
    code, output = check(sweep, after=SETTLED)
    problems = output["new_docs"]["problems"]
    assert (code, output["output_state"], titles(problems)) == (0, "done", ["none__HLD", "none__prompt", "plain__HLD", "wrong__HLD"])
    assert {problem["expected_parent"] for problem in problems} == {"tools__AA"}
    for problem in problems:
        assert ("no Parent" if problem["doc"].startswith("none__") else "is wrong or isn't a link") in problem["missing"]
    (message,) = sweep.messages
    assert all(link_to(problem["doc"], more="")[:-1] in message for problem in problems) and "none" in message.replace("none__", "")
    assert len(alerts(sweep)) == 4


def test_a_parent_that_is_only_to_be_decided_is_no_problem_if_it_is_an_nn_doc(sweep: Sweep) -> None:
    for title in ("one__AA", "two__AA"):
        sweep.drive.add(title, page(), "tools/mixed")
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("linked__HLD")), "tools")
    new_docs(sweep, {"linked__HLD": page(), "none__HLD": no_parent(), "outside__HLD": page(parent="elsewhere")}, "tools/mixed")
    sweep.drive.add("x__prompt", page(parent="agents_roster"))
    check(sweep)
    problems = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert {problem["doc"]: problem["expected_parent"] for problem in problems} == {"none__HLD": "", "outside__HLD": ""}


def test_the_page_that_the_parent_names_must_link_to_the_doc(sweep: Sweep) -> None:
    sweep.drive.add("tools__AA", page(parent="NN__AA", text=link_to("b__HLD")), "tools")
    new_docs(sweep, {"b__HLD": page(parent="a__HLD")})
    (problem,) = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert (problem["doc"], problem["expected_parent"]) == ("b__HLD", "a__HLD")
    assert "doesn't link to it" in problem["missing"]


def test_in_a_folder_of_no_subsystem_a_doc_without_a_parent_belongs_under_the_top_page(sweep: Sweep) -> None:
    new_docs(sweep, {"b__list": no_parent("nn-leader"), "b__prompt": no_parent("nn-leader")}, "agents")
    problems = check(sweep, after=SETTLED)[1]["new_docs"]["problems"]
    assert {problem["doc"]: problem["expected_parent"] for problem in problems} == {"b__list": "NN__AA", "b__prompt": "NN__AA"}
    assert all("no Parent" in problem["missing"] for problem in problems)


def test_a_new_doc_whose_parent_page_cannot_be_read_is_checked_by_the_next_run(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": page()})
    sweep.drive.edit("tools__AA", sweep.drive.texts["tools__AA"])
    sweep.drive.failures["get", "tools__AA"] = ["no access"] * 18
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"], sweep.messages) == (2, {"checked": 0, "waiting": 0, "problems": []}, [])
    reason_with(output, "Not checked: b__HLD")
    sweep.drive.failures.clear()
    code, output = check(sweep)
    assert (code, titles(output["new_docs"]["problems"])) == (0, ["b__HLD"])


def test_pending_suggestions_count_in_the_doc_and_on_its_parent_page(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    sweep.drive.with_suggestions["b__HLD"] = page()
    sweep.drive.with_suggestions["tools__AA"] = page(parent="NN__AA", text=link_to("b__HLD"))
    for title in ("b__HLD", "tools__AA"):
        sweep.drive.edit(title, sweep.drive.texts[title])
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 1, "waiting": 0, "problems": []}


@pytest.mark.parametrize("title, folder", [("NN Test — x", "tools"), ("trial_x__HLD", "tools"), ("old__HLD", "archived/tools"), ("pad", "tools")])
def test_a_new_doc_that_the_sweep_leaves_out_is_not_listed(sweep: Sweep, title: str, folder: str) -> None:
    check(sweep)
    sweep.drive.add(title, "No header.\n", folder)
    assert check(sweep, after=SETTLED)[1]["new_docs"] == {"checked": 0, "waiting": 0, "problems": []}


@pytest.mark.parametrize("folder", ["temp", "temp/docs", HANDOFFS])
def test_a_new_doc_in_temp_is_left_out_unless_it_is_a_handoff(sweep: Sweep, folder: str) -> None:
    check(sweep)
    for title in ("b__HLD", "b__prompt", "tools_manager__instructions", "handoff__list"):
        sweep.drive.add(title, no_parent(), folder)
    for wait in (timedelta(0), SETTLED, DAY):
        code, output = check(sweep, after=wait)
        assert (code, output["new_docs"], sweep.messages) == (0, NO_PROBLEMS, [])
    sweep.drive.add(HANDOFF, no_parent(), folder)
    assert check(sweep)[1]["new_docs"]["waiting"] == 1
    assert titles(check(sweep, after=SETTLED)[1]["new_docs"]["problems"]) == [HANDOFF]


@pytest.mark.parametrize("folder", ["tools/temp", "temporary", "agents/temp/docs"])
def test_only_the_top_temp_folder_is_left_out(sweep: Sweep, folder: str) -> None:
    new_docs(sweep, {"b__HLD": no_parent()}, folder)
    assert titles(check(sweep, after=SETTLED)[1]["new_docs"]["problems"]) == ["b__HLD"]


def test_a_doc_that_leaves_temp_is_new_from_then_on(sweep: Sweep) -> None:
    """early__HLD was in temp/ at the first run, which records the docs elsewhere as old, and late__HLD came later."""
    sweep.drive.add("early__HLD", no_parent(), "temp")
    check(sweep)
    sweep.drive.add("late__HLD", no_parent(), "temp/docs")
    assert check(sweep, after=DAY)[1]["new_docs"] == NO_PROBLEMS
    for title in ("early__HLD", "late__HLD"):
        sweep.drive.folders[title] = "tools/docs"
    waiting = {**NO_PROBLEMS, "waiting": 2}
    assert check(sweep, after=DAY)[1]["new_docs"] == waiting
    assert check(sweep, after=SETTLED - timedelta(seconds=1))[1]["new_docs"] == waiting
    assert titles(check(sweep, after=timedelta(seconds=1))[1]["new_docs"]["problems"]) == ["early__HLD", "late__HLD"]


def test_a_doc_that_moves_to_temp_before_a_check_is_not_checked(sweep: Sweep) -> None:
    """first__HLD moves before its first check, and second__HLD before its second."""
    new_docs(sweep, {"first__HLD": no_parent(), "second__HLD": no_parent()})
    set_authors(sweep, first__HLD="writer_manager", second__HLD="writer_manager")
    sweep.drive.folders["first__HLD"] = "temp"
    output = check(sweep, after=SETTLED)[1]
    assert (output["new_docs"]["checked"], output["new_docs"]["waiting"], titles(output["new_docs"]["problems"])) == (1, 0, ["second__HLD"])
    sweep.drive.folders["second__HLD"] = "temp/docs"
    for wait in (timedelta(0), DAY):
        assert (check(sweep, after=wait)[1]["new_docs"], sweep.messages) == (NO_PROBLEMS, [])


def test_a_doc_that_was_listed_before_is_not_new_when_it_comes_back_from_temp(sweep: Sweep) -> None:
    """old__HLD was there at the first run, and checked__HLD has had its only check."""
    sweep.drive.add("old__HLD", no_parent())
    new_docs(sweep, {"checked__HLD": no_parent()})
    assert titles(check(sweep, after=SETTLED)[1]["new_docs"]["problems"]) == ["checked__HLD"]
    for folder in ("temp", "tools/docs"):
        for title in ("old__HLD", "checked__HLD"):
            sweep.drive.folders[title] = folder
        for wait in (timedelta(0), SETTLED):
            assert (check(sweep, after=wait)[1]["new_docs"], sweep.messages) == (NO_PROBLEMS, [])


def test_a_page_in_temp_can_be_the_parent_of_a_new_doc(sweep: Sweep) -> None:
    sweep.drive.add("draft__list", page(parent="NN__AA", text=link_to("linked__list")), "temp")
    new_docs(sweep, {title: page("nn-leader", parent="draft__list") for title in ("linked__list", "unlinked__list")}, "agents")
    output = check(sweep, after=SETTLED)[1]
    (problem,) = output["new_docs"]["problems"]
    assert (output["new_docs"]["checked"], problem["doc"], problem["expected_parent"]) == (2, "unlinked__list", "draft__list")
    assert "doesn't link to it" in problem["missing"]


def test_a_run_that_checks_new_docs_still_dates_an_edit_in_temp(sweep: Sweep) -> None:
    sweep.drive.add("b__HLD", page(), "temp")
    sweep.run(*LAST_EDIT, "--check_new_docs")
    edited = sweep.drive.edit("b__HLD", page(text="New."))
    code, output = sweep.run(*LAST_EDIT, "--check_new_docs")
    assert (code, sweep.drive.texts["b__HLD"], output["new_docs"]) == (0, page(edited=tag(edited), text="New."), NO_PROBLEMS)


def test_a_doc_deleted_before_its_check_is_forgotten(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    for kept in (sweep.drive.texts, sweep.drive.folders, sweep.drive.modified):
        del kept["b__HLD"]
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"]) == (0, {"checked": 0, "waiting": 0, "problems": []})


def test_only_runs_with_the_option_list_new_docs(sweep: Sweep) -> None:
    sweep.run(*BOTH)
    assert not sweep.paths["new_docs_state"].exists()
    check(sweep)
    records = sweep.paths["new_docs_state"].read_bytes()
    sweep.drive.add("b__HLD", no_parent())
    sweep.run(*BOTH)
    assert (sweep.paths["new_docs_state"].read_bytes(), sweep.messages) == (records, [])
    assert check(sweep, after=SETTLED)[1]["new_docs"]["waiting"] == 1


def test_every_new_doc_is_checked_however_many_there_are(sweep: Sweep) -> None:
    docs = {f"doc_{number}__HLD": no_parent() for number in range(45)}
    new_docs(sweep, docs)
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"]["checked"], titles(output["new_docs"]["problems"])) == (0, 45, sorted(docs))
    (message,) = sweep.messages
    assert all(f"[{title}]" in message for title in docs) and len(alerts(sweep)) == 45


@pytest.mark.parametrize("problem", [True, False])
@pytest.mark.parametrize("dry_run", [(), ("--dry_run",)])
def test_a_message_makes_changed_true_though_no_header_is_written(sweep: Sweep, problem: bool, dry_run: tuple[str, ...]) -> None:
    new_docs(sweep, {"b__HLD": page() if problem else page(parent="a__HLD"), "b__prompt": page()})
    sweep.drive.edit("a__HLD", page(text=link_to("b__HLD")))
    output = check(sweep, *dry_run, after=SETTLED)[1]
    assert (output["written"], output["changed"]) == ([], problem)


@pytest.mark.parametrize("written", [True, False])
def test_after_a_failed_message_changed_is_true_only_if_a_header_was_written(sweep: Sweep, written: bool) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    sweep.drive.edit("a__HLD", page("tools-manager" if written else "tools_manager"))
    sweep.message_exit = 1
    output = check(sweep, after=SETTLED)[1]
    assert (titles(output["written"]), output["changed"]) == (["a__HLD"] if written else [], written)


def test_after_a_failed_message_the_docs_are_checked_and_sent_again(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent(), "c__HLD": no_parent()})
    sweep.message_exit = 1
    code, output = check(sweep, after=SETTLED)
    assert (code, len(sweep.messages), alerts(sweep)) == (2, 1, [])
    assert (output["new_docs"]["checked"], output["new_docs"]["waiting"]) == (2, 0)
    reason_with(output, "may not have arrived")
    sweep.message_exit = 0
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text=link_to("c__HLD")))
    sweep.drive.edit("c__HLD", page())
    code, output = check(sweep)
    assert (code, output["new_docs"]["checked"], titles(output["new_docs"]["problems"])) == (0, 2, ["b__HLD"])
    assert len(sweep.messages) == len(alerts(sweep)) == 1
    assert check(sweep, after=SETTLED)[1]["new_docs"]["checked"] == 0


def test_a_new_doc_that_cannot_be_read_is_checked_by_the_next_run(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent(), "c__HLD": no_parent()})
    sweep.drive.edit("b__HLD", no_parent())
    sweep.drive.edit("a__HLD", page("tools-manager"))
    sweep.drive.failures["get", "b__HLD"] = ["no access"] * 18
    code, output = check(sweep, after=SETTLED)
    assert (code, titles(output["new_docs"]["problems"]), titles(output["written"])) == (2, ["c__HLD"], ["a__HLD"])
    reason_with(output, "Not checked: b__HLD")
    assert (output["new_docs"]["checked"], output["new_docs"]["waiting"]) == (1, 0)
    sweep.drive.failures.clear()
    code, output = check(sweep)
    assert (code, output["new_docs"]["checked"], titles(output["new_docs"]["problems"])) == (0, 1, ["b__HLD"])


@pytest.mark.parametrize("damage", [b"", b"{", b"[]", b'"x"', b'{"caf\xe9": {}}'])
def test_a_damaged_file_of_new_docs_is_kept_and_the_header_writes_stay_done(sweep: Sweep, damage: bytes) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    sweep.paths["new_docs_state"].write_bytes(damage)
    sweep.drive.edit("a__HLD", page("tools-manager"))
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"], titles(output["written"]), sweep.messages) == (2, {}, ["a__HLD"], [])
    reason_with(output, str(sweep.paths["new_docs_state"]))
    assert sweep.paths["new_docs_state"].read_bytes() == damage


def test_new_docs_are_not_checked_when_the_header_writes_could_not_begin(sweep: Sweep) -> None:
    sweep.state.write_text("{")
    code, output = check(sweep)
    assert (code, "new_docs" in output, sweep.paths["new_docs_state"].exists()) == (2, False, False)


def test_a_dry_run_lists_the_problems_and_the_real_run_still_sends_them(sweep: Sweep) -> None:
    check(sweep, "--dry_run")
    assert not sweep.paths["new_docs_state"].exists()
    new_docs(sweep, {"b__HLD": no_parent()})
    records = sweep.paths["new_docs_state"].read_bytes()
    code, planned = check(sweep, "--dry_run", after=SETTLED)
    assert (code, titles(planned["new_docs"]["problems"]), sweep.messages, alerts(sweep)) == (0, ["b__HLD"], [], [])
    assert sweep.paths["new_docs_state"].read_bytes() == records
    assert check(sweep)[1]["new_docs"] == planned["new_docs"]
    assert len(sweep.messages) == len(alerts(sweep)) == 1


# --check_new_docs: who is told (3.5)


def created(title: str, agent: str | None) -> bytes:
    """A line of --created_docs."""
    return json.dumps({"doc_id": f"id-{title}", "title": title, "agent": agent}).encode()


def set_authors(sweep: Sweep, **agents: str) -> None:
    sweep.paths["created_docs"].write_bytes(b"".join(created(title, agent) + b"\n" for title, agent in agents.items()))


def told(sweep: Sweep) -> dict[str, str]:
    """The run's messages by recipient, of which each has one."""
    messages = {recipient(message): message for message in sweep.messages}
    assert len(messages) == len(sweep.messages)
    return messages


def routes(output: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {problem["doc"]: (problem["author"], problem["to"]) for problem in output["new_docs"]["problems"]}


def test_the_author_is_told_first_and_pinfo_manager_a_day_later(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent("nn-leader")})
    set_authors(sweep, b__HLD="writer_manager")
    code, output = check(sweep, after=timedelta(hours=3))
    assert (code, output["output_state"], output["changed"], routes(output)) == (0, "done", True, {"b__HLD": ("writer_manager", "writer_manager")})
    assert (output["new_docs"]["checked"], output["new_docs"]["waiting"]) == (1, 0)
    (message,) = sweep.messages
    assert recipient(message) == "writer_manager"
    assert all(
        words in message
        for words in ("[b__HLD](https://docs.google.com/document/d/id-b__HLD", "nn-leader", "no Parent", "tools__AA", "pinfo_manager", "a day from now")
    )
    assert "Please fix each one, or ask its Owner to" in message
    code, output = check(sweep, after=DAY - timedelta(seconds=1))
    assert (code, output["new_docs"], sweep.messages) == (0, {"checked": 0, "waiting": 1, "problems": []}, [])
    code, output = check(sweep, after=timedelta(seconds=1))
    assert (code, output["changed"], routes(output)) == (0, True, {"b__HLD": ("writer_manager", "pinfo_manager")})
    assert (output["new_docs"]["checked"], output["new_docs"]["waiting"]) == (1, 0)
    (message,) = sweep.messages
    assert recipient(message) == "pinfo_manager" and "writer_manager" in message
    for _ in range(2):
        assert (check(sweep, after=DAY)[1]["new_docs"], sweep.messages) == (NO_PROBLEMS, [])
    assert len(alerts(sweep)) == 2 and all(alert["time"] for alert in alerts(sweep))


def test_a_handoff_that_was_moved_to_its_folder_is_no_problem_at_the_next_check(sweep: Sweep) -> None:
    """A move changes only a doc's folder. The handoffs move before the first check, after it, and never."""
    early, late, never = docs = ("pinfo_manager__handoff", HANDOFF, "nn-leader__handoff")
    new_docs(sweep, {title: page(parent="agents_roster") for title in docs}, "agents")
    set_authors(sweep, **dict.fromkeys(docs, "writer_manager"))
    sweep.drive.folders[early] = HANDOFFS
    output = check(sweep, after=SETTLED)[1]
    assert routes(output) == dict.fromkeys((late, never), ("writer_manager", "writer_manager"))
    sweep.drive.folders[late] = HANDOFFS
    output = check(sweep, after=DAY)[1]
    assert (output["new_docs"]["checked"], routes(output)) == (2, {never: ("writer_manager", "pinfo_manager")})
    assert WRONG_FOLDER in output["new_docs"]["problems"][0]["missing"] and list(told(sweep)) == ["pinfo_manager"]


def test_the_second_check_looks_at_the_doc_as_it_is_then(sweep: Sweep) -> None:
    """fixed__HLD is right by then, other__HLD has another problem, deleted__HLD is gone, and right__prompt never had a problem."""
    docs = {title: no_parent() for title in ("fixed__HLD", "other__HLD", "deleted__HLD")}
    new_docs(sweep, {**docs, "right__prompt": page()})
    set_authors(sweep, **dict.fromkeys((*docs, "right__prompt"), "writer_manager"))
    assert titles(check(sweep, after=SETTLED)[1]["new_docs"]["problems"]) == sorted(docs)
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text=link_to("fixed__HLD")))
    for title in ("fixed__HLD", "other__HLD"):
        sweep.drive.edit(title, page())
    for kept in (sweep.drive.texts, sweep.drive.folders, sweep.drive.modified):
        del kept["deleted__HLD"]
    code, output = check(sweep, after=DAY)
    assert (code, output["new_docs"]["checked"], routes(output)) == (0, 2, {"other__HLD": ("writer_manager", "pinfo_manager")})
    assert "doesn't link to it" in output["new_docs"]["problems"][0]["missing"]
    assert list(told(sweep)) == ["pinfo_manager"]
    assert (check(sweep, after=DAY)[1]["new_docs"], sweep.messages) == (NO_PROBLEMS, [])


@pytest.mark.parametrize(
    "lines, author",
    [
        (None, ""),
        ([], ""),
        ([created("b__HLD2", "writer_manager")], ""),
        ([created("b__HLD", None)], ""),
        ([created("b__HLD", "writer_manager"), created("b__HLD", None)], ""),
        ([created("b__HLD", "pinfo_manager")], "pinfo_manager"),
        ([created("b__HLD", "gone_manager")], "gone_manager"),
    ],
)
def test_pinfo_manager_is_told_at_once_and_only_once_if_the_author_cannot_be(sweep: Sweep, lines: list[bytes] | None, author: str) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    if lines is not None:
        sweep.paths["created_docs"].write_bytes(b"\n".join(lines))
    code, output = check(sweep, after=SETTLED)
    assert (code, output["reasons"], routes(output), list(told(sweep))) == (0, [], {"b__HLD": (author, "pinfo_manager")}, ["pinfo_manager"])
    assert (check(sweep, after=DAY)[1]["new_docs"], sweep.messages) == (NO_PROBLEMS, [])


@pytest.mark.parametrize("separator", ["\u2028", "\u0085"])
def test_the_last_line_with_the_doc_counts_whatever_the_titles_hold(sweep: Sweep, separator: str) -> None:
    """nn-gdocs writes a title's line separators as they are, not escaped."""
    new_docs(sweep, {"b__HLD": no_parent()})
    odd = json.dumps({"doc_id": "id-odd", "title": f"One{separator}two", "agent": "second_manager"}, ensure_ascii=False).encode()
    lines = [odd, created("b__HLD", "second_manager"), created("b__HLD", "writer_manager"), created("c__HLD", "second_manager"), odd]
    sweep.paths["created_docs"].write_bytes(b"\n".join(lines) + b"\n")
    code, output = check(sweep, after=SETTLED)
    assert (code, output["reasons"], routes(output)) == (0, [], {"b__HLD": ("writer_manager", "writer_manager")})


@pytest.mark.parametrize(
    "bad", [None, b"{", b"[]", b'"x"', b"5", b"null", b"{}", b'{"agent": "x"}', b'{"doc_id": "x"}', b'{"doc_id": "x", "agent": "caf\xe9"}']
)
def test_a_damaged_file_of_authors_stops_the_check_until_it_is_repaired(sweep: Sweep, bad: bytes | None) -> None:
    """With bad None, the file is a folder. Otherwise bad is its line 4, after a title with a line separator. A file that isn't UTF-8 can't be read."""
    new_docs(sweep, {"b__HLD": no_parent()})
    path = sweep.paths["created_docs"]
    if bad is None:
        path.mkdir()
    else:
        odd = json.dumps({"doc_id": "id-odd", "title": "One\u2028two", "agent": None}, ensure_ascii=False).encode()
        path.write_bytes(b"\n".join([odd, created("b__HLD", "writer_manager"), odd, bad, odd]) + b"\n")
    sweep.drive.edit("a__HLD", page("tools-manager"))
    code, output = check(sweep, after=SETTLED)
    assert (code, output["new_docs"], titles(output["written"]), sweep.messages) == (2, {}, ["a__HLD"], [])
    reason = reason_with(output, str(path)).replace(str(path), "")
    assert bad is None or b"\xe9" in bad or re.search(r"\b4\b", reason)
    if bad is None:
        path.rmdir()
    set_authors(sweep, b__HLD="writer_manager")
    assert routes(check(sweep)[1]) == {"b__HLD": ("writer_manager", "writer_manager")}


def test_each_agent_gets_one_message_about_its_own_docs(sweep: Sweep) -> None:
    docs = ("one__HLD", "two__HLD", "three__HLD", "four__HLD")
    new_docs(sweep, {title: no_parent() for title in docs})
    set_authors(sweep, one__HLD="writer_manager", two__HLD="second_manager", three__HLD="writer_manager")

    def docs_told() -> dict[str, set[str]]:
        return {agent: set(re.findall(r"\[(\w+__HLD)\]", message)) for agent, message in told(sweep).items()}

    check(sweep, after=SETTLED)
    assert docs_told() == {"writer_manager": {"one__HLD", "three__HLD"}, "second_manager": {"two__HLD"}, "pinfo_manager": {"four__HLD"}}
    sweep.drive.add("five__HLD", no_parent())
    check(sweep, after=timedelta(hours=1))
    check(sweep, after=DAY)
    assert docs_told() == {"pinfo_manager": {"one__HLD", "two__HLD", "three__HLD", "five__HLD"}}
    assert all(author in sweep.messages[0] for author in ("writer_manager", "second_manager"))
    assert len(alerts(sweep)) == 8


@pytest.mark.parametrize("failure", [1, subprocess.TimeoutExpired("send", 60)])
@pytest.mark.parametrize("agent, doc", [("pinfo_manager", "one__HLD"), ("second_manager", "two__HLD"), ("writer_manager", "three__HLD")])
def test_a_failed_message_to_one_agent_leaves_the_others_told(sweep: Sweep, failure: int | Exception, agent: str, doc: str) -> None:
    new_docs(sweep, {title: no_parent() for title in ("one__HLD", "two__HLD", "three__HLD")})
    set_authors(sweep, two__HLD="second_manager", three__HLD="writer_manager")
    sweep.message_failures[agent] = failure
    code, output = check(sweep, after=SETTLED)
    assert (code, output["changed"], set(told(sweep)), len(alerts(sweep))) == (2, True, {"pinfo_manager", "second_manager", "writer_manager"}, 2)
    assert agent in reason_with(output, "may not have arrived")
    sweep.message_failures.clear()
    code, output = check(sweep)
    assert (code, output["new_docs"]["checked"], list(told(sweep)), len(alerts(sweep))) == (0, 1, [agent], 3)
    assert {title: to for title, (_, to) in routes(output).items()} == {doc: agent}


def test_the_day_starts_with_the_message_that_reached_the_author(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    set_authors(sweep, b__HLD="writer_manager")
    sweep.message_exit = 1
    check(sweep, after=SETTLED)
    sweep.message_exit = 0
    assert routes(check(sweep, after=2 * DAY)[1]) == {"b__HLD": ("writer_manager", "writer_manager")}
    assert check(sweep, after=DAY - timedelta(seconds=1))[1]["new_docs"] == {"checked": 0, "waiting": 1, "problems": []}
    assert routes(check(sweep, after=timedelta(seconds=1))[1]) == {"b__HLD": ("writer_manager", "pinfo_manager")}


@pytest.mark.parametrize("unreadable, checked", [(True, 0), (False, 1)])
def test_a_second_check_that_failed_is_made_again_by_the_next_run(sweep: Sweep, unreadable: bool, checked: int) -> None:
    """Either the doc can't be read, or the message to pinfo_manager fails."""
    new_docs(sweep, {"b__HLD": no_parent()})
    set_authors(sweep, b__HLD="writer_manager")
    check(sweep, after=SETTLED)
    sweep.drive.edit("b__HLD", no_parent())
    if unreadable:
        sweep.drive.failures["get", "b__HLD"] = ["no access"] * 18
    sweep.message_exit = 1
    code, output = check(sweep, after=DAY)
    assert (code, output["new_docs"]["checked"], output["new_docs"]["waiting"]) == (2, checked, 0)
    reason_with(output, "Not checked: b__HLD" if unreadable else "may not have arrived")
    sweep.drive.failures.clear()
    sweep.message_exit = 0
    code, output = check(sweep)
    assert (code, routes(output)) == (0, {"b__HLD": ("writer_manager", "pinfo_manager")})
    assert "writer_manager" in told(sweep)["pinfo_manager"]
    assert check(sweep, after=DAY)[1]["new_docs"] == NO_PROBLEMS


def test_pinfo_manager_learns_which_author_was_told_though_the_files_have_changed(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    set_authors(sweep, b__HLD="writer_manager")
    check(sweep, after=SETTLED)
    sweep.paths["created_docs"].unlink()
    config = json.loads(sweep.paths["agents_config"].read_text())
    sweep.paths["agents_config"].write_text(json.dumps({**config, "agents": {"pinfo_manager": {}}}))
    check(sweep, after=DAY)
    assert "writer_manager" in told(sweep)["pinfo_manager"]


def test_a_dry_run_before_either_check_changes_nothing(sweep: Sweep) -> None:
    new_docs(sweep, {"b__HLD": no_parent()})
    set_authors(sweep, b__HLD="writer_manager")
    for wait, to, sent in ((SETTLED, "writer_manager", 0), (DAY, "pinfo_manager", 1)):
        records = sweep.paths["new_docs_state"].read_bytes()
        planned = check(sweep, "--dry_run", after=wait)[1]
        assert (planned["changed"], routes(planned), sweep.messages) == (True, {"b__HLD": ("writer_manager", to)}, [])
        assert (sweep.paths["new_docs_state"].read_bytes(), len(alerts(sweep))) == (records, sent)
        assert check(sweep)[1]["new_docs"] == planned["new_docs"]
        assert list(told(sweep)) == [to]


def test_records_from_before_authors_were_told_still_work(sweep: Sweep) -> None:
    for title in ("b__HLD", "checked__HLD"):
        sweep.drive.add(title, no_parent())
    set_authors(sweep, b__HLD="writer_manager", checked__HLD="writer_manager")
    records = dict.fromkeys((f"id-{title}" for title in sweep.drive.texts), "done")
    sweep.paths["new_docs_state"].write_text(json.dumps({**records, "id-b__HLD": "2026-12-20T20:00:00+00:00"}))
    assert check(sweep, after=SETTLED - timedelta(seconds=1))[1]["new_docs"] == {"checked": 0, "waiting": 1, "problems": []}
    assert routes(check(sweep, after=timedelta(seconds=1))[1]) == {"b__HLD": ("writer_manager", "writer_manager")}
    assert routes(check(sweep, after=DAY)[1]) == {"b__HLD": ("writer_manager", "pinfo_manager")}
    assert check(sweep, after=DAY)[1]["new_docs"] == NO_PROBLEMS


# The command as a real process, with the default paths

FAKE_NN_GDOCS = """#!{python}
import json, sys
assert sys.argv[1:3] == ["--account", "codex"]
if sys.argv[3] == "doc_change_list_apply":
    sys.exit(print('{{"output_state": "refused", "reasons": ["change 0: overlaps_pending_suggestion"]}}') or 1)
print(json.dumps({outputs!r}[sys.argv[3] if sys.argv[3] == "list-folder" else sys.argv[4]]))
"""


def write_fake_program(program: Path, drive: Drive) -> None:
    """An nn-gdocs that shows the drive as it is now, and refuses every change."""
    outputs = {"list-folder": drive(["list-folder", "F", "--drive_values"])}
    for title in drive.texts:
        calls = (["read", f"id-{title}", "--link_addresses"], ["export", f"id-{title}", "--pending-suggestions", "apply"], ["probe-doc", f"id-{title}"])
        outputs[f"id-{title}"] = {name: value for call in calls for name, value in drive(call).items()}
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(FAKE_NN_GDOCS.format(python=sys.executable, outputs=outputs))
    program.chmod(0o755)


def test_a_refused_write_has_the_reason_that_nn_gdocs_gave(sweep: Sweep, tmp_path: Path) -> None:
    sweep.paths["export_config"].write_text(sweep.paths["export_config"].read_text().replace('"claude"', '"codex"'))
    sweep.drive.add("a__HLD", page("tools-manager"))
    write_fake_program(tmp_path / "nn-gdocs", sweep.drive)
    options = [part for name, path in sweep.paths.items() if name not in ("new_docs_state", "created_docs") for part in (f"--{name}", str(path))]
    code = run_doc_header_sweep_cli(["--apply", "--field", "owner", "--nn-gdocs-bin", str(tmp_path / "nn-gdocs"), *options])
    output = json.loads(sweep.capsys.readouterr().out)
    assert (code, titles(output["refused"])) == (1, ["a__HLD"])
    assert "overlaps_pending_suggestion" in output["refused"][0]["why"]


def run_as_process(sweep: Sweep, home: Path, *arguments: str) -> tuple[int, dict[str, Any]]:
    """Runs the command with every path left at its default, below home."""
    for name, place in (("agents_config", ".config/nn-agents/nn-agents.json"), ("export_config", ".config/nedsnodes/docs-export.json")):
        (home / place).parent.mkdir(parents=True)
        (home / place).write_text(sweep.paths[name].read_text().replace('"claude"', '"codex"'))
    write_fake_program(home / ".local/share/nn-gdocs-venv/bin/nn-gdocs", sweep.drive)
    environment = {name: value for name, value in os.environ.items() if name != "NN_GDOCS_BIN"}
    repo = Path(__file__).resolve().parents[6]
    command = [sys.executable, "-m", "nn.pinfo.docs_system.doc_header_sweep", *arguments]
    done = subprocess.run(command, check=False, cwd=repo, env={**environment, "HOME": str(home)}, capture_output=True, text=True, timeout=60)
    return done.returncode, json.loads(done.stdout)


def test_the_command_as_a_real_process_uses_the_promised_default_paths(sweep: Sweep, tmp_path: Path) -> None:
    code, output = run_as_process(sweep, tmp_path, *LAST_EDIT, "--check_new_docs")
    assert (code, output["docs_first_seen"]) == (0, 4)
    for name in ("header_records.json", "new_doc_records.json"):
        assert (tmp_path / ".local/state/nn-agents/doc_header_sweep" / name).exists()


def test_the_default_file_of_authors_is_the_one_that_nn_gdocs_writes(sweep: Sweep, tmp_path: Path) -> None:
    """A dry run, so that the real program sends no message."""
    new_docs(sweep, {"b__HLD": no_parent()})
    set_authors(sweep, b__HLD="writer_manager")
    for name, place in (("new_docs_state", "nn-agents/doc_header_sweep/new_doc_records.json"), ("created_docs", "nn-gdocs/created_docs.jsonl")):
        path = tmp_path / ".local/state" / place
        path.parent.mkdir(parents=True)
        path.write_bytes(sweep.paths[name].read_bytes())
    code, output = run_as_process(sweep, tmp_path, *NEW_DOCS, "--dry_run")
    assert (code, routes(output)) == (0, {"b__HLD": ("writer_manager", "writer_manager")})
