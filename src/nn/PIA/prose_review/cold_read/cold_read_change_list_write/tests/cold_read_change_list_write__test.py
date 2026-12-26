"""Tests of prose_review__contract, section 1, through the command and the fakes that the contract names."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.PIA.prose_review.cold_read.cold_read_change_list_write.cold_read_change_list_write import run_cold_read_change_list_write_cli

REPO = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").exists())
MODULE = "nn.PIA.prose_review.cold_read.cold_read_change_list_write"
GLOSSARY = REPO / "src/nn/PIA/glossaries/docs/NN_glossary.md"
CONTEXT_FILES = [REPO / "AGENTS.md", GLOSSARY, REPO / "src/nn/PIA/naming__AA.md"]
TEXT = "Alpha beta gamma.\nDelta epsilon zeta. Eta theta iota.\nKappa lambda.\n"
BOTH = ("--reader", "fast-clarify", "--reader", "defect-hunt")
FAILED = {"output_state": "error", "reasons": ["it broke"]}
READER_FIELDS = {"readers", "changes", "unplaced", "change_list_file", "snapshot_file", "warnings", "next"}


def finding(anchor, problem="p", confidence="sure"):
    return {"anchor": anchor, "problem": problem, "confidence": confidence}


def answered(*findings, result="the whole reply"):
    return {"output_state": "answered", "answer": {"findings": list(findings)}, "result": result, "cost_usd": 0.1, "wall_s": 60}


def meaning(term):
    return re.search(rf"^\| `{re.escape(term)}`[^|]*\| (.+?) \|$", GLOSSARY.read_text(encoding="utf-8"), re.MULTILINE)[1]


class Tool:
    """Runs the command with fakes. records holds each reader's record; the fake tells the readers apart by the sentence ids."""

    def __init__(self, tmp_path, capsys):
        self.tmp_path, self.capsys = tmp_path, capsys
        self.out = tmp_path / "out" / "cl.json"
        self.snapshots = tmp_path / "snapshots"
        self.snapshot = self.snapshots / "DOC9.json"
        self.logs = tmp_path / "cold_read_reports"
        self.read = {"text": TEXT, "title": "a__HLD", "document_id": "DOC9", "revision_id": "REV", "header_before_first_hr": None}
        self.check = {"output_state": "never", "doc_id": "DOC9", "revision_id": "REV", "text": TEXT}
        self.check_exit = 1
        self.commands, self.timeouts, self.cwds, self.started, self.briefs = [], [], [], [], {}
        self.while_reading = lambda: None

    def nn_gdocs(self, cmd, **kwargs):
        self.commands.append(cmd)
        self.timeouts.append(kwargs["timeout"])
        assert kwargs["capture_output"] and kwargs["text"] and not kwargs["check"]
        found = self.check if "check_cold_read" in cmd else self.read
        if isinstance(found, Exception):
            raise found
        if isinstance(found, subprocess.CompletedProcess):
            return found
        return subprocess.CompletedProcess(cmd, self.check_exit if "check_cold_read" in cmd else 0, json.dumps(found), "")

    def run_raw(self, *argv, records=None):
        records = {"fast-clarify": answered(), "defect-hunt": answered()} | (records or {})
        self.started = []

        def job_runner(setup, pack, brief, *, cwd, pack_dir):
            reader = "fast-clarify" if "[s1]" in brief else "defect-hunt"
            self.started.append(reader)
            self.briefs[reader] = brief
            self.cwds.append((Path(cwd), list(Path(cwd).iterdir())))
            self.while_reading()
            if isinstance(records[reader], Exception):
                raise records[reader]
            return records[reader]

        return run_cold_read_change_list_write_cli(
            list(argv),
            runner=self.nn_gdocs,
            job_runner=job_runner,
            nn_gdocs_bin=Path("/fake/nn-gdocs"),
            pack_dir=self.tmp_path / "packs",
            snapshots_dir=self.snapshots,
        )

    def run(self, *argv, records=None):
        code = self.run_raw(*argv, "--change-list-file", str(self.out), records=records)
        shown = self.capsys.readouterr()
        result = json.loads(shown.out)
        assert result["output_state"] in {0: ["clean"], 1: ["findings_listed"], 2: ["error"]}[code]
        if code == 2:
            assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
            assert len(shown.err.splitlines()) == 1
        return code, result

    def file(self, *argv, text=TEXT, name="doc.md", records=None):
        path = self.tmp_path / name
        path.write_text(text, encoding="utf-8")
        return self.run("--file", str(path), *argv, records=records)

    def doc(self, *argv, records=None):
        return self.run("--doc", "DOC9", *argv, records=records)

    def logged(self):
        return sorted(path.read_text(encoding="utf-8") for path in self.logs.iterdir())

    def changes(self):
        return json.loads(self.out.read_text(encoding="utf-8"))

    def beside(self, reader, kind):
        return self.out.parent / f"cl__{reader}__{kind}.md"

    def tree(self):
        """Every file but the context pack, with its content."""
        return {str(p.relative_to(self.tmp_path)): p.read_bytes() for p in self.tmp_path.rglob("*") if p.is_file() and "packs" not in p.parts}

    def assert_stopped_before_the_readers(self, code, result):
        assert code == 2 and len(self.started) == 0
        assert set(result) == {"output_state", "reasons"}


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    return Tool(tmp_path, capsys)


# Arguments


@pytest.mark.parametrize(
    "argv",
    [
        ["--file", "x.md", "--change-list-file", "o.json", "--nonsuch"],
        ["--file", "x.md", "--change-list-file", "o.json", "--reader", "nonsuch"],
        ["--file", "x.md", "--doc", "D", "--change-list-file", "o.json"],
        ["--change-list-file", "o.json"],
        ["--file", "x.md"],
        ["--doc", "D", "--title", "t", "--change-list-file", "o.json"],
        *[["--file", "x.md", "--change-list-file", "o.json", f"--model={model}"] for model in ("", " ", "-m", " m", "m ")],
    ],
)
def test_a_bad_argument_exits_2_with_usage_on_stderr_and_no_json(tool, argv, monkeypatch):
    monkeypatch.chdir(tool.tmp_path)
    with pytest.raises(SystemExit) as stopped:
        tool.run_raw(*argv)
    shown = tool.capsys.readouterr()
    assert stopped.value.code == 2 and shown.out == "" and "usage" in shown.err.lower()
    assert len(tool.started) == len(tool.commands) == 0


def test_help_exits_0(tool):
    with pytest.raises(SystemExit) as stopped:
        tool.run_raw("--help")
    assert stopped.value.code == 0 and "usage" in tool.capsys.readouterr().out.lower()


@pytest.mark.parametrize(
    ("argv", "readers"),
    [
        ([], ["fast-clarify"]),
        (["--reader", "defect-hunt"], ["defect-hunt"]),
        (BOTH, ["defect-hunt", "fast-clarify"]),
        (["--reader", "defect-hunt", "--reader", "defect-hunt"], ["defect-hunt"]),
    ],
)
def test_which_readers_run(tool, argv, readers):
    code, result = tool.file(*argv)
    assert code == 0 and sorted(tool.started) == readers == sorted(row["reader"] for row in result["readers"])


@pytest.mark.parametrize(
    ("name", "argv", "title"),
    [("some__HLD.md", [], "some__HLD"), ("notes.txt", [], "notes.txt"), ("a.b.md", [], "a.b"), ("x.md", ["--title", "real__AA"], "real__AA")],
)
def test_the_title_of_a_file(tool, name, argv, title):
    assert tool.file(*argv, name=name)[1]["title"] == title


@pytest.mark.parametrize(("argv", "account"), [([], "claude"), (["--account", "agy"], "agy")])
def test_the_calls_to_nn_gdocs(tool, argv, account):
    tool.snapshots.mkdir()
    url = "https://docs.google.com/document/d/DOC9/edit?tab=t.second"
    assert tool.run("--doc", url, *argv)[0] == 0
    start = ["/fake/nn-gdocs", "--account", account]
    assert [[str(word) for word in command] for command in tool.commands] == [
        [*start, "read", url, "--link_addresses"],
        [*start, "check_cold_read", "DOC9", "--with_text"],
    ]
    assert tool.timeouts == [120, 120]


def test_without_a_snapshots_directory_the_doc_is_only_read(tool):
    assert tool.doc()[0] == 0
    assert [command[3] for command in tool.commands] == ["read"]


# Results


@pytest.mark.parametrize(
    ("records", "code"),
    [
        ({}, 0),
        ({"fast-clarify": answered(finding("Alpha beta"))}, 1),
        ({"defect-hunt": answered(finding("not in the document"))}, 1),
        ({"fast-clarify": answered(finding("Alpha beta")), "defect-hunt": FAILED}, 2),
    ],
)
def test_the_exit_code_with_two_readers(tool, records, code):
    assert tool.file(*BOTH, records=records)[0] == code


@pytest.mark.parametrize(
    "record",
    [
        FAILED,
        {"output_state": "unparsed_answer", "result": "the whole reply", "reasons": ["no JSON"]},
        {**answered(finding("Alpha beta", "from the failed reader"), finding("nowhere")), "output_state": "timed_out", "reasons": ["slow"]},
        {"output_state": "answered", "answer": {}, "result": "the whole reply", "cost_usd": 0.1, "wall_s": 60},
        {"output_state": "answered", "answer": {"findings": None}, "result": "the whole reply", "cost_usd": 0.1, "wall_s": 60},
        {"output_state": "answered", "answer": {"findings": "none"}, "result": "the whole reply", "cost_usd": 0.1, "wall_s": 60},
        {"output_state": "answered", "answer": {"findings": {}}, "result": "the whole reply", "cost_usd": 0.1, "wall_s": 60},
    ],
    ids=["error", "unparsed", "failed but with findings", "no findings", "null findings", "findings is text", "findings is an object"],
)
def test_a_failed_reader_is_an_error_and_the_other_readers_findings_are_kept(tool, record):
    other = answered(finding("Kappa lambda", "kept"), finding("nowhere", "kept too"))
    code, result = tool.file(*BOTH, records={"fast-clarify": record, "defect-hunt": other})
    assert code == 2
    assert [change["text"] for change in tool.changes()] == ["Cold read (defect-hunt): kept"]
    assert [(item["reader"], item["problem"]) for item in result["unplaced"]] == [("defect-hunt", "kept too")]
    rows = {row["reader"]: row for row in result["readers"]}
    assert rows["fast-clarify"]["findings"] is None
    reasons = " ".join(result["reasons"])
    assert "fast-clarify" in reasons and "again" in reasons and all(cause in reasons for cause in record.get("reasons", []))
    if record["output_state"] != "answered":
        assert rows["fast-clarify"]["output_state"] == record["output_state"]
    assert (rows["defect-hunt"]["findings"], rows["defect-hunt"]["output_state"]) == (2, "answered")
    if "result" in record:
        assert "the whole reply" in Path(rows["fast-clarify"]["report_file"]).read_text(encoding="utf-8")


def test_when_every_reader_fails_the_change_list_is_empty(tool):
    code, result = tool.file(*BOTH, records={"fast-clarify": FAILED, "defect-hunt": FAILED})
    assert code == 2 and tool.changes() == [] and result["changes"] == 0 and result["unplaced"] == []


def test_a_job_runner_that_raises_is_an_error_and_nothing_is_written(tool):
    (tool.tmp_path / "doc.md").write_text(TEXT, encoding="utf-8")
    before = tool.tree()
    assert tool.file(*BOTH, records={"fast-clarify": RuntimeError("kaput"), "defect-hunt": answered(finding("Alpha beta"))})[0] == 2
    assert tool.tree() == before


def test_the_fields_for_a_google_doc(tool):
    tool.snapshots.mkdir()
    tool.read["header_before_first_hr"] = "Owner: x · Status: #raw #nonsuch\n"
    tool.read["title"] = "a__nonsuch"
    code, result = tool.doc("--model", "some-model", records={"fast-clarify": answered(finding("Alpha beta"), finding("nowhere", "lost"))})
    assert code == 1
    assert (result["doc"], result["file"], result["title"], result["subtype"]) == ("DOC9", None, "a__nonsuch", "__nonsuch")
    assert "Owner: x" in result["header"] and result["revision_id"] == "REV"
    assert sorted(result["undefined"]) == ["#nonsuch", "__nonsuch"]
    assert (result["model"], result["context"], result["changes"]) == ("some-model", "minimal", 1)
    (row,) = result["readers"]
    assert row == {
        "reader": "fast-clarify",
        "output_state": "answered",
        "findings": 2,
        "cost_usd": 0.1,
        "wall_s": 60,
        "brief_file": str(tool.beside("fast-clarify", "brief")),
        "report_file": str(tool.beside("fast-clarify", "report")),
    }
    (lost,) = result["unplaced"]
    assert (lost["reader"], lost["anchor"], lost["problem"]) == ("fast-clarify", "nowhere", "lost") and lost["reason"]
    assert result["change_list_file"] == str(tool.out) and result["snapshot_file"] == str(tool.snapshot)
    assert "warnings" not in result and "report_file" in result["next"]


def test_the_fields_for_a_file_given_by_a_relative_path(tool, monkeypatch):
    monkeypatch.chdir(tool.tmp_path)
    Path("doc.md").write_text(TEXT, encoding="utf-8")
    code = tool.run_raw("--file", "doc.md", "--change-list-file", "cl.json", "--zero-context")
    result = json.loads(tool.capsys.readouterr().out)
    assert code == 0
    assert (result["doc"], result["file"], result["title"], result["subtype"], result["header"], result["revision_id"]) == (
        None,
        "doc.md",
        "doc",
        None,
        None,
        None,
    )
    assert (result["undefined"], result["context"], result["unplaced"]) == ([], "zero", [])
    assert result["change_list_file"] == str(tool.tmp_path / "cl.json")
    assert result.get("snapshot_file") is None and "warnings" not in result and "report_file" in result["next"]


# Findings that are in the change list, in unplaced, and in both
LISTED = [[finding("Kappa lambda")], [finding("nowhere")], [finding("Kappa lambda"), finding("nowhere")]]


@pytest.mark.parametrize("findings", LISTED)
@pytest.mark.parametrize(("argv", "account"), [([], "claude"), (["--account", "codex"], "codex")])
def test_next_gives_the_command_that_applies_a_google_docs_change_list(tool, argv, account, findings):
    code, result = tool.doc(*argv, records={"fast-clarify": answered(*findings)})
    (command,) = re.findall(r"nn-gdocs[^`\n]*change-list-apply[^`\n]*", result["next"])
    words = shlex.split(command)
    assert code == 1 and words[1:5] == ["--account", account, "change-list-apply", "DOC9"]
    assert words[5:] == ["--changes", str(tool.out)]


@pytest.mark.parametrize("findings", LISTED)
def test_next_for_a_file_says_to_change_the_file_or_the_google_doc_it_is_exported_from(tool, findings):
    code, result = tool.file(records={"fast-clarify": answered(*findings)})
    assert code == 1 and str(tool.tmp_path / "doc.md") in result["next"]
    assert "yourself" in result["next"] and re.search(r"exported from a Google Doc.*change that doc", result["next"])
    assert "change-list-apply" not in result["next"]


@pytest.mark.parametrize("findings", LISTED)
@pytest.mark.parametrize("source", ["doc", "file"])
def test_next_says_to_triage_the_unplaced_findings_too(tool, source, findings):
    _, result = getattr(tool, source)(records={"fast-clarify": answered(*findings)})
    assert re.search(r"triage[^.:]*change list[^.:]*unplaced", result["next"])


def test_a_tag_the_glossary_defines_is_not_undefined_however_it_is_written(tool):
    header = "Owner: x · Status: #Raw · #last-edit: 2026-12-24 · #LAST_FAST_REVIEW: pending · #nonsuch\n\n---\nBody.\n"
    assert tool.file(text=header, name="a__hld.md")[1]["undefined"] == ["#nonsuch"]


def test_a_term_that_shares_its_glossary_row_is_defined_and_a_subtype_is_the_last_ending(tool):
    _, result = tool.file("--zero-context", text=f"Owner: x · Status: #raw · #deferred\n\n---\n{TEXT}", name="some__page__handoff.md")
    assert result["subtype"] == "__handoff" and result["undefined"] == []


def test_pending_suggestions_are_left_out_of_the_header_and_tags_but_the_reader_sees_them(tool):
    head = "[+SUGGESTED_INS:Parent: up · ]Owner: x · Status: #raw · [-SUGGESTED_DEL:#suggest][+SUGGESTED_INS:#edit #nonsuch]\n\n"
    tool.read |= {"text": f"{head}{TEXT}", "header_before_first_hr": head}
    _, result = tool.doc("--zero-context")
    assert "Owner: x" in result["header"] and "#suggest" in result["header"]
    assert not [part for part in ("Parent", "#edit", "#nonsuch", "SUGGESTED") if part in result["header"]]
    assert result["undefined"] == []
    brief = tool.beside("fast-clarify", "brief").read_text(encoding="utf-8")
    assert "#edit #nonsuch" in brief and meaning("#suggest") in brief


# The change list


@pytest.mark.parametrize(
    ("anchor", "find"),
    [
        ("Delta epsilon", "Delta epsilon"),
        ("[s2] Delta epsilon zeta. [s3] Eta theta", "Delta epsilon zeta. Eta theta"),
        ("Delta [s2] epsilon", "Delta epsilon"),
        ('"Delta epsilon…"', "Delta epsilon"),
        ("“...Kappa lambda. ”", "Kappa lambda"),
        ("gamma.\nDelta", "gamma.\nDelta"),
        ("a", None),
        ("nowhere", None),
        ("", None),
        ("[s2]", None),
        (" ... ", None),
        (None, None),
        (7, None),
        (["Delta"], None),
    ],
)
def test_a_finding_is_a_change_when_its_anchor_occurs_once_and_unplaced_otherwise(tool, anchor, find):
    code, result = tool.file(records={"fast-clarify": answered(finding(anchor, "why"))})
    assert code == 1
    if find is None:
        assert tool.changes() == []
        (item,) = result["unplaced"]
        assert (item["reader"], item["problem"]) == ("fast-clarify", "why") and item["reason"]
    else:
        assert tool.changes() == [{"op": "comment", "find": find, "text": "Cold read (fast-clarify): why"}]
        assert result["unplaced"] == []


def test_a_finding_without_an_anchor_is_unplaced(tool):
    _, result = tool.file(records={"fast-clarify": answered({"problem": "why"})})
    assert tool.changes() == [] and [item["problem"] for item in result["unplaced"]] == ["why"]


def test_a_sentence_id_is_removed_from_an_anchor_even_when_the_document_holds_it(tool):
    text = "See item [s12] here.\nKappa lambda.\n"
    _, result = tool.file("--reader", "defect-hunt", text=text, records={"defect-hunt": answered(finding("item [s12] here"))})
    assert tool.changes() == [] and len(result["unplaced"]) == 1


def test_changes_are_in_the_order_of_the_document_and_name_the_doc(tool):
    records = {
        "fast-clarify": answered(finding("Kappa lambda", "last"), finding("Alpha", "first")),
        "defect-hunt": answered(finding("Eta theta", "middle")),
    }
    assert tool.doc(*BOTH, records=records)[0] == 1
    assert tool.changes() == [
        {"op": "comment", "doc": "DOC9", "find": "Alpha", "text": "Cold read (fast-clarify): first"},
        {"op": "comment", "doc": "DOC9", "find": "Eta theta", "text": "Cold read (defect-hunt): middle"},
        {"op": "comment", "doc": "DOC9", "find": "Kappa lambda", "text": "Cold read (fast-clarify): last"},
    ]


@pytest.mark.parametrize(
    ("anchors", "find"),
    [
        (["Delta epsilon", "epsilon zeta"], "Delta epsilon zeta"),
        (["Delta epsilon zeta", "epsilon"], "Delta epsilon zeta"),
        (["epsilon", "epsilon"], "epsilon"),
        (["zeta. Eta", "Delta epsilon", "epsilon zeta"], "Delta epsilon zeta. Eta"),
    ],
    ids=["partly", "one inside the other", "the same", "a chain"],
)
def test_findings_with_overlapping_quotes_become_one_change_that_keeps_every_comment(tool, anchors, find):
    hunts = answered(finding(anchors[0], "p0"))
    clarifies = answered(*[finding(anchor, f"p{n}") for n, anchor in enumerate(anchors[1:], 1)], finding("Kappa", "apart"))
    _, result = tool.file(*BOTH, records={"defect-hunt": hunts, "fast-clarify": clarifies})
    merged, apart = tool.changes()
    assert merged["find"] == find and apart["find"] == "Kappa" and result["changes"] == 2
    expected = ["Cold read (defect-hunt): p0", *[f"Cold read (fast-clarify): p{n}" for n in range(1, len(anchors))]]
    assert sorted(merged["text"].split("\n\n")) == sorted(expected)


@pytest.mark.parametrize(
    ("argv", "confidence", "comment"),
    [
        ([], {"confidence": "unsure"}, "Cold read (fast-clarify): why (the reader was unsure)"),
        ([], {"confidence": "maybe"}, "Cold read (fast-clarify): why"),
        ([], {"confidence": None}, "Cold read (fast-clarify): why"),
        ([], {}, "Cold read (fast-clarify): why"),
        (["--zero-context"], {"confidence": "unsure"}, "Cold read (fast-clarify, zero-context): why (the reader was unsure)"),
    ],
)
def test_the_comment(tool, argv, confidence, comment):
    tool.file(*argv, records={"fast-clarify": answered({"anchor": "Alpha", "problem": "why", **confidence})})
    assert [change["text"] for change in tool.changes()] == [comment]


# What a reader is given


@pytest.mark.parametrize("reader", ["fast-clarify", "defect-hunt"])
def test_the_context_files_are_in_the_brief_file_unless_zero_context(tool, reader):
    texts = [path.read_text(encoding="utf-8").strip() for path in CONTEXT_FILES]
    tool.file("--reader", reader)
    minimal = tool.beside(reader, "brief").read_text(encoding="utf-8")
    assert all(text in minimal for text in texts) and tool.briefs[reader] in minimal
    tool.file("--reader", reader, "--zero-context")
    zero = tool.beside(reader, "brief").read_text(encoding="utf-8")
    lines = {line for text in texts for line in text.splitlines() if len(line) > 80}
    assert not [line for line in lines if line in zero] and tool.briefs[reader] in zero


@pytest.mark.parametrize("reader", ["fast-clarify", "defect-hunt"])
def test_a_zero_context_brief_has_the_document_its_metadata_and_the_answer_format(tool, reader):
    tool.file("--reader", reader, "--zero-context", text=f"Owner: someone · Status: #raw\n\n---\n{TEXT}", name="page__HLD.md")
    brief = tool.beside(reader, "brief").read_text(encoding="utf-8")
    for part in ("page__HLD", "Owner: someone", meaning("__HLD"), meaning("#raw"), "Kappa lambda.", '"findings"', "anchor", "problem", "confidence"):
        assert part in brief


def test_only_fast_clarify_sees_sentence_ids(tool):
    tool.file(*BOTH, "--zero-context")
    assert re.search(r"\[s\d+\] Eta theta iota\.", tool.beside("fast-clarify", "brief").read_text(encoding="utf-8"))
    hunted = tool.beside("defect-hunt", "brief").read_text(encoding="utf-8")
    assert "Delta epsilon zeta. Eta theta iota." in hunted and not re.search(r"\[s\d+\] (Alpha|Delta|Eta|Kappa)", hunted)


def test_a_google_docs_text_has_no_heading_marks_and_only_the_words_of_a_link(tool):
    tool.read["text"] = "## Steps\nSee [the page](https://example.com/page) now.\n"
    tool.doc("--reader", "defect-hunt", "--zero-context", records={"defect-hunt": answered(finding("See the page now"), finding("Steps"))})
    assert [change["find"] for change in tool.changes()] == ["Steps", "See the page now"]
    brief = tool.beside("defect-hunt", "brief").read_text(encoding="utf-8")
    assert "Steps\nSee the page now." in brief and "## Steps" not in brief and "example.com" not in brief


@pytest.mark.parametrize(
    ("text", "inside", "outside"),
    [
        ("Owner: x · Status: #raw\nBuilds: the tool\n\n---\nBody: y · Status: #live\n", ["Owner: x", "Builds: the tool"], ["Body"]),
        ("Owner: x · Status: #raw\n\nBody text.\n", ["Owner: x · Status: #raw"], ["Body"]),
    ],
)
def test_the_header_of_a_file(tool, text, inside, outside):
    header = tool.file(text=text)[1]["header"]
    assert all(part in header for part in inside) and not any(part in header for part in outside)


PROSE = "This page says what to do.\n"
HEAD = "Owner: x · Status: #raw\n"


@pytest.mark.parametrize("source", ["file", "doc"])
@pytest.mark.parametrize(("lines", "is_header"), [(12, True), (13, False)])
def test_up_to_12_lines_above_the_first_rule_are_the_header_and_blank_lines_do_not_count(tool, source, lines, is_header):
    """With more lines, only the header-like ones at the top are the header."""
    above = HEAD + "\n" + "".join(f"Plain sentence number {n}.\n\n" for n in range(2, lines + 1))
    text = f"{above}---\n{TEXT}"
    if source == "doc":
        tool.read |= {"text": text, "header_before_first_hr": above}
    header = (tool.doc() if source == "doc" else tool.file(text=text))[1]["header"]
    assert "Owner: x" in header and "Alpha beta" not in header
    assert (f"Plain sentence number {lines}." in header) == ("Plain sentence number 2." in header) == is_header


@pytest.mark.parametrize(
    ("text", "found"),
    [
        (f"---\n{HEAD}\n{TEXT}", True),
        (f"{PROSE * 4}{HEAD}\n{TEXT}", True),
        (f"{PROSE * 5}{HEAD}\n{TEXT}", False),
        (f"{(PROSE + chr(10)) * 4}{HEAD}\n{TEXT}", True),
        (f"{(PROSE + chr(10)) * 5}{HEAD}\n{TEXT}", False),
    ],
    ids=["nothing above the rule", "on line 5", "on line 6", "on line 5 but for blank lines", "on line 6 but for blank lines"],
)
def test_without_lines_above_a_rule_the_header_is_looked_for_in_the_first_5_lines(tool, text, found):
    header = tool.file(text=text)[1]["header"]
    assert (header is not None and "Owner: x" in header and "This page" not in header) if found else header is None


def test_a_run_of_header_like_lines_stops_at_the_fifth_line(tool):
    lines = "".join(f"Owner: agent_{n} · Status: #raw\n" for n in range(1, 8))
    header = tool.file(text=f"{lines}\n{TEXT}")[1]["header"]
    assert re.findall(r"agent_(\d)", header) == list("12345")


def test_only_the_first_run_of_header_like_lines_is_the_header(tool):
    header = tool.file(text=f"{HEAD}{PROSE}Owner: second · Status: #live\n\n{TEXT}")[1]["header"]
    assert "Owner: x" in header and "second" not in header


def test_a_first_paragraph_is_not_a_header(tool):
    assert tool.file(text="This page says what to do.\nIt is short.\n\nMore text.\n")[1]["header"] is None


def test_the_header_of_a_google_doc_is_what_nn_gdocs_gives(tool):
    head = "Parent: [up](https://example.com/up) · Owner: x\n\nBuilds: the tool\n"
    tool.read |= {"text": f"{head}\nStatus: #raw · in the body\n", "header_before_first_hr": head}
    header = tool.doc()[1]["header"]
    assert "Owner: x" in header and "Builds: the tool" in header and "in the body" not in header


def test_the_readers_run_at_the_same_time_each_in_its_own_empty_directory(tool):
    together = threading.Barrier(2, timeout=10)
    tool.while_reading = together.wait
    assert tool.file(*BOTH)[0] == 0
    (one, in_one), (two, in_two) = tool.cwds
    assert one != two and in_one == in_two == []


# Files


@pytest.mark.parametrize(("name", "stem"), [("cl.json", "cl"), ("a.b.json", "a.b"), ("plain", "plain")])
def test_a_run_writes_only_the_change_list_the_briefs_and_the_reports(tool, name, stem):
    (tool.tmp_path / "doc.md").write_text(TEXT, encoding="utf-8")
    before = tool.tree()
    tool.out = tool.tmp_path / "new" / "deeper" / name
    assert tool.file(*BOTH)[0] == 0
    after = tool.tree()
    beside = {f"new/deeper/{stem}__{reader}__{kind}.md" for reader in ("fast-clarify", "defect-hunt") for kind in ("brief", "report")}
    assert set(after) - set(before) == {f"new/deeper/{name}"} | beside
    assert {path: after[path] for path in before} == before


def test_a_report_is_the_document_as_the_reader_saw_it_then_the_whole_reply(tool):
    reply = "First line.\n\n```json\n{}\n```\nLast line."
    tool.file(records={"fast-clarify": answered(result=reply)})
    report = tool.beside("fast-clarify", "report").read_text(encoding="utf-8")
    assert re.search(r"\[s\d+\] Kappa lambda\.", report) and report.index("Kappa lambda.") < report.index(reply)


def test_a_second_run_replaces_the_files_but_a_reader_with_no_reply_leaves_the_earlier_report(tool):
    tool.file(records={"fast-clarify": answered(finding("Alpha"), result="reply one")})
    tool.file(records={"fast-clarify": answered(result="reply two")}, text="Some other text.\n")
    report = tool.beside("fast-clarify", "report").read_text(encoding="utf-8")
    assert tool.changes() == [] and "reply two" in report and "reply one" not in report
    assert "Some other text." in tool.beside("fast-clarify", "brief").read_text(encoding="utf-8")
    _, result = tool.file(records={"fast-clarify": FAILED})
    assert "report_file" not in result["readers"][0]
    assert tool.beside("fast-clarify", "report").read_text(encoding="utf-8") == report


@pytest.mark.parametrize("blocked", ["cl.json", "cl__fast-clarify__brief.md", "cl__fast-clarify__report.md"])
def test_a_file_that_cannot_be_written_is_an_error_and_no_snapshot_is_saved(tool, blocked):
    tool.snapshots.mkdir()
    (tool.out.parent / blocked).mkdir(parents=True)
    code, result = tool.doc()
    assert code == 2 and blocked in " ".join(result["reasons"])
    assert not tool.snapshot.exists()


# Dry runs


@pytest.mark.parametrize("source", ["file", "doc"])
@pytest.mark.parametrize("has_snapshots", [False, True])
def test_a_dry_run_writes_nothing_and_runs_no_reader(tool, source, has_snapshots):
    (tool.tmp_path / "doc.md").write_text(TEXT, encoding="utf-8")
    if has_snapshots:
        tool.snapshots.mkdir()
    before = sorted(tool.tmp_path.rglob("*"))
    code, result = getattr(tool, source)("--dry-run")
    assert code == 0 and result["dry_run"] is True and len(tool.started) == 0
    assert sorted(tool.tmp_path.rglob("*")) == before
    assert result["planned_actions"] and all(isinstance(action, str) for action in result["planned_actions"])
    assert not READER_FIELDS & set(result)
    assert {"doc", "file", "title", "subtype", "header", "revision_id", "undefined", "model", "context"} <= set(result)
    assert bool(tool.commands) == (source == "doc")


def test_pack_sha256_changes_only_with_the_context(tool):
    first, again, zero = (
        tool.file("--dry-run", *argv, text=text)[1]["pack_sha256"] for argv, text in (([], TEXT), ([], "Other.\n"), (["--zero-context"], TEXT))
    )
    assert first == again != zero


# Snapshots


@pytest.mark.parametrize("session", [None, "session-1"])
def test_a_snapshot_records_the_read_and_replaces_the_earlier_one(tool, monkeypatch, session):
    if session:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    tool.snapshots.mkdir()
    tool.snapshot.write_text("an earlier one", encoding="utf-8")
    tool.check["text"] = "As it was.\n"
    # Someone edits the doc while the readers run.
    tool.while_reading = lambda: tool.check.update(text="Edited.\n", revision_id="LATER")
    tool.doc(*BOTH, "--model", "some-model", "--zero-context", records={"defect-hunt": answered(finding("Alpha"))})
    record = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    assert datetime.fromisoformat(record.pop("read_at")).utcoffset() == timedelta(0)
    assert sorted(record.pop("readers")) == ["defect-hunt", "fast-clarify"]
    assert record == {
        "doc_id": "DOC9",
        "title": "a__HLD",
        "revision_id": "REV",
        "text": "As it was.\n",
        "session_id": session,
        "model": "some-model",
        "context": "zero",
    }


@pytest.mark.parametrize("state", ["never", "changed", "current", "unknown"])
def test_a_snapshot_is_saved_whatever_check_cold_read_says_but_exempt(tool, state):
    tool.snapshots.mkdir()
    tool.check["output_state"] = state
    code, result = tool.doc()
    assert code == 0 and Path(result["snapshot_file"]) == tool.snapshot and tool.snapshot.exists()


@pytest.mark.parametrize("earlier", [None, "an earlier one"])
def test_no_snapshot_of_an_exempt_doc(tool, earlier):
    tool.snapshots.mkdir()
    if earlier:
        tool.snapshot.write_text(earlier, encoding="utf-8")
    before = {path.name: path.read_text(encoding="utf-8") for path in tool.snapshots.iterdir()}
    tool.check["output_state"] = "exempt"
    code, result = tool.doc()
    assert code == 0 and result.get("snapshot_file") is None
    assert {path.name: path.read_text(encoding="utf-8") for path in tool.snapshots.iterdir()} == before


def test_a_failed_reader_leaves_the_earlier_snapshot(tool):
    tool.snapshots.mkdir()
    tool.snapshot.write_text("an earlier one", encoding="utf-8")
    assert tool.doc(*BOTH, records={"defect-hunt": FAILED})[0] == 2
    assert tool.snapshot.read_text(encoding="utf-8") == "an earlier one"


def test_no_snapshot_of_a_file(tool):
    tool.snapshots.mkdir()
    assert tool.file()[0] == 0 and list(tool.snapshots.iterdir()) == []


@pytest.mark.parametrize(("records", "code"), [({}, 0), ({"fast-clarify": answered(finding("Alpha"))}, 1)])
def test_a_missing_snapshots_directory_is_only_a_warning_and_is_not_created(tool, records, code):
    got, result = tool.doc(records=records)
    assert got == code and "snapshot" in " ".join(result["warnings"]) and not tool.snapshots.exists()
    assert not tool.logs.exists()


def test_a_snapshot_that_cannot_be_saved_is_an_error(tool):
    tool.snapshot.mkdir(parents=True)
    code, result = tool.doc()
    assert code == 2 and tool.snapshot.name in " ".join(result["reasons"])


# The log of reports


@pytest.fixture
def far_from_utc(monkeypatch):
    monkeypatch.setenv("TZ", "Pacific/Kiritimati")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def digits(text):
    return re.sub(r"\D", "", text)


@pytest.mark.parametrize(("source", "title"), [("doc", "a__HLD"), ("file", "doc")])
def test_each_report_is_logged_under_its_utc_time_title_and_reader(tool, far_from_utc, source, title):
    tool.snapshots.mkdir()
    start = datetime.now(UTC)
    code, result = getattr(tool, source)(*BOTH, records={"fast-clarify": answered(finding("Alpha")), "defect-hunt": answered(result="another reply")})
    end = datetime.now(UTC)
    assert code == 1 and "warnings" not in result
    logs = {path.name: path.read_text(encoding="utf-8") for path in tool.logs.iterdir()}
    assert len(logs) == 2
    stamps = set()
    for reader in ("fast-clarify", "defect-hunt"):
        (name,) = (name for name in logs if name.endswith(f"__{title}__{reader}.md"))
        assert logs[name] == tool.beside(reader, "report").read_text(encoding="utf-8")
        stamps.add(digits(name.removesuffix(f"__{title}__{reader}.md")))
    (stamp,) = stamps
    assert f"{start:%Y%m%d%H%M%S%f}" <= stamp <= f"{end:%Y%m%d%H%M%S%f}"


def test_later_reads_leave_the_earlier_logs(tool):
    tool.snapshots.mkdir()
    replies = [f"reply {number}" for number in range(5)]
    reports = []
    for reply in replies:
        # The fakes answer at once, so some of these reads fall in the same second.
        tool.doc(records={"fast-clarify": answered(result=reply)})
        reports.append(tool.beside("fast-clarify", "report").read_text(encoding="utf-8"))
    assert tool.logged() == sorted(reports) and len(set(reports)) == len(replies)


@pytest.mark.parametrize(
    ("title", "in_name"),
    [
        ("a: /b", "a_b"),
        ("../up", ".._up"),
        ("/top", "_top"),
        ("A-1.b__c", "A-1.b__c"),
        ("x" * 45, "x" * 45),
        ("y" * 44 + "zz", "y" * 44 + "z"),
        ("a" + "/" * 300 + "b", "a_b"),
    ],
)
@pytest.mark.parametrize("source", ["doc", "file"])
def test_the_title_in_a_logs_name_is_cleaned_and_cut(tool, source, title, in_name):
    tool.snapshots.mkdir()
    if source == "doc":
        tool.read["title"] = title
        code, result = tool.doc()
    else:
        code, result = tool.file("--title", title)
    assert code == 0 and "warnings" not in result
    (log,) = tool.logs.iterdir()
    assert re.fullmatch(rf"[^_]+__{re.escape(in_name)}__fast-clarify\.md", log.name)
    assert tool.logged() == [tool.beside("fast-clarify", "report").read_text(encoding="utf-8")]


def test_an_unusable_reply_is_logged_and_a_reader_with_no_reply_is_not(tool):
    tool.snapshots.mkdir()
    unusable = {"output_state": "unparsed_answer", "result": "not JSON", "reasons": ["no JSON"]}
    assert tool.doc(*BOTH, records={"fast-clarify": unusable, "defect-hunt": FAILED})[0] == 2
    assert tool.logged() == [tool.beside("fast-clarify", "report").read_text(encoding="utf-8")]


def test_a_read_of_an_exempt_doc_is_logged(tool):
    tool.snapshots.mkdir()
    tool.check["output_state"] = "exempt"
    assert tool.doc()[0] == 0 and len(tool.logged()) == 1


@pytest.mark.parametrize("source", ["doc", "file"])
@pytest.mark.parametrize(
    ("records", "code"),
    [({}, 0), ({"fast-clarify": answered(finding("Alpha"), finding("nowhere"))}, 1), ({"defect-hunt": FAILED}, 2)],
)
def test_a_log_that_cannot_be_saved_is_only_a_warning(tool, source, records, code):
    def outcome():
        got, result = getattr(tool, source)(*BOTH, records=records)
        return got, result.pop("warnings", []), result, tool.changes()

    tool.snapshots.mkdir()
    got, warnings, *expected = outcome()
    assert got == code and warnings == []
    shutil.rmtree(tool.logs)
    tool.snapshot.unlink(missing_ok=True)
    tool.logs.write_text("a file where the directory should be", encoding="utf-8")
    got, warnings, *found = outcome()
    assert got == code and tool.logs.name in " ".join(warnings)
    replied = [row["reader"] for row in found[0]["readers"] if "report_file" in row]
    assert replied and all(f"__{reader}.md" in " ".join(warnings) for reader in replied)
    assert found == expected
    assert tool.snapshot.exists() == (source == "doc" and code != 2)


# What must already be true


def bad_calls(**right):
    timeout = subprocess.TimeoutExpired("nn-gdocs", 120)
    outputs = {"not JSON": "Signed out", "nothing": "", "a list": "[]"}
    return {"missing": FileNotFoundError("no such file"), "slow": timeout} | {
        name: subprocess.CompletedProcess([], right.get("code", 0), out, "") for name, out in outputs.items()
    }


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("call", "answer"),
    [
        *[pytest.param("read", answer, id=f"read: {name}") for name, answer in bad_calls().items()],
        pytest.param("read", subprocess.CompletedProcess([], 2, "", "not found"), id="read: fails"),
        pytest.param("read", {"title": "a__HLD", "document_id": "DOC9", "revision_id": "REV"}, id="read: no text"),
        *[pytest.param("check_cold_read", answer, id=f"check: {name}") for name, answer in bad_calls(code=1).items()],
        pytest.param("check_cold_read", {"output_state": "never", "doc_id": "DOC9", "revision_id": "REV"}, id="check: no text"),
        pytest.param("check_cold_read", {"output_state": "error", "reasons": ["Drive is down"]}, id="check: error"),
    ],
)
def test_a_failed_nn_gdocs_call_stops_the_tool_before_any_reader_runs(tool, call, answer, dry_run):
    tool.snapshots.mkdir()
    tool.out.parent.mkdir()
    tool.out.write_text("an earlier list", encoding="utf-8")
    setattr(tool, "read" if call == "read" else "check", answer)
    before = tool.tree()
    code, result = tool.doc(*(["--dry-run"] if dry_run else []))
    tool.assert_stopped_before_the_readers(code, result)
    assert "nn-gdocs" in " ".join(result["reasons"]) and call in " ".join(result["reasons"])
    assert tool.tree() == before


@pytest.mark.parametrize("call", ["read", "check"])
@pytest.mark.parametrize(
    ("answer", "cause"),
    [
        (subprocess.CompletedProcess([], 2, "", "a warning\nthe doc is gone\n"), "the doc is gone"),
        (subprocess.CompletedProcess([], 2, '{"output_state": "error", "reasons": ["Token expired"]}', "Token expired\n"), "Token expired"),
        (FileNotFoundError("no such file"), "start|no such file"),
        (subprocess.TimeoutExpired("nn-gdocs", 120), "120|too long|timed out"),
    ],
    ids=["fails", "fails with JSON", "missing", "slow"],
)
def test_the_reasons_give_the_cause_of_a_failed_nn_gdocs_call(tool, call, answer, cause):
    tool.snapshots.mkdir()
    setattr(tool, call, answer)
    reasons = " ".join(tool.doc()[1]["reasons"])
    assert re.search(cause, reasons)
    if isinstance(answer, subprocess.CompletedProcess):
        assert "auth status" in reasons


@pytest.mark.parametrize("exit_code", [0, 1, 2])
def test_the_exit_code_of_check_cold_read_is_ignored(tool, exit_code):
    tool.snapshots.mkdir()
    tool.check_exit = exit_code
    assert tool.doc()[0] == 0 and tool.snapshot.exists()


def test_a_doc_edited_while_it_is_fetched_stops_the_tool_before_any_reader_runs(tool):
    tool.snapshots.mkdir()
    tool.check["revision_id"] = "LATER"
    code, result = tool.doc()
    tool.assert_stopped_before_the_readers(code, result)
    assert "again" in " ".join(result["reasons"])
    assert not tool.out.exists() and not tool.snapshot.exists()


@pytest.mark.parametrize("content", [None, b"", b" \n\t\n", b"\xff\xfe\x00", "a directory"])
def test_a_file_that_cannot_be_read_or_is_blank_stops_the_tool_before_any_reader_runs(tool, content):
    path = tool.tmp_path / "doc.md"
    if content == "a directory":
        path.mkdir()
    elif content is not None:
        path.write_bytes(content)
    tool.out.parent.mkdir()
    tool.out.write_text("an earlier list", encoding="utf-8")
    code, result = tool.run("--file", str(path))
    tool.assert_stopped_before_the_readers(code, result)
    assert path.name in " ".join(result["reasons"])
    assert tool.out.read_text(encoding="utf-8") == "an earlier list"


@pytest.fixture(scope="module")
def repo_copy(tmp_path_factory):
    """A copy of the repo's files, whose prompts, setup and context files a test may break."""
    root = tmp_path_factory.mktemp("copy") / "NN"
    shutil.copytree(REPO / "src", root / "src", ignore=shutil.ignore_patterns("__pycache__", ".venv"))
    for path in REPO.iterdir():
        if path.is_file():
            shutil.copy(path, root / path.name)
    return root


def run_copy(root, home, *argv):
    """A dry run by a real process on the copy, with an empty home: it starts no reader and calls no nn-gdocs."""
    doc = home / "doc.md"
    doc.write_text(TEXT, encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", MODULE, "--file", str(doc), "--change-list-file", str(home / "cl.json"), "--dry-run", *argv]
    done = subprocess.run(cmd, check=False, cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert "Traceback" not in done.stderr
    return done.returncode, json.loads(done.stdout)


@pytest.mark.parametrize("argv", [[], ["--zero-context"]])
def test_a_dry_run_as_a_real_process(repo_copy, tmp_path, argv):
    assert run_copy(repo_copy, tmp_path, *BOTH, *argv)[0] == 0


@pytest.mark.parametrize("broken", ["missing", "empty"])
@pytest.mark.parametrize(
    "path",
    [
        "AGENTS.md",
        "src/nn/PIA/glossaries/docs/NN_glossary.md",
        "src/nn/PIA/naming__AA.md",
        "src/nn/PIA/prose_review/cold_read/cold_read__mini_agent_setup.json",
    ],
)
def test_a_missing_or_empty_setup_or_context_file_is_an_error_that_names_it(repo_copy, tmp_path, path, broken):
    target = repo_copy / path
    content = target.read_bytes()
    try:
        target.unlink() if broken == "missing" else target.write_bytes(b"")
        code, result = run_copy(repo_copy, tmp_path)
    finally:
        target.write_bytes(content)
    assert code == 2 and set(result) == {"output_state", "reasons"} and target.name in " ".join(result["reasons"])


@pytest.mark.parametrize("broken", ["missing", "empty"])
@pytest.mark.parametrize(
    ("name", "argv"),
    [
        ("cold_read__answer_format", []),
        ("cold_read__answer_format", ["--zero-context"]),
        ("cold_read_about_document", []),
        ("cold_read_about_document", ["--zero-context"]),
        ("cold_read__fast_clarify", []),
        ("cold_read__defect_hunt", ["--reader", "defect-hunt"]),
        ("cold_read__fast_clarify__zero_context", ["--zero-context"]),
        ("cold_read__defect_hunt__zero_context", ["--zero-context", "--reader", "defect-hunt"]),
        ("cold_read__zero_context_pack", ["--zero-context"]),
    ],
)
def test_a_missing_or_empty_prompt_is_an_error_that_names_it(repo_copy, tmp_path, name, argv, broken):
    prompt = repo_copy / f"src/nn/PIA/prose_review/cold_read/{name}__prompt.md"
    content = prompt.read_bytes()
    try:
        prompt.unlink() if broken == "missing" else prompt.write_bytes(b"")
        code, result = run_copy(repo_copy, tmp_path, *argv)
    finally:
        prompt.write_bytes(content)
    assert code == 2 and set(result) == {"output_state", "reasons"} and prompt.name in " ".join(result["reasons"])


def test_a_glossary_with_no_term_is_an_error(repo_copy, tmp_path):
    glossary = repo_copy / GLOSSARY.relative_to(REPO)
    content = glossary.read_bytes()
    try:
        glossary.write_text("No terms here.\n", encoding="utf-8")
        assert run_copy(repo_copy, tmp_path)[0] == 2
    finally:
        glossary.write_bytes(content)
