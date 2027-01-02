"""Tests of prose_review__contract, section 1, through the command and the fakes that the contract names."""

import itertools
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.pinfo.prose_review.cold_read.run_cold_read import run_cold_read
from nn.pinfo.prose_review.cold_read.run_cold_read.run_cold_read import run_cold_read_cli
from nn.pinfo.prose_review.cold_read.run_cold_read.tests.repo_copy_run__common import OWN_KINDS, TERM_CHECKERS, WITH_TERM_CHECKERS, names, says_not_to_run_again
from nn.pinfo.prose_review.tests.finding_repeats__common import JUDGE, find_ids, join_problems, judged
from nn.pinfo.prose_review.tests.glossaries_list__common import TERMS, meaning
from nn.pinfo.prose_review.tests.kept_cases__common import NEW_TEXT, keep_cases, read_of, saving_lines, trying_line
from nn.pinfo.prose_review.tests.live_glossary__common import (
    DELETED_ROW,
    GLOSSARY_CALL,
    LINKS_AND_MARKS,
    LIVE_MEANINGS,
    UNUSED_MEANING,
    checkout_meanings,
    checkout_texts_in,
    live_glossary,
    nn_gdocs_result,
)

MODULE = "nn.pinfo.prose_review.cold_read.run_cold_read"
TEXT = "Alpha beta gamma.\nDelta epsilon zeta. Eta theta iota.\nKappa lambda.\n"
BOTH = ("--reader", "sentence_restater", "--reader", "defect_hunt")
FULL = ["defect_hunt", "defect_hunt_2", "sentence_restater"]
GENERAL = "general_prompt_reader"
FULL_AND_GENERAL = sorted([*FULL, GENERAL])
MISUSED, PARAPHRASED = TERM_CHECKERS.values()
FAILED = {"output_state": "error", "reasons": ["it broke"]}
READER_FIELDS = {"readers", "changes", "unplaced", "doc_change_list_file", "cold_read_snapshot_file", "steps_after_the_read"}
REPEATED = " (The last read reported this too.)"


def finding(anchor, problem="p", confidence="sure", **harm):
    return {"anchor": anchor, "problem": problem, "confidence": confidence, **harm}


def answered(*findings, result="the whole reply"):
    return {"output_state": "answered", "answer": {"findings": list(findings)}, "result": result, "cost_usd": 0.1, "wall_s": 60}


def snapshot_of(*findings, revision="EARLIER"):
    """The snapshot that another session's read left, with other readers."""
    return {"doc_id": "DOC9", "read_at": "2026-12-01T00:00:00+00:00", "revision_id": revision, "text": "Earlier.", "session_id": "session-0"} | {
        "readers": ["defect_hunt"],
        "models": ["another-model"],
        "context": "minimal",
        "findings": list(findings),
    }


AN_EARLIER_ONE = json.dumps(snapshot_of())
MARKER = re.compile(r"\[[+-]SUGGESTED_(INS|DEL|LINK):(?:\[([^]]*)\]\(.*?\)|([^]]*))\](\n?)")


def pending(text):
    """The field suggestions that nn-gdocs read gives with a text: a link's words without its address, and a line break at the end of a line."""
    kinds = {"INS": "insertion", "DEL": "deletion", "LINK": "style"}
    return [
        {"type": kinds[kind], "ids": [f"suggest.{n}"], "text": f"{words or ''}{plain or ''}{end}", "start": n}
        for n, (kind, words, plain, end) in enumerate(MARKER.findall(text), 1)
    ]


class Tool:
    """Runs the command with fakes. records holds each reader's record, or the exception that its job raises; the fake tells the readers apart by the sentence ids.

    In a full read, "second defect_hunt" is the record of the later of the two defect_hunt calls, if it differs from the first one's.
    answer_to(reader, brief, start) gives the record instead, if a test sets it. start counts the calls with this brief from 1.
    The judge of repeats is no reader: groups has the problems of the findings that it calls the same, and judge(ids, start) gives its record instead, if a
    test sets it. ids has the ID of each finding in its brief, by its problem.
    """

    def __init__(self, tmp_path, capsys):
        self.tmp_path, self.capsys = tmp_path, capsys
        self.out = tmp_path / "out" / "cl.json"
        self.snapshots = tmp_path / "snapshots"
        self.snapshot = self.snapshots / "DOC9.json"
        self.logs = tmp_path / "cold_read_reports"
        self.rounds = tmp_path / "NN_logs" / "cold_read" / "cold_read_rounds.jsonl"
        self.read = {"text": TEXT, "title": "a__nonsuch", "document_id": "DOC9", "tab_id": "t.0", "revision_id": "REV", "header_before_first_hr": None}
        self.check = {"output_state": "never", "doc_id": "DOC9", "revision_id": "REV", "text": TEXT, "fingerprint": "v1:abc"}
        self.check_exit = 1
        self.glossary_failure = None  # or how the read of the live glossary fails
        self.more_glossaries = {}  # by ID: what nn-gdocs gives for the glossaries besides NN_glossary
        self.contract = None  # what nn-gdocs gives for the contract, if the tool may read it
        self.contract_title = "walrus__contract"
        self.refused = []  # calls that the contract doesn't give
        self.err = ""
        self.commands, self.timeouts, self.cwds, self.started, self.briefs = [], [], [], [], {}
        self.while_reading = lambda: None
        self.models = {}
        self.expects_warnings = False  # besides those about the live glossary
        self.lock = threading.Lock()
        self.answer_to = None
        self.given = []  # (reader, brief) of each call
        self.groups, self.judge = [], None
        self.judge_briefs = []
        self.wait_s = self.running = self.most_running = 0
        self.names_a_reader = True  # most tests are about one reader, whichever it is: without a choice of readers, they get sentence_restater

    def nn_gdocs(self, cmd, **kwargs):
        self.commands.append(cmd)
        self.timeouts.append(kwargs["timeout"])
        assert kwargs["capture_output"] and kwargs["text"] and not kwargs["check"]
        if cmd[3:] == GLOSSARY_CALL:
            return nn_gdocs_result(cmd, self.glossary_failure or live_glossary())
        if cmd[4] in self.more_glossaries:
            assert cmd[3:] == ["read", cmd[4], *LINKS_AND_MARKS] and kwargs["timeout"] == 5
            return nn_gdocs_result(cmd, self.more_glossaries[cmd[4]])
        if "check_cold_read" in cmd:
            return nn_gdocs_result(cmd, self.check, self.check_exit)
        if self.contract and cmd[3:] == ["read", self.contract_title, *LINKS_AND_MARKS] and kwargs["timeout"] == 60:
            return nn_gdocs_result(cmd, self.contract)
        if cmd[3] != "read" or "DOC9" not in cmd[4] or cmd[5:] != LINKS_AND_MARKS:
            self.refused.append(cmd)
            return subprocess.CompletedProcess(cmd, 2, "", "not a call for this tool\n")
        return nn_gdocs_result(cmd, self.read)

    def run_raw(self, *argv, records=None):
        records = {reader: answered() for reader in ("sentence_restater", "defect_hunt", *OWN_KINDS.values())} | (records or {})
        self.started, self.given, self.judge_briefs, self.most_running = [], [], [], 0
        if self.names_a_reader and not {"--reader", "--full", "--with_reader"} & set(argv):
            argv = (*argv, "--reader", "sentence_restater")

        def job_runner(setup, pack, brief, *, cwd, pack_dir):
            if setup.kind == JUDGE:
                return self.join_repeats(brief)
            by_brief = "sentence_restater" if re.search(r"^\[s\d+\] ", brief, re.MULTILINE) else "defect_hunt"
            reader = OWN_KINDS.get(setup.kind, by_brief)
            with self.lock:
                self.given.append((reader, brief))
                start = self.given.count((reader, brief))
                self.running += 1
                self.most_running = max(self.most_running, self.running)
                is_second_hunt = reader == "defect_hunt" and reader in self.started
                self.started.append(reader)
            self.models[reader] = setup.model
            self.briefs[reader] = brief
            self.cwds.append((Path(cwd), list(Path(cwd).iterdir())))
            self.while_reading()
            time.sleep(self.wait_s)
            with self.lock:
                self.running -= 1
            if self.answer_to:
                return self.answer_to(reader, brief, start)
            record = records.get("second defect_hunt", records[reader]) if is_second_hunt else records[reader]
            if isinstance(record, Exception):
                raise record
            return record

        return run_cold_read_cli(
            list(argv),
            runner=self.nn_gdocs,
            job_runner=job_runner,
            nn_gdocs_bin=Path("/fake/nn-gdocs"),
            pack_dir=self.tmp_path / "packs",
            cold_read_snapshots_dir=self.snapshots,
            rounds_log=self.rounds,
            home=self.tmp_path / "home",
        )

    def join_repeats(self, brief):
        with self.lock:
            self.judge_briefs.append(brief)
            start = self.judge_briefs.count(brief)
        return self.judge(find_ids(brief), start) if self.judge else join_problems(brief, self.groups)

    def run(self, *argv, records=None):
        code = self.run_raw(*argv, "--doc_change_list_file", str(self.out), records=records)
        shown = self.capsys.readouterr()
        self.err = shown.err
        result = json.loads(shown.out)
        assert result["output_state"] in {0: ["clean"], 1: ["findings_listed", "changed_promises_unchecked"], 2: ["error"]}[code]
        assert ("warnings" in result) == bool(self.glossary_failure or self.expects_warnings)
        if code == 2:
            assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
            lines = shown.err.splitlines()
            assert any(result["reasons"][0] in line for line in lines) and len(lines) <= 1 + self.expects_warnings
        return code, result

    def file(self, *argv, text=TEXT, name="doc.md", records=None):
        path = self.tmp_path / name
        path.write_text(text, encoding="utf-8")
        return self.run("--file", str(path), *argv, records=records)

    def doc(self, *argv, records=None):
        return self.run("--doc", "DOC9", *argv, records=records)

    def log_files(self):
        """The logged reports. Beside them stands a copy of each found_by.json."""
        return list(self.logs.glob("*.md"))

    def logged(self):
        return sorted(path.read_text(encoding="utf-8") for path in self.log_files())

    def run_line(self):
        """The newest line in the log of reviews."""
        log = self.tmp_path / "home/.local/state/NN_logs/pinfo/prose_review/review_results/runs.jsonl"
        return json.loads(log.read_text(encoding="utf-8").splitlines()[-1])

    def changes(self):
        return json.loads(self.out.read_text(encoding="utf-8"))

    def found_by(self):
        return json.loads((self.out.parent / "cl__found_by.json").read_text(encoding="utf-8"))

    def beside(self, reader, kind):
        return self.out.parent / f"cl__{reader}__{kind}.md"

    def tree(self):
        """Every file but the context pack and the log of reviews, with its content."""
        files = [path for path in self.tmp_path.rglob("*") if path.is_file() and not {"packs", "review_results"} & set(path.parts)]
        return {str(path.relative_to(self.tmp_path)): path.read_bytes() for path in files}

    def assert_stopped_before_the_readers(self, code, result):
        assert code == 2 and len(self.started) == 0
        assert set(result) == {"output_state", "reasons"}


@pytest.fixture
def tool(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    made = Tool(tmp_path, capsys)
    yield made
    assert made.refused == []


# Arguments


@pytest.mark.parametrize(
    "argv",
    [
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--nonsuch"],
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--reader", "nonsuch"],
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--rea", "sentence_restater"],
        ["--file", "x.md", "--doc", "D", "--doc_change_list_file", "o.json"],
        ["--doc_change_list_file", "o.json"],
        ["--file", "x.md"],
        ["--doc", "D", "--title", "t", "--doc_change_list_file", "o.json"],
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--full", "--model", "some-model"],
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--full", "--reader", "sentence_restater"],
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--reader", "defect_hunt_2"],
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--reader", "defect_hunt", "--reader", "defect_hunt_2"],
        *[["--file", "x.md", "--doc_change_list_file", "o.json", "--without_codex", *more] for more in (["--full"], ["--reader", GENERAL], ["--model", "m"])],
        ["--file", "x.md", "--doc_change_list_file", "o.json", "--reader", MISUSED],
        *[
            ["--file", "x.md", "--doc_change_list_file", "o.json", "--with_reader", *more]
            for more in (["defect_hunt"], [MISUSED, "--with_reader", MISUSED], [MISUSED, "--reader", "defect_hunt"], [MISUSED, "--zero_context"])
        ],
        *[["--file", "x.md", "--doc_change_list_file", "o.json", f"--model={model}"] for model in ("", " ", "-m", " m", "m ")],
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
        ([], ["defect_hunt", GENERAL]),
        (["--zero_context"], ["defect_hunt", GENERAL]),
        (["--full"], FULL_AND_GENERAL),
        (["--reader", "defect_hunt"], ["defect_hunt"]),
        (["--reader", GENERAL], [GENERAL]),
        (BOTH, ["defect_hunt", "sentence_restater"]),
        (["--reader", "defect_hunt", "--reader", "defect_hunt"], ["defect_hunt"]),
        (["--with_reader", MISUSED], ["defect_hunt", GENERAL, MISUSED]),
        (["--full", *WITH_TERM_CHECKERS], sorted([*FULL_AND_GENERAL, MISUSED, PARAPHRASED])),
    ],
)
def test_which_readers_run(tool, argv, readers):
    tool.names_a_reader = False
    code, result = tool.file(*argv)
    assert code == 0 and sorted(row["reader"] for row in result["readers"]) == readers
    assert sorted(tool.started) == [reader.removesuffix("_2") for reader in readers]


def test_a_full_read_has_models_of_two_companies_and_model_puts_the_readers_on_one(tool):
    result = tool.file("--full")[1]
    hunts, restates = tool.models["defect_hunt"], tool.models["sentence_restater"]
    assert hunts.startswith("gpt-") and restates.startswith("claude-")
    assert {row["reader"]: row["model"] for row in result["readers"] if row["reader"] != GENERAL} == dict(zip(FULL, (hunts, hunts, restates), strict=True))
    tool.models.clear()
    tool.file(*BOTH, "--model", "some-model")
    assert set(tool.models.values()) == {"some-model"}


def test_the_two_defect_hunts_of_a_full_read_have_one_brief_and_each_its_own_findings_report_and_log(tool):
    tool.snapshots.mkdir()
    records = {
        "defect_hunt": answered(finding("Delta epsilon", "one"), result="reply one"),
        "second defect_hunt": answered(finding("epsilon zeta", "two"), result="reply two"),
        "sentence_restater": answered(finding("Kappa", "three", harm="lost_time"), result="reply three"),
    }
    code, result = tool.file("--full", records=records)
    merged, apart = tool.changes()
    assert code == 1 and merged["find"] == "Delta epsilon zeta" and sorted(merged["text"].split("\n\n")) == ["Cold read: one", "Cold read: two"]
    assert apart["text"] == "Cold read: three" and {row["reader"]: row["findings"] for row in result["readers"]} == dict.fromkeys(FULL, 1) | {GENERAL: 0}
    briefs, reports = ([tool.beside(reader, kind).read_text(encoding="utf-8") for reader in FULL] for kind in ("brief", "report"))
    assert briefs[0] == briefs[1] != briefs[2]
    assert sorted(re.findall(r"reply \w+", "".join(reports))) == ["reply one", "reply three", "reply two"] and "reply three" in reports[2]
    assert tool.logged() == sorted([*reports, tool.beside(GENERAL, "report").read_text(encoding="utf-8")])
    assert {path.name.rsplit("__", 1)[1] for path in tool.log_files()} == {f"{reader}.md" for reader in FULL_AND_GENERAL}


# While codex is to be spared


@pytest.mark.parametrize(
    ("argv", "title", "until", "spared"),
    [
        ([], "a__nonsuch", "2099-01-02", True),
        ([], "a__AA", "2099-01-02", False),
        ([], "a__runbook", "2099-01-02", False),
        (["--title", "a__AA"], None, "2099-01-02", False),
        (["--full"], "a__nonsuch", "2099-01-02", False),
        (["--reader", "defect_hunt"], "a__nonsuch", "2099-01-02", False),
        (["--model", "gpt-some"], "a__nonsuch", "2099-01-02", False),
        ([], "a__nonsuch", "2020-01-02", False),
    ],
)
def test_a_plain_fast_read_leaves_codex_out_until_the_fixed_time(tool, monkeypatch, argv, title, until, spared):
    """Without a title here, the document is a file, whose title --title gives."""
    monkeypatch.setattr(run_cold_read, "CODEX_SPARED_UNTIL", datetime.fromisoformat(f"{until}T20:00:00+00:00"))
    tool.names_a_reader, tool.expects_warnings = False, spared
    tool.read["title"] = title
    code, result = tool.doc(*argv) if title else tool.file(*argv)
    models = {row["reader"]: row["model"] for row in result["readers"]}
    assert code == 0 and ("defect_hunt" in models) == any(model.startswith("gpt-") for model in models.values()) == (not spared)
    if spared:
        assert sorted(models) == sorted(tool.started) == [GENERAL, "sentence_restater"] and tool.run_line()["kind"] == "fast"
        (warning,) = result["warnings"]
        assert "codex" in warning.lower() and until[:4] in warning and "on request" not in warning


# When defect_hunt fails


@pytest.mark.parametrize("record", [FAILED, answered() | {"answer": {"output_state": "answered"}}], ids=["error", "no findings list"])
def test_in_a_fast_read_sentence_restater_stands_in_for_defect_hunt_and_the_output_says_so(tool, record):
    tool.names_a_reader, tool.expects_warnings = False, True
    tool.snapshots.mkdir()
    code, result = tool.doc(records={"defect_hunt": record, "sentence_restater": answered(finding("Kappa lambda", "kept"))})
    assert code == 1 and [change["text"] for change in tool.changes()] == ["Cold read: kept"]
    assert {row["reader"]: row["findings"] for row in result["readers"]} == {"defect_hunt": None, "sentence_restater": 1, GENERAL: 0}
    (warning,) = result["warnings"]
    assert all(names(reader, said) and says_not_to_run_again(said) for reader in ("defect_hunt", "sentence_restater") for said in (warning, tool.err))
    snapshot = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    assert sorted(snapshot["readers"]) == [GENERAL, "sentence_restater"] and {*snapshot["models"]} == {tool.models[reader] for reader in snapshot["readers"]}


def test_when_the_stand_in_fails_too_the_read_is_an_error(tool):
    tool.names_a_reader = False
    tool.snapshots.mkdir()
    code, result = tool.doc(records={"defect_hunt": FAILED, "sentence_restater": FAILED})
    assert code == 2 and all(reader in " ".join(result["reasons"]) for reader in ("defect_hunt", "sentence_restater")) and not tool.snapshot.exists()


@pytest.mark.parametrize(
    ("failing", "record", "state", "code"),
    [
        ("defect_hunt", FAILED, "error", 1),
        (
            "second defect_hunt",
            answered() | {"answer": {"output_state": "answered", "findings": [finding("Eta theta"), "Eta theta is unclear"]}},
            "unparsed_answer",
            0,
        ),
    ],
    ids=["error", "unusable findings"],
)
def test_a_full_read_counts_without_one_of_its_defect_hunts_and_the_output_says_which_failed(tool, failing, record, state, code):
    tool.expects_warnings = True
    tool.snapshots.mkdir()
    findings = [finding("Alpha beta", "hunted")], [finding("Kappa lambda", "restated")]
    hunts, restates = (answered(*(found if code else [])) for found in findings)
    records = {"defect_hunt": hunts, "second defect_hunt": hunts, "sentence_restater": restates} | {failing: record}
    got, result = tool.doc("--full", records=records)
    assert got == code and sorted(tool.started) == ["defect_hunt", "defect_hunt", GENERAL, "sentence_restater"]
    assert sorted(change["text"] for change in tool.changes()) == ["Cold read: hunted", "Cold read: restated"][: 2 * code] and result["unplaced"] == []
    ((failed, row),) = ((row["reader"], row) for row in result["readers"] if row["output_state"] != "answered")
    assert failed in FULL[:2] and (row["output_state"], row["findings"]) == (state, None)
    (warning,) = result["warnings"]
    for said in (warning, tool.err):
        assert names(failed, said) and says_not_to_run_again(said) and all(cause in said for cause in record.get("reasons", []))
    assert sorted(json.loads(tool.snapshot.read_text(encoding="utf-8"))["readers"]) == [reader for reader in FULL_AND_GENERAL if reader != failed]
    assert "doc_full_review_record DOC9 " in result["steps_after_the_read"]


@pytest.mark.parametrize(
    ("argv", "failing", "named", "kept"),
    [
        (["--full"], ["defect_hunt", "second defect_hunt"], ["defect_hunt", "defect_hunt_2"], ["three"]),
        (["--full"], ["second defect_hunt", "sentence_restater"], ["sentence_restater"], ["one"]),
        (["--full"], ["sentence_restater"], ["sentence_restater"], ["one", "two"]),
        (["--reader", "defect_hunt"], ["defect_hunt"], ["defect_hunt"], []),
        (["--model", "gpt-some"], ["defect_hunt"], ["defect_hunt"], []),
    ],
)
def test_no_other_read_counts_without_a_reader_or_has_a_stand_in(tool, argv, failing, named, kept):
    tool.names_a_reader = "--model" not in argv
    tool.expects_warnings = len(failing) > len(named)  # about the one defect_hunt that failed
    tool.snapshots.mkdir()
    tool.snapshot.write_text(AN_EARLIER_ONE, encoding="utf-8")
    findings = {"defect_hunt": ("Alpha beta", "one"), "second defect_hunt": ("Eta theta", "two"), "sentence_restater": ("Kappa lambda", "three")}
    records = {reader: FAILED if reader in failing else answered(finding(*found)) for reader, found in findings.items()}
    code, result = tool.doc(*argv, records=records)
    assert code == 2 and all(names(reader, " ".join(result["reasons"])) for reader in named)
    if tool.expects_warnings:
        (failed,) = (row["reader"] for row in result["readers"] if row["reader"] in FULL[:2] and row["output_state"] != "answered")
        (warning,) = result["warnings"]
        assert names(failed, warning) and not says_not_to_run_again(warning)
    assert tool.snapshot.read_text(encoding="utf-8") == AN_EARLIER_ONE
    assert sorted(change["text"] for change in tool.changes()) == [f"Cold read: {problem}" for problem in kept]
    assert tool.started.count("sentence_restater") == ("--full" in argv)


@pytest.mark.parametrize(
    ("name", "argv", "title"),
    [("some__nonsuch.md", [], "some__nonsuch"), ("notes.txt", [], "notes.txt"), ("a.b.md", [], "a.b"), ("x.md", ["--title", "real__nonsuch"], "real__nonsuch")],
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
        [*start, *GLOSSARY_CALL],
        [*start, "read", url, *LINKS_AND_MARKS],
        [*start, "check_cold_read", "DOC9", "--with_text"],
    ]
    assert tool.timeouts == [5, 120, 120]


def test_without_a_snapshots_directory_the_doc_is_only_read(tool):
    assert tool.doc()[0] == 0
    assert [command[3:5] for command in tool.commands] == [GLOSSARY_CALL[:2], ["read", "DOC9"]]


# Results


@pytest.mark.parametrize(
    ("records", "code"),
    [
        ({}, 0),
        ({"sentence_restater": answered(finding("Alpha beta"))}, 1),
        ({"defect_hunt": answered(finding("not in the document"))}, 1),
        ({"sentence_restater": answered(finding("Alpha beta")), "defect_hunt": FAILED}, 2),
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
        OSError(28, "No space left on device"),
    ],
    ids=["error", "unparsed", "failed but with findings", "its folder can't be made"],
)
def test_a_failed_reader_is_an_error_and_the_other_readers_findings_are_kept(tool, record):
    other = answered(finding("Kappa lambda", "kept"), finding("nowhere", "kept too"))
    code, result = tool.file(*BOTH, records={"sentence_restater": record, "defect_hunt": other})
    assert code == 2
    assert [change["text"] for change in tool.changes()] == ["Cold read: kept"]
    assert [(item["from_writing_guide"], item["problem"]) for item in result["unplaced"]] == [(False, "kept too")]
    rows = {row["reader"]: row for row in result["readers"]}
    assert rows["sentence_restater"]["findings"] is None
    reasons = " ".join(result["reasons"])
    raised = isinstance(record, OSError)
    causes = [record.strerror] if raised else record["reasons"]
    assert all(part in reasons for part in ("sentence_restater", "again", "--doc_change_list_file", *causes))
    assert (rows["defect_hunt"]["findings"], rows["defect_hunt"]["output_state"]) == (2, "answered")
    if raised:
        return
    assert rows["sentence_restater"]["output_state"] == record["output_state"]
    if "result" in record:
        assert "the whole reply" in Path(rows["sentence_restater"]["report_file"]).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"findings": None},
        {"findings": {"anchor": "Alpha beta", "problem": "p"}},
        {"findings": ["Alpha beta is unclear"]},
        {"findings": [finding("Alpha beta"), {"anchor": "Kappa", "confidence": "sure"}]},
        {"findings": [finding("Alpha beta", " \n")]},
        {"findings": [finding("Alpha beta", None)]},
        {"findings": [finding("Alpha beta", 5)]},
    ],
    ids=["no findings", "null", "an object", "a text", "one without a problem", "a blank problem", "a null problem", "a number as problem"],
)
def test_a_reader_without_usable_findings_failed_and_the_other_readers_findings_are_kept(tool, answer):
    records = {"sentence_restater": answered() | {"answer": {"output_state": "answered", **answer}}, "defect_hunt": answered(finding("Kappa lambda", "kept"))}
    tool.snapshots.mkdir()
    code, result = tool.doc(*BOTH, records=records)
    assert code == 2 and all(part in " ".join(result["reasons"]) for part in ("sentence_restater", "again")) and not tool.snapshot.exists()
    assert [change["text"] for change in tool.changes()] == ["Cold read: kept"] and result["unplaced"] == []
    rows = {row["reader"]: row for row in result["readers"]}
    assert (rows["sentence_restater"]["output_state"], rows["sentence_restater"]["findings"]) == ("unparsed_answer", None)
    assert "the whole reply" in Path(rows["sentence_restater"]["report_file"]).read_text(encoding="utf-8")


def test_a_finding_with_an_empty_problem_is_dropped_with_a_warning_and_the_read_counts(tool):
    tool.expects_warnings = True
    tool.snapshots.mkdir()
    code, result = tool.doc(records={"sentence_restater": answered(finding("Alpha beta", ""), finding("Kappa lambda", "kept"))})
    assert code == 1 and tool.snapshot.exists() and result["readers"][0]["findings"] == 1
    assert [change["text"] for change in tool.changes()] == ["Cold read: kept"] and result["unplaced"] == []
    [warning] = result["warnings"]
    assert "sentence_restater" in warning and "1 of its 2 findings" in warning and result["readers"][0]["report_file"] in warning


def test_a_finding_without_an_anchor_is_unplaced_and_its_reader_did_not_fail(tool):
    code, result = tool.file(records={"sentence_restater": answered({"problem": "why", "confidence": "sure"})})
    assert code == 1 and result["readers"][0]["output_state"] == "answered" and [item["problem"] for item in result["unplaced"]] == ["why"]


@pytest.mark.parametrize(
    ("argv", "records", "has_folders"),
    [
        (BOTH, {"sentence_restater": FAILED, "defect_hunt": FAILED}, True),
        ((), {"sentence_restater": answered(finding("Alpha beta", ""), finding("Kappa", ""))}, True),
        ((*BOTH, "--zero_context"), {"sentence_restater": answered(finding("Alpha beta")), "defect_hunt": answered(finding("nowhere"))}, False),
    ],
    ids=["no reply", "one reader without usable findings", "no reader's folder can be made"],
)
def test_when_every_reader_fails_the_doc_change_list_is_empty(tool, monkeypatch, argv, records, has_folders):
    """Without --zero_context, the glossary needs a temporary folder too, and the run stops before any reader starts."""
    if not has_folders:
        monkeypatch.setattr(tempfile, "tempdir", str(tool.tmp_path / "missing"))
    code, result = tool.file(*argv, records=records)
    if not has_folders:
        reasons = [reason for reason in result["reasons"] if "No such file or directory" in reason]
        assert all(any(names(reader, reason) for reason in reasons) for reader in ("defect_hunt", "sentence_restater"))
    assert code == 2 and tool.changes() == [] and result["changes"] == 0 and result["unplaced"] == []


def test_the_fields_for_a_google_doc(tool):
    tool.snapshots.mkdir()
    tool.read["header_before_first_hr"] = "Owner: x · Status: #not_user_approved #nonsuch\n"
    code, result = tool.doc("--model", "some-model", records={"sentence_restater": answered(finding("Alpha beta"), finding("nowhere", "lost"))})
    assert code == 1
    assert (result["doc"], result["file"], result["title"], result["subtype"]) == ("DOC9", None, "a__nonsuch", "__nonsuch")
    assert "Owner: x" in result["header"] and result["revision_id"] == "REV"
    assert sorted(result["undefined_header_terms"]) == ["#nonsuch", "__nonsuch"]
    assert (result["context"], result["changes"]) == ("minimal", 1)
    (row,) = result["readers"]
    assert row == {
        "reader": "sentence_restater",
        "model": "some-model",
        "output_state": "answered",
        "findings": 2,
        "cost_usd": 0.1,
        "wall_s": 60,
        "brief_file": str(tool.beside("sentence_restater", "brief")),
        "report_file": str(tool.beside("sentence_restater", "report")),
    }
    (lost,) = result["unplaced"]
    assert lost.pop("reason") and lost == {"anchor": "nowhere", "problem": "lost", "from_writing_guide": False}
    assert result["doc_change_list_file"] == str(tool.out) and result["cold_read_snapshot_file"] == str(tool.snapshot)
    assert (
        "undefined_header_terms" in result["steps_after_the_read"]
        and "doc_full_review_record" not in result["steps_after_the_read"]
        and "report_file" not in result["steps_after_the_read"]
    )


def test_the_fields_for_a_file_given_by_a_relative_path(tool, monkeypatch):
    monkeypatch.chdir(tool.tmp_path)
    Path("doc.md").write_text(TEXT, encoding="utf-8")
    code = tool.run_raw("--file", "doc.md", "--doc_change_list_file", "cl.json", "--zero_context")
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
    assert (result["undefined_header_terms"], result["context"], result["unplaced"]) == ([], "zero", [])
    assert result["doc_change_list_file"] == str(tool.tmp_path / "cl.json")
    assert result.get("cold_read_snapshot_file") is None
    assert (
        "undefined_header_terms" in result["steps_after_the_read"]
        and "doc_full_review_record" not in result["steps_after_the_read"]
        and "report_file" not in result["steps_after_the_read"]
    )


def test_only_after_a_full_read_of_a_google_doc_steps_after_the_read_says_to_record_it(tool):
    """It gives the fingerprint of the text that the readers saw, and how to get the one after fixes, also on a machine without snapshots."""
    tool.while_reading = lambda: tool.check.update(fingerprint="v1:later")
    code, result = tool.run("--doc", "https://docs.google.com/document/d/DOC9/edit?tab=t.second", "--full")
    assert code == 0 and all(part in result["steps_after_the_read"] for part in ("doc_full_review_record DOC9 ", "v1:abc", "check_cold_read DOC9 "))
    assert "cold_read_snapshot_file" not in result and not tool.snapshots.exists()
    tool.check["revision_id"] = "EDITED SINCE THE READ"
    after_an_edit = tool.doc("--full")[1]["steps_after_the_read"]
    assert "v1:" not in after_an_edit and "check_cold_read DOC9 " in after_an_edit
    assert "doc_full_review_record" not in tool.file("--full")[1]["steps_after_the_read"]


# Findings that are in the doc_change_list, in unplaced, and in both
LISTED = [[finding("Kappa lambda")], [finding("nowhere")], [finding("Kappa lambda"), finding("nowhere")]]


@pytest.mark.parametrize("findings", LISTED)
@pytest.mark.parametrize(("argv", "account"), [([], "claude"), (["--account", "codex"], "codex")])
def test_steps_after_the_read_gives_the_commands_that_count_the_words_of_a_google_docs_doc_change_list_and_apply_it(tool, argv, account, findings):
    code, result = tool.doc(*argv, records={"sentence_restater": answered(*findings)})
    (count,) = re.finditer(r"nn\.pinfo\.prose_review\.page_growth_check ([^`\n]*)", result["steps_after_the_read"])
    (apply,) = re.finditer(r"nn-gdocs[^`\n]*doc_change_list_apply[^`\n]*", result["steps_after_the_read"])
    words = shlex.split(count[1])
    options = {words[place]: words[place + 1] for place in (words.index("--doc"), words.index("--account"))}
    assert options == {"--doc": "DOC9", "--account": account} and str(tool.out) in words and len(words) == 5 and count.start() < apply.start()
    words = shlex.split(apply[0])
    assert code == 1 and words[1:5] == ["--account", account, "doc_change_list_apply", "DOC9"]
    assert words[5:] == ["--changes", str(tool.out)]


@pytest.mark.parametrize("findings", LISTED)
def test_steps_after_the_read_for_a_file_says_to_change_the_file_or_the_google_doc_it_is_exported_from(tool, findings):
    code, result = tool.file(records={"sentence_restater": answered(*findings)})
    assert code == 1 and str(tool.tmp_path / "doc.md") in result["steps_after_the_read"]
    assert "yourself" in result["steps_after_the_read"] and re.search(r"exported from a Google Doc.*change that doc", result["steps_after_the_read"])
    assert "doc_change_list_apply" not in result["steps_after_the_read"] and "page_growth_check" not in result["steps_after_the_read"]


@pytest.mark.parametrize("findings", LISTED)
@pytest.mark.parametrize("source", ["doc", "file"])
def test_steps_after_the_read_says_to_triage_the_unplaced_findings_too(tool, source, findings):
    _, result = getattr(tool, source)(records={"sentence_restater": answered(*findings)})
    assert re.search(r"triage[^.:]*doc_change_list[^.:]*unplaced", result["steps_after_the_read"])


# Kept cases


def test_after_a_read_of_a_text_with_kept_cases_the_commands_save_the_whole_new_text_and_try_it(tool, monkeypatch):
    """The file is mended after the read. The URL, the file's folder and its title have what a shell would change without quotation marks."""
    monkeypatch.chdir(tool.tmp_path)
    title = "Walrus's skill__instructions"
    of_doc, of_file = keep_cases(tool.tmp_path / "home", "a__nonsuch", title)
    url = "https://docs.google.com/document/d/DOC9/edit?tab=t.second&pli=1"
    code, result = tool.run("--doc", url, "--account", "codex", records={"sentence_restater": answered(finding("Kappa lambda"))})
    steps = result["steps_after_the_read"]
    [(place, saved)] = saving_lines(steps, tool.tmp_path / "doc").items()
    apply = next(number for number, line in enumerate(steps.splitlines()) if "doc_change_list_apply" in line)
    assert code == 1 and saved == (NEW_TEXT, read_of(url, "codex")) and apply < place < trying_line(steps, of_doc)
    file = Path("the walrus's folder/SKILL.md")
    file.parent.mkdir()
    file.write_text(TEXT, encoding="utf-8")
    code, result = tool.run("--file", str(file), "--title", title)
    mended = f"{TEXT}\nMu nu.\n"
    file.write_text(mended, encoding="utf-8")
    steps = result["steps_after_the_read"]
    lines = saving_lines(steps, tool.tmp_path / "file")
    assert code == 0 and [*lines.values()] == [(mended, None), (NEW_TEXT, read_of(title, "claude"))]
    assert max(lines) < trying_line(steps, of_file)


WALRUS_PROMPT = ["--title", "walrus__prompt"]


@pytest.mark.parametrize(
    ("kept", "options", "records", "code"),
    [
        pytest.param(["walrus__instructions", "walrus", "walrus__prompt_old", "old_walrus__prompt"], WALRUS_PROMPT, {}, 0, id="those of other titles"),
        pytest.param(["walrus_skill__instructions"], [], {}, 0, id="an export without --title"),
        pytest.param(None, WALRUS_PROMPT, {}, 0, id="no folder"),
        pytest.param(["walrus__prompt"], [*WALRUS_PROMPT, "--dry_run"], {}, 0, id="a dry run"),
        pytest.param(["walrus__prompt"], WALRUS_PROMPT, {"sentence_restater": FAILED}, 2, id="the only reader fails"),
    ],
)
def test_nothing_is_said_about_kept_cases(tool, kept, options, records, code):
    if kept is not None:
        keep_cases(tool.tmp_path / "home", *kept)
    got, result = tool.file(*options, name="SKILL.md", records=records)
    assert got == code and not [word for word in ("misled_text_cases", "agent_eval_run") if word in json.dumps(result)]


def test_a_tag_the_glossary_defines_is_not_undefined_however_it_is_written(tool):
    header = "Owner: x · Status: #Not_User_Approved · #last-edit: 2026-12-24 · #LAST_FAST_REVIEW: pending · #nonsuch\n\n---\nBody.\n"
    assert tool.file("--zero_context", text=header, name="a__hld.md")[1]["undefined_header_terms"] == ["#nonsuch"]


def test_a_term_that_shares_its_glossary_row_is_defined_and_a_subtype_is_the_last_ending(tool):
    _, result = tool.file("--zero_context", text=f"Owner: x · Status: #not_user_approved · #deferred\n\n---\n{TEXT}", name="some__page__handoff.md")
    assert result["subtype"] == "__handoff" and result["undefined_header_terms"] == []


def test_the_header_and_its_tags_are_as_if_the_pending_suggestions_were_accepted(tool):
    head = "[+SUGGESTED_INS:Parent: up · ]Owner: x · Status: #not_user_approved · [-SUGGESTED_DEL:#suggest][+SUGGESTED_INS:#edit #nonsuch]\n\n"
    tool.read |= {"text": f"{head}{TEXT}", "header_before_first_hr": head, "suggestions": pending(head)}
    _, result = tool.doc("--zero_context")
    assert result["header"] == "Parent: up · Owner: x · Status: #not_user_approved · #edit #nonsuch"
    assert result["undefined_header_terms"] == ["__nonsuch", "#nonsuch"]
    brief = tool.beside("sentence_restater", "brief").read_text(encoding="utf-8")
    assert (
        "Parent: up · Owner: x · Status: #not_user_approved · #edit #nonsuch\n" in brief
        and LIVE_MEANINGS["#edit"] in brief
        and LIVE_MEANINGS["#suggest"] not in brief
    )


# The doc_change_list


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
    ],
)
def test_a_finding_is_a_change_when_its_anchor_occurs_once_and_unplaced_otherwise(tool, anchor, find):
    code, result = tool.file(records={"sentence_restater": answered(finding(anchor, "why"))})
    assert code == 1
    if find is None:
        assert tool.changes() == []
        (item,) = result["unplaced"]
        assert item["problem"] == "why" and item["reason"]
    else:
        assert tool.changes() == [{"op": "comment", "find": find, "text": "Cold read: why"}]
        assert result["unplaced"] == []


def test_the_most_harmful_changes_come_first_and_name_the_doc(tool):
    records = {
        "sentence_restater": answered(finding("Kappa lambda", "c0", harm="wrong_action"), finding("Alpha", "c1", harm="lost_time")),
        "defect_hunt": answered(finding("Eta theta", "h0", harm="stuck"), finding("Delta", "h1", harm="wrong_action"), finding("iota", "h2", harm="stuck")),
    }
    assert tool.doc(*BOTH, records=records)[0] == 1
    assert tool.changes() == [
        {"op": "comment", "doc": "DOC9", "find": "Kappa lambda", "text": "Cold read: c0"},
        {"op": "comment", "doc": "DOC9", "find": "Delta", "text": "Cold read: h1"},
        {"op": "comment", "doc": "DOC9", "find": "Eta theta", "text": "Cold read: h0"},
        {"op": "comment", "doc": "DOC9", "find": "iota", "text": "Cold read: h2"},
        {"op": "comment", "doc": "DOC9", "find": "Alpha", "text": "Cold read: c1"},
    ]


def test_a_finding_without_a_known_harm_stands_between_the_worst_and_the_least(tool):
    findings = [finding("Alpha", harm="lost_time"), finding("Delta"), finding("Eta", harm=["stuck"]), finding("Kappa", harm="wrong_action")]
    tool.file(records={"sentence_restater": answered(*findings)})
    assert [change["find"] for change in tool.changes()] == ["Kappa", "Delta", "Eta", "Alpha"]


def test_a_merged_change_stands_where_its_worst_finding_would_and_starts_with_it(tool):
    findings = [
        finding("Alpha", "between", harm="stuck"),
        finding("Delta epsilon", "mild", harm="lost_time"),
        finding("epsilon zeta", "worst", harm="wrong_action"),
    ]
    tool.file(records={"sentence_restater": answered(*findings)})
    assert [(change["find"], change["text"]) for change in tool.changes()] == [
        ("Delta epsilon zeta", "Cold read: worst\n\nCold read: mild"),
        ("Alpha", "Cold read: between"),
    ]


def test_the_most_harmful_unplaced_finding_comes_first(tool):
    _, result = tool.file(
        records={"sentence_restater": answered(finding("nowhere", "mild", harm="lost_time"), finding("not here", "worst", harm="wrong_action"))}
    )
    assert [item["problem"] for item in result["unplaced"]] == ["worst", "mild"]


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
    restates = answered(*[finding(anchor, f"p{n}") for n, anchor in enumerate(anchors[1:], 1)], finding("Kappa", "apart"))
    _, result = tool.file(*BOTH, records={"defect_hunt": hunts, "sentence_restater": restates})
    merged, apart = tool.changes()
    assert merged["find"] == find and apart["find"] == "Kappa" and result["changes"] == 2
    expected = [f"Cold read: p{n}" for n in range(len(anchors))]
    assert sorted(merged["text"].split("\n\n")) == sorted(expected)


@pytest.mark.parametrize(
    ("argv", "confidence", "comment"),
    [
        ([], {"confidence": "unsure"}, "Cold read: why (the reader was unsure)"),
        ([], {"confidence": "sure"}, "Cold read: why"),
        (["--zero_context"], {"confidence": "unsure"}, "Cold read (zero-context): why (the reader was unsure)"),
    ],
)
def test_the_comment(tool, argv, confidence, comment):
    tool.file(*argv, records={"sentence_restater": answered({"anchor": "Alpha", "problem": "why", **confidence})})
    assert [change["text"] for change in tool.changes()] == [comment]


def test_an_unplaced_finding_says_when_the_reader_was_unsure(tool):
    _, result = tool.file(records={"sentence_restater": answered(finding("nowhere", "why", "unsure"))})
    assert ["unsure" in item["problem"] for item in result["unplaced"]] == [True]


# What a reader is given


@pytest.mark.parametrize("reader", ["sentence_restater", "defect_hunt"])
def test_the_live_glossary_is_in_the_brief_file_unless_zero_context_and_no_other_nn_file_is(tool, reader):
    tool.file("--reader", reader)
    minimal = tool.beside(reader, "brief").read_text(encoding="utf-8")
    assert all(meaning in minimal for meaning in LIVE_MEANINGS.values()) and tool.briefs[reader] in minimal
    tool.file("--reader", reader, "--zero_context")
    zero = tool.beside(reader, "brief").read_text(encoding="utf-8")
    assert not [meaning for meaning in LIVE_MEANINGS.values() if meaning in zero] and tool.briefs[reader] in zero
    assert checkout_texts_in(minimal) == checkout_texts_in(zero) == []


@pytest.mark.parametrize(
    ("failure", "options"),
    [
        (None, []),
        (FileNotFoundError(2, "No such file or directory", "nn-gdocs"), []),
        (subprocess.TimeoutExpired("nn-gdocs", 5), ["--dry_run"]),
        (subprocess.CompletedProcess([], 2, json.dumps(live_glossary()), "Token expired\n"), []),
        (subprocess.CompletedProcess([], 0, "Please sign in.\n", ""), []),
        ({"title": "NN_glossary"}, []),
        ({"text": "The words moved.\n| Term | Meaning |\n| --- | --- |\n"}, []),
    ],
    ids=["it works", "cannot start", "too slow, in a dry run", "exits with an error", "not JSON", "no text", "no term's row"],
)
def test_the_glossary_is_the_live_one_or_else_the_checkouts(tool, failure, options):
    """The live one defines #live_only, and only it does. The two give __contract different meanings."""
    tool.glossary_failure = failure
    text = f"Owner: x · Status: #edit · #live_only\n\n---\n{TEXT}"
    code, result = tool.file(*options, text=text, name="a__contract.md", records={"sentence_restater": answered(finding("Alpha beta"))})
    assert code == (0 if options else 1) and tool.timeouts == [5]
    assert result["undefined_header_terms"] == (["#live_only"] if failure else [])
    told = [tool.err, " ".join(result.get("warnings", []))]
    assert ["glossary" in text.lower() for text in told] == [bool(failure)] * 2
    if options:
        return
    brief = tool.beside("sentence_restater", "brief").read_text(encoding="utf-8")
    if failure:
        assert all(meaning in brief for meaning in checkout_meanings()) and "Live: " not in brief
    else:
        assert all(meaning in brief for meaning in LIVE_MEANINGS.values()) and checkout_texts_in(brief) == []
        assert not [part for part in (*DELETED_ROW, "SUGGESTED", "example.com", "|  |") if part in brief]


NN, WALRUS, HERON = "NN_glossary", "walrus__glossary", "heron__glossary"
TOO_SLOW = subprocess.TimeoutExpired("nn-gdocs", 5)


@pytest.mark.parametrize(
    ("source", "owner", "argv", "failing", "got"),
    [
        pytest.param("doc", "walrus_test_manager", [], {}, {NN: "Live", WALRUS: "Live"}, id="a doc's owner"),
        pytest.param("doc", "walrus_test_manager", ["--zero_context"], {}, {}, id="zero_context"),
        pytest.param("doc", None, [], {}, {NN: "Live"}, id="a doc without an owner"),
        pytest.param("doc", "crab_manager", [], {}, {NN: "Live"}, id="an owner without a glossary"),
        pytest.param("file", "walrus_manager", [], {}, {NN: "Live", WALRUS: "Live"}, id="a file's Owner line"),
        pytest.param("file", None, [], {}, {NN: "Live", HERON: "Live"}, id="a file without an Owner line: the agent"),
        pytest.param("doc", "walrus_manager", [], {WALRUS: TOO_SLOW}, {NN: "Live", WALRUS: "File"}, id="its read is too slow"),
        pytest.param("doc", "walrus_manager", [], {WALRUS: None}, {NN: "Live", WALRUS: "File"}, id="its ID is missing"),
        pytest.param("doc", "walrus_manager", [], {NN: TOO_SLOW}, {NN: "File", WALRUS: "Live"}, id="the read of NN_glossary is too slow"),
    ],
)
def test_the_readers_get_NN_glossary_and_the_one_of_the_documents_owner(tool, three_glossaries, monkeypatch, source, owner, argv, failing, got):
    """The agent is always heron_manager. The header's tag and the title's subtype stand only in heron__glossary, and are defined for every document."""
    monkeypatch.setenv("NN_AGENT_NAME", "heron_manager")
    for name, failure in failing.items():
        if name == NN:
            tool.glossary_failure = failure
        else:
            three_glossaries.fail(name, failure)
    tool.expects_warnings = bool(failing)
    header = "Status: draft · #heron_tag"
    if source == "doc":
        tool.read |= {"text": f"{header}\n\n---\n{TEXT}", "header_before_first_hr": header, "owner": owner, "title": "a__heron_song"}
        code, result = tool.doc(*argv)
    else:
        code, result = tool.file(*argv, text=f"Owner: {owner} · {header}\n\n---\n{TEXT}" if owner else f"{header}\n\n---\n{TEXT}", name="a__heron_song.md")
    brief = tool.beside("sentence_restater", "brief").read_text(encoding="utf-8")
    own = {(name, state): meaning(TERMS[name][0][0], state) for name in (NN, WALRUS, HERON) for state in ("Live", "File")} | {(NN, "Live"): UNUSED_MEANING}
    assert code == 0 and {key for key, text in own.items() if text in brief} == set(got.items())
    parts = [part for name, state in got.items() for part in ([] if name == NN else [f"\n# {name}\n"]) + [own[name, state]]]
    places = [brief.index(part) for part in parts]
    assert places == sorted(places) and [name for name in (NN, WALRUS, HERON) if f"\n# {name}\n" in brief] == [name for name in got if name != NN]
    assert result["undefined_header_terms"] == [] and meaning("#heron_tag") in brief and meaning("__heron_song") in brief
    warnings = " ".join(result.get("warnings", []))
    assert [name for name in (NN, WALRUS, HERON) if name in warnings] == list(failing)


@pytest.mark.parametrize("glossaries", ["three_glossaries", "one_glossary"])
def test_a_doc_whose_owner_cannot_be_read_gets_NN_glossary_and_a_warning_if_there_are_others(tool, request, glossaries):
    request.getfixturevalue(glossaries)
    tool.expects_warnings = glossaries == "three_glossaries"
    tool.read |= {"owner": None, "drive_values_error": "Drive is down for walruses"}
    code, result = tool.doc()
    brief = tool.beside("sentence_restater", "brief").read_text(encoding="utf-8")
    assert code == 0 and UNUSED_MEANING in brief and [name for name in (WALRUS, HERON) if name in brief] == []
    told = [tool.err, " ".join(result.get("warnings", []))]
    assert ["owner" in text and "Drive is down for walruses" in text for text in told] == [tool.expects_warnings] * 2


CONTRACT_GIVEN = "The walrus sleeps[+SUGGESTED_INS: at night].\nIt eats[-SUGGESTED_DEL: old] fish.\nIt swims in [the pool](https://example.com/pool).\n"
CONTRACT_SEEN = "The walrus sleeps at night.\nIt eats fish.\nIt swims in the pool."
NO_CONTRACT = subprocess.CompletedProcess([], 2, "", "a warning\nno doc has this title\n")


@pytest.mark.parametrize(
    ("source", "argv", "failure", "get_it"),
    [
        pytest.param("doc", ["--full", *WITH_TERM_CHECKERS], None, FULL[:2], id="a full read"),
        pytest.param("doc", [], NO_CONTRACT, [], id="no contract"),
        pytest.param("doc", [], subprocess.TimeoutExpired("nn-gdocs", 60), [], id="too slow"),
        pytest.param("file", [], None, ["defect_hunt"], id="a file"),
        pytest.param("file", ["--zero_context"], None, [], id="zero_context"),
    ],
)
def test_the_defect_hunts_of_a_test_plan_get_the_contract_of_its_subsystem_too(tool, source, argv, failure, get_it):
    """It stands between the document and the answer format, with a line that marks its end. The rest is as in a brief without the contract."""
    tool.names_a_reader = False
    tool.read["title"] = "walrus__test_plan"

    def read(contract):
        tool.contract, tool.expects_warnings = contract, contract in (NO_CONTRACT, failure)
        records = {"defect_hunt": answered(finding("Kappa lambda", "kept"))}
        code, result = tool.doc(*argv, records=records) if source == "doc" else tool.file(*argv, name="walrus__test_plan.md", records=records)
        (change,) = tool.changes()
        assert code == 1 and change["find"] == "Kappa lambda" and "kept" in change["text"]
        return result, {row["reader"]: tool.beside(row["reader"], "brief").read_text(encoding="utf-8") for row in result["readers"]}

    result, briefs = read(failure or {"text": CONTRACT_GIVEN, "title": "walrus__contract", "document_id": "DOC7", "suggestions": pending(CONTRACT_GIVEN)})
    assert sorted(briefs) == (sorted([*FULL_AND_GENERAL, MISUSED, PARAPHRASED]) if "--full" in argv else ["defect_hunt", GENERAL])
    assert ("walrus__contract" in [command[4] for command in tool.commands]) == ("--zero_context" not in argv)
    behind = {reader: brief.partition(TEXT.strip())[2] for reader, brief in briefs.items() if reader in FULL[:2]}
    assert all(behind.values())
    for reader, brief in briefs.items():
        if reader in get_it:
            assert brief.count(CONTRACT_SEEN) == behind[reader].count(CONTRACT_SEEN) == 1 and "example.com/pool" not in brief
        else:
            assert not [line for line in CONTRACT_SEEN.splitlines() if line in brief]
    if failure:
        (warning,) = result["warnings"]
        causes = ["walrus__contract", *(["no doc has this title"] if failure is NO_CONTRACT else [])]
        assert all(cause in warning for cause in causes) and any(all(cause in line for cause in causes) for line in tool.err.splitlines())
    if get_it:
        alone = read(NO_CONTRACT)[1]["defect_hunt"].partition(TEXT.strip())[2].splitlines()
        for reader in get_it:
            before, _, after = behind[reader].partition(CONTRACT_SEEN)
            after = after.splitlines()
            shared = len(os.path.commonprefix([alone[::-1], after[::-1]]))
            document_end, answer_format = alone[: len(alone) - shared], alone[len(alone) - shared :]
            assert '"findings"' in "\n".join(answer_format) and "".join(after[: len(after) - shared]).strip()
            assert before.splitlines()[: len(document_end)] == document_end


DOCS = "https://docs.google.com/document/d"
CONTRACT_LINKS = f"[tusk__contract]({DOCS}/ID1/edit) · [blubber__contract]({DOCS}/ID2/edit)"


@pytest.mark.parametrize(
    ("source", "links", "in_text", "fails"),
    [
        pytest.param("doc", CONTRACT_LINKS, f"[flipper__contract]({DOCS}/ID3/edit)", False, id="a doc"),
        pytest.param("file", "[[tusk__contract]]", "nothing", False, id="a file, whose link has no address"),
        pytest.param("doc", f"[[tusk__contract]] · [blubber__contract]({DOCS}/ID2/edit)", "nothing", False, id="a doc with a title before a link"),
        pytest.param("doc", f"[tusk__contract]({DOCS}/ID1/edit) · [[blubber__contract]]", "nothing", False, id="a doc with a title after a link"),
        pytest.param("doc", f"[seal__AA]({DOCS}/ID4/edit)", f"[tusk__contract]({DOCS}/ID1/edit)", False, id="a link only below the header"),
        pytest.param("doc", CONTRACT_LINKS, "nothing", True, id="the contract can't be read"),
    ],
)
def test_the_defect_hunt_of_a_design_gets_the_contract_that_its_header_links(tool, source, links, in_text, fails):
    """The first one there. Its name can differ from the design's, because one contract often covers several designs."""
    tool.names_a_reader, tool.contract_title = False, "tusk__contract"
    header = f"Parent: [ivory__AA]({DOCS}/ID5/edit) · Status: #live\nRead to change: {links}"
    text = f"{header}\n\n---\n{TEXT}The rest is in {in_text}.\nHere it ends.\n"
    if "tusk" in links:
        tool.contract = (
            NO_CONTRACT if fails else {"text": CONTRACT_GIVEN, "title": "tusk__contract", "document_id": "ID1"} | {"suggestions": pending(CONTRACT_GIVEN)}
        )
    tool.expects_warnings = fails
    records = {"defect_hunt": answered(finding("Kappa lambda", "kept"))}
    if source == "doc":
        tool.read |= {"title": "walrus__HLD", "text": text, "header_before_first_hr": header}
        code, result = tool.doc(records=records)
    else:
        code, result = tool.file(text=text, name="walrus__HLD.md", records=records)
    [change] = tool.changes()
    assert code == 1 and change["find"] == "Kappa lambda" and "kept" in change["text"]
    before, _, behind = tool.beside("defect_hunt", "brief").read_text(encoding="utf-8").partition("Here it ends.")
    is_given = "tusk" in links and not fails
    assert (behind.count(CONTRACT_SEEN), before.count(CONTRACT_SEEN)) == (int(is_given), 0)
    assert is_given or not [line for line in CONTRACT_SEEN.splitlines() if line in behind]
    if fails:
        assert "tusk__contract" in " ".join(result["warnings"])
    else:
        assert "contract" not in tool.err


@pytest.mark.parametrize("reader", ["sentence_restater", "defect_hunt"])
def test_a_zero_context_brief_has_the_document_its_metadata_and_the_answer_format(tool, reader):
    tool.file("--reader", reader, "--zero_context", text=f"Owner: someone · Status: #not_user_approved\n\n---\n{TEXT}", name="page__HLD.md")
    brief = tool.beside(reader, "brief").read_text(encoding="utf-8")
    meanings = [LIVE_MEANINGS[term] for term in ("__HLD", "#not_user_approved")]
    for part in ("page__HLD", "Owner: someone", *meanings, "Kappa lambda.", '"findings"', "anchor", "problem", "confidence"):
        assert part in brief
    assert UNUSED_MEANING not in brief


def test_only_sentence_restater_sees_sentence_ids(tool):
    tool.file(*BOTH, "--zero_context")
    assert re.search(r"\[s\d+\] Eta theta iota\.", tool.beside("sentence_restater", "brief").read_text(encoding="utf-8"))
    hunted = tool.beside("defect_hunt", "brief").read_text(encoding="utf-8")
    assert "Delta epsilon zeta. Eta theta iota." in hunted and not re.search(r"\[s\d+\] (Alpha|Delta|Eta|Kappa)", hunted)


def test_a_google_docs_text_has_no_heading_marks_and_only_the_words_of_a_link(tool):
    tool.read["text"] = "## Steps\nSee [the page](https://example.com/page) now.\n"
    tool.doc("--reader", "defect_hunt", "--zero_context", records={"defect_hunt": answered(finding("See the page now"), finding("Steps"))})
    assert [change["find"] for change in tool.changes()] == ["See the page now", "Steps"]
    brief = tool.beside("defect_hunt", "brief").read_text(encoding="utf-8")
    assert "Steps\nSee the page now." in brief and "## Steps" not in brief and "example.com" not in brief


@pytest.mark.parametrize(
    ("given", "accepted"),
    [
        ("Alpha[+SUGGESTED_INS: new] beta.", "Alpha new beta."),
        ("Alpha[-SUGGESTED_DEL: old] beta.", "Alpha beta."),
        ("Alpha [-SUGGESTED_DEL:old][+SUGGESTED_INS:new] beta.", "Alpha new beta."),
        ("[+SUGGESTED_INS:An added line.]", "An added line."),
        ("- kept[-SUGGESTED_DEL: old]", "- kept"),
        ("| kept | [-SUGGESTED_DEL:old] |", "| kept |  |"),
        ("3. [-SUGGESTED_DEL:x][+SUGGESTED_INS:y]", "3. y"),
        ("Alpha[+SUGGESTED_INS: in ][+SUGGESTED_INS:[the page](https://example.com/page)] beta.", "Alpha in the page beta."),
        ("Alpha [+SUGGESTED_INS:[the page](https://example.com/a_(b))] beta.", "Alpha the page beta."),
        ("Alpha [+SUGGESTED_LINK:[the page](https://example.com/page)] beta.", "Alpha the page beta."),
        ("Alpha [-SUGGESTED_LINK:the page] beta.", "Alpha the page beta."),
    ],
    ids=[
        "insertion",
        "deletion",
        "replacement",
        "added line",
        "part of a list item",
        "part of a table row",
        "a numbered item's whole text",
        "insertion with a link",
        "address with parentheses",
        "added link",
        "dropped link",
    ],
)
def test_the_readers_get_a_google_docs_text_with_its_suggestions_accepted(tool, given, accepted):
    text = f"First line.\n{given}\nLast line.\n"
    tool.read |= {"text": text, "suggestions": pending(text)}
    tool.doc(*BOTH, "--zero_context")
    for brief in tool.briefs.values():
        shown = re.sub(r"\[s\d+\] ?", "", brief)
        assert f"First line.\n{accepted}\nLast line." in shown


@pytest.mark.parametrize(
    "line",
    ["[-SUGGESTED_DEL:A dropped line.]", "- [-SUGGESTED_DEL:A dropped item.]", "2. [-SUGGESTED_DEL:two]", "| [-SUGGESTED_DEL:one] | [-SUGGESTED_DEL:two] |"],
    ids=["paragraph", "list item", "numbered list item", "table row"],
)
def test_a_line_that_is_only_a_suggested_deletion_becomes_an_empty_line_without_an_id(tool, line):
    text = f"1. one\n{line}\n3. z\n"
    tool.read |= {"text": text, "suggestions": pending(text)}
    tool.doc(*BOTH, "--zero_context")
    assert "[s1] 1. one\n\n[s2] 3. z" in tool.briefs["sentence_restater"]
    assert "1. one\n\n3. z" in tool.briefs["defect_hunt"]


@pytest.mark.parametrize(
    ("line", "suggested", "shown"),
    [
        ("Write [+SUGGESTED_INS:new] and [+SUGGESTED_INS:own] here.", "new", "Write new and [+SUGGESTED_INS:own] here."),
        ("Write [-SUGGESTED_DEL:own] here.", "\n", "Write [-SUGGESTED_DEL:own] here."),
        ("Write [+SUGGESTED_INS:see [1] now] here.", "see [1] now", "Write see [1] now here."),
    ],
    ids=["beside one of the doc's own", "only a line break is suggested", "square brackets"],
)
def test_only_a_marker_that_holds_the_text_of_a_suggestion_counts(tool, line, suggested, shown):
    suggestion = pending("[+SUGGESTED_INS:x]")[0] | {"text": suggested}
    tool.read |= {"text": f"{line}\nLast line.\n", "suggestions": [suggestion]}
    tool.doc(*BOTH, "--zero_context")
    assert all(f"{shown}\n" in brief for brief in tool.briefs.values())


def test_a_bar_in_a_table_cells_own_text_is_shown_and_found_without_its_backslash(tool):
    """nn-gdocs read writes such a bar as \\|."""
    text = "Write one \\| two here.\n| three \\| four | [+SUGGESTED_INS:five \\| six] |\nLast line.\n"
    tool.read |= {"text": text, "suggestions": [pending("[+SUGGESTED_INS:x]")[0] | {"text": "five | six\n"}]}
    quotes = ["one \\| two", "three | four"]
    _, result = tool.doc(*BOTH, "--zero_context", records={"sentence_restater": answered(*[finding(quote) for quote in quotes])})
    assert "[s1] Write one \\| two here.\n[s2] | three | four | five | six |\n[s3] Last line." in tool.briefs["sentence_restater"]
    assert "Write one \\| two here.\n| three | four | five | six |\nLast line." in tool.briefs["defect_hunt"]
    assert [change["find"] for change in tool.changes()] == quotes and result["unplaced"] == []


@pytest.mark.parametrize(
    ("field", "own"),
    [
        ({"suggestions": []}, True),
        ({"suggestions": pending("[+SUGGESTED_INS:another text]")}, True),
        ({"suggestions": pending("[+SUGGESTED_INS:new]")}, False),
        ({}, False),
    ],
    ids=["no suggestion", "another suggestion", "this suggestion", "no field"],
)
def test_text_that_looks_like_a_marker_is_the_docs_own_unless_it_holds_a_suggestion(tool, field, own):
    marked = "Write [+SUGGESTED_INS:new] here."
    tool.read |= {"text": f"{marked}\nLast line.\n", **field}
    records = {
        "sentence_restater": answered(finding("Write [+SUGGESTED_INS:new] here", "the marks")),
        "defect_hunt": answered(finding("Write new here", "the word")),
    }
    _, result = tool.doc(*BOTH, "--zero_context", records=records)
    for brief in tool.briefs.values():
        assert (marked in brief, "Write new here." in brief) == (own, not own)
    assert [change["find"] for change in tool.changes()] == ["Write [+SUGGESTED_INS:new] here"] * own
    assert [item["problem"] for item in result["unplaced"]] == (["the word"] if own else ["the marks", "the word"])


@pytest.mark.parametrize("anchor", ["new part", "Alpha new", "delta epsilon"], ids=["inserted text", "partly inserted text", "across a deletion"])
def test_a_quote_that_touches_a_suggestion_is_unplaced_and_one_beside_it_is_a_change(tool, anchor):
    text = "Alpha[+SUGGESTED_INS: new part] beta gamma delta[-SUGGESTED_DEL: old] epsilon zeta.\n"
    tool.read |= {"text": text, "suggestions": pending(text)}
    _, result = tool.doc(records={"sentence_restater": answered(finding(anchor, "touches"), finding("beta gamma", "beside"))})
    assert [(change["find"], change["text"]) for change in tool.changes()] == [("beta gamma", "Cold read: beside")]
    (item,) = result["unplaced"]
    assert item["problem"] == "touches" and "suggest" in item["reason"].lower()


def test_a_quote_that_ends_where_a_suggestion_begins_or_starts_where_it_ends_is_a_change(tool):
    text = (
        "One two[+SUGGESTED_INS: new ]three four[-SUGGESTED_DEL: old] five six [-SUGGESTED_DEL:old ]seven eight "
        "[+SUGGESTED_LINK:[the page](https://example.com/page)] nine.\n"
    )
    tool.read |= {"text": text, "suggestions": pending(text)}
    quotes = ["One two", "three four", "five six", "seven eight", "the page"]
    _, result = tool.doc(records={"sentence_restater": answered(*[finding(quote) for quote in quotes])})
    assert [change["find"] for change in tool.changes()] == quotes and result["unplaced"] == []


def test_a_table_row_is_one_sentence(tool):
    """A row starts and ends with a bar."""
    tool.file(text="| Read it. Then stop. | It ends. Go on. |\n| One | Two |\n| Read it. Then stop.\nThe last line.\n")
    rows = "[s1] | Read it. Then stop. | It ends. Go on. |\n[s2] | One | Two |\n"
    assert f"{rows}[s3] | Read it. [s4] Then stop.\n[s5] The last line." in tool.briefs["sentence_restater"]


def test_a_table_row_with_a_line_break_in_a_cell_is_one_sentence_and_a_quote_across_the_break_is_placed(tool):
    """nn-gdocs read gives a line break in a cell as a vertical tab."""
    quote = "Read it.\x0bThen stop"
    tool.read |= {"text": f"| {quote}. | One |\nThe last line.\n"}
    _, result = tool.doc(records={"sentence_restater": answered(finding(quote))})
    assert f"[s1] | {quote}. | One |\n[s2] The last line." in tool.briefs["sentence_restater"]
    assert [change["find"] for change in tool.changes()] == [quote] and result["unplaced"] == []


def test_a_code_block_is_one_sentence_whatever_its_lines_hold(tool):
    first = "```bash\n# A note\nRun it. Then stop.\n\n1. Run it again.\n| One. | Two. |\n```\n"
    second = "~~~\nLook. Then go on.\n~~~\n"
    tool.file(text=f"{first}Then this.\n{second}The last line.\n")
    assert f"[s1] {first}[s2] Then this.\n[s3] {second}[s4] The last line." in tool.briefs["sentence_restater"]


@pytest.mark.parametrize(
    "marked",
    [
        *(f"|It ends{end} |then it goes on." for end in (".", "?", "!")),
        *(f"|It ends{end} |Then it goes on." for end in ('."', ".”", "?)", ".]", '.")', ".”])")),
        *(f"|It ends{end} then it goes on." for end in ('."', "?)", ".”])")),
        *(f"|It ends.) |{start} goes on." for start in ("12 more", "“this”", "école", "`run.py`", "#live")),
        "|Call main(now=...) -> int. |Then stop.",
        "|He said “wait...” The page, stand here.",
        *(f"|It ends. |{start} goes on." for start in ("Then it", "12 more", "“This”", "`run.py`", "#live")),
        "|There are 2. |Then stop.",
        "|it starts small\n|- a point\n\n|# 3 more",
        *(f"|Some words, {short} The page, stand here." for short in ("e.g.", "i.e.", "etc.", "vs.", "cf.")),
        "|It has parts (pages, lists, etc.) The page, stand here.",
        "|It says “i.e.” The page, stand here.",
        "|Use cf. this page. |then stop.",
        "|1. Read it.\n|2. Then look.\n|12. then stop.",
        r"|1\. Read it.",
        "|Run run.py and v2.1 now.",
        "|Run uv run ruff format . before every push. |Then push.",
        "|Write git add . The rest, git commit ... Then stop.",
        "|Wait... |Then stop.",
        *(f"|Do this:\n|{fence}bash\nRun it. Then stop.\n\nRun it again.\n{fence}" for fence in ("```", "~~~")),
        "|Do this:\n|```bash\n|Run it. |Then stop.\n\n|Run it again.",
        *(
            f"|{fence}\nRun it. Then stop.\n{inner}\nRun it again.\n{fence}"
            for fence, inner in (("```", "~~~"), ("~~~", "```"), ("```", "```python"), ("````", "```"))
        ),
        *(f"|```\nRun it. Then stop.\n{closing}" for closing in ("`````", "  ```", "```  ")),
        "|  ```\nRun it. Then stop.\n```",
    ],
)
def test_where_a_sentence_starts(tool, marked):
    """In marked, a | stands where a sentence starts."""
    marked += "\n|The last line."
    numbers = itertools.count(1)
    tool.file(text=marked.replace("|", "") + "\n")
    assert re.sub(r"\|", lambda _: f"[s{next(numbers)}] ", marked) in tool.briefs["sentence_restater"]


@pytest.mark.parametrize(
    ("text", "inside", "outside"),
    [
        ("Owner: x · Status: #not_user_approved\nBuilds: the tool\n\n---\nBody: y · Status: #live\n", ["Owner: x", "Builds: the tool"], ["Body"]),
        ("Owner: x · Status: #not_user_approved\n\nBody text.\n", ["Owner: x · Status: #not_user_approved"], ["Body"]),
        ("Owner: x · Exports To: y\n\nBody text.\n", ["Owner: x · Exports To: y"], ["Body"]),
        *(
            ("\n".join(["Owner: x · Status: #not_user_approved", *lines, "", "Body text.\n"]), ["Owner: x · Status: #not_user_approved", *lines], ["Body"])
            for lines in (
                ["Read to use: the tool, step by step.", "Read to change: any of its parts."],
                ["Read to use: the tool, step by step."],
                ["Read to change: any of its parts."],
                ["Related: another__AA"],
            )
        ),
        ("#live · #suggest\n\nBody text about #not_user_approved pages.\n", ["#live · #suggest"], ["Body"]),
        ("The Title\n\n#live\n\n---\nBody text.\n", ["#live"], ["Title", "Body"]),
        (r"**\#live · \#suggest**" + "\n\nBody text.\n", ["live", "suggest"], ["Body"]),
        ("Parent: up__AA\nRead to use: the tool.\n\nBody text.\n", ["Parent: up__AA", "Read to use: the tool."], ["Body"]),
    ],
)
def test_the_header_of_a_file(tool, text, inside, outside):
    header = tool.file(text=text)[1]["header"]
    assert all(part in header for part in inside) and not any(part in header for part in outside)


PROSE = "This page says what to do.\n"
HEAD = "Owner: x · Status: #not_user_approved\n"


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
    lines = "".join(f"Owner: agent_{n} · Status: #not_user_approved\n" for n in range(1, 8))
    header = tool.file(text=f"{lines}\n{TEXT}")[1]["header"]
    assert re.findall(r"agent_(\d)", header) == list("12345")


def test_only_the_first_run_of_header_like_lines_is_the_header(tool):
    header = tool.file(text=f"{HEAD}{PROSE}Owner: second · Status: #live\n\n{TEXT}")[1]["header"]
    assert "Owner: x" in header and "second" not in header


@pytest.mark.parametrize(
    "first",
    [
        "This page says what to do.\nIt is short.",
        "#live pages need #suggest.",
        "#nonsuch",
        "Owner: x",
        "Related: another__AA",
        "Read to use: the tool.\nRead to change: its parts.",
    ],
)
def test_first_lines_without_a_tag_an_owner_or_a_status_are_not_a_header(tool, first):
    assert tool.file(text=f"{first}\n\nMore text.\n")[1]["header"] is None


def test_the_header_of_a_google_doc_is_what_nn_gdocs_gives(tool):
    head = "Parent: [up](https://example.com/up) · Owner: x\n\nBuilds: the tool\n"
    tool.read |= {"text": f"{head}\nStatus: #not_user_approved · in the body\n", "header_before_first_hr": head}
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
def test_a_run_writes_only_the_doc_change_list_the_briefs_and_the_reports(tool, name, stem):
    (tool.tmp_path / "doc.md").write_text(TEXT, encoding="utf-8")
    before = tool.tree()
    tool.out = tool.tmp_path / "new" / "deeper" / name
    assert tool.file(*BOTH)[0] == 0
    after = tool.tree()
    beside = {f"new/deeper/{stem}__{reader}__{kind}.md" for reader in ("sentence_restater", "defect_hunt") for kind in ("brief", "report")}
    assert set(after) - set(before) == {f"new/deeper/{name}", f"new/deeper/{stem}__found_by.json"} | beside
    assert {path: after[path] for path in before} == before


def test_a_report_is_the_document_as_the_reader_saw_it_then_the_whole_reply(tool):
    reply = "First line.\n\n```json\n{}\n```\nLast line."
    tool.file(records={"sentence_restater": answered(result=reply)})
    report = tool.beside("sentence_restater", "report").read_text(encoding="utf-8")
    assert re.search(r"\[s\d+\] Kappa lambda\.", report) and report.index("Kappa lambda.") < report.index(reply)


def test_a_second_run_replaces_the_files_but_a_reader_with_no_reply_leaves_the_earlier_report(tool):
    tool.file(records={"sentence_restater": answered(finding("Alpha"), result="reply one")})
    tool.file(records={"sentence_restater": answered(result="reply two")}, text="Some other text.\n")
    report = tool.beside("sentence_restater", "report").read_text(encoding="utf-8")
    assert tool.changes() == [] and "reply two" in report and "reply one" not in report
    assert "Some other text." in tool.beside("sentence_restater", "brief").read_text(encoding="utf-8")
    _, result = tool.file(records={"sentence_restater": FAILED})
    assert "report_file" not in result["readers"][0]
    assert tool.beside("sentence_restater", "report").read_text(encoding="utf-8") == report


def test_a_file_that_cannot_be_written_is_an_error_with_the_systems_reason(tool):
    tool.out.mkdir(parents=True)
    code, result = tool.file()
    assert code == 2 and "directory" in " ".join(result["reasons"])


# Dry runs


@pytest.mark.parametrize("source", ["file", "doc"])
@pytest.mark.parametrize("has_snapshots", [False, True])
def test_a_dry_run_writes_nothing_and_runs_no_reader(tool, source, has_snapshots):
    (tool.tmp_path / "doc.md").write_text(TEXT, encoding="utf-8")
    if has_snapshots:
        tool.snapshots.mkdir()
    before = sorted(tool.tmp_path.rglob("*"))
    code, result = getattr(tool, source)("--dry_run")
    assert code == 0 and result["dry_run"] is True and len(tool.started) == 0
    assert sorted(tool.tmp_path.rglob("*")) == before
    assert result["planned_actions"] and all(isinstance(action, str) for action in result["planned_actions"])
    assert not READER_FIELDS & set(result)
    assert {"doc", "file", "title", "subtype", "header", "revision_id", "undefined_header_terms", "context"} <= set(result)
    assert [command[3:] for command in tool.commands[:1]] == [GLOSSARY_CALL] and (len(tool.commands) > 1) == (source == "doc")


def test_pack_sha256_changes_only_with_the_context(tool):
    first, again, zero = (
        tool.file("--dry_run", *argv, text=text)[1]["pack_sha256"] for argv, text in (([], TEXT), ([], "Other.\n"), (["--zero_context"], TEXT))
    )
    assert first == again != zero


# Snapshots


@pytest.mark.parametrize("session", [None, "session-1"])
def test_a_snapshot_records_the_read_and_replaces_the_earlier_one(tool, monkeypatch, session):
    if session:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    tool.snapshots.mkdir()
    changed_paragraphs = {
        "text_at_changed_paragraphs_cold_read": "E.",
        "changed_paragraphs_cold_read_at": "2026-12-01T00:00:00+00:00",
        "changed_paragraphs_cold_read_session_id": "session-0",
        "changed_paragraphs_cold_read_fixes_included": True,
    }
    tool.snapshot.write_text(json.dumps({"text": "Earlier.", "readers": ["defect_hunt"], "context": "minimal", **changed_paragraphs}), encoding="utf-8")
    tool.check["text"] = "As it was.\n"
    # Someone edits the doc while the readers run.
    tool.while_reading = lambda: tool.check.update(text="Edited.\n", revision_id="LATER")
    tool.doc(*BOTH, "--model", "some-model", "--zero_context", records={"defect_hunt": answered(finding("Alpha"))})
    record = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    assert datetime.fromisoformat(record.pop("read_at")).utcoffset() == timedelta(0)
    assert sorted(record.pop("readers")) == ["defect_hunt", "sentence_restater"]
    record.pop("fingerprint", None)  # the contract doesn't promise it
    assert record == {
        "doc_id": "DOC9",
        "title": "a__nonsuch",
        "revision_id": "REV",
        "text": "As it was.\n",
        "session_id": session,
        "models": ["some-model"],
        "context": "zero",
        "findings": [{"anchor": "Alpha", "problem": "p"}],
    }


FULL_READ = {"text": "Earlier.", "readers": FULL, "context": "minimal"}  # a snapshot from before there was full_read_text


LAST_FULL = {
    "full_read_text": "The last full one.",
    "full_read_at": "2026-11-01T00:00:00+00:00",
    "full_read_fingerprint": "v1:last",
    "full_read_session_id": "session-0",
    "full_read_check_version": 7,
}


@pytest.mark.parametrize(
    ("argv", "earlier", "full_read_text", "checked_revision"),
    [
        (["--full"], {**FULL_READ, **LAST_FULL}, TEXT, "REV"),
        (["--full"], None, TEXT, "EDITED SINCE THE READ"),
        ([], {**FULL_READ, **LAST_FULL}, "The last full one.", "REV"),
        ([], FULL_READ, None, "REV"),
        ([], None, None, "REV"),
    ],
    ids=[
        "full",
        "full, and edited between the two calls to nn-gdocs",
        "fast",
        "fast after a full one without the field",
        "fast and the first",
    ],
)
def test_a_snapshot_keeps_the_text_of_the_last_full_read(tool, monkeypatch, argv, earlier, full_read_text, checked_revision):
    """The version of the full read's check is 8 now, and was 7 at the last full read."""
    monkeypatch.setattr(run_cold_read, "FULL_READ_CHECK_VERSION", 8)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-1")
    tool.check["revision_id"] = checked_revision
    tool.snapshots.mkdir()
    if earlier:
        tool.snapshot.write_text(json.dumps({"doc_id": "DOC9", "read_at": "2026-12-01T00:00:00+00:00", "session_id": None, **earlier}), encoding="utf-8")
    assert tool.doc(*argv)[0] == 0
    record = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    assert record["text"] == TEXT and record.get("full_read_text") == full_read_text and ("full_read_text" in record) == (full_read_text is not None)
    fingerprint = "v1:abc" if checked_revision == "REV" else None
    now = {"full_read_text": TEXT, "full_read_at": record["read_at"], "full_read_fingerprint": fingerprint, "full_read_session_id": "session-1"}
    now["full_read_check_version"] = 8
    fields = now if argv else LAST_FULL
    if full_read_text == fields["full_read_text"]:
        assert {field: record[field] for field in fields} == fields


@pytest.mark.parametrize("state", ["never", "changed", "current", "unknown"])
def test_a_snapshot_is_saved_whatever_check_cold_read_says_but_exempt(tool, state):
    tool.snapshots.mkdir()
    tool.check["output_state"] = state
    code, result = tool.doc()
    assert code == 0 and Path(result["cold_read_snapshot_file"]) == tool.snapshot and tool.snapshot.exists()


@pytest.mark.parametrize("earlier", [None, AN_EARLIER_ONE], ids=["the first read", "an earlier one"])
def test_no_snapshot_of_an_exempt_doc(tool, earlier):
    tool.snapshots.mkdir()
    if earlier:
        tool.snapshot.write_text(earlier, encoding="utf-8")
    before = {path.name: path.read_text(encoding="utf-8") for path in tool.snapshots.iterdir()}
    tool.check["output_state"] = "exempt"
    code, result = tool.doc()
    assert code == 0 and result.get("cold_read_snapshot_file") is None
    assert {path.name: path.read_text(encoding="utf-8") for path in tool.snapshots.iterdir()} == before


def test_a_failed_reader_leaves_the_earlier_snapshot(tool):
    tool.snapshots.mkdir()
    tool.snapshot.write_text(AN_EARLIER_ONE, encoding="utf-8")
    assert tool.doc(*BOTH, records={"defect_hunt": FAILED})[0] == 2
    assert tool.snapshot.read_text(encoding="utf-8") == AN_EARLIER_ONE


def test_no_snapshot_of_a_file(tool):
    tool.snapshots.mkdir()
    assert tool.file()[0] == 0 and list(tool.snapshots.iterdir()) == []


@pytest.mark.parametrize(("records", "code"), [({}, 0), ({"sentence_restater": answered(finding("Alpha"))}, 1)])
def test_a_missing_snapshots_directory_is_not_created_and_nothing_is_logged(tool, records, code):
    got, result = tool.doc(records=records)
    assert got == code and result.get("cold_read_snapshot_file") is None
    assert not tool.snapshots.exists() and not tool.logs.exists()


# The changed promises of a contract


ALLOW = "--allow_unchecked_promises"


@pytest.mark.parametrize(
    ("argv", "title", "state", "words_unread", "edited_meanwhile", "outcome"),
    [
        ([], "tusk__contract", "changed", 11, False, "refused"),
        (["--full"], "tusk__contract", "changed", 11, False, "refused"),
        ([], "tusk__contract", "changed_a_little", 11, False, "refused"),
        (["--dry_run"], "tusk__contract", "changed", 11, False, "refused"),
        ([], "tusk__contract", "changed_a_little", 11, True, "refused"),
        ([], "tusk__contract", "changed", 10, False, "saved"),
        ([], "tusk__contract", "never", None, False, "saved"),
        ([ALLOW], "tusk__contract", "changed", 11, False, "saved"),
        ([], "tusk__notes", "changed", 11, False, "saved"),
        (["--reader", GENERAL], "tusk__contract", "changed", 11, False, "not saved"),
    ],
)
def test_a_whole_read_that_would_count_changed_promises_as_read_is_refused(tool, monkeypatch, argv, title, state, words_unread, edited_meanwhile, outcome):
    """contract_promise_checker would never see them. An earlier read has left all the files that a read writes."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-1")
    tool.names_a_reader = False
    tool.snapshots.mkdir()
    tool.read["title"] = title
    assert tool.doc()[0] == 0 and tool.snapshot.exists()
    if state == "never":
        tool.snapshot.unlink()
    now = f"{TEXT}Nobody has read these words.\n"
    tool.check |= {"output_state": state, "words_unread": words_unread, "text": now, "revision_id": "LATER"}
    if not edited_meanwhile:  # between the two calls to nn-gdocs
        tool.read |= {"text": now, "revision_id": "LATER"}

    def files():
        return {path: path.read_bytes() for path in tool.tmp_path.rglob("*") if path.is_file()}

    before = files()
    code, result = tool.doc(*argv)
    if outcome == "refused":
        assert (code, result["output_state"]) == (1, "changed_promises_unchecked") and set(result) == {"output_state", "reasons"}
        assert "changed_paragraphs_cold_read --doc DOC9" in " ".join(result["reasons"])
        assert tool.started == [] and files() == before
    else:
        assert (code, result["output_state"]) == (0, "clean") and tool.started
        assert json.loads(tool.snapshot.read_text(encoding="utf-8"))["text"] == (now if outcome == "saved" else TEXT)


# general_prompt_reader (section 10)


def test_general_prompt_reader_and_those_for_glossary_terms_get_the_text_and_the_glossaries_and_nothing_about_the_header(tool):
    """The meaning of the header's tag stands in the glossary, and in the briefs of the other readers once more, where the header is explained."""
    tool.names_a_reader, tag = False, LIVE_MEANINGS["#not_user_approved"]
    text = f"Owner: someone · Status: #not_user_approved\n\n---\n{TEXT}"
    for argv, readers, in_glossary in ((WITH_TERM_CHECKERS, [GENERAL, MISUSED, PARAPHRASED], 1), (["--zero_context"], [GENERAL], 0)):
        tool.file(*argv, text=text, name="page__HLD.md")
        assert tool.beside("defect_hunt", "brief").read_text(encoding="utf-8").count(tag) == in_glossary + 1
        for reader in readers:
            brief = tool.beside(reader, "brief").read_text(encoding="utf-8")
            assert TEXT.strip() in brief and tool.briefs[reader] in brief and (UNUSED_MEANING in brief) == bool(in_glossary)
            assert brief.count(tag) == in_glossary


@pytest.mark.parametrize("record", [FAILED, answered() | {"answer": {"output_state": "answered", "findings": "none"}}], ids=["error", "unusable findings"])
@pytest.mark.parametrize("hunt", ["finds", "finds nothing", "fails"])
def test_a_read_counts_without_general_prompt_reader(tool, record, hunt):
    """It never stands in for another reader: if defect_hunt fails too, sentence_restater still does."""
    tool.names_a_reader, tool.expects_warnings = False, True
    tool.snapshots.mkdir()
    found = answered(finding("Kappa lambda", "kept"))
    hunts = {"finds": found, "finds nothing": answered(), "fails": FAILED}[hunt]
    code, result = tool.doc(records={GENERAL: record, "defect_hunt": hunts, "sentence_restater": found})
    assert code == int(hunt != "finds nothing") and [change["text"] for change in tool.changes()] == ["Cold read: kept"] * code
    assert tool.snapshot.exists() and tool.started.count("sentence_restater") == int(hunt == "fails")
    assert any(names(GENERAL, warning) for warning in result["warnings"]) and not names(GENERAL, tool.err)


@pytest.mark.parametrize(
    ("record", "expected"), [(answered(), 0), (answered(finding("Kappa lambda")), 1), (FAILED, 2)], ids=["no finding", "a finding", "it fails"]
)
def test_general_prompt_reader_alone_is_no_cold_read_of_the_doc(tool, record, expected):
    """So steps_after_the_read still names the skill that says which reads the doc needs."""
    tool.snapshots.mkdir()
    code, result = tool.doc("--reader", GENERAL, records={GENERAL: record})
    assert code == expected and tool.started == [GENERAL]
    assert not tool.snapshot.exists() and result.get("cold_read_snapshot_file") is None
    assert expected == 2 or "cold-read" in result["steps_after_the_read"]


# One list without repeats (section 10)

UNSURE = " (the reader was unsure)"


@pytest.mark.parametrize(
    ("of_hunt", "of_general", "stays", "ending"),
    [
        pytest.param(("wrong_action", "unsure"), ("stuck", "sure"), "defect_hunt", "", id="the worse harm, and only the other was sure"),
        pytest.param(("stuck", "sure"), ("wrong_action", "unsure"), GENERAL, "", id="the other way round"),
        pytest.param(("wrong_action", "unsure"), ("wrong_action", "unsure"), GENERAL, UNSURE, id="equal harm, and both unsure"),
    ],
)
def test_findings_that_the_judge_groups_become_one_and_found_by_json_names_both_readers(tool, of_hunt, of_general, stays, ending):
    """They quote the two sides of a contradiction. Each reader has another finding too, and defect_hunt one without a place, which the judge doesn't get."""
    tool.names_a_reader = False
    joined = {"defect_hunt": ("[s1] Alpha beta", "the first side"), GENERAL: ("Kappa lambda", "the second side")}
    hunts = [("Eta theta", "the verb is missing", "sure", "stuck"), ("nowhere", "without a place", "sure", "stuck")]
    records = {
        "defect_hunt": answered(finding(*joined["defect_hunt"], of_hunt[1], harm=of_hunt[0]), *(finding(*one[:3], harm=one[3]) for one in hunts)),
        GENERAL: answered(finding(*joined[GENERAL], of_general[1], harm=of_general[0]), finding("Delta", "the unit is missing", harm="lost_time")),
    }
    tool.groups = [["the first side", "the second side"]]
    code, result = tool.file(records=records)
    [brief] = tool.judge_briefs
    assert code == 1 and "without a place" not in brief and all(f": {problem}\n" in f"{brief}\n" for problem in ("the verb is missing", "the unit is missing"))
    quote, problem = joined[stays]
    changes = [(quote.removeprefix("[s1] "), problem + ending), ("Eta theta", "the verb is missing"), ("Delta", "the unit is missing")]
    assert [(change["find"], change["text"]) for change in tool.changes()] == [(find, f"Cold read: {text}") for find, text in changes]
    assert [item["problem"] for item in result["unplaced"]] == ["without a place"]
    assert not [reader for reader in (*FULL, GENERAL) if reader in tool.out.read_text(encoding="utf-8")]

    [other] = {"defect_hunt", GENERAL} - {stays}
    left_out = {"reader": other, "anchor": joined[other][0], "problem": joined[other][1]}
    listed = tool.found_by()
    ids = [one.pop("id") for one in listed]
    both = listed[0].pop("found_by")
    [noted] = listed[0]["joined"]
    assert sorted(both) == ["defect_hunt", GENERAL] and noted.pop("problem").removesuffix(UNSURE) == left_out.pop("problem") and noted == left_out
    assert listed == [
        {"anchor": quote, "problem": problem + ending, "joined": [noted]},
        {"anchor": "Eta theta", "problem": "the verb is missing", "found_by": ["defect_hunt"], "joined": []},
        {"anchor": "Delta", "problem": "the unit is missing", "found_by": [GENERAL], "joined": []},
        {"anchor": "nowhere", "problem": "without a place", "found_by": ["defect_hunt"], "joined": []},
    ]
    logged = {found["id"]: found for found in tool.run_line()["findings"]}
    assert len(set(ids)) == len(logged) == 4 and [logged[one]["quote"] for one in ids] == [find for find, _ in changes] + ["nowhere"]
    assert sorted(logged[ids[0]]["found_by"]) == ["defect_hunt", GENERAL] and logged[ids[0]]["repeats_judged"] is True


def shown_problems(tool):
    return sorted(text.removeprefix("Cold read: ") for change in tool.changes() for text in change["text"].split("\n\n"))


def test_a_group_with_two_findings_of_one_reader_is_ignored(tool):
    tool.names_a_reader, tool.groups = False, [["one", "two", "three"]]
    records = {"defect_hunt": answered(finding("Alpha beta", "one"), finding("Eta theta", "two")), GENERAL: answered(finding("Kappa lambda", "three"))}
    assert tool.file(records=records)[0] == 1 and shown_problems(tool) == ["one", "three", "two"]


SAME = ["Nobody can tell which letters these are.", "Which letters these are, nobody can tell."]  # the same by the rule of section 1
SAME_READER = ["Readers would delete their files here.", "Here readers would delete their files."]
OTHER = "This sentence has no verb."
SHORT_WORDS = "Is it 12 am or 12 pm? It may be 12 h off."  # none of its words counts in the rule of section 1, so it is the same as no other
ON_THE_SAME_QUOTE = "European readers take April for March."


@pytest.mark.parametrize(
    ("fails", "failure"),
    [
        pytest.param("once", lambda ids: FAILED, id="once"),
        pytest.param("twice", lambda ids: FAILED, id="its job ends as error"),
        pytest.param("twice", lambda ids: judged("none"), id="groups is a text"),
        pytest.param("twice", lambda ids: judged([[ids[SAME[0]], "f99"]]), id="an ID that isn't in its brief"),
        pytest.param("twice", lambda ids: judged([[ids[SAME[0]], ids[OTHER]], [ids[OTHER], ids[SAME_READER[0]]]]), id="one ID in two groups"),
    ],
)
def test_a_judge_that_fails_is_started_again_and_then_the_rule_for_repeated_findings_decides(tool, fails, failure):
    """With an answer, the judge joins two findings that aren't the same by that rule, and leaves the two that are."""
    tool.names_a_reader, tool.expects_warnings = False, fails == "twice"
    group = [SAME_READER[0], OTHER]
    tool.judge = lambda ids, start: failure(ids) if start <= {"once": 1, "twice": 2}[fails] else judged([[ids[problem] for problem in group]])
    records = {
        "defect_hunt": answered(
            finding("Alpha beta", SAME[0]), *(finding("Kappa lambda", problem) for problem in SAME_READER), finding("Delta epsilon", ON_THE_SAME_QUOTE)
        ),
        GENERAL: answered(finding("Alpha beta", SAME[1]), finding("Eta theta", OTHER), finding("Delta epsilon", SHORT_WORDS)),
    }
    code, result = tool.file(records=records)
    assert code == 1 and len(tool.judge_briefs) == 2
    kept = [*SAME, SAME_READER[1]] if fails == "once" else [SAME[1], *SAME_READER]
    assert shown_problems(tool) == sorted([*kept, OTHER, SHORT_WORDS, ON_THE_SAME_QUOTE])
    assert ("warnings" in result) == (fails == "twice") and {found["repeats_judged"] for found in tool.run_line()["findings"]} == {fails == "once"}


# The two readers for glossary terms (section 10): with --with_reader, beside those that a read has anyway


def test_the_findings_on_glossary_terms_stand_in_the_one_list(tool):
    """The judge joins one of them with one of defect_hunt, which has equal harm and stays."""
    tool.names_a_reader, tool.groups = False, [["the wrong word", "not what the term means"]]
    records = {
        "defect_hunt": answered(finding("Alpha beta", "the wrong word", harm="stuck")),
        MISUSED: answered(finding("Eta theta", "not what the term means", harm="stuck")),
        PARAPHRASED: answered(finding("Kappa lambda", "a term says this", harm="lost_time")),
    }
    code, _ = tool.file(*WITH_TERM_CHECKERS, records=records)
    assert code == 1 and shown_problems(tool) == ["a term says this", "the wrong word"]
    readers = {"Alpha beta": sorted(["defect_hunt", MISUSED]), "Kappa lambda": [PARAPHRASED]}
    assert {one["anchor"]: sorted(one["found_by"]) for one in tool.found_by()} == readers
    logged = tool.run_line()["findings"]
    assert {one["quote"]: sorted(one["found_by"]) for one in logged} == readers and all(one["repeats_judged"] is True for one in logged)


@pytest.mark.parametrize("finds", [True, False], ids=["defect_hunt finds something", "nobody finds anything"])
@pytest.mark.parametrize(
    ("reader", "record"),
    [(MISUSED, FAILED), (PARAPHRASED, answered() | {"answer": {"output_state": "answered", "findings": "none"}})],
    ids=["error", "unusable findings"],
)
def test_a_read_counts_without_a_reader_for_glossary_terms(tool, reader, record, finds):
    tool.names_a_reader, tool.expects_warnings = False, True
    tool.snapshots.mkdir()
    hunts = answered(*[finding("Kappa lambda", "kept")] * finds)
    code, result = tool.doc(*WITH_TERM_CHECKERS, records={reader: record, "defect_hunt": hunts})
    assert code == int(finds) and shown_problems(tool) == ["kept"] * finds and tool.snapshot.exists()
    assert any(names(reader, warning) for warning in result["warnings"]) and not names(reader, tool.err)
    assert [one["repeats_judged"] for one in tool.run_line()["findings"]] == [False] * finds  # that reader could have named it too


# Files of messages

ABOVE = "Walrus notes are for whoever edits this."
HEADER_ABOVE = "Parent: sea__AA · Status: #live"
ASK = "## Ask the heron\n\nThe heron has long legs.\nIt answers at noon."
WAIT = "## Wait for the otter\n\nThe otter is asleep.\nIt wakes at dusk."
STOP = "## Stop the crab\n\nThe crab walks sideways.\nIt stops at a wall."
SECTIONS = {"ask": ASK, "wait": WAIT, "stop": STOP}
FENCED = "```\n## No message\n```\n"
CODE = "crab --on\n## No message\ncrab --off\n"  # one of Google's own code blocks: it has no fence


def message_file(*sections):
    return "\n\n".join([ABOVE, *sections]) + "\n"


def without_marks(text):
    """A text as check_cold_read gives it: headings without their marks, suggestions accepted. A line of a code block stays as it is."""
    return re.sub(r"^## (?!No message)", "", MARKER.sub(lambda marker: marker[3] if marker[1] == "INS" else "", text), flags=re.MULTILINE)


def sections_in(brief):
    """The sections of which a brief holds a line, and whether it holds each of them whole."""
    shown = {name: [line in brief for line in without_marks(text).split("\n") if line] for name, text in SECTIONS.items()}
    assert ABOVE not in brief and HEADER_ABOVE not in brief and all(any(found) == all(found) for found in shown.values())
    return [name for name, found in shown.items() if any(found)]


def test_each_message_of_a_file_goes_to_a_reader_of_its_own(tool):
    """The quote of the last finding stands in another section too, so it can't be placed."""
    wait = WAIT.replace("The otter", f"{FENCED}The otter") + "\nIt sleeps by the sea."
    stop = STOP + "\nIt sleeps by the sea."
    found = {"ask": [finding("The heron has long legs", "Whose?")], "wait": [finding("It wakes at dusk", "When?")]}
    found["stop"] = [finding("It stops at a wall", "Which?"), finding("It sleeps by the sea", "Who?")]
    tool.answer_to = lambda reader, brief, start: answered(*found[sections_in(brief)[0]])
    code, result = tool.file("--reader", "defect_hunt", text=f"{HEADER_ABOVE}\n\n---\n\n{message_file(ASK, wait, stop)}", name="sea__messages.md")
    assert code == 1 and result["sections_read"] == 3 and HEADER_ABOVE in result["header"]
    assert sorted(sections_in(brief) for _, brief in tool.given) == [["ask"], ["stop"], ["wait"]]
    assert [FENCED in brief for _, brief in tool.given if sections_in(brief) == ["wait"]] == [True]
    assert {change["text"]: change["find"] for change in tool.changes()} == {
        "Cold read: Whose?": "The heron has long legs",
        "Cold read: When?": "It wakes at dusk",
        "Cold read: Which?": "It stops at a wall",
    }
    assert [(one["anchor"], one["problem"]) for one in result["unplaced"]] == [("It sleeps by the sea", "Who?")]
    reports = {name: [row for row in result["readers"] if text.split("\n")[0].removeprefix("## ") in json.dumps(row)] for name, text in SECTIONS.items()}
    assert [len(rows) for rows in reports.values()] == [1, 1, 1] and len({row["report_file"] for row in result["readers"]}) == 3
    assert all(sections_in(Path(rows[0]["report_file"]).read_text(encoding="utf-8")) == [name] for name, rows in reports.items())


def test_repeats_are_joined_within_each_message_and_never_across_two(tool):
    """An agent gets only one of the messages, so each needs its own fix. The judge calls all findings that it gets the same."""
    found = {
        "ask": {"defect_hunt": finding("The heron has long legs", "Whose?"), GENERAL: finding("It answers at noon", "Whose noon?")},
        "stop": {"defect_hunt": finding("The crab walks sideways", "Which?"), GENERAL: finding("It stops at a wall", "Which wall?")},
    }
    tool.answer_to = lambda reader, brief, start: answered(found[sections_in(brief)[0]][reader])
    tool.judge = lambda ids, start: judged([[*ids.values()]])
    code, result = tool.file("--reader", "defect_hunt", "--reader", GENERAL, text=message_file(ASK, STOP), name="sea__messages.md")
    assert code == 1 and result["sections_read"] == 2
    assert sorted(sorted(find_ids(brief)) for brief in tool.judge_briefs) == [["Which wall?", "Which?"], ["Whose noon?", "Whose?"]]
    assert {change["text"]: change["find"] for change in tool.changes()} == {
        "Cold read: Whose noon?": "It answers at noon",
        "Cold read: Which wall?": "It stops at a wall",
    }
    assert [sorted(one["found_by"]) for one in tool.found_by()] == [["defect_hunt", GENERAL]] * 2


GONE = "## Feed the seal\n\nThe seal eats fish."
STOP_NOW = STOP.replace("walks sideways.", f"walks sideways.\nIt is [+SUGGESTED_INS:often ]angry.\n{CODE}Then it turns.")
OLD = without_marks(message_file(GONE, ASK, WAIT, STOP))
NOW = message_file(WAIT, ASK, STOP_NOW)
MOVED = message_file(WAIT, ASK, STOP)
ASK_SWAPPED = "## Ask the heron\n\nIt answers at noon.\nThe heron has long legs."
ALL = ["ask", "stop", "wait"]


@pytest.mark.parametrize(
    ("argv", "earlier", "text", "read"),
    [
        pytest.param([], {"text": OLD}, NOW, ["stop"], id="one changed, one moved and the first one deleted"),
        pytest.param(
            [], {"text": without_marks(message_file(ASK + "\nBe brief.", WAIT, STOP))}, message_file(ASK, WAIT, STOP), ["ask"], id="a last line deleted"
        ),
        pytest.param([], {"text": OLD.replace("long legs.", "long legs.\nIt is grey.")}, MOVED, ["ask"], id="a line in the middle deleted"),
        pytest.param([], {"text": without_marks(message_file(WAIT, ASK_SWAPPED, STOP))}, MOVED, ["ask"], id="a line moved within its section"),
        pytest.param([], {"text": without_marks(NOW), "full_read_text": OLD}, NOW, [], id="fast, and only a full read hasn't seen the change"),
        pytest.param(["--full"], {"text": without_marks(NOW), "full_read_text": OLD}, NOW, ["stop"], id="full, and only a fast read has seen the change"),
        pytest.param(["--full"], {"text": without_marks(MOVED)}, MOVED, ALL, id="full, and there was no full read"),
        pytest.param([], None, MOVED, ALL, id="the first read"),
        pytest.param([*WITH_TERM_CHECKERS], None, MOVED, ALL, id="with the readers for glossary terms"),
        pytest.param(["--reader", "defect_hunt"], {"text": without_marks(MOVED)}, MOVED, ALL, id="a reader is named"),
        pytest.param([], {"text": without_marks(message_file(ASK, WAIT, STOP))}, MOVED, [], id="only moved"),
        pytest.param([], {"text": OLD}, message_file(ASK, WAIT, STOP), [], id="only the first one deleted"),
    ],
)
def test_only_the_messages_that_the_last_read_did_not_see_are_read(tool, monkeypatch, argv, earlier, text, read):
    """If there is none, the read is saved all the same, but it is no round."""
    monkeypatch.setenv("NN_AGENT_NAME", "some_agent")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-1")
    tool.names_a_reader = False
    tool.snapshots.mkdir()
    if earlier:
        tool.snapshot.write_text(json.dumps(snapshot_of() | earlier), encoding="utf-8")
    start = text.find(CODE)
    tool.read |= {"title": "sea__messages", "text": text, "suggestions": pending(text)} | ({"code_blocks": [[start, start + len(CODE)]]} if start > 0 else {})
    tool.check |= {"output_state": "changed", "text": without_marks(text)}
    code, result = tool.doc(*argv)
    assert code == 0 and result["sections_read"] == len(read) and tool.rounds.exists() == bool(read)
    readers = FULL_AND_GENERAL if "--full" in argv else ["defect_hunt"] if "--reader" in argv else ["defect_hunt", GENERAL]
    readers = [*readers, *(name for name in (MISUSED, PARAPHRASED) if name in argv)]
    given = [(reader, re.sub(r"^\[s\d+\] ", "", brief, flags=re.MULTILINE)) for reader, brief in tool.given]
    assert sorted((sections_in(brief), reader) for reader, brief in given) == sorted(([name], reader.removesuffix("_2")) for name in read for reader in readers)
    assert all("No message\ncrab --off\nThen it turns.\nIt stops at a wall." in brief for _, brief in given if "crab --on" in brief)
    record = json.loads(tool.snapshot.read_text(encoding="utf-8"))
    assert record["text"] == without_marks(text) and record["read_at"] != snapshot_of()["read_at"]
    assert record.get("full_read_text") == (record["text"] if "--full" in argv else (earlier or {}).get("full_read_text"))


@pytest.mark.parametrize("fails", ["once", "twice"])
def test_a_failed_reader_of_one_message_is_started_once_more(tool, fails):
    """Four messages in a full read have sixteen readers. The findings of the others are kept."""
    tool.snapshots.mkdir()
    texts = [f"## Message {number}\n\nWord{number} stands here.\nLast{number} does too." for number in range(4)]
    tool.read |= {"title": "sea__messages", "text": message_file(*texts)}
    tool.check["text"] = without_marks(tool.read["text"])
    tool.wait_s = 0.05

    def answer(reader, brief, start):
        [number] = [number for number in range(4) if f"Word{number}" in brief]
        if (reader, number) == ("sentence_restater", 2) and start <= {"once": 1, "twice": 2}[fails]:
            return FAILED
        if reader == GENERAL:
            return answered()
        quote = f"Word{number}" if reader == "defect_hunt" else f"Last{number}"
        return answered(finding(quote, f"{reader} on {number}"))

    tool.answer_to = answer
    code, result = tool.doc("--full")
    assert code == (1 if fails == "once" else 2) and tool.snapshot.exists() == (fails == "once")
    assert len(tool.given) == 17 and 1 < tool.most_running <= 10
    said = "\n".join(change["text"] for change in tool.changes())
    expected = {f"{reader} on {number}" for reader in ("defect_hunt", "sentence_restater") for number in range(4)}
    assert {one for one in expected if one not in said} == (set() if fails == "once" else {"sentence_restater on 2"})
    assert fails == "once" or "sentence_restater" in " ".join(result["reasons"])


@pytest.mark.parametrize("source", ["file", "doc"])
def test_a_file_of_messages_without_a_message_reaches_no_reader(tool, source):
    """The only "## " line stands in a code block: a fenced one in a file, and one of Google's own in a doc."""
    tool.snapshots.mkdir()
    if source == "file":
        code, result = tool.file(text=f"{ABOVE}\n\n{FENCED}", name="sea__messages.md")
    else:
        text = f"{ABOVE}\n\n{CODE}"
        tool.read |= {"title": "sea__messages", "text": text, "code_blocks": [[text.index(CODE), len(text)]]}
        tool.check["text"] = text
        code, result = tool.doc()
    tool.assert_stopped_before_the_readers(code, result)
    assert not tool.snapshot.exists()


# Repeated findings

ALPHA = {"anchor": "Alpha beta", "problem": "Nobody can tell which letters these are."}
OVERLAPS_ALPHA = {"anchor": "beta gamma", "problem": "Gamma rays aren't explained anywhere."}
KAPPA = {"anchor": "Kappa lambda", "problem": "Readers would delete their files here."}
ETA = {"anchor": "Eta theta iota", "problem": "This sentence has no verb."}
LOST = {"anchor": "not in the doc", "problem": "The example contradicts the rule."}


WITHOUT_FINDINGS = {field: value for field, value in snapshot_of().items() if field != "findings"}


@pytest.mark.parametrize(
    ("earlier", "meanwhile", "given", "comments", "unplaced", "marked", "kept"),
    [
        (
            snapshot_of(ALPHA, LOST, ETA),
            None,
            [{**ALPHA, "anchor": "[s1] Alpha beta", "confidence": "unsure"}, {**KAPPA, "harm": "wrong_action"}, LOST],
            [f"Cold read: {KAPPA['problem']}", f"Cold read: {ALPHA['problem']} (the reader was unsure){REPEATED}"],
            [LOST["problem"] + REPEATED],
            2,
            [],
        ),
        (
            snapshot_of(ALPHA),
            None,
            [ALPHA, OVERLAPS_ALPHA],
            [f"Cold read: {ALPHA['problem']}{REPEATED}\n\nCold read: {OVERLAPS_ALPHA['problem']}"],
            [],
            1,
            [],
        ),
        (snapshot_of(ALPHA, ETA, revision="REV"), None, [ALPHA, KAPPA], None, [], 0, [ALPHA, ETA]),
        (snapshot_of(ALPHA, ETA, revision="REV"), None, [], None, [], 0, [ALPHA, ETA]),
        (snapshot_of(ALPHA), snapshot_of(ETA, KAPPA, revision="REV"), [ALPHA, KAPPA], None, [], 0, [ETA, KAPPA]),
        (None, None, [ALPHA], None, [], 0, []),
        (WITHOUT_FINDINGS, None, [ALPHA], None, [], 0, []),
        (snapshot_of(ALPHA), None, [], None, [], 0, []),
    ],
    ids=[
        "some repeated",
        "one of two with overlapping quotes",
        "same revision",
        "same revision and no finding",
        "another read of the same revision ends first",
        "no snapshot",
        "a snapshot without the field",
        "no finding",
    ],
)
def test_a_finding_that_the_last_read_gave_too_is_marked(tool, earlier, meanwhile, given, comments, unplaced, marked, kept):
    """comments is None where each finding is a change without a mark. kept are the earlier findings that stay in the snapshot."""
    tool.snapshots.mkdir()
    if earlier:
        tool.snapshot.write_text(json.dumps(earlier), encoding="utf-8")
    if meanwhile:
        tool.while_reading = lambda: tool.snapshot.write_text(json.dumps(meanwhile), encoding="utf-8")
    code, result = tool.doc(records={"sentence_restater": answered(*given)})
    assert code == bool(given)
    assert [change["text"] for change in tool.changes()] == (comments or [f"Cold read: {item['problem']}" for item in given])
    assert [item["problem"] for item in result["unplaced"]] == unplaced
    assert ("on purpose" in result["steps_after_the_read"]) == bool(marked)
    findings = json.loads(tool.snapshot.read_text(encoding="utf-8"))["findings"]
    in_any_order = [sorted(items, key=str) for items in (findings[len(kept) :], [{"anchor": item["anchor"], "problem": item["problem"]} for item in given])]
    assert findings[: len(kept)] == kept and in_any_order[0] == in_any_order[1]
    if marked:  # the same read again marks nothing, so only the first steps_after_the_read has the number
        again = tool.doc(records={"sentence_restater": answered(*given)})[1]["steps_after_the_read"]
        numbers, numbers_again = (Counter(re.findall(r"\d+", text)) for text in (result["steps_after_the_read"], again))
        assert "on purpose" not in again and str(marked) in numbers - numbers_again


SENTENCE = "Alpha beta gamma"
FIVE_WORDS = "which owner keeps this page"
TEN_WORDS = "nobody says where every owner must look when that page"  # owner and page are in both
ONE_SHARED = "nobody says where every owner must look when that file"


@pytest.mark.parametrize(
    ("earlier", "new", "is_repeated"),
    [
        (("Alpha beta", FIVE_WORDS), ('[s1] "Alpha\nbeta".', FIVE_WORDS), True),
        (("Delta ep", FIVE_WORDS), ("Delta ep", FIVE_WORDS), True),
        ((SENTENCE[:15], FIVE_WORDS), (SENTENCE, FIVE_WORDS), True),
        ((SENTENCE, FIVE_WORDS), (SENTENCE[:15], FIVE_WORDS), True),
        ((SENTENCE, FIVE_WORDS), (SENTENCE, TEN_WORDS), True),
        ((SENTENCE, TEN_WORDS.upper()), (SENTENCE, FIVE_WORDS), True),
        ((SENTENCE[:14], FIVE_WORDS), (SENTENCE, FIVE_WORDS), False),
        (("Delta epsilon", FIVE_WORDS), ("epsilon zeta", FIVE_WORDS), False),
        ((SENTENCE, FIVE_WORDS), (SENTENCE, ONE_SHARED), False),
        ((SENTENCE, f"{FIVE_WORDS} owner owner"), (SENTENCE, f"{ONE_SHARED} owner owner"), False),
        ((SENTENCE, f"{FIVE_WORDS} for the new"), (SENTENCE, f"{ONE_SHARED} for the new"), False),
    ],
    ids=[
        "quotes that differ only at the ends and in a line break",
        "equal quotes of 8 characters",
        "a quote that contains one of 15 characters",
        "a quote of 15 characters inside the earlier one",
        "2 of 5 words shared",
        "2 of 5 words shared, in capitals",
        "a quote that contains one of 14 characters",
        "two quotes from one sentence",
        "1 of 5 words shared",
        "1 of 5 words shared, three times in both",
        "1 of 5 words shared, and three short words",
    ],
)
def test_two_findings_are_the_same_if_their_quotes_and_problems_agree(tool, earlier, new, is_repeated):
    (earlier_anchor, earlier_problem), (anchor, problem) = earlier, new
    tool.snapshots.mkdir()
    tool.snapshot.write_text(json.dumps(snapshot_of({"anchor": earlier_anchor, "problem": earlier_problem})), encoding="utf-8")
    _, result = tool.doc(records={"sentence_restater": answered(finding(anchor, problem))})
    (shown,) = [change["text"].removeprefix("Cold read: ") for change in tool.changes()] + [item["problem"] for item in result["unplaced"]]
    assert shown == problem + (REPEATED if is_repeated else "")


# Rounds

ROOT_CAUSE = (
    "This is at least your third read in a row of this doc that found problems. Before you change it or suggest changes, "
    "load the root-cause skill and ask whether one cause lies behind the findings of these reads."
)


def round_line(round, *, hours=23, **fields):
    """A line of the log of rounds, for a read of another text that many hours ago."""
    line = {
        "at": (datetime.now(UTC) - timedelta(hours=hours)).isoformat(),
        "agent": "some_agent",
        "session_id": "session-0",
        "doc_id": "DOC9",
        "tab_id": "t.0",
        "title": "a__nonsuch",
        "revision_id": "REV",
        "text_sha256": "0" * 64,
        "round": round,
        "root_cause_named": round == 3,
    }
    return json.dumps(line | fields)


@pytest.fixture
def agent(tool, monkeypatch):
    """The tool in the session of an agent, whose fast reads of the text Now. find a problem."""
    monkeypatch.setenv("NN_AGENT_NAME", "some_agent")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-1")
    tool.names_a_reader = False
    tool.snapshots.mkdir()
    tool.read["text"] = tool.check["text"] = "Now."
    return tool


FOUND = {"defect_hunt": answered(finding("Now"))}


def names_root_cause(result):
    """Whether steps_after_the_read begins with the text about the root-cause skill. It must be nowhere else, and the rest of it must follow it."""
    said = result.get("steps_after_the_read", "")
    assert said.count("root-cause") == said.startswith(ROOT_CAUSE) and (not said or "undefined_header_terms" in said.removeprefix(ROOT_CAUSE))
    return said.startswith(ROOT_CAUSE)


def test_the_round_of_each_read_in_a_row(agent):
    lines, hashes = [], {}
    for text, argv, records, round in (
        ("A.", [], FOUND, 1),
        ("A.", ["--full"], FOUND, 1),  # after a change in another tab
        ("B.", [], FOUND, 2),
        ("B.", ["--zero_context"], FOUND, None),
        ("B.", ["--zero_context"], {}, None),
        ("C.", [], FOUND, 3),
        ("C.", [], FOUND, 3),
        ("D.", [], FOUND, 1),
        ("E.", [], FOUND, 2),
        ("F.", [], {}, 0),
        ("F.", [], FOUND, 1),
    ):
        agent.read["text"] = text
        agent.check["text"] = f"{text}\nAnother tab.\n" if argv == ["--full"] else text
        code, result = agent.doc(*argv, records=records)
        assert code == bool(records) and names_root_cause(result) == (round == 3), text
        earlier, lines = lines, agent.rounds.read_text(encoding="utf-8").splitlines()
        if round is None:
            assert lines == earlier
            continue
        assert lines[:-1] == earlier
        line, expected = json.loads(lines[-1]), json.loads(round_line(round, session_id="session-1"))
        at = datetime.fromisoformat(line["at"])
        assert at.utcoffset() == timedelta(0) and abs(datetime.now(UTC) - at) < timedelta(minutes=1)
        assert hashes.setdefault(text, line["text_sha256"]) == line["text_sha256"]
        assert line == expected | {"at": line["at"], "text_sha256": line["text_sha256"]}
    assert len(set(hashes.values())) == len(hashes)


# expected is the round of the read, or "none" if it adds no line, or "failed" if the log can't be used
@pytest.mark.parametrize(
    ("log", "argv", "change", "expected"),
    [
        pytest.param([round_line(2)], [], None, 3, id="23 hours old"),
        pytest.param([round_line(2, hours=25)], [], None, 1, id="25 hours old"),
        pytest.param(
            [
                round_line(2),
                *(round_line(1, hours=1, **other) for other in ({"agent": "another_agent"}, {"doc_id": "DOC8"}, {"tab_id": "t.1"})),
                "not JSON",
                json.dumps({"agent": "some_agent", "doc_id": "DOC9", "tab_id": "t.0", "round": 1}),
            ],
            [],
            None,
            3,
            id="below it, others' lines and broken ones",
        ),
        pytest.param([round_line(3, text_sha256="THE SAME", hours=25)], [], None, 1, id="round 3 of the same text, 25 hours old"),
        pytest.param([round_line(2)], [], lambda agent, env: env.delenv("NN_AGENT_NAME"), "none", id="no agent's name"),
        pytest.param([round_line(2)], [], lambda agent, env: env.setenv("NN_AGENT_NAME", ""), "none", id="an empty agent's name"),
        pytest.param([round_line(2)], [], lambda agent, env: env.delenv("CLAUDE_CODE_SESSION_ID"), "none", id="no session"),
        pytest.param([round_line(2)], [], lambda agent, env: env.setenv("CLAUDE_CODE_SESSION_ID", ""), "none", id="an empty session"),
        pytest.param([round_line(2)], ["--file"], None, "none", id="a file"),
        pytest.param(
            [round_line(2)],
            ["--reader", "writing_guide_checker"],
            lambda agent, env: agent.read.update(title="a__HLD"),
            "none",
            id="writing_guide_checker alone",
        ),
        pytest.param([round_line(2)], ["--reader", "defect_hunt", "--reader", "sentence_restater"], None, "none", id="a failed reader"),
        pytest.param([round_line(2)], [], lambda agent, env: agent.check.update(output_state="exempt"), "none", id="an exempt doc"),
        pytest.param([round_line(2)], [], lambda agent, env: agent.snapshots.rmdir(), "none", id="no snapshots directory"),
        pytest.param([round_line(2)], ["--zero_context"], None, "none", id="zero context"),
        pytest.param([round_line(2)], ["--dry_run"], None, "none", id="a dry run"),
        pytest.param([round_line(2)], [], lambda agent, env: agent.rounds.chmod(0o444), "failed", id="the log is read-only"),
        pytest.param(None, [], lambda agent, env: agent.rounds.mkdir(parents=True), "failed", id="a directory has the log's name"),
    ],
)
def test_which_reads_have_a_round_and_what_it_depends_on(agent, monkeypatch, log, argv, change, expected):
    if log and "THE SAME" in log[0]:  # a first read shows the hash of the text
        agent.doc(records=FOUND)
        log = [log[0].replace("THE SAME", json.loads(agent.rounds.read_text(encoding="utf-8"))["text_sha256"])]
    if log:
        agent.rounds.parent.mkdir(parents=True, exist_ok=True)
        agent.rounds.write_text("".join(f"{line}\n" for line in log), encoding="utf-8")
    if change:
        change(agent, monkeypatch)
    agent.expects_warnings = expected == "failed"
    records = FOUND | {"sentence_restater": FAILED}
    code, result = agent.file(records=records) if argv == ["--file"] else agent.doc(*argv, records=records)
    assert code == (0 if "--dry_run" in argv else 2 if "sentence_restater" in argv else 1) and names_root_cause(result) == (expected == 3)
    if expected == "failed":
        (warning,) = result["warnings"]
        assert agent.rounds.name in warning and json.loads(agent.snapshot.read_text(encoding="utf-8"))["text"] == "Now."
    if log:
        lines = agent.rounds.read_text(encoding="utf-8").splitlines()
        assert lines[: len(log)] == log
        added = [(line["round"], line["root_cause_named"]) for line in map(json.loads, lines[len(log) :])]
        assert added == ([] if expected in ("none", "failed") else [(expected, expected == 3)])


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


@pytest.mark.parametrize(("source", "title"), [("doc", "a__nonsuch"), ("file", "doc")])
def test_each_report_is_logged_under_its_utc_time_title_and_reader(tool, far_from_utc, source, title):
    tool.snapshots.mkdir()
    start = datetime.now(UTC)
    code, _ = getattr(tool, source)(*BOTH, records={"sentence_restater": answered(finding("Alpha")), "defect_hunt": answered(result="another reply")})
    end = datetime.now(UTC)
    assert code == 1
    logs = {path.name: path.read_text(encoding="utf-8") for path in tool.log_files()}
    assert len(logs) == 2
    stamps = set()
    for reader in ("sentence_restater", "defect_hunt"):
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
        tool.doc(records={"sentence_restater": answered(result=reply)})
        reports.append(tool.beside("sentence_restater", "report").read_text(encoding="utf-8"))
    assert tool.logged() == sorted(reports) and len(set(reports)) == len(replies)


@pytest.mark.parametrize(
    ("title", "in_name"),
    [
        ("a: /b", "a_b"),
        ("A-1.b__c", "A-1.b__c"),
        ("x" * 45, "x" * 45),
        ("y" * 44 + "zz", "y" * 44 + "z"),
    ],
)
@pytest.mark.parametrize("source", ["doc", "file"])
def test_the_title_in_a_logs_name_is_cleaned_and_cut(tool, source, title, in_name):
    tool.snapshots.mkdir()
    if source == "doc":
        tool.read["title"] = title
        code, _ = tool.doc()
    else:
        code, _ = tool.file("--title", title)
    assert code == 0
    (log,) = tool.log_files()
    assert re.fullmatch(rf"[^_]+__{re.escape(in_name)}__sentence_restater\.md", log.name)
    assert tool.logged() == [tool.beside("sentence_restater", "report").read_text(encoding="utf-8")]


def test_an_unusable_reply_is_logged_and_a_reader_with_no_reply_is_not(tool):
    tool.snapshots.mkdir()
    unusable = {"output_state": "unparsed_answer", "result": "not JSON", "reasons": ["no JSON"]}
    assert tool.doc(*BOTH, records={"sentence_restater": unusable, "defect_hunt": FAILED})[0] == 2
    assert tool.logged() == [tool.beside("sentence_restater", "report").read_text(encoding="utf-8")]


def test_a_read_of_an_exempt_doc_is_logged(tool):
    tool.snapshots.mkdir()
    tool.check["output_state"] = "exempt"
    assert tool.doc()[0] == 0 and len(tool.logged()) == 1


# What must already be true


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("call", "answer"),
    [
        pytest.param("read", subprocess.CompletedProcess([], 2, "", "not found"), id="read: fails"),
        pytest.param("read", subprocess.TimeoutExpired("nn-gdocs", 120), id="read: slow"),
        pytest.param("check_cold_read", {"output_state": "error", "reasons": ["Drive is down"]}, id="check: error"),
        pytest.param("check_cold_read", subprocess.TimeoutExpired("nn-gdocs", 120), id="check: slow"),
    ],
)
def test_a_failed_nn_gdocs_call_stops_the_tool_before_any_reader_runs(tool, call, answer, dry_run):
    tool.snapshots.mkdir()
    tool.out.parent.mkdir()
    tool.out.write_text("an earlier list", encoding="utf-8")
    setattr(tool, "read" if call == "read" else "check", answer)
    before = tool.tree()
    code, result = tool.doc(*(["--dry_run"] if dry_run else []))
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


@pytest.mark.parametrize("content", [None, b"\xff\xfe\x00"], ids=["missing", "not UTF-8"])
def test_a_file_that_cannot_be_read_stops_the_tool_before_any_reader_runs(tool, content):
    path = tool.tmp_path / "doc.md"
    if content is not None:
        path.write_bytes(content)
    tool.out.parent.mkdir()
    tool.out.write_text("an earlier list", encoding="utf-8")
    code, result = tool.run("--file", str(path))
    tool.assert_stopped_before_the_readers(code, result)
    assert tool.out.read_text(encoding="utf-8") == "an earlier list"


def run_copy(root, home, *argv):
    """A dry run by a real process on the copy. It starts no reader, and its empty home has no nn-gdocs, so it falls back on the glossary's file."""
    doc = home / "doc.md"
    doc.write_text(TEXT, encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", MODULE, "--file", str(doc), "--doc_change_list_file", str(home / "cl.json"), "--dry_run", *argv]
    done = subprocess.run(cmd, check=False, cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert "Traceback" not in done.stderr
    return done.returncode, json.loads(done.stdout), done.stderr


@pytest.mark.parametrize("argv", [[], ["--zero_context"]])
def test_a_dry_run_as_a_real_process(repo_copy, tmp_path, argv):
    code, result, err = run_copy(repo_copy, tmp_path, *BOTH, *argv)
    assert code == 0 and "glossary" in err.lower() and "glossary" in " ".join(result["warnings"]).lower()


@pytest.mark.parametrize("name", ["NN_glossary.md", "cold_read__mini_agent_setup.json", "cold_read_sentence_restater__prompt.md", "finding_repeats__prompt.md"])
def test_a_missing_setup_glossary_or_prompt_file_is_an_error_that_names_it(repo_copy, tmp_path, name):
    (target,) = (repo_copy / "src/nn/pinfo").rglob(name)
    content = target.read_bytes()
    try:
        target.unlink()
        code, result, _ = run_copy(repo_copy, tmp_path)
    finally:
        target.write_bytes(content)
    assert code == 2 and set(result) - {"warnings"} == {"output_state", "reasons"} and name in " ".join(result["reasons"])
    if name == "NN_glossary.md":
        assert "glossary" in " ".join(result["warnings"]).lower()
