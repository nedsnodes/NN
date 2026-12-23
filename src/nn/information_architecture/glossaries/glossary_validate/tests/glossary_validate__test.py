import json
import subprocess
import sys
from pathlib import Path

import pytest

from nn.information_architecture.glossaries.glossary_validate import glossary_validate as gv

TAGS = "| **Tag** | **Definition** |\n| --- | --- |\n| **#edit** | Agents may edit. |\n"
SKILLS = "| **Skill** | **What it does** |\n| --- | --- |\n| **/cold-read** | Runs a cold read. |\n"
WEAK = "| **Weak Name** | **Conflict** |\n| --- | --- |\n| `hack` | Three meanings. |\n"


def glossary(*rows: tuple[str, str, str]) -> str:
    body = "".join(f"| {t} | {m} | {a} |\n" for t, m, a in rows)
    return "# A glossary\n\nIntro text.\n\n| Term | Meaning | Also Written |\n| --- | --- | --- |\n" + body


def write_repo(tmp_path: Path, glossaries: dict[str, str], docs: dict[str, str] | None = None) -> Path:
    files = {"docs/tags__glossary.md": TAGS, "docs/skills-list.md": SKILLS, "docs/weak-names.md": WEAK, **glossaries, **(docs or {})}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    systems = [
        {"system": Path(rel).stem.split("__")[0].title(), "path": rel, "docs": [d for d in (docs or {}) if Path(rel).stem.split("__")[0] in d]}
        for rel in glossaries
    ]
    sources = {"system_glossaries": systems, "companion_lists": ["docs/tags__glossary.md", "docs/skills-list.md"], "weak_names": "docs/weak-names.md"}
    (tmp_path / "sources.json").write_text(json.dumps(sources))
    return tmp_path / "sources.json"


def run_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, dict]:
    code = gv.run_glossary_validate_cli(["--sources", str(tmp_path / "sources.json"), "--repo-root", str(tmp_path), *extra])
    return code, json.loads(capsys.readouterr().out)


SHARED = ("mini-agent", "A short-lived agent that does one step.", "mini-agents")


def test_consistent_copies_pass_and_compile_only_shared_terms(tmp_path, capsys):
    write_repo(
        tmp_path,
        {
            "docs/tools__glossary.md": glossary(SHARED, ("guard", "A check before a write.", "")),
            "docs/testing__glossary.md": glossary(
                ("Mini-Agents", "A short-lived  agent that does one step.", "mini-agent"), ("canary", "A live contract test.", "")
            ),
        },
    )
    out = tmp_path / "out" / "glossary-body.md"
    code, result = run_cli(tmp_path, capsys, "--compile-to", str(out))
    assert (code, result["output_state"]) == (1, "fail")  # term name differs: 'Mini-Agents' vs 'mini-agent'
    assert result["failures"][0]["rule"] == "copies_differ"
    assert not out.exists()

    write_repo(
        tmp_path,
        {
            "docs/tools__glossary.md": glossary(SHARED, ("guard", "A check before a write.", "")),
            "docs/testing__glossary.md": glossary(SHARED, ("canary", "A live contract test.", "")),
        },
    )
    code, result = run_cli(tmp_path, capsys, "--compile-to", str(out))
    assert (code, result["output_state"], result["project_terms"], result["changed"]) == (0, "pass", 1, True)
    body = out.read_text()
    assert "| mini-agent | A short-lived agent that does one step. | mini-agents | Testing, Tools |" in body
    assert "guard" not in body.split("| Term |")[1]

    code, result = run_cli(tmp_path, capsys, "--compile-to", str(out))
    assert (code, result["changed"]) == (0, False)


def test_dry_run_compiles_nothing(tmp_path, capsys):
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(SHARED), "docs/testing__glossary.md": glossary(SHARED)})
    out = tmp_path / "body.md"
    code, result = run_cli(tmp_path, capsys, "--compile-to", str(out), "--dry-run")
    assert (code, result["dry_run"], result["changed"]) == (0, True, True)
    assert not out.exists()


def test_meaning_differs_names_every_copy_and_what_to_do(tmp_path, capsys):
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(SHARED), "docs/testing__glossary.md": glossary(("mini-agent", "Something else.", "mini-agents"))})
    code, result = run_cli(tmp_path, capsys)
    (failure,) = result["failures"]
    assert code == 1 and failure["rule"] == "copies_differ"
    assert len(failure["places"]) == 2
    assert "copy it, unchanged, into every glossary listed in places" in failure["fix"]


def test_form_claimed_twice_in_one_glossary(tmp_path, capsys):
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(("guard", "A check.", "gate"), ("gate", "A merge rule.", ""))})
    code, result = run_cli(tmp_path, capsys)
    assert code == 1
    assert "form_claimed_twice" in {f["rule"] for f in result["failures"]}


def test_companion_clash_is_reported_once_per_term_and_a_link_clears_it(tmp_path, capsys):
    row = ("cold-read", "A fresh reader's read of a doc.", "")
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(row), "docs/testing__glossary.md": glossary(row)})
    code, result = run_cli(tmp_path, capsys)
    (failure,) = result["failures"]
    assert (code, failure["rule"], len(failure["places"])) == (1, "companion_list_clash", 2)
    assert "link the Meaning to docs/skills-list.md" in failure["fix"]

    linked = ("cold-read", "A fresh reader's read; see [NN Skills List](./skills-list.md).", "")
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(linked), "docs/testing__glossary.md": glossary(linked)})
    assert run_cli(tmp_path, capsys)[0] == 0


def test_tag_name_matches_without_its_hash(tmp_path, capsys):
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(("edit", "A change.", ""))})
    code, result = run_cli(tmp_path, capsys)
    assert code == 1 and result["failures"][0]["rule"] == "companion_list_clash"


def test_weak_name_and_long_meaning(tmp_path, capsys):
    long_meaning = " ".join(["word"] * 61)
    write_repo(
        tmp_path,
        {
            "docs/tools__glossary.md": glossary(
                ("quick fix", "A patch.", "hacks"), ("drift", long_meaning, ""), ("linked", long_meaning + " [more](./x.md)", "")
            )
        },
    )
    code, result = run_cli(tmp_path, capsys)
    rules = {(f["rule"], f["term"]) for f in result["failures"]}
    assert code == 1
    assert rules == {("weak_name", "quick fix"), ("meaning_too_long", "drift")}


def test_missing_terms_are_reported_without_failing(tmp_path, capsys):
    write_repo(
        tmp_path,
        {"docs/tools__glossary.md": glossary(("guard", "A check.", "")), "docs/testing__glossary.md": glossary(("canary", "A live contract test.", ""))},
        docs={"docs/testing-plan.md": "Every guard needs a test.", "docs/tools-plan.md": "No terms here."},
    )
    code, result = run_cli(tmp_path, capsys)
    assert (code, result["output_state"]) == (0, "pass")
    assert result["missing_terms"] == [{"system": "Testing", "term": "guard", "form_found": "guard", "held_by": ["Tools"]}]


def test_no_system_glossaries_passes_with_a_warning(tmp_path, capsys):
    write_repo(tmp_path, {})
    code, result = run_cli(tmp_path, capsys)
    assert code == 0 and result["warnings"]


@pytest.mark.parametrize(
    ("setup", "expected"),
    [
        (lambda p: (p / "sources.json").write_text("{"), "can't read the sources file"),
        (lambda p: (p / "sources.json").write_text("{}"), "needs system_glossaries"),
        (lambda p: (p / "docs/weak-names.md").unlink(), "can't read"),
        (lambda p: (p / "docs/tools__glossary.md").write_text("| Term | Also Written |\n| --- | --- |\n| x | y |\n"), "has no Meaning column"),
    ],
)
def test_unusable_inputs_exit_2(tmp_path, capsys, setup, expected):
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(SHARED)})
    setup(tmp_path)
    code, result = run_cli(tmp_path, capsys)
    assert (code, result["output_state"]) == (2, "error")
    assert expected in result["reasons"][0]


def test_drive_reads_each_doc_with_suggestions_applied(tmp_path, capsys):
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(SHARED)})
    config = tmp_path / "export.json"
    paths = ["docs/tools__glossary.md", "docs/tags__glossary.md", "docs/skills-list.md", "docs/weak-names.md"]
    config.write_text(json.dumps({"doc_export_map": {f"ID{i}": p for i, p in enumerate(paths)}}))
    calls = []

    def fake_run(command, **_):
        calls.append(command)
        doc_id = command[command.index("export") + 1]
        Path(command[command.index("-o") + 1]).write_text((tmp_path / paths[int(doc_id[2:])]).read_text())
        return subprocess.CompletedProcess(command, 0, "{}", "")

    code = gv.run_glossary_validate_cli(["--sources", str(tmp_path / "sources.json"), "--source", "drive", "--export-config", str(config)], run=fake_run)
    assert code == 0
    assert all(c[c.index("--pending-suggestions") + 1] == "apply" for c in calls)
    assert len(calls) == 4

    def failing_run(command, **_):
        return subprocess.CompletedProcess(command, 1, "", "HTTP 429")

    code = gv.run_glossary_validate_cli(["--sources", str(tmp_path / "sources.json"), "--source", "drive", "--export-config", str(config)], run=failing_run)
    assert code == 2 and "HTTP 429" in json.loads(capsys.readouterr().out.splitlines()[-1])["reasons"][0]


def test_form_key_folds_case_and_plurals():
    assert gv.form_key("Mini-Agents") == gv.form_key("mini-agent")
    assert gv.form_key("matches") == gv.form_key("match")
    assert gv.form_key("process") == "process"


def test_running_the_module_directly_refuses():
    done = subprocess.run(
        [sys.executable, "-m", "nn.information_architecture.glossaries.glossary_validate.glossary_validate"], check=False, capture_output=True, text=True
    )
    assert done.returncode == 2 and "Run the package instead" in done.stderr


@pytest.mark.parametrize(
    ("doc_map", "run_effect", "expected"),
    [
        ({}, None, "has no Google Doc in doc_export_map"),
        (None, None, "can't read doc_export_map"),
        ("all", subprocess.TimeoutExpired("nn-gdocs", 120), "TimeoutExpired"),
        ("all", OSError("no such file"), "OSError"),
    ],
)
def test_drive_inputs_that_cannot_be_read_exit_2(tmp_path, capsys, doc_map, run_effect, expected):
    write_repo(tmp_path, {"docs/tools__glossary.md": glossary(SHARED)})
    config = tmp_path / "export.json"
    paths = ["docs/tools__glossary.md", "docs/tags__glossary.md", "docs/skills-list.md", "docs/weak-names.md"]
    if doc_map == "all":
        config.write_text(json.dumps({"doc_export_map": {f"ID{i}": p for i, p in enumerate(paths)}}))
    elif doc_map is not None:
        config.write_text(json.dumps({"doc_export_map": doc_map}))

    def raising_run(command, **_):
        raise run_effect

    code = gv.run_glossary_validate_cli(["--sources", str(tmp_path / "sources.json"), "--source", "drive", "--export-config", str(config)], run=raising_run)
    result = json.loads(capsys.readouterr().out)
    assert (code, result["output_state"]) == (2, "error")
    assert expected in result["reasons"][0]
