"""The reader writing_guide_checker (prose_review__contract, section 1), on a copy of the repo that has guides for made-up subtypes."""

import json
import re
import shutil

import pytest

from nn.pinfo.prose_review.cold_read.run_cold_read.tests.repo_copy_run__common import (
    GUIDE_MARK,
    TERM_CHECKERS,
    WITH_TERM_CHECKERS,
    names,
    run_on_copy,
    says_not_to_run_again,
)
from nn.pinfo.prose_review.tests.live_glossary__common import LIVE_MEANINGS, UNUSED_MEANING, checkout_texts_in

TEXT = "Alpha beta gamma.\nDelta epsilon zeta. Eta theta iota.\nKappa lambda.\n"
GUIDED, OTHER, UNGUIDED = "some page__madeup", "some page__otherkind", "some page__nonsuch"
GUIDE = f"""Parent: [[madeup__AA]] · Owner: nobody

# How to write a __madeup page

Follow the {GUIDE_MARK}. Keep {{title}}, {{}}, $title and %s as they stand here.

---

| Part | What it holds |
| --- | --- |
| Opening | `one line`, with [a link](https://example.com/guide) |

- The last rule: stop.
"""
OTHER_GUIDE = f"# How to write an __otherkind page\n\nAnother {GUIDE_MARK}, for the other kind.\n"
ONLY = ("--reader", "writing_guide_checker")
GENERAL = "general_prompt_reader"
ALL = ("--reader", "sentence_restater", "--reader", "defect_hunt", *ONLY)
PROMPT = "cold_read_writing_guide__prompt.md"
EARLIER = json.dumps({"doc_id": "DOC9", "revision_id": "EARLIER", "readers": ["defect_hunt"], "findings": []})  # a snapshot


def finding(anchor, problem, **harm):
    return {"anchor": anchor, "problem": problem, "confidence": "sure", **harm}


class Tool:
    def __init__(self, root, home):
        self.root, self.home = root, home
        self.out = home / "cl.json"
        self.snapshot = home / "snapshots" / "DOC9.json"
        self.review_log = home / ".local/state/NN_logs/pinfo/prose_review/review_results"

    def file(self, *argv, title=GUIDED, text=TEXT, answers=None):
        path = self.home / f"{title}.md"
        path.write_text(text, encoding="utf-8")
        return self.run("--file", str(path), *argv, answers=answers)

    def doc(self, *argv, title=GUIDED, text=TEXT, answers=None, snapshot_meanwhile=None, env=None):
        read = {"text": text, "title": title, "document_id": "DOC9", "tab_id": "t.0", "revision_id": "REV", "header_before_first_hr": None}
        return self.run("--doc", "DOC9", *argv, read=read, answers=answers, snapshot_meanwhile=snapshot_meanwhile, env=env)

    def run(self, *argv, **fakes):
        return run_on_copy(self.root, self.home, *argv, "--doc_change_list_file", str(self.out), **fakes)

    def beside(self, reader, kind):
        return (self.home / f"cl__{reader}__{kind}.md").read_text(encoding="utf-8")

    def run_lines(self):
        file = self.review_log / "runs.jsonl"
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []

    def changes(self):
        return json.loads(self.out.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def copy_with_guides(repo_copy):
    """The guide of __contract, a subtype that the glossary defines, takes the place of a real one if there is one."""
    guides = repo_copy / "src/nn/pinfo/docs_system/docs"
    made = {guides / f"{subtype}_writing__runbook.md": text for subtype, text in (("madeup", GUIDE), ("otherkind", OTHER_GUIDE), ("contract", GUIDE))}
    earlier = {path: path.read_bytes() for path in made if path.exists()}
    for path, text in made.items():
        path.write_text(text, encoding="utf-8")
    yield repo_copy
    for path in made:
        path.unlink()
    for path, content in earlier.items():
        path.write_bytes(content)


@pytest.fixture
def tool(copy_with_guides, tmp_path):
    return Tool(copy_with_guides, tmp_path)


# Which readers run, and which guide


@pytest.mark.parametrize(
    ("source", "argv", "title", "readers"),
    [
        ("file", [], GUIDED, ["defect_hunt", GENERAL, "writing_guide_checker"]),
        ("doc", [], GUIDED, ["defect_hunt", GENERAL, "writing_guide_checker"]),
        ("doc", [], UNGUIDED, ["defect_hunt", GENERAL]),
        ("doc", ["--full"], GUIDED, ["defect_hunt", "defect_hunt_2", GENERAL, "sentence_restater", "writing_guide_checker"]),
        ("file", ["--full", "--zero_context"], GUIDED, ["defect_hunt", "defect_hunt_2", GENERAL, "sentence_restater"]),
        ("file", ["--zero_context"], GUIDED, ["defect_hunt", GENERAL]),
        ("doc", ["--reader", "sentence_restater"], GUIDED, ["sentence_restater"]),
        ("file", ["--reader", "defect_hunt"], GUIDED, ["defect_hunt"]),
        ("doc", [*ONLY, "--zero_context"], GUIDED, ["writing_guide_checker"]),
        ("file", [*ONLY, *ONLY], GUIDED, ["writing_guide_checker"]),
        ("doc", ALL, GUIDED, ["defect_hunt", "sentence_restater", "writing_guide_checker"]),
    ],
)
def test_which_readers_run(tool, source, argv, title, readers):
    run = getattr(tool, source)(*argv, title=title)
    assert run.code == 0 and sorted(run.rows) == readers and run.started == [reader.removesuffix("_2") for reader in readers]


def test_without_codex_sentence_restater_reads_in_place_of_defect_hunt_and_the_read_counts(tool):
    readers = [GENERAL, "sentence_restater", "writing_guide_checker"]
    tool.snapshot.parent.mkdir()
    run = tool.doc("--without_codex", answers={"sentence_restater": [finding("Kappa lambda", "kept")]})
    assert run.code == 1 and run.started == sorted(run.rows) == readers and [change["text"] for change in tool.changes()] == ["Cold read: kept"]
    assert not [call["model"] for call in run.calls if call["model"].startswith("gpt-")]
    assert tool.snapshot.exists() and "codex" in " ".join(run.result["warnings"]).lower() and tool.run_lines()[-1]["kind"] == "fast"
    run = tool.doc("--without_codex")
    assert run.code == 0 and run.started == readers
    messages = "Notes for the editor.\n\n## Ask the heron\n\nIt answers at noon.\n\n## Stop the crab\n\nIt stops at a wall.\n"
    run = tool.file("--without_codex", title="sea__messages", text=messages)
    assert run.code == 0 and run.started == sorted([GENERAL, "sentence_restater"] * 2)

    run = tool.doc("--without_codex", answers={"sentence_restater": None})
    assert run.code == 2 and run.started == readers and names("sentence_restater", " ".join(run.result["reasons"]))


def test_nothing_is_said_about_a_guide_that_is_not_there(tool):
    said = json.dumps(tool.file(title=UNGUIDED).result)
    assert "writing_guide" not in said and "writing__runbook" not in said


@pytest.mark.parametrize(
    ("title", "guide"),
    [
        (GUIDED, GUIDE),
        ("some__page__madeup", GUIDE),
        ("page__otherkind__madeup", GUIDE),
        ("page__madeup__otherkind", OTHER_GUIDE),
        ("page__madeup__nonsuch", None),
        ("page__madeup_more", None),
        ("page_madeup", None),
    ],
)
def test_the_last_ending_of_the_title_decides_which_guide(tool, title, guide):
    """The title comes from --title, and not from the file's name, which has a guide."""
    run = tool.file("--title", title)
    assert run.started == ["defect_hunt", GENERAL] + ["writing_guide_checker"] * (guide is not None)
    if guide:
        brief = tool.beside("writing_guide_checker", "brief")
        assert guide.strip() in brief and brief.count(GUIDE_MARK) == 1


# Without a guide or a prompt


@pytest.mark.parametrize(
    ("argv", "title", "reason"),
    [
        (ONLY, UNGUIDED, r"nonsuch_writing__runbook\.md"),
        (("--reader", "sentence_restater", *ONLY), "some page", "subtype"),
        ((*ONLY, "--zero_context"), UNGUIDED, r"nonsuch_writing__runbook\.md"),
        ((*ONLY, "--dry_run"), "some page", "subtype"),
    ],
)
def test_writing_guide_checker_without_a_guide_is_an_error_before_any_reader_runs(tool, argv, title, reason):
    tool.out.write_text(EARLIER, encoding="utf-8")
    run = tool.file(*argv, title=title)
    assert run.code == 2 and run.started == [] and set(run.result) == {"output_state", "reasons"}
    reasons = " ".join(run.result["reasons"])
    assert re.search(reason, reasons, re.IGNORECASE) and "without --reader writing_guide_checker" in reasons
    assert tool.out.read_text(encoding="utf-8") == EARLIER


def test_a_missing_prompt_file_is_an_error_that_names_it(tool):
    prompts = list((tool.root / "src/nn/pinfo/prose_review").rglob(PROMPT))
    assert len(prompts) == 1
    content = prompts[0].read_bytes()
    try:
        prompts[0].unlink()
        run = tool.file(*ONLY)
    finally:
        prompts[0].write_bytes(content)
    assert run.code == 2 and run.started == [] and PROMPT in " ".join(run.result["reasons"])


# What the readers get


@pytest.mark.parametrize("argv", [[], ["--zero_context"]])
def test_writing_guide_checker_gets_its_guide_and_the_document_and_no_context_file(tool, argv):
    run = tool.file(*ONLY, *argv)
    assert run.started == ["writing_guide_checker"]
    (call,) = run.calls
    brief = tool.beside("writing_guide_checker", "brief")
    assert call["input"] in brief and brief.count(GUIDE.strip()) == 1
    before, after = brief.split(GUIDE.strip())
    opening, closing = before.strip().splitlines()[-1], after.strip().splitlines()[0]
    assert opening != closing and all("WRITING GUIDE" in line and GUIDED not in line for line in (opening, closing))
    assert after.index(GUIDED) < after.index(TEXT.strip())
    assert not re.search(r"\[s\d+\] (Alpha|Delta|Eta|Kappa)", brief)
    given = brief + call["context"]
    assert checkout_texts_in(given) == [] and UNUSED_MEANING not in given


def test_writing_guide_checkers_prompt_stands_before_the_guide_and_is_the_same_with_zero_context(tool):
    prompts = []
    for argv in ([], ["--zero_context"]):
        run = tool.file(*ONLY, *argv)
        assert run.started == ["writing_guide_checker"]
        prompt, _ = run.calls[0]["input"].split(GUIDE.strip())
        prompts.append(prompt)
    assert prompts[0] == prompts[1]
    (path,) = (tool.root / "src/nn/pinfo/prose_review").rglob(PROMPT)
    # A line with a brace can be one that the tool fills in.
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and "{" not in line]
    assert lines and all(line in prompts[0] for line in lines)


def test_writing_guide_checker_gets_the_header_the_meanings_of_the_subtype_and_tags_and_the_answer_format(tool):
    meanings = [LIVE_MEANINGS[term] for term in ("__contract", "#not_user_approved")]
    text = f"Owner: someone · Status: #not_user_approved\n\n---\n{TEXT}"
    assert tool.file(*ONLY, title="some page__contract", text=text).started == ["writing_guide_checker"]
    _, after = tool.beside("writing_guide_checker", "brief").split(GUIDE.strip())
    assert all(part in after for part in ("Owner: someone", *meanings, '"findings"', "anchor", "problem", "confidence"))


def test_the_other_readers_keep_their_context_and_never_get_the_guide(tool):
    run = tool.file("--full", *WITH_TERM_CHECKERS)
    assert len(run.calls) == 7
    for reader in ("sentence_restater", "defect_hunt", GENERAL, *TERM_CHECKERS.values()):
        brief = tool.beside(reader, "brief")
        assert GUIDE_MARK not in brief and all(meaning in brief for meaning in LIVE_MEANINGS.values())
    assert UNUSED_MEANING not in tool.beside("writing_guide_checker", "brief")


# A reader like the others


def test_its_findings_row_and_files_are_like_the_others(tool):
    tool.snapshot.parent.mkdir()
    answers = {
        "writing_guide_checker": [finding("Delta epsilon", "guided"), finding("Kappa", "alone"), finding("nowhere", "lost")],
        "defect_hunt": [finding("epsilon zeta", "unclear")],
    }
    run = tool.file(answers=answers)
    assert run.code == 1 and run.result["changes"] == 2
    merged, alone = tool.changes()
    assert merged["find"] == "Delta epsilon zeta"
    assert sorted(merged["text"].split("\n\n")) == ["Cold read (writing_guide_checker): guided", "Cold read: unclear"]
    assert (alone["find"], alone["text"]) == ("Kappa", "Cold read (writing_guide_checker): alone")
    assert [(item["from_writing_guide"], item["problem"]) for item in run.result["unplaced"]] == [(True, "lost")]
    row = run.rows["writing_guide_checker"]
    assert (row["output_state"], row["findings"], row["cost_usd"]) == ("answered", 3, 0.1)
    assert [row[f"{kind}_file"] for kind in ("brief", "report")] == [str(tool.home / f"cl__writing_guide_checker__{kind}.md") for kind in ("brief", "report")]
    report = tool.beside("writing_guide_checker", "report")
    assert report.index(TEXT.strip()) < report.index('"guided"')
    (log,) = (tool.home / "cold_read_reports").glob("*__some_page__madeup__writing_guide_checker.md")
    assert log.read_text(encoding="utf-8") == report


def test_its_comment_with_zero_context(tool):
    run = tool.file(*ONLY, "--zero_context", answers={"writing_guide_checker": [finding("Kappa", "why")]})
    assert run.code == 1 and "doc_full_review_record" not in run.result["steps_after_the_read"]  # it isn't a cold read, so the page isn't reviewed yet
    assert [change["text"] for change in tool.changes()] == ["Cold read (writing_guide_checker, zero-context): why"]


@pytest.mark.parametrize(
    ("argv", "answers", "warned_of"),
    [
        ([], {"defect_hunt": [finding("Kappa", "kept")]}, 0),
        ([], {"defect_hunt": None, "sentence_restater": [finding("Kappa", "kept")]}, 2),
        (["--full"], {"defect_hunt": [finding("Kappa", "kept")], "second defect_hunt": None}, 1),
    ],
    ids=["fast", "fast, and sentence_restater stands in for defect_hunt", "full, and a defect_hunt fails too"],
)
def test_when_it_fails_the_others_findings_are_kept_and_no_snapshot_is_saved(tool, argv, answers, warned_of):
    """warned_of is how many readers the warning names: the failed defect_hunt, and the one that stood in for it."""
    tool.snapshot.parent.mkdir()
    tool.snapshot.write_text(EARLIER, encoding="utf-8")
    run = tool.doc(*argv, answers={"writing_guide_checker": None, **answers})
    assert run.code == 2 and "writing_guide_checker" in " ".join(run.result["reasons"])
    assert (run.rows["writing_guide_checker"]["output_state"], run.rows["writing_guide_checker"]["findings"]) == ("error", None)
    assert [change["text"] for change in tool.changes()] == ["Cold read: kept"]
    assert tool.snapshot.read_text(encoding="utf-8") == EARLIER
    failed_hunts = [reader for reader, row in run.rows.items() if reader.startswith("defect_hunt") and row["output_state"] != "answered"]
    warnings = run.result.get("warnings", [])
    assert len(failed_hunts) == len(warnings) == bool(warned_of)
    if warned_of:
        assert all(names(reader, warnings[0]) for reader in [*failed_hunts, "sentence_restater"][:warned_of]) and not says_not_to_run_again(warnings[0])


# Snapshots, and the fields that describe the setting


@pytest.mark.parametrize(
    ("title", "earlier"), [(GUIDED, None), (GUIDED, EARLIER), ("tusk__contract", EARLIER)], ids=["no snapshot", "an earlier one", "a contract"]
)
def test_alone_it_saves_no_snapshot_and_leaves_an_earlier_one(tool, title, earlier):
    """So it counts no changed promise of a contract as read, and needn't ask whether they have been checked."""
    tool.snapshot.parent.mkdir()
    if earlier:
        tool.snapshot.write_text(earlier, encoding="utf-8")
    run = tool.doc(*ONLY, title=title)
    assert run.code == 0 and run.started == ["writing_guide_checker"] and run.result.get("cold_read_snapshot_file") is None
    assert "undefined_header_terms" in run.result["steps_after_the_read"] and "doc_full_review_record" not in run.result["steps_after_the_read"]
    assert run.nn_gdocs_calls == ["glossary", "read"]
    assert (tool.snapshot.read_text(encoding="utf-8") if tool.snapshot.exists() else None) == earlier


def test_alone_it_marks_what_is_in_the_snapshot_when_it_has_ended(tool):
    at_the_start, at_the_end = finding("Alpha beta", "The guide wants one line here."), finding("Kappa", "The last rule is missing.")
    earlier, meanwhile = (
        json.dumps({"doc_id": "DOC9", "revision_id": revision, "session_id": "session-0", "readers": ["defect_hunt"], "findings": [found]})
        for revision, found in (("EARLIER", at_the_start), ("LATER", at_the_end))
    )
    tool.snapshot.parent.mkdir()
    tool.snapshot.write_text(earlier, encoding="utf-8")
    run = tool.doc(*ONLY, answers={"writing_guide_checker": [at_the_start, at_the_end]}, snapshot_meanwhile=meanwhile)
    assert run.code == 1 and [change["text"] for change in tool.changes()] == [
        "Cold read (writing_guide_checker): The guide wants one line here.",
        "Cold read (writing_guide_checker): The last rule is missing. (The last read reported this too.)",
    ]
    assert tool.snapshot.read_text(encoding="utf-8") == meanwhile


def test_beside_general_prompt_reader_alone_no_snapshot_is_saved(tool):
    """Neither of the two checks whether the doc can be understood, so it doesn't count as read."""
    tool.snapshot.parent.mkdir()
    run = tool.doc("--reader", GENERAL, *ONLY)
    assert run.code == 0 and run.started == [GENERAL, "writing_guide_checker"]
    assert run.result.get("cold_read_snapshot_file") is None and not tool.snapshot.exists()


@pytest.mark.parametrize("beside", ["sentence_restater", "defect_hunt"])
def test_beside_another_reader_a_snapshot_is_saved(tool, beside):
    tool.snapshot.parent.mkdir()
    run = tool.doc("--reader", beside, *ONLY)
    assert run.code == 0 and run.result["cold_read_snapshot_file"] == str(tool.snapshot) and run.nn_gdocs_calls == ["glossary", "read", "check_cold_read"]
    assert sorted(json.loads(tool.snapshot.read_text(encoding="utf-8"))["readers"]) == [beside, "writing_guide_checker"]


@pytest.mark.parametrize(("argv", "context"), [([], "minimal"), (["--zero_context"], "zero")])
def test_context_and_pack_sha256_are_those_of_a_run_of_sentence_restater(tool, argv, context):
    dry, dry_restater = (tool.file("--reader", reader, *argv, "--dry_run").result for reader in ("writing_guide_checker", "sentence_restater"))
    assert dry["output_state"] == "clean" and dry["pack_sha256"] == dry_restater["pack_sha256"]
    assert dry["context"] == tool.file(*ONLY, *argv).result["context"] == context


# The line in the log of reviews (section 11)

LONG = TEXT + " ".join(["word"] * 1189) + "\n"  # 1,200 words
IN_LAST_LINE = finding("[s4] Kappa lambda", "Nobody can tell what this is.", harm="wrong_action")


def test_each_run_writes_one_line_to_the_log_of_reviews(tool):
    run = tool.doc(text=LONG, answers={"defect_hunt": [IN_LAST_LINE]})
    [line] = tool.run_lines()
    assert run.code == 1 and (line["run_id"], line["kind"], line["settled_by"]) == (run.result["review_run_id"], "fast", "text")
    assert [path.stat().st_mode & 0o077 for path in (tool.review_log, tool.review_log / "runs.jsonl")] == [0, 0], "another account has a right to it"
    target = {"type": "google_doc", "id": "DOC9", "tab_id": "t.0", "title": GUIDED, "version": "REV", "words": 1200}
    assert line["target"] == target
    readers = {reader["reader"]: (reader["output_state"], reader["model"], reader["cost_usd"]) for reader in line["readers"]}
    assert readers == {name: ("answered", run.rows[name]["model"], 0.1) for name in ("defect_hunt", GENERAL, "writing_guide_checker")}
    found = {"id": "f1", "severity": "wrong_action", "found_by": ["defect_hunt"], "quote": "Kappa lambda", "quote_found": True, "repeats_judged": True}
    assert line["findings"] == [found]

    tool.doc(env={"NN_REVIEW_SETTLED_BY": "owner"})
    assert tool.run_lines()[-1]["settled_by"] == "owner"
    tool.file()
    of_file = tool.run_lines()[-1]
    assert (of_file["target"]["type"], of_file["target"]["id"], of_file["settled_by"]) == ("file", str(tool.home / f"{GUIDED}.md"), None)
    failed = tool.doc(answers={"defect_hunt": [IN_LAST_LINE], "writing_guide_checker": None})
    line = tool.run_lines()[-1]
    assert failed.code == 2 and line["run_id"] == failed.result["review_run_id"]
    assert {reader["reader"]: reader["output_state"] for reader in line["readers"]} == {
        "defect_hunt": "answered",
        GENERAL: "answered",
        "writing_guide_checker": "error",
    }
    assert [found["repeats_judged"] for found in line["findings"]] == [True]
    dry = tool.doc("--dry_run")
    assert "review_run_id" not in dry.result and len(tool.run_lines()) == 4


@pytest.mark.parametrize(
    ("others", "judged"),
    [({"writing_guide_checker": [finding("Alpha beta", "A heading is missing.")]}, True), ({GENERAL: None}, False)],
    ids=["writing_guide_checker has a finding too", "general_prompt_reader fails"],
)
def test_only_a_reader_whose_findings_can_be_joined_leaves_a_finding_unjudged(tool, others, judged):
    tool.doc(answers={"defect_hunt": [IN_LAST_LINE], **others})
    [found] = [found for found in tool.run_lines()[-1]["findings"] if found["found_by"] == ["defect_hunt"]]
    assert found["repeats_judged"] is judged


def test_a_log_of_reviews_that_can_not_be_written_changes_nothing_else(tool):
    def read():
        """What a first read of the doc gives and saves, without the times."""
        tool.snapshot.parent.mkdir()
        run = tool.doc(answers={"defect_hunt": [IN_LAST_LINE]})
        for row in run.result["readers"]:
            row.pop("wall_s")
        snapshot = json.loads(tool.snapshot.read_text(encoding="utf-8"))
        assert snapshot.pop("read_at")
        return run.result.pop("review_run_id"), (run.code, run.result, tool.changes(), snapshot)

    run_id, with_log = read()
    for path in tool.home.iterdir():
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    tool.review_log.parent.mkdir(parents=True)
    tool.review_log.write_text("in the way", encoding="utf-8")
    assert run_id and read() == (None, with_log)
