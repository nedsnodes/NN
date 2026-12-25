"""A lost answer or an empty Google Doc never comes out as a clean read (prose_review__contract, section 1)."""

import json
import subprocess
from pathlib import Path

import pytest

from nn.PIA.prose_review.cold_read.cold_read_change_list_write.cold_read_change_list_write import run_cold_read_change_list_write_cli

TEXT = "Alpha beta gamma.\nDelta epsilon zeta. Eta theta iota.\nKappa lambda.\n"
GOOD = {"anchor": "Kappa lambda", "problem": "a good finding", "confidence": "sure"}
NO_LIST = object()


class Tool:
    """Runs the command with fakes. answers holds each reader's findings; the fake tells the readers apart by the sentence ids."""

    def __init__(self, tmp_path, capsys):
        self.tmp_path, self.capsys = tmp_path, capsys
        self.out = tmp_path / "out" / "cl.json"
        self.snapshots = tmp_path / "snapshots"
        self.briefs = []

    def run(self, *argv, answers=None, doc_text=TEXT, all_tabs_text=None, own_state=None):
        answers = {"fast-clarify": [], "defect-hunt": []} | (answers or {})

        def job_runner(setup, pack, brief, *, cwd, pack_dir):
            self.briefs.append(brief)
            findings = answers["fast-clarify" if "[s1]" in brief else "defect-hunt"]
            answer = {} if findings is NO_LIST else {"findings": findings}
            if own_state:
                answer["output_state"] = own_state
            return {"output_state": "answered", "answer": answer, "result": "the whole reply", "cost_usd": 0.1, "wall_s": 60}

        def runner(cmd, **kwargs):
            if "check_cold_read" in cmd:
                shown = {"output_state": "never", "doc_id": "DOC9", "revision_id": "REV", "text": doc_text if all_tabs_text is None else all_tabs_text}
            else:
                shown = {"text": doc_text, "title": "a__HLD", "document_id": "DOC9", "revision_id": "REV", "header_before_first_hr": None}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(shown), "")

        code = run_cold_read_change_list_write_cli(
            [*argv, "--change-list-file", str(self.out)],
            runner=runner,
            job_runner=job_runner,
            nn_gdocs_bin=Path("/fake/nn-gdocs"),
            pack_dir=self.tmp_path / "packs",
            snapshots_dir=self.snapshots,
        )
        shown = self.capsys.readouterr()
        return code, json.loads(shown.out), shown.err

    def run_file(self, *argv, answers, own_state=None):
        path = self.tmp_path / "doc.md"
        path.write_text(TEXT, encoding="utf-8")
        return self.run("--file", str(path), *argv, answers=answers, own_state=own_state)

    def changes(self):
        return json.loads(self.out.read_text(encoding="utf-8"))


@pytest.fixture
def tool(tmp_path, capsys):
    return Tool(tmp_path, capsys)


def assert_error(code, result, err):
    assert (code, result["output_state"]) == (2, "error")
    assert result["reasons"] and all(isinstance(reason, str) and reason for reason in result["reasons"])
    assert len(err.splitlines()) == 1 and "Traceback" not in err


BAD_ENTRIES = {
    "a string": "Kappa lambda is unclear",
    "a number": 7,
    "null": None,
    "a list": ["Kappa lambda", "unclear"],
    "an empty problem": {"anchor": "Alpha beta", "problem": ""},
    "a blank problem": {"anchor": "Alpha beta", "problem": " \n\t"},
    "a blank problem on an anchor that isn't in the document": {"anchor": "nowhere", "problem": " "},
    "no problem": {"anchor": "Alpha beta"},
    "a null problem": {"anchor": "Alpha beta", "problem": None},
    "a problem that is a number": {"anchor": "Alpha beta", "problem": 7},
    "a problem that is a list": {"anchor": "Alpha beta", "problem": ["unclear"]},
}
bad_entry = pytest.mark.parametrize("entry", BAD_ENTRIES.values(), ids=BAD_ENTRIES.keys())


@bad_entry
def test_a_reader_whose_only_entry_is_malformed_failed(tool, entry):
    code, result, err = tool.run_file(answers={"fast-clarify": [entry]})
    assert_error(code, result, err)
    (row,) = result["readers"]
    assert row["output_state"] == "invalid_findings" and row["findings"] is None
    assert tool.changes() == [] and result["changes"] == 0 and result["unplaced"] == []


@bad_entry
def test_one_malformed_entry_fails_the_reader_and_none_of_its_findings_are_used(tool, entry):
    code, result, err = tool.run_file(answers={"fast-clarify": [GOOD, entry, {**GOOD, "anchor": "nowhere"}]})
    assert_error(code, result, err)
    assert tool.changes() == [] and result["changes"] == 0 and result["unplaced"] == []


@bad_entry
def test_a_malformed_entry_leaves_the_other_readers_findings(tool, entry):
    code, result, err = tool.run_file("--reader", "fast-clarify", "--reader", "defect-hunt", answers={"fast-clarify": [entry], "defect-hunt": [GOOD]})
    assert_error(code, result, err)
    rows = {row["reader"]: row for row in result["readers"]}
    assert rows["fast-clarify"]["findings"] is None and rows["fast-clarify"]["output_state"] == "invalid_findings"
    assert (rows["defect-hunt"]["output_state"], rows["defect-hunt"]["findings"]) == ("answered", 1)
    assert tool.changes() == [{"op": "comment", "find": "Kappa lambda", "text": "Cold read (defect-hunt): a good finding"}]
    assert result["unplaced"] == []


def test_the_reasons_name_the_failed_reader_and_say_to_run_again_with_another_change_list_file(tool):
    reasons = " ".join(tool.run_file(answers={"fast-clarify": ["not an object"]})[1]["reasons"])
    assert "fast-clarify" in reasons and "again" in reasons and "--change-list-file" in reasons


@pytest.mark.parametrize("text", ["Word\n", "# Word\n", "| Word | |\n| --- | --- |\n", "7\n", "是\n"])
def test_a_google_doc_with_one_word_is_read(tool, text):
    assert tool.run("--doc", "DOC9", "--reader", "defect-hunt", doc_text=text)[0] == 0 and len(tool.briefs) == 1


def test_the_reply_of_a_reader_with_a_malformed_entry_is_in_its_report(tool):
    _, result, _ = tool.run_file(answers={"fast-clarify": ["not an object"]})
    assert result["output_state"] == "error"
    assert "the whole reply" in Path(result["readers"][0]["report_file"]).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("findings", "code", "saved"), [([], 0, True), ([GOOD], 1, True), (["not an object"], 2, False), ([{**GOOD, "problem": " "}], 2, False)]
)
def test_a_snapshot_is_saved_only_when_the_answer_is_well_formed(tool, findings, code, saved):
    tool.snapshots.mkdir()
    assert tool.run("--doc", "DOC9", answers={"fast-clarify": findings})[0] == code
    assert (tool.snapshots / "DOC9.json").exists() == saved


@pytest.mark.parametrize("has_snapshots", [False, True])
@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("earlier", [None, "an earlier list"])
@pytest.mark.parametrize("text", ["", " \n\t\n ", "| | |\n| --- | --- |\n| | |\n", "#\n", "## \n\n"])
def test_a_google_doc_with_no_words_is_an_error_before_any_reader_runs(tool, text, earlier, dry_run, has_snapshots):
    if earlier:
        tool.out.parent.mkdir()
        tool.out.write_text(earlier, encoding="utf-8")
    if has_snapshots:
        tool.snapshots.mkdir()
    code, result, err = tool.run("--doc", "DOC9", *(["--dry-run"] if dry_run else []), doc_text=text)
    assert len(tool.briefs) == 0
    assert_error(code, result, err)
    assert set(result) == {"output_state", "reasons"}
    reasons = " ".join(result["reasons"])
    assert "DOC9" in reasons or "a__HLD" in reasons
    assert all(fact in reasons for fact in ("no words", "tab", "check", "write"))
    assert (tool.out.read_text(encoding="utf-8") if tool.out.exists() else None) == earlier
    assert not has_snapshots or list(tool.snapshots.iterdir()) == []


@pytest.mark.parametrize("findings", [NO_LIST, None, "none", {}], ids=["missing", "null", "text", "an object"])
def test_a_reader_whose_answer_has_no_list_of_findings_has_invalid_findings(tool, findings):
    code, result, err = tool.run_file(answers={"fast-clarify": findings})
    assert_error(code, result, err)
    (row,) = result["readers"]
    assert row["findings"] is None and row["output_state"] == "invalid_findings"


@pytest.mark.parametrize(("findings", "code", "state"), [([], 0, "clean"), ([GOOD], 1, "findings_listed")])
def test_a_well_formed_answer_is_accepted(tool, findings, code, state):
    got, result, _ = tool.run_file(answers={"fast-clarify": findings})
    assert (got, result["output_state"], result["readers"][0]["findings"], len(tool.changes())) == (code, state, len(findings), len(findings))


@pytest.mark.parametrize("own_state", ["error", "clean", "findings_listed"])
@pytest.mark.parametrize(("findings", "code", "state"), [([], 0, "answered"), ([GOOD], 1, "answered"), (NO_LIST, 2, "invalid_findings")])
def test_an_answer_is_judged_by_its_findings_whatever_output_state_it_gives(tool, own_state, findings, code, state):
    got, result, _ = tool.run_file(answers={"fast-clarify": findings}, own_state=own_state)
    assert (got, result["readers"][0]["output_state"], len(tool.changes())) == (code, state, 1 if code == 1 else 0)


def test_a_tab_with_no_words_is_an_error_even_if_another_tab_has_some(tool):
    tool.snapshots.mkdir()
    code, result, err = tool.run("--doc", "DOC9", doc_text="\n", all_tabs_text=TEXT)
    assert_error(code, result, err)
    assert len(tool.briefs) == 0 and list(tool.snapshots.iterdir()) == []
