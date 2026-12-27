"""The reader writing-guide (prose_review__contract, section 1), on a copy of the repo that has guides for made-up subtypes."""

import json
import re

import pytest

from nn.pinfo.prose_review.cold_read.run_cold_read.tests.repo_copy_run__common import GUIDE_MARK, run_on_copy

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
ONLY = ("--reader", "writing-guide")
ALL = ("--reader", "fast-clarify", "--reader", "defect-hunt", *ONLY)
PROMPT = "cold_read_writing_guide__prompt.md"
EARLIER = "an earlier one"


def finding(anchor, problem):
    return {"anchor": anchor, "problem": problem, "confidence": "sure"}


class Tool:
    def __init__(self, root, home):
        self.root, self.home = root, home
        self.out = home / "cl.json"
        self.snapshot = home / "snapshots" / "DOC9.json"

    def file(self, *argv, title=GUIDED, text=TEXT, answers=None):
        path = self.home / f"{title}.md"
        path.write_text(text, encoding="utf-8")
        return self.run("--file", str(path), *argv, answers=answers)

    def doc(self, *argv, title=GUIDED, answers=None):
        read = {"text": TEXT, "title": title, "document_id": "DOC9", "revision_id": "REV", "header_before_first_hr": None}
        return self.run("--doc", "DOC9", *argv, read=read, answers=answers)

    def run(self, *argv, read=None, answers=None):
        return run_on_copy(self.root, self.home, *argv, "--doc_change_list_file", str(self.out), read=read, answers=answers)

    def beside(self, reader, kind):
        return (self.home / f"cl__{reader}__{kind}.md").read_text(encoding="utf-8")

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
        ("file", [], GUIDED, ["fast-clarify", "writing-guide"]),
        ("doc", [], GUIDED, ["fast-clarify", "writing-guide"]),
        ("doc", [], UNGUIDED, ["fast-clarify"]),
        ("file", ["--zero-context"], GUIDED, ["fast-clarify"]),
        ("doc", ["--reader", "fast-clarify"], GUIDED, ["fast-clarify"]),
        ("file", ["--reader", "defect-hunt"], GUIDED, ["defect-hunt"]),
        ("doc", [*ONLY, "--zero-context"], GUIDED, ["writing-guide"]),
        ("file", [*ONLY, *ONLY], GUIDED, ["writing-guide"]),
        ("doc", ALL, GUIDED, ["defect-hunt", "fast-clarify", "writing-guide"]),
    ],
)
def test_which_readers_run(tool, source, argv, title, readers):
    run = getattr(tool, source)(*argv, title=title)
    assert run.code == 0 and run.started == readers == sorted(row["reader"] for row in run.result["readers"])


def test_nothing_is_said_about_a_guide_that_is_not_there(tool):
    said = json.dumps(tool.file(title=UNGUIDED).result)
    assert "writing-guide" not in said and "writing__runbook" not in said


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
    assert run.started == ["fast-clarify"] + ["writing-guide"] * (guide is not None)
    if guide:
        brief = tool.beside("writing-guide", "brief")
        assert guide.strip() in brief and brief.count(GUIDE_MARK) == 1


# Without a guide or a prompt


@pytest.mark.parametrize(
    ("argv", "title", "reason"),
    [
        (ONLY, UNGUIDED, r"nonsuch_writing__runbook\.md"),
        (("--reader", "fast-clarify", *ONLY), "some page", "subtype"),
        ((*ONLY, "--zero-context"), UNGUIDED, r"nonsuch_writing__runbook\.md"),
        ((*ONLY, "--dry-run"), "some page", "subtype"),
    ],
)
def test_writing_guide_without_a_guide_is_an_error_before_any_reader_runs(tool, argv, title, reason):
    tool.out.write_text(EARLIER, encoding="utf-8")
    run = tool.file(*argv, title=title)
    assert run.code == 2 and run.started == [] and set(run.result) == {"output_state", "reasons"}
    reasons = " ".join(run.result["reasons"])
    assert re.search(reason, reasons, re.IGNORECASE) and "without --reader writing-guide" in reasons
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


def context_texts(root):
    return [(root / path).read_text(encoding="utf-8") for path in ("AGENTS.md", "src/nn/pinfo/glossaries/docs/NN_glossary.md", "src/nn/pinfo/naming__AA.md")]


def context_lines_in(root, given):
    return [line for text in context_texts(root) for line in text.splitlines() if len(line) > 80 and line in given]


@pytest.mark.parametrize("argv", [[], ["--zero-context"]])
def test_writing_guide_gets_its_guide_and_the_document_and_no_context_file(tool, argv):
    run = tool.file(*ONLY, *argv)
    assert run.started == ["writing-guide"]
    (call,) = run.calls
    brief = tool.beside("writing-guide", "brief")
    assert call["input"] in brief and brief.count(GUIDE.strip()) == 1
    before, after = brief.split(GUIDE.strip())
    opening, closing = before.strip().splitlines()[-1], after.strip().splitlines()[0]
    assert opening != closing and all("WRITING GUIDE" in line and GUIDED not in line for line in (opening, closing))
    assert after.index(GUIDED) < after.index(TEXT.strip())
    assert not re.search(r"\[s\d+\] (Alpha|Delta|Eta|Kappa)", brief)
    assert not context_lines_in(tool.root, brief + call["context"])


def test_writing_guides_prompt_stands_before_the_guide_and_is_the_same_with_zero_context(tool):
    prompts = []
    for argv in ([], ["--zero-context"]):
        run = tool.file(*ONLY, *argv)
        assert run.started == ["writing-guide"]
        prompt, _ = run.calls[0]["input"].split(GUIDE.strip())
        prompts.append(prompt)
    assert prompts[0] == prompts[1]
    (path,) = (tool.root / "src/nn/pinfo/prose_review").rglob(PROMPT)
    # A line with a brace can be one that the tool fills in.
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and "{" not in line]
    assert lines and all(line in prompts[0] for line in lines)


def test_writing_guide_gets_the_header_the_meanings_of_the_subtype_and_tags_and_the_answer_format(tool):
    glossary = context_texts(tool.root)[1]
    meanings = [re.search(rf"^\| `{term}`[^|]*\| (.+?) \|$", glossary, re.MULTILINE)[1] for term in ("__contract", "#raw")]
    text = f"Owner: someone · Status: #raw\n\n---\n{TEXT}"
    assert tool.file(*ONLY, title="some page__contract", text=text).started == ["writing-guide"]
    _, after = tool.beside("writing-guide", "brief").split(GUIDE.strip())
    assert all(part in after for part in ("Owner: someone", *meanings, '"findings"', "anchor", "problem", "confidence"))


def test_the_other_readers_keep_their_context_and_never_get_the_guide(tool):
    run = tool.file(*ALL)
    assert len(run.calls) == 3
    for reader in ("fast-clarify", "defect-hunt"):
        brief = tool.beside(reader, "brief")
        assert GUIDE_MARK not in brief and all(text.strip() in brief for text in context_texts(tool.root))
    assert not context_lines_in(tool.root, tool.beside("writing-guide", "brief"))


# A reader like the others


def test_its_findings_row_and_files_are_like_the_others(tool):
    tool.snapshot.parent.mkdir()
    answers = {
        "writing-guide": [finding("Delta epsilon", "guided"), finding("Kappa", "alone"), finding("nowhere", "lost")],
        "fast-clarify": [finding("epsilon zeta", "unclear")],
    }
    run = tool.file(answers=answers)
    assert run.code == 1 and run.result["changes"] == 2
    merged, alone = tool.changes()
    assert merged["find"] == "Delta epsilon zeta"
    assert sorted(merged["text"].split("\n\n")) == ["Cold read (fast-clarify): unclear", "Cold read (writing-guide): guided"]
    assert (alone["find"], alone["text"]) == ("Kappa", "Cold read (writing-guide): alone")
    assert [(item["reader"], item["problem"]) for item in run.result["unplaced"]] == [("writing-guide", "lost")]
    row = run.rows["writing-guide"]
    assert (row["output_state"], row["findings"], row["cost_usd"]) == ("answered", 3, 0.1)
    assert [row[f"{kind}_file"] for kind in ("brief", "report")] == [str(tool.home / f"cl__writing-guide__{kind}.md") for kind in ("brief", "report")]
    report = tool.beside("writing-guide", "report")
    assert report.index(TEXT.strip()) < report.index('"guided"')
    (log,) = (tool.home / "cold_read_reports").glob("*__some_page__madeup__writing-guide.md")
    assert log.read_text(encoding="utf-8") == report


def test_its_comment_with_zero_context(tool):
    run = tool.file(*ONLY, "--zero-context", answers={"writing-guide": [finding("Kappa", "why")]})
    assert run.code == 1 and "stamp" not in run.result["next"]  # it isn't a cold read, so the page isn't reviewed yet
    assert [change["text"] for change in tool.changes()] == ["Cold read (writing-guide, zero-context): why"]


def test_when_it_fails_the_others_findings_are_kept_and_no_snapshot_is_saved(tool):
    tool.snapshot.parent.mkdir()
    tool.snapshot.write_text(EARLIER, encoding="utf-8")
    run = tool.doc(answers={"writing-guide": None, "fast-clarify": [finding("Kappa", "kept")]})
    assert run.code == 2 and "writing-guide" in " ".join(run.result["reasons"])
    assert (run.rows["writing-guide"]["output_state"], run.rows["writing-guide"]["findings"]) == ("error", None)
    assert [change["text"] for change in tool.changes()] == ["Cold read (fast-clarify): kept"]
    assert tool.snapshot.read_text(encoding="utf-8") == EARLIER


# Snapshots, and the fields that describe the setting


@pytest.mark.parametrize("earlier", [None, EARLIER])
def test_alone_it_saves_no_snapshot_and_leaves_an_earlier_one(tool, earlier):
    tool.snapshot.parent.mkdir()
    if earlier:
        tool.snapshot.write_text(earlier, encoding="utf-8")
    run = tool.doc(*ONLY)
    assert run.code == 0 and run.started == ["writing-guide"] and run.result.get("snapshot_file") is None
    assert "undefined" in run.result["next"] and "stamp" not in run.result["next"]
    assert run.nn_gdocs_calls == ["read"]
    assert (tool.snapshot.read_text(encoding="utf-8") if tool.snapshot.exists() else None) == earlier


@pytest.mark.parametrize("beside", ["fast-clarify", "defect-hunt"])
def test_beside_another_reader_a_snapshot_is_saved(tool, beside):
    tool.snapshot.parent.mkdir()
    run = tool.doc("--reader", beside, *ONLY)
    assert run.code == 0 and run.result["snapshot_file"] == str(tool.snapshot) and run.nn_gdocs_calls == ["read", "check_cold_read"]
    assert sorted(json.loads(tool.snapshot.read_text(encoding="utf-8"))["readers"]) == [beside, "writing-guide"]
    assert "stamp" in run.result["next"]


@pytest.mark.parametrize(("argv", "context"), [([], "minimal"), (["--zero-context"], "zero")])
def test_context_and_pack_sha256_are_those_of_a_run_of_fast_clarify(tool, argv, context):
    dry, dry_clarify = (tool.file("--reader", reader, *argv, "--dry-run").result for reader in ("writing-guide", "fast-clarify"))
    assert dry["output_state"] == "clean" and dry["pack_sha256"] == dry_clarify["pack_sha256"]
    assert dry["context"] == tool.file(*ONLY, *argv).result["context"] == context
