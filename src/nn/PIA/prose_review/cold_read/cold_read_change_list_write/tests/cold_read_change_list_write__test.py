import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from nn.PIA.prose_review.cold_read.cold_read_change_list_write import cold_read_change_list_write
from nn.PIA.prose_review.cold_read.cold_read_change_list_write.cold_read_change_list_write import (
    COLD_READ_READERS,
    ColdReadChangeListWriteError,
    ColdReadTarget,
    add_sentence_ids,
    build_about_document,
    build_change_list,
    build_cold_read_brief,
    build_cold_read_zero_context_pack,
    clean_anchor,
    describe_cold_read_target,
    find_header,
    locate_anchor,
    read_glossary_meanings,
    run_cold_read_change_list_write_cli,
    visible_text_from_gdocs_read,
)

DOC_TEXT = "Alpha beta gamma.\nDelta epsilon zeta. Eta theta iota.\nKappa lambda.\n"


ABOUT = describe_cold_read_target(ColdReadTarget(text=DOC_TEXT, doc=None, title="t", revision_id=None), {})
HEADER = "Parent: NN\\_\\_AA · Owner: x · Status: #aspirational · #last-edit: 2026-12-24 · #last_fast_review: 2026-12-24T15:36Z · #nonsuch"


def _answered(findings):
    return {"output_state": "answered", "answer": {"output_state": "answered", "findings": findings}, "cost_usd": 0.01, "wall_s": 1.0}


def _job_runner(records: dict):
    """A fake run_mini_agent_job: picks the record by which reader's prompt the brief starts with."""
    calls = []

    def run(setup, pack, brief, *, cwd, pack_dir):
        calls.append(brief)
        reader = "fast-clarify" if "[s1]" in brief else "defect-hunt"
        return records[reader]

    run.calls = calls
    return run


def _cli(tmp_path, argv, *, job_runner=None, runner=None):
    out = tmp_path / "cl.json"
    code = run_cold_read_change_list_write_cli(
        [*argv, "--change-list-file", str(out)],
        runner=runner or (lambda *a, **k: pytest.fail("nn-gdocs must not run")),
        job_runner=job_runner or (lambda *a, **k: pytest.fail("no reader should run")),
        nn_gdocs_bin=Path("/bin/nn-gdocs"),
        pack_dir=tmp_path / "packs",
        snapshots_dir=tmp_path / "snapshots",
    )
    return code, out


def _gdocs(payload, check=None):
    """A fake nn-gdocs that answers read with payload, and check_cold_read with check (default: never read, same revision)."""
    commands = []
    check = check or {"output_state": "never", "doc_id": "DOC9", "revision_id": payload.get("revision_id"), "text": "Accepted text.\n"}

    def run(cmd, **kw):
        commands.append(cmd)
        found = check if "check_cold_read" in cmd else payload
        return found if isinstance(found, subprocess.CompletedProcess) else subprocess.CompletedProcess(cmd, 0, json.dumps(found), "")

    run.commands = commands
    return run


def _doc_file(tmp_path):
    f = tmp_path / "doc.md"
    f.write_text(DOC_TEXT, encoding="utf-8")
    return f


def test_visible_text_drops_links_and_heading_marks():
    text = "## Steps\nSee [NN Home](https://docs.google.com/x) and [a](./b.md) and [c](../../d/e.md), not [x] alone.\n"
    assert visible_text_from_gdocs_read(text) == "Steps\nSee NN Home and a and c, not [x] alone.\n"


def test_add_sentence_ids_numbers_lines_and_sentences():
    assert add_sentence_ids("A one. B two.\n\n---\nC three.") == "[s1] A one. [s2] B two.\n\n---\n[s3] C three.\n"


def test_clean_anchor_strips_ids_quotes_and_non_text():
    assert clean_anchor('"[s2] Delta epsilon…"') == "Delta epsilon"
    assert clean_anchor(None) == ""


def test_locate_anchor_needs_exactly_one_match():
    assert locate_anchor("beta", DOC_TEXT) == (6, 10)
    assert locate_anchor("omega", DOC_TEXT) == "the anchor is not in the text"
    assert locate_anchor("a", "a a") == "the anchor occurs 2 times"
    assert locate_anchor("", DOC_TEXT) == "the anchor is empty"


def test_build_change_list_orders_merges_overlaps_and_lists_unplaced():
    target = ColdReadTarget(text=DOC_TEXT, doc="DOC1", title="t", revision_id="r")
    changes, unplaced = build_change_list(
        {
            "fast-clarify": [{"anchor": "Kappa lambda", "problem": "p1"}, {"anchor": "epsilon zeta", "problem": "p2", "confidence": "unsure"}],
            "defect-hunt": [{"anchor": "Delta epsilon", "problem": "p3"}, {"anchor": "missing", "problem": "p4"}],
        },
        target,
    )
    assert changes == [
        {
            "op": "comment",
            "doc": "DOC1",
            "find": "Delta epsilon zeta",
            "text": "Cold read (defect-hunt): p3\n\nCold read (fast-clarify): p2 (the reader was unsure)",
        },
        {"op": "comment", "doc": "DOC1", "find": "Kappa lambda", "text": "Cold read (fast-clarify): p1"},
    ]
    assert unplaced == [{"reader": "defect-hunt", "anchor": "missing", "problem": "p4", "reason": "the anchor is not in the text"}]


def test_brief_has_sentence_ids_only_for_fast_clarify():
    target = ColdReadTarget(text=DOC_TEXT, doc=None, title="t", revision_id=None)
    assert "[s1] Alpha" in build_cold_read_brief("fast-clarify", target, ABOUT)
    defect = build_cold_read_brief("defect-hunt", target, ABOUT)
    assert "[s1]" not in defect and "Alpha beta gamma." in defect and '"findings"' in defect


def test_file_with_findings_writes_change_list_and_exits_1(tmp_path):
    jr = _job_runner({"fast-clarify": _answered([{"anchor": "Eta theta iota", "problem": "unclear"}])})
    code, out = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=jr)
    assert code == 1
    assert json.loads(out.read_text()) == [{"op": "comment", "find": "Eta theta iota", "text": "Cold read (fast-clarify): unclear"}]


def test_clean_read_exits_0_with_empty_change_list(tmp_path, capsys):
    jr = _job_runner({"fast-clarify": _answered([])})
    code, out = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=jr)
    assert code == 0 and json.loads(out.read_text()) == []
    assert json.loads(capsys.readouterr().out)["output_state"] == "clean"


def test_reader_report_is_written_next_to_the_change_list_even_on_a_clean_read(tmp_path, capsys):
    record = {**_answered([]), "result": "## Question 1: What it says\n[s1]\n- alpha\n\n```json\n{}\n```"}
    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=_job_runner({"fast-clarify": record}))
    result = json.loads(capsys.readouterr().out)
    report = tmp_path / "cl__fast-clarify__report.md"
    assert code == 0 and result["readers"][0]["report_file"] == str(report)
    text = report.read_text(encoding="utf-8")
    assert "[s1] Alpha beta gamma." in text and "[s2] Delta epsilon zeta. [s3] Eta theta iota." in text
    assert text.index("[s3] Eta") < text.index("## Question 1: What it says")
    assert "report_file" in result["next"]


def test_unparsed_reader_still_gets_its_report_and_a_record_without_result_gets_none(tmp_path, capsys):
    jr = _job_runner(
        {
            "fast-clarify": {"output_state": "unparsed_answer", "result": "Looks fine.", "reasons": ["no JSON block"]},
            "defect-hunt": _answered([{"anchor": "Alpha beta", "problem": "p"}]),
        }
    )
    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path)), "--reader", "fast-clarify", "--reader", "defect-hunt"], job_runner=jr)
    rows = {r["reader"]: r for r in json.loads(capsys.readouterr().out)["readers"]}
    assert code == 2 and "Looks fine." in (tmp_path / "cl__fast-clarify__report.md").read_text(encoding="utf-8")
    assert "report_file" not in rows["defect-hunt"] and not (tmp_path / "cl__defect-hunt__report.md").exists()


def test_report_write_failure_is_an_error(tmp_path, capsys):
    (tmp_path / "cl__fast-clarify__report.md").mkdir()
    record = {**_answered([]), "result": "restatement"}
    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=_job_runner({"fast-clarify": record}))
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and "could not write the fast-clarify reader's report" in result["reasons"][0]


def test_only_unplaced_findings_still_count_as_findings(tmp_path):
    jr = _job_runner({"fast-clarify": _answered([{"anchor": "nowhere", "problem": "x"}])})
    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=jr)
    assert code == 1


def test_failed_reader_is_an_error_but_keeps_the_other_readers_changes(tmp_path, capsys):
    jr = _job_runner(
        {
            "fast-clarify": {"output_state": "unparsed_answer", "reasons": ["no JSON block"]},
            "defect-hunt": _answered([{"anchor": "Alpha beta", "problem": "p"}]),
        }
    )
    code, out = _cli(tmp_path, ["--file", str(_doc_file(tmp_path)), "--reader", "fast-clarify", "--reader", "defect-hunt"], job_runner=jr)
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and result["output_state"] == "error"
    assert "the fast-clarify reader failed (unparsed_answer): no JSON block" in result["reasons"][0]
    assert "Run the tool again once" in result["reasons"][0]
    assert len(json.loads(out.read_text())) == 1


def test_answer_without_findings_list_is_an_error_not_clean(tmp_path):
    jr = _job_runner({"fast-clarify": {"output_state": "answered", "answer": {"output_state": "answered"}}})
    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=jr)
    assert code == 2


def test_doc_is_read_through_nn_gdocs_as_visible_text(tmp_path):
    runner = _gdocs({"text": "## Head\nSee [NN Home](https://x.y/z) now.\n", "title": "T", "revision_id": "REV"})
    jr = _job_runner({"fast-clarify": _answered([{"anchor": "See NN Home now", "problem": "p"}])})
    code, out = _cli(tmp_path, ["--doc", "DOC9", "--account", "agy"], job_runner=jr, runner=runner)
    assert runner.commands[0] == ["/bin/nn-gdocs", "--account", "agy", "read", "DOC9"]
    assert code == 1
    assert json.loads(out.read_text())[0] == {"op": "comment", "doc": "DOC9", "find": "See NN Home now", "text": "Cold read (fast-clarify): p"}
    assert "[NN Home]" not in jr.calls[0] and "## Head" not in jr.calls[0]


def test_doc_read_failure_is_an_error_naming_the_check(tmp_path, capsys):
    def runner(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, "", "not found\n")

    code, out = _cli(tmp_path, ["--doc", "BAD"], runner=runner)
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and "read BAD exited 1: not found" in result["reasons"][0] and "auth status" in result["reasons"][0]
    assert not out.exists()


def test_doc_read_that_cannot_start_is_an_error(tmp_path):
    def runner(cmd, **kw):
        raise OSError("no such file")

    code, _ = _cli(tmp_path, ["--doc", "D"], runner=runner)
    assert code == 2


def test_missing_and_empty_files_are_errors(tmp_path):
    assert _cli(tmp_path, ["--file", str(tmp_path / "nope.md")])[0] == 2
    empty = tmp_path / "empty.md"
    empty.write_text("  \n")
    assert _cli(tmp_path, ["--file", str(empty)])[0] == 2


def test_unwritable_change_list_is_an_error(tmp_path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    jr = _job_runner({"fast-clarify": _answered([{"anchor": "Alpha beta", "problem": "p"}])})
    code = run_cold_read_change_list_write_cli(
        ["--file", str(_doc_file(tmp_path)), "--change-list-file", str(blocker / "cl.json")],
        runner=lambda *a, **k: None,
        job_runner=jr,
        nn_gdocs_bin=Path("/bin/nn-gdocs"),
        pack_dir=tmp_path,
    )
    assert code == 2 and any("could not write the change list" in reason for reason in json.loads(capsys.readouterr().out)["reasons"])


def test_dry_run_runs_no_reader_and_writes_nothing(tmp_path, capsys):
    code, out = _cli(tmp_path, ["--file", str(_doc_file(tmp_path)), "--reader", "defect-hunt", "--dry-run"])
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["dry_run"] is True and result["changed"] is True and not out.exists()
    assert result["planned_actions"][0].startswith("run the defect-hunt reader")
    assert any("cl__defect-hunt__report.md" in a for a in result["planned_actions"])
    assert any("cl__defect-hunt__brief.md" in a for a in result["planned_actions"])
    assert not list(tmp_path.glob("cl__*"))


def test_unexpected_exception_is_an_error(tmp_path):
    def boom(*a, **k):
        raise RuntimeError("kaput")

    assert _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=boom)[0] == 2


def test_bad_model_is_a_usage_error(tmp_path):
    with pytest.raises(SystemExit) as exc:
        _cli(tmp_path, ["--file", "x", "--model", "-bad"])
    assert exc.value.code == 2


@pytest.mark.parametrize("reader", sorted(COLD_READ_READERS))
def test_zero_context_brief_names_no_standing_context(reader):
    target = ColdReadTarget(text=DOC_TEXT, doc=None, title="t", revision_id=None)
    brief = build_cold_read_brief(reader, target, ABOUT, zero_context=True)
    for word in ("standing context (", "AGENTS.md", "NN Glossary", "NN_glossary", "NN Naming Rules", "naming_rules"):
        assert word not in brief
    assert "no standing context" in brief or "no repo, no glossary" in brief
    assert "Alpha beta gamma." in brief


@pytest.mark.parametrize("content", [None, b" \n", b"\xff\xfe"])
def test_an_unusable_zero_context_prompt_is_an_error_naming_it(tmp_path, monkeypatch, content):
    path = tmp_path / "x__zero_context__prompt.md"
    if content is not None:
        path.write_bytes(content)
    monkeypatch.setitem(cold_read_change_list_write.COLD_READ_ZERO_CONTEXT_READERS, "defect-hunt", path)
    target = ColdReadTarget(text=DOC_TEXT, doc=None, title="t", revision_id=None)
    with pytest.raises(ColdReadChangeListWriteError, match="x__zero_context__prompt.md"):
        build_cold_read_brief("defect-hunt", target, ABOUT, zero_context=True)


def test_an_unusable_zero_context_pack_file_is_an_error_naming_it(tmp_path, monkeypatch):
    monkeypatch.setattr(cold_read_change_list_write, "COLD_READ_ZERO_CONTEXT_PACK_FILE", tmp_path / "missing__prompt.md")
    with pytest.raises(ColdReadChangeListWriteError, match="missing__prompt.md"):
        build_cold_read_zero_context_pack()


def test_zero_context_run_sends_an_empty_pack_and_labels_comments(tmp_path, capsys):
    packs = []
    jr = _job_runner({"fast-clarify": _answered([{"anchor": "Eta theta iota", "problem": "unclear"}])})

    def run(setup, pack, brief, *, cwd, pack_dir):
        packs.append(pack.text)
        return jr(setup, pack, brief, cwd=cwd, pack_dir=pack_dir)

    code, out = _cli(tmp_path, ["--file", str(_doc_file(tmp_path)), "--zero-context"], job_runner=run)
    assert code == 1
    pack = "You are a mini-agent of kind cold-read. You have no standing context: no repo, no glossary and no other docs. "
    assert packs == [pack + "Your task brief follows as the user message.\n"]
    assert json.loads(capsys.readouterr().out)["context"] == "zero"
    assert json.loads(out.read_text())[0]["text"] == "Cold read (fast-clarify, zero-context): unclear"


def test_default_run_sends_the_minimal_context_pack(tmp_path, capsys):
    packs = []

    def run(setup, pack, brief, *, cwd, pack_dir):
        packs.append(pack.text)
        return _answered([])

    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=run)
    assert code == 0
    assert "===== FILE: AGENTS.md =====" in packs[0]
    assert json.loads(capsys.readouterr().out)["context"] == "minimal"


def _about(text, title, meanings=None):
    return describe_cold_read_target(
        ColdReadTarget(text=text, doc=None, title=title, revision_id=None), read_glossary_meanings() if meanings is None else meanings
    )


def test_about_document_gives_the_title_subtype_header_and_tag_meanings_from_the_glossary():
    about = _about(f"{HEADER}\n\n---\nBody with #live in it.\n", "information_architecture__AA")
    meanings = read_glossary_meanings()
    assert about.subtype == "__AA" and about.subtype_meaning == meanings["__aa"]
    assert about.tag_meanings == {
        "#aspirational": meanings["#aspirational"],
        "#last-edit": meanings["#last_edit"],
        "#last_fast_review": meanings["#last_fast_review"],
        "#nonsuch": None,
    }
    shown = build_about_document(about)
    assert shown.startswith("===== ABOUT THE DOCUMENT =====\n") and shown.endswith("\n===== END ABOUT THE DOCUMENT =====")
    assert f"\nKind: __AA: {meanings['__aa']}\n" in shown
    assert "Title: information_architecture__AA\n" in shown and "Header line: Parent: NN__AA · Owner: x" in shown
    assert f"- #aspirational: {meanings['#aspirational']}\n" in shown and "- #nonsuch: the glossary doesn't define it" in shown


@pytest.mark.parametrize(
    ("title", "subtype"),
    [
        ("a__HLD", "__HLD"),
        ("cold_read__fast_clarify__prompt", "__prompt"),
        ("dic__best-practices", "__best_practices"),
        ("glossary", None),
        ("x__odd", "__odd"),
    ],
)
def test_subtype_is_the_last_ending_of_the_title(title, subtype):
    about = _about("Body.\n", title)
    assert about.subtype == subtype
    assert (about.subtype_meaning is None) == (subtype in (None, "__odd", "__design_v2"))


@pytest.mark.parametrize(
    ("text", "header"),
    [
        ("Just prose.\nMore.\n", None),
        ("Owner: a word in the text, with no header.\n", None),
        ("Related: a · b\n\nProse.\n", None),
        ("Index: h · #suggest\n\nProse.\n", "Index: h · #suggest"),
        ("# NN\n\n**Index:** NN Home (#aspirational)\n\nProse.\n", "**Index:** NN Home (#aspirational)"),
        ("Index: h · Owner: x\nChildren: c\nRelated: r\n\nStatus of #live things\n", "Index: h · Owner: x\nChildren: c\nRelated: r"),
        ("Related: [a](#live)\n\nProse.\n", None),
        ("Parent: p · Owner: x · #edit\n\n- Last updated: today · Status: parked\n", "Parent: p · Owner: x · #edit"),
        ("Parent: p · Owner: x\nRelated: r\n\nProse.\nStatus: a · b\n", "Parent: p · Owner: x\nRelated: r"),
        ("# T\n\nIndex: h · #suggest\n\nOwner: x · Status: #live\n\n---\n\nStatus: #raw · body\n", "Index: h · #suggest\nOwner: x · Status: #live"),
        ("Parent: p · Owner: x\n\nBuilds: b\n\nRunbooks: none\n\nRelated: r\n\n---\nBody\n", "Parent: p · Owner: x\nBuilds: b\nRunbooks: none\nRelated: r"),
        ("1\n2\n3\n4\n5\nOwner: too late · #live\n", None),
        ("Owner: x · #live\n" + "Prose.\n" * 12 + "---\nMore.\n", "Owner: x · #live"),
        ("---\nname: a-skill\n---\nBody\n", None),
    ],
)
def test_find_header(text, header):
    assert find_header(text) == header


def test_a_google_docs_header_is_what_stands_above_its_first_rule(tmp_path, capsys):
    head = "Parent: [NN__AA](https://x.y/z#live) · Owner: x · Status: #raw\n\nBuilds: the tool.\n\nRelated: r\n\n\n"
    payload = {"text": f"{head}Status: #aspirational · a line of the body\n", "title": "a__HLD", "header_before_first_hr": head}
    code, _ = _cli(tmp_path, ["--doc", "DOC9", "--dry-run"], runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, json.dumps(payload), ""))
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["header"] == "Parent: NN__AA · Owner: x · Status: #raw\nBuilds: the tool.\nRelated: r"


def test_metadata_leaves_out_pending_suggestions_but_the_reader_still_sees_them(tmp_path, capsys):
    head = (
        "[+SUGGESTED_INS:Parent: [New__AA](https://x.y/n) · ]Index: [+SUGGESTED_LINK:[Home](https://x.y/h)] · Owner: x · "
        "Status: #raw · [-SUGGESTED_DEL:#suggest][+SUGGESTED_INS:#edit #nonsuch]\n\n"
    )
    payload = {"text": f"{head}Body.\n", "title": "a__HLD", "header_before_first_hr": head}
    jr = _job_runner({"fast-clarify": _answered([])})
    _cli(tmp_path, ["--doc", "D"], job_runner=jr, runner=_gdocs(payload))
    result = json.loads(capsys.readouterr().out)
    assert result["header"] == "Index: Home · Owner: x · Status: #raw · #suggest" and result["undefined"] == []
    assert "- #suggest:" in jr.calls[0] and "- #edit:" not in jr.calls[0] and "[+SUGGESTED_INS:#edit #nonsuch]" in jr.calls[0]


def test_title_with_a_google_doc_is_a_usage_error(tmp_path):
    with pytest.raises(SystemExit) as exc:
        _cli(tmp_path, ["--doc", "D", "--title", "x__AA"])
    assert exc.value.code == 2


def test_a_tag_inside_a_links_target_is_not_the_docs_tag():
    assert list(_about("Owner: x · Status: #raw\nRelated: [details](#live)\n", "t").tag_meanings) == ["#raw"]


def test_each_readers_brief_is_kept_for_another_companys_model(tmp_path, capsys):
    jr = _job_runner({"fast-clarify": _answered([])})
    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=jr)
    brief_file = tmp_path / "cl__fast-clarify__brief.md"
    assert code == 0 and json.loads(capsys.readouterr().out)["readers"][0]["brief_file"] == str(brief_file)
    kept = brief_file.read_text(encoding="utf-8")
    assert (
        kept.endswith("\n\n" + jr.calls[0]) and "===== FILE: AGENTS.md =====" in kept and "===== FILE: src/nn/PIA/glossaries/docs/NN_glossary.md =====" in kept
    )


def test_brief_write_failure_is_an_error(tmp_path, capsys):
    (tmp_path / "cl__fast-clarify__brief.md").mkdir()
    code, _ = _cli(tmp_path, ["--file", str(_doc_file(tmp_path))], job_runner=_job_runner({"fast-clarify": _answered([])}))
    assert code == 2 and "could not write the fast-clarify reader's brief" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_about_document_without_a_header_or_subtype_says_so():
    shown = build_about_document(_about("Body.\n", "t"))
    assert "Kind: its title names no subtype" in shown and "Header line: it has none" in shown and "- it has no tags" in shown


@pytest.mark.parametrize("zero_context", [False, True])
@pytest.mark.parametrize("reader", sorted(COLD_READ_READERS))
def test_every_brief_puts_the_metadata_before_the_document(reader, zero_context):
    target = ColdReadTarget(text=f"{HEADER}\n\nBody.\n", doc=None, title="x__AA", revision_id=None)
    brief = build_cold_read_brief(reader, target, describe_cold_read_target(target, read_glossary_meanings()), zero_context=zero_context)
    assert brief.index("Title: x__AA") < brief.index("- #aspirational:") < brief.index("===== TARGET DOCUMENT: x__AA")


def test_a_files_title_is_its_name_unless_title_is_given_and_the_output_reports_the_metadata(tmp_path, capsys):
    f = tmp_path / "some-page__hld.md"
    f.write_text(f"{HEADER}\n\nBody.\n", encoding="utf-8")
    assert _cli(tmp_path, ["--file", str(f), "--dry-run"])[0] == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["title"], result["subtype"], result["undefined"]) == ("some-page__hld", "__hld", ["#nonsuch"])
    assert result["header"].startswith("Parent: NN__AA")
    assert _cli(tmp_path, ["--file", str(f), "--title", "real__AA", "--dry-run"])[0] == 0
    assert json.loads(capsys.readouterr().out)["title"] == "real__AA"


def test_each_form_in_a_glossary_row_has_the_rows_meaning():
    meanings = read_glossary_meanings()
    assert not [term for term in meanings if "," in term]
    assert meanings["__handoff"] == meanings["nn_handoff"] and meanings["#deferred"] == meanings["__deferred"]
    about = _about(f"{HEADER} · #deferred\n\n---\nBody.\n", "x__handoff")
    assert about.subtype_meaning == meanings["__handoff"] and about.tag_meanings["#deferred"] == meanings["#deferred"]


@pytest.mark.parametrize("content", [None, b"no table here\n", b"\xff\xfe"])
def test_an_unusable_glossary_is_an_error_naming_it(tmp_path, content):
    path = tmp_path / "glossary.md"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(ColdReadChangeListWriteError, match="glossary.md"):
        read_glossary_meanings(path)


def test_an_unusable_about_document_prompt_is_an_error_naming_it(tmp_path, monkeypatch):
    monkeypatch.setattr(cold_read_change_list_write, "COLD_READ_ABOUT_DOCUMENT_FILE", tmp_path / "gone__prompt.md")
    with pytest.raises(ColdReadChangeListWriteError, match="gone__prompt.md"):
        build_about_document(ABOUT)


READ = {"text": "Owner: x\n\nBody [+SUGGESTED_INS:new].\n", "title": "T__AA", "revision_id": "REV"}


@pytest.fixture
def snapshots(tmp_path):
    (tmp_path / "snapshots").mkdir()
    return tmp_path / "snapshots"


def test_a_finished_read_saves_the_snapshot_that_check_cold_read_compares_with(tmp_path, capsys, snapshots, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    check = {"output_state": "never", "doc_id": "DOC9", "revision_id": "REV", "text": "Body new.\n"}
    runner = _gdocs(READ, subprocess.CompletedProcess([], 1, json.dumps(check), ""))  # exit 1: never read
    jr = _job_runner({"fast-clarify": _answered([{"anchor": "Body", "problem": "p"}]), "defect-hunt": _answered([])})
    argv = ["--doc", "https://docs.google.com/document/d/DOC9/edit", "--reader", "fast-clarify", "--reader", "defect-hunt", "--model", "claude-sonnet-5-6"]
    code, _ = _cli(tmp_path, argv, job_runner=jr, runner=runner)
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and result["snapshot_file"] == str(tmp_path / "snapshots" / "DOC9.json")
    record = json.loads((tmp_path / "snapshots" / "DOC9.json").read_text(encoding="utf-8"))
    assert datetime.fromisoformat(record.pop("read_at")).tzinfo is not None
    assert record == {
        "doc_id": "DOC9",
        "title": "T__AA",
        "revision_id": "REV",
        "text": "Body new.\n",
        "session_id": "s1",
        "readers": ["fast-clarify", "defect-hunt"],
        "model": "claude-sonnet-5-6",
        "context": "minimal",
    }


def test_no_snapshot_when_a_reader_fails_or_the_doc_is_exempt_or_on_a_dry_run(tmp_path, snapshots):
    failed = _job_runner({"fast-clarify": _answered([]), "defect-hunt": {"output_state": "error", "reasons": ["timed out"]}})
    assert _cli(tmp_path, ["--doc", "DOC9", "--reader", "fast-clarify", "--reader", "defect-hunt"], job_runner=failed, runner=_gdocs(READ))[0] == 2
    clean = _job_runner({"fast-clarify": _answered([])})
    assert _cli(tmp_path, ["--doc", "DOC9"], job_runner=clean, runner=_gdocs(READ, {"output_state": "exempt"}))[0] == 0
    assert _cli(tmp_path, ["--doc", "DOC9", "--dry-run"], runner=_gdocs(READ))[0] == 0
    assert list(snapshots.iterdir()) == []


def test_a_machine_without_the_snapshots_folder_saves_none_and_says_so(tmp_path, capsys):
    runner = _gdocs(READ)
    code, _ = _cli(tmp_path, ["--doc", "DOC9"], job_runner=_job_runner({"fast-clarify": _answered([])}), runner=runner)
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and "saved no snapshot" in result["warnings"][0] and len(runner.commands) == 1
    assert not (tmp_path / "snapshots").exists()


@pytest.mark.parametrize(
    ("check", "why"),
    [
        ({"output_state": "never", "doc_id": "DOC9", "revision_id": "LATER", "text": "x"}, "was edited while the tool was fetching it"),
        ({"output_state": "never", "doc_id": "DOC9", "revision_id": "REV"}, "gave no doc_id or text"),
        ({"output_state": "error", "reasons": ["Drive is down"]}, "(error: Drive is down)"),
        (subprocess.CompletedProcess([], 2, "", "Drive is down\n"), "check_cold_read DOC9 --with_text exited 2: Drive is down"),
    ],
)
def test_a_snapshot_that_cant_be_taken_stops_the_tool_before_any_reader_runs(tmp_path, capsys, snapshots, check, why):
    code, out = _cli(tmp_path, ["--doc", "DOC9"], runner=_gdocs(READ, check))
    assert code == 2 and why in json.loads(capsys.readouterr().out)["reasons"][0] and not out.exists()


def test_a_snapshot_that_cant_be_saved_is_an_error(tmp_path, capsys, snapshots):
    (snapshots / "DOC9.json").mkdir()
    code, out = _cli(tmp_path, ["--doc", "DOC9"], job_runner=_job_runner({"fast-clarify": _answered([])}), runner=_gdocs(READ))
    assert code == 2 and "could not save the cold-read snapshot" in json.loads(capsys.readouterr().out)["reasons"][0] and out.exists()


def test_no_snapshot_when_the_findings_could_not_be_written(tmp_path, snapshots):
    (tmp_path / "cl.json").mkdir()
    code, _ = _cli(tmp_path, ["--doc", "DOC9"], job_runner=_job_runner({"fast-clarify": _answered([])}), runner=_gdocs(READ))
    assert code == 2 and list(snapshots.iterdir()) == []


def test_a_dry_run_plans_the_snapshot_and_fails_as_the_real_run_would(tmp_path, capsys, snapshots):
    assert _cli(tmp_path, ["--doc", "DOC9", "--dry-run"], runner=_gdocs(READ))[0] == 0
    assert json.loads(capsys.readouterr().out)["planned_actions"][-1] == f"save what was read to {snapshots / 'DOC9.json'}"
    assert _cli(tmp_path, ["--doc", "DOC9", "--dry-run"], runner=_gdocs(READ, {"output_state": "error", "reasons": ["Drive is down"]}))[0] == 2


def test_a_doc_named_by_its_title_is_checked_by_its_id(tmp_path, snapshots):
    runner = _gdocs({**READ, "document_id": "DOC9"})
    assert _cli(tmp_path, ["--doc", "NN Glossary"], job_runner=_job_runner({"fast-clarify": _answered([])}), runner=runner)[0] == 0
    assert runner.commands[1][-3:] == ["check_cold_read", "DOC9", "--with_text"]
