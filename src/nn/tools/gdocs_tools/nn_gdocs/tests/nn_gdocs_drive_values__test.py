"""tools__contract, section 17: a doc's owner, last full review and approval, in Drive's file properties."""

from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path

import httpx
import pytest

OWNER, OTHER = "page_manager", "other_manager"
OLD, NOW = "2020-01-02T03:04Z", re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z")
BODY = "Some beta text.\nThe end.\n"
LONG = f"Parent: NN · Owner: {OWNER} · Status: #not_user_approved · #edit · #last_edit: {OLD} · #last_full_review: pending · #last_user_approval: pending\n"
LOG = ".local/state/NN_logs/tools/gdocs_tools/doc_drive_values.jsonl"
SAID = ["--approved_by_user", "Yes, that is fine", "--said_in", "session 1, 10:00Z"]
LIVE = ["doc_approval_record", "--tag", "live", *SAID]
WITHDRAW = ["doc_approval_record", "--withdraw", *SAID]


@pytest.fixture(autouse=True)
def config(google) -> None:
    path = Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agents": {OWNER: {}, OTHER: {}}}))


@pytest.fixture
def add(google):
    def add(header: str = LONG, **properties: str):
        doc = google.add(google.text(header), google.text(BODY))
        if properties:
            doc.drive["properties"] = {f"nn_{name}": value for name, value in properties.items()}
        return doc

    return add


@pytest.fixture
def run(google, run_command):
    return lambda argv, *more: run_command(argv[0], google.doc_id, *argv[1:], *more)


def _header(doc) -> str:
    return doc.text().removesuffix(BODY).strip()


def _properties(doc) -> dict[str, str]:
    return doc.drive.get("properties", {})


def _log() -> list[dict]:
    path = Path(os.environ["HOME"]) / LOG
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# What a read gives.


def test_a_read_takes_each_value_from_drive_first_and_else_from_the_header(add, run) -> None:
    add(LONG.replace("review: pending", f"review: {OLD}"), owner=OTHER, user_approval="2026-01-01")
    out = run(["read"]).out
    assert (out["owner"], out["owner_from"]) == (OTHER, "drive")
    assert out["last_full_review"] == {"time": OLD, "text_changed": None, "from": "header"}
    assert out["user_approval"] == {"time": "2026-01-01", "text_changed": None, "from": "drive"}
    assert "drive_values_error" not in out
    add()
    out = run(["read"]).out
    assert (out["owner"], out["owner_from"]) == (OWNER, "header")


def test_without_a_value_anywhere_a_read_gives_null(add, run) -> None:
    add("Parent: NN · #live\n")
    out = run(["read"]).out
    assert [out[name] for name in ("owner", "owner_from", "last_full_review", "user_approval")] == [None] * 4


@pytest.mark.parametrize("failure", [500, 429, httpx.ReadTimeout], ids=str)
def test_a_read_works_without_drive_and_says_that_the_values_are_not_known(google, add, run, failure) -> None:
    add()
    google.properties_failure = failure
    result = run(["read"])
    assert result.state == "ok" and "Some beta text." in result.out["text"]
    assert result.out["owner"] is None and result.out["drive_values_error"]
    assert google.properties_read == 1 and not google.waits  # an extra may not hold up the read


def test_the_mcp_read_and_a_trimmed_read_give_the_values_too(google, add, run, run_mcp_tool) -> None:
    add(owner=OTHER)
    assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)["owner"] == OTHER
    assert run(["read"], "--outline-only").out["owner"] == OTHER


def test_list_folder_gives_what_drive_holds_only_when_asked(google, add, run_command) -> None:
    add(owner=OTHER, owner_is_chosen="yes", last_full_review=f"{OLD} v1:0123456789abcdef").drive["parents"] = [google.nn_folder_id]
    [file] = run_command("list-folder", google.nn_folder_id, "--drive_values").out["files"]
    review = {"time": OLD, "fingerprint": "v1:0123456789abcdef"}
    assert file["drive_values"] == {"owner": OTHER, "owner_is_chosen": True, "last_full_review": review, "user_approval": None, "notified_agent_times": {}}
    [plain] = run_command("list-folder", google.nn_folder_id).out["files"]
    assert not {"drive_values", "properties"} & (set(plain) | {name for name in file if name == "properties"})


# The owner.


def test_an_owner_set_on_purpose_stays_until_it_is_released(add, run) -> None:
    doc = add()
    first = run(["doc_owner_set", "--owner", OTHER])
    assert (first.out["changed"], first.out["owner"], first.out["owner_is_chosen"]) == (True, OTHER, True)
    assert f"Owner: {OTHER} · Status" in _header(doc)
    kept = run(["doc_owner_set", "--folder_owner", OWNER])
    assert (kept.state, kept.out["changed"], kept.out["owner"]) == ("ok", False, OTHER)
    run(["doc_owner_set", "--release"])
    assert _properties(doc) == {"nn_owner": OTHER}
    run(["doc_owner_set", "--folder_owner", OWNER])
    assert _properties(doc) == {"nn_owner": OWNER} and _header(doc) == LONG.strip()
    assert [(entry["old"]["owner"], entry["new"]["owner"]) for entry in _log()] == [(None, OTHER), (OTHER, OTHER), (OTHER, OWNER)]


def test_an_owner_that_is_right_already_is_not_written_again(google, add, run) -> None:
    add(owner=OWNER)
    result = run(["doc_owner_set", "--folder_owner", OWNER])
    assert (result.state, result.out["changed"], google.writes_received, _log()) == ("ok", False, 0, [])


def test_a_header_without_an_owner_gets_none(add, run) -> None:
    doc = add("Parent: NN · #suggest\n")
    result = run(["doc_owner_set", "--owner", OTHER])
    assert (result.out["changed"], result.out["header_changes"], _header(doc)) == (True, [], "Parent: NN · #suggest")


def test_a_name_that_is_no_agent_is_an_error(google, add, run) -> None:
    add()
    assert run(["doc_owner_set", "--owner", "nobody"]).state == "error" and google.writes_received == 0


# The approval.


@pytest.mark.parametrize(
    ("before", "live", "withdrawn"),
    [
        ("Parent: NN · Status: #not_user_approved · #suggest", "Parent: NN · Status: #live · #suggest", "Parent: NN · Status: #not_user_approved · #suggest"),
        ("Parent: NN · #suggest", "Parent: NN · #live · #suggest", "Parent: NN · #suggest"),
        ("Parent: NN · #raw · #suggest", "Parent: NN · #live · #suggest", "Parent: NN · #suggest"),  # the old name of #not_user_approved
        ("#suggest", "#live · #suggest", "#suggest"),
        ("#aspirational · #suggest", "#live · #suggest", "#suggest"),
        ("Parent: NN\n#suggest", "Parent: NN\n#live · #suggest", "Parent: NN\n#suggest"),
        ("Parent: NN", "Parent: NN · #live", "Parent: NN"),
        ("#not_user_approved", "#live", "#not_user_approved"),
        ("Parent: NN\nRead to use: some_page", "Parent: NN · #live\nRead to use: some_page", "Parent: NN\nRead to use: some_page"),
    ],
)
def test_an_approval_and_its_withdrawal_change_the_tag_in_long_and_short_headers(google, add, run, before, live, withdrawn) -> None:
    doc = add(before + "\n")
    result = run(LIVE)
    assert result.state == "ok" and _header(doc) == live and not doc.suggestions
    assert re.fullmatch(rf"{NOW.pattern} v1:[0-9a-f]{{16}}", _properties(doc)["nn_user_approval"])
    assert run(["read"]).out["user_approval"]["text_changed"] is False
    assert run(WITHDRAW).state == "ok" and _header(doc) == withdrawn and _properties(doc) == {}
    assert [(entry["tag"], entry["approved_by_user"], entry["said_in"]) for entry in _log()] == [(tag, SAID[1], SAID[3]) for tag in ("live", "")]


def test_a_date_of_approval_in_the_header_follows(add, run) -> None:
    doc = add()
    run(LIVE)
    assert _header(doc).endswith(f"#last_user_approval: {_properties(doc)['nn_user_approval'].split()[0]}") and f"#last_edit: {OLD}" in _header(doc)
    run(WITHDRAW)
    assert _header(doc) == LONG.strip()


def test_a_new_tag_does_not_become_part_of_the_link_in_front_of_it(google, run) -> None:
    doc = google.add(google.text("Parent: "), google.text("NN", link="https://example.com/a"), google.text(f"\n{BODY}"))
    run(LIVE)
    assert _header(doc) == "Parent: NN · #live"
    assert "[NN](https://example.com/a) · #live" in run(["read"], "--link_addresses").out["text"]


@pytest.mark.parametrize("header", ["", "Parent: NN · #not_user_approved\nStatus: #live\n"], ids=["no_header", "two_tags"])
def test_an_approval_without_a_clear_place_for_its_tag_is_refused(google, add, run, header) -> None:
    doc = add(header)
    assert run(LIVE).state == "refused" and google.writes_received == 0 and not _properties(doc)


@pytest.mark.parametrize("place", ["on_it", "behind_it", "in_front_of_it", "at_the_end_of_a_line_without_one"])
def test_an_approval_is_refused_where_a_pending_suggestion_touches_the_tag(google, run, place) -> None:
    new = google.text("words", inserted_by="suggest.a")
    tag = {
        "on_it": [google.text("#not_user_approved", deleted_by="suggest.a")],
        "behind_it": [google.text("#not_user_approved"), new],
        "in_front_of_it": [new, google.text("#not_user_approved")],
        "at_the_end_of_a_line_without_one": [new],
    }[place]
    google.add(google.text("Parent: NN" if place.startswith("at_the_end") else "Parent: NN · "), *tag, google.text(f"\n{BODY}"))
    assert run(LIVE).state == "refused" and google.writes_received == 0


@pytest.mark.parametrize("line", ["Parent: NN\vBody text.", "Parent: NN\vStarts as #not_user_approved."])
def test_an_approval_leaves_text_behind_a_soft_line_break_alone(google, add, run, line) -> None:
    add(f"{line}\n")
    assert run(LIVE).state == "refused" and google.writes_received == 0


def test_a_new_tag_stands_behind_a_smart_chip_at_the_end_of_the_line(google, run) -> None:
    google.add(google.text("Parent: "), google.chip("richLink", "NN"), google.text(f"\n{BODY}"))
    assert run(LIVE).state == "ok" and "Parent: <chip: NN> · #live\n" in run(["read"]).out["text"]


def test_neither_an_approval_nor_its_withdrawal_leaves_a_tag_that_a_pending_line_break_hides(add, run) -> None:
    doc = add("Parent: NN · #live · #suggest Related: a\n", user_approval=OLD)
    run(["suggest-insert", "--after", "#suggest", "--text", "\n"])
    for command in (LIVE, WITHDRAW):
        assert run(command).state == "refused" and "#live" in _header(doc) and _properties(doc) == {"nn_user_approval": OLD}


def test_an_approved_plan_gets_the_other_tag(monkeypatch, add, run) -> None:
    doc = add()
    monkeypatch.setattr("sys.stdin", io.StringIO("Build it"))
    assert run(["doc_approval_record", "--tag", "aspirational", "--approved_by_user", "-", "--said_in", "a doc"]).state == "ok"
    assert "Status: #aspirational · #edit" in _header(doc)
    assert (_log()[0]["tag"], _log()[0]["approved_by_user"]) == ("aspirational", "Build it")


def test_an_approval_of_a_version_that_has_changed_is_a_conflict(google, add, run) -> None:
    doc = add()
    revision = run(["read"]).out["revision_id"]
    doc.someone_inserts("beta", "new ")
    assert run(LIVE, "--if_revision_id", revision).state == "conflict" and google.writes_received == 0


def test_an_approval_covers_the_text_that_was_there_when_its_tag_was_written(google, add, run) -> None:
    doc = add()

    def someone_edits() -> None:
        google.before_write = None
        doc.someone_inserts("beta", "new ")

    google.before_write = someone_edits
    assert run(LIVE).state == "ok"
    assert run(["read"]).out["user_approval"]["text_changed"] is False


def test_an_approval_from_before_has_only_its_time_and_never_replaces_a_later_one(add, run) -> None:
    doc = add("Parent: NN · #live\n")
    run(LIVE, "--time", "2025-01-02")
    assert _properties(doc) == {"nn_user_approval": "2025-01-02"}
    run(LIVE)
    later = _properties(doc)
    assert run(LIVE, "--time", "2025-01-02").out["changed"] is False and _properties(doc) == later


@pytest.mark.parametrize(("command", "tag"), [(LIVE, "user_approval"), (["doc_full_review_record"], "full_review")], ids=["approval", "review"])
def test_a_later_time_in_the_header_stays_when_drive_has_none(add, run, command, tag) -> None:
    doc = add(LONG.replace(f"#last_{tag}: pending", f"#last_{tag}: {OLD}"))
    out = run(command, "--time", "2019-01-02").out
    assert OLD in json.dumps(out) and f"#last_{tag}: {OLD}" in _header(doc) and list(_properties(doc).values()) == [OLD]


def test_a_later_time_that_the_user_sets_in_the_header_counts(add, run) -> None:
    doc = add(LONG.replace("review: pending", "review: 2021-01-01"), last_full_review=f"{OLD} v1:0123456789abcdef")
    assert run(["read"]).out["last_full_review"] == {"time": "2021-01-01", "text_changed": None, "from": "header"}
    run(["doc_full_review_record"], "--time", "2020-06-06")
    assert _properties(doc) == {"nn_last_full_review": "2021-01-01"} and "review: 2021-01-01" in _header(doc)


def test_the_time_of_a_review_that_has_a_fingerprint_does_not_take_it_away(add, run) -> None:
    doc = add()
    run(["doc_full_review_record"], "--fingerprint", "v1:0123456789abcdef", "--time", OLD)
    assert run(["doc_full_review_record"], "--time", OLD).out["changed"] is False and _properties(doc) == {"nn_last_full_review": f"{OLD} v1:0123456789abcdef"}


@pytest.mark.parametrize(("fast", "after"), [("pending", OLD), ("2020-05-05", "2020-05-05")])
def test_a_full_review_counts_as_a_fast_one_in_the_header(add, run, fast, after) -> None:
    doc = add(f"Parent: NN · #not_user_approved · #last_fast_review: {fast}\n")
    run(["doc_full_review_record"], "--time", OLD)
    assert _header(doc) == f"Parent: NN · #not_user_approved · #last_fast_review: {after}"


@pytest.mark.parametrize("time", ["2999-01-01", "2025-13-01", "yesterday", "2025-01-02T03:04"])
def test_a_time_that_is_wrong_or_in_the_future_is_an_error(google, add, run, time) -> None:
    add()
    assert run(LIVE, "--time", time).state == "error" and google.writes_received == 0


# Which text a review or an approval covers.


def test_a_pending_suggestion_changes_the_reviewed_text_but_not_the_approved_one(google, add, run) -> None:
    doc = add()
    run(LIVE)
    run(["doc_full_review_record"], "--fingerprint", run(["check_cold_read"]).out["fingerprint"])
    run(["suggest-replace", "--find", "beta", "--replace", "NEW"])
    for options in ([], ["--pending_suggestions", "apply"]):
        out = run(["read"], *options).out
        assert (out["last_full_review"]["text_changed"], out["user_approval"]["text_changed"]) == (True, False), options
    doc.someone_inserts("The end", "Now ")
    assert run(["read"]).out["user_approval"]["text_changed"] is True


def test_a_change_in_a_tab_below_another_changes_the_reviewed_and_the_approved_text(google, add, run) -> None:
    doc = add()
    google.add_tab(doc, google.text("Inner words.\n"), parent="t.0")
    run(LIVE)
    run(["doc_full_review_record"], "--fingerprint", run(["check_cold_read"]).out["fingerprint"])
    names = ("last_full_review", "user_approval")
    assert [run(["read"]).out[name]["text_changed"] for name in names] == [False, False]
    run(["edit-replace", "--tab", "t.second", "--find", "Inner", "--replace", "Other"])
    assert [run(["read"]).out[name]["text_changed"] for name in names] == [True, True]


def test_a_shorter_header_is_no_change_of_the_text(google, add, run) -> None:
    long = _read_fingerprint(add(LONG), run)
    assert _read_fingerprint(add("Parent: NN · #live · #suggest\n"), run) == long == _read_fingerprint(add("#live\n"), run)


def test_a_pending_line_break_in_the_header_hides_no_value_and_changes_no_approved_text(google, add, run) -> None:
    approved = add(LONG)
    run(LIVE)
    approval = _properties(approved)
    doc = add(LONG.replace("approval: pending", f"approval: {OLD}"))
    run(["suggest-insert", "--after", "Parent: NN", "--text", "\n"])
    assert doc.suggestions and run(["read"]).out["user_approval"]["time"] == OLD
    doc.drive["properties"] = approval
    assert run(["read"]).out["user_approval"]["text_changed"] is False
    split = _read_fingerprint(doc, run)
    assert split == _read_fingerprint(add(LONG), run)


def _read_fingerprint(_doc, run) -> str:
    return run(["check_cold_read"]).out["fingerprint"]


def test_a_review_is_recorded_with_the_fingerprint_of_what_was_read(add, run) -> None:
    doc = add()
    read = run(["check_cold_read"]).out["fingerprint"]
    doc.someone_inserts("beta", "new ")
    out = run(["doc_full_review_record"], "--fingerprint", read).out
    assert out["last_full_review"]["fingerprint"] == read and f"#last_full_review: {out['last_full_review']['time']}" in _header(doc)
    assert run(["read"]).out["last_full_review"]["text_changed"] is True


def test_a_fingerprint_of_another_form_is_an_error(google, add, run) -> None:
    add()
    assert run(["doc_full_review_record"], "--fingerprint", "abc").state == "error" and google.writes_received == 0


# Dry runs and failures.


@pytest.mark.parametrize("command", [LIVE, ["doc_owner_set", "--owner", OTHER], ["doc_full_review_record"]], ids=lambda command: command[0])
def test_a_dry_run_says_what_would_change_and_writes_nothing(google, add, run, command) -> None:
    add()
    out = run(command, "--dry-run").out
    assert (out["changed"], out["dry_run"], google.writes_received, _log()) == (True, True, 0, [])
    if command is LIVE:
        assert {"old": "#not_user_approved", "new": "#live"} in out["header_changes"]


def test_after_a_failure_at_drive_the_same_command_finishes(google, add, run) -> None:
    doc = add()
    google.next_write_failures = [None, 500]
    failed = run(LIVE)
    assert failed.state == "error" and "#live" in _header(doc) and not _properties(doc)
    assert run(LIVE).state == "ok" and "nn_user_approval" in _properties(doc)
    assert [entry["outcome"] for entry in _log()] == ["unconfirmed", "done"]


@pytest.mark.parametrize("is_pinned", [False, True], ids=["plain", "pinned"])
def test_an_approval_whose_header_change_got_no_answer_is_logged_and_can_be_finished(google, add, run, is_pinned) -> None:
    doc = add()
    google.write_failure, google.write_lands = httpx.ReadTimeout, True
    failed = run(LIVE, *(["--if_revision_id", run(["read"]).out["revision_id"]] if is_pinned else []))
    google.write_failure = None
    assert failed.state == "error" and "#live" in _header(doc) and not _properties(doc)
    assert "revision_id" in failed.reasons
    assert run(LIVE, *(["--if_revision_id", run(["read"]).out["revision_id"]] if is_pinned else [])).state == "ok"
    assert "nn_user_approval" in _properties(doc) and [entry["outcome"] for entry in _log()] == ["unconfirmed", "done"]


def test_the_log_says_that_an_account_without_the_right_changed_nothing(google, add, run) -> None:
    doc = add()
    google.write_failure = 403
    assert run(["doc_owner_set", "--owner", OWNER]).state == "error" and not _properties(doc)
    assert [entry["outcome"] for entry in _log()] == ["failed"]


def test_after_a_failure_at_drive_a_pinned_approval_finishes_with_the_version_that_the_reason_names(google, add, run) -> None:
    doc = add()
    google.next_write_failures = [None, 500]
    failed = run(LIVE, "--if_revision_id", run(["read"]).out["revision_id"])
    assert failed.state == "error" and not _properties(doc)
    revision = run(["read"]).out["revision_id"]
    assert f"--if_revision_id {revision}" in failed.reasons
    assert run(LIVE, "--if_revision_id", revision).state == "ok" and "nn_user_approval" in _properties(doc)


def test_the_other_properties_of_a_file_stay(add, run) -> None:
    doc = add()
    doc.drive["properties"] = {"someone_elses": "value"}
    run(["doc_owner_set", "--owner", OTHER])
    assert _properties(doc) == {"someone_elses": "value", "nn_owner": OTHER, "nn_owner_is_chosen": "yes"}


def test_an_older_approval_leaves_the_tag_of_the_later_one(google, add, run) -> None:
    header = LONG.replace("#not_user_approved", "#aspirational")
    doc = add(header, user_approval="2026-01-01T10:00Z")
    result = run([*LIVE, "--time", OLD])
    assert (result.state, result.out["user_approval"]["time"]) == ("ok", "2026-01-01T10:00Z"), result
    assert "#aspirational" in _header(doc) and "#live" not in _header(doc)


@pytest.mark.parametrize("behind", ["", " · #edit"])
def test_a_tag_behind_a_smart_chip_goes_and_the_chip_stays(google, run, behind) -> None:
    doc = google.add([*google.text("Parent: "), *google.chip("person", "NN"), *google.text(f"{behind}\n")], google.text(BODY))
    before = doc.text()
    assert run(LIVE).state == "ok" and "#live" in doc.text()
    assert run(WITHDRAW).state == "ok" and "#live" not in doc.text() and "nn_user_approval" not in _properties(doc)
    assert [token["kind"] for token in doc.tokens].count("chip") == 1 and doc.text().split() == before.split()


ROSTER_ROWS = f"| `{OTHER}` | Looks after pages. | yes |\n| `planned_manager` | Later. | not yet |\n"


@pytest.mark.parametrize(("agent", "state"), [(OTHER, "ok"), ("planned_manager", "error"), ("nobody", "error")])
def test_a_machine_without_a_list_of_agents_takes_the_live_ones_of_the_roster(add, run, tmp_path, monkeypatch, agent, state) -> None:
    (Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"folder_id": "Folder"}))
    (tmp_path / "roster.md").write_text(ROSTER_ROWS)
    monkeypatch.setattr("nn_gdocs.nn_agents_config.AGENTS_ROSTER", tmp_path / "roster.md")
    doc = add()
    assert run(["doc_owner_set", "--owner", agent]).state == state
    assert _properties(doc).get("nn_owner") == (OTHER if state == "ok" else None)


def test_the_roster_in_git_can_be_read(add, run) -> None:
    (Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json").write_text(json.dumps({"folder_id": "Folder"}))
    add()
    assert run(["doc_owner_set", "--owner", "tools_manager"]).state == "ok"
