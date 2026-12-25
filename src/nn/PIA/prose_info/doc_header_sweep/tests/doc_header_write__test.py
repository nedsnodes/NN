import json
import subprocess
from pathlib import Path

import pytest

from nn.PIA.prose_info.doc_header_sweep import doc_header_write
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep import GOOGLE_DOC_MIME_TYPE
from nn.PIA.prose_info.doc_header_sweep.doc_header_sweep__cli import run_doc_header_sweep_cli
from nn.PIA.prose_info.docs_export.docs_export import DocsExportError

ROSTER = "| Agent Name | Area | Live? |\n| --- | --- | --- |\n| nn-leader | All | yes |\n| tools_manager | Tools | yes |\n"
BOTH = ("--field", "owner", "--field", "last_edit")
DAY_1, DAY_2 = "2026-12-20T20:00:00.000Z", "2026-12-24T20:00:00.000Z"
TIME_2 = "2026-12-24T20:00Z"  # DAY_2, as the tag holds it


def page(owner="tools_manager", date="2026-12-20", text="Text.", tag="#last-edit") -> str:
    return f"Parent: tools__AA · Owner: {owner} · Status: #raw · #edit · {tag}: {date}\n\n---\n\n{text}\n"


class FakeDrive:
    """Docs by name, which is also the doc ID. It writes header changes as nn-gdocs does, and moves the modified time."""

    def __init__(self):
        self.texts = {"agents_roster": page("nn-leader") + ROSTER, "tools__AA": page(), "a__HLD": page()}
        self.modified = dict.fromkeys(self.texts, DAY_1)
        self.write_modes: dict[str, str] = {}
        self.paragraphs: dict[str, str] = {}
        self.failures: dict[tuple[str, str], str] = {}  # (command, doc) -> error
        self.date_action = "skipped_header_only"
        self.list_lags = False  # Drive's list shows a write's modified time only minutes later
        self.calls: list[tuple[str, str]] = []

    def edit(self, name, text, modified=DAY_2):
        self.texts[name], self.modified[name] = text, modified

    def __call__(self, arguments):
        if arguments[0] == "list-folder":
            return {
                "files": [
                    {"id": name, "name": name, "mimeType": GOOGLE_DOC_MIME_TYPE, "folder": "" if name == "agents_roster" else "tools", "modifiedTime": time}
                    for name, time in self.modified.items()
                ]
            }
        name, dry = arguments[1], "--dry-run" in arguments
        command = "dry-run" if dry else arguments[0]
        self.calls.append((command, name))
        if (command, name) in self.failures:
            raise DocsExportError(self.failures[command, name])
        if command == "export":
            return {"markdown": self.texts[name]}
        results = []
        for change in json.loads(Path(arguments[arguments.index("--changes") + 1]).read_text(encoding="utf-8")):
            assert change["find"] in self.texts[name] and change["occurrence"] == 1
            if not dry:
                time = self.modified[name] if self.list_lags else "2026-12-25T07:31:00.000Z"
                self.edit(name, self.texts[name].replace(change["find"], change["text"], 1), time)
            results.append({"paragraph": self.paragraphs.get(name, self.texts[name].splitlines()[0])})
        return {
            "write_mode": self.write_modes.get(name, "EDIT"),
            "output_state": "applied",
            "changes": results,
            "last_edit": {"action": self.date_action},
            "reasons": [],
            "warnings": [],
        }

    def count(self, command):
        return sum(call[0] == command for call in self.calls)


@pytest.fixture
def drive():
    return FakeDrive()


@pytest.fixture
def apply(drive, tmp_path, capsys):
    agents, export, settled = (tmp_path / name for name in ("agents.json", "export.json", "settled.json"))
    settled.write_text("{}")
    agents.write_text(json.dumps({"folder_id": "F", "agents_roster_id": "agents_roster", "scratchpad_id": "S"}))
    export.write_text(json.dumps({"account": "claude", "doc_export_map": {"x": "src/nn/x.md"}}))
    messages = []

    def message(command, **options):
        messages.append((command, options["input"]))
        return subprocess.CompletedProcess(command, run.message_code, "{}", "no session")

    def run(*arguments):
        drive.calls.clear()
        paths = ["--state", str(run.state), "--agents_config", str(agents), "--export_config", str(export), "--settled_owners", str(settled)]
        code = run_doc_header_sweep_cli(["--apply", *arguments, *paths], drive, lambda _: None, message)
        return code, json.loads(capsys.readouterr().out)

    run.state, run.messages, run.message_code = tmp_path / "state" / "records.json", messages, 0
    return run


def test_first_run_only_records_then_unmodified_docs_are_not_read(drive, apply):
    code, output = apply(*BOTH)
    assert (code, output["output_state"], output["changed"], output["docs_read"], output["docs_first_seen"]) == (0, "done", False, 3, 3)
    code, output = apply(*BOTH)
    assert (code, output["changed"], output["docs_read"]) == (0, False, 0)
    assert drive.calls == [("export", "agents_roster")]  # the roster's table


@pytest.mark.parametrize(
    ("modified", "date", "tag", "expected"),
    [
        (DAY_2, "2026-12-20", "#last-edit", TIME_2),
        (DAY_2, "2026-12-20", "#last_edit", TIME_2),
        (DAY_2, "pending", "#last-edit", TIME_2),
        (DAY_2, "2026-12-24", "#last-edit", TIME_2),
        (DAY_2, "2026-12-20T09:00Z", "#last-edit", TIME_2),
        (DAY_2, "2026-12-24T19:58Z", "#last-edit", TIME_2),
        (DAY_2, "2026-12-24T19:59Z", "#last-edit", "2026-12-24T19:59Z"),  # nn-gdocs's own stamp, just before the minute changed
        ("2026-12-25T07:59:59.000Z", "2026-12-24", "#last-edit", "2026-12-25T07:59Z"),  # still the 24th in Pacific time
        # never back
        (DAY_2, "2026-12-26", "#last-edit", "2026-12-26"),
        ("2026-12-25T07:59:00.000Z", "2026-12-25", "#last-edit", "2026-12-25"),
        (DAY_2, "2026-12-24T20:01Z", "#last-edit", "2026-12-24T20:01Z"),
    ],
)
def test_text_edit_moves_the_time_forward_once(drive, apply, modified, date, tag, expected):
    apply(*BOTH)
    drive.edit("a__HLD", page(date=date, tag=tag, text="New text."), modified)
    code, output = apply(*BOTH)
    assert (code, output["changed"]) == (0, date != expected)
    assert drive.texts["a__HLD"] == page(date=expected, tag=tag, text="New text.")
    drive.modified["a__HLD"] = "2026-12-28T20:00:00.000Z"  # the write itself, or a later comment, moves only Drive's time
    code, output = apply(*BOTH)
    assert (code, output["changed"], output["docs_read"]) == (0, False, 1)


@pytest.mark.parametrize("value", ["2026-12-24T20:00", "2026-13-45T20:00Z", "2026-13-45", "soon", ""])
def test_unreadable_value_is_kept_and_so_is_the_change_until_it_is_pending(drive, apply, value):
    apply(*BOTH)
    before = json.loads(apply.state.read_text())["a__HLD"]
    drive.edit("a__HLD", page(date=value, text="New text."))
    for _ in range(2):  # a doc that waits is read again by every run
        code, output = apply(*BOTH)
        assert (code, output["output_state"], output["changed"], [row["doc"] for row in output["waiting"]]) == (0, "done", False, ["a__HLD"])
        assert json.loads(apply.state.read_text())["a__HLD"] == before
    drive.edit("a__HLD", page(date="pending", text="New text."))
    assert apply(*BOTH)[1]["waiting"] == [] and drive.texts["a__HLD"] == page(date=TIME_2, text="New text.")


@pytest.mark.parametrize("tag", ["#last_user_approval", "#last-user-approval", "#last-fast-review", "#last_full_review"])
@pytest.mark.parametrize(
    ("review", "expected"),
    [
        ("2026-12-24T15:00Z", "2026-12-24T15:00Z"),  # since the last run: writing it may be what moved Drive's time
        ("2026-12-20T19:00Z", TIME_2),  # before the last run, so the edit came after it
        ("2026-12-24T23:00Z", TIME_2),  # later than Drive's time
        ("2026-12-24", TIME_2),
        ("pending", TIME_2),
        ("2026-13-45T15:00Z", TIME_2),
    ],
)
def test_edit_is_dated_after_a_review_only_if_it_surely_came_after(drive, apply, tag, review, expected):
    apply(*BOTH)
    header = page(text="New.").replace("#edit", f"#edit · {tag}: {review}")
    drive.edit("a__HLD", header)
    apply(*BOTH)
    assert drive.texts["a__HLD"] == header.replace("#last-edit: 2026-12-20", f"#last-edit: {expected}")


def test_edit_that_nn_gdocs_stamped_keeps_its_time_when_an_approval_follows(drive, apply):
    apply(*BOTH)
    header = page(date="2026-12-24T14:50Z", text="New.").replace("#edit", "#edit · #last_user_approval: 2026-12-24T14:51Z")
    drive.edit("a__HLD", header)
    assert apply(*BOTH)[1]["changed"] is False and drive.texts["a__HLD"] == header


def test_approval_after_an_owner_fix_still_limits_the_time(drive, apply):
    drive.edit("a__HLD", page("tools-manager"), DAY_1)
    apply(*BOTH)  # fixes the Owner, and so has the next run read the doc again
    header = page(text="New.").replace("#edit", "#edit · #last_user_approval: 2026-12-24T15:00Z")
    drive.edit("a__HLD", header)
    apply(*BOTH)
    assert drive.texts["a__HLD"] == header.replace("#last-edit: 2026-12-20", "#last-edit: 2026-12-24T15:00Z")


def test_punctuation_after_the_date_is_kept(drive, apply):
    apply(*BOTH)
    drive.edit("a__HLD", page(date="2026-12-20, checked", text="New."))
    apply(*BOTH)
    assert drive.texts["a__HLD"] == page(date=f"{TIME_2}, checked", text="New.")


def test_owner_is_still_fixed_while_an_unreadable_value_waits(drive, apply):
    apply(*BOTH)
    drive.edit("a__HLD", page("tools-manager", date="soon", text="New."))
    output = apply(*BOTH)[1]
    assert (len(output["written"]), len(output["waiting"])) == (1, 1)
    output = apply(*BOTH)[1]
    assert (output["written"], len(output["waiting"])) == ([], 1)


def test_header_edit_does_not_move_the_date(drive, apply):
    apply(*BOTH)
    drive.edit("a__HLD", page().replace("#raw", "#live"))
    assert apply(*BOTH)[1]["changed"] is False


def test_missing_tag_is_never_added(drive, apply):
    drive.edit("a__HLD", page(tag="#other"))
    apply(*BOTH)
    drive.edit("a__HLD", page(tag="#other", text="New. #last-edit: 2026-12-01"))
    assert apply(*BOTH)[1]["changed"] is False


def test_owner_fix_and_date_go_in_one_write(drive, apply):
    apply(*BOTH)
    drive.edit("a__HLD", page("tools-manager", text="New. Owner: tools-manager"))
    code, output = apply(*BOTH)
    assert code == 0 and drive.count("change-list-apply") == 1 and len(output["written"][0]["changes"]) == 2
    assert drive.texts["a__HLD"] == page(date=TIME_2, text="New. Owner: tools-manager")


@pytest.mark.parametrize("fields", [BOTH, ("--field", "owner")])
@pytest.mark.parametrize("confirmed", [True, False])
def test_owner_is_read_again_after_a_write_that_drive_does_not_list_yet(drive, apply, monkeypatch, fields, confirmed):
    drive.list_lags = True
    drive.edit("a__HLD", page("tools-manager", text="Quoted: Owner: tools-manager"))
    apply("--field", "last_edit")
    run = drive.__call__

    def write_then_fail(arguments):
        output = run(arguments)
        if arguments[0] == "change-list-apply" and "--dry-run" not in arguments:
            raise DocsExportError("nn-gdocs exited 1 for x: unverified")
        return output

    if not confirmed:
        monkeypatch.setattr(FakeDrive, "__call__", lambda self, arguments: write_then_fail(arguments))
    assert apply(*fields)[0] == (0 if confirmed else 2)
    monkeypatch.undo()
    code, output = apply(*fields)
    assert (code, output["changed"], output["refused"], output["docs_read"]) == (0, False, [], 1)
    assert drive.texts["a__HLD"] == page(text="Quoted: Owner: tools-manager")


def test_state_file_that_cannot_be_saved_still_reports_what_was_written(drive, apply, monkeypatch):
    def fail(*_):
        raise OSError("disk full")

    drive.edit("a__HLD", page("tools-manager"))
    monkeypatch.setattr(doc_header_write, "write_file_atomically", fail)
    code, output = apply(*BOTH)
    assert (code, output["changed"], output["written"][0]["doc"]) == (2, True, "a__HLD") and "disk full" in output["reasons"][0]


def test_unreadable_state_file_is_kept(drive, apply):
    apply.state.mkdir(parents=True)
    code, output = apply(*BOTH)
    assert code == 2 and "keep the file" in output["reasons"][0] and "delete" not in output["reasons"][0]


@pytest.mark.parametrize("owner", ["nn-leader", "old-manager", ""])
def test_owner_a_person_must_decide_is_left_alone(drive, apply, owner):
    drive.edit("a__HLD", page(owner))
    code, output = apply("--field", "owner")
    assert (code, output["changed"], output["refused"]) == (0, False, [])


def test_owner_alone_keeps_no_state_so_no_text_edit_is_lost(drive, apply):
    apply(*BOTH)
    drive.edit("a__HLD", page("tools-manager", text="New."))
    apply("--field", "owner")
    assert drive.texts["a__HLD"] == page(text="New.")
    # The Owner write moved Drive's time, so the edit is dated then.
    assert apply("--field", "last_edit")[1]["written"][0]["changes"] == ["#last-edit: 2026-12-20 -> #last-edit: 2026-12-25T07:31Z"]


def test_dry_run_writes_neither_docs_nor_state(drive, apply):
    drive.edit("a__HLD", page("tools-manager"))
    code, output = apply(*BOTH, "--dry_run")
    assert (code, output["dry_run"], output["changed"], len(output["written"])) == (0, True, True, 1)
    assert drive.count("change-list-apply") == 0 and not apply.state.exists()


@pytest.mark.parametrize("cause", ["mode", "paragraph", "stamp", "exit 1"])
def test_refused_write_is_listed_and_tried_again(drive, apply, cause):
    apply(*BOTH)
    drive.edit("a__HLD", page(text="New."))
    if cause == "mode":
        drive.write_modes["a__HLD"] = "SUGGEST"
    elif cause == "paragraph":
        drive.paragraphs["a__HLD"] = "A quoted #last-edit: 2026-12-20"
    elif cause == "stamp":
        drive.date_action = "would_stamp"
    else:
        drive.failures["dry-run", "a__HLD"] = "nn-gdocs exited 1 for x: not_found"
    code, output = apply(*BOTH)
    assert (code, output["output_state"], output["changed"]) == (1, "refused", False)
    assert output["refused"][0]["doc"] == "a__HLD" and output["refused"][0]["why"] and drive.count("change-list-apply") == 0
    for changed in (drive.write_modes, drive.paragraphs, drive.failures):
        changed.clear()
    drive.date_action = "skipped_header_only"
    assert apply(*BOTH)[1]["changed"] is True and drive.texts["a__HLD"] == page(date=TIME_2, text="New.")


def test_unconfirmed_write_is_an_error_and_counts_toward_the_limit(drive, apply, monkeypatch):
    monkeypatch.setattr(doc_header_write, "MAX_DOCS_WRITTEN", 1)
    for name in ("a__HLD", "tools__AA"):
        drive.edit(name, page("tools-manager"))
    drive.failures["change-list-apply", "a__HLD"] = "nn-gdocs exited 1 for x: unverified"  # it may have landed
    code, output = apply(*BOTH)
    assert (code, output["refused"], [row["doc"] for row in output["left_over"]]) == (2, [], ["tools__AA"])
    assert "Not confirmed as written: a__HLD" in output["reasons"][0]


@pytest.mark.parametrize("command", ["export", "change-list-apply"])
def test_failed_doc_exits_2_and_the_next_run_finishes(drive, apply, command):
    apply(*BOTH)
    drive.edit("a__HLD", page(text="New."))
    drive.edit("tools__AA", page(text="New."))
    drive.failures[command, "a__HLD"] = "nn-gdocs exited 2 for x: HTTP 500"
    code, output = apply(*BOTH)
    assert (code, output["output_state"], [row["doc"] for row in output["written"]]) == (2, "error", ["tools__AA"])
    assert "a__HLD" in output["reasons"][0] and "next run" in output["reasons"][0]
    drive.failures.clear()
    assert [row["doc"] for row in apply(*BOTH)[1]["written"]] == ["a__HLD"]


def test_docs_over_the_limit_wait_for_the_next_run(drive, apply, monkeypatch):
    monkeypatch.setattr(doc_header_write, "MAX_DOCS_WRITTEN", 1)
    apply(*BOTH)
    for name in ("a__HLD", "tools__AA"):
        drive.edit(name, page(text="New."))
    code, output = apply(*BOTH)
    assert (code, [row["doc"] for row in output["written"]], [row["doc"] for row in output["left_over"]]) == (0, ["a__HLD"], ["tools__AA"])
    assert [row["doc"] for row in apply(*BOTH)[1]["written"]] == ["tools__AA"]


def test_doc_gone_from_the_folder_is_forgotten(drive, apply):
    apply(*BOTH)
    del drive.texts["a__HLD"], drive.modified["a__HLD"]
    apply(*BOTH)
    assert set(json.loads(apply.state.read_text())) == {"agents_roster", "tools__AA"}


@pytest.mark.parametrize("damaged", ["{", "[]", '{"a__HLD": {"owner_text": "x"}}'])
def test_damaged_state_file_stops_the_run_and_says_what_to_do(drive, apply, damaged):
    apply.state.parent.mkdir()
    apply.state.write_text(damaged)
    code, output = apply(*BOTH)
    assert code == 2 and drive.calls == [] and apply.state.read_text() == damaged
    assert str(apply.state) in output["reasons"][0] and "delete the file" in output["reasons"][0]


def test_problems_are_posted_only_when_the_run_could_not_finish(drive, apply):
    apply(*BOTH, "--post_problems")
    assert apply.messages == []
    drive.failures["export", "agents_roster"] = "HTTP 500"
    code, _ = apply(*BOTH, "--post_problems")
    assert code == 2 and "prose_info_manager" in apply.messages[0][0] and "HTTP 500" in apply.messages[0][1]
    apply(*BOTH, "--post_problems", "--dry_run")
    assert len(apply.messages) == 1
    apply.message_code = 1
    assert "couldn't tell prose_info_manager" in apply(*BOTH, "--post_problems")[1]["reasons"][-1]


@pytest.mark.parametrize(
    "arguments",
    [["--apply"], ["--apply", "--field", "parent"], ["--field", "last_edit"], ["--dry_run"], ["--post_problems"]],
)
def test_wrong_arguments_are_usage_errors(drive, arguments):
    with pytest.raises(SystemExit) as stopped:
        run_doc_header_sweep_cli(arguments, drive)
    assert stopped.value.code == 2 and drive.calls == []
