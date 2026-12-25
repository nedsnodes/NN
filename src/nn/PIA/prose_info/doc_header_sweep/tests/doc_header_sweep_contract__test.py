"""Tests of doc_header_sweep against section 3 of prose_info__contract, beside the older tests. runner is a fake Drive that keeps what is written to it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep__cli import run_doc_header_sweep_cli
from nn.PIA.prose_info.docs_export.docs_export import DocsExportError

GOOGLE_DOC = "application/vnd.google-apps.document"
ROSTER = "| Agent | Area | Live? |\n| --- | --- | --- |\n| nn-leader | All | yes |\n| tools_manager | Tools | yes |\n| pia_manager | PIA | no |\n"
START = datetime(2026, 12, 20, 20, 0, tzinfo=UTC)
LAST_EDIT = ("--apply", "--field", "last_edit")
BOTH = (*LAST_EDIT, "--field", "owner")


def tag(time: datetime) -> str:
    return time.strftime("%Y-%m-%dT%H:%MZ")


def page(
    owner: str = "tools_manager", edited: str = "2026-12-20T20:00Z", text: str = "Text.", mode: str = "#edit", parent: str = "tools__AA", more: str = ""
) -> str:
    link = f"[{parent}](https://docs.google.com/document/d/id-{parent}/edit)"
    return f"Parent: {link} · Owner: {owner} · Status: #raw · {mode} · #last_edit: {edited}{more}\n\n---\n\n{text}\n"


class Drive:
    """Docs by title. A doc's ID is id-TITLE. with_suggestions holds texts with pending suggestions accepted."""

    def __init__(self) -> None:
        self.texts: dict[str, str] = {}
        self.folders: dict[str, str] = {}
        self.modified: dict[str, datetime] = {}
        self.with_suggestions: dict[str, str] = {}
        self.write_mode: dict[str, str] = {}
        self.failures: dict[tuple[str, str], list[str]] = {}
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
        if arguments[0] == "list-folder":
            self._fail_if_told("list-folder", "")
            stamp = {title: time.isoformat().replace("+00:00", "Z") for title, time in self.modified.items()}
            return {
                "files": [
                    {"id": f"id-{title}", "name": title, "mimeType": GOOGLE_DOC, "folder": folder, "modifiedTime": stamp[title]}
                    for title, folder in self.folders.items()
                ]
            }
        title = arguments[1].removeprefix("id-")
        if arguments[0] in ("read", "export"):
            self.calls.append(("get", title))
            self._fail_if_told("get", title)
            pending = self.with_suggestions.get(title, self.texts[title])
            if arguments[0] == "export":
                return {"export_mode": "x", "markdown": pending if arguments[-1] == "apply" else self.texts[title], "applied_suggestion_ids": []}
            text = self.texts[title] if pending == self.texts[title] else "[+SUGGESTED_INS:x]" + self.texts[title]
            header, line, _ = text.partition("\n---\n")
            return {"title": title, "text": text, "header_before_first_hr": header if line else "", "links": [], "suggestions": [], "comments": []}
        assert arguments[0] == "change-list-apply"
        command = "dry run" if "--dry-run" in arguments else "write"
        self.calls.append((command, title))
        self._fail_if_told(command, title)
        assert command == "dry run" or self.write_mode.get(title, "EDIT") == "EDIT", "it wrote a suggestion"
        lines = []
        text = self.texts[title]
        for change in json.loads(Path(arguments[arguments.index("--changes") + 1]).read_text(encoding="utf-8")):
            assert change["op"] == "replace" and change["occurrence"] == 1
            lines.append({"paragraph": text[: text.index(change["find"])].rpartition("\n")[2] + text[text.index(change["find"]) :].partition("\n")[0]})
            text = text.replace(change["find"], change["text"], 1)
        if command == "write":
            self.texts[title] = text
            self.modified[title] += timedelta(hours=1)
        stamp = None if command == "dry run" else {"action": "skipped_header_only"}
        return {"write_mode": self.write_mode.get(title, "EDIT"), "changes": lines, "last_edit": stamp}

    def _fail_if_told(self, command: str, title: str) -> None:
        if self.failures.get((command, title)):
            raise DocsExportError(self.failures[command, title].pop(0))

    def called(self, command: str) -> list[str]:
        return [title for name, title in self.calls if name == command]


class Sweep:
    """The command, run in this process on a Drive."""

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys, self.drive = capsys, Drive()
        self.paths = {name: tmp_path / f"{name}.json" for name in ("agents_config", "export_config", "settled_owners", "state")}
        self.paths["agents_config"].write_text('{"folder_id": "F", "agents_roster_id": "id-agents_roster", "scratchpad_id": "id-pad"}')
        export = {"account": "claude", "doc_export_map": {"id-README": "README.md", "id-exported__HLD": "src/nn/tools/docs/exported__HLD.md"}}
        self.paths["export_config"].write_text(json.dumps(export))
        self.paths["settled_owners"].write_text("{}")
        self.waits: list[float] = []
        self.messages: list[str] = []
        self.message_exit = 0

    @property
    def state(self) -> Path:
        return self.paths["state"]

    def run(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        self.drive.calls.clear()
        self.waits.clear()
        used = [name for name in self.paths if name != "state" or "--apply" in arguments]
        options = [part for name in used for part in (f"--{name}", str(self.paths[name]))]
        code = run_doc_header_sweep_cli([*arguments, *options], self.drive, self.waits.append, self._send)
        captured = self.capsys.readouterr()
        output = json.loads(captured.out)
        if code == 2:
            assert output["output_state"] == "error" and output["reasons"] and captured.err.strip()
        return code, output

    def _send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.messages.append(" ".join([*map(str, command), str(options.get("input", ""))]))
        return subprocess.CompletedProcess(command, self.message_exit, stdout="{}", stderr="")


@pytest.fixture
def sweep(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Sweep:
    return Sweep(tmp_path, capsys)


def titles(entries: list[dict[str, Any]]) -> list[str]:
    assert all(entry["doc_id"] == f"id-{entry['doc']}" for entry in entries)
    return sorted(entry["doc"] for entry in entries)


def fields_that_differ(output: dict[str, Any], title: str = "a__HLD") -> dict[str, str]:
    return {entry["field"]: entry["kind"] for entry in output["differences"] if entry["doc"] == title}


# Which docs, and what a header is (3.1)


def test_docs_that_are_left_out(sweep: Sweep) -> None:
    assert sweep.run()[1]["docs_read"] == 4
    for title, folder in [("old__HLD", "archived/tools"), ("NN Test — x", "tools"), ("pad", "tools"), ("README", "")]:
        sweep.drive.add(title, "No header.\n", folder)
    code, output = sweep.run()
    assert (code, output["output_state"], output["docs_read"], output["differences"]) == (0, "clean", 4, [])


@pytest.mark.parametrize("filler, found", [(6, True), (7, False)])
def test_a_header_has_at_most_8_lines_above_the_line(sweep: Sweep, filler: int, found: bool) -> None:
    first, *rest = page().replace("Owner: tools_manager · ", "").split("\n")
    sweep.drive.add("a__HLD", "\n\n".join([first, *["More."] * filler, "Owner: tools_manager"]) + "\n".join(rest))
    assert ("owner" not in fields_that_differ(sweep.run()[1])) is found


def test_without_a_line_the_header_is_the_first_run_of_header_lines(sweep: Sweep) -> None:
    lines = page().split("\n")[0].replace(" · ", "\n")
    sweep.drive.add("a__HLD", f"A title\n\n{lines}\n\nText.\n\nOwner: nobody\n")
    assert "owner" not in fields_that_differ(sweep.run()[1])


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
    sweep.drive.add("PIA__AA", page("pia_manager", parent="NN__AA"), "PIA")
    assert fields_that_differ(sweep.run()[1], "PIA__AA") == {"owner": "decide"}
    roster = sweep.drive.texts["agents_roster"]
    sweep.drive.with_suggestions["agents_roster"] = roster.replace("| PIA | no |", "| PIA | yes |")
    assert sweep.run()[0] == 0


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


def add_a_comment(drive: Drive) -> None:
    drive.edit("a__HLD", page())


def add_a_suggestion(drive: Drive) -> None:
    drive.edit("a__HLD", page())
    drive.with_suggestions["a__HLD"] = page(text="Suggested text.")


@pytest.mark.parametrize("change", [change_the_header, add_a_comment, add_a_suggestion])
def test_only_accepted_text_below_the_header_counts_as_an_edit(sweep: Sweep, change: Callable[[Drive], None]) -> None:
    sweep.run(*LAST_EDIT)
    change(sweep.drive)
    before = dict(sweep.drive.texts)
    code, output = sweep.run(*LAST_EDIT)
    assert (code, output["changed"], output["written"]) == (0, False, [])
    assert sweep.drive.texts == before


@pytest.mark.parametrize("minutes_later, moves", [(-60, False), (0, False), (1, False), (2, True), (3, True)])
def test_the_time_moves_forward_by_two_minutes_or_more(sweep: Sweep, minutes_later: int, moves: bool) -> None:
    sweep.run(*LAST_EDIT)
    modified = START + timedelta(days=1)
    now = tag(modified - timedelta(minutes=minutes_later))
    sweep.drive.edit("a__HLD", page(edited=now, text="New."))
    assert sweep.run(*LAST_EDIT)[1]["changed"] is moves
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(modified) if moves else now, text="New.")


@pytest.mark.parametrize("review", ["#last_fast_review", "#last_full_review", "#last_user_approval"])
def test_an_edit_then_reviewed_is_not_dated_after_the_review(sweep: Sweep, review: str) -> None:
    sweep.run(*LAST_EDIT)
    reviewed = START + timedelta(hours=5)
    sweep.drive.edit("a__HLD", page(text="New.", more=f" · {review}: {tag(reviewed)}"))
    sweep.run(*LAST_EDIT)
    (last_edit,) = [part for part in sweep.drive.texts["a__HLD"].split("\n")[0].split(" · ") if part.startswith("#last_edit: ")]
    assert last_edit <= f"#last_edit: {tag(reviewed)}"


def test_an_edit_after_an_older_review_is_dated_as_usual(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    more = f" · #last_fast_review: {tag(START - timedelta(hours=5))}"
    time = sweep.drive.edit("a__HLD", page(text="New.", more=more))
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.", more=more)


def test_a_plain_date_stays_until_the_text_changes(sweep: Sweep) -> None:
    sweep.drive.add("a__HLD", page(edited="2026-12-01"))
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(edited="2026-12-01"))
    assert sweep.run(*LAST_EDIT)[1]["changed"] is False
    time = sweep.drive.edit("a__HLD", page(edited="2026-12-01", text="New."), timedelta(days=2))
    sweep.run(*LAST_EDIT)
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")


def test_a_doc_with_no_last_edit_gets_none_and_an_unusable_one_waits(sweep: Sweep) -> None:
    without = page().replace(" · #last_edit: 2026-12-20T20:00Z", "")
    sweep.drive.add("b__HLD", without)
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("b__HLD", without.replace("Text.", "New."))
    sweep.drive.edit("a__HLD", page(edited="yesterday", text="New."))
    for _ in range(2):
        code, output = sweep.run(*LAST_EDIT)
        assert (code, output["changed"], titles(output["waiting"])) == (0, False, ["a__HLD"])
        assert output["waiting"][0]["why"]
    time = sweep.drive.edit("a__HLD", page(edited="pending", text="New."), timedelta(days=2))
    output = sweep.run(*LAST_EDIT)[1]
    assert (titles(output["written"]), output["waiting"]) == (["a__HLD"], [])
    assert sweep.drive.texts["a__HLD"] == page(edited=tag(time), text="New.")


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


@pytest.mark.parametrize("command", ["get", "dry run", "write"])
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
    assert (code, planned["output_state"], planned["dry_run"], titles(planned["written"])) == (0, "done", True, ["a__HLD"])
    assert (sweep.drive.texts, sweep.state.read_bytes(), sweep.drive.called("write"), sweep.messages) == (before, state, [], [])
    code, done = sweep.run(*BOTH)
    assert (code, done["dry_run"], done["written"]) == (0, False, planned["written"])


def test_a_first_dry_run_makes_no_state_file(sweep: Sweep) -> None:
    assert sweep.run(*LAST_EDIT, "--dry_run")[1]["docs_first_seen"] == 4
    assert not sweep.state.exists()


@pytest.mark.parametrize("damage", [b"", b"{", b"[]", b'"x"', b'{"caf\xe9": {}}', b'{"id-a__HLD": 5}'])
def test_a_damaged_state_file_is_kept_and_nothing_is_written(sweep: Sweep, damage: bytes) -> None:
    sweep.drive.edit("a__HLD", page("tools-manager"))
    sweep.state.write_bytes(damage)
    before = dict(sweep.drive.texts)
    assert sweep.run(*BOTH)[0] == 2
    assert (sweep.state.read_bytes(), sweep.drive.texts, sweep.drive.called("write")) == (damage, before, [])


# --post_problems


def test_reasons_are_sent_to_the_manager_but_a_refusal_is_not_a_reason(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.write_mode["a__HLD"] = "SUGGEST"
    assert sweep.run(*LAST_EDIT, "--post_problems")[0] == 1
    assert sweep.messages == []
    sweep.drive.failures["dry run", "a__HLD"] = ["nn-gdocs exited 2: HTTP 500"] * 9
    reasons = sweep.run(*LAST_EDIT, "--post_problems")[1]["reasons"]
    (message,) = sweep.messages
    assert "send_named_agent_message" in message and "prose_info_manager" in message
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
    assert "The next run tries again" in reason_with(sweep.run(*LAST_EDIT)[1], "Not read: a__HLD")


def test_a_write_that_may_have_landed_is_named_as_not_confirmed(sweep: Sweep) -> None:
    sweep.run(*LAST_EDIT)
    sweep.drive.edit("a__HLD", page(text="New."))
    sweep.drive.edit("tools__AA", page(parent="NN__AA", text="New."))
    sweep.drive.failures["write", "a__HLD"] = ["nn-gdocs ran past 120 seconds"]
    output = sweep.run(*LAST_EDIT)[1]
    reason_with(output, "Not confirmed as written: a__HLD")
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


@pytest.mark.parametrize("arguments", [(), BOTH])
def test_a_roster_without_a_live_leader_is_the_reason(sweep: Sweep, arguments: tuple[str, ...]) -> None:
    sweep.drive.texts["agents_roster"] = page("nn-leader", parent="NN__AA", text=ROSTER.replace("| All | yes |", "| All | no |"))
    reason_with(sweep.run(*arguments)[1], "no live nn-leader")


@pytest.mark.parametrize("owner, words", [("pia_manager", "pia_manager is not a live agent"), ("other_manager", "its folder says tools_manager")])
def test_why_an_owner_is_to_be_decided(sweep: Sweep, owner: str, words: str) -> None:
    sweep.drive.texts["agents_roster"] += "| other_manager | Other | yes |\n"
    sweep.drive.add("a__HLD", page(owner))
    (entry,) = sweep.run()[1]["differences"]
    assert (entry["doc"], entry["field"], entry["kind"]) == ("a__HLD", "owner", "decide")
    assert words in entry["why"]


# The command as a real process, with the default paths

FAKE_NN_GDOCS = """#!{python}
import json, sys
assert sys.argv[1:3] == ["-a", "claude"]
print(json.dumps({outputs!r}[sys.argv[3] if sys.argv[3] == "list-folder" else sys.argv[4]]))
"""


def test_the_command_as_a_real_process_uses_the_promised_default_paths(sweep: Sweep, tmp_path: Path) -> None:
    home = tmp_path / "home"
    for name, place in (("agents_config", ".config/nn-agents/nn-agents.json"), ("export_config", ".config/nedsnodes/docs-export.json")):
        (home / place).parent.mkdir(parents=True)
        (home / place).write_bytes(sweep.paths[name].read_bytes())
    outputs = {"list-folder": sweep.drive(["list-folder", "F"])}
    for title in sweep.drive.texts:
        outputs[f"id-{title}"] = {**sweep.drive(["read", f"id-{title}"]), **sweep.drive(["export", f"id-{title}", "--pending-suggestions", "apply"])}
    program = home / ".local/share/nn-gdocs-venv/bin/nn-gdocs"
    program.parent.mkdir(parents=True)
    program.write_text(FAKE_NN_GDOCS.format(python=sys.executable, outputs=outputs))
    program.chmod(0o755)
    environment = {name: value for name, value in os.environ.items() if name != "NN_GDOCS_BIN"}
    repo = Path(__file__).resolve().parents[6]
    command = [sys.executable, "-m", "nn.PIA.prose_info.doc_header_sweep", *LAST_EDIT]
    done = subprocess.run(command, check=False, cwd=repo, env={**environment, "HOME": str(home)}, capture_output=True, text=True, timeout=60)
    assert (done.returncode, json.loads(done.stdout)["docs_first_seen"]) == (0, 4)
    assert (home / ".local/state/nn-agents/doc_header_sweep/header_records.json").exists()
